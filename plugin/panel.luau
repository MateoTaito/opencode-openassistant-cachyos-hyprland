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
local page = "chat"
local page_id = 0
local settings_error = ""
local macros = nil
local model_groups = nil
local model_collapsed = {}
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
local history_messages = nil
local history_error = ""
local history_loading = false
local role = "primary"
local model_titles = { primary = "Modelo principal", model = "Modelo de aprendizaje", supervisor = "Supervisor" }
local stall_id = ""
local stall_text = ""
local dictated = ""
local stall_sending = false
local share_screen = false
local stall_generation = 0
local modes = { "off", "once", "continuous" }
local supervisor_modes = { "advise", "resolve", "replace" }
local supervisor_labels = { "Asesor", "Resolutivo", "Sustitución completa" }
local limits = {
  max_actions = { 40, 80, 160, 320 },
  task_timeout_s = { 300, 600, 1200, 2400, 3600 },
}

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
    tostring(state.supervisor_mode),
    tostring(state.executor),
    tostring(state.task_permissions),
    tostring(state.max_actions),
    tostring(state.task_timeout_s),
    tostring(state.permission_count),
    tostring(state.screen_enabled),
    tostring(state.progress),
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
    local n = tonumber(state.permission_count) or 1
    return (state.executor == "supervisor" and "Supervisor · " or "")
      .. (n > 1 and (tostring(n) .. " permisos pendientes") or "Permiso pendiente")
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
    return (state.executor == "supervisor" and "Supervisor · " or "")
      .. ((state.progress or "") ~= "" and state.progress or "Procesando…") .. voice_mode()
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
  local actions = { ui.button({ text = "Permitir una vez", controlSize = "sm", onClick = "onAllowOnce" }) }
  if state.task_permissions and state.permission.capability then
    table.insert(actions, ui.button({
      text = "Durante esta tarea", controlSize = "sm", onClick = "onAllowTask",
      tooltip = "Solo para esta capacidad en la página indicada. Caduca al finalizar la tarea.",
    }))
  end
  table.insert(actions, ui.button({ text = "Rechazar", controlSize = "sm", onClick = "onReject" }))
  return ui.row({ gap = 6, align = "center" }, actions)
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
    ui.label({
      text = role == "primary"
        and "Cambiar el modelo principal o su nivel de esfuerzo reinicia la conversación."
        or "Puedes elegir otro modelo y nivel de esfuerzo sin reiniciar la conversación.",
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

-- Las vistas secundarias comparten el borrador y la respuesta, pero no sus peticiones.
local function set_page(target)
  page = target
  page_id = page_id + 1
  settings_error = ""
  macros = nil
  model_groups = nil
  model_error = ""
  model_loading = false
  model_switching = false
  model_provider_opening = false
  model_provider_notice = ""
  model_request_id = model_request_id + 1
  history_messages = nil
  history_error = ""
  history_loading = false
end

local function post_on_page(path, payload, callback)
  local id = page_id
  return api.post(path, payload, function(res)
    if panel_open and id == page_id then
      callback(res)
    end
  end)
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

local function stall_view()
  local s = state.stall
  local mode = supervisor_labels[variant_index(supervisor_modes, state.supervisor_mode or "resolve") + 1]
  local rows = {
    ui.label({ text = "Pausa · " .. tostring(s.attempts or 0) .. " de " .. tostring(s.max_actions or 160)
      .. " acciones", fontWeight = "bold", fontSize = 16 }),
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
  }
  if not s.exhausted then
    if state.screen_enabled then
      table.insert(rows, ui.row({ gap = 6, align = "center" }, {
        ui.label({ text = "Adjuntar una captura nueva al supervisor", flexGrow = 1, fontSize = 12 }),
        ui.toggle({ key = "share-" .. stall_id, checked = share_screen, onChange = "onShareScreen" }),
      }))
    end
    table.insert(rows, ui.button({ text = "Llamar al supervisor · " .. mode, enabled = not stall_sending, onClick = "onSupervisor" }))
    table.insert(rows, ui.button({ text = "Seguir intentando", enabled = not stall_sending, onClick = "onRetry" }))
  end
  table.insert(rows, ui.button({ text = "Detener", enabled = not stall_sending, onClick = "onStop" }))
  return ui.column({ flexGrow = 1, gap = 8 }, rows)
end

local function settings_row(label, control, detail)
  local children = {
    ui.label({ text = label, fontSize = 13, color = "on_surface", flexGrow = 1 }),
  }
  if detail then
    table.insert(children, ui.label({ text = detail, fontSize = 12, color = "on_surface_variant" }))
  end
  table.insert(children, control)
  return ui.row({ gap = 8, align = "center" }, children)
end

local function settings_section(title, rows, action)
  local heading = {
    ui.label({ text = title, fontSize = 13, fontWeight = "semibold", color = "primary", flexGrow = 1 }),
  }
  if action then table.insert(heading, action) end
  table.insert(rows, 1, ui.row({ align = "center", gap = 8 }, heading))
  return ui.column({ gap = 6 }, rows)
end

local function model_setting(target, value, handler)
  local name = "Igual que el principal"
  if target == "primary" then
    name = model_label()
  elseif (value or "") ~= "" then
    name = value:match("^[^/]+/(.+)$") or value
  end
  return settings_row(model_titles[target], ui.button({
    text = truncate_text(name, MAX_MODEL_ROW_CHARS),
    controlSize = "sm",
    variant = "outline",
    tooltip = target == "primary" and "Cambiar modelo (reinicia la conversación)"
      or ((value or "") ~= "" and value or "Elegir otro modelo"),
    onClick = handler,
  }))
end

local function limit_setting(key, label, current, handler)
  local options, selected = {}, nil
  for i, n in ipairs(limits[key]) do
    table.insert(options, key == "max_actions" and tostring(n) or string.format("%d min", n / 60))
    if n == current then selected = i - 1 end
  end
  if not selected then
    selected = #options
    table.insert(options, tostring(current) .. (key == "task_timeout_s" and " s" or ""))
  end
  return settings_row(label, ui.select({
    key = key, options = options, selectedIndex = selected, width = 120,
    controlSize = "sm", onChange = handler,
  }))
end

local function settings_view()
  local preparing = (state.stt_loading or "") ~= ""
  local engine = state.stt_backend == "tinyasr" and "TinyASR" or "Whisper"
  local stt_status = state.voice_online and ("En uso: " .. engine) or "Voz no disponible"
  if preparing then
    stt_status = state.stt_loading == "tinyasr" and "Preparando TinyASR…" or "Cargando Whisper…"
  end
  local voice = {
    settings_row("Respuestas habladas", ui.toggle({
      key = "voice-toggle",
      checked = state.voice_reply_enabled ~= false,
      onChange = "onToggleVoice",
    }), "Alt + V"),
    settings_row("Modo pulsar para hablar", ui.toggle({
      key = "ptt-toggle",
      checked = state.ptt_enabled == true,
      onChange = "onTogglePtt",
    }), "Mantén Alt + |"),
    settings_row("TinyASR (experimental)", ui.toggle({
      key = "tinyasr-toggle",
      checked = state.stt_preference == "tinyasr",
      enabled = state.online == true and state.voice_online == true and not preparing,
      tooltip = "Transcripción local. La primera activación descarga el modelo del idioma. Apaga para usar Whisper.",
      onChange = "onToggleTinyASR",
    }), stt_status),
  }
  if (state.stt_error or "") ~= "" then
    table.insert(voice, ui.label({ text = state.stt_error, fontSize = 12, color = "error" }))
  end
  local learning = {
    settings_row(state.learning_active and "Aprendiendo…" or "Modo", ui.select({
      key = "learning-mode", options = { "Desactivado", "Próxima tarea", "Continuo" },
      selectedIndex = variant_index(modes, state.learning_mode), width = 145,
      controlSize = "sm", onChange = "onLearningMode",
    })),
    model_setting("model", state.learning_model, "onLearningPicker"),
    model_setting("supervisor", state.supervisor_model, "onSupervisorPicker"),
    settings_row("Intervención del supervisor", ui.select({
      key = "supervisor-mode", options = supervisor_labels, width = 180, controlSize = "sm",
      selectedIndex = variant_index(supervisor_modes, state.supervisor_mode or "resolve"),
      onChange = "onSupervisorMode",
    })),
  }
  if (state.learning_error or "") ~= "" then
    table.insert(learning, ui.label({ text = state.learning_error, fontSize = 12, color = "error" }))
  end
  local sections = {
    settings_section("Conversación", {
      model_setting("primary", state.model, "onToggleModels"),
      ui.row({ gap = 8, align = "center" }, {
        ui.button({
          text = "Historial", glyph = "history", controlSize = "sm", variant = "outline", flexGrow = 1,
          tooltip = "Ver historial de la conversación actual", onClick = "onToggleHistory",
        }),
        ui.button({
          text = "Nueva conversación", glyph = "plus", controlSize = "sm", variant = "outline", flexGrow = 1,
          tooltip = "Alt+B: reiniciar el contexto", onClick = "onReset",
        }),
      }),
    }),
    settings_section("Voz y micrófono", voice),
    settings_section("Aprendizaje", learning),
    settings_section("Seguridad y permisos", {
      limit_setting("max_actions", "Acciones por tarea", state.max_actions or 160, "onActionLimit"),
      limit_setting("task_timeout_s", "Duración máxima", state.task_timeout_s or 1200, "onTimeLimit"),
      settings_row("Ofrecer permisos por tarea", ui.toggle({
        key = "task-permissions", checked = state.task_permissions == true, onChange = "onTaskPermissions",
      })),
      ui.label({ text = "Solo para consultar una página o jugar contra un bot. Terminal, edición y formularios requieren permiso individual.",
        color = "on_surface_variant", fontSize = 11 }),
    }),
    settings_section("Atajos de teclado", macros and { macro_list() } or {}, ui.button({
      text = macros and "Ocultar" or "Mostrar",
      controlSize = "sm", variant = "ghost", onClick = "onToggleMacros",
    })),
  }
  if settings_error ~= "" then
    table.insert(sections, 1, ui.label({ text = settings_error, color = "error", fontSize = 12 }))
  end
  return ui.scroll({ key = "settings", flexGrow = 1, gap = 16 }, sections)
end

local function header()
  local row = {}
  if page == "chat" then
    table.insert(row, ui.label({ text = "OpenAssistant", fontSize = 16, fontWeight = "bold", color = "on_surface" }))
    table.insert(row, ui.label({ text = model_label(), fontSize = 12, color = "on_surface_variant", flexGrow = 1 }))
    if not state.permission and not state.question then
      table.insert(row, ui.button({
        text = "Configuración", glyph = "settings", controlSize = "sm", variant = "ghost",
        onClick = "onSettings",
      }))
    end
  else
    table.insert(row, ui.button({
      text = "Volver", glyph = "arrow-left", controlSize = "sm", variant = "ghost",
      enabled = not model_switching, onClick = "onBack",
    }))
    local title = page == "settings" and "Configuración" or (page == "history" and "Historial" or model_titles[role])
    table.insert(row, ui.label({ text = title, fontSize = 16, fontWeight = "bold", color = "on_surface", flexGrow = 1 }))
    if page == "models" then
      table.insert(row, ui.button({
        key = "model-reload", glyph = "refresh", controlSize = "sm", variant = "ghost",
        tooltip = "Recargar modelos y proveedores", enabled = not model_loading and not model_switching,
        onClick = onReloadModels,
      }))
    end
  end
  table.insert(row, ui.button({ glyph = "x", tooltip = "Cerrar", controlSize = "sm", variant = "ghost", onClick = "onClose" }))
  return ui.row({ align = "center", gap = 6 }, row)
end

local function chat_view()
  local status = status_text()
  local settings_warning = (state.learning_error or "") ~= "" or (state.stt_error or "") ~= ""
  if state.learning_active then status = status .. " · Aprendiendo…" end
  if settings_warning and not state.permission and not state.question then
    status = status .. " · Revisa Configuración"
  end
  local body = {
    ui.column({ gap = 4 }, {
      header(),
      ui.label({ text = status, fontSize = 12, color = "on_surface_variant" }),
    }),
    ui.scroll({ key = "answer", flexGrow = 1 }, {
      ui.label({
        text = answer_text(),
        color = (state.error and state.error ~= "") and "error" or "on_surface",
        maxLines = (state.permission or state.question or answer_expanded) and 1000 or 6,
      }),
    }),
  }
  if state.permission or state.question then
    local actions = permission_buttons() or question_buttons()
    if actions then table.insert(body, actions) end
    return body
  end
  if state.truncated then
    table.insert(body, ui.row({ gap = 8, align = "center" }, {
      ui.label({
        text = answer_expanded and "Respuesta completa" or "Respuesta recortada",
        fontSize = 12, color = "on_surface_variant", flexGrow = 1,
      }),
      ui.button({ text = answer_expanded and "Ver menos" or "Ver más", onClick = "onToggleExpanded" }),
    }))
  end
  table.insert(body, ui.row({ gap = 8, align = "center" }, {
    ui.input({
      key = "query-" .. tostring(open_count) .. "-" .. tostring(input_generation),
      value = draft, placeholder = "Pregunta rápida…", focus = true, submitOnEnter = true,
      onChange = "onQueryChange", onSubmit = "onSubmit", flexGrow = 1,
    }),
    ui.button({ text = "Enviar", onClick = "onSend" }),
  }))
  return body
end

render = function()
  dirty = false
  if page ~= "chat" and (state.permission or state.question or state.stall) then
    set_page("chat")
  end
  if state.stall then
    panel.render(stall_view())
  else
    local body
    if page == "settings" then
      body = { header(), settings_view() }
    elseif page == "models" then
      body = { header(), model_picker_view() }
    elseif page == "history" then
      body = { header(), ui.scroll({ key = "history", flexGrow = 1, gap = 8 }, history_view()) }
    else
      body = chat_view()
    end
    panel.render(ui.column({ flexGrow = 1, gap = 10 }, body))
  end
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
      if not copy.screen_enabled then share_screen = false end
      if copy.stall.id ~= stall_id then
        share_screen = false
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
  share_screen = false
  set_page("chat")
  panel_open = true
  sync(noctalia.state.get("oa"))
  refresh_state()
  dirty = true
  render()
end

function onSettings()
  set_page("settings")
  render()
end

function onBack()
  if model_switching then return end
  set_page(page == "settings" and "chat" or "settings")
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
    if request_id ~= model_request_id or not panel_open or page ~= "models" then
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
  set_page("models")
  role = target
  model_loading = true
  render()
  load_models()
end

function onToggleModels() picker("primary") end
function onLearningPicker() picker("model") end
function onSupervisorPicker() picker("supervisor") end

local function setting(key, value)
  post_on_page("/learning", { key = key, value = value }, function(res)
    if not res or not res.ok then
      local message = api.error_text(res) or "Error de configuración"
      if page == "settings" then settings_error = message else model_error = message end
    else
      settings_error = ""
      if page == "models" then set_page("settings") end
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

function onSupervisorMode(index)
  local value = supervisor_modes[tonumber(index) + 1]
  if value and value ~= state.supervisor_mode then setting("supervisor_mode", value) end
end

local function security_setting(path, body)
  post_on_page(path, body, function(res)
    settings_error = ""
    if not res or not res.ok then settings_error = api.error_text(res) or "Error de configuración" end
    refresh_state()
    render()
  end)
end

function onTaskPermissions(value)
  security_setting("/security", { task_permissions = tostring(value) == "true" })
end

local function set_limit(key, index)
  local value = limits[key][tonumber(index) + 1]
  if value and value ~= state[key] then security_setting("/limits", {key = key, value = value}) end
end

function onActionLimit(index) set_limit("max_actions", index) end
function onTimeLimit(index) set_limit("task_timeout_s", index) end

function onShareScreen(value)
  share_screen = tostring(value) == "true"
end

function onContextChange(text) stall_text = text or "" end
local function resolve(choice)
  if not state.stall or stall_sending then return end
  stall_sending = true
  local current = stall_id
  local ok = api.post("/stall", { id = current, choice = choice, context = stall_text,
    screenshot = choice == "supervisor" and state.screen_enabled == true and share_screen }, function(res)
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

function onToggleHistory()
  set_page("history")
  local id = page_id
  history_loading = true
  render()
  local accepted = api.get("/history", function(res)
    if id ~= page_id or not panel_open then
      return
    end
    history_loading = false
    local data = decode_response_body(res)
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
  post_on_page("/model", payload, function(res)
    model_switching = false
    if not res or not res.ok then
      model_error = api.error_text(res) or "No se pudo cambiar el modelo."
      render()
      return
    end
    set_page("settings")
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
  post_on_page("/model/variant", { provider = provider, id = model_id, variant = chosen }, function(res)
    model_switching = false
    if not res or not res.ok then
      model_error = api.error_text(res) or "No se pudo cambiar el nivel de esfuerzo."
      render()
      return
    end
    local data = decode_response_body(res)
    local applied = type(data) == "table" and data.applied == true
    if applied then
      set_page("settings")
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
  post_on_page("/model/favorite", { provider = provider, id = model_id, favorite = favorite }, function(res)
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
  post_on_page("/providers/add", {}, function(res)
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

local function toggle_voice_option(path, failure)
  post_on_page(path, {}, function(res)
    if not res or not res.ok then
      settings_error = api.error_text(res) or failure
    else
      settings_error = ""
      refresh_state()
    end
    render()
  end)
end

function onToggleVoice()
  toggle_voice_option("/toggle-voice", "No se pudo cambiar la voz.")
end

function onTogglePtt()
  toggle_voice_option("/toggle-ptt", "No se pudo cambiar el modo pulsar para hablar.")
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

function onReset()
  if state.stall or state.permission or state.question then return end
  local_error = ""
  answer_expanded = false
  set_page("chat")
  state.answer = ""
  state.full_answer = ""
  state.streaming = ""
  state.truncated = false
  state.error = ""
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
  set_page("chat")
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
  set_page("chat")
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

function onAllowTask()
  reply("task")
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
