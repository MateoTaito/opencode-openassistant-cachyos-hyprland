import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from openassistant.workflows import BUILTINS, Registry, Result, Script, execute, step, validate, command
from openassistant.learning import consolidate
from openassistant.memory import MemoryStore
from openassistant.launch import DesktopApp


def proposal(op="app", value="editor"):
    return {
        "id": "start-project",
        "description": "Preparar proyecto",
        "examples": ["Prepara el proyecto"],
        "steps": [{"op": op, "value": value}],
    }


class RegistryTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.r = Registry(self.root)

    def test_version_review_rollback_and_suspend(self):
        d = proposal()
        self.assertEqual(self.r.propose(d)["pending"], 1)
        self.assertNotIn(d["id"], self.r.available())
        self.r.activate(d["id"], 1)
        self.assertIn(d["id"], self.r.available())
        d["description"] = "Otro texto"
        state = self.r.propose(d)
        self.assertEqual((state["active"], state["pending"]), (1, 2))
        self.r.activate(d["id"], 2)
        self.assertEqual(self.r.available()[d["id"]].description, "Otro texto")
        self.r.activate(d["id"], 1)
        self.assertEqual(self.r.available()[d["id"]].description, "Preparar proyecto")
        for i in range(3):
            self.r.outcome(d["id"], "failed")
        self.assertNotIn(d["id"], self.r.available())
        self.r.activate(d["id"], 2)
        self.r.suspend(d["id"])
        self.assertNotIn(d["id"], self.r.available())

    def test_automatic_navigation_and_no_escalation(self):
        data = proposal("youtube", "Tutorial de {query}")
        self.r.propose(data)
        item = self.r.available()[data["id"]]
        self.assertEqual(item.bind("dibujo"), [("youtube", "Tutorial de dibujo")])
        for op in ("read", "trash", "close-tab", "app"):
            with self.assertRaises(ValueError):
                self.r.propose(proposal(op, "{query}"))
        with self.assertRaises(ValueError):
            self.r.propose({**data, "id": "duplicated"})

    def test_unknown_fields_and_unsafe_operations(self):
        for d in [
            proposal("shell", "date"),
            proposal("app", "editor --foo"),
            proposal("read", "~/.ssh/id_rsa"),
            proposal("web", "https://other.invalid"),
            proposal("app", "{query.__class__}"),
            {**proposal(), "approved": True},
            {**proposal(), "reply": "none"},
            {**proposal(), "id": "../escape"},
            {**proposal(), "id": "app-open"},
            {**proposal(), "examples": []},
            {**proposal(), "steps": []},
        ]:
            with self.subTest(d=d), self.assertRaises(ValueError):
                validate(d)

    def test_corrupt_active_does_not_run(self):
        d = proposal("youtube", "desde {query}")
        self.r.propose(d)
        (self.root / d["id"] / "v1.json").write_text("{}")
        self.assertNotIn(d["id"], self.r.available())

    def test_identical_pending_proposal_is_idempotent(self):
        first = self.r.propose(proposal())
        self.assertEqual(self.r.propose(proposal()), first)
        for f in (self.root / "start-project").iterdir():
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)

    def test_symlink_and_wrong_version(self):
        (self.root / "start-project").symlink_to(self.root)
        with self.assertRaises(ValueError):
            self.r.propose(proposal())
        for version in [0, -1, "../invalid"]:
            with self.assertRaises(ValueError):
                self.r.activate("test", version)


class RunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_navigation_arguments_never_shell(self):
        confirm = AsyncMock()
        with (
            patch("openassistant.workflows.active", return_value={}),
            patch("openassistant.workflows.command") as cmd,
        ):
            r = await execute(BUILTINS["youtube-open"], "un vídeo; $(echo test)", confirm)
            self.assertEqual(r.status, "unverified")
            self.assertTrue(cmd.await_args.args[1].endswith("un%20v%C3%ADdeo%3B%20%24%28echo%20test%29"))
            self.assertEqual(
                (
                    await execute(BUILTINS["youtube-open"], "https://unknown.invalid/?token=x", confirm)
                ).status,
                "failed",
            )
            self.assertEqual(cmd.await_count, 1)
        confirm.assert_not_called()

    async def test_open_requires_change(self):
        win = {"title": "YouTube", "address": "0x1"}
        with (
            patch("openassistant.workflows.active", side_effect=[{}, win]),
            patch("openassistant.workflows.command"),
            patch("openassistant.workflows.asyncio.sleep"),
        ):
            self.assertEqual((await step("youtube", "", AsyncMock())).status, "success")
        with (
            patch("openassistant.workflows.active", return_value=win),
            patch("openassistant.workflows.command"),
            patch("openassistant.workflows.asyncio.sleep"),
        ):
            self.assertEqual((await step("youtube", "", AsyncMock())).status, "unverified")

    async def test_only_verified_player_link_can_finish_silently(self):
        url = "https://www.youtube.com/watch?v=abcdefghijk"
        for output, status in [
            ("Paused " + url, "unverified"),
            ("Playing " + url + "x", "unverified"),
            ("Playing " + url, "success"),
        ]:
            with (
                self.subTest(output=output),
                patch("openassistant.workflows.active", return_value={}),
                patch("openassistant.workflows.asyncio.sleep"),
                patch("openassistant.workflows.command", return_value=output) as cmd,
            ):
                self.assertEqual((await step("youtube", url, AsyncMock())).status, status)
                opens = [c for c in cmd.await_args_list if c.args[0] == "xdg-open"]
                self.assertEqual(len(opens), int(status == "unverified"))

    async def test_spotify_search_and_exact_link(self):
        url = "https://open.spotify.com/track/" + "A" * 22
        with (
            patch("openassistant.workflows.active", return_value={}),
            patch("openassistant.workflows.asyncio.sleep"),
            patch("openassistant.workflows.command") as cmd,
        ):
            result = await step("spotify", "tema ejemplo", AsyncMock())
            self.assertEqual(result.status, "unverified")
            cmd.assert_awaited_once_with("xdg-open", "https://open.spotify.com/search/tema%20ejemplo")
            cmd.side_effect = ["Paused " + url, "", "Playing " + url]
            self.assertEqual((await step("spotify", url, AsyncMock())).status, "success")

    async def test_busctl_fallback_only_running_players(self):
        url = "https://www.youtube.com/watch?v=abcdefghijk"
        players = [
            {"name": "org.mpris.MediaPlayer2.absent", "pid": None},
            {"name": "org.mpris.MediaPlayer2.test", "pid": 123},
        ]
        output = '{"data":"Playing"}\n' + json.dumps({"data": {"xesam:url": {"data": url}}})
        with (
            patch("openassistant.workflows.active", return_value={}),
            patch(
                "openassistant.workflows.command",
                side_effect=[FileNotFoundError, json.dumps(players), output],
            ) as cmd,
        ):
            self.assertEqual((await step("youtube", url, AsyncMock())).status, "success")
            self.assertIn("--auto-start=no", cmd.await_args.args)
            self.assertIn("org.mpris.MediaPlayer2.test", cmd.await_args.args)

    async def test_document_changed_during_consent_is_never_read_or_trashed(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("openassistant.workflows.safe_path", return_value=True),
            patch("openassistant.workflows.active", return_value={}),
            patch("openassistant.workflows.command") as cmd,
        ):
            path = Path(d) / "sample.txt"

            async def swap(*args):
                second = path.with_name("other.txt")
                second.write_text("other")
                second.replace(path)
                return True

            for op in ["read", "trash"]:
                path.write_text("original")
                with self.assertRaises(ValueError):
                    await step(op, str(path), swap)
            path.write_text("password=do-not-send")
            with self.assertRaises(ValueError):
                await step("read", str(path), AsyncMock(return_value=True))
            cmd.assert_not_awaited()

    async def test_application_ambiguity_local_and_system(self):
        def app(directory):
            return DesktopApp(
                desktop_id="demo",
                name="Demo",
                exec_line="demo",
                terminal=False,
                path=Path(directory) / "demo.desktop",
            )

        local = app("/home/demo/applications")
        system = app("/usr/share/applications")
        with (
            patch("openassistant.workflows.active", return_value={}),
            patch("openassistant.workflows.command") as cmd,
            patch("openassistant.launch._apps", side_effect=[[local, system], [local], [system]]),
            patch("openassistant.workflows.observe", return_value=Result("success", "ok")),
        ):
            confirm = AsyncMock(return_value=False)
            with self.assertRaises(ValueError):
                await step("app", "demo", confirm)
            self.assertEqual((await step("app", "demo", confirm)).status, "cancelled")
            self.assertEqual((await step("app", "demo", confirm)).status, "success")
            confirm.assert_awaited_once()
            cmd.assert_awaited_once_with("gio", "launch", str(system.path))

    async def test_trash_requires_fresh_confirmation_for_every_operation(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("openassistant.workflows.safe_path", return_value=True),
            patch("openassistant.workflows.active", return_value={}),
            patch("openassistant.workflows.command") as cmd,
        ):
            path = Path(d) / "fixture.txt"
            path.write_text("test")
            confirm = AsyncMock(side_effect=[False, True])
            self.assertEqual((await step("trash", str(path), confirm)).status, "cancelled")
            self.assertEqual((await step("trash", str(path), confirm)).status, "unverified")
            cmd.assert_awaited_once_with("gio", "trash", "--", str(path))
            self.assertEqual(confirm.await_count, 2)
            with self.assertRaises(ValueError):
                await step("trash", "~/", confirm)

    async def test_learning_discards_risky_or_invented_workflows(self):
        with tempfile.TemporaryDirectory() as d:
            s = MemoryStore(Path(d) / "store.db")
            reg = Registry(Path(d) / "scripts")
            client = AsyncMock()
            data = {
                "result": "success",
                "request": "inicia editor",
                "inputs": [],
                "candidates": [],
                "context": "mock",
            }
            for script in [
                proposal("close-tab", "editor"),
                proposal("app", "invented"),
                proposal("web", "https://opencode.ai/docs/api"),
            ]:
                client.advise.return_value = {"text": json.dumps({"script": script})}
                with self.assertRaises(ValueError):
                    await consolidate(client, s, reg, "a/b", data, True)
            self.assertFalse(list(reg.inventory()))
            client.advise.reset_mock()
            for result in ["failed", "corrected", "cancelled"]:
                await consolidate(client, s, reg, "a/b", {**data, "result": result}, True)
            client.advise.assert_not_awaited()

    async def test_all_closures_check_permission_and_focus(self):
        win = {"title": "Test tab", "class": "Firefox", "address": "0x12"}
        for op in ("close-tab", "close-window"):
            for approved, changed in [(False, False), (True, True), (True, False)]:
                with self.subTest(op=op, approved=approved, changed=changed):
                    confirm = AsyncMock(return_value=approved)
                    with (
                        patch(
                            "openassistant.workflows.active", side_effect=[win, {} if changed else win]
                        ),
                        patch("openassistant.workflows.command") as cmd,
                    ):
                        r = await execute(validate(proposal(op, "Test tab")), "", confirm)
                    self.assertEqual(confirm.await_count, 1)
                    self.assertEqual(cmd.await_count, int(approved and not changed))
                    if not approved:
                        self.assertEqual(r.status, "cancelled")

    async def test_read_trash_and_denial(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "demo.txt"
            path.write_text("fixture")
            with (
                patch("openassistant.workflows.safe_path", return_value=True),
                patch("openassistant.workflows.active", return_value={}),
                patch("openassistant.workflows.command") as cmd,
            ):
                for op in ["trash", "read"]:
                    self.assertEqual(
                        (await step(op, str(path), AsyncMock(return_value=False))).status, "cancelled"
                    )
                    self.assertTrue(path.exists())
                self.assertEqual(
                    (await step("read", str(path), AsyncMock(return_value=True))).detail, "fixture"
                )
                cmd.assert_not_called()

    async def test_partial_does_not_run_next(self):
        s = Script("test", "test", [], [{"op": "youtube", "value": ""}] * 3)
        with patch(
            "openassistant.workflows.step", side_effect=[Result("success", "ok"), OSError("oops")]
        ) as fn:
            self.assertEqual((await execute(s, "", AsyncMock())).status, "partial")
            self.assertEqual(fn.await_count, 2)

    async def test_real_command_read_only_and_exit(self):
        self.assertEqual((await command("printf", "%s", "argument ; echo")).strip(), "argument ; echo")
        with self.assertRaises(OSError):
            await command("false")

    async def test_cancel_child(self):
        proc = AsyncMock()
        proc.returncode = None
        proc.communicate.side_effect = asyncio.CancelledError()
        with (
            patch("asyncio.create_subprocess_exec", return_value=proc),
            patch.object(proc, "kill", new_callable=unittest.mock.Mock) as kill,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await command("test")
            kill.assert_called_once()
            proc.wait.assert_awaited_once()

    async def test_learner_filters_and_registers(self):
        with tempfile.TemporaryDirectory() as d:
            s = MemoryStore(Path(d) / "store.db")
            reg = Registry(Path(d) / "scripts")
            client = AsyncMock()
            client.advise.return_value = {
                "text": json.dumps(
                    {
                        "items": [
                            {"kind": "entity", "value": "editor"},
                            {"kind": "app", "value": "hallucinated"},
                            {"kind": "preference", "value": "editor"},
                        ],
                        "script": proposal(),
                    }
                )
            }
            data = {
                "result": "success",
                "request": "inicia editor",
                "inputs": [],
                "candidates": [],
                "context": "mock",
            }
            await consolidate(client, s, reg, "a/b", data, False)
            self.assertEqual([r.value for r in s.list()], ["editor"])
            self.assertEqual(reg.state("start-project")["pending"], 1)
            self.assertNotIn("start-project", reg.available())
            client.advise.return_value = {"text": "bad data"}
            with self.assertRaises(ValueError):
                await consolidate(client, s, reg, "a/b", data, False)
