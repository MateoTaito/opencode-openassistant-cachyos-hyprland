from __future__ import annotations

import re
from collections import Counter
from typing import Any

# Orden de menor a mayor razonamiento. "none" desactiva el razonamiento; si un
# modelo lo ofrece, es la variante más baja posible.
_VARIANT_ORDER = {
    "none": 0,
    "minimal": 1,
    "low": 2,
    "medium": 3,
    "high": 4,
    "xhigh": 5,
    "max": 6,
    "thinking": 7,
    "default": 8,
}
_PRICE_SUFFIX_RE = re.compile(r"\s*\[[^\]]*\]\s*$")
_PROVIDER_ORDER = ("opencode-go", "openai")
_PROVIDER_LABELS = {
    "opencode-go": "OpenCode GO",
    "openai": "OpenAI",
    "opencode": "OpenCode",
}
# Los modelos gratuitos del proveedor "opencode" no se mezclan con los de pago
# en el selector; siguen disponibles si se marcan como favoritos.
_HIDDEN_PROVIDERS = frozenset({"opencode"})


def humanize_model_id(model_id: str) -> str:
    words = [part for part in re.split(r"[-_]+", model_id) if part]
    if not words:
        return model_id
    return " ".join(word[:1].upper() + word[1:] for word in words)


def clean_model_name(name: Any, model_id: str) -> str:
    text = _PRICE_SUFFIX_RE.sub("", str(name or "")).strip()
    return text or humanize_model_id(model_id)


def model_variants(model: dict[str, Any]) -> list[str]:
    """Variantes del modelo ordenadas de menor a mayor nivel de esfuerzo."""
    variants = model.get("variants")
    if not isinstance(variants, list):
        return []
    ids: list[str] = []
    for item in variants:
        if isinstance(item, dict):
            value = item.get("id")
        else:
            value = item
        if isinstance(value, str) and value and value not in ids:
            ids.append(value)
    return sorted(ids, key=lambda value: (_VARIANT_ORDER.get(value, 100), ids.index(value)))


def lowest_variant(model: dict[str, Any]) -> str | None:
    ids = model_variants(model)
    return ids[0] if ids else None


def model_key(provider: str, model_id: str) -> str:
    return f"{provider}/{model_id}"


def provider_label(provider: str) -> str:
    if provider in _PROVIDER_LABELS:
        return _PROVIDER_LABELS[provider]
    return humanize_model_id(provider)


def model_config_value(provider: str, model_id: str, variant: str | None) -> str:
    value = f"{provider}/{model_id}"
    if variant:
        value += f"#{variant}"
    return value


def _raw_models(payload: Any) -> list[dict[str, Any]]:
    data = payload.get("data", payload) if isinstance(payload, dict) else payload
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _is_free_model(item: dict[str, Any], provider: str, model_id: str) -> bool:
    """Detecta modelos gratuitos por nombre, proveedor o costo cero."""
    raw_name = str(item.get("name") or "").casefold()
    if "[free]" in raw_name or provider == "opencode":
        return True
    costs = item.get("cost")
    if isinstance(costs, list) and costs:
        for cost in costs:
            if not isinstance(cost, dict):
                return False
            for field in ("input", "output"):
                value = cost.get(field)
                if not isinstance(value, (int, float)) or value != 0:
                    return False
        return True
    return False


def build_model_choices(payload: Any) -> list[dict[str, Any]]:
    """Modelos activos con su variante de menor razonamiento, listos para la UI."""
    choices: list[dict[str, Any]] = []
    for item in _raw_models(payload):
        provider = str(item.get("providerID") or "").strip()
        model_id = str(item.get("id") or "").strip()
        if not provider or not model_id:
            continue
        if item.get("enabled") is False:
            continue
        status = item.get("status")
        if status is not None and status != "active":
            continue
        model_type = item.get("type")
        if model_type is not None and model_type != "chat":
            continue
        variants = model_variants(item)
        variant = variants[0] if variants else None
        name = clean_model_name(item.get("name"), model_id)
        choices.append(
            {
                "provider": provider,
                "provider_name": provider_label(provider),
                "id": model_id,
                "model_key": model_key(provider, model_id),
                "variant": variant,
                "variants": variants,
                "key": model_config_value(provider, model_id, variant),
                "name": name,
                "free": _is_free_model(item, provider, model_id),
            }
        )

    name_counts = Counter(choice["name"].casefold() for choice in choices)
    for choice in choices:
        if name_counts[choice["name"].casefold()] > 1:
            choice["label"] = f'{choice["name"]} ({choice["provider"]})'
        else:
            choice["label"] = choice["name"]

    choices.sort(key=lambda item: (item["label"].casefold(), item["provider"], item["id"]))
    return choices


def build_model_groups(
    choices: list[dict[str, Any]],
    favorites: list[str] | None = None,
    current_key: str = "",
    hidden_providers: set[str] | frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """Agrupa los modelos para la UI: favoritos, gratuitos, OpenCode GO, OpenAI y extras."""
    favorite_keys = list(favorites or [])
    favorite_set = set(favorite_keys)
    hidden = _HIDDEN_PROVIDERS if hidden_providers is None else set(hidden_providers)

    decorated: list[dict[str, Any]] = []
    for choice in choices:
        item = dict(choice)
        item["favorite"] = item["model_key"] in favorite_set
        item["current"] = item["model_key"] == current_key
        item["free"] = bool(item.get("free"))
        decorated.append(item)

    by_key = {item["model_key"]: item for item in decorated}
    groups: list[dict[str, Any]] = [
        {
            "id": "favorites",
            "label": "Favoritos",
            "models": [by_key[key] for key in favorite_keys if key in by_key],
        },
        {
            "id": "free",
            "label": "Modelos gratuitos",
            "models": [item for item in decorated if item["free"]],
        },
    ]

    paid_models = [item for item in decorated if not item["free"]]
    providers: list[str] = []
    for provider in _PROVIDER_ORDER:
        if any(item["provider"] == provider for item in paid_models):
            providers.append(provider)
    extra_providers = sorted(
        {
            item["provider"]
            for item in paid_models
            if item["provider"] not in _PROVIDER_ORDER and item["provider"] not in hidden
        }
    )
    providers.extend(extra_providers)

    for provider in providers:
        groups.append(
            {
                "id": provider,
                "label": provider_label(provider),
                "models": [item for item in paid_models if item["provider"] == provider],
            }
        )
    return groups


def find_model_index(choices: list[dict[str, Any]], provider: str, model_id: str) -> int:
    for index, choice in enumerate(choices):
        if choice["provider"] == provider and choice["id"] == model_id:
            return index
    # Compatibilidad con configuraciones antiguas que cambiaron de proveedor para
    # el mismo id (por ejemplo opencode-go/muse-...-free → opencode/muse-...-free).
    for index, choice in enumerate(choices):
        if choice["id"] == model_id:
            return index
    return -1


def fallback_model_name(model_value: str) -> str:
    value = str(model_value or "")
    if "#" in value:
        value = value.split("#", 1)[0]
    model_id = value.split("/", 1)[1] if "/" in value else value
    return humanize_model_id(model_id)
