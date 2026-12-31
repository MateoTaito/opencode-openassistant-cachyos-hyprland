# Agente de OpenCode

`openassistant.md` se instala en `~/.config/opencode/agents/openassistant.md`.

Contiene:

- El modelo `opencode-go/deepseek-v4.1-flash#low`. El proveedor no ofrece la
  variante `none` para este modelo; `low` es la más baja disponible.
- `steps: 24`, configurable con `assistant.steps` y `openassistant render-agent`.
- El límite de dos líneas y la pregunta para explicaciones largas.
- La regla de buscar en internet directamente cuando no sabe algo.
- Las reglas para anotar, tachar y borrar tareas con `openassistant notes`.
- Las reglas para guardar ideas libres con `openassistant ideas`, sin leerlas por
  voz.
- Las reglas de **tareas largas con varios inputs**: verificar cada paso, límite
  de intentos, detenerse tras dos intentos sin progreso, evitar `while True`,
  `nohup` y procesos sin supervisión, y limpiar temporales y procesos.
- El protocolo JSON de [procedimientos y bloqueos](../docs/LEARNING.md).
  El daemon suministra el entorno detectado, recuerdos y scripts relevantes.
  La plantilla pública debe funcionar sin información personal.
- Las reglas de permisos: denegar por defecto, permitir `glob`, `websearch`
  y lecturas ordinarias. `shell`, `grep`, `webfetch` y `edit` requieren una
  decisión gráfica para esa operación. Se bloquean los comandos de elevación
  indicados en el agente y la lectura de varios archivos de credenciales.

Si cambias el modelo o los atajos, hazlo en
`~/.config/openassistant/config.toml` y ejecuta `openassistant render-agent`
para el modelo o `openassistant render-binds` para los atajos.
El agente se recarga con `opencode reload`.
