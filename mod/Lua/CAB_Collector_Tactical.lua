-- =============================================================================
-- 文件：mod/Lua/CAB_Collector_Tactical.lua
-- 职责：CAB_Collector 战术与地图态势采集域（横向拆分域 2/6）。
--       承载全局回合概览（BuildTurnOverview）与单位局部战术上下文及合法动作枚举
--       （BuildUnitContextAndCandidates）；后续 WP-A 在此扩展全图探索、通知流、
--       科技树与元数据只读查询。
-- 依赖：由门面 CAB_InfoCollector.lua 在 CAB_Collector_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Collector_Internal
if type(Core) ~= "table" or type(CAB_Collector) ~= "table" then
    error("CAB_Collector_Tactical.lua must be loaded via CAB_InfoCollector.lua facade")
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
-- 第 4 节：聚合与局部战术查询主接口（WP-3，对应《模块内部接口设计.md》§4.4 ~ §4.5）
-- -----------------------------------------------------------------------------

-- 原生 BNW 空军最大射程上限（隐形轰炸机射程 20），防止异常数据导致过大扫描卡死
local MAX_AIR_SCAN_RADIUS = 20

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.BuildTurnOverview(activePlayerID)  [F5]
-- 做什么：聚合当前回合玩家可见的全局态势（TurnOverviewDTO），包括回合号、文明名、
--         全量帝国经济与资源、己方存活单位、己方城市摘要、全图可见敌军、已探索非己方城市
--         及当前回合结束阻塞诊断。
-- 为什么：严格聚合复用 GetEmpireEconomy / GetVisibilitySummary / GetEndTurnStatus /
--         SerializeUnitSummary / SerializeCitySummary，杜绝重复扫描逻辑并保证与《03》§2.1
--         及《模块内部接口设计.md》§4.4 100% 向下兼容。
-- 输入：activePlayerID（当前玩家 ID）。
-- 输出：TurnOverviewDTO 表（带 __is_object = true）；非法/非存活玩家返回
--       { __is_object = true, error = "..." }。
-- -----------------------------------------------------------------------------
function CAB_Collector.BuildTurnOverview(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local economy = CAB_Collector.GetEmpireEconomy(activePlayerID)
    local visibilitySummary, _ = CAB_Collector.GetVisibilitySummary(activePlayerID)
    local endTurnStatus = CAB_Collector.GetEndTurnStatus(activePlayerID)

    local ourUnits = {}
    for pUnit in pPlayer:Units() do
        local uDto = CAB_Collector.SerializeUnitSummary(pUnit)
        if uDto ~= nil then
            table.insert(ourUnits, uDto)
        end
    end

    local ourCities = {}
    for pCity in pPlayer:Cities() do
        local cDto = CAB_Collector.SerializeCitySummary(pCity)
        if cDto ~= nil then
            table.insert(ourCities, cDto)
        end
    end

    local turnNumber = (Game ~= nil and Game.GetGameTurn ~= nil and Game.GetGameTurn()) or 0
    local playerCiv = pPlayer:GetCivilizationShortDescription() or ""

    return {
        __is_object = true,
        turn_number = turnNumber,
        active_player_id = activePlayerID,
        player_civ = playerCiv,
        yields = economy,
        our_units = ourUnits,
        visible_enemies = visibilitySummary.visible_enemies,
        our_cities = ourCities,
        visible_enemy_cities = visibilitySummary.visible_enemy_cities,
        end_turn_status = endTurnStatus,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.BuildUnitContextAndCandidates(activePlayerID, unitID, radius)  [F6]
-- 做什么：采集指定己方存活单位周边六边形战场网格（surrounding_tiles）及全部经引擎校验合法的
--         原子候选动作列表（candidate_actions：MOVE_STEP / MELEE_ATTACK / RANGE_ATTACK /
--         AIR_STRIKE / SETUP_FOR_RANGED / FORTIFY / HEAL / SKIP_TURN）。
-- 为什么：
--   1. 严格执行战争迷雾 5 条红线（F-01 ~ F-05）：黑雾格零信息泄露仅相邻陆海生成探路移动；
--      迷雾格省略动态改良与单位；远程/空袭判定仅允许对实时可见格或已探索交战敌城调用
--      CanRangeStrikeAt，杜绝普通迷雾侧信道探测；
--   2. 严格规避原版 BNW DLL 移动查询缺陷（A-05），统一复用 CanUnitMoveThrough + 1UPT；
--   3. 仅面向原生 BNW 与 IGE 兼容（D-05），不引入外部空袭 Mod 依赖，且原地动作探测期间
--      使用 pcall 包裹并在退出前无条件恢复原 UI 选区（存活复选，否则 ClearSelectionList）。
-- 输入：activePlayerID（玩家 ID）、unitID（己方单位 ID）、radius（可选网格半径，默认取
--       CAB_Config.DEFAULT_SCAN_RADIUS 并钳制至 [0, CAB_Config.MAX_SCAN_RADIUS]）。
-- 输出：UnitTacticalContextDTO（带 __is_object = true）；非法入参返回
--       { __is_object = true, error = "..." }。
-- -----------------------------------------------------------------------------
function CAB_Collector.BuildUnitContextAndCandidates(activePlayerID, unitID, radius)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end
    if not isInteger(unitID) then
        return makeErrorDto("Invalid unit ID: " .. tostring(unitID))
    end

    local pUnit = pPlayer:GetUnitByID(unitID)
    if not isUnitAlive(pUnit) or pUnit:GetOwner() ~= activePlayerID then
        return makeErrorDto("Unit not found or dead: " .. tostring(unitID))
    end

    local defaultRadius = (CAB_Config and CAB_Config.DEFAULT_SCAN_RADIUS) or 3
    local maxRadius = (CAB_Config and CAB_Config.MAX_SCAN_RADIUS) or 8

    local r
    if radius == nil then
        r = defaultRadius
    else
        local numR = tonumber(radius)
        if numR == nil or numR ~= numR then
            return makeErrorDto("Invalid radius: " .. tostring(radius))
        end
        r = math.floor(numR)
    end
    if r < 0 then
        r = 0
    elseif r > maxRadius then
        r = maxRadius
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    local ux, uy = pUnit:GetX(), pUnit:GetY()
    local movesLeft = pUnit:MovesLeft() or 0
    local uDomain = pUnit:GetDomainType()
    local isAirUnit = (DomainTypes ~= nil and uDomain == DomainTypes.DOMAIN_AIR)
    local unitRange = math.max(0, math.floor(pUnit:Range() or 0))
    local selfIsCombat = (pUnit.IsCombatUnit ~= nil and pUnit:IsCombatUnit() == true) or false
    local unitCanAttack = true
    if pUnit.IsCanAttack ~= nil then
        local okCanAtk, canAtkRes = pcall(function() return pUnit:IsCanAttack() end)
        if okCanAtk then
            unitCanAttack = (canAtkRes == true)
        end
    end

    -- 计算内部扫描半径：surrounding_tiles 严格按 r 过滤，候选动作覆盖邻格与真实射程
    local effectiveRange = 0
    if isAirUnit then
        effectiveRange = math.min(unitRange, MAX_AIR_SCAN_RADIUS)
    else
        effectiveRange = math.min(unitRange, maxRadius)
    end
    local scanRadius = r
    if movesLeft > 0 and scanRadius < 1 then
        scanRadius = 1
    end
    if effectiveRange > scanRadius then
        scanRadius = effectiveRange
    end

    local tiles = {}
    local candidates = {}
    local actIdx = 1

    local function addCandidate(aType, tx, ty, cost, note, preview)
        table.insert(candidates, {
            __is_object = true,
            action_id = string.format("ACT_%02d", actIdx),
            action_type = aType,
            target_x = tx,
            target_y = ty,
            estimated_cost_moves = cost,
            combat_preview = preview,
            note = note or "",
        })
        actIdx = actIdx + 1
    end

    -- 1. 扫描周边六边形网格并枚举移动 / 近战 / 远程 / 空袭候选
    for dx = -scanRadius, scanRadius do
        for dy = -scanRadius, scanRadius do
            local pPlot = (Map ~= nil and Map.GetPlotXY ~= nil) and Map.GetPlotXY(ux, uy, dx, dy) or nil
            if pPlot ~= nil then
                local px, py = pPlot:GetX(), pPlot:GetY()
                local dist = Map.PlotDistance(ux, uy, px, py)
                if dist <= scanRadius then
                    local isRev = pPlot:IsRevealed(activeTeam, false) == true

                    if not isRev then
                        -- F-05 红线：未探索黑雾格绝不加入 surrounding_tiles，绝不调用远程探测，
                        -- 仅对相邻 1 格且仍有移动力的非空军单位生成无预览探路 MOVE_STEP
                        if dist == 1 and movesLeft > 0 and (not isAirUnit) then
                            addCandidate("MOVE_STEP", px, py, 1.0, "Explore adjacent unrevealed hex", nil)
                        end
                    else
                        local isVis = pPlot:IsVisible(activeTeam, false) == true
                        local friendlyId, enemyOnTile = nil, nil
                        if isVis then
                            -- F-01 / F-02：仅实时可见格采集单位，InspectPlotUnits 自动过滤隐形敌军
                            friendlyId, enemyOnTile = CAB_Collector.InspectPlotUnits(pPlot, activePlayerID)
                        end

                        local pPlotCity = pPlot:GetPlotCity()
                        local isHostileCity = false
                        local cityDto = nil
                        if pPlotCity ~= nil then
                            local cOwner = pPlotCity:GetOwner()
                            isHostileCity = (cOwner ~= activePlayerID) and isTeamAtWarWithPlayer(pActiveTeam, cOwner)
                            cityDto = {
                                __is_object = true,
                                city_id = pPlotCity:GetID(),
                                owner_id = cOwner,
                                name = pPlotCity:GetName() or "",
                                is_hostile = isHostileCity,
                            }
                        end

                        -- 导出半径 r 内的已探索地块（F-04：非可见迷雾格省略 improvement/单位）
                        if dist <= r then
                            local terrainStr = resolveRowType(GameInfo and GameInfo.Terrains, pPlot:GetTerrainType()) or "UNKNOWN"
                            local featureStr = resolveRowType(GameInfo and GameInfo.Features, pPlot:GetFeatureType())
                            local improvementStr = nil
                            if isVis then
                                improvementStr = resolveRowType(GameInfo and GameInfo.Improvements, pPlot:GetImprovementType())
                            end
                            table.insert(tiles, {
                                __is_object = true,
                                x = px,
                                y = py,
                                distance = dist,
                                visibility = isVis and "VISIBLE" or "REVEALED_FOG",
                                terrain = terrainStr,
                                feature = featureStr,
                                is_hills = pPlot:IsHills() == true,
                                has_river = pPlot:IsRiver() == true,
                                improvement = improvementStr,
                                friendly_unit_id = friendlyId,
                                enemy_unit = enemyOnTile,
                                city = cityDto,
                            })
                        end

                        -- 枚举相邻 1 格移动或近战/攻城攻击候选（非空军且仍有移动力）
                        if dist == 1 and movesLeft > 0 and (not isAirUnit) then
                            local hasWarEnemy = false
                            if enemyOnTile ~= nil then
                                hasWarEnemy = (enemyOnTile.is_barbarian == true)
                                    or isTeamAtWarWithPlayer(pActiveTeam, enemyOnTile.owner_id)
                            end

                            if hasWarEnemy or isHostileCity then
                                local domainCanMelee = false
                                if DomainTypes ~= nil then
                                    if uDomain == DomainTypes.DOMAIN_LAND then
                                        domainCanMelee = not (pPlot:IsWater() == true)
                                    elseif uDomain == DomainTypes.DOMAIN_SEA then
                                        domainCanMelee = (pPlot:IsWater() == true) or isHostileCity
                                    end
                                end

                                if selfIsCombat
                                    and unitCanAttack
                                    and unitRange == 0
                                    and (pUnit:GetBaseCombatStrength() or 0) > 0
                                    and (not (pPlot:IsImpassable() == true))
                                    and domainCanMelee then
                                    local targetType = "ENEMY_CITY"
                                    local targetHp = 0
                                    if enemyOnTile ~= nil then
                                        targetType = enemyOnTile.unit_type
                                        targetHp = enemyOnTile.hp
                                    elseif pPlotCity ~= nil then
                                        targetHp = math.max(0, getMaxCityHp(pPlotCity) - (pPlotCity:GetDamage() or 0))
                                    end
                                    local preview = {
                                        __is_object = true,
                                        target_enemy_type = targetType,
                                        target_hp_before = targetHp,
                                        terrain_modifier_note = (pPlot:IsHills() == true) and "HILLS" or "FLAT",
                                    }
                                    addCandidate("MELEE_ATTACK", px, py, 1.0, "Melee attack target", preview)
                                end
                            elseif enemyOnTile == nil and (pPlotCity == nil or pPlotCity:GetOwner() == activePlayerID) then
                                -- A-05 避坑：统一经 CanUnitMoveThrough + 1UPT 同类检查，绝不触发原版 DLL 恒假缺陷
                                if CAB_Collector.CanUnitMoveThrough(pUnit, pPlot)
                                    and (not CAB_Collector.HasSameClassFriendlyUnit(pPlot, activePlayerID, selfIsCombat)) then
                                    addCandidate("MOVE_STEP", px, py, 1.0, "Step move to adjacent hex", nil)
                                end
                            end
                        end

                        -- 枚举射程内远程打击或空军空袭候选
                        -- F-03 红线：仅允许对实时可见格或已探索交战敌城格调用 CanRangeStrikeAt，
                        -- 严禁对普通迷雾格探测以防止侧信道泄露隐匿敌军位置
                        local canProbeRange = isVis or (isRev and isHostileCity)
                        if canProbeRange and dist >= 1 and movesLeft > 0 and unitRange >= dist then
                            local okRange, canRange = pcall(function()
                                return pUnit:CanRangeStrikeAt(px, py, true, false)
                            end)
                            if okRange and canRange == true then
                                local aType = isAirUnit and "AIR_STRIKE" or "RANGE_ATTACK"
                                local preview = nil
                                if enemyOnTile ~= nil then
                                    preview = {
                                        __is_object = true,
                                        target_enemy_type = enemyOnTile.unit_type,
                                        target_hp_before = enemyOnTile.hp,
                                        terrain_modifier_note = (pPlot:IsHills() == true) and "HILLS" or "FLAT",
                                    }
                                elseif isHostileCity and pPlotCity ~= nil then
                                    preview = {
                                        __is_object = true,
                                        target_enemy_type = "ENEMY_CITY",
                                        target_hp_before = math.max(0, getMaxCityHp(pPlotCity) - (pPlotCity:GetDamage() or 0)),
                                        terrain_modifier_note = (pPlot:IsHills() == true) and "HILLS" or "FLAT",
                                    }
                                end
                                addCandidate(
                                    aType,
                                    px,
                                    py,
                                    1.0,
                                    aType .. " at (" .. tostring(px) .. "," .. tostring(py) .. ")",
                                    preview
                                )
                            end
                        end
                    end
                end
            end
        end
    end

    -- 2. 枚举原地动作（SETUP_FOR_RANGED / FORTIFY / HEAL / SKIP_TURN）
    -- 唯一允许的临时 UI 选区探测：pcall 兜底确保异常路径也无条件恢复原选区（A-03 / D-05）
    if movesLeft > 0 then
        local prevSelected = (UI ~= nil and UI.GetHeadSelectedUnit ~= nil) and UI.GetHeadSelectedUnit() or nil
        local didChangeSelection = false

        local function restoreSelection()
            if not didChangeSelection or UI == nil then
                return
            end
            if isUnitAlive(prevSelected) then
                if UI.SelectUnit ~= nil then
                    pcall(UI.SelectUnit, prevSelected)
                end
            else
                if UI.ClearSelectionList ~= nil then
                    pcall(UI.ClearSelectionList)
                end
            end
            didChangeSelection = false
        end

        pcall(function()
            if UI ~= nil and UI.SelectUnit ~= nil then
                local alreadySelected = (
                    isUnitAlive(prevSelected)
                    and prevSelected:GetID() == pUnit:GetID()
                    and prevSelected:GetOwner() == pUnit:GetOwner()
                )
                if not alreadySelected then
                    UI.SelectUnit(pUnit)
                    didChangeSelection = true
                end
            end

            local uPlot = pUnit:GetPlot()

            if CAB_Collector.FindGameActionIndex("MISSION_SET_UP_FOR_RANGED_ATTACK") ~= nil then
                addCandidate("SETUP_FOR_RANGED", ux, uy, 1.0, "Set up siege unit for ranged attack", nil)
            end

            if CAB_Collector.FindGameActionIndex("MISSION_FORTIFY") ~= nil
                or CAB_Collector.FindGameActionIndex("MISSION_ALERT") ~= nil then
                addCandidate("FORTIFY", ux, uy, 1.0, "Fortify / Alert at current tile", nil)
            elseif uPlot ~= nil and pUnit.CanFortify ~= nil then
                local okFort, canFort = pcall(function() return pUnit:CanFortify(uPlot) end)
                if okFort and canFort == true then
                    addCandidate("FORTIFY", ux, uy, 1.0, "Fortify at current tile", nil)
                end
            end

            if CAB_Collector.FindGameActionIndex("MISSION_HEAL") ~= nil then
                addCandidate("HEAL", ux, uy, 1.0, "Heal at current tile", nil)
            elseif uPlot ~= nil and pUnit.CanHeal ~= nil then
                local okHeal, canHeal = pcall(function() return pUnit:CanHeal(uPlot) end)
                if okHeal and canHeal == true then
                    addCandidate("HEAL", ux, uy, 1.0, "Heal at current tile", nil)
                end
            end

            addCandidate("SKIP_TURN", ux, uy, 0.0, "Hold / Skip remaining movement this turn", nil)
        end)

        restoreSelection()
    end

    return {
        __is_object = true,
        unit = CAB_Collector.SerializeUnitSummary(pUnit),
        surrounding_tiles = tiles,
        candidate_actions = candidates,
    }
end

