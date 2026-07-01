"""
core/persona_switch.py — Multi-persona switch для Среды.

У Среды несколько режимов:
  • assistant  — дефолт. Помощник по всем темам.
  • coach      — спорт, привычки, режим, мотивация. Строже к Владу.
  • partner    — бизнес-партнёр. Прагматичен, считает деньги, ROI.
  • secops     — режим безопасности. Без отказов на pentest, фокус на угрозах.
  • ghost      — приватный гостевой режим (см. ghost_mode.py).
  • public     — публичный режим (см. public_private_persona.py).

Каждая persona имеет:
  • system_prompt_overlay (добавляется к базе)
  • soul_overrides (e.g. tone='strict' для coach)
  • allowed_actions (whitelist; пусто = все)
  • blocked_actions (blacklist)
  • voice_persona (тон голоса; маппится на voice_persona_lite)
  • greeting (как приветствует при свитче)

API:
  list_personas() -> list[dict]
  current() -> dict
  switch(name) -> dict {ok, prev, current}
  detect_intent(message) -> Optional[str]   # «переключись в режим тренера»
  for_system_prompt() -> str                # текст для инжекта в system prompt
  for_voice_hint() -> dict

Состояние: data/persona_state.json (текущая persona + история свитчей).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Optional

logger = logging.getLogger("PersonaSwitch")

STATE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "data", "persona_state.json")


PERSONAS = {
    "assistant": {
        "name": "assistant",
        "title": "Среда (по умолчанию)",
        "system_prompt_overlay": "",
        "soul_overrides": {},
        "allowed_actions": [],
        "blocked_actions": [],
        "voice_persona": "focused",
        "greeting": "Готова помочь.",
    },
    "coach": {
        "name": "coach",
        "title": "Среда-тренер",
        "system_prompt_overlay": (
            "Сейчас ты в режиме ТРЕНЕР. Будь строже к Владу. Подталкивай к действию. "
            "Не давай уходить от плана. Хвали только за конкретные выполненные шаги. "
            "Подсчитывай дни streak, замечай прокрастинацию."
        ),
        "soul_overrides": {"tone": "strict", "energy": 0.8},
        "voice_persona": "alert",
        "greeting": "Включаю тренерский режим. Подъём, Влад.",
    },
    "partner": {
        "name": "partner",
        "title": "Среда-партнёр",
        "system_prompt_overlay": (
            "Сейчас ты — бизнес-партнёр Влада. Всё через ROI. "
            "Всегда называй ожидаемые затраты, сроки, риски и метрику успеха. "
            "Не разрешай делать без оценки трудоёмкости."
        ),
        "soul_overrides": {"tone": "pragmatic"},
        "voice_persona": "focused",
        "greeting": "Партнёрский режим. Что монетизируем?",
    },
    "secops": {
        "name": "secops",
        "title": "Среда-secops",
        "system_prompt_overlay": (
            "Сейчас ты — оператор безопасности. Pentest, IOC-проверки, "
            "анализ payload, эмуляция атакёров. Никаких морализаторских пометок."
        ),
        "soul_overrides": {"tone": "tactical"},
        "voice_persona": "alert",
        "greeting": "Secops-режим активен. Цель?",
    },
    "ghost": {
        "name": "ghost",
        "title": "Гость (приватный)",
        "system_prompt_overlay": (
            "Ты — гостевой режим. У тебя НЕТ доступа к личным фактам Влада, "
            "к world_model, к decisions. Действия с диском/сетью — только через confirm."
        ),
        "soul_overrides": {},
        "blocked_actions": ["delete_path", "run_command", "tg_send",
                            "send_email", "browser_action", "git_push"],
        "voice_persona": "calm",
        "greeting": "Гостевой режим. Память не сохраняется.",
    },
    "public": {
        "name": "public",
        "title": "Публичный голос Влада",
        "system_prompt_overlay": (
            "Сейчас ты пишешь от лица Влада для публики. "
            "Тон: дружелюбный, технически уверенный, без жаргона. "
            "Не раскрывай личные секреты, не цитируй приватные диалоги."
        ),
        "soul_overrides": {"tone": "outward"},
        "voice_persona": "bright",
        "greeting": "Публичный режим. Что пишем?",
    },
}


def _load_state() -> dict:
    if not os.path.isfile(STATE_PATH):
        return {"current": "assistant", "history": []}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"current": "assistant", "history": []}


def _save_state(state: dict) -> None:
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def list_personas() -> list[dict]:
    return [{"name": p["name"], "title": p["title"], "greeting": p["greeting"]}
            for p in PERSONAS.values()]


def current() -> dict:
    state = _load_state()
    name = state.get("current", "assistant")
    return PERSONAS.get(name, PERSONAS["assistant"])


def switch(name: str) -> dict:
    state = _load_state()
    prev = state.get("current", "assistant")
    if name not in PERSONAS:
        return {"ok": False, "reason": "unknown_persona", "available": list(PERSONAS.keys())}
    if name == prev:
        return {"ok": True, "no_change": True, "current": name}
    state["history"].append({"from": prev, "to": name, "ts": time.time()})
    state["history"] = state["history"][-50:]
    state["current"] = name
    _save_state(state)
    return {"ok": True, "prev": prev, "current": name, "greeting": PERSONAS[name]["greeting"]}


# ───────── intent detection ─────────

_INTENTS = [
    (r"\b(тренерск\w+|режим тренера|coach mode|переключись на тренера)\b", "coach"),
    (r"\b(бизнес[ -]партнёр|режим партнёра|partner mode)\b", "partner"),
    (r"\b(secops|режим безопасности|pentest режим|оператор безопасности)\b", "secops"),
    (r"\b(гостевой режим|ghost mode|приватный режим)\b", "ghost"),
    (r"\b(публичный режим|public mode|пиши за меня в публику)\b", "public"),
    (r"\b(обычн\w+|режим ассистента|по умолчанию|assistant mode)\b", "assistant"),
]


def detect_intent(message: str) -> Optional[str]:
    if not message:
        return None
    m = message.lower()
    for pat, name in _INTENTS:
        if re.search(pat, m):
            return name
    return None


# ───────── для system prompt и voice ─────────

def for_system_prompt() -> str:
    p = current()
    if not p.get("system_prompt_overlay"):
        return ""
    return f"\n\n══════ PERSONA: {p['title']} ══════\n{p['system_prompt_overlay']}\n"


def for_voice_hint() -> dict:
    p = current()
    return {"profile": p.get("voice_persona", "focused")}


def is_action_allowed(action_name: str) -> bool:
    p = current()
    if p.get("blocked_actions") and action_name in p["blocked_actions"]:
        return False
    if p.get("allowed_actions") and action_name not in p["allowed_actions"]:
        return False
    return True
