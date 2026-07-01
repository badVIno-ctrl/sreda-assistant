"""
core/quiet_mode.py — режимы тишины, фокуса, кодовых фраз.

Влад говорит «Среда, я устал» → mute proactive + предлагает закрыть лаптоп
Влад говорит «Среда, погнали» → focus mode + структурный режим
Влад говорит «Среда, отстань» → 30 минут полный DND

Состояние держится в data/quiet_state.json (просто timestamp до когда),
проверяется через is_active() / current_mode() из proactive, inner_voice, brain.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, asdict
from typing import Optional

logger = logging.getLogger("quiet_mode")

try:
    from config import DATA_DIR
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

STATE_FILE = os.path.join(DATA_DIR, "quiet_state.json")
os.makedirs(DATA_DIR, exist_ok=True)

# Режимы:
#   focus    — Среда отвечает только по делу, без шёпотов, краткими
#   quiet    — Среда не пишет proactive, не шёпотом, только если позвали
#   dnd      — полный mute (даже не отвечает на routine, только critical)
#   tired    — мягкий, минимум, предлагает завершить
MODES = ("focus", "quiet", "dnd", "tired", "off")

# Триггерные фразы → (mode, duration_sec)
TRIGGERS: list[tuple[re.Pattern, str, int]] = [
    (re.compile(r"\b(среда[,!.\s]+)?я\s+устал", re.I),                "tired",  60 * 90),
    (re.compile(r"\bсреда[,!.\s]+погнали\b", re.I),                    "focus",  60 * 60),
    (re.compile(r"\bпогнали[,!.\s]+среда\b", re.I),                    "focus",  60 * 60),
    (re.compile(r"\bсреда[,!.\s]+отстань\b", re.I),                    "dnd",    60 * 30),
    (re.compile(r"\b(заткнись|помолчи)\b", re.I),                      "quiet",  60 * 20),
    (re.compile(r"\bне\s+мешай\b", re.I),                              "focus",  60 * 45),
    (re.compile(r"\b(тише|шёпотом|пожалуйста\s+тише)\b", re.I),         "quiet",  60 * 30),
]

# Триггеры выхода
EXIT_TRIGGERS: list[re.Pattern] = [
    re.compile(r"\b(среда[,!.\s]+)?я\s+вернулся\b", re.I),
    re.compile(r"\b(среда[,!.\s]+)?проснулась\b", re.I),
    re.compile(r"\b(отбой|режима\s+нет|выходи)\b", re.I),
]


@dataclass
class QuietState:
    mode: str = "off"
    until_ts: float = 0.0
    triggered_by: str = ""


def _load() -> QuietState:
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return QuietState(
                    mode=data.get("mode", "off"),
                    until_ts=float(data.get("until_ts", 0)),
                    triggered_by=data.get("triggered_by", ""),
                )
    except Exception as e:
        logger.debug(f"quiet load fail: {e}")
    return QuietState()


def _save(state: QuietState) -> None:
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(asdict(state), f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning(f"quiet save fail: {e}")


def _refresh(state: QuietState) -> QuietState:
    """Сбрасывает истёкший режим в off."""
    if state.mode != "off" and state.until_ts and time.time() >= state.until_ts:
        state.mode = "off"
        state.until_ts = 0.0
        state.triggered_by = "expired"
        _save(state)
    return state


# ────────────────────────────────────────────────────────────
# Public API
# ────────────────────────────────────────────────────────────
def current_mode() -> str:
    return _refresh(_load()).mode


def is_active(modes: tuple = ("quiet", "dnd", "focus", "tired")) -> bool:
    return current_mode() in modes


def is_dnd() -> bool:
    return current_mode() == "dnd"


def time_left() -> int:
    s = _refresh(_load())
    if s.mode == "off":
        return 0
    return max(0, int(s.until_ts - time.time()))


def set_mode(mode: str, duration_sec: int = 1800, triggered_by: str = "manual") -> str:
    if mode not in MODES:
        return f"unknown mode {mode}"
    state = QuietState(
        mode=mode,
        until_ts=time.time() + duration_sec if mode != "off" else 0.0,
        triggered_by=triggered_by,
    )
    _save(state)
    return f"режим {mode} на {duration_sec // 60} мин"


def clear() -> str:
    _save(QuietState())
    return "режим сброшен"


# ────────────────────────────────────────────────────────────
# Детекция кодовых фраз из текста пользователя
# ────────────────────────────────────────────────────────────
def detect_trigger(user_text: str) -> Optional[tuple[str, int, str]]:
    """Возвращает (mode, duration_sec, matched_phrase) или None."""
    if not user_text:
        return None
    for rx in EXIT_TRIGGERS:
        if rx.search(user_text):
            return ("off", 0, rx.pattern)
    for rx, mode, dur in TRIGGERS:
        if rx.search(user_text):
            return (mode, dur, rx.pattern)
    return None


def maybe_handle(user_text: str) -> Optional[str]:
    """
    Вызывается из brain до основного флоу.
    Если узнала кодовую фразу — переключает режим и возвращает короткий ответ.
    Иначе None — brain работает как обычно.
    """
    hit = detect_trigger(user_text)
    if not hit:
        return None
    mode, dur, phrase = hit
    if mode == "off":
        clear()
        return "Хорошо, я снова на связи."
    set_mode(mode, dur, triggered_by=phrase[:40])
    msgs = {
        "tired":  "Понял. Закрывай ноут, я буду тише. Захочешь — позови.",
        "focus":  "Погнали. Без отвлечений, по делу.",
        "dnd":    "Молчу 30 минут. Если совсем критично — я пробью.",
        "quiet":  "Окей, тише.",
    }
    return msgs.get(mode, f"режим {mode} включён")


# ────────────────────────────────────────────────────────────
# Стилевые рекомендации для текущего режима
# ────────────────────────────────────────────────────────────
def style_hint() -> str:
    """Возвращает короткий хинт для system prompt с учётом режима."""
    m = current_mode()
    if m == "off":
        return ""
    hints = {
        "tired": "Влад устал. Отвечай очень коротко, без юмора, мягко. Если запрос не срочный — предложи отложить.",
        "focus": "Режим фокуса. Только суть, без вводных, без шёпотов, минимум эмоций. Структура: что → как → пример.",
        "dnd":   "DND. Только если запрос критичный (security incident, опасность). Иначе откажись мягко: «я сейчас в режиме тишины».",
        "quiet": "Тише обычного. Без шёпотов и инициатив. Только по запросу.",
    }
    return hints.get(m, "")
