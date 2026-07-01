"""
Skills System — расширения для Среды.

Skill = папка skills/<name>/ с:
  - manifest.yaml  (name, description, version, params, triggers)
  - run.py         (def run(args: dict) -> str)
  - README.md      (опционально)

Среда при старте сканирует skills/, регистрирует все валидные.
Skills доступны как действия с именем "skill:<name>" в actions dispatcher.

Пример:
    skills/weather_yandex/
      manifest.yaml:
        name: weather_yandex
        description: Погода через Яндекс с прогнозом на 3 дня
        params:
          city: {type: string, required: true}
      run.py:
        def run(args):
            return fetch_yandex(args['city'])

В чате: «Среда, дай погоду по Яндексу для Астрахани»
→ LLM решает вызвать skill:weather_yandex с {city: "Астрахань"}
"""
import os
import sys
import json
import logging
import importlib.util
from pathlib import Path
from typing import Optional
from config import SREDA_ROOT

logger = logging.getLogger("Skills")

SKILLS_DIR = os.path.join(SREDA_ROOT, "skills")
os.makedirs(SKILLS_DIR, exist_ok=True)

_REGISTRY: dict[str, dict] = {}


def _parse_manifest(path: str) -> Optional[dict]:
    try:
        import yaml
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except ImportError:
        # фолбэк — json
        try:
            with open(path.replace(".yaml", ".json"), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    except Exception as e:
        logger.warning(f"manifest fail {path}: {e}")
        return None


def discover() -> dict:
    """Сканирует skills/, регистрирует валидные."""
    _REGISTRY.clear()
    if not os.path.isdir(SKILLS_DIR):
        return {}

    for entry in os.listdir(SKILLS_DIR):
        sk_dir = os.path.join(SKILLS_DIR, entry)
        if not os.path.isdir(sk_dir):
            continue
        manifest_yaml = os.path.join(sk_dir, "manifest.yaml")
        manifest_json = os.path.join(sk_dir, "manifest.json")
        manifest = None
        if os.path.exists(manifest_yaml):
            manifest = _parse_manifest(manifest_yaml)
        elif os.path.exists(manifest_json):
            with open(manifest_json) as f:
                manifest = json.load(f)
        if not manifest:
            continue
        run_py = os.path.join(sk_dir, "run.py")
        if not os.path.exists(run_py):
            continue

        name = manifest.get("name", entry)
        _REGISTRY[name] = {
            "manifest": manifest,
            "path": sk_dir,
            "run_py": run_py,
            "module": None,  # ленивая загрузка
        }
    logger.info(f"Найдено skills: {list(_REGISTRY.keys())}")
    return {k: v["manifest"] for k, v in _REGISTRY.items()}


def _load_module(name: str):
    sk = _REGISTRY.get(name)
    if not sk:
        return None
    if sk["module"]:
        return sk["module"]
    spec = importlib.util.spec_from_file_location(f"sreda_skill_{name}", sk["run_py"])
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, sk["path"])  # чтобы скилл мог импортить свои файлы
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.pop(0)
    sk["module"] = mod
    return mod


def call(name: str, args: dict) -> str:
    sk = _REGISTRY.get(name)
    if not sk:
        return f"Скилл '{name}' не найден. Доступны: {list(_REGISTRY)}"
    mod = _load_module(name)
    if not mod or not hasattr(mod, "run"):
        return f"Скилл '{name}' не имеет функции run(args)"
    try:
        return str(mod.run(args))
    except Exception as e:
        logger.exception(f"skill {name} error: {e}")
        return f"Скилл упал: {e}"


def list_skills() -> list[dict]:
    return [{"name": k, **v["manifest"]} for k, v in _REGISTRY.items()]


def skill_descriptions_for_prompt() -> str:
    """Возвращает блок для системного промпта."""
    if not _REGISTRY:
        return ""
    lines = []
    for name, sk in _REGISTRY.items():
        m = sk["manifest"]
        params = m.get("params", {})
        param_str = ", ".join(f"{k}:{v.get('type','str')}" for k, v in params.items())
        lines.append(f"  skill:{name}({param_str}) — {m.get('description','')}")
    return "Установленные skills:\n" + "\n".join(lines)


# Авто-discovery при импорте
discover()
