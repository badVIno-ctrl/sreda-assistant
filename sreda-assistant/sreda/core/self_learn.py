"""
core/self_learn.py — Среда пишет себе новые навыки (Improvement Pack v5).

Когда задача повторяется или не хватает инструмента, Среда может сама
сгенерировать новое действие: LLM пишет Python-функцию, мы её ВАЛИДИРУЕМ
(py_compile + проверка на запрещённые конструкции), кладём в отдельную папку
core/learned/ и регистрируем в PRO_ACTIONS. Рост без участия Влада.

Безопасность (важно — это самопишущийся код):
  • генерируемая функция складывается только в core/learned/;
  • перед загрузкой — компиляция и чёрный список опасных вызовов
    (os.system, shutil.rmtree, format, рекурсивное удаление и т.п.);
  • импорт изолирован; падение не роняет Среду.
Это «подмастерье», а не бесконтрольная自-модификация ядра.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import time

logger = logging.getLogger("SelfLearn")

BASE = os.path.dirname(os.path.abspath(__file__))
LEARNED_DIR = os.path.join(BASE, "learned")
os.makedirs(LEARNED_DIR, exist_ok=True)
open(os.path.join(LEARNED_DIR, "__init__.py"), "a").close()

# Запрещённые паттерны в самописанном коде.
_BLOCKLIST = [
    r"\bos\.system\b", r"\bsubprocess\b", r"\bshutil\.rmtree\b", r"\brmtree\b",
    r"\beval\s*\(", r"\bexec\s*\(", r"__import__\s*\(\s*['\"]os",
    r"\bopen\s*\([^)]*['\"]w", r"format\s*\(\s*['\"]?[a-z]:", r"\bsocket\b",
    r"rm\s+-rf", r"\bshutdown\b", r"\bDROP\s+TABLE\b",
]

GEN_SYSTEM = (
    "Ты пишешь ОДНУ чистую Python-функцию-действие для ассистента. Сигнатура: "
    "def run(**kwargs) -> str. Только стандартная библиотека + requests. Никаких "
    "побочных эффектов на ФС/ОС (не удалять файлы, не звать shell, не os.system, "
    "не subprocess, не eval/exec). Верни СТРОГО код функции без пояснений и без ```."
)


def _safe(code: str) -> tuple[bool, str]:
    for rx in _BLOCKLIST:
        if re.search(rx, code, re.I):
            return False, f"запрещённый паттерн: {rx}"
    if "def run(" not in code:
        return False, "нет функции run(**kwargs)"
    return True, ""


def author(name: str, description: str) -> dict:
    """Сгенерировать, проверить и зарегистрировать новое действие name."""
    name = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_")[:40]
    if not name:
        return {"ok": False, "error": "плохое имя"}
    try:
        from core.council_pro import _call_groq, DEFAULT_MODEL
        code = _call_groq(
            [{"role": "system", "content": GEN_SYSTEM},
             {"role": "user", "content": f"Действие '{name}': {description}"}],
            model=DEFAULT_MODEL, temperature=0.2, max_tokens=700)
    except Exception as e:
        return {"ok": False, "error": f"LLM: {e}"}
    code = re.sub(r"^```[a-z]*|```$", "", code.strip(), flags=re.M).strip()
    ok, why = _safe(code)
    if not ok:
        return {"ok": False, "error": why, "code": code[:400]}
    path = os.path.join(LEARNED_DIR, f"{name}.py")
    header = f'"""Самописанное действие Среды: {description[:120]}\nСоздано: {int(time.time())}"""\n'
    open(path, "w", encoding="utf-8").write(header + code + "\n")
    # компиляция
    import py_compile
    try:
        py_compile.compile(path, doraise=True)
    except Exception as e:
        os.remove(path)
        return {"ok": False, "error": f"не компилируется: {e}"}
    # загрузка + регистрация
    try:
        spec = importlib.util.spec_from_file_location(f"core.learned.{name}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore
        if not hasattr(mod, "run"):
            return {"ok": False, "error": "нет run() после загрузки"}
        from core.actions_pro import PRO_ACTIONS
        PRO_ACTIONS[name] = lambda **kw: mod.run(**kw)
        return {"ok": True, "name": name, "path": path,
                "msg": f"Навык '{name}' создан и зарегистрирован."}
    except Exception as e:
        return {"ok": False, "error": f"загрузка: {e}"}


def list_learned() -> list[str]:
    return [f[:-3] for f in os.listdir(LEARNED_DIR)
            if f.endswith(".py") and f != "__init__.py"]


def load_all() -> dict:
    """Подгрузить и зарегистрировать все ранее созданные навыки (при старте)."""
    loaded = []
    try:
        from core.actions_pro import PRO_ACTIONS
    except Exception:
        return {"ok": False, "error": "actions_pro недоступен"}
    for name in list_learned():
        path = os.path.join(LEARNED_DIR, f"{name}.py")
        try:
            spec = importlib.util.spec_from_file_location(f"core.learned.{name}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore
            if hasattr(mod, "run"):
                PRO_ACTIONS[name] = lambda _m=mod, **kw: _m.run(**kw)
                loaded.append(name)
        except Exception as e:
            logger.debug(f"learned load {name} fail: {e}")
    return {"ok": True, "loaded": loaded}


if __name__ == "__main__":
    print("learned:", list_learned())
