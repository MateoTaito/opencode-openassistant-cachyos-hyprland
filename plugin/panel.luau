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
local model_groups = nil
local model_collapsed = {}
local model_current_index = 0
local model_error = ""
local model_loading = false
local model_switching = false
local model_request_id = 0
local model_provider_opening = false
local model_provider_notice = ""
local onModelChosen
local onModelVariantChosen
local onToggleFavorite
local onReloadModels
local onAddProviders
local render
local answer_expanded = false
local history_open = false
local history_messages = nil
local history_error = ""
local history_loading = false
local history_request_id = 0
local role = "primary"
local stall_id = ""
local stall_text = ""
local dictated = ""
local stall_sending = false
local stall_generation = 0
local modes = { "off", "once", "continuous" }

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
local MAX_MODEL_ROW_CHARS = 30
local VARIANT_LABELS = {
  none = "Sin razonar",
  minimal = "Mínimo",
  low = "Bajo",
  medium = "Medio",
  high = "Alto",
  xhigh = "Muy alto",
  max = "Máximo",
  thinking = "Pensar",
  default = "Defecto",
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
    tostring(state.full_answer or ""),
    tostring(state.error or ""),
    tostring(state.tts_active),
    tostring(state.truncated),
    tostring(state.voice_reply_enabled),
    tostring(state.voice_online),
    tostring(state.ptt_enabled),
    tostring(state.stt_preference),
    tostring(state.stt_backend),
    tostring(state.stt_loading),
    tostring(state.stt_error),
    tostring(state.model or ""),
    tostring(state.model_name or ""),
    tostring(state.learning_mode),
    tostring(state.learning_active),
    tostring(state.learning_model),
    tostring(state.learning_error),
    tostring(state.supervisor_model),
    tostring(state.stall and state.stall.id or ""),
    tostring(stall_generation),
    tostring(state.silent),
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
  if state.stall then
    return "Atasco · esperando tu decisión"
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
  if local_error ~= "" and not state.permission and not state.question then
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
    return tostring(state.question.text or "Elige una opción.") .. "\n" .. table.concat(state.question.tasks or {}, "\n")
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
    ui.button({ text = "Permitir una vez", onClick = "onAllowOnce" }),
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

local function truncate_text(text, limit)
  if #text <= limit then
    return text
  end
  local cut = text:sub(1, limit - 3):gsub("%s+$", "")
  return cut .. "..."
end

local function truncate_model_label(text)
  return truncate_text(text, MAX_MODEL_LABEL_CHARS)
end

local function variant_label(value)
  return VARIANT_LABELS[tostring(value)] or tostring(value)
end

local function variant_index(variants, current)
  for index, value in ipairs(variants) do
    if value == current then
      return index - 1
    end
  end
  return 0
end

local function model_row(group_id, item)
  local provider = tostring(item.provider or "")
  local model_id = tostring(item.id or "")
  local model_key = tostring(item.model_key or (provider .. "/" .. model_id))
  local label = tostring(item.label or item.name or model_id or "?")
  local is_current = (role == "primary" and item.current == true)
    or (role ~= "primary" and (role == "model" and state.learning_model or state.supervisor_model) == item.key)
  local is_favorite = item.favorite == true
  local variants = type(item.variants) == "table" and item.variants or {}
  local options = {}
  for _, value in ipairs(variants) do
    table.insert(options, variant_label(value))
  end
  local prefix = tostring(group_id or "") .. ":" .. model_key .. ":"
  return ui.row({ gap = 4, align = "center" }, {
    ui.button({
      key = prefix .. "select",
      text = truncate_text(label, MAX_MODEL_ROW_CHARS),
      fontSize = 12,
      controlSize = "sm",
      variant = is_current and "secondary" or "ghost",
      contentAlign = "start",
      selected = is_current,
      enabled = not model_switching,
      flexGrow = 1,
      tooltip = (is_current and "Modelo actual: " or "Usar ") .. label
        .. ((is_current or role ~= "primary") and "" or " (reinicia la conversación)"),
      onClick = function()
        onModelChosen(item)
      end,
    }),
    ui.button({
      key = prefix .. "star",
      glyph = is_favorite and "star-filled" or "star",
      glyphSize = 15,
      controlSize = "sm",
      variant = "ghost",
      selected = is_favorite,
      tooltip = is_favorite and "Quitar de favoritos" or "Agregar a favoritos",
      onClick = function()
        onToggleFavorite(item)
      end,
    }),
    ui.select({
      key = prefix .. "effort",
      options = options,
      selectedIndex = variant_index(variants, item.variant),
      placeholder = #options == 0 and "Sin nivel" or "Esfuerzo",
      controlSize = "sm",
      width = 105,
      enabled = #options > 0 and not model_switching,
      onChange = function(index, _value)
        onModelVariantChosen(item, tonumber(index))
      end,
    }),
  })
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
    ui.row({ align = "center", gap = 6 }, {
      ui.label({
        text = role == "primary" and "Modelo principal" or (role == "model" and "Aprendizaje" or "Supervisor"),
        fontSize = 13,
        fontWeight = "semibold",
        color = "on_surface",
        flexGrow = 1,
      }),
      ui.button({
        key = "model-reload",
        glyph = "refresh",
        glyphSize = 14,
        controlSize = "sm",
        variant = "ghost",
        tooltip = "Recargar modelos y proveedores",
        enabled = not model_loading and not model_switching,
        onClick = function()
          onReloadModels()
        end,
      }),
    }),
    ui.label({
      text = "Favoritos primero, luego Modelos gratuitos, OpenCode GO y OpenAI. Pulsa una sección para desplegarla o contraerla; el selector junto a cada modelo cambia su nivel de esfuerzo.",
      fontSize = 11,
      color = "on_surface_variant",
    }),
  }
  if model_error ~= "" then
    table.insert(children, ui.label({ text = model_error, fontSize = 12, color = "error" }))
  end
  if role ~= "primary" then
    table.insert(children, ui.button({ text = "Usar modelo principal", onClick = "onInheritModel" }))
  end
  if model_switching then
    table.insert(children, ui.label({ text = "Cambiando modelo…", fontSize = 12, color = "on_surface_variant" }))
  end
  if model_loading then
    table.insert(children, ui.label({ text = "Cargando modelos…", fontSize = 12, color = "on_surface_variant" }))
  elseif model_groups then
    local rows = {}
    for _, group in ipairs(model_groups) do
      local group_id = tostring(group.id or "")
      local group_label = tostring(group.label or group_id or "Modelos")
      local group_models = type(group.models) == "table" and group.models or {}
      local collapsed = model_collapsed[group_id] == true
      table.insert(rows, ui.button({
        key = "model-group-" .. group_id,
        text = (collapsed and "▸ " or "▾ ") .. group_label,
        fontSize = 11,
        controlSize = "sm",
        variant = "ghost",
        contentAlign = "start",
        flexGrow = 1,
        tooltip = (collapsed and "Desplegar sección " or "Contraer sección ") .. group_label,
        onClick = function()
          model_collapsed[group_id] = not collapsed
          dirty = true
          render()
        end,
      }))
      if not collapsed then
        if #group_models == 0 then
          if group_id == "free" then
            table.insert(rows, ui.label({
              text = "No hay modelos gratuitos disponibles.",
              fontSize = 11,
              color = "on_surface_variant",
            }))
          elseif group_id == "favorites" then
            table.insert(rows, ui.label({
              text = "Marca la estrella de un modelo para agregarlo aquí.",
              fontSize = 11,
              color = "on_surface_variant",
            }))
          end
        else
          for _, item in ipairs(group_models) do
            table.insert(rows, model_row(group_id, item))
          end
        end
      end
    end
    if #rows == 0 then
      table.insert(rows, ui.label({ text = "Sin modelos disponibles.", fontSize = 12, color = "on_surface_variant" }))
    end
    table.insert(children, ui.scroll({ key = "model-list", flexGrow = 1, gap = 4 }, rows))
  end
  if model_provider_notice ~= "" then
    table.insert(children, ui.label({
      text = model_provider_notice,
      fontSize = 11,
      color = "on_surface_variant",
    }))
  end
  table.insert(children, ui.button({
    key = "model-add-provider",
    text = model_provider_opening and "Abriendo terminal…" or "Agregar proveedores",
    glyph = "plus",
    fontSize = 12,
    controlSize = "sm",
    variant = "outline",
    enabled = not model_provider_opening,
    onClick = function()
      onAddProviders()
    end,
  }))
  return ui.column({ gap = 6, flexGrow = 1 }, children)
end

local function close_model_picker()
  model_picker_open = false
  model_models = nil
  model_groups = nil
  model_error = ""
  model_loading = false
  model_provider_opening = false
  model_provider_notice = ""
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

local function stall_view()
  local s = state.stall
  local rows = {
    ui.label({ text = "Atasco · " .. tostring(s.attempts or 0) .. " intentos", fontWeight = "bold", fontSize = 16 }),
    ui.scroll({ flexGrow = 1 }, {
      ui.label({ text = "Petición original\n" .. tostring(s.request), color = "on_surface" }),
      ui.label({ text = "Problema\n" .. tostring(s.reason), color = "error" }),
      ui.label({ text = table.concat(s.results or {}, "\n"), color = "on_surface_variant" }),
      ui.label({ text = table.concat(s.previous or {}, "\n"), color = "on_surface_variant" }),
    }),
    ui.label({ text = "Contexto adicional (opcional) · escribe o dicta", fontSize = 12 }),
    ui.input({
      key = "context-" .. stall_id .. "-" .. tostring(stall_generation),
      value = stall_text, focus = true, multiline = true, height = 96,
      placeholder = "Indica otra ubicación, estrategia o motivo…",
      submitOnEnter = false,
      onChange = "onContextChange",
    }),
    ui.label({ text = local_error, color = "error", fontSize = 12 }),
    ui.button({ text = "Llamar al supervisor", enabled = not stall_sending, onClick = "onSupervisor" }),
    ui.button({ text = "Seguir intentando (+4)", enabled = not stall_sending, onClick = "onRetry" }),
    ui.button({ text = "Detener", enabled = not stall_sending, onClick = "onStop" }),
  }
  return ui.column({ flexGrow = 1, gap = 8 }, rows)
end

render = function()
  dirty = false
  if state.stall then
    panel.render(stall_view())
    last_signature = state_signature()
    return
  end
  if state.permission or state.question then
    close_model_picker()
    close_history()
    macros = nil
  end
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
        maxLines = (state.permission or state.question) and 1000 or (answer_expanded and 1000 or 6),
      }),
    }
  end

  local body = { header }

  if model_picker_open then
    table.insert(body, model_picker_view())
  else
    if macros then
      table.insert(body, macro_list())
    end
    table.insert(body, ui.scroll({ flexGrow = 1, gap = 8 }, scroll_children))
  end

  local permission = permission_buttons()
  if permission ~= nil then
    table.insert(body, permission)
  else
    local question = question_buttons()
    if question ~= nil then
      table.insert(body, question)
    elseif state.truncated and not history_open and not model_picker_open then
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

  if not model_picker_open and not state.permission and not state.question then
    table.insert(body, ui.row({ gap = 4, align = "center" }, {
      ui.label({ text = state.learning_active and "Aprendiendo…" or "Aprendizaje", fontSize = 12, flexGrow = 1 }),
      ui.select({
        key = "learning-mode", options = { "Desactivado", "Próxima tarea", "Continuo" },
        selectedIndex = variant_index(modes, state.learning_mode), width = 145,
        controlSize = "sm", onChange = "onLearningMode",
      }),
      ui.button({ text = "Modelo", controlSize = "sm", onClick = "onLearningPicker",
        tooltip = (state.learning_model or "") ~= "" and state.learning_model or "Usar modelo principal" }),
      ui.button({ text = "Supervisor", controlSize = "sm", onClick = "onSupervisorPicker",
        tooltip = (state.supervisor_model or "") ~= "" and state.supervisor_model or "Usar modelo principal" }),
    }))
    if (state.learning_error or "") ~= "" then
      table.insert(body, ui.label({ text = state.learning_error, fontSize = 12, color = "error" }))
    end
    local preparing = (state.stt_loading or "") ~= ""
    local engine = state.stt_backend == "tinyasr" and "TinyASR" or "Whisper"
    local stt_status = state.voice_online and ("En uso: " .. engine) or "Voz no disponible"
    if preparing then
      stt_status = state.stt_loading == "tinyasr" and "Preparando TinyASR…" or "Cargando Whisper…"
    end
    table.insert(body, ui.row({ gap = 8, align = "center" }, {
      ui.label({ text = "TinyASR (experimental)", fontSize = 12, color = "on_surface", flexGrow = 1 }),
      ui.label({ text = stt_status, fontSize = 12, color = "on_surface_variant" }),
      ui.toggle({
        key = "tinyasr-toggle",
        checked = state.stt_preference == "tinyasr",
        enabled = state.online == true and state.voice_online == true and not preparing,
        tooltip = "Transcripción local. La primera activación descarga el modelo del idioma. Apaga para usar Whisper.",
        onChange = "onToggleTinyASR",
      }),
    }))
    if (state.stt_error or "") ~= "" then
      table.insert(body, ui.label({ text = state.stt_error, fontSize = 12, color = "error" }))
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
  end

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
    if copy.stall then
      if copy.stall.id ~= stall_id then
        stall_id = copy.stall.id
        stall_text = ""
        dictated = ""
        local_error = ""
        stall_sending = false
      end
      local voice = tostring(copy.stall.dictation or "")
      if #voice > #dictated then
        local extra = trim(voice:sub(#dictated + 1))
        stall_text = stall_text .. (stall_text ~= "" and "\n" or "") .. extra
        dictated = voice
        stall_generation = stall_generation + 1
      end
    elseif state.stall then
      stall_text = ""
      stall_id = ""
      local_error = ""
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

local function decode_response_body(res)
  local body = res and res.ok and res.body
  if type(body) == "string" and body ~= "" then
    local ok, decoded = pcall(noctalia.json.decode, body)
    if ok then
      body = decoded
    end
  end
  if type(body) == "table" then
    return body.data or body
  end
  return nil
end

local function load_models(silent)
  model_request_id = model_request_id + 1
  local request_id = model_request_id
  if not silent then
    model_loading = true
  end
  model_error = ""
  local accepted = api.get("/models", function(res)
    if request_id ~= model_request_id or not panel_open or not model_picker_open then
      return
    end
    model_loading = false
    local data = decode_response_body(res)
    if type(data) == "table" then
      local groups = data.groups
      if type(groups) ~= "table" and type(data.models) == "table" then
        groups = { { id = "models", label = "Modelos", models = data.models } }
      end
      if type(groups) == "table" then
        model_groups = groups
        model_models = data.models
        model_current_index = tonumber(data.current_index) or -1
        if type(data.model_name) == "string" and data.model_name ~= "" then
          state.model_name = data.model_name
        end
      else
        model_error = api.error_text(res) or "No se pudieron cargar los modelos."
      end
    else
      model_error = api.error_text(res) or "No se pudieron cargar los modelos."
    end
    render()
  end)
  if not accepted then
    model_loading = false
    if model_error == "" then
      model_error = "No se pudieron cargar los modelos."
    end
    render()
  end
end

local function picker(target)
  if model_switching then
    return
  end
  if model_picker_open then
    close_model_picker()
    render()
    return
  end
  macros = nil
  role = target
  close_history()
  model_picker_open = true
  model_models = nil
  model_groups = nil
  model_current_index = 0
  model_error = ""
  model_provider_notice = ""
  model_provider_opening = false
  model_loading = true
  render()
  load_models()
end

function onToggleModels() picker("primary") end
function onLearningPicker() picker("model") end
function onSupervisorPicker() picker("supervisor") end

local function setting(key, value)
  api.post("/learning", { key = key, value = value }, function(res)
    if not res or not res.ok then
      local_error = api.error_text(res) or "Error de configuración"
      model_error = local_error
    else
      local_error = ""
      if key ~= "mode" then close_model_picker() end
      refresh_state()
    end
    render()
  end)
end

function onInheritModel() setting(role, "") end
function onLearningMode(index)
  local value = modes[tonumber(index) + 1]
  if value and value ~= state.learning_mode then setting("mode", value) end
end

function onContextChange(text) stall_text = text or "" end
local function resolve(choice)
  if not state.stall or stall_sending then return end
  stall_sending = true
  local current = stall_id
  local ok = api.post("/stall", { id = current, choice = choice, context = stall_text }, function(res)
    if current ~= stall_id then return end
    if not res or not res.ok then
      stall_sending = false
      local_error = api.error_text(res) or "No se pudo enviar la decisión."
    end
    refresh_state()
    render()
  end)
  if not ok then stall_sending = false end
  render()
end
function onSupervisor() resolve("supervisor") end
function onRetry() resolve("retry") end
function onStop() resolve("stop") end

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

local function set_favorite_flag(key, favorite)
  if not model_groups then
    return
  end
  for _, group in ipairs(model_groups) do
    local items = type(group.models) == "table" and group.models or {}
    for _, model in ipairs(items) do
      if model.model_key == key then
        model.favorite = favorite
      end
    end
  end
end

onModelChosen = function(item)
  if model_switching or type(item) ~= "table" then
    return
  end
  local provider = tostring(item.provider or "")
  local model_id = tostring(item.id or "")
  if provider == "" or model_id == "" then
    return
  end
  if role ~= "primary" then
    setting(role, item.model_key .. (item.variant and ("#" .. item.variant) or ""))
    return
  end
  model_switching = true
  model_error = ""
  render()
  local payload = { provider = provider, id = model_id }
  if type(item.variant) == "string" and item.variant ~= "" then
    payload.variant = item.variant
  end
  api.post("/model", payload, function(res)
    model_switching = false
    if not res or not res.ok then
      model_error = api.error_text(res) or "No se pudo cambiar el modelo."
      render()
      return
    end
    close_model_picker()
    refresh_state()
    render()
  end)
end

onModelVariantChosen = function(item, index)
  if model_switching or type(item) ~= "table" then
    return
  end
  local variants = type(item.variants) == "table" and item.variants or {}
  local selected = tonumber(index)
  local chosen = selected ~= nil and variants[selected + 1] or nil
  if not chosen or chosen == item.variant then
    return
  end
  if role ~= "primary" then
    setting(role, item.model_key .. "#" .. chosen)
    return
  end
  local provider = tostring(item.provider or "")
  local model_id = tostring(item.id or "")
  if provider == "" or model_id == "" then
    return
  end
  model_error = ""
  local is_current = item.current == true
  if is_current then
    model_switching = true
  end
  render()
  api.post("/model/variant", { provider = provider, id = model_id, variant = chosen }, function(res)
    model_switching = false
    if not res or not res.ok then
      model_error = api.error_text(res) or "No se pudo cambiar el nivel de esfuerzo."
      render()
      return
    end
    local data = decode_response_body(res)
    local applied = type(data) == "table" and data.applied == true
    if applied then
      close_model_picker()
      refresh_state()
      render()
    else
      load_models(true)
      render()
    end
  end)
end

onToggleFavorite = function(item)
  if type(item) ~= "table" then
    return
  end
  local provider = tostring(item.provider or "")
  local model_id = tostring(item.id or "")
  if provider == "" or model_id == "" then
    return
  end
  local key = tostring(item.model_key or (provider .. "/" .. model_id))
  local was_favorite = item.favorite == true
  local favorite = not was_favorite
  set_favorite_flag(key, favorite)
  model_error = ""
  render()
  api.post("/model/favorite", { provider = provider, id = model_id, favorite = favorite }, function(res)
    if not res or not res.ok then
      set_favorite_flag(key, was_favorite)
      model_error = api.error_text(res) or "No se pudo actualizar favoritos."
      render()
      return
    end
    load_models(true)
  end)
end

onReloadModels = function()
  if model_loading or model_switching then
    return
  end
  model_provider_notice = ""
  load_models()
  render()
end

onAddProviders = function()
  if model_provider_opening then
    return
  end
  model_provider_opening = true
  model_provider_notice = ""
  model_error = ""
  render()
  api.post("/providers/add", {}, function(res)
    model_provider_opening = false
    if not res or not res.ok then
      model_error = api.error_text(res) or "No se pudo abrir la terminal para agregar proveedores."
    else
      model_provider_notice = "Se abrió una terminal con opencode auth login. Al terminar, pulsa recargar o vuelve a abrir el selector."
    end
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

function onToggleTinyASR(value)
  if (state.stt_loading or "") ~= "" or not state.voice_online then
    return
  end
  local backend = tostring(value) == "true" and "tinyasr" or "whisper"
  state.stt_loading = backend
  state.stt_error = ""
  render()
  local accepted = api.post("/voice/stt", { backend = backend }, function(res)
    if not res or not res.ok then
      state.stt_loading = ""
      state.stt_error = api.error_text(res) or "No se pudo cambiar la transcripción."
      render()
      return
    end
    refresh_state()
  end)
  if not accepted and state.stt_loading == backend then
    state.stt_loading = ""
    state.stt_error = "No se pudo contactar con el daemon."
    render()
  end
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
  if state.stall or state.permission or state.question then return end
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
  if not state.question or not state.question.id then return end
  local_error = ""
  api.post("/stale", { id = state.question.id, delete = text == "sí" }, function(res)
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
