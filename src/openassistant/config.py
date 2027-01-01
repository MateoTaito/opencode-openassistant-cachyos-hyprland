from __future__ import annotations

import os
import re
import tempfile
import threading
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HOME = Path.home()
STT_BACKENDS = ("whisper", "tinyasr")
CONFIG_PATH = Path(
    os.environ.get("OPENASSISTANT_CONFIG", HOME / ".config" / "openassistant" / "config.toml")
).expanduser()
STATE_DIR = Path(
    os.environ.get("OPENASSISTANT_STATE_DIR", HOME / ".local" / "state" / "openassistant")
).expanduser()
RUNTIME_DIR = Path(
    os.environ.get("OPENASSISTANT_RUNTIME_DIR", Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "openassistant")
).expanduser()
SCRIPTS_DIR = Path(
    os.environ.get("OPENASSISTANT_SCRIPTS_DIR", HOME / ".local" / "share" / "openassistant" / "scripts")
).expanduser()
PAST_SESSIONS_DIR = Path(
    os.environ.get("OPENASSISTANT_PAST_SESSIONS_DIR", STATE_DIR / "past_sesions")
).expanduser()


def _expand(path: str | Path) -> Path:
    return Path(path).expanduser()


def _merge(base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


@dataclass(slots=True)
class AssistantConfig:
    # DeepSeek V4.1 Flash 1017 no ofrece variante "none"; "low" es la más baja.
    model: str = "opencode-go/deepseek-v4.1-flash#low"
    agent: str = "openassistant"
    workdir: str = str(HOME)
    max_lines: int = 2
    max_chars: int = 240
    language: str = "es"
    executive_mode: bool = True
    end_marker: str = "Cambio."
    session_title: str = "OpenAssistant"
    steps: int = 24
    response_timeout_s: int = 300
    max_actions: int = 160
    task_timeout_s: int = 1200
    queue_size: int = 4


@dataclass(slots=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765


@dataclass(slots=True)
class ScreenConfig:
    enabled: bool = True
    mode: str = "on_demand"  # on_demand | off
    capture: str = "all"  # all | focused
    quality: int = 85
    scale: float = 1.0
    keep_screenshots: bool = False


@dataclass(slots=True)
class VoiceConfig:
    enabled: bool = False
    mic_node: str = ""
    fallback_to_default: bool = True
    stt_backend: str = "whisper"
    stt_model: str = "small"
    stt_language: str = "es"
    tts_engine: str = "piper"
    tts_voice: str = "es_ES-davefx-medium"
    vad_silence_ms: int = 700
    vad_threshold: int = 300
    pause_while_speaking: bool = True
    sample_rate: int = 16000
    # Si es true, el micrófono solo captura mientras se mantiene Alt+|.
    push_to_talk: bool = False
    # Reservado para una futura palabra clave; el filtro actual está desactivado.
    wake_word: str = ""
    wake_word_required: bool = False
    wake_followup_seconds: int = 0


@dataclass(slots=True)
class MemoryConfig:
    enabled: bool = True
    auto_save: bool = True
    save_searches: bool = True
    max_entries: int = 200
    context_entries: int = 4


@dataclass(slots=True)
class LearningConfig:
    mode: str = "off"
    model: str = ""
    supervisor: str = ""
    supervisor_mode: str = "resolve"


@dataclass(slots=True)
class SecurityConfig:
    task_permissions: bool = True


@dataclass(slots=True)
class NotesConfig:
    enabled: bool = True
    stale_days: int = 3


@dataclass(slots=True)
class PrivacyConfig:
    log_prompts: bool = False
    keep_audio: bool = False


@dataclass(slots=True)
class HotkeysConfig:
    screen: str = "ALT+X"
    panel: str = "ALT+Z"
    mic: str = "ALT+C"
    voice: str = "ALT+V"
    reset: str = "ALT+B"
    interrupt: str = "ALT+N"
    ptt: str = "ALT+|"


@dataclass(slots=True)
class Config:
    assistant: AssistantConfig = field(default_factory=AssistantConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    screen: ScreenConfig = field(default_factory=ScreenConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    learning: LearningConfig = field(default_factory=LearningConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    notes: NotesConfig = field(default_factory=NotesConfig)
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)
    hotkeys: HotkeysConfig = field(default_factory=HotkeysConfig)

    @property
    def workdir(self) -> Path:
        return _expand(self.assistant.workdir)

    @property
    def model(self) -> tuple[str, str, str | None]:
        value = self.assistant.model
        variant: str | None = None
        if "#" in value:
            value, variant = value.split("#", 1)
        if "/" not in value:
            raise ValueError(f"model must look like provider/model#variant, got {self.assistant.model!r}")
        provider, model = value.split("/", 1)
        return provider, model, variant


DEFAULTS: dict[str, Any] = {
    "assistant": {
        "model": "opencode-go/deepseek-v4.1-flash#low",
        "agent": "openassistant",
        "workdir": str(HOME),
        "max_lines": 2,
        "max_chars": 240,
        "language": "es",
        "executive_mode": True,
        "end_marker": "Cambio.",
        "session_title": "OpenAssistant",
        "steps": 24,
        "response_timeout_s": 300,
        "max_actions": 160,
        "task_timeout_s": 1200,
        "queue_size": 4,
    },
    "server": {"host": "127.0.0.1", "port": 8765},
    "screen": {
        "enabled": True,
        "mode": "on_demand",
        "capture": "all",
        "quality": 85,
        "scale": 1.0,
        "keep_screenshots": False,
    },
    "voice": {
        "enabled": False,
        "mic_node": "",
        "fallback_to_default": True,
        "stt_backend": "whisper",
        "stt_model": "small",
        "stt_language": "es",
        "tts_engine": "piper",
        "tts_voice": "es_ES-davefx-medium",
        "vad_silence_ms": 700,
        "vad_threshold": 300,
        "pause_while_speaking": True,
        "sample_rate": 16000,
        "push_to_talk": False,
        "wake_word": "",
        "wake_word_required": False,
        "wake_followup_seconds": 0,
    },
    "memory": {
        "enabled": True,
        "auto_save": True,
        "save_searches": True,
        "max_entries": 200,
        "context_entries": 4,
    },
    "learning": {"mode": "off", "model": "", "supervisor": "", "supervisor_mode": "resolve"},
    "security": {"task_permissions": True},
    "notes": {"enabled": True, "stale_days": 3},
    "privacy": {"log_prompts": False, "keep_audio": False},
    "hotkeys": {
        "screen": "ALT+X",
        "panel": "ALT+Z",
        "mic": "ALT+C",
        "voice": "ALT+V",
        "reset": "ALT+B",
        "interrupt": "ALT+N",
        "ptt": "ALT+|",
    },
}


def load_config(path: Path | None = None) -> Config:
    config_path = (path or CONFIG_PATH).expanduser()
    raw: dict[str, Any] = {}
    if config_path.exists():
        with config_path.open("rb") as fh:
            raw = tomllib.load(fh)
    data = _merge(DEFAULTS, raw)
    cfg = Config(
        assistant=AssistantConfig(**data["assistant"]),
        server=ServerConfig(**data["server"]),
        screen=ScreenConfig(**data["screen"]),
        voice=VoiceConfig(**data["voice"]),
        memory=MemoryConfig(**data["memory"]),
        learning=LearningConfig(**data["learning"]),
        security=SecurityConfig(**data["security"]),
        notes=NotesConfig(**data["notes"]),
        privacy=PrivacyConfig(**data["privacy"]),
        hotkeys=HotkeysConfig(**data["hotkeys"]),
    )
    if cfg.screen.mode not in {"on_demand", "off"}:
        raise ValueError("screen.mode must be 'on_demand' or 'off'")
    if cfg.screen.capture not in {"all", "focused"}:
        raise ValueError("screen.capture must be 'all' or 'focused'")
    if not (0 <= cfg.screen.quality <= 100):
        raise ValueError("screen.quality must be 0..100")
    if cfg.voice.stt_backend not in STT_BACKENDS:
        raise ValueError("voice.stt_backend must be 'whisper' or 'tinyasr'")
    for key in ("mode", "model", "supervisor", "supervisor_mode"):
        validate_learning(key, getattr(cfg.learning, key))
    if type(cfg.security.task_permissions) is not bool:
        raise ValueError("security.task_permissions debe ser booleano")
    for value in (cfg.assistant.max_actions, cfg.assistant.task_timeout_s, cfg.assistant.steps):
        if type(value) is not int or value < 1:
            raise ValueError("Límites de tarea inválidos")
    if cfg.memory.context_entries < 0 or cfg.memory.max_entries < 1:
        raise ValueError("Límites de memoria inválidos")
    if cfg.notes.stale_days < 1:
        raise ValueError("notes.stale_days must be >= 1")
    return cfg


_MODEL_VALUE_RE = re.compile(
    r"^[A-Za-z0-9._-]+/[A-Za-z0-9._:-]+(?:#[A-Za-z0-9._-]+)?$"
)
_SECTION_RE = re.compile(r"^\s*\[\s*([^\[\]]+?)\s*\]\s*(?:#.*)?$")
_CONFIG_WRITE_LOCK = threading.Lock()


def validate_learning(key: str, value: str) -> None:
    if not isinstance(value, str) or key not in {"mode", "model", "supervisor", "supervisor_mode"}:
        raise ValueError("Ajuste de aprendizaje inválido")
    if key == "mode":
        if value not in ("off", "once", "continuous"):
            raise ValueError("Usa off, once o continuous")
    elif key == "supervisor_mode":
        if value not in ("advise", "resolve", "replace"):
            raise ValueError("Usa advise, resolve o replace")
    elif value and not _MODEL_VALUE_RE.fullmatch(value):
        raise ValueError("Modelo inválido")


def write_learning(key: str, value: str, path: Path | None = None) -> Path:
    validate_learning(key, value)
    return _write_config_scalar("learning", key, f'"{value}"', path)


def write_task_permissions(value: bool, path: Path | None = None) -> Path:
    if type(value) is not bool:
        raise ValueError("Se esperaba un valor booleano")
    return _write_config_scalar("security", "task_permissions", str(value).lower(), path)


def write_task_limit(key: str, value: int, path: Path | None = None) -> Path:
    maxima = {"max_actions": 500, "task_timeout_s": 7200}
    if key not in maxima or type(value) is not int or not 1 <= value <= maxima[key]:
        raise ValueError("Límite de tarea inválido")
    return _write_config_scalar("assistant", key, str(value), path)


def _write_config_scalar(
    target_section: str, key: str, literal: str, path: Path | None = None
) -> Path:
    """Actualiza una clave de una sección de config.toml conservando el resto."""
    # Los cambios de modelo, PTT y transcripción pueden terminar en hilos distintos.
    with _CONFIG_WRITE_LOCK:
        return _replace_config_scalar(target_section, key, literal, path)


def _replace_config_scalar(
    target_section: str, key: str, literal: str, path: Path | None
) -> Path:
    config_path = (path or CONFIG_PATH).expanduser()
    try:
        text = config_path.read_text()
    except FileNotFoundError:
        text = EXAMPLE_CONFIG
    lines = text.splitlines(keepends=True)
    key_re = re.compile(rf"^(\s*){re.escape(key)}\s*=")
    section = ""
    section_start: int | None = None
    replaced = False
    for index, line in enumerate(lines):
        section_match = _SECTION_RE.match(line.rstrip("\r\n"))
        if section_match:
            section = section_match.group(1).strip()
            if section == target_section and section_start is None:
                section_start = index
            continue
        if section != target_section:
            continue
        key_match = key_re.match(line)
        if key_match:
            newline = line[len(line.rstrip("\r\n")):] or "\n"
            lines[index] = f"{key_match.group(1)}{key} = {literal}{newline}"
            replaced = True
            break
    if not replaced:
        if section_start is None:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += "\n"
            lines.extend([f"\n[{target_section}]\n", f"{key} = {literal}\n"])
        else:
            header = lines[section_start]
            newline = header[len(header.rstrip("\r\n")):] or "\n"
            if not header.endswith(("\n", "\r")):
                lines[section_start] = header + newline
            lines.insert(section_start + 1, f"{key} = {literal}{newline}")

    config_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = config_path.stat().st_mode & 0o777
    except OSError:
        mode = 0o600
    fd, tmp_name = tempfile.mkstemp(prefix=config_path.name + ".", dir=config_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write("".join(lines))
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, config_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return config_path


def write_model_config(value: str, path: Path | None = None) -> Path:
    """Actualiza solo assistant.model en config.toml, conservando el resto."""
    if not _MODEL_VALUE_RE.fullmatch(value):
        raise ValueError(f"modelo inválido: {value!r}")
    return _write_config_scalar("assistant", "model", f'"{value}"', path)


def write_voice_push_to_talk(enabled: bool, path: Path | None = None) -> Path:
    """Actualiza voice.push_to_talk en config.toml conservando el resto."""
    literal = "true" if enabled else "false"
    return _write_config_scalar("voice", "push_to_talk", literal, path)


def write_voice_stt_backend(backend: str, path: Path | None = None) -> Path:
    if backend not in STT_BACKENDS:
        raise ValueError("Motor de transcripción inválido")
    return _write_config_scalar("voice", "stt_backend", f'"{backend}"', path)


def ensure_dirs() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    PAST_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(STATE_DIR, 0o700)
        os.chmod(RUNTIME_DIR, 0o700)
        os.chmod(SCRIPTS_DIR, 0o700)
        os.chmod(PAST_SESSIONS_DIR, 0o700)
    except OSError:
        pass


EXAMPLE_CONFIG = """# OpenAssistant configuration
# Model used by the hidden OpenCode session. Variant is optional: provider/model#variant.
[assistant]
# DeepSeek V4.1 Flash 1017 no ofrece variante "none"; "low" es la más baja.
model = "opencode-go/deepseek-v4.1-flash#low"
agent = "openassistant"
workdir = "~"
max_lines = 2
max_chars = 240
language = "es"
executive_mode = true
end_marker = "Cambio."
session_title = "OpenAssistant"
steps = 24
response_timeout_s = 300
max_actions = 160
task_timeout_s = 1200
queue_size = 4

[server]
host = "127.0.0.1"
port = 8765

[screen]
# The red dot. on_demand captures a screenshot when you ask something.
enabled = true
mode = "on_demand"
capture = "all"          # all | focused
quality = 85
scale = 1.0
keep_screenshots = false

[voice]
# The blue dot. Phase 2 installs the local STT/TTS stack and turns this on.
enabled = true
# Vacío = source por defecto del sistema; o el nombre exacto de `pactl list short sources`.
mic_node = ""
fallback_to_default = true
# whisper (predeterminado) | tinyasr (experimental). stt_model solo afecta a Whisper.
stt_backend = "whisper"
stt_model = "small"
stt_language = "es"
tts_engine = "piper"
tts_voice = "es_ES-davefx-medium"
vad_silence_ms = 700
vad_threshold = 300
pause_while_speaking = true
sample_rate = 16000
# Si es true, el micrófono solo captura mientras se mantiene Alt+|.
push_to_talk = false

[memory]
enabled = true
auto_save = true
save_searches = true
max_entries = 200
context_entries = 4

[learning]
mode = "off"
model = ""
supervisor = ""
supervisor_mode = "resolve"

[security]
task_permissions = true

[privacy]
log_prompts = false
keep_audio = false

[hotkeys]
screen = "ALT+X"
panel = "ALT+Z"
mic = "ALT+C"
voice = "ALT+V"
reset = "ALT+B"
interrupt = "ALT+N"
ptt = "ALT+|"
"""
