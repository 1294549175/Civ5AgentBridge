-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_Unit.lua
-- 职责：CAB_TaskExecutor 单位战术与晋升执行域（横向拆分域 2/6）。
--       承载单位战术动作（StartUnitAction，含 AdvisorModal 战前 SetCombatWarned
--       加固）与单位晋升（PromoteUnit），并向核心注册 UNIT_ACTION 与 PROMOTE_UNIT
--       两类异步结算处理器；后续 WP-A 在此扩展全量单位动作与伟人技能。
-- 依赖：由门面 CAB_TaskExecutor.lua 在 CAB_Executor_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_Unit.lua must be loaded via CAB_TaskExecutor.lua facade")
end

local VALID_UNIT_ACTIONS = Core.VALID_UNIT_ACTIONS
local IN_PLACE_UNIT_ACTIONS = Core.IN_PLACE_UNIT_ACTIONS
local debugLog = Core.debugLog
local isInteger = Core.isInteger
local isUnitAlive = Core.isUnitAlive
local validateActivePlayerWriteGate = Core.validateActivePlayerWriteGate
local withTempUnitSelection = Core.withTempUnitSelection
local checkHostileOrWarPrecondition = Core.checkHostileOrWarPrecondition
local commitDeclareWarIfNeeded = Core.commitDeclareWarIfNeeded
local captureDualCenterRevealedSet = Core.captureDualCenterRevealedSet
local captureTargetCitySnapshot = Core.captureTargetCitySnapshot
local safeCallBool = Core.safeCallBool
local resolvePlotFromCoords = Core.resolvePlotFromCoords
local collectDeltaObservation = Core.collectDeltaObservation
local attachWarDeclaredFields = Core.attachWarDeclaredFields
local resolveGameInfoEntry = Core.resolveGameInfoEntry
local markCombatWarned = Core.markCombatWarned


local ATTACK_UNIT_ACTIONS = {
    MELEE_ATTACK = true,
    RANGE_ATTACK = true,
    AIR_STRIKE = true,
}


-- 函数：isUnitPromotionApplied(pPlayer, baselineContext)
-- 做什么：判定 PROMOTE_UNIT 晋升指令是否已在真实引擎中落地。
-- 为什么：常规永久晋升以 IsHasPromotion(promoId) 或等级递增判定；PROMOTION_INSTA_HEAL
--         不驻留 IsHasPromotion，须联合等级递增、伤害减少或 IsPromotionReady 解除判定。
-- 输入：pPlayer、baselineContext。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isUnitPromotionApplied(pPlayer, baselineContext)
    if pPlayer == nil or type(baselineContext) ~= "table" or not isInteger(baselineContext.unitID) then
        return false
    end
    local pUnit = pPlayer:GetUnitByID(baselineContext.unitID)
    if not isUnitAlive(pUnit) then
        return false
    end
    local levelBefore = (type(baselineContext.levelBefore) == "number") and baselineContext.levelBefore or 1
    local levelNow = (pUnit.GetLevel ~= nil and pUnit:GetLevel()) or levelBefore
    if levelNow > levelBefore then
        return true
    end
    if baselineContext.isInstaHeal == true then
        local dmgBefore = (type(baselineContext.damageBefore) == "number") and baselineContext.damageBefore or 0
        local dmgNow = pUnit:GetDamage() or dmgBefore
        if dmgNow < dmgBefore then
            return true
        end
        return not safeCallBool(pUnit, "IsPromotionReady")
    end
    if isInteger(baselineContext.promotionId) and pUnit.IsHasPromotion ~= nil then
        local okH, resH = pcall(pUnit.IsHasPromotion, pUnit, baselineContext.promotionId)
        if okH and resH == true then
            return true
        end
    end
    return false
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.StartUnitAction(activePlayerID, unitID, actionType, targetX, targetY, allowDeclareWar)
-- 做什么：对 8 种单位战术动作执行同源前置校验，采集战前视野/敌军/双圆心揭盲基线，
--         必要时执行受控无弹窗显式宣战，随后调用原生 BNW 官方指令下发动作。
-- 为什么：
--   1. 严格落实 E-01（活动回合与消息队列门控）与 E-02（任何校验失败零写副作用且恢复选区）；
--   2. 严格落实 E-03（远程/空袭严禁探测普通迷雾与黑雾格，防侧信道泄露隐匿敌军）；
--   3. 严格落实 E-04 / D-02 / D-03（默认防误宣战，allowDeclareWar=true 经 CanDeclareWar
--      守卫后显式 DeclareWar 规避游戏弹窗卡死）；
--   4. 严格落实 E-05（相邻黑雾探路零信息泄露）与 E-06（零 CanMoveOrAttackInto / AirRaidCore）。
-- 输入：
--   activePlayerID (int)       - 当前人类玩家 ID
--   unitID (int)               - 己方单位 ID
--   actionType (string)        - 8 种动作枚举之一
--   targetX, targetY (int|nil) - 目标格坐标（原地动作可省略，默认取单位当前格）
--   allowDeclareWar (bool|nil) - 向后兼容可选参数，默认 false
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.StartUnitAction(activePlayerID, unitID, actionType, targetX, targetY, allowDeclareWar)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer, activeTeam, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    -- 2. 基础入参与单位存活性校验
    if not isInteger(unitID) then
        return false, "Invalid unitID: " .. tostring(unitID), nil
    end
    if type(actionType) ~= "string" or not VALID_UNIT_ACTIONS[actionType] then
        return false, "Unsupported actionType: " .. tostring(actionType), nil
    end

    local pUnit = pPlayer:GetUnitByID(unitID)
    if not isUnitAlive(pUnit) or pUnit:GetOwner() ~= activePlayerID then
        return false, "Unit not found, dead, or not owned by active player: " .. tostring(unitID), nil
    end

    local movesLeft = pUnit:MovesLeft() or 0
    if movesLeft <= 0 then
        return false, "Unit has no moves left", nil
    end

    local ux, uy = pUnit:GetX(), pUnit:GetY()
    local isInPlace = IN_PLACE_UNIT_ACTIONS[actionType] == true

    local tx, ty
    if isInPlace then
        if targetX ~= nil and not isInteger(targetX) then
            return false, "Invalid targetX: " .. tostring(targetX), nil
        end
        if targetY ~= nil and not isInteger(targetY) then
            return false, "Invalid targetY: " .. tostring(targetY), nil
        end
        tx, ty = ux, uy
    else
        if not isInteger(targetX) or not isInteger(targetY) then
            return false, "Invalid target coordinates (" .. tostring(targetX) .. "," .. tostring(targetY) .. ")", nil
        end
        tx, ty = targetX, targetY
    end

    if Map == nil or Map.GetPlot == nil then
        return false, "Map global is unavailable", nil
    end
    local pTargetPlot = Map.GetPlot(tx, ty)
    if pTargetPlot == nil then
        return false, "Target plot out of map bounds (" .. tostring(tx) .. "," .. tostring(ty) .. ")", nil
    end

    local dist = Map.PlotDistance(ux, uy, tx, ty)
    local uDomain = pUnit:GetDomainType()
    local isAirUnit = (DomainTypes ~= nil and uDomain == DomainTypes.DOMAIN_AIR)
    local unitRange = math.max(0, math.floor(pUnit:Range() or 0))
    local selfIsCombat = (pUnit.IsCombatUnit ~= nil and pUnit:IsCombatUnit() == true) or false

    -- 3. 分动作执行同源前置校验（本阶段零引擎写调用；若临时切换选区则无条件恢复）
    local warPlan = nil
    local needFogNeutralCityDeclareFirst = false
    local resolvedActionIndex = nil
    local fallbackMission = nil
    local targetEnemyBefore = nil
    local targetCityBefore = nil

    if actionType == "MOVE_STEP" then
        if isAirUnit then
            return false, "Air unit cannot execute MOVE_STEP", nil
        end
        if dist ~= 1 then
            return false, "MOVE_STEP requires adjacent target plot (distance == 1)", nil
        end

        local isRev = pTargetPlot:IsRevealed(activeTeam, false) == true
        if isRev then
            local isVis = pTargetPlot:IsVisible(activeTeam, false) == true
            if isVis then
                local _, enemyOnTile = CAB_Collector.InspectPlotUnits(pTargetPlot, activePlayerID)
                if enemyOnTile ~= nil then
                    return false, "Target plot has a visible non-friendly unit; use MELEE_ATTACK", nil
                end
            end
            local pPlotCity = pTargetPlot:GetPlotCity()
            if pPlotCity ~= nil and pPlotCity:GetOwner() ~= activePlayerID then
                return false, "Target plot has a non-friendly city; use MELEE_ATTACK", nil
            end
            if not CAB_Collector.CanUnitMoveThrough(pUnit, pTargetPlot) then
                return false, "Unit cannot move through target plot", nil
            end
            if CAB_Collector.HasSameClassFriendlyUnit(pTargetPlot, activePlayerID, selfIsCombat) then
                return false, "Target plot already has a same-class friendly unit (1UPT)", nil
            end
        end
        -- E-05：未探索黑雾格（not isRev）直接允许相邻探路，严禁读取黑雾地形/单位/城市

    elseif actionType == "MELEE_ATTACK" then
        if isAirUnit then
            return false, "Air unit cannot execute MELEE_ATTACK", nil
        end
        if dist ~= 1 then
            return false, "MELEE_ATTACK requires adjacent target plot (distance == 1)", nil
        end
        local unitCanAttack = true
        if pUnit.IsCanAttack ~= nil then
            local okCanAtk, canAtkRes = pcall(function() return pUnit:IsCanAttack() end)
            if okCanAtk then
                unitCanAttack = (canAtkRes == true)
            end
        end
        if (not selfIsCombat) or (not unitCanAttack) or unitRange ~= 0 or (pUnit:GetBaseCombatStrength() or 0) <= 0 then
            return false, "Unit is not capable of MELEE_ATTACK", nil
        end
        if pTargetPlot:IsRevealed(activeTeam, false) ~= true then
            return false, "Cannot MELEE_ATTACK an unrevealed black-fog plot", nil
        end
        if pTargetPlot:IsImpassable() == true then
            return false, "Target plot is impassable for MELEE_ATTACK", nil
        end

        local isVis = pTargetPlot:IsVisible(activeTeam, false) == true
        local enemyOnTile = nil
        if isVis then
            _, enemyOnTile = CAB_Collector.InspectPlotUnits(pTargetPlot, activePlayerID)
        end
        local pPlotCity = pTargetPlot:GetPlotCity()
        local targetCity = (pPlotCity ~= nil and pPlotCity:GetOwner() ~= activePlayerID) and pPlotCity or nil
        if enemyOnTile == nil and targetCity == nil then
            return false, "No visible enemy unit or non-friendly city at target plot", nil
        end

        local domainCanMelee = false
        if DomainTypes ~= nil then
            if uDomain == DomainTypes.DOMAIN_LAND then
                domainCanMelee = not (pTargetPlot:IsWater() == true)
            elseif uDomain == DomainTypes.DOMAIN_SEA then
                domainCanMelee = (pTargetPlot:IsWater() == true) or (targetCity ~= nil)
            end
        end
        if not domainCanMelee then
            return false, "Unit domain cannot melee attack target terrain", nil
        end

        local targetOwnerID = (enemyOnTile ~= nil) and enemyOnTile.owner_id or targetCity:GetOwner()
        local warOk, warErr, plan = checkHostileOrWarPrecondition(activePlayerID, pActiveTeam, targetOwnerID, allowDeclareWar)
        if not warOk then
            return false, warErr, nil
        end
        warPlan = plan
        targetEnemyBefore = enemyOnTile
        targetCityBefore = captureTargetCitySnapshot(pTargetPlot, activePlayerID, activeTeam)

    elseif actionType == "RANGE_ATTACK" or actionType == "AIR_STRIKE" then
        if actionType == "RANGE_ATTACK" and isAirUnit then
            return false, "Air unit must use AIR_STRIKE instead of RANGE_ATTACK", nil
        end
        if actionType == "AIR_STRIKE" and (not isAirUnit) then
            return false, "Only air units can execute AIR_STRIKE", nil
        end
        if unitRange <= 0 or dist < 1 or dist > unitRange then
            return false, "Target plot is out of unit attack range", nil
        end

        -- E-03 防迷雾侧信道：严禁对黑雾或普通迷雾（非已探索非己方城市）调用 CanRangeStrikeAt
        local isRev = pTargetPlot:IsRevealed(activeTeam, false) == true
        if not isRev then
            return false, "Cannot strike an unrevealed black-fog plot", nil
        end
        local isVis = pTargetPlot:IsVisible(activeTeam, false) == true
        local pPlotCity = pTargetPlot:GetPlotCity()
        local targetCity = (pPlotCity ~= nil and pPlotCity:GetOwner() ~= activePlayerID) and pPlotCity or nil
        if (not isVis) and (targetCity == nil) then
            return false, "Target plot is in fog of war (not visible and not a known city)", nil
        end

        local enemyOnTile = nil
        if isVis then
            _, enemyOnTile = CAB_Collector.InspectPlotUnits(pTargetPlot, activePlayerID)
        end
        if enemyOnTile == nil and targetCity == nil then
            return false, "No visible non-invisible enemy unit or known non-friendly city at target plot", nil
        end

        local targetOwnerID = (enemyOnTile ~= nil) and enemyOnTile.owner_id or targetCity:GetOwner()
        local warOk, warErr, plan = checkHostileOrWarPrecondition(activePlayerID, pActiveTeam, targetOwnerID, allowDeclareWar)
        if not warOk then
            return false, warErr, nil
        end
        warPlan = plan

        if warPlan == nil then
            -- 已交战目标（含实时可见格与已探索交战敌城）：按原生 BNW 参数 (tx, ty, true, false) 校验
            local okRange, canRange = pcall(function()
                return pUnit:CanRangeStrikeAt(tx, ty, true, false)
            end)
            if not (okRange and canRange == true) then
                return false, "Unit cannot range strike target plot", nil
            end
        elseif isVis then
            -- 实时可见中立目标 + allowDeclareWar=true：以 bNeedWar=false 预检射程/视线/架设，
            -- 失败时零宣战零写入（E-02），且因 isVis==true 严格满足 E-03
            local okRange, canRange = pcall(function()
                return pUnit:CanRangeStrikeAt(tx, ty, false, false)
            end)
            if not (okRange and canRange == true) then
                return false, "Unit cannot range strike target plot", nil
            end
        else
            -- 已探索但处于迷雾中的中立城市 + allowDeclareWar=true：
            -- 先于发包阶段显式宣战使其成为交战敌城，再以 (tx, ty, true, false) 核验，严守 E-03
            needFogNeutralCityDeclareFirst = true
        end

        targetEnemyBefore = enemyOnTile
        targetCityBefore = captureTargetCitySnapshot(pTargetPlot, activePlayerID, activeTeam)

    elseif actionType == "SETUP_FOR_RANGED" then
        local probeOk, foundIdx = withTempUnitSelection(pUnit, function()
            return CAB_Collector.FindGameActionIndex("MISSION_SET_UP_FOR_RANGED_ATTACK")
        end)
        if not probeOk or foundIdx == nil then
            return false, "Unit cannot set up for ranged attack", nil
        end
        resolvedActionIndex = foundIdx

    elseif actionType == "FORTIFY" then
        local probeOk, foundIdx, canFallback = withTempUnitSelection(pUnit, function()
            local idx = CAB_Collector.FindGameActionIndex("MISSION_FORTIFY")
                or CAB_Collector.FindGameActionIndex("MISSION_ALERT")
                or CAB_Collector.FindGameActionIndex("MISSION_SLEEP")
            if idx ~= nil then
                return idx, false
            end
            local uPlot = pUnit:GetPlot()
            if uPlot ~= nil and pUnit.CanFortify ~= nil then
                local okF, resF = pcall(function() return pUnit:CanFortify(uPlot) end)
                if okF and resF == true then
                    return nil, true
                end
            end
            return nil, false
        end)
        if not probeOk or (foundIdx == nil and not canFallback) then
            return false, "Unit cannot fortify at current plot", nil
        end
        resolvedActionIndex = foundIdx
        if foundIdx == nil then
            fallbackMission = MissionTypes and MissionTypes.MISSION_FORTIFY or nil
        end

    elseif actionType == "HEAL" then
        local probeOk, foundIdx, canFallback = withTempUnitSelection(pUnit, function()
            local idx = CAB_Collector.FindGameActionIndex("MISSION_HEAL")
            if idx ~= nil then
                return idx, false
            end
            local uPlot = pUnit:GetPlot()
            if uPlot ~= nil and pUnit.CanHeal ~= nil then
                local okH, resH = pcall(function() return pUnit:CanHeal(uPlot) end)
                if okH and resH == true then
                    return nil, true
                end
            end
            return nil, false
        end)
        if not probeOk or (foundIdx == nil and not canFallback) then
            return false, "Unit cannot heal at current plot", nil
        end
        resolvedActionIndex = foundIdx
        if foundIdx == nil then
            fallbackMission = MissionTypes and MissionTypes.MISSION_HEAL or nil
        end

    elseif actionType == "SKIP_TURN" then
        if pUnit.IsReadyToMove ~= nil then
            local okReady, isReady = pcall(function() return pUnit:IsReadyToMove() end)
            if okReady and isReady == false then
                return false, "Unit is not ready to move (already skipped or fortified)", nil
            end
        end
        local probeOk, foundIdx = withTempUnitSelection(pUnit, function()
            return CAB_Collector.FindGameActionIndex("MISSION_SKIP")
        end)
        if probeOk and foundIdx ~= nil then
            resolvedActionIndex = foundIdx
        else
            fallbackMission = (MissionTypes and MissionTypes.MISSION_SKIP)
                or (GameInfoTypes and GameInfoTypes.MISSION_SKIP)
        end
    end

    -- 4. 采集动作前基线（双圆心联合揭盲 + 全局可见敌军映射）
    local _, baselineEnemyMap = CAB_Collector.GetVisibilitySummary(activePlayerID)
    local revealedBefore, revealScanRadius = captureDualCenterRevealedSet(activePlayerID, ux, uy, tx, ty)

    -- 5. 提交可控显式宣战（若需要）
    local warDeclared, warDeclaredInfo = commitDeclareWarIfNeeded(pActiveTeam, warPlan)
    if needFogNeutralCityDeclareFirst then
        local okRange, canRange = pcall(function()
            return pUnit:CanRangeStrikeAt(tx, ty, true, false)
        end)
        if not (okRange and canRange == true) then
            return false, "Unit cannot range strike target city after declaring war", nil
        end
    end

    -- 6. 选中单位并下发原生 BNW 官方引擎指令
    if UI ~= nil and UI.SelectUnit ~= nil then
        UI.SelectUnit(pUnit)
    end

    if actionType == "MOVE_STEP" or actionType == "MELEE_ATTACK" then
        markCombatWarned()
        Game.SelectionListMove(pTargetPlot, false, false, false)
    elseif actionType == "RANGE_ATTACK" then
        Game.SelectionListGameNetMessage(
            GameMessageTypes.GAMEMESSAGE_PUSH_MISSION,
            MissionTypes.MISSION_RANGE_ATTACK,
            tx, ty, 0, false, false
        )
    elseif actionType == "AIR_STRIKE" then
        -- 原生 BNW 空袭使用 MISSION_MOVE_TO（WorldView.lua:683 "Air strikes are moves"）
        Game.SelectionListGameNetMessage(
            GameMessageTypes.GAMEMESSAGE_PUSH_MISSION,
            MissionTypes.MISSION_MOVE_TO,
            tx, ty, 0, false, false
        )
    elseif resolvedActionIndex ~= nil then
        Game.HandleAction(resolvedActionIndex)
    elseif actionType == "SKIP_TURN" then
        Game.SelectionListGameNetMessage(
            GameMessageTypes.GAMEMESSAGE_PUSH_MISSION,
            fallbackMission,
            pUnit:GetID(), 0, 0, false
        )
    elseif fallbackMission ~= nil then
        Game.SelectionListGameNetMessage(
            GameMessageTypes.GAMEMESSAGE_PUSH_MISSION,
            fallbackMission,
            ux, uy, 0, false, false
        )
    end

    -- 7. 组装两段式异步结算 baselineContext 返回调度层
    local baselineContext = {
        settlementKind = "UNIT_ACTION",
        activePlayerID = activePlayerID,
        unitID = unitID,
        actionType = actionType,
        targetX = tx,
        targetY = ty,
        beforeX = ux,
        beforeY = uy,
        beforeMoves = movesLeft,
        revealScanRadius = revealScanRadius,
        revealedBefore = revealedBefore,
        baselineEnemyMap = baselineEnemyMap,
        targetEnemyBefore = targetEnemyBefore,
        targetCityBefore = targetCityBefore,
        warDeclared = warDeclared,
        warDeclaredInfo = warDeclaredInfo,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.DEFAULT_UNIT_SETTLE_SEC) or 0.35,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end


-- 为什么：严格参照官方 UnitPanel.lua:90-91, 206, 285，匹配 ACTIONSUBTYPE_PROMOTION 且
--         action.CommandData == promoId（或 action.Type == promoType）并通过双层
--         Game.CanHandleAction 校验，保证与游戏原生 UI 按钮 100% 同源。
-- 输入：promoId（整数晋升 ID）、promoType（晋升 Type 字符串）。
-- 输出：整数动作索引 iAction 或 nil。
-- -----------------------------------------------------------------------------
local function findPromotionGameActionIndex(promoId, promoType)
    if GameInfoActions == nil or Game == nil or Game.CanHandleAction == nil then
        return nil
    end
    local promoSubType = (ActionSubTypes ~= nil) and ActionSubTypes.ACTIONSUBTYPE_PROMOTION or nil
    for iAction = 0, #GameInfoActions do
        local action = GameInfoActions[iAction]
        if action ~= nil then
            local subMatch = (promoSubType == nil) or (action.SubType == promoSubType)
                or (action.SubType == "ACTIONSUBTYPE_PROMOTION")
            if subMatch and (action.CommandData == promoId or action.Type == promoType) then
                if Game.CanHandleAction(iAction, 0, 1) and Game.CanHandleAction(iAction) then
                    return iAction
                end
            end
        end
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.SetResearchTech(activePlayerID, techKeyOrId)  [E10]
-- 做什么：校验并下发科研选择或免费科技选择（Network.SendResearch），返回 SET_RESEARCH

--         在 pcall 临时选区保护下通过 Game.HandleAction 下发原生晋升命令并无条件恢复原 UI 选区，
--         返回 PROMOTE_UNIT 短延迟异步结算基线，解除 ENDTURN_BLOCKING_UNIT_PROMOTION。
-- 为什么：
--   1. 严格落实 E-01（活动回合门控）、E-02（校验失败零写入且原 UI 选区无痕恢复）与 E-06；
--   2. 严格对齐官方 UnitPanel.lua:90-91, 206, 285, 892 的 GameInfoActions + HandleAction 链路，
--      确保与游戏原生晋升面板 100% 同源。
-- 输入：activePlayerID (int)、unitID (int)、promotionKeyOrId (string | int，如 "PROMOTION_SHOCK_1")。
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.PromoteUnit(activePlayerID, unitID, promotionKeyOrId)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    -- 2. 基础入参、己方存活单位与待晋升状态校验
    if not isInteger(unitID) then
        return false, "Invalid unitID: " .. tostring(unitID), nil
    end
    local pUnit = pPlayer:GetUnitByID(unitID)
    if not isUnitAlive(pUnit) or pUnit:GetOwner() ~= activePlayerID then
        return false, "Unit not found, dead, or not owned by active player: " .. tostring(unitID), nil
    end
    if not safeCallBool(pUnit, "IsPromotionReady") then
        return false, "Unit is not ready for promotion: " .. tostring(unitID), nil
    end

    -- 3. 解析晋升条目并校验 CanAcquirePromotion（零 UI 选区副作用）
    local promoId, promoType = resolveGameInfoEntry(GameInfo and GameInfo.UnitPromotions, promotionKeyOrId)
    if promoId == nil or promoType == nil then
        return false, "Unknown unit promotion identifier: " .. tostring(promotionKeyOrId), nil
    end
    local promoRow = GameInfo.UnitPromotions[promoId]
    if promoRow.CannotBeChosen == true then
        return false, "Promotion cannot be chosen directly: " .. promoType, nil
    end

    local isInstaHeal = (promoRow.InstaHeal == true)
    local damageBefore = pUnit:GetDamage() or 0
    if (not isInstaHeal) and pUnit.IsHasPromotion ~= nil and pUnit:IsHasPromotion(promoId) == true then
        return false, "Unit already has promotion: " .. promoType, nil
    end
    if isInstaHeal and damageBefore <= 0 then
        return false, "Unit is already at full HP and cannot use InstaHeal promotion", nil
    end

    if pUnit.CanAcquirePromotion == nil then
        return false, "Unit:CanAcquirePromotion is unavailable", nil
    end
    local okAcq, canAcq = pcall(pUnit.CanAcquirePromotion, pUnit, promoId)
    if not (okAcq and canAcq == true) then
        return false, "Unit cannot acquire promotion: " .. promoType, nil
    end

    local levelBefore = (pUnit.GetLevel ~= nil and pUnit:GetLevel()) or 1

    -- 4. 在 withTempUnitSelection（pcall + 无条件恢复原选区）保护下定位并执行 Game.HandleAction
    local callOk, dispatched, dispatchErr = withTempUnitSelection(pUnit, function()
        local iAction = findPromotionGameActionIndex(promoId, promoType)
        if iAction == nil then
            return false, "Promotion action is not currently executable in GameInfoActions: " .. promoType
        end
        Game.HandleAction(iAction)
        return true, nil
    end)

    if not callOk then
        return false, "PromoteUnit dispatch threw error: " .. tostring(dispatched), nil
    end
    if dispatched ~= true then
        return false, tostring(dispatchErr or ("Failed to dispatch promotion: " .. promoType)), nil
    end

    debugLog(
        "PromoteUnit dispatched unit=" .. tostring(unitID)
            .. " promotion=" .. promoType
            .. " id=" .. tostring(promoId)
            .. " instaHeal=" .. tostring(isInstaHeal)
    )

    local baselineContext = {
        settlementKind = "PROMOTE_UNIT",
        activePlayerID = activePlayerID,
        unitID = unitID,
        actionType = "PROMOTE_UNIT",
        promotionId = promoId,
        promotionType = promoType,
        isInstaHeal = isInstaHeal,
        levelBefore = levelBefore,
        damageBefore = damageBefore,
        minWaitSec = (type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end

-- -----------------------------------------------------------------------------
-- 向核心结算注册表注册 UNIT_ACTION 与 PROMOTE_UNIT 处理器
-- -----------------------------------------------------------------------------
Core.RegisterSettlementHandler("UNIT_ACTION", {
    isBusy = function(pPlayer, baselineContext)
        if isInteger(baselineContext.unitID) then
            local pUnit = pPlayer:GetUnitByID(baselineContext.unitID)
            if isUnitAlive(pUnit) then
                if safeCallBool(pUnit, "IsBusy") or safeCallBool(pUnit, "IsFighting") then
                    return true
                end
                local pUnitPlot = (pUnit.GetPlot ~= nil) and pUnit:GetPlot() or nil
                if pUnitPlot ~= nil and safeCallBool(pUnitPlot, "IsFighting") then
                    return true
                end
            end
        end
        local pTargetPlot = resolvePlotFromCoords(baselineContext.targetX, baselineContext.targetY)
        if pTargetPlot ~= nil and safeCallBool(pTargetPlot, "IsFighting") then
            return true
        end
        return false
    end,
    finalize = function(pPlayer, baselineContext, waitMs, timedOut)
        local activePlayerID = baselineContext.activePlayerID
        local pUnit = (pPlayer ~= nil and isInteger(baselineContext.unitID))
            and pPlayer:GetUnitByID(baselineContext.unitID) or nil
        local unitAfter = CAB_Collector.SerializeUnitSummary(pUnit)
        local unitDied = not isUnitAlive(pUnit)

        local centerX = (unitAfter ~= nil and unitAfter.x) or baselineContext.beforeX
        local centerY = (unitAfter ~= nil and unitAfter.y) or baselineContext.beforeY
        local isAttack = ATTACK_UNIT_ACTIONS[baselineContext.actionType] == true
        local deltaObs = collectDeltaObservation(baselineContext, activePlayerID, centerX, centerY, isAttack)

        local result = {
            __is_object = true,
            executed = true,
            action_type = baselineContext.actionType,
            target_x = baselineContext.targetX,
            target_y = baselineContext.targetY,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
            unit_died = unitDied,
            unit_after = unitAfter,
            delta_observation = deltaObs,
        }
        attachWarDeclaredFields(result, baselineContext)
        return result
    end,
})

Core.RegisterSettlementHandler("PROMOTE_UNIT", {
    isBusy = function(pPlayer, baselineContext)
        local pUnit = isInteger(baselineContext.unitID) and pPlayer:GetUnitByID(baselineContext.unitID) or nil
        if not isUnitAlive(pUnit) then
            return false
        end
        return not isUnitPromotionApplied(pPlayer, baselineContext)
    end,
    finalize = function(pPlayer, baselineContext, waitMs, timedOut)
        local pUnit = (pPlayer ~= nil and isInteger(baselineContext.unitID))
            and pPlayer:GetUnitByID(baselineContext.unitID) or nil
        local promoted = isUnitPromotionApplied(pPlayer, baselineContext)
        local levelBefore = (type(baselineContext.levelBefore) == "number")
            and baselineContext.levelBefore or 1
        local levelAfter = (isUnitAlive(pUnit) and pUnit.GetLevel ~= nil and pUnit:GetLevel()) or levelBefore
        local readyAfter = isUnitAlive(pUnit) and safeCallBool(pUnit, "IsPromotionReady")
        local unitAfter = CAB_Collector.SerializeUnitSummary(pUnit)

        local errorReason = nil
        if not promoted then
            if timedOut then
                errorReason = "Unit promotion did not apply before settlement timeout"
            else
                errorReason = "Unit promotion did not apply"
            end
        end

        return {
            __is_object = true,
            promoted = promoted,
            error_reason = errorReason,
            unit_id = baselineContext.unitID,
            promotion_id = baselineContext.promotionId,
            promotion_type = baselineContext.promotionType,
            is_insta_heal = (baselineContext.isInstaHeal == true),
            level_before = levelBefore,
            level_after = levelAfter,
            is_promotion_ready_after = readyAfter,
            unit_after = unitAfter,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }
    end,
})
