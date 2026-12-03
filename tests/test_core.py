import struct
import unittest

from openassistant.cli import update_agent_frontmatter
from openassistant.config import load_config
from openassistant.daemon import describe_permission, shorten
from openassistant.voice import FRAME_BYTES, VoiceEngine, clean_for_speech


class ShortenTests(unittest.TestCase):
    def test_short_answer_is_untouched(self):
        short, full, truncated = shorten("Hola.", 2, 240)
        self.assertEqual(short, "Hola.")
        self.assertEqual(full, "Hola.")
        self.assertFalse(truncated)

    def test_more_than_two_lines_is_truncated(self):
        short, full, truncated = shorten("uno\ndos\ntres", 2, 240)
        self.assertEqual(short, "uno\ndos…")
        self.assertEqual(full, "uno\ndos\ntres")
        self.assertTrue(truncated)

    def test_long_line_is_cut(self):
        short, full, truncated = shorten("x" * 300, 2, 50)
        self.assertEqual(len(short), 51)
        self.assertTrue(short.endswith("…"))
        self.assertTrue(truncated)

    def test_allow_long_keeps_everything(self):
        text = "uno\ndos\ntres"
        short, full, truncated = shorten(text, 2, 240, allow_long=True)
        self.assertEqual(short, text)
        self.assertFalse(truncated)


class SpeechCleanupTests(unittest.TestCase):
    def test_markdown_and_urls_are_removed(self):
        cleaned = clean_for_speech("**Hola** [link](https://example.com) `code` https://x.test")
        self.assertNotIn("**", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertIn("Hola", cleaned)


class VadTests(unittest.TestCase):
    def test_vad_emits_utterance_after_silence(self):
        cfg = load_config()
        engine = VoiceEngine(cfg, lambda _text: None)

        def frame(amplitude):
            return struct.pack("<h", amplitude) * (FRAME_BYTES // 2)

        frames = [frame(0)] * 5
        frames += [frame(6000)] * 40
        frames += [frame(0)] * 40
        utterances = []
        for item in frames:
            pcm = engine._process_frame(item)
            if pcm:
                utterances.append(pcm)
        self.assertEqual(len(utterances), 1)
        self.assertGreater(len(utterances[0]), FRAME_BYTES * 15)


class PermissionDescriptionTests(unittest.TestCase):
    def test_edit_has_no_path(self):
        self.assertEqual(describe_permission({"action": "edit", "resources": ["/home/mts/secreto.txt"]}), "modificar un archivo")

    def test_open_folder(self):
        self.assertEqual(
            describe_permission({"action": "shell", "resources": ["xdg-open /tmp"]}),
            "abrir una carpeta",
        )

    def test_remove_has_no_path(self):
        self.assertEqual(
            describe_permission({"action": "shell", "resources": ["rm -rf /tmp/cosa"]}),
            "borrar un archivo o carpeta",
        )

    def test_websearch(self):
        self.assertEqual(describe_permission({"action": "websearch", "resources": ["algo"]}), "buscar en internet")


class AgentFrontmatterTests(unittest.TestCase):
    def test_model_and_steps_are_replaced(self):
        text = "---\nmode: primary\nmodel: old/model#none\nsteps: 8\n---\n\nHola\n"
        updated = update_agent_frontmatter(text, "opencode-go/deepseek-v4.1-flash#low", 24)
        self.assertIn("model: opencode-go/deepseek-v4.1-flash#low\n", updated)
        self.assertIn("steps: 24\n", updated)
        self.assertIn("\nHola\n", updated)
        self.assertNotIn("steps: 8", updated)


class ConfigTests(unittest.TestCase):
    def test_default_model_variant(self):
        cfg = load_config()
        provider, model, variant = cfg.model
        self.assertEqual(provider, "opencode-go")
        self.assertEqual(model, "deepseek-v4.1-flash")
        self.assertEqual(variant, "low")


if __name__ == "__main__":
    unittest.main()
