import tempfile
import unittest
from datetime import date
from pathlib import Path

from openassistant.ideas import IdeaStore


class IdeaStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "libreta.md"
        self.store = IdeaStore(self.path)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_add_and_reload(self) -> None:
        self.store.add("Probar una terminal visible", created=date(2026, 12, 3))
        self.assertIn("- 2026-12-03 — Probar una terminal visible", self.path.read_text())
        reloaded = IdeaStore(self.path)
        self.assertEqual([idea.text for idea in reloaded.list()], ["Probar una terminal visible"])

    def test_duplicate_is_ignored(self) -> None:
        self.store.add("Idea repetida")
        self.store.add("idea   repetida")
        self.assertEqual(len(self.store.list()), 1)

    def test_order_preserves_registration(self) -> None:
        self.store.add("Primera idea")
        self.store.add("Segunda idea")
        self.assertEqual([idea.text for idea in self.store.list()], ["Primera idea", "Segunda idea"])

    def test_empty_notebook(self) -> None:
        self.assertEqual(self.store.list(), [])
        self.store.add("Única idea")
        self.assertEqual(len(IdeaStore(self.path).list()), 1)


if __name__ == "__main__":
    unittest.main()
