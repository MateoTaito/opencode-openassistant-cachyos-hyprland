# Problemas habituales

## El servicio no arranca

```bash
systemctl --user status openassistantd.service
journalctl --user -u openassistantd.service -n 80 --no-pager
```

Causa típica: `opencode` no está en el `PATH` del servicio. El unit debe incluir:

```
Environment=PATH=%h/.local/bin:%h/.opencode/bin:/usr/local/bin:/usr/bin:/bin
```

Después: `systemctl --user daemon-reload && systemctl --user restart openassistantd`.

## El plugin no aparece o está “incompatible”

- Comprueba la versión de Noctalia: `noctalia --version`.
- El plugin declara `plugin_api = 56`. Si tu Noctalia soporta otro rango, ajusta
  `plugin/plugin.toml` y vuelve a copiarlo.
- Recarga: `noctalia msg config-reload`, luego deshabilita/habilita el plugin.
- Revisa `~/.cache/noctalia/noctalia.log`.

## No veo los círculos en la barra

- Abre Noctalia → Ajustes → Barra y añade `mateotaito/openassistant:dots`
  después del grupo `g1`.
- Comprueba `noctalia msg config-get bar.default.start`.
- El plugin debe estar habilitado: `noctalia msg plugins list | grep openassistant`.

## Alt+Z no abre el panel

```bash
noctalia msg panel-toggle mateotaito/openassistant:panel
```

Si funciona a mano, el bind no está cargado:

```bash
openassistant render-binds
tail -5 ~/.config/hypr/hyprland.lua
hyprctl reload
```

Debe existir `require("config.openassistant")` al final de `hyprland.lua`.

## El micrófono no captura

```bash
pactl list short sources | grep -i arctis
parec --device=alsa_input.usb-SteelSeries_Arctis_Nova_7P-00.mono-fallback \
  --format=s16le --rate=16000 --channels=1 --latency-msec=30 >/dev/null
```

- Ajusta `mic_node` en la config si el nombre cambió.
- `fallback_to_default = true` usa el source por defecto si el Arctis no está.
- Si el punto azul está apagado, pulsa `Alt+C`.
- Revisa que `parec` esté corriendo: `pgrep -af parec`.

## Whisper no transcribe

```bash
openassistant setup-voice
```

- El modelo `small` se descarga la primera vez (~500 MB).
- La primera carga tarda unos segundos.
- Si el volumen es muy bajo, baja `vad_threshold` (p. ej. 200).
- Si se activa con ruido, súbelo (p. ej. 500).

## No se oye la voz

```bash
openassistant speak "Prueba de voz"
```

- Comprueba `pw-play` y el sink por defecto con `wpctl status`.
- Verifica que exista el modelo Piper:
  `~/.local/share/openassistant/models/piper/es_ES-davefx-medium.onnx`.
- Si usas otro sink, cámbialo con `wpctl set-default <id>`.

## El asistente responde a la TV o a conversaciones

Es el comportamiento de “siempre escuchando”. Pulsa `Alt+C`, pon
`enabled = false` en `[voice]`, o añade una palabra clave en una futura versión.
También puedes subir `vad_threshold`.

## Los permisos no aparecen

- El panel debe estar abierto para ver los botones; también se pregunta por voz.
- Si rechazas, la operación se cancela y se muestra “Permiso rechazado”.
- Para volver a preguntar, repite la petición; OpenCode no guarda un rechazo
  permanente salvo que se lo pidas.

## La sesión de OpenCode se corrompe o quiero empezar de cero

```bash
systemctl --user stop openassistantd
rm ~/.local/state/openassistant/session.json
systemctl --user start openassistantd
```

Se creará una sesión nueva al arrancar. La sesión se archiva para no ensuciar la
lista normal de OpenCode; si quieres verla, usa el ID de `openassistant status` y
restáurala con `opencode api patch /api/session/<id> --data '{"archived":false}'`.

## Logs útiles

```bash
journalctl --user -u openassistantd.service -f
tail -f ~/.cache/noctalia/noctalia.log
openassistant status
openassistant doctor
```
