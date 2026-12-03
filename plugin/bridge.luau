--!nonstrict
-- Headless bridge: subscribes to the local daemon SSE stream and publishes a
-- single shared state table to the bar widget and the Alt+Z panel.
local api = require("./lib/api.luau")

local stream_open = false
local retry_at = 0
local connected_once = false

local function patch(values)
  local state = noctalia.state.get("oa")
  if type(state) ~= "table" then
    state = {}
  end
  for key, value in pairs(values) do
    state[key] = value
  end
  noctalia.state.set("oa", state)
end

local function set_online(value)
  patch({ online = value })
end

local function handle_event(event)
  if type(event) ~= "table" then
    return
  end
  local kind = event.type
  local data = event.data or {}
  if kind == "state" then
    -- El snapshot del daemon es la fuente de verdad. Se reemplaza entero para
    -- que los campos null (permission, answer, error...) desaparezcan; `patch`
    -- no puede borrarlos porque pairs() ignora los valores nil.
    local previous = noctalia.state.get("oa")
    local snapshot = {}
    for key, value in pairs(data) do
      snapshot[key] = value
    end
    snapshot.online = true
    if type(previous) == "table" then
      snapshot.last_transcript = snapshot.last_transcript or previous.last_transcript
    end
    noctalia.state.set("oa", snapshot)
  elseif kind == "answer_delta" then
    local state = noctalia.state.get("oa") or {}
    state.streaming = (state.streaming or "") .. (data.text or "")
    state.busy = true
    state.error = ""
    noctalia.state.set("oa", state)
  elseif kind == "answer_done" then
    local state = noctalia.state.get("oa") or {}
    state.answer = data.text or ""
    state.full_answer = data.full or data.text or ""
    state.truncated = data.truncated == true
    state.streaming = ""
    state.busy = false
    state.error = ""
    state.permission = nil
    state.question = nil
    noctalia.state.set("oa", state)
  elseif kind == "permission" then
    local state = noctalia.state.get("oa") or {}
    state.permission = data
    state.busy = true
    state.error = ""
    state.question = nil
    noctalia.state.set("oa", state)
  elseif kind == "permission_cleared" then
    local state = noctalia.state.get("oa") or {}
    state.permission = nil
    noctalia.state.set("oa", state)
  elseif kind == "error" then
    local state = noctalia.state.get("oa") or {}
    state.error = data.message or "Error"
    state.busy = false
    state.streaming = ""
    state.permission = nil
    state.question = nil
    noctalia.state.set("oa", state)
  elseif kind == "transcript" then
    patch({ last_transcript = data.text or "" })
  elseif kind == "tts" then
    patch({ tts_active = data.active == true })
  end
end

local function connect()
  local info = api.info()
  if not info then
    set_online(false)
    retry_at = (noctalia.nowMs() or 0) + 2000
    return false
  end
  local accepted = noctalia.httpStream({
    url = info.url .. "/events",
    headers = {
      "Authorization: Bearer " .. info.token,
      "Accept: text/event-stream",
    },
  }, function(line)
    if type(line) ~= "string" then
      return
    end
    line = line:gsub("\r$", "")
    if line:sub(1, 5) ~= "data:" then
      return
    end
    local payload = line:sub(6):gsub("^%s+", "")
    if payload == "" then
      return
    end
    local ok, event = pcall(noctalia.json.decode, payload)
    if ok and event then
      handle_event(event)
    end
  end, function()
    stream_open = false
    set_online(false)
    retry_at = (noctalia.nowMs() or 0) + 2000
  end)
  if accepted then
    stream_open = true
    connected_once = true
    set_online(true)
    return true
  end
  retry_at = (noctalia.nowMs() or 0) + 2000
  return false
end

function update()
  noctalia.setUpdateInterval(1000)
  if stream_open then
    return
  end
  local now = noctalia.nowMs() or 0
  if now >= retry_at then
    connect()
  end
end

function onIpc(event, payload)
  if event == "reconnect" then
    stream_open = false
    retry_at = 0
    connect()
  elseif event == "ask" and type(payload) == "string" then
    api.post("/ask", { text = payload }, function(res)
      noctalia.log("OpenAssistant ask: ok=" .. tostring(res and res.ok) .. " status=" .. tostring(res and res.status) .. " body=" .. tostring(res and res.body))
    end)
  elseif event == "speak" and type(payload) == "string" then
    api.post("/speak", { text = payload }, function(res)
      noctalia.log("OpenAssistant speak: ok=" .. tostring(res and res.ok) .. " status=" .. tostring(res and res.status))
    end)
  elseif event == "toggle-screen" then
    api.post("/toggle-screen", {})
  elseif event == "toggle-mic" then
    api.post("/toggle-mic", {})
  end
end

-- First connection at load. If it fails, update() retries.
connect()

if not connected_once then
  noctalia.log("OpenAssistant: esperando al daemon local")
end
