--!nonstrict
-- Small helper shared by the OpenAssistant Noctalia entries.
local M = {}

local function runtime_dir()
  local dir = noctalia.getenv("XDG_RUNTIME_DIR")
  if type(dir) == "string" and dir ~= "" then
    return dir
  end
  return noctalia.pluginDataDir()
end

function M.info()
  local path = runtime_dir() .. "/openassistant/bridge.json"
  local raw = noctalia.readFile(path)
  if type(raw) ~= "string" then
    return nil
  end
  local ok, data = pcall(noctalia.json.decode, raw)
  if not ok or type(data) ~= "table" then
    return nil
  end
  if type(data.url) ~= "string" or type(data.token) ~= "string" then
    return nil
  end
  return data
end

local function headers(info)
  return {
    "Authorization: Bearer " .. info.token,
    "Content-Type: application/json",
  }
end

function M.request(method, path, body, cb)
  local info = M.info()
  if not info then
    if cb then
      cb({ ok = false, status = 0, body = "daemon no disponible" })
    end
    return false
  end
  local req = {
    url = info.url .. path,
    method = method,
    headers = headers(info),
  }
  if body ~= nil then
    req.body = noctalia.json.encode(body)
  end
  return noctalia.http(req, function(res)
    if cb then
      cb(res)
    end
  end)
end

function M.post(path, body, cb)
  return M.request("POST", path, body or {}, cb)
end

function M.get(path, cb)
  return M.request("GET", path, nil, cb)
end

function M.error_text(res)
  if type(res) ~= "table" then
    return "daemon no disponible"
  end
  if res.ok then
    return nil
  end
  local body = res.body or ""
  if type(body) == "string" and body ~= "" then
    return body
  end
  return "error " .. tostring(res.status or "?")
end

return M
