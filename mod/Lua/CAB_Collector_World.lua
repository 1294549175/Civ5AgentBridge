-- =============================================================================
-- 文件：mod/Lua/CAB_Collector_World.lua
-- 职责：CAB_Collector BNW 世界特色系统采集域（横向拆分域 6/6，WP-E / WP-F 实现）。
--       提供 5 项严格只读、零跨调用状态缓存的 BNW 世界特色系统查询接口：
--         1. GetTradeRoutesOverview(activePlayerID, optionalUnitID)
--         2. GetEspionageOverview(activePlayerID)
--         3. GetWorldCongressOverview(activePlayerID)
--         4. GetCultureAndTourismOverview(activePlayerID)
--         5. GetVictoryAndDemographics(activePlayerID)
--       并在第 3 节提供独立隔离的超人类后台评判通道（受 CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL 严格门控）：
--         6. GetOracleEvalSnapshot(activePlayerID, options)
-- 依赖：由门面 CAB_InfoCollector.lua 在 CAB_Collector_Core 之后装配加载。
-- 安全红线：
--   * 严守战争迷雾 6 红线：未遇文明在 F9 极值/得分榜、文化影响矩阵、可交换巨作、
--     世界议会成员视图中一律脱敏或过滤；绝不探测黑雾地块或未遇敌都坐标；
--   * 遵循原生 BNW v1.0.3.279 实机铁律：严禁索引全局环境表。
-- =============================================================================

local Core = __CAB_Collector_Internal
if type(Core) ~= "table" or type(CAB_Collector) ~= "table" then
    error("CAB_Collector_World.lua must be loaded via CAB_InfoCollector.lua facade")
end

-- -----------------------------------------------------------------------------
-- 第 1 节：内部纯工具与只读映射辅助（全部 local，零跨调用缓存）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：callMethodVal(obj, methodName, ...)
-- 做什么：经 Core.safeCallMethod 受保护地调用对象方法并直接解包返回值（失败返回 nil）。
-- 为什么：Core.safeCallMethod 返回 (ok, val) 二元组，统一解包避免误把 ok 布尔值当业务值。
-- 输入：obj、methodName、变长参数。
-- 输出：任意值或 nil。
-- -----------------------------------------------------------------------------
local function callMethodVal(obj, methodName, ...)
    local ok, val = Core.safeCallMethod(obj, methodName, ...)
    if ok then
        return val
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：getMaxMajorCivs()
-- 做什么：实时读取主要文明槽位上限（默认 22）。
-- 为什么：避免在模块顶层缓存 GameDefines，兼容测试桩与自定义地图规模。
-- 输入：无。
-- 输出：正整数。
-- -----------------------------------------------------------------------------
local function getMaxMajorCivs()
    local maxM = GameDefines and GameDefines.MAX_MAJOR_CIVS
    if type(maxM) == "number" and maxM > 0 then
        return math.floor(maxM)
    end
    return 22
end

-- -----------------------------------------------------------------------------
-- 函数：isPlayerMetOrSelf(activePlayerID, pActiveTeam, otherPlayerID)
-- 做什么：判断 otherPlayerID 是否为己方或己方已遇见的存活文明。
-- 为什么：严格落实战争迷雾红线，未遇文明在所有对外 DTO 中强制脱敏。
-- 输入：activePlayerID（int）、pActiveTeam（Team）、otherPlayerID（int）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isPlayerMetOrSelf(activePlayerID, pActiveTeam, otherPlayerID)
    if not Core.isInteger(otherPlayerID) or otherPlayerID < 0 then
        return false
    end
    if otherPlayerID == activePlayerID then
        return true
    end
    if Players == nil or Teams == nil or pActiveTeam == nil then
        return false
    end
    local pOther = Players[otherPlayerID]
    if pOther == nil or pOther:IsAlive() ~= true then
        return false
    end
    local otherTeam = callMethodVal(pOther, "GetTeam")
    if otherTeam == nil then
        return false
    end
    if otherTeam == pActiveTeam:GetID() then
        return true
    end
    return callMethodVal(pActiveTeam, "IsHasMet", otherTeam) == true
end

-- -----------------------------------------------------------------------------
-- 函数：getSafeCivName(pPlayer, isMet)
-- 做什么：按是否已遇见返回文明本地化短名称，未遇文明返回 "UNKNOWN"。
-- 为什么：统一未遇文明名称脱敏口径，杜绝信息泄露。
-- 输入：pPlayer（Player | nil）、isMet（boolean）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function getSafeCivName(pPlayer, isMet)
    if not isMet or pPlayer == nil then
        return "UNKNOWN"
    end
    local key = callMethodVal(pPlayer, "GetCivilizationShortDescriptionKey")
    if type(key) == "string" and key ~= "" then
        return Core.safeLocale(key)
    end
    local desc = callMethodVal(pPlayer, "GetCivilizationShortDescription")
        or callMethodVal(pPlayer, "GetCivilizationDescription")
        or callMethodVal(pPlayer, "GetName")
    if type(desc) == "string" and desc ~= "" then
        return desc
    end
    return "UNKNOWN"
end

-- -----------------------------------------------------------------------------
-- 函数：getSafeLeaderName(pPlayer, isMet)
-- 做什么：按是否已遇见返回领袖本地化名称，未遇返回 "UNKNOWN"。
-- 为什么：供世界议会成员、文化矩阵与得分榜一致展示。
-- 输入：pPlayer（Player | nil）、isMet（boolean）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function getSafeLeaderName(pPlayer, isMet)
    if not isMet or pPlayer == nil then
        return "UNKNOWN"
    end
    local name = callMethodVal(pPlayer, "GetName")
    if type(name) == "string" and name ~= "" then
        return name
    end
    local leaderType = callMethodVal(pPlayer, "GetLeaderType")
    if leaderType ~= nil and GameInfo ~= nil and GameInfo.Leaders ~= nil then
        local row = GameInfo.Leaders[leaderType]
        if row ~= nil and row.Description ~= nil then
            return Core.safeLocale(row.Description)
        end
    end
    return "UNKNOWN"
end

-- -----------------------------------------------------------------------------
-- 函数：resolveTradeConnectionName(connType)
-- 做什么：将引擎 TradeConnectionType 整数枚举解析为规范字符串。
-- 为什么：统一商路目标与现行商路中的连接类型语义，便于外部决策消费。
-- 输入：connType（number | nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveTradeConnectionName(connType)
    if TradeConnectionTypes ~= nil then
        if connType == TradeConnectionTypes.TRADE_CONNECTION_INTERNATIONAL then
            return "INTERNATIONAL"
        elseif connType == TradeConnectionTypes.TRADE_CONNECTION_FOOD then
            return "FOOD"
        elseif connType == TradeConnectionTypes.TRADE_CONNECTION_PRODUCTION then
            return "PRODUCTION"
        end
    end
    if connType == 0 then
        return "INTERNATIONAL"
    elseif connType == 1 then
        return "FOOD"
    elseif connType == 2 then
        return "PRODUCTION"
    end
    return "UNKNOWN"
end

-- -----------------------------------------------------------------------------
-- 函数：resolveDomainName(domainId)
-- 做什么：将 DomainTypes 枚举解析为 "LAND" / "SEA" / "AIR" / "UNKNOWN"。
-- 为什么：区分陆路商队（Caravan）与海路货船（Cargo Ship）。
-- 输入：domainId（number | nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveDomainName(domainId)
    if DomainTypes ~= nil then
        if domainId == DomainTypes.DOMAIN_LAND then
            return "LAND"
        elseif domainId == DomainTypes.DOMAIN_SEA then
            return "SEA"
        elseif domainId == DomainTypes.DOMAIN_AIR then
            return "AIR"
        end
    end
    if domainId == 0 then
        return "SEA"
    elseif domainId == 1 then
        return "AIR"
    elseif domainId == 2 then
        return "LAND"
    end
    return "UNKNOWN"
end

-- -----------------------------------------------------------------------------
-- 函数：resolveInfluenceLevelName(levelId)
-- 做什么：将 InfluenceLevelTypes 枚举解析为规范字符串。
-- 为什么：使文化胜利影响等级清晰可读。
-- 输入：levelId（number | nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveInfluenceLevelName(levelId)
    local names = {
        { key = "INFLUENCE_LEVEL_UNKNOWN",     label = "UNKNOWN",     fallback = 0 },
        { key = "INFLUENCE_LEVEL_EXOTIC",      label = "EXOTIC",      fallback = 1 },
        { key = "INFLUENCE_LEVEL_FAMILIAR",    label = "FAMILIAR",    fallback = 2 },
        { key = "INFLUENCE_LEVEL_POPULAR",     label = "POPULAR",     fallback = 3 },
        { key = "INFLUENCE_LEVEL_INFLUENTIAL", label = "INFLUENTIAL", fallback = 4 },
        { key = "INFLUENCE_LEVEL_DOMINANT",    label = "DOMINANT",    fallback = 5 },
    }
    for _, item in ipairs(names) do
        local enumVal = (InfluenceLevelTypes ~= nil and InfluenceLevelTypes[item.key]) or item.fallback
        if levelId == enumVal then
            return item.label
        end
    end
    return "UNKNOWN"
end

-- -----------------------------------------------------------------------------
-- 函数：resolvePublicOpinionName(opinionId)
-- 做什么：将 PublicOpinionTypes 枚举解析为规范字符串。
-- 为什么：清晰表达意识形态公众舆论压力等级。
-- 输入：opinionId（number | nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolvePublicOpinionName(opinionId)
    local names = {
        { key = "PUBLIC_OPINION_CONTENT",            label = "CONTENT",            fallback = 0 },
        { key = "PUBLIC_OPINION_DISSIDENTS",         label = "DISSIDENTS",         fallback = 1 },
        { key = "PUBLIC_OPINION_CIVIL_RESISTANCE",   label = "CIVIL_RESISTANCE",   fallback = 2 },
        { key = "PUBLIC_OPINION_REVOLUTIONARY_WAVE", label = "REVOLUTIONARY_WAVE", fallback = 3 },
    }
    for _, item in ipairs(names) do
        local enumVal = (PublicOpinionTypes ~= nil and PublicOpinionTypes[item.key]) or item.fallback
        if opinionId == enumVal then
            return item.label
        end
    end
    return "UNKNOWN"
end

-- -----------------------------------------------------------------------------
-- 函数：isTradeUnit(pUnit)
-- 做什么：判断单位是否为商路单位（商队/货船）。
-- 为什么：兼容原生 pUnit:IsTrade() 与单元测试桩中通过 UnitClass/Type 标识的商路单位。
-- 输入：pUnit（Unit）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isTradeUnit(pUnit)
    if not Core.isUnitAlive(pUnit) then
        return false
    end
    local isTrade = callMethodVal(pUnit, "IsTrade")
    if type(isTrade) == "boolean" then
        return isTrade
    end
    local unitTypeStr = Core.resolveUnitTypeStr(callMethodVal(pUnit, "GetUnitType"))
    return unitTypeStr == "UNIT_CARAVAN" or unitTypeStr == "UNIT_CARGO_SHIP"
end

-- -----------------------------------------------------------------------------
-- 函数：serializeTradeRouteRow(routeRow)
-- 做什么：将引擎 GetTradeRoutes()/GetTradeRoutesToYou() 的单条表转换为规范 DTO。
-- 为什么：原生 BNW 商路金币/科研/粮/锤为放大 100 倍的整数（见 TradeRouteOverview.lua），
--         必须统一 / 100 并截断保留两位小数。
-- 输入：routeRow（table）。
-- 输出：table（__is_object = true）。
-- -----------------------------------------------------------------------------
local function serializeTradeRouteRow(routeRow)
    local fromCity = routeRow.FromCity
    local toCity = routeRow.ToCity
    local fromCityId = fromCity ~= nil and callMethodVal(fromCity, "GetID") or routeRow.FromCityID
    local toCityId = toCity ~= nil and callMethodVal(toCity, "GetID") or routeRow.ToCityID
    local fromX = fromCity ~= nil and callMethodVal(fromCity, "GetX") or routeRow.FromX
    local fromY = fromCity ~= nil and callMethodVal(fromCity, "GetY") or routeRow.FromY
    local toX = toCity ~= nil and callMethodVal(toCity, "GetX") or routeRow.ToX
    local toY = toCity ~= nil and callMethodVal(toCity, "GetY") or routeRow.ToY
    local fromCityName = routeRow.FromCityName
        or (fromCity ~= nil and callMethodVal(fromCity, "GetName"))
        or ""
    local toCityName = routeRow.ToCityName
        or (toCity ~= nil and callMethodVal(toCity, "GetName"))
        or ""

    return {
        __is_object = true,
        from_player_id = routeRow.FromID,
        to_player_id = routeRow.ToID,
        from_civ_name = tostring(routeRow.FromCiv or ""),
        to_civ_name = tostring(routeRow.ToCiv or ""),
        from_city_id = fromCityId,
        to_city_id = toCityId,
        from_city_name = tostring(fromCityName),
        to_city_name = tostring(toCityName),
        from_x = fromX,
        from_y = fromY,
        to_x = toX,
        to_y = toY,
        domain_id = routeRow.Domain,
        domain = resolveDomainName(routeRow.Domain),
        turns_left = tonumber(routeRow.TurnsLeft) or 0,
        from_gold_per_turn = Core.trunc2((tonumber(routeRow.FromGPT) or 0) / 100),
        to_gold_per_turn = Core.trunc2((tonumber(routeRow.ToGPT) or 0) / 100),
        from_science = Core.trunc2((tonumber(routeRow.FromScience) or 0) / 100),
        to_science = Core.trunc2((tonumber(routeRow.ToScience) or 0) / 100),
        from_food = Core.trunc2((tonumber(routeRow.FromFood) or 0) / 100),
        to_food = Core.trunc2((tonumber(routeRow.ToFood) or 0) / 100),
        from_production = Core.trunc2((tonumber(routeRow.FromProduction) or 0) / 100),
        to_production = Core.trunc2((tonumber(routeRow.ToProduction) or 0) / 100),
        from_religion_id = routeRow.FromReligion,
        from_religion_pressure = tonumber(routeRow.FromPressureAmount) or 0,
        to_religion_id = routeRow.ToReligion,
        to_religion_pressure = tonumber(routeRow.ToPressureAmount) or 0,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：serializeGreatWorkDetail(workIndex, activePlayerID, pActiveTeam)
-- 做什么：通过 Game.GetGreatWork* 系列只读接口构造单件巨作详情（未遇创作者脱敏）。
-- 为什么：统一己方巨作槽位与跨国可交换巨作的字段口径。
-- 输入：workIndex（int）、activePlayerID（int）、pActiveTeam（Team）。
-- 输出：table | nil（workIndex < 0 时返回 nil）。
-- -----------------------------------------------------------------------------
local function serializeGreatWorkDetail(workIndex, activePlayerID, pActiveTeam)
    if not Core.isInteger(workIndex) or workIndex < 0 or Game == nil then
        return nil
    end
    local gwTypeId = Game.GetGreatWorkType ~= nil and select(2, pcall(Game.GetGreatWorkType, workIndex)) or nil
    local gwClassId = Game.GetGreatWorkClass ~= nil and select(2, pcall(Game.GetGreatWorkClass, workIndex)) or nil
    local gwNameKey = Game.GetGreatWorkName ~= nil and select(2, pcall(Game.GetGreatWorkName, workIndex)) or nil
    local gwCreatorId = Game.GetGreatWorkCreator ~= nil and select(2, pcall(Game.GetGreatWorkCreator, workIndex)) or nil
    local gwEraId = Game.GetGreatWorkEra ~= nil and select(2, pcall(Game.GetGreatWorkEra, workIndex)) or nil
    local gwEraShortKey = Game.GetGreatWorkEraShort ~= nil and select(2, pcall(Game.GetGreatWorkEraShort, workIndex)) or nil

    local creatorMet = isPlayerMetOrSelf(activePlayerID, pActiveTeam, gwCreatorId)
    local pCreator = (Players ~= nil and Core.isInteger(gwCreatorId) and gwCreatorId >= 0) and Players[gwCreatorId] or nil

    return {
        __is_object = true,
        work_index = workIndex,
        great_work_type_id = gwTypeId,
        great_work_type = Core.resolveRowType(GameInfo and GameInfo.GreatWorks, gwTypeId) or "",
        great_work_class_id = gwClassId,
        great_work_class = Core.resolveRowType(GameInfo and GameInfo.GreatWorkClasses, gwClassId) or "",
        name = Core.safeLocale(gwNameKey),
        creator_player_id = creatorMet and gwCreatorId or nil,
        creator_civ_name = getSafeCivName(pCreator, creatorMet),
        era_id = gwEraId,
        era_type = Core.resolveRowType(GameInfo and GameInfo.Eras, gwEraId) or "",
        era_short = Core.safeLocale(gwEraShortKey),
    }
end

-- -----------------------------------------------------------------------------
-- 函数：computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, evalFn)
-- 做什么：按 Demographics.lua 同源口径计算 F9 单项人口统计指标（极值/均值/排名）。
-- 为什么：极值数值与均值在原生 F9 面板中公开，但极值归属文明若未遇见必须脱敏。
-- 输入：activePlayerID（int）、pActiveTeam（Team）、majorIds（int[]）、evalFn(playerID)->number。
-- 输出：table（__is_object = true）。
-- -----------------------------------------------------------------------------
local function computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, evalFn)
    local myVal = Core.trunc2(evalFn(activePlayerID) or 0)
    local bestVal = nil
    local bestId = nil
    local worstVal = nil
    local worstId = nil
    local sumVal = 0
    local count = 0
    local rank = 1

    for _, pid in ipairs(majorIds) do
        local v = evalFn(pid) or 0
        count = count + 1
        sumVal = sumVal + v
        if bestVal == nil or v > bestVal then
            bestVal = v
            bestId = pid
        end
        if worstVal == nil or v < worstVal then
            worstVal = v
            worstId = pid
        end
        if pid ~= activePlayerID and v > myVal then
            rank = rank + 1
        end
    end

    local avgVal = count > 0 and Core.trunc2(sumVal / count) or 0
    local bestMet = isPlayerMetOrSelf(activePlayerID, pActiveTeam, bestId)
    local worstMet = isPlayerMetOrSelf(activePlayerID, pActiveTeam, worstId)
    local pBest = (bestId ~= nil and Players ~= nil) and Players[bestId] or nil
    local pWorst = (worstId ~= nil and Players ~= nil) and Players[worstId] or nil

    return {
        __is_object = true,
        value = myVal,
        rank = rank,
        total_civs = count,
        best_value = Core.trunc2(bestVal or 0),
        best_player_id = bestMet and bestId or nil,
        best_civ_name = getSafeCivName(pBest, bestMet),
        average_value = avgVal,
        worst_value = Core.trunc2(worstVal or 0),
        worst_player_id = worstMet and worstId or nil,
        worst_civ_name = getSafeCivName(pWorst, worstMet),
    }
end

-- -----------------------------------------------------------------------------
-- 第 2 节：5 项 WP-E 公开世界特色系统查询接口（挂载至 CAB_Collector）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetTradeRoutesOverview(activePlayerID, optionalUnitID)
-- 做什么：采集己方商路槽位、现行内外商路、空闲商路单位；若指定 optionalUnitID，
--         额外枚举该商队/货船的全部合法目标路线报价单（金/科/粮/锤/宗教压力）与可换母城。
-- 为什么：完整对齐原生 TradeRouteOverview / ChooseInternationalTradeRoutePopup /
--         ChooseTradeUnitNewHome，为智能体商路规划提供 100% 人类等价态势。
-- 输入：activePlayerID（int）、optionalUnitID（可选 int）。
-- 输出：结构化商路总览 DTO 或错误 DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetTradeRoutesOverview(activePlayerID, optionalUnitID)
    local pPlayer, errMsg = Core.isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return Core.makeErrorDto(errMsg)
    end
    if optionalUnitID ~= nil and (not Core.isInteger(optionalUnitID) or optionalUnitID < 0) then
        return Core.makeErrorDto("Invalid optionalUnitID")
    end

    local numUsed = Core.safeNumberMethod(pPlayer, "GetNumInternationalTradeRoutesUsed", 0)
    local numAvail = Core.safeNumberMethod(pPlayer, "GetNumInternationalTradeRoutesAvailable", 0)

    local activeRoutes = {}
    local rawRoutes = callMethodVal(pPlayer, "GetTradeRoutes")
    if type(rawRoutes) == "table" then
        for _, row in ipairs(rawRoutes) do
            if type(row) == "table" then
                table.insert(activeRoutes, serializeTradeRouteRow(row))
            end
        end
    end

    local incomingRoutes = {}
    local rawIncoming = callMethodVal(pPlayer, "GetTradeRoutesToYou")
    if type(rawIncoming) == "table" then
        for _, row in ipairs(rawIncoming) do
            if type(row) == "table" then
                table.insert(incomingRoutes, serializeTradeRouteRow(row))
            end
        end
    end

    local tradeUnits = {}
    local targetUnit = nil
    if pPlayer.Units ~= nil then
        for pUnit in pPlayer:Units() do
            if isTradeUnit(pUnit) then
                local uid = pUnit:GetID()
                local ux = pUnit:GetX()
                local uy = pUnit:GetY()
                local pPlot = Map ~= nil and Map.GetPlot ~= nil and Map.GetPlot(ux, uy) or nil
                local pCity = pPlot ~= nil and callMethodVal(pPlot, "GetPlotCity") or nil
                local domainId = callMethodVal(pUnit, "GetDomainType")
                table.insert(tradeUnits, {
                    __is_object = true,
                    unit_id = uid,
                    unit_type = Core.resolveUnitTypeStr(callMethodVal(pUnit, "GetUnitType")),
                    domain_id = domainId,
                    domain = resolveDomainName(domainId),
                    x = ux,
                    y = uy,
                    home_city_id = pCity ~= nil and pCity:GetID() or nil,
                    home_city_name = pCity ~= nil and (pCity:GetName() or "") or "",
                    is_ready_to_move = callMethodVal(pUnit, "IsReadyToMove") == true,
                    moves_left = Core.trunc2(Core.safeNumberMethod(pUnit, "GetMoves", 0) / Core.getMoveDenominator()),
                })
                if optionalUnitID ~= nil and uid == optionalUnitID then
                    targetUnit = pUnit
                end
            end
        end
    end

    local potentialDestinations = {}
    local potentialHomeCities = {}
    local queriedUnitId = nil

    if optionalUnitID ~= nil then
        if targetUnit == nil then
            return Core.makeErrorDto("Trade unit not found or not a trade unit: " .. tostring(optionalUnitID))
        end
        queriedUnitId = optionalUnitID
        local maxMajor = getMaxMajorCivs()
        local rawSpots = callMethodVal(pPlayer, "GetPotentialInternationalTradeRouteDestinations", targetUnit)
        if type(rawSpots) == "table" then
            for _, v in ipairs(rawSpots) do
                if type(v) == "table" and Core.isInteger(v.X) and Core.isInteger(v.Y) then
                    local pPlot = Map ~= nil and Map.GetPlot ~= nil and Map.GetPlot(v.X, v.Y) or nil
                    local pTargetCity = pPlot ~= nil and callMethodVal(pPlot, "GetPlotCity") or nil
                    local targetOwnerId = pTargetCity ~= nil and pTargetCity:GetOwner() or v.ToID
                    local pTargetOwner = (Players ~= nil and targetOwnerId ~= nil) and Players[targetOwnerId] or nil
                    local category = "MAJOR_CIV"
                    if targetOwnerId == activePlayerID then
                        category = "DOMESTIC"
                    elseif Core.isInteger(targetOwnerId) and targetOwnerId >= maxMajor then
                        category = "CITY_STATE"
                    end

                    local myGold, theirGold = 0, 0
                    local mySci, theirSci = 0, 0
                    local myFood, theirFood = 0, 0
                    local myProd, theirProd = 0, 0
                    local yFood = (YieldTypes ~= nil and YieldTypes.YIELD_FOOD) or 0
                    local yProd = (YieldTypes ~= nil and YieldTypes.YIELD_PRODUCTION) or 1
                    local yGold = (YieldTypes ~= nil and YieldTypes.YIELD_GOLD) or 2
                    local ySci = (YieldTypes ~= nil and YieldTypes.YIELD_SCIENCE) or 3

                    if type(v.Yields) == "table" then
                        for j, u in ipairs(v.Yields) do
                            local yIdx = j - 1
                            local mine = (type(u) == "table" and tonumber(u.Mine)) or 0
                            local theirs = (type(u) == "table" and tonumber(u.Theirs)) or 0
                            if yIdx == yGold then
                                myGold = Core.trunc2(mine / 100)
                                theirGold = Core.trunc2(theirs / 100)
                            elseif yIdx == ySci then
                                mySci = Core.trunc2(mine / 100)
                                theirSci = Core.trunc2(theirs / 100)
                            elseif yIdx == yFood then
                                myFood = Core.trunc2(mine / 100)
                                theirFood = Core.trunc2(theirs / 100)
                            elseif yIdx == yProd then
                                myProd = Core.trunc2(mine / 100)
                                theirProd = Core.trunc2(theirs / 100)
                            end
                        end
                    end

                    table.insert(potentialDestinations, {
                        __is_object = true,
                        target_x = v.X,
                        target_y = v.Y,
                        target_city_id = pTargetCity ~= nil and pTargetCity:GetID() or nil,
                        target_city_name = pTargetCity ~= nil and (pTargetCity:GetName() or "") or tostring(v.ToCityName or ""),
                        target_owner_id = targetOwnerId,
                        target_civ_name = getSafeCivName(pTargetOwner, true),
                        category = category,
                        trade_connection_type_id = v.TradeConnectionType,
                        trade_connection_type = resolveTradeConnectionName(v.TradeConnectionType),
                        domain_id = v.eDomain or callMethodVal(targetUnit, "GetDomainType"),
                        domain = resolveDomainName(v.eDomain or callMethodVal(targetUnit, "GetDomainType")),
                        my_gold = myGold,
                        their_gold = theirGold,
                        my_science = mySci,
                        their_science = theirSci,
                        my_food = myFood,
                        their_food = theirFood,
                        my_production = myProd,
                        their_production = theirProd,
                        from_religion_id = v.FromReligion,
                        from_pressure = tonumber(v.FromPressureAmount) or 0,
                        to_religion_id = v.ToReligion,
                        to_pressure = tonumber(v.ToPressureAmount) or 0,
                    })
                end
            end
        end

        local curX = targetUnit:GetX()
        local curY = targetUnit:GetY()
        local isSeaUnit = resolveDomainName(callMethodVal(targetUnit, "GetDomainType")) == "SEA"
        if pPlayer.Cities ~= nil then
            for pCity in pPlayer:Cities() do
                if pCity ~= nil then
                    local cx = pCity:GetX()
                    local cy = pCity:GetY()
                    if cx ~= curX or cy ~= curY then
                        local coastalOk = (not isSeaUnit) or (callMethodVal(pCity, "IsCoastal") == true)
                        if coastalOk then
                            table.insert(potentialHomeCities, {
                                __is_object = true,
                                city_id = pCity:GetID(),
                                name = pCity:GetName() or "",
                                x = cx,
                                y = cy,
                                is_coastal = callMethodVal(pCity, "IsCoastal") == true,
                            })
                        end
                    end
                end
            end
        end
    end

    return {
        __is_object = true,
        num_routes_used = numUsed,
        num_routes_available = numAvail,
        active_routes = activeRoutes,
        incoming_routes = incomingRoutes,
        trade_units = tradeUnits,
        queried_unit_id = queriedUnitId,
        potential_destinations = potentialDestinations,
        potential_home_cities = potentialHomeCities,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetEspionageOverview(activePlayerID)
-- 做什么：采集间谍/外交官完整态势、可派驻城市池、密谋情报、可分享密谋与待偷科技池。
-- 为什么：对齐原生 EspionageOverview.lua 与 TechPopup.lua，支撑间谍调动、城邦政变、
--         分享密谋以及消除 ENDTURN_BLOCKING_STEAL_TECH 硬阻塞。
-- 输入：activePlayerID（int）。
-- 输出：结构化间谍总览 DTO 或错误 DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetEspionageOverview(activePlayerID)
    local pPlayer, errMsg = Core.isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return Core.makeErrorDto(errMsg)
    end
    local activeTeamId = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeamId ~= nil) and Teams[activeTeamId] or nil
    local pActiveTeamTechs = pActiveTeam ~= nil and callMethodVal(pActiveTeam, "GetTeamTechs") or nil

    local espionageEnabled = true
    if Game ~= nil and Game.IsOption ~= nil then
        local noEspKey = (GameOptionTypes ~= nil and GameOptionTypes.GAMEOPTION_NO_ESPIONAGE) or "GAMEOPTION_NO_ESPIONAGE"
        local okOpt, disabled = pcall(Game.IsOption, noEspKey)
        if okOpt and disabled == true then
            espionageEnabled = false
        end
    end

    local spies = {}
    local rawSpies = callMethodVal(pPlayer, "GetEspionageSpies")
    if type(rawSpies) == "table" then
        for i, v in ipairs(rawSpies) do
            if type(v) == "table" then
                local agentIndex = Core.isInteger(v.AgentID) and v.AgentID or (i - 1)
                local cityX = v.CityX
                local cityY = v.CityY
                local pCity = nil
                local cityOwnerId = nil
                if Core.isInteger(cityX) and Core.isInteger(cityY) and cityX >= 0 and cityY >= 0
                    and Map ~= nil and Map.GetPlot ~= nil then
                    local pPlot = Map.GetPlot(cityX, cityY)
                    if pPlot ~= nil then
                        pCity = callMethodVal(pPlot, "GetPlotCity")
                        if pCity ~= nil then
                            cityOwnerId = pCity:GetOwner()
                        end
                    end
                end

                local canStageCoup = false
                local coupChance = 0
                if pCity ~= nil and cityOwnerId ~= nil and Players ~= nil and Players[cityOwnerId] ~= nil then
                    local pCityOwner = Players[cityOwnerId]
                    local isMinor = callMethodVal(pCityOwner, "IsMinorCiv") == true
                    if isMinor then
                        local allyId = callMethodVal(pCityOwner, "GetAlly")
                        if Core.isInteger(allyId) and allyId >= 0 and allyId ~= activePlayerID then
                            canStageCoup = true
                            coupChance = Core.safeNumberMethod(pPlayer, "GetCoupChanceOfSuccess", 0, pCity)
                        end
                    end
                end

                table.insert(spies, {
                    __is_object = true,
                    agent_index = agentIndex,
                    name = Core.safeLocale(v.Name),
                    rank = tonumber(v.Rank) or 0,
                    rank_name = Core.safeLocale(v.Rank),
                    state_key = tostring(v.State or ""),
                    state_text = Core.safeLocale(v.State),
                    turns_left = tonumber(v.TurnsLeft) or -1,
                    is_diplomat = v.IsDiplomat == true,
                    city_x = cityX,
                    city_y = cityY,
                    city_id = pCity ~= nil and pCity:GetID() or nil,
                    city_name = pCity ~= nil and (pCity:GetName() or "") or "",
                    city_owner_id = cityOwnerId,
                    can_stage_coup = canStageCoup,
                    coup_chance = coupChance,
                })
            end
        end
    end

    local cityTargets = {}
    local rawCities = callMethodVal(pPlayer, "GetEspionageCityStatus")
    if type(rawCities) == "table" then
        for _, v in ipairs(rawCities) do
            if type(v) == "table" then
                local ownerId = v.PlayerID
                local pOwner = (Players ~= nil and ownerId ~= nil) and Players[ownerId] or nil
                local isMajor = ownerId ~= nil and ownerId < getMaxMajorCivs()
                local isAtWar = (ownerId ~= nil and ownerId ~= activePlayerID)
                    and Core.isTeamAtWarWithPlayer(pActiveTeam, ownerId)
                local canBeDiplomat = isMajor
                    and ownerId ~= activePlayerID
                    and (v.IsCapital == true)
                    and (not isAtWar)
                table.insert(cityTargets, {
                    __is_object = true,
                    player_id = ownerId,
                    civ_name = getSafeCivName(pOwner, true),
                    city_id = v.CityID,
                    city_name = Core.safeLocale(v.Name),
                    potential = tonumber(v.Potential) or 0,
                    population = tonumber(v.Population) or 0,
                    is_capital = v.IsCapital == true,
                    has_spy = v.HasSpy == true,
                    can_be_diplomat = canBeDiplomat,
                })
            end
        end
    end

    local intrigueMessages = {}
    local rawIntrigues = callMethodVal(pPlayer, "GetIntrigueMessages")
    if type(rawIntrigues) == "table" then
        for _, v in ipairs(rawIntrigues) do
            if type(v) == "table" then
                table.insert(intrigueMessages, {
                    __is_object = true,
                    discovering_player_id = v.DiscoveringPlayer,
                    turn = tonumber(v.Turn) or 0,
                    message = tostring(v.Message or ""),
                })
            end
        end
    end

    local shareableIntrigues = {}
    local pendingStealTechs = {}
    local maxMajor = getMaxMajorCivs()
    if Players ~= nil then
        for otherId = 0, maxMajor - 1 do
            if otherId ~= activePlayerID and isPlayerMetOrSelf(activePlayerID, pActiveTeam, otherId) then
                local pOther = Players[otherId]
                if pOther ~= nil and pOther:IsAlive() == true then
                    -- 可向对方分享的最近密谋
                    if pPlayer.GetRecentIntrigueInfo ~= nil then
                        local okInt, plotterId, intrigueType = pcall(function()
                            return pPlayer:GetRecentIntrigueInfo(otherId)
                        end)
                        if okInt and Core.isInteger(plotterId) and plotterId >= 0 then
                            table.insert(shareableIntrigues, {
                                __is_object = true,
                                target_player_id = otherId,
                                target_civ_name = getSafeCivName(pOther, true),
                                plotter_player_id = plotterId,
                                intrigue_type = intrigueType,
                            })
                        end
                    end

                    -- 待偷取科技候选项（消除 ENDTURN_BLOCKING_STEAL_TECH）
                    local numToSteal = Core.safeNumberMethod(pPlayer, "GetNumTechsToSteal", 0, otherId)
                    if numToSteal > 0 then
                        local otherTeamId = callMethodVal(pOther, "GetTeam")
                        local pOtherTeam = (Teams ~= nil and otherTeamId ~= nil) and Teams[otherTeamId] or nil
                        local pOtherTeamTechs = pOtherTeam ~= nil and callMethodVal(pOtherTeam, "GetTeamTechs") or nil
                        local stealableTechs = {}
                        if GameInfo ~= nil and GameInfo.Technologies ~= nil and pOtherTeamTechs ~= nil then
                            for row in GameInfo.Technologies() do
                                local techId = row.ID
                                local otherHas = callMethodVal(pOtherTeamTechs, "HasTech", techId) == true
                                local weHave = pActiveTeamTechs ~= nil
                                    and (callMethodVal(pActiveTeamTechs, "HasTech", techId) == true)
                                local canRes = callMethodVal(pPlayer, "CanResearch", techId) == true
                                if otherHas and (not weHave) and canRes then
                                    table.insert(stealableTechs, {
                                        __is_object = true,
                                        tech_id = techId,
                                        tech_type = tostring(row.Type or ""),
                                        name = Core.safeLocale(row.Description),
                                        cost = tonumber(row.Cost) or 0,
                                    })
                                end
                            end
                        end
                        table.insert(pendingStealTechs, {
                            __is_object = true,
                            target_player_id = otherId,
                            target_civ_name = getSafeCivName(pOther, true),
                            num_techs_to_steal = numToSteal,
                            stealable_techs = stealableTechs,
                        })
                    end
                end
            end
        end
    end

    return {
        __is_object = true,
        espionage_enabled = espionageEnabled,
        spies = spies,
        city_targets = cityTargets,
        intrigue_messages = intrigueMessages,
        shareable_intrigues = shareableIntrigues,
        pending_steal_techs = pendingStealTechs,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetWorldCongressOverview(activePlayerID)
-- 做什么：采集世界议会完整态势（成立态、东道主、倒计时、代表票数、生效决议、
--         待表决提案及投票可选项、可提交颁布/废除提案池、世界工程进度）。
-- 为什么：对齐原生 LeagueOverview.lua，支撑提案与投票以消除
--         ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS / VOTES 硬阻塞。
-- 输入：activePlayerID（int）。
-- 输出：结构化世界议会 DTO 或错误 DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetWorldCongressOverview(activePlayerID)
    local pPlayer, errMsg = Core.isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return Core.makeErrorDto(errMsg)
    end
    local activeTeamId = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeamId ~= nil) and Teams[activeTeamId] or nil

    local pLeague = nil
    if Game ~= nil and Game.GetActiveLeague ~= nil then
        local okL, resL = pcall(Game.GetActiveLeague)
        if okL then
            pLeague = resL
        end
    end

    if pLeague == nil then
        return {
            __is_object = true,
            league_founded = false,
            league_id = nil,
            league_name = "",
            is_united_nations = false,
            host_player_id = nil,
            turns_until_session = -1,
            turns_until_victory_session = -1,
            my_remaining_votes = 0,
            my_spent_votes = 0,
            my_remaining_proposals = 0,
            can_propose_now = false,
            members = {},
            active_resolutions = {},
            pending_proposals = {},
            proposable_enact_resolutions = {},
            proposable_repeal_resolutions = {},
            world_projects = {},
        }
    end

    local leagueId = callMethodVal(pLeague, "GetID")
    local leagueName = callMethodVal(pLeague, "GetName") or ""
    local isUN = (Game ~= nil and Game.IsUnitedNationsActive ~= nil)
        and (select(2, pcall(Game.IsUnitedNationsActive)) == true) or false
    local hostPlayerId = callMethodVal(pLeague, "GetHostMember")
    local turnsUntilSession = Core.safeNumberMethod(pLeague, "GetTurnsUntilSession", -1)
    local turnsUntilVictory = isUN and Core.safeNumberMethod(pLeague, "GetTurnsUntilVictorySession", -1) or -1
    local myRemVotes = Core.safeNumberMethod(pLeague, "GetRemainingVotesForMember", 0, activePlayerID)
    local mySpentVotes = Core.safeNumberMethod(pLeague, "GetSpentVotesForMember", 0, activePlayerID)
    local myRemProposals = Core.safeNumberMethod(pLeague, "GetRemainingProposalsForMember", 0, activePlayerID)
    local canProposeNow = (callMethodVal(pLeague, "CanPropose", activePlayerID) == true) or (myRemProposals > 0)

    -- 各成员国票数摘要
    local members = {}
    local maxMajor = getMaxMajorCivs()
    if Players ~= nil then
        for pid = 0, maxMajor - 1 do
            local pOther = Players[pid]
            if pOther ~= nil and pOther:IsAlive() == true then
                local isMember = callMethodVal(pLeague, "IsMember", pid)
                if isMember ~= false then
                    local met = isPlayerMetOrSelf(activePlayerID, pActiveTeam, pid)
                    local remV = Core.safeNumberMethod(pLeague, "GetRemainingVotesForMember", 0, pid)
                    local spentV = Core.safeNumberMethod(pLeague, "GetSpentVotesForMember", 0, pid)
                    table.insert(members, {
                        __is_object = true,
                        player_id = met and pid or nil,
                        civ_name = getSafeCivName(pOther, met),
                        is_host = (pid == hostPlayerId),
                        total_votes = remV + spentV,
                        remaining_votes = remV,
                        spent_votes = spentV,
                    })
                end
            end
        end
    end

    -- 辅助：展开决议决策选项（VoterDecision / ProposerDecision）
    local function collectDecisionChoices(decisionTypeName)
        if type(decisionTypeName) ~= "string" or decisionTypeName == ""
            or decisionTypeName == "RESOLUTION_DECISION_NONE"
            or decisionTypeName == "RESOLUTION_DECISION_YES_OR_NO" then
            return {}
        end
        local decRow = GameInfo ~= nil and GameInfo.ResolutionDecisions ~= nil
            and GameInfo.ResolutionDecisions[decisionTypeName] or nil
        if decRow == nil or decRow.ID == nil then
            return {}
        end
        local rawChoices = callMethodVal(pLeague, "GetChoicesForDecision", decRow.ID, activePlayerID)
        local out = {}
        if type(rawChoices) == "table" then
            for _, cid in ipairs(rawChoices) do
                local txt = callMethodVal(pLeague, "GetTextForChoice", decRow.ID, cid) or ""
                table.insert(out, {
                    __is_object = true,
                    choice_id = cid,
                    text = tostring(txt),
                })
            end
        end
        return out
    end

    -- 生效决议 & 可提废除决议
    local activeResolutions = {}
    local proposableRepeal = {}
    local rawActive = callMethodVal(pLeague, "GetActiveResolutions")
    if type(rawActive) == "table" then
        for _, t in ipairs(rawActive) do
            if type(t) == "table" then
                local resId = t.ID
                local resType = t.Type
                local choice = t.ProposerDecision or -1
                local canRepeal = callMethodVal(pLeague, "CanProposeRepeal", resId, activePlayerID) == true
                local name = callMethodVal(pLeague, "GetResolutionName", resType, resId, choice, false)
                    or Core.resolveRowType(GameInfo and GameInfo.Resolutions, resType) or ""
                local entry = {
                    __is_object = true,
                    resolution_id = resId,
                    resolution_type_id = resType,
                    resolution_type = Core.resolveRowType(GameInfo and GameInfo.Resolutions, resType) or "",
                    name = tostring(name),
                    choice_data = choice,
                    can_propose_repeal = canRepeal,
                }
                table.insert(activeResolutions, entry)
                if canRepeal then
                    table.insert(proposableRepeal, entry)
                end
            end
        end
    end

    -- 待表决提案（颁布/废除及搁置项）
    local pendingProposals = {}
    local function appendProposals(rawList, direction, onHold)
        if type(rawList) ~= "table" then
            return
        end
        for _, v in ipairs(rawList) do
            if type(v) == "table" then
                local resType = v.Type
                local resRow = (GameInfo ~= nil and GameInfo.Resolutions ~= nil) and GameInfo.Resolutions[resType] or nil
                local voterDec = resRow ~= nil and resRow.VoterDecision or "RESOLUTION_DECISION_YES_OR_NO"
                local choice = v.ProposerDecision or -1
                local name = callMethodVal(pLeague, "GetResolutionName", resType, v.ID, choice, false)
                    or (resRow ~= nil and resRow.Type) or ""
                table.insert(pendingProposals, {
                    __is_object = true,
                    resolution_id = v.ID,
                    resolution_type_id = resType,
                    resolution_type = (resRow ~= nil and resRow.Type) or "",
                    direction = direction,
                    on_hold = onHold == true,
                    proposer_player_id = v.ProposalPlayer,
                    proposer_choice = choice,
                    voter_decision = tostring(voterDec),
                    voter_choices = collectDecisionChoices(voterDec),
                    name = tostring(name),
                })
            end
        end
    end
    appendProposals(callMethodVal(pLeague, "GetEnactProposals"), "ENACT", false)
    appendProposals(callMethodVal(pLeague, "GetRepealProposals"), "REPEAL", false)
    appendProposals(callMethodVal(pLeague, "GetEnactProposalsOnHold"), "ENACT", true)
    appendProposals(callMethodVal(pLeague, "GetRepealProposalsOnHold"), "REPEAL", true)

    -- 可提交颁布提案池
    local proposableEnact = {}
    local rawInactive = callMethodVal(pLeague, "GetInactiveResolutions")
    if type(rawInactive) == "table" then
        for _, t in ipairs(rawInactive) do
            local resType = (type(t) == "table") and t.Type or t
            if resType ~= nil and callMethodVal(pLeague, "CanProposeEnactAnyChoice", resType, activePlayerID) == true then
                local resRow = (GameInfo ~= nil and GameInfo.Resolutions ~= nil) and GameInfo.Resolutions[resType] or nil
                local propDec = resRow ~= nil and resRow.ProposerDecision or "RESOLUTION_DECISION_NONE"
                local allChoices = collectDecisionChoices(propDec)
                local validChoices = {}
                for _, ch in ipairs(allChoices) do
                    if callMethodVal(pLeague, "CanProposeEnact", resType, activePlayerID, ch.choice_id) == true then
                        table.insert(validChoices, ch)
                    end
                end
                table.insert(proposableEnact, {
                    __is_object = true,
                    resolution_type_id = resType,
                    resolution_type = (resRow ~= nil and resRow.Type) or "",
                    name = resRow ~= nil and Core.safeLocale(resRow.Description) or "",
                    proposer_decision = tostring(propDec),
                    valid_choices = validChoices,
                })
            end
        end
    end

    -- 世界工程进度（如世界博览会、国际运动会、国际空间站）
    local worldProjects = {}
    if GameInfo ~= nil and GameInfo.LeagueProjects ~= nil then
        for row in GameInfo.LeagueProjects() do
            local projId = row.ID
            local isActive = callMethodVal(pLeague, "IsProjectActive", projId) == true
            local isComplete = callMethodVal(pLeague, "IsProjectComplete", projId) == true
            if isActive or isComplete then
                table.insert(worldProjects, {
                    __is_object = true,
                    project_id = projId,
                    project_type = tostring(row.Type or ""),
                    name = Core.safeLocale(row.Description),
                    is_active = isActive,
                    is_complete = isComplete,
                    my_contribution = Core.safeNumberMethod(pLeague, "GetMemberContribution", 0, activePlayerID, projId),
                    progress_percent = Core.safeNumberMethod(pLeague, "GetProjectProgressPercent", 0, projId),
                })
            end
        end
    end

    return {
        __is_object = true,
        league_founded = true,
        league_id = leagueId,
        league_name = tostring(leagueName),
        is_united_nations = isUN,
        host_player_id = isPlayerMetOrSelf(activePlayerID, pActiveTeam, hostPlayerId) and hostPlayerId or nil,
        turns_until_session = turnsUntilSession,
        turns_until_victory_session = turnsUntilVictory,
        my_remaining_votes = myRemVotes,
        my_spent_votes = mySpentVotes,
        my_remaining_proposals = myRemProposals,
        can_propose_now = canProposeNow,
        members = members,
        active_resolutions = activeResolutions,
        pending_proposals = pendingProposals,
        proposable_enact_resolutions = proposableEnact,
        proposable_repeal_resolutions = proposableRepeal,
        world_projects = worldProjects,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetCultureAndTourismOverview(activePlayerID)
-- 做什么：采集各国旅游输出、文化影响力矩阵、意识形态公众舆论与红脸压力、
--         己方城市巨作槽位与主题化加成、以及全球已遇文明可交换巨作列表。
-- 为什么：完整对齐原生 CultureOverview.lua，支持文化胜利推进与巨作主题化运营。
-- 输入：activePlayerID（int）。
-- 输出：结构化文化与巨作总览 DTO 或错误 DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetCultureAndTourismOverview(activePlayerID)
    local pPlayer, errMsg = Core.isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return Core.makeErrorDto(errMsg)
    end
    local activeTeamId = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeamId ~= nil) and Teams[activeTeamId] or nil

    local myTourism = Core.safeNumberMethod(pPlayer, "GetTourism", 0)
    local opinionId = callMethodVal(pPlayer, "GetPublicOpinionType")
    local opinionUnhappiness = Core.safeNumberMethod(pPlayer, "GetPublicOpinionUnhappiness", 0)
    local prefIdeology = callMethodVal(pPlayer, "GetPublicOpinionPreferredIdeology")

    local influenceMatrix = {}
    local globalSwappable = {}
    local maxMajor = getMaxMajorCivs()

    if Players ~= nil then
        for otherId = 0, maxMajor - 1 do
            if otherId ~= activePlayerID and isPlayerMetOrSelf(activePlayerID, pActiveTeam, otherId) then
                local pOther = Players[otherId]
                if pOther ~= nil and pOther:IsAlive() == true then
                    local ourLevel = callMethodVal(pPlayer, "GetInfluenceLevel", otherId)
                    local theirLevel = callMethodVal(pOther, "GetInfluenceLevel", activePlayerID)
                    table.insert(influenceMatrix, {
                        __is_object = true,
                        player_id = otherId,
                        civ_name = getSafeCivName(pOther, true),
                        their_tourism = Core.safeNumberMethod(pOther, "GetTourism", 0),
                        our_influence_on_them = Core.safeNumberMethod(pPlayer, "GetInfluenceOn", 0, otherId),
                        our_influence_percent = Core.safeNumberMethod(pPlayer, "GetInfluencePercent", 0, otherId),
                        our_influence_level = resolveInfluenceLevelName(ourLevel),
                        our_tourism_modifier = Core.safeNumberMethod(pPlayer, "GetTourismModifierWith", 0, otherId),
                        their_influence_on_us = Core.safeNumberMethod(pOther, "GetInfluenceOn", 0, activePlayerID),
                        their_influence_percent = Core.safeNumberMethod(pOther, "GetInfluencePercent", 0, activePlayerID),
                        their_influence_level = resolveInfluenceLevelName(theirLevel),
                    })

                    -- 收集该已遇文明挂牌可交换的 4 类巨作
                    local swapGetters = {
                        { key = "WRITING",  fn = "GetSwappableGreatWriting" },
                        { key = "ART",      fn = "GetSwappableGreatArt" },
                        { key = "ARTIFACT", fn = "GetSwappableGreatArtifact" },
                        { key = "MUSIC",    fn = "GetSwappableGreatMusic" },
                    }
                    for _, sg in ipairs(swapGetters) do
                        local workIdx = Core.safeNumberMethod(pOther, sg.fn, -1)
                        if Core.isInteger(workIdx) and workIdx >= 0 then
                            table.insert(globalSwappable, {
                                __is_object = true,
                                owner_player_id = otherId,
                                owner_civ_name = getSafeCivName(pOther, true),
                                swap_category = sg.key,
                                work = serializeGreatWorkDetail(workIdx, activePlayerID, pActiveTeam),
                            })
                        end
                    end
                end
            end
        end
    end

    -- 己方所有城市的巨作槽位与主题化加成
    local myGreatWorkSlots = {}
    if pPlayer.Cities ~= nil and GameInfo ~= nil and GameInfo.Buildings ~= nil then
        local gwBuildings = {}
        for row in GameInfo.Buildings() do
            local slotCount = tonumber(row.GreatWorkCount) or 0
            if slotCount > 0 then
                local bClassRow = (GameInfo.BuildingClasses ~= nil and row.BuildingClass ~= nil)
                    and GameInfo.BuildingClasses[row.BuildingClass] or nil
                table.insert(gwBuildings, {
                    building_id = row.ID,
                    building_type = tostring(row.Type or ""),
                    building_name = Core.safeLocale(row.Description),
                    building_class_id = bClassRow ~= nil and bClassRow.ID or nil,
                    building_class = tostring(row.BuildingClass or ""),
                    slot_type = tostring(row.GreatWorkSlotType or ""),
                    slot_count = slotCount,
                })
            end
        end

        for pCity in pPlayer:Cities() do
            if pCity ~= nil then
                for _, bInfo in ipairs(gwBuildings) do
                    if bInfo.building_class_id ~= nil
                        and callMethodVal(pCity, "IsHasBuilding", bInfo.building_id) == true then
                        local themingBonus = Core.safeNumberMethod(pCity, "GetThemingBonus", 0, bInfo.building_class_id)
                        local slots = {}
                        for slotIdx = 0, bInfo.slot_count - 1 do
                            local workIdx = Core.safeNumberMethod(pCity, "GetBuildingGreatWork", -1, bInfo.building_class_id, slotIdx)
                            table.insert(slots, {
                                __is_object = true,
                                slot_index = slotIdx,
                                work_index = workIdx,
                                work = serializeGreatWorkDetail(workIdx, activePlayerID, pActiveTeam),
                            })
                        end
                        table.insert(myGreatWorkSlots, {
                            __is_object = true,
                            city_id = pCity:GetID(),
                            city_name = pCity:GetName() or "",
                            building_id = bInfo.building_id,
                            building_type = bInfo.building_type,
                            building_name = bInfo.building_name,
                            building_class_id = bInfo.building_class_id,
                            building_class = bInfo.building_class,
                            slot_type = bInfo.slot_type,
                            theming_bonus = themingBonus,
                            slots = slots,
                        })
                    end
                end
            end
        end
    end

    -- 己方当前挂牌槽位
    local myWriting = Core.safeNumberMethod(pPlayer, "GetSwappableGreatWriting", -1)
    local myArt = Core.safeNumberMethod(pPlayer, "GetSwappableGreatArt", -1)
    local myArtifact = Core.safeNumberMethod(pPlayer, "GetSwappableGreatArtifact", -1)
    local myMusic = Core.safeNumberMethod(pPlayer, "GetSwappableGreatMusic", -1)

    return {
        __is_object = true,
        my_tourism = myTourism,
        public_opinion_type = resolvePublicOpinionName(opinionId),
        public_opinion_unhappiness = opinionUnhappiness,
        preferred_ideology_branch_id = prefIdeology,
        influence_matrix = influenceMatrix,
        my_great_work_slots = myGreatWorkSlots,
        my_swappable_works = {
            __is_object = true,
            writing_work_index = myWriting,
            art_work_index = myArt,
            artifact_work_index = myArtifact,
            music_work_index = myMusic,
        },
        global_swappable_works = globalSwappable,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetVictoryAndDemographics(activePlayerID)
-- 做什么：采集 F9 人口统计学 8 项指标（与原生 Demographics.lua 公式同源）、
--         各国总分与 9 项得分明细、以及五大胜利条件（征服/科技/文化/外交/时间）进度。
-- 为什么：提供全局战略宏观评估依据，且严格对未遇文明脱敏名称与 ID，严守迷雾红线。
-- 输入：activePlayerID（int）。
-- 输出：结构化统计与胜利进度 DTO 或错误 DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetVictoryAndDemographics(activePlayerID)
    local pPlayer, errMsg = Core.isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return Core.makeErrorDto(errMsg)
    end
    local activeTeamId = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeamId ~= nil) and Teams[activeTeamId] or nil

    local maxMajor = getMaxMajorCivs()
    local majorIds = {}
    if Players ~= nil then
        for pid = 0, maxMajor - 1 do
            local pP = Players[pid]
            if pP ~= nil and pP:IsAlive() == true then
                table.insert(majorIds, pid)
            end
        end
    end

    local yFood = (YieldTypes ~= nil and YieldTypes.YIELD_FOOD) or 0
    local yProd = (YieldTypes ~= nil and YieldTypes.YIELD_PRODUCTION) or 1
    local writingTechId = GameInfoTypes ~= nil and GameInfoTypes.TECH_WRITING or nil
    local totalTechs = 0
    if GameInfo ~= nil and GameInfo.Technologies ~= nil then
        for _ in GameInfo.Technologies() do
            totalTechs = totalTechs + 1
        end
    end

    local demographics = {
        __is_object = true,
        population = computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, function(pid)
            return Core.safeNumberMethod(Players[pid], "GetRealPopulation", 0)
        end),
        crop_yield = computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, function(pid)
            return Core.safeNumberMethod(Players[pid], "CalculateTotalYield", 0, yFood)
        end),
        manufactured_goods = computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, function(pid)
            return Core.safeNumberMethod(Players[pid], "CalculateTotalYield", 0, yProd)
        end),
        gnp = computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, function(pid)
            return Core.safeNumberMethod(Players[pid], "CalculateGrossGold", 0)
        end),
        land = computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, function(pid)
            return Core.safeNumberMethod(Players[pid], "GetNumPlots", 0) * 10000
        end),
        soldiers = computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, function(pid)
            local might = Core.safeNumberMethod(Players[pid], "GetMilitaryMight", 0)
            return math.sqrt(math.max(0, might)) * 2000
        end),
        approval = computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, function(pid)
            local excess = Core.safeNumberMethod(Players[pid], "GetExcessHappiness", 0)
            local val = 60 + excess * 3
            if val < 0 then
                return 0
            elseif val > 100 then
                return 100
            end
            return val
        end),
        literacy = computeDemographicMetric(activePlayerID, pActiveTeam, majorIds, function(pid)
            if totalTechs <= 0 then
                return 0
            end
            local tid = callMethodVal(Players[pid], "GetTeam")
            local pT = (Teams ~= nil and tid ~= nil) and Teams[tid] or nil
            local pTT = pT ~= nil and callMethodVal(pT, "GetTeamTechs") or nil
            if pTT == nil then
                return 0
            end
            if writingTechId ~= nil and callMethodVal(pTT, "HasTech", writingTechId) ~= true then
                return 0
            end
            local cnt = 0
            for row in GameInfo.Technologies() do
                if callMethodVal(pTT, "HasTech", row.ID) == true then
                    cnt = cnt + 1
                end
            end
            return 100 * cnt / totalTechs
        end),
    }

    -- 各国得分榜（按总分降序，未遇文明脱敏）
    local scores = {}
    for _, pid in ipairs(majorIds) do
        local pP = Players[pid]
        local met = isPlayerMetOrSelf(activePlayerID, pActiveTeam, pid)
        table.insert(scores, {
            __is_object = true,
            player_id = met and pid or nil,
            is_met = met,
            civ_name = getSafeCivName(pP, met),
            leader_name = getSafeLeaderName(pP, met),
            total_score = Core.safeNumberMethod(pP, "GetScore", 0),
            score_cities = Core.safeNumberMethod(pP, "GetScoreFromCities", 0),
            score_population = Core.safeNumberMethod(pP, "GetScoreFromPopulation", 0),
            score_land = Core.safeNumberMethod(pP, "GetScoreFromLand", 0),
            score_wonders = Core.safeNumberMethod(pP, "GetScoreFromWonders", 0),
            score_techs = Core.safeNumberMethod(pP, "GetScoreFromTechs", 0),
            score_future_tech = Core.safeNumberMethod(pP, "GetScoreFromFutureTech", 0),
            score_policies = Core.safeNumberMethod(pP, "GetScoreFromPolicies", 0),
            score_great_works = Core.safeNumberMethod(pP, "GetScoreFromGreatWorks", 0),
            score_religion = Core.safeNumberMethod(pP, "GetScoreFromReligion", 0),
        })
    end
    table.sort(scores, function(a, b)
        return (a.total_score or 0) > (b.total_score or 0)
    end)

    -- 五大胜利进度
    local function isVictoryEnabled(victoryKey)
        if Game == nil or Game.IsVictoryValid == nil then
            return true
        end
        local vId = GameInfoTypes ~= nil and GameInfoTypes[victoryKey] or nil
        if vId == nil then
            return true
        end
        local okV, resV = pcall(Game.IsVictoryValid, vId)
        return okV and (resV == true)
    end

    -- 征服胜利：统计己方持有原始首都数与全局总原始首都数（不泄露敌方首都坐标）
    local myOriginalCapitals = 0
    local totalOriginalCapitals = 0
    if Players ~= nil then
        for pid = 0, maxMajor - 1 do
            local pP = Players[pid]
            if pP ~= nil and callMethodVal(pP, "IsEverAlive") == true then
                totalOriginalCapitals = totalOriginalCapitals + 1
            end
        end
    end
    if pPlayer.Cities ~= nil then
        for pCity in pPlayer:Cities() do
            if pCity ~= nil and callMethodVal(pCity, "IsOriginalCapital") == true then
                myOriginalCapitals = myOriginalCapitals + 1
            end
        end
    end

    -- 科技胜利：阿波罗计划与 6 个飞船部件（仅汇总己方与已遇文明）
    local apolloId = GameInfoTypes ~= nil and GameInfoTypes.PROJECT_APOLLO_PROGRAM or nil
    local ssPartKeys = {
        "PROJECT_SS_COCKPIT",
        "PROJECT_SS_STASIS_CHAMBER",
        "PROJECT_SS_ENGINE",
        "PROJECT_SS_BOOSTER",
    }
    local function countSpaceshipProgress(pTeamObj)
        if pTeamObj == nil then
            return false, 0
        end
        local hasApollo = apolloId ~= nil and (Core.safeNumberMethod(pTeamObj, "GetProjectCount", 0, apolloId) >= 1)
        local parts = 0
        for _, pk in ipairs(ssPartKeys) do
            local pid = GameInfoTypes ~= nil and GameInfoTypes[pk] or nil
            if pid ~= nil then
                parts = parts + Core.safeNumberMethod(pTeamObj, "GetProjectCount", 0, pid)
            end
        end
        return hasApollo, parts
    end
    local myApollo, myParts = countSpaceshipProgress(pActiveTeam)
    local scienceProgress = {}
    for _, pid in ipairs(majorIds) do
        if isPlayerMetOrSelf(activePlayerID, pActiveTeam, pid) then
            local pOther = Players[pid]
            local tid = callMethodVal(pOther, "GetTeam")
            local pT = (Teams ~= nil and tid ~= nil) and Teams[tid] or nil
            local hasA, parts = countSpaceshipProgress(pT)
            table.insert(scienceProgress, {
                __is_object = true,
                player_id = pid,
                civ_name = getSafeCivName(pOther, true),
                apollo_completed = hasA,
                spaceship_parts_completed = parts,
            })
        end
    end

    -- 文化胜利
    local numInfluential = Core.safeNumberMethod(pPlayer, "GetNumCivsInfluentialOn", 0)
    local totalOtherCivs = math.max(0, #majorIds - 1)

    -- 外交胜利
    local isUN = (Game ~= nil and Game.IsUnitedNationsActive ~= nil)
        and (select(2, pcall(Game.IsUnitedNationsActive)) == true) or false
    local votesNeeded = (Game ~= nil and Game.GetVotesNeededForDiploVictory ~= nil)
        and (select(2, pcall(Game.GetVotesNeededForDiploVictory)) or 0) or 0
    local myVotes = 0
    if Game ~= nil and Game.GetActiveLeague ~= nil then
        local okL, pL = pcall(Game.GetActiveLeague)
        if okL and pL ~= nil then
            myVotes = Core.safeNumberMethod(pL, "GetRemainingVotesForMember", 0, activePlayerID)
                + Core.safeNumberMethod(pL, "GetSpentVotesForMember", 0, activePlayerID)
        end
    end

    local currentTurn = (Game ~= nil and Game.GetGameTurn ~= nil) and (select(2, pcall(Game.GetGameTurn)) or 0) or 0
    local maxTurns = (Game ~= nil and Game.GetMaxTurns ~= nil) and (select(2, pcall(Game.GetMaxTurns)) or 0) or 0

    return {
        __is_object = true,
        current_turn = currentTurn,
        max_turns = maxTurns,
        demographics = demographics,
        scores = scores,
        victories = {
            __is_object = true,
            domination = {
                __is_object = true,
                enabled = isVictoryEnabled("VICTORY_DOMINATION"),
                my_original_capitals_controlled = myOriginalCapitals,
                total_original_capitals = totalOriginalCapitals,
            },
            science = {
                __is_object = true,
                enabled = isVictoryEnabled("VICTORY_SPACE_RACE"),
                my_apollo_completed = myApollo,
                my_spaceship_parts_completed = myParts,
                spaceship_parts_required = 6,
                known_civs_progress = scienceProgress,
            },
            cultural = {
                __is_object = true,
                enabled = isVictoryEnabled("VICTORY_CULTURAL"),
                my_civs_influential_on = numInfluential,
                civs_needed = totalOtherCivs,
                my_tourism = Core.safeNumberMethod(pPlayer, "GetTourism", 0),
            },
            diplomatic = {
                __is_object = true,
                enabled = isVictoryEnabled("VICTORY_DIPLOMATIC"),
                is_united_nations_active = isUN,
                votes_needed = votesNeeded,
                my_total_votes = myVotes,
            },
            time = {
                __is_object = true,
                enabled = isVictoryEnabled("VICTORY_TIME"),
                current_turn = currentTurn,
                max_turns = maxTurns,
            },
        },
    }
end

-- =============================================================================
-- 第 3 节：WP-F 超人类后台评判与训练特权通道（Oracle Eval Channel，独立隔离区）
-- 门禁铁律：
--   1. 严格受 CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL == true（Fail-Closed）总闸门控制，
--      未显式开启时第一步即返回错误 DTO，零触发任何无迷雾引擎 API 调用；
--   2. 与第 1~2 节常规决策采集通道完全隔离，绝不修改或放宽任何常规通道的迷雾红线；
--   3. 100% 只读、零跨调用缓存、严禁索引全局环境表。
-- =============================================================================

local ORACLE_DEFAULT_MAX_UNITS_PER_PLAYER = 100
local ORACLE_HARD_MAX_UNITS_PER_PLAYER = 300

-- -----------------------------------------------------------------------------
-- 函数：isOracleChannelEnabled()
-- 做什么：校验超人类后台评判通道总闸门是否显式开启。
-- 为什么：落实 Fail-Closed 物理隔离铁律，任何 false / nil / 非布尔值一律拒绝放行。
-- 输入：无。
-- 输出：boolean（仅当 CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL == true 时返回 true）。
-- -----------------------------------------------------------------------------
local function isOracleChannelEnabled()
    return type(CAB_Config) == "table" and CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL == true
end

-- -----------------------------------------------------------------------------
-- 函数：getMaxCivPlayers()
-- 做什么：实时读取文明玩家槽位上限（主要文明 + 城邦，默认 63，不含野蛮人槽位 63）。
-- 为什么：用于遍历全部存活城邦槽位，且不在模块顶层缓存 GameDefines。
-- 输入：无。
-- 输出：正整数。
-- -----------------------------------------------------------------------------
local function getMaxCivPlayers()
    local maxC = GameDefines and GameDefines.MAX_CIV_PLAYERS
    if type(maxC) == "number" and maxC > 0 then
        return math.floor(maxC)
    end
    return 63
end

-- -----------------------------------------------------------------------------
-- 函数：resolveGameStateName(stateId)
-- 做什么：将 Game.GetGameState() 返回的整数枚举映射为 GameStateTypes 枚举名。
-- 为什么：为外部评判器提供可读的对局终态语义（如 GAMEPLAY_GAMESTATE_ON / OVER）。
-- 输入：stateId（number | nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveGameStateName(stateId)
    if stateId == nil then
        return "UNKNOWN"
    end
    if type(GameStateTypes) == "table" then
        for k, v in pairs(GameStateTypes) do
            if v == stateId then
                return tostring(k)
            end
        end
    end
    return tostring(stateId)
end

-- -----------------------------------------------------------------------------
-- 函数：resolveVictoryTypeName(victoryId)
-- 做什么：将胜利类型整数 ID 解析为 GameInfo.Victories.Type 字符串。
-- 为什么：对局结束时向外部评判器精确报告获胜类型（征服/科技/文化/外交/时间）。
-- 输入：victoryId（number | nil）。
-- 输出：string | nil。
-- -----------------------------------------------------------------------------
local function resolveVictoryTypeName(victoryId)
    if not Core.isInteger(victoryId) or victoryId < 0 then
        return nil
    end
    if GameInfo ~= nil and GameInfo.Victories ~= nil then
        local ok, row = pcall(function() return GameInfo.Victories[victoryId] end)
        if ok and row ~= nil and type(row.Type) == "string" and row.Type ~= "" then
            return row.Type
        end
    end
    return tostring(victoryId)
end

-- -----------------------------------------------------------------------------
-- 函数：resolveEraName(eraId)
-- 做什么：将时代整数 ID 解析为 GameInfo.Eras.Type 字符串。
-- 为什么：供外部评判器直观比较各存活文明所处时代进度。
-- 输入：eraId（number | nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveEraName(eraId)
    if not Core.isInteger(eraId) or eraId < 0 then
        return "UNKNOWN"
    end
    if GameInfo ~= nil and GameInfo.Eras ~= nil then
        local ok, row = pcall(function() return GameInfo.Eras[eraId] end)
        if ok and row ~= nil and type(row.Type) == "string" and row.Type ~= "" then
            return row.Type
        end
    end
    return tostring(eraId)
end

-- -----------------------------------------------------------------------------
-- 函数：resolveApproachName(approachId)
-- 做什么：将 MajorCivApproachTypes 整数枚举解析为可读态度名。
-- 为什么：统一 AI 隐藏真实外交态度（GetMajorCivApproach）与表面猜测态度的输出格式。
-- 输入：approachId（number | nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveApproachName(approachId)
    if not Core.isInteger(approachId) or approachId < 0 then
        return "UNKNOWN"
    end
    if type(MajorCivApproachTypes) == "table" then
        for k, v in pairs(MajorCivApproachTypes) do
            if v == approachId then
                local name = tostring(k)
                local stripped = name:match("^MAJOR_CIV_APPROACH_(.+)$")
                return stripped or name
            end
        end
    end
    return tostring(approachId)
end

-- -----------------------------------------------------------------------------
-- 函数：countPlayerTechs(pTeam)
-- 做什么：统计指定队伍已掌握的科技总数。
-- 为什么：精确度量各存活文明科技研发真值，供 Reward 与技术差距评估使用。
-- 输入：pTeam（Team | nil）。
-- 输出：非负整数。
-- -----------------------------------------------------------------------------
local function countPlayerTechs(pTeam)
    if pTeam == nil or GameInfo == nil or GameInfo.Technologies == nil then
        return 0
    end
    local pTeamTechs = callMethodVal(pTeam, "GetTeamTechs")
    if pTeamTechs == nil then
        return 0
    end
    local count = 0
    for row in GameInfo.Technologies() do
        if row ~= nil and row.ID ~= nil and callMethodVal(pTeamTechs, "HasTech", row.ID) == true then
            count = count + 1
        end
    end
    return count
end

-- -----------------------------------------------------------------------------
-- 函数：countPlayerPolicies(pPlayer)
-- 做什么：统计指定文明已采纳的社会政策（含意识形态信条）总数。
-- 为什么：优先调用原生 GetNumPolicies()，缺失时回退遍历 GameInfo.Policies()。
-- 输入：pPlayer（Player | nil）。
-- 输出：非负整数。
-- -----------------------------------------------------------------------------
local function countPlayerPolicies(pPlayer)
    if pPlayer == nil then
        return 0
    end
    local direct = callMethodVal(pPlayer, "GetNumPolicies")
    if type(direct) == "number" and direct >= 0 then
        return math.floor(direct)
    end
    if GameInfo == nil or GameInfo.Policies == nil then
        return 0
    end
    local count = 0
    for row in GameInfo.Policies() do
        if row ~= nil and row.ID ~= nil and callMethodVal(pPlayer, "HasPolicy", row.ID) == true then
            count = count + 1
        end
    end
    return count
end

-- -----------------------------------------------------------------------------
-- 函数：collectOracleMapSummary(activePlayerID, pActiveTeam)
-- 做什么：全图无迷雾扫描，汇总地图尺寸、陆水格数、参考玩家探索率、野蛮人营地数、
--         自然奇观数与各国真实领土格数分布。
-- 为什么：仅在 Oracle 通道开启时运行，为后台评判器提供全局地缘态势宏观特征。
-- 输入：activePlayerID（int）、pActiveTeam（Team | nil）。
-- 输出：map_summary 结构化 DTO。
-- -----------------------------------------------------------------------------
local function collectOracleMapSummary(activePlayerID, pActiveTeam)
    local width, height = 0, 0
    if Map ~= nil and type(Map.GetGridSize) == "function" then
        local okG, w, h = pcall(Map.GetGridSize)
        if okG then
            width = tonumber(w) or 0
            height = tonumber(h) or 0
        end
    end
    local totalPlots = 0
    if Map ~= nil and type(Map.GetNumPlots) == "function" then
        local okN, n = pcall(Map.GetNumPlots)
        if okN and type(n) == "number" and n > 0 then
            totalPlots = math.floor(n)
        end
    end
    if totalPlots <= 0 and width > 0 and height > 0 then
        totalPlots = width * height
    end

    local activeTeamId = pActiveTeam ~= nil and callMethodVal(pActiveTeam, "GetID") or nil
    local campImpId = GameInfoTypes ~= nil and GameInfoTypes.IMPROVEMENT_BARBARIAN_CAMP or nil

    local landPlots = 0
    local waterPlots = 0
    local revealedPlots = 0
    local barbCampCount = 0
    local naturalWonderCount = 0
    local ownerMap = {}

    if Map ~= nil and totalPlots > 0 then
        local hasGetPlotByIndex = (type(Map.GetPlotByIndex) == "function")
        local hasGetPlot = (type(Map.GetPlot) == "function")
        for idx = 0, totalPlots - 1 do
            local pPlot = nil
            if hasGetPlotByIndex then
                local okP, pl = pcall(Map.GetPlotByIndex, idx)
                if okP then
                    pPlot = pl
                end
            elseif hasGetPlot and width > 0 then
                local px = idx % width
                local py = math.floor(idx / width)
                local okP, pl = pcall(Map.GetPlot, px, py)
                if okP then
                    pPlot = pl
                end
            end
            if pPlot ~= nil then
                if callMethodVal(pPlot, "IsWater") == true then
                    waterPlots = waterPlots + 1
                else
                    landPlots = landPlots + 1
                end
                if activeTeamId ~= nil and callMethodVal(pPlot, "IsRevealed", activeTeamId, false) == true then
                    revealedPlots = revealedPlots + 1
                end
                if campImpId ~= nil and callMethodVal(pPlot, "GetImprovementType") == campImpId then
                    barbCampCount = barbCampCount + 1
                end
                local featId = callMethodVal(pPlot, "GetFeatureType")
                if Core.isInteger(featId) and featId >= 0 and GameInfo ~= nil and GameInfo.Features ~= nil then
                    local okF, fRow = pcall(function() return GameInfo.Features[featId] end)
                    if okF and fRow ~= nil and fRow.NaturalWonder == true then
                        naturalWonderCount = naturalWonderCount + 1
                    end
                end
                local ownerId = callMethodVal(pPlot, "GetOwner")
                if Core.isInteger(ownerId) and ownerId >= 0 then
                    ownerMap[ownerId] = (ownerMap[ownerId] or 0) + 1
                end
            end
        end
    end

    local ownerCounts = {}
    for oid, cnt in pairs(ownerMap) do
        table.insert(ownerCounts, {
            __is_object = true,
            player_id = oid,
            plot_count = cnt,
        })
    end
    table.sort(ownerCounts, function(a, b)
        if a.plot_count ~= b.plot_count then
            return a.plot_count > b.plot_count
        end
        return a.player_id < b.player_id
    end)

    local exploredRatio = totalPlots > 0 and Core.trunc2(revealedPlots / totalPlots) or 0

    return {
        __is_object = true,
        width = width,
        height = height,
        total_plots = totalPlots,
        land_plots = landPlots,
        water_plots = waterPlots,
        active_player_revealed_plots = revealedPlots,
        active_player_explored_ratio = exploredRatio,
        barbarian_camp_count = barbCampCount,
        natural_wonder_count = naturalWonderCount,
        owner_plot_counts = ownerCounts,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：collectOracleMajorCivEntry(pid, pPlayer, activePlayerID, pActivePlayer, pActiveTeam, opts, pLeague)
-- 做什么：无迷雾采集单个存活主要文明的完整后台真值（身份、经济、军力、科技、政策、
--         得分、胜利进度、对参考玩家真实外交倾向，及可选城市/单位明细）。
-- 为什么：供外部评判器与 Reward 计算直接读取所有文明（含未遇 AI）真实状态。
-- 输入：目标玩家 ID/对象、参考玩家 ID/对象/队伍、裁剪选项 opts、当前议会对象 pLeague。
-- 输出：单文明真值 DTO 对象。
-- -----------------------------------------------------------------------------
local function collectOracleMajorCivEntry(pid, pPlayer, activePlayerID, pActivePlayer, pActiveTeam, opts, pLeague)
    local teamId = callMethodVal(pPlayer, "GetTeam")
    local pTeam = (Teams ~= nil and teamId ~= nil) and Teams[teamId] or nil
    local eraId = Core.safeNumberMethod(pPlayer, "GetCurrentEra", 0)

    -- 城市与原始首都统计（及可选无迷雾城市明细）
    local numCities = 0
    local totalPop = 0
    local originalCapitals = 0
    local citiesList = opts.include_cities and {} or nil
    if pPlayer.Cities ~= nil then
        for pCity in pPlayer:Cities() do
            if pCity ~= nil then
                numCities = numCities + 1
                local pop = Core.safeNumberMethod(pCity, "GetPopulation", 0)
                totalPop = totalPop + pop
                local isOrigCap = (callMethodVal(pCity, "IsOriginalCapital") == true)
                if isOrigCap then
                    originalCapitals = originalCapitals + 1
                end
                if citiesList ~= nil then
                    local maxHp = Core.getMaxCityHp(pCity)
                    local dmg = Core.safeNumberMethod(pCity, "GetDamage", 0)
                    table.insert(citiesList, {
                        __is_object = true,
                        city_id = callMethodVal(pCity, "GetID"),
                        name = tostring(callMethodVal(pCity, "GetName") or ""),
                        x = Core.safeNumberMethod(pCity, "GetX", -1),
                        y = Core.safeNumberMethod(pCity, "GetY", -1),
                        population = pop,
                        is_capital = (callMethodVal(pCity, "IsCapital") == true),
                        is_original_capital = isOrigCap,
                        is_puppet = (callMethodVal(pCity, "IsPuppet") == true),
                        hp = math.max(0, maxHp - dmg),
                        max_hp = maxHp,
                        strength = Core.safeNumberMethod(pCity, "GetStrengthValue", 0),
                    })
                end
            end
        end
    end
    if numCities == 0 then
        numCities = Core.safeNumberMethod(pPlayer, "GetNumCities", 0)
    end
    if totalPop == 0 then
        totalPop = Core.safeNumberMethod(pPlayer, "GetTotalPopulation", 0)
    end

    -- 单位统计（及可选无迷雾单位明细，受 max_units_per_player 上限截断）
    local numUnits = 0
    local combatUnits = 0
    local unitsList = opts.include_units and {} or nil
    local unitsTruncated = false
    if pPlayer.Units ~= nil then
        for pUnit in pPlayer:Units() do
            if pUnit ~= nil and Core.isUnitAlive(pUnit) then
                numUnits = numUnits + 1
                local isCombat = (callMethodVal(pUnit, "IsCombatUnit") == true)
                if isCombat then
                    combatUnits = combatUnits + 1
                end
                if unitsList ~= nil then
                    if #unitsList < opts.max_units_per_player then
                        local maxHp = Core.getMaxUnitHp(pUnit)
                        local dmg = Core.safeNumberMethod(pUnit, "GetDamage", 0)
                        local uTypeId = callMethodVal(pUnit, "GetUnitType")
                        table.insert(unitsList, {
                            __is_object = true,
                            unit_id = callMethodVal(pUnit, "GetID"),
                            unit_type = Core.resolveUnitTypeStr(uTypeId),
                            x = Core.safeNumberMethod(pUnit, "GetX", -1),
                            y = Core.safeNumberMethod(pUnit, "GetY", -1),
                            hp = math.max(0, maxHp - dmg),
                            max_hp = maxHp,
                            is_combat = isCombat,
                            strength = Core.safeNumberMethod(pUnit, "GetBaseCombatStrength", 0),
                            ranged_strength = Core.safeNumberMethod(pUnit, "GetBaseRangedCombatStrength", 0),
                        })
                    else
                        unitsTruncated = true
                    end
                end
            end
        end
    end
    if numUnits == 0 then
        numUnits = Core.safeNumberMethod(pPlayer, "GetNumUnits", 0)
    end

    -- 科技与飞船进度真值
    local techCount = countPlayerTechs(pTeam)
    local apolloId = GameInfoTypes ~= nil and GameInfoTypes.PROJECT_APOLLO_PROGRAM or nil
    local hasApollo = (pTeam ~= nil and apolloId ~= nil)
        and (Core.safeNumberMethod(pTeam, "GetProjectCount", 0, apolloId) >= 1) or false
    local ssParts = 0
    if pTeam ~= nil and GameInfoTypes ~= nil then
        local ssKeys = {
            "PROJECT_SS_COCKPIT",
            "PROJECT_SS_STASIS_CHAMBER",
            "PROJECT_SS_ENGINE",
            "PROJECT_SS_BOOSTER",
        }
        for _, pk in ipairs(ssKeys) do
            local projId = GameInfoTypes[pk]
            if projId ~= nil then
                ssParts = ssParts + Core.safeNumberMethod(pTeam, "GetProjectCount", 0, projId)
            end
        end
    end

    -- 议会票数真值
    local leagueVotes = 0
    if pLeague ~= nil then
        leagueVotes = Core.safeNumberMethod(pLeague, "GetRemainingVotesForMember", 0, pid)
            + Core.safeNumberMethod(pLeague, "GetSpentVotesForMember", 0, pid)
    end

    -- 对参考玩家的真实外交态（含隐藏真实态度 GetMajorCivApproach）
    local diploToActive = nil
    if opts.include_diplomacy_matrix and pid ~= activePlayerID then
        local activeTeamId = pActiveTeam ~= nil and callMethodVal(pActiveTeam, "GetID") or nil
        local isMet = (pActiveTeam ~= nil and teamId ~= nil)
            and (teamId == activeTeamId or callMethodVal(pActiveTeam, "IsHasMet", teamId) == true) or false
        local isAtWar = (pActiveTeam ~= nil and teamId ~= nil)
            and (callMethodVal(pActiveTeam, "IsAtWar", teamId) == true) or false
        local hasDof = (callMethodVal(pPlayer, "IsDoF", activePlayerID) == true)
        local isDenouncedUs = (callMethodVal(pPlayer, "IsDenouncedPlayer", activePlayerID) == true)
        local trueApproach = Core.safeNumberMethod(pPlayer, "GetMajorCivApproach", -1, activePlayerID)
        local approachGuess = (pActivePlayer ~= nil)
            and Core.safeNumberMethod(pActivePlayer, "GetApproachTowardsUsGuess", -1, pid) or -1
        diploToActive = {
            __is_object = true,
            is_met = isMet,
            is_at_war = isAtWar,
            has_dof = hasDof,
            is_denounced_us = isDenouncedUs,
            true_approach_id = trueApproach,
            true_approach_name = resolveApproachName(trueApproach),
            approach_guess_id = approachGuess,
            approach_guess_name = resolveApproachName(approachGuess),
        }
    end

    local entry = {
        __is_object = true,
        player_id = pid,
        team_id = teamId,
        civ_name = getSafeCivName(pPlayer, true),
        leader_name = getSafeLeaderName(pPlayer, true),
        is_human = (callMethodVal(pPlayer, "IsHuman") == true),
        is_active_player = (pid == activePlayerID),
        is_alive = true,
        era_id = eraId,
        era_name = resolveEraName(eraId),

        -- 经济与产出真值
        gold = Core.safeNumberMethod(pPlayer, "GetGold", 0),
        gold_per_turn = Core.safeNumberMethod(pPlayer, "CalculateGoldRate", 0),
        science_per_turn = Core.safeNumberMethod(pPlayer, "GetScience", 0),
        culture_per_turn = Core.safeNumberMethod(pPlayer, "GetTotalJONSCulturePerTurn", 0),
        faith = Core.safeNumberMethod(pPlayer, "GetFaith", 0),
        faith_per_turn = Core.safeNumberMethod(pPlayer, "GetTotalFaithPerTurn", 0),
        tourism = Core.safeNumberMethod(pPlayer, "GetTourism", 0),
        happiness = Core.safeNumberMethod(pPlayer, "GetHappiness", 0),
        excess_happiness = Core.safeNumberMethod(pPlayer, "GetExcessHappiness", 0),
        golden_age_turns_left = Core.safeNumberMethod(pPlayer, "GetGoldenAgeTurns", 0),

        -- 规模与军力真值
        num_cities = numCities,
        total_population = totalPop,
        real_population = Core.safeNumberMethod(pPlayer, "GetRealPopulation", 0),
        num_plots = Core.safeNumberMethod(pPlayer, "GetNumPlots", 0),
        num_units = numUnits,
        combat_unit_count = combatUnits,
        military_might = Core.safeNumberMethod(pPlayer, "GetMilitaryMight", 0),
        tech_count = techCount,
        policy_count = countPlayerPolicies(pPlayer),
        wonder_count = Core.safeNumberMethod(pPlayer, "GetNumWorldWonders", 0),
        original_capitals_controlled = originalCapitals,

        -- 得分真值
        total_score = Core.safeNumberMethod(pPlayer, "GetScore", 0),
        score_cities = Core.safeNumberMethod(pPlayer, "GetScoreFromCities", 0),
        score_population = Core.safeNumberMethod(pPlayer, "GetScoreFromPopulation", 0),
        score_land = Core.safeNumberMethod(pPlayer, "GetScoreFromLand", 0),
        score_wonders = Core.safeNumberMethod(pPlayer, "GetScoreFromWonders", 0),
        score_techs = Core.safeNumberMethod(pPlayer, "GetScoreFromTechs", 0),
        score_policies = Core.safeNumberMethod(pPlayer, "GetScoreFromPolicies", 0),
        score_religion = Core.safeNumberMethod(pPlayer, "GetScoreFromReligion", 0),
        score_great_works = Core.safeNumberMethod(pPlayer, "GetScoreFromGreatWorks", 0),

        -- 胜利进度真值
        apollo_completed = hasApollo,
        spaceship_parts_completed = ssParts,
        civs_influential_on = Core.safeNumberMethod(pPlayer, "GetNumCivsInfluentialOn", 0),
        league_votes = leagueVotes,
    }

    if diploToActive ~= nil then
        entry.diplomacy_to_active = diploToActive
    end
    if citiesList ~= nil then
        entry.cities = citiesList
    end
    if unitsList ~= nil then
        entry.units = unitsList
        entry.units_truncated = unitsTruncated
    end

    return entry
end

-- -----------------------------------------------------------------------------
-- 函数：collectOracleMinorCivs(activePlayerID, pActiveTeam)
-- 做什么：无迷雾遍历全部存活城邦，导出真实名称、盟友、影响力、交战态与城/兵规模。
-- 为什么：供外部评判器评估城邦控制力与外交胜利潜力（仅在 include_minor_civs=true 时调用）。
-- 输入：activePlayerID（int）、pActiveTeam（Team | nil）。
-- 输出：minor_civs 数组。
-- -----------------------------------------------------------------------------
local function collectOracleMinorCivs(activePlayerID, pActiveTeam)
    local result = {}
    if Players == nil then
        return result
    end
    local startId = getMaxMajorCivs()
    local endId = getMaxCivPlayers() - 1
    for minorId = startId, endId do
        local pMinor = Players[minorId]
        if pMinor ~= nil and callMethodVal(pMinor, "IsAlive") == true then
            local mTeam = callMethodVal(pMinor, "GetTeam")
            local isAtWar = (pActiveTeam ~= nil and mTeam ~= nil)
                and (callMethodVal(pActiveTeam, "IsAtWar", mTeam) == true) or false
            local allyId = Core.safeNumberMethod(pMinor, "GetAlly", -1)
            table.insert(result, {
                __is_object = true,
                player_id = minorId,
                name = getSafeCivName(pMinor, true),
                ally_id = allyId,
                active_player_influence = Core.safeNumberMethod(pMinor, "GetMinorCivFriendshipWithMajor", 0, activePlayerID),
                is_at_war_with_active = isAtWar,
                num_cities = Core.safeNumberMethod(pMinor, "GetNumCities", 0),
                num_units = Core.safeNumberMethod(pMinor, "GetNumUnits", 0),
            })
        end
    end
    return result
end

-- -----------------------------------------------------------------------------
-- 函数：buildEvalFeatures(activePlayerID, majorCivs)
-- 做什么：基于全存活主要文明真值计算供外部评判器与 Reward Shaping 直接消费的聚合特征。
-- 为什么：避免外部每次重复手写排名、领先分差与相对均值的统计逻辑，保证口径一致。
-- 输入：activePlayerID（int）、majorCivs（array）。
-- 输出：eval_features 结构化对象。
-- -----------------------------------------------------------------------------
local function buildEvalFeatures(activePlayerID, majorCivs)
    local aliveCount = #majorCivs
    local activeEntry = nil
    local sumScore = 0
    local bestRivalScore = nil
    local bestRivalMilitary = nil
    local bestRivalTech = nil
    local atWarMajorCount = 0

    for _, entry in ipairs(majorCivs) do
        sumScore = sumScore + (entry.total_score or 0)
        if entry.player_id == activePlayerID then
            activeEntry = entry
        else
            if bestRivalScore == nil or (entry.total_score or 0) > bestRivalScore then
                bestRivalScore = entry.total_score or 0
            end
            if bestRivalMilitary == nil or (entry.military_might or 0) > bestRivalMilitary then
                bestRivalMilitary = entry.military_might or 0
            end
            if bestRivalTech == nil or (entry.tech_count or 0) > bestRivalTech then
                bestRivalTech = entry.tech_count or 0
            end
            if entry.diplomacy_to_active ~= nil and entry.diplomacy_to_active.is_at_war == true then
                atWarMajorCount = atWarMajorCount + 1
            end
        end
    end

    local activeScore = activeEntry and (activeEntry.total_score or 0) or 0
    local activeMilitary = activeEntry and (activeEntry.military_might or 0) or 0
    local activeScience = activeEntry and (activeEntry.science_per_turn or 0) or 0
    local activeTech = activeEntry and (activeEntry.tech_count or 0) or 0

    local scoreRank = 1
    local militaryRank = 1
    local scienceRank = 1
    for _, entry in ipairs(majorCivs) do
        if entry.player_id ~= activePlayerID then
            if (entry.total_score or 0) > activeScore then
                scoreRank = scoreRank + 1
            end
            if (entry.military_might or 0) > activeMilitary then
                militaryRank = militaryRank + 1
            end
            if (entry.science_per_turn or 0) > activeScience then
                scienceRank = scienceRank + 1
            end
        end
    end

    local avgScore = aliveCount > 0 and (sumScore / aliveCount) or 0
    local scoreRatioToAvg = avgScore > 0 and Core.trunc2(activeScore / avgScore) or 0
    local militaryRatioToBest = (bestRivalMilitary ~= nil and bestRivalMilitary > 0)
        and Core.trunc2(activeMilitary / bestRivalMilitary) or 0

    return {
        __is_object = true,
        alive_major_count = aliveCount,
        active_score = activeScore,
        active_score_rank = scoreRank,
        score_lead_over_best_rival = (bestRivalScore ~= nil) and (activeScore - bestRivalScore) or activeScore,
        score_ratio_to_avg = scoreRatioToAvg,
        active_military_might = activeMilitary,
        military_rank = militaryRank,
        military_ratio_to_best_rival = militaryRatioToBest,
        active_science_per_turn = activeScience,
        science_rank = scienceRank,
        active_tech_count = activeTech,
        tech_lead_over_best_rival = (bestRivalTech ~= nil) and (activeTech - bestRivalTech) or activeTech,
        active_population = activeEntry and (activeEntry.total_population or 0) or 0,
        active_cities = activeEntry and (activeEntry.num_cities or 0) or 0,
        active_excess_happiness = activeEntry and (activeEntry.excess_happiness or 0) or 0,
        active_gold = activeEntry and (activeEntry.gold or 0) or 0,
        active_at_war_major_count = atWarMajorCount,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetOracleEvalSnapshot(activePlayerID, options)
-- 做什么：超人类后台评判与训练特权通道（Oracle Eval Channel）唯一只读入口。
--         仅当 CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL == true 时放行，采集全局无迷雾
--         态势摘要、所有存活文明真值、游戏终态胜负与外部 Reward 聚合特征。
-- 为什么：严格物理隔离生产决策通道与后台评判/训练采集通道，确保生产模式 100%
--         零越权泄露，同时为评估与微调提供完备、低开销的真值快照。
-- 输入：activePlayerID（int）、options（可选 table，支持按需开关各明细区块）。
-- 输出：Oracle 评判快照 DTO（含 oracle_channel = true），或错误 DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetOracleEvalSnapshot(activePlayerID, options)
    -- 1. 总闸门第一时间 Fail-Closed 拦截（关闭态零触发任何无迷雾引擎 API）
    if not isOracleChannelEnabled() then
        return Core.makeErrorDto("Oracle eval channel is disabled")
    end

    -- 2. 校验参考玩家合法性
    local pActivePlayer, errMsg = Core.isValidAlivePlayer(activePlayerID)
    if pActivePlayer == nil then
        return Core.makeErrorDto(errMsg)
    end
    local activeTeamId = callMethodVal(pActivePlayer, "GetTeam")
    local pActiveTeam = (Teams ~= nil and activeTeamId ~= nil) and Teams[activeTeamId] or nil

    -- 3. 规范化裁剪选项与上限
    local rawOpts = (type(options) == "table") and options or {}
    local maxUnits = ORACLE_DEFAULT_MAX_UNITS_PER_PLAYER
    if Core.isInteger(rawOpts.max_units_per_player) and rawOpts.max_units_per_player >= 1 then
        maxUnits = math.min(rawOpts.max_units_per_player, ORACLE_HARD_MAX_UNITS_PER_PLAYER)
    end
    local opts = {
        include_map_summary = (rawOpts.include_map_summary ~= false),
        include_cities = (rawOpts.include_cities == true),
        include_units = (rawOpts.include_units == true),
        include_minor_civs = (rawOpts.include_minor_civs == true),
        include_diplomacy_matrix = (rawOpts.include_diplomacy_matrix ~= false),
        max_units_per_player = maxUnits,
    }

    -- 4. 采集当前回合与游戏终态胜负信息
    local currentTurn = (Game ~= nil and type(Game.GetGameTurn) == "function")
        and (select(2, pcall(Game.GetGameTurn)) or 0) or 0
    local maxTurns = (Game ~= nil and type(Game.GetMaxTurns) == "function")
        and (select(2, pcall(Game.GetMaxTurns)) or 0) or 0

    local stateId = (Game ~= nil and type(Game.GetGameState) == "function")
        and select(2, pcall(Game.GetGameState)) or nil
    local stateName = resolveGameStateName(stateId)
    local winnerTeamId = -1
    if Game ~= nil and type(Game.GetWinner) == "function" then
        local okW, wVal = pcall(Game.GetWinner)
        if okW and Core.isInteger(wVal) then
            winnerTeamId = wVal
        end
    end
    local victoryId = -1
    if Game ~= nil and type(Game.GetVictory) == "function" then
        local okV, vVal = pcall(Game.GetVictory)
        if okV and Core.isInteger(vVal) then
            victoryId = vVal
        end
    end
    local gameOverEnum = (type(GameStateTypes) == "table") and GameStateTypes.GAMESTATE_OVER or nil
    local isGameOver = (winnerTeamId >= 0)
        or (gameOverEnum ~= nil and stateId == gameOverEnum)
        or (stateName == "GAMESTATE_OVER" or stateName == "GAMEPLAY_GAMESTATE_OVER")

    local gameState = {
        __is_object = true,
        state_id = stateId,
        state_name = stateName,
        is_game_over = isGameOver,
        winner_team_id = winnerTeamId,
        victory_type_id = victoryId,
        victory_type_name = resolveVictoryTypeName(victoryId),
        active_player_alive = (callMethodVal(pActivePlayer, "IsAlive") == true),
        active_player_won = (winnerTeamId >= 0 and activeTeamId ~= nil and winnerTeamId == activeTeamId),
    }

    -- 5. 按需采集全图无迷雾宏观摘要
    local mapSummary = nil
    if opts.include_map_summary then
        mapSummary = collectOracleMapSummary(activePlayerID, pActiveTeam)
    end

    -- 6. 采集全部存活主要文明无迷雾真值（按总分降序）
    local pLeague = nil
    if Game ~= nil and type(Game.GetActiveLeague) == "function" then
        local okL, leagueObj = pcall(Game.GetActiveLeague)
        if okL then
            pLeague = leagueObj
        end
    end
    local majorCivs = {}
    local maxMajor = getMaxMajorCivs()
    if Players ~= nil then
        for pid = 0, maxMajor - 1 do
            local pP = Players[pid]
            if pP ~= nil and callMethodVal(pP, "IsAlive") == true then
                table.insert(
                    majorCivs,
                    collectOracleMajorCivEntry(pid, pP, activePlayerID, pActivePlayer, pActiveTeam, opts, pLeague)
                )
            end
        end
    end
    table.sort(majorCivs, function(a, b)
        if (a.total_score or 0) ~= (b.total_score or 0) then
            return (a.total_score or 0) > (b.total_score or 0)
        end
        return a.player_id < b.player_id
    end)

    -- 7. 按需采集城邦真值与评判聚合特征
    local minorCivs = opts.include_minor_civs and collectOracleMinorCivs(activePlayerID, pActiveTeam) or nil
    local evalFeatures = buildEvalFeatures(activePlayerID, majorCivs)

    return {
        __is_object = true,
        oracle_channel = true,
        turn = currentTurn,
        max_turns = maxTurns,
        active_player_id = activePlayerID,
        game_state = gameState,
        map_summary = mapSummary,
        major_civs = majorCivs,
        minor_civs = minorCivs,
        eval_features = evalFeatures,
    }
end
