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
- El contexto del equipo: CachyOS, Hyprland 0.57 con Lua, Noctalia 5.6,
  monitores y Arctis Nova 7P.
- Las reglas de permisos V2:
  - `edit` en `ask`;
  - `shell` en `allow`, salvo `sudo`, `su`, `doas`, `pkexec` y `run0`, que están
    denegados;
  - `webfetch`/`websearch` en `allow`;
  - `subagent` y `question` en `deny`.

Si cambias el modelo o los atajos, hazlo en
`~/.config/openassistant/config.toml` y ejecuta `openassistant render-binds`.
El agente se recarga con `opencode reload`.
