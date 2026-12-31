"""Reconocimiento local compartido por el micrófono y setup-voice."""

from __future__ import annotations

from pathlib import Path

from .config import VoiceConfig

TINYASR_MODEL_DIR = Path.home() / ".local" / "share" / "openassistant" / "models" / "tinyasr"


class SpeechRecognizer:
    def __init__(self, backend: str, cfg: VoiceConfig) -> None:
        self.backend = backend
        self.language = cfg.stt_language
        if backend == "whisper":
            from faster_whisper import WhisperModel

            self.model = WhisperModel(cfg.stt_model, device="cpu", compute_type="int8")
        elif backend == "tinyasr":
            from tinyasr_kit import Transcriber

            self.model = Transcriber(
                languages=[self.language], paragraphs=False, model_dir=TINYASR_MODEL_DIR
            )
            # El constructor es diferido. Cargar el modelo y Silero con un segundo
            # de silencio antes de reemplazar el motor que está funcionando.
            self.transcribe(bytes(16000 * 2))
        else:
            raise ValueError(f"Motor de transcripción inválido: {backend}")

    def transcribe(self, source: bytes | Path) -> str:
        """Recibe PCM s16le mono a 16 kHz del micrófono o un archivo de prueba."""
        if isinstance(source, bytes):
            import numpy as np

            audio = np.frombuffer(source, dtype="<i2").astype(np.float32) / 32768.0
        else:
            audio = str(source)
        if self.backend == "tinyasr":
            return self.model.transcribe(audio, language=self.language, beam_size=1).text.strip()
        segments, _ = self.model.transcribe(
            audio,
            language=self.language,
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()
