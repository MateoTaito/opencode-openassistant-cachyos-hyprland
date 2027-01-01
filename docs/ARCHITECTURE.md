# Arquitectura

## Piezas

| Pieza | Dónde | Responsabilidad |
|---|---|---|
| `openassistantd` | `~/.local/share/openassistant/venv/bin` | Estado, OpenCode, captura, permisos, audio, bridge HTTP/SSE |
| `openassistant` | `~/.local/bin` | CLI para atajos, consultas y diagnóstico |
| Plugin Noctalia | `~/.local/share/noctalia/plugins/openassistant` | Dos puntos de estado y panel `Alt+Z` |
| Scripts reutilizables | `~/.local/share/openassistant/scripts` | Utilidades generales persistentes (0700), sin secretos |
| Agente OpenCode | `~/.config/opencode/agents/openassistant.md` | Prompt, modelo y permisos |
| Binds Hyprland | `~/.config/hypr/config/openassistant.lua` | `Alt+X`, `Alt+Z`, `Alt+C`, `Alt+V`, `Alt+B`, `Alt+N` |
| Servicio | `~/.config/systemd/user/openassistantd.service` | Arranque al iniciar sesión y `opencode service start` previo |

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
parec (micrófono configurado o por defecto) → VAD 30 ms o PTT → Whisper o TinyASR
              → POST /ask → OpenCode
              → Piper → pw-play (si Alt+V está en voz)
```

Mientras hay un prompt en curso, el micrófono se pausa y el plugin muestra un
spinner junto a los puntos; se reactiva cuando termina la ejecución y el TTS.
`Alt+N` interrumpe, detiene el TTS y limpia la cola. Si OpenCode no confirma la
interrupción en 3 s, el daemon reinicia la sesión como último recurso.

La transcripción en reposo genera una petición. Durante un atasco, el
dictado se añade al borrador y queda a la espera de la decisión gráfica.
La palabra clave “oye opee” se probó y se retiró por baja precisión;
queda como trabajo futuro con un detector dedicado.

Mientras Piper habla, el daemon descarta frames del micrófono para evitar el
bucle de eco. Al terminar, vuelve a escuchar.

## Sesión de OpenCode

- Se crea una sola sesión con título `OpenAssistant`, `agent: openassistant`,
  `directory` configurado (por defecto `~`), el modelo de `[assistant] model` y `steps: 24`.
- Al cambiar el modelo desde el panel se consulta `/api/model` de OpenCode, se
  usa el nivel de esfuerzo elegido para ese modelo (por defecto la variante de
  menor razonamiento: `none`, `minimal`, `low`, `medium`, `high`, `xhigh`,
  `max`), se actualiza `config.toml` y el agente instalado, se recarga OpenCode
  y se recrea la sesión (se pierde el contexto). El selector agrupa primero
  **Favoritos** (estrella persistente), luego **Modelos gratuitos** (todos los
  modelos Free, detectados por nombre, proveedor `opencode` o costo cero),
  **OpenCode GO**, **OpenAI** y proveedores extra; los gratuitos no se repiten
  en sus proveedores, cada sección se puede desplegar o contraer y ofrece
  **Agregar proveedores** al final. Los favoritos y esfuerzos por modelo se
  guardan en `~/.local/state/openassistant/models.json`. El nombre visible se
  guarda en `state.model_name` y se propaga por SSE al panel y a la barra.
- El ID se guarda en `~/.local/state/openassistant/session.json`.
- La sesión se archiva al crearla (`archived: true`) para que no aparezca en la
  lista normal de OpenCode; la API y los prompts siguen funcionando.
- No se abre ninguna TUI ni ventana.
- Se usa la API local del servicio OpenCode ya existente. El daemon descubre la
  URL con `opencode service status` y usa la contraseña de
  `~/.config/opencode/service.json` (Basic auth).
- El evento SSE global se filtra por `sessionID` del ejecutor activo. Una
  intervención ejecutora usa una sesión temporal del mismo agente y comparte
  el transporte HTTP. La referencia persistente sigue apuntando al principal.

## Permisos

El agente declara una lista ordenada de reglas V2:

- base: denegar; permitir lectura ordinaria, glob y búsqueda web;
- `edit *`: `ask`;
- `shell *`, `grep` y `webfetch`: `ask`;
- `sudo`, `su`, `doas`, `pkexec`, `run0`: `deny`;
- `subagent` y `question`: `deny` (las preguntas se hacen en texto plano).

Cuando una regla da `ask`, OpenCode emite `permission.asked` por SSE. El daemon
mantiene una cola ordenada por ID de solicitud y publica la primera al panel.
Solo acepta para OpenCode:

- `once` → permitir esta vez;
- `reject` → rechazar y detener la operación.

La decisión local `task` se admite únicamente para capacidades creadas por el
controlador de Firefox: inspección de una URL exacta o una partida concreta
contra el bot. Se revocan al terminar o desactivar la opción. No se envía
`always` a OpenCode. Al interrumpir una ejecución se retiran los permisos
pendientes antes del siguiente prompt.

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
| GET | `/state` | Estado actual (incluye `model`, `model_name`, `ptt_enabled` y `mic_enabled`) |
| GET | `/hotkeys` | Atajos de `[hotkeys]` para Configuración → Atajos de teclado |
| GET | `/models` | Modelos agrupados (Favoritos, Modelos gratuitos, OpenCode GO, OpenAI), variantes y preferencias |
| POST | `/model` | Cambiar modelo (`provider`, `id`, `variant` opcional); reinicia la sesión |
| POST | `/model/variant` | Guardar esfuerzo de un modelo o aplicarlo si es el actual |
| POST | `/model/favorite` | Agregar o quitar un modelo de favoritos |
| POST | `/providers/add` | Abrir `opencode auth login` en una terminal |
| GET | `/history` | Últimos mensajes de usuario/asistente de la sesión actual |
| GET | `/events` | SSE para el plugin |
| POST | `/ask` | Encolar consulta |
| POST | `/explain` | Pedir explicación larga al modelo (API; el botón Ver más usa `full_answer`) |
| POST | `/toggle-screen` | Punto rojo |
| POST | `/toggle-mic` | Punto azul |
| POST | `/toggle-voice` | Respuestas habladas on/off (Alt+V) |
| POST | `/voice/stt` | Preparar y seleccionar `{"backend":"tinyasr"}` o `{"backend":"whisper"}` (202; estado por SSE) |
| POST | `/toggle-ptt` | Activar/desactivar modo push-to-talk desde el panel |
| POST | `/ptt-start` | Abrir micrófono al pulsar Alt+\| (solo en modo PTT) |
| POST | `/ptt-stop` | Cerrar micrófono al soltar y transcribir el audio |
| POST | `/reset` | Nueva sesión sin contexto (Alt+B) |
| POST | `/permission` | `id` y `decision` (`once`, `reject` o `task` para capacidades acotadas) |
| POST | `/security` | `task_permissions` booleano; revoca las autorizaciones temporales |
| POST | `/limits` | `key` (`max_actions` o `task_timeout_s`) y `value` entero para nuevas tareas |
| POST | `/learning` | Cambiar `mode`, `model`, `supervisor` o `supervisor_mode` |
| POST | `/stall` | `id`, `choice`, `context` opcional y `screenshot` opcional para supervisión |
| POST | `/stale` | Confirmar o rechazar la eliminación de tareas por `id` |
| POST | `/speak` | Probar TTS |
| POST | `/interrupt` | Interrumpir |

El plugin lee `bridge.json`, se suscribe a `/events` y publica un único estado
compartido en `noctalia.state` (`oa`). El widget pinta los puntos y el nombre
del modelo. El panel conserva el borrador al navegar entre la consulta,
**Configuración**, el selector de modelos y el historial. Los permisos, las
preguntas y los atascos interrumpen esa navegación. Al desplegar **Atajos de
teclado** en **Configuración**, el panel hace una petición autenticada a `/hotkeys`; el
daemon lee la configuración actual y devuelve los siete atajos con los valores
predeterminados para los que no se hayan personalizado. Al desplegar el modelo,
el panel consulta `/models` y muestra las secciones con favoritos, estrellas y
selector de esfuerzo; al elegir llama a `/model` (o `/model/variant` si cambia
el esfuerzo), y `/model/favorite` guarda los favoritos. El daemon rechaza el
cambio mientras hay trabajo o un permiso pendiente. **Agregar proveedores** llama
a `/providers/add`, que lanza `opencode auth login` en una terminal para
configurar nuevas integraciones. **Historial** consulta `/history`, que convierte
los mensajes de OpenCode en una lista cronológica de usuario/asistente (sin
razonamiento, herramientas ni contexto inyectado). **Ver más** expande
`state.full_answer` localmente, sin llamar a `/explain` ni repetir la consulta.

## Tareas largas, respuestas y scripts

- El prompt del agente exige definir objetivo, verificación y límite de
  intentos; comprobar el estado tras cada input; no usar `while True`, `nohup` ni
  procesos sin supervisión; y detenerse tras dos intentos sin progreso limpiando
  temporales y procesos.
- Al terminar el turno, el daemon pasa el texto por `sanitize_final_text()`:
  corta cualquier razonamiento filtrado tras la última etiqueta de cierre de
  razonamiento (`</think>`, `</thinking>`, `</reasoning>`) y elimina avisos
  `MAXIMUM STEPS REACHED`. Si no queda texto útil y había un aviso de límite,
  usa un mensaje limpio de bloqueo.
- El daemon renueva el margen de `steps` ante una salida nueva de herramienta,
  una verificación del navegador o un procedimiento comprobado. Un límite
  de pasos de OpenCode permite continuar automáticamente si hubo avances.
  `max_actions` y `task_timeout_s` limitan el conjunto. Cada jugada propia
  consume una acción; las comprobaciones del DOM tienen esperas acotadas.
- `{"oa":"browser","action":"bot"}` inicia una partida contra el ordenador
  en un Firefox de Playwright. Se comprueban URL, invitado, rival, orientación,
  piezas y legalidad. Las interacciones web generales usan índices de controles
  inspeccionados. El modelo no elige selectores ni inyecta JavaScript.
- `{"oa":"scratch"}` crea un directorio privado `task-*` en el estado local
  para scripts de un solo uso y registros. El daemon elimina esa carpeta,
  cierra el navegador que lanzó y descarta las sesiones auxiliares al finalizar,
  también tras una cancelación. Las acciones externas arbitrarias del shell
  quedan fuera de esa gestión. Los scripts
  generales reutilizables se guardan en `~/.local/share/openassistant/scripts/`
  (0700, persistente; se conserva al desinstalar salvo `--purge`).

## Historial de sesiones reiniciadas

Antes de borrar la sesión anterior por cualquier reinicio de contexto (`Alt+B`,
cambio de modelo desde el panel o la configuración, o interrupción de
emergencia), el daemon pide sus mensajes a OpenCode y los guarda en
`~/.local/state/openassistant/past_sesions/` (0700) como un `.md` (0600) por
conversación:

- Nombre `<fecha>-<tema>.md`, con el tema sacado de la primera petición.
- Prefacio con inicio, fin, duración, número de mensajes, sesión y motivo.
- Resumen por intercambio (petición, resultado y herramientas usadas).
- Transcripción limpia de usuario y asistente, sin contexto inyectado ni
  razonamiento.

Las sesiones vacías no generan archivo. El daemon sigue la paginación de
OpenCode hasta terminar el respaldo. Si falla el archivado, el reinicio
continúa y se conserva la sesión original en OpenCode. `DELETE /api/session/{id}`
solo se ejecuta después de guardar el respaldo.

## Captura

- `grim -t jpeg -q 85` captura todos los monitores o solo el enfocado.
- El archivo se pasa a OpenCode como `file:///tmp/openassistant/...jpg`.
- Se borra al terminar la consulta (salvo `keep_screenshots = true`).
- El punto rojo refleja `state.screen_enabled`.

## Voz

- `voice.stt_backend` elige `whisper` (predeterminado; `faster-whisper` en CPU
  `int8`, modelo `voice.stt_model`) o `tinyasr` (experimental). `stt.py` utiliza
  el mismo audio mono a 16 kHz y `voice.stt_language` para ambos.
- El cambio se prepara en segundo plano. TinyASR transcribe un segundo de
  silencio para cargar y comprobar el modelo antes de guardar la preferencia.
  Una transcripción ya iniciada termina con su motor original. Si TinyASR
  lanza una excepción, se intenta transcribir el mismo audio una vez con
  Whisper. El silencio o un resultado vacío se descartan.
- `/state` y `/events` distinguen `stt_preference` (elección guardada),
  `stt_backend` (motor activo), `stt_loading` (motor en preparación) y
  `stt_error` (aviso). Volver a Whisper por un fallo mantiene la preferencia
  para el próximo arranque; apagar el interruptor guarda `whisper`.
- VAD por energía con umbral configurable (`vad_threshold`) y silencio de 700 ms.
- Piper voz `es_ES-davefx-medium`; salida WAV temporal y `pw-play`.
- El micrófono usa el source por defecto de PipeWire (`voice.mic_node = ""`);
  opcionalmente se fija un nodo concreto por nombre (el de
  `pactl list short sources`), con fallback al source por defecto si no está.
- **Push-to-talk (`voice.push_to_talk`)**: en reposo el micrófono está apagado
  (no hay `parec`). El bind de Hyprland `Alt+|` llama a `ptt-start` al pulsar y
  `ptt-stop` con `{ release = true }` al soltar. Los binds generados invocan
  `$HOME/.local/bin/openassistant` porque Hyprland no hereda el `PATH` del shell
  y no encuentra `~/.local/bin`. `VoiceEngine` acumula los frames
  durante la pulsación sin emitir por VAD intermedio; al soltar cierra `parec`,
  descarta silencios/audios demasiado cortos (menos de 180 ms o sin voz) y
  transcribe el audio completo antes de llamar a `_on_transcript`. El estado se
  guarda en `config.toml` y el panel lo muestra con el interruptor PTT.

## Memoria y rutinas

El almacén `knowledge.sqlite3` usa FTS5, normalización, preferencias, alias y
evidencia contextual con decaimiento. [Guía](LEARNING.md).

- `turns.py` coordina una tarea; cada generación termina por SSE. El worker
  resuelve procedimientos o espera al panel sin bloquear el lector SSE.
- `workflows.py` valida y ejecuta operaciones declarativas. `learning.py`
  separa las generaciones auxiliares del historial y guarda métricas.
- El agente puede guardar o consultar manualmente con
  `openassistant memory add|find|list|forget|clear`.
- El estado de memoria no se borra con `Alt+B`; se borra con
  `openassistant memory clear --yes`.

El modo ejecutivo lo aplica el agente y el daemon refuerza el cierre: si la
respuesta no es una pregunta, añade `Cambio.`. El TTS redacta rutas absolutas
para no leerlas en voz alta.

## Notas y tareas

El documento privado vive en `~/.local/state/openassistant/notas.md` (0600). Es
Markdown legible con tres secciones: `Pendientes`, `Hechas` y `Notas`. Cada
tarea guarda su fecha de registro.

- El agente usa `openassistant notes add|note|done|delete|list|stale`.
- `done` mueve la tarea a `Hechas`; `delete` la elimina.
- Al primer prompt de cada sesión, el daemon revisa las tareas pendientes con
  más de `notes.stale_days` días (3 por defecto). Si hay alguna, retiene el
  prompt, publica la pregunta y espera la decisión gráfica antes de continuar.
- `Alt+N` cancela la pregunta y descarta el prompt retenido.

La libreta de ideas es un documento aparte:
`~/.local/state/openassistant/libreta.md` (0600). Es append-only desde el CLI
(`openassistant ideas add`), no tiene estados ni avisos, y el agente no la lee
salvo que el usuario lo pida. Está pensada para lectura manual.

## Seguridad

- El bridge solo escucha en loopback y exige un token aleatorio por arranque.
- `bridge.json` se crea con permisos `0600`.
- No se guardan secretos en el repo.
- `sudo`, `su`, `doas`, `pkexec` y `run0` están bloqueados a nivel de permisos de OpenCode.
- El daemon no ejecuta como root.
