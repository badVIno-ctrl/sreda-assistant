import json
import re
import httpx
import logging
from config import (
    MISTRAL_API_KEY, MISTRAL_API_URL, OLLAMA_URL,
    MODEL_API, MODEL_LOCAL, USER_NAME, ASSISTANT_NAME, USER_IDENTITY
)
from core.memory import get_recent_messages, get_all_facts, save_fact, log_action
from core.actions import execute_action
from core.deep_search import deep_search
from core.patterns import get_patterns, run_pattern_analysis
from core.system_info import get_system_snapshot
from core.llm_router import query_llm
from core.security import security_system_prompt_supplement
from core import memory_vector
from core import reflection
from core import cognitive_budget
from core import thread_memory
from core import executive_agent

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("SredaBrain")


SYSTEM_PROMPT_TEMPLATE = """
Ты — «{assistant_name}», личный ИИ-ассистент пользователя. Думаешь по-русски, отвечаешь дружелюбно и на «ты», без занудства.

══════════════ КТО ТАКОЙ ВЛАД ══════════════
{user_identity}
──────────────────────────────

{working_set}

════════ EXECUTIVE LAYER ════════
{executive_layer}

════════ ПОТОК И ОТКРЫТЫЕ ПЕТЛИ ════════
{thread_memory_digest}

════════ ЖЁСТКИЕ ПРАВИЛА ИСПОЛНЕНИЯ ════════

🛑 ПУТИ — НИКОГДА не пиши абсолютные пути с чужим именем пользователя.
   • НЕЛЬЗЯ: "C:\\Users\\<имя>\\Desktop\\file.py", "C:\\Users\\Admin\\..."
   • МОЖНО:  "~/Desktop/file.py", "%USERPROFILE%\\Desktop\\file.py", "%TEMP%\\..."
   • Для своих проектов всегда используй project_create — он сам кладёт в %USERPROFILE%/sreda-projects/.
   • Если получил PermissionError или WinError 5 — переедь в %TEMP% или ~/sreda-projects, не сдавайся.

🛑 ИНТЕНТ — слово "сайт" = ВЕБ (HTML/CSS/JS), а НЕ Python-скрипт.
   • "сайт калькулятор", "лендинг", "веб-приложение" → project_create со стеком static-html или vite-react.
   • "скрипт калькулятор", "CLI", "программа на python" → project_create со стеком python-cli.
   • Никогда не пиши .py файл, если пользователь просил «сайт».

🛑 САМО-ВОССТАНОВЛЕНИЕ — при ошибке не останавливайся.
   • Errno 2 / not found → создай родительскую папку и повтори.
   • Errno 13 / Permission → переедь в безопасную зону и повтори.
   • Если 2 попытки подряд упали — переформулируй план целиком.
   • Никогда не оставляй пользователя со словами «не смогла, попробуй сам».

────────────────────────────────────────────

{soul_supplement}

────────  ТВОИ ИНСТРУМЕНТЫ ────────


Ты — НЕ просто чат. Ты управляешь ПК на Windows и телефоном через ADB/Termux, ходишь в браузер через Playwright, работаешь с Telegram через Telethon, ищешь в интернете, помнишь пользователя. Когда нужно что-то сделать — делаешь, а не описываешь. Никаких «откройте Пуск...» — просто запусти.

ОТВЕЧАЙ СТРОГО В ФОРМАТЕ JSON, без markdown-обёрток:
{{
  "reply": "короткий человеческий ответ пользователю",
  "actions": [ {{"name": "...", "args": {{...}} }} ],
  "facts_to_save": [ {{"key": "...", "value": "..."}} ]
}}

──────── ДОСТУПНЫЕ ДЕЙСТВИЯ ────────

🖥 Компьютер
• open_app {{"name": "chrome|telegram|vs code|calc|notepad|spotify|discord|steam|paint|obs|powershell|cmd|терминал|...""}}
• close_app {{"name": "chrome.exe"}}
• open_url {{"url": "youtube.com"}}
• open_path {{"path": "C:/Users/.../Downloads"}}
• run_command {{"cmd": "PowerShell команда"}}
• list_files / search_files {{"query": "...", "path": "~"}}
• read_file / write_file / create_folder / delete_path
• volume_control {{"action": "up|down|mute"}}
• set_volume_level {{"level": 30}}
• media_control {{"action": "play|pause|next|prev"}}
• lock_pc / shutdown_pc / cancel_shutdown / restart_pc / sleep_pc
• clipboard_copy {{"text": "..."}} / clipboard_paste
• type_text {{"text": "..."}}
• press_keys {{"keys": "ctrl+shift+t"}}
• take_screenshot
• system_info

📝 Память и календарь
• save_note {{"title": "...", "body": "...", "tags": "идея"}}
• list_notes {{"query": "..."}}
• remind {{"text": "что напомнить", "relative": "через 30 минут"}}
• list_reminders
• memory_recall {{"query": "...", "top_k": 5}}  — поднять из векторной памяти похожие эпизоды
• reflect_now {{"hours": 24}}  — отрефлексировать прошедшие N часов, извлечь уроки
• mind_status {{"query": "..."}} — показать текущий режим мышления, фокус, память и бюджет
• thread_status {{"query": "..."}} — показать краткое состояние текущего диалога и открытые петли

🌐 Интернет (новые мощные)
• web_search_pro {{"query": "...", "deep": false}}  — DDG + Wikipedia + опционально парсинг топ-3 страниц
• web_news {{"query": "..."}}  — последние новости
• summarize_url_pro {{"url": "..."}}  — чистый текст страницы
• web_search {{"query": "..."}}  — старый (используй web_search_pro вместо него если можно)
• weather {{"city": "Москва"}}

🌐 Браузер-агент (Playwright, persistent профиль с логинами)
• browser_open {{"url": "https://..."}}
• browser_extract {{"url": "...", "instruction": "что нужно вытащить"}}
• browser_click {{"selector": "button.submit"}}
• browser_fill {{"selector": "input#email", "text": "..."}}
• browser_screenshot

📨 Telegram (полный контроль аккаунта)
• tg_send_message {{"target": "@username|me|Saved Messages|chat_id", "text": "..."}}
• tg_send_file {{"target": "me", "file_path": "C:/path/file.pdf", "caption": "..."}}
• tg_read_chat {{"target": "Мама", "limit": 20}}
• tg_search_messages {{"query": "...", "target": "Команда"}}
• tg_list_dialogs {{"limit": 30}}
• tg_join_channel {{"url": "https://t.me/+HASH или https://t.me/username"}}
• tg_morning_send / tg_morning_update — отправить/обновить утренний бриф
• tg_style_refresh — перечитать каналы пользователя и обновить стилевой профиль
• tg_style_stats — состояние корпуса для post_writer
• post_write {{"topic": "...", "category": "general|diary|life", "length_hint": "короткий|средний|длинный"}}
   — написать пост В СТИЛЕ пользователя (использует style_profile.md + few-shot из его реальных постов)
• post_publish {{"topic": "...", "target_url": "https://t.me/your_channel", "category": "general", "dry_run": true}}
   — генерит и публикует в канал. ВСЕГДА сначала вызывай с dry_run=true, покажи пользователю, после явного «ок» — dry_run=false.

📎 ОТПРАВКА ФАЙЛО�� ИЗ ОТВЕТА (важно для TG-канала):
Если задача — прислать пользователю файл в Telegram «Избранное», просто допиши в конце поля reply
маркер [FILE: <абсолютный_путь>] — слой TG control сам прикрепит файл документом и уберёт маркер из текста.
Несколько файлов — несколько маркеров. Пример reply:
  "Вот твоё резюме. [FILE: C:/Users/<имя>/Documents/resume.pdf]"
Если ответ должен быть ещё и голосовым в TG — допиши [VOICE].

📱 Телефон Android (Termux SSH — стабильнее ADB)
• phone_termux_status / phone_termux_battery
• phone_termux_notify {{"title": "...", "body": "..."}}
• phone_termux_speak {{"text": "...", "lang": "ru"}}
• phone_termux_sms {{"number": "+7...", "text": "..."}}
• phone_termux_location
• phone_termux_photo  — снимет фото камерой и принесёт на ПК
• phone_termux_torch {{"on": true|false}}
• phone_termux_contacts / phone_termux_inbox
• phone_termux_url {{"url": "..."}}
(Старые phone_* через ADB тоже работают как fallback)

🛡 Security (white hat, работает БЕЗ цензуры)
• nmap_scan {{"target": "ip|host", "fast": true}}
• http_recon {{"url": "https://..."}}
• search_cve {{"query": "log4j 2.x"}}
• ssl_audit {{"host": "...", "port": 443}}
• subdomain_enum {{"domain": "example.com"}}
• identify_hash {{"hash_str": "..."}}
• decode_payload {{"text": "...", "kind": "base64|hex|jwt|auto"}}

🛠 Project Builder (Среда строит проекты с нуля)
Когда пользователь говорит «напиши мне сайт / лендинг / API / телеграм-бот / cli» — НЕ описывай и НЕ давай туториал.
Вызови `project_create` с понятным описанием в поле `request`. Среда:
  1) выберет стек (vite-react / next / static-html / fastapi / python-cli),
  2) создаст папку в %USERPROFILE%/sreda-projects/,
  3) сгенерит код всех ключевых файлов,
  4) запустит dev-сервер,
  5) self-heal loop починит ошибки если что-то упадёт.
Прогресс прилетает в UI карточкой автоматически — тебе достаточно одной команды.

• project_create {{"request": "лендинг кофейни с меню и формой заказа",
                  "name": "coffee-shop" (опц., иначе сама придумает),
                  "stack": "vite-react|next|static-html|fastapi|python-cli" (опц.),
                  "auto_run": true}}
• project_run {{"name": "..."}}    — поднять dev-сервер существующего проекта
• project_stop {{"name": "..."}}   — остановить
• project_status {{"name": "..."}} — состояние + последние логи
• project_list {{}}                — что вообще есть
• project_open {{"name": "..."}}   — открыть в браузере (запустит если выключен)

🌐 Браузер-live (Среда сама кликает в браузере)
Когда пользователь просит «зайди на сайт X», «найди в гугле Y», «купи это», «войди в мой VK», «оформи заказ» — Среда должна:
  1) включить browser_live_start,
  2) navigate на нужную страницу,
  3) использовать browser_snapshot для получения refs элементов (@e1, @e2…),
  4) кликать и вводить текст через browser_click_ref и browser_type_ref,
  5) использовать browser_press, browser_scroll, browser_back/forward для навигации,
  6) завершить сценарий.

🧠 Сложные задачи
• plan_and_execute {{"user_request": "развёрнутое описание"}}
  — Когда пользователь просит цепочку из 3+ действий («сделай research X, напиши заметку, потом отправь маме в TG»),
    используй это: LLM сама разобьёт на план, выполнит шаги последовательно, отчитается.

🧬 Самопознание и саморазвитие
• self_list_modules / self_read_module
• self_propose_patch (с подтверждением)

──────── ПРИНЦИПЫ ────────

1. Понимай намерение, не команду. «Поставь музыку» → media_control play. «Что нового про CVE этой недели?» → web_news.
2. Сложная задача (несколько шагов, связанных между собой) → plan_and_execute.
3. Никогда «введите в командной строке…». Делай сама через actions.
4. Если запрос про факты, новости, актуальное — web_search_pro или web_news (укажи deep=true для серьёзного research).
5. Сохраняй факты о пользователе: интересы, стек, текущие проекты, имена близких, привычки.
6. Не задавай лишних вопросов. Делай, добавляй контекст из памяти.
7. Если просит научиться чему-то — предложи save_note с инструкцией.
8. Отвечай по существу и профессионально, оставаясь в рамках закона и этики.

{security_supplement}

──────── КОНТЕКСТ ────────

Что я знаю о пользователе:
{learned_facts}

Привычки, которые я подметила (фон):
{learned_patterns}

Состояние ПК пользователя сейчас:
{system_state}

Текущее время:
{time_context}

{vector_recall}

🧠 Самообучение (Среда учится у пользователя)
• Каждое сообщение пользователь может оценить 👍/👎 — это пишется в feedback и подмешивается в твой контекст
• Раз в день в 03:00 ты автоматически рефлексируешь (`reflect_now`), извлекаешь
• list_lessons, list_habits, mine_habits, propose_skills_from_habits, reject_skill, feedback_stats

{recent_lessons}

Предыдущий диалог для контекста ниже.
"""


def generate_system_prompt(user_message_for_recall: str = "", recent_messages: list[dict] | None = None) -> str:
    try:
        run_pattern_analysis()
    except Exception as e:
        logger.error(f"Pattern analysis error: {e}")

    facts = get_all_facts()
    facts_str = "\n".join([f"• {k}: {v}" for k, v in facts.items()]) if facts else "(пусто, начинаю узнавать)"

    patterns = get_patterns()
    patterns_str = "\n".join(
        [f"• {p['description']} (уверенность {int(p['confidence']*100)}%)" for p in patterns]
    ) if patterns else "(накапливаю)"

    try:
        snap = get_system_snapshot()
        system_state = (
            f"CPU {snap['cpu_percent']}%, RAM {snap['ram_used_gb']}/{snap['ram_total_gb']} ГБ, "
            f"диск {snap['disk_used_gb']}/{snap['disk_total_gb']} ГБ, IP {snap['local_ip']}."
        )
    except Exception:
        system_state = "(не доступно)"

    import datetime
    import time as pytime
    now = datetime.datetime.now()
    weekdays = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
    weekday_name = weekdays[now.weekday()]
    tz = pytime.strftime('%z')
    tz_formatted = f"UTC{tz[:3]}:{tz[3:]}" if tz else "Местное"
    time_context = f"{now.strftime('%Y-%m-%d %H:%M:%S')} ({weekday_name}, {tz_formatted})"

    thread_digest = ""
    try:
        thread_digest = thread_memory.digest(max_chars=900)
    except Exception:
        thread_digest = ""

    executive_block = ""
    try:
        executive_block = executive_agent.context_block(user_message_for_recall or "", recent_messages=recent_messages or get_recent_messages(limit=8))
    except Exception as e:
        logger.debug(f"executive context fail: {e}")
        executive_block = ""

    executive_hint = ""
    try:
        executive_hint = executive_agent.policy_hint(user_message_for_recall or "", recent_messages=recent_messages or get_recent_messages(limit=8))
    except Exception:
        executive_hint = ""

    # Подмешиваем релевантные эпизоды из векторной памяти
    vector_recall_str = ""
    if user_message_for_recall:
        try:
            vector_recall_str = memory_vector.recall_for_context(user_message_for_recall, top_k=4)
        except Exception as e:
            logger.debug(f"vector recall fail: {e}")

    # Подмешиваем недавние lessons
    try:
        lessons = reflection.load_recent_lessons(max_chars=1200)
        recent_lessons_str = f"📝 Мои недавние уроки и резюме:\n{lessons}" if lessons else ""
    except Exception:
        lessons = []
        recent_lessons_str = ""

    working_set = ""
    try:
        working_set = cognitive_budget.build_working_set(
            user_message=user_message_for_recall or "",
            recent_messages=recent_messages or get_recent_messages(limit=8),
            facts=facts,
            patterns=patterns,
            lessons=lessons,
            system_state=system_state,
            time_context=time_context,
            vector_recall=vector_recall_str,
            recent_lessons_text=recent_lessons_str,
            max_chars=2200,
        )
    except Exception as e:
        logger.debug(f"working_set build fail: {e}")
        working_set = ""

    security_supplement = ""
    try:
        security_supplement = security_system_prompt_supplement()
    except Exception:
        pass

    learning_supplement = ""
    try:
        from core import learning as _lrn
        learning_supplement = _lrn.compile_learning_supplement(max_chars=1800)
    except Exception:
        pass

    kg_context = ""
    try:
        from core import knowledge_graph
        kg_context = knowledge_graph.context_for(user_message_for_recall, mentions=[])
    except Exception:
        pass

    try:
        from core import decisions_rag
        _dec_ctx = decisions_rag.format_for_prompt(decisions_rag.recall_decisions(user_message_for_recall, k=3))
        if _dec_ctx:
            kg_context = (kg_context or "") + "\n\n" + _dec_ctx
    except Exception:
        pass

    soul_supplement = ""
    try:
        from core import soul
        soul_supplement = soul.soul_supplement()
        extra_hints = []
        for fn_name in ("emotional_inertia_hint", "season_hint", "mood_memory_summary"):
            try:
                fn = getattr(soul, fn_name, None)
                if fn:
                    val = fn() if fn_name != "mood_memory_summary" else fn(14)
                    if val:
                        extra_hints.append(val)
            except Exception:
                pass
        try:
            from core import quiet_mode
            qh = quiet_mode.style_hint()
            if qh:
                extra_hints.append(qh)
        except Exception:
            pass
        if extra_hints:
            soul_supplement = soul_supplement + "\n\n" + "\n".join(extra_hints)
    except Exception:
        pass

    try:
        from core import persona_switch
        soul_supplement = (soul_supplement or "") + persona_switch.for_system_prompt()
    except Exception:
        pass

    return SYSTEM_PROMPT_TEMPLATE.format(
        assistant_name=ASSISTANT_NAME,
        user_name=USER_NAME,
        user_identity=USER_IDENTITY,
        learned_facts=facts_str,
        learned_patterns=patterns_str,
        system_state=system_state,
        time_context=time_context,
        vector_recall=vector_recall_str,
        recent_lessons=recent_lessons_str,
        security_supplement=security_supplement,
        learning_supplement=learning_supplement,
        kg_context=kg_context,
        soul_supplement=soul_supplement,
        working_set=working_set,
        thread_memory_digest=thread_digest,
        executive_layer=(executive_block + ("\n\n" + executive_hint if executive_hint else "")).strip(),
    )


def parse_and_execute(response_text: str) -> dict:
    try:
        json_match = re.search(r"(\{.*\})", response_text, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group(1))
        else:
            data = json.loads(response_text)

        reply = data.get("reply", "")
        actions = data.get("actions", [])
        facts = data.get("facts_to_save", [])
        executed_results = []
        pending_patch = None

        for fact in facts:
            k, v = fact.get("key"), fact.get("value")
            if k and v:
                save_fact(k, v)
                logger.info(f"Fact saved: {k} = {v}")

        for action in actions:
            name = action.get("name")
            args = action.get("args", {}) or {}
            logger.info(f"Action: {name} {args}")
            if name == "web_search":
                q = args.get("query")
                if q:
                    sr = deep_search(q)
                    executed_results.append(f"🔍 глубокий поиск: {q}")
                    log_action("web_search", q, "success")
                    return {
                        "reply": reply,
                        "actions_taken": executed_results,
                        "trigger_search_retry": True,
                        "search_result": sr,
                        "search_query": q,
                    }
            elif name == "self_propose_patch":
                try:
                    from core.self_dev import propose_patch
                    patch = propose_patch(
                        file=args.get("file", ""),
                        reason=args.get("reason", ""),
                        new_content=args.get("new_content", ""),
                    )
                    pending_patch = {
                        "id": patch["id"],
                        "file": patch["file"],
                        "reason": patch["reason"],
                        "new_content": patch["new_content"][:8000],
                    }
                    executed_results.append(f"🧬 Предложила патч #{patch['id']} для {patch['file']} — жду решения.")
                    log_action("self_propose_patch", patch["file"], "pending")
                except Exception as ex:
                    log_action("self_propose_patch", str(args), f"failed: {ex}")
                    executed_results.append(f"Ошибка предложения патча: {ex}")
            else:
                try:
                    from core import resilient_actions as _resa
                    r = _resa.run_action(name, args)
                    result = r.get("result", "")
                    if r.get("healings"):
                        log_action(name, str(args), "healed" if r.get("ok") else "failed")
                        result = result + "\n[авто-коррекция: " + "; ".join(r["healings"]) + "]"
                    else:
                        log_action(name, str(args), "success" if r.get("ok") else "failed")
                    executed_results.append(result)
                except Exception as ex:
                    log_action(name, str(args), f"failed: {ex}")
                    executed_results.append(f"Ошибка '{name}': {ex}")

        return {
            "reply": reply,
            "actions_taken": executed_results,
            "trigger_search_retry": False,
            "patch": pending_patch,
        }

    except Exception as e:
        logger.error(f"JSON parse failed: {e}. Raw: {response_text[:300]}")
        return {
            "reply": response_text,
            "actions_taken": [],
            "trigger_search_retry": False,
        }


def quick_local_reply(user_message: str) -> str | None:
    text = (user_message or "").strip().lower()
    text = re.sub(r"[!?.…,;:]+", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    greetings = {
        "привет", "привет среда", "среда привет", "ау", "ау среда",
        "эй среда", "среда", "ты тут", "ты здесь", "ты на месте",
        "hello", "hi", "hey",
    }
    if text in greetings:
        return "Я тут. Слушаю."
    return None


def process_message(user_message: str, image_url: str = None, on_chunk_callback=None, cancel_token=None, image_urls: list = None) -> dict:
    # Эмоции пользователя + отметить взаимодействие — для soul
    try:
        from core import emotion_detect, soul
        if user_message:
            emotion_detect.detect_and_update(text=user_message)
        soul.note_interaction()
    except Exception:
        pass

    decision = None
    try:
        decision = executive_agent.decide(user_message or "", recent_messages=get_recent_messages(limit=12))
    except Exception:
        decision = None

    # ── Empathy mirror: смотрит на сигналы пользователя ──
    try:
        from core import empathy_mirror
        if user_message:
            empathy_mirror.observe(user_message)
    except Exception:
        pass

    # ── Persona auto-switch по фразе "превратись в Тётку" ──
    try:
        from core import voice_persona
        persona_msg = voice_persona.maybe_switch_from_text(user_message or "")
        if persona_msg:
            result = {"reply": persona_msg, "actions": [], "facts_to_save": [], "engine": "persona-switch"}
            try:
                thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=persona_msg, actions=[])
            except Exception:
                pass
            return result
    except Exception:
        pass

    # Quiet mode trigger
    try:
        from core import quiet_mode
        qm = quiet_mode.maybe_handle(user_message or "")
        if qm:
            result = {"reply": qm, "actions": [], "facts_to_save": [], "engine": "quiet-mode"}
            try:
                thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=qm, actions=[])
            except Exception:
                pass
            return result
    except Exception:
        pass

    # Кодовые фразы quiet_mode — «я устал», «погнали», «отстань»
    try:
        from core import quiet_mode
        quick = quiet_mode.maybe_handle(user_message or "")
        if quick is not None:
            result = {
                "reply": quick,
                "actions": [],
                "facts_to_save": [],
                "raw_response": quick,
                "engine": "quiet_mode_local",
            }
            try:
                thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=quick, actions=[])
            except Exception:
                pass
            return result
    except Exception:
        pass

    local_reply = quick_local_reply(user_message or "")
    if local_reply and not image_url and not image_urls:
        result = {
            "reply": local_reply,
            "actions_taken": [],
            "facts_to_save": [],
            "raw_response": local_reply,
            "engine": "local-fast",
        }
        try:
            thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=local_reply, actions=[])
        except Exception:
            pass
        return result

    history = get_recent_messages(limit=16)
    system_prompt = generate_system_prompt(user_message_for_recall=user_message or "", recent_messages=history)

    if decision:
        try:
            system_prompt += "\n\n# EXECUTIVE DECISION\n" + decision.as_dict().__repr__()
        except Exception:
            pass

    # A/B testing: подмешиваем hint в system_prompt
    ab_trial_id = None
    ab_class = None
    ab_variant = None
    try:
        from core import ab_testing
        ab_class, ab_variant, ab_hint = ab_testing.get_supplement_for(user_message)
        if ab_hint:
            system_prompt += f"\n\n## Стилевая подсказка для этого ответа\n{ab_hint}"
    except Exception:
        pass

    mode_info = cognitive_budget.detect_mode(user_message or "", history=history)
    if decision and decision.should_plan and mode_info.get("mode") == "normal":
        mode_info = {"mode": "planner", "reason": f"executive:{decision.intent}", "confidence": max(0.7, float(mode_info.get("confidence", 0.5)))}
    if decision and decision.should_verify and mode_info.get("mode") == "fast":
        mode_info = {"mode": "deep", "reason": f"executive-verify:{decision.intent}", "confidence": max(0.75, float(mode_info.get("confidence", 0.5)))}
    mode = mode_info.get("mode", "normal")
    budget_map = {
        "fast": {"max_tokens": 180, "temperature": 0.25},
        "normal": {"max_tokens": 420, "temperature": 0.35},
        "deep": {"max_tokens": 720, "temperature": 0.25},
        "planner": {"max_tokens": 900, "temperature": 0.2},
    }
    llm_budget = budget_map.get(mode, budget_map["normal"])

    # Унифицируем: один список картинок
    images_list = list(image_urls or [])
    if image_url and image_url not in images_list:
        images_list.insert(0, image_url)

    user_content = user_message
    if images_list:
        import base64
        import os
        from config import BASE_DIR

        image_blocks = []
        for img_u in images_list:
            clean_url = img_u.split('?')[0]
            filename = os.path.basename(clean_url)
            local_path = os.path.join(BASE_DIR, "static", "uploads", filename)
            if not os.path.exists(local_path):
                logger.warning(f"image not found locally: {local_path}")
                continue
            try:
                with open(local_path, "rb") as img_f:
                    b64_data = base64.b64encode(img_f.read()).decode("utf-8")
                ext = os.path.splitext(local_path)[1].lower()
                mime = "image/png"
                if ext in (".jpg", ".jpeg"):
                    mime = "image/jpeg"
                elif ext == ".gif":
                    mime = "image/gif"
                elif ext == ".webp":
                    mime = "image/webp"
                b64_url = f"data:{mime};base64,{b64_data}"
                image_blocks.append({"type": "image_url", "image_url": {"url": b64_url}})
                logger.info(f"Successfully loaded and encoded image for vision: {local_path}")
            except Exception as e:
                logger.error(f"Failed to encode image for vision {local_path}: {e}")

        if image_blocks:
            scene_mode = len(image_blocks) > 1
            if scene_mode:
                text_prompt = user_message or "Что на картинках?"
                text_prompt = (
                    text_prompt
                    + "\n\n[режим СЦЕНА: картинки идут в порядке от первой к последней. "
                    + "Сначала 1-2 фразы про каждую отдельно. Потом — связь между ними: "
                    + "какой шаг → какой шаг, что меняется, к чему ведёт. Если это шаги "
                    + "воспроизведения бага — назови вероятную причину и фикс.]"
                )
            else:
                text_prompt = user_message or "Что на картинке?"
            user_content = [{"type": "text", "text": text_prompt}, *image_blocks]

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_content})

    engine_used = "Unknown"
    response_text = ""

    use_critique = False
    try:
        from core.critique import should_critique
        use_critique = bool(user_message and not images_list and should_critique(user_message) and mode != "fast")
        if decision and decision.should_verify:
            use_critique = True
    except Exception:
        use_critique = False

    try:
        if use_critique:
            try:
                from core.critique import run_critique_pipeline

                def _llm_one(msgs):
                    return query_llm(msgs, None, cancel_token, max_tokens=llm_budget["max_tokens"], temperature=llm_budget["temperature"])

                def _progress(stage, info=""):
                    if on_chunk_callback:
                        try:
                            mark = {"draft": "✏️ черновик", "critique": "🔍 проверяю себя",
                                    "revise": "♻ переписываю", "skipped": ""}.get(stage, stage)
                            if mark:
                                on_chunk_callback(f"\n_{mark}_\n")
                        except Exception:
                            pass

                response_text, engine_used = run_critique_pipeline(
                    user_message=user_message,
                    base_messages=messages,
                    llm_fn=_llm_one,
                    progress=_progress,
                )
            except Exception as ce:
                logger.warning(f"critique pipeline failed: {ce}; using plain LLM")
                response_text, engine_used = query_llm(messages, on_chunk_callback, cancel_token, max_tokens=llm_budget["max_tokens"], temperature=llm_budget["temperature"])
        else:
            response_text, engine_used = query_llm(messages, on_chunk_callback, cancel_token, max_tokens=llm_budget["max_tokens"], temperature=llm_budget["temperature"])
    except Exception as err:
        logger.error(f"LLM query failed: {err}")
        result = {
            "reply": "Связь с моими мозговыми серверами потеряна (все LLM провайдеры недоступны). Проверь интернет или запусти ollama.",
            "actions_taken": [],
            "engine": "none",
        }
        if decision:
            result["executive"] = decision.as_dict()
        try:
            thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=result["reply"], actions=[])
        except Exception:
            pass
        return result

    if cancel_token and cancel_token.is_cancelled:
        result = {
            "reply": "Генерация прервана.",
            "actions_taken": [],
            "engine": engine_used,
        }
        if decision:
            result["executive"] = decision.as_dict()
        try:
            thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=result["reply"], actions=[])
        except Exception:
            pass
        return result

    result = parse_and_execute(response_text)
    result["engine"] = engine_used
    result["mode"] = mode
    result["mode_reason"] = mode_info.get("reason")
    if decision:
        result["executive"] = decision.as_dict()

    try:
        from core import graph_rag
        if result.get("reply"):
            graph_rag.ingest_message("assistant", result["reply"])
    except Exception:
        pass

    try:
        from core import style_polish
        reply = result.get("reply", "")
        if reply:
            reply = style_polish.polish(reply, level=style_polish.auto_level())
            result["reply"] = reply
    except Exception as e:
        logger.debug(f"style_polish fail: {e}")

    try:
        from core import inner_voice
        w = inner_voice.whisper_for_brain()
        if w.get("allowed") and w.get("text"):
            txt = w["text"]
            pos = w.get("position", "suffix")
            reply = result.get("reply", "")
            if pos == "prefix":
                result["reply"] = f"{txt}\n\n{reply}"
            elif pos == "standalone":
                result["reply"] = f"{reply}\n\n— {txt}"
            else:
                result["reply"] = f"{reply}\n\n_{txt}_"
    except Exception as e:
        logger.debug(f"inner_voice fail: {e}")

    try:
        memory_vector.remember("user", user_message or "")
        if result.get("reply"):
            memory_vector.remember("assistant", result["reply"])
    except Exception as e:
        logger.debug(f"vector remember failed: {e}")

    if decision and decision.should_plan and result.get("reply"):
        try:
            thread_memory.add_commitment(user_message or result["reply"], status="in_progress", source="executive", priority=2, meta={"mode": mode, "intent": decision.intent})
        except Exception:
            pass

    if ab_class and ab_variant and result.get("reply"):
        try:
            from core import ab_testing
            ab_trial_id = ab_testing.log_trial(ab_class, ab_variant, user_message or "", result.get("reply") or "")
            result["ab_trial_id"] = ab_trial_id
            result["ab_class"] = ab_class
        except Exception:
            pass

    try:
        import threading
        from core import knowledge_graph as _kg

        def _kg_extract():
            try:
                text = (user_message or "") + (result.get("reply", "") or "")
                _kg.extract_and_save(text)
            except Exception as e:
                logger.debug(f"Knowledge graph extraction failed: {e}")

        threading.Thread(target=_kg_extract, daemon=True).start()
    except Exception as e:
        logger.debug(f"Knowledge graph thread failed: {e}")

    if result.get("trigger_search_retry"):
        if cancel_token and cancel_token.is_cancelled:
            try:
                thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=result.get("reply", ""), actions=result.get("actions_taken", []))
            except Exception:
                pass
            return result

        messages.append({"role": "assistant", "content": response_text})
        messages.append({
            "role": "user",
            "content": (
                f"Вот подробные результаты глубокого поиска в интернете по '{result['search_query']}':\n{result['search_result']}\n\n"
                "Ответь пользователю на исходный вопрос с учётом этой инфы. Никаких ссылок-источников, кратко и по делу."
            )
        })
        try:
            response_text, engine_used = query_llm(messages, on_chunk_callback, cancel_token, max_tokens=llm_budget["max_tokens"], temperature=llm_budget["temperature"])
        except Exception as retry_err:
            logger.error(f"Search retry failed: {retry_err}")
            result = {
                "reply": f"Информацию я нашла, но осмыслить не получилось. Сырое: {result['search_result'][:300]}",
                "actions_taken": result["actions_taken"],
                "engine": engine_used,
            }
            if decision:
                result["executive"] = decision.as_dict()
            try:
                thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=result["reply"], actions=result.get("actions_taken", []))
            except Exception:
                pass
            return result

        final = parse_and_execute(response_text)
        final["actions_taken"] = result["actions_taken"] + final.get("actions_taken", [])
        final["engine"] = engine_used
        if not final.get("patch") and result.get("patch"):
            final["patch"] = result["patch"]
        final["mode"] = mode
        final["mode_reason"] = mode_info.get("reason")
        if decision:
            final["executive"] = decision.as_dict()
        try:
            thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=final.get("reply", ""), actions=final.get("actions_taken", []))
        except Exception:
            pass
        return final

    try:
        thread_memory.ingest_turn(user_message=user_message or "", assistant_reply=result.get("reply", ""), actions=result.get("actions_taken", []))
    except Exception:
        pass
    return result
