"""
core/style_polish.py — пост-процессор ответов Среды.

Убирает канцелярит, эмодзи-спам, заштампованные стартеры.
Применяется ПОСЛЕ генерации LLM-ответа, перед возвратом в чат.

Принцип: не переписываем смысл, только режем мусор.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger("style_polish")

# ────────────────────────────────────────────────────────────
# Стартеры-канцеляризмы (срезать в начале ответа)
# ────────────────────────────────────────────────────────────
KILL_STARTERS = [
    r"^конечно[,!\.\s]+",
    r"^разумеется[,!\.\s]+",
    r"^с\s+удовольствием[,!\.\s]+",
    r"^с\s+радостью[,!\.\s]+",
    r"^отличный\s+вопрос[,!\.\s]+",
    r"^хороший\s+вопрос[,!\.\s]+",
    r"^прекрасный\s+вопрос[,!\.\s]+",
    r"^интересный\s+вопрос[,!\.\s]+",
    r"^давай(те)?\s+разбер[её]м[,!\.\s]+",
    r"^давай(те)?\s+я\s+помогу[,!\.\s]+",
    r"^я\s+рад[ао]?\s+помочь[,!\.\s]+",
    r"^не\s+проблема[,!\.\s]+",
    r"^без\s+проблем[,!\.\s]+",
    # English
    r"^certainly[,!\.\s]+",
    r"^of\s+course[,!\.\s]+",
    r"^sure[,!\.\s]+",
    r"^absolutely[,!\.\s]+",
    r"^happy\s+to\s+help[,!\.\s]+",
    r"^great\s+question[,!\.\s]+",
]
KILL_STARTERS_RX = [re.compile(p, re.IGNORECASE) for p in KILL_STARTERS]

# ────────────────────────────────────────────────────────────
# Финалы-штампы (срезать в конце)
# ────────────────────────────────────────────────────────────
KILL_ENDINGS = [
    r"\bесли\s+есть\s+(другие\s+)?вопросы[,\.\s]+спрашивай[!\.\s]*$",
    r"\bобращайся\s+если\s+что[!\.\s]*$",
    r"\bв\s+заключение\s+хочется\s+отметить[^\.]*\.?\s*$",
    r"\bкак\s+видишь[,!\.\s]+это\s+довольно\s+просто\.?\s*$",
    r"\bнадеюсь,?\s+это\s+помогло[!\.\s]*$",
    r"\bудачи[!\.\s]*$",
    # English
    r"\bhope\s+this\s+helps[!\.\s]*$",
    r"\blet\s+me\s+know\s+if\s+you\s+have\s+any\s+questions[!\.\s]*$",
    r"\bfeel\s+free\s+to\s+ask[!\.\s]*$",
]
KILL_ENDINGS_RX = [re.compile(p, re.IGNORECASE) for p in KILL_ENDINGS]

# ────────────────────────────────────────────────────────────
# Эмодзи-фильтр: оставляем максимум N штук на ответ
# ────────────────────────────────────────────────────────────
EMOJI_RX = re.compile(
    "["
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F680-\U0001F6FF"  # transport
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U00002600-\U000026FF"  # misc symbols
    "\U00002700-\U000027BF"  # dingbats
    "\U0001F900-\U0001F9FF"  # supplemental
    "]+",
    flags=re.UNICODE,
)

# ────────────────────────────────────────────────────────────
# Канцелярит-замены (без потери смысла)
# ────────────────────────────────────────────────────────────
REPLACEMENTS = [
    (re.compile(r"\bосуществить\s+", re.I), "сделать "),
    (re.compile(r"\bосуществлять\s+", re.I), "делать "),
    (re.compile(r"\bпроизвести\s+", re.I), "сделать "),
    (re.compile(r"\bна\s+данный\s+момент\b", re.I), "сейчас"),
    (re.compile(r"\bв\s+данный\s+момент\b", re.I), "сейчас"),
    (re.compile(r"\bв\s+том\s+случае,?\s+если\b", re.I), "если"),
    (re.compile(r"\bимеет\s+место\s+быть\b", re.I), "есть"),
    (re.compile(r"\bявляется\s+", re.I), "— это "),
    (re.compile(r"\bпредставляет\s+собой\s+", re.I), "— это "),
    (re.compile(r"\bв\s+связи\s+с\s+тем,?\s+что\b", re.I), "потому что"),
    (re.compile(r"\bв\s+целях\b", re.I), "чтобы"),
    (re.compile(r"\bдля\s+того,?\s+чтобы\b", re.I), "чтобы"),
]


def strip_starters(text: str) -> str:
    """Срезает «Конечно!», «Отличный вопрос!» и т.п. в начале."""
    out = text.lstrip()
    changed = True
    # цикл — может быть несколько стартеров подряд
    while changed:
        changed = False
        for rx in KILL_STARTERS_RX:
            new = rx.sub("", out, count=1)
            if new != out:
                out = new.lstrip()
                changed = True
                break
    return out


def strip_endings(text: str) -> str:
    """Срезает «Если есть вопросы — спрашивай» и т.п. в конце."""
    out = text.rstrip()
    for rx in KILL_ENDINGS_RX:
        out = rx.sub("", out, count=1).rstrip()
    return out


def cap_emojis(text: str, max_count: int = 3) -> str:
    """Оставляет максимум N эмодзи в тексте."""
    matches = list(EMOJI_RX.finditer(text))
    if len(matches) <= max_count:
        return text
    # сохраняем первые N, остальные срезаем
    result = []
    last_end = 0
    keep = 0
    for m in matches:
        result.append(text[last_end:m.start()])
        if keep < max_count:
            result.append(m.group(0))
            keep += 1
        # else: skip emoji
        last_end = m.end()
    result.append(text[last_end:])
    return "".join(result)


def soften_kancelarit(text: str) -> str:
    """Заменяет канцелярит на нормальные слова."""
    out = text
    for rx, repl in REPLACEMENTS:
        out = rx.sub(repl, out)
    return out


def polish(text: str, level: str = "normal") -> str:
    """
    Главная функция. level:
        light  — только стартеры
        normal — стартеры + финалы + канцелярит + cap эмодзи
        hard   — всё + ужесточённый cap эмодзи (1 на ответ)
    """
    if not text:
        return text
    out = text

    out = strip_starters(out)

    if level in ("normal", "hard"):
        out = strip_endings(out)
        out = soften_kancelarit(out)
        cap = 1 if level == "hard" else 3
        out = cap_emojis(out, max_count=cap)

    # Двойные пробелы / тройные пустые строки
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    out = out.strip()

    return out


def auto_level() -> str:
    """Выбирает level по текущему режиму quiet."""
    try:
        from core import quiet_mode
        m = quiet_mode.current_mode()
        if m == "focus":
            return "hard"     # focus → жёстко режем
        if m == "tired":
            return "hard"
        if m == "quiet":
            return "normal"
    except Exception:
        pass
    return "normal"
