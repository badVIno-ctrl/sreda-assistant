"""
core/inner_voice.py — «шёпот в голове» Среды.

Среда не молчит и не ждёт вопроса — она вплетает наблюдения в обычные ответы.
Этот модуль решает:
1. КОГДА вплести (probability + cooldown + mood)
2. ЧТО вплести (priorities: break/cve/incident/heatmap/diary)
3. КАК встроить (префикс, постфикс, отдельной репликой)

Brain вызывает `maybe_whisper()` — получает строку (или пустую).
Если строка непустая, brain добавляет её в финальный reply.
"""
from __future__ import annotations

import logging
import random
import time
from typing import Optional

logger = logging.getLogger("inner_voice")

# Минимальный интервал между «шёпотами» (секунды)
WHISPER_COOLDOWN = 15 * 60   # 15 минут — не достаём чаще раза в 15 мин
LAST_WHISPER_TS = 0.0

# Базовая вероятность вставки
BASE_PROBABILITY = 0.35

# Положения вставки
POSITIONS = ("prefix", "suffix", "standalone")


def _allowed_now() -> bool:
    """Cooldown + quiet_mode проверки."""
    global LAST_WHISPER_TS
    now = time.time()
    if now - LAST_WHISPER_TS < WHISPER_COOLDOWN:
        return False
    try:
        from core import quiet_mode
        if quiet_mode.is_active():
            return False
    except Exception:
        pass
    return True


def _mark_used() -> None:
    global LAST_WHISPER_TS
    LAST_WHISPER_TS = time.time()


# ────────────────────────────────────────────────────────────
# Сборщики наблюдений из разных источников
# ────────────────────────────────────────────────────────────
def _from_soul() -> list[dict]:
    """Берёт наблюдения из soul.observations (high → low)."""
    try:
        from core import soul
        s = soul.get_state()
        obs = list(s.observations)
        # priority sort
        order = {"high": 0, "med": 1, "low": 2}
        obs.sort(key=lambda o: order.get(o.get("priority", "low"), 9))
        return obs[:5]
    except Exception:
        return []


def _from_break_check() -> Optional[str]:
    """Если без перерыва >2.5ч."""
    try:
        from core import soul
        if soul.should_nudge_break():
            return random.choice([
                "Кстати, ты уже почти три часа без паузы. Может пять минут?",
                "Я молчу, но смотрю — ты не отрывался от экрана уже долго.",
                "Маленькое наблюдение: чай остыл, а ты всё ещё в матрице.",
            ])
    except Exception:
        pass
    return None


def _from_cve_match() -> Optional[str]:
    """Если есть свежие CVE по нашему стеку."""
    try:
        from core import cve_stack_matcher
        hits = cve_stack_matcher.recent_matches(hours=24, limit=2)
        if hits:
            top = hits[0]
            return f"⚠️ В свежих CVE мелькнул {top.get('id', '?')} — это про {top.get('asset', '?')}, который у нас в watchlist."
    except Exception:
        pass
    return None


def _from_world_model() -> Optional[str]:
    """Открытые инциденты / горящие todo."""
    try:
        from core import world_model
        incs = world_model.list_entities(type="incident", status="open", limit=3)
        if incs:
            return f"Напомню: у нас открыто {len(incs)} инцидент(ов). Висит: «{incs[0].get('name', '?')[:60]}»."
        todos = world_model.list_entities(type="todo", status="open", limit=5)
        old = [t for t in todos if t.get("age_days", 0) > 3]
        if old:
            return f"Кстати, дело «{old[0].get('name', '?')[:60]}» висит уже {old[0].get('age_days', '?')} дней. Закрываем или откладываем?"
    except Exception:
        pass
    return None


def _from_diary() -> Optional[str]:
    """Изредка — ссылается на прошлые записи."""
    if random.random() > 0.15:
        return None
    try:
        from core import diary
        entries = diary.list_entries(limit=7)
        if len(entries) >= 3:
            d = entries[2]  # позавчера
            return f"(Я тут вчера-позавчера записала, что мы обсуждали что-то похожее — могу поднять `{d}` если надо.)"
    except Exception:
        pass
    return None


# ────────────────────────────────────────────────────────────
# Главный вход
# ────────────────────────────────────────────────────────────
def maybe_whisper(force: bool = False) -> str:
    """
    Возвращает «шёпот» или пустую строку.
    force=True — игнорирует cooldown и вероятность.
    """
    if not force and not _allowed_now():
        return ""

    # Среда настроена тихо → меньше вставок
    try:
        from core import soul
        sm = soul.get_state().self_mood
    except Exception:
        sm = "neutral"

    p = BASE_PROBABILITY
    if sm == "quiet":
        p *= 0.4
    elif sm == "playful":
        p *= 1.3

    if not force and random.random() > p:
        return ""

    # Собираем кандидатов
    candidates: list[str] = []

    brk = _from_break_check()
    if brk:
        candidates.append(brk)

    cve = _from_cve_match()
    if cve:
        candidates.append(cve)

    wm = _from_world_model()
    if wm:
        candidates.append(wm)

    diary_hint = _from_diary()
    if diary_hint:
        candidates.append(diary_hint)

    # Из soul observations — конвертим в строки
    obs = _from_soul()
    for o in obs[:2]:
        candidates.append(o.get("text", ""))

    candidates = [c for c in candidates if c]
    if not candidates:
        return ""

    chosen = random.choice(candidates)
    _mark_used()

    # Дрейним то наблюдение, что использовали (если оно из soul)
    try:
        from core import soul
        soul.drain_observation(chosen)
    except Exception:
        pass

    return chosen


def whisper_for_brain() -> dict:
    """
    Возвращает {text, position, allowed}.
    Brain сам решает, как встроить (префикс/суффикс/standalone).
    """
    text = maybe_whisper()
    if not text:
        return {"text": "", "position": "", "allowed": False}
    pos = random.choices(POSITIONS, weights=[1, 3, 1])[0]
    return {"text": text, "position": pos, "allowed": True}
