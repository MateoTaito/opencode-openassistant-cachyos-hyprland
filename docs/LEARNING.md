# Aprendizaje, procedimientos y métricas

## Empezar

En **Alt+Z → Configuración → Aprendizaje → Modo**, elige:

| Modo | Efecto |
|---|---|
| Desactivado (inicial) | Consulta memoria y procedimientos existentes, respeta preferencias explícitas y registra resultados locales. No llama al modelo de aprendizaje. |
| Próxima tarea | Aprende de una tarea. Vuelve a desactivado al empezar y conserva la autorización para completar una aclaración de esa tarea. |
| Continuo | Analiza en segundo plano cada tarea apta. Permanece activo entre reinicios. |

Puedes decir «Aprende cómo hacer esto» antes de la tarea, «Activa el modo
aprendizaje» o «Deja de aprender». Son controles locales. **Modelo de aprendizaje** cambia
quién aprende. **Supervisor** elige a quién consultar durante un atasco.
Elige **Usar modelo principal** para volver a heredar el modelo. Cada rol
admite su propia variante. Cambiar los auxiliares conserva la conversación.

```bash
openassistant learning mode once        # off | once | continuous
openassistant learning model ""         # heredar
openassistant learning supervisor ""    # heredar
openassistant metrics --days 7
```

La configuración persiste en `[learning]` de `~/.config/openassistant/config.toml`.
Los modelos usan `proveedor/modelo#variante`. El aprendizaje requiere
`memory.enabled` y `memory.auto_save`. Cambiar el modo afecta a tareas futuras;
un análisis ya iniciado puede terminar. Se omiten tareas detenidas o fallidas.
El aprendizaje y la supervisión usan sesiones temporales separadas, sin
herramientas. Revisa [qué recibe cada proveedor](PRIVACY.md).

## Qué se reutiliza

Cada petición de trabajo pasa por el agente. Antes de la primera generación
el daemon busca en SQLite FTS5, normaliza acentos, descarta palabras comunes
y ofrece hasta cuatro procedimientos y `memory.context_entries` recuerdos.
No descarga modelos de embeddings. La clase de la aplicación y los resultados
recientes influyen en el orden; el peso de un resultado se reduce a la mitad
cada siete días. Ver una sugerencia no cuenta como haberla usado.

Ejemplo: «reproduce música» propone Spotify. «Esta vez en YouTube» tiene
prioridad. «Prefiero YouTube para música» cambia la preferencia persistente
incluso con aprendizaje apagado. El orden de decisión es petición explícita,
preferencia, alias de la expresión completa, éxito contextual y aclaración.
Al aprender una aclaración, el procedimiento y el parámetro deben corresponder
al destino indicado y al nombre original. El alias no se extiende a otras
frases que compartan una palabra.

También puedes vincular un nombre concreto sin llamar al proveedor:

```bash
openassistant memory add alias "Grupo de ejemplo" --script youtube-open
openassistant memory add preference "música" --script spotify-open
openassistant memory find "Grupo de ejemplo" --json
```

El agente puede responder en texto o devolver una instrucción JSON al daemon:
`oa` con el ID ofrecido y `query`, `ask` para aclarar, `stuck` para detenerse
o `result` para comunicar un resultado con evidencia de herramienta. Se
comprueba de nuevo la versión activa antes de ejecutar. Las acciones simples
verificadas pueden terminar en silencio o con una frase local. La apertura se
contrasta con el cambio de ventana y su título o clase. Es una comprobación
indirecta. Una búsqueda en YouTube o Spotify abre resultados en el navegador.
Para confirmar reproducción de un enlace directo se exige que el reproductor
indique ese mismo enlace en estado `Playing` por MPRIS (`playerctl` o `busctl`).
Sin evidencia, se informa al agente de la incertidumbre para que la explique.

## Si se atasca

Al detectar dos fallos seguidos, una repetición sin avance, un límite o un
bloqueo comunicado por el agente, se abre el panel. Muestra petición, motivo,
número de intentos y resultados recientes. Escribe varias líneas o dicta
con el micrófono habitual (en PTT, `Alt+|`). El dictado solo rellena el campo.

- **Llamar al supervisor**: consulta una vez al modelo elegido, incluso con
  aprendizaje apagado. Recibe la petición, los últimos intentos y aclaraciones.
  La recomendación no concede permisos. Si falla, vuelves a decidir.
- **Seguir intentando (+4)**: pide otra estrategia con hasta cuatro intentos
  adicionales. Un nuevo bloqueo puede detener el turno antes.
- **Detener**: guarda la nota en el historial local y cancela esa tarea,
  sin enviarla al supervisor ni al aprendizaje. `Alt+N` también vacía la cola.

## Revisar los scripts privados

Son procedimientos JSON versionados en `~/.local/share/openassistant/scripts/`.
Cada carpeta contiene `manifest.json` (estado) y versiones `v1.json`, `v2.json`…
Las propuestas permiten de uno a ocho pasos y un único parámetro `{query}`.
Ejemplo para un archivo local `ejemplo.json`:

```json
{
  "id": "consultar-manual",
  "description": "Abrir la documentación de la API",
  "examples": ["manual de la API"],
  "steps": [{"op": "web", "value": "https://opencode.ai/docs/api"}],
  "reply": "brief"
}
```

```bash
openassistant scripts propose ejemplo.json
openassistant scripts list
openassistant scripts suspend consultar-manual
# Tras revisar el contenido de v1.json:
openassistant scripts approve consultar-manual 1
```

`approve` también sirve para volver a una versión anterior. Solo una primera
propuesta de navegación validada (`web`, `youtube`, `spotify`) puede activarse
automáticamente. Las actualizaciones quedan pendientes de revisión y no pueden
ampliar las operaciones de la versión activa. Tras tres fallos o correcciones
sin éxito intermedio se suspende el procedimiento privado.

`app` exige una coincidencia exacta. `open` admite carpetas y formatos de
documentos permitidos. `read` pide permiso para enviar texto al modelo.
Los cierres (`close-tab`, `close-window`) y `trash` requieren un manifiesto
manual y autorización gráfica de cada operación. Se comprueba de nuevo el
destino después de confirmar. Los manifiestos no admiten código ni shell.
Las herramientas nativas de OpenCode siguen sus propias reglas de permisos.

## Datos y diagnóstico

El entorno se detecta al iniciar y se escribe en `environment.json`. El
conocimiento privado se guarda en `knowledge.sqlite3` (0600), ambos bajo
`~/.local/state/openassistant/`. La primera apertura importa las entradas
válidas de `memory.json`, conserva el original y no repite la importación.
Una entrada manual está protegida frente a cambios automáticos. `Alt+B`
restablece la conversación y conserva la memoria. El respaldo en Markdown
funciona con cualquier modo de aprendizaje.

`openassistant metrics --days 7` resume entre 1 y 90 días:

- `runs`: por rol, modelo y resultado. `tasks` cuenta tareas o consultas
  auxiliares. `first_token_ms`, `first_action_ms` y `total_ms` son medias
  en milisegundos desde el inicio del turno; `null` indica falta de medida.
  La duración incluye esperas del panel. `generations` cuenta pasos de modelo
  terminados, `tools` llamadas a herramientas o procedimientos, `direct` finales
  locales y `stalls` pausas. Los tokens y el coste dependen de lo que reporte
  el proveedor. Una interrupción puede dejar el recuento incompleto.
- `evidence`: `retrieved` (encontrado), `presented` (ofrecido) y `used`
  (empleado), por elemento y contexto. Los estados son `success`, `failed`,
  `partial`, `unverified`, `corrected` y `cancelled`. Una corrección explícita
  como «ese no era» rectifica el turno anterior. Una respuesta informativa
  sin comprobación externa también aparece como `unverified`.

Para comparar latencias, usa tareas equivalentes y el mismo modelo. Pondera las
medias con sus muestras y separa los tres roles. El informe contiene IDs y
clases de ventanas: comparte solo agregados. Las instrucciones de diagnóstico
están en la [skill de mantenimiento](../.opencode/skills/openassistant-editor/SKILL.md).

## Comprobaciones del repositorio

`python scripts/check.py` ejecuta los tests con un HOME temporal. `lua tests/panel.lua`
prueba los controles con un bridge simulado. `python scripts/privacy.py` examina
el índice de Git y CI lo verifica en cada envío. Para activarlo también antes
de cada commit, con un repositorio que no tenga otros hooks, usa
`git config --local core.hooksPath .githooks`. El control detecta patrones
conocidos; revisa el contenido preparado para publicar.
