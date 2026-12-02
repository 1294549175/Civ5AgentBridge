-- =============================================================================
-- 文件：mod/Lua/CAB_Collector_Core.lua
-- 职责：CAB_Collector 信息采集层核心底座（横向拆分域 1/6）。
--       承载全部跨领域只读纯工具函数、H1~H7 共享辅助函数及 4 项基础态势查询：
--         * 纯工具：makeErrorDto / isInteger(排除 ±math.huge) / trunc2 / 常量读取 /
--                   safeLocale / isValidAlivePlayer / isUnitAlive / 枚举解析等
--         * H1~H7：SerializeUnitSummary / SerializeEnemyUnit / SerializeCitySummary /
--                  InspectPlotUnits / CanUnitMoveThrough / HasSameClassFriendlyUnit /
--                  FindGameActionIndex
--         * 基础查询：GetEmpireEconomy / GetVisibilitySummary /
--                     CaptureRevealedPlotsSet / GetEndTurnStatus
-- 依赖：由门面 CAB_InfoCollector.lua 装配调用，通过临时内部交接表
--       __CAB_Collector_Internal 向下游域子文件共享只读纯工具，零全局污染。
-- =============================================================================

local Core = __CAB_Collector_Internal
if type(Core) ~= "table" or type(CAB_Collector) ~= "table" then
    error("CAB_Collector_Core.lua must be loaded via CAB_InfoCollector.lua facade")
end

-- 第 1 节：内部只读基础工具（全部声明为 local，零状态缓存）
-- -----------------------------------------------------------------------------

-- 官方 ActionInfoPanel.lua 中 24 种回合结束阻塞枚举的确定性名称清单
local ENDTURN_BLOCKING_ENUM_NAMES = {
    "ENDTURN_BLOCKING_UNITS",
    "ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS",
    "ENDTURN_BLOCKING_UNIT_PROMOTION",
    "ENDTURN_BLOCKING_STACKED_UNITS",
    "ENDTURN_BLOCKING_RESEARCH",
    "ENDTURN_BLOCKING_FREE_TECH",
    "ENDTURN_BLOCKING_PRODUCTION",
    "ENDTURN_BLOCKING_POLICY",
    "ENDTURN_BLOCKING_FREE_POLICY",
    "ENDTURN_BLOCKING_DIPLO_VOTE",
    "ENDTURN_BLOCKING_MINOR_QUEST",
    "ENDTURN_BLOCKING_CITY_RANGE_ATTACK",
    "ENDTURN_BLOCKING_FOUND_PANTHEON",
    "ENDTURN_BLOCKING_FOUND_RELIGION",
    "ENDTURN_BLOCKING_ENHANCE_RELIGION",
    "ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF",
    "ENDTURN_BLOCKING_FAITH_GREAT_PERSON",
    "ENDTURN_BLOCKING_STEAL_TECH",
    "ENDTURN_BLOCKING_MAYA_LONG_COUNT",
    "ENDTURN_BLOCKING_FREE_ITEMS",
    "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS",
    "ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES",
    "ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY",
    "ENDTURN_BLOCKING_CHOOSE_IDEOLOGY",
}

-- -----------------------------------------------------------------------------
-- 函数：makeErrorDto(errMsg)
-- 做什么：构造统一格式的结构化错误返回表（带 __is_object = true）。
-- 为什么：遵循决策 D-06，非法入参时不抛 Lua 异常，由调用方安全识别 error 字段。
-- 输入：errMsg（英文错误说明字符串）。
-- 输出：{ __is_object = true, error = string }。
-- -----------------------------------------------------------------------------
local function makeErrorDto(errMsg)
    return {
        __is_object = true,
        error = tostring(errMsg),
    }
end

-- -----------------------------------------------------------------------------
-- 函数：isInteger(v)
-- 做什么：判断给定值是否为有限整数。
-- 为什么：拦截非数字、小数或 NaN 传入 Players[id] / Map.GetPlot(x, y) 导致未定义行为。
-- 输入：v（任意 Lua 值）。
-- 输出：布尔值。
-- -----------------------------------------------------------------------------
local function isInteger(v)
    return type(v) == "number"
        and v == v
        and v ~= math.huge
        and v ~= -math.huge
        and v == math.floor(v)
end

-- -----------------------------------------------------------------------------
-- 函数：trunc2(val)
-- 做什么：将浮点数保留两位小数向下截断，加入 1e-6 补偿抵消二进制浮点表示误差。
-- 为什么：对齐计划 §2.4 数值规范化约定，防止如 1.00 因 0.99999999 被截为 0.99。
-- 输入：val（数值）。
-- 输出：保留两位小数的数值。
-- -----------------------------------------------------------------------------
local function trunc2(val)
    return math.floor((val or 0) * 100 + 1e-6) / 100
end

-- -----------------------------------------------------------------------------
-- 函数：getMoveDenominator() / getMaxUnitHp(pUnit) / getMaxCityHp(pCity) / getMaxPlayers()
-- 做什么：实时读取 GameDefines 与对象上限常量，不在模块顶层缓存。
-- 为什么：遵循 D-05 零跨调用缓存原则，兼容自定义规则与测试桩动态覆盖 GameDefines。
-- 输入：可选的单位/城市对象。
-- 输出：正整数常量。
-- -----------------------------------------------------------------------------
local function getMoveDenominator()
    local denom = GameDefines and GameDefines.MOVE_DENOMINATOR
    if type(denom) == "number" and denom > 0 then
        return denom
    end
    return 60
end

local function getMaxUnitHp(pUnit)
    if pUnit ~= nil and pUnit.GetMaxHitPoints ~= nil then
        local ok, maxHp = pcall(function() return pUnit:GetMaxHitPoints() end)
        if ok and type(maxHp) == "number" and maxHp > 0 then
            return maxHp
        end
    end
    local defHp = GameDefines and GameDefines.MAX_HIT_POINTS
    if type(defHp) == "number" and defHp > 0 then
        return defHp
    end
    return 100
end

local function getMaxCityHp(pCity)
    if pCity ~= nil and pCity.GetMaxHitPoints ~= nil then
        local ok, maxHp = pcall(function() return pCity:GetMaxHitPoints() end)
        if ok and type(maxHp) == "number" and maxHp > 0 then
            return maxHp
        end
    end
    local defHp = GameDefines and GameDefines.MAX_CITY_HIT_POINTS
    if type(defHp) == "number" and defHp > 0 then
        return defHp
    end
    return 200
end

local function getMaxPlayers()
    local maxP = GameDefines and GameDefines.MAX_PLAYERS
    if type(maxP) == "number" and maxP > 0 then
        return maxP
    end
    return 64
end

local function getCityAttackRange()
    local rng = GameDefines and GameDefines.CITY_ATTACK_RANGE
    if type(rng) == "number" and rng > 0 then
        return math.floor(rng)
    end
    return 2
end

-- -----------------------------------------------------------------------------
-- 函数：safeLocale(textKey)
-- 做什么：通过 Locale.ConvertTextKey 安全转换本地化键；空值或空串返回空串。
-- 为什么：避免单位/城市生产名键缺失时直接传 nil 触发引擎本地化报错。
-- 输入：textKey（字符串或 nil）。
-- 输出：本地化后的字符串。
-- -----------------------------------------------------------------------------
local function safeLocale(textKey)
    if textKey == nil or textKey == "" then
        return ""
    end
    if Locale ~= nil and Locale.ConvertTextKey ~= nil then
        local ok, text = pcall(Locale.ConvertTextKey, textKey)
        if ok and text ~= nil then
            return tostring(text)
        end
    end
    return tostring(textKey)
end

-- -----------------------------------------------------------------------------
-- 函数：isValidAlivePlayer(playerID)
-- 做什么：校验 playerID 为有效整数且对应 Players[playerID] 存在并处于存活态。
-- 为什么：兼容原生 BNW 与 IGE 中 Players[i] 的三种槽位形态（存活/死玩家/nil），
--         为全部主查询接口提供一致的入参守卫。
-- 输入：playerID（玩家编号）。
-- 输出：(pPlayer, nil) 或 (nil, errMsg)。
-- -----------------------------------------------------------------------------
local function isValidAlivePlayer(playerID)
    if not isInteger(playerID) then
        return nil, "Invalid player ID: " .. tostring(playerID)
    end
    if Players == nil then
        return nil, "Players table unavailable"
    end
    local pPlayer = Players[playerID]
    if pPlayer == nil then
        return nil, "Player not found: " .. tostring(playerID)
    end
    if not pPlayer:IsAlive() then
        return nil, "Player is not alive: " .. tostring(playerID)
    end
    return pPlayer, nil
end

-- -----------------------------------------------------------------------------
-- 函数：isUnitAlive(pUnit)
-- 做什么：判定单位对象非空、未阵亡且未处于延迟死亡态。
-- 为什么：战斗结算帧及 IGE 删兵瞬间可能出现 IsDelayedDeath() 为真的幽灵单位，
--         必须在所有单位序列化与遍历入口统一过滤（§2.3）。
-- 输入：pUnit（Unit 对象或 nil）。
-- 输出：布尔值。
-- -----------------------------------------------------------------------------
local function isUnitAlive(pUnit)
    if pUnit == nil then
        return false
    end
    if pUnit:IsDead() then
        return false
    end
    if pUnit.IsDelayedDeath ~= nil then
        local ok, delayed = pcall(function() return pUnit:IsDelayedDeath() end)
        if ok and delayed == true then
            return false
        end
    end
    return true
end

-- -----------------------------------------------------------------------------
-- 函数：resolveUnitTypeStr(unitTypeId)
-- 做什么：根据单位类型整数 ID 查表返回 GameInfo.Units 中的 Type 字符串。
-- 为什么：对越界或自定义 Mod 未知单位 ID 做空表防护，避免索引 nil 崩溃。
-- 输入：unitTypeId（整数 ID）。
-- 输出：Type 字符串（回退为 tostring(unitTypeId)）。
-- -----------------------------------------------------------------------------
local function resolveUnitTypeStr(unitTypeId)
    if GameInfo ~= nil and GameInfo.Units ~= nil and unitTypeId ~= nil then
        local row = GameInfo.Units[unitTypeId]
        if row ~= nil and row.Type ~= nil then
            return row.Type
        end
    end
    return tostring(unitTypeId)
end

-- -----------------------------------------------------------------------------
-- 函数：resolveBlockingTypeName(blockingTypeId)
-- 做什么：将引擎 GetEndTurnBlockingType() 返回的整数枚举映射为可读名称。
-- 为什么：覆盖官方 ActionInfoPanel.lua 全部 24 种阻塞枚举并将无阻塞（-1）统一为
--         "NO_BLOCKING"，且按固定顺序匹配保证结果确定性。
-- 输入：blockingTypeId（整数或 nil）。
-- 输出：枚举名称字符串。
-- -----------------------------------------------------------------------------
local function resolveBlockingTypeName(blockingTypeId)
    local noBlockingId = (EndTurnBlockingTypes and EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE) or -1
    if blockingTypeId == nil or blockingTypeId == noBlockingId or blockingTypeId < 0 then
        return "NO_BLOCKING"
    end
    if EndTurnBlockingTypes ~= nil then
        for _, enumName in ipairs(ENDTURN_BLOCKING_ENUM_NAMES) do
            if EndTurnBlockingTypes[enumName] == blockingTypeId then
                return enumName
            end
        end
        for enumName, enumVal in pairs(EndTurnBlockingTypes) do
            if enumName ~= "NO_ENDTURN_BLOCKING_TYPE" and enumVal == blockingTypeId then
                return enumName
            end
        end
    end
    return "UNKNOWN_BLOCKING_" .. tostring(blockingTypeId)
end

-- -----------------------------------------------------------------------------
-- 函数：resolveRowType(infoTable, rowId)
-- 做什么：安全读取 GameInfo 某张表（Terrains/Features/Improvements 等）指定 ID 行的 Type 字符串。
-- 为什么：引擎 GameInfo 视图对越界或负数 ID 返回空表 {} 而非 nil，需同时判非空与 row.Type 存在。
-- 输入：infoTable（GameInfo 子表视图）、rowId（整数 ID 或 nil）。
-- 输出：Type 字符串，或无效时返回 nil。
-- -----------------------------------------------------------------------------
local function resolveRowType(infoTable, rowId)
    if infoTable == nil or type(rowId) ~= "number" or rowId < 0 then
        return nil
    end
    local row = infoTable[rowId]
    if row ~= nil and row.Type ~= nil and row.Type ~= "" then
        return row.Type
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：isTeamAtWarWithPlayer(pActiveTeam, otherPlayerID)
-- 做什么：安全判断指定己方队伍是否与目标玩家处于交战状态。
-- 为什么：兼容 Players[otherPlayerID] 为 nil、死玩家或队伍 ID 为负的边缘槽位（D-05）。
-- 输入：pActiveTeam（己方 Team 对象或 nil）、otherPlayerID（目标玩家 ID）。
-- 输出：布尔值。
-- -----------------------------------------------------------------------------
local function isTeamAtWarWithPlayer(pActiveTeam, otherPlayerID)
    if pActiveTeam == nil or not isInteger(otherPlayerID) or Players == nil then
        return false
    end
    local pOther = Players[otherPlayerID]
    if pOther == nil then
        return false
    end
    local otherTeam = pOther:GetTeam()
    if type(otherTeam) ~= "number" or otherTeam < 0 then
        return false
    end
    return pActiveTeam:IsAtWar(otherTeam) == true
end

-- -----------------------------------------------------------------------------
-- 函数：safeCallMethod(obj, methodName, ...)
-- 做什么：在 pcall 保护下安全调用指定引擎对象的方法，缺失方法或异常时静默降级返回 false。
-- 为什么：兼容原生 BNW 不同实体及精简离线测试桩，避免访问可选接口时抛错中断采集。
-- 输入：obj（引擎对象或 nil）、methodName（方法名字符串）、...（可选参数）。
-- 输出：(ok: boolean, result: any)。
-- -----------------------------------------------------------------------------
local function safeCallMethod(obj, methodName, ...)
    if obj == nil or type(methodName) ~= "string" then
        return false, nil
    end
    local fn = obj[methodName]
    if type(fn) ~= "function" then
        return false, nil
    end
    return pcall(fn, obj, ...)
end

-- -----------------------------------------------------------------------------
-- 函数：safeNumberMethod(obj, methodName, defaultVal, ...)
-- 做什么：经 safeCallMethod 读取引擎对象返回的有限数值，异常或非法值时返回默认值。
-- 为什么：用于经济明细、黄金时代与通知坐标等数值字段的安全提取，避免 nil/NaN 污染 DTO。
-- 输入：obj、methodName、defaultVal（默认数值）、...（可选方法参数）。
-- 输出：number。
-- -----------------------------------------------------------------------------
local function safeNumberMethod(obj, methodName, defaultVal, ...)
    local ok, val = safeCallMethod(obj, methodName, ...)
    if ok and type(val) == "number" and val == val and val ~= math.huge and val ~= -math.huge then
        return val
    end
    return defaultVal or 0
end

-- -----------------------------------------------------------------------------
-- 函数：resolveNotificationTypeName(notifTypeId)
-- 做什么：将玩家通知的整数类型枚举映射为 NotificationTypes 可读名称字符串。
-- 为什么：供 GetNotifications 输出语义清晰的通知类别，避免调用方记忆数字枚举。
-- 输入：notifTypeId（整数或 nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveNotificationTypeName(notifTypeId)
    if not isInteger(notifTypeId) then
        return "NOTIFICATION_UNKNOWN"
    end
    if NotificationTypes ~= nil then
        for enumName, enumVal in pairs(NotificationTypes) do
            if enumVal == notifTypeId then
                return enumName
            end
        end
    end
    return "NOTIFICATION_TYPE_" .. tostring(notifTypeId)
end

-- -----------------------------------------------------------------------------
-- 函数：collectGoldBreakdown(pPlayer)
-- 做什么：采集帝国每回合金币收入与支出的完整分项明细（城市、商路、外交交易与各类维护费）。
-- 为什么：在 GetEmpireEconomy(..., true) 模式下提供与游戏顶部经济面板一致的财政诊断数据。
-- 输入：pPlayer（存活 Player 对象）。
-- 输出：GoldBreakdownDTO（带 __is_object = true）。
-- -----------------------------------------------------------------------------
local function collectGoldBreakdown(pPlayer)
    local grossGold = safeNumberMethod(pPlayer, "CalculateGrossGold", 0)
    local cityGold = safeNumberMethod(pPlayer, "GetGoldFromCities", 0)
    local tradeRouteGold = safeNumberMethod(pPlayer, "GetGoldFromCitiesTimes100", 0)
    local dealGold = safeNumberMethod(pPlayer, "GetGoldPerTurnFromDiplomacy", 0)
    local cityStatesGold = safeNumberMethod(pPlayer, "GetGoldFromCityStates", 0)
    local unitMaint = safeNumberMethod(pPlayer, "CalculateUnitCost", 0)
    local unitSupply = safeNumberMethod(pPlayer, "CalculateUnitSupply", 0)
    local bldMaint = safeNumberMethod(pPlayer, "GetBuildingGoldMaintenance", 0)
    local impMaint = safeNumberMethod(pPlayer, "GetImprovementGoldMaintenance", 0)
    local totalExpense = safeNumberMethod(pPlayer, "CalculateTotalCosts", unitMaint + unitSupply + bldMaint + impMaint)

    -- 优先使用 BNW 商路收入接口（GetInternationalTradeRouteGold），回退为 0
    local intlTradeGold = safeNumberMethod(pPlayer, "GetInternationalTradeRouteGold", 0)
    if intlTradeGold == 0 and tradeRouteGold > 0 and cityGold == 0 then
        cityGold = math.floor(tradeRouteGold / 100)
    end

    return {
        __is_object = true,
        gross_gold = grossGold,
        city_gold = cityGold,
        trade_route_gold = intlTradeGold,
        deal_gold_per_turn = dealGold,
        city_state_gold = cityStatesGold,
        unit_maintenance = unitMaint,
        unit_supply_cost = unitSupply,
        building_maintenance = bldMaint,
        improvement_maintenance = impMaint,
        total_expense = totalExpense,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：collectResourceDetails(pPlayer)
-- 做什么：采集所有存在持有、使用或进出口记录的战略与奢侈资源分项明细。
-- 为什么：V1 仅返回净可用数，无法区分“自有产出/已消耗/进口/出口”，WP-A 需补全完整账本。
-- 输入：pPlayer（存活 Player 对象）。
-- 输出：{ __is_object = true, strategic = { ... }, luxury = { ... } }。
-- -----------------------------------------------------------------------------
local function collectResourceDetails(pPlayer)
    local strategic = { __is_object = true }
    local luxury = { __is_object = true }

    if GameInfo ~= nil and GameInfo.Resources ~= nil and ResourceUsageTypes ~= nil then
        for res in GameInfo.Resources() do
            if res ~= nil and res.ID ~= nil and res.Type ~= nil then
                local okUsage, iUsage = pcall(Game.GetResourceUsageType, res.ID)
                if okUsage and (
                    iUsage == ResourceUsageTypes.RESOURCEUSAGE_STRATEGIC
                    or iUsage == ResourceUsageTypes.RESOURCEUSAGE_LUXURY
                ) then
                    local avail = safeNumberMethod(pPlayer, "GetNumResourceAvailable", 0, res.ID, true)
                    local total = safeNumberMethod(pPlayer, "GetNumResourceTotal", avail, res.ID, true)
                    local used = safeNumberMethod(pPlayer, "GetNumResourceUsed", 0, res.ID)
                    local imported = safeNumberMethod(pPlayer, "GetResourceImport", 0, res.ID)
                    local exported = safeNumberMethod(pPlayer, "GetResourceExport", 0, res.ID)
                    if avail ~= 0 or total ~= 0 or used ~= 0 or imported ~= 0 or exported ~= 0 then
                        local entry = {
                            __is_object = true,
                            total = total,
                            available = avail,
                            used = used,
                            imported = imported,
                            exported = exported,
                        }
                        if iUsage == ResourceUsageTypes.RESOURCEUSAGE_STRATEGIC then
                            strategic[res.Type] = entry
                        else
                            luxury[res.Type] = entry
                        end
                    end
                end
            end
        end
    end

    return {
        __is_object = true,
        strategic = strategic,
        luxury = luxury,
    }
end

-- -----------------------------------------------------------------------------
-- 第 2 节：7 个公开纯只读复用辅助函数（H1 ~ H7，供 CAB_TaskExecutor 复用）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.SerializeUnitSummary(pUnit)  [H1]
-- 做什么：将存活的己方单位序列化为标准 UnitSummaryDTO（100% 对齐《03》§2.1）。
-- 为什么：同时检查 MovesLeft() > 0 与 IsReadyToMove() == true 判定 can_act，
--         准确排除已跳过或已驻扎但仍保留剩余移动力的单位（ActionInfoPanel.lua 避坑）。
-- 输入：pUnit（Unit 对象）。
-- 输出：UnitSummaryDTO 表（带 __is_object = true），或当单位无效/已死/延迟死时返回 nil。
-- -----------------------------------------------------------------------------
function CAB_Collector.SerializeUnitSummary(pUnit)
    if not isUnitAlive(pUnit) then
        return nil
    end

    local unitTypeStr = resolveUnitTypeStr(pUnit:GetUnitType())
    local domainStr = "LAND"
    local dType = pUnit:GetDomainType()
    if DomainTypes ~= nil then
        if dType == DomainTypes.DOMAIN_AIR then
            domainStr = "AIR"
        elseif dType == DomainTypes.DOMAIN_SEA then
            domainStr = "SEA"
        end
    end

    local maxHp = getMaxUnitHp(pUnit)
    local damage = pUnit:GetDamage() or 0
    local hp = math.max(0, maxHp - damage)

    local denom = getMoveDenominator()
    local rawMovesLeft = pUnit:MovesLeft() or 0
    local rawMaxMoves = pUnit:MaxMoves() or 0
    local movesLeft = trunc2(rawMovesLeft / denom)
    local maxMoves = trunc2(rawMaxMoves / denom)

    local isFortified = false
    if pUnit.GetFortifyTurns ~= nil then
        local okFort, fortTurns = pcall(function() return pUnit:GetFortifyTurns() end)
        if okFort and (fortTurns or 0) > 0 then
            isFortified = true
        end
    end

    local canAct = rawMovesLeft > 0
    if canAct and pUnit.IsReadyToMove ~= nil then
        local okReady, isReady = pcall(function() return pUnit:IsReadyToMove() end)
        if okReady then
            canAct = (isReady == true)
        end
    end

    return {
        __is_object = true,
        unit_id = pUnit:GetID(),
        name = safeLocale(pUnit:GetName()),
        unit_type = unitTypeStr,
        domain = domainStr,
        x = pUnit:GetX(),
        y = pUnit:GetY(),
        hp = hp,
        max_hp = maxHp,
        moves_left = movesLeft,
        max_moves = maxMoves,
        combat_str = pUnit:GetBaseCombatStrength() or 0,
        ranged_str = pUnit:GetBaseRangedCombatStrength() or 0,
        range = pUnit:Range() or 0,
        is_fortified = isFortified,
        can_act = canAct,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.SerializeEnemyUnit(pEnemyUnit)  [H2]
-- 做什么：将可见的敌方/蛮族存活单位序列化为标准 EnemyUnitDTO。
-- 为什么：使用 "<ownerID>:<unitID>" 复合 enemy_id，避免不同文明间单位 ID 碰撞导致
--         战后增量对比（Delta Observation）错配。
-- 输入：pEnemyUnit（敌方/蛮族 Unit 对象）。
-- 输出：EnemyUnitDTO 表（带 __is_object = true），或单位无效/已死/延迟死时返回 nil。
-- -----------------------------------------------------------------------------
function CAB_Collector.SerializeEnemyUnit(pEnemyUnit)
    if not isUnitAlive(pEnemyUnit) then
        return nil
    end

    local ownerID = pEnemyUnit:GetOwner()
    local pOwner = Players and Players[ownerID] or nil
    local unitTypeStr = resolveUnitTypeStr(pEnemyUnit:GetUnitType())
    local maxHp = getMaxUnitHp(pEnemyUnit)
    local damage = pEnemyUnit:GetDamage() or 0
    local hp = math.max(0, maxHp - damage)

    local ownerName = (pOwner and pOwner:GetName()) or "Unknown"
    if ownerName == "" then
        ownerName = "Unknown"
    end

    return {
        __is_object = true,
        enemy_id = tostring(ownerID) .. ":" .. tostring(pEnemyUnit:GetID()),
        owner_id = ownerID,
        owner_name = ownerName,
        is_barbarian = (pOwner ~= nil and pOwner:IsBarbarian() == true) or false,
        unit_type = unitTypeStr,
        x = pEnemyUnit:GetX(),
        y = pEnemyUnit:GetY(),
        hp = hp,
        combat_str = pEnemyUnit:GetBaseCombatStrength() or 0,
        ranged_str = pEnemyUnit:GetBaseRangedCombatStrength() or 0,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.SerializeCitySummary(pCity)  [H3]
-- 做什么：将己方城市序列化为标准 CitySummaryDTO（含产出概要与城防反击就绪标记）。
-- 为什么：供 BuildTurnOverview 与后续任务执行层购买/切换生产后的城市快照复用，
--         保持字段结构与《03》§2.1 及《模块内部接口设计.md》§4.4 完全一致。
-- 输入：pCity（City 对象）。
-- 输出：CitySummaryDTO 表（带 __is_object = true），或 pCity 为 nil 时返回 nil。
-- -----------------------------------------------------------------------------
function CAB_Collector.SerializeCitySummary(pCity)
    if pCity == nil then
        return nil
    end

    local maxHp = getMaxCityHp(pCity)
    local damage = pCity:GetDamage() or 0
    local hp = math.max(0, maxHp - damage)

    local prodKey = pCity:GetProductionNameKey()
    local currentProd = "NONE"
    if prodKey ~= nil and prodKey ~= "" then
        currentProd = safeLocale(prodKey)
    end
    local turnsLeft = pCity:GetProductionTurnsLeft() or 0

    local canRangeStrike = false
    if pCity.CanRangeStrikeNow ~= nil then
        local okStrike, canStrike = pcall(function() return pCity:CanRangeStrikeNow() end)
        if okStrike and canStrike == true then
            canRangeStrike = true
        end
    end

    local yields = {
        __is_object = true,
        food = (YieldTypes and pCity:GetYieldRate(YieldTypes.YIELD_FOOD)) or 0,
        food_net = pCity:FoodDifference() or 0,
        production = (YieldTypes and pCity:GetYieldRate(YieldTypes.YIELD_PRODUCTION)) or 0,
        gold = (YieldTypes and pCity:GetYieldRate(YieldTypes.YIELD_GOLD)) or 0,
        science = (YieldTypes and pCity:GetYieldRate(YieldTypes.YIELD_SCIENCE)) or 0,
        culture = pCity:GetJONSCulturePerTurn() or 0,
        faith = pCity:GetFaithPerTurn() or 0,
    }

    return {
        __is_object = true,
        city_id = pCity:GetID(),
        name = pCity:GetName() or "",
        x = pCity:GetX(),
        y = pCity:GetY(),
        pop = pCity:GetPopulation() or 0,
        hp = hp,
        max_hp = maxHp,
        current_production = currentProd,
        turns_left = turnsLeft,
        yields = yields,
        can_range_strike = canRangeStrike,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.InspectPlotUnits(pPlot, activePlayerID)  [H4]
-- 做什么：扫描可见地块上的存活单位，分别提取最具代表性的己方 unit_id 与敌方 EnemyUnitDTO。
-- 为什么：
--   1. 军民同格叠栈时优先保留主战单位（IsCombatUnit() == true），防止工人/大将军覆盖主战兵力；
--   2. 严格执行红线 F-02：对非己方单位强制调用 IsInvisible(activeTeam, false) 过滤隐形敌军。
-- 输入：pPlot（Plot 对象）、activePlayerID（当前玩家 ID）。
-- 输出：(friendlyId: number | nil, enemyDto: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Collector.InspectPlotUnits(pPlot, activePlayerID)
    if pPlot == nil then
        return nil, nil
    end

    local activeTeam = nil
    if isInteger(activePlayerID) and Players ~= nil and Players[activePlayerID] ~= nil then
        activeTeam = Players[activePlayerID]:GetTeam()
    end

    local friendlyId = nil
    local friendlyCombat = false
    local enemyDto = nil
    local enemyCombat = false

    local numUnits = pPlot:GetNumUnits() or 0
    for i = 0, numUnits - 1 do
        local pPlotUnit = pPlot:GetUnit(i)
        if isUnitAlive(pPlotUnit) then
            local isCombat = (pPlotUnit.IsCombatUnit ~= nil and pPlotUnit:IsCombatUnit() == true) or false
            if pPlotUnit:GetOwner() == activePlayerID then
                if friendlyId == nil or (isCombat and not friendlyCombat) then
                    friendlyId = pPlotUnit:GetID()
                    friendlyCombat = isCombat
                end
            else
                -- F-02 红线：即使地块实时可见，对己方队伍隐形的敌军单位严禁导出
                local isInvisible = false
                if activeTeam ~= nil and pPlotUnit.IsInvisible ~= nil then
                    local okInv, invRes = pcall(function() return pPlotUnit:IsInvisible(activeTeam, false) end)
                    if okInv and invRes == true then
                        isInvisible = true
                    end
                end
                if not isInvisible then
                    if enemyDto == nil or (isCombat and not enemyCombat) then
                        local dto = CAB_Collector.SerializeEnemyUnit(pPlotUnit)
                        if dto ~= nil then
                            enemyDto = dto
                            enemyCombat = isCombat
                        end
                    end
                end
            end
        end
    end

    return friendlyId, enemyDto
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.CanUnitMoveThrough(pUnit, pPlot)  [H5]
-- 做什么：通过 pcall 安全调用引擎原生 pUnit:CanMoveThrough(pPlot) 判定单位能否进入目标格。
-- 为什么：原版 BNW CvGameCore_Expansion2.dll 的移动攻击组合查询接口存在恒假缺陷，
--         必须统一经 CanMoveThrough 搭配 1UPT 停靠校验替代（红线 A-05）。
-- 输入：pUnit（Unit 对象）、pPlot（Plot 对象）。
-- 输出：布尔值（参数无效或调用失败时安全返回 false）。
-- -----------------------------------------------------------------------------
function CAB_Collector.CanUnitMoveThrough(pUnit, pPlot)
    if not isUnitAlive(pUnit) or pPlot == nil then
        return false
    end
    local ok, res = pcall(function() return pUnit:CanMoveThrough(pPlot) end)
    if ok then
        return res == true
    end
    return false
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.HasSameClassFriendlyUnit(pPlot, activePlayerID, isSelfCombat)  [H6]
-- 做什么：检查目标地块是否已存在同类别（同为战斗单位或同为民用单位）的己方存活单位。
-- 为什么：配合 CanUnitMoveThrough 准确实施 1UPT 停靠规则（军民可叠栈、同类别不可停靠）。
-- 输入：pPlot（Plot 对象）、activePlayerID（玩家 ID）、isSelfCombat（boolean，待移动单位是否为战斗单位）。
-- 输出：布尔值。
-- -----------------------------------------------------------------------------
function CAB_Collector.HasSameClassFriendlyUnit(pPlot, activePlayerID, isSelfCombat)
    if pPlot == nil or not isInteger(activePlayerID) then
        return false
    end
    local targetCombat = (isSelfCombat == true)
    local numUnits = pPlot:GetNumUnits() or 0
    for i = 0, numUnits - 1 do
        local pOther = pPlot:GetUnit(i)
        if isUnitAlive(pOther) and pOther:GetOwner() == activePlayerID then
            local otherCombat = (pOther.IsCombatUnit ~= nil and pOther:IsCombatUnit() == true) or false
            if otherCombat == targetCombat then
                return true
            end
        end
    end
    return false
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.FindGameActionIndex(actionTypeStr)  [H7]
-- 做什么：遍历 GameInfoActions（0 .. #GameInfoActions），查找当前选中单位可合法执行的动作索引。
-- 为什么：与官方 UnitPanel.lua:202-206 判定口径保持 100% 一致，同时校验
--         Game.CanHandleAction(iAction, 0, 1) 与 Game.CanHandleAction(iAction)。
-- 输入：actionTypeStr（动作 Type 字符串，如 "MISSION_FORTIFY"）。
-- 输出：整数动作索引 iAction，若不存在或当前选中单位不可执行则返回 nil。
-- -----------------------------------------------------------------------------
function CAB_Collector.FindGameActionIndex(actionTypeStr)
    if type(actionTypeStr) ~= "string" or actionTypeStr == "" then
        return nil
    end
    if GameInfoActions == nil or Game == nil or Game.CanHandleAction == nil then
        return nil
    end
    for iAction = 0, #GameInfoActions do
        local action = GameInfoActions[iAction]
        if action ~= nil and action.Type == actionTypeStr then
            if Game.CanHandleAction(iAction, 0, 1) and Game.CanHandleAction(iAction) then
                return iAction
            end
        end
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 第 3 节：4 个基础域主查询接口（WP-2，对应《模块内部接口设计.md》§4.1 ~ §4.3）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetEmpireEconomy(activePlayerID, includeDetails)  [F1]
-- 做什么：采集当前存活玩家的国库金币、回合金、科研、文化、信仰、快乐度、黄金时代态，
--         以及可用储量 > 0 的战略资源与奢侈资源明细字典；当 includeDetails == true 时，
--         额外附带财政收支分项明细（gold_breakdown）与完整资源账本（resource_details）。
-- 为什么：严格按 Game.GetResourceUsageType 区分战略/奢侈/加成资源，跳过加成资源与零储量条目，
--         默认 includeDetails 为 false 保持与 V1 精确 11 键 100% 向下兼容。
-- 输入：activePlayerID（玩家 ID）、includeDetails（可选 boolean，默认 false）。
-- 输出：EconomyDTO 表（带 __is_object = true）；非法/非存活玩家返回 { __is_object = true, error = "..." }。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetEmpireEconomy(activePlayerID, includeDetails)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local strategicResources = { __is_object = true }
    local luxuryResources = { __is_object = true }

    if GameInfo ~= nil and GameInfo.Resources ~= nil and ResourceUsageTypes ~= nil then
        for res in GameInfo.Resources() do
            if res ~= nil and res.ID ~= nil and res.Type ~= nil then
                local okUsage, iUsage = pcall(Game.GetResourceUsageType, res.ID)
                if okUsage then
                    if iUsage == ResourceUsageTypes.RESOURCEUSAGE_STRATEGIC then
                        local avail = pPlayer:GetNumResourceAvailable(res.ID, true) or 0
                        if avail > 0 then
                            strategicResources[res.Type] = avail
                        end
                    elseif iUsage == ResourceUsageTypes.RESOURCEUSAGE_LUXURY then
                        local avail = pPlayer:GetNumResourceAvailable(res.ID, true) or 0
                        if avail > 0 then
                            luxuryResources[res.Type] = avail
                        end
                    end
                end
            end
        end
    end

    local dto = {
        __is_object = true,
        gold = pPlayer:GetGold() or 0,
        gold_per_turn = pPlayer:CalculateGoldRate() or 0,
        science_per_turn = pPlayer:GetScience() or 0,
        culture_per_turn = pPlayer:GetTotalJONSCulturePerTurn() or 0,
        faith_per_turn = pPlayer:GetTotalFaithPerTurn() or 0,
        faith_total = pPlayer:GetFaith() or 0,
        happiness = pPlayer:GetExcessHappiness() or 0,
        is_golden_age = pPlayer:IsGoldenAge() == true,
        strategic_resources = strategicResources,
        luxury_resources = luxuryResources,
    }

    if includeDetails == true then
        dto.gold_breakdown = collectGoldBreakdown(pPlayer)
        dto.resource_details = collectResourceDetails(pPlayer)
    end

    return dto
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetVisibilitySummary(activePlayerID)  [F2]
-- 做什么：扫描全图所有非己方存活玩家的可见敌军单位与已探索非己方城市，同时返回
--         VisibilitySummaryDTO 与按 enemy_id 索引的字典 visibleEnemyMap。
-- 为什么：
--   * 严格执行迷雾红线 F-01（敌军必须所在格 IsVisible）、F-02（过滤 IsInvisible 隐形单位）、
--     F-04（已探索但不可见的敌城保留 hp/pop 并标 in_fog = true）、F-05（黑雾敌城完全隐藏）；
--   * 兼容 Players[i] 存活/死玩家/nil 三种槽位形态；
--   * 双返回值设计既满足对外查询 DTO，又供执行层 O(1) 对比战前/战后敌军增减。
-- 输入：activePlayerID（玩家 ID）。
-- 输出：(VisibilitySummaryDTO, visibleEnemyMap)；非法/非存活玩家返回
--       ({ __is_object = true, visible_enemies = {}, visible_enemy_cities = {}, error = "..." }, {})。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetVisibilitySummary(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return {
            __is_object = true,
            visible_enemies = {},
            visible_enemy_cities = {},
            error = errMsg,
        }, {}
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    local maxPlayers = getMaxPlayers()

    local visibleEnemies = {}
    local visibleEnemyCities = {}
    local visibleEnemyMap = {}

    for iPlayer = 0, maxPlayers - 1 do
        if iPlayer ~= activePlayerID then
            local pOther = Players[iPlayer]
            if pOther ~= nil and pOther:IsAlive() then
                -- 1. 扫描实时可见且未对己方隐形的敌方/蛮族存活单位（F-01 / F-02）
                for pUnit in pOther:Units() do
                    if isUnitAlive(pUnit) then
                        local pPlot = pUnit:GetPlot()
                        if pPlot ~= nil and pPlot:IsVisible(activeTeam, false) == true then
                            local isInvisible = false
                            if pUnit.IsInvisible ~= nil then
                                local okInv, invRes = pcall(function() return pUnit:IsInvisible(activeTeam, false) end)
                                if okInv and invRes == true then
                                    isInvisible = true
                                end
                            end
                            if not isInvisible then
                                local dto = CAB_Collector.SerializeEnemyUnit(pUnit)
                                if dto ~= nil then
                                    table.insert(visibleEnemies, dto)
                                    visibleEnemyMap[dto.enemy_id] = dto
                                end
                            end
                        end
                    end
                end

                -- 2. 扫描已探索的非己方城市（F-04 迷雾敌城标 in_fog = true；F-05 黑雾敌城不导出）
                local otherTeam = pOther:GetTeam()
                local isAtWar = (
                    pActiveTeam ~= nil
                    and otherTeam ~= nil
                    and otherTeam >= 0
                    and pActiveTeam:IsAtWar(otherTeam) == true
                ) or false
                local ownerName = pOther:GetName() or "Unknown"
                if ownerName == "" then
                    ownerName = "Unknown"
                end
                local isMinorCiv = pOther:IsMinorCiv() == true

                for pCity in pOther:Cities() do
                    if pCity ~= nil then
                        local cPlot = pCity:Plot()
                        if cPlot ~= nil and cPlot:IsRevealed(activeTeam, false) == true then
                            local isVis = cPlot:IsVisible(activeTeam, false) == true
                            local maxHp = getMaxCityHp(pCity)
                            local damage = pCity:GetDamage() or 0
                            local hp = math.max(0, maxHp - damage)
                            table.insert(visibleEnemyCities, {
                                __is_object = true,
                                city_id = tostring(iPlayer) .. ":" .. tostring(pCity:GetID()),
                                owner_id = iPlayer,
                                owner_name = ownerName,
                                name = pCity:GetName() or "",
                                is_minor_civ = isMinorCiv,
                                is_at_war = isAtWar,
                                x = pCity:GetX(),
                                y = pCity:GetY(),
                                hp = hp,
                                pop = pCity:GetPopulation() or 0,
                                in_fog = not isVis,
                            })
                        end
                    end
                end
            end
        end
    end

    return {
        __is_object = true,
        visible_enemies = visibleEnemies,
        visible_enemy_cities = visibleEnemyCities,
    }, visibleEnemyMap
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.CaptureRevealedPlotsSet(activePlayerID, centerX, centerY, radius)  [F3]
-- 做什么：采集以 (centerX, centerY) 为中心、六边形半径 r 范围内所有已探索地块的坐标键集合。
-- 为什么：供动作前后差分统计新揭盲地块数（newly_revealed_tiles_count）；按决策 D-06 对外部
--         传入的 radius 钳制至 [0, CAB_Config.MAX_SCAN_RADIUS]，防止超大扫描范围卡死游戏。
-- 输入：activePlayerID（玩家 ID）、centerX / centerY（中心整数坐标）、radius（可选扫描半径）。
-- 输出：纯坐标集合表 { ["x:y"] = true, ... }（不带 __is_object）；非法入参或负半径安全返回 {}。
-- -----------------------------------------------------------------------------
function CAB_Collector.CaptureRevealedPlotsSet(activePlayerID, centerX, centerY, radius)
    local pPlayer = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return {}
    end
    if not isInteger(centerX) or not isInteger(centerY) then
        return {}
    end
    if Map == nil or Map.GetPlot(centerX, centerY) == nil then
        return {}
    end

    local defaultRadius = (CAB_Config and CAB_Config.DELTA_REVEAL_SCAN_RADIUS) or 5
    local maxRadius = (CAB_Config and CAB_Config.MAX_SCAN_RADIUS) or 8

    local r
    if radius == nil then
        r = defaultRadius
    else
        r = tonumber(radius)
        if r == nil or r ~= r or r < 0 then
            return {}
        end
    end
    r = math.floor(r)
    if r > maxRadius then
        r = maxRadius
    end

    local activeTeam = pPlayer:GetTeam()
    local revealedSet = {}

    for dx = -r, r do
        for dy = -r, r do
            local pPlot = Map.GetPlotXY(centerX, centerY, dx, dy)
            if pPlot ~= nil then
                local px, py = pPlot:GetX(), pPlot:GetY()
                if Map.PlotDistance(centerX, centerY, px, py) <= r then
                    if pPlot:IsRevealed(activeTeam, false) == true then
                        revealedSet[tostring(px) .. ":" .. tostring(py)] = true
                    end
                end
            end
        end
    end

    return revealedSet
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetEndTurnStatus(activePlayerID)  [F4]
-- 做什么：诊断指定玩家当前是否处于活动回合、能否立即结束回合，并在存在阻塞时定位具体
--         阻塞类型名、关联单位/城市 ID 与阻塞通知摘要。
-- 为什么：参照官方 ActionInfoPanel.lua 实现完整 24 种阻塞枚举映射与关联实体检索；
--         生产阻塞严格跳过傀儡/抵抗/焚城城市，确保返回的 blocking_city_id 可直接排产。
-- 输入：activePlayerID（玩家 ID）。
-- 输出：EndTurnStatusDTO 表（带 __is_object = true，可空字段无值时省略）；
--       非法/非存活玩家返回 { __is_object = true, error = "..." }。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetEndTurnStatus(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local isTurnActive = pPlayer:IsTurnActive() == true
    local rawBlockingId = pPlayer:GetEndTurnBlockingType()
    local noBlockingId = (EndTurnBlockingTypes and EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE) or -1
    local blockingTypeId = (type(rawBlockingId) == "number") and rawBlockingId or noBlockingId
    local blockingTypeName = resolveBlockingTypeName(blockingTypeId)

    -- 按阻塞类型定位关联的待处理单位或城市（无匹配保持 nil 以省略键）
    local blockingUnitId = nil
    local blockingCityId = nil

    if blockingTypeName == "ENDTURN_BLOCKING_UNITS"
        or blockingTypeName == "ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS"
        or blockingTypeName == "ENDTURN_BLOCKING_STACKED_UNITS" then
        local pReadyUnit = pPlayer:GetFirstReadyUnit()
        if isUnitAlive(pReadyUnit) then
            blockingUnitId = pReadyUnit:GetID()
        end
    elseif blockingTypeName == "ENDTURN_BLOCKING_UNIT_PROMOTION" then
        for pUnit in pPlayer:Units() do
            if isUnitAlive(pUnit) and pUnit.IsPromotionReady ~= nil and pUnit:IsPromotionReady() == true then
                blockingUnitId = pUnit:GetID()
                break
            end
        end
    elseif blockingTypeName == "ENDTURN_BLOCKING_PRODUCTION" then
        for pCity in pPlayer:Cities() do
            if pCity ~= nil
                and (not pCity:IsPuppet())
                and (not pCity:IsResistance())
                and (not pCity:IsRazing())
                and (pCity:GetOrderQueueLength() or 0) == 0 then
                blockingCityId = pCity:GetID()
                break
            end
        end
    end

    -- 按引擎阻塞通知索引匹配对应通知摘要
    local notificationSummary = nil
    local blockingNotifIndex = pPlayer:GetEndTurnBlockingNotificationIndex()
    if type(blockingNotifIndex) == "number" and blockingNotifIndex >= 0 then
        local numNotifs = pPlayer:GetNumNotifications() or 0
        for i = 0, numNotifs - 1 do
            if pPlayer:GetNotificationIndex(i) == blockingNotifIndex then
                local summary = pPlayer:GetNotificationSummaryStr(i)
                if summary ~= nil and summary ~= "" then
                    notificationSummary = summary
                end
                break
            end
        end
    end

    -- 无阻塞且处于活动回合，并结合 UI.CanEndTurn()（若可用）综合判定是否可立即结束回合
    local canEndTurnNow = isTurnActive and (blockingTypeName == "NO_BLOCKING")
    if canEndTurnNow and UI ~= nil and UI.CanEndTurn ~= nil then
        local okCanEnd, uiCanEnd = pcall(UI.CanEndTurn)
        if okCanEnd then
            canEndTurnNow = canEndTurnNow and (uiCanEnd == true)
        end
    end

    return {
        __is_object = true,
        is_turn_active = isTurnActive,
        can_end_turn_now = canEndTurnNow,
        blocking_type_id = blockingTypeId,
        blocking_type_name = blockingTypeName,
        blocking_unit_id = blockingUnitId,
        blocking_city_id = blockingCityId,
        notification_summary = notificationSummary,
    }
end


-- -----------------------------------------------------------------------------
-- 向同层领域子文件导出内部纯工具句柄（装载完毕后门面立即销毁临时全局引用）
-- -----------------------------------------------------------------------------
Core.ENDTURN_BLOCKING_ENUM_NAMES = ENDTURN_BLOCKING_ENUM_NAMES
Core.makeErrorDto = makeErrorDto
Core.isInteger = isInteger
Core.trunc2 = trunc2
Core.getMoveDenominator = getMoveDenominator
Core.getMaxUnitHp = getMaxUnitHp
Core.getMaxCityHp = getMaxCityHp
Core.getMaxPlayers = getMaxPlayers
Core.getCityAttackRange = getCityAttackRange
Core.safeLocale = safeLocale
Core.isValidAlivePlayer = isValidAlivePlayer
Core.isUnitAlive = isUnitAlive
Core.resolveUnitTypeStr = resolveUnitTypeStr
Core.resolveBlockingTypeName = resolveBlockingTypeName
Core.resolveRowType = resolveRowType
Core.isTeamAtWarWithPlayer = isTeamAtWarWithPlayer
Core.safeCallMethod = safeCallMethod
Core.safeNumberMethod = safeNumberMethod
Core.resolveNotificationTypeName = resolveNotificationTypeName
