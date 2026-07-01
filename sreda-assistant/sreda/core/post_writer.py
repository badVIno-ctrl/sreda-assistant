"""
Post Writer — Среда пишет посты в стиле Влада.

Использует:
- style_profile.md (что сделал tg_style)
- 5 случайных реальных постов из той же категории — как few-shot примеры
- LLM (предпочтительно локальная Ollama)

API:
    write_post(topic="новые фичи проекта", category="general") → str
    write_post(topic="прошёл собес", category="diary") → str

Параметры можно угадывать: если category не указана, берём первую
из TG_LEARN_CHANNELS или общий профиль.
"""
import logging
from typing import Optional
from core.llm_router import query_llm
from core import tg_style

logger = logging.getLogger("PostWriter")


def _detect_category(topic: str, hint: Optional[str] = None) -> str:
    if hint:
        return hint.lower()
    t = (topic or "").lower()
    keywords = {
        "general": ["релиз", "фича", "разработ", "коммит",
                  "продукт", "ui", "ux", "api", "архитектур"],
        "diary": ["устал", "выспал", "настроение", "понял", "думал", "грустно",
                  "радостно", "осозна", "почувствова"],
        "life": ["сегодня", "вчера", "поехали", "кофе", "встретил", "выходн"],
    }
    for cat, kws in keywords.items():
        if any(k in t for k in kws):
            return cat
    return "general"  # дефолт


def write_post(topic: str, category: Optional[str] = None,
               length_hint: str = "средний", extra_brief: str = "") -> str:
    """Генерирует пост в стиле автора."""
    cat = _detect_category(topic, category)
    style_desc = tg_style.get_style_profile(cat) or tg_style.get_style_profile()
    samples = tg_style.get_random_samples(cat, n=5)

    sample_block = ""
    if samples:
        formatted = "\n\n----\n\n".join(samples)
        sample_block = f"\n\nПРИМЕРЫ моих реальных постов (НЕ копируй текст, только перенимай стиль):\n\n{formatted}\n"

    style_block = ""
    if style_desc:
        style_block = f"\n\nМОЙ СТИЛЬ:\n{style_desc}\n"

    prompt = f"""Ты пишешь от лица Влада в его канал категории '{cat}'.
Напиши пост по теме НИЖЕ так, чтобы стиль был неотличим от Влада.

ТЕМА: {topic}
{f"ДОПОЛНИТЕЛЬНО: {extra_brief}" if extra_brief else ""}
Длина: {length_hint} (для коротких — 1-3 абзаца, средний — 4-7, длинный — больше).
{style_block}{sample_block}

ВАЖНО:
- Пиши БЕЗ преамбулы «вот пост:», только сам пост.
- НЕ цитируй примеры дословно.
- Сохраняй структуру/эмодзи/обороты автора.
- Если в постах автора есть хэштеги — добавляй и сюда.
- Если автор начинает с заголовка — начни с заголовка.

Пост:"""

    text = query_llm(prompt, temperature=0.85, max_tokens=900)
    return (text or "").strip()


def write_post_and_publish(topic: str, target_url: str,
                           category: Optional[str] = None,
                           length_hint: str = "средний",
                           dry_run: bool = True) -> str:
    """Пишет пост и (опционально) публикует в указанный канал."""
    post = write_post(topic, category=category, length_hint=length_hint)
    if dry_run:
        return f"📝 Черновик ({len(post)} симв):\n\n{post}\n\n" \
               f"Если ок — повтори вызов с dry_run=false."
    try:
        from core.telegram_agent import tg_send_message
        result = tg_send_message(target_url, post)
        return f"{result}\n\n--- Опубликовано ---\n{post}"
    except Exception as e:
        return f"❌ Публикация не удалась: {e}\n\nЧерновик:\n{post}"
