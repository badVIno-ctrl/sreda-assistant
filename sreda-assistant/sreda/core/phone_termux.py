"""
Phone control через Termux + SSH (бесплатно, надёжно).

Заменяет хрупкий ADB-через-Wi-Fi на стабильный канал:
- На телефоне ставится Termux + Termux:API + OpenSSH демон
- Среда подключается по SSH с ключом
- Через termux-api получает полный контроль:
  SMS, уведомления, GPS, камера, буфер, контакты, батарея,
  громкость, фонарик, TTS, вибрация и т.д.

Подготовка телефона (один раз):
  pkg install openssh termux-api
  passwd            # установить пароль (или сразу ключи)
  sshd              # запустить демон (по умолчанию порт 8022)
  whoami            # узнать username (вида u0_a000)

Со стороны ПК положить публичный ключ:
  ssh-keygen -t ed25519
  scp -P 8022 ~/.ssh/id_ed25519.pub <user>@<phone_ip>:.ssh/authorized_keys

Заполнить config.py: TERMUX_HOST, TERMUX_USER, TERMUX_KEY_PATH.
"""
import logging
import json
import subprocess
import shlex
import os
from typing import Optional
from config import TERMUX_HOST, TERMUX_PORT, TERMUX_USER, TERMUX_KEY_PATH

logger = logging.getLogger("PhoneTermux")


def is_configured() -> bool:
    return bool(TERMUX_HOST) and bool(TERMUX_USER)


def _ssh_exec(remote_cmd: str, timeout: int = 30, binary: bool = False):
    """Запускает команду на телефоне через SSH."""
    if not is_configured():
        return "Termux не настроен (TERMUX_HOST в config.py)"

    ssh_cmd = [
        "ssh",
        "-p", str(TERMUX_PORT),
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=8",
        "-o", "LogLevel=ERROR",
    ]
    if TERMUX_KEY_PATH and os.path.exists(TERMUX_KEY_PATH):
        ssh_cmd += ["-i", TERMUX_KEY_PATH]

    ssh_cmd += [f"{TERMUX_USER}@{TERMUX_HOST}", remote_cmd]

    try:
        if binary:
            return subprocess.check_output(ssh_cmd, timeout=timeout)
        result = subprocess.run(
            ssh_cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.returncode != 0 and result.stderr:
            return f"SSH error ({result.returncode}): {result.stderr[:500]}"
        return result.stdout.strip()
    except subprocess.TimeoutExpired:
        return "SSH timeout"
    except Exception as e:
        return f"SSH error: {e}"


# ============================================================
# Public API — то что Среда вызывает
# ============================================================
def phone_battery() -> str:
    raw = _ssh_exec("termux-battery-status")
    try:
        d = json.loads(raw)
        return f"🔋 {d.get('percentage')}% • {d.get('status')} • {d.get('temperature')}°C • {d.get('plugged')}"
    except Exception:
        return raw


def phone_send_sms(number: str, text: str) -> str:
    if not number or not text:
        return "Нужны number и text"
    cmd = f"termux-sms-send -n {shlex.quote(number)} {shlex.quote(text)}"
    return _ssh_exec(cmd) or f"✅ SMS на {number}"


def phone_notification(title: str, body: str = "") -> str:
    cmd = (
        f"termux-notification "
        f"--title {shlex.quote(title)} "
        f"--content {shlex.quote(body)}"
    )
    return _ssh_exec(cmd) or f"🔔 Уведомление: {title}"


def phone_speak(text: str, lang: str = "ru") -> str:
    cmd = f"termux-tts-speak -l {lang} {shlex.quote(text)}"
    return _ssh_exec(cmd, timeout=60) or f"🔊 {text[:50]}"


def phone_clipboard_set(text: str) -> str:
    cmd = f"echo {shlex.quote(text)} | termux-clipboard-set"
    return _ssh_exec(cmd) or "📋 В буфер"


def phone_clipboard_get() -> str:
    return _ssh_exec("termux-clipboard-get") or "(пусто)"


def phone_location() -> str:
    raw = _ssh_exec("termux-location -p network", timeout=30)
    try:
        d = json.loads(raw)
        return f"📍 {d.get('latitude')}, {d.get('longitude')} (±{d.get('accuracy')}м)"
    except Exception:
        return raw


def phone_torch(on: bool = True) -> str:
    return _ssh_exec(f"termux-torch {'on' if on else 'off'}") or f"🔦 {'вкл' if on else 'выкл'}"


def phone_vibrate(duration_ms: int = 500) -> str:
    return _ssh_exec(f"termux-vibrate -d {int(duration_ms)}") or "📳"


def phone_camera_photo(save_path: Optional[str] = None) -> str:
    """Снимает фото задней камерой и забирает на ПК."""
    remote_path = "/data/data/com.termux/files/home/sreda_photo.jpg"
    err = _ssh_exec(f"termux-camera-photo {remote_path}", timeout=20)
    if "error" in err.lower():
        return err
    # scp на ПК
    if not save_path:
        from config import DATA_DIR
        import time
        save_path = os.path.join(DATA_DIR, f"phone_photo_{int(time.time())}.jpg")
    try:
        subprocess.run([
            "scp", "-P", str(TERMUX_PORT),
            "-o", "StrictHostKeyChecking=no",
            "-i", TERMUX_KEY_PATH,
            f"{TERMUX_USER}@{TERMUX_HOST}:{remote_path}",
            save_path,
        ], check=True, timeout=30)
        return f"📷 Фото сохранено: {save_path}"
    except Exception as e:
        return f"scp error: {e}"


def phone_contacts() -> str:
    raw = _ssh_exec("termux-contact-list", timeout=10)
    try:
        d = json.loads(raw)
        return f"👥 Контактов: {len(d)}. Первые 10:\n" + "\n".join(
            f"• {c.get('name')} — {c.get('number')}" for c in d[:10]
        )
    except Exception:
        return raw


def phone_sms_inbox(limit: int = 10) -> str:
    raw = _ssh_exec(f"termux-sms-list -l {limit}", timeout=15)
    try:
        d = json.loads(raw)
        out = [f"📨 SMS inbox ({len(d)}):"]
        for m in d:
            out.append(f"[{m.get('received', '')[:16]}] {m.get('number', '?')}: {m.get('body', '')[:100]}")
        return "\n".join(out)
    except Exception:
        return raw


def phone_open_url(url: str) -> str:
    """Открыть URL в браузере телефона через am start."""
    cmd = f"am start -a android.intent.action.VIEW -d {shlex.quote(url)}"
    return _ssh_exec(cmd) or f"🌐 Открыт {url}"


def phone_status() -> str:
    """Общий статус — батарея + сеть + объём памяти."""
    parts = []
    try:
        parts.append(phone_battery())
    except Exception:
        pass
    df = _ssh_exec("df -h /data | tail -1 | awk '{print $4\" free\"}'")
    if df and "error" not in df.lower():
        parts.append(f"💾 {df}")
    return " | ".join(parts) if parts else "(нет данных)"
