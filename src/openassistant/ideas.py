from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .config import STATE_DIR

IDEAS_PATH = STATE_DIR / "libreta.md"
_MAX_TEXT = 1000
IDEA_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) — (.+)$")


def _strip_accents(value: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", value) if unicodedata.category(ch) != "Mn")


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", _strip_accents(value.casefold())).strip()


def _clean_text(value: str) -> str:
    text = " ".join(str(value).split()).strip()
    if not text:
        raise ValueError("La idea no puede estar vacía.")
    if len(text) > _MAX_TEXT:
        raise ValueError(f"La idea supera los {_MAX_TEXT} caracteres.")
    return text


@dataclass(slots=True)
class Idea:
    text: str
    created: date


class IdeaStore:
    """Libreta privada de ideas libres, sin tareas ni estados."""

    def __init__(self, path: Path = IDEAS_PATH) -> None:
        self.path = Path(path).expanduser()
        self.items: list[Idea] = []
        self.load()

    def load(self) -> None:
        self.items = []
        try:
            lines = self.path.read_text(errors="replace").splitlines()
        except OSError:
            return
        in_ideas = False
        for raw in lines:
            line = raw.strip()
            if line.startswith("## "):
                in_ideas = _norm(line[3:]) == "ideas"
                continue
            if not in_ideas:
                continue
            match = IDEA_RE.match(line)
            if not match:
                continue
            raw_date, text = match.groups()
            try:
                created = date.fromisoformat(raw_date)
                clean = _clean_text(text)
            except ValueError:
                continue
            self.items.append(Idea(text=clean, created=created))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass

        lines = [
            "# Libreta de ideas",
            "",
            f"_Actualizado: {date.today().isoformat()}_",
            "",
            "## Ideas",
            "",
        ]
        if self.items:
            for idea in sorted(self.items, key=lambda item: item.created):
                lines.append(f"- {idea.created.isoformat()} — {idea.text}")
        else:
            lines.append("_Sin ideas todavía._")

        content = "\n".join(lines).rstrip() + "\n"
        temp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        temp.write_text(content)
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, self.path)

    def add(self, text: str, created: date | None = None) -> Idea:
        self.load()
        clean = _clean_text(text)
        wanted = _norm(clean)
        for idea in self.items:
            if _norm(idea.text) == wanted:
                return idea
        idea = Idea(text=clean, created=created or date.today())
        self.items.append(idea)
        self.save()
        return idea

    def list(self) -> list[Idea]:
        self.load()
        return sorted(self.items, key=lambda item: item.created)
