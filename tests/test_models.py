import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from openassistant import daemon as daemon_module
from openassistant.config import Config, load_config, write_model_config
from openassistant.daemon import Assistant, make_app
from openassistant.models import (
    build_model_choices,
    fallback_model_name,
    find_model_index,
    lowest_variant,
)


SAMPLE_MODELS = [
    {
        "providerID": "opencode-go",
        "id": "muse-ember-1.1",
        "name": "Muse Ember 1.1 [$0.07/$0.35 per 1M]",
        "enabled": True,
        "status": "active",
        "type": "chat",
        "variants": [{"id": "high"}, {"id": "minimal"}, {"id": "low"}],
    },
    {
        "providerID": "opencode-go",
        "id": "deepseek-v4.1-flash",
        "name": "DeepSeek V4.1 Flash 1214 [$0.15/$0.6 per 1M]",
        "enabled": True,
        "status": "active",
        "type": "chat",
        "variants": [{"id": "low"}, {"id": "high"}, {"id": "max"}],
    },
    {
        "providerID": "opencode",
        "id": "hy4-flash-free",
        "name": "Hy4 flash Free [free]",
        "enabled": True,
        "status": "active",
        "type": "chat",
        "variants": [{"id": "none"}, {"id": "high"}],
    },
    {
        "providerID": "opencode",
        "id": "big-pickle",
        "name": "Big Pickle [free]",
        "enabled": True,
        "status": "active",
        "type": "chat",
        "variants": [],
    },
    {
        "providerID": "opencode-go",
        "id": "disabled-model",
        "name": "Disabled",
        "enabled": False,
        "status": "active",
        "variants": [{"id": "low"}],
    },
]


class ModelChoiceTests(unittest.TestCase):
    def test_lowest_variant_prefers_none_then_minimal(self):
        self.assertEqual(lowest_variant({"variants": [{"id": "high"}, {"id": "none"}]}), "none")
        self.assertEqual(lowest_variant({"variants": [{"id": "low"}, {"id": "minimal"}, {"id": "max"}]}), "minimal")
        self.assertEqual(lowest_variant({"variants": [{"id": "high"}, {"id": "max"}]}), "high")
        self.assertIsNone(lowest_variant({}))

    def test_build_choices_filters_and_picks_lowest_variant(self):
        choices = build_model_choices(SAMPLE_MODELS)
        by_key = {choice["key"]: choice for choice in choices}
        self.assertNotIn("opencode-go/disabled-model#low", by_key)
        self.assertEqual(by_key["opencode-go/muse-ember-1.1#minimal"]["label"], "Muse Ember 1.1")
        self.assertEqual(by_key["opencode-go/deepseek-v4.1-flash#low"]["variant"], "low")
        self.assertEqual(by_key["opencode/hy4-flash-free#none"]["variant"], "none")
        self.assertIn("opencode/big-pickle", by_key)
        self.assertIsNone(by_key["opencode/big-pickle"]["variant"])

    def test_duplicate_display_names_include_provider(self):
        payload = [
            {"providerID": "opencode-go", "id": "same", "name": "Same [free]", "enabled": True, "status": "active"},
            {"providerID": "opencode", "id": "same", "name": "Same [free]", "enabled": True, "status": "active"},
        ]
        labels = sorted(choice["label"] for choice in build_model_choices(payload))
        self.assertEqual(labels, ["Same (opencode)", "Same (opencode-go)"])

    def test_find_model_index_falls_back_to_matching_id(self):
        choices = build_model_choices(SAMPLE_MODELS)
        index = find_model_index(choices, "opencode-go", "hy4-flash-free")
        self.assertEqual(choices[index]["provider"], "opencode")
        self.assertEqual(find_model_index(choices, "nope", "missing"), -1)

    def test_fallback_model_name_humanizes_id(self):
        self.assertEqual(fallback_model_name("opencode/muse-ember-1.1-free#minimal"), "Muse Ember 1.1 Free")


class ConfigModelWriteTests(unittest.TestCase):
    def test_updates_only_model_in_assistant_section(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text(
                "# comentario\n[assistant]\n# modelo\nmodel = \"old/model#high\"\nsteps = 24\n\n"
                "[extra]\nmodel = \"no se toca\"\n"
            )
            write_model_config("opencode/muse-ember-1.1-free#minimal", path)
            text = path.read_text()
            self.assertIn('model = "opencode/muse-ember-1.1-free#minimal"\n', text)
            self.assertIn("# comentario\n", text)
            self.assertIn('[extra]\nmodel = "no se toca"\n', text)
            self.assertEqual(load_config(path).assistant.model, "opencode/muse-ember-1.1-free#minimal")

    def test_rejects_invalid_model_value(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text("[assistant]\nmodel = \"a/b\"\n")
            with self.assertRaises(ValueError):
                write_model_config('bad"model', path)
            self.assertEqual(path.read_text(), "[assistant]\nmodel = \"a/b\"\n")


class AssistantModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_select_model_persists_lowest_variant_and_resets(self):
        assistant = Assistant(Config())
        assistant.client.models = AsyncMock(return_value=SAMPLE_MODELS)  # type: ignore[method-assign]
        assistant.reset_session = AsyncMock(return_value="ses_new")  # type: ignore[method-assign]
        new_cfg = Config()
        new_cfg.assistant.model = "opencode/hy4-flash-free#none"
        with (
            patch.object(daemon_module, "write_model_config") as write_config,
            patch.object(daemon_module, "load_config", return_value=new_cfg),
            patch.object(assistant, "_update_agent_file") as update_agent,
            patch.object(daemon_module.OpenCodeClient, "reload_config") as reload_config,
            patch.object(assistant, "_read_config_mtime", return_value=123.0),
        ):
            choice = await assistant.select_model("opencode", "hy4-flash-free")
        self.assertEqual(choice["variant"], "none")
        write_config.assert_called_once_with("opencode/hy4-flash-free#none", daemon_module.CONFIG_PATH)
        update_agent.assert_called_once_with("opencode/hy4-flash-free#none", new_cfg.assistant.steps)
        reload_config.assert_called_once_with()
        assistant.reset_session.assert_awaited_once()
        self.assertEqual(assistant.client.provider_id, "opencode")
        self.assertEqual(assistant.client.model_id, "hy4-flash-free")
        self.assertEqual(assistant.client.variant, "none")
        self.assertEqual(assistant.state.model, "opencode/hy4-flash-free#none")
        self.assertEqual(assistant.state.model_name, "Hy4 flash Free")
        self.assertIn("Contexto reiniciado", assistant.state.answer)

    async def test_select_model_rejects_while_busy(self):
        assistant = Assistant(Config())
        assistant.state.busy = True
        assistant.client.models = AsyncMock(return_value=SAMPLE_MODELS)  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            await assistant.select_model("opencode", "hy4-flash-free")
        assistant.client.models.assert_not_awaited()


class ModelEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_models_and_model_endpoints_are_authenticated(self):
        assistant = Assistant(Config())
        assistant.list_models = AsyncMock(  # type: ignore[method-assign]
            return_value={"models": [], "current_index": -1, "model_name": "Muse Ember 1.1 Free"}
        )
        assistant.select_model = AsyncMock(  # type: ignore[method-assign]
            return_value={"provider": "opencode", "id": "hy4-flash-free", "variant": "none", "key": "opencode/hy4-flash-free#none"}
        )
        headers = {"Authorization": "Bearer test"}
        async with TestClient(TestServer(make_app(assistant, "test"))) as client:
            unauthorized = await client.get("/models")
            self.assertEqual(unauthorized.status, 401)

            response = await client.get("/models", headers=headers)
            self.assertEqual(response.status, 200)
            data = (await response.json())["data"]
            self.assertEqual(data["model_name"], "Muse Ember 1.1 Free")

            response = await client.post(
                "/model",
                json={"provider": "opencode", "id": "hy4-flash-free"},
                headers=headers,
            )
            self.assertEqual(response.status, 200)
            self.assertEqual((await response.json())["model"]["variant"], "none")
            assistant.select_model.assert_awaited_once_with("opencode", "hy4-flash-free")

    async def test_model_endpoint_maps_conflicts_and_validation(self):
        assistant = Assistant(Config())
        assistant.select_model = AsyncMock(side_effect=RuntimeError("ocupado"))  # type: ignore[method-assign]
        headers = {"Authorization": "Bearer test"}
        async with TestClient(TestServer(make_app(assistant, "test"))) as client:
            response = await client.post(
                "/model", json={"provider": "opencode", "id": "x"}, headers=headers
            )
            self.assertEqual(response.status, 409)
            response = await client.post("/model", json={"provider": "opencode"}, headers=headers)
            self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
