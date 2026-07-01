"""
Workflow Engine — no-code автоматизация.

Workflow = YAML файл в sreda/workflows/<name>.yaml:

    name: morning_brief
    trigger:
      type: cron
      at: "08:30"
    steps:
      - action: web_news
        args: {topic: "AI security", limit: 5}
        save_as: news
      - action: weather
        args: {city: "Moscow"}
        save_as: weather
      - action: tts
        args:
          text: "Доброе утро! Сегодня {{weather}}. Главные новости: {{news}}"

Триггеры:
- cron: ежедневно в HH:MM
- interval: каждые N минут
- file_change: при изменении файла
- on_event: внутреннее событие (proactive_suggestion, error_logged...)
- webhook: HTTP POST на /webhook/<name>

Все steps выполняются последовательно. Результат предыдущего шага
доступен в args следующего как {{save_as_имя}}.
"""
import os
import re
import time
import json
import logging
import threading
from typing import Optional
from datetime import datetime
from config import SREDA_ROOT, DATA_DIR
from core.actions import execute_action

logger = logging.getLogger("Workflow")

WORKFLOWS_DIR = os.path.join(SREDA_ROOT, "workflows")
os.makedirs(WORKFLOWS_DIR, exist_ok=True)


def _load_yaml(path: str) -> Optional[dict]:
    try:
        import yaml
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except Exception as e:
        logger.warning(f"workflow load fail {path}: {e}")
        return None


def discover() -> list[dict]:
    out = []
    if not os.path.isdir(WORKFLOWS_DIR):
        return out
    for f in os.listdir(WORKFLOWS_DIR):
        if not (f.endswith(".yaml") or f.endswith(".yml")):
            continue
        wf = _load_yaml(os.path.join(WORKFLOWS_DIR, f))
        if wf and wf.get("name") and wf.get("steps"):
            wf["_path"] = os.path.join(WORKFLOWS_DIR, f)
            out.append(wf)
    return out


def _substitute(template: str, ctx: dict) -> str:
    """Заменяет {{name}} на значения из ctx."""
    if not isinstance(template, str):
        return template
    def repl(m):
        key = m.group(1).strip()
        val = ctx.get(key, "")
        if isinstance(val, (dict, list)):
            return json.dumps(val, ensure_ascii=False)
        return str(val)
    return re.sub(r"\{\{(.*?)\}\}", repl, template)


def _expand_args(args, ctx):
    if isinstance(args, dict):
        return {k: _expand_args(v, ctx) for k, v in args.items()}
    if isinstance(args, list):
        return [_expand_args(v, ctx) for v in args]
    if isinstance(args, str):
        return _substitute(args, ctx)
    return args


def run_workflow(wf: dict) -> dict:
    """Выполняет один workflow."""
    name = wf.get("name", "unnamed")
    ctx: dict = {}
    results = []
    logger.info(f"▶ workflow {name} start")
    for i, step in enumerate(wf.get("steps", [])):
        action = step.get("action")
        args = _expand_args(step.get("args", {}), ctx)
        save_as = step.get("save_as")
        try:
            result = execute_action(action, **args)
        except Exception as e:
            result = f"step error: {e}"
        results.append({"step": i, "action": action, "result": str(result)[:300]})
        if save_as:
            ctx[save_as] = result
    logger.info(f"✓ workflow {name} done")
    return {"name": name, "results": results, "context": {k: str(v)[:200] for k, v in ctx.items()}}


# ============================================================
# Trigger loop
# ============================================================
_running = False
_last_run: dict[str, str] = {}


def _matches_cron(wf: dict, now: datetime) -> bool:
    trig = wf.get("trigger", {})
    if trig.get("type") != "cron":
        return False
    at = trig.get("at", "")
    if not re.match(r"^\d{1,2}:\d{2}$", at):
        return False
    key = f"{wf['name']}:{now.strftime('%Y-%m-%d')}"
    if _last_run.get(key):
        return False
    hh, mm = at.split(":")
    if now.hour == int(hh) and now.minute == int(mm):
        _last_run[key] = now.isoformat()
        return True
    return False


def _matches_interval(wf: dict, now: datetime) -> bool:
    trig = wf.get("trigger", {})
    if trig.get("type") != "interval":
        return False
    minutes = int(trig.get("minutes", 60))
    key = wf["name"]
    last = _last_run.get(key)
    if not last:
        _last_run[key] = now.isoformat()
        return True
    last_dt = datetime.fromisoformat(last)
    if (now - last_dt).total_seconds() >= minutes * 60:
        _last_run[key] = now.isoformat()
        return True
    return False


def start_engine():
    """Фоновый поток, проверяющий триггеры каждые 30 секунд."""
    global _running
    if _running:
        return
    _running = True

    def loop():
        logger.info("Workflow engine started")
        while _running:
            try:
                now = datetime.now()
                for wf in discover():
                    if _matches_cron(wf, now) or _matches_interval(wf, now):
                        try:
                            run_workflow(wf)
                        except Exception as e:
                            logger.exception(f"wf {wf.get('name')} error: {e}")
            except Exception as e:
                logger.exception(f"wf engine error: {e}")
            time.sleep(30)

    threading.Thread(target=loop, daemon=True, name="WorkflowEngine").start()


def run_by_name(name: str) -> dict:
    for wf in discover():
        if wf.get("name") == name:
            return run_workflow(wf)
    return {"error": f"workflow '{name}' не найден"}
