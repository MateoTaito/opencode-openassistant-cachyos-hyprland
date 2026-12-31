import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from openassistant.learning import Metrics, environment, report, learning_command, redact
from openassistant.memory import MemoryStore, extract_memories_from_messages, safe_url, safe_path
from openassistant.workflows import Registry, select


class KnowledgeTests(unittest.TestCase):
    def test_environment_is_scoped_to_task(self):
        from openassistant.learning import relevant_environment

        facts = {"home": "~", "monitors": [{"name": "demo"}], "apps": ["editor", "web"]}
        self.assertEqual(relevant_environment(facts, "Hola"), {})
        self.assertEqual(relevant_environment(facts, "Abre editor"), {"apps": ["editor"]})
        self.assertEqual(relevant_environment(facts, "muestra la carpeta"), {"home": "~"})
        self.assertEqual(
            relevant_environment(facts, "mueve la ventana"), {"monitors": facts["monitors"]}
        )

    def test_risky_procedure_only_for_matching_operation(self):
        s = MemoryStore(self.path)
        self.reg.propose(
            {
                "id": "tab-stop",
                "description": "Cerrar la pestaña",
                "examples": ["cierra youtube"],
                "steps": [{"op": "close-tab", "value": "YouTube"}],
            }
        )
        self.reg.activate("tab-stop", 1)

        def route(text):
            return list(select(text, s, self.reg, "task", "browser", 4).scripts)

        self.assertEqual(route("abre youtube"), ["youtube-open"])
        self.assertEqual(route("cierra youtube"), ["tab-stop"])
        self.assertEqual(route("borra el archivo"), [])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "knowledge.sqlite3"
        self.reg = Registry(self.root / "scripts")

    def test_private_migration_once_no_resurrection(self):
        legacy = self.root / "memory.json"
        legacy.write_text(
            json.dumps(
                {
                    "items": [
                        {"kind": "app", "value": "Firefox", "uses": 80},
                        {"kind": "search", "value": "https://unknown.invalid/?token=private"},
                        {"kind": "app", "value": "firefox"},
                        {"kind": "invalid", "value": "bad"},
                        {},
                    ]
                }
            )
        )
        old = legacy.read_bytes()
        store = MemoryStore(self.path)
        self.assertEqual(len(store.list()), 1)
        self.assertEqual(store.list()[0].uses, 0)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        store.clear()
        self.assertEqual(MemoryStore(self.path).list(), [])
        self.assertEqual(legacy.read_bytes(), old)

    def test_empty_home_and_corrupt_import(self):
        self.assertEqual(MemoryStore(self.path).items, [])
        broken = self.root / "bad.json"
        broken.write_text("{")
        with self.assertRaises(ValueError):
            MemoryStore(broken)
        self.assertEqual(broken.read_text(), "{")

    def test_requests_previous_regression(self):
        store = MemoryStore(self.path)
        store.add("app", "Firefox", "mi navegador")
        store.add("routine", "revisar tesis", "Abrir el último PDF")
        for query in ["Firefox", "Abre Firefox", "Ábreme Firefox, por favor.", "lanza mi navegador"]:
            with self.subTest(query=query):
                self.assertIn("Firefox", store.context_for(query))
        for query in ["quiero revisar mi tesis", "abre mi tesis", "último PDF"]:
            self.assertEqual(store.search(query)[0].kind, "routine")
        for query in ["abre la", "' OR * NEAR (", "nada relacionado", "por favor"]:
            self.assertEqual(store.search(query), [])
        self.assertEqual(store.context_for("tesis", 0), "")

    def test_two_clients_never_overwrite_manual(self):
        first, second = MemoryStore(self.path), MemoryStore(self.path)
        item = first.add("app", "Firefox", "Navegador preferido")
        second.add("app", "firefox", "firefox", "auto")
        first.search("firefox")
        self.assertEqual(first.list(), [item])
        first.forget(item.id)
        second.add("app", "App2")
        self.assertEqual(len(first.list()), 1)
        self.assertEqual(first.forget(""), 0)

    def test_prune_protects_preferences(self):
        store = MemoryStore(self.path, 2)
        store.add("preference", "editor")
        store.add("app", "A", source="auto")
        store.add("app", "B", source="auto")
        self.assertEqual({i.value for i in store.list()}, {"editor", "B"})
        store.add("note", "otra")
        with self.assertRaises(ValueError):
            store.add("app", "C", source="auto")

    def test_time_context_and_correction(self):
        s = MemoryStore(self.path)
        old = s.add("entity", "Proyecto Antiguo")
        recent = s.add("entity", "Proyecto Actual")
        with patch("openassistant.memory.time.time", return_value=time.time() - 120 * 86400):
            for n in range(10):
                s.record(str(n), old.id, "used", "editor", "success")
        for stage in ["retrieved", "presented", "used", "used"]:
            s.record("latest", recent.id, stage, "editor", "success" if stage == "used" else "")
        self.assertEqual(s.search("abre el proyecto")[0].id, recent.id)
        self.assertEqual(s.search("actual")[0].uses, 1)
        self.assertGreater(s.quality(recent.id, "editor"), s.quality(recent.id, "other"))
        s.correct("latest")
        self.assertLess(s.quality(recent.id), 0)
        self.assertEqual(s.search("abre el proyecto")[0].id, old.id)
        self.assertTrue(any(r["result"] == "corrected" for r in report(s, 7)["evidence"]))

    def test_ambiguity_resolved_by_success(self):
        s = MemoryStore(self.path)
        a = s.add("folder", "/home/demo/uno", "Proyecto")
        s.add("folder", "/home/demo/dos", "Proyecto")
        self.assertTrue(select("abre el proyecto", s, self.reg, "1", "editor", 4).ambiguous)
        s.record("2", a.id, "used", "editor", "success")
        self.assertFalse(select("abre el proyecto", s, self.reg, "3", "editor", 4).ambiguous)

    def test_platform_priority_and_exact_alias(self):
        store = MemoryStore(self.path)

        def route(query):
            return select(query, store, self.reg, "t", "browser", 4)

        self.assertEqual(list(route("reproduce a un artista").scripts), ["spotify-open"])
        self.assertEqual(list(route("reproduce música en YouTube").scripts), ["youtube-open"])
        self.assertEqual(list(route("muéstrame un videoclip").scripts), ["youtube-open"])
        self.assertTrue(route("¿Spotify o YouTube?").ambiguous)
        self.assertFalse(route("Grupo de ejemplo").scripts)
        store.add("alias", "Grupo de ejemplo", metadata={"script": "youtube-open"})
        self.assertIn("youtube-open", route("Grupo de ejemplo").scripts)
        self.assertNotIn("youtube-open", route("Grupo de ejemplo en Spotify").scripts)
        self.assertFalse(route("Grupo").scripts)
        store.add("preference", "música", metadata={"intent": "music", "script": "youtube-open"})
        self.assertEqual(list(route("reproduce canciones").scripts), ["youtube-open"])
        self.assertEqual(list(route("reproduce música en Spotify").scripts), ["spotify-open"])

    def test_disabled_omits_knowledge(self):
        s = MemoryStore(self.path)
        s.add("app", "Firefox")
        selection = select("Abre firefox", s, self.reg, "1", "", 4, False)
        self.assertNotIn("Firefox", selection.prompt)
        self.assertEqual(selection.items, [])

    def test_urls(self):
        for unsafe in [
            "http://youtube.com",
            "https://youtube.com.evil.test/",
            "https://example.com/?token=ABC",
            "https://user@youtube.com/",
            "https://localhost/",
            "https://127.0.0.1",
            "https://youtube.com:443/",
            "https://opencode.ai/docs/reset",
            "https://opencode.ai/docs/a?unknown=5",
            "https://www.youtube.com/watch?v=abcdefghijk&v=abcdefghi00",
            "https://youtu.be/abcdefghijk#fragment",
            "https://youtu.be/ab%2Fcdefghi",
            "https://[bad",
        ]:
            with self.subTest(unsafe=unsafe):
                self.assertIsNone(safe_url(unsafe))
        self.assertEqual(
            safe_url("https://youtu.be/abcdefghijk?si=old"),
            "https://www.youtube.com/watch?v=abcdefghijk",
        )
        self.assertEqual(
            safe_url("https://opencode.ai/docs/api?utm_source=foo"), "https://opencode.ai/docs/api"
        )
        self.assertNotIn("private", redact("mira https://private.example/"))
        self.assertNotIn("secret", redact("password: secret"))

    def test_sensitive_labels_and_links(self):
        s = MemoryStore(self.path)
        for kind, value, label in [
            ("app", "abc", "password: aaa"),
            ("file", "~/.ssh/id_rsa", ""),
            ("web", "not a url", ""),
            ("note", "ruta https://invalid.site/auth", ""),
            ("file", "/tmp/demo", ""),
        ]:
            with self.assertRaises(ValueError):
                s.add(kind, value, label)
        self.assertFalse(safe_path(Path("/home/demo/.env.production")))
        self.assertEqual(s.list(), [])

    def test_failed_calls_compounds_and_redirects(self):
        def extract(cmd, exit=0, status="completed"):
            return extract_memories_from_messages(
                [
                    {
                        "type": "assistant",
                        "time": {"created": 12},
                        "content": [
                            {
                                "type": "tool",
                                "name": "shell",
                                "state": {
                                    "status": status,
                                    "metadata": {"exit": exit},
                                    "input": {"command": cmd},
                                },
                            }
                        ],
                    }
                ],
                1,
            )

        for cmd in [
            "openassistant-launch --list",
            "openassistant-launch --help",
            "echo openassistant-launch firefox",
            "openassistant-launch firefox 2>&1",
            "openassistant-launch browser; false",
            "openassistant-launch 'broken",
        ]:
            self.assertFalse(extract(cmd))
        self.assertFalse(extract("openassistant-launch firefox", 1))
        self.assertFalse(extract("openassistant-launch firefox", status="error"))
        self.assertEqual(extract("openassistant-launch firefox")[0][1], "firefox")

    def test_measurement_and_privacy(self):
        s = MemoryStore(self.path)
        m = Metrics("a/b")
        m.action()
        m.usage({"tokens": {"input": 10, "output": 4, "reasoning": 2}, "cost": 0.05})
        m.save(s, "success")
        row = report(s, 1)["runs"][0]
        self.assertEqual((row["generations"], row["tools"], row["tokens"], row["usd"]), (1, 1, 16, 0.05))
        with self.assertRaises(ValueError):
            report(s, 0)
        with (
            patch("openassistant.learning._apps", return_value=[]),
            patch("openassistant.learning.STATE_DIR", self.root),
            patch("openassistant.learning.shutil.which", return_value="hyprctl"),
            patch(
                "openassistant.learning.subprocess.check_output",
                return_value=b'[{"name":"mock","serial":"private"}]',
            ),
        ):
            self.assertEqual(environment()["monitors"], [{"name": "mock"}])
        self.assertEqual((self.root / "environment.json").stat().st_mode & 0o777, 0o600)

    def test_learning_phrases(self):
        self.assertEqual(learning_command("Aprende cómo hacer esto."), "once")
        self.assertEqual(learning_command("Activa el modo aprendizaje"), "continuous")
        self.assertEqual(learning_command("Deja de aprender"), "off")
        self.assertIsNone(learning_command("No activa el modo aprendizaje"))

    def test_rebuilt_index_and_alias_survive_process_restart(self):
        first = MemoryStore(self.path)
        first.add("alias", "expresión especial", "app-open", metadata={"script": "app-open"})
        store = MemoryStore(self.path)
        self.assertEqual(store.search("app open"), [])
        self.assertEqual(store.search("expresión"), [])
        self.assertIn(
            "app-open", select("Expresion especial!", store, self.reg, "task", "editor", 4).scripts
        )

    def test_secrets_in_metadata_and_embedded_urls(self):
        s = MemoryStore(self.path)
        for value in [
            "file:/etc/demo",
            "javascript:alert(1)",
            "access_token=demo",
            "~/.ssh/id_rsa",
            "//localhost:8000",
            "clave https://login.example.invalid/",
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                s.add("app", "ok", metadata={"alias": value})
        self.assertFalse(s.list())

    def test_retention_and_nonexistent_latency(self):
        s = MemoryStore(self.path)
        with patch("openassistant.learning.time.time", return_value=time.time() - 91 * 86400):
            s.record("old", "item", "used", "editor", "success")
            Metrics("example/test").save(s, "success")
        Metrics("example/test").save(s, "cancelled")
        row = report(s, 90)["runs"][0]
        self.assertEqual(row["first_token_samples"], 0)
        self.assertIsNone(row["first_token_ms"])
        with s.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], 0)

    def test_contextual_script_tie_break_and_override(self):
        store = MemoryStore(self.path)
        for key, site in [("help-one", "api"), ("help-two", "cli")]:
            self.reg.propose(
                {
                    "id": key,
                    "description": "Manual",
                    "examples": ["manual"],
                    "steps": [{"op": "web", "value": "https://opencode.ai/docs/" + site}],
                }
            )

        def route(text, context="browser"):
            return select(text, store, self.reg, "t", context, 4)

        self.assertTrue(route("manual").ambiguous)
        store.record("yesterday", "help-one", "used", "browser", "success")
        self.assertEqual(next(iter(route("manual").scripts)), "help-one")
        self.assertFalse(route("manual").ambiguous)
        self.assertTrue(route("manual", "other").ambiguous)
        self.assertEqual(list(route("manual en YouTube").scripts), ["youtube-open"])
