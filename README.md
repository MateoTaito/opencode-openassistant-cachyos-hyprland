# OpenAssistant para CachyOS + Hyprland + Noctalia

Asistente permanente construido sobre **OpenCode** con el modelo
`opencode-go/deepseek-v4.1-flash#low`. DeepSeek V4.1 Flash no ofrece la
variante `none`; `low` es la más baja disponible. Ve tu pantalla bajo demanda,
escucha por el micrófono por defecto del sistema (o el nodo que indiques en
`voice.mic_node`), transcribe con Whisper o TinyASR y lee las respuestas con Piper.

Probado en:

- CachyOS rolling
- Hyprland 0.57.2 (configuración Lua)
- Noctalia Shell 5.8.0
- OpenCode 2.7.0
- Python 3.12 (gestionado con `uv`)

## Qué hace

- Mantiene una **sesión oculta de OpenCode** en `~` con
  `deepseek-v4.1-flash#low`; no abre ninguna ventana. El servicio arranca
  OpenCode automáticamente al iniciar sesión (`opencode service start`).
- Añade **dos círculos** en la barra de Noctalia, junto al grupo de rendimiento:
  - **Rojo**: captura de pantalla habilitada.
  - **Azul**: micrófono activo.
  - Junto a ellos se muestra el **nombre del modelo** que está usando OpenAssistant.
- **Alt+X** activa/desactiva la captura de pantalla.
- **Alt+Z** abre un panel pequeño arriba a la derecha para consultas de texto.
  Junto a **OpenAssistant** se muestra el modelo actual. El botón
  **Configuración** reúne las opciones del panel en cinco secciones.
- **Alt+C** activa/desactiva el micrófono.
- **Alt+V** desactiva las respuestas habladas; sigues pudiendo hablar y el
  asistente responde solo en el panel.
- **Alt+B** reinicia el agente y borra el contexto de la conversación.
- **Alt+N** interrumpe el prompt actual, detiene la voz y reactiva el micrófono.
- **Modo pulsar para hablar (PTT)**: se activa o desactiva en
  **Configuración → Voz y micrófono**. Mientras está activo, el micrófono solo
  captura cuando mantienes pulsado **Alt+|** y envía la consulta al soltar las teclas.
- Mientras trabaja aparece un **spinner** junto a los puntos y el micrófono se
  pausa automáticamente para no capturar duplicados. Se reactiva al terminar.
- Busca recuerdos y procedimientos locales antes de consultar al modelo.
  Usa **Configuración → Aprendizaje** para enseñar una tarea o aprender de forma continua.
  [Guía de aprendizaje, scripts, atascos y métricas](docs/LEARNING.md).
- Modo ejecutivo: para una orden responde solo el resultado, sin narración ni
  ofertas; cierra con **“Cambio.”**.
- Al pedir permiso para editar muestra el destino en el panel.
- Con el micrófono activo, la voz se transcribe y se envía como prompt; la
  respuesta se muestra y se lee en voz alta (o solo en texto con `Alt+V`).
- Adjunta una captura actual de la pantalla a cada consulta cuando el punto rojo
  está activo.
- Respuestas de **máximo 2 líneas**. Si hace falta más, el modelo pregunta
  primero si quieres la explicación larga.
- Si no sabe algo o necesita un dato actual, busca en internet directamente.
- El panel requiere confirmación gráfica para editar o ejecutar acciones de riesgo.
- En **tareas largas con varios inputs** verifica cada paso, tiene un límite de
  intentos y se detiene limpiamente si no progresa; no deja bucles ni procesos
  en segundo plano. Los scripts reutilizables se guardan en
  `~/.local/share/openassistant/scripts/`.

## Panel de consulta

Abre el panel con `Alt+Z` y pulsa **Configuración**. Usa **Volver** para
regresar a la consulta sin perder lo que estabas escribiendo.

| Sección | Opciones |
|---|---|
| Conversación | Modelo principal, nivel de esfuerzo, favoritos, proveedores, historial y nueva conversación (`Alt+B`). |
| Voz y micrófono | Respuestas habladas (`Alt+V`), pulsar para hablar y transcripción con TinyASR o Whisper. |
| Aprendizaje | Modo, modelo de aprendizaje, supervisor y tipo de intervención. |
| Seguridad y permisos | Límites de acciones y tiempo por tarea, y permisos temporales. |
| Atajos de teclado | **Mostrar** u **Ocultar** los siete atajos configurados. |

Los permisos, las preguntas pendientes y los atascos aparecen directamente,
incluso si tienes abierta la configuración.

## Atajos

En **Configuración → Atajos de teclado → Mostrar** verás las combinaciones
de la sección `[hotkeys]`. Estos son los valores predeterminados:

| Atajo | Acción |
|---|---|
| `Alt+X` | Captura de pantalla on/off (punto rojo) |
| `Alt+Z` | Panel de consulta rápida |
| `Alt+C` | Micrófono on/off (punto azul) |
| `Alt+V` | Respuestas habladas on/off; sigue escuchando y responde solo en texto |
| `Alt+B` | Reinicia el agente y borra el contexto de la conversación |
| `Alt+N` | Interrumpe el prompt actual y detiene la voz |
| `Alt+\|` | Mantener pulsado para hablar en modo PTT |

Si cambias los atajos en `~/.config/openassistant/config.toml`, vuelve a generar
`~/.config/hypr/config/openassistant.lua` y recarga Hyprland para aplicarlos:

```bash
openassistant render-binds
hyprctl reload
```

## Instalación

```bash
git clone https://github.com/MateoTaito/opencode-openassistant-cachyos-hyprland.git
cd opencode-openassistant-cachyos-hyprland
./install.sh
```

El instalador:

1. Comprueba CachyOS/Arch, Hyprland, Noctalia y OpenCode.
2. Instala `grim`, `libnotify` y PipeWire si faltan (con `sudo`).
3. Crea un entorno Python 3.12 en `~/.local/share/openassistant/venv`.
4. Instala el agente en `~/.config/opencode/agents/openassistant.md`.
5. Copia el plugin a `~/.local/share/noctalia/plugins/openassistant`.
6. Añade el widget a la barra de Noctalia y habilita el plugin.
7. Genera los binds de Hyprland.
8. Instala y activa `openassistantd.service` como servicio de usuario.
9. Descarga los modelos de Whisper y Piper, y prueba la voz.

Opciones:

```bash
./install.sh --skip-voice      # sin micrófono/TTS
./install.sh --skip-packages   # no usa pacman
./install.sh --skip-bar        # no toca la barra de Noctalia
```

Si el instalador no puede añadir el widget, abre **Noctalia → Ajustes → Barra**
y añade `mateotaito/openassistant:dots` después del grupo de rendimiento.

## Uso

```bash
openassistant status
openassistant ask --wait "¿Qué ventana tengo abierta?"
openassistant ask --wait --long "Explícame el error del log"
openassistant speak "Prueba de voz"
openassistant toggle-screen
openassistant toggle-mic
openassistant toggle-voice
openassistant toggle-ptt
openassistant reset
openassistant memory list
openassistant memory find "tesis"
openassistant doctor
```

Desde el panel (`Alt+Z`) escribe la pregunta y pulsa Enter. La respuesta se
queda en el panel y se lee en voz alta.

Si la respuesta se recorta para caber en el panel, pulsa **Ver más** para
expandir el texto completo guardado localmente (no vuelve a consultar al
modelo); **Ver menos** la vuelve a contraer.
**Configuración → Conversación → Historial** muestra los
mensajes de usuario y asistente de la conversación actual, sin el contexto
interno inyectado (aplicación activa, memoria, captura).

### TinyASR (experimental)

En **Configuración → Voz y micrófono**, activa **TinyASR (experimental)**.
La primera vez se descargan el modelo del idioma de `voice.stt_language` y el
detector de voz (unos 33 MiB en español). Puedes seguir usando Whisper mientras
se prepara. Espera a que el panel muestre **En uso: TinyASR**.
Apaga el mismo interruptor para volver a
**Whisper**, el motor predeterminado.

La elección se guarda en `[voice] stt_backend` y se aplica sin reiniciar la
conversación. Funciona con el micrófono continuo y con pulsar para hablar.
Para dictar, por ejemplo, 90 segundos seguidos, usa **Alt+|** en modo PTT.
Si TinyASR falla, el panel avisa y OpenAssistant intenta usar Whisper.
Puedes [probar los dos motores](docs/INSTALL.md#probar-tinyasr) sin cambiar
la configuración.

### Modo pulsar para hablar

En **Configuración → Voz y micrófono** encontrarás **Modo pulsar para hablar**.
Al activarlo:

- el micrófono queda apagado en reposo (el punto azul no está encendido);
- mantener pulsado **Alt+|** abre el micrófono y captura el audio;
- el silencio intermedio no dispara respuestas: se recoge todo hasta soltar;
- al soltar las teclas se cierra el micrófono, se transcribe y se envía la
  instrucción; si no hubo voz, no se envía nada;
- el modo queda guardado en `[voice] push_to_talk` y se restaura al reiniciar;
- mientras el modo está activo, `Alt+C` no activa el micrófono permanente;
- en un atasco puedes dictar contexto con **Alt+|**. Decide con los botones.

Al desactivar el interruptor se vuelve al micrófono siempre activo habitual.

### Tareas largas y scripts reutilizables

Para tareas que necesitan varios inputs o pasos encadenados, el agente:

- define objetivo, verificación y límite de intentos antes de empezar;
- comprueba el estado después de cada input y se detiene si dos intentos
  seguidos no producen el cambio esperado;
- puede ejecutar procedimientos validados con parámetros;
- evita `while True`, reintentos ilimitados, `nohup`, `&` y procesos sin
  supervisión;
- al terminar o cancelar, cierra su Firefox y limpia el perfil, las capturas
  temporales y el directorio que creó para la tarea;
- no afirma que terminó algo sin verificar el resultado;
- si se atasca, ofrece supervisor, cambio de estrategia o detener.

Cada avance comprobado permite continuar por etapas. El máximo predeterminado
es de 160 acciones y 20 minutos por tarea, incluidas pausas, reintentos e
intervenciones del supervisor. Cámbialo en **Configuración → Seguridad y permisos**.
El modo **Resolutivo** permite al supervisor actuar y devolver el control al
principal. También puedes usarlo como **Asesor** o elegir **Sustitución completa**.
Consulta [supervisión y aprendizaje](docs/LEARNING.md).

Los **scripts reutilizables a nivel general** (no los de una sola tarea) se
guardan en `~/.local/share/openassistant/scripts/` con nombre claro y sin
secretos ni datos personales. Es una carpeta persistente (0700); se conserva al
desinstalar sin `--purge` y se borra con `--purge`. Los scripts de un solo uso
van en el directorio privado de la tarea y se eliminan al terminar.

### Firefox y ajedrez

El instalador descarga Firefox para Playwright. Al pedir una interacción web,
OpenAssistant puede abrir una ventana visible con un perfil nuevo, consultar
el texto y los controles de la página, pulsar, rellenar y verificar resultados.
El perfil se descarta al finalizar. Las páginas públicas deben usar HTTPS.

Ejemplo: «Juega una partida de ajedrez contra el bot de Chess.com en Firefox».
En el panel, **Durante esta tarea** cubre todas las jugadas de esa partida.
**Permitir una vez** requiere confirmar cada jugada por separado. El controlador
solo juega en la página de bots, como invitado con blancas frente al bot
predeterminado. Calcula jugadas sencillas localmente y contrasta el tablero con
las reglas de ajedrez. Si cambia el sitio o la posición no coincide, se detiene.

### Cambiar de modelo

En **Configuración → Conversación**, pulsa el nombre del **Modelo principal**. El
selector muestra primero **Favoritos**, luego **Modelos gratuitos** con todos
los modelos Free, **OpenCode GO** y **OpenAI** (y los proveedores extra que
agregues), y al final **Agregar proveedores**, que abre `opencode auth login` en
una terminal. Pulsa el encabezado de una sección para desplegarla o contraerla. Cada modelo tiene
una estrella para marcarlo como favorito y un selector al lado para elegir su
nivel de esfuerzo (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`;
si un modelo no ofrece variantes se usa tal cual). Los favoritos y el esfuerzo
elegido por modelo se guardan en `~/.local/state/openassistant/models.json`.
Al cambiar de modelo se actualizan `[assistant] model` en tu configuración y el
agente instalado, se recarga OpenCode y se crea una sesión nueva, por lo que se
pierde el contexto de la conversación. No se puede cambiar mientras el
asistente está trabajando o esperando un permiso.

## Configuración

Archivo: `~/.config/openassistant/config.toml`

```toml
[assistant]
# DeepSeek V4.1 Flash 1017 no ofrece "none"; "low" es la variante más baja.
model = "opencode-go/deepseek-v4.1-flash#low"
agent = "openassistant"
workdir = "~"
max_lines = 2
max_chars = 240
steps = 24
response_timeout_s = 300
executive_mode = true
end_marker = "Cambio."

[screen]
enabled = true
mode = "on_demand"   # on_demand | off
capture = "all"      # all | focused
quality = 85

[voice]
enabled = true
# Vacío = source por defecto del sistema; o el nombre exacto de `pactl list short sources`.
mic_node = ""
fallback_to_default = true
stt_model = "small"
stt_language = "es"
tts_voice = "es_ES-davefx-medium"
vad_silence_ms = 700
vad_threshold = 300
# true: micrófono solo activo manteniendo Alt+| (modo push-to-talk).
push_to_talk = false

[memory]
enabled = true
auto_save = true
save_searches = true
max_entries = 200
context_entries = 4

[notes]
enabled = true
stale_days = 3

[hotkeys]
screen = "ALT+X"
panel = "ALT+Z"
mic = "ALT+C"
voice = "ALT+V"
reset = "ALT+B"
interrupt = "ALT+N"
ptt = "ALT+|"
```

Para cambiar de modelo puedes usar el [selector del panel](#cambiar-de-modelo) o editar el
archivo manualmente. Si lo editas a mano, aplica el cambio con:

```bash
openassistant render-agent        # aplica modelo y steps al agente
opencode reload
openassistant reset               # descarta la sesión anterior
systemctl --user restart openassistantd.service
```

Para cambiar los atajos, edita el archivo y regenera los binds:

```bash
openassistant render-binds
hyprctl reload
```

## Permisos

El agente `openassistant` usa el sistema de permisos de OpenCode V2:

- Lectura ordinaria, glob, websearch y aperturas locales validadas: directas.
- Shell general, edición, grep y webfetch: autorización individual. Se mantienen
  las denegaciones de elevación de privilegios.
- Los cierres y operaciones destructivas requieren confirmación en el panel.
  Revisa el destino y el comando completo: un shell autorizado actúa como tu usuario.
- Las solicitudes simultáneas se muestran en orden. **Durante esta tarea**
  solo se ofrece para consultar la URL indicada o jugar una partida contra el bot.
  Puedes desactivarlo en **Seguridad y permisos**. Los clics y formularios
  de otras webs se confirman individualmente.

## Privacidad

- Las capturas se guardan temporalmente en `/tmp/openassistant` y se borran al
  terminar la consulta.
- El audio no se guarda.
- El micrófono empieza **activo** (salvo en modo PTT) y toda frase detectada se
  transcribe y se envía al modelo. Mientras hay un prompt en curso se pausa
  automáticamente y se reactiva al terminar. `Alt+C` lo apaga y el punto azul
  desaparece. En modo PTT solo se captura mientras mantienes `Alt+|`.
- El punto rojo indica que la captura está habilitada; `Alt+X` la apaga.
- Whisper, TinyASR y Piper corren localmente. OpenCode recibe la petición,
  contexto seleccionado y la captura si está activa. [Detalles de privacidad](docs/PRIVACY.md).
- `~/.local/state/openassistant/knowledge.sqlite3` (0600) contiene recuerdos,
  métricas y anotaciones locales de la sesión. `openassistant memory clear --yes`
  vacía los recuerdos. El respaldo anterior `memory.json` se conserva.
- Las notas y tareas se guardan en `~/.local/state/openassistant/notas.md`
  (0600). Es un documento local, no se sube al repo.
- La libreta de ideas se guarda en `~/.local/state/openassistant/libreta.md`
  (0600), también local y fuera del repo.
- Al reiniciar el contexto (`Alt+B`, cambio de modelo o interrupción de
  emergencia), la conversación anterior se archiva como Markdown en
  `~/.local/state/openassistant/past_sesions/` (0700). Cada archivo (0600) lleva
  el tema como título, fecha y hora de inicio y fin, duración, motivo, resumen
  de peticiones/resultados/herramientas y la transcripción limpia.
- Los scripts reutilizables se guardan en
  `~/.local/share/openassistant/scripts/` (0700). El agente no debe guardar
  secretos ni datos personales ahí; revisa su contenido antes de compartirlos.
- Si te molesta la escucha permanente, pon `enabled = false` en `[voice]` o usa
  `Alt+C`. La palabra clave “oye opee” se retiró por baja precisión; queda como
  trabajo futuro (ver abajo).

## Memoria y rutinas

- `openassistant memory list` muestra lo guardado.
- `openassistant memory find "algo"` busca apps, rutas, búsquedas y rutinas.
- `openassistant memory add file /ruta --label "descripción"` guarda manualmente.
- `openassistant memory add routine "abrir tesis" --label "Abrir carpeta y último PDF"` guarda una rutina.
- `openassistant memory forget "algo"` y `openassistant memory clear --yes` limpian.

La consolidación automática viene apagada. El selector permite activarla para
una tarea o de forma continua. `openassistant metrics --days 7` resume el uso.

## Notas y tareas

Documento privado: `~/.local/state/openassistant/notas.md` (0600).

- `openassistant notes add "Comprar filtro"` anota una tarea con la fecha.
- `openassistant notes note "Idea suelta"` guarda una nota libre.
- `openassistant notes list` muestra pendientes y notas.
- `openassistant notes done "filtro"` la mueve a “Hechas”.
- `openassistant notes delete "filtro"` la borra.
- `openassistant notes path` muestra la ruta del documento.

El agente las gestiona con lenguaje natural: “anota que debo hacer X”,
“termine la tarea X” o “tacha de la lista X”. Si hay tareas pendientes con más
de `notes.stale_days` días (3 por defecto), en el primer prompt de cada sesión
pregunta si quiere borrarlas.

## Libreta de ideas

Documento privado e independiente de las tareas:

```text
~/.local/state/openassistant/libreta.md
```

- `openassistant ideas add "Idea suelta"` anota una idea con la fecha.
- `openassistant ideas list` las muestra en orden de registro.
- `openassistant ideas path` muestra el documento.

El agente la usa cuando dices “anota la idea X” o “apunta en la libreta X”. No
lee la libreta en voz alta ni la mezcla con las tareas; está pensada para que la
leas manualmente cuando quieras.

## Arquitectura

```
Alt+X / Alt+Z / Alt+C / Alt+V / Alt+B / Alt+N
        │
        ▼
openassistant (CLI) ──HTTP/SSE──► openassistantd (Python, systemd --user)
                                      │
                                      ├─ OpenCode (sesión oculta, deepseek-v4.1-flash#low)
                                      ├─ grim (captura)
                                      ├─ parec → faster-whisper o TinyASR
                                      └─ piper → pw-play
        ▲
        │
Plugin Noctalia (Luau): puntos rojo/azul, spinner + panel Alt+Z
```

- `openassistantd` es la única fuente de verdad del estado.
- El plugin se suscribe al SSE del daemon y pinta la barra/panel.
- OpenCode se usa a través de su API local (Basic auth del servicio ya
  existente); no se guardan credenciales en el repo.
- El daemon escribe `bridge.json` en `$XDG_RUNTIME_DIR/openassistant` con el
  token local (modo 0600).

Más detalle en [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Ideas y posibles implementaciones pendientes en [docs/IDEAS.md](docs/IDEAS.md).

## Diagnóstico

```bash
openassistant doctor
systemctl --user status openassistantd.service
journalctl --user -u openassistantd.service -f
```

Problemas habituales en [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Desinstalar

```bash
./uninstall.sh          # conserva config, scripts, modelos y entorno
./uninstall.sh --purge  # borra también config, scripts, modelos y venv
```

## Skill para editar el asistente

El repo incluye la skill **`openassistant-editor`** en
`.opencode/skills/openassistant-editor/SKILL.md`. El instalador también la copia
a `~/.config/opencode/skills/` para tenerla disponible desde cualquier sesión.

Sirve para cambiar modelo, pasos, hotkeys, voz, agente, plugin, systemd, hacer
pruebas y publicar releases sin desincronizar el repo de la instalación real.

```text
@openassistant-editor
```

## Desarrollo

```bash
uv venv --python 3.12 .venv
uv pip install -e '.[voice]'
.venv/bin/openassistantd
```

No hay que ejecutar nada como root.

## Trabajo futuro

- **Palabra clave “oye opee”**: se implementó y se retiró porque Whisper la
  reconocía de forma irregular. Queda pendiente usar un detector dedicado
  (openWakeWord, Porcupine o similar) en lugar de filtrar transcripciones.
- Detección de intención para no enviar conversaciones de fondo al modelo.

## Licencia

MIT. Ver [LICENSE](LICENSE).
