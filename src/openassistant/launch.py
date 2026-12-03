from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class DesktopApp:
    desktop_id: str
    name: str
    exec_line: str
    terminal: bool
    path: Path


def _desktop_dirs() -> list[Path]:
    home = Path.home()
    dirs = [
        home / ".local" / "share" / "applications",
        home / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    ]
    for base in os.environ.get("XDG_DATA_DIRS", "").split(":"):
        if base:
            dirs.append(Path(base) / "applications")
    seen: set[Path] = set()
    result: list[Path] = []
    for path in dirs:
        resolved = path.expanduser()
        if resolved not in seen and resolved.exists():
            seen.add(resolved)
            result.append(resolved)
    return result


def _parse_desktop(path: Path) -> DesktopApp | None:
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return None
    in_entry = False
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            in_entry = line == "[Desktop Entry]"
            continue
        if not in_entry or not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in {"Type", "Name", "Name[es]", "GenericName", "GenericName[es]", "Exec", "NoDisplay", "Terminal", "OnlyShowIn"}:
            values.setdefault(key, value)
    if values.get("Type", "Application") != "Application":
        return None
    if values.get("NoDisplay", "").lower() == "true":
        return None
    exec_line = values.get("Exec", "").strip()
    if not exec_line:
        return None
    only = values.get("OnlyShowIn", "")
    if only and "Hyprland" not in only.split(";"):
        return None
    name = values.get("Name[es]") or values.get("Name") or path.stem
    return DesktopApp(
        desktop_id=path.stem,
        name=name,
        exec_line=exec_line,
        terminal=values.get("Terminal", "").lower() == "true",
        path=path,
    )


def _apps() -> list[DesktopApp]:
    result: list[DesktopApp] = []
    for directory in _desktop_dirs():
        for path in sorted(directory.glob("*.desktop")):
            app = _parse_desktop(path)
            if app is not None:
                result.append(app)
    return result


def _score(query: str, app: DesktopApp) -> int:
    q = query.lower().strip()
    haystacks = [app.name.lower(), app.desktop_id.lower(), app.exec_line.lower()]
    if not q:
        return 0
    if q == app.desktop_id.lower() or q == app.name.lower():
        return 100
    if any(h.startswith(q) for h in haystacks):
        return 80
    if any(q in h for h in haystacks):
        return 50
    tokens = [t for t in re.split(r"\s+", q) if t]
    if tokens and all(any(t in h for h in haystacks) for t in tokens):
        return 30
    return 0


def _clean_exec(exec_line: str) -> list[str]:
    # Desktop Exec lines are not shell lines. Strip field codes and quote safely.
    try:
        parts = shlex.split(exec_line, posix=True)
    except ValueError:
        parts = exec_line.split()
    return [part for part in parts if not re.fullmatch(r"%[fFuUdDnNickvm]", part) and "%" not in part]


def launch(app: DesktopApp) -> int:
    args = _clean_exec(app.exec_line)
    if not args:
        print(f"La entrada {app.desktop_id} no tiene un Exec válido.", file=sys.stderr)
        return 1
    if app.terminal:
        terminal = os.environ.get("TERMINAL") or shutil.which("kitty") or shutil.which("foot") or shutil.which("alacritty")
        if terminal:
            args = [terminal, "-e", *args]
    command = " ".join(shlex.quote(part) for part in args)
    if shutil.which("hyprctl"):
        # La app no debe heredar la tubería del shell que invocó al agente:
        # si no, `| tail` o el propio tool quedan esperando a que cierre.
        detached = command + " >/dev/null 2>&1 &"
        result = subprocess.run(["hyprctl", "dispatch", "exec", "--", detached], capture_output=True, text=True)
        if result.returncode == 0:
            print(f"Lanzado: {app.name}")
            return 0
    try:
        subprocess.Popen(
            args,
            start_new_session=True,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        print(f"No se pudo lanzar {app.name}: {exc}", file=sys.stderr)
        return 1
    print(f"Lanzado: {app.name}")
    return 0


def main() -> int:
    args = sys.argv[1:]
    list_only = "--list" in args
    args = [arg for arg in args if arg != "--list"]
    query = " ".join(args).strip()
    if not query:
        print("Uso: openassistant-launch [--list] <aplicación>", file=sys.stderr)
        return 2
    scored = sorted(
        ((_score(query, app), app) for app in _apps()),
        key=lambda item: (-item[0], item[1].name.lower()),
    )
    matches = [app for score, app in scored if score > 0]
    if not matches:
        print(f"No encontré una aplicación instalada que coincida con: {query}", file=sys.stderr)
        return 1
    if list_only:
        for app in matches[:12]:
            print(f"{app.name} ({app.desktop_id})")
        return 0
    # Prefer exact duplicates from user dirs.
    top = matches[0]
    if len(matches) > 1 and scored[1][0] == scored[0][0] and matches[1].name.lower() == top.name.lower():
        pass
    elif len(matches) > 1 and scored[1][0] >= 80 and scored[0][0] < 100:
        print("Candidatos:", file=sys.stderr)
        for app in matches[:8]:
            print(f"  - {app.name} ({app.desktop_id})", file=sys.stderr)
        return 2
    return launch(top)


if __name__ == "__main__":
    raise SystemExit(main())
