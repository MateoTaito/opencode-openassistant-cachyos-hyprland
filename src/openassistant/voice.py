from __future__ import annotations

import asyncio
import audioop
import logging
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from collections import deque
from pathlib import Path
from typing import Awaitable, Callable

from .config import Config
from .stt import SpeechRecognizer

LOG = logging.getLogger("openassistant.voice")

FRAME_MS = 30
FRAME_BYTES = 960  # 30 ms of 16 kHz mono s16le
MAX_UTTERANCE_FRAMES = 400  # 12 s
HALLUCINATIONS = {
    "gracias",
    "gracias por ver",
    "suscríbete",
    "subscribe",
    "subtítulos realizados por la comunidad de amara.org",
    "¡gracias por ver el video!",
}


def _strip_accents(value: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", value) if unicodedata.category(ch) != "Mn")


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(
        r"(?<![\w:/])(?:~|/(?:home|tmp|usr|etc|var|opt|mnt|media|run|srv))/[^\s,;:]+",
        "la ruta",
        text,
    )
    text = re.sub(r"[*_#>|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:700]


class VoiceEngine:
    def __init__(
        self,
        cfg: Config,
        on_transcript: Callable[[str], Awaitable[None]],
        on_tts: Callable[[bool], Awaitable[None]] | None = None,
        on_stt_fallback: Callable[[], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.on_transcript = on_transcript
        self.on_tts = on_tts
        self.on_stt_fallback = on_stt_fallback
        self.available = False
        self.reason = ""
        self._stt: SpeechRecognizer | None = None
        self._stt_lock = asyncio.Lock()
        self._capture: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task[None] | None = None
        self._mic_enabled = False
        self._speaking = False
        self._speak_lock = asyncio.Lock()
        self._speak_epoch = 0
        self._piper_proc: asyncio.subprocess.Process | None = None
        self._play_proc: asyncio.subprocess.Process | None = None
        self._pre_roll: deque[bytes] = deque(maxlen=10)
        self._utterance = bytearray()
        self._silence = 0
        self._speech = 0
        self._frames = 0
        self._ptt_active = False
        self._ptt_pcm = bytearray()
        self._ptt_speech_frames = 0
        self._silence_frames = max(1, cfg.voice.vad_silence_ms // FRAME_MS)
        self._model_dir = Path.home() / ".local" / "share" / "openassistant" / "models"
        self._piper_model = self._model_dir / "piper" / f"{cfg.voice.tts_voice}.onnx"
        self._piper_bin = Path(sys.executable).with_name("piper")
        self._play_bin = shutil.which("pw-play") or shutil.which("paplay") or shutil.which("aplay")

    @property
    def stt_backend(self) -> str:
        return self._stt.backend if self._stt else ""

    async def set_stt_backend(
        self, backend: str, *, save: Callable[[str], Path] | None = None
    ) -> None:
        """El motor actual sigue disponible durante la descarga y la carga."""
        async with self._stt_lock:
            candidate = self._stt
            if candidate is None or candidate.backend != backend:
                candidate = await asyncio.to_thread(SpeechRecognizer, backend, self.cfg.voice)
            if save is not None:
                await asyncio.to_thread(save, backend)
                self.cfg.voice.stt_backend = backend
            self._stt = candidate
            LOG.info("Motor de transcripción activo: %s", backend)

    async def _fallback_to_whisper(self) -> None:
        LOG.exception("TinyASR falló; intentando usar Whisper")
        await self.set_stt_backend("whisper")
        if self.on_stt_fallback and self.cfg.voice.stt_backend == "tinyasr":
            self.on_stt_fallback()

    async def _start_stt(self) -> None:
        try:
            await self.set_stt_backend(self.cfg.voice.stt_backend)
        except Exception:
            if self.cfg.voice.stt_backend != "tinyasr":
                raise
            await self._fallback_to_whisper()

    async def start(self) -> None:
        if not self.cfg.voice.enabled:
            self.reason = "voz desactivada en config"
            return
        if not self._piper_model.exists():
            self.reason = f"falta el modelo Piper: {self._piper_model}"
            LOG.warning(self.reason)
        if not self._piper_bin.exists():
            self.reason = f"falta el binario piper: {self._piper_bin}"
            LOG.warning(self.reason)
        if self._play_bin is None:
            self.reason = "falta pw-play/paplay/aplay"
            LOG.warning(self.reason)
        try:
            await self._start_stt()
        except Exception as exc:
            self.reason = f"no se pudo cargar el motor de transcripción: {exc}"
            LOG.exception("Transcripción no disponible")
            self._stt = None
        self.available = self._stt is not None and self._piper_model.exists() and self._piper_bin.exists() and self._play_bin is not None
        if self.available:
            self.reason = ""
            LOG.info("Voz disponible: %s + Piper", self.stt_backend)
        else:
            LOG.warning("Voz no disponible: %s", self.reason)

    async def set_mic(self, enabled: bool) -> bool:
        self._mic_enabled = enabled and self.available
        if self._mic_enabled:
            await self._start_capture()
        else:
            await self._stop_capture()
        return self._mic_enabled

    async def start_ptt(self) -> bool:
        """Abre el micrófono para push-to-talk y recoge audio hasta stop_ptt."""
        if not self.available:
            return False
        self._ptt_active = True
        self._ptt_pcm.clear()
        self._ptt_speech_frames = 0
        self._reset_vad()
        await self.set_mic(True)
        if self._capture is None:
            self._ptt_active = False
            self._ptt_pcm.clear()
            self._ptt_speech_frames = 0
            return False
        return True

    def _finish_ptt_audio(self) -> bytes | None:
        pcm = bytes(self._ptt_pcm)
        speech_frames = self._ptt_speech_frames
        self._ptt_pcm.clear()
        self._ptt_speech_frames = 0
        if len(pcm) < FRAME_BYTES * 6 or speech_frames < 2:
            return None
        return pcm

    async def stop_ptt(self) -> bytes | None:
        """Cierra el micrófono y devuelve el audio completo si hubo voz."""
        if not self._ptt_active:
            return None
        self._ptt_active = False
        await self.set_mic(False)
        return self._finish_ptt_audio()

    async def transcribe_and_emit(self, pcm: bytes) -> None:
        await self._transcribe_and_emit(pcm)

    async def _source_args(self) -> tuple[list[str], str]:
        args = [
            "parec",
            "--format=s16le",
            "--rate=16000",
            "--channels=1",
            "--latency-msec=30",
        ]
        node = self.cfg.voice.mic_node.strip()
        source_label = "source por defecto"
        if node:
            try:
                result = await asyncio.create_subprocess_exec(
                    "pactl",
                    "list",
                    "short",
                    "sources",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                out, _ = await result.communicate()
                exists = node.encode() in (out or b"")
            except Exception:
                exists = False
            if exists:
                args += ["--device=" + node]
                source_label = node
            elif self.cfg.voice.fallback_to_default:
                LOG.warning("No está el micro %s; usando el source por defecto", node)
            else:
                raise RuntimeError(f"no está el micro {node}")
        return args, source_label

    async def _start_capture(self) -> None:
        if self._capture is not None:
            return
        try:
            args, source_label = await self._source_args()
            self._capture = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except Exception as exc:
            LOG.error("No se pudo abrir el micrófono: %s", exc)
            self._capture = None
            return
        self._reset_vad()
        self._reader = asyncio.create_task(self._read_audio(), name="openassistant-mic")
        LOG.info("Micrófono activo: %s", source_label)

    async def _stop_capture(self) -> None:
        capture, self._capture = self._capture, None
        reader, self._reader = self._reader, None
        if reader is not None:
            reader.cancel()
            try:
                await reader
            except (asyncio.CancelledError, Exception):
                pass
        if capture is not None:
            try:
                capture.terminate()
                await asyncio.wait_for(capture.wait(), timeout=2)
            except Exception:
                try:
                    capture.kill()
                except Exception:
                    pass
        self._reset_vad()
        LOG.info("Micrófono desactivado")

    def _reset_vad(self) -> None:
        self._pre_roll.clear()
        self._utterance.clear()
        self._silence = 0
        self._speech = 0
        self._frames = 0

    def _process_frame(self, frame: bytes) -> bytes | None:
        """VAD state machine. Returns a complete utterance, or None."""
        if len(frame) != FRAME_BYTES:
            return None
        if self._ptt_active:
            if self._speaking:
                return None
            rms = audioop.rms(frame, 2)
            self._ptt_pcm.extend(frame)
            if rms >= self.cfg.voice.vad_threshold:
                self._ptt_speech_frames += 1
            return None
        if self._speaking:
            self._reset_vad()
            return None
        rms = audioop.rms(frame, 2)
        is_speech = rms >= self.cfg.voice.vad_threshold
        if not self._utterance:
            self._pre_roll.append(frame)
            if is_speech:
                self._speech += 1
                if self._speech >= 2:
                    self._utterance.extend(b"".join(self._pre_roll))
                    self._pre_roll.clear()
                    self._silence = 0
                    self._speech = 0
            else:
                self._speech = 0
            return None
        self._utterance.extend(frame)
        self._frames += 1
        if is_speech:
            self._silence = 0
        else:
            self._silence += 1
        if self._silence >= self._silence_frames or self._frames >= MAX_UTTERANCE_FRAMES:
            pcm = bytes(self._utterance)
            self._reset_vad()
            if len(pcm) >= FRAME_BYTES * 15:  # at least ~0.5 s
                return pcm
        return None

    async def _read_audio(self) -> None:
        assert self._capture is not None and self._capture.stdout is not None
        stdout = self._capture.stdout
        try:
            while True:
                try:
                    frame = await stdout.readexactly(FRAME_BYTES)
                except asyncio.IncompleteReadError:
                    break
                pcm = self._process_frame(frame)
                if pcm is not None:
                    await self._transcribe_and_emit(pcm)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception("Error leyendo el micrófono")
        finally:
            if self._capture is not None and self._capture.returncode is None:
                try:
                    self._capture.terminate()
                except Exception:
                    pass

    async def _transcribe(self, pcm: bytes) -> str:
        # Una transcripción en curso conserva su motor aunque se cambie desde el panel.
        stt = self._stt
        if stt is None:
            return ""
        try:
            return await asyncio.to_thread(stt.transcribe, pcm)
        except Exception:
            if stt.backend != "tinyasr":
                raise
            if self._stt is stt:
                await self._fallback_to_whisper()
            # Reintentar el mismo audio una vez, antes de emitir ningún texto.
            return await asyncio.to_thread(self._stt.transcribe, pcm)

    async def _transcribe_and_emit(self, pcm: bytes) -> None:
        try:
            text = await self._transcribe(pcm)
        except Exception:
            LOG.exception("Error transcribiendo")
            return
        text = text.strip()
        if not text:
            return
        if _strip_accents(text.lower()).strip(" .!?¡¿") in HALLUCINATIONS:
            LOG.debug("Ignorando transcripción descartada")
            return
        if self.cfg.privacy.log_prompts:
            LOG.info("Transcripción: %s", text)
        try:
            await self.on_transcript(text)
        except Exception:
            LOG.exception("Error procesando la transcripción")

    async def speak(self, text: str) -> None:
        text = clean_for_speech(text)
        if not text or not self.available:
            if self.on_tts is not None:
                await self.on_tts(False)
            return
        epoch = self._speak_epoch
        async with self._speak_lock:
            if epoch != self._speak_epoch:
                return
            self._speaking = True
            self._reset_vad()
            if self.on_tts is not None:
                await self.on_tts(True)
            wav_path: Path | None = None
            try:
                wav_path = Path(tempfile.gettempdir()) / f"openassistant-tts-{os.getpid()}.wav"
                proc = await asyncio.create_subprocess_exec(
                    str(self._piper_bin),
                    "-m",
                    str(self._piper_model),
                    "-f",
                    str(wav_path),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                self._piper_proc = proc
                _, stderr = await proc.communicate(text.encode("utf-8"))
                self._piper_proc = None
                if not self._speaking:
                    return
                if proc.returncode != 0:
                    LOG.warning("Piper falló: %s", (stderr or b"").decode(errors="replace")[:300])
                    return
                assert self._play_bin is not None
                play_args = [self._play_bin]
                if Path(self._play_bin).name == "pw-play":
                    play_args.append("--volume=0.9")
                play_args.append(str(wav_path))
                play = await asyncio.create_subprocess_exec(
                    *play_args,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                self._play_proc = play
                _, play_err = await play.communicate()
                self._play_proc = None
                if not self._speaking:
                    return
                if play.returncode != 0:
                    LOG.warning("Reproducción falló: %s", (play_err or b"").decode(errors="replace")[:300])
            except Exception:
                LOG.exception("Error hablando")
            finally:
                self._speaking = False
                if wav_path is not None:
                    wav_path.unlink(missing_ok=True)
                self._reset_vad()
                if self.on_tts is not None:
                    await self.on_tts(False)

    async def stop_speaking(self) -> None:
        self._speak_epoch += 1
        self._speaking = False
        for attr in ("_piper_proc", "_play_proc"):
            proc = getattr(self, attr)
            setattr(self, attr, None)
            if proc is None or proc.returncode is not None:
                continue
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=1)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._reset_vad()
        if self.on_tts is not None:
            await self.on_tts(False)

    async def close(self) -> None:
        await self.stop_speaking()
        self._ptt_active = False
        self._ptt_pcm.clear()
        self._ptt_speech_frames = 0
        await self._stop_capture()
        self.available = False
