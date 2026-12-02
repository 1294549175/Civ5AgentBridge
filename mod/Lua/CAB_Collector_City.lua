-- =============================================================================
-- 文件：mod/Lua/CAB_Collector_City.lua
-- 职责：CAB_Collector 城市治理采集域（横向拆分域 3/6）。
--       承载城市深度详情与可购买项查询（GetCityDetail）；后续 WP-B 在此扩展
--       可生产清单、市民与专家微操状态及攻城待处置城市信息。
-- 依赖：由门面 CAB_InfoCollector.lua 在 CAB_Collector_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Collector_Internal
if type(Core) ~= "table" or type(CAB_Collector) ~= "table" then
    error("CAB_Collector_City.lua must be loaded via CAB_InfoCollector.lua facade")
end

local makeErrorDto = Core.makeErrorDto
local isInteger = Core.isInteger
local trunc2 = Core.trunc2
local getMoveDenominator = Core.getMoveDenominator
local getMaxUnitHp = Core.getMaxUnitHp
local getMaxCityHp = Core.getMaxCityHp
local getMaxPlayers = Core.getMaxPlayers
local getCityAttackRange = Core.getCityAttackRange
local safeLocale = Core.safeLocale
local isValidAlivePlayer = Core.isValidAlivePlayer
local isUnitAlive = Core.isUnitAlive
local resolveUnitTypeStr = Core.resolveUnitTypeStr
local resolveBlockingTypeName = Core.resolveBlockingTypeName
local resolveRowType = Core.resolveRowType
local isTeamAtWarWithPlayer = Core.isTeamAtWarWithPlayer
local rawSafeCallMethod = Core.safeCallMethod
local safeNumberMethod = Core.safeNumberMethod

-- 单返回值安全调用包装（Core.safeCallMethod 返回 (ok, val) 二元组）
local function safeCallMethod(obj, methodName, ...)
    local ok, val = rawSafeCallMethod(obj, methodName, ...)
    if ok then
        return val
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 第 5 节：深度城市查询主接口（WP-4，对应《模块内部接口设计.md》§4.6）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetCityDetail(activePlayerID, cityID, includePurchasable)  [F7]
-- 做什么：采集单座己方城市的深度内政、城防远程目标与购买报价单（CityDetailDTO），
--         包含 city 基础态、yields 分项产出、production_state 队列、garrison_unit_id、
--         built_buildings 真实建筑、ranged_attack_targets 城防炮击目标，以及可选的
--         purchasable_buildings / purchasable_units / purchasable_plots。
-- 为什么：
--   1. city.combat_str 参照官方 CityView.lua:855 对 GetStrengthValue() 除以 100 向下取整；
--   2. yields.turns_to_growth 参照 CityView.lua:1666-1673，在造移民/停滞/饥荒时返回 -1；
--   3. ranged_attack_targets 严守迷雾防侧信道（F-01~F-03），仅对实时可见格复用
--      InspectPlotUnits 过滤隐形单位，仅对交战敌军/蛮族调用 CanRangeStrikeAt(px, py, true, true)；
--   4. 购买建筑/单位按 ProductionPopup.lua 双层 IsCanPurchase 分别判定规则候选与当前可负担，
--      单位信仰价格传第二参数 true（GetUnitFaithPurchaseCost(unitTypeId, true)）；
--   5. 购买地块校验 BUY_PLOTS_DISABLED == 0 及非傀儡/非抵抗/非焚城，资源严格经
--      pPlot:GetResourceType(activeTeam) 过滤以防止泄露未解锁科技资源（F-06）。
-- 输入：activePlayerID（当前存活玩家 ID）、cityID（己方城市整数 ID）、
--       includePurchasable（可选布尔值，缺省为 true；显式 false 时跳过三类购买列表采集）。
-- 输出：CityDetailDTO 表（带 __is_object = true，可空字段无值时省略）；
--       非法入参或越权访问非己方城市时返回 { __is_object = true, error = "..." }。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetCityDetail(activePlayerID, cityID, includePurchasable)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end
    if not isInteger(cityID) then
        return makeErrorDto("Invalid city ID: " .. tostring(cityID))
    end

    local pCity = pPlayer:GetCityByID(cityID)
    if pCity == nil or pCity:GetOwner() ~= activePlayerID then
        return makeErrorDto("City not found or not owned by player: " .. tostring(cityID))
    end

    local wantPurchasable = (includePurchasable ~= false)
    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil

    -- 1. 城市基础属性与状态标记
    local cx, cy = pCity:GetX(), pCity:GetY()
    local maxHp = getMaxCityHp(pCity)
    local damage = pCity:GetDamage() or 0
    local hp = math.max(0, maxHp - damage)
    local combatStr = math.floor((pCity:GetStrengthValue() or 0) / 100)
    local isCapital = pCity:IsCapital() == true
    local isPuppet = pCity:IsPuppet() == true
    local isOccupied = pCity:IsOccupied() == true
    local isInResistance = pCity:IsResistance() == true
    local isRazing = pCity:IsRazing() == true

    local cityInfo = {
        __is_object = true,
        city_id = pCity:GetID(),
        name = pCity:GetName() or "",
        x = cx,
        y = cy,
        pop = pCity:GetPopulation() or 0,
        hp = hp,
        max_hp = maxHp,
        combat_str = combatStr,
        is_capital = isCapital,
        is_puppet = isPuppet,
        is_occupied = isOccupied,
        is_in_resistance = isInResistance,
        is_razing = isRazing,
    }

    -- 2. 本城每回合分项产出与人口增长回合（参照 CityView.lua:1666-1673）
    local foodNet = pCity:FoodDifference() or 0
    local foodDiffTimes100 = (pCity.FoodDifferenceTimes100 ~= nil and pCity:FoodDifferenceTimes100()) or (foodNet * 100)
    local isFoodProd = (pCity.IsFoodProduction ~= nil and pCity:IsFoodProduction() == true)
    local turnsToGrowth = -1
    if (not isFoodProd) and foodDiffTimes100 > 0 and foodNet >= 0 then
        local rawTurns = pCity:GetFoodTurnsLeft()
        if type(rawTurns) == "number" and rawTurns > 0 then
            turnsToGrowth = rawTurns
        end
    end

    local yields = {
        __is_object = true,
        food = (YieldTypes and pCity:GetYieldRate(YieldTypes.YIELD_FOOD)) or 0,
        food_net = foodNet,
        turns_to_growth = turnsToGrowth,
        production = (YieldTypes and pCity:GetYieldRate(YieldTypes.YIELD_PRODUCTION)) or 0,
        gold = (YieldTypes and pCity:GetYieldRate(YieldTypes.YIELD_GOLD)) or 0,
        science = (YieldTypes and pCity:GetYieldRate(YieldTypes.YIELD_SCIENCE)) or 0,
        culture = pCity:GetJONSCulturePerTurn() or 0,
        faith = pCity:GetFaithPerTurn() or 0,
    }

    -- 3. 当前生产队列状态
    local prodKey = pCity:GetProductionNameKey()
    local currentItem = "NONE"
    if prodKey ~= nil and prodKey ~= "" then
        currentItem = safeLocale(prodKey)
    end
    local productionState = {
        __is_object = true,
        current_item = currentItem,
        order_queue_length = pCity:GetOrderQueueLength() or 0,
        turns_left = pCity:GetProductionTurnsLeft() or 0,
    }

    -- 4. 驻城军事单位 ID（过滤 nil / 已死 / 延迟死亡 / 非己方，无驻军时留 nil 省略键）
    local garrisonUnitId = nil
    if pCity.GetGarrisonedUnit ~= nil then
        local okGar, pGarrison = pcall(function() return pCity:GetGarrisonedUnit() end)
        if okGar and isUnitAlive(pGarrison) and pGarrison:GetOwner() == activePlayerID then
            garrisonUnitId = pGarrison:GetID()
        end
    end

    -- 5. 已建成真实建筑列表
    local builtBuildings = {}
    if GameInfo ~= nil and GameInfo.Buildings ~= nil then
        for bld in GameInfo.Buildings() do
            if bld ~= nil and bld.ID ~= nil and bld.Type ~= nil then
                local count = pCity:GetNumRealBuilding(bld.ID) or 0
                if count > 0 then
                    table.insert(builtBuildings, {
                        __is_object = true,
                        building_id = bld.ID,
                        building_type = bld.Type,
                        name = safeLocale(bld.Description or bld.Type),
                        count = count,
                    })
                end
            end
        end
    end

    -- 6. 城防远程炮击目标（仅 CanRangeStrikeNow() == true 时扫描 CITY_ATTACK_RANGE 内实时可见敌军）
    local rangedAttackTargets = {}
    local canStrikeNow = false
    if pCity.CanRangeStrikeNow ~= nil then
        local okNow, nowRes = pcall(function() return pCity:CanRangeStrikeNow() end)
        if okNow and nowRes == true then
            canStrikeNow = true
        end
    end

    if canStrikeNow and Map ~= nil and Map.GetPlotXY ~= nil then
        local attackRange = getCityAttackRange()
        for dx = -attackRange, attackRange do
            for dy = -attackRange, attackRange do
                local pPlot = Map.GetPlotXY(cx, cy, dx, dy)
                if pPlot ~= nil then
                    local px, py = pPlot:GetX(), pPlot:GetY()
                    local dist = Map.PlotDistance(cx, cy, px, py)
                    if dist >= 1 and dist <= attackRange then
                        -- F-01 / F-02 / F-03：仅对实时可见格经 InspectPlotUnits 过滤隐形后，
                        -- 再对交战敌军或蛮族调用 CanRangeStrikeAt，杜绝迷雾侧信道探测
                        if pPlot:IsVisible(activeTeam, false) == true then
                            local _, enemyDto = CAB_Collector.InspectPlotUnits(pPlot, activePlayerID)
                            if enemyDto ~= nil then
                                local isHostileEnemy = (enemyDto.is_barbarian == true)
                                    or isTeamAtWarWithPlayer(pActiveTeam, enemyDto.owner_id)
                                if isHostileEnemy then
                                    local okAt, canAt = pcall(function()
                                        return pCity:CanRangeStrikeAt(px, py, true, true)
                                    end)
                                    if okAt and canAt == true then
                                        table.insert(rangedAttackTargets, {
                                            __is_object = true,
                                            x = px,
                                            y = py,
                                            distance = dist,
                                            enemy_id = enemyDto.enemy_id,
                                            unit_type = enemyDto.unit_type,
                                            hp = enemyDto.hp,
                                            owner_id = enemyDto.owner_id,
                                            owner_name = enemyDto.owner_name,
                                            is_barbarian = enemyDto.is_barbarian,
                                        })
                                    end
                                end
                            end
                        end
                    end
                end
            end
        end
    end

    -- 7. 可购买建筑 / 单位 / 地块报价单（includePurchasable == false 时直接返回空数组）
    local purchasableBuildings = {}
    local purchasableUnits = {}
    local purchasablePlots = {}

    if wantPurchasable then
        if GameInfo ~= nil and YieldTypes ~= nil then
            -- 7.1 可购买建筑（双层 IsCanPurchase：规则候选 + 当前可负担）
            if GameInfo.Buildings ~= nil then
                for bld in GameInfo.Buildings() do
                    if bld ~= nil and bld.ID ~= nil and bld.Type ~= nil then
                        local bldId = bld.ID
                        local canGoldRule = pCity:IsCanPurchase(false, false, -1, bldId, -1, YieldTypes.YIELD_GOLD) == true
                        local canFaithRule = pCity:IsCanPurchase(false, false, -1, bldId, -1, YieldTypes.YIELD_FAITH) == true
                        if canGoldRule or canFaithRule then
                            local goldCost = 0
                            local canAffordGold = false
                            if canGoldRule then
                                goldCost = pCity:GetBuildingPurchaseCost(bldId) or 0
                                canAffordGold = pCity:IsCanPurchase(true, true, -1, bldId, -1, YieldTypes.YIELD_GOLD) == true
                            end

                            local faithCost = 0
                            local canAffordFaith = false
                            if canFaithRule then
                                faithCost = pCity:GetBuildingFaithPurchaseCost(bldId) or 0
                                canAffordFaith = pCity:IsCanPurchase(true, true, -1, bldId, -1, YieldTypes.YIELD_FAITH) == true
                            end

                            table.insert(purchasableBuildings, {
                                __is_object = true,
                                building_id = bldId,
                                building_type = bld.Type,
                                name = safeLocale(bld.Description or bld.Type),
                                gold_cost = goldCost,
                                faith_cost = faithCost,
                                can_afford_gold_now = canAffordGold,
                                can_afford_faith_now = canAffordFaith,
                            })
                        end
                    end
                end
            end

            -- 7.2 可购买单位（双层 IsCanPurchase，信仰价格按 ProductionPopup.lua:457 传参 true）
            if GameInfo.Units ~= nil then
                for unitRow in GameInfo.Units() do
                    if unitRow ~= nil and unitRow.ID ~= nil and unitRow.Type ~= nil then
                        local unitTypeId = unitRow.ID
                        local canGoldRule = pCity:IsCanPurchase(false, false, unitTypeId, -1, -1, YieldTypes.YIELD_GOLD) == true
                        local canFaithRule = pCity:IsCanPurchase(false, false, unitTypeId, -1, -1, YieldTypes.YIELD_FAITH) == true
                        if canGoldRule or canFaithRule then
                            local goldCost = 0
                            local canAffordGold = false
                            if canGoldRule then
                                goldCost = pCity:GetUnitPurchaseCost(unitTypeId) or 0
                                canAffordGold = pCity:IsCanPurchase(true, true, unitTypeId, -1, -1, YieldTypes.YIELD_GOLD) == true
                            end

                            local faithCost = 0
                            local canAffordFaith = false
                            if canFaithRule then
                                faithCost = pCity:GetUnitFaithPurchaseCost(unitTypeId, true) or 0
                                canAffordFaith = pCity:IsCanPurchase(true, true, unitTypeId, -1, -1, YieldTypes.YIELD_FAITH) == true
                            end

                            table.insert(purchasableUnits, {
                                __is_object = true,
                                unit_type_id = unitTypeId,
                                unit_type = unitRow.Type,
                                name = safeLocale(unitRow.Description or unitRow.Type),
                                gold_cost = goldCost,
                                faith_cost = faithCost,
                                can_afford_gold_now = canAffordGold,
                                can_afford_faith_now = canAffordFaith,
                            })
                        end
                    end
                end
            end
        end

        -- 7.3 可购买地块（校验 BUY_PLOTS_DISABLED == 0、非傀儡/非抵抗/非焚城及 F-06 科技资源过滤）
        local buyPlotsDisabled = (GameDefines and GameDefines.BUY_PLOTS_DISABLED) or 0
        if buyPlotsDisabled == 0 and (not isPuppet) and (not isInResistance) and (not isRazing) then
            local numCityPlots = pCity:GetNumCityPlots() or 0
            for i = 0, numCityPlots - 1 do
                local pPlot = pCity:GetCityIndexPlot(i)
                if pPlot ~= nil and pPlot:IsRevealed(activeTeam, false) == true then
                    local px, py = pPlot:GetX(), pPlot:GetY()
                    if pCity:CanBuyPlotAt(px, py, true) == true then
                        local canAffordNow = pCity:CanBuyPlotAt(px, py, false) == true
                        local goldCost = pCity:GetBuyPlotCost(px, py) or 0
                        local terrainStr = resolveRowType(GameInfo and GameInfo.Terrains, pPlot:GetTerrainType()) or "UNKNOWN"
                        local featureStr = resolveRowType(GameInfo and GameInfo.Features, pPlot:GetFeatureType())
                        -- F-06 红线：必须传入 activeTeam，严禁泄露未解锁科技的战略资源
                        local resourceStr = resolveRowType(GameInfo and GameInfo.Resources, pPlot:GetResourceType(activeTeam))

                        table.insert(purchasablePlots, {
                            __is_object = true,
                            x = px,
                            y = py,
                            gold_cost = goldCost,
                            can_afford_now = canAffordNow,
                            terrain = terrainStr,
                            feature = featureStr,
                            is_hills = pPlot:IsHills() == true,
                            resource_type = resourceStr,
                        })
                    end
                end
            end
        end
    end

    return {
        __is_object = true,
        city = cityInfo,
        yields = yields,
        production_state = productionState,
        garrison_unit_id = garrisonUnitId,
        built_buildings = builtBuildings,
        ranged_attack_targets = rangedAttackTargets,
        purchasable_buildings = purchasableBuildings,
        purchasable_units = purchasableUnits,
        purchasable_plots = purchasablePlots,
    }
end

-- -----------------------------------------------------------------------------
-- 第 6 节：WP-B 城市治理深度扩展辅助工具（全部声明为 local，零状态缓存）
-- -----------------------------------------------------------------------------

-- CityAIFocusTypes 常用枚举名称顺序表（确保枚举解析确定性）
local CITY_FOCUS_ENUM_NAMES = {
    "CITY_AI_FOCUS_TYPE_DEFAULT",
    "CITY_AI_FOCUS_TYPE_FOOD",
    "CITY_AI_FOCUS_TYPE_PRODUCTION",
    "CITY_AI_FOCUS_TYPE_GOLD",
    "CITY_AI_FOCUS_TYPE_SCIENCE",
    "CITY_AI_FOCUS_TYPE_CULTURE",
    "CITY_AI_FOCUS_TYPE_FAITH",
    "CITY_AI_FOCUS_TYPE_GREAT_PEOPLE",
    "CITY_AI_FOCUS_TYPE_PRODUCTION_GROWTH",
    "CITY_AI_FOCUS_TYPE_GOLD_GROWTH",
}

-- -----------------------------------------------------------------------------
-- 函数：resolveCityFocusName(focusType)
-- 做什么：将引擎 CityAIFocusTypes 整数枚举值解析为规范枚举名字符串。
-- 为什么：避免把原始魔数暴露给上层智能体，未知枚举时回退为 "DEFAULT"。
-- 输入：focusType（整数或 nil）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveCityFocusName(focusType)
    if not isInteger(focusType) or CityAIFocusTypes == nil then
        return "CITY_AI_FOCUS_TYPE_DEFAULT"
    end
    for _, enumName in ipairs(CITY_FOCUS_ENUM_NAMES) do
        if CityAIFocusTypes[enumName] == focusType then
            return enumName
        end
    end
    for k, v in pairs(CityAIFocusTypes) do
        if type(k) == "string" and v == focusType then
            return k
        end
    end
    return "CITY_AI_FOCUS_TYPE_DEFAULT"
end

-- -----------------------------------------------------------------------------
-- 函数：cleanTooltipReason(rawText)
-- 做什么：清理 Civ5 提示文本中的换行与颜色标记，输出单行可读的不可建造原因。
-- 为什么：CanConstructTooltip / CanTrainTooltip 常含 [NEWLINE]、[COLOR_WARNING_TEXT] 等
--         UI 控制符，清理后便于外部 LLM 直接消费且不浪费上下文 token。
-- 输入：rawText（string 或 nil）。
-- 输出：string 或 nil（空文本返回 nil 以便 JSON 省略）。
-- -----------------------------------------------------------------------------
local function cleanTooltipReason(rawText)
    if type(rawText) ~= "string" or rawText == "" then
        return nil
    end
    local cleaned = string.gsub(rawText, "%[NEWLINE%]", " ")
    cleaned = string.gsub(cleaned, "%[ENDCOLOR%]", "")
    cleaned = string.gsub(cleaned, "%[COLOR_[^%]]*%]", "")
    cleaned = string.gsub(cleaned, "^%s+", "")
    cleaned = string.gsub(cleaned, "%s+$", "")
    cleaned = string.gsub(cleaned, "%s+", " ")
    if cleaned == "" then
        return nil
    end
    return cleaned
end

-- -----------------------------------------------------------------------------
-- 函数：classifyBuildingWonderKind(bldRow)
-- 做什么：依据 GameInfo.BuildingClasses 判定建筑是否为世界奇观、国家奇观或团队奇观。
-- 为什么：对齐官方 ProductionPopup.lua:536，方便智能体区分普通建筑与奇观抢建优先级。
-- 输入：bldRow（GameInfo.Buildings 条目）。
-- 输出：(isWorldWonder: boolean, isNationalWonder: boolean, isTeamWonder: boolean)。
-- -----------------------------------------------------------------------------
local function classifyBuildingWonderKind(bldRow)
    if type(bldRow) ~= "table" or bldRow.BuildingClass == nil
        or GameInfo == nil or GameInfo.BuildingClasses == nil
    then
        return false, false, false
    end
    local okCls, clsRow = pcall(function() return GameInfo.BuildingClasses[bldRow.BuildingClass] end)
    if not okCls or type(clsRow) ~= "table" then
        return false, false, false
    end
    local isWorld = (type(clsRow.MaxGlobalInstances) == "number" and clsRow.MaxGlobalInstances > 0)
    local isNational = (type(clsRow.MaxPlayerInstances) == "number" and clsRow.MaxPlayerInstances > 0)
    local isTeam = (type(clsRow.MaxTeamInstances) == "number" and clsRow.MaxTeamInstances > 0)
    return isWorld, isNational, isTeam
end

-- -----------------------------------------------------------------------------
-- 函数：serializeProductionQueue(pCity)
-- 做什么：遍历城市当前完整生产队列（0 .. GetOrderQueueLength()-1），解析每条订单详情。
-- 为什么：对齐官方 CityView.lua:680 与 ProductionPopup.lua:963-992，使智能体可准确
--         查看多级队列排期并精确指定 POP_QUEUE_ITEM / SWAP_QUEUE_ITEM 的 0-based 索引。
-- 输入：pCity（己方 City 对象）。
-- 输出：数组（每项带 __is_object = true）。
-- -----------------------------------------------------------------------------
local function serializeProductionQueue(pCity)
    local queue = {}
    local queueLen = safeNumberMethod(pCity, "GetOrderQueueLength", 0)
    if queueLen <= 0 or pCity.GetOrderFromQueue == nil then
        return queue
    end

    local orderTrain = OrderTypes and OrderTypes.ORDER_TRAIN
    local orderConstruct = OrderTypes and OrderTypes.ORDER_CONSTRUCT
    local orderCreate = OrderTypes and OrderTypes.ORDER_CREATE
    local orderMaintain = OrderTypes and OrderTypes.ORDER_MAINTAIN

    for idx = 0, queueLen - 1 do
        local okOrd, qOrderType, qData1 = pcall(function()
            return pCity:GetOrderFromQueue(idx)
        end)
        if okOrd and qOrderType ~= nil and isInteger(qData1) then
            local category = "UNKNOWN"
            local itemType = nil
            local itemName = "UNKNOWN"
            local prodStored = 0
            local prodNeeded = 0
            local turnsLeft = -1

            if orderTrain ~= nil and qOrderType == orderTrain then
                category = "UNIT"
                local row = GameInfo and GameInfo.Units and GameInfo.Units[qData1]
                itemType = row and row.Type or nil
                itemName = safeLocale((row and row.Description) or itemType or tostring(qData1))
                prodStored = safeNumberMethod(pCity, "GetUnitProduction", 0, qData1)
                prodNeeded = safeNumberMethod(pCity, "GetUnitProductionNeeded", 0, qData1)
                turnsLeft = safeNumberMethod(pCity, "GetUnitProductionTurnsLeft", -1, qData1, idx)
            elseif orderConstruct ~= nil and qOrderType == orderConstruct then
                category = "BUILDING"
                local row = GameInfo and GameInfo.Buildings and GameInfo.Buildings[qData1]
                itemType = row and row.Type or nil
                itemName = safeLocale((row and row.Description) or itemType or tostring(qData1))
                prodStored = safeNumberMethod(pCity, "GetBuildingProduction", 0, qData1)
                prodNeeded = safeNumberMethod(pCity, "GetBuildingProductionNeeded", 0, qData1)
                turnsLeft = safeNumberMethod(pCity, "GetBuildingProductionTurnsLeft", -1, qData1, idx)
            elseif orderCreate ~= nil and qOrderType == orderCreate then
                category = "PROJECT"
                local row = GameInfo and GameInfo.Projects and GameInfo.Projects[qData1]
                itemType = row and row.Type or nil
                itemName = safeLocale((row and row.Description) or itemType or tostring(qData1))
                prodStored = safeNumberMethod(pCity, "GetProjectProduction", 0, qData1)
                prodNeeded = safeNumberMethod(pCity, "GetProjectProductionNeeded", 0, qData1)
                turnsLeft = safeNumberMethod(pCity, "GetProjectProductionTurnsLeft", -1, qData1, idx)
            elseif orderMaintain ~= nil and qOrderType == orderMaintain then
                category = "PROCESS"
                local row = GameInfo and GameInfo.Processes and GameInfo.Processes[qData1]
                itemType = row and row.Type or nil
                itemName = safeLocale((row and row.Description) or itemType or tostring(qData1))
                turnsLeft = -1
            end

            local progressPct = 0
            if prodNeeded > 0 then
                progressPct = trunc2(math.min(100, (prodStored / prodNeeded) * 100))
            end

            table.insert(queue, {
                __is_object = true,
                queue_index = idx,
                order_category = category,
                item_id = qData1,
                item_type = itemType,
                name = itemName,
                production_stored = prodStored,
                production_needed = prodNeeded,
                progress_pct = progressPct,
                turns_left = turnsLeft,
            })
        end
    end
    return queue
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetCityProductionOptions(activePlayerID, cityID, includeUnavailable)
-- 做什么：查询单座己方城市的全部可生产建筑（含奇观标记）、单位、项目、进程转化清单
--         以及当前完整生产队列明细（CityProductionOptionsDTO）。
-- 为什么：
--   1. V1 GetCityDetail 仅提供购买报价单与队首摘要，缺少完整可生产列表与队列明细；
--   2. 严格参照本机官方 ProductionPopup.lua:398-724 双层校验（(id, 0, 1) 判定列表可见，
--      无参调用判定当前是否立即合法，不可建造时经 CanConstructTooltip / CanTrainTooltip
--      采集原因），AI 回合零选区副作用可安全放行。
-- 输入：activePlayerID（存活玩家 ID）、cityID（己方城市整数 ID）、
--       includeUnavailable（可选布尔值，默认 true；false 时仅导出当前可立即建造项）。
-- 输出：CityProductionOptionsDTO（带 __is_object = true）或 error DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetCityProductionOptions(activePlayerID, cityID, includeUnavailable)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end
    if not isInteger(cityID) then
        return makeErrorDto("Invalid city ID: " .. tostring(cityID))
    end

    local pCity = pPlayer:GetCityByID(cityID)
    if pCity == nil or pCity:GetOwner() ~= activePlayerID then
        return makeErrorDto("City not found or not owned by player: " .. tostring(cityID))
    end

    local wantUnavailable = (includeUnavailable ~= false)
    local prodRate = (YieldTypes and safeNumberMethod(pCity, "GetYieldRate", 0, YieldTypes.YIELD_PRODUCTION)) or 0
    local queue = serializeProductionQueue(pCity)

    local producibleBuildings = {}
    local producibleUnits = {}
    local producibleProjects = {}
    local producibleProcesses = {}

    if GameInfo ~= nil then
        -- 1. 建筑与世界/国家/团队奇观
        if GameInfo.Buildings ~= nil then
            for bld in GameInfo.Buildings() do
                if bld ~= nil and bld.ID ~= nil and bld.Type ~= nil then
                    local bldId = bld.ID
                    local visibleInList = (safeCallMethod(pCity, "CanConstruct", bldId, 0, 1) == true)
                    local canBuildNow = (safeCallMethod(pCity, "CanConstruct", bldId) == true)
                    if visibleInList or canBuildNow then
                        if canBuildNow or wantUnavailable then
                            local isWorld, isNational, isTeam = classifyBuildingWonderKind(bld)
                            local cost = safeNumberMethod(pCity, "GetBuildingProductionNeeded", 0, bldId)
                            local stored = safeNumberMethod(pCity, "GetBuildingProduction", 0, bldId)
                            local turnsLeft = canBuildNow
                                and safeNumberMethod(pCity, "GetBuildingProductionTurnsLeft", -1, bldId)
                                or -1
                            local disabledReason = nil
                            if not canBuildNow then
                                disabledReason = cleanTooltipReason(safeCallMethod(pCity, "CanConstructTooltip", bldId))
                            end
                            table.insert(producibleBuildings, {
                                __is_object = true,
                                building_id = bldId,
                                building_type = bld.Type,
                                name = safeLocale(bld.Description or bld.Type),
                                production_cost = cost,
                                production_stored = stored,
                                turns_left = turnsLeft,
                                can_build_now = canBuildNow,
                                disabled_reason = disabledReason,
                                is_world_wonder = isWorld,
                                is_national_wonder = isNational,
                                is_team_wonder = isTeam,
                            })
                        end
                    end
                end
            end
        end

        -- 2. 可训练单位
        if GameInfo.Units ~= nil then
            for unitRow in GameInfo.Units() do
                if unitRow ~= nil and unitRow.ID ~= nil and unitRow.Type ~= nil then
                    local unitId = unitRow.ID
                    local visibleInList = (safeCallMethod(pCity, "CanTrain", unitId, 0, 1) == true)
                    local canBuildNow = (safeCallMethod(pCity, "CanTrain", unitId) == true)
                    if visibleInList or canBuildNow then
                        if canBuildNow or wantUnavailable then
                            local cost = safeNumberMethod(pCity, "GetUnitProductionNeeded", 0, unitId)
                            local stored = safeNumberMethod(pCity, "GetUnitProduction", 0, unitId)
                            local turnsLeft = canBuildNow
                                and safeNumberMethod(pCity, "GetUnitProductionTurnsLeft", -1, unitId)
                                or -1
                            local disabledReason = nil
                            if not canBuildNow then
                                disabledReason = cleanTooltipReason(safeCallMethod(pCity, "CanTrainTooltip", unitId))
                            end
                            table.insert(producibleUnits, {
                                __is_object = true,
                                unit_type_id = unitId,
                                unit_type = unitRow.Type,
                                name = safeLocale(unitRow.Description or unitRow.Type),
                                production_cost = cost,
                                production_stored = stored,
                                turns_left = turnsLeft,
                                can_build_now = canBuildNow,
                                disabled_reason = disabledReason,
                            })
                        end
                    end
                end
            end
        end

        -- 3. 可创建项目（如阿波罗计划、曼哈顿计划、世界工程等）
        if GameInfo.Projects ~= nil then
            for proj in GameInfo.Projects() do
                if proj ~= nil and proj.ID ~= nil and proj.Type ~= nil then
                    local projId = proj.ID
                    local visibleInList = (safeCallMethod(pCity, "CanCreate", projId, 0, 1) == true)
                    local canBuildNow = (safeCallMethod(pCity, "CanCreate", projId) == true)
                    if visibleInList or canBuildNow then
                        if canBuildNow or wantUnavailable then
                            local cost = safeNumberMethod(pCity, "GetProjectProductionNeeded", 0, projId)
                            local stored = safeNumberMethod(pCity, "GetProjectProduction", 0, projId)
                            local turnsLeft = canBuildNow
                                and safeNumberMethod(pCity, "GetProjectProductionTurnsLeft", -1, projId)
                                or -1
                            local disabledReason = nil
                            if not canBuildNow then
                                disabledReason = cleanTooltipReason(safeCallMethod(pCity, "CanCreateTooltip", projId))
                            end
                            table.insert(producibleProjects, {
                                __is_object = true,
                                project_id = projId,
                                project_type = proj.Type,
                                name = safeLocale(proj.Description or proj.Type),
                                production_cost = cost,
                                production_stored = stored,
                                turns_left = turnsLeft,
                                can_build_now = canBuildNow,
                                disabled_reason = disabledReason,
                            })
                        end
                    end
                end
            end
        end

        -- 4. 可维持进程（如财富/科研转化）
        if GameInfo.Processes ~= nil then
            for proc in GameInfo.Processes() do
                if proc ~= nil and proc.ID ~= nil and proc.Type ~= nil then
                    local procId = proc.ID
                    local canMaintain = (safeCallMethod(pCity, "CanMaintain", procId) == true)
                    if canMaintain then
                        table.insert(producibleProcesses, {
                            __is_object = true,
                            process_id = procId,
                            process_type = proc.Type,
                            name = safeLocale(proc.Description or proc.Type),
                            can_build_now = true,
                        })
                    end
                end
            end
        end
    end

    return {
        __is_object = true,
        city_id = pCity:GetID(),
        city_name = pCity:GetName() or "",
        is_puppet = pCity:IsPuppet() == true,
        is_in_resistance = pCity:IsResistance() == true,
        is_razing = pCity:IsRazing() == true,
        production_rate = prodRate,
        production_queue = queue,
        producible_buildings = producibleBuildings,
        producible_units = producibleUnits,
        producible_projects = producibleProjects,
        producible_processes = producibleProcesses,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetCityCitizens(activePlayerID, cityID)
-- 做什么：采集单座己方城市的 3 环归属地块工作/锁定状态、建筑专家槽位、伟人点数进度、
--         城市聚焦模式、避涨人口、空闲市民数、爱戴国王日需求与首都路网连通状态。
-- 为什么：
--   1. 为智能体提供与原生 CityView.lua 完全等价的市民与专家微操观测能力；
--   2. 严守战争迷雾红线：仅导出已揭盲且归属本玩家的地块，资源严格调用
--      pPlot:GetResourceType(activeTeam) 过滤未解锁战略资源（F-06）。
-- 输入：activePlayerID（存活玩家 ID）、cityID（己方城市整数 ID）。
-- 输出：CityCitizensDTO（带 __is_object = true）或 error DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetCityCitizens(activePlayerID, cityID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end
    if not isInteger(cityID) then
        return makeErrorDto("Invalid city ID: " .. tostring(cityID))
    end

    local pCity = pPlayer:GetCityByID(cityID)
    if pCity == nil or pCity:GetOwner() ~= activePlayerID then
        return makeErrorDto("City not found or not owned by player: " .. tostring(cityID))
    end

    local activeTeam = pPlayer:GetTeam()
    local focusEnum = safeNumberMethod(pCity, "GetFocusType", -1)
    local focusName = resolveCityFocusName(focusEnum)
    local avoidGrowth = (safeCallMethod(pCity, "IsForcedAvoidGrowth") == true)
    local noAutoSpecialists = (safeCallMethod(pCity, "IsNoAutoAssignSpecialists") == true)

    local slackerTypeId = (GameDefines and GameDefines.DEFAULT_SPECIALIST) or 0
    local slackerCount = safeNumberMethod(pCity, "GetSpecialistCount", 0, slackerTypeId)

    local isConnectedToCapital = (safeCallMethod(pCity, "IsCapitalConnectedToCapital") == true)
    local wltkTurns = safeNumberMethod(pCity, "GetWeLoveTheKingDayCounter", 0)
    local demandedResId = safeNumberMethod(pCity, "GetResourceDemanded", -1, true)
    local demandedResType = nil
    if demandedResId >= 0 then
        demandedResType = resolveRowType(GameInfo and GameInfo.Resources, demandedResId)
    end

    -- 1. 3 环内己方归属地块工作态与 6 项产出
    local workedPlots = {}
    local numCityPlots = safeNumberMethod(pCity, "GetNumCityPlots", 0)
    for i = 0, numCityPlots - 1 do
        local pPlot = safeCallMethod(pCity, "GetCityIndexPlot", i)
        if pPlot ~= nil
            and pPlot:GetOwner() == activePlayerID
            and pPlot:IsRevealed(activeTeam, false) == true
        then
            local px, py = pPlot:GetX(), pPlot:GetY()
            local isWorked = (safeCallMethod(pCity, "IsWorkingPlot", pPlot) == true)
            local isForced = (safeCallMethod(pCity, "IsForcedWorkingPlot", pPlot) == true)
            local canWork = (i == 0) or (safeCallMethod(pCity, "CanWork", pPlot) == true)

            local workedByOtherCityId = nil
            local pWorkingCity = safeCallMethod(pPlot, "GetWorkingCity")
            if pWorkingCity ~= nil and pWorkingCity:GetID() ~= cityID then
                if safeCallMethod(pWorkingCity, "IsWorkingPlot", pPlot) == true then
                    workedByOtherCityId = pWorkingCity:GetID()
                end
            end

            local terrainStr = resolveRowType(GameInfo and GameInfo.Terrains, pPlot:GetTerrainType()) or "UNKNOWN"
            local featureStr = resolveRowType(GameInfo and GameInfo.Features, pPlot:GetFeatureType())
            local impStr = resolveRowType(GameInfo and GameInfo.Improvements, safeCallMethod(pPlot, "GetImprovementType"))
            local isPillaged = (safeCallMethod(pPlot, "IsImprovementPillaged") == true)
            -- F-06 红线：严格传入 activeTeam 过滤未解锁科技的战略资源
            local resStr = resolveRowType(GameInfo and GameInfo.Resources, pPlot:GetResourceType(activeTeam))

            local plotYields = {
                __is_object = true,
                food = (YieldTypes and safeNumberMethod(pPlot, "GetYield", 0, YieldTypes.YIELD_FOOD)) or 0,
                production = (YieldTypes and safeNumberMethod(pPlot, "GetYield", 0, YieldTypes.YIELD_PRODUCTION)) or 0,
                gold = (YieldTypes and safeNumberMethod(pPlot, "GetYield", 0, YieldTypes.YIELD_GOLD)) or 0,
                science = (YieldTypes and safeNumberMethod(pPlot, "GetYield", 0, YieldTypes.YIELD_SCIENCE)) or 0,
                culture = (YieldTypes and safeNumberMethod(pPlot, "GetYield", 0, YieldTypes.YIELD_CULTURE)) or 0,
                faith = (YieldTypes and safeNumberMethod(pPlot, "GetYield", 0, YieldTypes.YIELD_FAITH)) or 0,
            }

            table.insert(workedPlots, {
                __is_object = true,
                plot_index = i,
                x = px,
                y = py,
                is_city_center = (i == 0),
                is_worked = isWorked,
                is_forced = isForced,
                can_work = canWork,
                worked_by_other_city_id = workedByOtherCityId,
                terrain = terrainStr,
                feature = featureStr,
                is_hills = (pPlot:IsHills() == true),
                improvement_type = impStr,
                is_pillaged = isPillaged,
                resource_type = resStr,
                yields = plotYields,
            })
        end
    end

    -- 2. 已建成建筑的专家槽位与当前指派数（参照 CityView.lua:412, 429, 2354）
    local specialistBuildings = {}
    if GameInfo ~= nil and GameInfo.Buildings ~= nil then
        for bld in GameInfo.Buildings() do
            if bld ~= nil and bld.ID ~= nil and bld.Type ~= nil then
                local realCount = safeNumberMethod(pCity, "GetNumRealBuilding", 0, bld.ID)
                if realCount > 0 then
                    local slotsTotal = safeNumberMethod(pCity, "GetNumSpecialistsAllowedByBuilding", 0, bld.ID)
                    if slotsTotal > 0 then
                        local slotsAssigned = safeNumberMethod(pCity, "GetNumSpecialistsInBuilding", 0, bld.ID)
                        local canAdd = (safeCallMethod(pCity, "IsCanAddSpecialistToBuilding", bld.ID) == true)
                        local specTypeStr = bld.SpecialistType
                        local specId = -1
                        if specTypeStr ~= nil and GameInfo.Specialists ~= nil then
                            local okSp, spRow = pcall(function() return GameInfo.Specialists[specTypeStr] end)
                            if okSp and type(spRow) == "table" and isInteger(spRow.ID) then
                                specId = spRow.ID
                            end
                        end
                        table.insert(specialistBuildings, {
                            __is_object = true,
                            building_id = bld.ID,
                            building_type = bld.Type,
                            name = safeLocale(bld.Description or bld.Type),
                            specialist_type = specTypeStr,
                            specialist_id = specId,
                            slots_total = slotsTotal,
                            slots_assigned = slotsAssigned,
                            can_add_specialist = canAdd,
                        })
                    end
                end
            end
        end
    end

    -- 3. 伟人点数进度（参照 CityView.lua:1097-1118）
    local greatPersonProgress = {}
    if GameInfo ~= nil and GameInfo.Specialists ~= nil then
        for sp in GameInfo.Specialists() do
            if sp ~= nil and sp.ID ~= nil and sp.GreatPeopleUnitClass ~= nil then
                local progress = safeNumberMethod(pCity, "GetSpecialistGreatPersonProgress", 0, sp.ID)
                local assignedCount = safeNumberMethod(pCity, "GetSpecialistCount", 0, sp.ID)
                local ratePerTurn = assignedCount * (type(sp.GreatPeopleRateChange) == "number" and sp.GreatPeopleRateChange or 0)
                if progress > 0 or assignedCount > 0 then
                    local threshold = 0
                    if GameInfo.UnitClasses ~= nil then
                        local okUc, ucRow = pcall(function() return GameInfo.UnitClasses[sp.GreatPeopleUnitClass] end)
                        if okUc and type(ucRow) == "table" and isInteger(ucRow.ID) then
                            threshold = safeNumberMethod(pCity, "GetSpecialistUpgradeThreshold", 0, ucRow.ID)
                        end
                    end
                    table.insert(greatPersonProgress, {
                        __is_object = true,
                        specialist_id = sp.ID,
                        specialist_type = sp.Type,
                        unit_class = sp.GreatPeopleUnitClass,
                        progress = progress,
                        threshold = threshold,
                        assigned_specialists = assignedCount,
                        base_rate_per_turn = ratePerTurn,
                    })
                end
            end
        end
    end

    return {
        __is_object = true,
        city_id = cityID,
        city_name = pCity:GetName() or "",
        population = pCity:GetPopulation() or 0,
        focus_type = focusName,
        avoid_growth = avoidGrowth,
        no_auto_assign_specialists = noAutoSpecialists,
        slacker_count = slackerCount,
        is_connected_to_capital = isConnectedToCapital,
        we_love_the_king_turns_left = wltkTurns,
        demanded_resource = demandedResType,
        worked_plots = workedPlots,
        specialist_buildings = specialistBuildings,
        great_person_progress = greatPersonProgress,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetPendingCityCapture(activePlayerID, capturePopupMeta)
-- 做什么：根据调度层捕获的 BUTTONPOPUP_CITY_CAPTURED 弹窗元数据，实时校验攻占城市
--         有效性与归属，计算全部合法处置选项（ANNEX/PUPPET/RAZE/LIBERATE）及不快乐度预测。
-- 为什么：
--   1. 严格维持 CAB_Collector 100% 纯只读零状态（弹窗瞬态由 CAB_Dispatcher 私有托管）；
--   2. 严格参照本机官方 PuppetCityPopup.lua:40-108 与 EXP-V2-02 实机验真结果计算
--      can_annex / can_raze / can_liberate 与 GetUnhappinessForecast 差分值。
-- 输入：activePlayerID（存活玩家 ID）、capturePopupMeta（table 或 nil）。
-- 输出：PendingCityCaptureDTO（带 __is_object = true）或 error DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetPendingCityCapture(activePlayerID, capturePopupMeta)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    if type(capturePopupMeta) ~= "table" or not isInteger(capturePopupMeta.city_id) then
        return {
            __is_object = true,
            has_pending_capture = false,
        }
    end

    local cityId = capturePopupMeta.city_id
    local pCity = pPlayer:GetCityByID(cityId)
    if pCity == nil or pCity:GetOwner() ~= activePlayerID then
        return {
            __is_object = true,
            has_pending_capture = false,
            stale = true,
        }
    end

    local isMinorCivBuyout = (capturePopupMeta.is_minor_civ_buyout == true)
    local isConquest = (capturePopupMeta.is_conquest == true)
    local liberatedPlayerId = isInteger(capturePopupMeta.liberated_player_id)
        and capturePopupMeta.liberated_player_id or -1

    local canAnnex = not (safeCallMethod(pPlayer, "MayNotAnnex") == true)
    local canPuppet = true
    local canRaze = (safeCallMethod(pPlayer, "CanRaze", pCity) == true)
    local canLiberate = (liberatedPlayerId >= 0 and liberatedPlayerId ~= activePlayerID)

    local unhappinessNow = safeNumberMethod(pPlayer, "GetUnhappiness", 0)
    local unhappinessAnnex = isMinorCivBuyout
        and safeNumberMethod(pPlayer, "GetUnhappinessForecast", unhappinessNow, nil, pCity)
        or safeNumberMethod(pPlayer, "GetUnhappinessForecast", unhappinessNow, pCity, nil)
    local unhappinessPuppet = safeNumberMethod(pPlayer, "GetUnhappinessForecast", unhappinessNow, nil, pCity)

    local availableDecisions = {}
    if canLiberate then
        table.insert(availableDecisions, "LIBERATE")
    end
    if canAnnex then
        table.insert(availableDecisions, "ANNEX")
    end
    if canPuppet then
        table.insert(availableDecisions, "PUPPET")
    end
    if canRaze then
        table.insert(availableDecisions, "RAZE")
    end

    return {
        __is_object = true,
        has_pending_capture = true,
        city_id = cityId,
        city_name = pCity:GetName() or "",
        x = pCity:GetX(),
        y = pCity:GetY(),
        pop = pCity:GetPopulation() or 0,
        capture_gold = isInteger(capturePopupMeta.capture_gold) and capturePopupMeta.capture_gold or 0,
        capture_culture = isInteger(capturePopupMeta.capture_culture) and capturePopupMeta.capture_culture or 0,
        capture_great_works = isInteger(capturePopupMeta.capture_great_works) and capturePopupMeta.capture_great_works or 0,
        is_minor_civ_buyout = isMinorCivBuyout,
        is_conquest = isConquest,
        original_owner_id = safeNumberMethod(pCity, "GetOriginalOwner", -1),
        previous_owner_id = safeNumberMethod(pCity, "GetPreviousOwner", -1),
        liberated_player_id = liberatedPlayerId,
        can_annex = canAnnex,
        can_puppet = canPuppet,
        can_raze = canRaze,
        can_liberate = canLiberate,
        unhappiness_delta_annex = unhappinessAnnex - unhappinessNow,
        unhappiness_delta_puppet = unhappinessPuppet - unhappinessNow,
        available_decisions = availableDecisions,
    }
end

