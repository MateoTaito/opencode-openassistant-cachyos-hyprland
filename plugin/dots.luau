--!nonstrict
-- Two status dots next to Noctalia's system-monitor capsule.
local RED = "#ff453a"
local BLUE = "#0a84ff"
local OFF = "outline_variant"

local function current()
  local state = noctalia.state.get("oa")
  return type(state) == "table" and state or {}
end

local function dot(color, tooltip)
  return ui.box({
    width = 9,
    height = 9,
    radius = 5,
    fill = color,
    tooltip = tooltip,
  })
end

local function render()
  local state = current()
  local online = state.online ~= false
  local screen = online and state.screen_enabled == true
  local mic = online and state.mic_enabled == true
  local screen_text = screen and "Pantalla activa (Alt+X)" or "Pantalla desactivada (Alt+X)"
  local mic_text = mic and "Micrófono activo (Alt+C)" or "Micrófono desactivado (Alt+C)"
  barWidget.setTooltip({
    { key = "Pantalla", value = screen and "activa" or "off" },
    { key = "Micrófono", value = mic and "activo" or "off" },
    { key = "Respuestas", value = state.voice_reply_enabled == false and "texto" or "voz" },
    { key = "Daemon", value = online and "conectado" or "sin conexión" },
  })
  barWidget.render(ui.row({ gap = 6, align = "center" }, {
    dot(screen and RED or OFF, screen_text),
    dot(mic and BLUE or OFF, mic_text),
  }))
end

noctalia.state.watch("oa", function()
  render()
end)

function update()
  noctalia.setUpdateInterval(500)
  render()
end
