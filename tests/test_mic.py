import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from openassistant.config import Config, load_config
from openassistant.voice import VoiceEngine


class MicSourceTests(unittest.IsolatedAsyncioTestCase):
    def make_engine(self, mic_node: str, fallback: bool = True) -> VoiceEngine:
        cfg = Config()
        cfg.voice.mic_node = mic_node
        cfg.voice.fallback_to_default = fallback
        return VoiceEngine(cfg, lambda _text: None)

    async def test_default_config_uses_system_default_source(self):
        cfg = load_config(Path("/nonexistent/openassistant.toml"))
        self.assertEqual(cfg.voice.mic_node, "")
        engine = VoiceEngine(cfg, lambda _text: None)
        args, label = await engine._source_args()
        self.assertNotIn("--device=", " ".join(args))
        self.assertIn("por defecto", label)

    async def test_configured_node_is_used_when_present(self):
        engine = self.make_engine("alsa_input.test")
        proc = MagicMock()
        proc.communicate = AsyncMock(return_value=(b"1\talsa_input.test\tPipeWire\n", b""))
        with patch(
            "openassistant.voice.asyncio.create_subprocess_exec",
            AsyncMock(return_value=proc),
        ):
            args, label = await engine._source_args()
        self.assertIn("--device=alsa_input.test", args)
        self.assertEqual(label, "alsa_input.test")

    async def test_missing_node_falls_back_to_default(self):
        engine = self.make_engine("alsa_input.no-existe", fallback=True)
        proc = MagicMock()
        proc.communicate = AsyncMock(return_value=(b"1\talsa_input.otro\tPipeWire\n", b""))
        with patch(
            "openassistant.voice.asyncio.create_subprocess_exec",
            AsyncMock(return_value=proc),
        ):
            args, label = await engine._source_args()
        self.assertNotIn("--device=", " ".join(args))
        self.assertIn("por defecto", label)

    async def test_missing_node_without_fallback_raises(self):
        engine = self.make_engine("alsa_input.no-existe", fallback=False)
        proc = MagicMock()
        proc.communicate = AsyncMock(return_value=(b"1\talsa_input.otro\tPipeWire\n", b""))
        with patch(
            "openassistant.voice.asyncio.create_subprocess_exec",
            AsyncMock(return_value=proc),
        ):
            with self.assertRaises(RuntimeError):
                await engine._source_args()


if __name__ == "__main__":
    unittest.main()
