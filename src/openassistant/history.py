from __future__ import annotations

from typing import Any

_CONTEXT_HEADERS = (
    "Aplicación activa:",
    "El usuario adjunta una captura",
    "La captura de pantalla está",
    "Memoria relevante del usuario",
    "Entorno local:",
    "Aclaración de:",
    "Procedimientos disponibles",
    "Coincidencias ambiguas:",
    "Diagnóstico local pendiente:",
    "Navegador integrado:",
)


def strip_prompt_context(text: str) -> str:
    """Muestra solo la pregunta del usuario, sin contexto inyectado por el daemon."""
    stripped = str(text or "").strip()
    if not stripped:
        return ""
    if not stripped.startswith(_CONTEXT_HEADERS):
        return stripped
    if "\n\n" not in stripped:
        return stripped
    _context, prompt = stripped.split("\n\n", 1)
    return prompt.strip()


def _message_text(message: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in message.get("content") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") != "text":
            continue
        text = item.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
    return "\n".join(parts).strip()


def build_history(messages: list[dict[str, Any]], limit: int = 100) -> list[dict[str, Any]]:
    """Convierte los mensajes de OpenCode en una lista limpia y cronológica."""
    items: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        kind = message.get("type")
        if kind == "user":
            text = strip_prompt_context(message.get("text") or "")
            role = "user"
        elif kind == "assistant":
            text = _message_text(message)
            role = "assistant"
        else:
            continue
        if not text:
            continue
        created = (message.get("time") or {}).get("created")
        items.append(
            {
                "role": role,
                "text": text,
                "created": created if isinstance(created, (int, float)) else 0,
                "_order": len(items),
            }
        )
    items.sort(key=lambda item: (item["created"], item["_order"]))
    items = items[-limit:] if limit > 0 else []
    for item in items:
        item.pop("_order", None)
    return items
