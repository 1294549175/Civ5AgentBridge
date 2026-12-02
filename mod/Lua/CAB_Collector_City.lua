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

