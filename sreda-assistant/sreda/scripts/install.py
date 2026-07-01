"""
scripts/install.py — однокнопочная установка + само-диагностика Среды.

Что делает:
  1. создаёт venv (.venv) рядом с проектом, если его нет;
  2. ставит зависимости из requirements.txt (базовые — обязательно,
     тяжёлые/опциональные — best-effort, не валит установку);
  3. если нет .env — копирует из .env.example и подсказывает, что вписать;
  4. запускает core/selfcheck → печатает отчёт «что работает / что просит ключ».

Запуск: python scripts/install.py   (или двойной клик по УСТАНОВИТЬ_СРЕДУ.cmd)
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # папка sreda/
IS_WIN = platform.system() == "Windows"


def _venv_python() -> str:
    vd = os.path.join(ROOT, ".venv")
    return os.path.join(vd, "Scripts", "python.exe") if IS_WIN else os.path.join(vd, "bin", "python")


def step(msg):
    print(f"\n=== {msg} ===", flush=True)


def ensure_venv():
    py = _venv_python()
    if os.path.exists(py):
        print("venv уже есть:", py)
        return py
    step("Создаю виртуальное окружение (.venv)")
    subprocess.run([sys.executable, "-m", "venv", os.path.join(ROOT, ".venv")], check=True)
    return _venv_python()


def install_deps(py):
    req = os.path.join(ROOT, "requirements.txt")
    if not os.path.exists(req):
        print("requirements.txt не найден — пропускаю.")
        return
    step("Обновляю pip")
    subprocess.run([py, "-m", "pip", "install", "--upgrade", "pip"], check=False)
    step("Ставлю базовые пакеты (обязательные)")
    base = ["flask", "flask-socketio", "requests", "python-dotenv", "psutil", "Pillow"]
    subprocess.run([py, "-m", "pip", "install", *base], check=False)
    step("Ставлю всё из requirements.txt (опциональное — best-effort)")
    r = subprocess.run([py, "-m", "pip", "install", "-r", req], check=False)
    if r.returncode != 0:
        print("⚠️ Часть опциональных пакетов не встала — это нормально, "
              "Среда сама детектит что доступно.")


def ensure_env():
    env = os.path.join(ROOT, ".env")
    ex = os.path.join(ROOT, ".env.example")
    if os.path.exists(env):
        print(".env уже есть.")
        return
    if os.path.exists(ex):
        shutil.copyfile(ex, env)
        step("Создал .env из .env.example")
        print("👉 Открой .env и впиши ключи: GROQ_API_KEYS (мозг), при желании "
              "GITHUB_TOKEN (деплой/облако/эволюция), SREDA_REMOTE_TOKEN (удалёнка).")
    else:
        print("⚠️ .env.example не найден — создай .env вручную.")


def run_selfcheck(py):
    step("Само-диагностика")
    env = dict(os.environ)
    # подхватить .env, чтобы проверки ключей были честными
    try:
        from pathlib import Path
        for line in Path(os.path.join(ROOT, ".env")).read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip())
    except Exception:
        pass
    subprocess.run([py, "-m", "core.selfcheck"], cwd=ROOT, env=env, check=False)


def main():
    print("Установка Среды. Папка проекта:", ROOT)
    try:
        py = ensure_venv()
    except Exception as e:
        print("Не смог создать venv:", e, "\nПродолжу на системном Python.")
        py = sys.executable
    install_deps(py)
    ensure_env()
    run_selfcheck(py)
    step("Готово")
    print("Запуск Среды:  python app.py   (или ЗАПУСТИТЬ_СРЕДУ.cmd)")
    print("Диагностика в любой момент:  python -m core.selfcheck")


if __name__ == "__main__":
    main()
