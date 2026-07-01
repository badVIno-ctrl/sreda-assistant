"""
LiveSession — серверная сторона «звонка» со Средой.

Один экземпляр на одного клиента (sid). Принимает:
- аудио-чанки PCM16 16кГц 30мс → VAD → STT → brain → стрим TTS
- кадры экрана (jpeg) → хранит как «последний кадр» (slot), который
  прикладывается к LLM-вызову вместе с текстом пользователя
- interrupt → рвёт текущий LLM-стрим и TTS

Архитектурно это маленькая стейт-машина:
    IDLE → LISTEN → THINK → SPEAK → LISTEN (или INTERRUPT → THINK)
"""
import os
import time
import base64
import logging
import threading
from typing import Optional, Callable
from config import DATA_DIR
from core import vad
from core import voice_live
# brain импортируется лениво в _process: тянет тяжёлые зависимости

logger = logging.getLogger("LiveSession")


class LiveSession:
    """
    Каждый клиент в /live получает свой LiveSession.
    emit_fn(event_name, payload) — функция отправки события в WebSocket.
    """

    def __init__(self, sid: str, emit_fn: Callable[[str, dict], None],
                 tts_enabled: bool = True, language: str = "ru"):
        self.sid = sid
        self.emit = emit_fn
        self.tts_enabled = tts_enabled
        self.language = language

        # VAD-сегментатор
        self.segmenter = vad.SpeechSegmenter()

        # Последний кадр экрана (slot) — кладётся в LLM-контекст
        self.last_screen_jpeg: Optional[bytes] = None
        self.last_screen_at: float = 0.0

        # Состояние «говорю ли я сейчас»
        self.speaking_lock = threading.Lock()
        self.is_speaking = False
        self.cancel_speak = threading.Event()

        # Текущий cancel-токен для LLM
        self.llm_cancel = None

        # Очередь STT/LLM/TTS — последовательно, чтобы не наслаивались ответы
        self.processing_lock = threading.Lock()

        self.alive = True
        self._frame_count = 0
        logger.info(f"LiveSession {sid} created")

    # ───────────── Public API ─────────────

    def feed_audio(self, frame_pcm16: bytes):
        """Кадр 30мс (960 байт) PCM16 16кГц mono."""
        if not self.alive:
            return
        try:
            evt = self.segmenter.feed(frame_pcm16)

            # Барж-ин: пока Среда говорит, обнаружили речь Влада → перебиваем
            if evt["event"] == "start" and self.is_speaking:
                self.interrupt(reason="user_started_speaking")

            # Подсветка реактора на клиенте
            if evt["event"] in ("start", "continue", "end"):
                self.emit("live_vad", {
                    "event": evt["event"],
                    "prob": round(evt["prob"], 2),
                    "speech_ms": evt["speech_ms"],
                })

            # Появился готовый сегмент → обрабатываем в отдельном потоке
            seg = self.segmenter.pop_finalized()
            if seg:
                threading.Thread(
                    target=self._handle_utterance,
                    args=(seg,),
                    daemon=True,
                    name=f"LiveSeg-{self.sid}",
                ).start()
        except Exception as e:
            logger.error(f"feed_audio error: {e}")

    def feed_screen(self, jpeg_b64: str):
        """Сохраняет последний кадр экрана. Никакой LLM-обработки тут — slot!"""
        if not self.alive:
            return
        try:
            if "," in jpeg_b64:
                jpeg_b64 = jpeg_b64.split(",", 1)[1]
            raw = base64.b64decode(jpeg_b64)
            self.last_screen_jpeg = raw
            self.last_screen_at = time.time()
            self._frame_count += 1
            # Кладём на диск для vision модулей (yolo/face/ocr читают файл)
            try:
                fname = f"_live_screen_{self.sid[:8]}.jpg"
                fpath = os.path.join(DATA_DIR, fname)
                with open(fpath, "wb") as f:
                    f.write(raw)
                self.last_screenshot_path = fpath
            except Exception as _we:
                logger.debug(f"screen save fail: {_we}")
            # лёгкий ack чтобы клиент видел что кадры доходят
            if self._frame_count % 4 == 0:
                self.emit("live_screen_ack", {"count": self._frame_count, "size": len(raw)})
        except Exception as e:
            logger.error(f"feed_screen error: {e}")

    def interrupt(self, reason: str = "user"):
        """Прервать текущий ответ Среды (LLM + TTS)."""
        if self.llm_cancel:
            try:
                self.llm_cancel.cancel()
            except Exception:
                pass
        if self.is_speaking:
            self.cancel_speak.set()
        self.emit("live_interrupt", {"reason": reason})
        logger.info(f"interrupt ({reason})")

    def set_tts(self, enabled: bool):
        self.tts_enabled = enabled

    def close(self):
        self.alive = False
        self.interrupt(reason="session_close")
        logger.info(f"LiveSession {self.sid} closed")

    def is_active(self) -> bool:
        return bool(getattr(self, "alive", False))

    def speak_text(self, text: str) -> None:
        """
        Принудительно «произнести» фразу в этой live-сессии.
        Используется Proactive Cortex'ом, чтобы Среда могла
        первой завязать разговор внутри уже открытого звонка.
        """
        if not text or not self.is_active():
            return
        try:
            try:
                from core import voice_persona_lite
                voice_hint = voice_persona_lite.hint_for(text)
            except Exception:
                voice_hint = None
            self.emit("live_reply_chunk", {"text": text, "voice": voice_hint})
            wav_path = voice_live.tts_speak(text)
            with open(wav_path, "rb") as f:
                wav_b64 = base64.b64encode(f.read()).decode()
            self.emit("live_tts_chunk", {"audio": wav_b64, "format": "wav", "text": text})
            self.emit("live_reply_done", {})
        except Exception as e:
            logger.error(f"speak_text error: {e}")

    # ───────────── Internal: цикл LISTEN → THINK → SPEAK ─────────────

    def _handle_utterance(self, pcm_bytes: bytes):
        """Принят готовый сегмент речи: STT → LLM → TTS."""
        # Гарантируем что не наслаиваются ответы (берём lock)
        if not self.processing_lock.acquire(blocking=False):
            logger.info("Уже обрабатываю предыдущую фразу — этот сегмент в очередь")
            self.processing_lock.acquire()  # блокирующе ждём
        try:
            self._process(pcm_bytes)
        finally:
            self.processing_lock.release()

    def _process(self, pcm_bytes: bytes):
        # ленивый импорт — brain тянет много зависимостей
        from core.brain import process_message

        # ── 1. STT ──
        wav_path = os.path.join(DATA_DIR, f"_live_seg_{int(time.time()*1000)}_{self.sid[:6]}.wav")
        try:
            vad.pcm16_to_wav(pcm_bytes, wav_path)
            text = voice_live.stt_transcribe(wav_path, language=self.language)
        finally:
            try: os.remove(wav_path)
            except Exception: pass

        if not text or len(text.strip()) < 2:
            self.emit("live_no_speech", {"msg": "не расслышала"})
            return

        self.emit("live_transcript", {"text": text})

        # ── 2. Подмешиваем последний скрин (если есть и свежий) ──
        image_url = self._build_image_data_url() if self._screen_is_fresh() else None

        # ── 3. LLM с стрим-колбэком: каждое слово сразу шлём клиенту ──
        class _Cancel:
            def __init__(s): s.is_cancelled = False
            def cancel(s): s.is_cancelled = True
        self.llm_cancel = _Cancel()

        # Буфер для sentence-level TTS
        tts_buffer = {"text": "", "done": False}
        sentence_q: list[str] = []
        tts_lock = threading.Lock()

        def on_chunk(chunk: str):
            self.emit("live_reply_chunk", {"chunk": chunk})
            # копим до конца предложения
            with tts_lock:
                tts_buffer["text"] += chunk
                while True:
                    sent, rest = _split_first_sentence(tts_buffer["text"])
                    if sent is None:
                        break
                    tts_buffer["text"] = rest
                    sentence_q.append(sent)

        # TTS-воркер: пока LLM пишет, мы озвучиваем готовые предложения
        if self.tts_enabled:
            self.cancel_speak.clear()
            self.is_speaking = True

            def tts_worker():
                try:
                    while True:
                        if self.cancel_speak.is_set():
                            break
                        with tts_lock:
                            sent = sentence_q.pop(0) if sentence_q else None
                        if sent is None:
                            if tts_buffer["done"]:
                                break
                            time.sleep(0.05)
                            continue
                        if self.cancel_speak.is_set():
                            break
                        wav = voice_live.tts_speak(sent.strip())
                        if not wav or not os.path.exists(wav):
                            continue
                        if self.cancel_speak.is_set():
                            try: os.remove(wav)
                            except Exception: pass
                            break
                        try:
                            with open(wav, "rb") as f:
                                wav_b64 = base64.b64encode(f.read()).decode()
                            self.emit("live_tts_chunk", {"audio": wav_b64, "format": "wav", "text": sent})
                        finally:
                            try: os.remove(wav)
                            except Exception: pass
                finally:
                    self.is_speaking = False
                    self.emit("live_tts_done", {})

            tts_thread = threading.Thread(target=tts_worker, daemon=True, name=f"TTS-{self.sid}")
            tts_thread.start()
        else:
            tts_thread = None

        # ── 4. Запускаем brain ──
        self.emit("live_status", {"status": "thinking"})

        # Если активен браузер-режим — подмешиваем snapshot страницы.
        # Так Среда знает что на экране и какие там кликабельные элементы.
        augmented_text = text
        try:
            from core import browser_live as _bl
            snippet = _bl.get_context_snippet() if _bl.is_active() else ""
        except Exception:
            snippet = ""

        # Подмешиваем computer vision: лица, объекты, ошибки на экране.
        # Только на свежий скриншот и не чаще раза в 4 секунды.
        vision_parts: list[str] = []
        try:
            cur_ts = time.time()
            last_ts = getattr(self, "last_vision_ts", 0)
            shot = getattr(self, "last_screenshot_path", None)
            if shot and os.path.exists(shot) and cur_ts - last_ts > 4:
                self.last_vision_ts = cur_ts
                try:
                    from core import vision_yolo
                    s = vision_yolo.describe(shot)
                    if s: vision_parts.append(s)
                except Exception: pass
                try:
                    from core import vision_face
                    s = vision_face.describe(shot)
                    if s: vision_parts.append(s)
                except Exception: pass
                try:
                    from core import vision_ocr
                    s = vision_ocr.describe(shot)
                    if s: vision_parts.append(s)
                except Exception: pass
        except Exception as _e:
            logger.debug(f"vision snippet skipped: {_e}")
        if snippet or vision_parts:
            parts = []
            if snippet:
                parts.append(f"[Браузер]\n{snippet}\n[/Браузер]")
            if vision_parts:
                parts.append(f"[На экране/в камере] {'; '.join(vision_parts)}")
            augmented_text = "\n".join(parts) + f"\n\nЗапрос: {text}"

        try:
            result = process_message(
                user_message=augmented_text,
                image_url=image_url,
                on_chunk_callback=on_chunk,
                cancel_token=self.llm_cancel,
            )
            reply = result.get("reply", "")
            actions = result.get("actions_taken", [])
            engine = result.get("engine", "")
        except Exception as e:
            logger.error(f"brain in live failed: {e}")
            reply = f"Сбой в мозге: {e}"
            actions = []
            engine = "error"

        # ── 5. Допихиваем хвост в TTS (если осталось без точки в конце) ──
        with tts_lock:
            tail = tts_buffer["text"].strip()
            if tail:
                sentence_q.append(tail)
                tts_buffer["text"] = ""
            tts_buffer["done"] = True

        if tts_thread:
            tts_thread.join(timeout=30)

        self.emit("live_reply_done", {
            "text": reply,
            "actions": actions,
            "engine": engine,
        })

    # ───────────── helpers ─────────────

    def _screen_is_fresh(self, max_age_sec: float = 8.0) -> bool:
        return self.last_screen_jpeg is not None and (time.time() - self.last_screen_at) < max_age_sec

    def _build_image_data_url(self) -> Optional[str]:
        """
        process_message принимает image_url который указывает на файл в static/uploads.
        Чтобы не плодить файлы — сохраняем последний кадр и возвращаем URL.
        """
        if not self.last_screen_jpeg:
            return None
        try:
            from config import BASE_DIR
            uploads = os.path.join(BASE_DIR, "static", "uploads")
            os.makedirs(uploads, exist_ok=True)
            fname = f"_live_screen_{self.sid[:8]}.jpg"
            fp = os.path.join(uploads, fname)
            with open(fp, "wb") as f:
                f.write(self.last_screen_jpeg)
            return f"/static/uploads/{fname}"
        except Exception as e:
            logger.warning(f"_build_image_data_url fail: {e}")
            return None


# ============================================================
# Утилита: режем поток на предложения для streaming TTS
# ============================================================
_SENT_ENDS = ".!?…"


def _split_first_sentence(buffer: str) -> tuple[Optional[str], str]:
    """
    Возвращает (первое_предложение, остаток_буфера) либо (None, buffer)
    если предложение ещё не дописано. Игнорирует точки в числах (3.14, 1.5).
    """
    if not buffer:
        return None, buffer
    n = len(buffer)
    for i, ch in enumerate(buffer):
        if ch in _SENT_ENDS:
            # точка в числе → пропускаем
            if ch == "." and i > 0 and i + 1 < n and buffer[i-1].isdigit() and buffer[i+1].isdigit():
                continue
            # multi-char ending (??!! …)
            j = i
            while j + 1 < n and buffer[j+1] in _SENT_ENDS:
                j += 1
            # хвост из пробелов после знака
            k = j + 1
            while k < n and buffer[k] in " \n\t":
                k += 1
            sent = buffer[:k].strip()
            if len(sent) < 3:
                continue
            rest = buffer[k:]
            return sent, rest
    # если буфер очень длинный без знаков — режем по запятой/пробелу чтобы TTS не молчал
    if len(buffer) > 180:
        # ищем последний разделитель в первых 180 символах
        for sep in [", ", " — ", "; ", " "]:
            cut = buffer.rfind(sep, 0, 180)
            if cut > 60:
                sent = buffer[:cut].strip()
                rest = buffer[cut + len(sep):]
                return sent, rest
    return None, buffer
