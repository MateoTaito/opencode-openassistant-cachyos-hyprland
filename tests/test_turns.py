import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from openassistant.config import Config, load_config, write_learning
from openassistant.daemon import Assistant, make_app
from openassistant.learning import report
from openassistant.memory import MemoryStore
from openassistant.turns import Turn
from openassistant.workflows import Registry, Result


class TurnTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.cfg = self.root / "config.toml"
        self.cfg.write_text("[screen]\nenabled = false\n[notes]\nenabled = false\n")
        for target, kwargs in [
            ("openassistant.daemon.CONFIG_PATH", dict(new=self.cfg)),
            ("openassistant.config.CONFIG_PATH", dict(new=self.cfg)),
            ("openassistant.turns.show_panel", dict(new_callable=AsyncMock)),
            ("openassistant.daemon.show_panel", dict(new_callable=AsyncMock)),
            ("openassistant.turns.active_window_context", dict(return_value="")),
            ("openassistant.screenshot.active_window_context", dict(return_value="")),
        ]:
            p = patch(target, **kwargs)
            p.start()
            self.addCleanup(p.stop)
        a = self.a = Assistant(load_config(self.cfg))
        a._config_mtime = a._read_config_mtime()
        a.memory = MemoryStore(self.root / "test.db")
        a.registry = Registry(self.root / "scripts")
        a.client.session_id = "ses_test"
        a.client.ensure_session = AsyncMock(return_value="ses_test")
        a.client.interrupt = AsyncMock()
        a.client.advise = AsyncMock(return_value={"text": "{}", "tokens": {"input": 10}, "cost": 0.01})
        a.client.permission_reply = AsyncMock()
        self.prompts = asyncio.Queue()
        self.messages = []
        a.client.prompt = AsyncMock(side_effect=lambda text, files: self.prompts.put_nowait(text))
        a.client.messages = AsyncMock(side_effect=lambda **_: self.messages)
        a._worker = asyncio.create_task(a._run_worker())
        self.addAsyncCleanup(a.stop)
        self.http = TestClient(TestServer(make_app(a, "demo")), headers={"Authorization": "Bearer demo"})
        await self.http.start_server()
        self.addAsyncCleanup(self.http.close)

    async def event(self, kind, **kw):
        await self.a._handle_event({"type": "session." + kind, "data": {"sessionID": "ses_test", **kw}})

    async def answer(self, text):
        self.messages.insert(
            0,
            {
                "type": "assistant",
                "id": "msg_" + str(len(self.messages)),
                "time": {"created": int(time.time() * 1000)},
                "content": [{"type": "text", "text": text}],
            },
        )
        await self.event("step.first-token")
        await self.event("step.ended", tokens={"input": 4, "output": 1})
        await self.event("execution.succeeded")

    async def prompt(self, query=None):
        if query:
            await self.a.ask(query)
        return await asyncio.wait_for(self.prompts.get(), 1)

    async def done(self):
        await asyncio.wait_for(self.a.queue.join(), 1)
        if self.a._learners:
            await asyncio.gather(*self.a._learners)
        self.assertFalse(self.a.state.busy)

    async def stall(self):
        async with asyncio.timeout(1):
            while not self.a.state.stall:
                await asyncio.sleep(0.001)
        return self.a.state.stall["id"]

    async def choose(self, choice, note=""):
        response = await self.http.post(
            "/stall", json={"choice": choice, "context": note, "id": await self.stall()}
        )
        self.assertEqual(response.status, 200, await response.text())

    async def test_one_generation_and_silent(self):
        a = self.a
        a.voice = AsyncMock()
        a.voice.available = True
        with patch("openassistant.workflows.execute", return_value=Result("success", "verified")) as run:
            self.assertIn("youtube-open", await self.prompt("abre youtube"))
            self.assertEqual(run.await_count, 0)
            await self.answer('{"oa":"youtube-open","query":""}')
            await self.done()
            run.assert_awaited_once()
        a.voice.speak.assert_not_called()
        self.assertTrue(a.state.silent)
        self.assertEqual(a.state.answer, "")
        self.assertEqual(a.client.prompt.await_count, 1)
        a.client.advise.assert_not_called()
        row = report(a.memory, 7)["runs"][0]
        self.assertEqual((row["direct"], row["generations"], row["tokens"], row["tools"]), (1, 1, 5, 1))
        self.assertIsNotNone(row["first_action_ms"])
        self.assertNotIn("oa", a.memory.history("ses_test", self.messages)[0]["content"][0]["text"])

    async def test_brief_without_second_call(self):
        a = self.a
        a.registry.propose(
            {
                "id": "view-tutorial",
                "description": "Abrir guía",
                "examples": ["tutorialdeprueba"],
                "reply": "brief",
                "steps": [{"op": "web", "value": "https://opencode.ai/docs/api"}],
            }
        )
        with patch("openassistant.workflows.execute", return_value=Result("success", "ok")):
            await self.prompt("tutorialdeprueba")
            await self.answer('{"oa":"view-tutorial","query":""}')
            await self.done()
        self.assertEqual(a.state.answer, "Hecho. Cambio.")
        self.assertEqual(a.client.prompt.await_count, 1)

    async def test_unverified_feedback_and_correction(self):
        with patch(
            "openassistant.workflows.execute", return_value=Result("unverified", "no confirmado")
        ):
            await self.prompt("abre youtube")
            await self.answer('{"oa":"youtube-open","query":"prueba"}')
            self.assertIn("no confirmado", await self.prompt())
            await self.answer("No lo pude verificar.")
            await self.done()
        self.assertFalse(self.a.state.silent)
        self.assertEqual(report(self.a.memory, 7)["runs"][0]["result"], "unverified")
        await self.prompt("Ese no era.")
        await self.answer("Entendido.")
        await self.done()
        self.assertIn("corrected", [r["result"] for r in report(self.a.memory, 7)["runs"]])

    async def test_ambiguity_blocks_and_clarification_learning(self):
        self.a.set_learning("mode", "once")
        await self.prompt("Grupo de ejemplo")
        await self.answer('{"oa":"ask","question":"¿Qué quieres hacer?"}')
        await self.done()
        self.assertEqual(self.a.state.learning_mode, "off")
        self.a.client.advise.assert_not_called()
        with patch("openassistant.workflows.execute", return_value=Result("success", "verificado")):
            await self.prompt("en youtube")
            await self.answer('{"oa":"youtube-open","query":"Grupo de ejemplo"}')
            await self.done()
        self.assertEqual(self.a.memory.list("alias")[0].value, "Grupo de ejemplo")
        self.a.client.advise.assert_awaited_once()
        self.assertIn("youtube-open", await self.prompt("Grupo de ejemplo"))
        await self.answer("Ok.")
        await self.done()
        self.a.client.advise.assert_awaited_once()

    async def test_unoffered_procedure_denied(self):
        with patch("openassistant.workflows.execute") as run:
            await self.prompt("reproduce música en YouTube")
            await self.answer('{"oa":"spotify-open","query":"música"}')
            await self.done()
            run.assert_not_called()
        self.assertTrue(self.a.state.answer.endswith("?"))

    async def test_explicit_preference_off_and_exception(self):
        await self.prompt("Prefiero YouTube para música")
        await self.answer("Entendido.")
        await self.done()
        self.assertEqual(self.a.memory.list("preference")[0].metadata["script"], "youtube-open")
        self.assertIn("spotify-open", await self.prompt("esta vez reproduce música en Spotify"))
        await self.answer("Ok.")
        await self.done()
        self.assertIn("youtube-open", await self.prompt("reproduce una canción"))
        await self.answer("Ok.")
        await self.done()
        self.a.client.advise.assert_not_called()

    async def test_retry_additional_context_and_pause(self):
        await self.prompt("abre el proyecto")
        await self.answer('{"oa":"stuck","reason":"No encontré la carpeta"}')
        key = await self.stall()
        await self.a._on_transcript("está en el disco")
        self.assertEqual(self.a.state.stall["dictation"], "está en el disco")
        self.assertTrue(self.prompts.empty())
        self.a.client.advise.assert_not_called()
        await self.choose("retry", "en el disco\nexterno")
        follow = await self.prompt()
        self.assertIn("en el disco", follow)
        self.assertIn("Cambia de estrategia", follow)
        self.assertEqual(self.a.turn.limit, 4)
        self.assertEqual(
            (await self.http.post("/stall", json={"id": key, "choice": "supervisor"})).status, 400
        )
        await self.answer("Encontrado.")
        await self.done()
        self.a.client.advise.assert_not_called()

    async def test_stop_context_local_and_next_queue(self):
        await self.prompt("primera")
        await self.a.ask("segunda")
        await self.answer("MAXIMUM STEPS REACHED")
        await self.stall()
        self.assertTrue(self.prompts.empty())
        await self.choose("stop", "parar por prueba")
        self.assertIn("segunda", await self.prompt())
        await self.answer("Listo.")
        await self.done()
        self.a.client.advise.assert_not_called()
        self.assertEqual(self.a.client.prompt.await_count, 2)
        self.assertIn("parar por prueba", self.a.memory.history("ses_test", [])[0]["text"])
        self.assertFalse(self.a.memory.list())
        self.assertIn("cancelled", [r["result"] for r in report(self.a.memory, 7)["runs"]])

    async def test_supervisor_independent_from_learning(self):
        a = self.a
        a.set_learning("supervisor", "provider/expert#high")
        a.client.advise.return_value = {"text": "Busca por extensión."}
        await self.prompt("abre el documento")
        await self.answer("Atasco: no existe")
        await self.stall()
        a.client.advise.assert_not_called()
        await self.choose("supervisor", "se llama archivo")
        self.assertIn("Busca por extensión", await self.prompt())
        args = a.client.advise.await_args.args
        self.assertEqual(args[:2], ("supervisor", "provider/expert#high"))
        self.assertIn("se llama archivo", args[2])
        await self.answer("Ok.")
        await self.done()
        self.assertEqual(a.state.learning_mode, "off")
        a.client.advise.assert_awaited_once()

    async def test_supervisor_failure_never_retries_automatically(self):
        self.a.client.advise.side_effect = TimeoutError
        await self.prompt("ejemplo")
        await self.answer("Atasco: error")
        await self.choose("supervisor", "prueba")
        await self.stall()
        self.assertEqual(self.a.state.stall["previous"], ["prueba"])
        await self.choose("stop")
        await self.done()
        self.a.client.advise.assert_awaited_once()

    async def test_native_failures_and_four_attempt_budget(self):
        await self.prompt("tarea")
        for i in range(2):
            await self.event("tool.called", input={"command": str(i)})
            await self.event("tool.success", metadata={"exit": 1})
        self.a.client.interrupt.assert_awaited_once()
        await self.event("execution.interrupted")
        await self.choose("retry")
        await self.prompt()
        for i in range(4):
            await self.event("tool.called", input={"command": "new" + str(i)})
            await self.event("tool.success", metadata={"exit": 0})
        self.assertEqual(self.a.client.interrupt.await_count, 2)
        await self.event("execution.interrupted")
        await self.stall()
        self.assertEqual(self.a.state.stall["attempts"], 6)
        await self.choose("stop")
        await self.done()

    async def test_long_progress_not_a_stall_and_verified_result(self):
        await self.prompt("tarea")
        for i in range(10):
            await self.event("tool.called", input={"n": i})
            await self.event("tool.success", content=[{"type": "text", "text": str(i)}])
        await self.answer(
            '{"oa":"result","status":"success","answer":"Correcto.","evidence":"archivo leído"}'
        )
        await self.done()
        self.a.client.interrupt.assert_not_called()
        self.assertEqual(report(self.a.memory, 1)["runs"][0]["result"], "success")

    async def test_once_async_then_off(self):
        wait = asyncio.Event()

        async def learn(*args):
            await wait.wait()
            return {"text": "{}"}

        self.a.client.advise.side_effect = learn
        await self.a._on_transcript("Aprende cómo hacer esto")
        await asyncio.sleep(0.01)
        await self.prompt("primera")
        await self.answer("ok")
        await asyncio.wait_for(self.a.queue.join(), 1)
        await self.prompt("segunda")
        await self.answer("ok")
        self.assertTrue(self.a.state.learning_active)
        wait.set()
        await self.done()
        self.assertEqual(load_config(self.cfg).learning.mode, "off")
        self.a.client.advise.assert_awaited_once()

    async def test_reject_voice_replay_and_always(self):
        await self.prompt("una prueba")
        await self.a._handle_event(
            {
                "type": "permission.asked",
                "data": {
                    "sessionID": "ses_test",
                    "action": "shell",
                    "id": "abc",
                    "resources": ["echo demo"],
                },
            }
        )
        await self.a._on_transcript("sí")
        self.a.client.permission_reply.assert_not_called()
        for i, d in [("abc", "always"), ("stale", "once")]:
            self.assertEqual(
                (await self.http.post("/permission", json={"id": i, "decision": d})).status, 400
            )
        await self.a.reply_permission("abc", "once")
        with self.assertRaises(ValueError):
            await self.a.reply_permission("abc", "once")
        await self.answer("Listo")
        await self.done()

    async def test_workflow_approval_bound_once(self):
        a = self.a
        a.turn = Turn(a, "demo")
        task = asyncio.create_task(a.turn.confirm("Prueba", "objetivo"))
        await asyncio.sleep(0.01)
        key = a.state.permission["id"]
        await a._on_transcript("sí")
        self.assertFalse(task.done())
        await a.reply_permission(key, "once")
        with self.assertRaises(ValueError):
            await a.reply_permission(key, "once")
        self.assertTrue(await task)

    async def test_settings_endpoint_and_invalid_inputs(self):
        a = self.a
        a.client.models = AsyncMock(
            return_value=[{"id": "small", "providerID": "test", "variants": ["low"]}]
        )
        for key, value, status in [
            ("model", "test/small#low", 200),
            ("supervisor", "test/unknown", 400),
            ("mode", "continuous", 200),
            ("mode", "hack", 400),
            ("other", "on", 400),
        ]:
            response = await self.http.post("/learning", json={"key": key, "value": value})
            self.assertEqual(response.status, status, await response.text())
        self.assertEqual(load_config(self.cfg).learning.model, "test/small#low")
        self.assertEqual(a.state.learning_mode, "continuous")
        self.assertEqual(
            (await self.http.post("/stall", json={}, headers={"Authorization": "bad"})).status, 401
        )
        with self.assertRaises(ValueError):
            write_learning("model", 'a/b"\nbad=', self.cfg)

    async def test_shutdown_during_stall(self):
        await self.prompt("consulta")
        await self.answer("Atasco: no")
        await self.stall()
        await self.a.interrupt()
        await self.done()
        self.assertIsNone(self.a.state.stall)
        self.a.client.advise.assert_not_called()

    async def test_late_events_cannot_complete_current_call(self):
        await self.prompt("tarea")
        start = self.a.turn.call_started
        for kind, stamp, sid in [
            ("tool.called", start - 1, "ses_test"),
            ("execution.succeeded", start, "ses_test"),
            ("execution.interrupted", start, "ses_other"),
        ]:
            await self.a._handle_event(
                {"type": "session." + kind, "created": stamp, "data": {"sessionID": sid}}
            )
        self.assertEqual(self.a.turn.stats.tools, 0)
        self.assertFalse(self.a.turn.finished.done())
        await self.event("execution.started")
        await self.answer("Listo")
        await self.done()

    async def test_stream_never_shows_protocol_or_receives_duplicate_actions(self):
        await self.prompt("Abre Spotify")
        with patch(
            "openassistant.workflows.execute", return_value=Result("unverified", "sin evidencia")
        ) as run:
            for piece in ('{"query":"",', '"oa":"spotify-open"}'):
                await self.event("text.delta", delta=piece)
                self.assertEqual(self.a.state.streaming, "")
            await self.answer('{"query":"","oa":"spotify-open"}')
            await self.prompt()
            await self.answer('{"oa":"spotify-open","query":""}')
            await self.choose("stop")
            await self.done()
        run.assert_awaited_once()

    async def test_timeout_and_stale_permission_do_not_resume_execution(self):
        self.a.cfg.assistant.response_timeout_s = 0.05
        await self.prompt("tarea")
        await self.a._handle_event(
            {
                "type": "permission.asked",
                "data": {"sessionID": "ses_test", "id": "old", "action": "edit"},
            }
        )
        await self.stall()
        with self.assertRaises(ValueError):
            await self.a.reply_permission("old", "once")
        self.assertIsNone(self.a.state.permission)
        await self.choose("stop")
        await self.done()
        self.a.client.interrupt.assert_awaited_once()

    async def test_concurrent_permission_reply_and_rejection(self):
        a = self.a
        await self.prompt("una prueba")

        async def ask(key):
            await a._handle_event(
                {
                    "type": "permission.asked",
                    "data": {
                        "id": key,
                        "sessionID": "ses_test",
                        "action": "edit",
                        "resources": ["test"],
                    },
                }
            )

        await ask("a")
        received = asyncio.Event()
        release = asyncio.Event()

        async def deferred(*args):
            received.set()
            await release.wait()

        a.client.permission_reply.side_effect = deferred
        first = asyncio.create_task(a.reply_permission("a", "once"))
        await asyncio.wait_for(received.wait(), 1)
        with self.assertRaises(ValueError):
            await a.reply_permission("a", "once")
        await a._handle_event(
            {"type": "permission.replied", "data": {"id": "a", "sessionID": "ses_test"}}
        )
        await ask("b")
        release.set()
        await first
        self.assertEqual(a.state.permission["id"], "b")
        await a.reply_permission("b", "reject")
        a.client.interrupt.assert_awaited_once()
        await ask("c")
        a.client.permission_reply.assert_awaited_with("c", "reject")
        await self.event("execution.interrupted")
        await self.done()
        self.assertEqual(report(a.memory, 1)["runs"][0]["result"], "cancelled")

    async def test_stall_does_not_submit_late_dictation(self):
        a = self.a
        a.voice = AsyncMock()
        a.voice.available = True
        a.state.ptt_enabled = True
        a.voice.stop_ptt.return_value = b"pcm"
        release = asyncio.Event()

        async def late(*args):
            await release.wait()
            await a._on_transcript("dictado para el atasco anterior")

        a.voice.transcribe_and_emit.side_effect = late
        await self.prompt("tarea")
        await self.answer("Atasco: prueba")
        await self.stall()
        self.assertTrue(await a.ptt_start())
        await a.ptt_stop()
        await self.choose("stop")
        await self.done()
        release.set()
        await asyncio.gather(*a._prompt_tasks)
        self.assertEqual(a.client.prompt.await_count, 1)
        self.assertEqual(a.state.last_transcript, "")

    async def test_recomputed_scripts_on_retry(self):
        await self.prompt("Busca un tutorial")
        await self.answer('{"oa":"stuck","reason":"sin destino"}')
        await self.choose("retry", "en YouTube")
        self.assertIn("youtube-open", await self.prompt())
        with patch("openassistant.workflows.execute", return_value=Result("success", "ok")):
            await self.answer('{"oa":"youtube-open","query":"tutorial"}')
            await self.done()
        self.assertTrue(self.a.state.silent)

    async def test_control_without_tool_is_not_proof(self):
        await self.prompt("Comprueba el archivo")
        await self.answer(
            '{"oa":"result","status":"success","answer":"Correcto.","evidence":"porque sí"}'
        )
        await self.done()
        self.assertEqual(report(self.a.memory, 1)["runs"][0]["result"], "unverified")

    async def test_repeated_output_requires_identical_input(self):
        await self.prompt("tarea")
        for i in ["a", "b", "b"]:
            await self.event("tool.called", input={"path": i})
            await self.event("tool.success", content=[{"type": "text", "text": "igual"}])
        self.a.client.interrupt.assert_awaited_once()
        await self.event("execution.interrupted")
        await self.choose("stop")
        await self.done()

    async def test_no_alias_when_user_changes_subject(self):
        self.a.set_learning("mode", "once")
        await self.prompt("Grupo de ejemplo")
        await self.answer('{"oa":"ask","question":"¿Qué quieres hacer?"}')
        await self.done()
        await self.prompt("Abre YouTube")
        with patch("openassistant.workflows.execute", return_value=Result("success", "ok")):
            await self.answer('{"oa":"youtube-open","query":""}')
            await self.done()
        self.assertFalse(self.a.memory.list("alias"))
        self.a.client.advise.assert_not_called()

    async def test_continuous_learning_and_stop_without_provider_call(self):
        self.a.set_learning("mode", "continuous")
        self.a.set_learning("model", "example/learn#low")
        for query in ["primera", "segunda"]:
            await self.prompt(query)
            await self.answer("Final")
            await self.done()
        await self.prompt("tercera")
        await self.answer("Atasco: falta un dato")
        await self.choose("stop", "quedará en local")
        await self.done()
        self.assertEqual(self.a.client.advise.await_count, 2)
        for call in self.a.client.advise.await_args_list:
            self.assertEqual(call.args[:2], ("learning", "example/learn#low"))
            self.assertNotIn("quedará en local", call.args[2])
        self.assertEqual(load_config(self.cfg).learning.mode, "continuous")

    async def test_failure_in_learner_isolated_from_answer(self):
        self.a.set_learning("mode", "once")
        self.a.client.advise.side_effect = TimeoutError()
        await self.prompt("ejemplo")
        with self.assertLogs("openassistant.turns", level="WARNING"):
            await self.answer("Listo")
            await self.done()
        self.assertEqual(self.a.state.answer, "Listo Cambio.")
        self.assertTrue(self.a.state.learning_error)
        self.assertFalse(self.a.state.learning_active)
        self.assertTrue(
            any(
                r["role"] == "learning" and r["result"] == "failed"
                for r in report(self.a.memory, 1)["runs"]
            )
        )

    async def test_invalid_decisions_rejected_and_not_recorded(self):
        await self.prompt("tarea")
        await self.answer("Atasco: sin destino")
        key = await self.stall()
        for choice, context in [("reject", ""), ("retry", "x" * 2001), ("supervisor", [])]:
            r = await self.http.post("/stall", json={"id": key, "choice": choice, "context": context})
            self.assertEqual(r.status, 400)
        self.assertFalse(self.a.memory.history("ses_test", []))
        await self.choose("stop")
        await self.done()
        self.a.client.advise.assert_not_called()


class AuxTests(unittest.IsolatedAsyncioTestCase):
    async def test_separate_session_cleanup_on_error(self):
        client = Assistant(Config()).client
        client.session_id = "ses_primary"
        client.request = AsyncMock(side_effect=[{"data": {"id": "ses_temp"}}, None, TimeoutError, None])
        with self.assertRaises(TimeoutError):
            await client.advise("learning", "test/test#low", "demo")
        calls = client.request.await_args_list
        self.assertEqual(calls[0].args[2]["permissions"][0]["effect"], "deny")
        self.assertEqual(calls[0].args[2]["model"]["variant"], "low")
        self.assertEqual(calls[-1].args, ("DELETE", "/api/session/ses_temp"))
        self.assertEqual(client.session_id, "ses_primary")
