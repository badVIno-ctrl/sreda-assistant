"""
core/orchestrator.py — параллельный менеджер задач Среды (Improvement Pack v5).

Среда больше не делает дела по очереди. Оркестратор держит очередь задач,
гоняет их в пуле воркеров ОДНОВРЕМЕННО, ведёт статусы/приоритеты, умеет
фоновые долгие задачи и переживает перезапуск (состояние в data/tasks.json).

Задача — это либо вызов mind_graph.think(goal) (умное многошаговое решение),
либо прямой вызов действия из core.actions. Результаты складываются в задачу,
по готовности можно слать пуш.

API:
    submit(goal, kind="think"|"action", action=None, args=None, priority=5) -> task_id
    status(task_id) / list_tasks(state=None) / result(task_id) / cancel(task_id)
    start(workers=3) — поднять воркеров (идемпотентно)
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import uuid

logger = logging.getLogger("Orchestrator")

try:
    from config import DATA_DIR
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
TASKS_PATH = os.path.join(DATA_DIR, "tasks.json")

_LOCK = threading.Lock()
_TASKS: dict[str, dict] = {}
_QUEUE: "queue.PriorityQueue" = queue.PriorityQueue()
_WORKERS: list[threading.Thread] = []
_STARTED = False
_SEQ = 0


def _persist():
    try:
        with open(TASKS_PATH, "w", encoding="utf-8") as f:
            json.dump(list(_TASKS.values()), f, ensure_ascii=False)
    except Exception as e:
        logger.debug(f"persist fail: {e}")


def _load():
    global _TASKS
    if os.path.exists(TASKS_PATH):
        try:
            data = json.load(open(TASKS_PATH, encoding="utf-8"))
            _TASKS = {t["id"]: t for t in data}
        except Exception:
            _TASKS = {}


def submit(goal: str, kind: str = "think", action: str = None,
           args: dict = None, priority: int = 5) -> str:
    """Поставить задачу в очередь. priority: меньше = важнее (1 высш., 9 низш.)."""
    global _SEQ
    tid = uuid.uuid4().hex[:10]
    task = {
        "id": tid, "goal": goal, "kind": kind, "action": action,
        "args": args or {}, "priority": int(priority),
        "state": "queued", "created": int(time.time()),
        "started": None, "finished": None, "result": None, "error": None,
    }
    with _LOCK:
        _TASKS[tid] = task
        _SEQ += 1
        _QUEUE.put((int(priority), _SEQ, tid))
        _persist()
    if not _STARTED:
        start()
    logger.info(f"task {tid} queued: {goal[:60]}")
    return tid


def _execute(task: dict):
    kind = task.get("kind")
    if kind == "action" and task.get("action"):
        from core.actions import execute_action
        return str(execute_action(task["action"], **(task.get("args") or {})))
    # по умолчанию — умное многошаговое решение
    from core import mind_graph
    res = mind_graph.think(task["goal"], context=(task.get("args") or {}).get("context", ""))
    return res.get("final") if isinstance(res, dict) else str(res)


def _worker(idx: int):
    while True:
        try:
            _prio, _seq, tid = _QUEUE.get(timeout=1.0)
        except queue.Empty:
            continue
        with _LOCK:
            task = _TASKS.get(tid)
            if not task or task["state"] in ("cancelled", "done", "error"):
                _QUEUE.task_done(); continue
            task["state"] = "running"; task["started"] = int(time.time())
            _persist()
        try:
            out = _execute(task)
            with _LOCK:
                task["result"] = out[:8000] if isinstance(out, str) else out
                task["state"] = "done"; task["finished"] = int(time.time())
                _persist()
            logger.info(f"task {tid} done")
            _maybe_push(task, ok=True)
        except Exception as e:
            with _LOCK:
                task["error"] = str(e)[:500]; task["state"] = "error"
                task["finished"] = int(time.time()); _persist()
            logger.warning(f"task {tid} error: {e}")
            _maybe_push(task, ok=False)
        finally:
            _QUEUE.task_done()


def _maybe_push(task: dict, ok: bool):
    if not (task.get("args") or {}).get("notify"):
        return
    try:
        from core import push_notify
        msg = (task["result"][:120] if ok and isinstance(task.get("result"), str) else (task.get("error") or ""))
        push_notify.send("Задача готова" if ok else "Задача упала", f"{task['goal'][:60]}: {msg}")
    except Exception:
        pass


def start(workers: int = 3) -> str:
    global _STARTED
    with _LOCK:
        if _STARTED:
            return f"orchestrator: уже работает ({len(_WORKERS)} воркеров)"
        _load()
        # перезапустить «зависшие» running как queued
        global _SEQ
        for t in _TASKS.values():
            if t["state"] in ("queued", "running"):
                t["state"] = "queued"
                _SEQ += 1
                _QUEUE.put((t.get("priority", 5), _SEQ, t["id"]))
        for i in range(workers):
            th = threading.Thread(target=_worker, args=(i,), daemon=True, name=f"sreda-worker-{i}")
            th.start(); _WORKERS.append(th)
        _STARTED = True
    return f"orchestrator: запущен ({workers} воркеров)"


def status(task_id: str) -> dict:
    with _LOCK:
        return dict(_TASKS.get(task_id) or {"error": "нет такой задачи"})


def result(task_id: str):
    with _LOCK:
        t = _TASKS.get(task_id) or {}
        return t.get("result") or t.get("error") or f"состояние: {t.get('state')}"


def list_tasks(state: str = None) -> list[dict]:
    with _LOCK:
        items = list(_TASKS.values())
    if state:
        items = [t for t in items if t["state"] == state]
    items.sort(key=lambda t: t["created"], reverse=True)
    return [{"id": t["id"], "goal": t["goal"][:70], "state": t["state"],
             "priority": t["priority"]} for t in items[:50]]


def cancel(task_id: str) -> dict:
    with _LOCK:
        t = _TASKS.get(task_id)
        if not t:
            return {"ok": False, "error": "нет такой задачи"}
        if t["state"] in ("queued", "running"):
            t["state"] = "cancelled"; _persist()
        return {"ok": True, "state": t["state"]}


if __name__ == "__main__":
    start(workers=2)
    a = submit("Придумай 3 названия для бота-помощника", kind="think", priority=2)
    b = submit("Назови 3 риска открытия порта наружу", kind="think", priority=2)
    print("submitted", a, b)
    for _ in range(60):
        st = [t["state"] for t in (_TASKS[a], _TASKS[b])]
        if all(s in ("done", "error") for s in st):
            break
        time.sleep(1)
    print("A:", result(a)[:200])
    print("B:", result(b)[:200])
