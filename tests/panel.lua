-- Standalone smoke test: render the real panel and invoke callbacks with a fake bridge.
local tree, watch, snapshot, sent
local api = {}
function api.post(path, body, cb)
  sent = { path, body }
  if cb then cb({ok=true}) end
  return true
end
function api.get(path, cb)
  if path == "/models" then
    cb({ok=true, body={data={models={{provider="demo",id="fast",model_key="demo/fast",label="Fast",variants={"low","high"},variant="low"}}}}})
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
snapshot={online=true, learning_mode="off"}
dofile("plugin/panel.luau")
onOpen()
assert(find("key","learning-mode").selectedIndex==0)
onLearningMode(1)
assert(sent[1]=="/learning" and sent[2].value=="once")
onLearningMode(2)
assert(sent[2].value=="continuous")
sync({online=true,learning_mode="continuous"})
onLearningMode(0)
assert(sent[2].value=="off")
onLearningPicker()
find("text","Fast").onClick()
assert(sent[1]=="/learning" and sent[2].key=="model" and sent[2].value=="demo/fast#low")
onSupervisorPicker()
find("key","models:demo/fast:effort").onChange(1)
assert(sent[2].key=="supervisor" and sent[2].value=="demo/fast#high")
onSupervisorPicker()
onInheritModel()
assert(sent[2].key=="supervisor" and sent[2].value=="")
sync({permission={id="action",resources={"file"}}})
assert(not find("text","Siempre"))
onAllowOnce()
assert(sent[1]=="/permission" and sent[2].id=="action" and sent[2].decision=="once")
onReject()
assert(sent[2].decision=="reject")
sync({question={id="stale",kind="stale",text="¿Borrar?",tasks={"ejemplo"}}})
onStaleNo()
assert(sent[1]=="/stale" and sent[2].id=="stale" and sent[2].delete==false)
onStaleYes()
assert(sent[2].delete==true)
for _, choice in ipairs({"retry","supervisor","stop"}) do
  sync({stall={id=choice,request="Test",reason="blocked"}})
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
print("Panel: controles, modelos, autorización, borrador, dictado y 3 decisiones OK")
