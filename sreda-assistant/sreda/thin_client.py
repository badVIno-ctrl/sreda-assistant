"""
thin_client.py — крошечный локальный агент Среды (Improvement Pack v5).

Идея «0 байт на ПК»: тяжёлый мозг (LLM, память, рассуждения) живёт в облаке,
а на ПК крутится только этот мини-исполнитель — он опрашивает облако на предмет
команд для локальной машины и выполняет их (скрин, блокировка, запуск, ввод).

Это ~6 КБ и одна зависимость (requests). Память/состояние на ПК не хранится —
всё в облаке (core/cloud_sync). Можно держать файл на ramdisk/в temp: стёр и
ничего не осталось.

Запуск на ПК:
    python thin_client.py --hub https://<облако-или-туннель> --token <SREDA_REMOTE_TOKEN>

Опрос: GET {hub}/api/remote/poll → {"action": "...", "params": {...}, "id": ".."}
Результат: POST {hub}/api/remote/ack {"id":..., "result": {...}}
(Серверная часть реализуется в app.py при желании; клиент намеренно тупой.)
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time

try:
    import requests
except Exception:
    print("Нужен requests: pip install requests"); sys.exit(1)

SYSTEM = platform.system()


def do(action: str, params: dict) -> dict:
    p = params or {}
    try:
        if action == "ping":
            return {"ok": True, "system": SYSTEM, "ts": int(time.time())}
        if action == "lock":
            if SYSTEM == "Windows":
                subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"], check=False)
            elif SYSTEM == "Darwin":
                subprocess.run(["pmset", "displaysleepnow"], check=False)
            else:
                subprocess.run(["loginctl", "lock-session"], check=False)
            return {"ok": True}
        if action == "run_command":
            r = subprocess.run(p.get("cmd", ""), shell=True, capture_output=True,
                               text=True, timeout=int(p.get("timeout", 60)), errors="replace")
            return {"ok": True, "stdout": (r.stdout or "")[-6000:],
                    "stderr": (r.stderr or "")[-2000:], "code": r.returncode}
        if action == "open_app":
            name = p.get("name", "")
            if SYSTEM == "Windows":
                import os as _os; _os.startfile(name)  # type: ignore
            elif SYSTEM == "Darwin":
                subprocess.run(["open", name], check=False)
            else:
                subprocess.run(["xdg-open", name], check=False)
            return {"ok": True, "opened": name}
        return {"ok": False, "error": f"неизвестное действие: {action}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def loop(hub: str, token: str, interval: float = 2.0):
    hub = hub.rstrip("/")
    h = {"X-Sreda-Token": token}
    print(f"thin_client → {hub} ({SYSTEM}); опрос каждые {interval}s")
    while True:
        try:
            r = requests.get(f"{hub}/api/remote/poll", headers=h, timeout=15)
            if r.status_code == 200:
                cmd = r.json()
                if cmd and cmd.get("action"):
                    res = do(cmd["action"], cmd.get("params") or {})
                    requests.post(f"{hub}/api/remote/ack", headers=h,
                                  json={"id": cmd.get("id"), "result": res}, timeout=15)
        except Exception as e:
            print("poll err:", e)
        time.sleep(interval)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hub", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--interval", type=float, default=2.0)
    a = ap.parse_args()
    loop(a.hub, a.token, a.interval)
