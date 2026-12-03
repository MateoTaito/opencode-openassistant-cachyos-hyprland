# Agente de OpenCode

`openassistant.md` se instala en `~/.config/opencode/agents/openassistant.md`.

Contiene:

- El modelo `opencode-go/hy4-flash#none`.
- El límite de dos líneas y la pregunta para explicaciones largas.
- La regla de preguntar antes de buscar en internet cuando hay ambigüedad.
- El contexto del equipo: CachyOS, Hyprland 0.57 con Lua, Noctalia 5.6,
  monitores y Arctis Nova 7P.
- Las reglas de permisos V2:
  - `edit` y `shell` en `ask`;
  - allowlist de lectura, control de ventanas/audio/media, `openassistant-launch`
    y `openassistant-screenshot`;
  - `webfetch`/`websearch` en `ask`;
  - `sudo`, `su`, `mkfs`, `dd`, apagado y reinicio en `deny`;
  - `subagent` y `question` en `deny`.

Si cambias el modelo o los atajos, hazlo en
`~/.config/openassistant/config.toml` y ejecuta `openassistant render-binds`.
El agente se recarga con `opencode reload`.
