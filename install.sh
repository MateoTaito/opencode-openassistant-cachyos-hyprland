#!/usr/bin/env bash
# OpenAssistant installer for CachyOS / Arch + Hyprland + Noctalia.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$HOME/.local/share/openassistant"
VENV="$APP_DIR/venv"
CONFIG_DIR="$HOME/.config/openassistant"
CONFIG_FILE="$CONFIG_DIR/config.toml"
AGENT_DIR="$HOME/.config/opencode/agents"
AGENT_FILE="$AGENT_DIR/openassistant.md"
SKILL_DIR="$HOME/.config/opencode/skills/openassistant-editor"
PLUGIN_DIR="$HOME/.local/share/noctalia/plugins/openassistant"
SYSTEMD_DIR="$HOME/.config/systemd/user"
BIN_DIR="$HOME/.local/bin"
HYPR_CONFIG="$HOME/.config/hypr/config/openassistant.lua"
HYPR_MAIN="$HOME/.config/hypr/hyprland.lua"
NOCTALIA_CONFIG="$HOME/.config/noctalia/config.toml"
PLUGIN_ID="mateotaito/openassistant"

SKIP_VOICE=0
SKIP_PACKAGES=0
SKIP_BAR=0

info()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn()  { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()   { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }
have()  { command -v "$1" >/dev/null 2>&1; }
backup() { [ -e "$1" ] && cp -a "$1" "$1.bak.$(date +%s)" || true; }

usage() {
  cat <<EOF
Uso: ./install.sh [opciones]

  --skip-voice       No instala los motores de voz ni activa el micrófono.
  --skip-packages    No intenta instalar paquetes del sistema con pacman.
  --skip-bar         No modifica la barra de Noctalia; muéstrala a mano.
  -h, --help         Muestra esta ayuda.
EOF
}

for arg in "$@"; do
  case "$arg" in
    --skip-voice) SKIP_VOICE=1 ;;
    --skip-packages) SKIP_PACKAGES=1 ;;
    --skip-bar) SKIP_BAR=1 ;;
    -h|--help) usage; exit 0 ;;
    *) die "Opción desconocida: $arg" ;;
  esac
done

[ "$(id -u)" -ne 0 ] || die "Ejecuta el instalador como tu usuario, no como root."
have git || die "Falta git."
have curl || die "Falta curl."
have python3 || die "Falta python3."
have uv || die "Falta uv. Instálalo con: sudo pacman -S uv"

if ! grep -qi 'cachyos\|arch' /etc/os-release 2>/dev/null; then
  warn "No detecté CachyOS/Arch; el instalador está pensado para esa base."
fi
if ! have hyprctl; then
  warn "No detecté Hyprland; los binds no se podrán recargar automáticamente."
fi
if ! have noctalia; then
  warn "No detecté Noctalia; el plugin no se podrá habilitar automáticamente."
fi
if ! have opencode && [ -x "$HOME/.opencode/bin/opencode" ]; then
  export PATH="$HOME/.opencode/bin:$PATH"
fi
if ! have opencode; then
  die "Falta OpenCode en PATH ni en ~/.opencode/bin. Instálalo y vuelve a ejecutar."
fi

if [ "$SKIP_PACKAGES" -eq 0 ] && have pacman; then
  missing=()
  for pkg in grim libnotify pipewire pipewire-pulse; do
    pacman -Q "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    info "Instalando dependencias del sistema: ${missing[*]}"
    sudo pacman -S --needed --noconfirm "${missing[@]}"
  fi
fi

for bin in grim parec pw-play pactl; do
  have "$bin" || warn "Falta '$bin'; la captura o el audio pueden fallar."
done

info "Creando entorno Python 3.12 en $VENV"
mkdir -p "$APP_DIR" "$APP_DIR/scripts" "$CONFIG_DIR" "$AGENT_DIR" "$BIN_DIR" "$SYSTEMD_DIR"
chmod 700 "$APP_DIR/scripts" 2>/dev/null || true
if [ ! -x "$VENV/bin/python" ]; then
  uv venv --python 3.12 "$VENV"
fi
if [ "$SKIP_VOICE" -eq 1 ]; then
  uv pip install --python "$VENV/bin/python" -e "$REPO_DIR"
else
  if ! uv pip install --python "$VENV/bin/python" --only-binary tinyasr-kit -e "$REPO_DIR[voice,tinyasr]"; then
    warn "No se pudo instalar la voz con TinyASR experimental. Reintento con Whisper y Piper."
    uv pip install --python "$VENV/bin/python" -e "$REPO_DIR[voice]"
  fi
fi

info "Preparando Firefox aislado para la automatización web"
"$VENV/bin/python" -m playwright install firefox || warn "Firefox no disponible; ejecuta $VENV/bin/python -m playwright install firefox para reintentar."

for bin in openassistant openassistantd openassistant-launch openassistant-screenshot; do
  ln -sf "$VENV/bin/$bin" "$BIN_DIR/$bin"
done

if [ -f "$CONFIG_FILE" ]; then
  warn "Conservo la configuración existente: $CONFIG_FILE"
else
  cp "$REPO_DIR/config/config.example.toml" "$CONFIG_FILE"
  if [ "$SKIP_VOICE" -eq 1 ]; then
    python3 - "$CONFIG_FILE" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
head, tail = s.split("[voice]", 1)
tail = tail.replace("enabled = true", "enabled = false", 1)
p.write_text(head + "[voice]" + tail)
PY
  fi
  info "Configuración creada en $CONFIG_FILE"
fi

backup "$AGENT_FILE"
cp "$REPO_DIR/agent/openassistant.md" "$AGENT_FILE"
"$BIN_DIR/openassistant" render-agent
mkdir -p "$SKILL_DIR"
cp "$REPO_DIR/.opencode/skills/openassistant-editor/SKILL.md" "$SKILL_DIR/SKILL.md"
if have opencode; then
  opencode reload >/dev/null 2>&1 || true
fi
info "Agente instalado en $AGENT_FILE"
info "Skill instalada en $SKILL_DIR/SKILL.md"

if have noctalia; then
  noctalia msg plugins disable "$PLUGIN_ID" >/dev/null 2>&1 || true
fi
rm -rf "$PLUGIN_DIR"
mkdir -p "$(dirname "$PLUGIN_DIR")"
cp -r "$REPO_DIR/plugin" "$PLUGIN_DIR"
if have noctalia && noctalia msg status >/dev/null 2>&1; then
  noctalia msg config-reload >/dev/null 2>&1 || true
  sleep 1
  noctalia msg plugins enable "$PLUGIN_ID" >/dev/null 2>&1 || warn "No pude habilitar el plugin; hazlo desde Noctalia → Plugins."
fi
info "Plugin instalado en $PLUGIN_DIR"

if [ "$SKIP_BAR" -eq 0 ] && [ -f "$NOCTALIA_CONFIG" ]; then
  backup "$NOCTALIA_CONFIG"
  if ! python3 - "$NOCTALIA_CONFIG" "$PLUGIN_ID:dots" <<'PY'
import re, sys
from pathlib import Path
path = Path(sys.argv[1])
widget = sys.argv[2]
text = path.read_text()
if widget in text:
    print("La barra ya contiene el widget.")
    raise SystemExit(0)
match = re.search(r'^start\s*=\s*\[([^\]]*)\]\s*$', text, re.M)
if not match:
    print("No encontré bar.default.start; añade el widget a mano.", file=sys.stderr)
    raise SystemExit(2)
items = [item.strip() for item in match.group(1).split(",") if item.strip()]
items.append(f'"{widget}"')
replacement = "start = [ " + ", ".join(items) + " ]"
path.write_text(text[:match.start()] + replacement + text[match.end():])
print("Widget añadido a la barra.")
PY
  then
    warn "Añade manualmente el widget '$PLUGIN_ID:dots' a la barra de Noctalia."
  fi
  if have noctalia; then
    noctalia msg config-reload >/dev/null 2>&1 || true
  fi
fi

info "Generando binds de Hyprland"
"$BIN_DIR/openassistant" render-binds
backup "$HYPR_MAIN"
if [ -f "$HYPR_MAIN" ]; then
  if ! grep -q 'config.openassistant' "$HYPR_MAIN"; then
    printf '\nrequire("config.openassistant")\n' >> "$HYPR_MAIN"
  fi
  if have hyprctl; then
    hyprctl reload >/dev/null 2>&1 || warn "No pude recargar Hyprland."
  fi
else
  warn "No encontré $HYPR_MAIN; añade require(\"config.openassistant\") a mano."
fi

info "Instalando servicio systemd de usuario"
backup "$SYSTEMD_DIR/openassistantd.service"
cp "$REPO_DIR/systemd/openassistantd.service" "$SYSTEMD_DIR/openassistantd.service"
systemctl --user daemon-reload
systemctl --user enable openassistantd.service
systemctl --user restart openassistantd.service

if [ "$SKIP_VOICE" -eq 0 ]; then
  info "Preparando voz local"
  "$BIN_DIR/openassistant" setup-voice || warn "La voz no quedó lista; revisa 'openassistant doctor'."
  systemctl --user restart openassistantd.service
fi

for _ in $(seq 1 30); do
  "$BIN_DIR/openassistant" status >/dev/null 2>&1 && break
  sleep 1
done
info "Comprobación final"
"$BIN_DIR/openassistant" doctor || true

cat <<EOF

OpenAssistant instalado.

  Alt+X  activar/desactivar captura de pantalla
  Alt+Z  abrir/cerrar el panel de consulta
  Alt+C  activar/desactivar micrófono

Configuración: $CONFIG_FILE
Estado:        openassistant status
Diagnóstico:   openassistant doctor
Desinstalar:   ./uninstall.sh

Si el punto rojo/azul no aparece, abre Noctalia → Ajustes → Barra y añade
el widget "OpenAssistant: dots" después del grupo de rendimiento.
EOF
