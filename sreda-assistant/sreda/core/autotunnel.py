"""
core/autotunnel.py — авто-тоннель + самопубликация адреса (Pack v3.1).

Цель: убрать ручной запуск cloudflared и копипасту адреса. Среда сама:
  1. находит/скачивает cloudflared,
  2. поднимает quick-tunnel на http://localhost:5000,
  3. вылавливает выданный https://*.trycloudflare.com,
  4. публикует его в GitHub (файл endpoint.json в публичном репо sreda-remote)
     через GITHUB_TOKEN. PWA читает raw-версию этого файла и подключается сама.

Токен доступа (SREDA_REMOTE_TOKEN) в endpoint.json НЕ кладём — репо публичный.
Токен пользователь вводит на телефоне один раз (или получает одноразовую ссылку
вида .../#t=ТОКЕН). Так «одна ссылка» работает, но доступ остаётся закрытым.

Запускается из app.py в фоне, не блокирует старт. Падение тоннеля не роняет
Среду — просто не будет авто-адреса, останется локальный доступ.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import stat
import subprocess
import threading
import time
import urllib.request

logger = logging.getLogger("AutoTunnel")

PORT = int(os.getenv("SERVER_PORT", "5000"))
LOCAL_URL = f"http://localhost:{PORT}"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
# Репо, в котором лежит PWA и куда публикуем endpoint.json.
PUBLISH_OWNER = os.getenv("SREDA_PUBLISH_OWNER", "").strip()
PUBLISH_REPO = os.getenv("SREDA_PUBLISH_REPO", "sreda-remote").strip()
PUBLISH_PATH = "endpoint.json"
ENABLED = os.getenv("SREDA_AUTOTUNNEL", "1") == "1"

_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

STATE: dict = {"url": None, "started_ts": None, "published": False, "error": None}


def _cloudflared_path() -> str | None:
    """Найти cloudflared в PATH или в локальной папке Среды; иначе None."""
    found = shutil.which("cloudflared") or shutil.which("cloudflared.exe")
    if found:
        return found
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")
    cand = os.path.join(base, "cloudflared.exe" if platform.system() == "Windows" else "cloudflared")
    return cand if os.path.exists(cand) else None


def _download_cloudflared() -> str | None:
    """Скачать cloudflared в sreda/bin/ (best-effort, по официальным релизам)."""
    sysname = platform.system()
    machine = platform.machine().lower()
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")
    os.makedirs(base, exist_ok=True)
    if sysname == "Windows":
        url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
        dest = os.path.join(base, "cloudflared.exe")
    elif sysname == "Darwin":
        url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-amd64.tgz"
        dest = os.path.join(base, "cloudflared")  # tgz, ниже не распаковываем — просим вручную
    else:
        arch = "arm64" if "aarch64" in machine or "arm64" in machine else "amd64"
        url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-{arch}"
        dest = os.path.join(base, "cloudflared")
    if sysname == "Darwin":
        logger.warning("macOS: установи cloudflared через `brew install cloudflared` — авто-скачивание .tgz пропущено.")
        return None
    try:
        logger.info(f"Скачиваю cloudflared: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "Sreda/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f)
        if sysname != "Windows":
            os.chmod(dest, os.stat(dest).st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
        logger.info(f"cloudflared готов: {dest}")
        return dest
    except Exception as e:
        logger.warning(f"Не смог скачать cloudflared: {e}")
        return None


def _publish(url: str) -> bool:
    """Записать endpoint.json в публичный репо через GitHub Contents API."""
    if not GITHUB_TOKEN:
        logger.warning("GITHUB_TOKEN не задан — адрес не публикуется (введёшь вручную в PWA).")
        return False
    api = f"https://api.github.com/repos/{PUBLISH_OWNER}/{PUBLISH_REPO}/contents/{PUBLISH_PATH}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Sreda/1.0",
    }
    body = json.dumps({"url": url, "updated": int(time.time())},
                      ensure_ascii=False, indent=2).encode("utf-8")
    import base64
    content_b64 = base64.b64encode(body).decode("ascii")
    # нужен sha, если файл уже есть
    sha = None
    try:
        req = urllib.request.Request(api, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            sha = json.load(r).get("sha")
    except Exception:
        sha = None
    payload = {"message": f"autotunnel: {url}", "content": content_b64}
    if sha:
        payload["sha"] = sha
    try:
        req = urllib.request.Request(api, data=json.dumps(payload).encode(),
                                     headers={**headers, "Content-Type": "application/json"},
                                     method="PUT")
        with urllib.request.urlopen(req, timeout=20) as r:
            ok = r.status in (200, 201)
        logger.info(f"endpoint.json опубликован: {url}")
        return ok
    except Exception as e:
        logger.warning(f"Публикация endpoint.json не удалась: {e}")
        return False


def _run():
    cf = _cloudflared_path() or _download_cloudflared()
    if not cf:
        STATE["error"] = "cloudflared недоступен"
        logger.warning("Авто-тоннель пропущен: нет cloudflared.")
        return
    while True:
        try:
            logger.info("Поднимаю Cloudflare quick-tunnel…")
            proc = subprocess.Popen(
                [cf, "tunnel", "--url", LOCAL_URL, "--no-autoupdate"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
            )
            STATE["started_ts"] = int(time.time())
            url_found = None
            for line in proc.stdout:  # type: ignore[union-attr]
                m = _URL_RE.search(line)
                if m and not url_found:
                    url_found = m.group(0)
                    STATE["url"] = url_found
                    STATE["error"] = None
                    logger.info(f"Тоннель поднят: {url_found}")
                    STATE["published"] = _publish(url_found)
            # поток завершился — тоннель упал, перезапуск
            proc.wait()
            logger.warning("Тоннель закрылся, перезапуск через 5с…")
            time.sleep(5)
        except Exception as e:
            STATE["error"] = str(e)
            logger.warning(f"Авто-тоннель сбой: {e}")
            time.sleep(10)


def start() -> str:
    """Запустить авто-тоннель в фоне. Возвращает короткий статус."""
    if not ENABLED:
        return "autotunnel: выкл (SREDA_AUTOTUNNEL=0)"
    t = threading.Thread(target=_run, daemon=True, name="sreda-autotunnel")
    t.start()
    return "autotunnel: запущен в фоне"


def status() -> dict:
    return dict(STATE)
