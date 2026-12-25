local SHELL = "com.superlogical.terminal.shell"

local function find(list, field, value)
  for _, entry in ipairs(list) do
    if entry[field] == value then return entry end
  end
end

-- Turns directories into projects: { dir, path, label }, where path is dir with
-- ~ for home. A project's session is found again by its label alone, so every
-- project needs its own: the last two parts of dir, or path when another
-- project shares those.
local function name_projects(home, dirs)
  local projects, uses = {}, {}
  for i, dir in ipairs(dirs) do
    local parent, name = dir:match("([^/]+)/([^/]+)$")
    local label = parent and parent .. "-" .. name or dir
    uses[label] = (uses[label] or 0) + 1

    local in_home = (dir .. "/"):sub(1, #home + 1) == home .. "/"
    local path = in_home and "~" .. dir:sub(#home + 1) or dir
    projects[i] = { dir = dir, path = path, label = label }
  end
  for _, project in ipairs(projects) do
    if uses[project.label] > 1 then project.label = project.path end
  end
  return projects
end

-- The sessions and projects on one machine, given its Rex server. Every
-- function raises a readable error when it fails.
local function workspace(server)
  local self = {}

  local function call(method, args)
    local result, err = server.call(method, args)
    if not result then error(method .. " failed: " .. err, 0) end
    return result
  end

  local function ask_block(session_id, block_id, method, args)
    return call("block.method", {
      session_id = session_id, block_id = block_id, method = method, args = args or {},
    })
  end

  -- Calls fn with the ID of any session, or of a temporary one if there is none.
  local function with_session(fn)
    local session = self.sessions()[1]
    if session then return fn(session.session_id) end

    local id = call("session.create", { label = "Finding projects" }).session_id
    local ok, result = pcall(function()
      call("session.attach", { session_id = id })
      return fn(id)
    end)
    server.call("session.destroy", { session_id = id })
    if not ok then error(result, 0) end
    return result
  end

  -- Runs a command in a terminal that no window shows and returns its output.
  -- rex.exec.session only reaches the machine of the current session.
  local function capture(command)
    return with_session(function(session_id)
      local block_id = call("session.new_block", {
        session_id = session_id,
        flavor = SHELL,
        options = { command = command, exit = { on_completion = false } },
      }).block_id

      local ok, result = pcall(function()
        local deadline, exit = os.time() + 10, nil
        repeat
          if os.time() > deadline then error(command[1] .. " took too long", 0) end
          exit = ask_block(session_id, block_id, "process").last_exit
        until exit
        local output = ask_block(session_id, block_id, "format", { trim = true, unwrap = true })
        if exit.exit_code ~= 0 then error("Command failed: " .. output.content, 0) end
        return output.content
      end)
      server.call("block.close", { session_id = session_id, block_id = block_id })
      if not ok then error(result, 0) end
      return result
    end)
  end

  -- Every live session: { session_id, label }.
  function self.sessions()
    return call("session.list").sessions or {}
  end

  -- Every directory zoxide knows, as projects, best match first.
  function self.projects()
    local output = capture{ "sh", "-c", [[printf 'HOME=%s\n' "$HOME" && exec zoxide query --list]] }
    -- A login shell may print a greeting first.
    local home, rest = output:match("HOME=([^\r\n]*)(.*)")
    local dirs = {}
    for dir in rest:gmatch("[^\r\n]+") do dirs[#dirs + 1] = dir end
    return name_projects(home, dirs)
  end

  -- Returns the ID of a project's session, creating it if there is none.
  function self.open(project)
    local session = find(self.sessions(), "label", project.label)
    if session then return session.session_id end
    return call("session.create", {
      label = project.label,
      initial_windows = { {
        layout = rex.layout.block{ flavor = SHELL, options = { cwd = project.dir } },
      } },
    }).session_id
  end

  -- What each of a session's terminals is running, such as "zsh, claude".
  function self.running(session_id)
    local names = {}
    local blocks = call("session.list_blocks", { session_id = session_id }).blocks
    for _, block in ipairs(blocks or {}) do
      local ok, state = pcall(ask_block, session_id, block.block_id, "process")
      if ok and state.foreground then names[#names + 1] = state.foreground.name end
    end
    return #names > 0 and table.concat(names, ", ") or "nothing"
  end

  -- Closes a session. Undo Close can bring it back for a minute.
  function self.close(session_id)
    -- Rex 1.0 reads undoable, 1.1 reads undoable_for_secs, and each ignores
    -- the other.
    call("session.destroy", {
      session_id = session_id, undoable = true, undoable_for_secs = 60,
    })
  end

  return self
end

-- Returns the chosen ID, or nil when the person backed out.
local function pick(options)
  local choice, why, detail = rex.ui.pick(options)
  if choice or why == "cancelled" or why == "timeout" then return choice end
  error("Can't show the list: " .. (detail or why), 0)
end

-- The workspace on the machine that holds the current session, or, from a
-- session on this device, on the machine this device is connected to. Returns
-- nil when the person backed out of choosing one.
local function current_workspace(ctx)
  if ctx.server then return workspace(rex.server(ctx.server)) end
  local names = rex.servers()
  if #names == 0 then return workspace(rex) end
  local name = names[1]
  if #names > 1 then name = pick{ title = "Open project on", items = names } end
  return name and workspace(rex.server(name))
end

local function session_row(ctx, session, project)
  return {
    id = session.session_id,
    title = session.label,
    subtitle = project and project.path,
    icon = "terminal",
    detail = session.session_id == ctx.session_id and "current" or "live",
  }
end

local function close_sessions(ctx, space)
  while true do
    local live, rows = space.sessions(), {}
    if #live == 0 then return end
    for i, session in ipairs(live) do rows[i] = session_row(ctx, session) end

    local id = pick{ title = "Close session", placeholder = "Filter sessions", items = rows }
    if not id then return end

    local label = find(live, "session_id", id).label
    local answer = pick{
      title = "Close " .. label .. "?",
      items = {
        { id = "keep", title = "Keep it" },
        { id = "close", title = "Close " .. label, subtitle = "Running: " .. space.running(id) },
      },
    }
    if answer == "close" then space.close(id) end
  end
end

local function open_project(ctx, space)
  local live, projects = space.sessions(), space.projects()

  local rows = {}
  for i, session in ipairs(live) do
    rows[i] = session_row(ctx, session, find(projects, "label", session.label))
  end
  if #live > 0 then
    rows[#rows + 1] = { id = "close", title = "Close a session…", icon = "gear" }
  end
  for _, project in ipairs(projects) do
    if not find(live, "label", project.label) then
      rows[#rows + 1] = {
        id = project.dir,
        title = project.label,
        subtitle = project.label ~= project.path and project.path or nil,
        icon = "folder",
      }
    end
  end

  local id = pick{ title = "Open project", placeholder = "Filter sessions and projects", items = rows }
  if not id then return end
  if id == "close" then return close_sessions(ctx, space) end

  local project = find(projects, "dir", id)
  if project then
    id = space.open(project)
  elseif not find(space.sessions(), "session_id", id) then
    error("That session has closed", 0)
  end
  rex.client.queue("session.select", { session_id = id })
  return { session_id = id }
end

local function action(name, title, keywords, run)
  rex.action{
    name = name, title = title, keywords = keywords,
    run = function(ctx)
      local space = current_workspace(ctx)
      if space then return run(ctx, space) end
    end,
  }
end

action("project_picker", "Open Project…", "zoxide session switch directory", open_project)
action("close_sessions", "Close Sessions…", "kill delete session", close_sessions)

rex.bind("ctrl+shift+o", "project_picker")
