"""
TG Morning Brief — утреннее сообщение Среды в «Избранное».

Логика:
- В 07:00 МСК отправляется НОВОЕ сообщение: приветствие + погода
  + LLM-рекомендация как одеться. Сохраняется как «закреплённое».
- Каждый час (с TG_MORNING_UPDATE_START до TG_MORNING_UPDATE_END МСК)
  сообщение РЕДАКТИРУЕТСЯ — обновляется текущая погода и рекомендация.
- На следующий день в 07:00 — снимаем закреп со старого, создаём новое.

Состояние хранится в data/tg_morning_state.json:
{
  "date": "2026-05-29",
  "message_id": 12345,
  "city": "Moscow",
  "created_at": 1716895200,
  "last_updated": 1716898800
}
"""
import os
import json
import time
import logging
import threading
from datetime import datetime, timedelta
from typing import Optional
from config import (
    DATA_DIR, USER_NAME, ASSISTANT_NAME,
    TG_MORNING_ENABLED, TG_MORNING_TIME, TG_MORNING_TZ,
    TG_MORNING_UPDATE_START, TG_MORNING_UPDATE_END, TG_MORNING_CITY,
    TG_CONTROL_CHAT,
)

logger = logging.getLogger("TGMorning")

STATE_PATH = os.path.join(DATA_DIR, "tg_morning_state.json")


def _load_state() -> dict:
    if not os.path.exists(STATE_PATH):
        return {}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(state: dict):
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"save morning state: {e}")


# ────────────────────────────────────────────────────────────
# Tz helpers — Москва без зависимостей кроме zoneinfo (Py>=3.9)
# ────────────────────────────────────────────────────────────
def _now_msk() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(TG_MORNING_TZ))
    except Exception:
        # Грубый fallback +3 от UTC
        return datetime.utcnow() + timedelta(hours=3)


def _today_msk_str() -> str:
    return _now_msk().strftime("%Y-%m-%d")


# ────────────────────────────────────────────────────────────
# Контент: погода + рекомендация
# ────────────────────────────────────────────────────────────
def _build_brief(is_initial: bool = False) -> str:
    from core.weather import get_weather, get_weather_detailed
    from core.llm_router import query_llm

    city = TG_MORNING_CITY
    short = get_weather(city)
    detail = get_weather_detailed(city)
    now_msk = _now_msk()

    if is_initial:
        greeting = f"Доброе утро, {USER_NAME}! ☀️"
    else:
        hour = now_msk.hour
        if 5 <= hour < 12:
            greeting = f"Доброе утро, {USER_NAME}!"
        elif 12 <= hour < 17:
            greeting = f"Привет, {USER_NAME} ☕"
        elif 17 <= hour < 22:
            greeting = f"Добрый вечер, {USER_NAME} 🌆"
        else:
            greeting = f"Ночь на дворе, {USER_NAME} 🌙"

    # Просим LLM коротко порекомендовать одежду
    rec_prompt = f"""Сегодня в городе {city}: {short}.
Краткая сводка: {detail[:500]}

Дай КРАТКО (3-5 строк) рекомендацию что надеть, что взять с собой
(зонт/очки/перчатки), и одно практическое замечание про день.
Без воды, по делу. Тон — дружеский."""

    try:
        recommendation = query_llm(rec_prompt, temperature=0.5, max_tokens=200)
    except Exception as e:
        logger.warning(f"LLM rec failed: {e}")
        recommendation = "(не получилось сгенерить рекомендацию)"

    updated_at = now_msk.strftime("%H:%M")

    return f"""{greeting}

🌍 **{city}**
{short}

{recommendation.strip()}

—
🔄 Обновлено: {updated_at} МСК
🤖 Среда • /live"""


# ────────────────────────────────────────────────────────────
# Действия
# ────────────────────────────────────────────────────────────
def send_morning_brief_now() -> str:
    """Отправляет новое утреннее сообщение и закрепляет."""
    from core.tg_control import send_to_saved
    text = _build_brief(is_initial=True)
    try:
        msg_id = send_to_saved(text, pin=True)
        if not msg_id:
            return "Не удалось отправить (нет msg_id)."
        state = {
            "date": _today_msk_str(),
            "message_id": msg_id,
            "city": TG_MORNING_CITY,
            "created_at": int(time.time()),
            "last_updated": int(time.time()),
        }
        _save_state(state)
        logger.info(f"☀️ Morning brief отправлен (id={msg_id})")
        return f"✅ Утреннее сообщение отправлено и закреплено (id={msg_id})"
    except Exception as e:
        logger.exception("send_morning_brief")
        return f"❌ Ошибка: {e}"


def update_morning_brief() -> str:
    """Редактирует текущее закреплённое сообщение со свежими данными."""
    from core.tg_control import edit_in_saved
    state = _load_state()
    if not state or state.get("date") != _today_msk_str():
        # Сегодня ещё нет — отправляем заново
        return send_morning_brief_now()
    msg_id = state.get("message_id")
    if not msg_id:
        return send_morning_brief_now()
    text = _build_brief(is_initial=False)
    try:
        ok = edit_in_saved(msg_id, text)
        if ok:
            state["last_updated"] = int(time.time())
            _save_state(state)
            logger.info(f"🔄 Morning brief обновлён (id={msg_id})")
            return f"✅ Обновлено сообщение id={msg_id}"
        return "⚠️ Редактирование не удалось — пробую отправить новое"
    except Exception as e:
        logger.warning(f"edit failed, sending fresh: {e}")
        return send_morning_brief_now()


# ────────────────────────────────────────────────────────────
# Scheduler — фоновый поток без внешних зависимостей
# ────────────────────────────────────────────────────────────
_running = False
_thread: Optional[threading.Thread] = None


def _scheduler_loop():
    global _running
    last_send_date = None
    last_update_hour = None
    logger.info(f"TG morning scheduler started "
                f"(send @ {TG_MORNING_TIME} {TG_MORNING_TZ}, "
                f"updates {TG_MORNING_UPDATE_START}-{TG_MORNING_UPDATE_END})")

    target_h, target_m = [int(x) for x in TG_MORNING_TIME.split(":")]

    while _running:
        try:
            now = _now_msk()
            today_str = now.strftime("%Y-%m-%d")

            # 1. Первая утренняя отправка
            if (now.hour, now.minute) >= (target_h, target_m) and last_send_date != today_str:
                # Также проверим что сегодня ещё не отправляли (после рестарта)
                state = _load_state()
                if state.get("date") != today_str:
                    send_morning_brief_now()
                last_send_date = today_str
                last_update_hour = now.hour

            # 2. Ежечасное обновление в окне
            elif (TG_MORNING_UPDATE_START <= now.hour <= TG_MORNING_UPDATE_END
                  and now.minute < 5
                  and last_update_hour != now.hour):
                state = _load_state()
                if state.get("date") == today_str:
                    update_morning_brief()
                last_update_hour = now.hour

        except Exception as e:
            logger.exception(f"scheduler tick: {e}")

        time.sleep(60)


def start_morning():
    global _running, _thread
    if not TG_MORNING_ENABLED:
        return "TG morning выключен."
    if _running:
        return "TG morning уже запущен."
    _running = True
    _thread = threading.Thread(target=_scheduler_loop, daemon=True, name="TGMorning")
    _thread.start()
    return "✅ Утренний планировщик запущен"


def stop_morning():
    global _running
    _running = False
    return "TG morning остановлен."
