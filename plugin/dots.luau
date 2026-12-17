--!nonstrict
-- Two status dots next to Noctalia's system-monitor capsule.
local RED = "#ff453a"
local BLUE = "#0a84ff"
local OFF = "outline_variant"
local SPINNER = { "loader", "loader-2", "loader-3" }
local spin_index = 0
local last_working = false

local function spinner_name()
  return SPINNER[(spin_index % #SPINNER) + 1]
end

local function current()
  local state = noctalia.state.get("oa")
  return type(state) == "table" and state or {}
end

local function model_text(state)
  local name = state.model_name
  if type(name) == "string" and name ~= "" then
    return name
  end
  local raw = state.model
  if type(raw) == "string" and raw ~= "" then
    return raw:match("^[^/]+/([^#]+)") or raw
  end
  return ""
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
  local working = online and state.working == true
  local screen_text = screen and "Pantalla activa (Alt+X)" or "Pantalla desactivada (Alt+X)"
  local mic_text = mic and "Micrófono activo (Alt+C)" or "Micrófono desactivado (Alt+C)"
  local model_name = model_text(state)
  barWidget.setTooltip({
    { key = "Pantalla", value = screen and "activa" or "off" },
    { key = "Micrófono", value = mic and "activo" or "off" },
    { key = "Modelo", value = model_name ~= "" and model_name or "—" },
    { key = "Respuestas", value = state.voice_reply_enabled == false and "texto" or "voz" },
    { key = "Estado", value = working and (state.tts_active and "hablando" or "procesando") or "listo" },
    { key = "Daemon", value = online and "conectado" or "sin conexión" },
  })
  local items = {
    dot(screen and RED or OFF, screen_text),
    dot(mic and BLUE or OFF, mic_text),
  }
  if model_name ~= "" then
    table.insert(items, ui.label({
      text = model_name,
      fontSize = 11,
      color = "on_surface_variant",
      maxWidth = 190,
      maxLines = 1,
    }))
  end
  if working then
    table.insert(items, ui.glyph({
      name = spinner_name(),
      size = 13,
      color = "primary",
    }))
  end
  barWidget.render(ui.row({ gap = 6, align = "center" }, items))
end

noctalia.state.watch("oa", function()
  render()
end)

function update()
  local state = current()
  local working = state.online ~= false and state.working == true
  noctalia.setUpdateInterval(working and 120 or 500)
  if working then
    spin_index = spin_index + 1
    render()
  elseif last_working then
    render()
  end
  last_working = working
end
