"""
Telegram Control — управление Средой через «Избранное» (Saved Messages).

Логика:
1. Среда подключается твоим Telegram-аккаунтом через Telethon.
2. Слушает Saved Messages (chat 'me').
3. Если новое сообщение содержит wake-слово ("среда" в любой форме) —
   маршрутизирует его в brain.process_message и отправляет ответ обратно.
4. Если ответ содержит маркер [FILE: <path>] — заодно шлёт файл документом.
5. Среда никогда не отвечает на собственные сообщения (anti-loop):
   все её message_id хранятся в data/tg_sreda_msgs.json и пропускаются.

Запуск автоматический при старте app.py если TG_CONTROL_ENABLED=1.

Команды примеры (в Saved Messages):
  "среда кто такой пушкин?"           → текстовый ответ
  "среда открой ютуб"                 → откроет YouTube в браузере ПК
  "среда пришли резюме.pdf"           → прикрепит файл из workspace
  "среда напиши пост про новости"    → сгенерит пост в твоём стиле
  "среда найди уязвимости на example.com" → запустит nmap + http_recon
  "среда что я делал вчера?"          → reflection lookup
"""
import os
import re
import json
import time
import shutil
import asyncio
import logging
import threading
import subprocess
from typing import Optional
from config import (
    DATA_DIR,
    TG_CONTROL_ENABLED,
    TG_CONTROL_CHAT,
    TG_WAKE_REGEX,
    TG_CONTEXT_LIMIT,
    TG_MAX_REPLY_LEN,
    ASSISTANT_NAME,
)

logger = logging.getLogger("TGControl")

# ────────────────────────────────────────────────────────────
# Persistence: какие сообщения отправила сама Среда (anti-loop)
# ────────────────────────────────────────────────────────────
_SELF_IDS_PATH = os.path.join(DATA_DIR, "tg_sreda_msgs.json")
_self_ids: set[int] = set()
_MAX_SELF_IDS = 5000


def _load_self_ids():
    global _self_ids
    try:
        if os.path.exists(_SELF_IDS_PATH):
            with open(_SELF_IDS_PATH, "r", encoding="utf-8") as f:
                _self_ids = set(json.load(f))
    except Exception as e:
        logger.warning(f"load self_ids: {e}")
        _self_ids = set()


def _save_self_ids():
    try:
        ids = sorted(_self_ids)[-_MAX_SELF_IDS:]
        with open(_SELF_IDS_PATH, "w", encoding="utf-8") as f:
            json.dump(ids, f)
    except Exception as e:
        logger.warning(f"save self_ids: {e}")


def _mark_self(msg_id: int):
    if not msg_id:
        return
    _self_ids.add(msg_id)
    # Trim в RAM как только превысили лимит
    if len(_self_ids) > _MAX_SELF_IDS:
        keep = sorted(_self_ids)[-_MAX_SELF_IDS:]
        _self_ids.clear()
        _self_ids.update(keep)
    # Сохраняем периодически
    if len(_self_ids) % 25 == 0:
        _save_self_ids()


# ────────────────────────────────────────────────────────────
# Wake-word detection — умная (не триггерит на «в среду»)
# ────────────────────────────────────────────────────────────
# Vocative-обращение в НАЧАЛЕ строки или ПОСЛЕ конца предложения,
# с опциональным приветственным префиксом.
# После «сред[аеуы]» обязан быть разделитель (пробел, запятая, точка...).
_WAKE_START = re.compile(
    r"(?iu)(?:^|[\.\!\?\n])\s*"
    r"(?:(?:эй|hey|hi|hello|ок|ok|окей|okay|привет)[\s,]+)?"
    r"сред[аеуы](?=[\s,\.\!\?\:;\-—])"
)
# Обращение в КОНЦЕ сообщения: «..., среда?»
_WAKE_END = re.compile(r"(?iu),\s*сред[аеуы]\s*[\.\!\?]?\s*$")

_wake_custom = None
try:
    if TG_WAKE_REGEX and TG_WAKE_REGEX.strip():
        _wake_custom = re.compile(TG_WAKE_REGEX, re.IGNORECASE | re.UNICODE)
except re.error as e:
    logger.warning(f"bad TG_WAKE_REGEX: {e}")


def is_wake(text) -> bool:
    if not text:
        return False
    t = str(text).strip()
    if not t:
        return False
    if _wake_custom is not None and _wake_custom.search(t):
        return True
    if _WAKE_START.search(t):
        return True
    if len(t) < 300 and _WAKE_END.search(t):
        return True
    return False


def strip_wake(text: str) -> str:
    """Убирает «Среда, » в начале/конце чтобы brain получал чистый запрос."""
    cleaned = re.sub(r"(?iu)^\s*(эй\s+|hey\s+|hi\s+|привет[,\s]+|ок[,\s]+|ok[,\s]+)?сред[аеуы][\s,\.\:\!\?\-—]+", "", text)
    cleaned = re.sub(r"(?iu)[\s,\.\:\!\?\-—]+сред[аеуы][\s,\.\!\?]*$", "", cleaned)
    return cleaned.strip() or text


# ────────────────────────────────────────────────────────────
# Markers для отправки файлов из ответа brain'а
# brain может вернуть текст с включением: [FILE: C:\path\to\file.pdf]
# tg_control извлечёт все такие маркеры и пришлёт каждым отдельным
# документом, а из текста уберёт.
# ────────────────────────────────────────────────────────────
_FILE_MARKER = re.compile(r"\[FILE:\s*([^\]]+?)\]", re.IGNORECASE)
_VOICE_MARKER = re.compile(r"\[VOICE\]", re.IGNORECASE)


def extract_attachments(text: str) -> tuple[str, list[str], bool]:
    if not text:
        return "", [], False
    files = [m.strip().strip('"\'') for m in _FILE_MARKER.findall(text)]
    voice = bool(_VOICE_MARKER.search(text))
    clean = _FILE_MARKER.sub("", text)
    clean = _VOICE_MARKER.sub("", clean)
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    return clean, files, voice


# ────────────────────────────────────────────────────────────
# Reply chunking для длинных ответов
# ────────────────────────────────────────────────────────────
def chunk_reply(text: str, limit: int = None) -> list[str]:
    limit = limit or TG_MAX_REPLY_LEN
    if len(text) <= limit:
        return [text]
    chunks = []
    while text:
        if len(text) <= limit:
            chunks.append(text)
            break
        cut = text.rfind("\n\n", 0, limit)
        if cut == -1:
            cut = text.rfind("\n", 0, limit)
        if cut == -1:
            cut = text.rfind(" ", 0, limit)
        if cut == -1 or cut < limit // 2:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip()
    return chunks


# ────────────────────────────────────────────────────────────
# Сборка контекста — последние N сообщений, EXCLUDE текущее
# Чтобы Среда понимала диалог («продолжи», «а вчерашний пост?»).
# ────────────────────────────────────────────────────────────
async def _gather_context(client, chat, limit: int = None, exclude_id: int = None,
                          max_chars: int = 4000) -> str:
    limit = limit or TG_CONTEXT_LIMIT
    msgs = []
    total = 0
    try:
        async for m in client.iter_messages(chat, limit=limit + 1):
            if not m.text:
                continue
            if exclude_id is not None and m.id == exclude_id:
                continue
            who = "Среда" if m.id in _self_ids else "Влад"
            line = f"{who}: {m.text[:600]}"
            total += len(line)
            if total > max_chars:
                break
            msgs.append(line)
    except Exception as e:
        logger.warning(f"context gather failed: {e}")
        return ""
    # Возвращаем в хронологическом порядке (старые → новые)
    return "\n".join(reversed(msgs))


# ────────────────────────────────────────────────────────────
# Brain wrapper — process_message возвращает DICT, не str!
# ────────────────────────────────────────────────────────────
def _call_brain(query: str, context: str) -> str:
    """Запускает brain.process_message и возвращает ГОТОВЫЙ текст ответа."""
    from core.brain import process_message

    prefix = ""
    if context:
        prefix = (
            "📍 Контекст последних сообщений в нашем Telegram «Избранном» "
            "(от старых к новым, помечены ролями):\n"
            + context + "\n\n"
            "📨 Текущее сообщение от Влада:\n"
        )
    full = prefix + query
    try:
        result = process_message(full)
    except Exception as e:
        logger.exception("brain failed")
        return f"⚠️ Не справилась с запросом: {e}"

    # process_message возвращает dict {"reply": ..., "actions_taken": [...]}
    if isinstance(result, dict):
        reply = result.get("reply", "") or ""
        actions_taken = result.get("actions_taken", [])
        # Подмешиваем итоги действий в конец, если они есть и не пусты
        if actions_taken:
            extras = []
            for a in actions_taken:
                if isinstance(a, dict):
                    name = a.get("name") or a.get("action") or "action"
                    out = a.get("result") or a.get("output") or ""
                    out = str(out).strip()
                    if out and out not in reply:
                        extras.append(f"⚙️ {name}: {out[:800]}")
            if extras and not reply:
                reply = "\n".join(extras)
            elif extras and len(reply) < 200:
                reply = reply + "\n\n" + "\n".join(extras)
        return reply.strip() or "(пустой ответ)"
    if isinstance(result, str):
        return result.strip() or "(пустой ответ)"
    return str(result)


# ────────────────────────────────────────────────────────────
# Voice helpers — WAV → OGG для voice_note
# ────────────────────────────────────────────────────────────
def _wav_to_ogg(wav_path: str) -> Optional[str]:
    if not shutil.which("ffmpeg"):
        logger.warning("ffmpeg не найден — voice будет отправлено как файл")
        return None
    ogg = wav_path.rsplit(".", 1)[0] + ".ogg"
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-i", wav_path, "-c:a", "libopus",
             "-b:a", "64k", "-application", "voip", ogg],
            capture_output=True, timeout=60,
        )
        if r.returncode == 0 and os.path.exists(ogg):
            return ogg
        logger.warning(f"ffmpeg failed: {r.stderr.decode()[:200]}")
        return None
    except Exception as e:
        logger.warning(f"wav→ogg fail: {e}")
        return None


# ────────────────────────────────────────────────────────────
# Основная обработка одного сообщения
# ────────────────────────────────────────────────────────────
async def _handle_message(client, event):
    try:
        msg = event.message
        if msg is None:
            return
        text = (msg.text or getattr(msg, "message", "") or "").strip()
        if not text:
            return

        # 1. Анти-петля — пропускаем то что отправила сама Среда
        if msg.id in _self_ids:
            return
        # Доп. защита: если outgoing (исходящее в saved messages) И помечено
        # service-флагом — пропустим (например, edit message событие)
        if getattr(msg, "via_bot_id", None):
            return

        # 2. Wake-word
        if not is_wake(text):
            logger.debug(f"no wake in: {text[:60]}")
            return

        query = strip_wake(text)
        if not query:
            return
        logger.info(f"📨 TG cmd: {query[:100]}")

        # 3. Индикатор typing + основная обработка
        async with client.action(TG_CONTROL_CHAT, "typing"):
            context = await _gather_context(
                client, TG_CONTROL_CHAT,
                limit=TG_CONTEXT_LIMIT, exclude_id=msg.id,
            )

            # brain — в executor чтобы не блокировать event loop
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(None, _call_brain, query, context)

            reply_text, files, want_voice = extract_attachments(response)

            if reply_text:
                for chunk in chunk_reply(reply_text):
                    try:
                        sent = await client.send_message(TG_CONTROL_CHAT, chunk)
                        _mark_self(sent.id)
                    except Exception as e:
                        logger.warning(f"send chunk failed: {e}")

            for fp in files:
                if not os.path.exists(fp):
                    try:
                        warn = await client.send_message(
                            TG_CONTROL_CHAT, f"⚠️ Файл не найден: {fp}"
                        )
                        _mark_self(warn.id)
                    except Exception:
                        pass
                    continue
                try:
                    sent = await client.send_file(
                        TG_CONTROL_CHAT, fp, caption=os.path.basename(fp)[:1024]
                    )
                    _mark_self(sent.id)
                except Exception as e:
                    logger.warning(f"send file failed: {e}")
                    try:
                        err = await client.send_message(
                            TG_CONTROL_CHAT, f"⚠️ Не отправилось {fp}: {e}"
                        )
                        _mark_self(err.id)
                    except Exception:
                        pass

            if want_voice and reply_text:
                try:
                    from core import voice_live
                    wav_path = voice_live.tts_speak(reply_text[:800])
                    if wav_path and os.path.exists(wav_path):
                        ogg_path = _wav_to_ogg(wav_path) or wav_path
                        try:
                            sent = await client.send_file(
                                TG_CONTROL_CHAT, ogg_path,
                                voice_note=(ogg_path.endswith(".ogg")),
                            )
                            _mark_self(sent.id)
                        finally:
                            for p in (wav_path, ogg_path):
                                try:
                                    if p and os.path.exists(p) and "_live_out_" in p:
                                        os.remove(p)
                                except Exception:
                                    pass
                except Exception as e:
                    logger.warning(f"voice send failed: {e}")

    except Exception as e:
        logger.exception(f"TG handle error: {e}")
        try:
            sent = await client.send_message(
                TG_CONTROL_CHAT, f"⚠️ Ошибка обработки: {e}"
            )
            _mark_self(sent.id)
        except Exception:
            pass


# ────────────────────────────────────────────────────────────
# Отправка из любого места (для morning brief и actions)
# ────────────────────────────────────────────────────────────
async def _send_async(text: str, file_path: Optional[str] = None,
                      chat=None, pin: bool = False, reply_to: int = None) -> Optional[int]:
    from core.telegram_agent import get_client
    client = await get_client()
    target = chat or TG_CONTROL_CHAT
    try:
        if file_path and os.path.exists(file_path):
            sent = await client.send_file(target, file_path, caption=text or None,
                                          reply_to=reply_to)
        else:
            sent = await client.send_message(target, text, reply_to=reply_to)
        _mark_self(sent.id)
        if pin:
            try:
                await client.pin_message(target, sent.id, notify=False)
            except Exception as e:
                logger.warning(f"pin failed: {e}")
        return sent.id
    except Exception as e:
        logger.error(f"_send_async failed: {e}")
        return None


async def _edit_async(message_id: int, new_text: str, chat=None) -> bool:
    from core.telegram_agent import get_client
    client = await get_client()
    target = chat or TG_CONTROL_CHAT
    try:
        await client.edit_message(target, message_id, new_text)
        return True
    except Exception as e:
        logger.warning(f"edit {message_id} failed: {e}")
        return False


def send_to_saved(text: str, file_path: Optional[str] = None,
                  pin: bool = False) -> Optional[int]:
    """Синхронная обёртка — используется из threading-кода."""
    from core.telegram_agent import run_async
    return run_async(_send_async(text, file_path=file_path, pin=pin))


def edit_in_saved(message_id: int, new_text: str) -> bool:
    from core.telegram_agent import run_async
    return run_async(_edit_async(message_id, new_text))


# ────────────────────────────────────────────────────────────
# Запуск — БЕЗ run_forever (loop уже бежит в telegram_agent)
# ────────────────────────────────────────────────────────────
_started = False
_handler_ref = None
_self_user_id: Optional[int] = None


def get_self_user_id() -> Optional[int]:
    return _self_user_id


def start_control() -> str:
    global _started, _handler_ref, _self_user_id
    if _started:
        return "TG control уже запущен"
    if not TG_CONTROL_ENABLED:
        return "TG control выключен (TG_CONTROL_ENABLED=0)"

    try:
        from core.telegram_agent import get_client, run_async, is_configured
        if not is_configured():
            return "Telegram не настроен (TELEGRAM_API_ID/HASH)"
    except Exception as e:
        return f"telegram_agent недоступен: {e}"

    _load_self_ids()

    async def _setup():
        global _self_user_id
        from telethon import events
        client = await get_client()
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram не авторизован — запусти login()")

        me = await client.get_me()
        _self_user_id = me.id
        logger.info(f"TG control: self user id = {_self_user_id}")

        # Saved Messages == личка с самим собой → chat_id == self id
        @client.on(events.NewMessage(chats=_self_user_id))
        async def handler(event):
            try:
                await _handle_message(client, event)
            except Exception as e:
                logger.exception(f"handler error: {e}")

        return _self_user_id

    try:
        result = run_async(_setup(), timeout=30)
        _started = True
        return f"✅ TG control запущен (Saved Messages, self_id={result})"
    except Exception as e:
        logger.exception("start_control failed")
        return f"❌ start_control failed: {e}"
