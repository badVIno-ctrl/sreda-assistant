"""
Self-Critique — Среда сама себя проверяет до того, как ответить.

Техника reflection prompting в три шага:
  1. DRAFT     — быстрый черновик ответа
  2. CRITIQUE  — найти в нём 3 слабых места
  3. REVISE    — переписать с учётом критики

На сложных запросах даёт +20-40% качества без всякого fine-tune.
На простых — пропускается (триггеру не на чем срабатывать).

Использование:
    from core.critique import should_critique, run_critique_pipeline
    if should_critique(user_message):
        reply = run_critique_pipeline(user_message, messages, llm_fn)
"""
import logging
import re
from typing import Callable, Optional

logger = logging.getLogger("Critique")

# ============================================================
# Триггер: когда стоит включать deep-think
# ============================================================
_HEAVY_PATTERNS = [
    r"\bнапиш[иу]\b",
    r"\bпридума[йй]\b",
    r"\bспланир[уоо]ва",
    r"\bразработа",
    r"\bсделай.{0,40}\b(сайт|код|приложен|скрипт|план|стратеги|структур|схем)",
    r"\bобъясни.{0,40}\b(подробно|глубок|в деталях)",
    r"\bкак мне\b",
    r"\bпочему\b.{0,40}\b(не работает|падает|ошибк)",
    r"\bпроанализ",
    r"\bсравни\b",
    r"\bоптимизир",
    r"\bреши.{0,30}\b(задач|проблем)",
    r"\bдай.{0,20}\b(стратеги|план|совет|рекомендац)",
    r"```",  # код в запросе — почти всегда сложно
]
_HEAVY_RE = re.compile("|".join(_HEAVY_PATTERNS), re.IGNORECASE)

# Запросы которые НЕ надо критиковать (быстрые)
_LIGHT_PATTERNS = [
    r"^(привет|hi|hello|hey|здравствуй|ку|йо|здарова)\b",
    r"^(спасибо|thx|спс|благодарю)\b",
    r"^(как дела|чё как|how are you)\b",
    r"^(окей|ok|ладно|понял|поняла)\b",
    r"^\?$", r"^\.$",
]
_LIGHT_RE = re.compile("|".join(_LIGHT_PATTERNS), re.IGNORECASE)


def should_critique(user_message: str, force: Optional[bool] = None) -> bool:
    """
    Решает, нужен ли self-critique для этого запроса.
    Можно жёстко включить/выключить через `force`.
    """
    if force is not None:
        return bool(force)
    if not user_message or len(user_message.strip()) < 8:
        return False
    if _LIGHT_RE.search(user_message.strip()):
        return False
    if _HEAVY_RE.search(user_message):
        return True
    if len(user_message) > 280:
        return True
    return False


# ============================================================
# Промпты для критики
# ============================================================
_CRITIQUE_PROMPT = """Ниже мой черновик ответа на запрос пользователя.

ЗАПРОС:
{user_message}

МОЙ ЧЕРНОВИК:
{draft}

Задача: найди в МОЁМ ЧЕРНОВИКЕ 1-3 конкретных слабых места.
Конкретно — не «можно улучшить», а «вот тут не сказано про X / тут логическая ошибка / тут не отвечает на главное / тут стиль не как у пользователя».
Если черновик хорош и улучшать НЕЧЕГО — ответь ровно одним словом: OK.

Формат ответа (если есть что улучшить):
- слабое место 1
- слабое место 2
- слабое место 3
"""

_REVISE_PROMPT = """Запрос пользователя:
{user_message}

Мой первый черновик:
{draft}

Я нашла в нём такие слабые места:
{critique}

Перепиши черновик так, чтобы устранить эти слабые места.
ВАЖНО:
- Сохрани JSON-структуру ответа (reply, actions, facts_to_save).
- Не делай его длиннее без необходимости — лучше плотнее.
- Финальный ответ — это и есть твой реальный ответ пользователю, не размышление.
"""


# ============================================================
# Основной pipeline
# ============================================================
def run_critique_pipeline(
    user_message: str,
    base_messages: list[dict],
    llm_fn: Callable[[list[dict]], tuple],
    progress: Optional[Callable[[str, str], None]] = None,
) -> tuple:
    """
    Гонит draft → critique → revise.

    base_messages: уже собранные messages (system + история + последний user).
                   llm_fn(messages) → (response_text, engine_name)
    llm_fn:        обёртка над query_llm БЕЗ on_chunk (мы не стримим
                   промежуточные шаги в UI — только финал).
    progress:      callback(stage, text) — для UI-логирования промежуточных
                   стадий ('draft' | 'critique' | 'revise' | 'skipped').

    Возвращает (final_text, engine_name).
    """
    def _p(stage: str, text: str = ""):
        try:
            if progress: progress(stage, text)
        except Exception:
            pass

    # ── 1. DRAFT ──
    _p("draft", "")
    draft_text, engine = llm_fn(base_messages)
    if not draft_text:
        return draft_text, engine

    # ── 2. CRITIQUE ──
    critique_messages = [
        {"role": "system", "content": "Ты строгий ревьюер. Отвечай коротко и по делу."},
        {"role": "user", "content": _CRITIQUE_PROMPT.format(
            user_message=user_message[:2000], draft=draft_text[:3500])},
    ]
    _p("critique", "")
    critique_text, _ = llm_fn(critique_messages)
    critique_text = (critique_text or "").strip()

    # Если критики нет — возвращаем draft как есть
    if (not critique_text
            or critique_text.upper().startswith("OK")
            or len(critique_text) < 12):
        _p("skipped", "критики нет, draft хорош")
        return draft_text, engine

    # ── 3. REVISE ──
    _p("revise", critique_text[:400])
    revise_messages = list(base_messages) + [
        {"role": "assistant", "content": draft_text},
        {"role": "user", "content": _REVISE_PROMPT.format(
            user_message=user_message[:2000],
            draft=draft_text[:3500],
            critique=critique_text[:1500])},
    ]
    final_text, engine2 = llm_fn(revise_messages)

    # Если ревайз пустой/обрезанный — fall back на черновик
    if not final_text or len(final_text) < max(20, int(len(draft_text) * 0.3)):
        logger.warning("revise вернул слишком короткий ответ, использую draft")
        return draft_text, engine

    return final_text, engine2 or engine
