# Plugin Noctalia: OpenAssistant

Este plugin aporta la interfaz de OpenAssistant dentro de Noctalia:

- `dots`: dos círculos en la barra. Rojo = captura de pantalla activa;
  azul = micrófono capturando ahora (en modo PTT solo mientras mantienes
  `Alt+|`). Al lado muestra el nombre del modelo actual y lo incluye en el
  tooltip.
- `panel`: panel flotante arriba a la derecha para consultas de texto y
  permisos. Se abre con `Alt+Z` o con `noctalia msg panel-toggle
  mateotaito/openassistant:panel`. Muestra el modelo actual junto al nombre
  del asistente. **Configuración** abre los ajustes y **Volver** conserva el borrador.
  Si una respuesta queda recortada, **Ver más** expande localmente
  `full_answer` sin pedir otra respuesta al modelo; **Ver menos** la contrae.
- `bridge`: servicio sin interfaz que se suscribe al SSE del daemon local y
  comparte el estado `oa` con el widget y el panel.

## Configuración del panel

- **Conversación**: el nombre del modelo principal abre el selector (`GET /models`)
  con favoritos, modelos gratuitos, proveedores y niveles de esfuerzo.
  **Agregar proveedores** abre `opencode auth login` en una terminal.
  Cambiar el modelo principal (`POST /model`) o pulsar **Nueva conversación**
  reinicia el contexto. **Historial** consulta `GET /history`.
- **Voz y micrófono**: activa las respuestas habladas (`POST /toggle-voice`)
  y el modo pulsar para hablar (`POST /toggle-ptt`, mantén `Alt+|` para hablar).
  **TinyASR (experimental)** cambia la transcripción local mediante
  `POST /voice/stt` y muestra el motor activo. Al apagarlo se vuelve a Whisper.
- **Aprendizaje**: cambia el modo, el modelo de aprendizaje o el supervisor
  (`POST /learning`). Los modelos auxiliares pueden heredar el principal. El
  supervisor puede aconsejar, desbloquear o asumir la tarea completa.
- **Seguridad y permisos**: límites de acciones y tiempo (`POST /limits`) y
  permisos temporales (`POST /security`). El panel ofrece **Durante esta tarea**
  solo para consultar una página o jugar una partida contra un bot.
- **Atajos de teclado**: **Mostrar** consulta `GET /hotkeys` y despliega
  las combinaciones actuales. **Ocultar** vuelve a plegarlas.

Los permisos, preguntas y atascos tienen prioridad sobre cualquier vista.

## Instalación

El instalador del repo copia este directorio a
`~/.local/share/noctalia/plugins/openassistant` y ejecuta:

```bash
noctalia msg config-reload
noctalia msg plugins enable mateotaito/openassistant
```

Para desarrollo, los cambios en los `.luau` se recargan en caliente. Los cambios
en `plugin.toml` requieren `noctalia msg config-reload`.

## Configuración de la barra

Añade el widget después del grupo de rendimiento:

```toml
[bar.default]
start = [ "launcher", "clock", "spacer_1", "group:g1", "mateotaito/openassistant:dots" ]
```

## Dependencias

- `grim` para las capturas.
- El binario `openassistant` en `PATH` (lo instala el repo).
- El daemon `openassistantd` activo.

`plugin_api = 56`; pensado para Noctalia 5.6.0. Si tu versión soporta otro rango,
ajusta el valor en `plugin.toml`.
