--!nonstrict
-- Small Alt+Z query panel. The daemon is the source of truth; this panel only
-- renders shared state and posts user actions.
local api = require("./lib/api.luau")

local state = {}
local dirty = true
local panel_open = false
local last_signature = ""
local open_count = 0
local input_generation = 0
local draft = ""
local local_error = ""
local macros = nil

local macro_actions = {
  { key = "screen", label = "Activar o desactivar la captura de pantalla" },
  { key = "panel", label = "Abrir o cerrar este panel" },
  { key = "mic", label = "Activar o desactivar el micrófono" },
  { key = "voice", label = "Activar o desactivar las respuestas habladas" },
  { key = "reset", label = "Iniciar una conversación nueva" },
  { key = "interrupt", label = "Interrumpir la consulta o la voz" },
}

local function trim(value)
  return (tostring(value or ""):gsub("^%s+", ""):gsub("%s+$", ""))
end

local function state_signature()
  local permission = state.permission
  local question = state.question
  return table.concat({
    tostring(state.online),
    tostring(state.busy),
    tostring(state.working),
    tostring(state.answer or ""),
    tostring(state.error or ""),
    tostring(state.tts_active),
    tostring(state.truncated),
    tostring(state.voice_reply_enabled),
    tostring(state.voice_online),
    tostring(permission and (permission.id or true) or false),
    tostring(question and (question.kind or true) or false),
    tostring(question and question.text or ""),
  }, "\1")
end

local function voice_mode()
  if state.voice_reply_enabled == false then
    return " · texto"
  end
  if state.voice_online then
    return " · voz"
  end
  return ""
end

local function status_text()
  if state.online == false then
    return "Sin daemon"
  end
  if state.permission then
    return "Permiso pendiente" .. voice_mode()
  end
  if state.question then
    return "Pregunta pendiente" .. voice_mode()
  end
  if state.working then
    if state.tts_active then
      return "Hablando…" .. voice_mode()
    end
    return "Procesando…" .. voice_mode()
  end
  if state.error and state.error ~= "" then
    return "Error" .. voice_mode()
  end
  return "Listo" .. voice_mode()
end

local function answer_text()
  if local_error ~= "" then
    return local_error
  end
  if state.permission then
    local permission = state.permission
    local resources = permission.resources or {}
    local detail = table.concat(resources, "\n")
    local question = tostring(permission.question or "")
    if question ~= "" then
      if detail ~= "" then
        return question .. "\n" .. detail
      end
      return question
    end
    local action = tostring(permission.action or "acción")
    if detail == "" then
      detail = tostring(permission.message or "El modelo necesita tu permiso.")
    end
    return "Permiso para " .. action .. ":\n" .. detail
  end
  if state.question then
    return tostring(state.question.text or "Responde sí o no.")
  end
  if state.busy and state.streaming and state.streaming ~= "" then
    return state.streaming
  end
  if state.busy then
    return "Pensando…"
  end
  if state.error and state.error ~= "" then
    return state.error
  end
  if state.answer and state.answer ~= "" then
    return state.answer
  end
  return "Escribe una pregunta o pulsa Alt+Z para cerrar."
end

local function permission_buttons()
  if not state.permission then
    return nil
  end
  return ui.row({ gap = 8, align = "center" }, {
    ui.button({ text = "Permitir", onClick = "onAllowOnce" }),
    ui.button({ text = "Siempre", onClick = "onAllowAlways" }),
    ui.button({ text = "Rechazar", onClick = "onReject" }),
  })
end

local function question_buttons()
  if not state.question or state.question.kind ~= "stale" then
    return nil
  end
  return ui.row({ gap = 8, align = "center" }, {
    ui.button({ text = "Sí, borrar", onClick = "onStaleYes" }),
    ui.button({ text = "No", onClick = "onStaleNo" }),
  })
end

local function macro_list()
  if not macros.hotkeys then
    return ui.label({ text = macros.error or "Cargando atajos…", fontSize = 13, color = "on_surface_variant" })
  end

  local rows = {}
  for _, action in ipairs(macro_actions) do
    local binding = trim(macros.hotkeys[action.key]):gsub("%s*%+%s*", " + ")
    if binding == "" then
      binding = "Sin asignar"
    end
    table.insert(rows, ui.label({
      text = binding .. " — " .. action.label,
      fontSize = 13,
      color = "on_surface",
    }))
  end
  return ui.column({ gap = 4 }, rows)
end

local function render()
  dirty = false
  local header = ui.row({ align = "center", gap = 6 }, {
    ui.label({ text = "OpenAssistant", fontSize = 16, fontWeight = "bold", color = "on_surface", flexGrow = 1 }),
    ui.label({ text = status_text(), fontSize = 12, color = "on_surface_variant" }),
    ui.button({
      glyph = state.voice_reply_enabled == false and "volume-off" or "volume",
      tooltip = "Alt+V: respuestas habladas on/off",
      onClick = "onToggleVoice",
    }),
    ui.button({ glyph = "refresh", tooltip = "Alt+B: reiniciar el contexto", onClick = "onReset" }),
    ui.button({ glyph = "x", onClick = "onClose" }),
  })

  local body = {
    header,
    ui.scroll({ flexGrow = 1, gap = 8 }, {
      ui.label({
        text = answer_text(),
        color = (state.error and state.error ~= "") and "error" or "on_surface",
        maxLines = (state.permission or state.question) and 8 or 6,
      }),
    }),
  }

  if macros then
    table.insert(body, 2, macro_list())
  end

  local permission = permission_buttons()
  if permission ~= nil then
    table.insert(body, permission)
  else
    local question = question_buttons()
    if question ~= nil then
      table.insert(body, question)
    elseif state.truncated then
      table.insert(body, ui.row({ gap = 8, align = "center" }, {
        ui.label({ text = "Respuesta recortada", fontSize = 12, color = "on_surface_variant", flexGrow = 1 }),
        ui.button({ text = "Ver más", onClick = "onExplain" }),
      }))
    end
  end

  table.insert(body, ui.row({ gap = 8, align = "center" }, {
    ui.input({
      key = "query-" .. tostring(open_count) .. "-" .. tostring(input_generation),
      value = draft,
      placeholder = state.permission and "Responde el permiso arriba" or (state.question and "Responde sí o no" or "Pregunta rápida…"),
      focus = true,
      submitOnEnter = true,
      onChange = "onQueryChange",
      onSubmit = "onSubmit",
      enabled = state.permission == nil,
      flexGrow = 1,
    }),
    ui.button({ text = "Enviar", onClick = "onSend", enabled = state.permission == nil }),
    ui.button({
      text = "Macros",
      tooltip = macros and "Ocultar atajos" or "Mostrar atajos",
      onClick = "onToggleMacros",
    }),
  }))

  panel.render(ui.column({ flexGrow = 1, gap = 10 }, body))
  last_signature = state_signature()
end

function update()
  noctalia.setUpdateInterval(100)
  if dirty then
    render()
  end
end

local function sync(next_state)
  if type(next_state) == "table" then
    -- Copia local: el panel no debe mutar la tabla compartida sin avisar.
    local copy = {}
    for key, value in pairs(next_state) do
      copy[key] = value
    end
    state = copy
  end
end

local function refresh_state()
  api.get("/state", function(res)
    if not res or not res.ok then
      return
    end
    local body = res.body
    if type(body) == "string" and body ~= "" then
      local ok, decoded = pcall(noctalia.json.decode, body)
      if ok then
        body = decoded
      end
    end
    if type(body) == "table" then
      local snapshot = body.data or body
      if type(snapshot) == "table" then
        snapshot.online = true
        sync(snapshot)
        dirty = true
        if panel_open and state_signature() ~= last_signature then
          render()
        end
      end
    end
  end)
end

noctalia.state.watch("oa", function(next_state)
  sync(next_state)
  dirty = true
  -- El panel no siempre recibe update() mientras está abierto: renderizar aquí
  -- evita quedarse en "Pensando…" cuando la respuesta ya está lista.
  if panel_open and state_signature() ~= last_signature then
    render()
  end
end)

function onOpen(_context)
  open_count = open_count + 1
  local_error = ""
  macros = nil
  panel_open = true
  sync(noctalia.state.get("oa"))
  refresh_state()
  dirty = true
  render()
end

function onToggleMacros()
  if macros then
    macros = nil
    render()
    return
  end

  local view = {}
  macros = view
  render()
  local accepted = api.get("/hotkeys", function(res)
    if macros ~= view or not panel_open then
      return
    end
    local body = res and res.ok and res.body
    if type(body) == "string" then
      local ok, decoded = pcall(noctalia.json.decode, body)
      body = ok and decoded
    end
    if type(body) == "table" and type(body.data) == "table" then
      view.hotkeys = body.data
    else
      view.error = "No se pudieron cargar los atajos."
    end
    render()
  end)
  if not accepted and not view.error and not view.hotkeys then
    view.error = "No se pudieron cargar los atajos."
    render()
  end
end

function onToggleVoice()
  api.post("/toggle-voice", {}, function(res)
    if not res or not res.ok then
      local_error = api.error_text(res) or "No se pudo cambiar la voz."
      dirty = true
      render()
    end
  end)
end

function onReset()
  local_error = ""
  state.answer = ""
  state.full_answer = ""
  state.streaming = ""
  state.truncated = false
  state.error = ""
  state.permission = nil
  state.question = nil
  dirty = true
  render()
  api.post("/reset", {}, function(res)
    if not res or not res.ok then
      local_error = api.error_text(res) or "No se pudo reiniciar el contexto."
      dirty = true
      render()
    end
  end)
end

function onClose()
  panel_open = false
  panel.close()
end

function onQueryChange(value)
  draft = value or ""
end

function onSend()
  onSubmit(draft)
end

function onSubmit(value)
  local text = trim(value)
  if text == "" then
    return
  end
  draft = ""
  input_generation = input_generation + 1
  local_error = ""
  state.busy = true
  state.answer = ""
  state.streaming = ""
  state.error = ""
  dirty = true
  api.post("/ask", { text = text }, function(res)
    if not res or not res.ok then
      local_error = api.error_text(res) or "No se pudo enviar la consulta."
      dirty = true
      render()
    end
  end)
  render()
end

function onExplain()
  local_error = ""
  state.busy = true
  state.answer = ""
  state.streaming = ""
  dirty = true
  api.post("/explain", {}, function(res)
    if not res or not res.ok then
      local_error = api.error_text(res) or "No se pudo pedir la explicación."
      dirty = true
      render()
    end
  end)
end

local function reply(decision)
  if not state.permission or not state.permission.id then
    return
  end
  local request_id = state.permission.id
  api.post("/permission", { id = request_id, decision = decision }, function(res)
    if not res or not res.ok then
      local_error = api.error_text(res) or "No se pudo responder el permiso."
      dirty = true
      render()
      return
    end
    -- El daemon ya limpió el permiso; refrescar evita que quede el popup si
    -- el evento SSE se perdió.
    refresh_state()
  end)
end

local function answer_question(text)
  local_error = ""
  api.post("/ask", { text = text }, function(res)
    if not res or not res.ok then
      local_error = api.error_text(res) or "No se pudo responder la pregunta."
      dirty = true
      render()
      return
    end
    refresh_state()
  end)
  render()
end

function onStaleYes()
  answer_question("sí")
end

function onStaleNo()
  answer_question("no")
end

function onAllowOnce()
  reply("once")
end

function onAllowAlways()
  reply("always")
end

function onReject()
  reply("reject")
end

function onIpc(event, payload)
  if event == "ask" and type(payload) == "string" then
    onSubmit(payload)
  elseif event == "close" then
    panel.close()
  end
end

sync(noctalia.state.get("oa"))
