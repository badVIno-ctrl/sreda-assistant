"""
core/autonomy.py — долгая автономия Среды (Improvement Pack v8).

Среда живёт и двигает твои дела без пинка:
  • из профиля (profile_engine) + активных целей (goals) сама предлагает новые
    цели и продвигает существующие (шаг за шагом через mind_graph/swarm);
  • ведёт «пульс»: что сделано, что застряло, что предложить;
  • раз в неделю шлёт отчёт (push + файл).

Безопасно: Среда не делает необратимых внешних действий сама — она планирует,
двигает внутренние шаги целей и предлагает. Реальные внешние действия (письма,
деплой) остаются за тобой/подтверждением.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time

logger = logging.getLogger("Autonomy")

try:
    from config import DATA_DIR
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
PULSE_PATH = os.path.join(DATA_DIR, "autonomy_pulse.json")


def _pulse_load():
    if os.path.exists(PULSE_PATH):
        try:
            return json.load(open(PULSE_PATH, encoding="utf-8"))
        except Exception:
            return []
    return []


def _pulse_add(entry):
    p = _pulse_load()
    entry["ts"] = int(time.time())
    p.append(entry)
    json.dump(p[-200:], open(PULSE_PATH, "w", encoding="utf-8"), ensure_ascii=False)


def suggest_goals(n: int = 3) -> dict:
    """Предложить новые цели на основе профиля Влада."""
    try:
        from core import profile_engine
        from core.council_pro import _call_groq, JUDGE_MODEL
        prof = profile_engine.get()
        ctx = json.dumps(prof, ensure_ascii=False)[:2500] if prof else "(профиль пуст)"
        raw = _call_groq(
            [{"role": "system", "content":
              "Ты — проактивный шеф-ассистент. По профилю пользователя предложи "
              f"{n} конкретные, полезные ему ЦЕЛИ (то, что реально продвинет его "
              "дела). Верни СТРОГО JSON: {\"goals\":[\"...\"]}. Без текста вне JSON."},
             {"role": "user", "content": f"Профиль:\n{ctx}"}],
            model=JUDGE_MODEL, temperature=0.5, max_tokens=400)
        import re
        m = re.search(r"\{.*\}", raw, re.S)
        goals = (json.loads(m.group(0)).get("goals") if m else []) or []
        return {"ok": True, "goals": goals[:n]}
    except Exception as e:
        return {"ok": False, "error": str(e)[:150]}


def advance(gid: str = None) -> dict:
    """Продвинуть цель на один шаг: взять первый невыполненный шаг и проработать."""
    from core import goals
    glist = goals.list_goals("active")
    if not glist:
        return {"ok": False, "error": "нет активных целей"}
    target = next((g for g in glist if g["id"] == gid), glist[0]) if gid else glist[0]
    detail = goals.detail(target["id"])
    step = next((s for s in detail.get("steps", []) if not s.get("done")), None)
    if not step:
        return {"ok": True, "note": "все шаги цели выполнены", "goal": target["id"]}
    try:
        from core import mind_graph
        res = mind_graph.think(f"Цель: {detail['title']}. Проработай шаг: {step['task']}")
        goals.add_note(target["id"], f"Шаг '{step['task']}': {res.get('final','')[:400]}")
        goals.mark_step(target["id"], step["id"], True)
        _pulse_add({"event": "advance", "goal": target["id"], "step": step["task"][:80]})
        return {"ok": True, "goal": target["id"], "advanced_step": step["task"],
                "result": res.get("final", "")[:500]}
    except Exception as e:
        return {"ok": False, "error": str(e)[:150]}


def weekly_report() -> str:
    """Отчёт автономии за неделю: прогресс целей + что Среда делала сама."""
    from core import goals
    pulse = _pulse_load()
    since = time.time() - 7 * 86400
    recent = [e for e in pulse if e.get("ts", 0) >= since]
    glist = goals.list_goals()
    lines = ["# Еженедельный отчёт Среды", ""]
    lines.append(f"Целей всего: {len(glist)} | активных: {len([g for g in glist if g['state']=='active'])}")
    for g in glist[:10]:
        lines.append(f"- [{g['progress']}%] {g['title']} ({g['state']})")
    lines.append(f"\nСреда сделала сама за неделю: {len(recent)} действий.")
    for e in recent[-10:]:
        lines.append(f"  • {e.get('event')}: {e.get('step') or e.get('goal','')}")
    sug = suggest_goals(3)
    if sug.get("ok") and sug["goals"]:
        lines.append("\nПредлагаю новые цели:")
        for gg in sug["goals"]:
            lines.append(f"  → {gg}")
    return "\n".join(lines)


def start(interval_hours: int = 12, weekly_day: int = 0):
    """Фоновая автономия: периодически двигает цели; раз в неделю — отчёт."""
    def loop():
        last_report = 0
        while True:
            time.sleep(max(3600, interval_hours * 3600))
            try:
                advance()
            except Exception as e:
                logger.debug(f"autonomy advance fail: {e}")
            now = time.time()
            if now - last_report >= 7 * 86400:
                last_report = now
                try:
                    from core import push_notify
                    push_notify.send("Еженедельный отчёт Среды", weekly_report()[:300])
                except Exception:
                    pass
    if os.getenv("SREDA_AUTONOMY", "0") != "1":
        return "autonomy: выкл (SREDA_AUTONOMY=1 чтоб включить)"
    threading.Thread(target=loop, daemon=True, name="sreda-autonomy").start()
    return f"autonomy: вкл (шаг целей каждые {interval_hours}ч, отчёт раз в неделю)"


if __name__ == "__main__":
    print(weekly_report())
