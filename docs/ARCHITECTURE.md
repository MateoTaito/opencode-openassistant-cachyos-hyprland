# Arquitectura

## Piezas

| Pieza | Dónde | Responsabilidad |
|---|---|---|
| `openassistantd` | `~/.local/share/openassistant/venv/bin` | Estado, OpenCode, captura, permisos, audio, bridge HTTP/SSE |
| `openassistant` | `~/.local/bin` | CLI para atajos, consultas y diagnóstico |
| Plugin Noctalia | `~/.local/share/noctalia/plugins/openassistant` | Dos puntos de estado y panel `Alt+Z` |
| Agente OpenCode | `~/.config/opencode/agents/openassistant.md` | Prompt, modelo y permisos |
| Binds Hyprland | `~/.config/hypr/config/openassistant.lua` | `Alt+X`, `Alt+Z`, `Alt+C`, `Alt+V`, `Alt+B` |
| Servicio | `~/.config/systemd/user/openassistantd.service` | Arranque al iniciar sesión |

## Flujo de texto

```
Alt+Z → panel Noctalia → POST /ask → cola del daemon
                                     → grim (si pantalla activa)
                                     → POST /api/session/{id}/prompt
                                     → SSE /api/event
                                     → respuesta corta + TTS
                                     → panel y voz
```

## Flujo de voz

```
parec (Arctis) → VAD 30 ms → faster-whisper (es, int8)
              → filtro "oye opee" → POST /ask
              → OpenCode → Piper → pw-play (si Alt+V está en voz)
```

La palabra clave se busca en los primeros términos de la transcripción y se
elimina antes de enviar el prompt. Las respuestas de permiso (“sí”/“no”) no
requieren palabra clave. Si el asistente termina con una pregunta, se abre una
ventana de seguimiento de 12 s para contestar sin repetirla.

Mientras Piper habla, el daemon descarta frames del micrófono para evitar el
bucle de eco. Al terminar, vuelve a escuchar.

## Sesión de OpenCode

- Se crea una sola sesión con título `OpenAssistant`, `agent: openassistant`,
  `directory: /home/mts` y `model: {providerID: opencode-go,
  id: deepseek-v4.1-flash, variant: low}`.
- El ID se guarda en `~/.local/state/openassistant/session.json`.
- La sesión se archiva al crearla (`archived: true`) para que no aparezca en la
  lista normal de OpenCode; la API y los prompts siguen funcionando.
- No se abre ninguna TUI ni ventana.
- Se usa la API local del servicio OpenCode ya existente. El daemon descubre la
  URL con `opencode service status` y usa la contraseña de
  `~/.config/opencode/service.json` (Basic auth).
- El evento SSE global se filtra por `sessionID`.

## Permisos

El agente declara una lista ordenada de reglas V2:

- base: permitir, con `*.env` en `ask` (heredado de OpenCode);
- `edit *`: `ask`;
- `shell *`: `allow`;
- `sudo`, `su`, `doas`, `pkexec`, `run0`: `deny`;
- `webfetch`/`websearch`: `ask`;
- `subagent` y `question`: `deny` (las preguntas se hacen en texto plano).

Cuando una regla da `ask`, OpenCode emite `permission.asked` por SSE. El daemon
lo publica al panel, lo lee por voz y responde con:

- `once` → permitir esta vez;
- `always` → permitir y guardar el patrón propuesto;
- `reject` → rechazar y detener la operación.

## Estado y bridge local

`openassistantd` escucha en `127.0.0.1` (por defecto 8765) y escribe:

```
$XDG_RUNTIME_DIR/openassistant/bridge.json   (0600)
{
  "url": "http://127.0.0.1:8765",
  "token": "..."
}
```

Endpoints:

| Método | Ruta | Uso |
|---|---|---|
| GET | `/health` | Comprobación sin auth |
| GET | `/state` | Estado actual |
| GET | `/events` | SSE para el plugin |
| POST | `/ask` | Encolar consulta |
| POST | `/explain` | Pedir explicación larga |
| POST | `/toggle-screen` | Punto rojo |
| POST | `/toggle-mic` | Punto azul |
| POST | `/toggle-voice` | Respuestas habladas on/off (Alt+V) |
| POST | `/reset` | Nueva sesión sin contexto (Alt+B) |
| POST | `/permission` | Resolver permiso |
| POST | `/speak` | Probar TTS |
| POST | `/interrupt` | Interrumpir |

El plugin lee `bridge.json`, se suscribe a `/events` y publica un único estado
compartido en `noctalia.state` (`oa`). El widget pinta los puntos; el panel
renderiza respuestas y permisos.

## Captura

- `grim -t jpeg -q 85` captura todos los monitores o solo el enfocado.
- El archivo se pasa a OpenCode como `file:///tmp/openassistant/...jpg`.
- Se borra al terminar la consulta (salvo `keep_screenshots = true`).
- El punto rojo refleja `state.screen_enabled`.

## Voz

- `faster-whisper` modelo `small`, CPU, `int8`.
- VAD por energía con umbral configurable (`vad_threshold`) y silencio de 700 ms.
- Piper voz `es_ES-davefx-medium`; salida WAV temporal y `pw-play`.
- El micrófono se fija por nombre de nodo PipeWire
  (`alsa_input.usb-SteelSeries_Arctis_Nova_7P-00.mono-fallback`), con fallback
  al source por defecto.

## Seguridad

- El bridge solo escucha en loopback y exige un token aleatorio por arranque.
- `bridge.json` se crea con permisos `0600`.
- No se guardan secretos en el repo.
- `sudo`, `su`, `doas`, `pkexec` y `run0` están bloqueados a nivel de permisos de OpenCode.
- El daemon no ejecuta como root.
