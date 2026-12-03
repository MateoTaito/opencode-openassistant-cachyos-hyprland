# Ideas y posibles implementaciones

Documento de trabajo para recordar mejoras que **no están implementadas**.
Fecha: 2026-12-03. Versión de referencia: v0.1.16.

## 1. Terminal visible controlada por el asistente

**Objetivo:** que el asistente abra una terminal en pantalla, ejecute `opencode`,
escriba un prompt y lo lance, mientras el usuario ve todo el proceso.

**Decisión provisional:** usar `wtype` (Opción A). `tmux` queda descartado por
ahora. No implementar todavía.

**Estado actual:**

- `wtype` 0.4 está instalado en `/usr/bin/wtype`; falta probarlo en la ventana
  dedicada.
- `kitty`, `tmux` y `hyprctl` están disponibles.
- El agente puede abrir Kitty con `openassistant-launch kitty`.
- Puede lanzar comandos visibles con:
  `hyprctl dispatch exec -- "kitty -e <comando>"`.
- No existe un helper de terminal ni una verificación de foco.
- El prompt del agente menciona `wtype`, pero no define un procedimiento seguro.
- `openassistant-launch terminal` no funciona: no hay una app llamada
  “terminal”; hay que usar `kitty`.

### Opción A — Helper `openassistant-terminal` con wtype (recomendada)

Crear un CLI pequeño que encapsule `wtype` y verifique siempre la ventana activa.

Comandos propuestos:

```bash
openassistant-terminal open
openassistant-terminal type "opencode"
openassistant-terminal key Return
openassistant-terminal type "Explícame este proyecto"
openassistant-terminal key Return
openassistant-terminal status
openassistant-terminal close
```

Comportamiento:

- `open`: lanza Kitty con una clase única, por ejemplo:
  ```bash
  kitty --class openassistant-terminal --title "OpenAssistant Terminal"
  ```
  Espera a que aparezca en `hyprctl clients -j`, la enfoca por dirección y guarda
  la dirección en un estado temporal.
- `type`: comprueba que la ventana activa es la terminal dedicada. Si no lo es,
  intenta enfocarla y vuelve a comprobar. Si no coincide, aborta sin escribir.
- `key`: envía `Return`, `Escape`, `Tab` o `C-c` con `wtype -k` / modificadores.
- `run`: escribe un comando y pulsa Enter.
- `status`: muestra ventana objetivo, ventana activa y si es seguro escribir.
- `close`: cierra solo la ventana dedicada.

Configuración propuesta:

```toml
[terminal]
enabled = true
app = "kitty"
class = "openassistant-terminal"
type_delay_ms = 15
focus_timeout_s = 3
```

Cambios necesarios:

- Nuevo `src/openassistant/terminal.py`.
- Entrada `openassistant-terminal` en `[project.scripts]`.
- Sección `[terminal]` en `config.py` y `config/config.example.toml`.
- Comprobaciones en `openassistant doctor` para `wtype`, `kitty` y `hyprctl`.
- Dependencias en `install.sh` (`wtype`, `kitty`).
- Reglas nuevas en `agent/openassistant.md`.
- Documentación en README, arquitectura y skill del editor.
- Tests unitarios con mocks para el guard de foco y el mapeo de teclas.
- Prueba manual real en Hyprland.

Ventajas:

- Es determinista si se verifica el foco antes de cada escritura.
- No necesita `tmux`.
- Aísla `wtype`; si mañana se cambia de herramienta, solo se sustituye el
  backend del helper.
- El usuario ve la terminal y el texto apareciendo.

Riesgos:

- `wtype` escribe en la ventana activa: si el foco cambia, el texto puede ir a
  otra aplicación. El guard de foco es obligatorio.
- Hay que esperar a que Kitty tenga el shell listo y a que la TUI de `opencode`
  termine de arrancar.
- Si `opencode` muestra un onboarding o selector de sesión, el prompt puede no
  ir al campo correcto. Conviene verificar con captura antes de escribir.

### Opción B — `wtype` directo desde el prompt (mínima)

Actualizar solo el prompt del agente y `doctor` para que abra Kitty, enfoque la
ventana y escriba con `wtype` directamente.

Ventajas:

- Menos código.
- Usa lo que ya está instalado.

Desventajas:

- Mucho más frágil: depende de que el modelo compruebe el foco en cada paso.
- Es fácil que el texto acabe en otra ventana.
- No hay estado de la ventana objetivo ni verificación centralizada.

### Opción C — tmux + kitty (descartada por ahora)

Crear una sesión tmux, abrir Kitty conectada a ella y escribir con
`tmux send-keys`.

Ventajas:

- No depende del foco: `send-keys` va siempre al panel de tmux.
- Muy robusto para automatizar una TUI.

Desventajas:

- Añade tmux como capa visible y dependencia.
- Se descartó porque no se prevé útil más adelante.

### Opción D — Kitty remote control

Lanzar Kitty con control remoto y usar `kitty @ send-text` contra un socket
dedicado.

Ventajas:

- Envía texto a una ventana concreta sin depender del foco global.
- Más preciso que `wtype`.

Desventajas:

- Requiere configuración de Kitty (`allow_remote_control`, socket).
- Depende de Kitty y de la seguridad del socket.
- Más complejo de instalar y documentar.

### Opción E — Solo lanzamiento visible

Abrir directamente una terminal con el comando o el prompt:

```bash
hyprctl dispatch exec -- "kitty -e opencode"
hyprctl dispatch exec -- "kitty -e opencode --prompt 'Di hola'"
```

Ventajas:

- Inmediato, sin tecleo ni automatización de ventanas.
- El usuario ve el resultado en pantalla.

Desventajas:

- No cumple el flujo de “escribir `opencode`, escribir el prompt y lanzarlo”.
- El prompt se pasa como argumento, no se ve tecleado.

### Seguridad común a todas las opciones

- Usar siempre una ventana dedicada con clase única
  (`openassistant-terminal`), nunca una ventana arbitraria.
- Verificar `hyprctl activewindow -j` antes de cada `wtype`.
- Abortar si la ventana activa no es la objetivo; no reintentar en otra ventana.
- No escribir contraseñas, tokens ni datos sensibles en la terminal visible.
- No escribir si la pantalla está bloqueada.
- Cerrar la sesión dedicada al terminar.

### Checklist de prueba manual

1. Abrir la terminal dedicada y comprobar que aparece y queda enfocada.
2. Escribir `echo hola` y verificar que se ejecuta en Kitty.
3. Abrir `opencode` y esperar a que la TUI esté lista.
4. Escribir un prompt y comprobar que aparece en la TUI y se lanza.
5. Ver la respuesta en pantalla.
6. Enfocar otra ventana y comprobar que el helper aborta sin escribir.
7. Cerrar la terminal y verificar que el estado temporal se limpia.

## 2. Palabra clave fiable

**Estado:** idea futura; la palabra clave “oye opee” se probó y se retiró por
baja precisión.

Posibles líneas:

- Motor local de keyword spotting (openWakeWord, Vosk, Porcupine).
- Modelo entrenado para una palabra propia.
- Confirmación visual en el panel antes de enviar el prompt.
- Modo “siempre escuchando” con pausa durante TTS y permisos.

Riesgos:

- Falsos positivos y consumo constante de micrófono/CPU.
- Privacidad: el audio no debe salir del equipo.
- Necesita una fase de pruebas con distintas voces y ruido ambiente.

## 3. Criterios para retomar una idea

Antes de implementar:

- Confirmar que no existe ya una solución nativa en Hyprland/Noctalia/OpenCode.
- Añadir el comando o la opción a `config.example.toml` y a `doctor`.
- Documentar el flujo y los límites de seguridad.
- Añadir tests unitarios de la lógica sin GUI.
- Hacer una prueba manual visible en Hyprland.
- Actualizar `agent/openassistant.md` y la skill `openassistant-editor`.
