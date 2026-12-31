from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import PAST_SESSIONS_DIR
from .history import strip_prompt_context

_TITLE_MAX = 76
_SLUG_MAX = 48


def _inline(text: str, limit: int) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _to_seconds(value: Any) -> float | None:
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    # OpenCode suele usar milisegundos, pero aceptamos segundos en pruebas.
    return float(value) / 1000.0 if value > 100_000_000_000 else float(value)


def format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total} s"
    minutes, sec = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {sec} s" if sec else f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    parts = [f"{hours} h"]
    if minutes:
        parts.append(f"{minutes} min")
    if sec:
        parts.append(f"{sec} s")
    return " ".join(parts)


def _slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text).strip("-").lower()
    if len(slug) > _SLUG_MAX:
        slug = slug[:_SLUG_MAX].rstrip("-")
    return slug or "sesion"


def _message_entries(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    indexed: list[tuple[float, int, dict[str, Any]]] = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        created = _to_seconds((message.get("time") or {}).get("created"))
        indexed.append((created if created is not None else 0.0, index, message))
    indexed.sort(key=lambda item: (item[0], item[1]))

    entries: list[dict[str, Any]] = []
    for created, _index, message in indexed:
        kind = message.get("type")
        if kind == "user":
            text = strip_prompt_context(message.get("text") or "")
            if not text:
                continue
            entries.append({"role": "user", "text": text, "created": created, "tools": []})
        elif kind == "assistant":
            texts: list[str] = []
            tools: list[str] = []
            for item in message.get("content") or []:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text":
                    text = item.get("text")
                    if isinstance(text, str) and text.strip():
                        texts.append(text.strip())
                elif item.get("type") == "tool":
                    name = item.get("name")
                    if isinstance(name, str) and name and name not in tools:
                        tools.append(name)
            text = "\n".join(texts).strip()
            if not text and not tools:
                continue
            entries.append({"role": "assistant", "text": text, "created": created, "tools": tools})
    return entries


def _title_for(entries: list[dict[str, Any]]) -> str:
    for entry in entries:
        if entry["role"] != "user":
            continue
        title = re.sub(r"\s+", " ", entry["text"]).strip().strip("#>-* ")
        if not title:
            continue
        if len(title) > _TITLE_MAX:
            cut = title[:_TITLE_MAX].rstrip()
            if " " in cut:
                cut = cut.rsplit(" ", 1)[0]
            title = cut.rstrip(".,;:") + "…"
        return title
    return "Conversación sin título"


def _exchanges(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    exchanges: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for entry in entries:
        if entry["role"] == "user":
            if current is not None:
                exchanges.append(current)
            current = {"request": entry["text"], "results": [], "tools": []}
            continue
        if current is None:
            current = {"request": "", "results": [], "tools": []}
        if entry["text"]:
            current["results"].append(entry["text"])
        for tool in entry["tools"]:
            if tool not in current["tools"]:
                current["tools"].append(tool)
    if current is not None:
        exchanges.append(current)
    return exchanges


def archive_session(
    messages: list[dict[str, Any]],
    *,
    session_id: str = "",
    reason: str = "Reinicio de contexto",
    directory: Path | None = None,
    now: datetime | None = None,
) -> Path | None:
    """Guarda una conversación en Markdown antes de borrar su sesión."""
    entries = _message_entries(messages)
    if not entries:
        return None

    timestamps = [entry["created"] for entry in entries if entry.get("created")]
    if timestamps:
        start_ts, end_ts = min(timestamps), max(timestamps)
    else:
        fallback = (now or datetime.now()).timestamp()
        start_ts = end_ts = fallback
    start = datetime.fromtimestamp(start_ts)
    end = datetime.fromtimestamp(end_ts)
    if end < start:
        end = start

    title = _title_for(entries)
    slug = _slugify(title)
    directory = Path(directory) if directory is not None else PAST_SESSIONS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    try:
        directory.chmod(0o700)
    except OSError:
        pass

    base_name = f"{start.strftime('%Y-%m-%d_%H%M%S')}-{slug}"
    path = directory / f"{base_name}.md"
    counter = 2
    while path.exists():
        path = directory / f"{base_name}-{counter}.md"
        counter += 1

    user_count = sum(1 for entry in entries if entry["role"] == "user")
    assistant_count = len(entries) - user_count
    duration = format_duration((end - start).total_seconds())

    lines = [
        f"# {title}",
        "",
        f"- **Inicio:** {start.strftime('%d/%m/%Y %H:%M:%S')}",
        f"- **Fin:** {end.strftime('%d/%m/%Y %H:%M:%S')}",
        f"- **Duración:** {duration}",
        f"- **Mensajes:** {len(entries)} ({user_count} usuario, {assistant_count} asistente)",
    ]
    if session_id:
        lines.append(f"- **Sesión:** `{session_id}`")
    lines += [
        f"- **Motivo:** {reason}",
        "",
        "## Resumen",
        "",
    ]

    exchanges = _exchanges(entries)
    if not exchanges:
        lines.append("Sin contenido.")
    for exchange in exchanges:
        indent = "  " if exchange["request"] else ""
        if exchange["request"]:
            lines.append(f"- **Petición:** {_inline(exchange['request'], 220)}")
        if exchange["results"]:
            result = _inline(" ".join(exchange["results"]), 420)
            lines.append(f"{indent}- **Resultado:** {result}")
        if exchange["tools"]:
            lines.append(f"{indent}- **Herramientas:** {', '.join(exchange['tools'])}")

    lines += ["", "## Conversación", ""]
    for entry in entries:
        heading = "### Usuario" if entry["role"] == "user" else "### Asistente"
        lines += [heading, ""]
        if entry["text"]:
            lines += [entry["text"], ""]
        if entry["tools"]:
            lines += [f"_Herramientas: {', '.join(entry['tools'])}_", ""]

    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path
