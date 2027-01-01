-- Standalone smoke test: render the real panel and invoke callbacks with a fake bridge.
local tree, watch, snapshot, sent, defer, pending, failure
local api = {}
function api.post(path, body, cb)
  sent = { path, body }
  if defer == path then pending = cb; return true end
  if failure then cb({ok=false, body=failure}); return true end
  if path == "/toggle-voice" then snapshot.voice_reply_enabled = not snapshot.voice_reply_enabled end
  if path == "/toggle-ptt" then snapshot.ptt_enabled = not snapshot.ptt_enabled end
  if cb then cb({ok=true}) end
  return true
end
function api.error_text(res) return res.body end
function api.get(path, cb)
  if defer == path then pending = cb; return true end
  if path == "/models" then
    cb({ok=true, body={data={models={{provider="demo",id="fast",model_key="demo/fast",label="Fast",variants={"low","high"},variant="low"}}}}})
  elseif path == "/hotkeys" then
    cb({ok=true, body={data={panel="Alt+Z"}}})
  elseif path == "/history" then
    cb({ok=true, body={data={messages={{role="user",text="Mensaje anterior"}}}}})
  else
    cb({ok=true, body={data=snapshot}})
  end
  return true
end
package.loaded["./lib/api.luau"] = api
panel = {render=function(next) tree = next end, close=function() end}
noctalia = {state={get=function() return snapshot end, watch=function(_,cb) watch=cb end},setUpdateInterval=function() end}
ui = setmetatable({}, {__index=function(_,kind)
  return function(props, children) return {kind=kind,props=props,children=children or {}} end
end})
local function find(key, value, node)
  node = node or tree
  if node.props[key] == value then return node.props end
  for _, child in ipairs(node.children) do
    local hit = find(key,value,child)
    if hit then return hit end
  end
end
local function sync(data)
  snapshot=data
  watch(data)
  update()
end
local function click(handler)
  local button = assert(find("onClick",handler), "Falta el botón " .. handler)
  assert(button.enabled ~= false)
  _G[button.onClick]()
end
local function change(key, value)
  local control = assert(find("key",key), "Falta el control " .. key)
  assert(control.enabled ~= false)
  _G[control.onChange](value)
end
local function check_chat(node)
  if node.kind == "button" then
    local handler = node.props.onClick
    assert(handler=="onSettings" or handler=="onClose" or handler=="onSend" or handler=="onToggleExpanded")
  end
  assert(node.kind~="toggle" and node.kind~="select")
  for _, child in ipairs(node.children) do check_chat(child) end
end
snapshot={online=true, learning_mode="off", model_name="Demo", voice_online=true,
  voice_reply_enabled=true, answer="Breve", full_answer="Texto completo", truncated=true}
dofile("plugin/panel.luau")
onOpen()
check_chat(tree)
assert(find("text","Demo") and find("glyph","settings").text=="Configuración")
onQueryChange("Borrador")
click("onToggleExpanded")
assert(find("text","Texto completo") and not sent)
click("onSettings")
assert(not find("onSubmit","onSubmit") and not find("onClick","onToggleExpanded"))
for _, title in ipairs({"Conversación","Voz y micrófono","Aprendizaje","Seguridad y permisos","Atajos de teclado"}) do
  assert(find("text",title), title)
end
click("onToggleMacros")
assert(find("text","Alt + Z — Abrir o cerrar este panel"))
click("onToggleMacros")
assert(not find("text","Alt + Z — Abrir o cerrar este panel"))
click("onToggleHistory")
assert(find("text","Mensaje anterior") and not find("key","ptt-toggle"))
click("onBack")
assert(find("text","Configuración") and not find("text","Mensaje anterior"))
click("onToggleModels")
assert(find("text","Fast") and find("key","model-reload"))
click("onBack")
click("onBack")
check_chat(tree)
assert(find("onSubmit","onSubmit").value=="Borrador" and find("text","Texto completo") and not sent)
click("onToggleExpanded")
assert(find("text","Breve") and not sent)
click("onSettings")
change("voice-toggle",false)
assert(sent[1]=="/toggle-voice" and not find("key","voice-toggle").checked)
failure="Error de voz"
change("ptt-toggle",true)
assert(find("text",failure) and not find("key","ptt-toggle").checked)
failure=nil
change("ptt-toggle",true)
assert(sent[1]=="/toggle-ptt" and find("key","ptt-toggle").checked and not find("text","Error de voz"))
change("tinyasr-toggle","true")
assert(sent[1]=="/voice/stt" and sent[2].backend=="tinyasr")
click("onToggleModels")
find("text","Fast").onClick()
assert(sent[1]=="/model" and sent[2].id=="fast" and find("text","Configuración"))
assert(find("key","learning-mode").selectedIndex==0)
assert(find("key","supervisor-mode").selectedIndex==1)
change("supervisor-mode",2)
assert(sent[1]=="/learning" and sent[2].key=="supervisor_mode" and sent[2].value=="replace")
change("task-permissions",true)
assert(sent[1]=="/security" and sent[2].task_permissions==true)
change("max_actions",1)
assert(sent[1]=="/limits" and sent[2].key=="max_actions" and sent[2].value==80)
change("task_timeout_s",3)
assert(sent[1]=="/limits" and sent[2].key=="task_timeout_s" and sent[2].value==2400)
change("learning-mode",1)
assert(sent[1]=="/learning" and sent[2].value=="once")
change("learning-mode",2)
assert(sent[2].value=="continuous")
sync({online=true,learning_mode="continuous"})
change("learning-mode",0)
assert(sent[2].value=="off")
click("onLearningPicker")
find("text","Fast").onClick()
assert(sent[1]=="/learning" and sent[2].key=="model" and sent[2].value=="demo/fast#low")
click("onSupervisorPicker")
find("key","models:demo/fast:effort").onChange(1)
assert(sent[2].key=="supervisor" and sent[2].value=="demo/fast#high")
click("onSupervisorPicker")
click("onInheritModel")
assert(sent[2].key=="supervisor" and sent[2].value=="")
click("onReset")
assert(sent[1]=="/reset" and find("onClick","onSettings"))
click("onSend")
assert(sent[1]=="/ask" and sent[2].text=="Borrador")

-- A delayed model selection must not take over a different page.
click("onSettings")
click("onLearningPicker")
defer="/learning"
find("text","Fast").onClick()
click("onBack")
click("onToggleHistory")
pending({ok=true})
assert(find("text","Mensaje anterior"))
click("onBack")
defer="/history"
click("onToggleHistory")
sync({permission={id="action",resources={"file"}}})
pending({ok=true,body={data={messages={{role="user",text="Tardío"}}}}})
defer=nil
assert(not find("text","Siempre") and not find("text","Tardío") and not find("onClick","onSettings"))
assert(find("onClick","onAllowOnce") and not find("onClick","onBack"))
onAllowOnce()
assert(sent[1]=="/permission" and sent[2].id=="action" and sent[2].decision=="once")
onReject()
assert(sent[2].decision=="reject")
assert(not find("onClick","onAllowTask"))
sync({permission={id="web",resources={"Prueba"},capability="bot:demo"},task_permissions=true})
click("onAllowTask")
assert(sent[1]=="/permission" and sent[2].id=="web" and sent[2].decision=="task")
sync({screen_enabled=true,stall={id="photo",request="Tarea",reason="Fallo"}})
change("share-photo",true)
click("onSupervisor")
assert(sent[2].screenshot==true)
sync({stall={id="limit",request="Tarea",reason="Límite",exhausted=true}})
assert(not find("onClick","onRetry") and not find("onClick","onSupervisor") and find("onClick","onStop"))
sync({online=true})
click("onSettings")
click("onSupervisorPicker")
sync({question={id="stale",kind="stale",text="¿Borrar?",tasks={"ejemplo"}}})
assert(find("onClick","onStaleNo") and not find("onClick","onSettings") and not find("text","Fast"))
onStaleNo()
assert(sent[1]=="/stale" and sent[2].id=="stale" and sent[2].delete==false)
onStaleYes()
assert(sent[2].delete==true)
sync({online=true})
for _, choice in ipairs({"retry","supervisor","stop"}) do
  click("onSettings")
  sync({stall={id=choice,request="Test",reason="blocked"}})
  assert(not find("onClick","onBack") and not find("key","learning-mode"))
  local input=find("multiline",true)
  assert(input.value=="" and not input.submitOnEnter)
  sent=nil
  onContextChange("written")
  sync({stall={id=choice,dictation="voice"}})
  assert(not sent and find("multiline",true).value=="written\nvoice")
  onOpen()
  assert(find("multiline",true).value=="written\nvoice")
  local handlers={retry=onRetry,supervisor=onSupervisor,stop=onStop}
  handlers[choice]()
  assert(sent[1]=="/stall" and sent[2].id==choice and sent[2].choice==choice)
  assert(sent[2].context=="written\nvoice")
  sync({online=true})
end
click("onSettings")
click("onClose")
onOpen()
check_chat(tree)
assert(find("onClick","onSettings") and find("onClick","onSend"))
print("Panel: configuración, navegación, modelos, voz, borrador, permisos, dictado y atascos OK")
