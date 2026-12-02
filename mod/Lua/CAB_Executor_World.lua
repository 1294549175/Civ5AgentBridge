-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_World.lua
-- 职责：CAB_TaskExecutor BNW 世界特色系统写执行域（横向拆分域 6/6，WP-E 实现）。
--       承载 4 项世界特色系统写执行入口及其对应的 4 类短延迟异步结算处理器：
--         1. ManageTradeUnit(activePlayerID, unitID, operation, params)
--            -> ESTABLISH_ROUTE / CHANGE_HOME_CITY
--         2. ManageEspionage(activePlayerID, operation, params)
--            -> MOVE_SPY / STAGE_COUP / STEAL_TECH / SHARE_INTRIGUE
--         3. ExecuteWorldCongressAction(activePlayerID, operation, params)
--            -> PROPOSE_ENACT / PROPOSE_REPEAL / VOTE / DIPLO_VOTE
--         4. ManageGreatWorks(activePlayerID, operation, params)
--            -> MOVE / SET_SWAPPABLE / SWAP
-- 依赖：由门面 CAB_TaskExecutor.lua 在 CAB_Executor_Core 之后装配加载。
-- 安全红线：
--   * E-01 活动回合写门控、E-02 前置校验失败零副作用、E-06 选区恢复与零跨调用缓存；
--   * 遵循原生 BNW v1.0.3.279 实机铁律：严禁索引全局环境表。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_World.lua must be loaded via CAB_TaskExecutor.lua facade")
end

local debugLog = Core.debugLog
local isInteger = Core.isInteger
local isUnitAlive = Core.isUnitAlive
local validateActivePlayerWriteGate = Core.validateActivePlayerWriteGate
local withTempUnitSelection = Core.withTempUnitSelection
local safeCallBool = Core.safeCallBool
local resolveGameInfoEntry = Core.resolveGameInfoEntry
local isGameOptionEnabled = Core.isGameOptionEnabled

-- -----------------------------------------------------------------------------
-- 第 1 节：内部只读解析与安全辅助（全部 local）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：getWorldSettleTimings()
-- 做什么：实时读取世界特色系统短延迟异步结算窗口与硬超时配置。
-- 为什么：避免模块顶层缓存 CAB_Config，兼容测试动态覆盖。
-- 输入：无。
-- 输出：(minWaitSec: number, maxTimeoutSec: number)。
-- -----------------------------------------------------------------------------
local function getWorldSettleTimings()
    local minWait = (type(CAB_Config) == "table" and tonumber(CAB_Config.PLOT_BUY_SETTLE_SEC)) or 0.10
    local maxTimeout = (type(CAB_Config) == "table" and tonumber(CAB_Config.MAX_SETTLE_TIMEOUT_SEC)) or 1.50
    return minWait, maxTimeout
end

-- -----------------------------------------------------------------------------
-- 函数：readBlockingTypeName(activePlayerID)
-- 做什么：只读获取当前玩家的回合阻塞枚举名。
-- 为什么：供异步结算回读验证 STEAL_TECH / LEAGUE_CALL_FOR_* 硬阻塞是否已解除。
-- 输入：activePlayerID（int）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function readBlockingTypeName(activePlayerID)
    local st = CAB_Collector.GetEndTurnStatus(activePlayerID)
    if type(st) == "table" and type(st.blocking_type_name) == "string" then
        return st.blocking_type_name
    end
    return "UNKNOWN"
end

-- -----------------------------------------------------------------------------
-- 函数：safeNumber(obj, methodName, defaultVal, ...)
-- 做什么：受保护地调用对象数值方法，失败或非数字时返回默认值。
-- 为什么：兼容不同时代状态与轻量测试桩。
-- 输入：obj、methodName、defaultVal、变长参数。
-- 输出：number。
-- -----------------------------------------------------------------------------
local function safeNumber(obj, methodName, defaultVal, ...)
    if obj == nil or type(obj[methodName]) ~= "function" then
        return defaultVal
    end
    local args = { ... }
    local ok, val = pcall(function()
        return obj[methodName](obj, unpack(args))
    end)
    if ok and type(val) == "number" then
        return val
    end
    return defaultVal
end

-- -----------------------------------------------------------------------------
-- 函数：isTradeUnitObj(pUnit)
-- 做什么：判定单位是否为存活的商队或货船。
-- 为什么：防止对普通战斗/平民单位误下发 MISSION_ESTABLISH_TRADE_ROUTE。
-- 输入：pUnit（Unit）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isTradeUnitObj(pUnit)
    if not isUnitAlive(pUnit) then
        return false
    end
    if pUnit.IsTrade ~= nil then
        return safeCallBool(pUnit, "IsTrade")
    end
    local uType = pUnit.GetUnitType ~= nil and pUnit:GetUnitType() or nil
    if uType ~= nil and GameInfo ~= nil and GameInfo.Units ~= nil then
        local row = GameInfo.Units[uType]
        if row ~= nil then
            return row.Type == "UNIT_CARAVAN" or row.Type == "UNIT_CARGO_SHIP" or row.Trade == true
        end
    end
    return false
end

-- -----------------------------------------------------------------------------
-- 函数：resolveTradeConnectionType(connSpec)
-- 做什么：将外部传入的商路连接类型（整数或语义名）解析为引擎 TradeConnectionTypes 值。
-- 为什么：同时支持数字枚举与 "INTERNATIONAL" / "FOOD" / "PRODUCTION" 别名。
-- 输入：connSpec（number | string | nil）。
-- 输出：number | nil。
-- -----------------------------------------------------------------------------
local function resolveTradeConnectionType(connSpec)
    if isInteger(connSpec) then
        return connSpec
    end
    if type(connSpec) ~= "string" or connSpec == "" then
        return nil
    end
    local upper = string.upper(connSpec)
    local intl = (TradeConnectionTypes and TradeConnectionTypes.TRADE_CONNECTION_INTERNATIONAL) or 0
    local food = (TradeConnectionTypes and TradeConnectionTypes.TRADE_CONNECTION_FOOD) or 1
    local prod = (TradeConnectionTypes and TradeConnectionTypes.TRADE_CONNECTION_PRODUCTION) or 2
    if upper == "INTERNATIONAL" or upper == "TRADE_CONNECTION_INTERNATIONAL" then
        return intl
    elseif upper == "FOOD" or upper == "TRADE_CONNECTION_FOOD" then
        return food
    elseif upper == "PRODUCTION" or upper == "TRADE_CONNECTION_PRODUCTION" then
        return prod
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：resolveGreatWorkClassId(classSpec)
-- 做什么：将巨作类别（整数 ID 或 WRITING/ART/ARTIFACT/MUSIC/GREAT_WORK_CLASS_*）解析为 ID。
-- 为什么：对齐 Network.SendSetSwappableGreatWork 的 workClassID 入参。
-- 输入：classSpec（number | string）。
-- 输出：(classId: number | nil, classType: string | nil)。
-- -----------------------------------------------------------------------------
local function resolveGreatWorkClassId(classSpec)
    local aliasCandidates = {
        WRITING = { "GREAT_WORK_LITERATURE", "GREAT_WORK_CLASS_WRITING" },
        LITERATURE = { "GREAT_WORK_LITERATURE", "GREAT_WORK_CLASS_WRITING" },
        GREAT_WORK_WRITING = { "GREAT_WORK_LITERATURE", "GREAT_WORK_CLASS_WRITING" },
        GREAT_WORK_LITERATURE = { "GREAT_WORK_LITERATURE", "GREAT_WORK_CLASS_WRITING" },
        ART = { "GREAT_WORK_ART", "GREAT_WORK_CLASS_ART" },
        GREAT_WORK_ART = { "GREAT_WORK_ART", "GREAT_WORK_CLASS_ART" },
        ARTIFACT = { "GREAT_WORK_ARTIFACT", "GREAT_WORK_CLASS_ARTIFACT" },
        GREAT_WORK_ARTIFACT = { "GREAT_WORK_ARTIFACT", "GREAT_WORK_CLASS_ARTIFACT" },
        MUSIC = { "GREAT_WORK_MUSIC", "GREAT_WORK_CLASS_MUSIC" },
        GREAT_WORK_MUSIC = { "GREAT_WORK_MUSIC", "GREAT_WORK_CLASS_MUSIC" },
    }
    if GameInfo ~= nil and GameInfo.GreatWorkClasses ~= nil then
        if type(classSpec) == "string" then
            local upper = string.upper(classSpec)
            local candidates = aliasCandidates[upper] or { upper }
            for _, cand in ipairs(candidates) do
                local cId, cType = resolveGameInfoEntry(GameInfo.GreatWorkClasses, cand)
                if isInteger(cId) then
                    return cId, tostring(cType or "")
                end
            end
        else
            local cId, cType = resolveGameInfoEntry(GameInfo.GreatWorkClasses, classSpec)
            if isInteger(cId) then
                return cId, tostring(cType or "")
            end
        end
    end
    if isInteger(classSpec) and classSpec >= 0 then
        return classSpec, tostring(classSpec)
    end
    return nil, nil
end

-- -----------------------------------------------------------------------------
-- 函数：resolveBuildingClassId(spec)
-- 做什么：将建筑类 ID、BUILDINGCLASS_* 或 BUILDING_* 统一解析为 BuildingClass ID。
-- 为什么：Network.SendMoveGreatWorks 需要 BuildingClass ID，支持多种调用方式。
-- 输入：spec（number | string）。
-- 输出：number | nil。
-- -----------------------------------------------------------------------------
local function resolveBuildingClassId(spec)
    if isInteger(spec) and spec >= 0 then
        return spec
    end
    if type(spec) ~= "string" or spec == "" or GameInfo == nil then
        return nil
    end
    local upper = string.upper(spec)
    if GameInfo.BuildingClasses ~= nil then
        local bcId = resolveGameInfoEntry(GameInfo.BuildingClasses, upper)
        if isInteger(bcId) then
            return bcId
        end
    end
    if GameInfo.Buildings ~= nil then
        local bId = resolveGameInfoEntry(GameInfo.Buildings, upper)
        local bRow = isInteger(bId) and GameInfo.Buildings[bId] or nil
        if bRow ~= nil and bRow.BuildingClass ~= nil and GameInfo.BuildingClasses ~= nil then
            local bcRow = GameInfo.BuildingClasses[bRow.BuildingClass]
            if bcRow ~= nil and isInteger(bcRow.ID) then
                return bcRow.ID
            end
        end
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：getSwappableWorkByClass(pPlayer, classType)
-- 做什么：按巨作类别读取玩家当前挂牌的巨作索引。
-- 为什么：供 SET_SWAPPABLE 与 SWAP 结算回读验证是否生效。
-- 输入：pPlayer（Player）、classType（string）。
-- 输出：number（-1 表示空）。
-- -----------------------------------------------------------------------------
local function getSwappableWorkByClass(pPlayer, classType)
    if pPlayer == nil then
        return -1
    end
    local upper = string.upper(tostring(classType or ""))
    if string.find(upper, "WRITING", 1, true) or string.find(upper, "LITERATURE", 1, true) then
        return safeNumber(pPlayer, "GetSwappableGreatWriting", -1)
    elseif string.find(upper, "ARTIFACT", 1, true) then
        return safeNumber(pPlayer, "GetSwappableGreatArtifact", -1)
    elseif string.find(upper, "ART", 1, true) then
        return safeNumber(pPlayer, "GetSwappableGreatArt", -1)
    elseif string.find(upper, "MUSIC", 1, true) then
        return safeNumber(pPlayer, "GetSwappableGreatMusic", -1)
    end
    return -1
end

-- -----------------------------------------------------------------------------
-- 第 2 节：4 项 WP-E 公开世界特色系统写执行接口（挂载至 CAB_Executor）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ManageTradeUnit(activePlayerID, unitID, operation, params)
-- 做什么：执行商队/货船的建立指定商路（ESTABLISH_ROUTE）或更换母城（CHANGE_HOME_CITY）。
-- 为什么：严格对齐 ChooseInternationalTradeRoutePopup.lua:374 与
--         ChooseTradeUnitNewHome.lua:167 的原生发包签名，并保护 UI 选区。
-- 输入：activePlayerID (int)、unitID (int)、operation (string)、params (table)。
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ManageTradeUnit(activePlayerID, unitID, operation, params)
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    if not isInteger(unitID) or unitID < 0 then
        return false, "Invalid unit_id", nil
    end
    if type(operation) ~= "string" or operation == "" then
        return false, "Missing or invalid trade unit operation", nil
    end
    local pUnit = pPlayer.GetUnitByID ~= nil and pPlayer:GetUnitByID(unitID) or nil
    if not isTradeUnitObj(pUnit) then
        return false, "Trade unit not found or not a valid trade unit: " .. tostring(unitID), nil
    end
    if Game == nil or Game.SelectionListGameNetMessage == nil then
        return false, "Game.SelectionListGameNetMessage is unavailable", nil
    end

    local p = type(params) == "table" and params or {}
    local normOp = string.upper(operation)
    local minWait, maxTimeout = getWorldSettleTimings()
    local pushMsg = (GameMessageTypes and GameMessageTypes.GAMEMESSAGE_PUSH_MISSION) or 2

    if normOp == "ESTABLISH_ROUTE" then
        local targetX = p.target_x ~= nil and p.target_x or p.x
        local targetY = p.target_y ~= nil and p.target_y or p.y
        if not isInteger(targetX) or not isInteger(targetY) then
            return false, "ESTABLISH_ROUTE requires integer target_x and target_y", nil
        end
        local pPlot = Map ~= nil and Map.GetPlot ~= nil and Map.GetPlot(targetX, targetY) or nil
        if pPlot == nil or pPlot.GetPlotIndex == nil then
            return false, "Target plot is out of bounds or invalid", nil
        end

        local reqConn = resolveTradeConnectionType(p.trade_connection_type or p.connection_type)
        local matchedConn = nil
        local rawSpots = pPlayer.GetPotentialInternationalTradeRouteDestinations ~= nil
            and select(2, pcall(function() return pPlayer:GetPotentialInternationalTradeRouteDestinations(pUnit) end))
            or nil
        if type(rawSpots) ~= "table" then
            return false, "Unable to query potential trade route destinations", nil
        end
        for _, v in ipairs(rawSpots) do
            if type(v) == "table" and v.X == targetX and v.Y == targetY then
                if reqConn == nil or v.TradeConnectionType == reqConn then
                    matchedConn = v.TradeConnectionType
                    break
                end
            end
        end
        if matchedConn == nil then
            return false, "Target plot/connection_type is not a legal trade destination for this unit", nil
        end

        local routesBefore = safeNumber(pPlayer, "GetNumInternationalTradeRoutesUsed", 0)
        local missionId = (MissionTypes and MissionTypes.MISSION_ESTABLISH_TRADE_ROUTE)
            or (GameInfoTypes and GameInfoTypes.MISSION_ESTABLISH_TRADE_ROUTE)
        if missionId == nil then
            return false, "MISSION_ESTABLISH_TRADE_ROUTE enum is unavailable", nil
        end

        local plotIndex = pPlot:GetPlotIndex()
        local execOk, execErr = withTempUnitSelection(pUnit, function()
            Game.SelectionListGameNetMessage(pushMsg, missionId, plotIndex, matchedConn, 0, false, false)
        end)
        if not execOk then
            return false, "Failed to dispatch MISSION_ESTABLISH_TRADE_ROUTE: " .. tostring(execErr), nil
        end

        debugLog("ManageTradeUnit ESTABLISH_ROUTE unit=" .. tostring(unitID) .. " to=(" .. tostring(targetX) .. "," .. tostring(targetY) .. ")")
        return true, nil, {
            settlementKind = "TRADE_UNIT",
            activePlayerID = activePlayerID,
            operation = normOp,
            unitId = unitID,
            targetX = targetX,
            targetY = targetY,
            connectionType = matchedConn,
            routesBefore = routesBefore,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    elseif normOp == "CHANGE_HOME_CITY" then
        local targetCity = nil
        local targetX = p.target_x ~= nil and p.target_x or p.x
        local targetY = p.target_y ~= nil and p.target_y or p.y
        if isInteger(p.target_city_id or p.city_id) and pPlayer.GetCityByID ~= nil then
            targetCity = pPlayer:GetCityByID(p.target_city_id or p.city_id)
            if targetCity ~= nil then
                targetX = targetCity:GetX()
                targetY = targetCity:GetY()
            end
        elseif isInteger(targetX) and isInteger(targetY) and Map ~= nil and Map.GetPlot ~= nil then
            local pPlot = Map.GetPlot(targetX, targetY)
            local pCity = pPlot ~= nil and pPlot:GetPlotCity() or nil
            if pCity ~= nil and pCity:GetOwner() == activePlayerID then
                targetCity = pCity
            end
        end
        if targetCity == nil then
            return false, "CHANGE_HOME_CITY requires a valid owned target city", nil
        end
        if targetX == pUnit:GetX() and targetY == pUnit:GetY() then
            return false, "Trade unit is already stationed at target home city", nil
        end

        local missionId = (MissionTypes and MissionTypes.MISSION_CHANGE_TRADE_UNIT_HOME_CITY)
            or (GameInfoTypes and GameInfoTypes.MISSION_CHANGE_TRADE_UNIT_HOME_CITY)
        if missionId == nil then
            return false, "MISSION_CHANGE_TRADE_UNIT_HOME_CITY enum is unavailable", nil
        end

        local beforeX, beforeY = pUnit:GetX(), pUnit:GetY()
        local execOk, execErr = withTempUnitSelection(pUnit, function()
            Game.SelectionListGameNetMessage(pushMsg, missionId, targetX, targetY, 0, false, false)
        end)
        if not execOk then
            return false, "Failed to dispatch MISSION_CHANGE_TRADE_UNIT_HOME_CITY: " .. tostring(execErr), nil
        end

        debugLog("ManageTradeUnit CHANGE_HOME_CITY unit=" .. tostring(unitID) .. " to=(" .. tostring(targetX) .. "," .. tostring(targetY) .. ")")
        return true, nil, {
            settlementKind = "TRADE_UNIT",
            activePlayerID = activePlayerID,
            operation = normOp,
            unitId = unitID,
            beforeX = beforeX,
            beforeY = beforeY,
            targetX = targetX,
            targetY = targetY,
            targetCityId = targetCity:GetID(),
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    end

    return false, "Unsupported trade unit operation: " .. tostring(operation), nil
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ManageEspionage(activePlayerID, operation, params)
-- 做什么：执行间谍/外交官调动（MOVE_SPY）、城邦政变（STAGE_COUP）、偷取科技
--         （STEAL_TECH，消除 ENDTURN_BLOCKING_STEAL_TECH）与分享密谋（SHARE_INTRIGUE）。
-- 为什么：严格对齐原生 EspionageOverview.lua、TechPopup.lua:51 与 DiscussionDialog.lua。
-- 输入：activePlayerID (int)、operation (string)、params (table)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ManageEspionage(activePlayerID, operation, params)
    local gateOk, gateErr, pPlayer, _, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    if isGameOptionEnabled("GAMEOPTION_NO_ESPIONAGE") then
        return false, "Espionage is disabled by game options", nil
    end
    if type(operation) ~= "string" or operation == "" then
        return false, "Missing or invalid espionage operation", nil
    end

    local p = type(params) == "table" and params or {}
    local normOp = string.upper(operation)
    local minWait, maxTimeout = getWorldSettleTimings()

    local function findSpyByAgentIndex(agentIdx)
        local rawSpies = pPlayer.GetEspionageSpies ~= nil
            and select(2, pcall(function() return pPlayer:GetEspionageSpies() end)) or nil
        if type(rawSpies) ~= "table" then
            return nil
        end
        for i, v in ipairs(rawSpies) do
            if type(v) == "table" then
                local idx = isInteger(v.AgentID) and v.AgentID or (i - 1)
                if idx == agentIdx then
                    return v
                end
            end
        end
        return nil
    end

    if normOp == "MOVE_SPY" then
        local agentIdx = p.agent_index ~= nil and p.agent_index or p.agent_id
        if not isInteger(agentIdx) or agentIdx < 0 then
            return false, "MOVE_SPY requires non-negative integer agent_index", nil
        end
        local spyBefore = findSpyByAgentIndex(agentIdx)
        if spyBefore == nil then
            return false, "Spy not found for agent_index: " .. tostring(agentIdx), nil
        end
        if Network == nil or Network.SendMoveSpy == nil then
            return false, "Network.SendMoveSpy is unavailable", nil
        end

        local targetPlayerId = p.target_player_id ~= nil and p.target_player_id or -1
        local targetCityId = p.target_city_id ~= nil and p.target_city_id or -1
        local asDiplomat = (p.as_diplomat == true) or (p.is_diplomat == true)
        if not isInteger(targetPlayerId) or not isInteger(targetCityId) then
            return false, "MOVE_SPY target_player_id and target_city_id must be integers (-1 for hideout)", nil
        end
        if targetPlayerId == -1 or targetCityId == -1 then
            targetPlayerId = -1
            targetCityId = -1
            asDiplomat = false
        else
            local pTargetOwner = Players and Players[targetPlayerId] or nil
            if pTargetOwner == nil or pTargetOwner:IsAlive() ~= true then
                return false, "Target player does not exist or is not alive", nil
            end
            local pTargetCity = pTargetOwner.GetCityByID ~= nil and pTargetOwner:GetCityByID(targetCityId) or nil
            if pTargetCity == nil then
                return false, "Target city not found for target_player_id", nil
            end
        end

        local beforeCityX = spyBefore.CityX
        local beforeCityY = spyBefore.CityY
        local beforeState = spyBefore.State
        local beforeIsDiplomat = (spyBefore.IsDiplomat == true)

        Network.SendMoveSpy(activePlayerID, agentIdx, targetPlayerId, targetCityId, asDiplomat)
        debugLog("ManageEspionage MOVE_SPY agent=" .. tostring(agentIdx) .. " target=(" .. tostring(targetPlayerId) .. "," .. tostring(targetCityId) .. ")")
        return true, nil, {
            settlementKind = "ESPIONAGE_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            agentIndex = agentIdx,
            targetPlayerId = targetPlayerId,
            targetCityId = targetCityId,
            asDiplomat = asDiplomat,
            beforeCityX = beforeCityX,
            beforeCityY = beforeCityY,
            beforeState = beforeState,
            beforeIsDiplomat = beforeIsDiplomat,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    elseif normOp == "STAGE_COUP" then
        local agentIdx = p.agent_index ~= nil and p.agent_index or p.agent_id
        if not isInteger(agentIdx) or agentIdx < 0 then
            return false, "STAGE_COUP requires non-negative integer agent_index", nil
        end
        local spyBefore = findSpyByAgentIndex(agentIdx)
        if spyBefore == nil then
            return false, "Spy not found for agent_index: " .. tostring(agentIdx), nil
        end
        if Network == nil or Network.SendStageCoup == nil then
            return false, "Network.SendStageCoup is unavailable", nil
        end
        local pPlot = (isInteger(spyBefore.CityX) and isInteger(spyBefore.CityY) and Map and Map.GetPlot)
            and Map.GetPlot(spyBefore.CityX, spyBefore.CityY) or nil
        local pCity = pPlot ~= nil and pPlot:GetPlotCity() or nil
        local pMinor = (pCity ~= nil and Players) and Players[pCity:GetOwner()] or nil
        if pMinor == nil or not safeCallBool(pMinor, "IsMinorCiv") then
            return false, "Spy is not stationed in a City-State", nil
        end
        local allyBefore = pMinor.GetAlly ~= nil and pMinor:GetAlly() or -1
        if not isInteger(allyBefore) or allyBefore < 0 or allyBefore == activePlayerID then
            return false, "City-State has no rival ally to coup", nil
        end

        Network.SendStageCoup(activePlayerID, agentIdx)
        debugLog("ManageEspionage STAGE_COUP agent=" .. tostring(agentIdx) .. " minor=" .. tostring(pCity:GetOwner()))
        return true, nil, {
            settlementKind = "ESPIONAGE_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            agentIndex = agentIdx,
            minorPlayerId = pCity:GetOwner(),
            allyBefore = allyBefore,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    elseif normOp == "STEAL_TECH" then
        if Network == nil or Network.SendResearch == nil then
            return false, "Network.SendResearch is unavailable", nil
        end
        local techId, techType = nil, nil
        if GameInfo ~= nil and GameInfo.Technologies ~= nil then
            techId, techType = resolveGameInfoEntry(GameInfo.Technologies, p.tech_id or p.tech_type or p.tech)
        end
        if not isInteger(techId) then
            return false, "STEAL_TECH requires valid tech_id or tech_type", nil
        end
        local targetPlayerId = p.target_player_id
        if targetPlayerId == nil then
            -- 若未显式指定目标文明，且当前仅存在唯一待偷目标，自动推断
            local maxM = (GameDefines and GameDefines.MAX_MAJOR_CIVS) or 22
            local candidates = {}
            for pid = 0, maxM - 1 do
                if pid ~= activePlayerID and safeNumber(pPlayer, "GetNumTechsToSteal", 0, pid) > 0 then
                    table.insert(candidates, pid)
                end
            end
            if #candidates == 1 then
                targetPlayerId = candidates[1]
            else
                return false, "STEAL_TECH requires explicit target_player_id", nil
            end
        end
        if not isInteger(targetPlayerId) or targetPlayerId < 0 then
            return false, "Invalid target_player_id for STEAL_TECH", nil
        end
        local numStealBefore = safeNumber(pPlayer, "GetNumTechsToSteal", 0, targetPlayerId)
        if numStealBefore <= 0 then
            return false, "No pending tech to steal from target_player_id=" .. tostring(targetPlayerId), nil
        end
        local pTarget = Players and Players[targetPlayerId] or nil
        if pTarget == nil or pTarget:IsAlive() ~= true then
            return false, "Target player is not alive", nil
        end
        local pActiveTT = pActiveTeam.GetTeamTechs ~= nil and pActiveTeam:GetTeamTechs() or nil
        local pTargetTeam = (Teams and pTarget:GetTeam() ~= nil) and Teams[pTarget:GetTeam()] or nil
        local pTargetTT = pTargetTeam ~= nil and pTargetTeam.GetTeamTechs ~= nil and pTargetTeam:GetTeamTechs() or nil
        if pTargetTT == nil or not safeCallBool(pTargetTT, "HasTech", techId) then
            return false, "Target player does not possess requested tech", nil
        end
        if pActiveTT ~= nil and safeCallBool(pActiveTT, "HasTech", techId) then
            return false, "Active player already owns requested tech", nil
        end
        if not safeCallBool(pPlayer, "CanResearch", techId) then
            return false, "Active player cannot research/steal requested tech (missing prerequisites)", nil
        end

        -- 原生 TechPopup.lua:51：第 2 参为 0，第 3 参为被偷目标玩家 ID
        Network.SendResearch(techId, 0, targetPlayerId, false)
        debugLog("ManageEspionage STEAL_TECH tech=" .. tostring(techType) .. " from=" .. tostring(targetPlayerId))
        return true, nil, {
            settlementKind = "ESPIONAGE_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            techId = techId,
            techType = tostring(techType or ""),
            targetPlayerId = targetPlayerId,
            numStealBefore = numStealBefore,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    elseif normOp == "SHARE_INTRIGUE" then
        local targetPlayerId = p.target_player_id
        if not isInteger(targetPlayerId) or targetPlayerId < 0 or targetPlayerId == activePlayerID then
            return false, "SHARE_INTRIGUE requires valid target_player_id", nil
        end
        local pTarget = Players and Players[targetPlayerId] or nil
        if pTarget == nil or pTarget:IsAlive() ~= true then
            return false, "Target player does not exist or is not alive", nil
        end
        local plotterId = p.plotter_player_id
        local intrigueType = p.intrigue_type
        if plotterId == nil and pPlayer.GetRecentIntrigueInfo ~= nil then
            local okI, pId, iType = pcall(function() return pPlayer:GetRecentIntrigueInfo(targetPlayerId) end)
            if okI then
                plotterId = pId
                intrigueType = iType
            end
        end
        if not isInteger(plotterId) or plotterId < 0 or not isInteger(intrigueType) then
            return false, "No shareable intrigue available for target_player_id", nil
        end
        local shareEvent = FromUIDiploEventTypes and FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_SHARE_INTRIGUE
        if Game == nil or Game.DoFromUIDiploEvent == nil or shareEvent == nil then
            return false, "Game.DoFromUIDiploEvent / SHARE_INTRIGUE enum is unavailable", nil
        end

        Game.DoFromUIDiploEvent(shareEvent, targetPlayerId, plotterId, intrigueType)
        debugLog("ManageEspionage SHARE_INTRIGUE target=" .. tostring(targetPlayerId) .. " plotter=" .. tostring(plotterId))
        return true, nil, {
            settlementKind = "ESPIONAGE_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            targetPlayerId = targetPlayerId,
            plotterPlayerId = plotterId,
            intrigueType = intrigueType,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    end

    return false, "Unsupported espionage operation: " .. tostring(operation), nil
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ExecuteWorldCongressAction(activePlayerID, operation, params)
-- 做什么：执行世界议会提案（PROPOSE_ENACT / PROPOSE_REPEAL）、投票（VOTE，含弃权）
--         以及兼容旧版外交投票（DIPLO_VOTE）。
-- 为什么：严格对齐 LeagueOverview.lua:1131-1139,1565-1567 与 DiploVotePopup.lua:12，
--         彻底闭环世界议会类回合硬阻塞。
-- 输入：activePlayerID (int)、operation (string)、params (table)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ExecuteWorldCongressAction(activePlayerID, operation, params)
    local gateOk, gateErr = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    if type(operation) ~= "string" or operation == "" then
        return false, "Missing or invalid world congress operation", nil
    end

    local p = type(params) == "table" and params or {}
    local normOp = string.upper(operation)
    local minWait, maxTimeout = getWorldSettleTimings()

    if normOp == "DIPLO_VOTE" then
        local votePlayerId = p.vote_player_id ~= nil and p.vote_player_id or p.target_player_id
        if not isInteger(votePlayerId) or votePlayerId < 0 then
            return false, "DIPLO_VOTE requires non-negative integer vote_player_id", nil
        end
        if Network == nil or Network.SendDiploVote == nil then
            return false, "Network.SendDiploVote is unavailable", nil
        end
        Network.SendDiploVote(votePlayerId)
        debugLog("ExecuteWorldCongressAction DIPLO_VOTE votePlayer=" .. tostring(votePlayerId))
        return true, nil, {
            settlementKind = "WORLD_CONGRESS_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            votePlayerId = votePlayerId,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    end

    local pLeague = (Game ~= nil and Game.GetActiveLeague ~= nil) and select(2, pcall(Game.GetActiveLeague)) or nil
    if pLeague == nil then
        return false, "World Congress has not been founded yet", nil
    end
    local leagueId = pLeague.GetID ~= nil and pLeague:GetID() or 0

    if normOp == "PROPOSE_ENACT" then
        if Network == nil or Network.SendLeagueProposeEnact == nil then
            return false, "Network.SendLeagueProposeEnact is unavailable", nil
        end
        local resSpec = p.resolution_type_id or p.resolution_type or p.resolution
        local resTypeId = nil
        if GameInfo ~= nil and GameInfo.Resolutions ~= nil then
            resTypeId = resolveGameInfoEntry(GameInfo.Resolutions, resSpec)
        end
        if not isInteger(resTypeId) and isInteger(resSpec) then
            resTypeId = resSpec
        end
        local resRow = (isInteger(resTypeId) and GameInfo ~= nil and GameInfo.Resolutions ~= nil)
            and GameInfo.Resolutions[resTypeId] or nil
        if not isInteger(resTypeId) then
            return false, "PROPOSE_ENACT requires valid resolution_type or resolution_type_id", nil
        end
        local choiceData = p.choice_data ~= nil and p.choice_data or (p.choice ~= nil and p.choice or -1)
        if not isInteger(choiceData) then
            return false, "PROPOSE_ENACT choice_data must be an integer", nil
        end
        if pLeague.CanProposeEnact ~= nil then
            local canSpecific = safeCallBool(pLeague, "CanProposeEnact", resTypeId, activePlayerID, choiceData)
            if not canSpecific then
                -- 无二级决策项的决议可能依赖 CanProposeEnactAnyChoice
                local propDec = resRow ~= nil and resRow.ProposerDecision or nil
                if propDec ~= "RESOLUTION_DECISION_NONE"
                    or (pLeague.CanProposeEnactAnyChoice == nil or not safeCallBool(pLeague, "CanProposeEnactAnyChoice", resTypeId, activePlayerID)) then
                    return false, "Cannot propose enacting this resolution with given choice_data", nil
                end
            end
        end

        local remBefore = safeNumber(pLeague, "GetRemainingProposalsForMember", 0, activePlayerID)
        Network.SendLeagueProposeEnact(leagueId, resTypeId, activePlayerID, choiceData)
        debugLog("ExecuteWorldCongressAction PROPOSE_ENACT resType=" .. tostring(resTypeId) .. " choice=" .. tostring(choiceData))
        return true, nil, {
            settlementKind = "WORLD_CONGRESS_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            leagueId = leagueId,
            resolutionTypeId = resTypeId,
            choiceData = choiceData,
            remainingProposalsBefore = remBefore,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    elseif normOp == "PROPOSE_REPEAL" then
        if Network == nil or Network.SendLeagueProposeRepeal == nil then
            return false, "Network.SendLeagueProposeRepeal is unavailable", nil
        end
        local resId = p.resolution_id
        if not isInteger(resId) or resId < 0 then
            return false, "PROPOSE_REPEAL requires non-negative integer resolution_id", nil
        end
        if pLeague.CanProposeRepeal ~= nil and not safeCallBool(pLeague, "CanProposeRepeal", resId, activePlayerID) then
            return false, "Cannot propose repealing resolution_id=" .. tostring(resId), nil
        end

        local remBefore = safeNumber(pLeague, "GetRemainingProposalsForMember", 0, activePlayerID)
        Network.SendLeagueProposeRepeal(leagueId, resId, activePlayerID)
        debugLog("ExecuteWorldCongressAction PROPOSE_REPEAL resId=" .. tostring(resId))
        return true, nil, {
            settlementKind = "WORLD_CONGRESS_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            leagueId = leagueId,
            resolutionId = resId,
            remainingProposalsBefore = remBefore,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    elseif normOp == "VOTE" then
        local remVotesBefore = safeNumber(pLeague, "GetRemainingVotesForMember", 0, activePlayerID)
        if remVotesBefore <= 0 then
            return false, "No remaining World Congress votes to cast", nil
        end

        -- 路径 A：弃权
        if p.abstain == true then
            if Network == nil or Network.SendLeagueVoteAbstain == nil then
                return false, "Network.SendLeagueVoteAbstain is unavailable", nil
            end
            local abstainCount = isInteger(p.votes) and p.votes or remVotesBefore
            if abstainCount <= 0 or abstainCount > remVotesBefore then
                return false, "Invalid abstain vote count", nil
            end
            Network.SendLeagueVoteAbstain(leagueId, activePlayerID, abstainCount)
            debugLog("ExecuteWorldCongressAction VOTE ABSTAIN votes=" .. tostring(abstainCount))
            return true, nil, {
                settlementKind = "WORLD_CONGRESS_ACTION",
                activePlayerID = activePlayerID,
                operation = normOp,
                abstain = true,
                leagueId = leagueId,
                votesCast = abstainCount,
                remainingVotesBefore = remVotesBefore,
                minWaitSec = minWait,
                maxTimeoutSec = maxTimeout,
            }
        end

        -- 路径 B：单条或批量投票（allocations / votes 数组，或顶层单条参数）
        local allocations = type(p.allocations) == "table" and p.allocations or nil
        if allocations == nil then
            if isInteger(p.resolution_id) and isInteger(p.votes) then
                allocations = {
                    {
                        direction = p.direction or "ENACT",
                        resolution_id = p.resolution_id,
                        votes = p.votes,
                        choice = p.choice ~= nil and p.choice or -1,
                    },
                }
            else
                return false, "VOTE requires allocations array, single (resolution_id, votes), or abstain=true", nil
            end
        end
        if #allocations == 0 then
            return false, "VOTE allocations array cannot be empty", nil
        end

        -- 前置全量校验（E-02 零副作用）
        local totalAbsVotes = 0
        local validated = {}
        for _, item in ipairs(allocations) do
            if type(item) ~= "table" or not isInteger(item.resolution_id) or not isInteger(item.votes) or item.votes == 0 then
                return false, "Each vote allocation requires integer resolution_id and non-zero integer votes", nil
            end
            local dir = string.upper(tostring(item.direction or "ENACT"))
            if dir ~= "ENACT" and dir ~= "REPEAL" then
                return false, "Vote direction must be ENACT or REPEAL", nil
            end
            local ch = item.choice ~= nil and item.choice or -1
            if not isInteger(ch) then
                return false, "Vote choice must be an integer", nil
            end
            totalAbsVotes = totalAbsVotes + math.abs(item.votes)
            table.insert(validated, {
                direction = dir,
                resolution_id = item.resolution_id,
                votes = item.votes,
                choice = ch,
            })
        end
        if totalAbsVotes > remVotesBefore then
            return false, "Total allocated votes (" .. tostring(totalAbsVotes) .. ") exceed remaining votes (" .. tostring(remVotesBefore) .. ")", nil
        end

        for _, v in ipairs(validated) do
            if v.direction == "ENACT" then
                if Network == nil or Network.SendLeagueVoteEnact == nil then
                    return false, "Network.SendLeagueVoteEnact is unavailable", nil
                end
                Network.SendLeagueVoteEnact(leagueId, v.resolution_id, activePlayerID, v.votes, v.choice)
            else
                if Network == nil or Network.SendLeagueVoteRepeal == nil then
                    return false, "Network.SendLeagueVoteRepeal is unavailable", nil
                end
                Network.SendLeagueVoteRepeal(leagueId, v.resolution_id, activePlayerID, v.votes, v.choice)
            end
        end

        debugLog("ExecuteWorldCongressAction VOTE cast total=" .. tostring(totalAbsVotes))
        return true, nil, {
            settlementKind = "WORLD_CONGRESS_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            abstain = false,
            leagueId = leagueId,
            votesCast = totalAbsVotes,
            remainingVotesBefore = remVotesBefore,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    end

    return false, "Unsupported world congress operation: " .. tostring(operation), nil
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ManageGreatWorks(activePlayerID, operation, params)
-- 做什么：执行己方巨作槽位移动重排（MOVE）、设置挂牌可交换巨作（SET_SWAPPABLE）
--         以及与已遇文明交换巨作（SWAP）。
-- 为什么：严格对齐 CultureOverview.lua:1105,1393,1456 的原生 Network.Send* 签名。
-- 输入：activePlayerID (int)、operation (string)、params (table)。
-- 输出：(ok, errMsg, baselineContext)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ManageGreatWorks(activePlayerID, operation, params)
    local gateOk, gateErr, pPlayer, _, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    if type(operation) ~= "string" or operation == "" then
        return false, "Missing or invalid great works operation", nil
    end

    local p = type(params) == "table" and params or {}
    local normOp = string.upper(operation)
    local minWait, maxTimeout = getWorldSettleTimings()

    if normOp == "MOVE" then
        if Network == nil or Network.SendMoveGreatWorks == nil then
            return false, "Network.SendMoveGreatWorks is unavailable", nil
        end
        local fromCityId = p.from_city_id
        local toCityId = p.to_city_id
        local fromBldClassId = resolveBuildingClassId(p.from_building_class_id or p.from_building_class or p.from_building)
        local toBldClassId = resolveBuildingClassId(p.to_building_class_id or p.to_building_class or p.to_building)
        local fromSlot = p.from_slot_index ~= nil and p.from_slot_index or p.from_slot
        local toSlot = p.to_slot_index ~= nil and p.to_slot_index or p.to_slot

        if not isInteger(fromCityId) or not isInteger(toCityId)
            or not isInteger(fromBldClassId) or not isInteger(toBldClassId)
            or not isInteger(fromSlot) or not isInteger(toSlot)
            or fromSlot < 0 or toSlot < 0 then
            return false, "MOVE requires valid from/to city_id, building_class, and non-negative slot_index", nil
        end
        local pFromCity = pPlayer.GetCityByID ~= nil and pPlayer:GetCityByID(fromCityId) or nil
        local pToCity = pPlayer.GetCityByID ~= nil and pPlayer:GetCityByID(toCityId) or nil
        if pFromCity == nil or pToCity == nil then
            return false, "Source or destination city not found or not owned by active player", nil
        end
        local fromWorkBefore = safeNumber(pFromCity, "GetBuildingGreatWork", -1, fromBldClassId, fromSlot)
        local toWorkBefore = safeNumber(pToCity, "GetBuildingGreatWork", -1, toBldClassId, toSlot)
        if fromWorkBefore < 0 and toWorkBefore < 0 then
            return false, "Both source and destination Great Work slots are empty", nil
        end

        Network.SendMoveGreatWorks(activePlayerID, fromCityId, fromBldClassId, fromSlot, toCityId, toBldClassId, toSlot)
        debugLog("ManageGreatWorks MOVE from=(" .. tostring(fromCityId) .. "," .. tostring(fromSlot) .. ") to=(" .. tostring(toCityId) .. "," .. tostring(toSlot) .. ")")
        return true, nil, {
            settlementKind = "GREAT_WORK_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            fromCityId = fromCityId,
            fromBldClassId = fromBldClassId,
            fromSlot = fromSlot,
            toCityId = toCityId,
            toBldClassId = toBldClassId,
            toSlot = toSlot,
            fromWorkBefore = fromWorkBefore,
            toWorkBefore = toWorkBefore,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    elseif normOp == "SET_SWAPPABLE" then
        if Network == nil or Network.SendSetSwappableGreatWork == nil then
            return false, "Network.SendSetSwappableGreatWork is unavailable", nil
        end
        local workClassId, workClassType = resolveGreatWorkClassId(p.work_class_id or p.work_class or p.category)
        local workIndex = p.work_index
        if workClassId == nil then
            return false, "SET_SWAPPABLE requires valid work_class or work_class_id", nil
        end
        if not isInteger(workIndex) or workIndex < -1 then
            return false, "SET_SWAPPABLE requires integer work_index (>= -1)", nil
        end
        local beforeWork = getSwappableWorkByClass(pPlayer, workClassType)

        Network.SendSetSwappableGreatWork(activePlayerID, workClassId, workIndex)
        debugLog("ManageGreatWorks SET_SWAPPABLE class=" .. tostring(workClassType) .. " work=" .. tostring(workIndex))
        return true, nil, {
            settlementKind = "GREAT_WORK_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            workClassId = workClassId,
            workClassType = workClassType,
            targetWorkIndex = workIndex,
            beforeWorkIndex = beforeWork,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    elseif normOp == "SWAP" then
        if Network == nil or Network.SendSwapGreatWorks == nil then
            return false, "Network.SendSwapGreatWorks is unavailable", nil
        end
        local yourWorkIdx = p.your_work_index
        local partnerId = p.partner_player_id ~= nil and p.partner_player_id or p.target_player_id
        local theirWorkIdx = p.their_work_index
        if not isInteger(yourWorkIdx) or yourWorkIdx < 0
            or not isInteger(partnerId) or partnerId < 0 or partnerId == activePlayerID
            or not isInteger(theirWorkIdx) or theirWorkIdx < 0 then
            return false, "SWAP requires valid your_work_index, partner_player_id, and their_work_index", nil
        end
        local pPartner = Players and Players[partnerId] or nil
        if pPartner == nil or pPartner:IsAlive() ~= true then
            return false, "Swap partner player does not exist or is not alive", nil
        end
        local partnerTeam = pPartner:GetTeam()
        if not safeCallBool(pActiveTeam, "IsHasMet", partnerTeam) then
            return false, "Cannot swap Great Works with unmet civilization", nil
        end

        Network.SendSwapGreatWorks(activePlayerID, yourWorkIdx, partnerId, theirWorkIdx)
        debugLog("ManageGreatWorks SWAP yours=" .. tostring(yourWorkIdx) .. " partner=" .. tostring(partnerId) .. " theirs=" .. tostring(theirWorkIdx))
        return true, nil, {
            settlementKind = "GREAT_WORK_ACTION",
            activePlayerID = activePlayerID,
            operation = normOp,
            yourWorkIndex = yourWorkIdx,
            partnerPlayerId = partnerId,
            theirWorkIndex = theirWorkIdx,
            minWaitSec = minWait,
            maxTimeoutSec = maxTimeout,
        }
    end

    return false, "Unsupported great works operation: " .. tostring(operation), nil
end

-- -----------------------------------------------------------------------------
-- 第 3 节：向 CAB_Executor_Core 注册 4 类 WP-E 异步结算处理器
-- -----------------------------------------------------------------------------

local function isTradeUnitApplied(pPlayer, ctx)
    if pPlayer == nil or ctx == nil then
        return false
    end
    if ctx.operation == "ESTABLISH_ROUTE" then
        local routesNow = safeNumber(pPlayer, "GetNumInternationalTradeRoutesUsed", 0)
        if routesNow > (ctx.routesBefore or 0) then
            return true
        end
        local pUnit = pPlayer.GetUnitByID ~= nil and pPlayer:GetUnitByID(ctx.unitId) or nil
        return not isUnitAlive(pUnit)
    elseif ctx.operation == "CHANGE_HOME_CITY" then
        local pUnit = pPlayer.GetUnitByID ~= nil and pPlayer:GetUnitByID(ctx.unitId) or nil
        if isUnitAlive(pUnit) then
            return pUnit:GetX() == ctx.targetX and pUnit:GetY() == ctx.targetY
        end
        return false
    end
    return false
end

Core.RegisterSettlementHandler("TRADE_UNIT", {
    isBusy = function(pPlayer, ctx)
        return not isTradeUnitApplied(pPlayer, ctx)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local applied = isTradeUnitApplied(pPlayer, ctx)
        local routesNow = safeNumber(pPlayer, "GetNumInternationalTradeRoutesUsed", 0)
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Trade unit operation did not apply before settlement timeout" or "Trade unit operation did not apply") or nil,
            operation = ctx.operation,
            unit_id = ctx.unitId,
            target_x = ctx.targetX,
            target_y = ctx.targetY,
            routes_used_after = routesNow,
            blocking_after = readBlockingTypeName(ctx.activePlayerID),
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

local function isEspionageApplied(pPlayer, ctx)
    if pPlayer == nil or ctx == nil then
        return false
    end
    if ctx.operation == "MOVE_SPY" then
        local rawSpies = pPlayer.GetEspionageSpies ~= nil
            and select(2, pcall(function() return pPlayer:GetEspionageSpies() end)) or nil
        if type(rawSpies) == "table" then
            for i, v in ipairs(rawSpies) do
                if type(v) == "table" then
                    local idx = isInteger(v.AgentID) and v.AgentID or (i - 1)
                    if idx == ctx.agentIndex then
                        return v.CityX ~= ctx.beforeCityX
                            or v.CityY ~= ctx.beforeCityY
                            or v.State ~= ctx.beforeState
                            or (v.IsDiplomat == true) ~= (ctx.beforeIsDiplomat == true)
                    end
                end
            end
        end
        return false
    elseif ctx.operation == "STAGE_COUP" then
        -- 政变无论成败（成功改盟友，失败间谍阵亡/失联）均立即结算，检查盟友变化或间谍减少
        local pMinor = Players and Players[ctx.minorPlayerId] or nil
        if pMinor ~= nil and pMinor.GetAlly ~= nil and pMinor:GetAlly() ~= ctx.allyBefore then
            return true
        end
        local rawSpies = pPlayer.GetEspionageSpies ~= nil
            and select(2, pcall(function() return pPlayer:GetEspionageSpies() end)) or nil
        if type(rawSpies) == "table" then
            for i, v in ipairs(rawSpies) do
                if type(v) == "table" then
                    local idx = isInteger(v.AgentID) and v.AgentID or (i - 1)
                    if idx == ctx.agentIndex and v.State == "TXT_KEY_SPY_STATE_KILLED" then
                        return true
                    end
                end
            end
        end
        return true
    elseif ctx.operation == "STEAL_TECH" then
        local numNow = safeNumber(pPlayer, "GetNumTechsToSteal", 0, ctx.targetPlayerId)
        if numNow < (ctx.numStealBefore or 0) then
            return true
        end
        local pTeam = (Teams and pPlayer:GetTeam() ~= nil) and Teams[pPlayer:GetTeam()] or nil
        local pTT = pTeam ~= nil and pTeam.GetTeamTechs ~= nil and pTeam:GetTeamTechs() or nil
        return pTT ~= nil and safeCallBool(pTT, "HasTech", ctx.techId)
    elseif ctx.operation == "SHARE_INTRIGUE" then
        return true
    end
    return false
end

Core.RegisterSettlementHandler("ESPIONAGE_ACTION", {
    isBusy = function(pPlayer, ctx)
        if ctx.operation == "STAGE_COUP" or ctx.operation == "SHARE_INTRIGUE" then
            return false
        end
        return not isEspionageApplied(pPlayer, ctx)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local applied = isEspionageApplied(pPlayer, ctx)
        local minorAllyAfter = nil
        if ctx.minorPlayerId ~= nil and Players and Players[ctx.minorPlayerId] and Players[ctx.minorPlayerId].GetAlly then
            minorAllyAfter = Players[ctx.minorPlayerId]:GetAlly()
        end
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Espionage action did not apply before settlement timeout" or "Espionage action did not apply") or nil,
            operation = ctx.operation,
            agent_index = ctx.agentIndex,
            target_player_id = ctx.targetPlayerId,
            target_city_id = ctx.targetCityId,
            tech_id = ctx.techId,
            tech_type = ctx.techType,
            minor_ally_after = minorAllyAfter,
            blocking_after = readBlockingTypeName(ctx.activePlayerID),
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

local function isWorldCongressApplied(pPlayer, ctx)
    if ctx == nil then
        return false
    end
    if ctx.operation == "DIPLO_VOTE" then
        return readBlockingTypeName(ctx.activePlayerID) ~= "ENDTURN_BLOCKING_DIPLO_VOTE"
    end
    local pLeague = (Game ~= nil and Game.GetActiveLeague ~= nil) and select(2, pcall(Game.GetActiveLeague)) or nil
    if pLeague == nil then
        return false
    end
    if ctx.operation == "PROPOSE_ENACT" or ctx.operation == "PROPOSE_REPEAL" then
        local remNow = safeNumber(pLeague, "GetRemainingProposalsForMember", 0, ctx.activePlayerID)
        return remNow < (ctx.remainingProposalsBefore or 0)
            or readBlockingTypeName(ctx.activePlayerID) ~= "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS"
    elseif ctx.operation == "VOTE" then
        local remVotesNow = safeNumber(pLeague, "GetRemainingVotesForMember", 0, ctx.activePlayerID)
        return remVotesNow < (ctx.remainingVotesBefore or 0)
            or readBlockingTypeName(ctx.activePlayerID) ~= "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES"
    end
    return false
end

Core.RegisterSettlementHandler("WORLD_CONGRESS_ACTION", {
    isBusy = function(pPlayer, ctx)
        return not isWorldCongressApplied(pPlayer, ctx)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local applied = isWorldCongressApplied(pPlayer, ctx)
        local pLeague = (Game ~= nil and Game.GetActiveLeague ~= nil) and select(2, pcall(Game.GetActiveLeague)) or nil
        local remVotesAfter = pLeague ~= nil and safeNumber(pLeague, "GetRemainingVotesForMember", 0, ctx.activePlayerID) or 0
        local remPropAfter = pLeague ~= nil and safeNumber(pLeague, "GetRemainingProposalsForMember", 0, ctx.activePlayerID) or 0
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "World Congress action did not apply before settlement timeout" or "World Congress action did not apply") or nil,
            operation = ctx.operation,
            league_id = ctx.leagueId,
            remaining_votes_after = remVotesAfter,
            remaining_proposals_after = remPropAfter,
            blocking_after = readBlockingTypeName(ctx.activePlayerID),
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})

local function isGreatWorkApplied(pPlayer, ctx)
    if pPlayer == nil or ctx == nil then
        return false
    end
    if ctx.operation == "MOVE" then
        local pFromCity = pPlayer.GetCityByID ~= nil and pPlayer:GetCityByID(ctx.fromCityId) or nil
        local pToCity = pPlayer.GetCityByID ~= nil and pPlayer:GetCityByID(ctx.toCityId) or nil
        if pFromCity == nil or pToCity == nil then
            return false
        end
        local fromNow = safeNumber(pFromCity, "GetBuildingGreatWork", -1, ctx.fromBldClassId, ctx.fromSlot)
        local toNow = safeNumber(pToCity, "GetBuildingGreatWork", -1, ctx.toBldClassId, ctx.toSlot)
        return fromNow ~= ctx.fromWorkBefore or toNow ~= ctx.toWorkBefore
    elseif ctx.operation == "SET_SWAPPABLE" then
        local nowIdx = getSwappableWorkByClass(pPlayer, ctx.workClassType)
        return nowIdx == ctx.targetWorkIndex
    elseif ctx.operation == "SWAP" then
        -- 交换后原挂牌槽位被清空或变更为新巨作
        return true
    end
    return false
end

Core.RegisterSettlementHandler("GREAT_WORK_ACTION", {
    isBusy = function(pPlayer, ctx)
        if ctx.operation == "SWAP" then
            return false
        end
        return not isGreatWorkApplied(pPlayer, ctx)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local applied = isGreatWorkApplied(pPlayer, ctx)
        return {
            __is_object = true,
            applied = applied,
            error_reason = (not applied) and (timedOut and "Great Work action did not apply before settlement timeout" or "Great Work action did not apply") or nil,
            operation = ctx.operation,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})
