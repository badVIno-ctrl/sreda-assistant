"""
Thread memory — compact persistent summary of the current conversation.

Keeps Среда light while still remembering:
- the latest running summary of the thread,
- open loops / unfinished intents,
- commitments / promises / pending follow-ups,
- a tiny turn log for fast prompt injection.

No external deps. SQLite only.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime

from config import DB_PATH

_SUMMARY_LIMIT = 1200
_LOOPS_LIMIT = 8
_TURNS_LIMIT = 24
_COMMITMENTS_LIMIT = 40

_COMPLETION_WORDS = (
    "готово", "сделано", "выполнено", "сохранила", "сохранил", "запомнила",
    "запомнил", "открыла", "открыл", "создала", "создал", "запустила",
    "запустил", "нашла", "нашёл", "нашел", "починила", "починил", "готов",
)
_OPEN_HINTS = (
    "надо", "нужно", "потом", "сделай", "сохрани", "напомни", "проверь",
    "разберись", "найди", "создай", "подготовь", "собери", "сделай мне",
)
_COMMITMENT_HINTS = (
    "сделай", "собери", "подготовь", "напомни", "проверь", "найди", "создай",
    "запиши", "обнови", "сохрани", "добавь", "исправь", "разберись", "потом",
    "позже", "на завтра", "через", "к дедлайну", "до конца дня", "сегодня",
)


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_tables() -> None:
    conn = _conn()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS thread_state (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT UNIQUE NOT NULL,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS thread_turns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            meta TEXT DEFAULT ''
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS thread_commitments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            text TEXT NOT NULL,
            status TEXT NOT NULL,
            source TEXT NOT NULL,
            due_at TEXT DEFAULT '',
            priority INTEGER DEFAULT 1,
            meta TEXT DEFAULT '',
            closed_at TEXT DEFAULT ''
        )
        """
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_thread_commitments_status ON thread_commitments(status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_thread_commitments_ts ON thread_commitments(ts)")
    conn.commit()
    conn.close()


init_tables()


def _get_state(key: str, default: str = "") -> str:
    conn = _conn()
    cur = conn.cursor()
    cur.execute("SELECT value FROM thread_state WHERE key=?", (key,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else default


def _set_state(key: str, value: str) -> None:
    conn = _conn()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO thread_state (key, value, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
        (key, value, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    conn.close()


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _has_word(text: str, words) -> bool:
    t = normalize(text).lower()
    if not t:
        return False
    tokens = set(re.findall(r"\w+", t, re.UNICODE))
    return any(w in tokens for w in words)


def _word_overlap(a: str, b: str) -> int:
    stop = {"надо", "нужно", "потом", "будет", "этом", "тебе", "меня", "тоже"}
    wa = {w for w in re.findall(r"\w+", normalize(a).lower(), re.UNICODE) if len(w) >= 4 and w not in stop}
    wb = {w for w in re.findall(r"\w+", normalize(b).lower(), re.UNICODE) if len(w) >= 4 and w not in stop}
    return len(wa & wb)


def first_sentence(text: str, limit: int = 160) -> str:
    text = normalize(text)
    if not text:
        return ""
    m = re.search(r"^(.+?[.!?…])(?:\s|$)", text)
    candidate = m.group(1) if m else text
    if len(candidate) <= limit:
        return candidate
    return candidate[: limit - 1].rstrip() + "…"


def _compact_actions(actions: list[dict] | None) -> str:
    if not actions:
        return ""
    names = []
    for a in actions[:8]:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or a.get("action") or "").strip()
        if name:
            names.append(name)
    return ", ".join(names)


def _is_open_loop(text: str) -> bool:
    return _has_word(text, _OPEN_HINTS) and not _has_word(text, _COMPLETION_WORDS)


def _is_commitment(text: str) -> bool:
    t = normalize(text).lower()
    if not t or len(t) < 10:
        return False
    return _has_word(t, _COMMITMENT_HINTS) or any(token in t for token in (" завтра", " позже", " потом ", " через ", " до "))


def _load_loops() -> list[dict]:
    raw = _get_state("open_loops", "[]")
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_loops(loops: list[dict]) -> None:
    loops = loops[:_LOOPS_LIMIT]
    _set_state("open_loops", json.dumps(loops, ensure_ascii=False))


def _dedupe_loops(loops: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for loop in loops:
        key = normalize(loop.get("text", "")).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(loop)
    return out


def _load_commitments(limit: int = _COMMITMENTS_LIMIT, status: str | None = None) -> list[dict]:
    conn = _conn()
    cur = conn.cursor()
    sql = "SELECT id, ts, text, status, source, due_at, priority, meta, closed_at FROM thread_commitments"
    params: list = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    cur.execute(sql, tuple(params))
    rows = []
    for row in cur.fetchall():
        rows.append({
            "id": row[0],
            "ts": row[1],
            "text": row[2],
            "status": row[3],
            "source": row[4],
            "due_at": row[5],
            "priority": row[6],
            "meta": row[7] or "",
            "closed_at": row[8] or "",
        })
    conn.close()
    return rows


def _commitment_exists(text: str, within_minutes: int = 180) -> bool:
    text = normalize(text).lower()
    if not text:
        return False
    conn = _conn()
    cur = conn.cursor()
    cur.execute(
        """SELECT text FROM thread_commitments
           WHERE ts >= datetime('now', ?) ORDER BY id DESC LIMIT 20""",
        (f"-{within_minutes} minutes",),
    )
    for (existing,) in cur.fetchall():
        if _word_overlap(existing, text) >= 3 or normalize(existing).lower() == text:
            conn.close()
            return True
    conn.close()
    return False


def add_commitment(
    text: str,
    status: str = "requested",
    source: str = "user",
    due_at: str = "",
    priority: int = 1,
    meta: dict | None = None,
) -> int | None:
    text = normalize(text)
    if not text or _commitment_exists(text):
        return None
    conn = _conn()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO thread_commitments (ts, text, status, source, due_at, priority, meta, closed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            datetime.now().isoformat(timespec="seconds"),
            text[:1000],
            status[:32],
            source[:32],
            due_at[:120],
            int(priority),
            json.dumps(meta or {}, ensure_ascii=False)[:2000],
            "",
        ),
    )
    cid = cur.lastrowid
    conn.commit()
    conn.close()
    return cid


def update_commitment_status(commitment_id: int, status: str, meta: dict | None = None) -> bool:
    conn = _conn()
    cur = conn.cursor()
    cur.execute(
        """UPDATE thread_commitments
           SET status = ?, closed_at = ?
           WHERE id = ?""",
        (
            status[:32],
            datetime.now().isoformat(timespec="seconds") if status in {"done", "closed", "cancelled"} else "",
            commitment_id,
        ),
    )
    ok = cur.rowcount > 0
    if ok and meta is not None:
        cur.execute("UPDATE thread_commitments SET meta = ? WHERE id = ?", (json.dumps(meta, ensure_ascii=False)[:2000], commitment_id))
    conn.commit()
    conn.close()
    return ok


def close_commitment_by_text(text: str) -> bool:
    text = normalize(text)
    if not text:
        return False
    conn = _conn()
    cur = conn.cursor()
    cur.execute("SELECT id, text FROM thread_commitments WHERE status IN ('requested','in_progress','pending') ORDER BY id DESC LIMIT 20")
    best_id = None
    best_score = 0
    for cid, existing in cur.fetchall():
        score = _word_overlap(existing, text)
        if score > best_score:
            best_id = cid
            best_score = score
    if best_id is None or best_score == 0:
        conn.close()
        return False
    cur.execute("UPDATE thread_commitments SET status='done', closed_at=? WHERE id=?", (datetime.now().isoformat(timespec="seconds"), best_id))
    conn.commit()
    conn.close()
    return True


def commitment_digest(limit: int = 6) -> str:
    rows = _load_commitments(limit=limit, status=None)
    if not rows:
        return ""
    parts = ["Обязательства:"]
    for row in rows:
        status = row.get("status", "")
        due = row.get("due_at", "")
        suffix = f" [{status}]" if status else ""
        if due:
            suffix += f" до {due}"
        parts.append(f"- {first_sentence(row.get('text', ''), 120)}{suffix}")
    return "\n".join(parts)


def record_turn(role: str, content: str, meta: dict | None = None) -> None:
    conn = _conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO thread_turns (ts, role, content, meta) VALUES (?, ?, ?, ?)",
        (
            datetime.now().isoformat(timespec="seconds"),
            (role or "?")[:24],
            normalize(content)[:8000],
            json.dumps(meta or {}, ensure_ascii=False)[:4000],
        ),
    )
    conn.commit()
    conn.close()


def _update_commitments_from_turn(user_message: str, assistant_reply: str, actions: list[dict] | None = None) -> None:
    user_message = normalize(user_message)
    assistant_reply = normalize(assistant_reply)
    actions_text = _compact_actions(actions)

    if user_message and (_is_open_loop(user_message) or _is_commitment(user_message)):
        add_commitment(
            user_message,
            status="requested",
            source="user",
            priority=2 if _is_open_loop(user_message) else 1,
            meta={"actions": actions_text},
        )

    if assistant_reply and _has_word(assistant_reply, _COMPLETION_WORDS):
        close_commitment_by_text(assistant_reply)


def ingest_turn(user_message: str = "", assistant_reply: str = "", actions: list[dict] | None = None) -> dict:
    user_message = normalize(user_message)
    assistant_reply = normalize(assistant_reply)
    actions_text = _compact_actions(actions)

    if user_message:
        record_turn("user", user_message, {"kind": "user"})
    if assistant_reply:
        record_turn("assistant", assistant_reply, {"kind": "assistant", "actions": actions_text})

    summary = _get_state("summary", "")
    snippets = []
    if summary:
        snippets.append(summary)
    if user_message:
        snippets.append(f"U: {first_sentence(user_message, 120)}")
    if assistant_reply:
        snippets.append(f"A: {first_sentence(assistant_reply, 120)}")
    if actions_text:
        snippets.append(f"Acts: {actions_text}")
    summary = " | ".join(snippets)
    if len(summary) > _SUMMARY_LIMIT:
        summary = summary[-_SUMMARY_LIMIT:]
    _set_state("summary", summary)

    loops = _load_loops()
    if user_message and _is_open_loop(user_message):
        loops.append({
            "text": first_sentence(user_message, 140),
            "user_ref": normalize(user_message)[:200],
            "added_at": datetime.now().isoformat(timespec="seconds"),
        })

    if assistant_reply and _has_word(assistant_reply, _COMPLETION_WORDS):
        just_added = loops[-1]["user_ref"] if (loops and _is_open_loop(user_message)) else None
        best_idx = -1
        best_score = 0
        for idx, loop in enumerate(loops):
            ref = loop.get("user_ref") or loop.get("text", "")
            if ref == just_added:
                continue
            score = _word_overlap(ref, assistant_reply)
            if score > best_score:
                best_score = score
                best_idx = idx
        if best_idx >= 0 and best_score >= 1:
            loops.pop(best_idx)

    loops = _dedupe_loops(loops)
    _save_loops(loops)
    _update_commitments_from_turn(user_message, assistant_reply, actions)

    return status()


def digest(max_chars: int = 700) -> str:
    summary = _get_state("summary", "")
    loops = _load_loops()
    commitments = _load_commitments(limit=5)
    parts = []
    if summary:
        parts.append("🧵 Поток:")
        parts.append(summary)
    if loops:
        parts.append("Открытые петли:")
        for loop in loops[:_LOOPS_LIMIT]:
            parts.append(f"- {loop.get('text', '')}")
    if commitments:
        parts.append("Обязательства:")
        for row in commitments:
            parts.append(f"- {first_sentence(row.get('text', ''), 120)} [{row.get('status', '')}]")
    text = "\n".join(parts)
    if len(text) > max_chars:
        text = text[: max_chars - 3] + "..."
    return text


def status() -> dict:
    conn = _conn()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM thread_turns")
    total_turns = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM thread_turns WHERE role='user'")
    user_turns = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM thread_turns WHERE role='assistant'")
    assistant_turns = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM thread_commitments")
    commitments_total = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM thread_commitments WHERE status IN ('requested','in_progress','pending')")
    commitments_open = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM thread_commitments WHERE status IN ('done','closed','cancelled')")
    commitments_closed = int(cur.fetchone()[0])
    conn.close()
    loops = _load_loops()
    open_commitments = _load_commitments(limit=_COMMITMENTS_LIMIT, status=None)
    return {
        "summary": _get_state("summary", ""),
        "open_loops": loops,
        "open_loops_count": len(loops),
        "commitments": open_commitments,
        "commitments_count": commitments_total,
        "commitments_open_count": commitments_open,
        "commitments_closed_count": commitments_closed,
        "total_turns": total_turns,
        "user_turns": user_turns,
        "assistant_turns": assistant_turns,
    }


def clear() -> None:
    _set_state("summary", "")
    _save_loops([])
    conn = _conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM thread_turns")
    cur.execute("DELETE FROM thread_commitments")
    conn.commit()
    conn.close()
