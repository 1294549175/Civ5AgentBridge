-- =============================================================================
-- 文件：tests/m4_p1_m1/test_m4p1_m1.lua
-- 职责：M4-P1 会话 2（CAB_Collector.PreviewUnitPath 与第 58 项只读 IPC
--       preview_unit_path）离线专项回归测试集。
-- 依赖：tests/m1sub3/engine_stubs.lua。
-- =============================================================================

local S = CAB_TEST_STUBS
assert(type(S) == "table", "需先加载 tests/m1sub3/engine_stubs.lua")

local passed = 0
local failed = 0
local skipped = 0
local results = {}

local function fail(msg)
    error(tostring(msg), 2)
end

local function truthy(v, msg)
    if not v then
        fail(msg or ("期望真值，实际：" .. tostring(v)))
    end
end

local function falsy(v, msg)
    if v then
        fail(msg or ("期望假值，实际：" .. tostring(v)))
    end
end

local function eq(actual, expected, msg)
    if actual ~= expected then
        fail((msg or "值不相等") .. string.format("（期望=%s，实际=%s）", tostring(expected), tostring(actual)))
    end
end

local function notNil(v, msg)
    if v == nil then
        fail(msg or "期望非 nil")
    end
end

local function isNil(v, msg)
    if v ~= nil then
        fail((msg or "期望 nil") .. "（实际=" .. tostring(v) .. "）")
    end
end

local function ensureModulesLoaded()
    if CAB_Config == nil then include("CAB_Config") end
    if CAB_Collector == nil then include("CAB_InfoCollector") end
    if CAB_Executor == nil then include("CAB_TaskExecutor") end
    if CAB_Dispatcher == nil then include("CAB_Dispatcher") end
end

local function buildMockGameInfoList(rows)
    local tbl = {}
    for idx, row in ipairs(rows) do
        local id = row.ID
        if id == nil then
            id = idx - 1
            row.ID = id
        end
        tbl[id] = row
        if row.Type ~= nil then
            tbl[row.Type] = row
        end
    end
    return setmetatable(tbl, {
        __call = function()
            local i = 0
            return function()
                i = i + 1
                return rows[i]
            end
        end,
    })
end

local function serializeSimple(v)
    local t = type(v)
    if t == "nil" then
        return "nil"
    elseif t == "boolean" or t == "number" then
        return tostring(v)
    elseif t == "string" then
        return string.format("%q", v)
    elseif t == "table" then
        local keys = {}
        for k, _ in pairs(v) do
            keys[#keys + 1] = k
        end
        table.sort(keys, function(a, b)
            return tostring(a) < tostring(b)
        end)
        local parts = {}
        for _, k in ipairs(keys) do
            parts[#parts + 1] = tostring(k) .. "=" .. serializeSimple(v[k])
        end
        return "{" .. table.concat(parts, ",") .. "}"
    end
    return tostring(v)
end

local function buildTestWorld()
    local w = S.newWorld({
        width = 10,
        height = 8,
        turn = 12,
        players = {
            { id = 0, team = 0, name = "Wu Zetian", civ = "China", gold = 120 },
            { id = 1, team = 1, name = "Caesar", civ = "Rome", gold = 100 },
        },
    })
    -- 设置地块可见性：
    -- (4,4) 起点及周边实时可见
    -- (6,4) 已探明迷雾（REVEALED_FOG）
    -- (8,4) 黑雾（UNEXPLORED）
    local visCoords = {
        { 4, 4 }, { 3, 4 }, { 5, 4 }, { 4, 3 }, { 4, 5 }, { 3, 3 }, { 5, 5 },
    }
    for _, c in ipairs(visCoords) do
        w:show(0, c[1], c[2])
    end
    w:reveal(0, 6, 4)
    w:setPlot(6, 4, {
        owner = 0,
        revealedOwner = { [0] = 0 },
        route = 0,
        revealedRoute = { [0] = 0 },
    })

    local unit = w:addUnit({
        id = 101,
        owner = 0,
        unitType = "UNIT_WARRIOR",
        x = 4,
        y = 4,
        moves = 120,
        maxMoves = 120,
    })
    local enemyUnit = w:addUnit({
        id = 201,
        owner = 1,
        unitType = "UNIT_WARRIOR",
        x = 6,
        y = 4,
        moves = 120,
        maxMoves = 120,
    })
    return w, unit, enemyUnit
end

local cases = {}
local function test(id, title, fn)
    cases[#cases + 1] = { id = id, title = title, fn = fn }
end

-- =============================================================================
-- M4P1-01：参数、单位归属与存活态校验
-- =============================================================================
test("M4P1-01", "PreviewUnitPath：参数、1..16 目标数量、归属与存活校验", function()
    ensureModulesLoaded()
    local w, unit, enemyUnit = buildTestWorld()

    -- 缺少或非法 params / unit_id
    notNil(CAB_Collector.PreviewUnitPath(0, nil).error, "params=nil 应返回 error")
    notNil(CAB_Collector.PreviewUnitPath(0, { targets = { { target_x = 4, target_y = 4 } } }).error, "缺少 unit_id 应报错")
    notNil(CAB_Collector.PreviewUnitPath(0, { unit_id = 1.5, targets = { { target_x = 4, target_y = 4 } } }).error, "非整数 unit_id 应报错")

    -- targets 为空 / 超过 16 / 含非整数坐标 / 非法 label / 稀疏表
    notNil(CAB_Collector.PreviewUnitPath(0, { unit_id = 101, targets = {} }).error, "空 targets 应报错")
    local tooMany = {}
    for i = 1, 17 do
        tooMany[i] = { target_x = 4, target_y = 4 }
    end
    notNil(CAB_Collector.PreviewUnitPath(0, { unit_id = 101, targets = tooMany }).error, "17 个 targets 应报错")
    notNil(CAB_Collector.PreviewUnitPath(0, { unit_id = 101, targets = { { target_x = "4", target_y = 4 } } }).error, "非整数 target_x 应报错")
    notNil(CAB_Collector.PreviewUnitPath(0, { unit_id = 101, targets = { { target_x = 4, target_y = 4, label = 123 } } }).error, "非字符串 label 应报错")
    notNil(CAB_Collector.PreviewUnitPath(0, { unit_id = 101, targets = { { target_x = 4, target_y = 4 } }, ignore_friendly_blocking = "yes" }).error, "非布尔 ignore_friendly_blocking 应报错")

    -- 敌方单位 / 已阵亡单位
    notNil(CAB_Collector.PreviewUnitPath(0, { unit_id = enemyUnit:GetID(), targets = { { target_x = 4, target_y = 4 } } }).error, "敌方单位应拒绝")
    w:addUnit({
        id = 102,
        owner = 0,
        unitType = "UNIT_WARRIOR",
        x = 4,
        y = 4,
        moves = 120,
        maxMoves = 120,
        dead = true,
    })
    notNil(CAB_Collector.PreviewUnitPath(0, { unit_id = 102, targets = { { target_x = 4, target_y = 4 } } }).error, "已阵亡单位应拒绝")
end)

-- =============================================================================
-- M4P1-02：1 个与 16 个批量目标顺序、原地/可见/迷雾/黑雾/越界字段与 sources 契约
-- =============================================================================
test("M4P1-02", "PreviewUnitPath：批量顺序、1/16 边界、原地 ETA=0、黑雾 UNKNOWN 与越界 UNREACHABLE", function()
    ensureModulesLoaded()
    local w = buildTestWorld()
    local savedGI = GameInfo
    GameInfo = setmetatable({
        Routes = buildMockGameInfoList({
            { ID = 0, Type = "ROUTE_ROAD" },
            { ID = 1, Type = "ROUTE_RAILROAD" },
        }),
        UnitPromotions = buildMockGameInfoList({
            { ID = 0, Type = "PROMOTION_WOODSMAN" },
            { ID = 1, Type = "PROMOTION_IGNORE_TERRAIN_COST" },
        }),
    }, { __index = savedGI })

    local okCase, errCase = pcall(function()
        -- 1. 混合 5 目标验证顺序与分支语义
        local res = CAB_Collector.PreviewUnitPath(0, {
            unit_id = 101,
            ignore_friendly_blocking = true,
            targets = {
                { target_x = 4, target_y = 4, label = "origin" },
                { target_x = 5, target_y = 4, label = "visible_adj" },
                { target_x = 6, target_y = 4, label = "fog_tile" },
                { target_x = 8, target_y = 4, label = "unexplored" },
                { target_x = 99, target_y = 99, label = "oob" },
            },
        })
        isNil(res.error, "合法批量请求不应报错")
        eq(res.unit_id, 101)
        eq(res.origin_x, 4)
        eq(res.origin_y, 4)
        eq(res.moves_left, 2)
        eq(res.max_moves, 2)
        eq(res.ignore_friendly_blocking, true)
        eq(#res.results, 5)
        notNil(res.unit_movement_profile, "应附带 unit_movement_profile")
        eq(res.unit_movement_profile.domain, "LAND")
        eq(res.unit_movement_profile.move_denominator, 60)

        -- 目标 1：原地
        local r1 = res.results[1]
        eq(r1.label, "origin")
        eq(r1.destination_visibility, "VISIBLE")
        eq(r1.reachability, "REACHABLE")
        isNil(r1.next_step)
        eq(r1.turn1_end.x, 4)
        eq(r1.turn1_end.y, 4)
        eq(r1.estimated_turns, 0)
        eq(#r1.waypoints, 0)
        eq(r1.sources.reachability, "NATIVE")
        eq(r1.sources.estimated_turns, "NATIVE")

        -- 目标 2：非原地实时可见格
        local r2 = res.results[2]
        eq(r2.label, "visible_adj")
        eq(r2.destination_visibility, "VISIBLE")
        eq(r2.reachability, "UNKNOWN")
        isNil(r2.next_step)
        isNil(r2.turn1_end)
        isNil(r2.estimated_turns)
        eq(#r2.waypoints, 0)
        eq(r2.blocked_reason, "NATIVE_PATHFINDER_UNAVAILABLE")
        eq(r2.sources.reachability, "UNKNOWN")
        eq(r2.sources.turn1_end, "UNKNOWN")

        -- 目标 3：已探明迷雾格
        local r3 = res.results[3]
        eq(r3.label, "fog_tile")
        eq(r3.destination_visibility, "REVEALED_FOG")
        eq(r3.reachability, "UNKNOWN")
        notNil(r3.target_known, "已探明迷雾格应附带 target_known")
        isNil(r3.target_known.is_route_pillaged, "迷雾格 is_route_pillaged 必须为 nil（未知）")

        -- 目标 4：黑雾格
        local r4 = res.results[4]
        eq(r4.label, "unexplored")
        eq(r4.destination_visibility, "UNEXPLORED")
        eq(r4.reachability, "UNKNOWN")
        eq(r4.blocked_reason, "TARGET_UNEXPLORED")
        isNil(r4.target_known, "黑雾格严禁附带 target_known")
        eq(r4.sources.reachability, "NATIVE")

        -- 目标 5：越界格
        local r5 = res.results[5]
        eq(r5.label, "oob")
        eq(r5.destination_visibility, "UNEXPLORED")
        eq(r5.reachability, "UNREACHABLE")
        eq(r5.blocked_reason, "TARGET_OUT_OF_BOUNDS")
        eq(r5.sources.reachability, "NATIVE")

        -- 2. 边界测试：精确 16 个目标
        local batch16 = {}
        for i = 1, 16 do
            batch16[i] = { target_x = 4, target_y = 4, label = "t" .. tostring(i) }
        end
        local res16 = CAB_Collector.PreviewUnitPath(0, { unit_id = 101, targets = batch16 })
        isNil(res16.error, "16 个目标应合法放行")
        eq(#res16.results, 16)
        eq(res16.results[16].label, "t16")
    end)

    GameInfo = savedGI
    if not okCase then
        fail(errCase)
    end
end)

-- =============================================================================
-- M4P1-03：moves_left == 0 时非原地已探明目标 turn1_end 固定为起点（NATIVE）
-- =============================================================================
test("M4P1-03", "PreviewUnitPath：零移动力单位非原地目标 turn1_end 确定为起点并标 NATIVE", function()
    ensureModulesLoaded()
    local w = buildTestWorld()
    w:addUnit({
        id = 103,
        owner = 0,
        unitType = "UNIT_WARRIOR",
        x = 4,
        y = 4,
        moves = 0,
        maxMoves = 120,
    })

    local res = CAB_Collector.PreviewUnitPath(0, {
        unit_id = 103,
        targets = {
            { target_x = 5, target_y = 4, label = "adj_zero_moves" },
            { target_x = 8, target_y = 4, label = "fog_black_zero_moves" },
        },
    })
    isNil(res.error)
    eq(res.moves_left, 0)

    local r1 = res.results[1]
    notNil(r1.turn1_end, "零移动力已探明目标应确定 turn1_end=起点")
    eq(r1.turn1_end.x, 4)
    eq(r1.turn1_end.y, 4)
    eq(r1.sources.turn1_end, "NATIVE")
    isNil(r1.estimated_turns, "ETA 仍交由 Python 按 T2 起算")
    eq(r1.sources.estimated_turns, "UNKNOWN")

    local r2 = res.results[2]
    isNil(r2.turn1_end, "黑雾目标即使零移动力也保持 turn1_end=nil")
    eq(r2.reachability, "UNKNOWN")
end)

-- =============================================================================
-- M4P1-04：迷雾防泄露配对测试（只改迷雾隐藏状态，断言完整回执 100% 一致）
-- =============================================================================
test("M4P1-04", "PreviewUnitPath：Fog-Safe 配对测试（迷雾隐藏敌军/掠夺态/实时归属变化零泄露）", function()
    ensureModulesLoaded()
    local function patchRoutes()
        local baseGI = GameInfo
        GameInfo = setmetatable({
            Routes = buildMockGameInfoList({
                { ID = 0, Type = "ROUTE_ROAD" },
                { ID = 1, Type = "ROUTE_RAILROAD" },
            }),
        }, { __index = baseGI })
    end

    -- 局面 A：迷雾格 (6,4) 无隐藏敌军、实时道路未掠夺、实时归属 0、已揭示归属 0、已揭示道路 0
    local wA = buildTestWorld()
    patchRoutes()
    local fogA = Map.GetPlot(6, 4)
    fogA.GetRevealedOwner = function() return 0 end
    fogA.GetRevealedRouteType = function() return 0 end
    fogA.GetOwner = function() return 0 end
    fogA.GetRouteType = function() return 0 end
    fogA.IsRoutePillaged = function() return false end
    local resA = CAB_Collector.PreviewUnitPath(0, {
        unit_id = 101,
        targets = {
            { target_x = 6, target_y = 4, label = "fog" },
            { target_x = 8, target_y = 4, label = "black" },
        },
    })

    -- 局面 B：同一玩家已知输入，但迷雾格 (6,4) 改为实时归属 1、实时道路已升级且被掠夺、且额外驻扎隐藏敌军
    local wB = buildTestWorld()
    patchRoutes()
    wB:addUnit({
        id = 202,
        owner = 1,
        unitType = "UNIT_WARRIOR",
        x = 6,
        y = 4,
        moves = 120,
        maxMoves = 120,
    })
    local fogB = Map.GetPlot(6, 4)
    fogB.GetRevealedOwner = function() return 0 end
    fogB.GetRevealedRouteType = function() return 0 end
    fogB.GetOwner = function() return 1 end
    fogB.GetRouteType = function() return 1 end
    fogB.IsRoutePillaged = function() return true end
    local resB = CAB_Collector.PreviewUnitPath(0, {
        unit_id = 101,
        targets = {
            { target_x = 6, target_y = 4, label = "fog" },
            { target_x = 8, target_y = 4, label = "black" },
        },
    })

    eq(serializeSimple(resA), serializeSimple(resB), "迷雾内隐藏状态变化绝不可改变公开回执")
    eq(resA.results[1].target_known.owner_id, 0)
    eq(resA.results[1].target_known.route_type, "ROUTE_ROAD")
    isNil(resA.results[1].target_known.is_route_pillaged, "迷雾格掠夺态必须保持 nil")

    local reads = 0
    local function countUnexpectedRead()
        reads = reads + 1
    end
    for _, method in ipairs({
        "GetFeatureType", "GetPlotCity", "GetOwner", "GetRouteType",
        "IsRoutePillaged", "GetImprovementType", "IsImpassable", "GetNumUnits",
    }) do
        fogB[method] = countUnexpectedRead
    end
    local query = { x1 = 6, y1 = 4, x2 = 6, y2 = 4, for_path_preview = true }
    local map = CAB_Collector.GetExploredMapSnapshot(0, query)
    eq(map.for_path_preview, true)
    eq(#map.tiles, 1)
    eq(map.tiles[1].owner_id, 0)
    eq(map.tiles[1].route_type, "ROUTE_ROAD")
    fogB.GetRevealedOwner = false
    fogB.GetRevealedRouteType = false
    local unknown = CAB_Collector.GetExploredMapSnapshot(0, query).tiles[1]
    isNil(unknown.owner_id, "缺少揭盲归属时保持未知")
    isNil(unknown.route_type, "缺少揭盲道路时保持未知")
    eq(reads, 0, "P1 分页不能读取迷雾里的实时状态")
end)

-- =============================================================================
-- M4P1-05：高危 API 禁调与零 UI 副作用守卫
-- =============================================================================
test("M4P1-05", "PreviewUnitPath：严禁调用 MovementCost / GeneratePath / GetPathEndTurnPlot 与 UI.SelectUnit", function()
    ensureModulesLoaded()
    local w, unit = buildTestWorld()

    local trapCalls = {
        MovementCost = 0,
        GeneratePath = 0,
        GetPathEndTurnPlot = 0,
        SelectUnit = 0,
    }

    unit.GeneratePath = function()
        trapCalls.GeneratePath = trapCalls.GeneratePath + 1
        error("FORBIDDEN: Unit:GeneratePath must never be called")
    end
    unit.GetPathEndTurnPlot = function()
        trapCalls.GetPathEndTurnPlot = trapCalls.GetPathEndTurnPlot + 1
        error("FORBIDDEN: Unit:GetPathEndTurnPlot must never be called")
    end

    for y = 0, 7 do
        for x = 0, 9 do
            local p = Map.GetPlot(x, y)
            p.MovementCost = function()
                trapCalls.MovementCost = trapCalls.MovementCost + 1
                error("FORBIDDEN: Plot:MovementCost triggers native CTD")
            end
        end
    end

    local savedUI = UI
    UI = setmetatable({
        SelectUnit = function()
            trapCalls.SelectUnit = trapCalls.SelectUnit + 1
        end,
    }, { __index = savedUI })

    local okCase, errCase = pcall(function()
        local res = CAB_Collector.PreviewUnitPath(0, {
            unit_id = 101,
            targets = {
                { target_x = 4, target_y = 4 },
                { target_x = 5, target_y = 4 },
                { target_x = 6, target_y = 4 },
                { target_x = 8, target_y = 4 },
            },
        })
        isNil(res.error)
        eq(trapCalls.MovementCost, 0, "严禁调用 Plot:MovementCost")
        eq(trapCalls.GeneratePath, 0, "严禁调用 Unit:GeneratePath")
        eq(trapCalls.GetPathEndTurnPlot, 0, "严禁调用 Unit:GetPathEndTurnPlot")
        eq(trapCalls.SelectUnit, 0, "严禁修改 UI 选区")
    end)

    UI = savedUI
    if not okCase then
        fail(errCase)
    end
end)

-- =============================================================================
-- M4P1-06：CAB_Dispatcher 路由注册、参数校验与活动回合门控
-- =============================================================================
test("M4P1-06", "CAB_Dispatcher：preview_unit_path 路由放行活动回合、拦截 AI 回合与非法参数", function()
    ensureModulesLoaded()
    local w = buildTestWorld()

    local responses = {}
    CAB_ExternalIO = {
        Initialize = function() return true end,
        WritePayload = function() return true end,
        ReadPayload = function() return nil end,
        PushTurnOverview = function() return true end,
        WriteHeartbeat = function() return true end,
        PollIncomingRequest = function() return nil end,
        SendRpcResponse = function(reqId, ok, data, err)
            responses[reqId] = { ok = ok, data = data, err = err }
            return true
        end,
    }

    truthy(CAB_Dispatcher.Initialize(), "CAB_Dispatcher.Initialize 应通过含 PreviewUnitPath 的依赖校验")

    -- 1. 活动回合正常查询
    CAB_Dispatcher.OnExternalRequestReceived({
        req_id = 501,
        method = "preview_unit_path",
        params = {
            unit_id = 101,
            targets = {
                { target_x = 4, target_y = 4, label = "self" },
                { target_x = 6, target_y = 4, label = "fog" },
                { target_x = 8, target_y = 4, label = "black" },
            },
        },
    })
    truthy(responses[501] and responses[501].ok == true, "活动回合 preview_unit_path 应成功返回")
    eq(responses[501].data.unit_id, 101)
    eq(#responses[501].data.results, 3)

    -- 2. 参数非法被调度层拦截
    CAB_Dispatcher.OnExternalRequestReceived({
        req_id = 502,
        method = "preview_unit_path",
        params = { unit_id = 101, targets = {} },
    })
    truthy(responses[502] and responses[502].ok == false, "空 targets 应被拦截")

    -- 3. AI 回合门控：preview_unit_path 默认限玩家活动回合，AI 回合必须拒绝
    CAB_Dispatcher.OnActivePlayerTurnEnd()
    CAB_Dispatcher.OnExternalRequestReceived({
        req_id = 503,
        method = "preview_unit_path",
        params = {
            unit_id = 101,
            targets = { { target_x = 4, target_y = 4 } },
        },
    })
    truthy(responses[503] and responses[503].ok == false, "AI 回合必须拒绝 preview_unit_path")
    truthy(
        tostring(responses[503].err):find("Player turn is not active", 1, true) ~= nil,
        "AI 回合拒绝报错应明确提示非活动回合，实际：" .. tostring(responses[503].err)
    )

    -- 4. 恢复活动回合后重新放行
    CAB_Dispatcher.OnActivePlayerTurnStart()
    CAB_Dispatcher.OnExternalRequestReceived({
        req_id = 504,
        method = "preview_unit_path",
        params = {
            unit_id = 101,
            ignore_friendly_blocking = false,
            targets = { { target_x = 4, target_y = 4 } },
        },
    })
    truthy(responses[504] and responses[504].ok == true, "恢复活动回合后应重新放行")
    eq(responses[504].data.ignore_friendly_blocking, false)
end)

-- =============================================================================
-- 执行器入口
-- =============================================================================
local function runAll()
    for _, c in ipairs(cases) do
        local ok, err = xpcall(c.fn, function(e)
            return tostring(e) .. "\n" .. debug.traceback("", 2)
        end)
        if ok then
            passed = passed + 1
            results[#results + 1] = { id = c.id, title = c.title, status = "PASS" }
        else
            failed = failed + 1
            results[#results + 1] = { id = c.id, title = c.title, status = "FAIL", message = err }
        end
    end
    return {
        passed = passed,
        failed = failed,
        skipped = skipped,
        results = results,
        violations = S.world and #S.world.violations or 0,
        unimplemented = S.world and #S.world.unimplemented or 0,
    }
end

return runAll()
