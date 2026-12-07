-- =============================================================================
-- 文件：Lua/M4P1_ProbeCore.lua
-- 职责：M4-P1 会话 1（BNW 原生寻路探针）核心逻辑，独立使用 Civ5M4P1Probe-1.db。
--       提供 API 反射、单位清单、GeneratePath / GetPathEndTurnPlot / MovementCost
--       签名与副作用实测、跨单位寻路缓存检测、Events.UIPathFinderUpdate 原版 UI
--       路径捕获，以及战争迷雾配对实验快照采集。
-- 为什么：严格隔离于正式 Civ5AgentBridge，在不触碰生产 Mod 的前提下为会话 2/3
--         锁定 BNW v1.0.3.279 实机证据。
-- =============================================================================

if CAB_Json == nil then
    include("M4P1_Json")
end

M4P1_Probe = M4P1_Probe or {}

local DB_NAME = "Civ5M4P1Probe"
local DB_VERSION = 1
local CHUNK_BYTES = 3000
local MAX_UI_PATH_BUFFER = 30

local s_DB = nil
local s_Ticks = 0
local s_LastReqId = 0
local s_SessionId = ""
local s_UiPathSeq = 0
local s_UiPathBuffer = {}

-- -----------------------------------------------------------------------------
-- 函数：openDb()
-- 做什么：延迟打开 M4-P1 探针专用独立 SQLite 数据库。
-- 为什么：避免与正式 Civ5AgentBridge-1.db 发生任何键碰撞或锁竞争。
-- 输出：ModUserData 数据库句柄或 nil。
-- -----------------------------------------------------------------------------
local function openDb()
    if s_DB ~= nil then
        return s_DB
    end
    if Modding == nil or Modding.OpenUserData == nil then
        return nil
    end
    local ok, db = pcall(Modding.OpenUserData, DB_NAME, DB_VERSION)
    if ok and db ~= nil then
        s_DB = db
        return s_DB
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：writeChunked(key, strVal) / readChunked(key)
-- 做什么：带 UTF-8 首字节对齐的 3KB 分片写入与重组读取。
-- 为什么：复用经 WP-0 验证稳定的无乱码分片协议，支持长路径与迷雾指纹快照回传。
-- 输入：key（键名）、strVal（UTF-8 字符串）。
-- 输出：boolean / 字符串或 nil。
-- -----------------------------------------------------------------------------
local function writeChunked(key, strVal)
    local db = openDb()
    if db == nil then
        return false
    end
    local s = tostring(strVal or "")
    if #s <= CHUNK_BYTES then
        local ok1 = pcall(db.SetValue, key, s)
        local ok2 = pcall(db.SetValue, key .. "#chunk_count", "0")
        return ok1 and ok2
    end
    local startIdx = 1
    local len = #s
    local count = 0
    while startIdx <= len do
        local defaultEnd = math.min(startIdx + CHUNK_BYTES - 1, len)
        local endIdx = defaultEnd
        if endIdx < len then
            local back = 0
            while endIdx >= startIdx and back < 3 do
                local nextByte = string.byte(s, endIdx + 1)
                if nextByte ~= nil and nextByte >= 128 and nextByte <= 191 then
                    endIdx = endIdx - 1
                    back = back + 1
                else
                    break
                end
            end
            if endIdx < startIdx then
                endIdx = defaultEnd
            end
        end
        count = count + 1
        local piece = string.sub(s, startIdx, endIdx)
        local ok = pcall(db.SetValue, key .. "#chunk_" .. tostring(count), piece)
        if not ok then
            return false
        end
        startIdx = endIdx + 1
    end
    local okC = pcall(db.SetValue, key .. "#chunk_count", tostring(count))
    local okM = pcall(db.SetValue, key, "__CHUNKED__:" .. tostring(len))
    return okC and okM
end

local function readChunked(key)
    local db = openDb()
    if db == nil then
        return nil
    end
    local okCnt, rawCnt = pcall(db.GetValue, key .. "#chunk_count")
    local cnt = okCnt and tonumber(rawCnt) or 0
    if cnt ~= nil and cnt > 0 then
        local parts = {}
        for i = 1, cnt do
            local okP, piece = pcall(db.GetValue, key .. "#chunk_" .. tostring(i))
            if not okP or piece == nil then
                return nil
            end
            parts[i] = tostring(piece)
        end
        return table.concat(parts)
    end
    local okVal, val = pcall(db.GetValue, key)
    if not okVal or val == nil then
        return nil
    end
    return tostring(val)
end

-- -----------------------------------------------------------------------------
-- 函数：safeCall(obj, methodName, ...)
-- 做什么：以 pcall 安全调用引擎 userdata/table 的方法，捕获所有异常与多返回值。
-- 为什么：探测未知或可能报错的引擎 API 签名时，严禁让单次异常中断探针或刷爆 Lua.log。
-- 输入：obj（目标对象）、methodName（方法名）、...（透传实参）。
-- 输出：(ok, ret1, ret2, ret3, ret4)。
-- -----------------------------------------------------------------------------
local function safeCall(obj, methodName, ...)
    if obj == nil then
        return false, "nil object"
    end
    local fn = obj[methodName]
    if type(fn) ~= "function" then
        return false, "method not found: " .. tostring(methodName)
    end
    return pcall(fn, obj, ...)
end

-- -----------------------------------------------------------------------------
-- 函数：getMoveDenominator()
-- 做什么：读取 BNW 移动力分母常量（默认 60）。
-- 为什么：引擎内部 GetMoves/MaxMoves/MovementCost 均以 60 为 1 移动点基准。
-- 输出：正整数分母。
-- -----------------------------------------------------------------------------
local function getMoveDenominator()
    if GameDefines and type(GameDefines.MOVE_DENOMINATOR) == "number" and GameDefines.MOVE_DENOMINATOR > 0 then
        return GameDefines.MOVE_DENOMINATOR
    end
    return 60
end

-- -----------------------------------------------------------------------------
-- 函数：resolveRowType(infoTable, rowId)
-- 做什么：将 GameInfo 数值 ID 解析为可读 Type 字符串。
-- 为什么：便于在探针输出与证据表中直观核对地形、道路与单位类型。
-- 输入：infoTable（如 GameInfo.Terrains）、rowId（整数 ID）。
-- 输出：Type 字符串或 nil。
-- -----------------------------------------------------------------------------
local function resolveRowType(infoTable, rowId)
    if infoTable == nil or type(rowId) ~= "number" or rowId < 0 then
        return nil
    end
    local row = infoTable[rowId]
    if row ~= nil and row.Type ~= nil then
        return tostring(row.Type)
    end
    return tostring(rowId)
end

-- -----------------------------------------------------------------------------
-- 函数：summarizePlot(pPlot, activeTeam)
-- 做什么：采集地块基础属性、可见性、河流边与占位单位摘要（用于对照分析）。
-- 为什么：记录测试场景的地形、丘陵、跨河、道路、登船与友军占位条件。
-- 输入：pPlot（Plot 对象）、activeTeam（当前队伍 ID）。
-- 输出：地块摘要 table 或 nil。
-- -----------------------------------------------------------------------------
local function summarizePlot(pPlot, activeTeam)
    if pPlot == nil then
        return nil
    end
    local okRev, isRev = safeCall(pPlot, "IsRevealed", activeTeam, false)
    local okVis, isVis = safeCall(pPlot, "IsVisible", activeTeam, false)
    local okT, terrainId = safeCall(pPlot, "GetTerrainType")
    local okF, featureId = safeCall(pPlot, "GetFeatureType")
    local okPT, plotType = safeCall(pPlot, "GetPlotType")
    local okR, routeId = safeCall(pPlot, "GetRouteType")
    local okRP, isRoutePil = safeCall(pPlot, "IsRoutePillaged")
    local okW, isWater = safeCall(pPlot, "IsWater")
    local okImp, isImpassable = safeCall(pPlot, "IsImpassable")

    local rivers = {}
    local okRW, isRW = safeCall(pPlot, "IsWOfRiver")
    if okRW and isRW == true then table.insert(rivers, "E") end
    local okRNW, isRNW = safeCall(pPlot, "IsNWOfRiver")
    if okRNW and isRNW == true then table.insert(rivers, "SE") end
    local okRNE, isRNE = safeCall(pPlot, "IsNEOfRiver")
    if okRNE and isRNE == true then table.insert(rivers, "SW") end

    local units = {}
    local okNumU, numUnits = safeCall(pPlot, "GetNumUnits")
    if okNumU and type(numUnits) == "number" and numUnits > 0 then
        for i = 0, numUnits - 1 do
            local okU, u = safeCall(pPlot, "GetUnit", i)
            if okU and u ~= nil then
                local okUid, uid = safeCall(u, "GetID")
                local okOwn, own = safeCall(u, "GetOwner")
                local okUt, ut = safeCall(u, "GetUnitType")
                local okDom, dom = safeCall(u, "GetDomainType")
                table.insert(units, {
                    unit_id = okUid and uid or -1,
                    owner = okOwn and own or -1,
                    unit_type = okUt and resolveRowType(GameInfo and GameInfo.Units, ut) or "UNKNOWN",
                    domain = okDom and dom or -1,
                })
            end
        end
    end

    return {
        x = pPlot:GetX(),
        y = pPlot:GetY(),
        is_revealed = (okRev and isRev == true) or false,
        is_visible = (okVis and isVis == true) or false,
        terrain = okT and resolveRowType(GameInfo and GameInfo.Terrains, terrainId) or nil,
        feature = okF and resolveRowType(GameInfo and GameInfo.Features, featureId) or nil,
        plot_type = okPT and plotType or -1,
        route = okR and resolveRowType(GameInfo and GameInfo.Routes, routeId) or nil,
        is_route_pillaged = (okRP and isRoutePil == true) or false,
        is_water = (okW and isWater == true) or false,
        is_impassable = (okImp and isImpassable == true) or false,
        river_edges = rivers,
        units = units,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：captureSelectionAndUnitState(pUnit)
-- 做什么：采集当前 UI 选中单位及目标单位的坐标、移动力与命令队列快照。
-- 为什么：用于调用前后逐项比对，客观核验探针调用是否引起选区变化或取消已有命令。
-- 输入：pUnit（待观测 Unit 对象，可为 nil）。
-- 输出：状态快照 table。
-- -----------------------------------------------------------------------------
local function captureSelectionAndUnitState(pUnit)
    local selUnit = nil
    if UI and UI.GetHeadSelectedUnit then
        local okSel, su = pcall(UI.GetHeadSelectedUnit)
        if okSel and su ~= nil then
            selUnit = {
                unit_id = su:GetID(),
                owner = su:GetOwner(),
                x = su:GetX(),
                y = su:GetY(),
                unit_type = resolveRowType(GameInfo and GameInfo.Units, su:GetUnitType()),
            }
        end
    end

    local unitState = nil
    if pUnit ~= nil then
        local okAct, act = safeCall(pUnit, "GetActivityType")
        local okQ, qLen = safeCall(pUnit, "GetLengthMissionQueue")
        local okEnd, endPlot = safeCall(pUnit, "GetPathEndTurnPlot")
        local endPos = nil
        if okEnd and endPlot ~= nil then
            endPos = { x = endPlot:GetX(), y = endPlot:GetY() }
        end
        unitState = {
            unit_id = pUnit:GetID(),
            x = pUnit:GetX(),
            y = pUnit:GetY(),
            moves = pUnit:GetMoves(),
            max_moves = pUnit:MaxMoves(),
            activity_type = okAct and act or nil,
            mission_queue_len = okQ and qLen or nil,
            path_end_turn_plot = endPos or CAB_JSON_NULL,
        }
    end

    return {
        selected_unit = selUnit or CAB_JSON_NULL,
        unit_state = unitState or CAB_JSON_NULL,
        ui_path_seq = s_UiPathSeq,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：formatRawReturnValues(ok, r1, r2, r3, r4)
-- 做什么：将 pcall 的多返回值安全转换为可 JSON 序列化的描述对象。
-- 为什么：GeneratePath 等引擎绑定可能返回 boolean、number、Plot userdata 或多值，
--         直接序列化 userdata 会丢失坐标，需要显式展开 Plot 坐标与值类型。
-- 输出：结果描述 table。
-- -----------------------------------------------------------------------------
local function formatSingleReturn(val)
    if val == nil then
        return CAB_JSON_NULL
    end
    local tv = type(val)
    if tv == "boolean" or tv == "number" or tv == "string" then
        return val
    end
    if tv == "table" or tv == "userdata" then
        local okX, px = safeCall(val, "GetX")
        local okY, py = safeCall(val, "GetY")
        if okX and okY and type(px) == "number" and type(py) == "number" then
            return { _kind = "Plot", x = px, y = py }
        end
        return tostring(val)
    end
    return tostring(val)
end

local function formatRawReturnValues(ok, r1, r2, r3, r4)
    if not ok then
        return { ok = false, error = tostring(r1) }
    end
    local vals = {}
    local types = {}
    local raw = { r1, r2, r3, r4 }
    local lastNonNil = 0
    for i = 1, 4 do
        if raw[i] ~= nil then
            lastNonNil = i
        end
    end
    for i = 1, lastNonNil do
        vals[i] = formatSingleReturn(raw[i])
        types[i] = type(raw[i])
    end
    return {
        ok = true,
        return_count = lastNonNil,
        return_types = types,
        return_values = vals,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：readPathEndTurnPlotInfo(pUnit, activeTeam, originX, originY, targetX, targetY)
-- 做什么：安全读取 pUnit:GetPathEndTurnPlot() 并附带与起点/目标的六边形距离与可见性。
-- 为什么：用于核验 GeneratePath 后 GetPathEndTurnPlot 是否返回首回合终点或空值。
-- 输出：结果 table。
-- -----------------------------------------------------------------------------
local function readPathEndTurnPlotInfo(pUnit, activeTeam, originX, originY, targetX, targetY)
    local ok, pEnd = safeCall(pUnit, "GetPathEndTurnPlot")
    if not ok then
        return { ok = false, error = tostring(pEnd) }
    end
    if pEnd == nil then
        return { ok = true, plot = CAB_JSON_NULL }
    end
    local ex, ey = pEnd:GetX(), pEnd:GetY()
    local okRev, isRev = safeCall(pEnd, "IsRevealed", activeTeam, false)
    local okVis, isVis = safeCall(pEnd, "IsVisible", activeTeam, false)
    local distOrigin = (Map and Map.PlotDistance) and Map.PlotDistance(originX, originY, ex, ey) or -1
    local distTarget = (Map and Map.PlotDistance) and Map.PlotDistance(targetX, targetY, ex, ey) or -1
    return {
        ok = true,
        plot = {
            x = ex,
            y = ey,
            is_revealed = (okRev and isRev == true) or false,
            is_visible = (okVis and isVis == true) or false,
            dist_from_origin = distOrigin,
            dist_from_target = distTarget,
        },
    }
end

-- -----------------------------------------------------------------------------
-- 函数：M4P1_Probe.OnUIPathFinderUpdate(data)
-- 做什么：监听 Events.UIPathFinderUpdate，完整记录原版 UI 渲染的逐格路径与回合数。
-- 为什么：提供与游戏界面完全一致的黄金对照基线（首步、首回合终点、航点、ETA）。
-- 输入：data（引擎推送的 [{x, y, turn}, ...] 节点表）。
-- -----------------------------------------------------------------------------
function M4P1_Probe.OnUIPathFinderUpdate(data)
    if type(data) ~= "table" then
        return
    end
    local nodes = {}
    for idx, node in ipairs(data) do
        if type(node) == "table" and node.x ~= nil and node.y ~= nil then
            table.insert(nodes, {
                index = idx,
                x = tonumber(node.x),
                y = tonumber(node.y),
                turn = tonumber(node.turn),
            })
        end
    end
    if #nodes == 0 then
        return
    end

    local selInfo = nil
    if UI and UI.GetHeadSelectedUnit then
        local okSel, su = pcall(UI.GetHeadSelectedUnit)
        if okSel and su ~= nil then
            selInfo = {
                unit_id = su:GetID(),
                owner = su:GetOwner(),
                unit_type = resolveRowType(GameInfo and GameInfo.Units, su:GetUnitType()),
                x = su:GetX(),
                y = su:GetY(),
                moves = su:GetMoves(),
                max_moves = su:MaxMoves(),
            }
        end
    end

    local origin = nodes[1]
    local destination = nodes[#nodes]
    local firstStep = nil
    if selInfo ~= nil then
        for _, n in ipairs(nodes) do
            if n.x ~= selInfo.x or n.y ~= selInfo.y then
                firstStep = n
                break
            end
        end
    elseif #nodes >= 2 then
        firstStep = nodes[2]
    else
        firstStep = nodes[1]
    end

    local turn1End = nil
    for _, n in ipairs(nodes) do
        if n.turn == 1 then
            turn1End = n
        end
    end

    s_UiPathSeq = s_UiPathSeq + 1
    local rec = {
        seq = s_UiPathSeq,
        turn = Game and Game.GetGameTurn and Game.GetGameTurn() or -1,
        tick = s_Ticks,
        selected_unit = selInfo or CAB_JSON_NULL,
        node_count = #nodes,
        origin = origin,
        next_step = firstStep or CAB_JSON_NULL,
        turn1_end = turn1End or CAB_JSON_NULL,
        destination = destination,
        eta_turns = destination and destination.turn or CAB_JSON_NULL,
        nodes = nodes,
    }

    table.insert(s_UiPathBuffer, rec)
    while #s_UiPathBuffer > MAX_UI_PATH_BUFFER do
        table.remove(s_UiPathBuffer, 1)
    end

    if Controls and Controls.M4P1StatusLabel then
        local destStr = string.format("(%d,%d) T=%s", destination.x, destination.y, tostring(destination.turn))
        Controls.M4P1StatusLabel:SetText(string.format("M4-P1 Probe #%d -> %s", s_UiPathSeq, destStr))
    end
end

-- -----------------------------------------------------------------------------
-- RPC 处理器 1：handlePing(params)
-- 做什么：返回当前游戏基础状态、地图尺寸/卷绕元数据及 UI 路径捕获计数。
-- -----------------------------------------------------------------------------
local function handlePing()
    local activePlayerId = Game.GetActivePlayer()
    local pPlayer = Players[activePlayerId]
    local activeTeam = Game.GetActiveTeam()
    local mapW, mapH = Map.GetGridSize()
    local snap = captureSelectionAndUnitState(nil)
    return {
        ok = true,
        turn = Game.GetGameTurn(),
        active_player = activePlayerId,
        active_team = activeTeam,
        is_turn_active = pPlayer ~= nil and pPlayer:IsTurnActive() or false,
        move_denominator = getMoveDenominator(),
        map_width = mapW,
        map_height = mapH,
        is_wrap_x = Map.IsWrapX(),
        is_wrap_y = Map.IsWrapY(),
        ticks = s_Ticks,
        selected_unit = snap.selected_unit,
        ui_path_seq = s_UiPathSeq,
        ui_path_buffered = #s_UiPathBuffer,
    }
end

-- -----------------------------------------------------------------------------
-- RPC 处理器 2：handleListUnits(params)
-- 做什么：列出当前活动玩家全部存活单位及当前选中/命令队列状态。
-- -----------------------------------------------------------------------------
local function handleListUnits()
    local activePlayerId = Game.GetActivePlayer()
    local pPlayer = Players[activePlayerId]
    if pPlayer == nil then
        return { ok = false, error = "Active player is nil" }
    end
    local selId = -1
    if UI and UI.GetHeadSelectedUnit then
        local okSel, su = pcall(UI.GetHeadSelectedUnit)
        if okSel and su ~= nil then
            selId = su:GetID()
        end
    end
    local denom = getMoveDenominator()
    local out = {}
    for pUnit in pPlayer:Units() do
        if pUnit ~= nil and not pUnit:IsDead() and not pUnit:IsDelayedDeath() then
            local pPlot = pUnit:GetPlot()
            local okAct, act = safeCall(pUnit, "GetActivityType")
            local okQ, qLen = safeCall(pUnit, "GetLengthMissionQueue")
            local okEmb, isEmb = safeCall(pUnit, "IsEmbarked")
            table.insert(out, {
                unit_id = pUnit:GetID(),
                unit_type = resolveRowType(GameInfo and GameInfo.Units, pUnit:GetUnitType()),
                x = pUnit:GetX(),
                y = pUnit:GetY(),
                moves = pUnit:GetMoves(),
                max_moves = pUnit:MaxMoves(),
                moves_left_pts = pUnit:GetMoves() / denom,
                max_moves_pts = pUnit:MaxMoves() / denom,
                domain = pUnit:GetDomainType(),
                is_embarked = (okEmb and isEmb == true) or false,
                is_selected = (pUnit:GetID() == selId),
                activity_type = okAct and act or nil,
                mission_queue_len = okQ and qLen or nil,
                plot_terrain = pPlot and resolveRowType(GameInfo and GameInfo.Terrains, pPlot:GetTerrainType()) or nil,
                plot_route = pPlot and resolveRowType(GameInfo and GameInfo.Routes, pPlot:GetRouteType()) or nil,
            })
        end
    end
    return {
        ok = true,
        turn = Game.GetGameTurn(),
        active_player = activePlayerId,
        move_denominator = denom,
        unit_count = #out,
        units = out,
    }
end

-- -----------------------------------------------------------------------------
-- RPC 处理器 3：handleInspectApiSurface(params)
-- 做什么：对 Unit / Plot / UI / Map 对象执行方法存在性与类型反射检查。
-- 为什么：确认 BNW Lua 沙箱中各寻路与移动力 API 的真实挂载对象，杜绝文档猜想。
-- -----------------------------------------------------------------------------
local function handleInspectApiSurface(params)
    local activePlayerId = Game.GetActivePlayer()
    local pPlayer = Players[activePlayerId]
    if pPlayer == nil then
        return { ok = false, error = "Active player is nil" }
    end
    local pUnit = nil
    if params and params.unit_id ~= nil then
        pUnit = pPlayer:GetUnitByID(tonumber(params.unit_id))
    end
    if pUnit == nil then
        for u in pPlayer:Units() do
            if u ~= nil and not u:IsDead() then
                pUnit = u
                break
            end
        end
    end
    local pPlot = pUnit and pUnit:GetPlot() or Map.GetPlot(0, 0)

    local function probeMembers(obj, names)
        local res = { __is_object = true }
        if obj == nil then
            return res
        end
        for _, name in ipairs(names) do
            local ok, v = pcall(function() return obj[name] end)
            res[name] = ok and type(v) or ("ERROR:" .. tostring(v))
        end
        return res
    end

    local unitMethods = {
        "GeneratePath", "GetPathEndTurnPlot", "MovementCost", "FlatMovementCost",
        "CanMoveInto", "CanMoveOrAttackInto", "CanStartMission", "CanEmbarkOnto",
        "CanDisembarkOnto", "IgnoreTerrainCost", "IsRoughTerrainEndsTurn",
        "GetActivityType", "GetLengthMissionQueue", "GetMoves", "MaxMoves",
        "GetLastPath", "GetPathFirstPlot", "GetPathLastPlot", "TurnsToReachTarget",
    }
    local plotMethods = {
        "MovementCost", "GetMovementCost", "IsRevealed", "IsVisible",
        "GetRevealedOwner", "GetRevealedRouteType", "GetRevealedImprovementType",
        "IsRoutePillaged", "IsWOfRiver", "IsNWOfRiver", "IsNEOfRiver",
        "IsRiverCrossing", "IsRiverCrossingToPlot", "IsRoughGround", "IsHills",
        "IsMountain", "IsWater", "IsImpassable",
    }
    local uiMethods = {
        "SendPathfinderUpdate", "GetHeadSelectedUnit", "GetInterfaceMode",
        "SelectUnit", "GetMouseOverHex",
    }
    local mapMethods = {
        "GetPlot", "PlotDistance", "PlotDirection", "IsWrapX", "IsWrapY",
        "GetGridSize", "GetPlotXY",
    }

    return {
        ok = true,
        sample_unit_id = pUnit and pUnit:GetID() or CAB_JSON_NULL,
        unit_api = probeMembers(pUnit, unitMethods),
        plot_api = probeMembers(pPlot, plotMethods),
        ui_api = probeMembers(UI, uiMethods),
        map_api = probeMembers(Map, mapMethods),
        events_ui_pathfinder_update = (Events and type(Events.UIPathFinderUpdate)) or "nil",
    }
end

-- -----------------------------------------------------------------------------
-- 辅助函数：probeAdjacentMovementCosts(pUnit, pOriginPlot, activeTeam)
-- 做什么：测试起点周围 6 个相邻格的 Plot:MovementCost（及可能存在的 Unit:MovementCost）
--         签名变体，返回原始移动消耗与地形/河流/道路上下文。
-- 为什么：实证核验 MovementCost 的参数顺序、返回值口径（分母 60）与跨河/道路/丘陵表现。
-- -----------------------------------------------------------------------------
local function probeAdjacentMovementCosts(pUnit, pOriginPlot, activeTeam)
    local results = {}
    if pUnit == nil or pOriginPlot == nil or Map == nil or Map.PlotDirection == nil then
        return results
    end
    local ox, oy = pOriginPlot:GetX(), pOriginPlot:GetY()
    local movesLeft = pUnit:GetMoves()
    local maxMoves = pUnit:MaxMoves()
    local denom = getMoveDenominator()

    for dir = 0, 5 do
        local pAdj = Map.PlotDirection(ox, oy, dir)
        if pAdj ~= nil then
            local calls = {}
            -- 常见 BNW 签名：pToPlot:MovementCost(pUnit, pFromPlot, iMovesRemaining, iMaxMoves)
            local ok4, r1, r2 = safeCall(pAdj, "MovementCost", pUnit, pOriginPlot, movesLeft, maxMoves)
            calls["toPlot_4arg_unit_from_rem_max"] = formatRawReturnValues(ok4, r1, r2)

            -- 2 参简写：pToPlot:MovementCost(pUnit, pOriginPlot)
            local ok2, a1, a2 = safeCall(pAdj, "MovementCost", pUnit, pOriginPlot)
            calls["toPlot_2arg_unit_from"] = formatRawReturnValues(ok2, a1, a2)

            -- 反向验证：pFromPlot:MovementCost(pUnit, pToPlot, movesLeft, maxMoves)
            local okRev4, b1, b2 = safeCall(pOriginPlot, "MovementCost", pUnit, pAdj, movesLeft, maxMoves)
            calls["fromPlot_4arg_unit_to_rem_max"] = formatRawReturnValues(okRev4, b1, b2)

            -- 满移动力假设：pToPlot:MovementCost(pUnit, pOriginPlot, maxMoves, maxMoves)
            local okFull, c1, c2 = safeCall(pAdj, "MovementCost", pUnit, pOriginPlot, maxMoves, maxMoves)
            calls["toPlot_4arg_full_moves"] = formatRawReturnValues(okFull, c1, c2)

            -- 若 Unit 对象上也存在 MovementCost，一并探测
            if type(pUnit["MovementCost"]) == "function" then
                local okU, u1, u2 = safeCall(pUnit, "MovementCost", pOriginPlot, pAdj, movesLeft, maxMoves)
                calls["unit_4arg_from_to_rem_max"] = formatRawReturnValues(okU, u1, u2)
            end

            local okCross, isCross = safeCall(pOriginPlot, "IsRiverCrossingToPlot", pAdj)
            table.insert(results, {
                dir = dir,
                x = pAdj:GetX(),
                y = pAdj:GetY(),
                is_river_crossing = (okCross and isCross == true) or false,
                plot = summarizePlot(pAdj, activeTeam),
                move_denominator = denom,
                movement_cost_calls = calls,
            })
        end
    end
    return results
end

-- -----------------------------------------------------------------------------
-- RPC 处理器 4：handleProbeUnitPath(params)
-- 做什么：按调用方指定的隔离模式（默认仅调用安全 Plot 签名，跳过已知高危调用）
--         逐项实测 GeneratePath / GetPathEndTurnPlot / MovementCost 与副作用。
--         每次调用 C++ 绑定前先写入 m4p1_last_call 取证键，确保即使发生原生 CTD
--         也能精确锁定触发崩溃的具体 API 与参数。
-- 输入：unit_id, target_x, target_y, mode("generate_plot" | "end_turn_only" | "movement_cost_only" | "generate_xy"),
--       flag_variants(可选，默认 {0})。
-- -----------------------------------------------------------------------------
local function handleProbeUnitPath(params)
    if type(params) ~= "table" then
        return { ok = false, error = "params must be a table" }
    end
    local activePlayerId = Game.GetActivePlayer()
    local activeTeam = Game.GetActiveTeam()
    local pPlayer = Players[activePlayerId]
    if pPlayer == nil then
        return { ok = false, error = "Active player is nil" }
    end

    local unitId = tonumber(params.unit_id)
    local targetX = tonumber(params.target_x)
    local targetY = tonumber(params.target_y)
    if unitId == nil or targetX == nil or targetY == nil then
        return { ok = false, error = "unit_id, target_x, target_y are required" }
    end

    local pUnit = pPlayer:GetUnitByID(unitId)
    if pUnit == nil or pUnit:IsDead() then
        return { ok = false, error = "Unit not found or dead: " .. tostring(unitId) }
    end
    local pOriginPlot = pUnit:GetPlot()
    local pTargetPlot = Map.GetPlot(targetX, targetY)
    if pOriginPlot == nil or pTargetPlot == nil then
        return { ok = false, error = "Origin or target plot is nil" }
    end

    local mode = tostring(params.mode or "generate_plot")
    local ox, oy = pOriginPlot:GetX(), pOriginPlot:GetY()
    local beforeSnap = captureSelectionAndUnitState(pUnit)

    local flagVariants = params.flag_variants
    if type(flagVariants) ~= "table" or #flagVariants == 0 then
        flagVariants = { 0 }
    end

    local generatePathTrials = {}
    local adjacentCosts = {}

    if mode == "end_turn_only" then
        writeChunked("m4p1_last_call", string.format("GetPathEndTurnPlot unit=%d", unitId))
        table.insert(generatePathTrials, {
            variant = "end_turn_only_no_generate",
            args = {},
            result = { ok = true, skipped_generate = true },
            end_turn_plot = readPathEndTurnPlotInfo(pUnit, activeTeam, ox, oy, targetX, targetY),
        })
    elseif mode == "generate_plot" then
        for _, fl in ipairs(flagVariants) do
            local fNum = tonumber(fl)
            if fNum ~= nil then
                writeChunked("m4p1_last_call", string.format("GeneratePath(pPlot, %d) unit=%d target=(%d,%d)", fNum, unitId, targetX, targetY))
                local ok, r1, r2, r3, r4 = safeCall(pUnit, "GeneratePath", pTargetPlot, fNum)
                writeChunked("m4p1_last_call", "AFTER GeneratePath(pPlot)")
                table.insert(generatePathTrials, {
                    variant = "plot_flags_" .. tostring(fNum),
                    args = { "Plot(" .. targetX .. "," .. targetY .. ")", fNum },
                    result = formatRawReturnValues(ok, r1, r2, r3, r4),
                    end_turn_plot = readPathEndTurnPlotInfo(pUnit, activeTeam, ox, oy, targetX, targetY),
                })
            end
        end
    elseif mode == "generate_xy" then
        writeChunked("m4p1_last_call", string.format("GeneratePath(%d, %d, 0) unit=%d", targetX, targetY, unitId))
        local ok, r1, r2, r3, r4 = safeCall(pUnit, "GeneratePath", targetX, targetY, 0)
        writeChunked("m4p1_last_call", "AFTER GeneratePath(x,y)")
        table.insert(generatePathTrials, {
            variant = "xy_flags_0",
            args = { targetX, targetY, 0 },
            result = formatRawReturnValues(ok, r1, r2, r3, r4),
            end_turn_plot = readPathEndTurnPlotInfo(pUnit, activeTeam, ox, oy, targetX, targetY),
        })
    elseif mode == "movement_cost_only" then
        writeChunked("m4p1_last_call", string.format("Plot:MovementCost unit=%d target=(%d,%d)", unitId, targetX, targetY))
        adjacentCosts = probeAdjacentMovementCosts(pUnit, pOriginPlot, activeTeam)
        writeChunked("m4p1_last_call", "AFTER Plot:MovementCost")
    end

    local afterSnap = captureSelectionAndUnitState(pUnit)

    -- 比对前后状态，检查是否产生副作用
    local beforeSelId = (type(beforeSnap.selected_unit) == "table") and beforeSnap.selected_unit.unit_id or -1
    local afterSelId = (type(afterSnap.selected_unit) == "table") and afterSnap.selected_unit.unit_id or -1
    local sideEffects = {
        selection_changed = (beforeSelId ~= afterSelId),
        unit_pos_changed = (beforeSnap.unit_state.x ~= afterSnap.unit_state.x)
            or (beforeSnap.unit_state.y ~= afterSnap.unit_state.y),
        unit_moves_changed = (beforeSnap.unit_state.moves ~= afterSnap.unit_state.moves),
        activity_changed = (beforeSnap.unit_state.activity_type ~= afterSnap.unit_state.activity_type),
        mission_queue_changed = (beforeSnap.unit_state.mission_queue_len ~= afterSnap.unit_state.mission_queue_len),
        ui_path_event_fired = (beforeSnap.ui_path_seq ~= afterSnap.ui_path_seq),
    }
    sideEffects.any_unexpected_side_effect = sideEffects.selection_changed
        or sideEffects.unit_pos_changed
        or sideEffects.unit_moves_changed
        or sideEffects.activity_changed
        or sideEffects.mission_queue_changed
        or sideEffects.ui_path_event_fired

    return {
        ok = true,
        mode = mode,
        turn = Game.GetGameTurn(),
        move_denominator = getMoveDenominator(),
        unit = {
            unit_id = pUnit:GetID(),
            unit_type = resolveRowType(GameInfo and GameInfo.Units, pUnit:GetUnitType()),
            x = ox,
            y = oy,
            moves = pUnit:GetMoves(),
            max_moves = pUnit:MaxMoves(),
            domain = pUnit:GetDomainType(),
            is_embarked = select(2, safeCall(pUnit, "IsEmbarked")) == true,
            flat_movement_cost = select(2, safeCall(pUnit, "FlatMovementCost")) == true,
            ignore_terrain_cost = select(2, safeCall(pUnit, "IgnoreTerrainCost")) == true,
        },
        origin_plot = summarizePlot(pOriginPlot, activeTeam),
        target_plot = summarizePlot(pTargetPlot, activeTeam),
        hex_distance = Map.PlotDistance(ox, oy, targetX, targetY),
        before_state = beforeSnap,
        after_state = afterSnap,
        side_effects = sideEffects,
        generate_path_trials = generatePathTrials,
        adjacent_movement_costs = adjacentCosts,
    }
end

-- -----------------------------------------------------------------------------
-- RPC 处理器 5：handleProbeMultiUnitCache(params)
-- 做什么：对多组 (unit_id, target_x, target_y) 连续交错调用 GeneratePath，
--         然后不重新寻路直接回查各单位的 GetPathEndTurnPlot，检验缓存是否串扰、
--         选区与已有命令队列是否完好。
-- -----------------------------------------------------------------------------
local function handleProbeMultiUnitCache(params)
    if type(params) ~= "table" or type(params.queries) ~= "table" or #params.queries < 1 then
        return { ok = false, error = "queries list (>=1) is required" }
    end
    local activePlayerId = Game.GetActivePlayer()
    local activeTeam = Game.GetActiveTeam()
    local pPlayer = Players[activePlayerId]
    if pPlayer == nil then
        return { ok = false, error = "Active player is nil" }
    end

    local argMode = tostring(params.arg_mode or "plot")
    local preGlobal = captureSelectionAndUnitState(nil)
    local involvedUnits = {}
    local involvedOrder = {}
    local preUnitStates = {}

    for _, q in ipairs(params.queries) do
        local uid = tonumber(q.unit_id)
        if uid ~= nil and involvedUnits[uid] == nil then
            local u = pPlayer:GetUnitByID(uid)
            if u ~= nil and not u:IsDead() then
                involvedUnits[uid] = u
                table.insert(involvedOrder, uid)
                preUnitStates[tostring(uid)] = captureSelectionAndUnitState(u).unit_state
            end
        end
    end

    local sequenceLogs = {}
    for idx, q in ipairs(params.queries) do
        local uid = tonumber(q.unit_id)
        local tx = tonumber(q.target_x)
        local ty = tonumber(q.target_y)
        local fl = tonumber(q.flags) or 0
        local u = uid and involvedUnits[uid] or nil
        local pTarget = (tx and ty) and Map.GetPlot(tx, ty) or nil
        if u == nil or pTarget == nil then
            table.insert(sequenceLogs, {
                step = idx,
                unit_id = uid or -1,
                ok = false,
                error = "invalid unit or target plot",
            })
        else
            local ox, oy = u:GetX(), u:GetY()
            local ok, r1, r2, r3, r4
            if argMode == "xy" then
                ok, r1, r2, r3, r4 = safeCall(u, "GeneratePath", tx, ty, fl)
            else
                ok, r1, r2, r3, r4 = safeCall(u, "GeneratePath", pTarget, fl)
            end
            table.insert(sequenceLogs, {
                step = idx,
                unit_id = uid,
                target = { x = tx, y = ty },
                flags = fl,
                arg_mode = argMode,
                generate_result = formatRawReturnValues(ok, r1, r2, r3, r4),
                immediate_end_turn_plot = readPathEndTurnPlotInfo(u, activeTeam, ox, oy, tx, ty),
            })
        end
    end

    -- 不重新调用 GeneratePath，直接回查每个参与单位的 GetPathEndTurnPlot
    local postCacheRecall = {}
    local postUnitStates = {}
    for _, uid in ipairs(involvedOrder) do
        local u = involvedUnits[uid]
        local ox, oy = u:GetX(), u:GetY()
        postCacheRecall[tostring(uid)] = readPathEndTurnPlotInfo(u, activeTeam, ox, oy, ox, oy)
        postUnitStates[tostring(uid)] = captureSelectionAndUnitState(u).unit_state
    end
    local postGlobal = captureSelectionAndUnitState(nil)

    return {
        ok = true,
        turn = Game.GetGameTurn(),
        arg_mode = argMode,
        pre_global = preGlobal,
        post_global = postGlobal,
        pre_unit_states = preUnitStates,
        post_unit_states = postUnitStates,
        sequence_logs = sequenceLogs,
        post_cache_recall = postCacheRecall,
    }
end

-- -----------------------------------------------------------------------------
-- RPC 处理器 6：handleGetUiPathLog / handleClearUiPathLog
-- 做什么：读取或清空 Events.UIPathFinderUpdate 捕获缓冲。
-- -----------------------------------------------------------------------------
local function handleGetUiPathLog(params)
    local sinceSeq = (type(params) == "table" and tonumber(params.since_seq)) or 0
    local filterUnitId = type(params) == "table" and tonumber(params.unit_id) or nil
    local filterTx = type(params) == "table" and tonumber(params.target_x) or nil
    local filterTy = type(params) == "table" and tonumber(params.target_y) or nil

    local matched = {}
    for _, rec in ipairs(s_UiPathBuffer) do
        local keep = (rec.seq > sinceSeq)
        if keep and filterUnitId ~= nil then
            local suid = (type(rec.selected_unit) == "table") and rec.selected_unit.unit_id or -1
            if suid ~= filterUnitId then
                keep = false
            end
        end
        if keep and filterTx ~= nil and filterTy ~= nil then
            if rec.destination == nil or rec.destination.x ~= filterTx or rec.destination.y ~= filterTy then
                keep = false
            end
        end
        if keep then
            table.insert(matched, rec)
        end
    end
    return {
        ok = true,
        latest_seq = s_UiPathSeq,
        buffered_count = #s_UiPathBuffer,
        matched_count = #matched,
        events = matched,
    }
end

local function handleClearUiPathLog()
    local cleared = #s_UiPathBuffer
    s_UiPathBuffer = {}
    return {
        ok = true,
        cleared_count = cleared,
        latest_seq = s_UiPathSeq,
    }
end

-- -----------------------------------------------------------------------------
-- RPC 处理器 7：handleProbeFogPairSnapshot(params)
-- 做什么：采集迷雾配对实验快照——同时导出“纯玩家可见视野指纹”与“原生寻路返回值”，
--         供外部 Python 脚本对基线/隐藏敌军两份快照做严格全字段 diff。
-- 为什么：落实 Fog-Safe Path Guard 红线，客观验证原生寻路是否受迷雾中隐藏敌军影响。
-- -----------------------------------------------------------------------------
local function handleProbeFogPairSnapshot(params)
    if type(params) ~= "table" or params.unit_id == nil or type(params.targets) ~= "table" then
        return { ok = false, error = "unit_id and targets[] are required" }
    end
    local activePlayerId = Game.GetActivePlayer()
    local activeTeam = Game.GetActiveTeam()
    local pPlayer = Players[activePlayerId]
    if pPlayer == nil then
        return { ok = false, error = "Active player is nil" }
    end

    local unitId = tonumber(params.unit_id)
    local pUnit = pPlayer:GetUnitByID(unitId)
    if pUnit == nil or pUnit:IsDead() then
        return { ok = false, error = "Unit not found or dead: " .. tostring(unitId) }
    end
    local pOriginPlot = pUnit:GetPlot()
    local ox, oy = pOriginPlot:GetX(), pOriginPlot:GetY()
    local scanRadius = tonumber(params.scan_radius) or 6
    local flags = tonumber(params.flags) or 0
    local argMode = tostring(params.arg_mode or "plot")

    -- 1) 构建纯玩家可见视野指纹（仅扫描起点周边与目标周边，确保迷雾内不读取实时隐藏单位）
    local mapW, mapH = Map.GetGridSize()
    local visibleTiles = {}
    for y = 0, mapH - 1 do
        for x = 0, mapW - 1 do
            local near = (Map.PlotDistance(ox, oy, x, y) <= scanRadius)
            if not near then
                for _, t in ipairs(params.targets) do
                    local tx, ty = tonumber(t.target_x), tonumber(t.target_y)
                    if tx and ty and Map.PlotDistance(tx, ty, x, y) <= 2 then
                        near = true
                        break
                    end
                end
            end
            if near then
                local p = Map.GetPlot(x, y)
                if p ~= nil then
                    local okRev, isRev = safeCall(p, "IsRevealed", activeTeam, false)
                    local okVis, isVis = safeCall(p, "IsVisible", activeTeam, false)
                    local rev = (okRev and isRev == true) or false
                    local vis = (okVis and isVis == true) or false
                    local tileRec = {
                        x = x,
                        y = y,
                        is_revealed = rev,
                        is_visible = vis,
                    }
                    if rev then
                        tileRec.terrain = resolveRowType(GameInfo and GameInfo.Terrains, p:GetTerrainType())
                        tileRec.feature = resolveRowType(GameInfo and GameInfo.Features, p:GetFeatureType())
                        tileRec.plot_type = p:GetPlotType()
                        local okRO, revOwn = safeCall(p, "GetRevealedOwner", activeTeam, false)
                        tileRec.revealed_owner = (not vis and okRO) and revOwn or p:GetOwner()
                        local okRR, revRoute = safeCall(p, "GetRevealedRouteType", activeTeam, false)
                        local rId = (not vis and okRR) and revRoute or p:GetRouteType()
                        tileRec.revealed_route = (type(rId) == "number" and rId >= 0)
                            and resolveRowType(GameInfo and GameInfo.Routes, rId) or CAB_JSON_NULL
                    end
                    -- 仅在实时可见格采集单位信息，严守玩家可见口径
                    if vis then
                        local visUnits = {}
                        local numU = p:GetNumUnits()
                        for i = 0, numU - 1 do
                            local u = p:GetUnit(i)
                            if u ~= nil then
                                table.insert(visUnits, {
                                    owner = u:GetOwner(),
                                    unit_type = resolveRowType(GameInfo and GameInfo.Units, u:GetUnitType()),
                                    domain = u:GetDomainType(),
                                })
                            end
                        end
                        tileRec.visible_units = visUnits
                    end
                    table.insert(visibleTiles, tileRec)
                end
            end
        end
    end

    -- 2) 逐目标匹配最新 UIPathFinderUpdate（可选执行 GeneratePath，默认 skip_generate 避免未验证前触发 CTD）
    local skipGenerate = (params.skip_generate == true)
    local targetProbes = {}
    for _, t in ipairs(params.targets) do
        local tx, ty = tonumber(t.target_x), tonumber(t.target_y)
        local pTarget = (tx and ty) and Map.GetPlot(tx, ty) or nil
        if pTarget ~= nil then
            local genRes = { ok = true, skipped = true }
            local endInfo = { ok = true, skipped = true }
            if not skipGenerate then
                writeChunked("m4p1_last_call", string.format("FogPair GeneratePath unit=%d target=(%d,%d)", unitId, tx, ty))
                local ok, r1, r2, r3, r4
                if argMode == "xy" then
                    ok, r1, r2, r3, r4 = safeCall(pUnit, "GeneratePath", tx, ty, flags)
                else
                    ok, r1, r2, r3, r4 = safeCall(pUnit, "GeneratePath", pTarget, flags)
                end
                genRes = formatRawReturnValues(ok, r1, r2, r3, r4)
                endInfo = readPathEndTurnPlotInfo(pUnit, activeTeam, ox, oy, tx, ty)
            end

            -- 查找最近一条同单位同目标的 UI 路径事件（若有）
            local latestUi = nil
            for i = #s_UiPathBuffer, 1, -1 do
                local ev = s_UiPathBuffer[i]
                local suid = (type(ev.selected_unit) == "table") and ev.selected_unit.unit_id or -1
                if suid == unitId and ev.destination and ev.destination.x == tx and ev.destination.y == ty then
                    latestUi = ev
                    break
                end
            end

            table.insert(targetProbes, {
                label = t.label or "",
                target_x = tx,
                target_y = ty,
                arg_mode = argMode,
                flags = flags,
                generate_result = genRes,
                end_turn_plot = endInfo,
                latest_ui_path = latestUi or CAB_JSON_NULL,
            })
        end
    end

    return {
        ok = true,
        turn = Game.GetGameTurn(),
        active_player = activePlayerId,
        active_team = activeTeam,
        unit = {
            unit_id = pUnit:GetID(),
            unit_type = resolveRowType(GameInfo and GameInfo.Units, pUnit:GetUnitType()),
            x = ox,
            y = oy,
            moves = pUnit:GetMoves(),
            max_moves = pUnit:MaxMoves(),
        },
        player_visible_fingerprint = visibleTiles,
        adjacent_movement_costs = {},
        target_probes = targetProbes,
    }
end

-- -----------------------------------------------------------------------------
-- 请求分发器与生命周期钩子
-- -----------------------------------------------------------------------------
local HANDLERS = {
    ping = handlePing,
    list_units = handleListUnits,
    inspect_api_surface = handleInspectApiSurface,
    probe_unit_path = handleProbeUnitPath,
    probe_multi_unit_cache = handleProbeMultiUnitCache,
    get_ui_path_log = handleGetUiPathLog,
    clear_ui_path_log = handleClearUiPathLog,
    probe_fog_pair_snapshot = handleProbeFogPairSnapshot,
}

-- -----------------------------------------------------------------------------
-- 函数：M4P1_Probe.Initialize()
-- 做什么：打开探针数据库、清零本局状态并写入初始心跳。
-- 输出：boolean（数据库是否打开成功）。
-- -----------------------------------------------------------------------------
function M4P1_Probe.Initialize()
    local db = openDb()
    if db == nil then
        return false
    end
    s_Ticks = 0
    s_LastReqId = 0
    s_SessionId = ""
    s_UiPathSeq = 0
    s_UiPathBuffer = {}
    local hb = {
        status = "READY",
        turn = Game and Game.GetGameTurn and Game.GetGameTurn() or -1,
        ticks = 0,
        ui_path_seq = 0,
    }
    writeChunked("m4p1_hb", CAB_Json.Encode(hb))
    return true
end

-- -----------------------------------------------------------------------------
-- 函数：M4P1_Probe.OnFrameUpdate(deltaTime)
-- 做什么：每帧更新心跳并检查 m4p1_req_id 是否有待处理探针 RPC，执行后写回结果。
-- 为什么：以最小开销维持外部 Python 脚本与游戏内 Lua 沙箱的同步请求-响应通道。
-- -----------------------------------------------------------------------------
function M4P1_Probe.OnFrameUpdate(deltaTime)
    s_Ticks = s_Ticks + 1
    if s_Ticks % 30 == 0 then
        local hb = {
            status = "ALIVE",
            turn = Game and Game.GetGameTurn and Game.GetGameTurn() or -1,
            ticks = s_Ticks,
            ui_path_seq = s_UiPathSeq,
            ui_path_buffered = #s_UiPathBuffer,
        }
        writeChunked("m4p1_hb", CAB_Json.Encode(hb))
    end

    local rawReqId = readChunked("m4p1_req_id")
    local reqId = tonumber(rawReqId)
    if reqId == nil or reqId <= 0 then
        return
    end
    local sessionId = tostring(readChunked("m4p1_session_id") or "")
    if sessionId == s_SessionId and reqId == s_LastReqId then
        return
    end

    s_SessionId = sessionId
    s_LastReqId = reqId

    local rawReq = readChunked("m4p1_request")
    local reqObj, decodeErr = CAB_Json.Decode(rawReq or "")
    local respObj = nil
    if reqObj == nil or type(reqObj) ~= "table" then
        respObj = { ok = false, error = "JSON decode failed: " .. tostring(decodeErr) }
    else
        local method = tostring(reqObj.method or "")
        local handler = HANDLERS[method]
        if handler == nil then
            respObj = { ok = false, error = "Unknown probe method: " .. method }
        else
            local ok, res = pcall(handler, reqObj.params or {})
            if ok and type(res) == "table" then
                respObj = res
            else
                respObj = { ok = false, error = "Handler error: " .. tostring(res) }
            end
        end
    end

    local okEnc, encoded = pcall(CAB_Json.Encode, respObj)
    if not okEnc then
        encoded = CAB_Json.Encode({ ok = false, error = "JSON encode failed: " .. tostring(encoded) })
    end
    writeChunked("m4p1_response", encoded)
    writeChunked("m4p1_resp_id", tostring(reqId))
end
