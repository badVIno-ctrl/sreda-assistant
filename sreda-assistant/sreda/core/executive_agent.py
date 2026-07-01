"""
Executive Agent — compact top layer over existing brain/memory.

Purpose:
- classify request intent,
- pick operating mode,
- capture planning/verify hints,
- surface commitments / open loops / risk budget,
- keep the orchestration logic outside of brain.py.

This module is intentionally small and dependency-light.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict
from typing import Any

from core import cognitive_budget, thread_memory

FAST_PATTERNS = {
    "ack": r"^(ок|окей|понял|поняла|ясно|спасибо|thanks|thx)\b",
    "greet": r"^(привет|hello|hi|hey|йо|здравствуй)\b",
}

PLAN_HINTS = (
    "сначала", "потом", "затем", "после", "далее", "и потом", "и затем",
    "сделай", "план", "по шагам", "поэтапно", "разбей", "собери", "подготовь",
)
RISK_HINTS = (
    "удали", "удалить", "rm -rf", "перезапиши", "отправь", "публикуй", "оплати",
    "запусти", "скопируй", "измени", "замени", "закрой", "подтверди",
)
VERIFY_HINTS = (
    "проверь", "verify", "проверка", "сверь", "валидац", "не сломал", "ошибка",
    "тест", "тесты", "лог", "rollback", "откат", "используй", "сравни", "confirm",
)
ACTION_WORDS = (
    "сделай", "создай", "запусти", "открой", "закрой", "найди", "сохрани", "напомни",
    "напиши", "собери", "извлеки", "обнови", "прочитай", "почини", "исправь",
    "подключи", "отправь", "запланируй", "проверь", "вытащи", "составь", "проанализируй",
)


@dataclass
class ExecutiveDecision:
    mode: str
    intent: str
    confidence: float
    should_plan: bool
    should_verify: bool
    should_delegate: bool
    should_ask_confirmation: bool
    risk_level: str
    time_budget: str
    context_budget: str
    next_step: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)



def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()



def _has_any(text: str, phrases: tuple[str, ...]) -> bool:
    return any(p in text for p in phrases)



def _is_fast(text: str) -> bool:
    t = _normalize(text)
    if not t:
        return True
    return bool(re.match(FAST_PATTERNS["ack"], t) or re.match(FAST_PATTERNS["greet"], t)) or len(t) <= 18



def _infer_intent(text: str) -> str:
    t = _normalize(text)
    if not t:
        return "empty"
    if _has_any(t, ("план", "по шагам", "разбей", "сначала", "потом")):
        return "plan"
    if _has_any(t, ("напомни", "запланируй", "когда", "через", "завтра")):
        return "schedule"
    if _has_any(t, ("найди", "поиск", "интернет", "исследуй", "research")):
        return "research"
    if _has_any(t, ("файл", "папк", "документ", "таблиц", "заметк")):
        return "file"
    if _has_any(t, ("браузер", "сайт", "страниц", "форма", "войти", "зайди")):
        return "browser"
    if _has_any(t, ("почт", "email", "письм", "gmail")):
        return "mail"
    if _has_any(t, ("телефон", "android", "adb", "termux")):
        return "phone"
    if _has_any(t, ("код", "скрипт", "функци", "debug", "ошибк", "traceback")):
        return "code"
    if _has_any(t, ("security", "cve", "ioc", "yara", "sigma", "pentest", "пентест", "форенз")):
        return "security"
    if _has_any(t, ("напиши", "сделай", "создай", "запусти", "исправь", "построй")):
        return "action"
    return "answer"



def decide(user_message: str, recent_messages: list[dict] | None = None) -> ExecutiveDecision:
    text = _normalize(user_message)
    mode_info = cognitive_budget.detect_mode(user_message or "", history=recent_messages)
    mode = mode_info.get("mode", "normal")
    intent = _infer_intent(user_message)

    should_plan = mode == "planner" or intent in {"plan", "schedule", "research", "code", "security", "browser"}
    should_verify = _has_any(text, VERIFY_HINTS) or intent in {"action", "code", "security", "browser", "file", "mail", "phone"}
    should_delegate = intent in {"browser", "mail", "phone", "file", "security"} and len(text) > 40
    should_ask_confirmation = _has_any(text, RISK_HINTS) or should_delegate and intent in {"mail", "phone"}

    risk_score = 0
    if should_ask_confirmation:
        risk_score += 2
    if should_verify:
        risk_score += 1
    if should_plan:
        risk_score += 1
    if mode == "deep":
        risk_score += 1

    if risk_score >= 4:
        risk_level = "high"
    elif risk_score >= 2:
        risk_level = "medium"
    else:
        risk_level = "low"

    if mode == "fast":
        time_budget = "short"
        context_budget = "tiny"
    elif mode == "planner":
        time_budget = "extended"
        context_budget = "large"
    elif mode == "deep":
        time_budget = "medium"
        context_budget = "large"
    else:
        time_budget = "medium"
        context_budget = "medium"

    if intent in {"browser", "mail", "phone", "file"} and should_delegate:
        next_step = f"delegate:{intent}"
        reason = f"Intent={intent}, needs tool execution"
    elif should_plan:
        next_step = "plan"
        reason = f"Intent={intent}, multi-step or complex request"
    elif should_verify:
        next_step = "verify"
        reason = "Verification requested or risky action detected"
    else:
        next_step = "answer"
        reason = f"Intent={intent}, direct answer is enough"

    if thread_memory.commitment_digest(limit=3):
        should_plan = should_plan or intent in {"plan", "schedule"}

    return ExecutiveDecision(
        mode=mode,
        intent=intent,
        confidence=float(mode_info.get("confidence", 0.5)),
        should_plan=should_plan,
        should_verify=should_verify,
        should_delegate=should_delegate,
        should_ask_confirmation=should_ask_confirmation,
        risk_level=risk_level,
        time_budget=time_budget,
        context_budget=context_budget,
        next_step=next_step,
        reason=reason,
    )



def context_block(user_message: str, recent_messages: list[dict] | None = None) -> str:
    decision = decide(user_message, recent_messages)
    thread = thread_memory.digest(max_chars=700)
    commit = thread_memory.commitment_digest(limit=5)
    payload = {
        "decision": decision.as_dict(),
        "thread": thread,
        "commitments": commit,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)



def policy_hint(user_message: str, recent_messages: list[dict] | None = None) -> str:
    decision = decide(user_message, recent_messages)
    pieces = [
        f"Executive mode: {decision.mode}",
        f"Intent: {decision.intent}",
        f"Risk: {decision.risk_level}",
        f"Next: {decision.next_step}",
    ]
    if decision.should_plan:
        pieces.append("Дроби цель на шаги и не делай вид, что всё можно решить одним ответом.")
    if decision.should_verify:
        pieces.append("После действия проверь результат и исправь, если надо.")
    if decision.should_ask_confirmation:
        pieces.append("Перед опасным действием запроси подтверждение.")
    if decision.should_delegate:
        pieces.append("Используй специализированный инструмент вместо текстового ответа.")
    return "\n".join(pieces)
