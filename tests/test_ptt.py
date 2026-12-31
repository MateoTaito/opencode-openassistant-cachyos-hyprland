import argparse
import asyncio
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from openassistant import daemon as daemon_module
from openassistant.cli import cmd_render_binds
from openassistant.config import Config, load_config, write_voice_push_to_talk
from openassistant.daemon import Assistant
from openassistant.voice import FRAME_BYTES, VoiceEngine


def frame(amplitude: int) -> bytes:
    return struct.pack("<h", amplitude) * (FRAME_BYTES // 2)


class PushToTalkVoiceTests(unittest.TestCase):
    def make_engine(self) -> VoiceEngine:
        cfg = load_config(Path("/nonexistent/openassistant.toml"))
        return VoiceEngine(cfg, lambda _text: None)

    def test_ptt_collects_audio_and_does_not_emit_before_release(self):
        engine = self.make_engine()
        engine._ptt_active = True
        frames = [frame(0)] * 4 + [frame(6000)] * 20 + [frame(0)] * 40
        utterances = []
        for item in frames:
            pcm = engine._process_frame(item)
            if pcm:
                utterances.append(pcm)
        self.assertEqual(utterances, [])
        pcm = engine._finish_ptt_audio()
        self.assertIsNotNone(pcm)
        assert pcm is not None
        self.assertEqual(len(pcm), FRAME_BYTES * len(frames))
        self.assertIsNone(engine._finish_ptt_audio())

    def test_ptt_ignores_silence_or_too_short_audio(self):
        engine = self.make_engine()
        engine._ptt_active = True
        for _ in range(20):
            self.assertIsNone(engine._process_frame(frame(0)))
        self.assertIsNone(engine._finish_ptt_audio())

        engine._ptt_active = True
        for _ in range(2):
            engine._process_frame(frame(6000))
        self.assertIsNone(engine._finish_ptt_audio())

    def test_normal_vad_still_emits_after_silence(self):
        engine = self.make_engine()
        frames = [frame(0)] * 5 + [frame(6000)] * 40 + [frame(0)] * 40
        utterances = []
        for item in frames:
            pcm = engine._process_frame(item)
            if pcm:
                utterances.append(pcm)
        self.assertEqual(len(utterances), 1)


class PushToTalkConfigTests(unittest.TestCase):
    def test_write_voice_push_to_talk_preserves_comments_and_roundtrips(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text(
                "# comentario\n[voice]\n# límite\nenabled = true\nvad_threshold = 300\n\n"
                "[memory]\nenabled = true\n"
            )
            write_voice_push_to_talk(True, path)
            text = path.read_text()
            self.assertIn("push_to_talk = true\n", text)
            self.assertIn("# comentario\n", text)
            self.assertIn("# límite\n", text)
            self.assertTrue(load_config(path).voice.push_to_talk)
            write_voice_push_to_talk(False, path)
            self.assertFalse(load_config(path).voice.push_to_talk)
            self.assertEqual(path.read_text().count("push_to_talk ="), 1)


class PushToTalkDaemonTests(unittest.IsolatedAsyncioTestCase):
    def make_assistant(self) -> tuple[Assistant, MagicMock]:
        assistant = Assistant(Config())
        voice = MagicMock()
        voice.available = True
        voice.set_mic = AsyncMock(return_value=True)
        voice.start_ptt = AsyncMock(return_value=True)
        voice.stop_ptt = AsyncMock(return_value=b"audio-pcm")
        voice.transcribe_and_emit = AsyncMock()
        assistant.voice = voice
        return assistant, voice

    async def test_ptt_start_requires_mode_and_activates_mic(self):
        assistant, voice = self.make_assistant()
        self.assertFalse(await assistant.ptt_start())
        voice.start_ptt.assert_not_awaited()

        assistant.state.ptt_enabled = True
        self.assertTrue(await assistant.ptt_start())
        voice.start_ptt.assert_awaited_once_with()
        self.assertTrue(assistant.state.mic_enabled)
        self.assertTrue(assistant._ptt_held)

        await assistant.ptt_stop()
        voice.stop_ptt.assert_awaited_once_with()
        self.assertFalse(assistant.state.mic_enabled)
        self.assertFalse(assistant._ptt_held)
        await asyncio.sleep(0)
        voice.transcribe_and_emit.assert_awaited_once_with(b"audio-pcm")

    async def test_ptt_start_blocked_while_working_unless_answering(self):
        assistant, voice = self.make_assistant()
        assistant.state.ptt_enabled = True
        assistant.state.working = True
        self.assertFalse(await assistant.ptt_start())
        voice.start_ptt.assert_not_awaited()

        assistant._pending_permission = {"id": "perm_1"}
        self.assertFalse(await assistant.ptt_start())
        assistant._pending_permission = None
        assistant.state.stall = {"id": "stall_1"}
        self.assertTrue(await assistant.ptt_start())
        voice.start_ptt.assert_awaited_once_with()

    async def test_toggle_ptt_persists_and_switches_mic(self):
        assistant, voice = self.make_assistant()
        with patch.object(assistant, "_read_config_mtime", return_value=123.0), patch.object(
            daemon_module, "write_voice_push_to_talk"
        ) as writer:
            self.assertTrue(await assistant.toggle_ptt())
            writer.assert_called_once_with(True, daemon_module.CONFIG_PATH)
            self.assertTrue(assistant.state.ptt_enabled)
            self.assertFalse(assistant.state.mic_enabled)
            voice.set_mic.assert_awaited_with(False)

            self.assertFalse(await assistant.toggle_ptt())
            writer.assert_called_with(False, daemon_module.CONFIG_PATH)
            self.assertFalse(assistant.state.ptt_enabled)
            voice.set_mic.assert_awaited_with(True)
            self.assertTrue(assistant.state.mic_enabled)

    async def test_orphan_stop_prevents_stuck_mic_after_fast_tap(self):
        assistant, voice = self.make_assistant()
        assistant.state.ptt_enabled = True
        await assistant.ptt_stop()
        self.assertFalse(await assistant.ptt_start())
        voice.start_ptt.assert_not_awaited()
        self.assertFalse(assistant.state.mic_enabled)

    async def test_toggle_mic_is_ignored_in_ptt_mode(self):
        assistant, voice = self.make_assistant()
        assistant.state.ptt_enabled = True
        assistant.state.mic_enabled = False
        self.assertFalse(await assistant.toggle_mic())
        voice.set_mic.assert_not_awaited()

    async def test_permission_does_not_auto_enable_mic_in_ptt_mode(self):
        assistant, voice = self.make_assistant()
        assistant.state.ptt_enabled = True
        assistant._mic_paused_by_work = True
        await assistant._enable_mic_for_permission()
        voice.set_mic.assert_not_awaited()
        self.assertFalse(assistant.state.mic_enabled)


class PushToTalkBindsTests(unittest.TestCase):
    def test_render_binds_includes_press_and_release_for_ptt(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "openassistant.lua"
            with (
                patch("openassistant.cli.BINDS_PATH", path),
                patch("openassistant.cli._binds_cli_command", return_value="$HOME/.local/bin/openassistant"),
            ):
                self.assertEqual(cmd_render_binds(argparse.Namespace()), 0)
            content = path.read_text()
            self.assertIn(
                'hl.bind("ALT + bar", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant ptt-start"))',
                content,
            )
            self.assertIn(
                'hl.bind("ALT + bar", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant ptt-stop"), { release = true })',
                content,
            )

    def test_render_binds_uses_absolute_command_for_hyprland(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            local_bin = home / ".local" / "bin"
            local_bin.mkdir(parents=True)
            (local_bin / "openassistant").touch()
            with patch("openassistant.cli.Path.home", return_value=home):
                from openassistant.cli import _binds_cli_command

                self.assertEqual(_binds_cli_command(), "$HOME/.local/bin/openassistant")


if __name__ == "__main__":
    unittest.main()
