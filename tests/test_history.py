import unittest
from unittest.mock import AsyncMock

from aiohttp.test_utils import TestClient, TestServer

from openassistant.config import Config
from openassistant.daemon import Assistant, make_app
from openassistant.history import build_history, strip_prompt_context


class HistoryFormatTests(unittest.TestCase):
    def test_strip_prompt_context_keeps_only_user_question(self):
        raw = (
            "Aplicación activa: firefox\n"
            "El usuario adjunta una captura actual de su pantalla (todos los monitores).\n"
            "Memoria relevante del usuario (úsala si aplica):\n"
            "- file: /tmp/algo\n\n"
            "¿Qué hora es?"
        )
        self.assertEqual(strip_prompt_context(raw), "¿Qué hora es?")
        self.assertEqual(strip_prompt_context("Pregunta directa"), "Pregunta directa")
        self.assertEqual(strip_prompt_context("  "), "")

    def test_build_history_filters_and_orders_chronologically(self):
        messages = [
            {
                "type": "idle",
                "time": {"created": 50},
            },
            {
                "type": "assistant",
                "time": {"created": 40},
                "content": [
                    {"type": "reasoning", "text": "interno"},
                    {"type": "text", "text": "Segunda respuesta."},
                    {"type": "tool", "name": "shell"},
                ],
            },
            {
                "type": "user",
                "time": {"created": 30},
                "text": "Aplicación activa: kitty\nLa captura de pantalla está desactivada o no disponible.\n\nSegunda pregunta",
            },
            {
                "type": "assistant",
                "time": {"created": 20},
                "content": [{"type": "tool", "name": "shell"}],
            },
            {
                "type": "assistant",
                "time": {"created": 15},
                "content": [{"type": "text", "text": "Primera respuesta."}],
            },
            {
                "type": "user",
                "time": {"created": 10},
                "text": "Primera pregunta",
            },
            {"type": "system", "time": {"created": 5}, "text": "sistema"},
        ]
        history = build_history(messages)
        self.assertEqual(
            history,
            [
                {"role": "user", "text": "Primera pregunta", "created": 10},
                {"role": "assistant", "text": "Primera respuesta.", "created": 15},
                {"role": "user", "text": "Segunda pregunta", "created": 30},
                {"role": "assistant", "text": "Segunda respuesta.", "created": 40},
            ],
        )
        self.assertEqual(len(build_history(messages, limit=2)), 2)
        self.assertEqual(build_history(messages, limit=2)[0]["text"], "Segunda pregunta")


class HistoryDaemonTests(unittest.IsolatedAsyncioTestCase):
    async def test_conversation_history_uses_current_session(self):
        assistant = Assistant(Config())
        assistant.client.session_id = "ses_test"
        assistant.client.messages = AsyncMock(  # type: ignore[method-assign]
            return_value=[
                {
                    "type": "assistant",
                    "time": {"created": 2},
                    "content": [{"type": "text", "text": "Hola."}],
                },
                {
                    "type": "user",
                    "time": {"created": 1},
                    "text": "Aplicación activa: kitty\n\nHola",
                },
            ]
        )
        data = await assistant.conversation_history()
        self.assertEqual(data["session_id"], "ses_test")
        self.assertEqual(
            data["messages"],
            [
                {"role": "user", "text": "Hola", "created": 1},
                {"role": "assistant", "text": "Hola.", "created": 2},
            ],
        )
        assistant.client.messages.assert_awaited_once_with(limit=200)

    async def test_history_endpoint_requires_auth_and_returns_messages(self):
        assistant = Assistant(Config())
        assistant.conversation_history = AsyncMock(  # type: ignore[method-assign]
            return_value={
                "session_id": "ses_test",
                "messages": [{"role": "user", "text": "Hola", "created": 1}],
                "count": 1,
            }
        )
        headers = {"Authorization": "Bearer test"}
        async with TestClient(TestServer(make_app(assistant, "test"))) as client:
            unauthorized = await client.get("/history")
            self.assertEqual(unauthorized.status, 401)
            response = await client.get("/history", headers=headers)
            self.assertEqual(response.status, 200)
            payload = await response.json()
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["data"]["messages"][0]["text"], "Hola")


if __name__ == "__main__":
    unittest.main()
