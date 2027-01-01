---
name: OpenAssistant Editor
description: Edita, configura, prueba y publica OpenAssistant (CachyOS + Hyprland + Noctalia + OpenCode): modelo, pasos, hotkeys, voz, agente, plugin, systemd y releases. Úsala siempre que haya que modificar el asistente o su instalación.
---

# OpenAssistant Editor

Skill para modificar el asistente de forma segura y mantener sincronizados el
repositorio y la instalación real del usuario.

## Localizar el repositorio

```bash
REPO="${REPO:-$HOME/opencode-openassistant-cachyos-hyprland}"
if [ ! -d "$REPO/.git" ]; then
  echo "No encuentro el repo en $REPO" >&2
  exit 1
fi
cd "$REPO"
```

No asumas que estás dentro del repo: el plugin y el daemon se instalan fuera.
Trabaja siempre desde `$REPO` y luego sincroniza.

## Mapa de archivos

| Archivo | Función |
|---|---|
| `src/openassistant/config.py` | Defaults, esquema y escritura de `config.toml` |
| `src/openassistant/models.py` | Modelos disponibles y elección de variante mínima |
| `src/openassistant/history.py` | Limpieza y orden del historial de conversación |
| `src/openassistant/daemon.py` | Estado, cola, micrófono, permisos, spinner, Alt+N |
| `src/openassistant/turns.py` | Seguimiento de tareas, aclaraciones, atascos y reanudación |
| `src/openassistant/browser.py` | Firefox temporal, DOM y validación de la partida de invitado contra el bot |
| `src/openassistant/memory.py` | SQLite, migración, filtrado y evidencia |
| `src/openassistant/workflows.py` | Selección, versiones, validación y ejecución de procedimientos |
| `src/openassistant/learning.py` | Entorno, modelos auxiliares, métricas y consolidación |
| `src/openassistant/opencode.py` | Descubrimiento/arranque de OpenCode, sesión y SSE |
| `src/openassistant/voice.py` | VAD, Whisper, Piper, pausa/reanudación del micrófono |
| `src/openassistant/screenshot.py` | Captura con `grim` y contexto de ventana |
| `src/openassistant/cli.py` | CLI, `doctor`, `render-agent`, `render-binds` |
| `agent/openassistant.md` | Prompt, modelo, `steps` y permisos OpenCode |
| `plugin/` | Plugin Noctalia: `dots`, `panel`, `bridge` |
| `systemd/openassistantd.service` | Arranque, reintentos, `KillMode`, limpieza |
| `config/config.example.toml` | Configuración de referencia del repo |
| `install.sh` / `uninstall.sh` | Instalación reproducible |
| `docs/` | Arquitectura, instalación, privacidad y troubleshooting |

Instalación real:

```text
~/.config/openassistant/config.toml
~/.config/opencode/agents/openassistant.md
~/.config/opencode/skills/openassistant-editor/SKILL.md
~/.local/share/openassistant/venv/
~/.local/share/openassistant/scripts/
~/.local/share/noctalia/plugins/openassistant/
~/.config/systemd/user/openassistantd.service
~/.config/hypr/config/openassistant.lua
```

## Reglas de oro

1. Edita primero el **repo** para cambios generales; luego sincroniza la instalación.
2. Mantén las personalizaciones exclusivamente en la instalación: nombres,
   rutas personales, equipo, pantallas, modelo elegido, atajos particulares,
   preferencias aprendidas y procedimientos privados. Respeta el estilo,
   los límites y el resto de defaults públicos al cambiar datos locales.
3. No edites `~/.config/openassistant/config.toml` sin actualizar también
   `config/config.example.toml` si el valor es un default del proyecto.
4. No guardes tokens, contraseñas ni contenido de `service.json` en el repo.
5. No uses `sudo` para editar archivos del usuario.
6. Antes de cambiar el modelo o el contexto, avisa y ofrece `openassistant reset`.
7. Si cambias el prompt o permisos del agente, prueba una operación real de
   lectura, una edición y un comando bloqueado.
8. No reinicies el equipo para probar cambios. Usa `systemctl --user restart`.
9. Para cambios generales sigue la sección Release. No publiques ajustes
   locales ni diagnósticos privados. Conserva el historial Git.

## Flujo estándar de cambio

```bash
cd "$REPO"

# 1. Editar archivos del repo (config, agente, plugin, daemon, docs)

# 2. Reinstalar el paquete Python en el venv real
uv pip install --python "$HOME/.local/share/openassistant/venv/bin/python" -e "$REPO[voice]"

# 3. Sincronizar agente y aplicar modelo/steps de la config
cp agent/openassistant.md "$HOME/.config/opencode/agents/openassistant.md"
openassistant render-agent
openassistant render-binds

# 4. Sincronizar plugin Noctalia
rm -rf "$HOME/.local/share/noctalia/plugins/openassistant"
cp -r plugin "$HOME/.local/share/noctalia/plugins/openassistant"
noctalia msg config-reload
noctalia msg plugins disable mateotaito/openassistant
noctalia msg plugins enable mateotaito/openassistant

# 5. Recargar OpenCode y Hyprland
opencode reload
hyprctl reload

# 6. Reiniciar el daemon (config, timeout, estado)
systemctl --user restart openassistantd.service

# 7. Verificar
openassistant doctor
openassistant status
```

Si `opencode` no está en `PATH`, usa `$HOME/.opencode/bin/opencode`.
Si no existe `noctalia` en `PATH`, revisa la instalación de Noctalia antes de
seguir.

## Configuración

Archivo del usuario: `~/.config/openassistant/config.toml`.
Defaults del repo: `src/openassistant/config.py` y `config/config.example.toml`.

| Sección | Campos importantes |
|---|---|
| `[assistant]` | `model`, `steps`, `response_timeout_s`, `max_actions`, `task_timeout_s`, `max_lines`, `max_chars`, `executive_mode`, `end_marker` |
| `[screen]` | `enabled`, `mode`, `capture`, `quality` |
| `[voice]` | `enabled`, `mic_node`, `stt_model`, `stt_language`, `tts_voice`, `vad_*`, `push_to_talk` |
| `[memory]` | `enabled`, `auto_save`, `save_searches`, `max_entries`, `context_entries` |
| `[learning]` | `mode`, `model`, `supervisor`, `supervisor_mode` |
| `[security]` | `task_permissions` |
| `[hotkeys]` | `screen`, `panel`, `mic`, `voice`, `reset`, `interrupt` |
| `[server]` | `host`, `port` |

Reglas:

- `assistant.steps` es el máximo de pasos del agente; por defecto 24. Después de
  cambiarlo ejecuta `openassistant render-agent` y `opencode reload`.
- `assistant.response_timeout_s` es el timeout del daemon; requiere reiniciar
  `openassistantd`.
- `assistant.model` usa `proveedor/modelo#variante`. DeepSeek V4.1 Flash 1017
  solo ofrece `low`, `high` y `max`; **`none` no existe** para ese modelo.
- El selector de **Configuración → Conversación → Modelo principal** (`Alt+Z`)
  agrupa los modelos de `/api/model`: primero
  **Favoritos** (estrella persistente en
  `~/.local/state/openassistant/models.json`), luego **Modelos gratuitos** con
  todos los modelos Free (por nombre `[free]`, proveedor `opencode` o costo
  cero), **OpenCode GO**, **OpenAI** y proveedores extra; los gratuitos no se
  repiten en sus proveedores, cada sección se despliega o contrae pulsando su
  encabezado y termina con **Agregar proveedores** (`POST /providers/add`, que abre
  `opencode auth login` en una terminal). Cada modelo tiene un selector de
  nivel de esfuerzo (`POST /model/variant`); al elegir modelo se usa el esfuerzo
  guardado o, por defecto, la variante de menor razonamiento (`none`, `minimal`,
  `low`, `medium`, `high`, `xhigh`, `max`; sin variante si no ofrece). Al
  cambiar actualiza `config.toml` y el agente instalado, recarga OpenCode y
  reinicia la sesión; no está permitido mientras el asistente trabaja o espera
  permiso. Endpoints nuevos: `POST /model/variant`, `POST /model/favorite` y
  `POST /providers/add`.
- La barra muestra el nombre del modelo (`state.model_name`) junto a los dos
  círculos (pantalla/micrófono).
- `hotkeys.interrupt` controla `Alt+N`; `reset` controla `Alt+B`; `voice`
  controla `Alt+V`; `mic` controla `Alt+C`; `screen` controla `Alt+X`; `ptt`
  controla `Alt+|` (push-to-talk, con bind de pulsar y soltar).
- `voice.push_to_talk = true` mantiene el micrófono apagado en reposo y solo lo
  abre mientras se mantiene `Alt+|`; al soltar transcribe y recién entonces
  envía. El interruptor del panel (`POST /toggle-ptt`) persiste el valor.
- `voice.tts_voice` debe tener el formato `locale-hablante-calidad` que usa
  `openassistant setup-voice`.

## Recetas

### Cambiar modelo

Desde el panel: `Alt+Z` → **Configuración → Conversación → Modelo principal**
→ elige uno de la lista (o ajusta su nivel de esfuerzo con el selector al lado)
→ pulsa su nombre para aplicarlo. El daemon consulta `/api/model`, usa el
esfuerzo guardado para ese modelo (o, por defecto, la variante de menor
razonamiento), escribe `assistant.model` en
`~/.config/openassistant/config.toml`, actualiza el agente instalado, ejecuta
`opencode reload` y recrea la sesión (se pierde el contexto). Verifica:

```bash
openassistant status | jq '{model,model_name,session_id}'
curl -sS -H "Authorization: Bearer $(jq -r .token "$XDG_RUNTIME_DIR/openassistant/bridge.json")" \
  "$(jq -r .url "$XDG_RUNTIME_DIR/openassistant/bridge.json")/models" | jq
```

También puedes hacerlo a mano:

```bash
# editar ~/.config/openassistant/config.toml
# [assistant]
# model = "opencode-go/deepseek-v4.1-flash#low"
openassistant render-agent
opencode reload
openassistant reset       # la sesión anterior conserva el modelo viejo
openassistant status
```

Verifica que la API del agente tenga el modelo y los pasos esperados:

```bash
$HOME/.opencode/bin/opencode api get /api/agent | jq \
  '.data[] | select(.id=="openassistant") | {model,steps}'
```

### Cambiar pasos o timeout

```bash
# editar assistant.steps / response_timeout_s en la config
openassistant render-agent
opencode reload
systemctl --user restart openassistantd.service
openassistant doctor
```

### Cambiar un hotkey

```bash
# editar [hotkeys] en la config
openassistant render-binds
hyprctl reload
hyprctl binds -j | jq '.[] | select(.modmask==8) | {key,dispatcher,arg}'
```

Actualiza también `hypr/openassistant.lua`, README y docs si el cambio es del
proyecto, no solo del usuario.

### Tareas largas y scripts reutilizables

- El límite de cada etapa se renueva con avances comprobados. `max_actions` y
  `task_timeout_s` incluyen al supervisor. Modos: `advise` (sin herramientas),
  `resolve` (desbloquea y devuelve el control) y `replace` (termina la tarea).
- El prompt del agente (`agent/openassistant.md`) define verificación tras cada
  input, límite de intentos, parada tras dos intentos sin progreso, prohibición
  de `while True`, `nohup` y procesos sin supervisión, y limpieza de temporales.
- `src/openassistant/daemon.py` sanea la respuesta final con
  `sanitize_final_text()`: corta razonamiento filtrado tras la última etiqueta
  de cierre (`</think>`, `</thinking>`, `</reasoning>`) y elimina avisos
  `MAXIMUM STEPS REACHED`; si solo queda el aviso usa un mensaje limpio.
- Los scripts generales reutilizables se guardan en
  `~/.local/share/openassistant/scripts/` (0700, `SCRIPTS_DIR` en `config.py`).
  Los de un solo uso van en el directorio de `{"oa":"scratch"}` y se borran al terminar.
- Pruebas de Firefox con HTML local: instala Firefox con `python -m playwright install firefox`
  en el venv y ejecuta `OA_FIREFOX_TEST=1 .venv/bin/python -m unittest discover -s tests -p test_browser.py`.
  No controles perfiles personales ni automatices partidas contra personas.
- El instalador crea `scripts/`; `uninstall.sh --purge` lo borra, sin `--purge`
  se conserva.
- Tras cambiar el prompt o los permisos, prueba una lectura permitida, una
  edición que pida permiso, un comando bloqueado y una tarea larga simulada.

### Modo pulsar para hablar (PTT)

- Activar/desactivar: **Configuración → Voz y micrófono → Modo pulsar para hablar**
  en el panel (`Alt+Z`) o `openassistant toggle-ptt`. Se guarda en
  `[voice] push_to_talk`.
- Mientras el modo está activo, `mic_enabled` solo es `true` durante la
  pulsación de `Alt+|`; `VoiceEngine` no emite por VAD intermedio y transcribe
  todo el audio al soltar. Ignora silencios y audios sin voz.
- El bind se genera con `openassistant render-binds`: `openassistant ptt-start`
  al pulsar y `openassistant ptt-stop` con `{ release = true }` al soltar.
  `ptt = "ALT+|"` se traduce al keysym de Hyprland `bar`.
- En modo PTT `Alt+C` no activa el micrófono permanente. Con un atasco abierto
  `Alt+|` dicta en el campo opcional. Solo los botones resuelven la pausa.

### Cambiar la voz o el micrófono

```bash
# editar [voice] en la config
openassistant setup-voice          # descarga/prueba Piper + Whisper
systemctl --user restart openassistantd.service
openassistant doctor
openassistant speak "Prueba de voz"
```

El micrófono se pausa durante el trabajo y se reanuda al terminar. Los permisos
se confirman exclusivamente en el panel. Se puede autorizar la consulta de una
URL concreta o una partida contra el bot durante la tarea. No otorgues permisos
temporales para terminal, edición ni formularios.

### Notas y tareas

- Documento: `~/.local/state/openassistant/notas.md` (0600).
- Comandos:

```bash
openassistant notes add "Comprar filtro"
openassistant notes note "Idea suelta"
openassistant notes list
openassistant notes done "filtro"
openassistant notes delete "filtro"
openassistant notes path
```

- `done` mueve a “Hechas”; `delete` borra.
- Al primer prompt de cada sesión, el daemon pregunta por tareas con más de
  `notes.stale_days` días (3 por defecto). La respuesta se da en el panel.
- No metas secretos en las notas.

### Libreta de ideas

- Documento: `~/.local/state/openassistant/libreta.md` (0600).
- Comandos:

```bash
openassistant ideas add "Idea suelta"
openassistant ideas list
openassistant ideas path
```

- Es independiente de `notes`: las tareas van a `notas.md`; las ideas a
  `libreta.md`.
- No se lee por voz ni se muestra salvo que el usuario lo pida; es para lectura
  manual.

### Memoria y rutinas

- Archivo: `~/.local/state/openassistant/knowledge.sqlite3` (0600). SQLite FTS5.
  La migración conserva `memory.json`. Mantén los archivos fuera de Git.
- `[learning] mode = "off" | "once" | "continuous"`. `model` y `supervisor`
  independientes; vacío hereda el principal. La pausa por atasco solo consulta
  al supervisor si lo pide el usuario. El histórico es un respaldo privado.
- Lee `docs/LEARNING.md` para scripts, aprobaciones, métricas y ejemplos.
- El agente puede usar:

```bash
openassistant memory list
openassistant memory find "tesis"
openassistant memory add file /ruta --label "descripción"
openassistant memory add routine "revisar tesis" --label "Abrir carpeta y último PDF"
openassistant memory forget "algo"
openassistant memory clear --yes
```

No borres la memoria al cambiar de modelo o hotkey; solo `Alt+B` borra contexto
de conversación, no memoria.

### Diagnóstico de aprendizaje y rendimiento

1. Ejecuta `openassistant metrics --days 7`, `openassistant observations` y `openassistant scripts list`.
   Elige el intervalo pedido (1–90 días). Separa primary, learning y supervisor.
   Para comparar intervalos anidados resta totales y pondera las medias por
   sus tamaños de muestra (`first_token_samples`, `first_action_samples`,
   `tasks` para duración). Si faltan datos, indícalo.
2. Reporta periodo, número de tareas, distribución por resultado, latencia media
   al primer token y a la primera acción, duración, generaciones, herramientas,
   tokens, coste reportado y bloqueos. `direct` cuenta respuestas locales
   tras la decisión del agente. Un coste cero puede indicar tarifa no informada.
   Los tiempos de tarea incluyen esperas de intervención; los nulos son desconocidos.
3. En `evidence` compara `retrieved`, `presented` y `used` por elemento y
   contexto. Solo `used/success` demuestra uso con éxito. Desglosa `failed`,
   `partial`, `corrected`, `unverified` y `cancelled`. Calcula éxito verificado
   sobre usos y muestra los denominadores. Los IDs de memoria y clases de
   ventana pueden ser privados: resume sin pegarlos en reportes públicos.
4. Muchas presentaciones sin uso: ensaya consultas sintéticas en `workflows.select`
   y revisa alias, intención, decaimiento y límite de contexto. Fallos agrupados:
   revisa prerrequisitos de esa aplicación, evidencias y versión activa, sin
   ejecutar a ciegas los scripts. Si hay regresión, reproduce primero en un HOME
   temporal, agrega una prueba y compara con la versión previa. No apruebes ni
   reanudes scripts por cuenta propia.
5. Para comprobar ahorro compara peticiones equivalentes con y sin procedimiento,
   con el mismo modelo y una sesión nueva de prueba. Distingue simulación y uso real.
   Evita conclusiones sin datos suficientes. No envíes capturas, sesiones privadas,
   prompts ni salidas de herramientas a un proveedor para diagnosticar por defecto.

### Estilo ejecutivo

- `assistant.executive_mode = true` añade `assistant.end_marker` (`Cambio.`) a
  respuestas que no terminan en pregunta.
- El agente debe responder a órdenes con una sola línea de resultado, sin
  narrar pasos ni ofrecer acciones al final.
- El TTS redacta rutas absolutas; el panel conserva el detalle.

### Editar el agente

1. Edita `agent/openassistant.md` (prompt, modelo, `steps`, `permissions`).
2. Copia a `~/.config/opencode/agents/openassistant.md`.
3. Ejecuta `openassistant render-agent` si cambiaste modelo o `steps`.
4. Ejecuta `opencode reload`.
5. Conserva la sesión del usuario. Usa una sesión temporal independiente en pruebas.
6. Prueba:
   - una lectura permitida;
   - una edición que pida permiso;
   - `sudo` denegado;
   - una respuesta de máximo 2 líneas.

Permisos: denegar por defecto, `read` ordinario, `glob` y `websearch` directos.
`shell`, `grep`, `edit` y `webfetch` requieren confirmación gráfica. Las reglas
de elevación siguen en deny. Ninguna decisión destructiva se autoriza por voz.

### Editar el plugin Noctalia

- `plugin/dots.luau`: círculos rojo/azul, spinner de trabajo y nombre del modelo.
- `plugin/panel.luau`: panel Alt+Z, estado, permisos, **Ver más** local y
  **Configuración** (Conversación, Voz y micrófono, Aprendizaje, Seguridad y permisos y Atajos de teclado).
- `plugin/bridge.luau`: SSE del daemon y estado compartido `oa`.
- `plugin/lib/api.luau`: helper HTTP/SSE.

Después de editar:

```bash
rm -rf "$HOME/.local/share/noctalia/plugins/openassistant"
cp -r plugin "$HOME/.local/share/noctalia/plugins/openassistant"
noctalia msg config-reload
noctalia msg plugins disable mateotaito/openassistant
noctalia msg plugins enable mateotaito/openassistant
```

El plugin declara `plugin_api = 56`; Noctalia 5.6.0 soporta 3–56. Revisa
`~/.cache/noctalia/noctalia.log` si no carga.

### Cambiar systemd / arranque

El unit debe mantener:

- `ExecStartPre=-/usr/bin/env opencode service start`
- `StartLimitIntervalSec=0`
- `Restart=always`
- `KillMode=process`
- `ExecStopPost` que limpia `parec`

Después:

```bash
cp systemd/openassistantd.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user restart openassistantd.service
systemctl --user status openassistantd.service
```

No vuelvas a depender de abrir la TUI de OpenCode manualmente.

## Estado y UI

Campos que el plugin consume desde `noctalia.state` (`oa`):

| Campo | Significado |
|---|---|
| `working` | Hay prompt, cola o TTS en curso; muestra spinner |
| `busy` | OpenCode está ejecutando el turno |
| `tts_active` | Piper está hablando |
| `mic_enabled` | Captura activa ahora (no preferencia histórica) |
| `voice_reply_enabled` | Alt+V: respuestas habladas on/off |
| `ptt_enabled` | Modo push-to-talk: micrófono solo con Alt+\| mantenido |
| `screen_enabled` | Alt+X: captura on/off |
| `model` | Modelo configurado (`proveedor/modelo#variante`) |
| `model_name` | Nombre visible del modelo en panel y barra |
| `permission` | Permiso pendiente, si existe |
| `answer`, `streaming`, `error` | Texto para el panel |

El spinner se apaga cuando `working` pasa a `false`. El micrófono se pausa
cuando empieza el trabajo y se reanuda al terminar la ejecución y el TTS. Si el
spinner se queda fijo, revisa `openassistant status`, prueba `Alt+N` y
`openassistant interrupt`.

## Verificación obligatoria

```bash
cd "$REPO"
uvx ruff check src tests scripts --select F,E9
.venv/bin/python scripts/check.py
lua tests/panel.lua
noctalia plugins lint plugin
openassistant render-agent
openassistant doctor
openassistant status
```

Checklist manual:

- [ ] `Alt+X` cambia el punto rojo.
- [ ] `Alt+C` cambia el punto azul.
- [ ] `Alt+V` alterna voz/texto.
- [ ] `Alt+B` crea una sesión nueva sin contexto.
- [ ] `Alt+N` interrumpe un prompt y reactiva el micrófono.
- [ ] El botón **Ver más** de una respuesta recortada muestra `full_answer`
      localmente y **Ver menos** lo contrae, sin enviar `/explain`.
- [ ] **Configuración** agrupa las opciones y **Volver** conserva el borrador.
- [ ] **Conversación → Historial** carga y muestra los mensajes de la conversación
      actual desde `GET /history` (sin razonamiento ni contexto inyectado).
- [ ] El interruptor PTT del panel activa/desactiva el modo y persiste en
      `[voice] push_to_talk`.
- [ ] En modo PTT el micrófono está apagado en reposo, se abre manteniendo
      `Alt+|`, y no responde hasta soltar.
- [ ] `Alt+Z` abre el panel.
- [ ] Una respuesta con razonamiento filtrado o `MAXIMUM STEPS REACHED` se
      muestra saneada (cubierto en `tests/test_long_tasks.py`).
- [ ] Existe `~/.local/share/openassistant/scripts` (0700) y se conserva al
      desinstalar sin `--purge`.
- [ ] El nombre del modelo aparece junto a **OpenAssistant** y junto a los dos
      círculos de la barra.
- [ ] El selector de modelo muestra Favoritos primero, luego Modelos
      gratuitos, OpenCode GO y OpenAI, permite desplegar/contraer cada
      sección, marcar estrellas y elegir el nivel de esfuerzo, y ofrece Agregar
      proveedores al final; cambiar de modelo o esfuerzo reinicia la
      conversación.
- [ ] Al enviar un prompt aparecen spinner y micrófono pausado.
- [ ] El spinner desaparece después del TTS.
- [ ] El micrófono vuelve solo tras terminar.
- [ ] `systemctl --user restart openassistantd` tarda menos de 2 s.
- [ ] No queda `parec` después de `stop`.
- [ ] OpenCode sigue activo tras reiniciar el daemon.

## Release

Siempre que haya cambios en el repo (mantener el remoto al día):

1. Actualiza versión en `pyproject.toml`, `src/openassistant/__init__.py`,
   `src/openassistant/cli.py` y `plugin/plugin.toml`.
2. Reinstala/copia plugin y ejecuta `doctor`.
3. Commit, tag y release:

```bash
git add -p
# Añade archivos nuevos revisados por nombre. Revisa el índice antes de publicar.
git diff --cached --stat
python scripts/privacy.py
git commit -m "vX.Y.Z: descripción"
git tag -a vX.Y.Z -m "OpenAssistant vX.Y.Z"
git push origin master
git push origin vX.Y.Z
gh release create vX.Y.Z --title "OpenAssistant vX.Y.Z" --notes "..."
gh run list --limit 3
```

## No hacer

- No uses `sudo` para tocar archivos del repo o del usuario.
- No borres `~/.local/state/openassistant/session.json` sin avisar: pierde contexto.
- No cambies `steps` o el modelo solo en el repo sin `render-agent`.
- No cambies un hotkey solo en README sin `render-binds`.
- No edites el plugin instalado y el repo por separado.
- No uses `#none` con `deepseek-v4.1-flash`: el proveedor responde `Variant unavailable`.
- No añadas secretos, tokens ni el contenido de `service.json` al repo ni a
  `~/.local/share/openassistant/scripts/`.
- No dejes scripts temporales, capturas ni procesos opacos en `/tmp`; los
  reutilizables generales van en `~/.local/share/openassistant/scripts/`.
