"""
Telegram Agent — полноценный MTProto клиент через Telethon.

АРХИТЕКТУРА:
- ОДИН event loop живёт в выделенном daemon-потоке (_loop_thread).
- ОДИН TelegramClient на весь процесс.
- Из любого потока вызывается run_async(coro) — синхронная обёртка,
  которая отправляет корутину в loop и ждёт результат.
- tg_control.py подписывает свой handler на этот же client.
- tg_morning, tg_style используют те же примитивы.

ПЕРВАЯ АВТОРИЗАЦИЯ:
  cd sreda
  python -c "from core.telegram_agent import login; login()"
  # вводишь номер → код из SMS → 2FA если есть
  # после успеха в data/sreda_tg.session лежит сессия.
"""
import os
import logging
import asyncio
import threading
from typing import Optional, Awaitable, Any
from concurrent.futures import Future
from config import (
    TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_SESSION_NAME, DATA_DIR
)

logger = logging.getLogger("TelegramAgent")

# ────────────────────────────────────────────────────────────
# Глобальное состояние
# ────────────────────────────────────────────────────────────
_client = None
_loop: Optional[asyncio.AbstractEventLoop] = None
_loop_thread: Optional[threading.Thread] = None
_loop_ready = threading.Event()
_client_lock = threading.Lock()


def is_configured() -> bool:
    return TELEGRAM_API_ID > 0 and bool(TELEGRAM_API_HASH)


# ────────────────────────────────────────────────────────────
# Background loop runner
# ────────────────────────────────────────────────────────────
def _start_loop_thread():
    global _loop, _loop_thread
    if _loop_thread and _loop_thread.is_alive():
        return

    def _runner():
        global _loop
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        _loop = loop
        _loop_ready.set()
        try:
            loop.run_forever()
        except Exception as e:
            logger.error(f"TG loop crashed: {e}")
        finally:
            try:
                loop.close()
            except Exception:
                pass

    _loop_thread = threading.Thread(target=_runner, daemon=True, name="TGLoop")
    _loop_thread.start()
    _loop_ready.wait(timeout=5)


def get_loop() -> asyncio.AbstractEventLoop:
    if _loop is None:
        _start_loop_thread()
    return _loop  # type: ignore


def run_async(coro: Awaitable, timeout: float = 60) -> Any:
    """Отправляет coroutine в фоновый event loop из любого потока, ждёт результат."""
    loop = get_loop()
    fut: Future = asyncio.run_coroutine_threadsafe(coro, loop)
    return fut.result(timeout=timeout)


# ────────────────────────────────────────────────────────────
# Client lifecycle
# ────────────────────────────────────────────────────────────
async def get_client():
    """Возвращает живой авторизованный TelegramClient. Идемпотентен."""
    global _client
    if _client is not None and _client.is_connected():
        return _client

    if not is_configured():
        raise RuntimeError(
            "Telegram не настроен. Заполни TELEGRAM_API_ID и TELEGRAM_API_HASH в .env"
        )

    from telethon import TelegramClient

    session_path = os.path.join(DATA_DIR, f"{TELEGRAM_SESSION_NAME}.session")
    with _client_lock:
        if _client is None:
            _client = TelegramClient(session_path, TELEGRAM_API_ID, TELEGRAM_API_HASH)
        if not _client.is_connected():
            await _client.connect()
        if not await _client.is_user_authorized():
            raise RuntimeError(
                "Telegram не авторизован. Запусти "
                "`python -c \"from core.telegram_agent import login; login()\"`"
            )
    return _client


def login():
    """Интерактивная первая авторизация (один раз)."""
    from telethon import TelegramClient
    session_path = os.path.join(DATA_DIR, f"{TELEGRAM_SESSION_NAME}.session")
    client = TelegramClient(session_path, TELEGRAM_API_ID, TELEGRAM_API_HASH)
    client.start()
    print("✅ Telegram авторизован.")
    me = client.loop.run_until_complete(client.get_me())
    print(f"Залогинен как: {me.first_name} (@{me.username}) id={me.id}")
    client.disconnect()


# ────────────────────────────────────────────────────────────
# Channel helpers (для подключения к приватным каналам и скрапа)
# ────────────────────────────────────────────────────────────
def parse_invite_hash(url: str) -> Optional[str]:
    """t.me/+HASH или t.me/joinchat/HASH → HASH."""
    import re
    m = re.search(r"t\.me/(?:joinchat/|\+)([A-Za-z0-9_\-]+)", url)
    return m.group(1) if m else None


def parse_public_username(url: str) -> Optional[str]:
    import re
    m = re.search(r"t\.me/([A-Za-z][A-Za-z0-9_]{3,})", url)
    if m and not url.startswith("t.me/+") and "joinchat" not in url:
        return m.group(1)
    return None


async def _join_channel(url: str) -> dict:
    """Подключиться к каналу по ссылке (public или private invite)."""
    client = await get_client()
    invite = parse_invite_hash(url)
    if invite:
        from telethon.tl.functions.messages import (
            ImportChatInviteRequest, CheckChatInviteRequest
        )
        from telethon.errors import UserAlreadyParticipantError, InviteHashExpiredError
        try:
            updates = await client(ImportChatInviteRequest(invite))
            chat = updates.chats[0] if updates.chats else None
            return {"ok": True, "chat_id": chat.id if chat else None,
                    "title": getattr(chat, "title", "?")}
        except UserAlreadyParticipantError:
            # Уже состоим — найдём чат через CheckChatInviteRequest
            check = await client(CheckChatInviteRequest(invite))
            chat = getattr(check, "chat", None)
            return {"ok": True, "already": True,
                    "chat_id": chat.id if chat else None,
                    "title": getattr(chat, "title", "?")}
        except InviteHashExpiredError:
            return {"ok": False, "error": "invite expired"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    username = parse_public_username(url)
    if username:
        try:
            from telethon.tl.functions.channels import JoinChannelRequest
            entity = await client.get_entity(username)
            await client(JoinChannelRequest(entity))
            return {"ok": True, "chat_id": entity.id,
                    "title": getattr(entity, "title", username)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    return {"ok": False, "error": f"не распознал ссылку: {url}"}


def tg_join_channel(url: str) -> str:
    if not is_configured():
        return "Telegram не настроен."
    try:
        r = run_async(_join_channel(url))
        if r.get("ok"):
            note = " (уже подписан)" if r.get("already") else ""
            return f"✅ Подключён к каналу '{r.get('title')}'{note}, id={r.get('chat_id')}"
        return f"❌ Не удалось подключиться: {r.get('error')}"
    except Exception as e:
        return f"tg_join_channel error: {e}"


async def _resolve_entity(target):
    """target = 'me' | '@username' | int (chat_id) | URL → Telethon entity."""
    client = await get_client()
    if isinstance(target, int):
        return await client.get_entity(target)
    if target in ("me", "Saved Messages", "saved"):
        return await client.get_entity("me")
    if isinstance(target, str) and target.startswith("https://t.me/"):
        u = parse_public_username(target)
        if u:
            return await client.get_entity(u)
        h = parse_invite_hash(target)
        if h:
            # Должны были раньше присоединиться
            from telethon.tl.functions.messages import CheckChatInviteRequest
            check = await client(CheckChatInviteRequest(h))
            return getattr(check, "chat", None)
    return await client.get_entity(target)


# ────────────────────────────────────────────────────────────
# Public API (для actions_pro и brain)
# ────────────────────────────────────────────────────────────
def tg_send_message(target: str, text: str) -> str:
    if not is_configured():
        return "Telegram не настроен."
    try:
        async def _send():
            e = await _resolve_entity(target)
            await (await get_client()).send_message(e, text)
            return f"✅ Отправлено в '{target}': {text[:80]}"
        return run_async(_send())
    except Exception as e:
        return f"tg_send_message error: {e}"


def tg_send_file(target: str, file_path: str, caption: str = "") -> str:
    if not is_configured():
        return "Telegram не настроен."
    if not os.path.exists(file_path):
        return f"Файл не найден: {file_path}"
    try:
        async def _send():
            e = await _resolve_entity(target)
            await (await get_client()).send_file(e, file_path, caption=caption or None)
            return f"✅ Файл отправлен в '{target}': {os.path.basename(file_path)}"
        return run_async(_send())
    except Exception as e:
        return f"tg_send_file error: {e}"


def tg_read_chat(target: str, limit: int = 20) -> str:
    if not is_configured():
        return "Telegram не настроен."
    try:
        async def _read():
            e = await _resolve_entity(target)
            client = await get_client()
            messages = await client.get_messages(e, limit=limit)
            lines = [f"💬 Последние {len(messages)} сообщений из '{target}':\n"]
            for m in reversed(messages):
                sender = getattr(m.sender, "first_name", None) or getattr(m.sender, "title", "?")
                date = m.date.strftime("%Y-%m-%d %H:%M") if m.date else ""
                text = (m.text or "(не текст)")[:300]
                lines.append(f"[{date}] {sender}: {text}")
            return "\n".join(lines)
        return run_async(_read())
    except Exception as e:
        return f"tg_read_chat error: {e}"


def tg_search_messages(query: str, target: Optional[str] = None, limit: int = 20) -> str:
    if not is_configured():
        return "Telegram не настроен."
    try:
        async def _search():
            client = await get_client()
            e = await _resolve_entity(target) if target else None
            messages = await client.get_messages(e, search=query, limit=limit)
            if not messages:
                return f"Сообщений по '{query}' не найдено."
            lines = [f"🔍 Найдено {len(messages)} по '{query}':\n"]
            for m in messages:
                sender = getattr(m.sender, "first_name", None) or "?"
                date = m.date.strftime("%Y-%m-%d %H:%M") if m.date else ""
                text = (m.text or "(не текст)")[:300]
                lines.append(f"[{date}] {sender}: {text}")
            return "\n".join(lines)
        return run_async(_search())
    except Exception as e:
        return f"tg_search_messages error: {e}"


def tg_list_dialogs(limit: int = 30) -> str:
    if not is_configured():
        return "Telegram не настроен."
    try:
        async def _list():
            dialogs = await (await get_client()).get_dialogs(limit=limit)
            lines = [f"📂 Топ {len(dialogs)} активных чатов:\n"]
            for d in dialogs:
                name = d.name or "?"
                kind = "канал" if d.is_channel else ("группа" if d.is_group else "лс")
                unread = d.unread_count
                lines.append(f"• {name} ({kind}){' [' + str(unread) + ' непрочит]' if unread else ''}")
            return "\n".join(lines)
        return run_async(_list())
    except Exception as e:
        return f"tg_list_dialogs error: {e}"
