from __future__ import annotations

import argparse
import importlib.util
from dataclasses import asdict
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__
from .config import CONFIG_PATH, RUNTIME_DIR, STT_BACKENDS, load_config
from .ideas import IdeaStore
from .memory import KINDS, MemoryStore
from .learning import report
from .workflows import Registry
from .notes import AmbiguousTask, NotesStore, TaskNotFound
from .stt import SpeechRecognizer

PLUGIN_ID = "mateotaito/openassistant"
PLUGIN_DIR = Path.home() / ".local" / "share" / "noctalia" / "plugins" / "openassistant"
AGENT_PATH = Path.home() / ".config" / "opencode" / "agents" / "openassistant.md"
BINDS_PATH = Path.home() / ".config" / "hypr" / "config" / "openassistant.lua"
HYPRLAND_LUA = Path.home() / ".config" / "hypr" / "hyprland.lua"


def bridge_info() -> dict[str, Any]:
    path = RUNTIME_DIR / "bridge.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"No hay bridge del daemon en {path}. ¿Está activo openassistantd?") from exc
    if not isinstance(data, dict) or not data.get("url") or not data.get("token"):
        raise RuntimeError("bridge.json inválido")
    return data


def api(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 30) -> dict[str, Any]:
    info = bridge_info()
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        str(info["url"]).rstrip("/") + path,
        data=data,
        method=method,
        headers={
            "Authorization": "Bearer " + str(info["token"]),
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"No se pudo conectar al daemon: {exc}") from exc


def cmd_status(_: argparse.Namespace) -> int:
    data = api("GET", "/state")
    state = data.get("data", data)
    print(json.dumps(state, indent=2, ensure_ascii=False))
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    text = " ".join(args.text).strip()
    if not text:
        print("Uso: openassistant ask <texto>", file=sys.stderr)
        return 2
    api("POST", "/ask", {"text": text, "allow_long": args.long})
    if not args.wait:
        print("Enviado.")
        return 0
    deadline = time.time() + args.timeout
    started = False
    while time.time() < deadline:
        state = api("GET", "/state").get("data", {})
        if state.get("last_query") == text:
            started = True
        if started and state.get("answer") and not state.get("busy"):
            print(state["answer"])
            return 0
        if started and state.get("silent") and not state.get("busy"):
            return 0
        if started and state.get("error") and not state.get("busy"):
            print(state["error"], file=sys.stderr)
            return 1
        time.sleep(0.35)
    print("Tiempo de espera agotado.", file=sys.stderr)
    return 1


def cmd_toggle(kind: str) -> int:
    paths = {
        "screen": "/toggle-screen",
        "mic": "/toggle-mic",
        "voice": "/toggle-voice",
    }
    data = api("POST", paths[kind], {})
    print(json.dumps(data, ensure_ascii=False))
    return 0


def cmd_ptt_start(_: argparse.Namespace) -> int:
    print(json.dumps(api("POST", "/ptt-start", {}), ensure_ascii=False))
    return 0


def cmd_ptt_stop(_: argparse.Namespace) -> int:
    print(json.dumps(api("POST", "/ptt-stop", {}), ensure_ascii=False))
    return 0


def cmd_toggle_ptt(_: argparse.Namespace) -> int:
    print(json.dumps(api("POST", "/toggle-ptt", {}), ensure_ascii=False))
    return 0


def cmd_interrupt(_: argparse.Namespace) -> int:
    print(json.dumps(api("POST", "/interrupt", {}), ensure_ascii=False))
    return 0


def cmd_reset(_: argparse.Namespace) -> int:
    print(json.dumps(api("POST", "/reset", {}), ensure_ascii=False))
    return 0


def cmd_speak(args: argparse.Namespace) -> int:
    text = " ".join(args.text).strip()
    if not text:
        print("Uso: openassistant speak <texto>", file=sys.stderr)
        return 2
    print(json.dumps(api("POST", "/speak", {"text": text}), ensure_ascii=False))
    return 0


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"Descargando {dest.name}...")
    with urllib.request.urlopen(url, timeout=120) as response, tmp.open("wb") as fh:
        shutil.copyfileobj(response, fh)
    tmp.replace(dest)


def cmd_setup_voice(args: argparse.Namespace) -> int:
    cfg = load_config()
    voice = args.voice or cfg.voice.tts_voice
    parts = voice.split("-")
    if len(parts) != 3 or "_" not in parts[0]:
        print(f"Nombre de voz Piper no válido: {voice}", file=sys.stderr)
        return 2
    locale, speaker, quality = parts
    language = locale.split("_", 1)[0]
    model_dir = Path.home() / ".local" / "share" / "openassistant" / "models" / "piper"
    onnx = model_dir / f"{voice}.onnx"
    config_json = model_dir / f"{voice}.onnx.json"
    base = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{language}/{locale}/{speaker}/{quality}/{voice}"
    try:
        if not onnx.exists():
            _download(base + ".onnx", onnx)
        if not config_json.exists():
            _download(base + ".onnx.json", config_json)
    except Exception as exc:
        print(f"No se pudo descargar la voz: {exc}", file=sys.stderr)
        return 1

    piper = Path(sys.executable).with_name("piper")
    if not piper.exists():
        print("Falta el binario piper. Instala con: uv pip install piper-tts", file=sys.stderr)
        return 1
    backend = args.backend or cfg.voice.stt_backend
    print(f"Cargando {backend} (puede descargar el modelo la primera vez)...")
    try:
        model = SpeechRecognizer(backend, cfg.voice)
    except Exception as exc:
        print(f"No se pudo cargar {backend}: {exc}", file=sys.stderr)
        return 1
    phrase = "Hola, esta es una prueba de voz de OpenAssistant."
    with tempfile.TemporaryDirectory(prefix="openassistant-voice-") as directory:
        wav_path = Path(directory) / "test.wav"
        result = subprocess.run(
            [str(piper), "-m", str(onnx), "-f", str(wav_path)],
            input=phrase.encode(),
            capture_output=True,
            timeout=120,
        )
        if result.returncode != 0:
            print(f"Piper falló: {result.stderr.decode(errors='replace')[:500]}", file=sys.stderr)
            return 1
        transcript = model.transcribe(wav_path)
    if not transcript:
        print(f"{backend} devolvió una transcripción vacía.", file=sys.stderr)
        return 1
    print(f"Idioma: {cfg.voice.stt_language}")
    print(f"Transcripción de la prueba: {transcript}")
    print("Voz y STT listos.")
    return 0


def update_agent_frontmatter(text: str, model: str, steps: int) -> str:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError("el agente no empieza con frontmatter ---")
    end_index = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if end_index is None:
        raise ValueError("no encontré el cierre del frontmatter")
    front = lines[1:end_index]
    found_model = False
    found_steps = False
    updated: list[str] = []
    for line in front:
        if re.match(r"^model:", line):
            updated.append(f"model: {model}\n")
            found_model = True
        elif re.match(r"^steps:", line):
            updated.append(f"steps: {steps}\n")
            found_steps = True
        else:
            updated.append(line)
    if not found_model:
        updated.append(f"model: {model}\n")
    if not found_steps:
        updated.append(f"steps: {steps}\n")
    lines[1:end_index] = updated
    return "".join(lines)


def cmd_scripts(args: argparse.Namespace) -> int:
    registry = Registry()
    if args.action == "list":
        print(json.dumps(dict(registry.inventory()), indent=2))
    elif args.action == "propose":
        print(json.dumps(registry.propose(json.loads(Path(args.path).read_text()))))
    elif args.action == "approve":
        registry.activate(args.name, args.version)
    else:
        registry.suspend(args.name)
    return 0


def cmd_metrics(args: argparse.Namespace) -> int:
    print(json.dumps(report(MemoryStore(), args.days), indent=2, ensure_ascii=False))
    return 0


def cmd_observations(_: argparse.Namespace) -> int:
    print(json.dumps(MemoryStore().observations(), indent=2, ensure_ascii=False))
    return 0


def cmd_learning(args: argparse.Namespace) -> int:
    api("POST", "/learning", {"key": args.key, "value": args.value})
    return 0


def cmd_memory(args: argparse.Namespace) -> int:
    cfg = load_config()
    store = MemoryStore(max_entries=cfg.memory.max_entries)
    command = args.memory_command
    if command == "path":
        print(store.path)
        return 0
    if command == "find":
        query = " ".join(args.query).strip()
        items = store.search(query, limit=args.limit, kind=args.kind)
        if args.json:
            print(json.dumps([asdict(item) for item in items], ensure_ascii=False, indent=2))
        else:
            for item in items:
                print(f"{item.kind}\t{item.value}\t{item.label}")
        return 0
    if command == "add":
        metadata = {}
        if args.script:
            if args.kind not in {"preference", "alias"} or args.script not in Registry().available():
                raise ValueError("Usa --script con una preferencia o alias y un procedimiento activo")
            metadata["script"] = args.script
            if args.kind == "preference" and args.value.casefold() in {"musica", "música"}:
                metadata["intent"] = "music"
        elif args.kind == "alias":
            raise ValueError("Para guardar un alias, indica --script")
        item = store.add(args.kind, args.value, label=args.label, source="manual", metadata=metadata)
        print(json.dumps(asdict(item), ensure_ascii=False))
        return 0
    if command == "list":
        for item in store.list(args.kind):
            print(f"{item.kind}\t{item.value}\t{item.label}")
        return 0
    if command == "forget":
        removed = store.forget(args.identifier)
        print(f"Eliminados: {removed}")
        return 0 if removed else 1
    if command == "clear":
        if not args.yes:
            print("Usa `openassistant memory clear --yes` para borrar toda la memoria.", file=sys.stderr)
            return 2
        store.clear()
        print("Memoria borrada.")
        return 0
    return 2


def cmd_ideas(args: argparse.Namespace) -> int:
    store = IdeaStore()
    command = args.ideas_command
    if command == "path":
        print(store.path)
        return 0
    if command == "add":
        idea = store.add(" ".join(args.text))
        print(f"Anotada: {idea.text} ({idea.created.isoformat()})")
        return 0
    if command == "list":
        ideas = store.list()
        if not ideas:
            print("Libreta vacía.")
            return 0
        for idea in ideas:
            print(f"{idea.created.isoformat()} — {idea.text}")
        return 0
    return 2


def cmd_notes(args: argparse.Namespace) -> int:
    cfg = load_config()
    store = NotesStore()
    command = args.notes_command
    if command == "path":
        print(store.path)
        return 0
    if command == "add":
        task = store.add_task(" ".join(args.text))
        print(f"Anotada: {task.text} ({task.created.isoformat()})")
        return 0
    if command == "note":
        note = store.add_note(" ".join(args.text))
        print(f"Nota guardada: {note.text} ({note.created.isoformat()})")
        return 0
    if command in {"done", "delete"}:
        query = " ".join(args.query)
        try:
            task = store.complete_task(query) if command == "done" else store.delete_task(query)
        except TaskNotFound as exc:
            print(str(exc), file=sys.stderr)
            return 1
        except AmbiguousTask as exc:
            print(str(exc), file=sys.stderr)
            for task in exc.matches:
                print(f"  - {task.created.isoformat()} — {task.text}", file=sys.stderr)
            return 2
        verb = "Tachada" if command == "done" else "Borrada"
        print(f"{verb}: {task.text}")
        return 0
    if command == "list":
        pending = store.pending()
        if not pending:
            print("Sin tareas pendientes.")
        else:
            print("Pendientes:")
            for task in pending:
                days = store.age_days(task)
                print(f"  - {task.created.isoformat()} — {task.text} (hace {days} días)")
        if store.notes:
            print("Notas:")
            for note in sorted(store.notes, key=lambda item: item.created, reverse=True):
                print(f"  - {note.created.isoformat()} — {note.text}")
        if args.all:
            done = store.done()
            if done:
                print("Hechas:")
                for task in done:
                    print(f"  - {task.created.isoformat()} — {task.text}")
        return 0
    if command == "stale":
        days = args.days if args.days is not None else cfg.notes.stale_days
        stale = store.stale_tasks(days)
        if args.json:
            print(json.dumps(
                [
                    {
                        "text": task.text,
                        "created": task.created.isoformat(),
                        "age_days": store.age_days(task),
                    }
                    for task in stale
                ],
                ensure_ascii=False,
                indent=2,
            ))
            return 0
        if not stale:
            print(f"Sin tareas de más de {days} días.")
            return 0
        for task in stale:
            print(f"{task.created.isoformat()}	{store.age_days(task)} días	{task.text}")
        return 0
    return 2


def cmd_render_agent(_: argparse.Namespace) -> int:
    cfg = load_config()
    if not AGENT_PATH.exists():
        print(f"No existe {AGENT_PATH}; ejecuta el instalador primero.", file=sys.stderr)
        return 1
    if cfg.assistant.steps < 1:
        print("assistant.steps debe ser un entero positivo.", file=sys.stderr)
        return 2
    text = AGENT_PATH.read_text()
    updated = update_agent_frontmatter(text, cfg.assistant.model, cfg.assistant.steps)
    AGENT_PATH.write_text(updated)
    print(f"Agente actualizado: model={cfg.assistant.model}, steps={cfg.assistant.steps}")
    return 0


def _binds_cli_command() -> str:
    """Ruta al binario para los binds de Hyprland.

    Hyprland no hereda el PATH del shell (no incluye ~/.local/bin), así que un
    comando pelado `openassistant` falla con "command not found". Preferimos la
    ruta estándar del instalador con $HOME (el shell de exec_cmd lo expande).
    """
    if (Path.home() / ".local" / "bin" / "openassistant").exists():
        return "$HOME/.local/bin/openassistant"
    found = shutil.which("openassistant")
    if found:
        return shlex.quote(str(Path(found)))
    return "$HOME/.local/bin/openassistant"


def cmd_render_binds(_: argparse.Namespace) -> int:
    cfg = load_config()
    cli = _binds_cli_command()
    def key(value: str) -> str:
        parts = []
        for part in value.split("+"):
            part = part.strip()
            if not part:
                continue
            if part == "|":
                part = "bar"
            parts.append(part)
        return " + ".join(parts)
    content = f"""-- Generado por openassistant. No editar a mano: usa `openassistant render-binds`.
hl.bind("{key(cfg.hotkeys.screen)}", hl.dsp.exec_cmd("{cli} toggle-screen"))
hl.bind("{key(cfg.hotkeys.panel)}", hl.dsp.exec_cmd("noctalia msg panel-toggle {PLUGIN_ID}:panel"))
hl.bind("{key(cfg.hotkeys.mic)}", hl.dsp.exec_cmd("{cli} toggle-mic"))
hl.bind("{key(cfg.hotkeys.voice)}", hl.dsp.exec_cmd("{cli} toggle-voice"))
hl.bind("{key(cfg.hotkeys.reset)}", hl.dsp.exec_cmd("{cli} reset"))
hl.bind("{key(cfg.hotkeys.interrupt)}", hl.dsp.exec_cmd("{cli} interrupt"))
hl.bind("{key(cfg.hotkeys.ptt)}", hl.dsp.exec_cmd("{cli} ptt-start"))
hl.bind("{key(cfg.hotkeys.ptt)}", hl.dsp.exec_cmd("{cli} ptt-stop"), {{ release = true }})
"""
    BINDS_PATH.parent.mkdir(parents=True, exist_ok=True)
    BINDS_PATH.write_text(content)
    print(f"Escrito {BINDS_PATH}")
    return 0


def _check(label: str, ok: bool, detail: str = "", warn: bool = False) -> bool:
    mark = "OK  " if ok else ("WARN" if warn else "FAIL")
    print(f"[{mark}] {label}" + (f": {detail}" if detail else ""))
    return ok or warn


def _cmd_ok(*args: str) -> bool:
    return shutil.which(args[0]) is not None


def _run(args: list[str], timeout: float = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def cmd_doctor(_: argparse.Namespace) -> int:
    print("OpenAssistant doctor\n")
    failures = 0
    warnings = 0

    def fail() -> None:
        nonlocal failures
        failures += 1

    def warn() -> None:
        nonlocal warnings
        warnings += 1

    os_release = Path("/etc/os-release").read_text(errors="replace") if Path("/etc/os-release").exists() else ""
    if "CachyOS" in os_release or "cachyos" in os_release:
        _check("CachyOS", True)
    else:
        _check("CachyOS", False, "no detectado", warn=True)
        warn()

    if shutil.which("hyprctl"):
        result = _run(["hyprctl", "version"])
        _check("Hyprland", result.returncode == 0, (result.stdout.splitlines() or [""])[0])
        if result.returncode != 0:
            fail()
    else:
        _check("Hyprland", False, "hyprctl no está en PATH")
        fail()

    if shutil.which("noctalia"):
        result = _run(["noctalia", "--version"])
        _check("Noctalia", result.returncode == 0, (result.stdout or result.stderr).strip())
        if result.returncode != 0:
            fail()
    else:
        _check("Noctalia", False, "noctalia no está en PATH")
        fail()

    opencode_bin = shutil.which("opencode") or str(Path.home() / ".opencode" / "bin" / "opencode")
    if Path(opencode_bin).exists():
        result = _run([opencode_bin, "--version"])
        _check("OpenCode", result.returncode == 0, (result.stdout or "").strip())
        if result.returncode != 0:
            fail()
    else:
        _check("OpenCode", False, "opencode no está en PATH ni en ~/.opencode/bin")
        fail()

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as driver:
            firefox = os.access(driver.firefox.executable_path, os.X_OK)
    except Exception:
        firefox = False
    _check("Firefox de Playwright", firefox, "" if firefox else "ejecuta python -m playwright install firefox en el venv", warn=True)
    if not firefox:
        warn()

    state = {}
    try:
        info = bridge_info()
        health = api("GET", "/health")
        state = api("GET", "/state").get("data", {})
        _check("Daemon", bool(health.get("ok")), str(info.get("url", "")))
    except Exception as exc:
        _check("Daemon", False, str(exc))
        fail()

    if AGENT_PATH.exists():
        agent = AGENT_PATH.read_text(errors="replace")
        _check("Agente OpenCode", True, str(AGENT_PATH))
        step_match = re.search(r"(?m)^steps:\s*(\d+)\s*$", agent)
        try:
            expected = load_config().assistant
            expected_steps = expected.steps
            if f"model: {expected.model}" not in agent.splitlines():
                _check(
                    "Modelo del agente",
                    False,
                    "difiere de la configuración; ejecuta openassistant render-agent",
                    warn=True,
                )
                warn()
        except Exception:
            expected_steps = None
        if step_match and expected_steps is not None and int(step_match.group(1)) != expected_steps:
            _check(
                "Pasos del agente",
                False,
                f"agente={step_match.group(1)}, config={expected_steps} (ejecuta `openassistant render-agent`)",
                warn=True,
            )
            warn()
        else:
            _check("Pasos del agente", True, step_match.group(1) if step_match else "sin definir")
    else:
        _check("Agente OpenCode", False, str(AGENT_PATH))
        fail()

    for binary, required in (("grim", True), ("parec", True), ("notify-send", False)):
        if shutil.which(binary):
            _check(f"Binario {binary}", True)
        else:
            _check(f"Binario {binary}", False, "no instalado", warn=not required)
            if required:
                fail()
            else:
                warn()

    try:
        cfg_for_paths = load_config()
        tts_voice = cfg_for_paths.voice.tts_voice
    except Exception:
        tts_voice = "es_ES-davefx-medium"
    piper_bin = Path(sys.executable).with_name("piper")
    if piper_bin.exists():
        _check("Piper", True, str(piper_bin))
    else:
        _check("Piper", False, "no instalado en el venv", warn=True)
        warn()
    if importlib.util.find_spec("faster_whisper") is not None:
        _check("faster-whisper", True)
    else:
        _check("faster-whisper", False, "no instalado en el venv", warn=True)
        warn()
    piper_model = Path.home() / ".local" / "share" / "openassistant" / "models" / "piper" / f"{tts_voice}.onnx"
    if piper_model.exists():
        _check("Modelo Piper", True, str(piper_model))
    else:
        _check("Modelo Piper", False, str(piper_model), warn=True)
        warn()
    if shutil.which("pw-play"):
        _check("Reproductor de voz", True, shutil.which("pw-play") or "")
    else:
        _check("Reproductor de voz", False, "falta pw-play", warn=True)
        warn()

    if PLUGIN_DIR.joinpath("plugin.toml").exists():
        _check("Plugin Noctalia", True, str(PLUGIN_DIR))
    else:
        _check("Plugin Noctalia", False, str(PLUGIN_DIR))
        fail()

    if shutil.which("noctalia"):
        result = _run(["noctalia", "msg", "plugins", "list"])
        line = next((ln for ln in result.stdout.splitlines() if PLUGIN_ID in ln), "")
        if line:
            enabled = "disabled" not in line
            _check("Plugin habilitado", enabled, line.strip())
            if not enabled:
                fail()
        else:
            _check("Plugin habilitado", False, "no aparece en `noctalia msg plugins list`", warn=True)
            warn()

    if BINDS_PATH.exists():
        _check("Binds Hyprland", True, str(BINDS_PATH))
    else:
        _check("Binds Hyprland", False, str(BINDS_PATH))
        fail()

    if HYPRLAND_LUA.exists() and 'config.openassistant' in HYPRLAND_LUA.read_text(errors="replace"):
        _check("Require de Hyprland", True, str(HYPRLAND_LUA))
    else:
        _check("Require de Hyprland", False, "falta require(\"config.openassistant\")", warn=True)
        warn()

    if CONFIG_PATH.exists():
        _check("Configuración", True, str(CONFIG_PATH))
    else:
        _check("Configuración", False, str(CONFIG_PATH))
        fail()

    try:
        cfg = load_config()
        if cfg.voice.enabled:
            tiny_installed = importlib.util.find_spec("tinyasr_kit") is not None
            if tiny_installed:
                _check("TinyASR experimental", True, "tinyasr-kit")
            elif cfg.voice.stt_backend == "tinyasr":
                _check("TinyASR experimental", False, "falta tinyasr-kit en el venv", warn=True)
                warn()
            else:
                print("TinyASR experimental: opcional, sin instalar.")
            active = state.get("stt_backend") or "no disponible"
            print(f"Transcripción: configurado={cfg.voice.stt_backend}, activo={active}")
            if state.get("stt_error"):
                _check("Transcripción", False, state["stt_error"], warn=True)
                warn()
        if shutil.which("pactl"):
            result = _run(["pactl", "list", "short", "sources"])
            sources = result.stdout
            if cfg.voice.mic_node:
                if cfg.voice.mic_node in sources:
                    _check("Micrófono configurado", True, cfg.voice.mic_node)
                else:
                    _check("Micrófono configurado", False, f"no aparece {cfg.voice.mic_node}", warn=True)
                    warn()
            else:
                default = _run(["pactl", "get-default-source"]).stdout.strip()
                if default and default in sources:
                    _check("Micrófono por defecto", True, default)
                else:
                    _check("Micrófono por defecto", False, "no hay source por defecto", warn=True)
                    warn()
    except Exception as exc:
        _check("Configuración válida", False, str(exc))
        fail()

    print(f"\nResultado: {failures} fallo(s), {warnings} advertencia(s).")
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openassistant", description="OpenAssistant para CachyOS + Hyprland")
    parser.add_argument("--version", action="version", version=f"openassistant {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", help="Muestra el estado del daemon")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("ask", help="Envía una consulta de texto")
    p.add_argument("text", nargs="+")
    p.add_argument("--wait", action="store_true", help="Espera y muestra la respuesta")
    p.add_argument("--long", action="store_true", help="Permite una respuesta larga")
    p.add_argument("--timeout", type=float, default=180)
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("toggle-screen", help="Activa/desactiva la captura de pantalla")
    p.set_defaults(func=lambda _: cmd_toggle("screen"))

    p = sub.add_parser("toggle-mic", help="Activa/desactiva el micrófono")
    p.set_defaults(func=lambda _: cmd_toggle("mic"))

    p = sub.add_parser("toggle-voice", help="Activa/desactiva las respuestas habladas")
    p.set_defaults(func=lambda _: cmd_toggle("voice"))

    p = sub.add_parser("toggle-ptt", help="Activa/desactiva el modo push-to-talk")
    p.set_defaults(func=cmd_toggle_ptt)

    p = sub.add_parser("ptt-start", help="Inicia la captura push-to-talk")
    p.set_defaults(func=cmd_ptt_start)

    p = sub.add_parser("ptt-stop", help="Detiene la captura push-to-talk y envía el audio")
    p.set_defaults(func=cmd_ptt_stop)

    p = sub.add_parser("reset", help="Reinicia el agente y borra el contexto")
    p.set_defaults(func=cmd_reset)

    p = sub.add_parser("interrupt", help="Interrumpe la consulta actual")
    p.set_defaults(func=cmd_interrupt)

    p = sub.add_parser("speak", help="Hace hablar al asistente (prueba de TTS)")
    p.add_argument("text", nargs="+")
    p.set_defaults(func=cmd_speak)

    p = sub.add_parser("setup-voice", help="Descarga y prueba los modelos de voz")
    p.add_argument("--voice", default=None, help="Nombre de voz Piper (ej. es_ES-davefx-medium)")
    p.add_argument("--backend", choices=STT_BACKENDS, help="Prueba este motor sin cambiar la preferencia")
    p.set_defaults(func=cmd_setup_voice)

    p = sub.add_parser("metrics", help="Informe local por modelo y procedimiento")
    p.add_argument("--days", type=int, default=7)
    p.set_defaults(func=cmd_metrics)
    p = sub.add_parser("observations", help="Diagnóstico local de tareas fallidas o detenidas")
    p.set_defaults(func=cmd_observations)
    p = sub.add_parser("learning", help="Cambiar modo o modelos auxiliares")
    p.add_argument("key", choices=["mode", "model", "supervisor", "supervisor_mode"])
    p.add_argument("value")
    p.set_defaults(func=cmd_learning)
    p = sub.add_parser("scripts", help="Revisar y activar procedimientos privados")
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    actions.add_parser("propose").add_argument("path")
    m = actions.add_parser("approve")
    m.add_argument("name")
    m.add_argument("version", type=int)
    actions.add_parser("suspend").add_argument("name")
    p.set_defaults(func=cmd_scripts)

    p = sub.add_parser("memory", help="Gestiona la memoria de acciones y rutas")
    memory_sub = p.add_subparsers(dest="memory_command", required=True)
    m = memory_sub.add_parser("find", help="Busca en la memoria")
    m.add_argument("query", nargs="+")
    m.add_argument("--kind", choices=sorted(KINDS), default=None)
    m.add_argument("--limit", type=int, default=8)
    m.add_argument("--json", action="store_true")
    m = memory_sub.add_parser("add", help="Guarda una entrada")
    m.add_argument("kind", choices=sorted(KINDS))
    m.add_argument("value")
    m.add_argument("--script", help="Vincula un alias o una preferencia al ID de un procedimiento")
    m.add_argument("--label", default="")
    m = memory_sub.add_parser("list", help="Lista la memoria")
    m.add_argument("--kind", choices=sorted(KINDS), default=None)
    m = memory_sub.add_parser("forget", help="Borra una entrada o coincidencia")
    m.add_argument("identifier")
    m = memory_sub.add_parser("clear", help="Borra toda la memoria")
    m.add_argument("--yes", action="store_true")
    m = memory_sub.add_parser("path", help="Muestra el archivo de memoria")
    p.set_defaults(func=cmd_memory)

    p = sub.add_parser("notes", help="Gestiona tareas y notas personales")
    notes_sub = p.add_subparsers(dest="notes_command", required=True)
    n = notes_sub.add_parser("add", help="Anota una tarea pendiente")
    n.add_argument("text", nargs="+")
    n = notes_sub.add_parser("note", help="Guarda una nota libre")
    n.add_argument("text", nargs="+")
    n = notes_sub.add_parser("done", help="Marca una tarea como hecha")
    n.add_argument("query", nargs="+")
    n = notes_sub.add_parser("delete", help="Borra una tarea pendiente")
    n.add_argument("query", nargs="+")
    n = notes_sub.add_parser("list", help="Lista tareas y notas")
    n.add_argument("--all", action="store_true", help="Incluye las tareas hechas")
    n = notes_sub.add_parser("stale", help="Muestra tareas antiguas")
    n.add_argument("--days", type=int, default=None)
    n.add_argument("--json", action="store_true")
    n = notes_sub.add_parser("path", help="Muestra el documento de notas")
    p.set_defaults(func=cmd_notes)

    p = sub.add_parser("ideas", help="Gestiona la libreta personal de ideas")
    ideas_sub = p.add_subparsers(dest="ideas_command", required=True)
    n = ideas_sub.add_parser("add", help="Anota una idea libre")
    n.add_argument("text", nargs="+")
    n = ideas_sub.add_parser("list", help="Lista las ideas")
    n = ideas_sub.add_parser("path", help="Muestra el documento de ideas")
    p.set_defaults(func=cmd_ideas)

    p = sub.add_parser("render-agent", help="Aplica modelo y steps de la config al agente")
    p.set_defaults(func=cmd_render_agent)

    p = sub.add_parser("render-binds", help="Genera los binds de Hyprland desde la config")
    p.set_defaults(func=cmd_render_binds)

    p = sub.add_parser("doctor", help="Comprueba la instalación")
    p.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"openassistant: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
