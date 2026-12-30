from __future__ import annotations

import json
import os
from pathlib import Path

from .config import STATE_DIR

MODEL_PREFS_PATH = STATE_DIR / "models.json"


class ModelPreferences:
    """Preferencias del selector de modelos: favoritos y nivel de esfuerzo."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path).expanduser() if path is not None else MODEL_PREFS_PATH
        self.favorites: list[str] = []
        self.variants: dict[str, str] = {}

    def load(self) -> None:
        self.favorites = []
        self.variants = {}
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        raw_favorites = data.get("favorites")
        if isinstance(raw_favorites, list):
            for item in raw_favorites:
                if (
                    isinstance(item, str)
                    and item
                    and "/" in item
                    and item not in self.favorites
                ):
                    self.favorites.append(item)
        raw_variants = data.get("variants")
        if isinstance(raw_variants, dict):
            for key, value in raw_variants.items():
                if isinstance(key, str) and "/" in key and isinstance(value, str) and value:
                    self.variants[key] = value

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1,
            "favorites": self.favorites,
            "variants": self.variants,
        }
        temp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, self.path)

    def is_favorite(self, model_key: str) -> bool:
        return model_key in self.favorites

    def set_favorite(self, model_key: str, favorite: bool) -> None:
        if favorite:
            if model_key not in self.favorites:
                self.favorites.append(model_key)
        else:
            self.favorites = [item for item in self.favorites if item != model_key]

    def variant_for(self, model_key: str) -> str | None:
        return self.variants.get(model_key)

    def set_variant(self, model_key: str, variant: str) -> None:
        if variant:
            self.variants[model_key] = variant
        else:
            self.variants.pop(model_key, None)
