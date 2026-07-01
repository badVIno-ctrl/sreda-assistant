"""
core/emotion_detect.py — детекция эмоций Влада.

ДВЕ модальности:
1. По тексту  — простой rule-based + keyword (быстро, без LLM)
2. По голосу  — pitch / energy / speech-rate (librosa если есть, иначе stdlib)

Возвращает один из:  neutral | stressed | tired | annoyed | curious | happy
+ confidence 0..1.

При успешной классификации — обновляет soul.SoulState через set_user_mood().
"""
from __future__ import annotations

import logging
import math
import re
import wave
from typing import Optional

logger = logging.getLogger("emotion_detect")

MOODS = ("neutral", "stressed", "tired", "annoyed", "curious", "happy")


# ────────────────────────────────────────────────────────────
# По тексту — keyword + punctuation + length heuristics
# ────────────────────────────────────────────────────────────
_RX_PROFANITY = re.compile(
    r"\b(блять|бля|нахуй|ебать|пиздец|сука|охуе|охрене|заебал)\b",
    re.IGNORECASE,
)
_RX_TIRED = re.compile(
    r"\b(устал|вымотан|сил нет|не могу больше|устала|выдохся|выдохлас)\b",
    re.IGNORECASE,
)
_RX_STRESS = re.compile(
    r"\b(инцидент|срочно|алёрт|алерт|критично|горит|пожар|asap|нужн[оы] сейчас|нужно срочно)\b",
    re.IGNORECASE,
)
_RX_CURIOUS = re.compile(
    r"\b(интересно|давай разберём|давай копнём|а что если|почему|как это работает|разбер[её]м|расскажи)\b",
    re.IGNORECASE,
)
_RX_HAPPY = re.compile(
    r"(:\)|:\-\)|=\)|😀|😃|😄|кру?то|отлично|супер|клас|годно|четко|чётко|спасибо|спс|🔥)",
    re.IGNORECASE,
)


def from_text(text: str) -> tuple[str, float]:
    """Вернуть (mood, confidence)."""
    if not text or not text.strip():
        return "neutral", 0.3
    t = text.strip()

    # 1. Стресс — самый сильный сигнал
    if _RX_STRESS.search(t):
        return "stressed", 0.85

    # 2. Раздражение — мат + короткие фразы
    has_profanity = bool(_RX_PROFANITY.search(t))
    short = len(t) <= 50
    many_caps = sum(1 for c in t if c.isupper()) > max(3, len(t) // 4)
    many_excl = t.count("!") >= 2
    if has_profanity and (short or many_excl or many_caps):
        return "annoyed", 0.8
    if many_excl and many_caps:
        return "annoyed", 0.6

    # 3. Усталость — явные слова или "...."
    if _RX_TIRED.search(t):
        return "tired", 0.8
    if t.endswith("...") or t.endswith("…"):
        if len(t) < 80:
            return "tired", 0.5

    # 4. Радость
    if _RX_HAPPY.search(t):
        return "happy", 0.7

    # 5. Любопытство
    if _RX_CURIOUS.search(t):
        return "curious", 0.7

    # 6. Длинный вдумчивый запрос — тоже признак потока
    if len(t) > 200 and "?" in t:
        return "curious", 0.5

    return "neutral", 0.4


# ────────────────────────────────────────────────────────────
# По голосу — pitch (F0), energy (RMS), speech rate
# ────────────────────────────────────────────────────────────
def _has_librosa() -> bool:
    try:
        import librosa  # noqa: F401
        return True
    except Exception:
        return False


def _read_wav_pcm(path: str) -> tuple[bytes, int, int]:
    """Возвращает (raw_pcm, sample_rate, num_channels). Только PCM16."""
    with wave.open(path, "rb") as w:
        nch = w.getnchannels()
        sr = w.getframerate()
        if w.getsampwidth() != 2:
            raise ValueError("Только 16-bit PCM поддерживается")
        raw = w.readframes(w.getnframes())
    return raw, sr, nch


def _pcm16_to_float(raw: bytes):
    """Конвертит PCM16 в массив float -1..1. Numpy если есть, иначе list."""
    try:
        import numpy as np
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        return arr, "numpy"
    except Exception:
        import struct
        n = len(raw) // 2
        arr = list(struct.unpack(f"<{n}h", raw))
        arr = [x / 32768.0 for x in arr]
        return arr, "list"


def _rms_energy(samples) -> float:
    """RMS энергия — 0..1."""
    try:
        import numpy as np
        if hasattr(samples, "dtype"):
            return float((samples ** 2).mean() ** 0.5)
    except Exception:
        pass
    # fallback list
    if not samples:
        return 0.0
    s = sum(x * x for x in samples) / len(samples)
    return math.sqrt(s)


def _zero_crossing_rate(samples) -> float:
    """ZCR — приближение к speech rate."""
    try:
        import numpy as np
        if hasattr(samples, "dtype"):
            zc = np.sum(np.diff(np.signbit(samples)))
            return float(zc) / max(1, len(samples))
    except Exception:
        pass
    if not samples:
        return 0.0
    zc = 0
    prev_neg = samples[0] < 0
    for x in samples[1:]:
        n = x < 0
        if n != prev_neg:
            zc += 1
        prev_neg = n
    return zc / max(1, len(samples))


def _pitch_librosa(path: str, sr: int) -> Optional[float]:
    """Средняя F0 в Hz через librosa.pyin. Возвращает None если не вышло."""
    try:
        import librosa
        import numpy as np
        y, _ = librosa.load(path, sr=sr, mono=True)
        if len(y) < sr // 4:
            return None
        f0, voiced_flag, _ = librosa.pyin(
            y, fmin=70, fmax=400, sr=sr, frame_length=2048
        )
        f0 = f0[voiced_flag]
        if len(f0) < 5:
            return None
        return float(np.nanmean(f0))
    except Exception as e:
        logger.debug(f"pitch_librosa fail: {e}")
        return None


def from_wav(path: str) -> tuple[str, float]:
    """
    Простая классификация эмоций по голосу.

    Базовые признаки:
      - средняя F0 (pitch)
      - RMS-энергия
      - ZCR (приближение скорости речи)

    Правила (грубо, но рабочие):
      - низкий pitch + низкая энергия     → tired
      - очень высокий pitch + высокая энергия → stressed
      - высокий ZCR + средний pitch       → curious (быстрая речь)
      - высокая энергия + средний-высокий pitch → annoyed / happy (по другим признакам)
      - иначе                             → neutral
    """
    try:
        raw, sr, nch = _read_wav_pcm(path)
    except Exception as e:
        logger.debug(f"wav read fail: {e}")
        return "neutral", 0.2

    samples, backend = _pcm16_to_float(raw)
    if backend == "numpy" and nch > 1:
        # downmix to mono
        try:
            import numpy as np
            samples = samples.reshape(-1, nch).mean(axis=1)
        except Exception:
            pass

    energy = _rms_energy(samples)
    zcr = _zero_crossing_rate(samples)
    pitch = _pitch_librosa(path, sr) if _has_librosa() else None

    # Heuristic classifier — конфиденс ниже, если pitch не получен
    has_pitch = pitch is not None
    conf_boost = 0.2 if has_pitch else 0.0

    # Tired: низкая энергия (<0.04), pitch если есть низкий (<140)
    if energy < 0.04 and (not has_pitch or pitch < 140):
        return "tired", 0.55 + conf_boost

    # Stressed: высокая энергия (>0.18) + высокий pitch (>200) или быстрая речь
    if energy > 0.18 and (has_pitch and pitch > 200 or zcr > 0.12):
        return "stressed", 0.6 + conf_boost

    # Annoyed: высокая энергия, средний pitch, не очень высокая ZCR
    if energy > 0.16 and (not has_pitch or 130 < pitch < 220) and zcr < 0.12:
        return "annoyed", 0.5 + conf_boost

    # Curious: средняя энергия + высокая ZCR (живая речь)
    if 0.06 < energy < 0.16 and zcr > 0.09:
        return "curious", 0.45 + conf_boost

    # Happy: средняя-высокая энергия, высокий pitch
    if energy > 0.08 and has_pitch and pitch > 180:
        return "happy", 0.45 + conf_boost

    return "neutral", 0.4


# ────────────────────────────────────────────────────────────
# Объединённый детектор + запись в soul-state
# ────────────────────────────────────────────────────────────
def detect_and_update(*, text: Optional[str] = None, wav_path: Optional[str] = None) -> dict:
    """
    Запускает text + voice детекцию (что подано), берёт максимум по confidence,
    и обновляет soul state. Возвращает {mood, confidence, source, components}.
    """
    components = {}
    if text:
        m_t, c_t = from_text(text)
        components["text"] = {"mood": m_t, "confidence": c_t}
    if wav_path:
        try:
            m_v, c_v = from_wav(wav_path)
            components["voice"] = {"mood": m_v, "confidence": c_v}
        except Exception as e:
            logger.debug(f"voice detect fail: {e}")

    # Fusion: max confidence wins; voice имеет +0.1 буст т.к. он "честнее" текста
    best = None
    for src, d in components.items():
        score = d["confidence"] + (0.1 if src == "voice" else 0.0)
        if best is None or score > best[2]:
            best = (src, d["mood"], score)

    if best is None:
        return {"mood": "neutral", "confidence": 0.3, "source": "default", "components": {}}

    source, mood, score = best
    # cap confidence
    confidence = min(0.95, score)

    # Записать в soul-state
    try:
        from core import soul
        soul.set_user_mood(mood, confidence=confidence)
    except Exception as e:
        logger.debug(f"soul update fail: {e}")

    return {
        "mood": mood,
        "confidence": round(confidence, 2),
        "source": source,
        "components": components,
    }
