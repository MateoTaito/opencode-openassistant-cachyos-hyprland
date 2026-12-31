"""Versioned declarative scripts. A proposal is data, never Python or shell source."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote

from .config import SCRIPTS_DIR
from .memory import SECRET, MemoryStore, clean, norm, safe_path, safe_url, terms

NAME = re.compile("[a-z][a-z0-9-]{1,47}")
OPS = {"youtube", "spotify", "open", "app", "read", "web", "trash", "close-window", "close-tab"}
RISK = {"trash", "close-window", "close-tab"}
APP = re.compile(r"[\w][\w.-]{0,70}")


@dataclass(frozen=True)
class Script:
    id: str
    description: str
    examples: list[str]
    steps: list[dict[str, str]]
    reply: str = "silent"

    @property
    def capabilities(self):
        return {s["op"] for s in self.steps}

    @property
    def needs_input(self):
        return any("{query}" in step["value"] for step in self.steps)

    def bind(self, query):
        if not isinstance(query, str) or len(query) > 500 or any(ord(c) < 32 for c in query):
            raise ValueError("Parámetro inválido")
        return [(s["op"], s["value"].replace("{query}", query.strip())) for s in self.steps]


BUILTINS = {
    s.id: s
    for s in [
        Script(
            "youtube-open",
            "YouTube: inicio, URL de vídeo o buscar por título",
            ["youtube", "video", "videoclip", "tutorial"],
            [{"op": "youtube", "value": "{query}"}],
        ),
        Script(
            "spotify-open",
            "Spotify: inicio, URL o búsqueda",
            ["spotify", "musica", "cancion", "album", "escuchar"],
            [{"op": "spotify", "value": "{query}"}],
        ),
        Script(
            "file-open",
            "Mostrar archivo o carpeta (ruta absoluta)",
            ["archivo", "carpeta", "proyecto", "documento"],
            [{"op": "open", "value": "{query}"}],
        ),
        Script(
            "app-open",
            "Abrir aplicación instalada por nombre exacto",
            ["aplicacion", "programa"],
            [{"op": "app", "value": "{query}"}],
        ),
    ]
}


def validate(data: dict) -> Script:
    if not isinstance(data, dict) or set(data) - {"id", "description", "examples", "steps", "reply"}:
        raise ValueError("Manifiesto inválido")
    key = data.get("id")
    if not isinstance(key, str) or not NAME.fullmatch(key) or key in BUILTINS:
        raise ValueError("Identificador reservado o inválido")
    examples = data.get("examples")
    steps = data.get("steps")
    reply = data.get("reply", "brief")
    if (
        reply not in ("silent", "brief", "model")
        or not isinstance(examples, list)
        or not 1 <= len(examples) <= 12
    ):
        raise ValueError("Faltan ejemplos o modalidad de respuesta")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 8:
        raise ValueError("Procedimiento vacío o demasiado largo")
    for step in steps:
        if (
            not isinstance(step, dict)
            or set(step) != {"op", "value"}
            or not isinstance(step["op"], str)
            or step["op"] not in OPS
        ):
            raise ValueError("Operación no autorizada")
        v = step["value"]
        if not isinstance(v, str) or clean(v) != v or re.search("[{}]", v.replace("{query}", "")):
            raise ValueError("Plantilla inválida")
        if step["op"] == "web" and (not safe_url(v) or safe_url(v) != v):
            raise ValueError("Destino no permitido")
        if step["op"] == "app" and v != "{query}" and not APP.fullmatch(v):
            raise ValueError("Aplicación inválida")
        if step["op"] in {"open", "read", "trash"} and (
            not v.startswith(("/", "~/", "{query}")) or not safe_path(Path(v))
        ):
            raise ValueError("Ruta no permitida")
    desc = clean(data.get("description"), 120)
    examples = [clean(x, 100) for x in examples]
    if not desc or not all(examples):
        raise ValueError("Descripción o ejemplo vacío")
    return Script(key, desc, examples, steps, reply)


def private_json(path: Path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(f.name, path)


class Registry:
    def __init__(self, root=SCRIPTS_DIR):
        self.root = Path(root)

    def _dir(self, key):
        if not isinstance(key, str) or not NAME.fullmatch(key) or (self.root / key).is_symlink():
            raise ValueError("Script inválido")
        return self.root / key

    def _read(self, key, version):
        if not isinstance(version, int) or version < 1:
            raise ValueError("Versión inválida")
        obj = validate(json.loads((self._dir(key) / f"v{version}.json").read_text()))
        if obj.id != key:
            raise ValueError("Identificador inconsistente")
        return obj

    def state(self, key):
        try:
            return json.loads((self._dir(key) / "manifest.json").read_text())
        except FileNotFoundError:
            return {"active": 0, "latest": 0, "suspended": False, "failures": 0}

    def propose(self, data):
        script = validate(data)
        path = self._dir(script.id)
        state = self.state(script.id)
        if state.get("pending") and self._read(script.id, state["pending"]) == script:
            return state
        if state["active"]:
            current = self._read(script.id, state["active"])
            if not script.capabilities <= current.capabilities:
                raise ValueError("La actualización amplía permisos")
            if script == current:
                return state
        for other in self.available().values():
            if other.id != script.id and other.steps == script.steps:
                raise ValueError(f"Reutiliza {other.id}")
        version = state["latest"] + 1
        private_json(path / f"v{version}.json", asdict(script))
        state.update(latest=version, pending=version)
        # Only pure navigation can be auto-approved. Updates require review.
        if (
            not state["active"]
            and not state["suspended"]
            and script.capabilities <= {"youtube", "spotify", "web"}
        ):
            state.update(active=version, pending=None)
        private_json(path / "manifest.json", state)
        return state

    def activate(self, key, version):
        self._read(key, version)
        state = self.state(key)
        state.update(active=version, pending=None, failures=0, suspended=False)
        private_json(self._dir(key) / "manifest.json", state)

    def suspend(self, key):
        state = self.state(key)
        if not state["active"]:
            raise ValueError("No existe un script activo")
        state["suspended"] = True
        private_json(self._dir(key) / "manifest.json", state)

    def outcome(self, key, status):
        if key in BUILTINS or status not in {"failed", "success", "corrected"}:
            return
        state = self.state(key)
        state["failures"] = 0 if status == "success" else state["failures"] + 1
        if state["failures"] >= 3:
            state["suspended"] = True
        private_json(self._dir(key) / "manifest.json", state)

    def inventory(self):
        for manifest in sorted(self.root.glob("*/manifest.json")):
            try:
                key = manifest.parent.name
                yield key, self.state(key)
            except (OSError, ValueError):
                continue

    def available(self):
        result = BUILTINS.copy()
        for key, state in self.inventory():
            try:
                if state["active"] and not state["suspended"]:
                    result[key] = self._read(key, state["active"])
            except (ValueError, TypeError, KeyError, OSError):
                continue
        return result


@dataclass
class Selection:
    scripts: dict[str, Script]
    items: list
    prompt: str
    ambiguous: bool


def select(
    text: str, store: MemoryStore, registry: Registry, turn: str, context: str, limit: int, enabled=True
):
    """Rank candidates locally. Selection never executes an operation."""
    ranked = store.ranked(text, context=context) if enabled else []
    items = [i for _, i in ranked[:limit]]
    retrieved = {item.id for _, item in ranked[: max(limit, 10)]}
    words = set(norm(text).split())
    music = bool(
        words
        & {"musica", "cancion", "canciones", "album", "escuchar", "escucha", "reproduce", "reproducir"}
    )
    explicit = words & {"youtube", "spotify"}
    closing = bool(words & {"cierra", "cerrar", "cierre"})
    deleting = bool(words & {"borra", "borrar", "elimina", "eliminar", "papelera"})
    video = bool(words & {"video", "videos", "videoclip"})
    alias = next(
        (i.metadata.get("script") for i in items if i.kind == "alias" and norm(i.value) == norm(text)),
        None,
    )
    preferred = next(
        (i.metadata.get("script") for i in items if i.kind == "preference" and i.metadata.get("script")),
        None,
    )
    if music and not video and not explicit and enabled:
        pref = next((i for i in store.list("preference") if i.metadata.get("intent") == "music"), None)
        if pref:
            preferred = pref.metadata.get("script")
            retrieved.add(pref.id)
            if pref not in items and limit:
                items = [pref, *items[: limit - 1]]
    target = None
    if len(explicit) == 1:
        target = next(iter(explicit)) + "-open"
    elif not explicit:
        target = "youtube-open" if video else preferred or alias or ("spotify-open" if music else None)
    catalog = registry.available() if enabled else BUILTINS
    if closing or deleting:
        target = None
    scores = []
    for key, script in catalog.items():
        if bool(script.capabilities & {"close-window", "close-tab"}) != closing:
            continue
        if ("trash" in script.capabilities) != deleting:
            continue
        if target and key != target:
            continue
        examples = [norm(e) for e in script.examples]
        score = 40 * (key == target) + 30 * (norm(text) in examples)
        score += 8 * len(terms(text) & terms(" ".join(examples + [key])))
        if key in {"file-open", "app-open"} and words & {
            "abre",
            "abrir",
            "abreme",
            "muestra",
            "muestrame",
            "lanza",
            "inicia",
            "ejecuta",
        }:
            score += 3
        if key == "file-open" and (
            words & {"archivo", "carpeta", "documento", "proyecto"}
            or any(i.kind in ("file", "folder") for i in items)
        ):
            score += 10
        if key == "app-open" and any(i.kind == "app" for i in items):
            score += 10
        if score:
            scores.append((score, key))
            retrieved.add(key)
    quality = store.qualities((key for _, key in scores), context)
    scores = [(score + quality[key], key) for score, key in scores]
    scores.sort(reverse=True)
    selected = {key: catalog[key] for _, key in scores[:4]}
    tied = (
        len(ranked) > 1
        and ranked[0][0] - ranked[1][0] < 2
        and ranked[0][1].kind == ranked[1][1].kind
        and ranked[0][1].kind in ("file", "folder", "entity", "preference", "collection")
    )
    ambiguous = len(explicit) > 1 or (
        not target
        and (
            tied
            or (
                len(scores) > 1
                and scores[0][0] - scores[1][0] < 2
                and not set(selected) <= {"file-open", "app-open"}
            )
        )
    )
    lines = [store.describe(items)]
    if selected:
        lines.append("Procedimientos disponibles, en orden (id: descripción; entrada query):")
        lines.extend(f"{s.id}: {s.description}" for s in selected.values())
    if ambiguous:
        lines.append("Coincidencias ambiguas: pregunta cuál antes de actuar.")
    store.record_selection(turn, context, retrieved, [*selected, *(i.id for i in items)])
    return Selection(selected, items, "\n".join(filter(None, lines)), ambiguous)


@dataclass
class Result:
    status: str
    detail: str


async def command(*args):
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 8)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise OSError("Comando fallido")
    return out.decode(errors="replace")


async def active():
    try:
        return json.loads(await command("hyprctl", "activewindow", "-j"))
    except (OSError, ValueError, TimeoutError):
        return {}


async def observe(expected, previous):
    for _ in range(6):
        await asyncio.sleep(0.15)
        now = await active()
        changed = any(previous.get(k) != now.get(k) for k in ("title", "address", "class"))
        title = norm(str(now.get("title", "")) + " " + str(now.get("class", "")))
        if changed and norm(expected) and f" {norm(expected)} " in f" {title} ":
            return Result("success", "Ventana de destino detectada.")
    return Result("unverified", "Solicitud enviada; destino sin verificar. No repitas la apertura.")


async def playing(url):
    """Only credit a direct link when the player reports that exact item playing."""
    try:
        row = await command("playerctl", "metadata", "--format", "{{status}} {{xesam:url}}")
        status, _, item = row.strip().partition(" ")
        return status == "Playing" and safe_url(item) == url
    except FileNotFoundError:
        return await bus_playing(url)
    except (OSError, TimeoutError):
        return False


async def bus_playing(url):
    """Query already-running MPRIS players when playerctl isn't installed."""
    bus = ("busctl", "--user", "--json=short", "--timeout=1s", "--auto-start=no")
    try:
        async with asyncio.timeout(1.2):
            players = json.loads(await command(*bus, "list"))
            for player in players:
                name = player["name"]
                if not name.startswith("org.mpris.MediaPlayer2.") or not player.get("pid"):
                    continue
                raw = await command(
                    *bus,
                    "get-property",
                    name,
                    "/org/mpris/MediaPlayer2",
                    "org.mpris.MediaPlayer2.Player",
                    "PlaybackStatus",
                    "Metadata",
                )
                status, metadata = map(json.loads, raw.splitlines())
                item = metadata["data"].get("xesam:url", {}).get("data", "")
                if status["data"] == "Playing" and isinstance(item, str) and safe_url(item) == url:
                    return True
    except (OSError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return False


async def step(op, value, confirm):
    if op not in OPS:
        raise ValueError("Operación desconocida")
    before = await active()
    if op in {"open", "read", "trash"}:
        if not value.startswith(("/", "~/")):
            raise ValueError("Se necesita una ruta absoluta")
        path = Path(value).expanduser().resolve(strict=True)
        if not safe_path(path) or not (path.is_file() or path.is_dir()):
            raise ValueError("Ruta protegida o inválida")
        if op == "trash":
            if path == Path.home() or Path.home().is_relative_to(path):
                raise ValueError("No se permite eliminar el directorio personal ni sus padres")
            original = path.stat()
            if not await confirm("Enviar a la papelera", str(path)):
                return Result("cancelled", "Acción rechazada.")
            if path.resolve(strict=True) != path or not os.path.samestat(original, path.stat()):
                raise ValueError("Cambió el destino de la operación")
            await command("gio", "trash", "--", str(path))
            return Result("success" if not path.exists() else "unverified", "Papelera consultada.")
        if op == "read":
            if not path.is_file() or path.suffix.lower() not in {".md", ".txt", ".csv", ".log"}:
                raise ValueError("Solo documentos de texto")
            original = path.stat()
            if not await confirm("Leer y enviar al modelo", str(path)):
                return Result("cancelled", "Lectura rechazada.")
            with open(
                path, opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
            ) as f:
                if not os.path.samestat(original, os.fstat(f.fileno())):
                    raise ValueError("Cambió el archivo")
                text = f.read(3000)
                if SECRET.search(text):
                    raise ValueError("Documento con posibles credenciales")
                return Result("success", text)
        if path.is_file() and (
            os.access(path, os.X_OK)
            or path.suffix.lower()
            not in {
                ".txt",
                ".md",
                ".png",
                ".webp",
                ".jpg",
                ".jpeg",
                ".pdf",
                ".csv",
                ".odt",
                ".docx",
                ".blend",
            }
        ):
            raise ValueError("Archivo no autorizado para apertura automática")
        await command("xdg-open", str(path))
        return await observe(path.name, before)
    if op in ("close-window", "close-tab"):
        address = before.get("address", "")
        if (
            not re.fullmatch(r"0x[0-9a-fA-F]+", address)
            or not norm(value)
            or norm(value) not in norm(before.get("title", ""))
        ):
            raise ValueError("La ventana no coincide")
        if op == "close-tab" and not re.search(
            "firefox|chrom|brave|vivaldi", before.get("class", ""), re.I
        ):
            raise ValueError("Se necesita un navegador")
        if not await confirm(
            "Cerrar pestaña" if op == "close-tab" else "Cerrar ventana",
            before["title"] + " · " + address,
        ):
            return Result("cancelled", "Cierre rechazado.")
        now = await active()
        if any(now.get(k) != before.get(k) for k in ("address", "class", "title")):
            raise ValueError("Cambió el destino del cierre")
        if op == "close-tab":
            await command("hyprctl", "dispatch", "sendshortcut", "CTRL, W, address:" + address)
        else:
            await command("hyprctl", "dispatch", "closewindow", "address:" + address)
        return Result("unverified", "Cierre solicitado. No repetir.")
    if op == "app":
        if not APP.fullmatch(value):
            raise ValueError("Nombre de aplicación inválido")
        from .launch import _apps, _score

        matches = [a for a in await asyncio.to_thread(_apps) if _score(value, a) == 100]
        if len(matches) != 1:
            raise ValueError("Se necesita una única aplicación coincidente")
        app = matches[0]
        if app.path.parent != Path("/usr/share/applications") or app.terminal:
            if not await confirm("Lanzar aplicación", str(app.path) + " · " + app.exec_line):
                return Result("cancelled", "Lanzamiento rechazado.")
        await command("gio", "launch", str(app.path))
        return await observe(value, before)
    if op == "web" or "://" in value:
        url = safe_url(value)
        if not url or (
            op != "web"
            and not url.startswith(
                "https://www.youtube.com/" if op == "youtube" else "https://open.spotify.com/"
            )
        ):
            raise ValueError("URL no permitida")
        expected = url.split("/")[2].removeprefix("www.").split(".")[0] if op == "web" else op
    else:
        q = quote(clean(value), safe="")
        if op == "youtube":
            url = "https://www.youtube.com/" + ("results?search_query=" + q if q else "")
        else:
            url = "https://open.spotify.com/" + ("search/" + q if q else "")
        expected = op
    direct = op in {"youtube", "spotify"} and ("/watch?v=" in url or "/track/" in url)
    if direct and await playing(url):
        return Result("success", "El reproductor ya está reproduciendo ese enlace.")
    await command("xdg-open", url)
    if direct:
        for _ in range(3):
            await asyncio.sleep(0.35)
            if await playing(url):
                return Result("success", "Reproducción verificada por el reproductor.")
    if value and op != "web":
        return Result(
            "unverified",
            "Se envió el enlace o la búsqueda al navegador. No se verificó reproducción; no repitas la apertura.",
        )
    return await observe(expected, before)


async def execute(script, query, confirm):
    details = []
    try:
        for op, value in script.bind(query):
            result = await step(op, value, confirm)
            if result.status != "success":
                if details and result.status != "cancelled":
                    return Result("partial", result.detail)
                return result
            details.append(result.detail)
    except (TimeoutError, OSError, RuntimeError, ValueError) as exc:
        return Result("partial" if details else "failed", str(exc)[:180])
    return Result("success", "\n".join(details)[:3500])
