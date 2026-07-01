"""
core/evolve.py — само-развитие Среды (Improvement Pack v6).

Цикл: Среда смотрит на себя (модули, ошибки в логах, накопленные идеи) →
придумывает улучшение → реализует его как новый навык (через self_learn,
который валидирует и компилирует) → если успех, ФИКСИРУЕТ в git (коммит
самописанного навыка в репо) → пишет отчёт о развитии. По расписанию — ночью.

Предохранители (это самоизменение, поэтому строго):
  • новые способности добавляются ТОЛЬКО как изолированные навыки в core/learned/
    (ядро не переписывается автономно);
  • перед регистрацией — чёрный список + компиляция (см. self_learn);
  • каждый шаг логируется в data/evolution_log.json для отчёта и отката;
  • git-коммит — только при наличии GITHUB_TOKEN, в обычный репо проекта.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.request

logger = logging.getLogger("Evolve")

try:
    from config import DATA_DIR, SREDA_ROOT
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    SREDA_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_PATH = os.path.join(DATA_DIR, "evolution_log.json")

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
REPO_OWNER = os.getenv("SREDA_CODE_OWNER", "").strip()
REPO_NAME = os.getenv("SREDA_CODE_REPO", "sreda-assistant").strip()

IDEA_SYSTEM = (
    "Ты — инженер по саморазвитию ИИ-ассистента Среда. На входе — список уже "
    "существующих действий и недавние ошибки. Предложи ОДНО конкретное, "
    "небольшое и безопасное улучшение в виде нового действия-навыка (чистая "
    "функция, только requests + stdlib, без побочных эффектов на ОС). Верни "
    "СТРОГО JSON: {\"name\":\"snake_case\",\"description\":\"что делает и зачем\"}. "
    "Без текста вне JSON."
)


def _log_load() -> list[dict]:
    if os.path.exists(LOG_PATH):
        try:
            return json.load(open(LOG_PATH, encoding="utf-8"))
        except Exception:
            return []
    return []


def _log_add(entry: dict):
    log = _log_load()
    entry["ts"] = int(time.time())
    log.append(entry)
    json.dump(log, open(LOG_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def _existing_actions() -> list[str]:
    try:
        from core.actions_pro import PRO_ACTIONS
        return sorted(PRO_ACTIONS.keys())
    except Exception:
        return []


def _recent_errors(limit: int = 20) -> list[str]:
    errs = []
    logs_dir = os.path.join(DATA_DIR, "logs")
    try:
        for fn in sorted(os.listdir(logs_dir))[-3:]:
            with open(os.path.join(logs_dir, fn), encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if "ERROR" in line or "Traceback" in line:
                        errs.append(line.strip()[:200])
    except Exception:
        pass
    return errs[-limit:]


def _git_commit_learned(name: str) -> bool:
    """Закоммитить самописанный навык core/learned/<name>.py в репо."""
    if not GITHUB_TOKEN:
        return False
    path = os.path.join(SREDA_ROOT, "core", "learned", f"{name}.py")
    if not os.path.exists(path):
        return False
    api = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/contents/sreda/core/learned/{name}.py"
    headers = {"Authorization": f"Bearer {GITHUB_TOKEN}",
               "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "SredaEvolve/1.0"}
    content = base64.b64encode(open(path, "rb").read()).decode()
    sha = None
    try:
        req = urllib.request.Request(api, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            sha = json.load(r).get("sha")
    except Exception:
        sha = None
    payload = {"message": f"evolve: self-authored skill '{name}'", "content": content}
    if sha:
        payload["sha"] = sha
    try:
        req = urllib.request.Request(api, data=json.dumps(payload).encode(),
                                     headers={**headers, "Content-Type": "application/json"}, method="PUT")
        with urllib.request.urlopen(req, timeout=20):
            return True
    except Exception as e:
        logger.warning(f"git commit learned fail: {e}")
        return False


def cycle(deploy: bool = True) -> dict:
    """Один шаг саморазвития: идея → навык → тест → коммит → запись в лог."""
    from core.council_pro import _call_groq, JUDGE_MODEL
    from core import self_learn
    import re

    actions = _existing_actions()
    errs = _recent_errors()
    prompt = (f"Существующие действия ({len(actions)}): {', '.join(actions[:60])}\n"
              f"Недавние ошибки: {'; '.join(errs[:8]) or 'нет'}")
    try:
        raw = _call_groq([{"role": "system", "content": IDEA_SYSTEM},
                          {"role": "user", "content": prompt}],
                         model=JUDGE_MODEL, temperature=0.4, max_tokens=300)
        m = re.search(r"\{.*\}", raw, re.S)
        idea = json.loads(m.group(0)) if m else {}
    except Exception as e:
        return {"ok": False, "error": f"идея не сгенерирована: {e}"}

    name, desc = idea.get("name", ""), idea.get("description", "")
    if not name or not desc:
        return {"ok": False, "error": "пустая идея"}
    if name in actions:
        _log_add({"event": "skip", "name": name, "reason": "уже существует"})
        return {"ok": True, "skipped": True, "name": name}

    res = self_learn.author(name, desc)
    committed = False
    if res.get("ok") and deploy:
        committed = _git_commit_learned(name)
    _log_add({"event": "evolve", "name": name, "desc": desc[:200],
              "authored": res.get("ok"), "error": res.get("error"), "committed": committed})
    return {"ok": res.get("ok", False), "name": name, "desc": desc,
            "authored": res.get("ok"), "committed": committed, "error": res.get("error")}


def report(days: int = 7) -> str:
    """Отчёт о развитии за период."""
    log = _log_load()
    since = time.time() - days * 86400
    recent = [e for e in log if e.get("ts", 0) >= since]
    authored = [e for e in recent if e.get("event") == "evolve" and e.get("authored")]
    committed = [e for e in authored if e.get("committed")]
    lines = [f"# Отчёт о развитии Среды за {days} дн.", "",
             f"Попыток улучшений: {len([e for e in recent if e.get('event')=='evolve'])}",
             f"Новых навыков создано: {len(authored)}",
             f"Закоммичено в git: {len(committed)}", ""]
    for e in authored[-15:]:
        mark = "✅" if e.get("committed") else "•"
        lines.append(f"{mark} {e['name']} — {e.get('desc','')[:90]}")
    if not authored:
        lines.append("За период ничего нового не создано.")
    return "\n".join(lines)


def start_nightly(hour: int = 4):
    """Запускать цикл саморазвития раз в сутки (по умолчанию в 04:00)."""
    import threading
    import datetime

    def loop():
        while True:
            now = datetime.datetime.now()
            nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
            if nxt <= now:
                nxt += datetime.timedelta(days=1)
            time.sleep(max(60, (nxt - now).total_seconds()))
            try:
                r = cycle(deploy=True)
                from core import push_notify
                push_notify.send("Среда развилась", report(1)[:300])
                logger.info(f"nightly evolve: {r}")
            except Exception as e:
                logger.warning(f"nightly evolve fail: {e}")
    threading.Thread(target=loop, daemon=True, name="sreda-evolve").start()
    return f"evolve: ночной цикл в {hour:02d}:00"


if __name__ == "__main__":
    print(report(30))
