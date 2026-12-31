import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from openassistant.config import Config
from openassistant.daemon import Assistant
from openassistant.opencode import OpenCodeClient
from openassistant.past_sessions import archive_session, format_duration


def _sample_messages():
    base = 1_798_727_875_000
    return [
        {
            "type": "user",
            "time": {"created": base},
            "text": (
                "Aplicación activa: firefox\n"
                "El usuario adjunta una captura actual de su pantalla (todos los monitores).\n\n"
                "Abre un video musical de los 80 en el navegador"
            ),
        },
        {
            "type": "assistant",
            "time": {"created": base + 1_000},
            "content": [
                {"type": "reasoning", "text": "razonamiento interno"},
                {"type": "tool", "name": "shell"},
                {"type": "tool", "name": "websearch"},
            ],
        },
        {
            "type": "assistant",
            "time": {"created": base + 32_000},
            "content": [
                {"type": "tool", "name": "shell"},
                {"type": "text", "text": "Abierto “Take On Me” de a-ha. Cambio."},
            ],
        },
        {
            "type": "user",
            "time": {"created": base + 65_000},
            "text": "¿Qué canción suena?",
        },
        {
            "type": "assistant",
            "time": {"created": base + 70_000},
            "content": [{"type": "text", "text": "Suena “Take On Me”. Cambio."}],
        },
    ]


class ArchiveFormatTests(unittest.TestCase):
    def test_archive_session_writes_markdown(self):
        with tempfile.TemporaryDirectory() as directory:
            path = archive_session(
                _sample_messages(),
                session_id="ses_abc",
                reason="Reinicio manual (Alt+B)",
                directory=Path(directory),
            )
            self.assertIsNotNone(path)
            assert path is not None
            self.assertEqual(path.parent, Path(directory))
            self.assertTrue(path.name.endswith("-abre-un-video-musical-de-los-80-en-el-navegador.md"))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            text = path.read_text()
            self.assertIn("# Abre un video musical de los 80 en el navegador", text)
            self.assertIn("- **Inicio:**", text)
            self.assertIn("- **Fin:**", text)
            self.assertIn("- **Duración:** 1 min 10 s", text)
            self.assertIn("- **Motivo:** Reinicio manual (Alt+B)", text)
            self.assertIn("- **Sesión:** `ses_abc`", text)
            self.assertIn("## Resumen", text)
            self.assertIn("- **Petición:** Abre un video musical de los 80 en el navegador", text)
            self.assertIn("  - **Resultado:** Abierto “Take On Me” de a-ha. Cambio.", text)
            self.assertIn("  - **Herramientas:** shell, websearch", text)
            self.assertIn("¿Qué canción suena?", text)
            self.assertIn("Suena “Take On Me”. Cambio.", text)
            self.assertNotIn("Aplicación activa: firefox", text)
            self.assertNotIn("razonamiento interno", text)
            self.assertIn("## Conversación", text)

    def test_empty_messages_are_not_archived(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(archive_session([], directory=Path(directory)))
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_duplicate_names_do_not_overwrite_previous_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            first = archive_session(_sample_messages(), directory=Path(directory))
            second = archive_session(_sample_messages(), directory=Path(directory))
            self.assertNotEqual(first, second)
            assert first is not None and second is not None
            self.assertRegex(second.name, r"-\d+\.md$")
            self.assertTrue(first.exists())
            self.assertTrue(second.exists())

    def test_duration_format(self):
        self.assertEqual(format_duration(0), "0 s")
        self.assertEqual(format_duration(45), "45 s")
        self.assertEqual(format_duration(70), "1 min 10 s")
        self.assertEqual(format_duration(3600 + 120), "1 h 2 min")
        self.assertEqual(format_duration(3600 + 120 + 3), "1 h 2 min 3 s")


class ArchiveIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_archive_reads_all_pages_and_encodes_cursor(self):
        client = Assistant(Config()).client
        client.request = AsyncMock(
            side_effect=[
                {"data": [{"id": "new"}], "cursor": {"next": "q+/="}},
                {"data": [{"id": "old"}], "cursor": {"next": None}},
            ]
        )
        rows = await client.session_messages("ses_old", limit=None)
        self.assertEqual([r["id"] for r in rows], ["new", "old"])
        self.assertIn("cursor=q%2B%2F%3D", client.request.await_args.args[1])

    async def test_failure_to_archive_does_not_delete_session(self):
        a = Assistant(Config())
        a.client.request = AsyncMock()
        a.client.session_messages = AsyncMock(side_effect=TimeoutError)
        with self.assertLogs(level="WARNING"):
            await a.client.retire("ses_old", "reset")
        a.client.request.assert_not_awaited()

    async def test_repeated_cursor_cannot_create_partial_backup(self):
        client = Assistant(Config()).client
        client.request = AsyncMock(return_value={"data": [{"id": "one"}], "cursor": {"next": "loop"}})
        with self.assertRaises(ValueError):
            await client.session_messages("ses_old", limit=None)

    async def test_assistant_archives_before_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            assistant = Assistant(Config())
            assistant.client.session_id = "ses_old"
            assistant.client.session_messages = AsyncMock(return_value=_sample_messages())  # type: ignore[method-assign]
            archived = []

            def fake_archive(messages, **kwargs):
                archived.append((messages, kwargs))
                return Path(directory) / "archive.md"

            from unittest.mock import patch

            with patch("openassistant.daemon.archive_session", side_effect=fake_archive):
                path = await assistant._archive_session("ses_old", "Cambio de modelo")
            self.assertIsNotNone(path)
            assistant.client.session_messages.assert_awaited_once_with("ses_old", limit=None)
            self.assertEqual(archived[0][1]["session_id"], "ses_old")
            self.assertEqual(archived[0][1]["reason"], "Cambio de modelo")

    async def test_model_change_on_startup_archives_old_session_before_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            events = []

            async def on_reset(session_id, reason):
                events.append(("archive", session_id, reason))
                return Path(directory) / "archive.md"

            client = OpenCodeClient(
                ("opencode", "new-model", None),
                "openassistant",
                Path(directory),
                "OpenAssistant",
                on_session_reset=on_reset,
            )
            client.session_id = "ses_old"
            client._session_file = Path(directory) / "session.json"

            async def fake_request(method, path, body=None, timeout=60):
                if method == "GET" and path.startswith("/api/session/ses_old"):
                    return {"data": {"model": {"providerID": "opencode-go", "id": "old-model"}}}
                if method == "DELETE":
                    events.append(("delete", path))
                    return {}
                if method == "POST" and path == "/api/session":
                    return {"data": {"id": "ses_new"}}
                if method == "PATCH":
                    return {}
                raise AssertionError(f"Petición inesperada: {method} {path}")

            client.request = fake_request  # type: ignore[method-assign]
            new_id = await client.ensure_session()
            self.assertEqual(new_id, "ses_new")
            self.assertEqual(
                events,
                [
                    ("archive", "ses_old", "Cambio de modelo"),
                    ("delete", "/api/session/ses_old"),
                ],
            )


if __name__ == "__main__":
    unittest.main()
