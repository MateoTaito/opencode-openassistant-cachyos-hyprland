import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from datetime import date, timedelta
from pathlib import Path

from openassistant.config import Config
from openassistant.daemon import Assistant
from openassistant.notes import AmbiguousTask, NotesStore


class NotesStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "notas.md"
        self.store = NotesStore(self.path)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_add_task_and_reload(self) -> None:
        self.store.add_task("Comprar filtro", created=date(2026, 12, 1))
        self.assertIn("- [ ] 2026-12-01 — Comprar filtro", self.path.read_text())
        reloaded = NotesStore(self.path)
        self.assertEqual([task.text for task in reloaded.pending()], ["Comprar filtro"])

    def test_duplicate_pending_is_ignored(self) -> None:
        self.store.add_task("Comprar filtro")
        self.store.add_task("comprar   filtro")
        self.assertEqual(len(self.store.pending()), 1)

    def test_done_moves_task_to_history(self) -> None:
        self.store.add_task("Comprar filtro")
        self.store.complete_task("filtro")
        self.assertEqual(self.store.pending(), [])
        self.assertEqual([task.text for task in self.store.done()], ["Comprar filtro"])
        reloaded = NotesStore(self.path)
        self.assertEqual(reloaded.pending(), [])
        self.assertEqual(len(reloaded.done()), 1)

    def test_delete_removes_task(self) -> None:
        self.store.add_task("Comprar filtro")
        self.store.delete_task("filtro")
        self.assertEqual(self.store.pending(), [])

    def test_ambiguous_match(self) -> None:
        self.store.add_task("Comprar pan")
        self.store.add_task("Comprar leche")
        with self.assertRaises(AmbiguousTask):
            self.store.complete_task("comprar")

    def test_stale_uses_strictly_more_than_days(self) -> None:
        self.store.add_task("Vieja", created=date.today() - timedelta(days=4))
        self.store.add_task("Justo", created=date.today() - timedelta(days=3))
        self.store.add_task("Nueva", created=date.today())
        stale = self.store.stale_tasks(3)
        self.assertEqual([task.text for task in stale], ["Vieja"])


@patch("openassistant.daemon.show_panel", new=AsyncMock())
class StaleTaskDaemonTests(unittest.IsolatedAsyncioTestCase):
    def make_assistant(self) -> tuple[Assistant, tempfile.TemporaryDirectory]:
        directory = tempfile.TemporaryDirectory()
        assistant = Assistant(Config())
        assistant.notes = NotesStore(Path(directory.name) / "notas.md")
        assistant.client.session_id = "ses_test"
        assistant._stale_checked_session = ""
        return assistant, directory

    async def test_first_prompt_holds_for_stale_task(self) -> None:
        assistant, directory = self.make_assistant()
        with directory:
            assistant.notes.add_task("Tarea vieja", created=date.today() - timedelta(days=4))
            await assistant.ask("hola")
            self.assertTrue(assistant.queue.empty())
            self.assertIsNotNone(assistant.state.question)
            self.assertEqual(assistant._held_prompt, ("hola", False))

    async def test_yes_deletes_and_queues_held_prompt(self) -> None:
        assistant, directory = self.make_assistant()
        with directory:
            assistant.notes.add_task("Tarea vieja", created=date.today() - timedelta(days=4))
            await assistant.ask("hola")
            with self.assertRaises(RuntimeError):
                await assistant.ask("sí")
            await assistant._on_transcript("sí")
            self.assertEqual(len(assistant.notes.pending()), 1)
            await assistant._answer_stale("sí")
            self.assertEqual(assistant.queue.qsize(), 1)
            self.assertIsNone(assistant.state.question)
            self.assertEqual(assistant.notes.pending(), [])

    async def test_no_keeps_task_and_queues_held_prompt(self) -> None:
        assistant, directory = self.make_assistant()
        with directory:
            assistant.notes.add_task("Tarea vieja", created=date.today() - timedelta(days=4))
            await assistant.ask("hola")
            await assistant._answer_stale("no")
            self.assertEqual(assistant.queue.qsize(), 1)
            self.assertEqual(len(assistant.notes.pending()), 1)

    async def test_first_prompt_without_stale_is_queued(self) -> None:
        assistant, directory = self.make_assistant()
        with directory:
            assistant.notes.add_task("Tarea nueva", created=date.today())
            await assistant.ask("hola")
            self.assertEqual(assistant.queue.qsize(), 1)
            self.assertIsNone(assistant.state.question)


if __name__ == "__main__":
    unittest.main()
