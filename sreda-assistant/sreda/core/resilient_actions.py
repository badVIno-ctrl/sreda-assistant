"""
core/resilient_actions.py — устойчивый раннер действий с self-heal.

Проблема (баг 2026-05-28):
  Среда выполняет шаги жёстко, и при первой ошибке (PermissionError / FileNotFound /
  WinError 5 / Errno 2) — просто останавливается и сообщает «не смогла».
  Нет пере-планирования, нет адаптации.

Что делает этот модуль:

1. ``run_action(name, args)`` — обёртка над ``actions.execute_action``:
   • Перед вызовом — чистит пути через ``path_safety.safe_expand`` для всех
     аргументов, которые выглядят как пути.
   • Ловит результат строкой и определяет, была ли это ошибка по
     характерным признакам (regex-словарь).
   • Делает up to N автопопыток с локальными починками (см. ``HEALERS``).
   • Возвращает структуру ``{ok, result, attempts, healings, final_args}``.

2. ``replan_if_needed(action_log, llm_call_fn)`` — если последовательность шагов
   не привела к успеху, формирует подсказку для LLM:
     «Ты пытался сделать X, упал на шаге Y с ошибкой Z. Что попробуем иначе?»
   и возвращает ответ-перепланировку.

3. Сохраняет учёт неудач в `learning.log_failure`, чтобы Среда училась
   избегать тех же путей в следующий раз.

Интеграция:
  В `brain.py::parse_and_execute` цикл по `actions` подменяет прямой вызов
  ``execute_action(name, **args)`` на ``run_action(name, args)`` и пишет
  agregated_log → отдаёт обратно в LLM для re-planning при необходимости.
"""

from __future__ import annotations

import re
import logging
from typing import Any, Callable, Optional

from core.path_safety import safe_expand, is_user_home_hardcode

try:
    from core.actions import execute_action
except Exception:  # pragma: no cover
    execute_action = None  # type: ignore

logger = logging.getLogger("ResilientActions")

# ───────────────────────── классификация ошибок ─────────────────────────

ERROR_PATTERNS = {
    "permission":   re.compile(r"WinError\s*5|Permission\s*denied|Отказано в доступе|Access is denied|\[Errno 13\]", re.I),
    "not_found":    re.compile(r"WinError\s*2|No such file|cannot find the file|Не\s+(удалось\s+)?найти|\[Errno 2\]", re.I),
    "in_use":       re.compile(r"WinError\s*32|being used by another process|занят", re.I),
    "timeout":      re.compile(r"timeout|таймаут|не уложилась", re.I),
    "ssl":          re.compile(r"SSL|certificate|CERTIFICATE_VERIFY_FAILED", re.I),
    "encoding":     re.compile(r"UnicodeDecodeError|UnicodeEncodeError|codec can't", re.I),
}


def classify_error(text: str) -> Optional[str]:
    if not text:
        return None
    for kind, rx in ERROR_PATTERNS.items():
        if rx.search(text):
            return kind
    # Эвристика: явные слова "ошибка"/"не смогла"/"failed"
    if re.search(r"\b(ошибк|failed|exception|traceback|не\s+смогла)\b", text, re.I):
        return "generic"
    return None


# ───────────────────────── path sanitization ─────────────────────────

# Какие аргументы у действий — это пути. Дёшево и сердито: по имени аргумента.
PATH_ARG_NAMES = {"path", "file_path", "src", "dst", "target", "cwd", "directory", "folder"}


def sanitize_args(action_name: str, args: dict) -> tuple[dict, list[str]]:
    """
    Возвращает новые args и список пояснений, какие пути были переписаны.
    """
    cleaned = dict(args or {})
    notes: list[str] = []
    for key, val in list(cleaned.items()):
        if not isinstance(val, str):
            continue
        if key in PATH_ARG_NAMES or is_user_home_hardcode(val):
            fixed = safe_expand(val)
            if fixed != val:
                cleaned[key] = fixed
                notes.append(f"{key}: {val} → {fixed}")
    return cleaned, notes


# ───────────────────────── healers ─────────────────────────

def _heal_permission(action_name: str, args: dict, error_text: str) -> Optional[dict]:
    """
    PermissionError → попробуем переехать в %USERPROFILE%/sreda-projects/ (это write-OK зона).
    """
    projects = safe_expand("~/sreda-projects")
    new_args = dict(args)
    changed = False
    for key in PATH_ARG_NAMES:
        if key in new_args and isinstance(new_args[key], str):
            old = new_args[key]
            # Берём имя файла/папки и кладём в sreda-projects
            import os as _os
            base = _os.path.basename(old.rstrip("\\/")) or "untitled"
            new_path = _os.path.join(projects, base)
            new_args[key] = new_path
            changed = True
    return new_args if changed else None


def _heal_not_found(action_name: str, args: dict, error_text: str) -> Optional[dict]:
    """
    Errno 2 — путь не существует. Если это запись/создание — делаем mkdir родителя.
    Если чтение — нечего лечить (LLM придумал файл).
    Здесь только подсказка: сигналим run_action создать родителей.
    """
    if action_name in {"write_file", "create_folder"}:
        # write_text_file сам делает makedirs — но если пробуем читать несуществующий, не лечим.
        return None
    return None


HEALERS: dict[str, Callable[[str, dict, str], Optional[dict]]] = {
    "permission": _heal_permission,
    "not_found":  _heal_not_found,
}


# ───────────────────────── main runner ─────────────────────────

MAX_ATTEMPTS = 3


def run_action(name: str, args: dict, on_progress: Optional[Callable[[dict], None]] = None) -> dict:
    """
    Безопасный запуск одного действия с auto-heal.

    Returns:
        {
            "ok": bool,
            "result": str,            # текст последнего результата
            "attempts": int,
            "healings": list[str],    # человекочитаемые шаги починки
            "final_args": dict,       # с какими args в итоге запустилось
            "error_kind": str|None,   # последняя классификация ошибки
        }
    """
    healings: list[str] = []
    cur_args, sanitize_notes = sanitize_args(name, args or {})
    healings.extend(f"sanitize: {n}" for n in sanitize_notes)

    last_result = ""
    last_kind: Optional[str] = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        if on_progress:
            try:
                on_progress({"attempt": attempt, "action": name, "args": cur_args})
            except Exception:
                pass

        if execute_action is None:
            return {"ok": False, "result": "actions.execute_action недоступен",
                    "attempts": attempt, "healings": healings,
                    "final_args": cur_args, "error_kind": "import"}

        try:
            res = execute_action(name, **cur_args)
        except TypeError as e:
            res = f"Неправильные аргументы для {name}: {e}"
        except Exception as e:
            res = f"Ошибка {type(e).__name__}: {e}"
        last_result = str(res or "")

        kind = classify_error(last_result)
        last_kind = kind
        if kind is None:
            # успех
            return {"ok": True, "result": last_result, "attempts": attempt,
                    "healings": healings, "final_args": cur_args, "error_kind": None}

        # пробуем починить
        healer = HEALERS.get(kind)
        if not healer or attempt >= MAX_ATTEMPTS:
            break
        new_args = healer(name, cur_args, last_result)
        if not new_args or new_args == cur_args:
            break
        healings.append(f"heal[{kind}]: {cur_args} → {new_args}")
        cur_args = new_args

    # Записываем в learning, если доступно
    try:
        from core import learning as _lrn  # type: ignore
        if hasattr(_lrn, "log_failure"):
            _lrn.log_failure(action_name=name, args=cur_args, error=last_result, kind=last_kind or "")
    except Exception:
        pass

    return {"ok": False, "result": last_result, "attempts": MAX_ATTEMPTS,
            "healings": healings, "final_args": cur_args, "error_kind": last_kind}


def build_replan_prompt(user_request: str, attempts_log: list[dict]) -> str:
    """
    Готовит подсказку для LLM, чтобы он пере-планировал план действий.
    attempts_log — список {"name","args","result","ok","healings"}.
    """
    lines = [
        "Ты пытался выполнить задачу пользователя, но столкнулся с проблемами.",
        f"Исходный запрос: {user_request}",
        "",
        "Журнал попыток (последние снизу):"
    ]
    for i, step in enumerate(attempts_log, 1):
        ok = "✓" if step.get("ok") else "✗"
        lines.append(f"  {i}. {ok} {step.get('name')}({step.get('args')}) → {step.get('result','')[:300]}")
        for h in step.get("healings") or []:
            lines.append(f"     ↳ {h}")
    lines += [
        "",
        "Что делать дальше:",
        "  1. Не повторяй неудавшийся подход.",
        "  2. Если упёрся в Permission/AccessDenied — используй %USERPROFILE%/sreda-projects/ или %TEMP%.",
        "  3. Если упёрся в not_found — сначала создай родительскую папку.",
        "  4. Если пользователь просил 'сайт' — это HTML/CSS/JS через project_create, а не python-скрипт.",
        "  5. Никогда не хардкодь 'C:\\\\Users\\\\<имя>' — используй ~/ или %USERPROFILE%.",
        "",
        "Дай новый JSON-план в обычном формате {reply, actions, facts_to_save}.",
    ]
    return "\n".join(lines)
