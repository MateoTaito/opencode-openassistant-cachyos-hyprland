from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .config import STATE_DIR

NOTES_PATH = STATE_DIR / "notas.md"
_MAX_TEXT = 500

TASK_RE = re.compile(r"^- \[( |x|X)\] (\d{4}-\d{2}-\d{2}) — (.+)$")
NOTE_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) — (.+)$")


def _strip_accents(value: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", value) if unicodedata.category(ch) != "Mn")


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", _strip_accents(value.casefold())).strip()


def _clean_text(value: str) -> str:
    text = " ".join(str(value).split()).strip()
    if not text:
        raise ValueError("El texto no puede estar vacío.")
    if len(text) > _MAX_TEXT:
        raise ValueError(f"El texto supera los {_MAX_TEXT} caracteres.")
    return text


@dataclass(slots=True)
class Task:
    text: str
    created: date
    done: bool = False


@dataclass(slots=True)
class Note:
    text: str
    created: date


class NotesError(RuntimeError):
    pass


class TaskNotFound(NotesError):
    def __init__(self, query: str) -> None:
        super().__init__(f"No encontré una tarea que coincida con: {query}")


class AmbiguousTask(NotesError):
    def __init__(self, query: str, matches: list[Task]) -> None:
        super().__init__(f"Hay varias tareas que coinciden con: {query}")
        self.matches = matches


class NotesStore:
    """Documento Markdown privado con tareas y notas personales."""

    def __init__(self, path: Path = NOTES_PATH) -> None:
        self.path = Path(path).expanduser()
        self.tasks: list[Task] = []
        self.notes: list[Note] = []
        self.load()

    def load(self) -> None:
        self.tasks = []
        self.notes = []
        try:
            lines = self.path.read_text(errors="replace").splitlines()
        except OSError:
            return

        section = ""
        for raw in lines:
            line = raw.strip()
            if line.startswith("## "):
                section = _norm(line[3:])
                continue
            task_match = TASK_RE.match(line)
            if task_match and section in {"pendientes", "hechas"}:
                marker, raw_date, text = task_match.groups()
                try:
                    created = date.fromisoformat(raw_date)
                except ValueError:
                    continue
                try:
                    clean = _clean_text(text)
                except ValueError:
                    continue
                self.tasks.append(Task(text=clean, created=created, done=marker.lower() == "x"))
                continue
            note_match = NOTE_RE.match(line)
            if note_match and section == "notas":
                raw_date, text = note_match.groups()
                try:
                    created = date.fromisoformat(raw_date)
                    clean = _clean_text(text)
                except (ValueError, NotesError):
                    continue
                self.notes.append(Note(text=clean, created=created))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass

        pending = sorted((task for task in self.tasks if not task.done), key=lambda task: (task.created, task.text.lower()))
        done = sorted((task for task in self.tasks if task.done), key=lambda task: (task.created, task.text.lower()), reverse=True)
        notes = sorted(self.notes, key=lambda note: (note.created, note.text.lower()), reverse=True)

        lines = [
            "# Notas de OpenAssistant",
            "",
            f"_Actualizado: {date.today().isoformat()}_",
            "",
            "## Pendientes",
            "",
        ]
        if pending:
            lines.extend(f"- [ ] {task.created.isoformat()} — {task.text}" for task in pending)
        else:
            lines.append("_Sin tareas pendientes._")
        lines.extend(["", "## Hechas", ""])
        if done:
            lines.extend(f"- [x] {task.created.isoformat()} — {task.text}" for task in done)
        else:
            lines.append("_Sin tareas hechas._")
        lines.extend(["", "## Notas", ""])
        if notes:
            lines.extend(f"- {note.created.isoformat()} — {note.text}" for note in notes)
        else:
            lines.append("_Sin notas._")

        content = "\n".join(lines).rstrip() + "\n"
        temp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        temp.write_text(content)
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, self.path)

    def add_task(self, text: str, created: date | None = None) -> Task:
        self.load()
        clean = _clean_text(text)
        wanted = _norm(clean)
        for task in self.tasks:
            if not task.done and _norm(task.text) == wanted:
                return task
        task = Task(text=clean, created=created or date.today())
        self.tasks.append(task)
        self.save()
        return task

    def add_note(self, text: str, created: date | None = None) -> Note:
        self.load()
        note = Note(text=_clean_text(text), created=created or date.today())
        self.notes.append(note)
        self.save()
        return note

    def pending(self) -> list[Task]:
        self.load()
        return sorted((task for task in self.tasks if not task.done), key=lambda task: (task.created, task.text.lower()))

    def done(self) -> list[Task]:
        self.load()
        return sorted((task for task in self.tasks if task.done), key=lambda task: (task.created, task.text.lower()), reverse=True)

    def find_pending(self, query: str) -> list[Task]:
        self.load()
        normalized = _norm(query)
        if not normalized:
            return []
        tasks = [task for task in self.tasks if not task.done]
        direct = [task for task in tasks if normalized in _norm(task.text)]
        if direct:
            return direct
        tokens = [token for token in normalized.split() if token]
        return [task for task in tasks if tokens and all(token in _norm(task.text) for token in tokens)]

    def complete_task(self, query: str) -> Task:
        matches = self.find_pending(query)
        if not matches:
            raise TaskNotFound(query)
        if len(matches) > 1:
            raise AmbiguousTask(query, matches)
        task = matches[0]
        task.done = True
        self.save()
        return task

    def delete_task(self, query: str) -> Task:
        matches = self.find_pending(query)
        if not matches:
            raise TaskNotFound(query)
        if len(matches) > 1:
            raise AmbiguousTask(query, matches)
        task = matches[0]
        self.tasks = [item for item in self.tasks if item is not task]
        self.save()
        return task

    def delete_tasks(self, tasks: list[Task]) -> int:
        if not tasks:
            return 0
        self.load()
        targets = {(task.text, task.created, task.done) for task in tasks}
        before = len(self.tasks)
        self.tasks = [
            item for item in self.tasks
            if (item.text, item.created, item.done) not in targets
        ]
        removed = before - len(self.tasks)
        if removed:
            self.save()
        return removed

    def stale_tasks(self, days: int = 3) -> list[Task]:
        self.load()
        cutoff = date.today() - timedelta(days=max(1, days))
        return [task for task in self.pending() if task.created < cutoff]

    @staticmethod
    def age_days(task: Task) -> int:
        return max(0, (date.today() - task.created).days)
