"""
TG Style Learner — Среда учится писать как Влад.

Логика:
1. tg_style_refresh() — заходит в каналы из TG_LEARN_CHANNELS,
   фетчит последние N постов, сохраняет их в SQLite (sreda/data/tg_style.db).
2. Анализирует через LLM и строит «профиль стиля» (style_profile.md):
   тон, длина, формат, эмодзи, типичные обороты, структура постов.
3. При генерации поста (post_writer) подмешивает в промпт:
   - сжатый профиль стиля
   - 3-5 случайных примеров из той же категории канала

Категории каналов:
- diary  (личное, дневник, эмоции)
- life   (повседневные заметки)
- general (разработка, продукт, технические апдейты)
"""
import os
import json
import time
import random
import sqlite3
import logging
from datetime import datetime
from typing import Optional
from config import DATA_DIR, TG_LEARN_CHANNELS

logger = logging.getLogger("TGStyle")

DB = os.path.join(DATA_DIR, "tg_style.db")
PROFILE_PATH = os.path.join(DATA_DIR, "style_profile.md")


def _init():
    conn = sqlite3.connect(DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_url TEXT NOT NULL,
        category TEXT NOT NULL,
        message_id INTEGER NOT NULL,
        date INTEGER,
        text TEXT NOT NULL,
        has_media INTEGER DEFAULT 0,
        UNIQUE(channel_url, message_id)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cat ON posts(category)")
    conn.commit()
    conn.close()


_init()


def _save_post(channel_url: str, category: str, msg) -> bool:
    try:
        text = (msg.text or msg.message or "").strip()
        if not text or len(text) < 30:
            return False
        conn = sqlite3.connect(DB)
        conn.execute(
            "INSERT OR IGNORE INTO posts (channel_url, category, message_id, date, text, has_media) "
            "VALUES (?,?,?,?,?,?)",
            (channel_url, category, msg.id,
             int(msg.date.timestamp()) if msg.date else 0,
             text, 1 if msg.media else 0)
        )
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        logger.warning(f"save_post: {e}")
        return False


async def _fetch_channel(url: str, category: str, limit: int = 200) -> int:
    from core.telegram_agent import get_client, _resolve_entity, _join_channel
    client = await get_client()

    # Сначала пробуем подключиться (если уже — норм, пройдёт)
    join_result = await _join_channel(url)
    if not join_result.get("ok"):
        logger.warning(f"join {url} failed: {join_result.get('error')}")
        return 0

    try:
        entity = await _resolve_entity(url)
    except Exception as e:
        logger.warning(f"resolve {url}: {e}")
        return 0

    saved = 0
    async for msg in client.iter_messages(entity, limit=limit):
        if _save_post(url, category, msg):
            saved += 1
    return saved


def tg_style_refresh(limit_per_channel: int = 200) -> str:
    """Обновляет копию постов и пересобирает профиль стиля."""
    from core.telegram_agent import run_async, is_configured
    if not is_configured():
        return "Telegram не настроен."
    if not TG_LEARN_CHANNELS:
        return "Нет каналов для обучения (TG_LEARN_CHANNELS пуст)."

    total = 0
    log = []
    for entry in TG_LEARN_CHANNELS:
        url = entry["url"]
        cat = entry.get("category", "general")
        try:
            n = run_async(_fetch_channel(url, cat, limit_per_channel))
            log.append(f"  • {cat}: {url} → +{n}")
            total += n
        except Exception as e:
            log.append(f"  • {cat}: {url} → ❌ {e}")

    _rebuild_profile()
    return f"📚 Обновлено постов: {total}\n" + "\n".join(log) + \
           f"\n\nПрофиль стиля: {PROFILE_PATH}"


def _rebuild_profile():
    """Берёт по 20 свежих постов на категорию, просит LLM описать стиль."""
    from core.llm_router import query_llm
    conn = sqlite3.connect(DB)
    rows = conn.execute(
        "SELECT category, text FROM posts ORDER BY date DESC"
    ).fetchall()
    conn.close()

    samples = {}
    for cat, text in rows:
        samples.setdefault(cat, [])
        if len(samples[cat]) < 25:
            samples[cat].append(text)

    if not samples:
        return

    sections = ["# Профиль стиля Влада (auto-generated)\n",
                f"_Сгенерировано {datetime.now().strftime('%Y-%m-%d %H:%M')}_\n"]

    for cat, posts in samples.items():
        joined = "\n\n---\n\n".join(posts[:15])
        prompt = f"""Проанализируй стиль письма автора в этих постах из канала
категории '{cat}'. Опиши КРАТКО и КОНКРЕТНО:
- тон (эмоциональный/нейтральный/ироничный/...)
- средняя длина поста
- формат (списки, абзацы, заголовки, эмодзи, code-блоки?)
- характерные обороты, словечки, паттерны
- структура (как обычно начинает и заканчивает)
- что НЕ типично (чего автор не делает)

Не цитируй посты, дай выжимку для последующего mimicking-промпта.

Посты:
{joined}
"""
        try:
            description = query_llm(prompt, temperature=0.3, max_tokens=600)
        except Exception as e:
            description = f"(не удалось проанализировать: {e})"
        sections.append(f"\n## Канал '{cat}'\n\n{description}\n")

    profile = "\n".join(sections)
    try:
        with open(PROFILE_PATH, "w", encoding="utf-8") as f:
            f.write(profile)
        logger.info(f"style profile saved → {PROFILE_PATH}")
    except Exception as e:
        logger.error(f"save profile: {e}")


def get_style_profile(category: Optional[str] = None) -> str:
    """Возвращает текущий профиль стиля (полный или конкретной категории)."""
    if not os.path.exists(PROFILE_PATH):
        return ""
    try:
        with open(PROFILE_PATH, "r", encoding="utf-8") as f:
            full = f.read()
    except Exception:
        return ""
    if not category:
        return full
    # Извлекаем секцию категории
    import re
    m = re.search(rf"## Канал '{re.escape(category)}'\s*\n(.+?)(?=\n## |$)",
                  full, re.DOTALL)
    return m.group(1).strip() if m else full


def get_random_samples(category: Optional[str] = None, n: int = 5) -> list[str]:
    conn = sqlite3.connect(DB)
    if category:
        rows = conn.execute(
            "SELECT text FROM posts WHERE category=? ORDER BY RANDOM() LIMIT ?",
            (category, n)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT text FROM posts ORDER BY RANDOM() LIMIT ?", (n,)
        ).fetchall()
    conn.close()
    return [r[0] for r in rows]


def tg_style_stats() -> str:
    conn = sqlite3.connect(DB)
    total = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    by_cat = conn.execute(
        "SELECT category, COUNT(*) FROM posts GROUP BY category"
    ).fetchall()
    conn.close()
    lines = [f"📊 Style corpus: {total} постов"]
    for c, n in by_cat:
        lines.append(f"  • {c}: {n}")
    if os.path.exists(PROFILE_PATH):
        mtime = datetime.fromtimestamp(os.path.getmtime(PROFILE_PATH))
        lines.append(f"\nПрофиль обновлён: {mtime.strftime('%Y-%m-%d %H:%M')}")
    else:
        lines.append("\n⚠️ Профиль не построен — запусти tg_style_refresh")
    return "\n".join(lines)
