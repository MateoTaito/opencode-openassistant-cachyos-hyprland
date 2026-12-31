import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from aiohttp.test_utils import TestClient, TestServer

from openassistant.config import Config, load_config, write_voice_stt_backend
from openassistant.daemon import Assistant, make_app
from openassistant.stt import SpeechRecognizer, TINYASR_MODEL_DIR
from openassistant.voice import VoiceEngine


class RecognizerTests(unittest.TestCase):
    def test_default_and_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text('[voice]\n# conservar\npush_to_talk = true\nstt_model = "base"\n')
            self.assertEqual(load_config(path).voice.stt_backend, "whisper")
            for name in ("tinyasr", "whisper"):
                write_voice_stt_backend(name, path)
                voice = load_config(path).voice
                self.assertEqual(voice.stt_backend, name)
                self.assertTrue(voice.push_to_talk)
                self.assertEqual(voice.stt_model, "base")
                self.assertIn("# conservar", path.read_text())
            self.assertEqual(path.read_text().count("stt_backend"), 1)
            with self.assertRaises(ValueError):
                write_voice_stt_backend("unknown", path)
            path.write_text('[voice]\nstt_backend = "unknown"\n')
            with self.assertRaisesRegex(ValueError, "stt_backend"):
                load_config(path)

    def test_tinyasr_loads_language_before_switch_and_uses_public_api(self):
        kit = Mock()
        transcribe = kit.Transcriber.return_value.transcribe
        transcribe.return_value.text = " Hola. "
        with (
            patch.dict(sys.modules, {"tinyasr_kit": kit}),
            patch.object(SpeechRecognizer, "transcribe") as warm_up,
        ):
            stt = SpeechRecognizer("tinyasr", Config().voice)
            warm_up.assert_called_once_with(bytes(32000))
        kit.Transcriber.assert_called_once_with(
            languages=["es"], paragraphs=False, model_dir=TINYASR_MODEL_DIR
        )
        self.assertEqual(stt.transcribe(Path("test.wav")), "Hola.")
        transcribe.assert_called_once_with("test.wav", language="es", beam_size=1)

    def test_whisper_unchanged_without_tinyasr(self):
        whisper = Mock()
        transcribe = whisper.WhisperModel.return_value.transcribe
        transcribe.return_value = ([Mock(text=" Hola "), Mock(text=" mundo ")], None)
        with patch.dict(sys.modules, {"faster_whisper": whisper, "tinyasr_kit": None}):
            stt = SpeechRecognizer("whisper", Config().voice)
            self.assertEqual(stt.transcribe(Path("test.wav")), "Hola mundo")
        whisper.WhisperModel.assert_called_once_with("small", device="cpu", compute_type="int8")
        transcribe.assert_called_once_with(
            "test.wav", language="es", beam_size=1, vad_filter=True, condition_on_previous_text=False
        )


class BackendSwitchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "config.toml"
        self.path.write_text("[voice]\nenabled = true\npush_to_talk = true\n")
        self.enterContext(patch("openassistant.daemon.CONFIG_PATH", self.path))
        self.assistant = a = Assistant(load_config(self.path))
        a.state.session_id = "unchanged"
        self.emit = AsyncMock()
        self.voice = a.voice = VoiceEngine(a.cfg, self.emit, on_stt_fallback=a._on_stt_fallback)
        self.whisper = Mock(backend="whisper")
        self.tiny = Mock(backend="tinyasr")
        self.voice._stt = self.whisper
        self.voice.available = a.state.voice_online = True
        a.state.stt_backend = "whisper"
        self.loader = self.enterContext(patch("openassistant.voice.SpeechRecognizer"))
        self.loader.side_effect = lambda name, cfg: self.tiny if name == "tinyasr" else self.whisper

    async def test_authenticated_switch_both_ways_preserves_ptt_and_session(self):
        a = self.assistant
        headers = {"Authorization": "Bearer test"}
        async with TestClient(TestServer(make_app(a, "test"))) as client:
            self.assertEqual((await client.post("/voice/stt")).status, 401)
            for invalid in ([], {}, {"backend": True}, {"backend": "unavailable"}):
                response = await client.post("/voice/stt", json=invalid, headers=headers)
                self.assertEqual(response.status, 400)
            for name in ("tinyasr", "whisper"):
                response = await client.post("/voice/stt", json={"backend": name}, headers=headers)
                self.assertEqual(response.status, 202)
                await a._stt_task
                state = (await (await client.get("/state", headers=headers)).json())["data"]
                self.assertEqual(state["stt_backend"], name)
                self.assertEqual(state["stt_preference"], name)
                self.assertEqual(state["stt_loading"], "")
                self.assertEqual(state["session_id"], "unchanged")
                self.assertTrue(state["ptt_enabled"])
                self.assertFalse(state["mic_enabled"])
                self.assertEqual(load_config(self.path).voice.stt_backend, name)
            self.voice.available = False
            response = await client.post("/voice/stt", json={"backend": "tinyasr"}, headers=headers)
            self.assertEqual(response.status, 409)

    async def test_failed_download_or_save_keeps_working_engine_and_config(self):
        a = self.assistant
        original = self.path.read_bytes()
        for error in (ImportError("missing"), OSError("offline"), None):
            self.loader.side_effect = error
            self.loader.return_value = self.tiny
            with (
                patch("openassistant.daemon.write_voice_stt_backend", side_effect=OSError()) as save,
                self.assertLogs("openassistant", level="ERROR"),
            ):
                a.request_stt_backend("tinyasr")
                self.assertEqual(a.state.stt_loading, "tinyasr")
                with self.assertRaises(RuntimeError):
                    a.request_stt_backend("whisper")
                await a._stt_task
            self.assertEqual(save.call_count, int(error is None))
            self.assertEqual(a.state.stt_loading, "")
            self.assertTrue(a.state.stt_error)
            self.assertIs(self.voice._stt, self.whisper)
            self.assertEqual(self.path.read_bytes(), original)

    async def test_missing_kit_at_start_falls_back_and_can_be_disabled(self):
        a = self.assistant
        write_voice_stt_backend("tinyasr", self.path)
        a.state.stt_preference = a.cfg.voice.stt_backend = "tinyasr"
        self.voice._stt = None
        self.voice._piper_model = self.voice._piper_bin = self.path
        self.voice._play_bin = "pw-play"
        self.loader.side_effect = [ImportError("missing"), self.whisper]
        with self.assertLogs("openassistant.voice", level="ERROR"):
            await self.voice.start()
        self.assertTrue(self.voice.available)
        self.assertEqual(self.voice.stt_backend, "whisper")
        self.assertEqual(a.state.stt_preference, "tinyasr")
        self.assertIn("Whisper", a.state.stt_error)
        a.request_stt_backend("whisper")
        await a._stt_task
        self.assertEqual(a.state.stt_error, "")
        self.assertEqual(load_config(self.path).voice.stt_backend, "whisper")

    async def test_runtime_failure_retries_audio_once_but_silence_never_retries(self):
        a = self.assistant
        a.request_stt_backend("tinyasr")
        await a._stt_task
        self.tiny.transcribe.return_value = ""
        await self.voice.transcribe_and_emit(b"silence")
        self.emit.assert_not_awaited()
        self.whisper.transcribe.assert_not_called()
        self.tiny.transcribe.side_effect = RuntimeError("decoder")
        self.whisper.transcribe.return_value = " Abre el calendario. "
        with self.assertLogs("openassistant.voice", level="ERROR"):
            await self.voice.transcribe_and_emit(b"pcm")
        self.whisper.transcribe.assert_called_once_with(b"pcm")
        self.emit.assert_awaited_once_with("Abre el calendario.")
        self.assertEqual(a.state.stt_backend, "whisper")
        self.assertTrue(a.state.stt_error)
