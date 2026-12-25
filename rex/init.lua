-- Returns the chosen id, or nil when the person backed out.
local function pick(options)
  local choice, why, detail = rex.ui.pick(options)
  if choice or why == "cancelled" or why == "timeout" then return choice end
  error("Can't show the list: " .. (detail or why), 0)
end

-- The machine to pick from: the one that holds the current session, or, from a
-- session on this device, the machine this device is connected to.
local function machine(ctx)
  if ctx.server then return rex.server(ctx.server) end
  local names = rex.servers()
  if #names == 0 then return rex end
  if #names == 1 then return rex.server(names[1]) end
  local name = pick{ title = "Open project on", items = names }
  return name and rex.server(name)
end

local function call(server, method, args)
  local result, err = server.call(method, args)
  if not result then error(method .. " failed: " .. err, 0) end
  return result
end

local function sessions(server)
  return call(server, "session.list").sessions or {}
end

local function ask(server, session_id, block_id, method, args)
  return server.call("block.method", {
    session_id = session_id, block_id = block_id, method = method, args = args or {},
  })
end

local function session_item(session, ctx)
  return {
    id = session.session_id,
    title = session.label,
    icon = "terminal",
    detail = session.session_id == ctx.session_id and "current" or "live",
  }
end

-- Runs a command in a terminal that no window shows and returns its output.
-- rex.exec.session can't do this: it only reaches the current session's machine.
local function capture(server, session_id, command)
  local block_id = call(server, "session.new_block", {
    session_id = session_id,
    flavor = "com.superlogical.terminal.shell",
    options = { command = command, exit = { on_completion = false } },
  }).block_id

  local deadline, state, output, err = os.time() + 10, nil, nil, nil
  repeat
    state, err = ask(server, session_id, block_id, "process")
  until not state or state.last_exit or os.time() > deadline
  if state and state.last_exit then
    output, err = ask(server, session_id, block_id, "format", { trim = true, unwrap = true })
  end
  server.call("block.close", { session_id = session_id, block_id = block_id })

  if not output then error("Can't run zoxide: " .. (err or "it took too long"), 0) end
  if state.last_exit.exit_code ~= 0 then error("zoxide failed: " .. output.content, 0) end
  return output.content
end

-- The home directory and zoxide's directories, best match first.
local function zoxide(server, live)
  local session_id, temporary = live[1] and live[1].session_id, false
  if not session_id then
    session_id = call(server, "session.create", { label = "Finding projects" }).session_id
    temporary = true
    call(server, "session.attach", { session_id = session_id })
  end
  local ok, output = pcall(capture, server, session_id, {
    "sh", "-c", [[printf 'HOME=%s\n' "$HOME" && exec zoxide query --list]],
  })
  if temporary then server.call("session.destroy", { session_id = session_id }) end
  if not ok then error(output, 0) end

  -- A login shell may print a greeting first.
  local home, rest = output:match("HOME=([^\r\n]*)(.*)")
  local dirs = {}
  for dir in rest:gmatch("[^\r\n]+") do dirs[#dirs + 1] = dir end
  return home, dirs
end

local function tilde(dir, home)
  if dir == home then return "~" end
  if dir:sub(1, #home + 1) == home .. "/" then return "~" .. dir:sub(#home + 1) end
  return dir
end

-- A project's session is found again by its label alone, so every directory
-- needs its own: its last two parts, or its path when another directory
-- shares those.
local function projects(home, dirs)
  local list, uses = {}, {}
  for i, dir in ipairs(dirs) do
    local parent, name = dir:match("([^/]+)/([^/]+)$")
    local label = parent and parent .. "-" .. name or dir
    uses[label] = (uses[label] or 0) + 1
    list[i] = { dir = dir, path = tilde(dir, home), label = label }
  end
  for _, project in ipairs(list) do
    if uses[project.label] > 1 then project.label = project.path end
  end
  return list
end

local function find(list, field, value)
  for _, entry in ipairs(list) do
    if entry[field] == value then return entry end
  end
end

local function create(server, project)
  return call(server, "session.create", {
    label = project.label,
    initial_windows = { {
      layout = rex.layout.block{
        flavor = "com.superlogical.terminal.shell",
        options = { cwd = project.dir },
      },
    } },
  }).session_id
end

-- The programs in front in each of a session's terminals, such as "zsh, claude".
local function programs(server, session_id)
  local names = {}
  local blocks = call(server, "session.list_blocks", { session_id = session_id }).blocks
  for _, block in ipairs(blocks or {}) do
    local state = ask(server, session_id, block.block_id, "process")
    if state and state.foreground then names[#names + 1] = state.foreground.name end
  end
  return #names > 0 and table.concat(names, ", ") or "nothing"
end

-- Closes a session so that Undo Close can bring it back for a minute. Rex 1.0
-- reads undoable and 1.1 reads undoable_for_secs, and each ignores the other.
local function close(server, session_id)
  call(server, "session.destroy", {
    session_id = session_id, undoable = true, undoable_for_secs = 60,
  })
end

local function close_sessions(ctx, server)
  while true do
    local live, items = sessions(server), {}
    if #live == 0 then return end
    for i, session in ipairs(live) do items[i] = session_item(session, ctx) end

    local choice = pick{ title = "Close session", placeholder = "Filter sessions", items = items }
    if not choice then return end

    local session = find(live, "session_id", choice)
    local answer = pick{
      title = "Close " .. session.label .. "?",
      items = {
        { id = "keep", title = "Keep it" },
        { id = "close", title = "Close " .. session.label,
          subtitle = "Running: " .. programs(server, choice) },
      },
    }
    if answer == "close" then close(server, choice) end
  end
end

rex.action{
  name = "project_picker",
  title = "Open Project…",
  keywords = "zoxide session switch directory",
  run = function(ctx)
    local server = machine(ctx)
    if not server then return end
    local live = sessions(server)
    local all = projects(zoxide(server, live))

    local items = {}
    for _, session in ipairs(live) do
      local project = find(all, "label", session.label)
      local item = session_item(session, ctx)
      item.subtitle = project and project.path
      items[#items + 1] = item
    end
    if #live > 0 then
      items[#items + 1] = { id = "close", title = "Close a session…", icon = "gear" }
    end
    for _, project in ipairs(all) do
      if not find(live, "label", project.label) then
        items[#items + 1] = {
          id = project.dir,
          title = project.label,
          subtitle = project.label ~= project.path and project.path or nil,
          icon = "folder",
        }
      end
    end

    local choice = pick{
      title = "Open project",
      placeholder = "Filter sessions and projects",
      items = items,
    }
    if not choice then return end
    if choice == "close" then return close_sessions(ctx, server) end

    -- The list may have been open for minutes, so look again before creating.
    live = sessions(server)
    local project = find(all, "dir", choice)
    local session = project and find(live, "label", project.label)
      or find(live, "session_id", choice)
    if not project and not session then error("That session has closed", 0) end

    local session_id = session and session.session_id or create(server, project)
    rex.client.queue("session.select", { session_id = session_id })
    return { session_id = session_id }
  end,
}

rex.action{
  name = "close_sessions",
  title = "Close Sessions…",
  keywords = "kill delete session",
  run = function(ctx)
    local server = machine(ctx)
    if not server then return end
    close_sessions(ctx, server)
  end,
}

rex.bind("ctrl+shift+o", "project_picker")
