#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$HOME/.local/share/openassistant"
CONFIG_DIR="$HOME/.config/openassistant"
AGENT_FILE="$HOME/.config/opencode/agents/openassistant.md"
SKILL_DIR="$HOME/.config/opencode/skills/openassistant-editor"
PLUGIN_DIR="$HOME/.local/share/noctalia/plugins/openassistant"
UNIT="$HOME/.config/systemd/user/openassistantd.service"
BIN_DIR="$HOME/.local/bin"
HYPR_BINDS="$HOME/.config/hypr/config/openassistant.lua"
HYPR_MAIN="$HOME/.config/hypr/hyprland.lua"
NOCTALIA_CONFIG="$HOME/.config/noctalia/config.toml"
PLUGIN_ID="mateotaito/openassistant"

PURGE=0
for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    -h|--help)
      echo "Uso: ./uninstall.sh [--purge]"
      echo "  --purge  Elimina también configuración y modelos de voz."
      exit 0
      ;;
    *) echo "Opción desconocida: $arg" >&2; exit 1 ;;
  esac
done

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
backup() { [ -e "$1" ] && cp -a "$1" "$1.bak.$(date +%s)" || true; }

info "Deteniendo el servicio"
systemctl --user disable --now openassistantd.service >/dev/null 2>&1 || true

if command -v noctalia >/dev/null 2>&1 && noctalia msg status >/dev/null 2>&1; then
  noctalia msg plugins disable "$PLUGIN_ID" >/dev/null 2>&1 || true
fi

if [ -f "$NOCTALIA_CONFIG" ]; then
  backup "$NOCTALIA_CONFIG"
  python3 - "$NOCTALIA_CONFIG" <<'PY'
import re, sys
from pathlib import Path
path = Path(sys.argv[1])
text = path.read_text()
text = re.sub(r',?\s*"mateotaito/openassistant:dots"', '', text)
text = re.sub(r',\s*\]', ' ]', text)
path.write_text(text)
PY
  if command -v noctalia >/dev/null 2>&1; then
    noctalia msg config-reload >/dev/null 2>&1 || true
  fi
fi

info "Eliminando plugin, agente, binds y unidad systemd"
rm -rf "$PLUGIN_DIR"
rm -f "$AGENT_FILE"
rm -rf "$SKILL_DIR"
rm -f "$UNIT"
rm -f "$HYPR_BINDS"
backup "$HYPR_MAIN"
if [ -f "$HYPR_MAIN" ]; then
  sed -i '/config\.openassistant/d' "$HYPR_MAIN"
fi
systemctl --user daemon-reload || true

for bin in openassistant openassistantd openassistant-launch openassistant-screenshot; do
  rm -f "$BIN_DIR/$bin"
done

if command -v hyprctl >/dev/null 2>&1; then
  hyprctl reload >/dev/null 2>&1 || true
fi

if [ "$PURGE" -eq 1 ]; then
  info "Eliminando entorno, configuración y modelos"
  rm -rf "$APP_DIR"
  rm -rf "$CONFIG_DIR"
  rm -f "$HOME/.local/state/openassistant/session.json"
  rm -rf "$HOME/.local/state/openassistant"
else
  info "Se conservan $APP_DIR (incluidos los scripts reutilizables) y $CONFIG_DIR (usa --purge para borrarlos)."
fi

echo "OpenAssistant desinstalado."
