# Instalación detallada

## Requisitos

- CachyOS (o Arch) con Hyprland.
- Noctalia Shell 5.6+ con soporte de plugins (API 3–56).
- OpenCode 2.4+ con el proveedor `opencode-go` autenticado y el modelo
  `deepseek-v4.1-flash` disponible.
- PipeWire + WirePlumber.
- `uv`, `git`, `curl`, `grim`, `libnotify`.
- Python 3.12 (el instalador lo obtiene con `uv`; no hace falta el del sistema).

Comprueba el modelo:

```bash
opencode models | grep deepseek-v4.1-flash
opencode auth list
```

## Instalación automática

```bash
git clone https://github.com/MateoTaito/opencode-openassistant-cachyos-hyprland.git
cd opencode-openassistant-cachyos-hyprland
./install.sh
```

El script pide `sudo` solo si faltan paquetes del sistema. Después crea el
entorno en `~/.local/share/openassistant/venv` y la carpeta de scripts
reutilizables en `~/.local/share/openassistant/scripts`, instala el agente, el
plugin, los binds, el servicio systemd y los modelos de voz. Para la
automatización web descarga el Firefox de Playwright en la caché del usuario.
Si falla la descarga puedes usar las demás funciones y reintentarla después.

## Instalación manual

1. Entorno Python:

```bash
uv venv --python 3.12 ~/.local/share/openassistant/venv
uv pip install --python ~/.local/share/openassistant/venv/bin/python --only-binary tinyasr-kit -e '.[voice,tinyasr]'
~/.local/share/openassistant/venv/bin/python -m playwright install firefox
mkdir -p ~/.local/bin
for b in openassistant openassistantd openassistant-launch openassistant-screenshot; do
  ln -sf ~/.local/share/openassistant/venv/bin/$b ~/.local/bin/$b
done
```

2. Configuración y agente:

```bash
mkdir -p ~/.config/openassistant ~/.config/opencode/agents
cp config/config.example.toml ~/.config/openassistant/config.toml
cp agent/openassistant.md ~/.config/opencode/agents/openassistant.md
openassistant render-agent
opencode reload
```

3. Plugin de Noctalia:

```bash
mkdir -p ~/.local/share/noctalia/plugins
rm -rf ~/.local/share/noctalia/plugins/openassistant
cp -r plugin ~/.local/share/noctalia/plugins/openassistant
noctalia msg config-reload
noctalia msg plugins enable mateotaito/openassistant
```

Añade `mateotaito/openassistant:dots` al final de `start` en la barra:

```toml
start = [ "launcher", "clock", "spacer_1", "group:g1", "mateotaito/openassistant:dots" ]
```

4. Binds de Hyprland:

```bash
openassistant render-binds
```

Asegúrate de que `~/.config/hypr/hyprland.lua` termina con:

```lua
require("config.openassistant")
```

Recarga:

```bash
hyprctl reload
```

5. Servicio:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/openassistantd.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now openassistantd.service
```

6. Voz:

```bash
openassistant setup-voice
```

Descarga la voz de Piper y prueba el transcriptor configurado. Por defecto son
`es_ES-davefx-medium` y Whisper `small` (unos 500 MB entre ambos).

7. Verificación:

```bash
openassistant doctor
openassistant status
openassistant ask --wait "Responde solo: instalación correcta"
```

## Probar TinyASR

El instalador incluye `tinyasr-kit==0.1.0` en Linux x86_64 y aarch64 si hay
un paquete binario compatible. Si no puede instalarlo, continúa con Whisper y
Piper. Para omitir TinyASR en una instalación manual usa `-e '.[voice]'`.

En **Alt+Z → Configuración → Voz y micrófono**, **TinyASR (experimental)** prepara y selecciona
el motor local. Para descargar o probar un motor sin seleccionarlo, usa:

```bash
openassistant setup-voice --backend tinyasr
openassistant setup-voice --backend whisper
```

Estas pruebas generan una frase con Piper y la transcriben sin abrir el
micrófono. `openassistant doctor` muestra el motor configurado y el activo.

### Componentes y licencias

- [tinyasr-kit](https://github.com/ahmetoner/tinyasr-kit) (MIT) incluye la
  biblioteca [TinyASR](https://github.com/dkaraush/tinyasr) (Apache-2.0).
  Las licencias se incluyen en el paquete binario.
- Los [modelos de Telegram](https://huggingface.co/TelegramMessenger/TinyASR)
  se descargan por separado (Apache-2.0). El proyecto indica que se entrenaron
  principalmente con [YODAS v3](https://huggingface.co/datasets/espnet/yodas3)
  de ESPnet (CC BY 3.0). El detector [Silero VAD](https://github.com/snakers4/silero-vad)
  tiene licencia MIT.

## Arranque automático

`openassistantd.service` está enlazado a `graphical-session.target`. Se inicia al
entrar en la sesión gráfica, ejecuta `opencode service start` antes del daemon y
se reinicia si falla. El plugin se carga cuando arranca Noctalia.

## Otros equipos

El repo está pensado para CachyOS + Hyprland + Noctalia. Para otra distro con
Hyprland y Noctalia cambian los paquetes del sistema; los binds y el plugin
siguen siendo válidos. Si no usas Noctalia, necesitarás otro frontend para el
panel y los indicadores; el daemon y el agente de OpenCode siguen funcionando.

## Skill de edición

El repo incluye `.opencode/skills/openassistant-editor/SKILL.md`. El instalador
la copia a `~/.config/opencode/skills/openassistant-editor/SKILL.md`; se puede
invocar con `@openassistant-editor` y explica cómo cambiar modelo, pasos,
hotkeys, voz, agente, plugin y systemd sin desincronizar la instalación.

## Desinstalación

```bash
./uninstall.sh
./uninstall.sh --purge
```
