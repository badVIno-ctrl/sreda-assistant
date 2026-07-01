"""
A/B Testing — Среда сама тестирует разные стили ответа на повторяющихся
типах запросов.

Как работает:
1. Когда видим повторяющийся «класс задачи» (по эмбеддингу или ключевым
   словам), Среда генерит 2 варианта ответа — A и B — с разными
   стилями/temperature/system-hint'ами.
2. Один вариант показывается Владу, второй — кэшируется (не показывается).
3. По обратной связи (👍/👎 + использовал ли он текст) считается winrate
   каждого варианта.
4. Раз в неделю победитель становится дефолтом для этого класса задач.

Таблицы:
- ab_experiments: класс задачи → {variant_A: {...}, variant_B: {...}, ...}
- ab_trials: индивидуальные показы (для статистики)
"""
import os
import time
import json
import sqlite3
import hashlib
import logging
import random
from typing import Optional
from config import DB_PATH

logger = logging.getLogger("ABTest")


# Эвристические классы задач — ключи к стилям ответа
TASK_CLASSES = {
    "post_writing":   ["напиши пост", "написать пост", "сделай пост", "сторис"],
    "email_writing":  ["напиши письмо", "ответь на письмо", "email"],
    "summary":        ["перескажи", "саммари", "выжимка", "сократи"],
    "explanation":    ["объясни", "разъясни", "что значит", "почему"],
    "code_review":    ["проверь код", "ревью", "review", "what's wrong"],
    "planning":       ["спланируй", "распиши план", "разбей на шаги"],
    "advice":         ["посоветуй", "что выбрать", "стоит ли", "лучше ли"],
}


VARIANTS = {
    # task_class → (variant_id, system_hint, temperature)
    "post_writing": [
        ("A_short", "Пиши КОРОТКО, до 200 символов. Без обращений. Сразу в суть.", 0.65),
        ("B_punchy", "Пиши ярко, с одной сильной фразой в начале. До 400 символов.", 0.85),
    ],
    "email_writing": [
        ("A_formal", "Пиши вежливо, формально, с приветствием и подписью.", 0.4),
        ("B_direct", "Пиши прямо, без воды, 3-5 предложений максимум.", 0.4),
    ],
    "summary": [
        ("A_bullets", "Отвечай маркированным списком из 3-5 буллетов.", 0.3),
        ("B_paragraph", "Один плотный абзац, 3-5 предложений.", 0.3),
    ],
    "explanation": [
        ("A_eli5", "Объясняй как 12-летнему, простыми словами, с аналогиями.", 0.5),
        ("B_expert", "Объясняй технически точно, не упрощая.", 0.4),
    ],
    "code_review": [
        ("A_diff", "Отвечай в формате: что плохо → как лучше → почему.", 0.3),
        ("B_full", "Перепиши код целиком в улучшенном виде с комментариями.", 0.3),
    ],
    "planning": [
        ("A_steps", "Дай 5-7 коротких нумерованных шагов.", 0.4),
        ("B_phases", "Раздели на 2-3 фазы с подпунктами.", 0.4),
    ],
    "advice": [
        ("A_decisive", "Дай прямую рекомендацию: «бери X, потому что Y».", 0.5),
        ("B_balanced", "Опиши плюсы и минусы каждого варианта, потом выбор.", 0.5),
    ],
}


def _conn():
    c = sqlite3.connect(DB_PATH)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_tables():
    c = _conn()
    c.execute("""CREATE TABLE IF NOT EXISTS ab_trials (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts INTEGER NOT NULL,
        task_class TEXT NOT NULL,
        variant TEXT NOT NULL,
        user_query TEXT,
        reply TEXT,
        rating INTEGER DEFAULT 0,
        used INTEGER DEFAULT 0
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_abt_class ON ab_trials(task_class)")
    c.commit(); c.close()


def detect_task_class(user_query: str) -> Optional[str]:
    txt = (user_query or "").lower()
    for cls, keywords in TASK_CLASSES.items():
        if any(k in txt for k in keywords):
            return cls
    return None


def pick_variant(task_class: str) -> tuple[str, str, float]:
    """
    Выбирает A или B с эпсилон-greedy: 70% время лучший (по winrate),
    30% — exploration (randomized).
    """
    variants = VARIANTS.get(task_class, [])
    if not variants:
        return ("default", "", 0.5)

    # Exploration
    if random.random() < 0.3:
        v = random.choice(variants)
        return v

    # Exploitation — берём с лучшим winrate за последние 60 шоу
    try:
        c = _conn()
        cur = c.execute(
            """SELECT variant,
                      SUM(CASE WHEN rating > 0 THEN 1 ELSE 0 END) * 1.0 / COUNT(*) AS wr,
                      COUNT(*) AS n
               FROM (SELECT * FROM ab_trials WHERE task_class = ? ORDER BY id DESC LIMIT 60)
               GROUP BY variant
               HAVING n >= 3
               ORDER BY wr DESC""",
            (task_class,)
        )
        rows = cur.fetchall()
        c.close()
        if rows:
            best_var = rows[0][0]
            for v in variants:
                if v[0] == best_var:
                    return v
    except Exception as e:
        logger.debug(f"pick_variant fail: {e}")

    # Fallback — случайный
    return random.choice(variants)


def log_trial(task_class: str, variant: str, user_query: str, reply: str) -> int:
    c = _conn()
    cur = c.cursor()
    cur.execute(
        "INSERT INTO ab_trials (ts, task_class, variant, user_query, reply) VALUES (?, ?, ?, ?, ?)",
        (int(time.time()), task_class, variant, user_query[:500], reply[:2000])
    )
    trial_id = cur.lastrowid
    c.commit(); c.close()
    return trial_id


def record_feedback(trial_id: int, rating: int, used: bool = False):
    """rating: +1 / -1; used: True если Влад скопировал/использовал текст."""
    try:
        c = _conn()
        c.execute(
            "UPDATE ab_trials SET rating = ?, used = ? WHERE id = ?",
            (rating, 1 if used else 0, trial_id)
        )
        c.commit(); c.close()
    except Exception as e:
        logger.error(f"ab feedback fail: {e}")


def stats() -> list[dict]:
    """Winrate по классам и вариантам."""
    out = []
    try:
        c = _conn()
        cur = c.execute(
            """SELECT task_class, variant,
                      COUNT(*) as n,
                      SUM(CASE WHEN rating > 0 THEN 1 ELSE 0 END) as wins,
                      SUM(CASE WHEN rating < 0 THEN 1 ELSE 0 END) as losses,
                      SUM(used) as used
               FROM ab_trials
               GROUP BY task_class, variant
               ORDER BY task_class, n DESC"""
        )
        for row in cur.fetchall():
            cls, var, n, wins, losses, used = row
            wr = (wins or 0) / n if n else 0
            out.append({
                "task_class": cls,
                "variant": var,
                "trials": n,
                "wins": wins or 0,
                "losses": losses or 0,
                "used": used or 0,
                "winrate": round(wr, 2),
            })
        c.close()
    except Exception as e:
        logger.error(f"ab stats fail: {e}")
    return out


def get_supplement_for(user_query: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Главный entry для brain.py.
    Возвращает (task_class, variant_id, system_hint) — или (None, None, None).
    """
    cls = detect_task_class(user_query)
    if not cls:
        return (None, None, None)
    var_id, hint, temp = pick_variant(cls)
    return (cls, var_id, hint)
