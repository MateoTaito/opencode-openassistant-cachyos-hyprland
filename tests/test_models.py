import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from openassistant import daemon as daemon_module
from openassistant import opencode as opencode_module
from openassistant.config import Config, load_config, write_model_config
from openassistant.daemon import Assistant, make_app
from openassistant.model_prefs import ModelPreferences
from openassistant.models import (
    build_model_choices,
    build_model_groups,
    fallback_model_name,
    find_model_index,
    lowest_variant,
    model_variants,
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
        "providerID": "openai",
        "id": "gpt-6-sol",
        "name": "GPT-6 Sol [$1/$4 per 1M]",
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
        self.assertEqual(by_key["opencode-go/muse-ember-1.1#minimal"]["variants"], ["minimal", "low", "high"])
        self.assertEqual(by_key["opencode-go/muse-ember-1.1#minimal"]["model_key"], "opencode-go/muse-ember-1.1")
        self.assertEqual(by_key["opencode-go/muse-ember-1.1#minimal"]["provider_name"], "OpenCode GO")

    def test_model_variants_sorted_by_effort(self):
        model = {"variants": [{"id": "max"}, {"id": "low"}, {"id": "none"}, {"id": "high"}]}
        self.assertEqual(model_variants(model), ["none", "low", "high", "max"])

    def test_build_groups_orders_free_favorites_opencode_go_openai_and_hides_opencode(self):
        choices = build_model_choices(SAMPLE_MODELS)
        groups = build_model_groups(
            choices,
            favorites=["opencode/big-pickle", "opencode-go/deepseek-v4.1-flash"],
            current_key="opencode-go/muse-ember-1.1",
        )
        self.assertEqual(
            [group["id"] for group in groups],
            ["free", "favorites", "opencode-go", "openai"],
        )
        # opencode debe quedar oculto fuera de gratuitos; el grupo opencode no debe existir.
        self.assertEqual(
            [group["label"] for group in groups],
            ["Modelos gratuitos", "Favoritos", "OpenCode GO", "OpenAI"],
        )
        free_keys = [item["model_key"] for item in groups[0]["models"]]
        self.assertEqual(free_keys, ["opencode/big-pickle", "opencode/hy4-flash-free"])
        self.assertTrue(all(item["free"] for item in groups[0]["models"]))
        fav_keys = [item["model_key"] for item in groups[1]["models"]]
        self.assertEqual(fav_keys, ["opencode/big-pickle", "opencode-go/deepseek-v4.1-flash"])
        self.assertTrue(groups[1]["models"][1]["favorite"])
        go_models = {item["model_key"]: item for item in groups[2]["models"]}
        self.assertTrue(go_models["opencode-go/muse-ember-1.1"]["current"])
        self.assertTrue(go_models["opencode-go/deepseek-v4.1-flash"]["favorite"])
        self.assertNotIn("opencode/hy4-flash-free", go_models)

    def test_build_groups_free_includes_all_free_providers_without_duplicates(self):
        payload = [
            {"providerID": "opencode", "id": "big-pickle", "name": "Big Pickle [free]", "enabled": True, "status": "active"},
            {"providerID": "opencode-go", "id": "beam-contributor", "name": "Beam Contributor [free]", "enabled": True, "status": "active"},
            {"providerID": "opencode-go", "id": "iceman-contributor-free", "name": "Iceman Contributor Free [free]", "enabled": True, "status": "active"},
            {"providerID": "opencode-go", "id": "paid", "name": "Paid Model", "enabled": True, "status": "active"},
            {"providerID": "custom", "id": "zero-cost", "name": "Zero Cost", "enabled": True, "status": "active", "cost": [{"input": 0, "output": 0}]},
            {"providerID": "custom", "id": "paid-cost", "name": "Paid Cost", "enabled": True, "status": "active", "cost": [{"input": 1, "output": 2}]},
        ]
        groups = build_model_groups(build_model_choices(payload), favorites=[])
        by_id = {group["id"]: group for group in groups}
        self.assertEqual(
            [group["id"] for group in groups],
            ["free", "favorites", "opencode-go", "custom"],
        )
        self.assertEqual(
            [item["model_key"] for item in by_id["free"]["models"]],
            ["opencode-go/beam-contributor", "opencode/big-pickle", "opencode-go/iceman-contributor-free", "custom/zero-cost"],
        )
        self.assertEqual(
            [item["model_key"] for item in by_id["opencode-go"]["models"]],
            ["opencode-go/paid"],
        )
        self.assertEqual(
            [item["model_key"] for item in by_id["custom"]["models"]],
            ["custom/paid-cost"],
        )

    def test_build_groups_extra_providers_after_openai(self):
        payload = [
            {"providerID": "anthropic", "id": "claude", "name": "Claude", "enabled": True, "status": "active"},
            {"providerID": "openai", "id": "gpt", "name": "GPT", "enabled": True, "status": "active"},
            {"providerID": "opencode-go", "id": "muse", "name": "Muse", "enabled": True, "status": "active"},
            {"providerID": "opencode", "id": "free", "name": "Free", "enabled": True, "status": "active"},
        ]
        groups = build_model_groups(build_model_choices(payload), favorites=[])
        self.assertEqual(
            [group["id"] for group in groups],
            ["free", "favorites", "opencode-go", "openai", "anthropic"],
        )

    def test_model_preferences_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "models.json"
            prefs = ModelPreferences(path)
            prefs.load()
            self.assertEqual(prefs.favorites, [])
            prefs.set_favorite("opencode-go/muse-ember-1.1", True)
            prefs.set_favorite("openai/gpt", True)
            prefs.set_favorite("opencode-go/muse-ember-1.1", True)
            prefs.set_variant("opencode-go/muse-ember-1.1", "high")
            prefs.save()
            loaded = ModelPreferences(path)
            loaded.load()
            self.assertEqual(
                loaded.favorites,
                ["opencode-go/muse-ember-1.1", "openai/gpt"],
            )
            self.assertEqual(loaded.variant_for("opencode-go/muse-ember-1.1"), "high")
            loaded.set_favorite("openai/gpt", False)
            loaded.save()
            again = ModelPreferences(path)
            again.load()
            self.assertEqual(again.favorites, ["opencode-go/muse-ember-1.1"])

    def test_model_preferences_ignores_invalid_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "models.json"
            path.write_text('{"favorites": ["bad", 3], "variants": {"a/b": 4}}')
            prefs = ModelPreferences(path)
            prefs.load()
            self.assertEqual(prefs.favorites, [])
            self.assertEqual(prefs.variants, {})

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
        with tempfile.TemporaryDirectory() as directory:
            prefs = ModelPreferences(Path(directory) / "models.json")
            assistant = Assistant(Config(), model_prefs=prefs)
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
            reloaded = ModelPreferences(Path(directory) / "models.json")
            reloaded.load()
            self.assertEqual(reloaded.variant_for("opencode/hy4-flash-free"), "none")

    async def test_select_model_accepts_explicit_effort_and_remembers_it(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs = ModelPreferences(Path(directory) / "models.json")
            assistant = Assistant(Config(), model_prefs=prefs)
            assistant.client.models = AsyncMock(return_value=SAMPLE_MODELS)  # type: ignore[method-assign]
            assistant.reset_session = AsyncMock(return_value="ses_new")  # type: ignore[method-assign]
            new_cfg = Config()
            new_cfg.assistant.model = "opencode-go/muse-ember-1.1#high"
            with (
                patch.object(daemon_module, "write_model_config") as write_config,
                patch.object(daemon_module, "load_config", return_value=new_cfg),
                patch.object(assistant, "_update_agent_file"),
                patch.object(daemon_module.OpenCodeClient, "reload_config"),
                patch.object(assistant, "_read_config_mtime", return_value=123.0),
            ):
                choice = await assistant.select_model("opencode-go", "muse-ember-1.1", "high")
            self.assertEqual(choice["variant"], "high")
            write_config.assert_called_once_with("opencode-go/muse-ember-1.1#high", daemon_module.CONFIG_PATH)
            self.assertEqual(assistant.client.variant, "high")
            reloaded = ModelPreferences(Path(directory) / "models.json")
            reloaded.load()
            self.assertEqual(reloaded.variant_for("opencode-go/muse-ember-1.1"), "high")

    async def test_select_model_uses_saved_effort_preference(self):
        with tempfile.TemporaryDirectory() as directory:
            prefs = ModelPreferences(Path(directory) / "models.json")
            prefs.load()
            prefs.set_variant("opencode-go/muse-ember-1.1", "high")
            prefs.save()
            assistant = Assistant(Config(), model_prefs=prefs)
            assistant.client.models = AsyncMock(return_value=SAMPLE_MODELS)  # type: ignore[method-assign]
            assistant.reset_session = AsyncMock(return_value="ses_new")  # type: ignore[method-assign]
            new_cfg = Config()
            new_cfg.assistant.model = "opencode-go/muse-ember-1.1#high"
            with (
                patch.object(daemon_module, "write_model_config") as write_config,
                patch.object(daemon_module, "load_config", return_value=new_cfg),
                patch.object(assistant, "_update_agent_file"),
                patch.object(daemon_module.OpenCodeClient, "reload_config"),
                patch.object(assistant, "_read_config_mtime", return_value=123.0),
            ):
                choice = await assistant.select_model("opencode-go", "muse-ember-1.1")
            self.assertEqual(choice["variant"], "high")
            write_config.assert_called_once_with("opencode-go/muse-ember-1.1#high", daemon_module.CONFIG_PATH)

    async def test_select_model_rejects_unknown_variant(self):
        with tempfile.TemporaryDirectory() as directory:
            assistant = Assistant(Config(), model_prefs=ModelPreferences(Path(directory) / "models.json"))
            assistant.client.models = AsyncMock(return_value=SAMPLE_MODELS)  # type: ignore[method-assign]
            with self.assertRaises(ValueError):
                await assistant.select_model("opencode-go", "muse-ember-1.1", "max")

    async def test_set_model_variant_for_other_model_only_saves_preference(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "models.json"
            assistant = Assistant(Config(), model_prefs=ModelPreferences(path))
            assistant.client.models = AsyncMock(return_value=SAMPLE_MODELS)  # type: ignore[method-assign]
            assistant.select_model = AsyncMock()  # type: ignore[method-assign]
            result = await assistant.set_model_variant("opencode-go", "muse-ember-1.1", "high")
            self.assertFalse(result["applied"])
            assistant.select_model.assert_not_awaited()
            reloaded = ModelPreferences(path)
            reloaded.load()
            self.assertEqual(reloaded.variant_for("opencode-go/muse-ember-1.1"), "high")

    async def test_set_model_variant_for_current_model_switches(self):
        with tempfile.TemporaryDirectory() as directory:
            assistant = Assistant(Config(), model_prefs=ModelPreferences(Path(directory) / "models.json"))
            assistant.select_model = AsyncMock(return_value={"key": "opencode-go/deepseek-v4.1-flash#high"})  # type: ignore[method-assign]
            result = await assistant.set_model_variant("opencode-go", "deepseek-v4.1-flash", "high")
            self.assertTrue(result["applied"])
            assistant.select_model.assert_awaited_once_with("opencode-go", "deepseek-v4.1-flash", "high")

    async def test_list_models_returns_groups_and_favorites(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "models.json"
            prefs = ModelPreferences(path)
            prefs.load()
            prefs.set_favorite("opencode-go/deepseek-v4.1-flash", True)
            prefs.set_variant("opencode-go/muse-ember-1.1", "high")
            prefs.save()
            assistant = Assistant(Config(), model_prefs=ModelPreferences(path))
            assistant.client.models = AsyncMock(return_value=SAMPLE_MODELS)  # type: ignore[method-assign]
            data = await assistant.list_models()
            self.assertEqual(
                [group["id"] for group in data["groups"]],
                ["free", "favorites", "opencode-go", "openai"],
            )
            self.assertEqual(data["favorites"], ["opencode-go/deepseek-v4.1-flash"])
            by_key = {item["model_key"]: item for item in data["models"]}
            self.assertEqual(by_key["opencode-go/muse-ember-1.1"]["variant"], "high")
            self.assertTrue(by_key["opencode-go/deepseek-v4.1-flash"]["favorite"])
            self.assertTrue(by_key["opencode-go/deepseek-v4.1-flash"]["current"])
            self.assertIn("groups", data)

    async def test_select_model_rejects_while_busy(self):
        with tempfile.TemporaryDirectory() as directory:
            assistant = Assistant(Config(), model_prefs=ModelPreferences(Path(directory) / "models.json"))
            assistant.state.busy = True
            assistant.client.models = AsyncMock(return_value=SAMPLE_MODELS)  # type: ignore[method-assign]
            with self.assertRaises(RuntimeError):
                await assistant.select_model("opencode", "hy4-flash-free")
            assistant.client.models.assert_not_awaited()

    async def test_set_and_remove_favorite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "models.json"
            assistant = Assistant(Config(), model_prefs=ModelPreferences(path))
            self.assertEqual(assistant.set_favorite("openai", "gpt-6-sol", True), ["openai/gpt-6-sol"])
            self.assertEqual(assistant.set_favorite("openai", "gpt-6-sol", True), ["openai/gpt-6-sol"])
            self.assertEqual(assistant.set_favorite("openai", "gpt-6-sol", False), [])
            reloaded = ModelPreferences(path)
            reloaded.load()
            self.assertEqual(reloaded.favorites, [])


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

    async def test_model_endpoint_passes_explicit_variant(self):
        assistant = Assistant(Config())
        assistant.select_model = AsyncMock(  # type: ignore[method-assign]
            return_value={"provider": "opencode", "id": "hy4-flash-free", "variant": "high"}
        )
        headers = {"Authorization": "Bearer test"}
        async with TestClient(TestServer(make_app(assistant, "test"))) as client:
            response = await client.post(
                "/model",
                json={"provider": "opencode", "id": "hy4-flash-free", "variant": "high"},
                headers=headers,
            )
        self.assertEqual(response.status, 200)
        assistant.select_model.assert_awaited_once_with("opencode", "hy4-flash-free", "high")

    async def test_variant_favorite_and_add_provider_endpoints(self):
        assistant = Assistant(Config())
        assistant.set_model_variant = AsyncMock(  # type: ignore[method-assign]
            return_value={"applied": False, "provider": "opencode-go", "id": "muse-ember-1.1", "variant": "high"}
        )
        assistant.set_favorite = lambda provider, model_id, favorite: [f"{provider}/{model_id}"]  # type: ignore[method-assign]
        headers = {"Authorization": "Bearer test"}
        async with TestClient(TestServer(make_app(assistant, "test"))) as client:
            unauthorized = await client.post("/model/variant", json={}, headers={})
            self.assertEqual(unauthorized.status, 401)

            response = await client.post(
                "/model/variant",
                json={"provider": "opencode-go", "id": "muse-ember-1.1", "variant": "high"},
                headers=headers,
            )
            self.assertEqual(response.status, 200)
            self.assertFalse((await response.json())["applied"])
            assistant.set_model_variant.assert_awaited_once_with(
                "opencode-go", "muse-ember-1.1", "high"
            )

            response = await client.post(
                "/model/variant", json={"provider": "opencode-go", "id": "x"}, headers=headers
            )
            self.assertEqual(response.status, 400)

            response = await client.post(
                "/model/favorite",
                json={"provider": "opencode-go", "id": "muse-ember-1.1", "favorite": True},
                headers=headers,
            )
            self.assertEqual(response.status, 200)
            self.assertEqual((await response.json())["favorites"], ["opencode-go/muse-ember-1.1"])

            response = await client.post(
                "/model/favorite",
                json={"provider": "opencode-go", "id": "muse-ember-1.1"},
                headers=headers,
            )
            self.assertEqual(response.status, 400)

            with patch.object(daemon_module, "launch_provider_login") as launch:
                response = await client.post("/providers/add", json={}, headers=headers)
            self.assertEqual(response.status, 200)
            launch.assert_called_once_with()

            with patch.object(
                daemon_module, "launch_provider_login", side_effect=RuntimeError("sin terminal")
            ):
                response = await client.post("/providers/add", json={}, headers=headers)
            self.assertEqual(response.status, 503)


class ProviderLoginTests(unittest.TestCase):
    def test_launch_provider_login_uses_terminal_and_opencode_binary(self):
        with (
            patch.object(opencode_module.OpenCodeClient, "_opencode_binary", return_value="/opt/opencode"),
            patch.object(opencode_module, "_terminal_launcher", return_value=["/usr/bin/kitty", "-e"]),
            patch.object(opencode_module.subprocess, "Popen") as popen,
        ):
            opencode_module.launch_provider_login()
        popen.assert_called_once()
        args = popen.call_args.args[0]
        self.assertEqual(args, ["/usr/bin/kitty", "-e", "/opt/opencode", "auth", "login"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_launch_provider_login_fails_without_terminal(self):
        with (
            patch.object(opencode_module.OpenCodeClient, "_opencode_binary", return_value="/opt/opencode"),
            patch.object(opencode_module, "_terminal_launcher", return_value=None),
        ):
            with self.assertRaises(RuntimeError):
                opencode_module.launch_provider_login()


if __name__ == "__main__":
    unittest.main()
