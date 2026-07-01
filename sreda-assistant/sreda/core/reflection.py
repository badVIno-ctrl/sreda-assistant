"""
Reflection loop — Среда учится во сне.

Раз в N часов (по умолчанию ночью) Среда:
1. Берёт все диалоги за период.
2. Извлекает уроки: что сработало, что нет, какие новые факты о Владе.
3. Сохраняет уроки в lessons_learned (markdown файл + векторная память).
4. Чистит шум.
5. Пишет дневной summary.

Эти уроки потом подмешиваются в системный промпт следующих диалогов.
"""
import os
import json
import time
import sqlite3
import logging
from datetime import datetime, timedelta
from config import DB_PATH, DATA_DIR, USER_NAME, ASSISTANT_NAME

logger = logging.getLogger("Reflection")

LESSONS_PATH = os.path.join(DATA_DIR, "lessons_learned.md")


def get_conversations_since(hours: int = 24) -> list[dict]:
    """Достаёт сообщения user+assistant за последние N часов."""
    cutoff = int(time.time()) - hours * 3600
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT role, content, ts FROM messages WHERE ts >= ? ORDER BY ts ASC",
            (cutoff,),
        )
        rows = cur.fetchall()
    except sqlite3.OperationalError:
        # fallback: возможно ts хранится как INTEGER/TEXT в зависимости от схемы
        try:
            cur.execute("SELECT role, content FROM messages ORDER BY id ASC")
            rows = [(r[0], r[1], 0) for r in cur.fetchall()]
        except Exception:
            rows = []
    conn.close()
    return [{"role": r[0], "content": r[1], "ts": r[2]} for r in rows]


def reflect_now(hours: int = 24) -> dict:
    """Запускает один цикл рефлексии."""
    from core.llm_router import query_llm
    from core import memory_vector

    convs = get_conversations_since(hours)
    if len(convs) < 4:
        logger.info("Слишком мало диалогов для рефлексии.")
        return {"ok": False, "reason": "недостаточно данных", "items": 0}

    # Формируем компактный лог
    log_lines = []
    for c in convs[-200:]:  # последние 200
        prefix = "👤" if c["role"] == "user" else "🤖"
        log_lines.append(f"{prefix} {c['content'][:600]}")
    log_text = "\n".join(log_lines)

    prompt = f"""Ты — рефлексирующая часть «Среды», ассистента Влада.
Сейчас ночь, время подумать о диалогах за последние {hours} часов.

Проанализируй лог ниже и извлеки:
1. **Уроки** — что у меня (Среды) получалось хорошо, что плохо. Конкретные «в следующий раз сделать X».
2. **Новые факты про Влада** — интересы, контекст работы, привычки, что он использует.
3. **Темы**, которые часто всплывают.
4. **Открытые задачи** — то, что Влад начал но не закончил.
5. **Короткое резюме дня** одним абзацем.

Отвечай СТРОГО в JSON:
{{
  "lessons": [
    {{
      "situation": "когда возникает (3-7 слов)",
      "mistake": "что я сделала плохо (или пустая строка)",
      "fix": "что делать в следующий раз",
      "weight": 3
    }}
  ],
  "new_facts": [{{"key": "...", "value": "..."}}],
  "themes": ["тема1", "тема2"],
  "open_tasks": ["задача1"],
  "day_summary": "одним абзацем"
}}
weight: 1-5, где 5 = критично, 1 = мелочь.
===== ЛОГ ДИАЛОГОВ =====
{log_text}
===== КОНЕЦ ЛОГА =====
"""

    messages = [
        {"role": "system", "content": "Ты аналитик, пишешь только валидный JSON."},
        {"role": "user", "content": prompt},
    ]

    try:
        raw, engine = query_llm(messages)
    except Exception as e:
        return {"ok": False, "reason": f"LLM error: {e}"}

    # Парсим JSON
    import re
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return {"ok": False, "reason": "JSON не распарсился", "raw": raw[:500]}

    try:
        data = json.loads(m.group(0))
    except Exception as e:
        return {"ok": False, "reason": f"JSON parse: {e}"}

    # Сохраняем уроки в файл (durable)
    date_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    block = [f"\n## {date_str} (анализ за {hours}ч)\n"]
    if data.get("day_summary"):
        block.append(f"**Резюме:** {data['day_summary']}\n")
    if data.get("lessons"):
        block.append("**Уроки:**")
        for l in data["lessons"]:
            block.append(f"- {l}")
        block.append("")
    if data.get("themes"):
        block.append(f"**Темы:** {', '.join(data['themes'])}\n")
    if data.get("open_tasks"):
        block.append("**Открытые задачи:**")
        for t in data["open_tasks"]:
            block.append(f"- [ ] {t}")
        block.append("")

    text = "\n".join(block)
    with open(LESSONS_PATH, "a", encoding="utf-8") as f:
        f.write(text)

    # Сохраняем уроки в SQL-таблицу learning.lessons (для compile_learning_supplement)
    try:
        from core import learning as _lrn
        for l in data.get("lessons", []):
            try:
                if isinstance(l, str):
                    _lrn.add_lesson(situation=l[:120], mistake="", fix=l, weight=2.0)
                elif isinstance(l, dict):
                    _lrn.add_lesson(
                        situation=l.get("situation", "")[:120] or l.get("fix", "")[:120],
                        mistake=l.get("mistake", ""),
                        fix=l.get("fix", ""),
                        weight=float(l.get("weight", 1) or 1),
                    )
            except Exception as _le:
                logger.debug(f"add_lesson skip: {_le}")
    except Exception as _e:
        logger.warning(f"learning import fail: {_e}")

    # Сохраняем новые факты в основной memory
    try:
        from core.memory import save_fact
        for f in data.get("new_facts", []):
            k, v = f.get("key"), f.get("value")
            if k and v:
                save_fact(k, v)
    except Exception as e:
        logger.error(f"save_fact fail: {e}")

    # Записываем уроки в векторную память для будущих ответов
    try:
        for l in data.get("lessons", []):
            memory_vector.remember("reflection", l, meta={"kind": "lesson"})
        if data.get("day_summary"):
            memory_vector.remember("reflection", data["day_summary"], meta={"kind": "day_summary"})
    except Exception as e:
        logger.error(f"vector remember fail: {e}")

    return {
        "ok": True,
        "engine": engine,
        "lessons": len(data.get("lessons", [])),
        "facts": len(data.get("new_facts", [])),
        "themes": data.get("themes", []),
        "open_tasks": len(data.get("open_tasks", [])),
        "summary": data.get("day_summary", ""),
    }


def load_recent_lessons(max_chars: int = 1500) -> str:
    """Возвращает последние уроки для подмешивания в system prompt."""
    if not os.path.exists(LESSONS_PATH):
        return ""
    try:
        with open(LESSONS_PATH, "r", encoding="utf-8") as f:
            content = f.read()
        # последние max_chars символов
        tail = content[-max_chars:]
        # обрежем до первого "## " чтобы не отрезать середину блока
        idx = tail.find("\n## ")
        if idx > 0:
            tail = tail[idx:]
        return tail.strip()
    except Exception:
        return ""


def schedule_nightly():
    """Запускает рефлексию по cron-подобному расписанию (вызывать из scheduler.py)."""
    now = datetime.now()
    # Запускаем рефлексию между 03:00 и 04:00
    if now.hour == 3 and now.minute < 5:
        try:
            res = reflect_now(hours=24)
            logger.info(f"Nightly reflection done: {res}")
        except Exception as e:
            logger.error(f"Nightly reflection failed: {e}")

def weekly_reflect() -> dict:
    """
    Раз в неделю агрегирует прошлую неделю и записывает 3 главных
    «behavioural fix» с большим весом — это попадает в system prompt
    с большим приоритетом, чем дневные уроки.
    """
    from core.llm_router import query_llm

    convs = get_conversations_since(hours=24 * 7)
    if len(convs) < 20:
        return {"ok": False, "reason": "недостаточно данных за неделю", "items": len(convs)}

    log_lines = []
    for c in convs[-400:]:
        prefix = "👤" if c["role"] == "user" else "🤖"
        log_lines.append(f"{prefix} {c['content'][:400]}")
    log_text = "\n".join(log_lines)

    prompt = f"""Ты делаешь еженедельную саморефлексию ассистента «Среды».
Проанализируй диалоги за последние 7 дней и найди 3 ГЛАВНЫХ паттерна
твоих собственных косяков как ассистента — то, что ты делала
неоптимально снова и снова.

Для каждого паттерна верни:
- situation: когда возникает (5-10 слов)
- mistake: что я делаю плохо
- fix: конкретное изменение поведения

JSON-формат:
{{
  "patterns": [
    {{"situation": "...", "mistake": "...", "fix": "...", "weight": 4}},
    ...
  ],
  "week_summary": "что главное произошло у Влада за неделю (2 предложения)"
}}

===== ЛОГ ЗА НЕДЕЛЮ =====
{log_text}
===== КОНЕЦ =====
"""

    try:
        raw, engine = query_llm([
            {"role": "system", "content": "Ты строгий self-reviewer. Только валидный JSON."},
            {"role": "user", "content": prompt},
        ])
    except Exception as e:
        return {"ok": False, "reason": f"LLM error: {e}"}

    import re
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return {"ok": False, "reason": "JSON не распарсился"}

    try:
        data = json.loads(m.group(0))
    except Exception as e:
        return {"ok": False, "reason": f"JSON parse: {e}"}

    saved = 0
    try:
        from core import learning as _lrn
        for p in data.get("patterns", []):
            try:
                _lrn.add_lesson(
                    situation=p.get("situation", "")[:120],
                    mistake=p.get("mistake", ""),
                    fix=p.get("fix", ""),
                    weight=float(p.get("weight", 4) or 4),
                )
                saved += 1
            except Exception:
                pass
    except Exception:
        pass

    # Записать недельную сводку в файл
    try:
        date_str = datetime.now().strftime("%Y-%m-%d")
        with open(LESSONS_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n## 📊 Недельный отчёт ({date_str})\n")
            f.write(f"{data.get('week_summary', '')}\n")
            for p in data.get("patterns", []):
                f.write(f"- **{p.get('situation','')}**: было — {p.get('mistake','')}; "
                        f"теперь — {p.get('fix','')}\n")
    except Exception:
        pass

    return {"ok": True, "engine": engine, "patterns_saved": saved,
            "summary": data.get("week_summary", "")}


def reflection_cron_loop():
    """
    Фоновый поток. Каждый час проверяет:
    - 03:00 → reflect_now(24)
    - воскресенье 04:00 → weekly_reflect()
    """
    import time as _time
    import threading
    last_daily_date = None
    last_weekly_iso = None

    def loop():
        nonlocal last_daily_date, last_weekly_iso
        while True:
            try:
                now = datetime.now()
                today = now.date().isoformat()

                # Daily в 03:xx
                if now.hour == 3 and last_daily_date != today:
                    try:
                        res = reflect_now(hours=24)
                        logger.info(f"daily reflect: {res}")
                    except Exception as e:
                        logger.error(f"daily reflect fail: {e}")
                    last_daily_date = today

                # Weekly в воскресенье в 04:xx
                if now.weekday() == 6 and now.hour == 4:
                    iso_week = now.isocalendar().week
                    iso_key = f"{now.year}-W{iso_week}"
                    if last_weekly_iso != iso_key:
                        try:
                            res = weekly_reflect()
                            logger.info(f"weekly reflect: {res}")
                        except Exception as e:
                            logger.error(f"weekly reflect fail: {e}")
                        last_weekly_iso = iso_key

            except Exception as e:
                logger.error(f"reflection cron tick err: {e}")
            _time.sleep(60 * 30)  # каждые 30 минут проверяем

    t = threading.Thread(target=loop, daemon=True, name="ReflectionCron")
    t.start()
    return "reflection cron started"
