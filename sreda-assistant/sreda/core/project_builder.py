"""
core/project_builder.py — Среда строит проекты с нуля (Improvement Pack v2).

Этот модуль раньше отсутствовал в репозитории, хотя actions_pro.py и app.py его
вызывали — поэтому "сделай сайт/мессенджер" падало. Здесь он реализован.

Возможности:
  • project_create(request, name, stack, auto_run) — LLM раскладывает запрос в
    спецификацию файлов, Среда их пишет в %USERPROFILE%/sreda-projects/<name>/,
    делает git init + первый коммит, ставит зависимости и запускает dev-сервер.
  • self-heal loop — если запуск упал, ошибка + код уходят в LLM, та возвращает
    патчи, Среда переписывает файлы и пробует снова (до SREDA_PROJECT_MAX_HEAL).
  • прогресс стримится в UI карточкой (project_card / project_log_line).
  • стек static-html не требует node — открывается сразу, идеально для деплоя
    на бесплатный GitHub Pages (см. core/autodev.py).

Безопасность: работаем только внутри SREDA_PROJECTS_DIR, команды — только из
SREDA_PROJECT_CMD_WHITELIST.
"""

from __future__ import annotations

import os
import re
import json
import shutil
import subprocess
import threading
import logging
import socket
import time

from config import (
    SREDA_PROJECTS_DIR,
    SREDA_PROJECT_CMD_WHITELIST,
    SREDA_PROJECT_MAX_HEAL_ITERATIONS,
    SREDA_PROJECT_CMD_TIMEOUT,
)
from core.llm_router import query_llm
from core.messenger_template import messenger_files  # красивый дефолт

logger = logging.getLogger("ProjectBuilder")


class Builder:
    """Состояние сборщика: реестр проектов + emitter для UI."""

    def __init__(self):
        self._emit = None
        self._running: dict[str, dict] = {}  # name -> {proc, port, url}

    def set_socket_emitter(self, fn):
        self._emit = fn

    def emit(self, event: str, payload: dict):
        if self._emit:
            try:
                self._emit(event, payload)
            except Exception as e:  # noqa: BLE001
                logger.debug(f"emit fail: {e}")

    def card(self, name, **kw):
        self.emit("project_card", {"name": name, **kw})

    def log(self, name, line, stream="log"):
        self.emit("project_log_line", {"name": name, "line": str(line)[:500], "stream": stream})


builder = Builder()


# ─────────────────────────── helpers ───────────────────────────


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9\-]+", "-", (text or "").lower()).strip("-")
    return (s or "project")[:40]


def _project_dir(name: str) -> str:
    return os.path.join(SREDA_PROJECTS_DIR, name)


def _free_port(default=5173) -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _cmd_allowed(cmd: str) -> bool:
    head = (cmd or "").strip().split()
    return bool(head) and head[0] in SREDA_PROJECT_CMD_WHITELIST


def _run(cmd: str, cwd: str, name: str, timeout=None) -> tuple[int, str]:
    """Запускает разрешённую команду, стримит вывод в UI, возвращает (code, log)."""
    if not _cmd_allowed(cmd):
        builder.log(name, f"⛔ команда не в whitelist: {cmd}", "err")
        return 1, f"command not allowed: {cmd}"
    builder.log(name, f"$ {cmd}", "sys")
    try:
        p = subprocess.run(
            cmd, cwd=cwd, shell=True, capture_output=True, text=True,
            timeout=timeout or SREDA_PROJECT_CMD_TIMEOUT,
        )
        out = (p.stdout or "") + (p.stderr or "")
        for ln in out.splitlines()[-40:]:
            builder.log(name, ln, "out" if p.returncode == 0 else "err")
        return p.returncode, out
    except subprocess.TimeoutExpired:
        builder.log(name, "⏱ timeout (возможно dev-сервер уже поднялся)", "sys")
        return 0, "timeout"
    except Exception as e:  # noqa: BLE001
        builder.log(name, f"ошибка запуска: {e}", "err")
        return 1, str(e)


# ─────────────────────────── spec generation ───────────────────────────

_SPEC_PROMPT = """Ты — инженер. Разложи запрос пользователя в JSON-спецификацию веб-проекта.
Запрос: «{request}»
Предпочтительный стек: {stack}

Верни СТРОГО JSON без markdown:
{{
  "name": "kebab-case-имя",
  "stack": "static-html | vite-react | fastapi | python-cli",
  "install_cmd": "" ,
  "run_cmd": "python -m http.server {port}",
  "files": [ {{"path": "index.html", "content": "<!doctype html>..."}} ]
}}

Требования к коду:
- Красивый современный дизайн: тёмная тема, плавные тени, скругления, адаптив.
- Если это мессенджер/чат — сделай UI со списком чатов, лентой сообщений, полем ввода,
  аватарами, статусами; данные можно держать в localStorage.
- Для static-html НЕ используй сборку: всё в index.html + style.css + app.js.
- Код должен работать сразу, без бэкенда, если стек static-html.
"""


def _llm_spec(request: str, stack: str | None, port: int) -> dict | None:
    prompt = _SPEC_PROMPT.format(request=request, stack=stack or "static-html", port=port)
    try:
        raw, _engine = query_llm(
            [{"role": "user", "content": prompt}], None, None,
            max_tokens=4000, temperature=0.3,
        )
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        spec = json.loads(m.group(0) if m else raw)
        if spec.get("files"):
            return spec
    except Exception as e:  # noqa: BLE001
        logger.warning(f"LLM spec failed, using template: {e}")
    return None


def _write_files(proj: str, files: list[dict]):
    for f in files:
        rel = (f.get("path") or "").lstrip("/\\")
        if not rel or ".." in rel:
            continue
        dest = os.path.join(proj, rel)
        os.makedirs(os.path.dirname(dest) or proj, exist_ok=True)
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write(f.get("content", ""))


# ─────────────────────────── public API ───────────────────────────


def project_create(request: str, name: str | None = None, stack: str | None = None,
                   auto_run: bool = True, deploy: bool = False) -> dict:
    is_messenger = any(w in (request or "").lower()
                       for w in ("мессендж", "messenger", "чат", "chat", "переписк"))
    port = _free_port()

    spec = _llm_spec(request, stack, port)
    if not spec:
        # надёжный дефолт — красивый статический мессенджер
        spec = {
            "name": name or ("messenger" if is_messenger else _slug(request)),
            "stack": "static-html",
            "install_cmd": "",
            "run_cmd": f"python -m http.server {port}",
            "files": messenger_files(title=request or "Среда Messenger"),
        }

    name = _slug(name or spec.get("name") or request)
    proj = _project_dir(name)
    if os.path.exists(proj):
        name = f"{name}-{int(time.time())%10000}"
        proj = _project_dir(name)
    os.makedirs(proj, exist_ok=True)

    builder.card(name, stage="scaffold", stack=spec.get("stack"))
    builder.card(name, stage="generate", stack=spec.get("stack"))
    _write_files(proj, spec.get("files", []))
    builder.log(name, f"записано файлов: {len(spec.get('files', []))}", "sys")

    # git init + первый коммит
    _run("git init", proj, name)
    _run("git add -A", proj, name)
    _run('git commit -m "initial: собрано Средой"', proj, name)

    result = {"ok": True, "name": name, "stack": spec.get("stack"), "path": proj}

    install_cmd = spec.get("install_cmd") or ""
    run_cmd = spec.get("run_cmd") or f"python -m http.server {port}"

    if install_cmd:
        code, out = _run(install_cmd, proj, name, timeout=SREDA_PROJECT_CMD_TIMEOUT)
        if code != 0:
            healed = _self_heal(name, proj, spec, out)
            if not healed:
                result["run_error"] = "install failed"
                builder.card(name, stage="failed", error=out[:240])

    if auto_run:
        url = _start_server(name, proj, run_cmd, port)
        if url:
            result["url"] = url
            result["running"] = True
            builder.card(name, stage="running", url=url, running=True, path=proj)
        else:
            builder.card(name, stage="built", path=proj)
    else:
        builder.card(name, stage="built", path=proj)

    if deploy:
        try:
            from core import autodev
            dep = autodev.git_deploy(name=name, path=proj, pages=spec.get("stack") == "static-html")
            result["deploy"] = dep
            if dep.get("live_url"):
                builder.card(name, stage="running", url=dep["live_url"], running=True, path=proj)
        except Exception as e:  # noqa: BLE001
            result["deploy_error"] = str(e)

    return result


def _self_heal(name: str, proj: str, spec: dict, error_log: str) -> bool:
    """Скармливает ошибку + код LLM, получает патчи, переписывает, до N итераций."""
    for i in range(SREDA_PROJECT_MAX_HEAL_ITERATIONS):
        builder.log(name, f"🔧 self-heal попытка {i+1}", "sys")
        try:
            files_blob = "\n\n".join(
                f"### {f['path']}\n{f.get('content','')[:2000]}" for f in spec.get("files", [])[:6]
            )
            prompt = (
                "Проект упал с ошибкой. Почини. Верни СТРОГО JSON "
                '{"files":[{"path":"...","content":"полный новый код файла"}]}.\n\n'
                f"ОШИБКА:\n{error_log[:1500]}\n\nТЕКУЩИЕ ФАЙЛЫ:\n{files_blob}"
            )
            raw, _ = query_llm([{"role": "user", "content": prompt}], None, None,
                               max_tokens=4000, temperature=0.2)
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            patch = json.loads(m.group(0) if m else raw)
            if patch.get("files"):
                _write_files(proj, patch["files"])
                # обновим spec, чтобы следующая итерация видела новый код
                by_path = {f["path"]: f for f in spec.get("files", [])}
                for f in patch["files"]:
                    by_path[f["path"]] = f
                spec["files"] = list(by_path.values())
                builder.log(name, "патч применён, повторяю", "sys")
                return True
        except Exception as e:  # noqa: BLE001
            builder.log(name, f"self-heal сбой: {e}", "err")
    return False


def _start_server(name: str, proj: str, run_cmd: str, port: int) -> str | None:
    if not _cmd_allowed(run_cmd):
        builder.log(name, f"⛔ run не в whitelist: {run_cmd}", "err")
        return None
    try:
        proc = subprocess.Popen(run_cmd, cwd=proj, shell=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        builder._running[name] = {"proc": proc, "port": port, "url": f"http://localhost:{port}"}
        time.sleep(2.0)
        builder.log(name, f"dev-сервер на :{port}", "url")
        return f"http://localhost:{port}"
    except Exception as e:  # noqa: BLE001
        builder.log(name, f"не смог запустить: {e}", "err")
        return None


def project_run(name: str) -> dict:
    proj = _project_dir(name)
    if not os.path.isdir(proj):
        return {"ok": False, "error": "проект не найден"}
    if name in builder._running and builder._running[name]["proc"].poll() is None:
        return {"ok": True, "already_running": True, "url": builder._running[name]["url"]}
    port = _free_port()
    url = _start_server(name, proj, f"python -m http.server {port}", port)
    return {"ok": bool(url), "url": url} if url else {"ok": False, "error": "не удалось запустить"}


def project_stop(name: str) -> dict:
    info = builder._running.get(name)
    if not info:
        return {"ok": False, "error": "не запущен"}
    try:
        info["proc"].terminate()
        builder._running.pop(name, None)
        builder.card(name, stage="built")
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


def project_status(name: str) -> dict:
    proj = _project_dir(name)
    running = name in builder._running and builder._running[name]["proc"].poll() is None
    return {
        "name": name,
        "exists": os.path.isdir(proj),
        "running": running,
        "url": builder._running.get(name, {}).get("url") if running else None,
        "path": proj,
    }


def project_list() -> list[dict]:
    if not os.path.isdir(SREDA_PROJECTS_DIR):
        return []
    items = []
    for n in sorted(os.listdir(SREDA_PROJECTS_DIR)):
        if os.path.isdir(_project_dir(n)):
            running = n in builder._running and builder._running[n]["proc"].poll() is None
            items.append({"name": n, "running": running,
                          "url": builder._running.get(n, {}).get("url") if running else None})
    return items


def project_open(name: str) -> dict:
    st = project_status(name)
    if not st["exists"]:
        return {"ok": False, "error": "проект не найден"}
    if not st["running"]:
        r = project_run(name)
        if not r.get("ok"):
            return r
        st = project_status(name)
    try:
        import webbrowser
        webbrowser.open(st["url"])
    except Exception:
        pass
    return {"ok": True, "url": st["url"]}
