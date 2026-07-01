"""
core/cloud_sync.py — облачный мозг/память Среды (Improvement Pack v5).

Идея «0 байт на ПК»: всё состояние Среды (память, факты, цели, задачи, профиль)
живёт в облаке, а на ПК — лишь временный кэш, который можно стереть. Бэкенд
хранилища — приватный GitHub-репозиторий (бесплатно, версионируется, доступен
отовсюду). Среда push'ит состояние в облако и pull'ит на любом устройстве.

Это не替 база данных в реальном времени, а надёжная синхронизация снапшотов
ключевых файлов состояния. Для «настоящего нуля» данные можно хранить ТОЛЬКО
в облаке и подтягивать в ОЗУ при старте (cache_dir на ramdisk/temp).

Нужен GITHUB_TOKEN. Репо состояния задаётся через env SREDA_STATE_OWNER /
SREDA_STATE_REPO (по умолчанию не задано).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.request

logger = logging.getLogger("CloudSync")

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
STATE_OWNER = os.getenv("SREDA_STATE_OWNER", "").strip()
STATE_REPO = os.getenv("SREDA_STATE_REPO", "sreda-brain").strip()
API = "https://api.github.com"

try:
    from config import DATA_DIR
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

# Файлы состояния, которые синхронизируем (относительно DATA_DIR).
STATE_FILES = [
    "goals.json", "tasks.json", "profile.json", "push_subs.json",
    "vapid.json",
]


def _headers():
    return {"Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "SredaCloudSync/1.0"}


def _req(method, url, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={**_headers(),
                                **({"Content-Type": "application/json"} if data else {})}, method=method)
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.status, json.load(r) if r.status != 204 else {}


def _ensure_repo() -> bool:
    if not GITHUB_TOKEN:
        logger.warning("GITHUB_TOKEN не задан — облачная синхронизация выключена.")
        return False
    try:
        _req("GET", f"{API}/repos/{STATE_OWNER}/{STATE_REPO}")
        return True
    except Exception:
        try:
            _req("POST", f"{API}/user/repos",
                 {"name": STATE_REPO, "private": True, "auto_init": True,
                  "description": "Среда — облачный мозг (состояние/память)"})
            return True
        except Exception as e:
            logger.warning(f"не смог создать репо состояния: {e}")
            return False


def push(files: list[str] = None) -> dict:
    """Залить файлы состояния в облако (Contents API, по одному)."""
    if not _ensure_repo():
        return {"ok": False, "error": "нет GITHUB_TOKEN/репо"}
    files = files or STATE_FILES
    pushed = []
    for name in files:
        path = os.path.join(DATA_DIR, name)
        if not os.path.exists(path):
            continue
        content = base64.b64encode(open(path, "rb").read()).decode()
        url = f"{API}/repos/{STATE_OWNER}/{STATE_REPO}/contents/state/{name}"
        sha = None
        try:
            _, info = _req("GET", url)
            sha = info.get("sha")
        except Exception:
            sha = None
        payload = {"message": f"sync {name} @ {int(time.time())}", "content": content}
        if sha:
            payload["sha"] = sha
        try:
            _req("PUT", url, payload)
            pushed.append(name)
        except Exception as e:
            logger.debug(f"push {name} fail: {e}")
    return {"ok": True, "pushed": pushed, "ts": int(time.time())}


def pull(files: list[str] = None) -> dict:
    """Скачать файлы состояния из облака в DATA_DIR (перезаписывает локальные)."""
    if not GITHUB_TOKEN:
        return {"ok": False, "error": "нет GITHUB_TOKEN"}
    files = files or STATE_FILES
    pulled = []
    for name in files:
        url = f"{API}/repos/{STATE_OWNER}/{STATE_REPO}/contents/state/{name}"
        try:
            _, info = _req("GET", url)
            raw = base64.b64decode(info["content"])
            os.makedirs(DATA_DIR, exist_ok=True)
            open(os.path.join(DATA_DIR, name), "wb").write(raw)
            pulled.append(name)
        except Exception:
            pass
    return {"ok": True, "pulled": pulled}


def status() -> dict:
    return {"enabled": bool(GITHUB_TOKEN), "repo": f"{STATE_OWNER}/{STATE_REPO}",
            "files": STATE_FILES}


def start_autosync(interval_min: int = 10):
    """Фоновая периодическая выгрузка состояния в облако."""
    import threading
    if not GITHUB_TOKEN:
        return "cloud_sync: выкл (нет GITHUB_TOKEN)"
    def loop():
        while True:
            time.sleep(max(60, interval_min * 60))
            try:
                push()
            except Exception as e:
                logger.debug(f"autosync fail: {e}")
    threading.Thread(target=loop, daemon=True, name="sreda-cloudsync").start()
    return f"cloud_sync: автосинк каждые {interval_min} мин"


if __name__ == "__main__":
    print(json.dumps(status(), ensure_ascii=False))
