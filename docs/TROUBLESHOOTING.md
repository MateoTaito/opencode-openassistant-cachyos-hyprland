# Problemas habituales

## El daemon no arranca al iniciar sesión

El daemon ejecuta `opencode service start` antes de arrancar y reintenta durante
5 minutos si OpenCode tarda. Si aun así falla:

```bash
opencode service start
systemctl --user restart openassistantd.service
systemctl --user status openassistantd.service
journalctl --user -u openassistantd.service -n 80 --no-pager
```

Si `opencode` no está en el `PATH` del servicio, revisa
`Environment=PATH=...` en `~/.config/systemd/user/openassistantd.service`.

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
pactl get-default-source
pactl list short sources
parec --format=s16le --rate=16000 --channels=1 --latency-msec=30 >/dev/null
```

- Con `mic_node = ""` se usa el source por defecto del sistema.
- Si fijas `mic_node`, debe coincidir con el nombre exacto de
  `pactl list short sources`.
- `fallback_to_default = true` usa el source por defecto si el nodo configurado
  no está.
- Si el punto azul está apagado, pulsa `Alt+C`.
- Revisa que `parec` esté corriendo: `pgrep -af parec`.

## TinyASR no se activa o el panel indica «En uso: Whisper»

```bash
openassistant doctor
openassistant setup-voice --backend tinyasr
```

La prueba muestra el error de descarga, idioma o carga sin tocar la elección
guardada. Comprueba la conexión en la primera descarga y `voice.stt_language`
(`es` para español). Si falta `tinyasr-kit`, sigue la
[instalación manual](INSTALL.md#instalación-manual) y reinicia `openassistantd`.
Para reintentar desde **Alt+Z**, apaga y enciende **TinyASR (experimental)**.
Déjalo apagado si prefieres seguir con Whisper.

## Whisper no transcribe

```bash
openassistant setup-voice --backend whisper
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

## La voz no llega al modelo

- Comprueba que el punto azul esté encendido (`Alt+C`).
- Revisa `last_transcript` con `openassistant status`; si está vacío, el VAD no
  está detectando voz. Baja `vad_threshold` o revisa `parec`.
- La palabra clave “oye opee” se retiró por baja precisión; no hace falta decir
  nada especial, pero tampoco hay filtro contra conversaciones de fondo.

## El modo pulsar para hablar (Alt+|) no activa el micrófono

- Activa el interruptor **Modo pulsar para hablar (Alt + |)** en el panel
  (`Alt+Z`) o inicia el daemon; el valor queda en `[voice] push_to_talk`.
- Comprueba que el bind se generó y está cargado:

```bash
openassistant render-binds
hyprctl reload
hyprctl binds -j | jq '.[] | select(.key | ascii_downcase == "bar")'
```

- En teclado latinoamericano `|` es la tecla a la izquierda del `1` (keysym
  `bar`). El modo PTT guarda `ptt = "ALT+|"` y genera los binds de pulsar y
  soltar.
- Hyprland no hereda el `PATH` del shell (no incluye `~/.local/bin`), así que
  los binds generados usan `$HOME/.local/bin/openassistant` en vez del comando
  pelado `openassistant`. Si un bind dice `openassistant: command not found`,
  vuelve a ejecutar `openassistant render-binds` y `hyprctl reload`.
- En modo PTT el punto azul solo se enciende mientras mantienes pulsado
  `Alt+|`; al soltar se transcribe y se envía. Si sueltas demasiado rápido o no
  se detecta voz, no se envía nada.
- Revisa el log si no reacciona: `journalctl --user -u openassistantd.service -f`.

## “He alcanzado el máximo de pasos del agente”

El agente tiene un límite de `steps` (por defecto 24). Cada ronda de razonamiento
y herramienta cuenta como paso. El prompt le pide comprobar cada input, tener un
límite de intentos y detenerse tras dos intentos sin progreso limpiando
temporales y procesos; el daemon sanea la respuesta para no mostrar razonamiento
interno ni avisos `MAXIMUM STEPS REACHED`.

Antes de subir pasos, revisa por qué se quedó pegado (por ejemplo un bucle que
espera un cambio de estado que nunca ocurre). Si aun así necesitas tareas más
largas:

```bash
# edita assistant.steps en ~/.config/openassistant/config.toml
openassistant render-agent
opencode reload
```

No lo subas sin control: más pasos implican más latencia, coste y riesgo de
bucles. El daemon tiene además `response_timeout_s = 300`.

Si quieres guardar un script útil para futuras tareas, sus indicaciones lo
mandan a `~/.local/share/openassistant/scripts/`; los de un solo uso deben
quedar en `/tmp` y borrarse al terminar. Si detectas scripts o procesos
temporales huérfanos, revisa `/tmp/openassistant`, `/tmp/opencode` y
`ps -ef | grep -E 'python|bash'` antes de borrar.

## El spinner no desaparece

El spinner se apaga cuando `busy`, `tts_active` y la cola vuelven a cero. Si se
queda fijo, revisa `openassistant status` y prueba `Alt+N` o:

```bash
openassistant interrupt
openassistant reset
```

## Alt+N no interrumpe

Comprueba que el atajo esté cargado:

```bash
openassistant render-binds
hyprctl reload
```

## Alt+V no cambia nada

`Alt+V` solo desactiva las **respuestas habladas**. El micrófono sigue activo y
el asistente sigue escuchando, pero responde únicamente en el panel. Comprueba
el estado con:

```bash
openassistant status | grep voice_reply_enabled
```

## Alt+B no reinicia el contexto

```bash
openassistant reset
openassistant status
```

Debe aparecer un `session_id` nuevo. Si el daemon está ocupado, `reset` cancela
la consulta actual, borra la sesión anterior y crea otra.

## El asistente responde a la TV o a conversaciones

Actualmente la escucha es continua y no hay palabra clave activa: cualquier
frase detectada se envía al modelo. Pulsa `Alt+C`, pon `enabled = false` en
`[voice]` o sube `vad_threshold`. La palabra clave fiable queda como trabajo
futuro.

## Los permisos no aparecen

- El panel debe estar abierto para ver los botones; también se pregunta por voz.
- Los comandos shell no destructivos se ejecutan directamente sin pedir permiso
  (salvo `sudo`, `su`, `doas`, `pkexec` y `run0`, que están bloqueados); solo
  las acciones destructivas y las ediciones deben confirmarse.
- Las ediciones sí piden permiso; las búsquedas web se hacen directamente.
- Si rechazas, la operación se cancela y se muestra “Permiso rechazado”.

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
