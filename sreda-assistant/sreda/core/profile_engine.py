"""
core/profile_engine.py — досье на Влада (Improvement Pack v5).

Среда непрерывно строит модель пользователя: кто он, как пишет, чем занят,
какие привычки, цели, связи. Источник — то, что у Среды уже есть: история
сообщений (core.memory), факты, эпизоды, заметки. По расписанию Среда
переосмысляет накопленное и обновляет «живой профиль» в data/profile.json.

Профиль затем подмешивается в контекст cortex → Среда отвечает и действует
«как знающий тебя человек», а не с чистого листа.

Только локальные данные самой Среды. Без внешних сервисов.
"""

from __future__ import annotations

import json
import logging
import os
import time

logger = logging.getLogger("ProfileEngine")

try:
    from config import DATA_DIR
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
PROFILE_PATH = os.path.join(DATA_DIR, "profile.json")

PROFILE_SYSTEM = (
    "Ты — аналитик, строящий досье на пользователя по сигналам его ассистента. "
    "На входе — выдержки из истории сообщений, фактов и заметок. Верни СТРОГО "
    "JSON с полями: {\"summary\":\"2-3 фразы кто это\",\"traits\":[],\"interests\":[],"
    "\"habits\":[],\"communication_style\":\"\",\"current_focus\":[],\"goals\":[],"
    "\"people\":[],\"do\":[\"что ему помогает\"],\"dont\":[\"что его раздражает\"]}. "
    "Опирайся ТОЛЬКО на данные, не выдумывай. Без текста вне JSON."
)


def _gather_signals(limit_msgs: int = 120) -> str:
    parts = []
    try:
        from core.memory import get_recent_messages, get_all_facts
        msgs = get_recent_messages(limit_msgs) or []
        for m in msgs[-limit_msgs:]:
            role = m.get("role") if isinstance(m, dict) else None
            content = (m.get("content") if isinstance(m, dict) else str(m)) or ""
            if role == "user" and content.strip():
                parts.append("U: " + content.strip()[:240])
        facts = get_all_facts() or []
        if facts:
            fct = "; ".join((f.get("text") or str(f))[:120] for f in facts[:40] if f)
            parts.append("ФАКТЫ: " + fct)
    except Exception as e:
        logger.debug(f"signals (memory) fail: {e}")
    try:
        from core.notes import list_notes
        notes = list_notes() or []
        if notes:
            parts.append("ЗАМЕТКИ: " + "; ".join((n.get("text") or "")[:120] for n in notes[:20]))
    except Exception:
        pass
    return "\n".join(parts)[:9000]


def rebuild() -> dict:
    """Пересобрать профиль из накопленных сигналов через LLM."""
    signals = _gather_signals()
    if not signals.strip():
        return {"ok": False, "error": "пока нет данных для профиля"}
    try:
        from core.council_pro import _call_groq, JUDGE_MODEL
        raw = _call_groq(
            [{"role": "system", "content": PROFILE_SYSTEM},
             {"role": "user", "content": signals}],
            model=JUDGE_MODEL, temperature=0.2, max_tokens=900)
        import re
        m = re.search(r"\{.*\}", raw, re.S)
        prof = json.loads(m.group(0)) if m else {}
    except Exception as e:
        return {"ok": False, "error": f"LLM: {e}"}
    prof["_updated"] = int(time.time())
    try:
        json.dump(prof, open(PROFILE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception as e:
        logger.debug(f"save profile fail: {e}")
    return {"ok": True, "profile": prof}


def get() -> dict:
    if os.path.exists(PROFILE_PATH):
        try:
            return json.load(open(PROFILE_PATH, encoding="utf-8"))
        except Exception:
            return {}
    return {}


def context_block(max_len: int = 700) -> str:
    """Короткий блок профиля для подмешивания в системный контекст cortex."""
    p = get()
    if not p:
        return ""
    bits = []
    if p.get("summary"):
        bits.append(p["summary"])
    if p.get("current_focus"):
        bits.append("Сейчас в фокусе: " + ", ".join(p["current_focus"][:5]))
    if p.get("do"):
        bits.append("Помогает: " + ", ".join(p["do"][:4]))
    if p.get("dont"):
        bits.append("Раздражает: " + ", ".join(p["dont"][:4]))
    text = " | ".join(bits)[:max_len]
    return f"<user_profile>\n{text}\n</user_profile>" if text else ""


def start_auto(interval_hours: int = 6):
    import threading
    def loop():
        while True:
            time.sleep(max(3600, interval_hours * 3600))
            try:
                rebuild()
            except Exception as e:
                logger.debug(f"profile auto fail: {e}")
    threading.Thread(target=loop, daemon=True, name="sreda-profile").start()
    return f"profile_engine: авто-пересборка каждые {interval_hours}ч"


if __name__ == "__main__":
    print(json.dumps(get() or {"note": "профиль ещё не построен"}, ensure_ascii=False, indent=1))
