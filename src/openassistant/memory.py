from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .config import STATE_DIR

MEMORY_PATH = STATE_DIR / "memory.json"
KINDS = {"file", "folder", "app", "search", "web", "routine", "note"}
ACTION_VERBS = re.compile(
    r"\b("
    r"abre|abrir|abreme|abrime|lanza|lanzar|ejecuta|ejecutar|busca|buscar|buscame|"
    r"encuentra|encontrar|revisa|revisar|muestra|mostrar|ve a|ir a|pon|poner|"
    r"cambia|cambiar|activa|activar|desactiva|desactivar|cierra|cerrar|"
    r"guarda|guardar|recuerda|recordar|organiza|prepara|inicia|iniciar|"
    r"donde esta|donde estan|ruta de|ubicacion de"
    r")\b",
    re.I,
)
SENSITIVE_NAMES = {
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "authorized_keys",
    "known_hosts",
    "cookies",
    "cookies.sqlite",
    "logins.json",
    "key4.db",
    "wallet.dat",
    "credentials",
    "secrets",
    ".env",
}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
SENSITIVE_PARTS = {".ssh", ".gnupg", "keyrings", "wallet", "secrets"}
SKIP_PREFIXES = ("/tmp/", "/run/", "/proc/", "/sys/", "/dev/", "/var/tmp/")


def _strip_accents(value: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", value) if unicodedata.category(ch) != "Mn")


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", _strip_accents(value.casefold())).strip()


def is_action_prompt(text: str) -> bool:
    return bool(ACTION_VERBS.search(_norm(text)))


def _sensitive_path(path: Path) -> bool:
    raw = str(path)
    lowered = raw.lower()
    if any(lowered.startswith(prefix) for prefix in SKIP_PREFIXES):
        return True
    if path.name.lower() in SENSITIVE_NAMES or path.suffix.lower() in SENSITIVE_SUFFIXES:
        return True
    return any(part in SENSITIVE_PARTS for part in path.parts)


def _clean_path_token(token: str) -> str:
    token = token.strip().strip("'\"`()[]{}<>")
    token = token.rstrip(".,;:!?")
    return token


def _path_candidate(token: str) -> tuple[str, str] | None:
    token = _clean_path_token(token)
    if not token or token.startswith("-"):
        return None
    path = Path(token).expanduser()
    try:
        if not path.exists() or _sensitive_path(path):
            return None
        kind = "folder" if path.is_dir() else "file"
        return kind, str(path)
    except OSError:
        return None


@dataclass(slots=True)
class MemoryItem:
    id: str
    kind: str
    value: str
    label: str = ""
    source: str = "manual"
    created: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    uses: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)


class MemoryStore:
    def __init__(self, path: Path = MEMORY_PATH, max_entries: int = 200) -> None:
        self.path = Path(path).expanduser()
        self.max_entries = max(1, max_entries)
        self.items: list[MemoryItem] = []
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.items = []
            return
        raw_items = data.get("items") if isinstance(data, dict) else data
        items: list[MemoryItem] = []
        for raw in raw_items or []:
            if not isinstance(raw, dict):
                continue
            try:
                item = MemoryItem(
                    id=str(raw.get("id") or "mem_" + uuid.uuid4().hex[:12]),
                    kind=str(raw.get("kind") or "note"),
                    value=str(raw.get("value") or ""),
                    label=str(raw.get("label") or ""),
                    source=str(raw.get("source") or "manual"),
                    created=float(raw.get("created") or time.time()),
                    last_used=float(raw.get("last_used") or time.time()),
                    uses=int(raw.get("uses") or 1),
                    metadata=raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {},
                )
            except (TypeError, ValueError):
                continue
            if item.kind in KINDS and item.value:
                items.append(item)
        self.items = items
        self._prune()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": 1, "items": [asdict(item) for item in self.items]}
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    def _prune(self) -> None:
        if len(self.items) <= self.max_entries:
            return
        self.items.sort(key=lambda item: (item.uses, item.last_used), reverse=True)
        self.items = self.items[: self.max_entries]

    @staticmethod
    def _normalize(kind: str, value: str) -> tuple[str, str]:
        kind = kind.strip().lower()
        value = value.strip()
        if kind in {"file", "folder"}:
            value = str(Path(value).expanduser().resolve(strict=False))
        return kind, value

    def add(
        self,
        kind: str,
        value: str,
        label: str = "",
        source: str = "manual",
        metadata: dict[str, Any] | None = None,
    ) -> MemoryItem:
        # El CLI y el daemon comparten el archivo; recargar evita resucitar
        # entradas borradas desde el otro proceso.
        self.load()
        kind, value = self._normalize(kind, value)
        if kind not in KINDS or not value:
            raise ValueError(f"tipo de memoria no válido: {kind}")
        for item in self.items:
            if item.kind == kind and _norm(item.value) == _norm(value):
                item.label = label or item.label
                item.metadata.update(metadata or {})
                item.last_used = time.time()
                item.uses += 1
                item.source = source or item.source
                self.save()
                return item
        item = MemoryItem(
            id="mem_" + uuid.uuid4().hex[:12],
            kind=kind,
            value=value,
            label=label,
            source=source,
            metadata=metadata or {},
        )
        self.items.append(item)
        self._prune()
        self.save()
        return item

    def search(self, query: str, limit: int = 8, kind: str | None = None) -> list[MemoryItem]:
        self.load()
        query_norm = _norm(query)
        tokens = [token for token in query_norm.split() if len(token) > 1]
        scored: list[tuple[float, MemoryItem]] = []
        for item in self.items:
            if kind and item.kind != kind:
                continue
            haystack = _norm(" ".join((item.kind, item.value, item.label, json.dumps(item.metadata, ensure_ascii=False))))
            score = 0.0
            if not query_norm:
                score = 1.0
            elif query_norm == _norm(item.value) or query_norm == _norm(item.label):
                score = 100.0
            elif haystack.startswith(query_norm):
                score = 80.0
            elif query_norm in haystack:
                score = 60.0
            elif tokens and all(token in haystack for token in tokens):
                score = 40.0 + len(tokens)
            if score:
                score += min(item.uses, 10) * 0.5
                scored.append((score, item))
        scored.sort(key=lambda pair: (pair[0], pair[1].last_used), reverse=True)
        return [item for _score, item in scored[:limit]]

    def context_for(self, query: str, limit: int = 4) -> str:
        results = self.search(query, limit=limit)
        if not results:
            return ""
        lines = ["Memoria relevante del usuario (úsala si aplica; no leas rutas completas en voz alta):"]
        for item in results:
            detail = f"- {item.kind}: {item.value}"
            if item.label:
                detail += f" | {item.label}"
            lines.append(detail)
        return "\n".join(lines)

    def list(self, kind: str | None = None) -> list[MemoryItem]:
        self.load()
        items = [item for item in self.items if not kind or item.kind == kind]
        return sorted(items, key=lambda item: item.last_used, reverse=True)

    def forget(self, identifier: str) -> int:
        self.load()
        before = len(self.items)
        matched = [
            item
            for item in self.items
            if item.id == identifier or _norm(identifier) in _norm(item.value) or _norm(identifier) in _norm(item.label)
        ]
        if not matched:
            return 0
        ids = {item.id for item in matched}
        self.items = [item for item in self.items if item.id not in ids]
        self.save()
        return before - len(self.items)

    def clear(self) -> None:
        self.load()
        self.items = []
        self.save()


def _shell_candidates(command: str) -> Iterable[tuple[str, str, str]]:
    # App lanzada con el wrapper del asistente.
    for match in re.finditer(r"\bopenassistant-launch\s+([^\s;&|]+)", command):
        raw = match.group(1)
        # Ignorar flags (--list, --help), redirecciones y números de fd.
        if raw.startswith("-") or raw[0].isdigit():
            continue
        app = _clean_path_token(raw)
        if app:
            yield "app", app, app

    # Abrir archivos/carpetas con herramientas típicas.
    open_re = re.compile(
        r"\b(?:xdg-open|gio\s+open|nautilus|dolphin|thunar|pcmanfm|nemo|code|codium|open)\s+([^\s;&|]+)"
    )
    for match in re.finditer(open_re, command):
        token = match.group(1)
        if token.startswith(("http://", "https://", "-")):
            continue
        candidate = _path_candidate(token)
        if candidate:
            kind, value = candidate
            yield kind, value, Path(value).name


def extract_paths_from_text(text: str) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for match in re.finditer(r"(?<![\w:/])(?:~|/)[^\s\"'`<>]+", text):
        candidate = _path_candidate(match.group(0))
        if candidate:
            kind, value = candidate
            found.append((kind, value, Path(value).name))
    return found


def extract_memories_from_messages(
    messages: list[dict[str, Any]],
    since_ms: int,
    save_searches: bool = True,
) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for message in messages:
        if message.get("type") != "assistant":
            continue
        created = (message.get("time") or {}).get("created") or 0
        if created and created < since_ms:
            continue
        for item in message.get("content") or []:
            if not isinstance(item, dict) or item.get("type") != "tool":
                continue
            name = str(item.get("name") or "").lower()
            state = item.get("state") if isinstance(item.get("state"), dict) else {}
            payload = state.get("input") if isinstance(state.get("input"), dict) else item.get("input")
            payload = payload if isinstance(payload, dict) else {}
            if name in {"shell", "bash"}:
                command = str(payload.get("command") or "")
                found.extend(_shell_candidates(command))
            elif name in {"websearch", "web_search"} and save_searches:
                query = str(payload.get("query") or payload.get("q") or "").strip()
                if query:
                    found.append(("search", query, query))
            elif name in {"webfetch", "web_fetch"} and save_searches:
                url = str(payload.get("url") or "").strip()
                if url.startswith(("http://", "https://")):
                    found.append(("web", url, url))
    return found
