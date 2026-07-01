"""
Proactive Daemon — Среда сама думает за тебя.

Каждые N минут фоновый поток:
1. Снимает «контекст момента»: время, день недели, активная программа,
   календарь, последние сообщения, открытые задачи, текущие энергозатраты.
2. Прогоняет через «proactive brain» LLM — что СЕЙЧАС полезно сделать?
3. Если уверенность > порога — формирует Suggestion с приоритетом.
4. Suggestion пушится в UI (через socketio) и в очередь pending_suggestions.
5. Влад в HUD видит badge «3 идеи» — нажимает → принимает / откладывает.

Это то, что превращает Среду из реактивной в опережающую.
"""
import os
import time
import json
import sqlite3
import logging
import threading
from datetime import datetime
from typing import Optional
from config import DATA_DIR, DB_PATH, USER_NAME, ASSISTANT_NAME
from core.llm_router import query_llm

logger = logging.getLogger("Proactive")

SUGG_DB = os.path.join(DATA_DIR, "suggestions.db")


def _init():
    conn = sqlite3.connect(SUGG_DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS suggestions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts INTEGER,
        title TEXT,
        body TEXT,
        priority INTEGER,
        action_json TEXT,
        status TEXT DEFAULT 'pending',
        seen INTEGER DEFAULT 0
    )""")
    conn.commit()
    conn.close()


_init()


def _snapshot_context() -> dict:
    """Собирает контекст момента."""
    ctx = {
        "now": datetime.now().strftime("%Y-%m-%d %H:%M (%A)"),
        "user": USER_NAME,
    }
    # последние сообщения
    try:
        conn = sqlite3.connect(DB_PATH)
        rows = conn.execute("SELECT role, content FROM messages ORDER BY id DESC LIMIT 8").fetchall()
        ctx["recent_dialog"] = [{"role": r[0], "text": r[1][:200]} for r in reversed(rows)]
        conn.close()
    except Exception:
        ctx["recent_dialog"] = []
    # активная программа (Windows)
    try:
        import psutil
        ctx["top_processes"] = [
            p.info["name"]
            for p in sorted(psutil.process_iter(["name", "cpu_percent"]),
                            key=lambda x: x.info.get("cpu_percent", 0) or 0, reverse=True)[:5]
        ]
    except Exception:
        pass
    # календарь — заглушка
    return ctx


SYSTEM = """Ты — проактивная часть мозга Среды. Тебе показывают СНИМОК момента жизни Влада.
Твоя задача — придумать 0..3 ОПЕРЕЖАЮЩИХ действия, которые имеют смысл ПРЯМО СЕЙЧАС.

Хорошие примеры:
- «Сейчас 8:55, рабочий день начинается через 5 минут — собрать утренний бриф?»
- «Влад третий час подряд кодит, последний раз пил воду 4 часа назад — напомнить?»
- «В календаре через 30 мин звонок с Аней, в прошлый раз обсуждали X — подготовить контекст?»

Плохие примеры:
- общие пожелания, наставления, спам
- то что уже сделано в последних сообщениях
- то что вне сил Среды

Каждая идея — JSON с:
  title (короткий заголовок до 60 символов)
  body (1-2 предложения зачем и что)
  priority (1=низкий, 2=средний, 3=высокий)
  action (опционально: JSON с {"action": "...", "args": {...}} — что Среда сделает если Влад согласится)

Возвращай СТРОГО JSON-массив. Если ничего срочного — верни []."""


def think_once() -> list[dict]:
    ctx = _snapshot_context()
    prompt = SYSTEM + "\n\nСнимок:\n" + json.dumps(ctx, ensure_ascii=False, indent=2)
    raw = query_llm(prompt, max_tokens=600)
    try:
        s = raw.strip()
        if s.startswith("```"):
            s = s.split("```")[1]
            if s.startswith("json"):
                s = s[4:]
        suggestions = json.loads(s.strip())
        if not isinstance(suggestions, list):
            return []
    except Exception as e:
        logger.warning(f"proactive bad json: {e}")
        return []

    saved = []
    conn = sqlite3.connect(SUGG_DB)
    now = int(time.time())
    for s in suggestions[:3]:
        title = s.get("title", "").strip()
        if not title:
            continue
        body = s.get("body", "")
        prio = int(s.get("priority", 1))
        action = json.dumps(s.get("action"), ensure_ascii=False) if s.get("action") else None
        # антидубликат: тот же title за последний час
        dup = conn.execute("""SELECT id FROM suggestions WHERE title=? 
                              AND ts > ? AND status != 'rejected'""",
                           (title, now - 3600)).fetchone()
        if dup:
            continue
        conn.execute("""INSERT INTO suggestions (ts, title, body, priority, action_json)
                        VALUES (?, ?, ?, ?, ?)""",
                     (now, title, body, prio, action))
        saved.append({"title": title, "body": body, "priority": prio})
    conn.commit()
    conn.close()
    return saved


def pending() -> list[dict]:
    conn = sqlite3.connect(SUGG_DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""SELECT * FROM suggestions WHERE status='pending' 
                           ORDER BY priority DESC, ts DESC LIMIT 20""").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def mark(suggestion_id: int, status: str) -> str:
    conn = sqlite3.connect(SUGG_DB)
    conn.execute("UPDATE suggestions SET status=?, seen=1 WHERE id=?",
                 (status, suggestion_id))
    conn.commit()
    conn.close()
    return f"ok: {suggestion_id} → {status}"


# ============================================================
# Daemon
# ============================================================
_running = False


def start_daemon(interval_minutes: int = 30, on_new: Optional[callable] = None):
    """Фоновый поток-наблюдатель."""
    global _running
    if _running:
        return "уже работает"
    _running = True

    def loop():
        logger.info(f"Proactive daemon начал (интервал {interval_minutes} мин)")
        while _running:
            try:
                new = think_once()
                if new and on_new:
                    on_new(new)
                if new:
                    logger.info(f"Proactive: {len(new)} новых идей")
            except Exception as e:
                logger.exception(f"proactive iter error: {e}")
            for _ in range(interval_minutes * 60):
                if not _running:
                    break
                time.sleep(1)

    threading.Thread(target=loop, daemon=True, name="ProactiveDaemon").start()
    return f"стартовал, интервал {interval_minutes} мин"


def stop_daemon():
    global _running
    _running = False
    return "остановлен"


def is_running() -> bool:
    """Активен ли фоновый proactive-daemon."""
    return bool(_running)
