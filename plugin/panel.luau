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
local model_picker_open = false
local model_models = nil
local model_current_index = 0
local model_error = ""
local model_loading = false
local model_switching = false
local model_request_id = 0
local answer_expanded = false
local history_open = false
local history_messages = nil
local history_error = ""
local history_loading = false
local history_request_id = 0

local macro_actions = {
  { key = "screen", label = "Activar o desactivar la captura de pantalla" },
  { key = "panel", label = "Abrir o cerrar este panel" },
  { key = "mic", label = "Activar o desactivar el micrófono" },
  { key = "voice", label = "Activar o desactivar las respuestas habladas" },
  { key = "reset", label = "Iniciar una conversación nueva" },
  { key = "interrupt", label = "Interrumpir la consulta o la voz" },
  { key = "ptt", label = "Mantener pulsado para hablar (modo PTT)" },
}
local MAX_MODEL_LABEL_CHARS = 20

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
    tostring(state.full_answer or ""),
    tostring(state.error or ""),
    tostring(state.tts_active),
    tostring(state.truncated),
    tostring(state.voice_reply_enabled),
    tostring(state.voice_online),
    tostring(state.ptt_enabled),
    tostring(state.model or ""),
    tostring(state.model_name or ""),
    tostring(permission and (permission.id or true) or false),
    tostring(question and (question.kind or true) or false),
    tostring(question and question.text or ""),
  }, "\1")
end

local function voice_mode()
  local suffix = ""
  if state.voice_reply_enabled == false then
    suffix = " · texto"
  elseif state.voice_online then
    suffix = " · voz"
  end
  if state.ptt_enabled then
    suffix = suffix .. " · PTT"
  end
  return suffix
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
    if answer_expanded and state.truncated and type(state.full_answer) == "string" and state.full_answer ~= "" then
      return state.full_answer
    end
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

local function truncate_model_label(text)
  if #text <= MAX_MODEL_LABEL_CHARS then
    return text
  end
  local cut = text:sub(1, MAX_MODEL_LABEL_CHARS - 3):gsub("%s+$", "")
  return cut .. "..."
end

local function model_label()
  local name = state.model_name
  if type(name) == "string" and name ~= "" then
    return truncate_model_label(name)
  end
  local raw = state.model
  if type(raw) == "string" and raw ~= "" then
    return truncate_model_label(raw:match("^[^/]+/([^#]+)") or raw)
  end
  return "Modelo"
end

local function model_picker_view()
  local children = {
    ui.label({ text = "Elegir modelo", fontSize = 13, fontWeight = "semibold", color = "on_surface" }),
    ui.label({
      text = "Se usa la variante de menor razonamiento disponible. Al cambiar se reinicia la conversación.",
      fontSize = 12,
      color = "on_surface_variant",
    }),
  }
  if model_error ~= "" then
    table.insert(children, ui.label({ text = model_error, fontSize = 12, color = "error" }))
  end
  if model_loading then
    table.insert(children, ui.label({ text = "Cargando modelos…", fontSize = 12, color = "on_surface_variant" }))
  elseif model_models then
    local options = {}
    for _, item in ipairs(model_models) do
      table.insert(options, tostring(item.label or item.name or item.id or "?"))
    end
    local selected = model_current_index
    if selected < 0 or selected >= #model_models then
      selected = 0
    end
    table.insert(children, ui.select({
      key = "model-select",
      options = options,
      selectedIndex = selected,
      placeholder = #options == 0 and "Sin modelos disponibles" or "Selecciona un modelo",
      enabled = not model_switching and #options > 0,
      onChange = "onModelSelected",
    }))
    local chosen = model_models[selected + 1]
    if chosen then
      local detail = tostring(chosen.provider or "") .. "/" .. tostring(chosen.id or "")
      if chosen.variant and chosen.variant ~= "" then
        detail = detail .. "#" .. tostring(chosen.variant)
      end
      table.insert(children, ui.label({
        text = "Usando: " .. detail,
        fontSize = 11,
        color = "on_surface_variant",
      }))
    end
    if model_switching then
      table.insert(children, ui.label({ text = "Cambiando modelo…", fontSize = 12, color = "on_surface_variant" }))
    end
  end
  return ui.column({ gap = 6 }, children)
end

local function close_model_picker()
  model_picker_open = false
  model_models = nil
  model_error = ""
  model_loading = false
  model_request_id = model_request_id + 1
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

local function history_view()
  local children = {}
  if history_loading then
    table.insert(children, ui.label({
      text = "Cargando historial…",
      fontSize = 13,
      color = "on_surface_variant",
    }))
    return children
  end
  if history_error ~= "" then
    table.insert(children, ui.label({
      text = history_error,
      fontSize = 13,
      color = "error",
    }))
    return children
  end
  if not history_messages or #history_messages == 0 then
    table.insert(children, ui.label({
      text = "No hay mensajes en esta conversación.",
      fontSize = 13,
      color = "on_surface_variant",
    }))
    return children
  end
  table.insert(children, ui.label({
    text = "Historial de la conversación actual",
    fontSize = 13,
    fontWeight = "semibold",
    color = "on_surface",
  }))
  for _, item in ipairs(history_messages) do
    local is_user = item.role == "user"
    table.insert(children, ui.column({ gap = 2 }, {
      ui.label({
        text = is_user and "Tú" or "OpenAssistant",
        fontSize = 11,
        fontWeight = "semibold",
        color = "on_surface_variant",
      }),
      ui.label({
        text = tostring(item.text or ""),
        fontSize = 13,
        color = is_user and "primary" or "on_surface",
      }),
    }))
  end
  return children
end

local function close_history()
  history_open = false
  history_messages = nil
  history_error = ""
  history_loading = false
  history_request_id = history_request_id + 1
end

local function render()
  dirty = false
  local header = ui.column({ gap = 4 }, {
    ui.row({ align = "center", gap = 6 }, {
      ui.label({ text = "OpenAssistant", fontSize = 16, fontWeight = "bold", color = "on_surface" }),
      ui.button({
        text = model_label(),
        fontSize = 12,
        controlSize = "sm",
        selected = model_picker_open,
        tooltip = "Cambiar modelo (reinicia la conversación)",
        onClick = "onToggleModels",
      }),
      ui.spacer({ flexGrow = 1 }),
      ui.button({
        glyph = state.voice_reply_enabled == false and "volume-off" or "volume",
        tooltip = "Alt+V: respuestas habladas on/off",
        onClick = "onToggleVoice",
      }),
      ui.button({ glyph = "refresh", tooltip = "Alt+B: reiniciar el contexto", onClick = "onReset" }),
      ui.button({ glyph = "x", onClick = "onClose" }),
    }),
    ui.label({ text = status_text(), fontSize = 12, color = "on_surface_variant" }),
  })

  local scroll_children
  if history_open then
    scroll_children = history_view()
  else
    scroll_children = {
      ui.label({
        text = answer_text(),
        color = (state.error and state.error ~= "") and "error" or "on_surface",
        maxLines = (state.permission or state.question) and 8 or (answer_expanded and 1000 or 6),
      }),
    }
  end

  local body = {
    header,
    ui.scroll({ flexGrow = 1, gap = 8 }, scroll_children),
  }

  if macros then
    table.insert(body, 2, macro_list())
  elseif model_picker_open then
    table.insert(body, 2, model_picker_view())
  end

  local permission = permission_buttons()
  if permission ~= nil then
    table.insert(body, permission)
  else
    local question = question_buttons()
    if question ~= nil then
      table.insert(body, question)
    elseif state.truncated and not history_open then
      table.insert(body, ui.row({ gap = 8, align = "center" }, {
        ui.label({
          text = answer_expanded and "Respuesta completa" or "Respuesta recortada",
          fontSize = 12,
          color = "on_surface_variant",
          flexGrow = 1,
        }),
        ui.button({
          text = answer_expanded and "Ver menos" or "Ver más",
          onClick = "onToggleExpanded",
        }),
      }))
    end
  end

  table.insert(body, ui.row({ gap = 8, align = "center" }, {
    ui.label({
      text = state.ptt_enabled and "Mantén Alt + | para hablar" or "Modo pulsar para hablar (Alt + |)",
      fontSize = 12,
      color = "on_surface_variant",
      flexGrow = 1,
    }),
    ui.toggle({
      key = "ptt-toggle",
      checked = state.ptt_enabled == true,
      onChange = "onTogglePtt",
    }),
    ui.button({
      text = "Historial",
      controlSize = "sm",
      fontSize = 12,
      selected = history_open,
      tooltip = history_open and "Ocultar historial" or "Ver historial de la conversación actual",
      onClick = "onToggleHistory",
    }),
  }))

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
    if (copy.answer or "") ~= (state.answer or "") or (copy.full_answer or "") ~= (state.full_answer or "") then
      answer_expanded = false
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
  answer_expanded = false
  macros = nil
  model_switching = false
  close_model_picker()
  close_history()
  panel_open = true
  sync(noctalia.state.get("oa"))
  refresh_state()
  dirty = true
  render()
end

local function load_models()
  model_request_id = model_request_id + 1
  local request_id = model_request_id
  model_loading = true
  model_error = ""
  local accepted = api.get("/models", function(res)
    if request_id ~= model_request_id or not panel_open or not model_picker_open then
      return
    end
    model_loading = false
    local body = res and res.ok and res.body
    if type(body) == "string" then
      local ok, decoded = pcall(noctalia.json.decode, body)
      body = ok and decoded
    end
    local data = type(body) == "table" and (body.data or body) or nil
    if type(data) == "table" and type(data.models) == "table" then
      model_models = data.models
      model_current_index = tonumber(data.current_index) or -1
      if type(data.model_name) == "string" and data.model_name ~= "" then
        state.model_name = data.model_name
      end
    else
      model_error = api.error_text(res) or "No se pudieron cargar los modelos."
    end
    render()
  end)
  if not accepted and model_loading and model_error == "" then
    model_loading = false
    model_error = "No se pudieron cargar los modelos."
    render()
  end
end

function onToggleModels()
  if model_switching then
    return
  end
  if model_picker_open then
    close_model_picker()
    render()
    return
  end
  macros = nil
  close_history()
  model_picker_open = true
  model_models = nil
  model_current_index = 0
  model_error = ""
  model_loading = true
  render()
  load_models()
end

local function load_history()
  history_request_id = history_request_id + 1
  local request_id = history_request_id
  history_loading = true
  history_error = ""
  local accepted = api.get("/history", function(res)
    if request_id ~= history_request_id or not panel_open or not history_open then
      return
    end
    history_loading = false
    local body = res and res.ok and res.body
    if type(body) == "string" then
      local ok, decoded = pcall(noctalia.json.decode, body)
      body = ok and decoded
    end
    local data = type(body) == "table" and (body.data or body) or nil
    if type(data) == "table" and type(data.messages) == "table" then
      history_messages = data.messages
    else
      history_error = api.error_text(res) or "No se pudo cargar el historial."
    end
    render()
  end)
  if not accepted and history_loading and history_error == "" then
    history_loading = false
    history_error = "No se pudo cargar el historial."
    render()
  end
end

function onToggleHistory()
  if history_open then
    close_history()
    render()
    return
  end
  macros = nil
  close_model_picker()
  history_open = true
  history_messages = nil
  history_error = ""
  history_loading = true
  render()
  load_history()
end

function onModelSelected(index, _text)
  local selected = tonumber(index)
  if not model_models or selected == nil then
    return
  end
  local choice = model_models[selected + 1]
  if not choice or selected == model_current_index then
    return
  end
  local previous = model_current_index
  model_current_index = selected
  model_switching = true
  model_error = ""
  render()
  api.post("/model", { provider = choice.provider, id = choice.id }, function(res)
    model_switching = false
    if not res or not res.ok then
      model_current_index = previous
      model_error = api.error_text(res) or "No se pudo cambiar el modelo."
      render()
      return
    end
    close_model_picker()
    refresh_state()
    render()
  end)
end

function onToggleMacros()
  if model_switching then
    return
  end
  if macros then
    macros = nil
    render()
    return
  end
  close_model_picker()
  close_history()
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

function onTogglePtt(value)
  local enabled = value == "true"
  local previous = state.ptt_enabled == true
  state.ptt_enabled = enabled
  dirty = true
  render()
  api.post("/toggle-ptt", {}, function(res)
    if not res or not res.ok then
      state.ptt_enabled = previous
      local_error = api.error_text(res) or "No se pudo cambiar el modo pulsar para hablar."
      dirty = true
      render()
      return
    end
    refresh_state()
  end)
end

function onReset()
  local_error = ""
  answer_expanded = false
  close_history()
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
  model_request_id = model_request_id + 1
  history_request_id = history_request_id + 1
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
  answer_expanded = false
  close_history()
  state.busy = true
  state.answer = ""
  state.full_answer = ""
  state.truncated = false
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

function onToggleExpanded()
  answer_expanded = not answer_expanded
  dirty = true
  render()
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
