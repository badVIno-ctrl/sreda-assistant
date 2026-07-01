"""
Compact cognitive budget for Sreda.

This module keeps the agent light:
- classifies request depth,
- compresses recent dialogue into a short working set,
- produces a status snapshot for tools and prompts,
- avoids heavy dependencies.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable

FAST_GREETINGS = {
    "привет", "привет среда", "среда привет", "эй среда", "среда", "ты тут", "ты здесь",
    "hello", "hi", "hey", "yo", "good morning", "good evening",
}
FAST_MARKERS = {
    "спасибо", "понял", "поняла", "ок", "окей", "ясно", "кратко", "коротко", "brief",
}
DEEP_MARKERS = {
    "анализ", "объясни", "разбери", "сравни", "подробно", "глубоко", "research",
    "почему", "как лучше", "оптимизируй", "план", "стратег", "архитектур",
}
PLANNER_MARKERS = {
    "потом", "затем", "после этого", "сначала", "далее", "и отправь", "и сохрани",
    "и напиши", "и сделай", "и проверь", "сделай и", "собери и", "research и",
}
SECURITY_MARKERS = {
    "cve", "уязвим", "эксплойт", "poc", "pentest", "пентест", "ioc", "yara", "sigma",
    "malware", "rce", "ssrf", "xss", "lfi", "forensics", "reverse shell", "nmap",
}
CODE_MARKERS = {
    "```", "def ", "class ", "import ", "function", "traceback", "stack trace", ".py", ".ts",
}


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def first_sentence(text: str, limit: int = 180) -> str:
    text = normalize_text(text)
    if not text:
        return ""
    m = re.search(r"^(.+?[.!?…])(?:\s|$)", text)
    candidate = m.group(1) if m else text
    return truncate(candidate, limit)


def truncate(text: str, limit: int = 240) -> str:
    text = normalize_text(text)
    if len(text) <= limit:
        return text
    if limit < 24:
        return text[:limit]
    head = limit // 2 - 3
    tail = limit - head - 3
    return f"{text[:head].rstrip()}…{text[-tail:].lstrip()}"


def compact_history(messages: list[dict] | None, max_turns: int = 6, max_chars: int = 900) -> str:
    if not messages:
        return ""
    items = messages[-max_turns:]
    lines: list[str] = []
    for msg in items:
        role = (msg.get("role") or "?").lower()
        content = msg.get("content", "")
        if isinstance(content, list):
            text_parts = []
            for part in content:
                if isinstance(part, dict):
                    if part.get("type") == "text":
                        text_parts.append(part.get("text", ""))
                    elif part.get("type") in ("image_url", "image"):
                        text_parts.append("[image]")
            content = " ".join(text_parts)
        content = truncate(str(content), 220)
        if content:
            tag = "Влад" if role == "user" else "Среда" if role == "assistant" else role
            lines.append(f"- {tag}: {content}")
    return truncate("\n".join(lines), max_chars)


def detect_mode(user_message: str, history: list[dict] | None = None) -> dict:
    text = normalize_text(user_message).lower()
    if not text:
        return {"mode": "normal", "reason": "empty", "confidence": 0.2}

    if text in FAST_GREETINGS:
        return {"mode": "fast", "reason": "greeting", "confidence": 0.99}

    if len(text) <= 24 and any(m in text for m in FAST_MARKERS):
        return {"mode": "fast", "reason": "acknowledgement", "confidence": 0.85}

    has_code = any(m in text for m in CODE_MARKERS)
    has_security = any(m in text for m in SECURITY_MARKERS)
    has_deep = any(m in text for m in DEEP_MARKERS)
    has_plan = any(m in text for m in PLANNER_MARKERS)
    chain_markers = sum(text.count(k) for k in (" и ", " потом ", " затем ", " после ", ";"))
    long_request = len(text) >= 120

    if has_plan and (chain_markers >= 1 or long_request):
        return {"mode": "planner", "reason": "multi_step_request", "confidence": 0.88}

    if has_security or has_code:
        return {"mode": "deep", "reason": "technical_or_security", "confidence": 0.9}

    if has_deep or long_request:
        return {"mode": "deep", "reason": "long_or_complex", "confidence": 0.72}

    if len(text) <= 60 and (text.endswith("?") or text.startswith(("что", "как", "где", "когда", "почему"))):
        return {"mode": "normal", "reason": "short_question", "confidence": 0.65}

    if history and len(history) >= 8:
        recent_user = sum(1 for msg in history[-8:] if msg.get("role") == "user")
        if recent_user >= 4 and long_request:
            return {"mode": "deep", "reason": "busy_thread", "confidence": 0.6}

    return {"mode": "normal", "reason": "default", "confidence": 0.5}


def summarize_facts(facts: dict | None, max_items: int = 6, max_chars: int = 500) -> str:
    if not facts:
        return ""
    keys = list(facts.keys())[:max_items]
    lines = []
    for key in keys:
        value = truncate(str(facts.get(key, "")), 120)
        if value:
            lines.append(f"- {key}: {value}")
    return truncate("\n".join(lines), max_chars)


def summarize_patterns(patterns: list[dict] | None, max_items: int = 4, max_chars: int = 420) -> str:
    if not patterns:
        return ""
    lines = []
    for p in patterns[:max_items]:
        desc = truncate(str(p.get("description", "")), 140)
        conf = p.get("confidence", 0)
        if desc:
            lines.append(f"- {desc} (уверенность {int(conf * 100)}%)")
    return truncate("\n".join(lines), max_chars)


def summarize_lessons(lessons: list[dict] | None, max_items: int = 4, max_chars: int = 420) -> str:
    if not lessons:
        return ""
    lines = []
    for lesson in lessons[:max_items]:
        situation = truncate(str(lesson.get("situation", "")), 120)
        fix = truncate(str(lesson.get("fix", "")), 120)
        if situation or fix:
            lines.append(f"- {situation} → {fix}")
    return truncate("\n".join(lines), max_chars)


def build_working_set(
    user_message: str,
    recent_messages: list[dict] | None = None,
    facts: dict | None = None,
    patterns: list[dict] | None = None,
    lessons: list[dict] | None = None,
    system_state: str = "",
    time_context: str = "",
    vector_recall: str = "",
    recent_lessons_text: str = "",
    max_chars: int = 2400,
) -> str:
    mode = detect_mode(user_message, history=recent_messages)
    focus = first_sentence(user_message, limit=220) or truncate(user_message, 220)

    parts = [
        "════════ ТЕКУЩИЙ БЮДЖЕТ МЫШЛЕНИЯ ════════",
        f"Режим: {mode['mode']} ({mode['reason']})",
        f"Фокус: {focus or '(нет явного фокуса)'}",
    ]
    if system_state:
        parts.append(f"Состояние ПК: {truncate(system_state, 240)}")
    if time_context:
        parts.append(f"Время: {truncate(time_context, 120)}")

    facts_block = summarize_facts(facts)
    if facts_block:
        parts.append("Факты:")
        parts.append(facts_block)

    patterns_block = summarize_patterns(patterns)
    if patterns_block:
        parts.append("Паттерны:")
        parts.append(patterns_block)

    lessons_block = summarize_lessons(lessons)
    if lessons_block:
        parts.append("Уроки:")
        parts.append(lessons_block)

    if vector_recall:
        parts.append("Релевантные эпизоды:")
        parts.append(truncate(vector_recall, 700))

    if recent_lessons_text:
        parts.append("Недавние рефлексии:")
        parts.append(truncate(recent_lessons_text, 700))

    history_block = compact_history(recent_messages, max_turns=6, max_chars=900)
    if history_block:
        parts.append("Последний диалог:")
        parts.append(history_block)

    if mode["mode"] == "fast":
        parts.append("Стиль: отвечай кратко, без лишних пояснений, один абзац максимум.")
    elif mode["mode"] == "planner":
        parts.append("Стиль: сначала подумай цепочку шагов, затем отвечай структурно.")
    elif mode["mode"] == "deep":
        parts.append("Стиль: думай глубже, но не расплывайся; отвечай по существу.")
    else:
        parts.append("Стиль: отвечай естественно, с нормальной глубиной и без воды.")

    text = "\n".join(parts)
    return truncate(text, max_chars)


def status_snapshot(
    user_message: str = "",
    recent_messages: list[dict] | None = None,
    facts: dict | None = None,
    patterns: list[dict] | None = None,
    lessons: list[dict] | None = None,
) -> dict:
    mode = detect_mode(user_message, history=recent_messages)
    snapshot = {
        "mode": mode["mode"],
        "reason": mode["reason"],
        "confidence": mode["confidence"],
        "focus": first_sentence(user_message, limit=180),
        "recent_turns": len(recent_messages or []),
        "facts_count": len(facts or {}),
        "patterns_count": len(patterns or []),
        "lessons_count": len(lessons or []),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        from core import memory_vector
        snapshot["memory"] = memory_vector.stats()
    except Exception:
        snapshot["memory"] = {"available": False}
    try:
        from core import learning
        snapshot["feedback"] = learning.feedback_stats()
    except Exception:
        snapshot["feedback"] = {}
    return snapshot
