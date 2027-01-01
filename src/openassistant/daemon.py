from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import shlex
import signal
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from aiohttp import web

from .config import (
    CONFIG_PATH,
    Config,
    RUNTIME_DIR,
    STT_BACKENDS,
    ensure_dirs,
    load_config,
    write_model_config,
    write_voice_push_to_talk,
    write_voice_stt_backend,
    write_learning,
    write_task_permissions,
    write_task_limit,
)
from .history import build_history
from .learning import environment, learning_command
from .memory import MemoryStore
from .turns import Turn, show_panel
from .workflows import Registry
from .model_prefs import ModelPreferences
from .models import (
    build_model_choices,
    build_model_groups,
    fallback_model_name,
    find_model_index,
    model_config_value,
    model_key,
)
from .notes import NotesStore, Task
from .opencode import OpenCodeClient, OpenCodeError, launch_provider_login
from .past_sessions import archive_session
from .screenshot import capture_for_turn, capture_screen, cleanup_screenshots
from .state import EventBus, State
from .voice import VoiceEngine, _strip_accents

LOG = logging.getLogger("openassistant")

_THINK_CLOSE_RE = re.compile(r"</(?:think|thinking|reasoning)\s*>", re.I)
_STEP_LIMIT_RE = re.compile(r"(?:CRITICAL\s*[-–—:]?\s*)?MAXIMUM\s+STEPS\s+REACHED", re.I)
_STEP_LIMIT_LINE_RE = re.compile(
    r"(?im)^.*(?:CRITICAL\s*[-–—:]?\s*)?MAXIMUM\s+STEPS\s+REACHED.*$"
)
STEP_LIMIT_MESSAGE = (
    "No pude completar la tarea dentro del límite de pasos. "
    "Me detuve y limpiaré los procesos temporales."
)


def sanitize_final_text(text: str) -> str:
    """Quita razonamiento filtrado y avisos del límite de pasos de la respuesta."""
    raw = str(text or "")
    closes = list(_THINK_CLOSE_RE.finditer(raw))
    if closes:
        raw = raw[closes[-1].end():]
    had_limit = bool(_STEP_LIMIT_RE.search(raw))
    raw = _STEP_LIMIT_LINE_RE.sub("", raw).strip()
    if not raw and had_limit:
        return STEP_LIMIT_MESSAGE
    return raw


def shorten(text: str, max_lines: int, max_chars: int, allow_long: bool = False) -> tuple[str, str, bool]:
    full = text.strip()
    if allow_long:
        return full, full, False
    lines = [line.strip() for line in full.splitlines() if line.strip()]
    short = "\n".join(lines[:max_lines]) if lines else ""
    truncated = len(lines) > max_lines
    if len(short) > max_chars:
        short = short[:max_chars].rstrip() + "…"
        truncated = True
    elif truncated:
        short = short.rstrip() + "…"
    return short, full, truncated


_SENSITIVE_NAME_RE = re.compile(
    r"(^\.|secret|secreto|token|password|contrase|passwd|credential|credencial|id_rsa|id_ed25519|api[_-]?key)",
    re.I,
)
_GENERIC_DIRS = {
    "home", "tmp", "var", "usr", "etc", "opt", "mnt", "media", "run", "srv", "root",
    "documentos", "documents", "descargas", "downloads", "escritorio", "desktop",
    "proyectos", "projects", "repos", "src", "app", "apps", "code", "config",
    "configuracion", "configuración",
}


def _human_words(value: str) -> str:
    text = re.sub(r"[_.\-]+", " ", value)
    text = re.sub(r"(?<=[a-záéíóúñ])(?=[A-ZÁÉÍÓÚÑ])", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def _human_file_ref(path: str) -> str:
    """Nombre reconocible para voz, sin revelar la ruta completa."""
    candidate = Path(path).expanduser()
    name = candidate.name
    if not name or _SENSITIVE_NAME_RE.search(name):
        return "un archivo"
    label = _human_words(candidate.stem or candidate.name) or "archivo"
    parent_name = candidate.parent.name
    if (
        candidate.parent == Path.home()
        or parent_name.lower() in _GENERIC_DIRS
        or _SENSITIVE_NAME_RE.search(parent_name)
    ):
        return f"el archivo {label}"
    parent = _human_words(parent_name)
    if not parent:
        return f"el archivo {label}"
    connector = "del" if not parent.endswith("a") else "de la"
    return f"el archivo {label} {connector} {parent}"


def _file_ref(resources: list[str]) -> str:
    if not resources:
        return "un archivo"
    first = _human_file_ref(resources[0])
    remaining = len(resources) - 1
    if remaining <= 0:
        return first
    if remaining == 1:
        return f"{first} y un archivo más"
    return f"{first} y {remaining} archivos más"


_YES_WORDS = {
    "si", "claro", "dale", "permiso", "adelante", "vale", "ok", "yes",
    "aprobar", "aprueba", "correcto",
}
_NO_WORDS = {
    "no", "nunca", "rechaza", "rechazar", "cancela", "cancelar", "nel",
    "stop", "negativo",
}


def yes_no_answer(
    text: str,
    extra_yes: set[str] | None = None,
    extra_no: set[str] | None = None,
) -> tuple[bool, bool]:
    normalized = _strip_accents(text.lower())
    words = set(re.findall(r"[a-z]+", normalized))
    yes = bool(words & (_YES_WORDS | (extra_yes or set())))
    no = bool(words & (_NO_WORDS | (extra_no or set())))
    return yes, no


def describe_permission(data: dict[str, Any]) -> str:
    """Frase humana para voz; nunca lee rutas completas ni comandos."""
    action = str(data.get("action") or "")
    resources = [str(item) for item in (data.get("resources") or [])]
    if action == "edit":
        return f"editar {_file_ref(resources)}"
    if action == "read":
        return f"leer {_file_ref(resources)}"
    if action == "webfetch":
        return "consultar una página web"
    if action == "websearch":
        return "buscar en internet"
    if action != "shell":
        return "realizar una acción"
    command = resources[0] if resources else ""
    lowered = command.lower()
    if "openassistant-launch" in lowered:
        return "abrir una aplicación"
    open_re = re.compile(
        r"\b(xdg-open|gio\s+open|handlr|mimeopen|nautilus|dolphin|thunar|pcmanfm|nemo|code|codium|open)\b"
    )
    if open_re.search(lowered):
        try:
            parts = shlex.split(command)
        except ValueError:
            parts = command.split()
        for token in parts[1:]:
            if token.startswith("-") or "://" in token:
                continue
            path = Path(token).expanduser()
            try:
                if path.is_dir():
                    return "abrir una carpeta"
                if path.exists():
                    return "abrir un archivo"
            except OSError:
                continue
        return "abrir un archivo o carpeta"
    if re.search(r"\brm\b", lowered):
        return "borrar un archivo o carpeta"
    if re.search(r"\b(mv|cp)\b", lowered):
        return "mover o copiar archivos"
    if re.search(r"\bmkdir\b", lowered):
        return "crear una carpeta"
    if re.search(r"\b(pacman|yay|paru|systemctl|systemd)\b", lowered):
        return "cambiar la configuración del sistema"
    return "ejecutar un comando"


def permission_question(data: dict[str, Any]) -> str:
    return f"¿Puedo {describe_permission(data)}?"


class Assistant:
    def __init__(self, cfg: Config, model_prefs: ModelPreferences | None = None) -> None:
        self.cfg = cfg
        self.model_prefs = model_prefs or ModelPreferences()
        self.model_prefs.load()
        self.state = State(
            screen_enabled=cfg.screen.enabled and cfg.screen.mode != "off",
            mic_enabled=False,
            stt_preference=cfg.voice.stt_backend,
            ptt_enabled=bool(cfg.voice.push_to_talk),
            model=cfg.assistant.model,
            model_name=fallback_model_name(cfg.assistant.model),
            learning_mode=cfg.learning.mode,
            learning_model=cfg.learning.model,
            supervisor_model=cfg.learning.supervisor,
            supervisor_mode=cfg.learning.supervisor_mode,
            task_permissions=cfg.security.task_permissions,
            max_actions=cfg.assistant.max_actions,
            task_timeout_s=cfg.assistant.task_timeout_s,
        )
        self.bus = EventBus()
        self.client = OpenCodeClient(
            cfg.model,
            cfg.assistant.agent,
            cfg.workdir,
            cfg.assistant.session_title,
            on_session_reset=self._archive_session,
        )
        self._archived_sessions: set[str] = set()
        self.queue: asyncio.Queue[tuple[str, bool]] = asyncio.Queue(maxsize=cfg.assistant.queue_size)
        self._worker: asyncio.Task[None] | None = None
        self._events: asyncio.Task[None] | None = None
        self._turn_allow_long = False
        self._turn_screenshot: Path | None = None
        self._streaming_message: str = ""
        self._pending_permission: dict[str, Any] | None = None
        self._permission_queue: dict[str, dict] = {}
        self._answering_permissions: set[str] = set()
        self._dictations: dict[asyncio.Task, str] = {}
        self._last_reject = False
        self._stopping = False
        self._mic_paused_by_work = False
        self._mic_active_for_permission = False
        self._ptt_held = False
        self._ptt_lock = asyncio.Lock()
        # Evita dejar el micrófono abierto si un toque rápido procesa el stop
        # antes que el start en el daemon.
        self._ptt_orphan_stop_at = 0.0
        self._prompt_tasks: set[asyncio.Task[None]] = set()
        self._config_mtime = self._read_config_mtime()
        self.voice: VoiceEngine | None = None
        self._stt_task: asyncio.Task[None] | None = None
        self.memory = MemoryStore(max_entries=cfg.memory.max_entries)
        self.registry = Registry()
        self._environment = {}
        self.turn: Turn | None = None
        self._running = None
        self._learners = set()
        self._learning_lock = asyncio.Lock()
        self._previous_result = None
        self._clarification = None
        self.notes = NotesStore()
        self._pending_stale: list[Task] = []
        self._held_prompt: tuple[str, bool] | None = None
        self._stale_checked_session = ""

    @staticmethod
    def _read_config_mtime() -> float:
        try:
            return CONFIG_PATH.stat().st_mtime
        except OSError:
            return 0.0

    async def _reload_config_if_needed(self, during_turn: bool = False) -> None:
        """Aplica cambios de config.toml sin reiniciar el servicio.

        El modelo de una sesión de OpenCode no se puede cambiar en caliente, así
        que si cambia se recrea la sesión (se pierde el contexto, como Alt+B).
        `during_turn` lo usa el worker: no puede llamar a reset_session porque se
        cancelaría a sí mismo.
        """
        mtime = self._read_config_mtime()
        if mtime <= 0 or mtime == self._config_mtime:
            return
        if not during_turn and (self.state.busy or self.state.working):
            # Se aplicará en la siguiente consulta, cuando el turno actual acabe.
            return
        try:
            new_cfg = load_config()
            new_model = new_cfg.model
        except Exception as exc:
            LOG.exception("Configuración inválida; se mantiene la anterior")
            self.state.error = f"Configuración inválida: {exc}"
            self._publish_state()
            self._config_mtime = mtime
            return
        old_model = self.cfg.model
        self.cfg = new_cfg
        self.state.learning_mode = new_cfg.learning.mode
        self.state.learning_model = new_cfg.learning.model
        self.state.supervisor_model = new_cfg.learning.supervisor
        self.state.supervisor_mode = new_cfg.learning.supervisor_mode
        self.state.task_permissions = new_cfg.security.task_permissions
        self.state.max_actions = new_cfg.assistant.max_actions
        self.state.task_timeout_s = new_cfg.assistant.task_timeout_s
        self.memory.max_entries = new_cfg.memory.max_entries
        self.client.set_model(new_model)
        self.state.model = new_cfg.assistant.model
        self.state.model_name = fallback_model_name(new_cfg.assistant.model)
        self._config_mtime = mtime
        if new_model != old_model:
            LOG.info("Modelo cambiado a %s; reiniciando sesión", new_cfg.assistant.model)
            if during_turn:
                await self._recreate_session_for_model()
            else:
                await self.reset_session("Cambio de modelo en la configuración")
                self.state.error = "Modelo actualizado; contexto reiniciado."
                self._publish_state()
        else:
            LOG.info("Configuración recargada")


    async def _refresh_model_name(self) -> None:
        self.state.model_name = fallback_model_name(self.state.model)
        try:
            raw = await self.client.models(timeout=10)
        except Exception as exc:
            LOG.warning("No se pudieron consultar los modelos de OpenCode: %s", exc)
            return
        choices = build_model_choices(raw)
        provider, model_id, _variant = self.cfg.model
        index = find_model_index(choices, provider, model_id)
        if index >= 0:
            self.state.model_name = choices[index]["label"]

    async def conversation_history(self, limit: int = 100) -> dict[str, Any]:
        raw = await self.client.messages(limit=max(limit * 2, 100))
        messages = build_history(self.memory.history(self.client.session_id, raw), limit=limit)
        return {
            "session_id": self.client.session_id,
            "messages": messages,
            "count": len(messages),
        }

    async def list_models(self) -> dict[str, Any]:
        raw = await self.client.models()
        choices = build_model_choices(raw)
        prefs = self.model_prefs
        prefs.load()
        provider, model_id, config_variant = self.cfg.model
        current_key = model_key(provider, model_id)
        for choice in choices:
            variant = choice["variant"]
            preferred = prefs.variant_for(choice["model_key"])
            if preferred and preferred in choice["variants"]:
                variant = preferred
            if (
                choice["model_key"] == current_key
                and config_variant
                and config_variant in choice["variants"]
            ):
                variant = config_variant
            choice["variant"] = variant
            choice["key"] = model_config_value(choice["provider"], choice["id"], variant)
            choice["favorite"] = prefs.is_favorite(choice["model_key"])
            choice["current"] = choice["model_key"] == current_key
        index = find_model_index(choices, provider, model_id)
        name = (
            choices[index]["label"]
            if index >= 0
            else fallback_model_name(self.cfg.assistant.model)
        )
        if name and name != self.state.model_name:
            self.state.model_name = name
            self._publish_state()
        return {
            "models": choices,
            "groups": build_model_groups(choices, prefs.favorites, current_key=current_key),
            "current_index": index,
            "model_name": name,
            "favorites": list(prefs.favorites),
            "variant_preferences": dict(prefs.variants),
        }

    @staticmethod
    def _update_agent_file(model_value: str, steps: int) -> None:
        try:
            from .cli import AGENT_PATH, update_agent_frontmatter
        except Exception:
            LOG.exception("No se pudo cargar el actualizador del agente")
            return
        try:
            if not AGENT_PATH.exists():
                LOG.warning("No existe el agente instalado en %s", AGENT_PATH)
                return
            updated = update_agent_frontmatter(AGENT_PATH.read_text(), model_value, steps)
            AGENT_PATH.write_text(updated)
        except Exception:
            LOG.exception("No se pudo actualizar el modelo del agente instalado")

    async def select_model(
        self, provider: str, model_id: str, variant: str | None = None
    ) -> dict[str, Any]:
        if (
            self.state.busy
            or self.state.working
            or self.state.permission
            or self.state.question
            or self._pending_permission is not None
            or not self.queue.empty()
        ):
            raise RuntimeError("Espera a que termine la consulta actual antes de cambiar de modelo.")
        try:
            raw = await self.client.models()
        except Exception as exc:
            raise RuntimeError(f"No se pudieron consultar los modelos: {exc}") from exc
        choices = build_model_choices(raw)
        base = next(
            (
                item
                for item in choices
                if item["provider"] == provider and item["id"] == model_id
            ),
            None,
        )
        if base is None:
            raise ValueError("El modelo seleccionado ya no está disponible.")
        prefs = self.model_prefs
        prefs.load()
        variants = base["variants"]
        requested = str(variant).strip() if variant is not None else ""
        if requested:
            if requested not in variants:
                raise ValueError("La variante seleccionada no está disponible para este modelo.")
            chosen_variant: str | None = requested
        elif variants:
            preferred = prefs.variant_for(base["model_key"])
            chosen_variant = preferred if preferred in variants else base["variant"]
        else:
            chosen_variant = None
        choice = dict(base)
        choice["variant"] = chosen_variant
        choice["key"] = model_config_value(provider, model_id, chosen_variant)
        choice["favorite"] = prefs.is_favorite(base["model_key"])
        choice["current"] = True
        new_value = choice["key"]
        current_tuple = (provider, model_id, chosen_variant)
        if chosen_variant:
            prefs.set_variant(base["model_key"], chosen_variant)
            prefs.save()
        if (
            new_value == self.cfg.assistant.model
            and (self.client.provider_id, self.client.model_id, self.client.variant) == current_tuple
        ):
            self.state.model = new_value
            self.state.model_name = choice["label"]
            self._publish_state()
            return choice

        await asyncio.to_thread(write_model_config, new_value, CONFIG_PATH)
        new_cfg = await asyncio.to_thread(load_config)
        self.cfg = new_cfg
        self._config_mtime = self._read_config_mtime()
        self.client.set_model(new_cfg.model)
        self.state.model = new_cfg.assistant.model
        self.state.model_name = choice["label"]
        await asyncio.to_thread(self._update_agent_file, new_cfg.assistant.model, new_cfg.assistant.steps)
        await asyncio.to_thread(OpenCodeClient.reload_config)
        await self.reset_session("Cambio de modelo")
        if not self.state.error:
            self.state.answer = f"Modelo cambiado a {choice['label']}. Contexto reiniciado."
        self._publish_state()
        return choice

    async def set_model_variant(
        self, provider: str, model_id: str, variant: str
    ) -> dict[str, Any]:
        variant = str(variant or "").strip()
        if not variant:
            raise ValueError("variant is required")
        current_provider, current_id, _ = self.cfg.model
        if provider == current_provider and model_id == current_id:
            choice = await self.select_model(provider, model_id, variant)
            return {"applied": True, "model": choice}
        try:
            raw = await self.client.models()
        except Exception as exc:
            raise RuntimeError(f"No se pudieron consultar los modelos: {exc}") from exc
        choices = build_model_choices(raw)
        base = next(
            (
                item
                for item in choices
                if item["provider"] == provider and item["id"] == model_id
            ),
            None,
        )
        if base is None:
            raise ValueError("El modelo seleccionado ya no está disponible.")
        if variant not in base["variants"]:
            raise ValueError("La variante seleccionada no está disponible para este modelo.")
        prefs = self.model_prefs
        prefs.load()
        prefs.set_variant(base["model_key"], variant)
        prefs.save()
        return {
            "applied": False,
            "provider": provider,
            "id": model_id,
            "variant": variant,
            "key": model_config_value(provider, model_id, variant),
        }

    def set_favorite(self, provider: str, model_id: str, favorite: bool) -> list[str]:
        prefs = self.model_prefs
        prefs.load()
        prefs.set_favorite(model_key(provider, model_id), favorite)
        prefs.save()
        return list(prefs.favorites)


    async def start(self) -> None:
        self._environment = await asyncio.to_thread(environment)
        await self.client.start()
        self.state.session_id = self.client.session_id
        self.state.opencode_online = True
        await self._refresh_model_name()
        await self._reject_stale_permissions()
        if self.cfg.voice.enabled:
            self.voice = VoiceEngine(self.cfg, self._on_transcript, self._on_tts, self._on_stt_fallback)
            await self.voice.start()
            self.state.stt_backend = self.voice.stt_backend
            self.state.voice_online = self.voice.available
            if self.voice.available:
                if self.state.ptt_enabled:
                    await self.voice.set_mic(False)
                    self.state.mic_enabled = False
                else:
                    await self.voice.set_mic(True)
                    self.state.mic_enabled = True
            else:
                LOG.warning("Voz no disponible: %s", self.voice.reason)
        self._publish_state()
        self._worker = asyncio.create_task(self._run_worker(), name="openassistant-worker")
        self._events = asyncio.create_task(self._run_events(), name="openassistant-events")
        LOG.info("OpenCode session: %s", self.client.session_id)

    async def stop(self) -> None:
        self._stopping = True
        for task in self._learners:
            task.cancel()
        await asyncio.gather(*self._learners, return_exceptions=True)
        if self._stt_task is not None:
            self._stt_task.cancel()
            await asyncio.gather(self._stt_task, return_exceptions=True)
        # Primero cortamos el micrófono: es el proceso hijo que no debe quedar
        # vivo si systemd termina el daemon.
        if self.voice is not None:
            LOG.info("Cerrando micrófono...")
            try:
                await asyncio.wait_for(self.voice.close(), timeout=4)
            except (asyncio.TimeoutError, Exception):
                LOG.warning("No se pudo cerrar la voz a tiempo")
        for task in list(self._prompt_tasks):
            task.cancel()
        if self.turn and self.turn.finished and not self.turn.finished.done():
            try:
                await asyncio.wait_for(self.executor.interrupt(), 2)
            except Exception:
                LOG.warning("OpenCode no confirmó la interrupción al cerrar")
        for task in (self._worker, self._events):
            if task is not None:
                task.cancel()
        for task in (self._worker, self._events):
            if task is not None:
                try:
                    await asyncio.wait_for(task, timeout=10)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
        try:
            await asyncio.wait_for(self.client.close(), timeout=3)
        except (asyncio.TimeoutError, Exception):
            LOG.warning("No se pudo cerrar el cliente OpenCode a tiempo")
        cleanup_screenshots(self.cfg)
        LOG.info("OpenAssistant detenido")

    def _publish_state(self) -> None:
        self.state.working = bool(
            self.state.busy or self.state.tts_active or self.state.queue_length > 0
        )
        self.state.touch()
        asyncio.create_task(self.bus.publish("state", self.state.snapshot()))

    async def _pause_mic_for_work(self) -> None:
        if self.state.ptt_enabled:
            return
        if self._mic_paused_by_work:
            return
        if self.voice is None or not self.voice.available or not self.state.mic_enabled:
            return
        self._mic_paused_by_work = True
        await self.voice.set_mic(False)
        self.state.mic_enabled = False
        self._publish_state()

    async def _resume_mic_if_idle(self) -> None:
        if self._stopping or not self._mic_paused_by_work or self.state.working:
            return
        self._mic_paused_by_work = False
        if self.state.ptt_enabled:
            return
        if self.voice is not None and self.voice.available:
            enabled = await self.voice.set_mic(True)
            self.state.mic_enabled = enabled
        self._publish_state()

    async def _enable_mic_for_permission(self) -> None:
        if self.state.ptt_enabled:
            return
        if not self._mic_paused_by_work or self._mic_active_for_permission:
            return
        if self.voice is None or not self.voice.available:
            return
        enabled = await self.voice.set_mic(True)
        self._mic_active_for_permission = enabled
        if enabled:
            self.state.mic_enabled = True
        self._publish_state()

    async def _disable_mic_for_permission(self) -> None:
        if not self._mic_active_for_permission:
            return
        self._mic_active_for_permission = False
        if self.voice is not None and self.voice.available:
            await self.voice.set_mic(False)
        self.state.mic_enabled = False
        self._publish_state()

    def set_learning(self, key, value):
        if (
            key == "mode"
            and value != "off"
            and not (self.cfg.memory.enabled and self.cfg.memory.auto_save)
        ):
            raise ValueError("Activa memory.enabled y memory.auto_save para aprender")
        write_learning(key, value, CONFIG_PATH)
        if key == "mode" and value == "off" and self._clarification:
            self._clarification = (self._clarification[0], False)
        setattr(self.cfg.learning, key, value)
        setattr(
            self.state,
            {"mode": "learning_mode", "model": "learning_model", "supervisor": "supervisor_model",
             "supervisor_mode": "supervisor_mode"}[key],
            value,
        )
        self._publish_state()

    async def ask(self, text: str, allow_long: bool = False) -> None:
        text = text.strip()
        if not text:
            raise ValueError("empty prompt")
        if self.state.stall:
            raise RuntimeError("Resuelve el atasco en el panel")
        if self._pending_stale:
            raise RuntimeError("Responde la pregunta en el panel")
        if self._pending_permission is not None:
            raise RuntimeError("Hay un permiso pendiente; respóndelo antes de enviar otra consulta.")
        if mode := learning_command(text):
            self.set_learning("mode", mode)
            self.state.last_query = text
            self.state.answer = (
                "Aprendizaje: "
                + {"once": "próxima tarea", "off": "desactivado", "continuous": "continuo"}[mode]
                + "."
            )
            self.state.full_answer = self.state.answer
            self._publish_state()
            return
        if await self._maybe_hold_for_stale(text, allow_long):
            return
        await self._enqueue_prompt(text, allow_long)

    async def _enqueue_prompt(self, text: str, allow_long: bool = False) -> None:
        try:
            self.queue.put_nowait((text, allow_long))
        except asyncio.QueueFull as exc:
            raise RuntimeError("La cola está llena; espera a que termine la consulta actual") from exc
        self.state.queue_length = self.queue.qsize()
        await self._pause_mic_for_work()
        self._publish_state()

    async def _maybe_hold_for_stale(self, text: str, allow_long: bool) -> bool:
        if not self.cfg.notes.enabled:
            return False
        session = self.client.session_id
        if not session or session == self._stale_checked_session:
            return False
        self._stale_checked_session = session
        stale = self.notes.stale_tasks(self.cfg.notes.stale_days)
        if not stale:
            return False
        self._pending_stale = stale
        self._held_prompt = (text, allow_long)
        question = self._stale_question(stale)
        self.state.question = {
            "kind": "stale",
            "id": secrets.token_hex(16),
            "text": question,
            "tasks": [task.text for task in stale],
        }
        self.state.error = ""
        speak = bool(
            self.state.voice_reply_enabled
            and self.voice is not None
            and self.voice.available
        )
        if speak:
            await self._pause_mic_for_work()
        self._publish_state()
        await show_panel()
        if speak:
            asyncio.create_task(self.voice.speak(question))
        LOG.info("Pregunta por %s tarea(s) con más de %s días", len(stale), self.cfg.notes.stale_days)
        return True

    def _stale_question(self, tasks: list[Task]) -> str:
        def label(task: Task) -> str:
            text = task.text
            return text if len(text) <= 80 else text[:77].rstrip() + "…"

        if len(tasks) == 1:
            days = self.notes.age_days(tasks[0])
            return f"Tienes pendiente «{label(tasks[0])}» desde hace {days} días. ¿La borro?"
        names = ", ".join(f"«{label(task)}»" for task in tasks[:3])
        if len(tasks) > 3:
            names += f" y {len(tasks) - 3} más"
        return (
            f"Tienes {len(tasks)} tareas con más de {self.cfg.notes.stale_days} días: "
            f"{names}. ¿Las borro?"
        )

    async def _answer_stale(self, text: str) -> None:
        yes, no = yes_no_answer(
            text,
            extra_yes={"borra", "borrala", "borralas", "elimina", "eliminala", "eliminalas", "quita", "quitala", "quitalas"},
            extra_no={"deja", "dejala", "dejalas", "conserva", "conservala", "conservalas", "manten", "mantener"},
        )
        if not yes and not no:
            if self.state.voice_reply_enabled and self.voice is not None and self.voice.available:
                asyncio.create_task(self.voice.speak("Responde sí o no."))
            return
        tasks = list(self._pending_stale)
        held = self._held_prompt
        self._pending_stale = []
        self._held_prompt = None
        self.state.question = None
        removed = self.notes.delete_tasks(tasks) if yes else 0
        LOG.info("Tareas viejas %s: %s", "borradas" if yes else "conservadas", removed)
        self._publish_state()
        if held is not None:
            await self._enqueue_prompt(*held)
            return
        message = "Tareas borradas." if yes and len(tasks) > 1 else (
            "Tarea borrada." if yes else ("Las dejo." if len(tasks) > 1 else "La dejo.")
        )
        self.state.answer = message
        self._publish_state()
        if self.state.voice_reply_enabled and self.voice is not None and self.voice.available:
            asyncio.create_task(self.voice.speak(message))

    async def _run_worker(self) -> None:
        while not self._stopping:
            text, allow_long = await self.queue.get()
            self.state.queue_length = self.queue.qsize()
            self._turn_allow_long = allow_long
            self._streaming_message = ""
            self.state.busy = True
            self.state.error = ""
            self.state.silent = False
            self.state.answer = ""
            self.state.full_answer = ""
            self.state.truncated = False
            self.state.streaming = ""
            self.state.last_query = text
            self.clear_permissions()
            self.state.question = None
            self._last_reject = False
            self._publish_state()
            screenshot: Path | None = None
            try:
                await self._reload_config_if_needed(during_turn=True)
                await self.client.ensure_session()
                self.state.session_id = self.client.session_id
                if self.state.screen_enabled:
                    screenshot = await capture_for_turn(self.cfg, capture_screen)
                    self._turn_screenshot = screenshot
                files = None
                if screenshot is not None and self.state.screen_enabled:
                    files = [{"uri": screenshot.as_uri(), "name": "screenshot.jpg"}]
                self.turn = Turn(self, text)
                self._running = asyncio.create_task(self.turn.run(screenshot if files else None, files))
                try:
                    await self._running
                except asyncio.CancelledError:
                    self.turn.status = "cancelled"
                    if asyncio.current_task().cancelling():
                        raise
                    await self._fail("Permiso rechazado. Consulta detenida." if self._last_reject else "Consulta detenida.")
                except Exception:
                    self.turn.status = "failed"
                    raise
                finally:
                    self.clear_permissions()
                    await self.turn.cleanup()
                    self.turn.stats.save(self.memory, self.turn.status)
                    self._previous_result = (self.turn.stats.id, self.turn.script)
                    self.turn = None
                    self._running = None
            except OpenCodeError as exc:
                await self._fail(f"OpenCode: {exc.message[:300]}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOG.exception("Error procesando la consulta")
                await self._fail(str(exc))
            finally:
                if screenshot is not None:
                    try:
                        if not self.cfg.screen.keep_screenshots:
                            screenshot.unlink(missing_ok=True)
                    except OSError:
                        pass
                self._turn_screenshot = None
                self.state.busy = False
                self.clear_permissions()
                self.state.progress = ""
                self.state.executor = "primary"
                self.state.stall = None
                self.state.streaming = ""
                self._publish_state()
                await self._resume_mic_if_idle()
                self.queue.task_done()

    async def _fail(self, message: str, speak: bool = False) -> None:
        self.state.error = message
        self.state.busy = False
        self.state.streaming = ""
        self.state.question = None
        speak_enabled = bool(
            speak
            and self.state.voice_reply_enabled
            and self.voice is not None
            and self.voice.available
        )
        self.state.tts_active = speak_enabled
        await self.bus.publish("error", {"message": message})
        self._publish_state()
        if speak_enabled:
            asyncio.create_task(self.voice.speak(message))

    def _apply_executive_marker(self, text: str) -> str:
        if not self.cfg.assistant.executive_mode:
            return text
        stripped = text.rstrip()
        if not stripped or stripped.endswith("?"):
            return stripped
        if re.search(r"\bcambio\.?\s*$", stripped, re.I):
            return stripped
        marker = self.cfg.assistant.end_marker.strip()
        return f"{stripped} {marker}" if marker else stripped

    async def _finish_turn(self, text: str, silent: bool = False) -> None:
        text = sanitize_final_text(text)
        if not text:
            await self._fail("El modelo devolvió una respuesta vacía o inválida.")
            return
        self.state.silent = silent
        text = "" if silent else self._apply_executive_marker(text)
        short, full, truncated = shorten(
            text,
            self.cfg.assistant.max_lines,
            self.cfg.assistant.max_chars,
            allow_long=self._turn_allow_long,
        )
        self.state.answer = short
        self.state.full_answer = full
        self.state.truncated = truncated
        self.state.streaming = ""
        self.state.busy = False
        self.state.permission = None
        self.state.question = None
        self._pending_permission = None
        speak = bool(
            short
            and self.state.voice_reply_enabled
            and self.voice is not None
            and self.voice.available
        )
        self.state.tts_active = speak
        self._publish_state()
        await self.bus.publish(
            "answer_done",
            {"text": short, "full": full, "truncated": truncated},
        )
        if speak:
            asyncio.create_task(self.voice.speak(short))

    async def _run_events(self) -> None:
        while not self._stopping:
            try:
                async for event in self.client.events():
                    if self._stopping:
                        return
                    await self._handle_event(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOG.exception("Error en el stream de eventos; reconectando")
                await asyncio.sleep(2)

    @property
    def executor(self):
        return self.turn.client if self.turn else self.client

    def clear_permissions(self) -> None:
        self._permission_queue.clear()
        self._pending_permission = self.state.permission = None
        self.state.permission_count = 0

    async def _advance_permission(self, request_id: str) -> None:
        if not request_id:
            return
        if not self._permission_queue.pop(request_id, None) and (self._pending_permission or {}).get("id") != request_id:
            return
        self.state.permission_count = len(self._permission_queue)
        if (self._pending_permission or {}).get("id") == request_id:
            self._pending_permission = self.state.permission = next(iter(self._permission_queue.values()), None)
            if self._pending_permission:
                await self.bus.publish("permission", self._pending_permission)
                asyncio.create_task(show_panel())
            else:
                await self._disable_mic_for_permission()
                await self.bus.publish("permission_cleared", {"id": request_id})
        self._publish_state()

    async def _handle_event(self, event: dict[str, Any]) -> None:
        etype = event.get("type")
        data = event.get("data") or {}
        if not isinstance(data, dict):
            return
        session_id = data.get("sessionID")
        if session_id != self.executor.session_id:
            return
        if not self.turn or not self.turn.finished or self.turn.finished.done():
            return
        created = event.get("created")
        if isinstance(created, (float, int)):
            if created < self.turn.call_started:
                return
            if (
                etype.startswith("session.execution.")
                and etype != "session.execution.started"
                and not self.turn.in_execution
            ):
                return
        await self.turn.event(etype, data)
        if etype == "session.text.delta":
            delta = data.get("delta")
            if isinstance(delta, str) and delta:
                message_id = str(data.get("assistantMessageID") or "")
                if self._streaming_message and message_id != self._streaming_message:
                    self._streaming_message = message_id
                    self.state.streaming = ""
                    self.turn.stream = ""
                self._streaming_message = message_id
                self.turn.stream += delta
                if not self.turn.stream.lstrip().startswith(("{", "```")):
                    self.state.streaming = sanitize_final_text(self.turn.stream)
                    await self.bus.publish("answer_delta", {"text": delta})
                self._publish_state()
        elif etype == "session.text.ended":
            text = data.get("text")
            if isinstance(text, str) and not text.lstrip().startswith(("{", "```")):
                self.state.streaming = sanitize_final_text(text)
        elif etype == "session.execution.started":
            self.state.busy = True
            self._publish_state()
        elif etype == "permission.asked":
            key = data.get("id")
            if not key or key in self._permission_queue or key in self.turn.seen_permissions:
                return
            self.turn.seen_permissions.add(key)
            if self._last_reject or self.turn.block or self.turn.actions > self.turn.limit:
                await self.executor.permission_reply(key, "reject")
                return
            data = dict(data)
            # Only the local controller can mint a per-task capability.
            data.pop("capability", None)
            data["question"] = permission_question(data)
            self._permission_queue[key] = data
            self.state.permission_count = len(self._permission_queue)
            if self._pending_permission:
                self._publish_state()
                return
            self._pending_permission = data
            self.state.permission = data
            self.state.busy = True
            await self.bus.publish("permission", data)
            self._publish_state()
            asyncio.create_task(show_panel())
        elif etype == "permission.replied":
            if not self._last_reject:
                await self._advance_permission(data.get("id"))

    async def reply_permission(self, request_id: str, decision: str) -> None:
        if decision not in {"once", "reject", "task"}:
            raise ValueError("Decisión inválida")
        if (
            request_id in self._answering_permissions
            or self._pending_permission is None
            or self._pending_permission.get("id") != request_id
        ):
            raise ValueError("La solicitud de permiso ya no está pendiente")
        request = self._pending_permission
        if self._pending_permission.get("action") == "workflow" and request_id not in self._permission_queue:
            if not self.turn or not self.turn.confirmation or self.turn.confirmation.done():
                raise ValueError("Operación caducada")
            if decision == "task":
                scope = self._pending_permission.get("capability")
                if not scope or not self.state.task_permissions:
                    raise ValueError("Esta operación requiere autorización individual")
                self.turn.grants.add(scope)
            self._last_reject = decision == "reject"
            self.turn.record_permission(request, decision)
            self.turn.confirmation.set_result(not self._last_reject)
            return
        if decision == "task":
            raise ValueError("Esta operación requiere autorización individual")
        self._last_reject = decision == "reject"
        self._answering_permissions.add(request_id)
        turn = self.turn
        client = self.executor
        try:
            await client.permission_reply(request_id, decision)
            if turn and self.turn is turn and client is self.executor:
                turn.record_permission(request, decision)
        except OpenCodeError as exc:
            # Si OpenCode ya no conoce la solicitud (sesión reiniciada, timeout),
            # limpiamos igualmente el estado local para no dejar el popup pegado.
            if self.turn is turn and client is self.executor and self._pending_permission is request:
                self._last_reject = False
            if exc.status not in {404, 409}:
                raise
            LOG.info("El permiso %s ya no existía en OpenCode", request_id)
        except Exception:
            if self.turn is turn and client is self.executor and self._pending_permission is request:
                self._last_reject = False
            raise
        finally:
            self._answering_permissions.discard(request_id)
        if (
            decision == "reject"
            and self._last_reject
            and turn
            and self.turn is turn
            and turn.finished
            and not turn.finished.done()
        ):
            self.clear_permissions()
            self._publish_state()
            await client.interrupt()
        if self.turn is turn and client is self.executor:
            await self._advance_permission(request_id)
        await self._resume_mic_if_idle()

    async def _archive_session(self, session_id: str, reason: str) -> Path | None:
        if not session_id or session_id in self._archived_sessions:
            return None
        try:
            raw = await self.client.session_messages(session_id, limit=None)
        except Exception as exc:
            LOG.warning("No se pudieron leer los mensajes de %s para archivarlos: %s", session_id, exc)
            return None
        try:
            path = await asyncio.to_thread(
                archive_session,
                self.memory.history(session_id, raw),
                session_id=session_id,
                reason=reason,
            )
        except Exception:
            LOG.exception("No se pudo archivar la sesión %s", session_id)
            return None
        if path is not None:
            self.memory.archived(session_id)
            self._archived_sessions.add(session_id)
            LOG.info("Sesión %s archivada en %s", session_id, path)
        return path

    async def _recreate_session_for_model(self) -> None:
        self._clarification = self._previous_result = None
        old_session = self.client.session_id
        if old_session:
            await self.client.retire(old_session, "Cambio de modelo")
        self.client.session_id = ""
        self._pending_permission = None
        self._pending_stale = []
        self._held_prompt = None
        self._stale_checked_session = ""
        self.state.permission = None
        self.state.question = None
        await self.client.ensure_session()
        self.state.session_id = self.client.session_id
        LOG.info("Nueva sesión por cambio de modelo: %s", self.client.session_id)

    async def _reject_stale_permissions(self) -> None:
        """Rechaza permisos huérfanos de una ejecución anterior.

        Si el daemon se reinició mientras había un permiso pendiente, OpenCode
        se queda esperando para siempre y los siguientes prompts no avanzan.
        """
        try:
            pending = await self.client.pending_permissions()
        except Exception:
            return
        for item in pending:
            request_id = str(item.get("id") or "")
            if not request_id:
                continue
            try:
                await self.client.permission_reply(request_id, "reject")
                LOG.info("Permiso huérfano rechazado: %s", request_id)
            except Exception:
                LOG.warning("No se pudo rechazar el permiso huérfano %s", request_id)

    async def toggle_screen(self) -> bool:
        self.state.screen_enabled = not self.state.screen_enabled
        LOG.info("Captura de pantalla -> %s", "on" if self.state.screen_enabled else "off")
        self._publish_state()
        return self.state.screen_enabled

    async def toggle_mic(self) -> bool:
        if self.state.ptt_enabled:
            LOG.info("Micrófono controlado por modo push-to-talk")
            return self.state.mic_enabled
        if self.state.working and self._mic_paused_by_work and not self.state.mic_enabled:
            LOG.info("Micrófono pausado automáticamente mientras el asistente trabaja")
            return False
        if self.voice is not None and self.voice.available:
            if self.state.mic_enabled:
                await self.voice.set_mic(False)
                self.state.mic_enabled = False
                self._mic_active_for_permission = False
                if self.state.working:
                    self._mic_paused_by_work = False
            else:
                enabled = await self.voice.set_mic(True)
                self.state.mic_enabled = enabled
        else:
            self.state.mic_enabled = not self.state.mic_enabled
            if self.state.mic_enabled:
                self.state.error = "Voz no instalada; ejecuta `openassistant setup-voice`."
        LOG.info("Micrófono -> %s", "on" if self.state.mic_enabled else "off")
        self._publish_state()
        return self.state.mic_enabled

    async def toggle_voice(self) -> bool:
        self.state.voice_reply_enabled = not self.state.voice_reply_enabled
        LOG.info("Respuestas habladas -> %s", "on" if self.state.voice_reply_enabled else "off")
        self._publish_state()
        return self.state.voice_reply_enabled

    def _on_stt_fallback(self) -> None:
        self.state.stt_backend = "whisper"
        self.state.stt_error = "TinyASR falló. Se está usando Whisper."
        self._publish_state()

    def request_stt_backend(self, backend: str) -> None:
        if backend not in STT_BACKENDS:
            raise ValueError("Se esperaba whisper o tinyasr.")
        if self.voice is None or not self.voice.available:
            raise RuntimeError("Voz no disponible. Ejecuta openassistant setup-voice.")
        if self.state.stt_loading:
            raise RuntimeError("Ya se está preparando un motor de transcripción.")
        self.state.stt_loading = backend
        self.state.stt_error = ""
        self._publish_state()
        # La primera descarga puede durar más que la petición HTTP de Noctalia.
        self._stt_task = asyncio.create_task(self._switch_stt(backend))

    async def _switch_stt(self, backend: str) -> None:
        assert self.voice is not None
        try:
            await self.voice.set_stt_backend(
                backend, save=lambda name: write_voice_stt_backend(name, CONFIG_PATH)
            )
            self.cfg.voice.stt_backend = backend
            self._config_mtime = self._read_config_mtime()
            self.state.stt_preference = backend
        except ModuleNotFoundError as exc:
            LOG.exception("Falta una dependencia del motor %s", backend)
            package = "tinyasr-kit" if exc.name == "tinyasr_kit" else exc.name
            self.state.stt_error = f"Falta {package}. Revisa la instalación de voz."
        except Exception:
            LOG.exception("No se pudo activar o guardar %s", backend)
            name = "TinyASR" if backend == "tinyasr" else "Whisper"
            self.state.stt_error = f"No se pudo activar {name}. Prueba: openassistant setup-voice --backend {backend}"
        finally:
            self.state.stt_backend = self.voice.stt_backend
            self.state.stt_loading = ""
            self._publish_state()

    async def _transcribe_ptt(self, pcm: bytes) -> None:
        if self.voice is None:
            return
        try:
            await self.voice.transcribe_and_emit(pcm)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception("No se pudo transcribir push-to-talk")

    async def _stop_ptt_locked(self, transcribe: bool) -> None:
        self._ptt_held = False
        pcm: bytes | None = None
        if self.voice is not None:
            try:
                pcm = await self.voice.stop_ptt()
            except Exception:
                LOG.exception("Error cerrando push-to-talk")
        self.state.mic_enabled = False
        self._publish_state()
        if transcribe and pcm and self.voice is not None:
            task = asyncio.create_task(self._transcribe_ptt(pcm))
            if self.state.stall:
                self._dictations[task] = self.state.stall["id"]
                task.add_done_callback(self._dictations.pop)
            self._prompt_tasks.add(task)
            task.add_done_callback(self._prompt_tasks.discard)

    async def _cancel_ptt(self) -> None:
        async with self._ptt_lock:
            if self._ptt_held:
                await self._stop_ptt_locked(transcribe=False)

    async def ptt_start(self) -> bool:
        if not self.state.ptt_enabled or self.voice is None or not self.voice.available:
            return False
        async with self._ptt_lock:
            if self._ptt_held:
                return True
            if self._ptt_orphan_stop_at and time.monotonic() - self._ptt_orphan_stop_at < 0.35:
                self._ptt_orphan_stop_at = 0.0
                return False
            if self.state.tts_active:
                return False
            if (
                self._pending_permission
                or self._pending_stale
                or (self.state.working and not self.state.stall)
            ):
                return False
            started = await self.voice.start_ptt()
            if not started:
                self.state.mic_enabled = False
                self._publish_state()
                return False
            self._ptt_held = True
            self._mic_paused_by_work = False
            self.state.mic_enabled = True
            self._publish_state()
            LOG.info("Push-to-talk: captura iniciada")
            return True

    async def ptt_stop(self) -> None:
        async with self._ptt_lock:
            if not self._ptt_held:
                self._ptt_orphan_stop_at = time.monotonic()
                return
            await self._stop_ptt_locked(transcribe=True)
            LOG.info("Push-to-talk: captura detenida")

    async def set_ptt_enabled(self, enabled: bool) -> bool:
        enabled = bool(enabled)
        async with self._ptt_lock:
            if self._ptt_held:
                await self._stop_ptt_locked(transcribe=False)
            self.state.ptt_enabled = enabled
            if enabled:
                if self.voice is not None and self.voice.available:
                    await self.voice.set_mic(False)
                self.state.mic_enabled = False
                self._mic_paused_by_work = False
                self._mic_active_for_permission = False
            else:
                if self.voice is not None and self.voice.available:
                    if self.state.working:
                        self._mic_paused_by_work = True
                    else:
                        enabled_mic = await self.voice.set_mic(True)
                        self.state.mic_enabled = enabled_mic
            try:
                await asyncio.to_thread(write_voice_push_to_talk, enabled, CONFIG_PATH)
                self.cfg.voice.push_to_talk = enabled
                self._config_mtime = self._read_config_mtime()
            except Exception:
                LOG.exception("No se pudo guardar push_to_talk en la configuración")
            LOG.info("Modo push-to-talk -> %s", "on" if enabled else "off")
            self._publish_state()
            return enabled

    async def toggle_ptt(self) -> bool:
        return await self.set_ptt_enabled(not self.state.ptt_enabled)

    async def reset_session(self, reason: str = "Reinicio de contexto") -> str:
        LOG.info("Reiniciando la sesión de OpenCode (%s)", reason)
        if self.voice is not None:
            await self.voice.stop_speaking()
        await self._cancel_ptt()
        try:
            await self.executor.interrupt()
        except Exception:
            pass
        prompt_tasks = list(self._prompt_tasks)
        for task in prompt_tasks:
            task.cancel()
        if prompt_tasks:
            await asyncio.gather(*prompt_tasks, return_exceptions=True)
        tasks = [task for task in (self._worker, self._events) if task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._worker = None
        self._events = None
        self._clarification = self._previous_result = None
        while True:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            else:
                self.queue.task_done()
        old_session = self.client.session_id
        if old_session:
            await self.client.retire(old_session, reason)
        self.client.session_id = ""
        self.clear_permissions()
        self._pending_stale = []
        self._held_prompt = None
        self._stale_checked_session = ""
        self.state.question = None
        self._last_reject = False
        self._streaming_message = ""
        self._mic_active_for_permission = False
        self.state.busy = False
        self.state.answer = ""
        self.state.silent = False
        self.state.full_answer = ""
        self.state.truncated = False
        self.state.streaming = ""
        self.state.error = ""
        self.state.permission = None
        self.state.last_query = ""
        self.state.last_transcript = ""
        self.state.queue_length = 0
        self.state.session_id = ""
        self._publish_state()
        try:
            await self.client.ensure_session()
            self.state.session_id = self.client.session_id
        except Exception as exc:
            LOG.exception("No se pudo crear la nueva sesión")
            self.state.error = f"No se pudo crear la sesión: {exc}"
        self._worker = asyncio.create_task(self._run_worker(), name="openassistant-worker")
        self._events = asyncio.create_task(self._run_events(), name="openassistant-events")
        self._publish_state()
        await self._resume_mic_if_idle()
        return self.client.session_id

    async def _on_tts(self, active: bool) -> None:
        self.state.tts_active = active
        await self.bus.publish("tts", {"active": active})
        self._publish_state()
        if not active:
            await self._resume_mic_if_idle()

    async def _on_transcript(self, text: str) -> None:
        intended = self._dictations.get(asyncio.current_task())
        if intended and intended != (self.state.stall or {}).get("id"):
            return
        text = text.strip()
        if not text:
            return
        self.state.last_transcript = text
        await self.bus.publish("transcript", {"text": text})
        self._publish_state()
        if self.state.stall:
            self.state.stall["dictation"] = (self.state.stall["dictation"] + "\n" + text).strip()[:2000]
            self._publish_state()
            return
        if self._pending_permission is not None or self._pending_stale:
            return

        try:
            # No awaits aquí: si pausamos el micrófono desde este mismo callback
            # estaríamos cancelando la tarea que está leyendo el micrófono.
            task = asyncio.create_task(self._submit_voice_prompt(text))
            self._prompt_tasks.add(task)
            task.add_done_callback(self._prompt_tasks.discard)
        except Exception as exc:
            LOG.error("No se pudo enviar la transcripción: %s", exc)

    async def _submit_voice_prompt(self, text: str) -> None:
        try:
            await self.ask(text)
        except Exception as exc:
            LOG.error("No se pudo enviar la transcripción: %s", exc)

    async def interrupt(self) -> None:
        LOG.info("Interrupción solicitada")
        if self.voice is not None:
            await self.voice.stop_speaking()
        await self._cancel_ptt()
        if self._pending_stale:
            self._pending_stale = []
            self._held_prompt = None
            self.state.question = None
            self._publish_state()
        if self._pending_permission is not None:
            try:
                await self.reply_permission(str(self._pending_permission.get("id")), "reject")
            except Exception as exc:
                LOG.warning("No se pudo rechazar el permiso pendiente: %s", exc)
            await self._disable_mic_for_permission()
        if self.state.busy:
            if self._running:
                self._running.cancel()
            try:
                await self.executor.interrupt()
            except Exception:
                LOG.exception("No se pudo interrumpir")
        while True:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            else:
                self.queue.task_done()
        self.state.queue_length = 0
        self._publish_state()
        deadline = time.time() + 3.0
        while time.time() < deadline and (self.state.busy or self.state.working):
            await asyncio.sleep(0.1)
        if self.state.busy or self.state.working:
            LOG.warning("OpenCode no confirmó la interrupción; reiniciando la sesión")
            await self.reset_session("Interrupción de emergencia")
            self.state.error = "Prompt interrumpido; contexto reiniciado."
            self._publish_state()
        else:
            await self._resume_mic_if_idle()


def make_app(assistant: Assistant, token: str) -> web.Application:
    @web.middleware
    async def auth(request: web.Request, handler: Any) -> web.StreamResponse:
        if request.path == "/health":
            return await handler(request)
        header = request.headers.get("Authorization", "")
        if not secrets.compare_digest(header, f"Bearer {token}"):
            raise web.HTTPUnauthorized(text="unauthorized")
        return await handler(request)

    app = web.Application(middlewares=[auth])

    async def health(_: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def state(_: web.Request) -> web.Response:
        return web.json_response({"ok": True, "data": assistant.state.snapshot()})

    async def hotkeys(_: web.Request) -> web.Response:
        return web.json_response({"ok": True, "data": asdict(load_config().hotkeys)})

    async def models(_: web.Request) -> web.Response:
        try:
            data = await assistant.list_models()
        except Exception as exc:
            raise web.HTTPBadGateway(text=f"No se pudieron consultar los modelos: {exc}")
        return web.json_response({"ok": True, "data": data})

    async def history(_: web.Request) -> web.Response:
        try:
            data = await assistant.conversation_history()
        except Exception as exc:
            raise web.HTTPBadGateway(text=f"No se pudo obtener el historial: {exc}")
        return web.json_response({"ok": True, "data": data})

    async def select_model(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text="invalid json")
        provider = str(body.get("provider") or "").strip()
        model_id = str(body.get("id") or "").strip()
        variant = str(body.get("variant") or "").strip()
        if not provider or not model_id:
            raise web.HTTPBadRequest(text="provider and id are required")
        try:
            if variant:
                choice = await assistant.select_model(provider, model_id, variant)
            else:
                choice = await assistant.select_model(provider, model_id)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        except RuntimeError as exc:
            raise web.HTTPConflict(text=str(exc))
        return web.json_response(
            {"ok": True, "model": choice, "session_id": assistant.client.session_id}
        )

    async def set_model_variant(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text="invalid json")
        provider = str(body.get("provider") or "").strip()
        model_id = str(body.get("id") or "").strip()
        variant = str(body.get("variant") or "").strip()
        if not provider or not model_id or not variant:
            raise web.HTTPBadRequest(text="provider, id and variant are required")
        try:
            result = await assistant.set_model_variant(provider, model_id, variant)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        except RuntimeError as exc:
            raise web.HTTPConflict(text=str(exc))
        return web.json_response({"ok": True, **result})

    async def set_favorite(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text="invalid json")
        provider = str(body.get("provider") or "").strip()
        model_id = str(body.get("id") or "").strip()
        favorite = body.get("favorite")
        if not provider or not model_id or not isinstance(favorite, bool):
            raise web.HTTPBadRequest(text="provider, id and favorite are required")
        favorites = assistant.set_favorite(provider, model_id, favorite)
        return web.json_response({"ok": True, "favorites": favorites})

    async def add_provider(_: web.Request) -> web.Response:
        try:
            await asyncio.to_thread(launch_provider_login)
        except RuntimeError as exc:
            raise web.HTTPServiceUnavailable(text=str(exc))
        return web.json_response({"ok": True})

    async def events(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            }
        )
        await response.prepare(request)
        queue = await assistant.bus.subscribe()
        try:
            initial = {"type": "state", "data": assistant.state.snapshot()}
            await response.write(f"data: {json.dumps(initial, ensure_ascii=False)}\n\n".encode())
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    await response.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())
                except asyncio.TimeoutError:
                    await response.write(b": heartbeat\n\n")
                await response.drain()
        except (ConnectionResetError, asyncio.CancelledError, BrokenPipeError):
            pass
        finally:
            await assistant.bus.unsubscribe(queue)
        return response

    async def ask(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text="invalid json")
        text = str(body.get("text") or "").strip()
        if not text:
            raise web.HTTPBadRequest(text="text is required")
        try:
            await assistant.ask(text, allow_long=bool(body.get("allow_long")))
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        except RuntimeError as exc:
            raise web.HTTPConflict(text=str(exc))
        return web.json_response({"ok": True, "queued": assistant.queue.qsize()}, status=202)

    async def explain(request: web.Request) -> web.Response:
        await assistant.ask("Dame la explicación larga de tu respuesta anterior.", allow_long=True)
        return web.json_response({"ok": True}, status=202)

    async def toggle_screen(_: web.Request) -> web.Response:
        enabled = await assistant.toggle_screen()
        return web.json_response({"ok": True, "screen_enabled": enabled})

    async def toggle_mic(_: web.Request) -> web.Response:
        enabled = await assistant.toggle_mic()
        return web.json_response({"ok": True, "mic_enabled": enabled})

    async def toggle_voice(_: web.Request) -> web.Response:
        enabled = await assistant.toggle_voice()
        return web.json_response({"ok": True, "voice_reply_enabled": enabled})

    async def toggle_ptt(_: web.Request) -> web.Response:
        enabled = await assistant.toggle_ptt()
        return web.json_response({"ok": True, "ptt_enabled": enabled})

    async def select_stt(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="JSON inválido.")
        if not isinstance(body, dict) or not isinstance(body.get("backend"), str):
            raise web.HTTPBadRequest(text="Falta el motor de transcripción.")
        try:
            assistant.request_stt_backend(body["backend"])
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        except RuntimeError as exc:
            raise web.HTTPConflict(text=str(exc))
        return web.json_response({"ok": True, "stt_loading": body["backend"]}, status=202)

    async def ptt_start(_: web.Request) -> web.Response:
        started = await assistant.ptt_start()
        return web.json_response(
            {"ok": True, "active": started, "mic_enabled": assistant.state.mic_enabled}
        )

    async def ptt_stop(_: web.Request) -> web.Response:
        await assistant.ptt_stop()
        return web.json_response({"ok": True, "mic_enabled": assistant.state.mic_enabled})

    async def reset_session(_: web.Request) -> web.Response:
        session_id = await assistant.reset_session("Reinicio manual (Alt+B)")
        return web.json_response({"ok": True, "session_id": session_id})

    async def permission(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Permiso inválido")
        except Exception:
            raise web.HTTPBadRequest(text="invalid json")
        request_id = str(body.get("id") or "")
        decision = str(body.get("decision") or "")
        try:
            await assistant.reply_permission(request_id, decision)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc))
        return web.json_response({"ok": True})

    async def interrupt(_: web.Request) -> web.Response:
        await assistant.interrupt()
        return web.json_response({"ok": True})

    async def speak(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text="invalid json")
        text = str(body.get("text") or "").strip()
        if not text:
            raise web.HTTPBadRequest(text="text is required")
        if assistant.voice is None or not assistant.voice.available:
            raise web.HTTPConflict(text="voz no disponible")
        await assistant.voice.speak(text)
        return web.json_response({"ok": True})

    async def transcript(request: web.Request) -> web.Response:
        """Diagnostic injection point used by tests and text-only clients."""
        try:
            body = await request.json()
        except Exception:
            raise web.HTTPBadRequest(text="invalid json")
        text = str(body.get("text") or "").strip()
        if not text:
            raise web.HTTPBadRequest(text="text is required")
        await assistant._on_transcript(text)
        return web.json_response({"ok": True})

    async def control(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Se esperaba un objeto")
            if request.path == "/stall":
                if not assistant.turn:
                    raise ValueError("No hay atasco")
                assistant.turn.decide(body.get("id"), body.get("choice"), body.get("context", ""),
                                      body.get("screenshot", False))
            elif request.path == "/security":
                value = body.get("task_permissions")
                write_task_permissions(value, CONFIG_PATH)
                assistant.state.task_permissions = assistant.cfg.security.task_permissions = value
                if assistant.turn:
                    assistant.turn.grants.clear()
                assistant._publish_state()
            elif request.path == "/limits":
                key, value = body.get("key"), body.get("value")
                write_task_limit(key, value, CONFIG_PATH)
                setattr(assistant.cfg.assistant, key, value)
                setattr(assistant.state, key, value)
                assistant._publish_state()
            elif request.path == "/stale":
                if (
                    not assistant._pending_stale
                    or type(body.get("delete")) is not bool
                    or body.get("id") != (assistant.state.question or {}).get("id")
                ):
                    raise ValueError("Pregunta no válida")
                await assistant._answer_stale("sí" if body["delete"] else "no")
            else:
                key, value = body.get("key"), body.get("value")
                if key in ("model", "supervisor") and value:
                    choices = build_model_choices(await assistant.client.models())
                    if not any(
                        value == c["model_key"]
                        or value in {c["model_key"] + "#" + v for v in c["variants"]}
                        for c in choices
                    ):
                        raise ValueError("Modelo o variante no disponible")
                assistant.set_learning(key, value)
        except (ValueError, TypeError) as exc:
            raise web.HTTPBadRequest(text=str(exc))
        return web.json_response({"ok": True})

    app.router.add_post("/learning", control)
    app.router.add_post("/security", control)
    app.router.add_post("/limits", control)
    app.router.add_post("/stall", control)
    app.router.add_post("/stale", control)
    app.router.add_get("/health", health)
    app.router.add_get("/state", state)
    app.router.add_get("/hotkeys", hotkeys)
    app.router.add_get("/models", models)
    app.router.add_get("/history", history)
    app.router.add_post("/model", select_model)
    app.router.add_post("/model/variant", set_model_variant)
    app.router.add_post("/model/favorite", set_favorite)
    app.router.add_post("/providers/add", add_provider)
    app.router.add_get("/events", events)
    app.router.add_post("/ask", ask)
    app.router.add_post("/explain", explain)
    app.router.add_post("/toggle-screen", toggle_screen)
    app.router.add_post("/toggle-mic", toggle_mic)
    app.router.add_post("/toggle-voice", toggle_voice)
    app.router.add_post("/toggle-ptt", toggle_ptt)
    app.router.add_post("/voice/stt", select_stt)
    app.router.add_post("/ptt-start", ptt_start)
    app.router.add_post("/ptt-stop", ptt_stop)
    app.router.add_post("/reset", reset_session)
    app.router.add_post("/permission", permission)
    app.router.add_post("/interrupt", interrupt)
    app.router.add_post("/speak", speak)
    app.router.add_post("/transcript", transcript)
    return app


def write_bridge(url: str, token: str) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNTIME_DIR / "bridge.json"
    path.write_text(json.dumps({"url": url, "token": token, "updated_at": time.time()}, indent=2))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


async def run() -> int:
    logging.basicConfig(
        level=os.environ.get("OPENASSISTANT_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cfg = load_config()
    ensure_dirs()
    assistant = Assistant(cfg)
    started = False
    for attempt in range(1, 61):
        try:
            await assistant.start()
            started = True
            break
        except Exception as exc:
            if attempt in (1, 5, 10, 30, 60):
                LOG.warning(
                    "OpenCode no disponible todavía (intento %d/60): %s",
                    attempt,
                    exc,
                )
            try:
                await assistant.client.close()
            except Exception:
                pass
            await asyncio.sleep(5)
    if not started:
        LOG.error("No se pudo iniciar el cliente de OpenCode después de 5 minutos")
        return 1

    token = secrets.token_urlsafe(32)
    app = make_app(assistant, token)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = None
    chosen_port = cfg.server.port
    for port in range(cfg.server.port, cfg.server.port + 20):
        try:
            site = web.TCPSite(runner, cfg.server.host, port)
            await site.start()
            chosen_port = port
            break
        except OSError:
            continue
    if site is None:
        LOG.error("No hay puerto libre para el bridge local")
        await assistant.stop()
        return 1
    url = f"http://{cfg.server.host}:{chosen_port}"
    write_bridge(url, token)
    LOG.info("Bridge local en %s", url)

    stop = asyncio.Event()

    def _stop(*_: Any) -> None:
        stop.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop)
        except NotImplementedError:
            pass

    try:
        await stop.wait()
    finally:
        LOG.info("Cerrando...")
        try:
            (RUNTIME_DIR / "bridge.json").unlink(missing_ok=True)
        except OSError:
            pass
        # No esperamos a que los handlers SSE terminen: el proceso va a salir
        # y bloquearse aquí era lo que hacía que systemd matara el daemon a los
        # 20 s dejando vivo parec. Cerramos el micrófono y salimos.
        await assistant.stop()
        # asyncio.run() espera a los hilos del executor de Whisper y puede
        # quedarse colgado. El estado ya está cerrado: salimos explícitamente.
        os._exit(0)
    return 0


def main() -> int:
    try:
        code = asyncio.run(run())
    except KeyboardInterrupt:
        code = 130
    except Exception:
        LOG.exception("Fallo fatal del daemon")
        code = 1
    # faster-whisper/ctranslate2 y aiohttp dejan hilos y recursos que a veces
    # impiden que el proceso termine. El daemon ya cerró parec y la sesión, así
    # que salimos de forma explícita para que systemd no tenga que matarnos.
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)


if __name__ == "__main__":
    raise SystemExit(main())
