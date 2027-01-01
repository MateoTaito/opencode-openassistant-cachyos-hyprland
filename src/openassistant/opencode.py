from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable
from urllib.parse import quote

import aiohttp

from .config import STATE_DIR

SERVICE_STATUS_RE = re.compile(r"https?://[^\s]+")
LOG = logging.getLogger("openassistant.opencode")


def _terminal_launcher() -> list[str] | None:
    """Comando base de una terminal gráfica disponible, con su opción de ejecución."""
    env_terminal = os.environ.get("TERMINAL", "").strip()
    if env_terminal:
        try:
            parts = shlex.split(env_terminal)
        except ValueError:
            parts = []
        if parts:
            name = Path(parts[0]).name
            if name == "wezterm":
                return [*parts, "start", "--"]
            if name == "gnome-terminal":
                return [*parts, "--"]
            return [*parts, "-e"]
    for name in ("kitty", "foot", "alacritty", "konsole"):
        path = shutil.which(name)
        if path:
            return [path, "-e"]
    path = shutil.which("wezterm")
    if path:
        return [path, "start", "--"]
    path = shutil.which("gnome-terminal")
    if path:
        return [path, "--"]
    return None


def launch_provider_login() -> None:
    """Abre `opencode auth login` en una terminal para añadir proveedores."""
    binary = OpenCodeClient._opencode_binary()
    launcher = _terminal_launcher()
    if launcher is None:
        raise RuntimeError("No se encontró una terminal instalada para agregar proveedores.")
    try:
        subprocess.Popen(
            [*launcher, binary, "auth", "login"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        raise RuntimeError(f"No se pudo abrir la terminal: {exc}") from exc


class OpenCodeError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"OpenCode HTTP {status}: {message}")
        self.status = status
        self.message = message


class OpenCodeClient:
    def __init__(
        self,
        model: tuple[str, str, str | None],
        agent: str,
        workdir: Path,
        session_title: str,
        on_session_reset: Callable[[str, str], Awaitable[Any]] | None = None,
    ) -> None:
        self.provider_id, self.model_id, self.variant = model
        self.agent = agent
        self.workdir = workdir
        self.session_title = session_title
        self._on_session_reset = on_session_reset
        self.url = ""
        self.password = ""
        self._session: aiohttp.ClientSession | None = None
        self.session_id = ""
        self._session_file = STATE_DIR / "session.json"
        self._load_session_id()

    @staticmethod
    def _read_password() -> str:
        candidates = [
            Path(os.environ.get("OPENCODE_CONFIG", Path.home() / ".config" / "opencode")) / "service.json",
            Path.home() / ".config" / "opencode" / "service.json",
        ]
        for path in candidates:
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            password = data.get("password")
            if isinstance(password, str) and password:
                return password
        raise RuntimeError("No se encontró la contraseña del servicio OpenCode (~/.config/opencode/service.json)")

    @staticmethod
    def _opencode_binary() -> str:
        binary = shutil.which("opencode")
        if binary:
            return binary
        fallback = Path.home() / ".opencode" / "bin" / "opencode"
        if fallback.exists():
            return str(fallback)
        raise RuntimeError("No encuentro el binario 'opencode' en PATH ni en ~/.opencode/bin")

    @classmethod
    def _run_service_command(cls, subcommand: str, timeout: float = 30) -> str:
        try:
            result = subprocess.run(
                [cls._opencode_binary(), "service", subcommand],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"No se pudo ejecutar 'opencode service {subcommand}'") from exc
        return ((result.stdout or "") + "\n" + (result.stderr or "")).strip()

    @classmethod
    def reload_config(cls, timeout: float = 20) -> None:
        try:
            result = subprocess.run(
                [cls._opencode_binary(), "reload"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            LOG.warning("No se pudo recargar OpenCode: %s", exc)
            return
        if result.returncode != 0:
            detail = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
            LOG.warning("No se pudo recargar OpenCode: %s", detail[:300])

    @classmethod
    def _discover_url(cls) -> str:
        output = cls._run_service_command("status", timeout=10)
        match = SERVICE_STATUS_RE.search(output)
        if match:
            return match.group(0).rstrip("/")

        # Al iniciar sesión el servicio interno de OpenCode suele estar parado.
        # Lo arrancamos explícitamente en vez de depender de que el usuario abra
        # una TUI. `opencode service start` es idempotente.
        started = cls._run_service_command("start", timeout=45)
        match = SERVICE_STATUS_RE.search(started)
        if match:
            return match.group(0).rstrip("/")
        time.sleep(1)
        output = cls._run_service_command("status", timeout=10)
        match = SERVICE_STATUS_RE.search(output)
        if match:
            return match.group(0).rstrip("/")
        raise RuntimeError(
            "No se pudo iniciar el servicio OpenCode: "
            + (started or output).strip()[:300]
        )

    async def start(self) -> None:
        self.url = await asyncio.to_thread(self._discover_url)
        self.password = await asyncio.to_thread(self._read_password)
        auth = aiohttp.BasicAuth("opencode", self.password)
        self._session = aiohttp.ClientSession(auth=auth, timeout=aiohttp.ClientTimeout(total=None))
        await self.ensure_session()

    def set_model(self, model: tuple[str, str, str | None]) -> None:
        self.provider_id, self.model_id, self.variant = model

    async def models(self, timeout: float = 15) -> list[dict[str, Any]]:
        response = await self.request("GET", "/api/model", timeout=timeout)
        data = response.get("data", response) if isinstance(response, dict) else response
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("OpenCodeClient no iniciado")
        return self._session

    def _load_session_id(self) -> None:
        try:
            data = json.loads(self._session_file.read_text())
        except (OSError, ValueError):
            return
        session_id = data.get("session_id")
        if isinstance(session_id, str) and session_id.startswith("ses_"):
            self.session_id = session_id

    def _save_session_id(self) -> None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._session_file.write_text(json.dumps({"session_id": self.session_id, "title": self.session_title}, indent=2))
        try:
            os.chmod(self._session_file, 0o600)
        except OSError:
            pass

    async def request(self, method: str, path: str, body: Any = None, timeout: float = 60) -> Any:
        async with self.session.request(method, self.url + path, json=body, timeout=timeout) as response:
            text = await response.text()
            if response.status >= 400:
                raise OpenCodeError(response.status, text[:2000])
            if not text:
                return None
            try:
                return json.loads(text)
            except ValueError:
                return text

    async def retire(self, session_id: str, reason: str) -> None:
        """Leave the original archived in OpenCode if a local backup is unavailable."""
        if not self._on_session_reset:
            return
        try:
            backup = await self._on_session_reset(session_id, reason)
            if backup is not None:
                await self.request("DELETE", f"/api/session/{session_id}", timeout=20)
        except Exception:
            LOG.warning("Se conserva la sesión anterior en OpenCode", exc_info=True)

    async def ensure_session(self) -> str:
        if self.session_id:
            try:
                response = await self.request("GET", f"/api/session/{self.session_id}", timeout=15)
                data = response.get("data", response) if isinstance(response, dict) else response
                current = data.get("model") if isinstance(data, dict) else None
                same_model = (
                    isinstance(current, dict)
                    and current.get("providerID") == self.provider_id
                    and current.get("id") == self.model_id
                    and (current.get("variant") or None) == (self.variant or None)
                )
                if not same_model:
                    # El modelo de una sesión no se puede cambiar en caliente.
                    # Si la config cambió, se descarta la sesión anterior.
                    LOG.info(
                        "La sesión %s usa otro modelo (%s); se crea una nueva",
                        self.session_id,
                        current,
                    )
                    old_session = self.session_id
                    self.session_id = ""
                    await self.retire(old_session, "Cambio de modelo")
                else:
                    try:
                        await self.request("PATCH", f"/api/session/{self.session_id}", {"archived": True}, timeout=15)
                    except Exception:
                        pass
                    return self.session_id
            except OpenCodeError as exc:
                if exc.status != 404:
                    raise
                self.session_id = ""
            except Exception:
                self.session_id = ""

        model: dict[str, Any] = {"providerID": self.provider_id, "id": self.model_id}
        if self.variant:
            model["variant"] = self.variant
        body = {
            "title": self.session_title,
            "agent": self.agent,
            "model": model,
            "location": {"directory": str(self.workdir)},
            "metadata": {"openassistant": True},
        }
        response = await self.request("POST", "/api/session", body, timeout=30)
        data = response.get("data", response) if isinstance(response, dict) else response
        session_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(session_id, str) or not session_id.startswith("ses_"):
            raise RuntimeError(f"OpenCode no devolvió una sesión válida: {response!r}")
        self.session_id = session_id
        self._save_session_id()
        try:
            await self.request("PATCH", f"/api/session/{session_id}", {"archived": True}, timeout=15)
        except Exception:
            pass
        return session_id

    async def prompt(self, text: str, files: list[dict[str, Any]] | None = None) -> Any:
        body: dict[str, Any] = {"text": text}
        if files:
            body["files"] = files
        return await self.request("POST", f"/api/session/{self.session_id}/prompt", body, timeout=30)

    async def temporary(self, role: str, model: str, *, execute: bool = False) -> OpenCodeClient:
        """Share the HTTP transport, never the primary session ID or its saved file."""
        name, _, variant = model.partition("#")
        provider, ident = name.split("/", 1)
        ref = {"providerID": provider, "id": ident}
        if variant:
            ref["variant"] = variant
        created = await self.request(
            "POST",
            "/api/session",
            {
                "title": f"OpenAssistant · {role}",
                "model": ref,
                "location": {"directory": str(self.workdir)},
                **({"agent": self.agent} if execute else
                   {"permissions": [{"action": "*", "resource": "*", "effect": "deny"}]}),
                "metadata": {"openassistant_role": role},
            },
        )
        sid = created["data"]["id"]
        if not sid.startswith("ses_") or sid == self.session_id:
            raise ValueError("Sesión auxiliar inválida")
        try:
            await self.request("PATCH", f"/api/session/{sid}", {"archived": True})
        except BaseException:
            await self.request("DELETE", f"/api/session/{sid}", timeout=10)
            raise
        client = copy.copy(self)
        client.session_id = sid
        client.set_model((provider, ident, variant or None))
        return client

    async def discard(self, temporary: OpenCodeClient) -> None:
        sid = temporary.session_id
        if not sid.startswith("ses_") or sid == self.session_id:
            raise ValueError("Sesión auxiliar inválida")
        try:
            await self.request("DELETE", f"/api/session/{sid}", timeout=10)
        except Exception:
            LOG.warning("No se pudo limpiar una sesión auxiliar")

    async def advise(self, role: str, model: str, prompt: str, files=None) -> dict[str, Any]:
        """One transient generation without tools or previous turns."""
        temporary = await self.temporary(role, model)
        try:
            body = {"prompt": prompt}
            if files:
                body["files"] = files
            response = await self.request(
                "POST", f"/api/session/{temporary.session_id}/generate", body, timeout=90
            )
            return response["data"]
        finally:
            await self.discard(temporary)

    async def session_messages(self, session_id: str, limit: int | None = 20) -> list[dict[str, Any]]:
        if not session_id:
            return []
        messages = []
        seen = set()
        query = "order=desc"
        while True:
            response = await self.request(
                "GET", f"/api/session/{session_id}/message?{query}&limit={limit or 100}", timeout=20
            )
            data = response.get("data") if isinstance(response, dict) else response
            if not isinstance(data, list):
                raise ValueError("Página de conversación inválida")
            messages.extend(data)
            if limit is not None or not data:
                return messages
            if not isinstance(response, dict) or "cursor" not in response:
                raise ValueError("No se puede verificar la paginación de la conversación")
            cursor = response["cursor"].get("next")
            if not cursor:
                return messages
            if cursor in seen:
                raise ValueError("Cursor de conversación repetido")
            seen.add(cursor)
            query = "cursor=" + quote(cursor, safe="")

    async def messages(self, limit: int = 20) -> list[dict[str, Any]]:
        return await self.session_messages(self.session_id, limit=limit)

    @staticmethod
    def message_text(message: dict[str, Any]) -> str:
        parts: list[str] = []
        for item in message.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str) and text:
                    parts.append(text)
        return "\n".join(parts).strip()

    async def latest_assistant_text(self) -> str:
        for message in await self.messages(limit=30):
            if message.get("type") != "assistant":
                continue
            text = self.message_text(message)
            if text:
                return text
        return ""

    async def permission_reply(self, request_id: str, decision: str) -> None:
        if decision not in {"once", "reject"}:
            raise ValueError("decision must be once or reject")
        await self.request(
            "POST",
            f"/api/session/{self.session_id}/permission/{request_id}/reply",
            {"decision": decision},
            timeout=20,
        )

    async def pending_permissions(self) -> list[dict[str, Any]]:
        response = await self.request("GET", f"/api/session/{self.session_id}/permission", timeout=15)
        data = response.get("data", response) if isinstance(response, dict) else response
        return data if isinstance(data, list) else []

    async def interrupt(self) -> None:
        await self.request("POST", f"/api/session/{self.session_id}/interrupt", {}, timeout=15)

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        """Yield OpenCode SSE events forever, reconnecting on failure."""
        while True:
            try:
                headers = {"Accept": "text/event-stream"}
                async with self.session.get(self.url + "/api/event", headers=headers, timeout=None) as response:
                    if response.status >= 400:
                        body = await response.text()
                        raise OpenCodeError(response.status, body[:500])
                    async for raw in response.content:
                        line = raw.decode("utf-8", errors="replace").strip()
                        if not line or line.startswith(":") or not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if not payload:
                            continue
                        try:
                            event = json.loads(payload)
                        except ValueError:
                            continue
                        if isinstance(event, dict):
                            yield event
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(2)
