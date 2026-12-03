from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import shlex
import signal
import time
from pathlib import Path
from typing import Any

from aiohttp import web

from .config import Config, RUNTIME_DIR, ensure_dirs, load_config
from .opencode import OpenCodeClient, OpenCodeError
from .screenshot import capture_screen, cleanup_screenshots, prompt_with_context
from .state import EventBus, State
from .voice import VoiceEngine, _strip_accents

LOG = logging.getLogger("openassistant")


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


def extract_wake_word(text: str, wake_word: str) -> tuple[bool, str]:
    """Return (found, command). The wake word may be followed by the command."""
    wake_words = [part for part in _strip_accents(wake_word.lower()).split() if part]
    if not wake_words:
        return True, text
    words = re.findall(r"\S+", text)
    normalized = [
        _strip_accents(word.lower()).strip(".,!?¡¿:;\"'()[]{}")
        for word in words
    ]
    for index in range(min(len(normalized), 6)):
        if normalized[index] != wake_words[0]:
            continue
        cursor = index + 1
        matched = True
        for expected in wake_words[1:]:
            if cursor >= len(normalized):
                matched = False
                break
            token = normalized[cursor]
            if expected.startswith("o") and expected.endswith("e"):
                if re.fullmatch(r"o+p[ei]+", token) is not None:
                    cursor += 1
                    continue
                if (
                    token in {"o", "oh"}
                    and cursor + 1 < len(normalized)
                    and re.fullmatch(r"p[ei]+", normalized[cursor + 1]) is not None
                ):
                    cursor += 2
                    continue
                matched = False
                break
            elif token != expected:
                matched = False
                break
            cursor += 1
        if matched:
            command = " ".join(words[cursor:]).strip(" ,.;:!?¡¿")
            return True, command
    return False, text


def describe_permission(data: dict[str, Any]) -> str:
    """Human description for TTS; never speak full paths or shell commands."""
    action = str(data.get("action") or "")
    resources = [str(item) for item in (data.get("resources") or [])]
    if action == "edit":
        return "modificar un archivo"
    if action == "read":
        return "leer un archivo"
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


class Assistant:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.state = State(
            screen_enabled=cfg.screen.enabled and cfg.screen.mode != "off",
            mic_enabled=False,
            model=cfg.assistant.model,
        )
        self.bus = EventBus()
        self.client = OpenCodeClient(cfg.model, cfg.assistant.agent, cfg.workdir, cfg.assistant.session_title)
        self.queue: asyncio.Queue[tuple[str, bool]] = asyncio.Queue(maxsize=cfg.assistant.queue_size)
        self._worker: asyncio.Task[None] | None = None
        self._events: asyncio.Task[None] | None = None
        self._turn_done = asyncio.Event()
        self._turn_allow_long = False
        self._turn_screenshot: Path | None = None
        self._streaming_message: str = ""
        self._pending_permission: dict[str, Any] | None = None
        self._last_reject = False
        self._stopping = False
        self._wake_followup_until = 0.0
        self.voice: VoiceEngine | None = None

    async def start(self) -> None:
        await self.client.start()
        self.state.session_id = self.client.session_id
        self.state.opencode_online = True
        if self.cfg.voice.enabled:
            self.voice = VoiceEngine(self.cfg, self._on_transcript, self._on_tts)
            await self.voice.start()
            self.state.voice_online = self.voice.available
            if self.voice.available:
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
        for task in (self._worker, self._events):
            if task is not None:
                task.cancel()
        for task in (self._worker, self._events):
            if task is not None:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        if self.voice is not None:
            await self.voice.close()
        await self.client.close()
        cleanup_screenshots(self.cfg)
        LOG.info("OpenAssistant detenido")

    def _publish_state(self) -> None:
        self.state.touch()
        asyncio.create_task(self.bus.publish("state", self.state.snapshot()))

    async def ask(self, text: str, allow_long: bool = False) -> None:
        text = text.strip()
        if not text:
            raise ValueError("empty prompt")
        try:
            self.queue.put_nowait((text, allow_long))
        except asyncio.QueueFull as exc:
            raise RuntimeError("La cola está llena; espera a que termine la consulta actual") from exc
        self.state.queue_length = self.queue.qsize()
        self._publish_state()

    async def _run_worker(self) -> None:
        while not self._stopping:
            text, allow_long = await self.queue.get()
            self.state.queue_length = self.queue.qsize()
            self._turn_allow_long = allow_long
            self._turn_done = asyncio.Event()
            self._streaming_message = ""
            self.state.busy = True
            self.state.error = ""
            self.state.answer = ""
            self.state.full_answer = ""
            self.state.truncated = False
            self.state.streaming = ""
            self.state.last_query = text
            self.state.permission = None
            self._pending_permission = None
            self._last_reject = False
            self._publish_state()
            screenshot: Path | None = None
            try:
                await self.client.ensure_session()
                self.state.session_id = self.client.session_id
                if self.state.screen_enabled:
                    screenshot = await asyncio.to_thread(capture_screen, self.cfg)
                    self._turn_screenshot = screenshot
                files = None
                if screenshot is not None:
                    files = [{"uri": screenshot.as_uri(), "name": "screenshot.jpg"}]
                prompt = prompt_with_context(text, screenshot, self.cfg)
                await self.client.prompt(prompt, files)
                try:
                    await asyncio.wait_for(self._turn_done.wait(), timeout=self.cfg.assistant.response_timeout_s)
                except asyncio.TimeoutError:
                    LOG.warning("Timeout esperando la respuesta; consultando mensajes")
                    final = await self.client.latest_assistant_text()
                    if final:
                        await self._finish_turn(final)
                    else:
                        await self._fail("El modelo no respondió a tiempo.")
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
                self.state.streaming = ""
                self._publish_state()
                self.queue.task_done()

    async def _fail(self, message: str, speak: bool = False) -> None:
        self.state.error = message
        self.state.busy = False
        self.state.streaming = ""
        await self.bus.publish("error", {"message": message})
        self._publish_state()
        self._turn_done.set()
        if speak and self.state.voice_reply_enabled and self.voice is not None and self.voice.available:
            asyncio.create_task(self.voice.speak(message))

    async def _finish_turn(self, text: str) -> None:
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
        self._pending_permission = None
        self._publish_state()
        await self.bus.publish(
            "answer_done",
            {"text": short, "full": full, "truncated": truncated},
        )
        self._turn_done.set()
        if short.rstrip().endswith("?"):
            self._wake_followup_until = time.time() + self.cfg.voice.wake_followup_seconds
        if (
            short
            and self.state.voice_reply_enabled
            and self.voice is not None
            and self.voice.available
        ):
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

    async def _handle_event(self, event: dict[str, Any]) -> None:
        etype = event.get("type")
        data = event.get("data") or {}
        if not isinstance(data, dict):
            return
        session_id = data.get("sessionID")
        if session_id != self.client.session_id:
            return
        if etype == "session.text.delta":
            delta = data.get("delta")
            if isinstance(delta, str) and delta:
                message_id = str(data.get("assistantMessageID") or "")
                if self._streaming_message and message_id != self._streaming_message:
                    self._streaming_message = message_id
                    self.state.streaming = ""
                self._streaming_message = message_id
                self.state.streaming += delta
                await self.bus.publish("answer_delta", {"text": delta})
                self._publish_state()
        elif etype == "session.text.ended":
            text = data.get("text")
            if isinstance(text, str):
                self.state.streaming = text
        elif etype == "session.execution.started":
            self.state.busy = True
            self._publish_state()
        elif etype == "session.execution.succeeded":
            final = await self.client.latest_assistant_text()
            if final:
                await self._finish_turn(final)
            else:
                await self._fail("El modelo terminó sin una respuesta de texto.")
        elif etype == "session.execution.failed":
            error = data.get("error") or {}
            message = error.get("message") if isinstance(error, dict) else str(error)
            await self._fail(f"OpenCode: {message or 'fallo desconocido'}")
        elif etype == "session.execution.interrupted":
            if self._last_reject:
                await self._fail("Permiso rechazado.", speak=True)
            else:
                await self._fail("Consulta interrumpida.")
        elif etype == "permission.asked":
            self._pending_permission = data
            self.state.permission = data
            self.state.busy = True
            await self.bus.publish("permission", data)
            self._publish_state()
            if self.state.voice_reply_enabled and self.voice is not None and self.voice.available:
                prompt = f"Permiso para {describe_permission(data)}. ¿Sí o no?"
                LOG.info("Permiso hablado: %s", prompt)
                asyncio.create_task(self.voice.speak(prompt))
        elif etype == "permission.replied":
            self._pending_permission = None
            self.state.permission = None
            await self.bus.publish("permission_cleared", {"id": data.get("id")})
            self._publish_state()

    async def reply_permission(self, request_id: str, decision: str) -> None:
        if self._pending_permission is None or self._pending_permission.get("id") != request_id:
            raise ValueError("La solicitud de permiso ya no está pendiente")
        self._last_reject = decision == "reject"
        await self.client.permission_reply(request_id, decision)
        self._pending_permission = None
        self.state.permission = None
        await self.bus.publish("permission_cleared", {"id": request_id})
        self._publish_state()

    async def toggle_screen(self) -> bool:
        self.state.screen_enabled = not self.state.screen_enabled
        LOG.info("Captura de pantalla -> %s", "on" if self.state.screen_enabled else "off")
        self._publish_state()
        return self.state.screen_enabled

    async def toggle_mic(self) -> bool:
        if self.voice is not None and self.voice.available:
            enabled = await self.voice.set_mic(not self.state.mic_enabled)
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

    async def reset_session(self) -> str:
        LOG.info("Reiniciando la sesión de OpenCode")
        try:
            await self.client.interrupt()
        except Exception:
            pass
        tasks = [task for task in (self._worker, self._events) if task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._worker = None
        self._events = None
        while True:
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            else:
                self.queue.task_done()
        old_session = self.client.session_id
        if old_session:
            try:
                await self.client.request("DELETE", f"/api/session/{old_session}", timeout=20)
            except Exception as exc:
                LOG.warning("No se pudo borrar la sesión anterior: %s", exc)
        self.client.session_id = ""
        self._pending_permission = None
        self._last_reject = False
        self._streaming_message = ""
        self._wake_followup_until = 0.0
        self._turn_done = asyncio.Event()
        self.state.busy = False
        self.state.answer = ""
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
        return self.client.session_id

    async def _on_tts(self, active: bool) -> None:
        self.state.tts_active = active
        await self.bus.publish("tts", {"active": active})
        self._publish_state()

    async def _on_transcript(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.state.last_transcript = text
        await self.bus.publish("transcript", {"text": text})
        self._publish_state()
        if self._pending_permission is not None:
            normalized = _strip_accents(text.lower())
            words = set(re.findall(r"[a-z]+", normalized))
            yes = bool(words & {"si", "claro", "dale", "permiso", "adelante", "vale", "ok", "yes", "aprobar", "aprueba"})
            no = bool(words & {"no", "nunca", "rechaza", "rechazar", "cancela", "cancelar", "nel", "stop"})
            if yes and not no:
                try:
                    await self.reply_permission(str(self._pending_permission.get("id")), "once")
                except Exception as exc:
                    LOG.warning("No se pudo aprobar el permiso: %s", exc)
                return
            if no and not yes:
                try:
                    await self.reply_permission(str(self._pending_permission.get("id")), "reject")
                except Exception as exc:
                    LOG.warning("No se pudo rechazar el permiso: %s", exc)
                return
            if self.state.voice_reply_enabled and self.voice is not None and self.voice.available:
                await self.voice.speak("¿Sí o no?")
            return

        if self.cfg.voice.wake_word_required and self.cfg.voice.wake_word:
            found, command = extract_wake_word(text, self.cfg.voice.wake_word)
            if not found and time.time() >= self._wake_followup_until:
                LOG.debug("Ignorando voz sin palabra clave: %s", text)
                return
            if found and not command:
                self._wake_followup_until = time.time() + self.cfg.voice.wake_followup_seconds
                if self.state.voice_reply_enabled and self.voice is not None and self.voice.available:
                    await self.voice.speak("¿Qué quieres?")
                else:
                    self.state.answer = "¿Qué quieres?"
                    self._publish_state()
                return
            if found:
                text = command
            self._wake_followup_until = 0.0

        try:
            await self.ask(text)
        except Exception as exc:
            LOG.error("No se pudo enviar la transcripción: %s", exc)

    async def interrupt(self) -> None:
        if self.state.busy:
            try:
                await self.client.interrupt()
            except Exception:
                LOG.exception("No se pudo interrumpir")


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

    async def reset_session(_: web.Request) -> web.Response:
        session_id = await assistant.reset_session()
        return web.json_response({"ok": True, "session_id": session_id})

    async def permission(request: web.Request) -> web.Response:
        try:
            body = await request.json()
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

    app.router.add_get("/health", health)
    app.router.add_get("/state", state)
    app.router.add_get("/events", events)
    app.router.add_post("/ask", ask)
    app.router.add_post("/explain", explain)
    app.router.add_post("/toggle-screen", toggle_screen)
    app.router.add_post("/toggle-mic", toggle_mic)
    app.router.add_post("/toggle-voice", toggle_voice)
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
    try:
        await assistant.start()
    except Exception as exc:
        LOG.error("No se pudo iniciar el cliente de OpenCode: %s", exc)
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
        await runner.cleanup()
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
        await runner.cleanup()
        await assistant.stop()
    return 0


def main() -> int:
    try:
        return asyncio.run(run())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
