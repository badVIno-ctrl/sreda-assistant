"""
VAD — Voice Activity Detection через Silero (ONNX, оффлайн).

Используется для настоящего «звонка» со Средой: вместо push-to-talk
мы непрерывно льём аудио с микрофона, а VAD сам определяет
начало и конец фразы. Когда фраза закончилась — отдаём её в STT.

Силеро лёгкая (~2МБ модель), работает на CPU 5–10мс на 30мс кадр,
не требует GPU.

Установка:
    pip install onnxruntime
    # модель silero_vad.onnx подкачается автоматически при первом вызове
    # либо положи её вручную в data/silero/silero_vad.onnx
"""
import os
import time
import logging
import urllib.request
from typing import Optional
from config import DATA_DIR

logger = logging.getLogger("VAD")

# ============================================================
# Конфиг VAD
# ============================================================
SAMPLE_RATE = 16000          # Silero нативно работает на 16кГц
FRAME_MS = 30                # длина одного кадра в мс
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 480
VAD_THRESHOLD = 0.45         # вероятность речи: >threshold → речь
SILENCE_TIMEOUT_MS = 750     # столько тишины подряд = конец фразы
MIN_SPEECH_MS = 250          # короче этого — игнор (кашель, щелчки)
MAX_SPEECH_MS = 30000        # дольше этого — принудительно завершаем

SILERO_PATH = os.path.join(DATA_DIR, "silero", "silero_vad.onnx")
SILERO_URL = "https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx"


# ============================================================
# Загрузка ONNX-модели (ленивая, один раз)
# ============================================================
_session = None
_state = None


def _download_silero() -> bool:
    """Скачивает silero_vad.onnx если его нет. Возвращает True/False."""
    if os.path.exists(SILERO_PATH):
        return True
    try:
        os.makedirs(os.path.dirname(SILERO_PATH), exist_ok=True)
        logger.info(f"Качаю Silero VAD из {SILERO_URL} …")
        urllib.request.urlretrieve(SILERO_URL, SILERO_PATH)
        logger.info(f"OK, размер {os.path.getsize(SILERO_PATH)} байт")
        return True
    except Exception as e:
        logger.error(f"Не смогла скачать Silero: {e}")
        return False


def _get_session():
    global _session
    if _session is not None:
        return _session
    try:
        import onnxruntime as ort
    except ImportError:
        logger.warning("onnxruntime не установлен. `pip install onnxruntime`")
        return None

    if not _download_silero():
        return None

    try:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 4
        _session = ort.InferenceSession(
            SILERO_PATH,
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        logger.info("Silero VAD загружен")
        return _session
    except Exception as e:
        logger.error(f"Silero init fail: {e}")
        return None


# ============================================================
# Класс VAD: stateful, держит контекст между кадрами
# ============================================================
class SileroVAD:
    """
    Stateful VAD-обёртка. Один экземпляр на одну live-сессию.
    Метод `is_speech(frame_pcm16)` принимает 30мс кадр 16кГц моно
    в виде bytes (PCM16) или numpy float32, возвращает (is_speech, probability).
    """

    def __init__(self):
        import numpy as np
        self.np = np
        self.session = _get_session()
        # state shape: (2, 1, 128) — внутреннее состояние LSTM
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.sr = np.array(SAMPLE_RATE, dtype=np.int64)

    def reset(self):
        self.state = self.np.zeros((2, 1, 128), dtype=self.np.float32)

    def is_speech(self, frame: bytes) -> tuple[bool, float]:
        """
        frame: 30мс моно PCM16 LE = 960 байт (480 семплов × 2 байта).
        Возвращает (есть_ли_речь, вероятность).
        """
        if not self.session:
            # Без модели считаем всё речью — fallback на полный буфер.
            return True, 1.0

        np = self.np
        if isinstance(frame, (bytes, bytearray)):
            audio = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.0
        else:
            audio = np.asarray(frame, dtype=np.float32)

        # Silero v5+ хочет ровно 512 семплов на 16кГц. Дополним/обрежем.
        target_len = 512
        if len(audio) < target_len:
            audio = np.pad(audio, (0, target_len - len(audio)))
        elif len(audio) > target_len:
            audio = audio[:target_len]

        try:
            outputs = self.session.run(
                None,
                {
                    "input": audio.reshape(1, -1),
                    "state": self.state,
                    "sr": self.sr,
                },
            )
            prob = float(outputs[0].item())
            self.state = outputs[1]
            return prob >= VAD_THRESHOLD, prob
        except Exception as e:
            logger.error(f"VAD inference fail: {e}")
            return True, 1.0  # fail-open: лучше услышать, чем пропустить


# ============================================================
# Streaming segmenter: накапливает аудио и финализирует «фразы»
# ============================================================
class SpeechSegmenter:
    """
    Принимает кадры подряд через `feed(frame)`, держит состояние,
    и когда обнаруживает конец фразы — возвращает её через `pop_finalized()`.

    Стейт-машина:
        IDLE → SPEAKING (по первому кадру с речью) →
        IDLE (после SILENCE_TIMEOUT_MS подряд тишины) → готовый сегмент
    """

    def __init__(self,
                 silence_timeout_ms: int = SILENCE_TIMEOUT_MS,
                 min_speech_ms: int = MIN_SPEECH_MS,
                 max_speech_ms: int = MAX_SPEECH_MS):
        self.vad = SileroVAD()
        self.silence_timeout_ms = silence_timeout_ms
        self.min_speech_ms = min_speech_ms
        self.max_speech_ms = max_speech_ms

        self._speaking = False
        self._buffer = bytearray()
        self._speech_ms = 0
        self._silence_ms = 0
        self._finalized = []  # очередь готовых сегментов (bytes)
        self._last_voice_at = 0.0

    def feed(self, frame: bytes) -> dict:
        """
        Кормит одним кадром. Возвращает event-словарь:
            {"event": "start"|"continue"|"end"|"idle", "prob": float}
        Готовые сегменты забирать через `pop_finalized()`.
        """
        is_speech, prob = self.vad.is_speech(frame)
        event = "idle"

        if is_speech:
            self._last_voice_at = time.time()
            if not self._speaking:
                self._speaking = True
                self._buffer = bytearray()
                self._speech_ms = 0
                self._silence_ms = 0
                event = "start"
            else:
                event = "continue"
            self._buffer.extend(frame)
            self._speech_ms += FRAME_MS
            self._silence_ms = 0
        else:
            if self._speaking:
                # тишина внутри фразы — добавляем в буфер (это пауза)
                self._buffer.extend(frame)
                self._silence_ms += FRAME_MS
                event = "continue"
                if self._silence_ms >= self.silence_timeout_ms:
                    # конец фразы
                    if self._speech_ms >= self.min_speech_ms:
                        self._finalized.append(bytes(self._buffer))
                        event = "end"
                    else:
                        event = "idle"  # слишком короткий, выбрасываем
                    self._speaking = False
                    self._buffer = bytearray()
                    self._speech_ms = 0
                    self._silence_ms = 0
            else:
                event = "idle"

        # принудительный финал если слишком долго
        if self._speaking and self._speech_ms >= self.max_speech_ms:
            self._finalized.append(bytes(self._buffer))
            self._speaking = False
            self._buffer = bytearray()
            self._speech_ms = 0
            self._silence_ms = 0
            event = "end"

        return {"event": event, "prob": prob, "speech_ms": self._speech_ms}

    def pop_finalized(self) -> Optional[bytes]:
        """Достаёт один готовый сегмент или None."""
        if self._finalized:
            return self._finalized.pop(0)
        return None

    def force_finalize(self) -> Optional[bytes]:
        """Принудительно завершить текущую фразу (например, по таймауту тишины снаружи)."""
        if self._speaking and self._speech_ms >= self.min_speech_ms:
            seg = bytes(self._buffer)
            self._speaking = False
            self._buffer = bytearray()
            self._speech_ms = 0
            self._silence_ms = 0
            return seg
        self._speaking = False
        self._buffer = bytearray()
        return None

    def reset(self):
        self.vad.reset()
        self._speaking = False
        self._buffer = bytearray()
        self._speech_ms = 0
        self._silence_ms = 0
        self._finalized.clear()


# ============================================================
# Utils: PCM16 bytes → wav-файл (нужно для faster-whisper)
# ============================================================
def pcm16_to_wav(pcm: bytes, path: str, sample_rate: int = SAMPLE_RATE) -> str:
    """Заворачивает сырой PCM16 mono в .wav (для STT)."""
    import wave
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return path


def status() -> dict:
    return {
        "silero_file_exists": os.path.exists(SILERO_PATH),
        "silero_loaded": _session is not None,
    }
