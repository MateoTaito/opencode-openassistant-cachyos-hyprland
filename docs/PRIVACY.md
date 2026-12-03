# Privacidad

## Qué se envía a OpenCode

- El texto de tus preguntas.
- Cuando el punto rojo está activo, una captura JPEG de la pantalla completa
  (o del monitor enfocado si `screen.capture = "focused"`).
- La transcripción local de tu voz cuando el micrófono está activo.

OpenCode usa el proveedor configurado (`opencode-go` por defecto). El modelo
`hy4-flash` procesa las imágenes y el texto en el servicio remoto del proveedor.
Whisper y Piper se ejecutan **localmente**; el audio no sale del equipo.

## Qué se guarda

- Capturas: `/tmp/openassistant/screen-*.jpg`, borradas al terminar la consulta.
- Audio: nunca se guarda; se procesa en memoria.
- Historial de OpenCode: la sesión oculta conserva los mensajes en la base de
  datos local de OpenCode (igual que cualquier sesión).
- Logs: journal del servicio; no incluyen audio. Las transcripciones se registran
  a nivel INFO en el journal (`Transcripción: ...`). Si no quieres eso, sube el
  nivel de log o desactiva la voz.
- Configuración: `~/.config/openassistant/config.toml`.
- Sesión: `~/.local/state/openassistant/session.json`.

## Interruptores

| Punto | Atajo | Efecto |
|---|---|---|
| Rojo | `Alt+X` | Deja de adjuntar capturas. El modelo no ve la pantalla. |
| Azul | `Alt+C` | Detiene `parec`; no se transcribe ni se envía voz. |

El micrófono empieza activo. Si no quieres escucha permanente, pon
`enabled = false` en `[voice]` o pulsa `Alt+C` al iniciar.

## Recomendaciones

- Usa el micrófono del Arctis, no un micrófono de ambiente, para reducir ruido y
  activaciones accidentales.
- Si hay TV o conversaciones de fondo, apaga el micrófono o añade una palabra
  clave en una futura versión.
- Revisa las solicitudes de permiso antes de aprobar `shell` o `edit`.
- No ejecutes el daemon como root.
