"""
Learning — модуль «Среда учится у Влада».

Содержит три таблицы (создаются автомиграцией при первом импорте):

1. feedback — оценки 👍/👎 на сообщения Среды (RLHF-lite)
2. lessons — короткие «уроки» которые Среда извлекла рефлексией
3. habits — обнаруженные миньером паттерны

`compile_learning_supplement()` выдаёт компактный текстовый блок
(~300 токенов max), который brain.py подмешивает в system_prompt.
"""
import os
import json
import time
import sqlite3
import logging
from datetime import datetime, timedelta
from typing import Optional
from config import DB_PATH

logger = logging.getLogger("Learning")


def _conn():
    c = sqlite3.connect(DB_PATH)
    c.execute("PRAGMA journal_mode=WAL;")
    return c


def init_tables():
    """Создаёт таблицы. Идемпотентно. Вызывается из app.py при старте."""
    c = _conn()
    cur = c.cursor()

    # ── 1. Feedback на отдельные ответы Среды (RLHF-lite) ──
    cur.execute("""
    CREATE TABLE IF NOT EXISTS feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        message_id TEXT,
        user_query TEXT NOT NULL,
        assistant_reply TEXT NOT NULL,
        rating INTEGER NOT NULL,    -- +1 / -1
        comment TEXT,
        used_in_prompt INTEGER DEFAULT 0
    )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_feedback_rating ON feedback(rating)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_feedback_ts ON feedback(ts)")

    # ── 2. Lessons — выжимки рефлексии («что я делала плохо/что фиксить») ──
    cur.execute("""
    CREATE TABLE IF NOT EXISTS lessons (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        situation TEXT NOT NULL,
        mistake TEXT,
        fix TEXT NOT NULL,
        weight REAL DEFAULT 1.0,
        last_used_at TEXT,
        uses INTEGER DEFAULT 0
    )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_lessons_weight ON lessons(weight DESC)")

    # ── 3. Habits — повторяющиеся последовательности действий ──
    cur.execute("""
    CREATE TABLE IF NOT EXISTS habits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        name TEXT NOT NULL UNIQUE,
        trigger_kind TEXT NOT NULL,    -- 'time' | 'app_open' | 'sequence'
        trigger_value TEXT NOT NULL,   -- JSON
        steps TEXT NOT NULL,           -- JSON list of action dicts
        confidence REAL NOT NULL,
        observations INTEGER DEFAULT 1,
        last_observed_at TEXT,
        enabled INTEGER DEFAULT 1
    )
    """)

    # ── 4. Failures — learning from actual mistakes during actions / self-heal ──
    cur.execute("""
    CREATE TABLE IF NOT EXISTS failures (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        action_name TEXT NOT NULL,
        args_json TEXT NOT NULL,
        error_text TEXT NOT NULL,
        error_kind TEXT,
        healed INTEGER DEFAULT 0,
        healer_note TEXT DEFAULT '',
        used_in_prompt INTEGER DEFAULT 0
    )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_failures_ts ON failures(ts)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_failures_action ON failures(action_name)")
    c.commit()
    c.close()


# ============================================================
# Feedback API
# ============================================================
def add_feedback(
    message_id: Optional[str],
    user_query: str,
    assistant_reply: str,
    rating: int,
    comment: str = "",
) -> int:
    """rating: +1 (👍) или -1 (👎). Возвращает id записи."""
    assert rating in (1, -1), "rating must be +1 or -1"
    c = _conn()
    cur = c.cursor()
    cur.execute(
        """INSERT INTO feedback (ts, message_id, user_query, assistant_reply, rating, comment)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (datetime.now().isoformat(timespec="seconds"),
         message_id or "", user_query[:4000], assistant_reply[:4000], int(rating), comment[:1000]),
    )
    fid = cur.lastrowid
    c.commit(); c.close()
    return fid


def feedback_stats() -> dict:
    c = _conn(); cur = c.cursor()
    cur.execute("SELECT rating, COUNT(*) FROM feedback GROUP BY rating")
    by_rating = dict(cur.fetchall())
    cur.execute("SELECT COUNT(*) FROM feedback WHERE ts >= ?",
                ((datetime.now() - timedelta(days=7)).isoformat(),))
    last_week = cur.fetchone()[0]
    c.close()
    return {
        "thumbs_up": int(by_rating.get(1, 0)),
        "thumbs_down": int(by_rating.get(-1, 0)),
        "last_week": last_week,
    }


def recent_negative(limit: int = 5) -> list[dict]:
    c = _conn(); cur = c.cursor()
    cur.execute(
        """SELECT user_query, assistant_reply, comment FROM feedback
           WHERE rating = -1 ORDER BY ts DESC LIMIT ?""",
        (limit,),
    )
    rows = [{"q": q, "a": a, "comment": cm or ""} for q, a, cm in cur.fetchall()]
    c.close()
    return rows


def recent_positive(limit: int = 3) -> list[dict]:
    c = _conn(); cur = c.cursor()
    cur.execute(
        """SELECT user_query, assistant_reply FROM feedback
           WHERE rating = 1 ORDER BY ts DESC LIMIT ?""",
        (limit,),
    )
    rows = [{"q": q, "a": a} for q, a in cur.fetchall()]
    c.close()
    return rows


# ============================================================
# Failures API
# ============================================================
def log_failure(action_name: str, args: dict | str, error: str, kind: str = "", healed: bool = False, healer_note: str = "") -> int:
    c = _conn(); cur = c.cursor()
    args_json = json.dumps(args, ensure_ascii=False) if not isinstance(args, str) else args
    cur.execute(
        """INSERT INTO failures (ts, action_name, args_json, error_text, error_kind, healed, healer_note)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (datetime.now().isoformat(timespec="seconds"), action_name[:120], args_json[:4000], error[:4000], kind[:80], 1 if healed else 0, healer_note[:500]),
    )
    fid = cur.lastrowid
    c.commit(); c.close()
    return fid


def recent_failures(limit: int = 5) -> list[dict]:
    c = _conn(); cur = c.cursor()
    cur.execute(
        """SELECT action_name, args_json, error_text, error_kind, healed, healer_note, ts
           FROM failures ORDER BY id DESC LIMIT ?""",
        (limit,),
    )
    rows = []
    for a, args, err, kind, healed, note, ts in cur.fetchall():
        rows.append({
            "action_name": a,
            "args_json": args,
            "error_text": err,
            "error_kind": kind or "",
            "healed": bool(healed),
            "healer_note": note or "",
            "ts": ts,
        })
    c.close()
    return rows


def failure_stats() -> dict:
    c = _conn(); cur = c.cursor()
    cur.execute("SELECT error_kind, COUNT(*) FROM failures GROUP BY error_kind")
    by_kind = {k or "": int(v) for k, v in cur.fetchall()}
    cur.execute("SELECT COUNT(*) FROM failures WHERE healed=1")
    healed = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM failures")
    total = int(cur.fetchone()[0])
    c.close()
    return {
        "total": total,
        "healed": healed,
        "unhealed": max(0, total - healed),
        "by_kind": by_kind,
    }


# ============================================================
# Lessons API
# ============================================================
def add_lesson(situation: str, mistake: str, fix: str, weight: float = 1.0) -> int:
    c = _conn(); cur = c.cursor()
    cur.execute(
        """INSERT INTO lessons (created_at, situation, mistake, fix, weight)
           VALUES (?, ?, ?, ?, ?)""",
        (datetime.now().isoformat(timespec="seconds"),
         situation[:500], (mistake or "")[:500], fix[:500], float(weight)),
    )
    lid = cur.lastrowid
    c.commit(); c.close()
    return lid


def top_lessons(limit: int = 8) -> list[dict]:
    c = _conn(); cur = c.cursor()
    cur.execute(
        """SELECT id, situation, mistake, fix, weight FROM lessons
           ORDER BY weight DESC LIMIT ?""",
        (limit,),
    )
    rows = [{"id": r[0], "situation": r[1], "mistake": r[2], "fix": r[3], "weight": r[4]}
            for r in cur.fetchall()]
    c.close()
    return rows


def bump_lesson_use(lesson_id: int):
    c = _conn(); cur = c.cursor()
    cur.execute(
        """UPDATE lessons SET uses = uses + 1, last_used_at = ? WHERE id = ?""",
        (datetime.now().isoformat(timespec="seconds"), lesson_id),
    )
    c.commit(); c.close()


def list_lessons(limit: int = 50) -> list[dict]:
    c = _conn(); cur = c.cursor()
    cur.execute(
        """SELECT id, created_at, situation, mistake, fix, weight, uses FROM lessons
           ORDER BY weight DESC LIMIT ?""",
        (limit,),
    )
    rows = [{"id": r[0], "created_at": r[1], "situation": r[2], "mistake": r[3],
             "fix": r[4], "weight": r[5], "uses": r[6]} for r in cur.fetchall()]
    c.close()
    return rows


def delete_lesson(lesson_id: int) -> bool:
    c = _conn(); cur = c.cursor()
    cur.execute("DELETE FROM lessons WHERE id = ?", (lesson_id,))
    n = cur.rowcount
    c.commit(); c.close()
    return n > 0


# ============================================================
# Habits API (используется habit_miner и proactive)
# ============================================================
def upsert_habit(name: str, trigger_kind: str, trigger_value: dict,
                 steps: list[dict], confidence: float) -> int:
    c = _conn(); cur = c.cursor()
    cur.execute(
        """INSERT INTO habits (created_at, name, trigger_kind, trigger_value, steps, confidence, last_observed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(name) DO UPDATE SET
               trigger_value=excluded.trigger_value,
               steps=excluded.steps,
               confidence=MAX(habits.confidence, excluded.confidence),
               observations=habits.observations + 1,
               last_observed_at=excluded.last_observed_at""",
        (datetime.now().isoformat(timespec="seconds"),
         name[:120], trigger_kind, json.dumps(trigger_value, ensure_ascii=False),
         json.dumps(steps, ensure_ascii=False), float(confidence),
         datetime.now().isoformat(timespec="seconds")),
    )
    hid = cur.lastrowid
    c.commit(); c.close()
    return hid


def list_habits(enabled_only: bool = False) -> list[dict]:
    c = _conn(); cur = c.cursor()
    sql = """SELECT id, name, trigger_kind, trigger_value, steps, confidence,
                    observations, last_observed_at, enabled
             FROM habits"""
    if enabled_only:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY confidence DESC, observations DESC"
    cur.execute(sql)
    out = []
    for r in cur.fetchall():
        out.append({
            "id": r[0], "name": r[1], "trigger_kind": r[2],
            "trigger_value": json.loads(r[3]) if r[3] else {},
            "steps": json.loads(r[4]) if r[4] else [],
            "confidence": r[5], "observations": r[6],
            "last_observed_at": r[7], "enabled": bool(r[8]),
        })
    c.close()
    return out


def set_habit_enabled(habit_id: int, enabled: bool):
    c = _conn(); cur = c.cursor()
    cur.execute("UPDATE habits SET enabled = ? WHERE id = ?", (1 if enabled else 0, habit_id))
    c.commit(); c.close()


# ============================================================
# Главная функция — компактный supplement для system_prompt
# ============================================================
def compile_learning_supplement(max_chars: int = 1800) -> str:
    """
    Возвращает строку, которую brain.py добавит в system_prompt.
    Содержит:
      - топ-5 уроков
      - топ-3 «не так» с фидбеком
      - топ-3 «хорошо» (для подражания стилю)
    Лимит ~1800 символов, чтобы не раздувать контекст.
    """
    parts: list[str] = []

    lessons = top_lessons(limit=5)
    if lessons:
        parts.append("📓 Уроки из прошлого опыта (НЕ повторяй эти ошибки):")
        for l in lessons:
            line = f"- {l['situation']}"
            if l.get("mistake"):
                line += f" → было плохо: {l['mistake']}"
            line += f" → надо: {l['fix']}"
            parts.append(line)
        for l in lessons:
            try:
                bump_lesson_use(l["id"])
            except Exception:
                pass

    negs = recent_negative(limit=3)
    if negs:
        parts.append("\n👎 Влад НЕ оценил такие мои ответы (избегай этого стиля):")
        for n in negs:
            q = n["q"][:120]
            a = n["a"][:150]
            cm = n["comment"][:120] if n["comment"] else ""
            line = f"- На «{q}…» я написала «{a}…»"
            if cm:
                line += f" → Влад сказал: «{cm}»"
            parts.append(line)

    pos = recent_positive(limit=2)
    if pos:
        parts.append("\n👍 Такие ответы Влад одобрил (держи этот стиль):")
        for p in pos:
            q = p["q"][:100]
            a = p["a"][:150]
            parts.append(f"- На «{q}…» хорошо зашло: «{a}…»")

    fails = recent_failures(limit=4)
    if fails:
        parts.append("\n🧯 Свежие сбои действий (учись на них):")
        for f in fails:
            a = f["action_name"][:60]
            err = f["error_text"][:120]
            kind = f["error_kind"] or "unknown"
            note = f["healer_note"]
            line = f"- {a} [{kind}] → {err}"
            if note:
                line += f" | heal: {note[:80]}"
            parts.append(line)
        try:
            conn = _conn(); cur = conn.cursor()
            cur.execute("UPDATE failures SET used_in_prompt=1 WHERE id IN (SELECT id FROM failures ORDER BY id DESC LIMIT 4)")
            conn.commit(); conn.close()
        except Exception:
            pass

    text = "\n".join(parts)
    if len(text) > max_chars:
        text = text[:max_chars - 3] + "..."
    return text
