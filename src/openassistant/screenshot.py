from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from .config import Config, RUNTIME_DIR


def _run(args: list[str], timeout: float = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def active_window_context() -> str:
    try:
        result = _run(["hyprctl", "activewindow", "-j"], timeout=3)
        if result.returncode != 0:
            return ""
        data = json.loads(result.stdout or "{}")
        title = (data.get("title") or "").strip()
        klass = (data.get("class") or "").strip()
        # Solo el nombre de la aplicación: el título puede contener información
        # sensible y la captura ya da el contexto visual.
        if klass:
            return f"Aplicación activa: {klass}"
        if title:
            return "Aplicación activa: ventana sin clase"
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return ""


def focused_output() -> str | None:
    try:
        result = _run(["hyprctl", "monitors", "-j"], timeout=3)
        monitors = json.loads(result.stdout or "[]")
        for monitor in monitors:
            if monitor.get("focused"):
                name = monitor.get("name")
                return name if isinstance(name, str) else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def capture_screen(cfg: Config) -> Path | None:
    if not cfg.screen.enabled or cfg.screen.mode == "off":
        return None
    outdir = Path(tempfile.gettempdir()) / "openassistant"
    outdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if outdir.is_symlink() or outdir.stat().st_uid != os.getuid():
        return None
    try:
        os.chmod(outdir, 0o700)
        fd, name = tempfile.mkstemp(dir=outdir, prefix="screen-", suffix=".jpg")
        os.close(fd)
    except OSError:
        return None
    path = Path(name)
    args = ["grim", "-t", "jpeg", "-q", str(cfg.screen.quality)]
    if cfg.screen.capture == "focused":
        output = focused_output()
        if output:
            args += ["-o", output]
    args.append(str(path))
    try:
        result = _run(args, timeout=10)
        if result.returncode == 0 and path.stat().st_size > 0:
            return path
    except (OSError, subprocess.TimeoutExpired):
        pass
    path.unlink(missing_ok=True)
    return None


async def capture_for_turn(cfg, capture=capture_screen):
    # Cancelling to_thread doesn't stop grim. Keep ownership of its output until it exits.
    task = asyncio.create_task(asyncio.to_thread(capture, cfg))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        def remove(future):
            if not future.cancelled() and not future.exception() and (image := future.result()):
                image.unlink(missing_ok=True)

        task.add_done_callback(remove)
        raise


def cleanup_screenshots(cfg: Config, keep: Path | None = None) -> None:
    if cfg.screen.keep_screenshots:
        return
    outdir = Path(tempfile.gettempdir()) / "openassistant"
    if not outdir.exists() or outdir.is_symlink() or outdir.stat().st_uid != os.getuid():
        return
    now = time.time()
    for path in outdir.glob("screen-*.jpg"):
        if keep is not None and path == keep:
            continue
        try:
            if now - path.stat().st_mtime > 300:
                path.unlink(missing_ok=True)
        except OSError:
            pass


def prompt_with_context(
    text: str,
    screenshot: Path | None,
    cfg: Config,
    extra_context: str = "",
    *,
    window: str | None = None,
) -> str:
    lines: list[str] = []
    if window is None:
        window = active_window_context()
    if window:
        lines.append(window)
    if screenshot is not None:
        lines.append("El usuario adjunta una captura actual de su pantalla (todos los monitores).")
    elif cfg.screen.enabled:
        lines.append("La captura de pantalla está desactivada o no disponible.")
    if extra_context:
        lines.append(extra_context)
    if lines:
        return "\n".join(lines) + "\n\n" + text
    return text


def _bridge_info() -> dict[str, Any] | None:
    candidate = RUNTIME_DIR / "bridge.json"
    try:
        data = json.loads(candidate.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _daemon_state() -> dict[str, Any] | None:
    info = _bridge_info()
    if not info:
        return None
    request = urllib.request.Request(
        str(info.get("url", "")).rstrip("/") + "/state",
        headers={"Authorization": "Bearer " + str(info.get("token", ""))},
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            data = json.loads(response.read().decode())
    except Exception:
        return None
    return data.get("data", data) if isinstance(data, dict) else None


def main() -> int:
    from .config import load_config

    cfg = load_config()
    state = _daemon_state()
    if state is not None and not state.get("screen_enabled", True):
        print("La captura de pantalla está desactivada (Alt+X).", file=sys.stderr)
        return 2
    path = capture_screen(cfg)
    if path is None:
        print("No se pudo capturar la pantalla.", file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
