-- Lua helper para o widget Conky MX-Progress (somente leitura)

local function default_state()
    return {
        top = "--",
        badge = "",
        task = "Progress",
        bottom = "--",
        status = "aguardando",
        meta = "",
        bar_label = "dia",
        pct = "0",
    }
end

local state = default_state()

local function get_cmd()
    local env_cmd = os.getenv("PROGRESS_CONKY_CMD")
    if env_cmd and env_cmd ~= "" then
        return env_cmd
    end
    local home = os.getenv("HOME") or ""
    return home .. "/.local/bin/progress-conky-status"
end

function conky_refresh()
    local cmd = get_cmd()
    local handle = io.popen(cmd .. " 2>/dev/null")
    if not handle then
        state = default_state()
        return ""
    end
    local next_state = default_state()
    local parsed = false
    for line in handle:lines() do
        local key, val = line:match("^([a-z_]+)=(.*)$")
        if key and next_state[key] ~= nil then
            next_state[key] = val
            parsed = true
        end
    end
    handle:close()
    if parsed then
        state = next_state
    else
        state = default_state()
    end
    return ""
end

function conky_top()
    return state.top or "--"
end

function conky_badge()
    return state.badge or ""
end

function conky_task()
    return state.task or "Progress"
end

function conky_bottom()
    return state.bottom or "--"
end

function conky_status()
    return state.status or ""
end

function conky_meta_gap()
    if state.meta and state.meta ~= "" then
        return "  "
    end
    return ""
end

function conky_meta()
    return state.meta or ""
end

function conky_bar_label()
    return state.bar_label or "dia"
end

function conky_pct()
    local n = tonumber(state.pct) or 0
    if n < 0 then
        return 0
    end
    if n > 100 then
        return 100
    end
    return math.floor(n + 0.5)
end

function conky_pct_fmt()
    return string.format("%2d", conky_pct())
end
