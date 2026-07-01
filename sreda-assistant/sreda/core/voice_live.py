"""
Live voice + screen sharing — JARVIS-like режим.

Полностью оффлайн стек:
- STT: faster-whisper (быстрее обычного whisper в 4x, использует CTranslate2)
- TTS: Piper (быстрый и качественный, есть русские голоса)
- Vision: периодический скриншот → vision-модель Ollama (llava)

Используется как сервер-сайд части live-режима, фронт стримит аудио
кусками через WebSocket. См. также static/live.js (фронт) и
endpoint /live в app.py.
"""
import os
import io
import time
import wave
import logging
import threading
import subprocess
from typing import Optional
from config import DATA_DIR

logger = logging.getLogger("VoiceLive")

# ============================================================
# STT — faster-whisper
# ============================================================
_whisper_model = None


def _get_whisper():
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model
    try:
        from faster_whisper import WhisperModel
        # small-модель — ~500MB, отлично слышит русский
        # int8 — быстро, мало памяти
        _whisper_model = WhisperModel(
            "small",
            device="cpu",
            compute_type="int8",
            download_root=os.path.join(DATA_DIR, "whisper_models"),
        )
        logger.info("faster-whisper small int8 ready")
        return _whisper_model
    except ImportError:
        logger.warning("faster-whisper не установлен. `pip install faster-whisper`")
        return None
    except Exception as e:
        logger.error(f"whisper init fail: {e}")
        return None


def stt_transcribe(audio_path: str, language: str = "ru") -> str:
    """Транскрибирует wav/mp3/ogg → текст."""
    model = _get_whisper()
    if not model:
        return ""
    try:
        segments, info = model.transcribe(audio_path, language=language, vad_filter=True)
        text = " ".join(s.text.strip() for s in segments)
        return text.strip()
    except Exception as e:
        logger.error(f"transcribe fail: {e}")
        return ""


def stt_transcribe_bytes(audio_bytes: bytes, language: str = "ru", suffix: str = ".wav") -> str:
    """Принимает байты аудио, сохраняет временный файл, транскрибирует."""
    path = os.path.join(DATA_DIR, f"_live_in_{int(time.time()*1000)}{suffix}")
    try:
        with open(path, "wb") as f:
            f.write(audio_bytes)
        return stt_transcribe(path, language=language)
    finally:
        try:
            os.remove(path)
        except Exception:
            pass


# ============================================================
# TTS — Piper (быстро, оффлайн, русские голоса)
# ============================================================
_piper_voice_path = os.path.join(DATA_DIR, "piper", "ru_RU-irina-medium.onnx")


def tts_speak(text: str, out_path: Optional[str] = None) -> Optional[str]:
    """Синтезирует речь в wav. Возвращает путь к файлу."""
    if not os.path.exists(_piper_voice_path):
        logger.warning(
            "Piper голос не найден. Скачай ru_RU-irina-medium.onnx "
            "из https://github.com/rhasspy/piper/releases в "
            f"{os.path.dirname(_piper_voice_path)}"
        )
        return None
    if not out_path:
        out_path = os.path.join(DATA_DIR, f"_live_out_{int(time.time()*1000)}.wav")

    try:
        # piper CLI: echo "текст" | piper --model ... --output_file out.wav
        proc = subprocess.Popen(
            ["piper", "--model", _piper_voice_path, "--output_file", out_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        proc.communicate(text.encode("utf-8"), timeout=60)
        if proc.returncode == 0 and os.path.exists(out_path):
            return out_path
        return None
    except FileNotFoundError:
        logger.warning("`piper` не в PATH. Скачай бинарь из github.com/rhasspy/piper/releases")
        return None
    except Exception as e:
        logger.error(f"tts fail: {e}")
        return None


# ============================================================
# Vision side-channel — описание скриншота экрана
# ============================================================
def vision_describe(image_path: str, question: str = "Что на экране?") -> str:
    """
    Скармливает скрин экрана vision-модели (Ollama llava).
    Используется в live-режиме параллельно голосу, чтобы Среда
    «видела» то же, что Влад.
    """
    try:
        import base64
        import httpx
        from config import OLLAMA_URL, MODEL_LOCAL_VISION

        with open(image_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")

        # Ollama native API для vision
        r = httpx.post(
            f"{OLLAMA_URL.replace('/v1', '')}/api/generate",
            json={
                "model": MODEL_LOCAL_VISION,
                "prompt": question,
                "images": [b64],
                "stream": False,
            },
            timeout=60,
        )
        if r.status_code == 200:
            return r.json().get("response", "")[:1000]
        return f"vision error: {r.status_code}"
    except Exception as e:
        return f"vision_describe fail: {e}"


# ============================================================
# Stats / status
# ============================================================
def status() -> dict:
    return {
        "whisper_available": _get_whisper() is not None,
        "piper_voice_file_exists": os.path.exists(_piper_voice_path),
        "piper_voice_path": _piper_voice_path,
    }


# ============================================================
# Compatibility aliases
# ============================================================
tts_to_file = tts_speak  # alias


def status_text() -> str:
    s = status()
    parts = []
    parts.append(f"Whisper: {'✅' if s['whisper_available'] else '❌'}")
    parts.append(f"Piper: {'✅' if s['piper_voice_file_exists'] else '❌'}")
    return " ".join(parts)