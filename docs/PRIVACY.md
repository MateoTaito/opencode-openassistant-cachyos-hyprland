# Privacidad

## Qué se envía a OpenCode

- El texto de tus preguntas.
- Cuando el punto rojo está activo, una captura JPEG de la pantalla completa
  (o del monitor enfocado si `screen.capture = "focused"`).
- La transcripción local de tu voz cuando el micrófono está activo.
- La clase de la ventana activa, recuerdos y procedimientos seleccionados. Si la
  petición es pertinente, se añaden el directorio personal, pantallas detectadas
  o identificadores de aplicaciones. Estos datos llegan al proveedor.
- Si habilitas el aprendizaje, un modelo adicional recibe datos de esa tarea
  (petición, resultado, ejemplos de llamadas y aclaraciones). El supervisor
  recibe un resumen con acciones, contexto, errores y aclaraciones solo si lo
  eliges en el atasco. Puede recibir una captura nueva si el punto rojo está
  activo y marcas la opción en esa pausa. Los modos ejecutores también reciben
  resultados de las herramientas que usan. Los filtros de
  secretos son parciales: evita dictarlos o mostrarlos en pantalla.
- La consulta web autorizada comparte extractos del texto visible, enlaces y
  etiquetas de controles con el modelo que la ejecuta. Una URL puede incluir
  datos sensibles. Revisa el destino y evita introducir información privada.
  La partida contra el bot se procesa localmente en Firefox y se comunica con
  Chess.com. El navegador usa un perfil temporal separado del habitual.

OpenCode usa el proveedor configurado (`opencode-go` por defecto). El modelo
`deepseek-v4.1-flash` procesa las imágenes y el texto en el servicio remoto del proveedor.
Whisper, TinyASR y Piper se ejecutan **localmente**; el audio no sale del equipo.
Al preparar TinyASR por primera vez, `tinyasr-kit` descarga de Hugging Face el
modelo del idioma configurado y Silero VAD. Comprueba las sumas SHA-256 de las
descargas y guarda los modelos en `~/.local/share/openassistant/models/tinyasr/`.
Desactivar TinyASR conserva esos archivos para poder reutilizarlos sin conexión.

## Qué se guarda

- Capturas: `/tmp/openassistant/screen-*.jpg`, borradas al terminar la consulta
  salvo `screen.keep_screenshots`. Las capturas para el supervisor se eliminan
  siempre al finalizar. Borrar un archivo local no retira datos ya enviados.
- Audio: nunca se guarda; se procesa en memoria.
- Historial de OpenCode: la sesión oculta conserva los mensajes actuales en la
  base de datos local de OpenCode (igual que cualquier sesión).
- Sesiones anteriores: al reiniciar el contexto (`Alt+B`, cambio de modelo o
  interrupción de emergencia), la conversación se guarda en
  `~/.local/state/openassistant/past_sesions/` (0700) como Markdown (0600) con
  título, fecha, hora, duración, resumen y transcripción. No se sube al repo y
  se borra con `uninstall.sh --purge` o eliminando la carpeta.
- Logs: las transcripciones solo se registran si `privacy.log_prompts = true`.
- Estado local: `~/.local/state/openassistant/`. `knowledge.sqlite3` (0600)
  incluye recuerdos, evidencias por aplicación, métricas y observaciones de
  tareas incompletas de hasta 90 días.
  Conserva las aclaraciones y resultados locales hasta archivarlos. El comando
  `openassistant memory clear --yes` borra conocimientos, observaciones y evidencia de memoria;
  conserva las métricas, el archivo de sesiones, scripts y el `memory.json`
  antiguo. `environment.json` se regenera al iniciar el servicio.
- Notas y tareas: `~/.local/state/openassistant/notas.md` (0600). Es un
  documento local con las tareas y notas que el usuario pide guardar; no se
  sube al repositorio. Se puede editar o borrar como cualquier archivo.
- Libreta de ideas: `~/.local/state/openassistant/libreta.md` (0600). Guarda
  ideas libres, posiblemente ajenas al proyecto, y tampoco se sube al repo.
- Scripts reutilizables: `~/.local/share/openassistant/scripts/` (0700).
  Los manifiestos privados pueden contener rutas, enlaces o ejemplos de
  peticiones. No los publiques. Se conservan salvo con `uninstall.sh --purge`.
- Configuración: `~/.config/openassistant/config.toml`.
- Sesión: `~/.local/state/openassistant/session.json`.

## Interruptores

| Punto | Atajo | Efecto |
|---|---|---|
| Rojo | `Alt+X` | Deja de adjuntar capturas. El modelo no ve la pantalla. |
| Azul | `Alt+C` | Detiene `parec`; no se transcribe ni se envía voz. |
| Voz | `Alt+V` | Desactiva el TTS; el micrófono sigue activo y responde en texto. |
| Contexto | `Alt+B` | Archiva la conversación en `past_sesions/` y crea una sesión nueva sin contexto. |

El micrófono empieza activo (salvo que `voice.push_to_talk` esté activado):
toda frase detectada se transcribe localmente y se envía al modelo. Mientras
hay un prompt en curso se pausa automáticamente para evitar duplicados y se
reactiva al terminar la respuesta y el TTS. Si no quieres escucha permanente,
activa el modo pulsar para hablar en **Configuración → Voz y micrófono**, pon `push_to_talk = true`
en `[voice]`, desactiva la voz con `enabled = false` o pulsa `Alt+C` al iniciar.
En modo PTT el micrófono solo se abre mientras mantienes pulsado `Alt+|`.
Durante un atasco, el dictado se añade al borrador. Detener guarda el texto
localmente; reintentar lo envía al modelo y pedir supervisión lo comparte
también con el supervisor. Los permisos solo se responden en el panel.

La palabra clave “oye opee” se probó y se retiró por baja precisión. Queda como
trabajo futuro con un detector dedicado.

## Recomendaciones

- Usa un micrófono de diadema o auricular, no un micrófono de ambiente, para
  reducir ruido y activaciones accidentales.
- Si hay TV o conversaciones de fondo, apaga el micrófono con `Alt+C`; una
  palabra clave fiable queda como trabajo futuro.
- Revisa las solicitudes de permiso antes de aprobar `shell` o `edit`.
- No ejecutes el daemon como root.
