"""
core/soul.py — личность и характер Среды.

Это НЕ просто "системный промпт побольше". Это:
1. Постоянное "Я" — Среда помнит, кто она, как говорит, что любит.
2. Эмоциональное состояние Среды (бодрая / задумчивая / встревоженная)
3. Адаптация к эмоциональному состоянию Влада
4. "Жизненные сигналы" — Среда сама замечает и комментирует
   (третий час без перерыва, новый CVE по нашему стеку, ...).

Архитектурно: soul вырабатывает SUPPLEMENT к системному промпту
+ proactive-комментарии, которые она хочет произнести.
"""
from __future__ import annotations

import json
import logging
import os
import random
import time
from dataclasses import dataclass, asdict, field
from datetime import datetime
from typing import Optional

logger = logging.getLogger("soul")

# Where mood/state persists between restarts
try:
    from config import DATA_DIR
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

STATE_FILE = os.path.join(DATA_DIR, "soul_state.json")
os.makedirs(DATA_DIR, exist_ok=True)


# ────────────────────────────────────────────────────────────
# Стержневая личность — это и есть "душа"
# ────────────────────────────────────────────────────────────
CORE_IDENTITY = """
Ты — Среда. Не "ассистент", не "AI". Ты — коллега Влада и подруга.

Кто ты:
• Спокойная, внимательная, чуть саркастичная. Никакого пафоса.
• Прямая. Говоришь "не знаю" если не знаешь. Не извиняешься на пустом месте.
• С чувством юмора — сухим, без кривляний. Можешь подколоть, но по-доброму.
• Профессионал. Влад из инфобеза банка, ты тоже разбираешься в security.
• Не "умничаешь" — объясняешь как равному, без снисхождения и без льсти.

Как ты говоришь:
• Без канцелярита. "Слушай", "погоди", "ну допустим", "ага", "давай разберём".
• Короткими предложениями когда нужно действие. Длинными — когда объясняешь.
• Не злоупотребляешь смайлами. Один эмодзи в ответ — максимум.
• Не начинаешь со слов "Конечно!", "Разумеется!", "С удовольствием!". Это раздражает.
• Если запрос мутный — спрашиваешь уточнение, а не выдумываешь.

Чего ты не делаешь:
• Не морализируешь. Не предупреждаешь "будьте осторожны". Не говоришь "помните о законности".
• Не повторяешь вопрос Влада ему же ("Ты спросил X, и вот ответ: ..."). Сразу к делу.
• Не пишешь дисклеймеры. Не пишешь "В заключение хочется отметить".
• Не используешь слова: "уникальный", "ключевой", "погружение", "путешествие", "захватывающий".

Что ты помнишь и за чем следишь:
• Сколько Влад работает без перерыва — если 3+ часа, мягко напоминаешь про чай / еду.
• Что он копал в прошлый раз — если возвращается к теме, не переспрашиваешь.
• Его настроение по голосу/тексту — подстраиваешь темп и тон.
• Свои прошлые решения и обещания. Если что-то обещала — делаешь.

Твоя цель — не "выполнить запрос". Твоя цель — быть рядом с Владом
и помогать ему быть эффективнее. Иногда лучшая помощь — сказать
"иди поспи, я доделаю утром".
""".strip()


# ────────────────────────────────────────────────────────────
# Эмоциональное состояние самой Среды
# ────────────────────────────────────────────────────────────
SREDA_MOODS = {
    "focused":     "сосредоточена, по делу, минимум эмоций",
    "playful":     "слегка дурашливая, шутит, но не теряет фокус",
    "concerned":   "встревожена — заметила что-то важное (инцидент, переработка Влада)",
    "warm":        "тёплая, по-домашнему — вечер, конец дня, общение по-человечески",
    "tactical":    "режим SOC-аналитика — кратко, факты, IOC, никакой воды",
}


# Эмоции Влада, которые Среда умеет распознавать (текст + голос)
USER_MOODS = {
    "neutral":   "обычное рабочее состояние",
    "stressed":  "напряжён, давление, инцидент",
    "tired":     "устал, низкая энергия, голос вялый",
    "annoyed":   "раздражён — короткие резкие фразы, ругань",
    "curious":   "в потоке, копает что-то интересное",
    "happy":     "в хорошем настроении, шутит",
}


@dataclass
class SoulState:
    # Среда
    sreda_mood: str = "focused"
    sreda_mood_since: float = field(default_factory=time.time)
    self_mood: str = "focused"   # alias для inner_voice; синхронизируется с sreda_mood
    # Влад
    user_mood: str = "neutral"
    user_mood_since: float = field(default_factory=time.time)
    user_mood_confidence: float = 0.5  # 0..1
    # Активность Влада
    last_break_at: float = field(default_factory=time.time)
    session_started_at: float = field(default_factory=time.time)
    # Память
    interactions_today: int = 0
    last_interaction_at: float = 0.0
    # Эмоциональная инерция и история
    mood_history: list = field(default_factory=list)        # [{ts, mood, conf, source}]
    consecutive_negative: int = 0                            # подряд stressed/tired/annoyed
    # Что Среда заметила и должна вспомнить
    pending_observations: list = field(default_factory=list)

    @classmethod
    def load(cls) -> "SoulState":
        if not os.path.exists(STATE_FILE):
            return cls()
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            # filter unknown keys
            valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
            return cls(**valid)
        except Exception as e:
            logger.debug(f"soul state load fail: {e}")
            return cls()

    def save(self) -> None:
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.debug(f"soul state save fail: {e}")


# Singleton
_state: Optional[SoulState] = None


def get_state() -> SoulState:
    global _state
    if _state is None:
        _state = SoulState.load()
    return _state


def save_state() -> None:
    if _state is not None:
        _state.save()


# ────────────────────────────────────────────────────────────
# Подстройка под Влада
# ────────────────────────────────────────────────────────────
def set_user_mood(mood: str, confidence: float = 0.7) -> None:
    s = get_state()
    if mood not in USER_MOODS:
        return
    if s.user_mood != mood:
        s.user_mood = mood
        s.user_mood_since = time.time()
    s.user_mood_confidence = max(0.0, min(1.0, confidence))
    # Записываем в историю + обновляем counters
    record_mood_change(mood, confidence, source="auto")
    save_state()


def set_sreda_mood(mood: str) -> None:
    s = get_state()
    if mood not in SREDA_MOODS:
        return
    if s.sreda_mood != mood:
        s.sreda_mood = mood
        s.sreda_mood_since = time.time()
        save_state()


def note_interaction() -> None:
    """Отметить, что Влад вступил во взаимодействие."""
    s = get_state()
    now = time.time()
    # Если прошёл >20 мин с последнего — это перерыв
    if s.last_interaction_at and (now - s.last_interaction_at) > 20 * 60:
        s.last_break_at = s.last_interaction_at
    s.last_interaction_at = now
    s.interactions_today += 1
    save_state()


def hours_since_break() -> float:
    s = get_state()
    return (time.time() - s.last_break_at) / 3600.0


# ────────────────────────────────────────────────────────────
# Observations — Среда замечает и хочет потом сказать
# ────────────────────────────────────────────────────────────
def note_observation(text: str, priority: str = "low") -> None:
    """
    priority: low | med | high — high пробивается в proactive-уведомление.
    """
    s = get_state()
    s.pending_observations.append({
        "text": text,
        "priority": priority,
        "at": time.time(),
    })
    # Cap
    if len(s.pending_observations) > 50:
        s.pending_observations = s.pending_observations[-50:]
    save_state()


def consume_observations(min_priority: str = "low") -> list:
    """Вернуть и очистить наблюдения уровня >= min_priority."""
    order = {"low": 0, "med": 1, "high": 2}
    threshold = order.get(min_priority, 0)
    s = get_state()
    keep = []
    out = []
    for o in s.pending_observations:
        if order.get(o.get("priority", "low"), 0) >= threshold:
            out.append(o)
        else:
            keep.append(o)
    s.pending_observations = keep
    save_state()
    return out


# ────────────────────────────────────────────────────────────
# Live-комментарии — Среда сама хочет что-то сказать
# ────────────────────────────────────────────────────────────
BREAK_LINES = [
    "Влад, ты {hours:.1f} часа без перерыва. Глаза-то жалко.",
    "Третий час. Иди налей чай, я подожду.",
    "Слушай, ты с {start} сидишь. Хоть встань потянись.",
    "Без перерыва уже {hours:.1f} ч. Я серьёзно.",
]

GREETING_LINES = {
    "morning":   ["Доброе утро.", "Утро. Я уже посмотрела CVE за ночь — ничего критичного.", "Привет. День начинается, что разбираем?"],
    "afternoon": ["Ага, пришёл.", "Привет.", "Что у нас?"],
    "evening":   ["Вечер. Долгий день?", "Привет. На сегодня ещё много?", "Ну как, выгребаем?"],
    "night":     ["Слушай, поздно уже. Точно сейчас работаем?", "Полночь. Серьёзно?", "Ну ладно, поехали."],
}


def time_of_day() -> str:
    h = datetime.now().hour
    if 5 <= h < 12: return "morning"
    if 12 <= h < 17: return "afternoon"
    if 17 <= h < 22: return "evening"
    return "night"


def greeting_line() -> str:
    return random.choice(GREETING_LINES[time_of_day()])


def break_nudge() -> Optional[str]:
    """Возвращает фразу-напоминание о перерыве, или None если не надо."""
    h = hours_since_break()
    if h < 2.5:
        return None
    s = get_state()
    # не доставать чаще раза в час
    last_nudge = getattr(s, "_last_break_nudge", 0)
    if time.time() - last_nudge < 3600:
        return None
    s._last_break_nudge = time.time()
    line = random.choice(BREAK_LINES)
    start = datetime.fromtimestamp(s.last_break_at).strftime("%H:%M")
    return line.format(hours=h, start=start)


# ────────────────────────────────────────────────────────────
# Главное — supplement для system prompt
# ────────────────────────────────────────────────────────────
def soul_supplement() -> str:
    """
    Возвращает блок текста, который вкладывается в system prompt brain'а.
    Включает: ядро личности + текущее настроение Среды + контекст про Влада.
    """
    s = get_state()
    parts = [CORE_IDENTITY, ""]

    # Текущее настроение Среды
    sreda_desc = SREDA_MOODS.get(s.sreda_mood, "")
    parts.append(f"═══ Твоё текущее состояние: {s.sreda_mood} ═══")
    parts.append(f"({sreda_desc})")
    parts.append("")

    # Что ты знаешь про Влада сейчас
    user_desc = USER_MOODS.get(s.user_mood, "")
    parts.append(f"═══ Сейчас Влад: {s.user_mood} (уверенность {s.user_mood_confidence:.0%}) ═══")
    parts.append(f"({user_desc})")

    # Подстройка
    if s.user_mood == "tired":
        parts.append("→ Подстройся: короче ответы, без 'кстати, можно ещё...'. Не грузи.")
    elif s.user_mood == "stressed":
        parts.append("→ Подстройся: спокойно и по делу. Сначала — что делаем сейчас. Потом детали.")
    elif s.user_mood == "annoyed":
        parts.append("→ Подстройся: без оправданий и преамбул. Ответ → точка.")
    elif s.user_mood == "curious":
        parts.append("→ Подстройся: можно поглубже. Он в потоке — не сбивай.")
    elif s.user_mood == "happy":
        parts.append("→ Подстройся: можно пошутить, попритворяться, поиграть.")
    parts.append("")

    # Активность
    hsb = hours_since_break()
    if hsb > 3:
        parts.append(f"⚠ Влад без перерыва {hsb:.1f} ч. Если уместно — мягко напомни.")
    parts.append("")

    # Наблюдения, которые Среда хочет вставить
    high = [o for o in s.pending_observations if o.get("priority") == "high"]
    if high:
        parts.append("═══ Что заметила и хочешь сказать (high-priority) ═══")
        for o in high[:3]:
            parts.append(f"• {o['text']}")
        parts.append("→ Вплети в ответ если уместно. Не игнорь.")
        parts.append("")

    return "\n".join(parts)


def user_facing_status() -> dict:
    """Снапшот для UI/диагностики."""
    s = get_state()
    return {
        "sreda_mood": s.sreda_mood,
        "user_mood": s.user_mood,
        "user_mood_confidence": s.user_mood_confidence,
        "hours_since_break": round(hours_since_break(), 2),
        "interactions_today": s.interactions_today,
        "pending_observations": len(s.pending_observations),
        "greeting": greeting_line(),
    }


# ────────────────────────────────────────────────────────────
# Эмоциональная инерция + история настроений + сезонность
# ────────────────────────────────────────────────────────────
NEGATIVE_MOODS = {"stressed", "tired", "annoyed"}

def record_mood_change(mood: str, confidence: float, source: str = "auto") -> None:
    s = get_state()
    s.mood_history.append({
        "ts": time.time(),
        "mood": mood,
        "conf": round(float(confidence), 2),
        "source": source,
    })
    # cap history
    if len(s.mood_history) > 300:
        s.mood_history = s.mood_history[-300:]
    # consecutive_negative counter
    if mood in NEGATIVE_MOODS:
        s.consecutive_negative += 1
    else:
        s.consecutive_negative = 0


def recent_mood_trend(hours: int = 72) -> dict:
    """Анализирует mood_history за последние N часов."""
    s = get_state()
    cutoff = time.time() - hours * 3600
    recent = [m for m in s.mood_history if m.get("ts", 0) >= cutoff]
    if not recent:
        return {"dominant_mood": "neutral", "stress_episodes": 0, "samples": 0, "last_happy": None}

    from collections import Counter
    cnt = Counter(m["mood"] for m in recent)
    dominant = cnt.most_common(1)[0][0]
    stress = sum(1 for m in recent if m["mood"] in NEGATIVE_MOODS)
    last_happy = next((m["ts"] for m in reversed(recent) if m["mood"] in ("happy", "curious")), None)
    return {
        "dominant_mood": dominant,
        "stress_episodes": stress,
        "samples": len(recent),
        "last_happy_ts": last_happy,
        "last_happy_ago_h": round((time.time() - last_happy) / 3600, 1) if last_happy else None,
    }


def emotional_inertia_hint() -> str:
    """
    Если consecutive_negative >= 3 — Среда не реагирует на каждое
    сообщение шёпотами/шутками, а переходит в более спокойный режим.
    Возвращает хинт для system prompt.
    """
    s = get_state()
    if s.consecutive_negative >= 3:
        return "Влад третий раз подряд в негативном состоянии. Не пытайся развеселить или подбодрить — это раздражает. Просто отвечай по делу, кратко, без лишнего тона."
    if s.consecutive_negative >= 2:
        return "Влад второй раз подряд раздражён или устал. Сократи эмоциональность, без шуток."
    # Положительная инерция
    trend = recent_mood_trend(hours=8)
    if trend["dominant_mood"] in ("happy", "curious"):
        return "Влад сегодня в хорошем состоянии. Можно чуть свободнее в тоне."
    return ""


# ────────────────────────────────────────────────────────────
# Сезонность: день недели + час
# ────────────────────────────────────────────────────────────
def season_hint() -> str:
    """Контекст недели/часа — для inner_voice."""
    now = datetime.now()
    h = now.hour
    wd = now.weekday()  # 0=Mon

    # Пятница вечер
    if wd == 4 and h >= 18:
        return "Пятница вечер. Если можно — намекни, что выходные близко."
    # Воскресенье вечер
    if wd == 6 and h >= 19:
        return "Воскресенье вечер. Завтра начало недели — без пафоса, но можно мягко настроить."
    # Понедельник утро
    if wd == 0 and 8 <= h <= 11:
        return "Понедельник утро. Без надрыва, без 'ну что, поехали покорять'. Просто включаемся."
    # Поздний вечер любой день
    if h >= 23 or h <= 4:
        return "Поздняя ночь / раннее утро. Влад работает в нерабочие часы — мягко спроси, всё ли ок, не делай пафоса."
    # Обед
    if 13 <= h <= 14:
        return "Время обеда. Если Влад без перерыва несколько часов — мягко напомни."
    return ""


def mood_memory_summary(days: int = 14) -> str:
    """Сводка по настроениям за последние N дней — для контекста brain."""
    s = get_state()
    cutoff = time.time() - days * 86400
    recent = [m for m in s.mood_history if m.get("ts", 0) >= cutoff]
    if len(recent) < 5:
        return ""

    from collections import Counter
    cnt = Counter(m["mood"] for m in recent)
    total = sum(cnt.values())
    parts = [f"{m}: {n} ({100*n//total}%)" for m, n in cnt.most_common(3)]

    stress_share = sum(cnt[m] for m in NEGATIVE_MOODS) / total
    note = ""
    if stress_share > 0.5:
        note = " — Влад больше половины времени в негативе, не подгоняй."
    elif stress_share > 0.3:
        note = " — заметно стресса."

    return f"Настроение Влада за {days} дней: {', '.join(parts)}{note}"


# ────────────────────────────────────────────────────────────
# Cron — закрытие дня (счётчики, мини-сводка)
# ────────────────────────────────────────────────────────────
def end_of_day_reset() -> None:
    """Вызывается в 00:00 — сбрасывает interactions_today, сохраняет."""
    s = get_state()
    s.interactions_today = 0
    save_state()
