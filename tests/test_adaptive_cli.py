import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from openassistant import cli
from openassistant.memory import MemoryStore
from openassistant.workflows import Registry


class CommandTests(unittest.TestCase):
    def test_alias_must_be_bound_to_a_valid_script(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(cli, "MemoryStore", return_value=MemoryStore(Path(d) / "k.db")),
        ):
            args = ("memory", "add", "alias", "grupo")
            self.call(*args, code=1)
            self.call(*args, "--script", "unknown", code=1)
            result = json.loads(self.call(*args, "--script", "youtube-open"))
            self.assertEqual(result["metadata"]["script"], "youtube-open")

    def call(self, *args, code=0):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(cli.main(list(args)), code, out.getvalue())
        return out.getvalue()

    def test_scripts_full_cycle(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "demo.json"
            file.write_text(
                json.dumps(
                    {
                        "id": "start-demo",
                        "description": "Demo",
                        "examples": ["demo"],
                        "steps": [{"op": "app", "value": "demo"}],
                    }
                )
            )
            registry = Registry(Path(d) / "scripts")
            with patch.object(cli, "Registry", return_value=registry):
                self.assertEqual(json.loads(self.call("scripts", "propose", str(file)))["pending"], 1)
                self.assertEqual(json.loads(self.call("scripts", "list"))["start-demo"]["active"], 0)
                self.call("scripts", "approve", "start-demo", "1")
                self.assertIn("start-demo", registry.available())
                self.call("scripts", "suspend", "start-demo")
                self.assertNotIn("start-demo", registry.available())
                self.call("scripts", "approve", "start-demo", "42", code=1)

    def test_learning_and_metrics(self):
        with patch.object(cli, "api") as api:
            self.call("learning", "mode", "once")
            api.assert_called_once_with("POST", "/learning", {"key": "mode", "value": "once"})
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(cli, "MemoryStore", return_value=MemoryStore(Path(d) / "k.db")),
        ):
            self.assertEqual(
                json.loads(self.call("metrics", "--days", "14")),
                {"days": 14, "runs": [], "evidence": []},
            )
            self.call("metrics", "--days", "91", code=1)

    def test_manual_private_entries(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(cli, "MemoryStore", return_value=MemoryStore(Path(d) / "k.db")),
        ):
            key = json.loads(self.call("memory", "add", "entity", "prueba"))["id"]
            self.assertIn("prueba", self.call("memory", "list"))
            self.assertEqual(json.loads(self.call("memory", "find", "prueba", "--json"))[0]["id"], key)
            self.call("memory", "clear", code=2)
            self.call("memory", "forget", key)
            self.assertEqual(self.call("memory", "list"), "")
