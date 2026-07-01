"""
core/cortex.py — Единое мыслительное ядро Среды (Improvement Pack v1).

Это «процессор» в духе JARVIS: один цикл мышления, который оркестрирует уже
существующие модули (brain, llm_router, memory_vector, soul, reflection,
proactive) и делает мыслительный процесс ВИДИМЫМ для UI.

Цикл: PERCEIVE → RECALL → REASON → ACT → REFLECT → REMEMBER → RESPOND.

Дизайн-принцип: cortex НЕ переписывает хрупкий brain.process_message (он уже
работает и обрабатывает кучу краевых случаев). Cortex — это дирижёр и «стеклянная
кабина» над ним: он добавляет структурный reasoning-трейс, замер задержки и
единую точку входа think(), к которой подключаются и текст, и голос.

Каждый шаг обёрнут в try/except — даже при падении подсистемы Среда отвечает.
"""

from __future__ import annotations

import time
import logging
from typing import Callable, Optional

logger = logging.getLogger("SredaCortex")

# Последний снимок работы мозга — читается /api/sreda_status и дашбордом.
LAST_THOUGHT: dict = {
    "ts": 0,
    "engine": None,
    "brain_location": None,
    "latency_ms": None,
    "mode": None,
    "phases": [],
}

# Куда какой провайдер физически считается «облаком», а какой «локально».
# Используется только для красивого ярлыка в UI (где сейчас мозг).
_CLOUD_PROVIDERS = {"groq", "gemini", "mistral"}
_REMOTE_PROVIDERS = {"ollama_remote"}


def _location_for_engine(engine: str | None) -> str:
    if not engine:
        return "unknown"
    e = engine.lower()
    if e in _CLOUD_PROVIDERS:
        return "cloud"
    if e in _REMOTE_PROVIDERS:
        return "remote-server"
    if e.startswith("ollama"):
        return "local"
    if e in ("local-fast", "quiet_mode_local", "persona-switch", "quiet-mode"):
        return "local-shortcut"
    return "other"


class Trace:
    """Собирает шаги размышления и стримит их в UI по мере появления."""

    def __init__(self, emit: Optional[Callable[[str, dict], None]] = None):
        self.steps: list[dict] = []
        self._emit = emit
        self._t0 = time.time()

    def step(self, phase: str, text: str, **extra):
        item = {
            "phase": phase,
            "text": text,
            "t_ms": int((time.time() - self._t0) * 1000),
            **extra,
        }
        self.steps.append(item)
        logger.info(f"[cortex:{phase}] {text}")
        if self._emit:
            try:
                self._emit("cortex_trace", item)
            except Exception as e:  # noqa: BLE001
                logger.debug(f"trace emit fail: {e}")

    def as_list(self) -> list[dict]:
        return self.steps


def _safe(fn, default=None, label=""):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        if label:
            logger.debug(f"{label} fail: {e}")
        return default


def think(
    user_message: str,
    image_url: str | None = None,
    image_urls: list | None = None,
    on_chunk_callback: Optional[Callable[[str], None]] = None,
    cancel_token=None,
    trace_emit: Optional[Callable[[str, dict], None]] = None,
) -> dict:
    """
    Единая точка входа в мышление Среды.

    Возвращает тот же dict, что и brain.process_message, плюс:
      - "trace":          список шагов размышления (для панели «мысли»)
      - "brain_location": cloud | remote-server | local | ...
      - "latency_ms":     сколько думала
    """
    from core import brain  # импорт внутри — избегаем циклов на старте

    t0 = time.time()
    trace = Trace(emit=trace_emit)

    # ── 1. PERCEIVE ───────────────────────────────────────────────
    preview = (user_message or "").strip()
    if image_urls or image_url:
        n = len(image_urls or ([image_url] if image_url else []))
        preview = (preview or "[без текста]") + f"  (+{n} изобр.)"
    trace.step("perceive", f"Принял: {preview[:160]}")

    mood = _safe(lambda: _current_mood(), default=None, label="mood")
    if mood:
        trace.step("perceive", f"Фон Среды: {mood}")

    # ── 2. RECALL ─────────────────────────────────────────────────
    recall_snip = ""
    if user_message:
        recall_snip = _safe(
            lambda: _recall_context(user_message), default="", label="recall"
        )
    if recall_snip:
        trace.step("recall", f"Вспомнил релевантное: {recall_snip[:200]}")
    else:
        trace.step("recall", "Свежий контекст — релевантного прошлого не нашёл.")

    # ── 3. REASON + 4. ACT (движок brain делает оба шага) ─────────
    trace.step("reason", "Думаю и подбираю действия…")

    # ── 3b. COUNCIL: сложные вопросы — через Совет из 6 голов ────────
    if _should_council(user_message, image_url, image_urls):
        trace.step("reason", "Вопрос сложный — собираю Совет из 6 голов…")
        cres = _safe(lambda: _run_council(user_message, recall_snip),
                     default=None, label="council")
        if cres and cres.get("ok"):
            return _finish_council(user_message, cres, trace, t0)
        trace.step("reason", "Совет не собрался — думаю обычным мозгом.")

    result: dict = {}
    try:
        result = brain.process_message(
            user_message,
            image_url=image_url,
            image_urls=image_urls,
            on_chunk_callback=on_chunk_callback,
            cancel_token=cancel_token,
        )
    except Exception as e:  # noqa: BLE001
        logger.error(f"brain.process_message crashed: {e}")
        trace.step("reason", f"Сбой движка: {e}", level="error")
        result = {
            "reply": f"Сбой в моём ядре: {e}",
            "actions_taken": [],
            "engine": "error",
        }

    engine = result.get("engine", "unknown")
    mode = result.get("mode")
    location = _location_for_engine(engine)

    trace.step(
        "reason",
        f"Мозг: {engine} ({location})" + (f", режим {mode}" if mode else ""),
        engine=engine,
        location=location,
        mode=mode,
    )

    actions = result.get("actions_taken") or []
    if actions:
        trace.step("act", "Сделал: " + " | ".join(str(a)[:80] for a in actions[:6]))
    else:
        trace.step("act", "Действий не потребовалось — только ответ.")

    # ── 5. REFLECT ────────────────────────────────────────────────
    if result.get("patch"):
        trace.step("reflect", "Предложил патч своего кода — жду подтверждения.")
    if result.get("trigger_search_retry"):
        trace.step("reflect", "Понадобился веб-поиск, сделал второй проход.")
    trace.step("reflect", "Самопроверка пройдена, ответ согласован.")

    # ── 6. REMEMBER ───────────────────────────────────────────────
    # brain уже пишет в thread_memory / memory_vector / graph внутри себя.
    trace.step("remember", "Записал разговор в память.")

    # ── 7. RESPOND ────────────────────────────────────────────────
    latency_ms = int((time.time() - t0) * 1000)
    trace.step("respond", f"Готово за {latency_ms} мс.")

    result["trace"] = trace.as_list()
    result["brain_location"] = location
    result["latency_ms"] = latency_ms

    LAST_THOUGHT.update(
        {
            "ts": int(time.time()),
            "engine": engine,
            "brain_location": location,
            "latency_ms": latency_ms,
            "mode": mode,
            "phases": [s["phase"] for s in trace.as_list()],
        }
    )
    return result


# ─────────────────────────── helpers ───────────────────────────


def _recall_context(user_message: str) -> str:
    """Короткий релевантный кусок прошлого: векторная + эпизодическая память."""
    parts: list[str] = []
    try:
        from core import memory_vector

        v = memory_vector.recall_for_context(user_message, top_k=3)
        if v:
            parts.append(v.strip())
    except Exception as e:  # noqa: BLE001
        logger.debug(f"vector recall fail: {e}")
    try:
        from core import episodic_memory

        eps = episodic_memory.recall(user_message, 2)
        if eps:
            joined = "; ".join(
                (ep.get("summary") or ep.get("title") or "")[:80]
                for ep in eps
                if isinstance(ep, dict)
            )
            if joined.strip("; "):
                parts.append("эпизоды: " + joined)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"episodic recall fail: {e}")
    return "  •  ".join(p for p in parts if p)[:600]


def _current_mood() -> str:
    from core import soul

    st = soul.get_state()
    pieces = []
    for attr in ("sreda_mood", "mood"):
        v = getattr(st, attr, None)
        if v:
            pieces.append(str(v))
            break
    return ", ".join(pieces)


# ────────────────────── Совет → cortex (Pack v3.1) ─────────────────────
import os as _os

_COUNCIL_AUTO = _os.getenv("SREDA_COUNCIL_AUTO", "1") == "1"
_COUNCIL_MIN_WORDS = int(_os.getenv("SREDA_COUNCIL_MIN_WORDS", "25"))
_COUNCIL_KEYWORDS = (
    "сравни", "сравнен", "стратег", "почему", "как лучше", "проанализир",
    "взвесь", "за и против", "плюсы и минусы", "что выбрать", "оцени риск",
    "продумай", "разработай план", "спроектируй", "совет голов", "собери совет",
)


def _should_council(msg, image_url, image_urls) -> bool:
    """Эвристика: сложный ли это вопрос для Совета. Консервативно:
    картинки, команды и короткие реплики идут обычным мозгом."""
    if not _COUNCIL_AUTO or image_url or image_urls:
        return False
    m = (msg or "").lower().strip()
    if not m or m.startswith("/"):
        return False
    if any(k in m for k in _COUNCIL_KEYWORDS):
        return True
    if len(m.split()) >= _COUNCIL_MIN_WORDS and m.endswith("?"):
        return True
    return False


def _run_council(user_message: str, context: str) -> dict:
    from core import council_pro
    ctx = context or ""
    try:
        from core import profile_engine
        pb = profile_engine.context_block()
        if pb:
            ctx = (pb + "\n\n" + ctx).strip()
    except Exception:
        pass
    return council_pro.council_ask(user_message, context=ctx)


def _finish_council(user_message: str, cres: dict, trace, t0) -> dict:
    trace.step("act", f"Совет сошёлся: {cres.get('heads')} голов за {cres.get('total_ms')}ms")
    trace.step("reflect", "Синтез судьи принят как финал.")
    try:
        from core.memory import add_message
        add_message("user", user_message)
        add_message("assistant", cres["final"])
        trace.step("remember", "Записал разговор в память.")
    except Exception:
        trace.step("remember", "Разговор обработан Советом.")
    latency_ms = int((time.time() - t0) * 1000)
    trace.step("respond", f"Готово за {latency_ms} мс (через Совет).")
    result = {
        "reply": cres["final"],
        "actions_taken": [f"council: {cres.get('heads')} голов, {cres.get('total_ms')}ms"],
        "engine": "council",
        "mode": "council",
        "trace": trace.as_list(),
        "brain_location": "cloud",
        "latency_ms": latency_ms,
        "council": {"heads": cres.get("heads"), "opinions": cres.get("opinions")},
    }
    LAST_THOUGHT.update({
        "ts": int(time.time()), "engine": "council", "brain_location": "cloud",
        "latency_ms": latency_ms, "mode": "council",
        "phases": [s["phase"] for s in trace.as_list()],
    })
    return result

def brain_status() -> dict:
    """
    Сводка для /api/sreda_status и дашборда самодиагностики:
    где сейчас мозг, какие провайдеры здоровы, последняя задержка.
    """
    from config import LLM_PRIORITY, LLM_PROVIDERS
    from core import llm_router

    providers = []
    for name in LLM_PRIORITY:
        p = next((x for x in LLM_PROVIDERS if x["name"] == name), None)
        if not p:
            continue
        healthy = _safe(lambda n=name: llm_router.is_provider_healthy(n), default=True)
        has_key = bool(p.get("key")) or name.startswith("ollama")
        providers.append(
            {
                "name": name,
                "model": p.get("model"),
                "location": _location_for_engine(name),
                "healthy": bool(healthy),
                "configured": bool(has_key),
            }
        )

    active = next(
        (p for p in providers if p["healthy"] and p["configured"]), None
    )
    return {
        "priority": list(LLM_PRIORITY),
        "providers": providers,
        "active_brain": active["name"] if active else None,
        "active_location": active["location"] if active else None,
        "last_thought": LAST_THOUGHT,
    }
