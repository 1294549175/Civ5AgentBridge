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

-- -----------------------------------------------------------------------------
-- 第 5 节：WP-A 全量单位任务执行（ExecuteUnitMission）与 UNIT_MISSION 异步结算
-- -----------------------------------------------------------------------------

-- A 类：无目标格即时任务（经 Game.HandleAction 执行）
local INSTANT_MISSION_ACTION_MAP = {
    FOUND_CITY               = "MISSION_FOUND",
    PILLAGE                  = "MISSION_PILLAGE",
    UPGRADE                  = "COMMAND_UPGRADE",
    DELETE                   = "COMMAND_DELETE",
    SLEEP                    = "MISSION_SLEEP",
    ALERT                    = "MISSION_ALERT",
    AIR_PATROL               = "MISSION_AIRPATROL",
    GIFT_UNIT                = "MISSION_GIFT",
    GREAT_SCIENTIST_DISCOVER = "MISSION_DISCOVER",
    GREAT_ENGINEER_HURRY     = "MISSION_HURRY",
    GREAT_MERCHANT_TRADE     = "MISSION_TRADE",
    GREAT_ARTIST_GOLDEN_AGE  = "MISSION_GOLDEN_AGE",
    GREAT_WRITER_TREATISE    = "MISSION_GIVE_POLICIES",
    GREAT_MUSICIAN_TOUR      = "MISSION_ONE_SHOT_TOURISM",
    CREATE_GREAT_WORK        = "MISSION_CREATE_GREAT_WORK",
    SPREAD_RELIGION          = "MISSION_SPREAD_RELIGION",
    REMOVE_HERESY            = "MISSION_REMOVE_HERESY",
    FOUND_RELIGION_UNIT      = "MISSION_FOUND_RELIGION",
    ENHANCE_RELIGION_UNIT    = "MISSION_ENHANCE_RELIGION",
    BUY_CITY_STATE           = "MISSION_BUY_CITY_STATE",
    SELL_EXOTIC_GOODS        = "MISSION_SELL_EXOTIC_GOODS",
}

-- 唤醒 / 取消指令的原生动作候选顺序
local WAKE_ACTION_CANDIDATES = {
    "COMMAND_CANCEL",
    "COMMAND_WAKE",
    "COMMAND_STOP_AUTOMATION",
}

-- B 类：指定目标坐标格任务（经 GAMEMESSAGE_PUSH_MISSION 执行）
local TARGETED_MISSION_ENUM_MAP = {
    SWAP_UNITS = "MISSION_SWAP_UNITS",
    REBASE     = "MISSION_REBASE",
    AIR_SWEEP  = "MISSION_AIR_SWEEP",
    NUKE       = "MISSION_NUKE",
    PARADROP   = "MISSION_PARADROP",
    AIRLIFT    = "MISSION_AIRLIFT",
    EMBARK     = "MISSION_EMBARK",
}

-- 即使 movesLeft == 0 也可尝试执行的动作（具体仍由 Game.CanHandleAction 最终把关）
local ZERO_MOVES_ALLOWED_MISSIONS = {
    WAKE = true,
    CANCEL_ORDER = true,
    DELETE = true,
}

-- 伟人 / 宗教 / 特色消耗类任务集合（结算时回读帝国产出增量与阻塞态）
local GREAT_PERSON_CONSUMABLE_MISSIONS = {
    GREAT_SCIENTIST_DISCOVER = true,
    GREAT_ENGINEER_HURRY     = true,
    GREAT_MERCHANT_TRADE     = true,
    GREAT_ARTIST_GOLDEN_AGE  = true,
    GREAT_WRITER_TREATISE    = true,
    GREAT_MUSICIAN_TOUR      = true,
    CREATE_GREAT_WORK        = true,
    SPREAD_RELIGION          = true,
    REMOVE_HERESY            = true,
    FOUND_RELIGION_UNIT      = true,
    ENHANCE_RELIGION_UNIT    = true,
    BUY_CITY_STATE           = true,
    SELL_EXOTIC_GOODS        = true,
}

-- 需采集双圆心揭盲与可见敌军增量的任务类别
local DELTA_OBS_MISSIONS = {
    FOUND_CITY = true,
    SWAP_UNITS = true,
    REBASE     = true,
    AIR_SWEEP  = true,
    NUKE       = true,
    PARADROP   = true,
    AIRLIFT    = true,
    EMBARK     = true,
}

-- -----------------------------------------------------------------------------
-- 函数：safeUnitCall(obj, methodName, ...)
-- 做什么：经 pcall 安全调用引擎对象方法，缺失方法或异常时返回 (false, nil)。
-- 为什么：避免在离线精简桩或不同单位类型缺失特定 Can* 方法时抛出运行时异常。
-- 输入：obj、methodName、...。
-- 输出：(ok: boolean, res: any)。
-- -----------------------------------------------------------------------------
local function safeUnitCall(obj, methodName, ...)
    if obj == nil or type(obj[methodName]) ~= "function" then
        return false, nil
    end
    return pcall(obj[methodName], obj, ...)
end

-- -----------------------------------------------------------------------------
-- 函数：snapshotPlayerCityIds(pPlayer) / findNewlyCreatedCity(pPlayer, beforeIds, expectedX, expectedY)
-- 做什么：采集建城前己方城市 ID 集合，并在结算阶段精准定位新建城市对象。
-- 为什么：MISSION_FOUND 经引擎跨帧建城且无同步返回值，差分城市集合并优先匹配坐标可 100% 定位。
-- 输入：pPlayer、beforeIds、expectedX、expectedY。
-- 输出：城市 ID 集合表 / 新生 City 对象或 nil。
-- -----------------------------------------------------------------------------
local function snapshotPlayerCityIds(pPlayer)
    local ids = {}
    if pPlayer ~= nil and pPlayer.Cities ~= nil then
        for pCity in pPlayer:Cities() do
            if pCity ~= nil then
                ids[pCity:GetID()] = true
            end
        end
    end
    return ids
end

local function findNewlyCreatedCity(pPlayer, beforeIds, expectedX, expectedY)
    if pPlayer == nil or pPlayer.Cities == nil then
        return nil
    end
    local fallback = nil
    for pCity in pPlayer:Cities() do
        if pCity ~= nil and not (type(beforeIds) == "table" and beforeIds[pCity:GetID()] == true) then
            if pCity:GetX() == expectedX and pCity:GetY() == expectedY then
                return pCity
            end
            if fallback == nil then
                fallback = pCity
            end
        end
    end
    return fallback
end

-- -----------------------------------------------------------------------------
-- 函数：snapshotPlayerUnitIds(pPlayer) / findUpgradedUnit(pPlayer, beforeIds, x, y, expectedTypeId)
-- 做什么：采集升级前己方存活单位 ID 集合，并在原单位被销毁替换为新单位时定位升级后新单位。
-- 为什么：Civ5 原生 COMMAND_UPGRADE 会销毁旧单位并在同格生成新 ID 的进阶单位。
-- 输入：pPlayer、beforeIds、预期坐标 (x, y)、预期进阶单位类型 ID。
-- 输出：单位 ID 集合表 / 升级后 Unit 对象或 nil。
-- -----------------------------------------------------------------------------
local function snapshotPlayerUnitIds(pPlayer)
    local ids = {}
    if pPlayer ~= nil and pPlayer.Units ~= nil then
        for pU in pPlayer:Units() do
            if isUnitAlive(pU) then
                ids[pU:GetID()] = true
            end
        end
    end
    return ids
end

local function findUpgradedUnit(pPlayer, beforeIds, expectedX, expectedY, expectedTypeId)
    if pPlayer == nil or pPlayer.Units == nil then
        return nil
    end
    local fallback = nil
    for pU in pPlayer:Units() do
        if isUnitAlive(pU) and not (type(beforeIds) == "table" and beforeIds[pU:GetID()] == true) then
            local samePlot = (pU:GetX() == expectedX and pU:GetY() == expectedY)
            local sameType = (isInteger(expectedTypeId) and pU:GetUnitType() == expectedTypeId)
            if samePlot and sameType then
                return pU
            end
            if samePlot and fallback == nil then
                fallback = pU
            end
        end
    end
    return fallback
end

-- -----------------------------------------------------------------------------
-- 函数：snapshotPlotImprovementState(pPlot)
-- 做什么：读取地块当前改良 Type、道路 Type 与掠夺态快照，供 BUILD_IMPROVEMENT / PILLAGE 结算对比。
-- 为什么：精准回读工人改良开工/完成或掠夺后的地块变化。
-- 输入：pPlot（Plot 对象或 nil）。
-- 输出：table（带 __is_object = true）或 nil。
-- -----------------------------------------------------------------------------
local function snapshotPlotImprovementState(pPlot)
    if pPlot == nil then
        return nil
    end
    local impId = pPlot:GetImprovementType()
    local impStr = nil
    if isInteger(impId) and impId >= 0 and GameInfo ~= nil and GameInfo.Improvements ~= nil then
        local row = GameInfo.Improvements[impId]
        if row ~= nil and type(row.Type) == "string" and row.Type ~= "" then
            impStr = row.Type
        end
    end
    local okRoute, routeId = safeUnitCall(pPlot, "GetRouteType")
    local routeStr = nil
    if okRoute and isInteger(routeId) and routeId >= 0 and GameInfo ~= nil and GameInfo.Routes ~= nil then
        local row = GameInfo.Routes[routeId]
        if row ~= nil and type(row.Type) == "string" and row.Type ~= "" then
            routeStr = row.Type
        end
    end
    local okImpPil, impPil = safeUnitCall(pPlot, "IsImprovementPillaged")
    local okRtPil, rtPil = safeUnitCall(pPlot, "IsRoutePillaged")
    return {
        __is_object = true,
        x = pPlot:GetX(),
        y = pPlot:GetY(),
        improvement = impStr,
        is_pillaged = (okImpPil and impPil == true) or false,
        route_type = routeStr,
        is_route_pillaged = (okRtPil and rtPil == true) or false,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：collectNukeAffectedOwners(activePlayerID, activeTeam, tx, ty)
-- 做什么：扫描核爆中心及 2 格溅射半径内已探索格中的非己方领土/城市及可见非己方单位归属。
-- 为什么：核武器会溅射周边 2 格内任何中立文明/城邦从而触发自动宣战，须在发包前统一走
--         checkHostileOrWarPrecondition 宣战护栏拦截误宣战，且不窥探黑雾或隐形单位。
-- 输入：activePlayerID、activeTeam、核爆目标坐标 (tx, ty)。
-- 输出：去重后的非己方玩家 ID 列表。
-- -----------------------------------------------------------------------------
local function collectNukeAffectedOwners(activePlayerID, activeTeam, tx, ty)
    local ownerSet = {}
    local owners = {}
    local function addOwner(oid)
        if isInteger(oid) and oid >= 0 and oid ~= activePlayerID and not ownerSet[oid] then
            ownerSet[oid] = true
            table.insert(owners, oid)
        end
    end
    if Map == nil or Map.GetPlotXY == nil then
        return owners
    end
    for dx = -2, 2 do
        for dy = -2, 2 do
            local pPlot = Map.GetPlotXY(tx, ty, dx, dy)
            if pPlot ~= nil then
                local px, py = pPlot:GetX(), pPlot:GetY()
                if Map.PlotDistance(tx, ty, px, py) <= 2 and pPlot:IsRevealed(activeTeam, false) == true then
                    local okO, plotOwner = safeUnitCall(pPlot, "GetOwner")
                    if okO then
                        addOwner(plotOwner)
                    end
                    local pCity = pPlot:GetPlotCity()
                    if pCity ~= nil then
                        addOwner(pCity:GetOwner())
                    end
                    if pPlot:IsVisible(activeTeam, false) == true then
                        local _, enemyDto = CAB_Collector.InspectPlotUnits(pPlot, activePlayerID)
                        if enemyDto ~= nil then
                            addOwner(enemyDto.owner_id)
                        end
                    end
                end
            end
        end
    end
    return owners
end

-- -----------------------------------------------------------------------------
-- 函数：checkUnitMissionApplied(pPlayer, ctx)
-- 做什么：判定 UNIT_MISSION 类异步任务是否已在引擎中完成状态落地。
-- 为什么：供 UNIT_MISSION 结算处理器的 isBusy 与 finalize 复用，避免盲等 1.5s 超时。
-- 输入：pPlayer、baselineContext。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function checkUnitMissionApplied(pPlayer, ctx)
    if pPlayer == nil or type(ctx) ~= "table" then
        return false
    end
    local cat = ctx.missionCategory
    local pUnit = isInteger(ctx.unitID) and pPlayer:GetUnitByID(ctx.unitID) or nil
    local alive = isUnitAlive(pUnit)

    if cat == "FOUND_CITY" then
        return findNewlyCreatedCity(pPlayer, ctx.beforeCityIds, ctx.beforeX, ctx.beforeY) ~= nil
    elseif cat == "DELETE" then
        return not alive
    elseif cat == "UPGRADE" then
        if not alive then
            return findUpgradedUnit(pPlayer, ctx.beforeUnitIds, ctx.beforeX, ctx.beforeY, ctx.expectedUpgradeTypeId) ~= nil
        end
        if isInteger(ctx.beforeUnitTypeId) and pUnit:GetUnitType() ~= ctx.beforeUnitTypeId then
            return true
        end
        return false
    elseif cat == "REBASE" or cat == "PARADROP" or cat == "AIRLIFT" or cat == "SWAP_UNITS" or cat == "EMBARK" then
        if not alive then
            return true
        end
        return (pUnit:GetX() == ctx.targetX and pUnit:GetY() == ctx.targetY)
    elseif cat == "PILLAGE" then
        local pPlot = resolvePlotFromCoords(ctx.beforeX, ctx.beforeY)
        local afterState = snapshotPlotImprovementState(pPlot)
        local beforeState = ctx.plotBefore
        if afterState ~= nil and beforeState ~= nil then
            if afterState.is_pillaged ~= beforeState.is_pillaged
                or afterState.is_route_pillaged ~= beforeState.is_route_pillaged
                or afterState.improvement ~= beforeState.improvement then
                return true
            end
        end
        if alive and isInteger(ctx.beforeMoves) and (pUnit:MovesLeft() or 0) < ctx.beforeMoves then
            return true
        end
        return false
    elseif GREAT_PERSON_CONSUMABLE_MISSIONS[cat] then
        if not alive then
            return true
        end
        if isInteger(ctx.beforeMoves) and (pUnit:MovesLeft() or 0) < ctx.beforeMoves then
            return true
        end
        return false
    end

    -- 其余动作（如 BUILD_IMPROVEMENT / SLEEP / ALERT / WAKE / AIR_PATROL / AIR_SWEEP / NUKE）
    -- 在非动画忙碌且满 minWaitSec 后即视为已生效
    return true
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ExecuteUnitMission(activePlayerID, unitID, missionCategory, params)  [E13]
-- 做什么：统一执行全部 V2 扩展单位任务（建城、工人改良、掠夺、升级、解散、唤醒/休眠/警戒、
--         相邻换位、空军转场/截击/扫荡、核武、空降、空运、登船及 13 种伟人/宗教/特色单位技能），
--         返回 UNIT_MISSION 异步结算基线。
-- 为什么：
--   1. 100% 保留原有 StartUnitAction（8 种基础战术动作）零破坏兼容；
--   2. 严格落实 E-01（活动回合门控）、E-02（前置校验失败零写入且恢复 UI 选区）、
--      E-03（防迷雾侧信道）与 E-04（NUKE / AIR_SWEEP 受控宣战护栏）；
--   3. 严格复用 WP-0 验真的 Game.HandleAction 与 GAMEMESSAGE_PUSH_MISSION 原生发包路径。
-- 输入：
--   activePlayerID (int)       - 当前人类玩家 ID
--   unitID (int)               - 己方存活单位 ID
--   missionCategory (string)   - 任务类别枚举（共 28 种）
--   params (table | nil)       - 附加参数（build_type / target_x / target_y / allow_declare_war）
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ExecuteUnitMission(activePlayerID, unitID, missionCategory, params)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer, activeTeam, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    -- 2. 基础入参与单位存活性校验
    if not isInteger(unitID) then
        return false, "Invalid unitID: " .. tostring(unitID), nil
    end
    if type(missionCategory) ~= "string" or missionCategory == "" then
        return false, "Invalid or missing missionCategory", nil
    end
    local p = (type(params) == "table") and params or {}
    local cat = string.upper(missionCategory)

    local isInstant = (INSTANT_MISSION_ACTION_MAP[cat] ~= nil)
    local isBuild = (cat == "BUILD_IMPROVEMENT")
    local isWake = (cat == "WAKE" or cat == "CANCEL_ORDER")
    local isTargeted = (TARGETED_MISSION_ENUM_MAP[cat] ~= nil)
    if not (isInstant or isBuild or isWake or isTargeted) then
        return false, "Unsupported missionCategory: " .. tostring(missionCategory), nil
    end

    local pUnit = pPlayer:GetUnitByID(unitID)
    if not isUnitAlive(pUnit) or pUnit:GetOwner() ~= activePlayerID then
        return false, "Unit not found, dead, or not owned by active player: " .. tostring(unitID), nil
    end

    local movesLeft = pUnit:MovesLeft() or 0
    if movesLeft <= 0 and not ZERO_MOVES_ALLOWED_MISSIONS[cat] then
        return false, "Unit has no moves left", nil
    end

    local ux, uy = pUnit:GetX(), pUnit:GetY()
    local uPlot = pUnit:GetPlot()
    local uDomain = pUnit:GetDomainType()
    local isAirUnit = (DomainTypes ~= nil and uDomain == DomainTypes.DOMAIN_AIR)
    local allowDeclareWar = (p.allow_declare_war == true)

    -- 3. 按任务类别执行零写入前置校验
    local resolvedActionIndex = nil
    local resolvedMissionId = nil
    local buildTypeStr = nil
    local tx, ty = ux, uy
    local warPlans = {}
    local expectedUpgradeTypeId = nil

    if isBuild then
        buildTypeStr = p.build_type
        if type(buildTypeStr) ~= "string" or buildTypeStr == "" then
            return false, "BUILD_IMPROVEMENT requires non-empty 'build_type'", nil
        end
        local bId, bType = resolveGameInfoEntry(GameInfo and GameInfo.Builds, buildTypeStr)
        if bId == nil or bType == nil then
            return false, "Unknown build_type: " .. tostring(buildTypeStr), nil
        end
        buildTypeStr = bType
        local probeOk, foundIdx = withTempUnitSelection(pUnit, function()
            return CAB_Collector.FindGameActionIndex(buildTypeStr)
        end)
        if not probeOk or foundIdx == nil then
            return false, "Unit cannot execute build action right now: " .. buildTypeStr, nil
        end
        resolvedActionIndex = foundIdx

    elseif isWake then
        local probeOk, foundIdx = withTempUnitSelection(pUnit, function()
            for _, actName in ipairs(WAKE_ACTION_CANDIDATES) do
                local idx = CAB_Collector.FindGameActionIndex(actName)
                if idx ~= nil then
                    return idx
                end
            end
            return nil
        end)
        if not probeOk or foundIdx == nil then
            return false, "Unit has no active order/sleep/automation to wake or cancel", nil
        end
        resolvedActionIndex = foundIdx

    elseif isInstant then
        local gameActionName = INSTANT_MISSION_ACTION_MAP[cat]
        if cat == "UPGRADE" then
            local okUp, upId = safeUnitCall(pUnit, "GetUpgradeUnitType")
            if okUp and isInteger(upId) and upId >= 0 then
                expectedUpgradeTypeId = upId
            end
        end
        local probeOk, foundIdx = withTempUnitSelection(pUnit, function()
            return CAB_Collector.FindGameActionIndex(gameActionName)
        end)
        if not probeOk or foundIdx == nil then
            return false, "Unit cannot execute mission " .. cat .. " (" .. gameActionName .. ") right now", nil
        end
        resolvedActionIndex = foundIdx

    elseif isTargeted then
        if not isInteger(p.target_x) or not isInteger(p.target_y) then
            return false, cat .. " requires finite integer target_x and target_y", nil
        end
        tx, ty = p.target_x, p.target_y
        if Map == nil or Map.GetPlot == nil then
            return false, "Map global is unavailable", nil
        end
        local pTargetPlot = Map.GetPlot(tx, ty)
        if pTargetPlot == nil then
            return false, "Target plot out of map bounds (" .. tostring(tx) .. "," .. tostring(ty) .. ")", nil
        end

        local missionEnumName = TARGETED_MISSION_ENUM_MAP[cat]
        resolvedMissionId = (MissionTypes ~= nil and MissionTypes[missionEnumName])
            or (GameInfoTypes ~= nil and GameInfoTypes[missionEnumName])
        if resolvedMissionId == nil then
            return false, "Engine MissionTypes." .. missionEnumName .. " is unavailable", nil
        end

        local dist = Map.PlotDistance(ux, uy, tx, ty)
        local isRev = pTargetPlot:IsRevealed(activeTeam, false) == true
        local isVis = pTargetPlot:IsVisible(activeTeam, false) == true

        if cat == "SWAP_UNITS" then
            if isAirUnit then
                return false, "Air unit cannot execute SWAP_UNITS", nil
            end
            if dist ~= 1 then
                return false, "SWAP_UNITS requires adjacent target plot (distance == 1)", nil
            end
            local selfIsCombat = (pUnit.IsCombatUnit ~= nil and pUnit:IsCombatUnit() == true) or false
            if not CAB_Collector.HasSameClassFriendlyUnit(pTargetPlot, activePlayerID, selfIsCombat) then
                return false, "No same-class friendly unit at target plot for SWAP_UNITS", nil
            end
            if type(pUnit.CanSwapWithUnitHere) == "function" then
                local okSw, canSw = safeUnitCall(pUnit, "CanSwapWithUnitHere", pTargetPlot)
                if not (okSw and canSw == true) then
                    return false, "Unit cannot swap with unit at target plot", nil
                end
            end

        elseif cat == "REBASE" then
            if not isAirUnit then
                return false, "Only air units can execute REBASE", nil
            end
            if tx == ux and ty == uy then
                return false, "REBASE target must differ from current plot", nil
            end
            if uPlot == nil or type(pUnit.CanRebaseAt) ~= "function" then
                return false, "Unit:CanRebaseAt is unavailable", nil
            end
            local okReb, canReb = safeUnitCall(pUnit, "CanRebaseAt", uPlot, tx, ty)
            if not (okReb and canReb == true) then
                return false, "Air unit cannot rebase to target plot", nil
            end

        elseif cat == "AIR_SWEEP" then
            if not isAirUnit then
                return false, "Only air units can execute AIR_SWEEP", nil
            end
            if not isVis then
                return false, "AIR_SWEEP requires a currently visible target plot (F-03)", nil
            end
            if type(pUnit.CanAirSweepAt) ~= "function" then
                return false, "Unit:CanAirSweepAt is unavailable", nil
            end
            local okSw, canSw = safeUnitCall(pUnit, "CanAirSweepAt", tx, ty)
            if not (okSw and canSw == true) then
                return false, "Air unit cannot air sweep target plot", nil
            end
            -- 宣战护栏：若目标格归属非交战中立势力或有中立单位/城市，校验 allow_declare_war
            local _, enemyDto = CAB_Collector.InspectPlotUnits(pTargetPlot, activePlayerID)
            local pCity = pTargetPlot:GetPlotCity()
            local okOwn, plotOwner = safeUnitCall(pTargetPlot, "GetOwner")
            local targetOwner = (enemyDto ~= nil and enemyDto.owner_id)
                or (pCity ~= nil and pCity:GetOwner() ~= activePlayerID and pCity:GetOwner())
                or (okOwn and isInteger(plotOwner) and plotOwner >= 0 and plotOwner ~= activePlayerID and plotOwner)
                or nil
            if targetOwner ~= nil then
                local warOk, warErr, plan = checkHostileOrWarPrecondition(activePlayerID, pActiveTeam, targetOwner, allowDeclareWar)
                if not warOk then
                    return false, warErr, nil
                end
                if plan ~= nil then
                    table.insert(warPlans, plan)
                end
            end

        elseif cat == "NUKE" then
            if not isRev then
                return false, "Cannot NUKE an unrevealed black-fog plot", nil
            end
            if uPlot == nil or type(pUnit.CanNukeAt) ~= "function" then
                return false, "Unit:CanNukeAt is unavailable", nil
            end
            local okNk, canNk = safeUnitCall(pUnit, "CanNukeAt", uPlot, tx, ty)
            if not (okNk and canNk == true) then
                return false, "Unit cannot launch nuclear strike at target plot", nil
            end
            -- 核爆 2 格溅射半径宣战护栏
            local affectedOwners = collectNukeAffectedOwners(activePlayerID, activeTeam, tx, ty)
            for _, oid in ipairs(affectedOwners) do
                local warOk, warErr, plan = checkHostileOrWarPrecondition(activePlayerID, pActiveTeam, oid, allowDeclareWar)
                if not warOk then
                    return false, "NUKE blast radius affects neutral player " .. tostring(oid) .. ": " .. tostring(warErr), nil
                end
                if plan ~= nil then
                    table.insert(warPlans, plan)
                end
            end

        elseif cat == "PARADROP" then
            if isAirUnit then
                return false, "Air unit cannot execute PARADROP", nil
            end
            if not isVis then
                return false, "PARADROP requires a currently visible target plot (F-03)", nil
            end
            if uPlot == nil or type(pUnit.CanParadropAt) ~= "function" then
                return false, "Unit:CanParadropAt is unavailable", nil
            end
            local okPd, canPd = safeUnitCall(pUnit, "CanParadropAt", uPlot, tx, ty)
            if not (okPd and canPd == true) then
                return false, "Unit cannot paradrop to target plot", nil
            end

        elseif cat == "AIRLIFT" then
            if isAirUnit then
                return false, "Air unit cannot execute AIRLIFT", nil
            end
            if tx == ux and ty == uy then
                return false, "AIRLIFT target must differ from current plot", nil
            end
            if uPlot == nil or type(pUnit.CanAirliftAt) ~= "function" then
                return false, "Unit:CanAirliftAt is unavailable", nil
            end
            local okAl, canAl = safeUnitCall(pUnit, "CanAirliftAt", uPlot, tx, ty)
            if not (okAl and canAl == true) then
                return false, "Unit cannot airlift to target plot", nil
            end

        elseif cat == "EMBARK" then
            if isAirUnit then
                return false, "Air unit cannot execute EMBARK", nil
            end
            if dist ~= 1 then
                return false, "EMBARK requires adjacent water plot (distance == 1)", nil
            end
            if pTargetPlot:IsWater() ~= true then
                return false, "EMBARK target plot must be water", nil
            end
        end
    end

    -- 4. 采集动作前基线
    local beforeGold = pPlayer:GetGold() or 0
    local beforeCulture = (pPlayer.GetJONSCulture ~= nil and pPlayer:GetJONSCulture()) or 0
    local beforeFaith = (pPlayer.GetFaith ~= nil and pPlayer:GetFaith()) or 0
    local okGaT, beforeGaTurns = safeUnitCall(pPlayer, "GetGoldenAgeTurns")
    beforeGaTurns = (okGaT and isInteger(beforeGaTurns)) and beforeGaTurns or 0

    local beforeCityIds = (cat == "FOUND_CITY") and snapshotPlayerCityIds(pPlayer) or nil
    local beforeUnitIds = (cat == "UPGRADE") and snapshotPlayerUnitIds(pPlayer) or nil
    local plotBefore = (cat == "BUILD_IMPROVEMENT" or cat == "PILLAGE") and snapshotPlotImprovementState(uPlot) or nil

    local baselineEnemyMap = nil
    local revealedBefore = nil
    local revealScanRadius = nil
    if DELTA_OBS_MISSIONS[cat] then
        _, baselineEnemyMap = CAB_Collector.GetVisibilitySummary(activePlayerID)
        revealedBefore, revealScanRadius = captureDualCenterRevealedSet(activePlayerID, ux, uy, tx, ty)
    end

    -- 5. 按需执行受控显式宣战
    local warDeclared = false
    local warDeclaredInfo = nil
    for _, plan in ipairs(warPlans) do
        local wd, wdInfo = commitDeclareWarIfNeeded(pActiveTeam, plan)
        if wd then
            warDeclared = true
            if warDeclaredInfo == nil then
                warDeclaredInfo = wdInfo
            end
        end
    end

    -- 6. 选中单位并下发原生 BNW 官方指令
    if UI ~= nil and UI.SelectUnit ~= nil then
        UI.SelectUnit(pUnit)
    end

    if resolvedActionIndex ~= nil then
        Game.HandleAction(resolvedActionIndex)
    elseif resolvedMissionId ~= nil then
        Game.SelectionListGameNetMessage(
            GameMessageTypes.GAMEMESSAGE_PUSH_MISSION,
            resolvedMissionId,
            tx, ty, 0, false, false
        )
    end

    local isShortWait = (cat == "WAKE" or cat == "CANCEL_ORDER" or cat == "SLEEP"
        or cat == "ALERT" or cat == "AIR_PATROL" or cat == "DELETE" or cat == "UPGRADE")
    local defaultMinWait = isShortWait
        and ((type(CAB_Config) == "table" and CAB_Config.PLOT_BUY_SETTLE_SEC) or 0.10)
        or ((type(CAB_Config) == "table" and CAB_Config.DEFAULT_UNIT_SETTLE_SEC) or 0.35)

    local baselineContext = {
        settlementKind = "UNIT_MISSION",
        activePlayerID = activePlayerID,
        unitID = unitID,
        missionCategory = cat,
        buildType = buildTypeStr,
        beforeX = ux,
        beforeY = uy,
        targetX = tx,
        targetY = ty,
        beforeMoves = movesLeft,
        beforeHp = math.max(0, ((pUnit.GetMaxHitPoints ~= nil and pUnit:GetMaxHitPoints()) or 100) - (pUnit:GetDamage() or 0)),
        beforeUnitTypeId = pUnit:GetUnitType(),
        expectedUpgradeTypeId = expectedUpgradeTypeId,
        beforeGold = beforeGold,
        beforeCulture = beforeCulture,
        beforeFaith = beforeFaith,
        beforeGoldenAgeTurns = beforeGaTurns,
        beforeCityIds = beforeCityIds,
        beforeUnitIds = beforeUnitIds,
        plotBefore = plotBefore,
        baselineEnemyMap = baselineEnemyMap,
        revealedBefore = revealedBefore,
        revealScanRadius = revealScanRadius,
        warDeclared = warDeclared,
        warDeclaredInfo = warDeclaredInfo,
        minWaitSec = defaultMinWait,
        maxTimeoutSec = (type(CAB_Config) == "table" and CAB_Config.MAX_SETTLE_TIMEOUT_SEC) or 1.50,
    }
    return true, nil, baselineContext
end

-- 向核心注册 UNIT_MISSION 异步结算处理器
Core.RegisterSettlementHandler("UNIT_MISSION", {
    isBusy = function(pPlayer, ctx)
        if isInteger(ctx.unitID) then
            local pUnit = pPlayer:GetUnitByID(ctx.unitID)
            if isUnitAlive(pUnit) then
                if safeCallBool(pUnit, "IsBusy") or safeCallBool(pUnit, "IsFighting") then
                    return true
                end
            end
        end
        local pTargetPlot = resolvePlotFromCoords(ctx.targetX, ctx.targetY)
        if pTargetPlot ~= nil and safeCallBool(pTargetPlot, "IsFighting") then
            return true
        end
        return not checkUnitMissionApplied(pPlayer, ctx)
    end,
    finalize = function(pPlayer, ctx, waitMs, timedOut)
        local activePlayerID = ctx.activePlayerID
        local cat = ctx.missionCategory
        local pUnit = (pPlayer ~= nil and isInteger(ctx.unitID)) and pPlayer:GetUnitByID(ctx.unitID) or nil
        local unitAlive = isUnitAlive(pUnit)
        local unitAfter = CAB_Collector.SerializeUnitSummary(pUnit)
        local applied = checkUnitMissionApplied(pPlayer, ctx)

        local result = {
            __is_object = true,
            executed = true,
            applied = applied,
            mission_category = cat,
            unit_id = ctx.unitID,
            unit_consumed = not unitAlive,
            unit_after = unitAfter,
            target_x = ctx.targetX,
            target_y = ctx.targetY,
            settle_wait_ms = waitMs,
            timed_out = timedOut,
        }

        if cat == "FOUND_CITY" then
            local newCity = findNewlyCreatedCity(pPlayer, ctx.beforeCityIds, ctx.beforeX, ctx.beforeY)
            if newCity ~= nil then
                result.founded_city_id = newCity:GetID()
                result.founded_city = CAB_Collector.SerializeCitySummary(newCity)
            end
        elseif cat == "UPGRADE" then
            local goldAfter = (pPlayer ~= nil and pPlayer:GetGold()) or ctx.beforeGold
            result.gold_before = ctx.beforeGold
            result.gold_after = goldAfter
            result.gold_spent = math.max(0, (ctx.beforeGold or 0) - goldAfter)
            if not unitAlive then
                local newUnit = findUpgradedUnit(pPlayer, ctx.beforeUnitIds, ctx.beforeX, ctx.beforeY, ctx.expectedUpgradeTypeId)
                if newUnit ~= nil then
                    result.upgraded_unit_id = newUnit:GetID()
                    result.unit_after = CAB_Collector.SerializeUnitSummary(newUnit)
                    result.unit_consumed = false
                end
            else
                result.upgraded_unit_id = pUnit:GetID()
            end
        elseif cat == "BUILD_IMPROVEMENT" or cat == "PILLAGE" then
            local pPlot = resolvePlotFromCoords(ctx.beforeX, ctx.beforeY)
            result.plot_after = snapshotPlotImprovementState(pPlot)
            if ctx.buildType ~= nil then
                result.build_type = ctx.buildType
            end
            if cat == "PILLAGE" then
                local goldAfter = (pPlayer ~= nil and pPlayer:GetGold()) or ctx.beforeGold
                result.gold_before = ctx.beforeGold
                result.gold_after = goldAfter
                result.gold_gained = math.max(0, goldAfter - (ctx.beforeGold or 0))
                result.hp_before = ctx.beforeHp
                result.hp_after = (unitAfter ~= nil) and unitAfter.hp or 0
            end
        elseif GREAT_PERSON_CONSUMABLE_MISSIONS[cat] then
            local goldAfter = (pPlayer ~= nil and pPlayer:GetGold()) or ctx.beforeGold
            local cultureAfter = (pPlayer ~= nil and pPlayer.GetJONSCulture ~= nil and pPlayer:GetJONSCulture()) or ctx.beforeCulture
            local faithAfter = (pPlayer ~= nil and pPlayer.GetFaith ~= nil and pPlayer:GetFaith()) or ctx.beforeFaith
            local okGa, gaTurnsAfter = safeUnitCall(pPlayer, "GetGoldenAgeTurns")
            result.gold_delta = goldAfter - (ctx.beforeGold or 0)
            result.culture_delta = cultureAfter - (ctx.beforeCulture or 0)
            result.faith_delta = faithAfter - (ctx.beforeFaith or 0)
            result.golden_age_turns_after = (okGa and isInteger(gaTurnsAfter)) and gaTurnsAfter or (ctx.beforeGoldenAgeTurns or 0)
            result.end_turn_status = CAB_Collector.GetEndTurnStatus(activePlayerID)
        end

        if DELTA_OBS_MISSIONS[cat] then
            local centerX = (result.unit_after ~= nil and result.unit_after.x) or ctx.targetX or ctx.beforeX
            local centerY = (result.unit_after ~= nil and result.unit_after.y) or ctx.targetY or ctx.beforeY
            local includeTargetEnemy = (cat == "NUKE" or cat == "AIR_SWEEP")
            result.delta_observation = collectDeltaObservation(ctx, activePlayerID, centerX, centerY, includeTargetEnemy)
        end

        attachWarDeclaredFields(result, ctx)
        return result
    end,
})
