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


def humanize_model_id(model_id: str) -> str:
    words = [part for part in re.split(r"[-_]+", model_id) if part]
    if not words:
        return model_id
    return " ".join(word[:1].upper() + word[1:] for word in words)


def clean_model_name(name: Any, model_id: str) -> str:
    text = _PRICE_SUFFIX_RE.sub("", str(name or "")).strip()
    return text or humanize_model_id(model_id)


def lowest_variant(model: dict[str, Any]) -> str | None:
    variants = model.get("variants")
    if not isinstance(variants, list):
        return None
    ids: list[str] = []
    for item in variants:
        if isinstance(item, dict):
            value = item.get("id")
        else:
            value = item
        if isinstance(value, str) and value:
            ids.append(value)
    if not ids:
        return None
    _index, chosen = min(
        enumerate(ids),
        key=lambda pair: (_VARIANT_ORDER.get(pair[1], 100), pair[0]),
    )
    return chosen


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
        variant = lowest_variant(item)
        name = clean_model_name(item.get("name"), model_id)
        choices.append(
            {
                "provider": provider,
                "id": model_id,
                "variant": variant,
                "key": model_config_value(provider, model_id, variant),
                "name": name,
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
