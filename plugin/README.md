# Plugin Noctalia: OpenAssistant

Este plugin aporta la interfaz de OpenAssistant dentro de Noctalia:

- `dots`: dos círculos en la barra. Rojo = captura de pantalla activa;
  azul = micrófono capturando ahora (en modo PTT solo mientras mantienes
  `Alt+|`). Al lado muestra el nombre del modelo actual y lo incluye en el
  tooltip.
- `panel`: panel flotante arriba a la derecha para consultas de texto y
  permisos. Se abre con `Alt+Z` o con `noctalia msg panel-toggle
  mateotaito/openassistant:panel`. Junto a **OpenAssistant** muestra el modelo
  actual; al pulsarlo consulta `/models` y abre un selector con secciones
  desplegables: **Favoritos** primero, luego **Modelos gratuitos** con todos
  los modelos Free, **OpenCode GO**, **OpenAI** (y proveedores extra), una
  estrella por modelo para marcar favoritos, un selector al lado
  para elegir el nivel de esfuerzo y el botón **Agregar proveedores**, que abre
  `opencode auth login` en una terminal. Al elegir un modelo envía
  `POST /model` y se reinicia la conversación. **TinyASR (experimental)** cambia
  la transcripción local mediante `POST /voice/stt` y muestra el motor activo.
  Al apagarlo se vuelve a Whisper sin reiniciar la conversación. **Modo
  pulsar para hablar (Alt + |)** activa/desactiva `POST /toggle-ptt`; en
  modo PTT el micrófono solo captura mientras se mantiene pulsado `Alt+|`. El
  botón **Historial** consulta `GET /history` y muestra la conversación actual.
  Si una respuesta queda recortada, **Ver más** expande localmente
  `full_answer` sin pedir otra respuesta al modelo; **Ver menos** la contrae.
  El botón **Macros**, junto a **Enviar**, muestra u oculta los atajos
  configurados. El panel consulta al desplegar cada lista, por lo que el daemon
  debe estar activo.
- `bridge`: servicio sin interfaz que se suscribe al SSE del daemon local y
  comparte el estado `oa` con el widget y el panel.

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
