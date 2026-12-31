import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from openassistant.cli import update_agent_frontmatter
from openassistant.config import Config, load_config
from openassistant.daemon import Assistant, describe_permission, permission_question, shorten
from openassistant.memory import (
    MemoryStore,
    extract_memories_from_messages,
    extract_paths_from_text,
    is_action_prompt,
)
from openassistant.opencode import OpenCodeClient, OpenCodeError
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

    def test_absolute_paths_are_not_spoken(self):
        cleaned = clean_for_speech("Archivo abierto en /home/demo/Documentos/nota.txt")
        self.assertNotIn("/home/", cleaned)
        self.assertIn("la ruta", cleaned)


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
    def test_edit_names_the_file_in_human_terms(self):
        description = describe_permission(
            {"action": "edit", "resources": ["/home/demo/Proyectos/Proyecto_1/README.md"]}
        )
        self.assertEqual(description, "editar el archivo readme del proyecto 1")
        self.assertNotIn("/home/", description)

    def test_edit_question(self):
        question = permission_question(
            {"action": "edit", "resources": ["/home/demo/Proyectos/Proyecto_1/README.md"]}
        )
        self.assertEqual(question, "¿Puedo editar el archivo readme del proyecto 1?")

    def test_sensitive_file_stays_generic(self):
        self.assertEqual(describe_permission({"action": "edit", "resources": ["/home/demo/secreto.txt"]}), "editar un archivo")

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


class MemoryTests(unittest.TestCase):
    def test_add_search_and_dedupe(self):
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "memory.json")
            store.add("app", "Firefox", label="navegador")
            store.add("app", "firefox", label="navegador")
            self.assertEqual(len(store.items), 1)
            self.assertEqual(store.search("firefox")[0].value, "Firefox")
            self.assertIn("Memoria relevante", store.context_for("firefox"))

    def test_action_prompt(self):
        self.assertTrue(is_action_prompt("Abre la carpeta de tesis"))
        self.assertTrue(is_action_prompt("busca el archivo del presupuesto"))
        self.assertFalse(is_action_prompt("¿Qué hora es?"))

    def test_extract_memories(self):
        messages = [
            {
                "type": "assistant",
                "time": {"created": 1000},
                "content": [
                    {"type": "tool", "name": "shell", "state": {"input": {"command": "openassistant-launch firefox"}}},
                    {"type": "tool", "name": "websearch", "state": {"input": {"query": "documentación de Hyprland"}}},
                ],
            }
        ]
        found = extract_memories_from_messages(messages, since_ms=0)
        self.assertIn(("app", "firefox", "firefox"), found)
        self.assertIn(("search", "documentación de Hyprland", "documentación de Hyprland"), found)

    def test_extract_path(self):
        path = Path(__file__).resolve()
        found = extract_paths_from_text(f"El archivo está en {path}.")
        self.assertTrue(any(value == str(path) for _kind, value, _label in found))


class PermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_pending_permission_blocks_new_questions(self):
        assistant = Assistant(Config())
        assistant._config_mtime = assistant._read_config_mtime()
        assistant._pending_permission = {"id": "perm_1"}
        with self.assertRaises(RuntimeError):
            await assistant.ask("otra pregunta")

    async def test_model_change_resets_session(self):
        assistant = Assistant(Config())
        assistant._config_mtime = 1.0
        new_cfg = Config()
        new_cfg.assistant.model = "opencode-go/hy4-flash#none"
        assistant.reset_session = AsyncMock(return_value="ses_new")  # type: ignore[method-assign]
        with (
            patch("openassistant.daemon.CONFIG_PATH") as config_path,
            patch("openassistant.daemon.load_config", return_value=new_cfg),
        ):
            config_path.stat.return_value.st_mtime = 2.0
            await assistant._reload_config_if_needed()
        assistant.reset_session.assert_awaited_once()
        self.assertEqual(assistant.state.model, "opencode-go/hy4-flash#none")
        self.assertEqual(assistant.client.provider_id, "opencode-go")
        self.assertEqual(assistant.client.model_id, "hy4-flash")
        self.assertEqual(assistant.client.variant, "none")

    async def test_permission_already_gone_clears_local_state(self):
        assistant = Assistant(Config())
        assistant._pending_permission = {"id": "perm_1"}
        assistant.state.permission = {"id": "perm_1"}

        async def gone(*_args, **_kwargs):
            raise OpenCodeError(404, "permission not found")

        assistant.client.permission_reply = gone  # type: ignore[method-assign]
        await assistant.reply_permission("perm_1", "once")
        self.assertIsNone(assistant.state.permission)
        self.assertIsNone(assistant._pending_permission)


class OpenCodeDiscoveryTests(unittest.TestCase):
    def test_starts_stopped_service(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "opencode"
            fake.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = "service" ] && [ "$2" = "status" ]; then echo stopped; exit 0; fi\n'
                'if [ "$1" = "service" ] && [ "$2" = "start" ]; then echo http://127.0.0.1:59999; exit 0; fi\n'
                "exit 1\n"
            )
            fake.chmod(0o755)
            with patch.dict(os.environ, {"PATH": directory + ":" + os.environ.get("PATH", "")}):
                self.assertEqual(OpenCodeClient._discover_url(), "http://127.0.0.1:59999")


class ConfigTests(unittest.TestCase):
    def test_default_model_variant(self):
        # Probar los valores por defecto, no la configuración viva del usuario.
        cfg = load_config(Path("/nonexistent/openassistant.toml"))
        provider, model, variant = cfg.model
        self.assertEqual(provider, "opencode-go")
        self.assertEqual(model, "deepseek-v4.1-flash")
        self.assertEqual(variant, "low")


if __name__ == "__main__":
    unittest.main()
