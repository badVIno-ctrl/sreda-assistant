"""
core/path_safety.py — резолв путей с защитой от хардкода чужого имени пользователя.

Кейс из бага 2026-05-28:
  LLM сгенерил 'C:\\Users\\Otheruser\\Desktop\\calculator.py', а реальный юзер — другой.
  Результат: WinError 5 (на mkdir 'C:\\Users\\Otheruser') → попытался запустить → Errno 2.

Стратегия:
  Любой путь вида ``C:\\Users\\<name>\\...`` где ``<name>`` отличается от текущего
  пользователя — прозрачно переписывается на текущего. Также ``~`` и ``%USERPROFILE%``
  раскрываются как обычно.

  Это патчит ровно один сценарий — LLM-хардкод чужого юзернейма. Все легитимные
  абсолютные пути (D:\\..., E:\\..., C:\\Programs, и т.п.) проходят без изменений.

API:
    safe_expand(path) -> str
        Возвращает абсолютный путь с применёнными исправлениями.

    explain_rewrite(original, fixed) -> Optional[str]
        Если путь был переписан — возвращает короткую подпись для UI/логов.
"""

from __future__ import annotations

import os
import re
import getpass
from typing import Optional

# Кешируем — getpass.getuser() дёргает WinAPI/etc, не хочется каждый раз.
_CURRENT_USER: Optional[str] = None


def _current_user() -> str:
    global _CURRENT_USER
    if _CURRENT_USER is None:
        try:
            _CURRENT_USER = getpass.getuser()
        except Exception:
            _CURRENT_USER = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    return _CURRENT_USER


# C:\Users\Name\... или C:/Users/Name/... — оба слэша, регистр Users пофиг.
_WIN_USERS_RE = re.compile(r"^([a-zA-Z]):[\\/]+Users[\\/]+([^\\/]+)([\\/].*)?$")


def _fix_windows_user(path: str) -> tuple[str, Optional[str]]:
    """
    Если путь — C:\\Users\\<X>\\... и X != текущий пользователь, переписываем X.
    Возвращает (fixed_path, reason_if_changed).
    """
    m = _WIN_USERS_RE.match(path)
    if not m:
        return path, None
    drive, name, tail = m.group(1), m.group(2), m.group(3) or ""
    me = _current_user()
    if not me or name.lower() == me.lower():
        return path, None
    # Стандартизуем разделители под платформу.
    sep = "\\" if os.name == "nt" else "/"
    fixed = f"{drive}:{sep}Users{sep}{me}{tail.replace('/', sep).replace(chr(92), sep)}"
    return fixed, f"LLM захардкодил '{name}', подменила на текущего пользователя '{me}'"


def safe_expand(path: str) -> str:
    """Безопасный аналог os.path.abspath(os.path.expanduser(os.path.expandvars(path)))."""
    if not path:
        return path
    expanded = os.path.expandvars(os.path.expanduser(str(path)))
    fixed, _ = _fix_windows_user(expanded)
    # На не-Windows платформе не пропускаем строку с буквой диска через abspath —
    # иначе она конкатенируется с CWD и получается мусор.
    looks_like_win = bool(re.match(r"^[a-zA-Z]:[\\/]", fixed))
    if os.name != "nt" and looks_like_win:
        return fixed
    try:
        return os.path.abspath(fixed)
    except Exception:
        return fixed


def explain_rewrite(original: str, fixed: str) -> Optional[str]:
    """Короткая подпись для UI, если путь был автокорректирован."""
    if not original or not fixed:
        return None
    try:
        norm_orig = os.path.normpath(os.path.expandvars(os.path.expanduser(original)))
        norm_fix = os.path.normpath(fixed)
        if norm_orig.lower() != norm_fix.lower():
            return f"путь автокорректирован: {original} → {fixed}"
    except Exception:
        return None
    return None


def is_user_home_hardcode(path: str) -> bool:
    """True если путь — C:\\Users\\<чужой_юзер>\\... ."""
    m = _WIN_USERS_RE.match(str(path or ""))
    if not m:
        return False
    name = m.group(2)
    me = _current_user()
    return bool(me) and name.lower() != me.lower()
