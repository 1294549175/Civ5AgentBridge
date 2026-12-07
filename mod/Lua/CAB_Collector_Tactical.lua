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
local safeCallMethod = Core.safeCallMethod
local safeNumberMethod = Core.safeNumberMethod
local resolveNotificationTypeName = Core.resolveNotificationTypeName

-- -----------------------------------------------------------------------------
-- 第 4 节：聚合与局部战术查询主接口（WP-3 / WP-A）
-- -----------------------------------------------------------------------------

-- 原生 BNW 空军最大射程上限（隐形轰炸机射程 20），防止异常数据导致过大扫描卡死
local MAX_AIR_SCAN_RADIUS = 20

-- 全图已探索地块查询默认与上限页大小（对齐 EXP-V2-06 大地图压测结论）
local DEFAULT_MAP_PAGE_SIZE = 400
local MAX_MAP_PAGE_SIZE = 800

-- 无目标格扩展单位动作映射：原生 GameInfoActions.Type -> 标准化 action_type
local EXTENDED_INSTANT_ACTION_MAP = {
    { gameAction = "MISSION_FOUND",             actionType = "FOUND_CITY",               note = "Found a new city at current tile" },
    { gameAction = "MISSION_PILLAGE",           actionType = "PILLAGE",                  note = "Pillage improvement or route on current tile" },
    { gameAction = "COMMAND_UPGRADE",           actionType = "UPGRADE",                  note = "Upgrade unit to next tier" },
    { gameAction = "COMMAND_DELETE",            actionType = "DELETE",                   note = "Disband / delete unit" },
    { gameAction = "MISSION_SLEEP",             actionType = "SLEEP",                    note = "Put unit to sleep until woken" },
    { gameAction = "MISSION_ALERT",             actionType = "ALERT",                    note = "Fortify until enemy appears" },
    { gameAction = "MISSION_AIRPATROL",         actionType = "AIR_PATROL",               note = "Set air unit to intercept" },
    { gameAction = "MISSION_GIFT",              actionType = "GIFT_UNIT",                note = "Gift unit to current tile city-state" },
    { gameAction = "MISSION_DISCOVER",          actionType = "GREAT_SCIENTIST_DISCOVER", note = "Expend Great Scientist for instant science boost" },
    { gameAction = "MISSION_HURRY",             actionType = "GREAT_ENGINEER_HURRY",     note = "Expend Great Engineer to hurry city production" },
    { gameAction = "MISSION_TRADE",             actionType = "GREAT_MERCHANT_TRADE",     note = "Conduct Great Merchant trade mission at city-state" },
    { gameAction = "MISSION_GOLDEN_AGE",        actionType = "GREAT_ARTIST_GOLDEN_AGE",  note = "Expend Great Artist to start Golden Age" },
    { gameAction = "MISSION_GIVE_POLICIES",     actionType = "GREAT_WRITER_TREATISE",    note = "Expend Great Writer for political treatise culture" },
    { gameAction = "MISSION_ONE_SHOT_TOURISM",  actionType = "GREAT_MUSICIAN_TOUR",      note = "Expend Great Musician for concert tour tourism" },
    { gameAction = "MISSION_CREATE_GREAT_WORK", actionType = "CREATE_GREAT_WORK",        note = "Expend Great Person to create a Great Work" },
    { gameAction = "MISSION_SPREAD_RELIGION",   actionType = "SPREAD_RELIGION",          note = "Spread religion to adjacent city" },
    { gameAction = "MISSION_REMOVE_HERESY",     actionType = "REMOVE_HERESY",            note = "Inquisitor remove heresy in adjacent friendly city" },
    { gameAction = "MISSION_FOUND_RELIGION",    actionType = "FOUND_RELIGION_UNIT",      note = "Expend Great Prophet to found a religion" },
    { gameAction = "MISSION_ENHANCE_RELIGION",  actionType = "ENHANCE_RELIGION_UNIT",    note = "Expend Great Prophet to enhance religion" },
    { gameAction = "MISSION_BUY_CITY_STATE",    actionType = "BUY_CITY_STATE",           note = "Merchant of Venice buy city-state as puppet" },
    { gameAction = "MISSION_SELL_EXOTIC_GOODS", actionType = "SELL_EXOTIC_GOODS",        note = "Nau sell exotic goods for gold and XP" },
}

-- -----------------------------------------------------------------------------
-- 函数：collectRiverEdges(pPlot)
-- 做什么：采集六边形地块东（"E"）、东南（"SE"）、西南（"SW"）三条规范边的河流标记数组。
-- 为什么：Civ5 尖顶六边形每条边由相邻两格共享，引擎原生以 IsWOfRiver（河在本格东侧）、
--         IsNWOfRiver（河在本格东南侧）、IsNEOfRiver（河在本格西南侧）无冗余表示全图河流边；
--         补齐该数组后上层可无状态精确绘制跨河边线与判定跨河移动。
-- 输入：pPlot（Plot 对象）。
-- 输出：有序字符串数组（元素取自 "E" / "SE" / "SW"，无河流边时为空表 {}）。
-- -----------------------------------------------------------------------------
local function collectRiverEdges(pPlot)
    local edges = {}
    if pPlot == nil then
        return edges
    end
    local okW, isW = safeCallMethod(pPlot, "IsWOfRiver")
    if okW and isW == true then
        table.insert(edges, "E")
    end
    local okNW, isNW = safeCallMethod(pPlot, "IsNWOfRiver")
    if okNW and isNW == true then
        table.insert(edges, "SE")
    end
    local okNE, isNE = safeCallMethod(pPlot, "IsNEOfRiver")
    if okNE and isNE == true then
        table.insert(edges, "SW")
    end
    return edges
end

-- -----------------------------------------------------------------------------
-- 函数：resolveRevealedOwner(pPlot, activeTeam, isVis)
-- 做什么：按可见性解析地块归属玩家 ID（可见格取实时 GetOwner，迷雾格优先取 GetRevealedOwner）。
-- 为什么：避免在 REVEALED_FOG 格直接调用 GetOwner 泄露他国未揭盲的文化扩边或买地，
--         使迷雾领土边界与人类玩家所见完全一致。
-- 输入：pPlot（Plot 对象）、activeTeam（队伍 ID）、isVis（boolean，是否实时可见）。
-- 输出：整数玩家 ID（无主为 -1）。
-- -----------------------------------------------------------------------------
local function resolveRevealedOwner(pPlot, activeTeam, isVis)
    if pPlot == nil then
        return -1
    end
    if not isVis and activeTeam ~= nil then
        local okRev, revOwner = safeCallMethod(pPlot, "GetRevealedOwner", activeTeam, false)
        if okRev and isInteger(revOwner) then
            return revOwner
        end
    end
    return safeNumberMethod(pPlot, "GetOwner", -1)
end

-- -----------------------------------------------------------------------------
-- 函数：resolveRevealedImprovementAndRoute(pPlot, activeTeam, isVis)
-- 做什么：解析已探索地块的可见改良设施、道路类型及其掠夺状态。
-- 为什么：人类玩家在已探索迷雾（REVEALED_FOG）中可直接看到上次探明的农田、矿山、
--         蛮族营地与道路；通过 GetRevealedImprovementType / GetRevealedRouteType
--         实现无状态直出，既防止改良/道路在迷雾中“消失”，又不泄露迷雾内新建改良。
-- 输入：pPlot（Plot 对象）、activeTeam（队伍 ID）、isVis（boolean）。
-- 输出：(impStr, isImpPillaged, routeStr, isRoutePillaged)。
-- -----------------------------------------------------------------------------
local function resolveRevealedImprovementAndRoute(pPlot, activeTeam, isVis)
    if pPlot == nil then
        return nil, false, nil, false
    end

    local impId = nil
    if isVis then
        local okImp, val = safeCallMethod(pPlot, "GetImprovementType")
        if okImp then
            impId = val
        end
    else
        local okRevImp, revVal = safeCallMethod(pPlot, "GetRevealedImprovementType", activeTeam, false)
        if okRevImp then
            impId = revVal
        else
            local okFallback, fbVal = safeCallMethod(pPlot, "GetImprovementType")
            if okFallback then
                impId = fbVal
            end
        end
    end
    local impStr = (isInteger(impId) and impId >= 0)
        and resolveRowType(GameInfo and GameInfo.Improvements, impId) or nil

    local isImpPillaged = false
    if impStr ~= nil then
        local okImpPil, impPil = safeCallMethod(pPlot, "IsImprovementPillaged")
        isImpPillaged = (okImpPil and impPil == true) or false
    end

    local routeId = nil
    if isVis then
        local okRt, rVal = safeCallMethod(pPlot, "GetRouteType")
        if okRt then
            routeId = rVal
        end
    else
        local okRevRt, revRVal = safeCallMethod(pPlot, "GetRevealedRouteType", activeTeam, false)
        if okRevRt then
            routeId = revRVal
        else
            local okFallbackRt, fbRVal = safeCallMethod(pPlot, "GetRouteType")
            if okFallbackRt then
                routeId = fbRVal
            end
        end
    end
    local routeStr = (isInteger(routeId) and routeId >= 0)
        and resolveRowType(GameInfo and GameInfo.Routes, routeId) or nil

    local isRoutePillaged = false
    if routeStr ~= nil then
        local okRoutePil, routePil = safeCallMethod(pPlot, "IsRoutePillaged")
        isRoutePillaged = (okRoutePil and routePil == true) or false
    end

    return impStr, isImpPillaged, routeStr, isRoutePillaged
end

-- -----------------------------------------------------------------------------
-- 函数：findVisiblePrimaryEnemyUnit(pPlot, activePlayerID, activeTeam)
-- 做什么：在已确认为实时可见的地块上，提取最具代表性的非隐形敌方存活 Unit 对象引用。
-- 为什么：与 InspectPlotUnits 的主战优先及 F-02 隐形过滤口径保持 100% 一致，专门供
--         computeCombatPreview 调用原生战损预测公式。
-- 输入：pPlot（实时可见 Plot）、activePlayerID（玩家 ID）、activeTeam（队伍 ID）。
-- 输出：Unit 对象或 nil。
-- -----------------------------------------------------------------------------
local function findVisiblePrimaryEnemyUnit(pPlot, activePlayerID, activeTeam)
    if pPlot == nil then
        return nil
    end
    local chosen = nil
    local chosenCombat = false
    local numUnits = pPlot:GetNumUnits() or 0
    for i = 0, numUnits - 1 do
        local pOther = pPlot:GetUnit(i)
        if isUnitAlive(pOther) and pOther:GetOwner() ~= activePlayerID then
            local isInvisible = false
            if activeTeam ~= nil and pOther.IsInvisible ~= nil then
                local okInv, invRes = safeCallMethod(pOther, "IsInvisible", activeTeam, false)
                if okInv and invRes == true then
                    isInvisible = true
                end
            end
            if not isInvisible then
                local isCombat = (pOther.IsCombatUnit ~= nil and pOther:IsCombatUnit() == true) or false
                if chosen == nil or (isCombat and not chosenCombat) then
                    chosen = pOther
                    chosenCombat = isCombat
                end
            end
        end
    end
    return chosen
end

-- -----------------------------------------------------------------------------
-- 函数：computeCombatPreview(pUnit, pFromPlot, pToPlot, pEnemyUnit, pPlotCity, isRanged, isAirUnit, basePreview)
-- 做什么：按官方 EnemyUnitPanel.lua 同源公式为 combat_preview 补充精确预测伤害与有效战力。
-- 为什么：V1 仅输出目标类型与当前血量，WP-A 补齐 predicted_defender_damage /
--         predicted_attacker_damage（及近战双方有效战力），在旧离线桩缺失对应方法时安全降级省略。
-- 输入：攻击单位、起止格、可见敌军对象（或 nil）、敌城对象（或 nil）、是否远程/空军、原 basePreview。
-- 输出：增强后的 combat_preview 表（原地附带字段并返回）。
-- -----------------------------------------------------------------------------
local function computeCombatPreview(pUnit, pFromPlot, pToPlot, pEnemyUnit, pPlotCity, isRanged, isAirUnit, basePreview)
    if type(basePreview) ~= "table" or pUnit == nil then
        return basePreview
    end

    local myDmg = pUnit:GetDamage() or 0
    local defDmg = nil
    local atkDmg = nil
    local atkStr = nil
    local defStr = nil

    if pPlotCity ~= nil and pEnemyUnit == nil then
        -- 攻城战损预测
        if isRanged then
            local okD, dVal = safeCallMethod(pUnit, "GetRangeCombatDamage", nil, pPlotCity, false)
            if okD and isInteger(dVal) then
                defDmg = dVal
            end
            if isAirUnit then
                local okA, aVal = safeCallMethod(pPlotCity, "GetAirStrikeDefenseDamage", pUnit, false)
                if okA and isInteger(aVal) then
                    atkDmg = aVal
                end
            else
                atkDmg = 0
            end
        else
            local okMyS, myS = safeCallMethod(pUnit, "GetMaxAttackStrength", pFromPlot, pToPlot, nil)
            local okThS, thS = safeCallMethod(pPlotCity, "GetStrengthValue")
            if okMyS and isInteger(myS) and okThS and isInteger(thS) then
                atkStr = myS
                defStr = thS
                local okD, dVal = safeCallMethod(pUnit, "GetCombatDamage", myS, thS, myDmg, false, true, false)
                if okD and isInteger(dVal) then
                    defDmg = dVal
                end
                local cityDmg = pPlotCity:GetDamage() or 0
                local okA, aVal = safeCallMethod(pUnit, "GetCombatDamage", thS, myS, cityDmg, false, false, true)
                if okA and isInteger(aVal) then
                    atkDmg = aVal
                end
            end
        end
    elseif pEnemyUnit ~= nil then
        -- 单位对单位战损预测
        if isRanged then
            local okD, dVal = safeCallMethod(pUnit, "GetRangeCombatDamage", pEnemyUnit, nil, false)
            if okD and isInteger(dVal) then
                defDmg = dVal
            end
            if isAirUnit then
                local okA, aVal = safeCallMethod(pEnemyUnit, "GetAirStrikeDefenseDamage", pUnit, false)
                if okA and isInteger(aVal) then
                    atkDmg = aVal
                end
            else
                atkDmg = 0
            end
        else
            local okMyS, myS = safeCallMethod(pUnit, "GetMaxAttackStrength", pFromPlot, pToPlot, pEnemyUnit)
            local okThS, thS = safeCallMethod(pEnemyUnit, "GetMaxDefenseStrength", pToPlot, pUnit)
            if okMyS and isInteger(myS) and okThS and isInteger(thS) then
                atkStr = myS
                defStr = thS
                local okD, dVal = safeCallMethod(pUnit, "GetCombatDamage", myS, thS, myDmg, false, false, false)
                if okD and isInteger(dVal) then
                    defDmg = dVal
                end
                local theirDmg = pEnemyUnit:GetDamage() or 0
                local okA, aVal = safeCallMethod(pEnemyUnit, "GetCombatDamage", thS, myS, theirDmg, false, false, false)
                if okA and isInteger(aVal) then
                    atkDmg = aVal
                end
            end
        end
    end

    if defDmg ~= nil then
        basePreview.predicted_defender_damage = defDmg
    end
    if atkDmg ~= nil then
        basePreview.predicted_attacker_damage = atkDmg
    end
    if atkStr ~= nil then
        basePreview.attacker_strength = atkStr
    end
    if defStr ~= nil then
        basePreview.defender_strength = defStr
    end
    return basePreview
end

-- -----------------------------------------------------------------------------
-- 函数：collectExtendedUnitCandidates(pPlayer, pUnit, activePlayerID, activeTeam, isAirUnit, addCandidate)
-- 做什么：在当前单位已选中的前提下，枚举全量扩展单位候选动作（建城、工人改良列表、
--         掠夺、升级及费用、解散、唤醒、休眠、警戒、截击、换位、空军转场、空军扫荡、
--         核弹、空降、空运与全部伟人/宗教技能）。
-- 为什么：严格按 Game.CanHandleAction 双检与原生 Can* 探测，仅枚举真实可执行动作，
--         严守战争迷雾红线（REBASE/AIRLIFT 仅查己方据点，AIR_SWEEP/PARADROP 仅查可见格，
--         NUKE 仅查已探索格），并在旧测试桩未配置相关动作时零干扰。
-- 输入：pPlayer、pUnit、activePlayerID、activeTeam、isAirUnit、addCandidate 回调。
-- 输出：nil。
-- -----------------------------------------------------------------------------
local function collectExtendedUnitCandidates(pPlayer, pUnit, activePlayerID, activeTeam, isAirUnit, addCandidate)
    local ux, uy = pUnit:GetX(), pUnit:GetY()
    local uPlot = pUnit:GetPlot()

    -- 1. 枚举无目标格即时扩展动作（经 FindGameActionIndex 双检）
    for _, spec in ipairs(EXTENDED_INSTANT_ACTION_MAP) do
        if CAB_Collector.FindGameActionIndex(spec.gameAction) ~= nil then
            local extra = nil
            if spec.actionType == "UPGRADE" then
                local okUp, upTypeId = safeCallMethod(pUnit, "GetUpgradeUnitType")
                if okUp and isInteger(upTypeId) and upTypeId >= 0 then
                    extra = {
                        upgrade_unit_type = resolveUnitTypeStr(upTypeId),
                    }
                    local okCost, upCost = safeCallMethod(pUnit, "UpgradePrice", upTypeId)
                    if okCost and isInteger(upCost) then
                        extra.upgrade_cost = upCost
                    end
                end
            end
            addCandidate(spec.actionType, ux, uy, 1.0, spec.note, nil, extra)
        end
    end

    -- 唤醒 / 取消自动或休眠指令
    if CAB_Collector.FindGameActionIndex("COMMAND_CANCEL") ~= nil
        or CAB_Collector.FindGameActionIndex("COMMAND_WAKE") ~= nil
        or CAB_Collector.FindGameActionIndex("COMMAND_STOP_AUTOMATION") ~= nil then
        addCandidate("WAKE", ux, uy, 0.0, "Wake unit or cancel current order", nil, nil)
    end

    -- 2. 枚举工人/工作船/考古/伟人当前格全部可建改良（BUILD_*）
    if GameInfoActions ~= nil and Game ~= nil and Game.CanHandleAction ~= nil then
        local seenBuilds = {}
        for iAction = 0, #GameInfoActions do
            local act = GameInfoActions[iAction]
            if act ~= nil and type(act.Type) == "string" then
                local isBuild = (act.BuildType ~= nil) or (string.sub(act.Type, 1, 6) == "BUILD_")
                if isBuild and (not seenBuilds[act.Type]) then
                    if Game.CanHandleAction(iAction, 0, 1) and Game.CanHandleAction(iAction) then
                        seenBuilds[act.Type] = true
                        local extra = { build_type = act.Type }
                        local okBld, buildRow = pcall(function()
                            return (GameInfo ~= nil and GameInfo.Builds ~= nil) and GameInfo.Builds[act.Type] or nil
                        end)
                        if okBld and buildRow ~= nil and isInteger(buildRow.ID) and uPlot ~= nil then
                            local okTurns, turns = safeCallMethod(uPlot, "GetBuildTurnsLeft", buildRow.ID, 0, 0)
                            if okTurns and isInteger(turns) then
                                extra.build_turns = turns
                            end
                        end
                        addCandidate(
                            "BUILD_IMPROVEMENT",
                            ux,
                            uy,
                            1.0,
                            "Build " .. act.Type .. " at current tile",
                            nil,
                            extra
                        )
                    end
                end
            end
        end
    end

    -- 3. 枚举相邻 1 格同类己方单位换位（SWAP_UNITS）
    if (not isAirUnit) and Map ~= nil and Map.GetPlotXY ~= nil then
        local selfIsCombat = (pUnit.IsCombatUnit ~= nil and pUnit:IsCombatUnit() == true) or false
        for dx = -1, 1 do
            for dy = -1, 1 do
                if not (dx == 0 and dy == 0) then
                    local pAdj = Map.GetPlotXY(ux, uy, dx, dy)
                    if pAdj ~= nil then
                        local px, py = pAdj:GetX(), pAdj:GetY()
                        if Map.PlotDistance(ux, uy, px, py) == 1 and pAdj:IsVisible(activeTeam, false) == true then
                            if CAB_Collector.HasSameClassFriendlyUnit(pAdj, activePlayerID, selfIsCombat) then
                                local okSwap, canSwap = safeCallMethod(pUnit, "CanSwapWithUnitHere", pAdj)
                                if okSwap and canSwap == true then
                                    addCandidate("SWAP_UNITS", px, py, 1.0, "Swap position with adjacent friendly unit", nil, nil)
                                end
                            end
                        end
                    end
                end
            end
        end
    end

    -- 4. 空军转场（REBASE：仅扫描己方城市与己方载机单位所在格，零迷雾侧信道）
    if isAirUnit and uPlot ~= nil and type(pUnit.CanRebaseAt) == "function" then
        local seenRebase = {}
        local function tryRebasePlot(px, py, label)
            if px == ux and py == uy then
                return
            end
            local key = tostring(px) .. ":" .. tostring(py)
            if seenRebase[key] then
                return
            end
            seenRebase[key] = true
            local okReb, canReb = safeCallMethod(pUnit, "CanRebaseAt", uPlot, px, py)
            if okReb and canReb == true then
                addCandidate("REBASE", px, py, 1.0, "Rebase air unit to " .. label, nil, nil)
            end
        end
        for pCity in pPlayer:Cities() do
            if pCity ~= nil then
                tryRebasePlot(pCity:GetX(), pCity:GetY(), pCity:GetName() or "city")
            end
        end
        for pOther in pPlayer:Units() do
            if isUnitAlive(pOther) and pOther:GetID() ~= pUnit:GetID() then
                local okCap, cap = safeCallMethod(pOther, "CargoSpace")
                if okCap and isInteger(cap) and cap > 0 then
                    tryRebasePlot(pOther:GetX(), pOther:GetY(), "carrier")
                end
            end
        end
    end

    -- 5. 机场空运（AIRLIFT：仅扫描其他己方城市格，零迷雾侧信道）
    if (not isAirUnit) and uPlot ~= nil and type(pUnit.CanAirliftAt) == "function" then
        for pCity in pPlayer:Cities() do
            if pCity ~= nil then
                local cx, cy = pCity:GetX(), pCity:GetY()
                if not (cx == ux and cy == uy) then
                    local okAir, canAir = safeCallMethod(pUnit, "CanAirliftAt", uPlot, cx, cy)
                    if okAir and canAir == true then
                        addCandidate("AIRLIFT", cx, cy, 1.0, "Airlift unit to " .. (pCity:GetName() or "city"), nil, nil)
                    end
                end
            end
        end
    end

    -- 6. 制空扫荡（AIR_SWEEP：仅对射程内实时可见格探测，严守 F-03）
    if isAirUnit and type(pUnit.CanAirSweepAt) == "function" and Map ~= nil and Map.GetPlotXY ~= nil then
        local sweepRange = math.min(math.max(0, math.floor(pUnit:Range() or 0)), MAX_AIR_SCAN_RADIUS)
        if sweepRange >= 1 then
            for dx = -sweepRange, sweepRange do
                for dy = -sweepRange, sweepRange do
                    local pPlot = Map.GetPlotXY(ux, uy, dx, dy)
                    if pPlot ~= nil then
                        local px, py = pPlot:GetX(), pPlot:GetY()
                        local d = Map.PlotDistance(ux, uy, px, py)
                        if d >= 1 and d <= sweepRange and pPlot:IsVisible(activeTeam, false) == true then
                            local okSw, canSw = safeCallMethod(pUnit, "CanAirSweepAt", px, py)
                            if okSw and canSw == true then
                                addCandidate("AIR_SWEEP", px, py, 1.0, "Air sweep target hex", nil, nil)
                            end
                        end
                    end
                end
            end
        end
    end

    -- 7. 伞兵/XCOM 空降（PARADROP：仅对可见空地探测）
    if (not isAirUnit) and uPlot ~= nil and type(pUnit.CanParadropAt) == "function" and Map ~= nil and Map.GetPlotXY ~= nil then
        local okDr, dropRange = safeCallMethod(pUnit, "GetDropRange")
        if okDr and isInteger(dropRange) and dropRange >= 1 then
            local effDrop = math.min(dropRange, MAX_AIR_SCAN_RADIUS)
            for dx = -effDrop, effDrop do
                for dy = -effDrop, effDrop do
                    local pPlot = Map.GetPlotXY(ux, uy, dx, dy)
                    if pPlot ~= nil then
                        local px, py = pPlot:GetX(), pPlot:GetY()
                        local d = Map.PlotDistance(ux, uy, px, py)
                        if d >= 1 and d <= effDrop and pPlot:IsVisible(activeTeam, false) == true then
                            local okPd, canPd = safeCallMethod(pUnit, "CanParadropAt", uPlot, px, py)
                            if okPd and canPd == true then
                                addCandidate("PARADROP", px, py, 1.0, "Paradrop to target hex", nil, nil)
                            end
                        end
                    end
                end
            end
        end
    end

    -- 8. 核武打击（NUKE：仅对射程内已探索格探测）
    if uPlot ~= nil and type(pUnit.CanNukeAt) == "function" and Map ~= nil and Map.GetPlotXY ~= nil then
        local okNukeLvl, nukeLvl = safeCallMethod(pUnit, "NukeDamageLevel")
        if okNukeLvl and isInteger(nukeLvl) and nukeLvl >= 0 then
            local nukeRange = math.min(math.max(0, math.floor(pUnit:Range() or 0)), MAX_AIR_SCAN_RADIUS)
            for dx = -nukeRange, nukeRange do
                for dy = -nukeRange, nukeRange do
                    local pPlot = Map.GetPlotXY(ux, uy, dx, dy)
                    if pPlot ~= nil then
                        local px, py = pPlot:GetX(), pPlot:GetY()
                        local d = Map.PlotDistance(ux, uy, px, py)
                        if d >= 1 and d <= nukeRange and pPlot:IsRevealed(activeTeam, false) == true then
                            local okNk, canNk = safeCallMethod(pUnit, "CanNukeAt", uPlot, px, py)
                            if okNk and canNk == true then
                                addCandidate("NUKE", px, py, 1.0, "Nuclear strike at target hex", nil, nil)
                            end
                        end
                    end
                end
            end
        end
    end
end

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
    local pFromPlot = pUnit:GetPlot()

    local function addCandidate(aType, tx, ty, cost, note, preview, extra)
        local entry = {
            __is_object = true,
            action_id = string.format("ACT_%02d", actIdx),
            action_type = aType,
            target_x = tx,
            target_y = ty,
            estimated_cost_moves = cost,
            combat_preview = preview,
            note = note or "",
        }
        if type(extra) == "table" then
            for k, v in pairs(extra) do
                entry[k] = v
            end
        end
        table.insert(candidates, entry)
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
                        local pVisibleEnemyUnit = nil
                        if isVis then
                            -- F-01 / F-02：仅实时可见格采集单位，InspectPlotUnits 自动过滤隐形敌军
                            friendlyId, enemyOnTile = CAB_Collector.InspectPlotUnits(pPlot, activePlayerID)
                            if enemyOnTile ~= nil then
                                pVisibleEnemyUnit = findVisiblePrimaryEnemyUnit(pPlot, activePlayerID, activeTeam)
                            end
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

                        -- 导出半径 r 内的已探索地块（VISIBLE 与 REVEALED_FOG 均保留已揭盲改良/道路/河流边/城市，仅 VISIBLE 导出单位）
                        if dist <= r then
                            local terrainStr = resolveRowType(GameInfo and GameInfo.Terrains, pPlot:GetTerrainType()) or "UNKNOWN"
                            local featureStr = resolveRowType(GameInfo and GameInfo.Features, pPlot:GetFeatureType())
                            local improvementStr, _, routeStr, _ = resolveRevealedImprovementAndRoute(pPlot, activeTeam, isVis)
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
                                river_edges = collectRiverEdges(pPlot),
                                improvement = improvementStr,
                                route_type = routeStr,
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
                                    local preview = computeCombatPreview(
                                        pUnit,
                                        pFromPlot,
                                        pPlot,
                                        pVisibleEnemyUnit,
                                        isHostileCity and pPlotCity or nil,
                                        false,
                                        false,
                                        {
                                            __is_object = true,
                                            target_enemy_type = targetType,
                                            target_hp_before = targetHp,
                                            terrain_modifier_note = (pPlot:IsHills() == true) and "HILLS" or "FLAT",
                                        }
                                    )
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
                                    preview = computeCombatPreview(
                                        pUnit,
                                        pFromPlot,
                                        pPlot,
                                        pVisibleEnemyUnit,
                                        nil,
                                        true,
                                        isAirUnit,
                                        {
                                            __is_object = true,
                                            target_enemy_type = enemyOnTile.unit_type,
                                            target_hp_before = enemyOnTile.hp,
                                            terrain_modifier_note = (pPlot:IsHills() == true) and "HILLS" or "FLAT",
                                        }
                                    )
                                elseif isHostileCity and pPlotCity ~= nil then
                                    preview = computeCombatPreview(
                                        pUnit,
                                        pFromPlot,
                                        pPlot,
                                        nil,
                                        pPlotCity,
                                        true,
                                        isAirUnit,
                                        {
                                            __is_object = true,
                                            target_enemy_type = "ENEMY_CITY",
                                            target_hp_before = math.max(0, getMaxCityHp(pPlotCity) - (pPlotCity:GetDamage() or 0)),
                                            terrain_modifier_note = (pPlot:IsHills() == true) and "HILLS" or "FLAT",
                                        }
                                    )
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

            -- WP-A：扩展枚举建城/改良/掠夺/升级/解散/唤醒/换位/空军/核武/空降/空运/伟人技能
            collectExtendedUnitCandidates(pPlayer, pUnit, activePlayerID, activeTeam, isAirUnit, addCandidate)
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

-- -----------------------------------------------------------------------------
-- 第 5 节：WP-A 新增全局只读传感器接口（元数据 / 全图探索 / 通知流 / 科技树）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetGameMetadata(activePlayerID)
-- 做什么：采集当前对局的静态与半静态元数据（游戏速度、难度、当前时代、地图尺寸与卷绕、
--         最大回合、启用的胜利条件、玩家文明/领袖特性以及黄金时代进度）。
-- 为什么：AI 回合放行的零副作用元数据查询，为智能体全局战略规划（速度缩放、胜利路线、
--         文明 UA 与黄金时代节奏）提供权威真值。
-- 输入：activePlayerID（玩家 ID）。
-- 输出：GameMetadataDTO（带 __is_object = true）；非法/非存活玩家返回 error DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetGameMetadata(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local gameSpeedId = (Game ~= nil and type(Game.GetGameSpeedType) == "function") and Game.GetGameSpeedType() or -1
    local handicapId = (Game ~= nil and type(Game.GetHandicapType) == "function") and Game.GetHandicapType() or -1
    local currentEraId = safeNumberMethod(pPlayer, "GetCurrentEra", 0)
    local maxTurns = (Game ~= nil and type(Game.GetMaxTurns) == "function") and (Game.GetMaxTurns() or 0) or 0
    local currentTurn = (Game ~= nil and type(Game.GetGameTurn) == "function") and (Game.GetGameTurn() or 0) or 0

    local mapWidth, mapHeight = 0, 0
    if Map ~= nil and type(Map.GetGridSize) == "function" then
        local okG, w, h = pcall(Map.GetGridSize)
        if okG then
            mapWidth = isInteger(w) and w or 0
            mapHeight = isInteger(h) and h or 0
        end
    end
    local isWrapX = (Map ~= nil and type(Map.IsWrapX) == "function" and Map.IsWrapX() == true) or false
    local isWrapY = (Map ~= nil and type(Map.IsWrapY) == "function" and Map.IsWrapY() == true) or false

    local enabledVictories = {}
    if GameInfo ~= nil and GameInfo.Victories ~= nil then
        for vRow in GameInfo.Victories() do
            if vRow ~= nil and isInteger(vRow.ID) and type(vRow.Type) == "string" then
                local isValid = true
                if Game ~= nil and type(Game.IsVictoryValid) == "function" then
                    local okV, vRes = pcall(Game.IsVictoryValid, vRow.ID)
                    isValid = okV and vRes == true
                end
                if isValid then
                    table.insert(enabledVictories, vRow.Type)
                end
            end
        end
    end

    local civId = safeNumberMethod(pPlayer, "GetCivilizationType", -1)
    local leaderId = safeNumberMethod(pPlayer, "GetLeaderType", -1)
    local civType = resolveRowType(GameInfo and GameInfo.Civilizations, civId) or "UNKNOWN"
    local leaderType = resolveRowType(GameInfo and GameInfo.Leaders, leaderId) or "UNKNOWN"
    local civName = ""
    local okCivName, rawCivName = safeCallMethod(pPlayer, "GetCivilizationShortDescription")
    if okCivName and type(rawCivName) == "string" then
        civName = rawCivName
    end
    local leaderName = ""
    local okLName, rawLName = safeCallMethod(pPlayer, "GetName")
    if okLName and type(rawLName) == "string" then
        leaderName = rawLName
    end

    -- 汇总领袖对应的文明特性（Leader_Traits -> Traits）
    local civTraits = {}
    if GameInfo ~= nil and GameInfo.Leader_Traits ~= nil and leaderType ~= "UNKNOWN" then
        for lt in GameInfo.Leader_Traits() do
            if lt ~= nil and lt.LeaderType == leaderType and type(lt.TraitType) == "string" then
                local tRow = (GameInfo.Traits ~= nil) and GameInfo.Traits[lt.TraitType] or nil
                table.insert(civTraits, {
                    __is_object = true,
                    trait_type = lt.TraitType,
                    short_description = (tRow ~= nil) and safeLocale(tRow.ShortDescription) or "",
                    description = (tRow ~= nil) and safeLocale(tRow.Description) or "",
                })
            end
        end
    end

    local gaProgress = safeNumberMethod(pPlayer, "GetGoldenAgeProgressMeter", 0)
    local gaThreshold = safeNumberMethod(pPlayer, "GetGoldenAgeProgressThreshold", 0)
    local gaTurnsLeft = safeNumberMethod(pPlayer, "GetGoldenAgeTurns", 0)
    local isGoldenAge = (pPlayer.IsGoldenAge ~= nil and pPlayer:IsGoldenAge() == true) or false

    return {
        __is_object = true,
        game_speed = resolveRowType(GameInfo and GameInfo.GameSpeeds, gameSpeedId) or tostring(gameSpeedId),
        handicap = resolveRowType(GameInfo and GameInfo.HandicapInfos, handicapId) or tostring(handicapId),
        current_era = resolveRowType(GameInfo and GameInfo.Eras, currentEraId) or tostring(currentEraId),
        current_era_id = currentEraId,
        current_turn = currentTurn,
        max_turns = maxTurns,
        map_width = mapWidth,
        map_height = mapHeight,
        is_wrap_x = isWrapX,
        is_wrap_y = isWrapY,
        enabled_victories = enabledVictories,
        civ_type = civType,
        civ_name = civName,
        leader_type = leaderType,
        leader_name = leaderName,
        civ_traits = civTraits,
        is_golden_age = isGoldenAge,
        golden_age_progress = gaProgress,
        golden_age_threshold = gaThreshold,
        golden_age_turns_left = gaTurnsLeft,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：serializeExploredPlotCity(pPlot, activePlayerID, pActiveTeam, isVis)
-- 做什么：将已探索地块上的城市序列化为 ExploredTileCityDTO（无城市时返回 nil）。
-- 为什么：人类玩家在迷雾中同样能看见已探索城市的名称、归属、人口、首都星标等，
--         内嵌至地块快照可支持模型单接口无状态感知全图城池分布。
-- 输入：pPlot（已探索 Plot）、activePlayerID、pActiveTeam（Team 对象或 nil）、isVis（boolean）。
-- 输出：ExploredTileCityDTO 表（带 __is_object = true）或 nil。
-- -----------------------------------------------------------------------------
local function serializeExploredPlotCity(pPlot, activePlayerID, pActiveTeam, isVis)
    if pPlot == nil then
        return nil
    end
    local okCity, pCity = safeCallMethod(pPlot, "GetPlotCity")
    if not okCity or pCity == nil then
        return nil
    end

    local cOwner = safeNumberMethod(pCity, "GetOwner", -1)
    local rawCityId = safeNumberMethod(pCity, "GetID", 0)
    local cityIdOut = (cOwner == activePlayerID)
        and rawCityId
        or (tostring(cOwner) .. ":" .. tostring(rawCityId))

    local maxHp = getMaxCityHp(pCity)
    local damage = safeNumberMethod(pCity, "GetDamage", 0)
    local hp = math.max(0, maxHp - damage)
    local pop = safeNumberMethod(pCity, "GetPopulation", 0)
    local okCap, isCap = safeCallMethod(pCity, "IsCapital")
    local okPup, isPup = safeCallMethod(pCity, "IsPuppet")
    local isHostile = (cOwner ~= activePlayerID) and isTeamAtWarWithPlayer(pActiveTeam, cOwner)

    local okName, rawName = safeCallMethod(pCity, "GetName")
    local cityName = (okName and type(rawName) == "string") and rawName or ""

    return {
        __is_object = true,
        city_id = cityIdOut,
        owner_id = cOwner,
        name = cityName,
        pop = pop,
        hp = hp,
        max_hp = maxHp,
        is_capital = (okCap and isCap == true) or false,
        is_puppet = (okPup and isPup == true) or false,
        is_hostile = isHostile,
        in_fog = not isVis,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：collectVisiblePlotUnitStacks(pPlot, activePlayerID, activeTeam)
-- 做什么：采集实时可见地块上的全部存活友军简表（区分战斗兵力与工人/移民等平民）及全部非隐形敌军列表。
-- 为什么：Civ5 支持战斗单位与工人/伟人同格叠栈，仅返回单值 friendly_unit_id / enemy_unit
--         会漏掉叠栈平民单位；在 VISIBLE 格返回完整叠栈数组可让模型无状态掌握真实兵力与工人分布。
-- 输入：pPlot（实时可见 Plot）、activePlayerID（玩家 ID）、activeTeam（队伍 ID）。
-- 输出：(friendlyUnits: table[], enemyUnits: table[])。
-- -----------------------------------------------------------------------------
local function collectVisiblePlotUnitStacks(pPlot, activePlayerID, activeTeam)
    local friendlyUnits = {}
    local enemyUnits = {}
    if pPlot == nil then
        return friendlyUnits, enemyUnits
    end

    local numUnits = safeNumberMethod(pPlot, "GetNumUnits", 0)
    for i = 0, numUnits - 1 do
        local pUnit = pPlot:GetUnit(i)
        if isUnitAlive(pUnit) then
            local isCombat = (pUnit.IsCombatUnit ~= nil and pUnit:IsCombatUnit() == true) or false
            if pUnit:GetOwner() == activePlayerID then
                local domainStr = "LAND"
                if DomainTypes ~= nil and pUnit.GetDomainType ~= nil then
                    local dType = pUnit:GetDomainType()
                    if dType == DomainTypes.DOMAIN_AIR then
                        domainStr = "AIR"
                    elseif dType == DomainTypes.DOMAIN_SEA then
                        domainStr = "SEA"
                    end
                end
                local maxHp = getMaxUnitHp(pUnit)
                local dmg = pUnit:GetDamage() or 0
                local hp = math.max(0, maxHp - dmg)
                local okName, rawName = safeCallMethod(pUnit, "GetName")
                table.insert(friendlyUnits, {
                    __is_object = true,
                    unit_id = pUnit:GetID(),
                    unit_type = resolveUnitTypeStr(pUnit:GetUnitType()),
                    name = safeLocale((okName and type(rawName) == "string") and rawName or ""),
                    domain = domainStr,
                    is_combat = isCombat,
                    hp = hp,
                })
            else
                local isInvisible = false
                if activeTeam ~= nil and pUnit.IsInvisible ~= nil then
                    local okInv, invRes = safeCallMethod(pUnit, "IsInvisible", activeTeam, false)
                    if okInv and invRes == true then
                        isInvisible = true
                    end
                end
                if not isInvisible then
                    local enemyDto = CAB_Collector.SerializeEnemyUnit(pUnit)
                    if enemyDto ~= nil then
                        table.insert(enemyUnits, enemyDto)
                    end
                end
            end
        end
    end

    return friendlyUnits, enemyUnits
end

-- -----------------------------------------------------------------------------
-- 函数：serializeExploredPlot(pPlot, activePlayerID, activeTeam, pActiveTeam, isVis)
-- 做什么：将单个已探索地块按人类玩家等价视野规则无状态序列化为 ExploredPlotDTO。
-- 为什么：严格执行战争迷雾红线（F-01~F-06）：
--   1. 资源严格经 pPlot:GetResourceType(activeTeam) 按己方科技过滤；
--   2. 已探索格（VISIBLE 与 REVEALED_FOG）无状态导出地形、河流边位 river_edges、湖泊、
--      已揭盲归属/改良/道路、掠夺态、古代遗迹及地块城市摘要，无需上层维护跨回合缓存；
--   3. 迷雾格（REVEALED_FOG）绝不导出任何兵力或工人单位，实时可见格（VISIBLE）自动过滤隐形敌军。
-- 输入：pPlot（已确认为 IsRevealed 的 Plot）、activePlayerID、activeTeam、pActiveTeam、isVis（boolean）。
-- 输出：ExploredPlotDTO（带 __is_object = true）。
-- -----------------------------------------------------------------------------
-- 只读队伍留下的道路和归属。接口缺失时保持 nil，避免读取迷雾里的最新状态。
local function getPathRevealedOwnerAndRoute(pPlot, activeTeam)
    local okOwner, owner = safeCallMethod(pPlot, "GetRevealedOwner", activeTeam, false)
    local okRoute, route = safeCallMethod(pPlot, "GetRevealedRouteType", activeTeam, false)
    local routeType = nil
    local routes = GameInfo and GameInfo.Routes
    if okRoute and isInteger(route) and route >= 0 and (type(routes) == "table" or type(routes) == "userdata") then
        routeType = resolveRowType(routes, route)
    end
    return okOwner and isInteger(owner) and owner or nil, routeType
end

local function serializeExploredPlot(pPlot, activePlayerID, activeTeam, pActiveTeam, isVis, forPathPreview)
    if forPathPreview and not isVis then
        -- 路径使用已揭盲道路和归属。实时地貌、城市和掠夺状态缺少可验证的按队伍接口。
        local owner, routeType = getPathRevealedOwnerAndRoute(pPlot, activeTeam)
        local terrainId = pPlot:GetTerrainType()
        local okHills, isHills = safeCallMethod(pPlot, "IsHills")
        local okMountain, isMountain = safeCallMethod(pPlot, "IsMountain")
        local riverEdges = collectRiverEdges(pPlot)
        return {
            __is_object = true,
            x = pPlot:GetX(),
            y = pPlot:GetY(),
            visibility = "REVEALED_FOG",
            terrain = resolveRowType(GameInfo and GameInfo.Terrains, terrainId) or "UNKNOWN",
            is_hills = okHills and isHills == true,
            is_mountain = okMountain and isMountain == true,
            is_water = pPlot:IsWater() == true,
            owner_id = owner,
            route_type = routeType,
            river_edges = riverEdges,
        }
    end

    local terrainId = pPlot:GetTerrainType()
    local featureId = pPlot:GetFeatureType()
    local terrainStr = resolveRowType(GameInfo and GameInfo.Terrains, terrainId) or "UNKNOWN"
    local featureStr = resolveRowType(GameInfo and GameInfo.Features, featureId)

    -- 识别自然奇观（GameInfo.Features 中 NaturalWonder == true）
    local naturalWonder = nil
    if featureStr ~= nil and GameInfo ~= nil and GameInfo.Features ~= nil then
        local fRow = GameInfo.Features[featureId]
        if fRow ~= nil and fRow.NaturalWonder == true then
            naturalWonder = featureStr
        end
    end

    -- 按己方队伍科技过滤资源（F-06：严禁传 -1 绕过科技限制）
    local resType = nil
    local resCount = nil
    local okRes, resId = safeCallMethod(pPlot, "GetResourceType", activeTeam)
    if okRes and isInteger(resId) and resId >= 0 then
        resType = resolveRowType(GameInfo and GameInfo.Resources, resId)
        if resType ~= nil then
            resCount = safeNumberMethod(pPlot, "GetNumResource", 1)
        end
    end

    local ownerId = resolveRevealedOwner(pPlot, activeTeam, isVis)
    local isHills = (pPlot.IsHills ~= nil and pPlot:IsHills() == true) or false
    local okMtn, mtnRes = safeCallMethod(pPlot, "IsMountain")
    local isMountain = (okMtn and mtnRes == true) or false
    local isWater = (pPlot.IsWater ~= nil and pPlot:IsWater() == true) or false
    local okLake, lakeRes = safeCallMethod(pPlot, "IsLake")
    local isLake = (okLake and lakeRes == true) or false
    local okFw, fwRes = safeCallMethod(pPlot, "IsFreshWater")
    local isFreshWater = (okFw and fwRes == true) or false
    local hasRiver = (pPlot.IsRiver ~= nil and pPlot:IsRiver() == true) or false
    local riverEdges = collectRiverEdges(pPlot)

    local impStr, isImpPillaged, routeStr, isRoutePillaged = resolveRevealedImprovementAndRoute(pPlot, activeTeam, isVis)
    local okGoody, isGoody = safeCallMethod(pPlot, "IsGoody")
    local cityDto = serializeExploredPlotCity(pPlot, activePlayerID, pActiveTeam, isVis)

    local yields = {
        __is_object = true,
        food = (YieldTypes ~= nil) and safeNumberMethod(pPlot, "CalculateYield", 0, YieldTypes.YIELD_FOOD, true) or 0,
        production = (YieldTypes ~= nil) and safeNumberMethod(pPlot, "CalculateYield", 0, YieldTypes.YIELD_PRODUCTION, true) or 0,
        gold = (YieldTypes ~= nil) and safeNumberMethod(pPlot, "CalculateYield", 0, YieldTypes.YIELD_GOLD, true) or 0,
        science = (YieldTypes ~= nil) and safeNumberMethod(pPlot, "CalculateYield", 0, YieldTypes.YIELD_SCIENCE, true) or 0,
        culture = (YieldTypes ~= nil) and safeNumberMethod(pPlot, "CalculateYield", 0, YieldTypes.YIELD_CULTURE, true) or 0,
        faith = (YieldTypes ~= nil) and safeNumberMethod(pPlot, "CalculateYield", 0, YieldTypes.YIELD_FAITH, true) or 0,
    }

    local dto = {
        __is_object = true,
        x = pPlot:GetX(),
        y = pPlot:GetY(),
        visibility = isVis and "VISIBLE" or "REVEALED_FOG",
        terrain = terrainStr,
        feature = featureStr,
        natural_wonder = naturalWonder,
        is_hills = isHills,
        is_mountain = isMountain,
        is_water = isWater,
        is_lake = isLake,
        is_fresh_water = isFreshWater,
        has_river = hasRiver,
        river_edges = riverEdges,
        owner_id = ownerId,
        resource_type = resType,
        resource_count = resCount,
        yields = yields,
        improvement = impStr,
        is_pillaged = isImpPillaged,
        route_type = routeStr,
        is_route_pillaged = isRoutePillaged,
        has_goody_hut = (okGoody and isGoody == true) or false,
        city = cityDto,
    }

    -- 仅实时可见格导出兵力与工人等实时单位信息（F-01 / F-02：迷雾格严禁泄露任何单位）
    if isVis then
        local friendlyId, enemyDto = CAB_Collector.InspectPlotUnits(pPlot, activePlayerID)
        local friendlyUnits, enemyUnits = collectVisiblePlotUnitStacks(pPlot, activePlayerID, activeTeam)
        dto.friendly_unit_id = friendlyId
        dto.enemy_unit = enemyDto
        dto.friendly_units = friendlyUnits
        dto.enemy_units = enemyUnits
    end

    return dto
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetExploredMapSnapshot(activePlayerID, queryParams)
-- 做什么：按分页或矩形窗口导出当前玩家已探索地块快照（黑雾格绝不导出）。
-- 为什么：对齐 EXP-V2-06 性能压测结论（默认每页 400 格、硬上限 800 格），在超大地图下
--         依然维持极低单帧耗时与可控 SQLite 分片体积，同时严格遵守迷雾红线。
-- 输入：
--   activePlayerID (int)      - 当前玩家 ID
--   queryParams (table | nil) - 可选 { page, page_size, x1, y1, x2, y2, only_visible }
-- 输出：ExploredMapSnapshotDTO（带 __is_object = true）；非法入参返回 error DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetExploredMapSnapshot(activePlayerID, queryParams)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end
    if Map == nil then
        return makeErrorDto("Map global is unavailable")
    end

    local qp = (type(queryParams) == "table") and queryParams or {}

    local page = 1
    if qp.page ~= nil then
        if not isInteger(qp.page) or qp.page < 1 then
            return makeErrorDto("Invalid 'page': expected integer >= 1")
        end
        page = qp.page
    end

    local pageSize = DEFAULT_MAP_PAGE_SIZE
    if qp.page_size ~= nil then
        if not isInteger(qp.page_size) or qp.page_size < 1 then
            return makeErrorDto("Invalid 'page_size': expected integer >= 1")
        end
        pageSize = math.min(qp.page_size, MAX_MAP_PAGE_SIZE)
    end

    local hasRectArg = (qp.x1 ~= nil or qp.y1 ~= nil or qp.x2 ~= nil or qp.y2 ~= nil)
    local rect = nil
    if hasRectArg then
        if not (isInteger(qp.x1) and isInteger(qp.y1) and isInteger(qp.x2) and isInteger(qp.y2)) then
            return makeErrorDto("Invalid rect bounds: x1, y1, x2, y2 must all be finite integers")
        end
        rect = {
            __is_object = true,
            x1 = math.min(qp.x1, qp.x2),
            y1 = math.min(qp.y1, qp.y2),
            x2 = math.max(qp.x1, qp.x2),
            y2 = math.max(qp.y1, qp.y2),
        }
    end

    local onlyVisible = (qp.only_visible == true)
    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil) and Teams[activeTeam] or nil

    local mapWidth, mapHeight = 0, 0
    if type(Map.GetGridSize) == "function" then
        local okG, w, h = pcall(Map.GetGridSize)
        if okG then
            mapWidth = isInteger(w) and w or 0
            mapHeight = isInteger(h) and h or 0
        end
    end
    local totalPlots = (type(Map.GetNumPlots) == "function" and Map.GetNumPlots()) or (mapWidth * mapHeight)

    local startItem = (page - 1) * pageSize + 1
    local endItem = startItem + pageSize - 1

    local revealedTotal = 0
    local matchedTotal = 0
    local tiles = {}

    local function visitPlot(pPlot)
        if pPlot == nil then
            return
        end
        if pPlot:IsRevealed(activeTeam, false) ~= true then
            return
        end
        revealedTotal = revealedTotal + 1
        local isVis = pPlot:IsVisible(activeTeam, false) == true
        if onlyVisible and (not isVis) then
            return
        end
        matchedTotal = matchedTotal + 1
        if matchedTotal >= startItem and matchedTotal <= endItem then
            table.insert(tiles, serializeExploredPlot(
                pPlot, activePlayerID, activeTeam, pActiveTeam, isVis, qp.for_path_preview == true
            ))
        end
    end

    if rect ~= nil then
        local minX = math.max(0, rect.x1)
        local minY = math.max(0, rect.y1)
        local maxX = (mapWidth > 0) and math.min(mapWidth - 1, rect.x2) or rect.x2
        local maxY = (mapHeight > 0) and math.min(mapHeight - 1, rect.y2) or rect.y2
        for y = minY, maxY do
            for x = minX, maxX do
                visitPlot(Map.GetPlot(x, y))
            end
        end
    else
        if type(Map.GetPlotByIndex) == "function" then
            for idx = 0, totalPlots - 1 do
                visitPlot(Map.GetPlotByIndex(idx))
            end
        else
            for y = 0, mapHeight - 1 do
                for x = 0, mapWidth - 1 do
                    visitPlot(Map.GetPlot(x, y))
                end
            end
        end
    end

    local totalPages = (matchedTotal > 0) and math.ceil(matchedTotal / pageSize) or 0
    local hasMore = (endItem < matchedTotal)

    return {
        __is_object = true,
        map_width = mapWidth,
        map_height = mapHeight,
        total_plots = totalPlots,
        revealed_total = revealedTotal,
        matched_total = matchedTotal,
        page = page,
        page_size = pageSize,
        total_pages = totalPages,
        has_more = hasMore,
        for_path_preview = (qp.for_path_preview == true) and true or nil,
        rect = rect,
        tiles = tiles,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetNotifications(activePlayerID)
-- 做什么：采集当前玩家全部右侧事件通知流（包含类型名、摘要、正文、关联坐标、回合与可关闭态）。
-- 为什么：人类玩家依赖右侧通知栏感知蛮族营地、奇观建成、伟人诞生、敌军来犯等事件，
--         AI 回合亦支持零副作用只读查询。
-- 输入：activePlayerID（玩家 ID）。
-- 输出：NotificationsDTO（带 __is_object = true）；非法/非存活玩家返回 error DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetNotifications(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local turnNumber = (Game ~= nil and type(Game.GetGameTurn) == "function" and Game.GetGameTurn()) or 0
    local numNotifs = safeNumberMethod(pPlayer, "GetNumNotifications", 0)
    local notifications = {}

    for i = 0, numNotifs - 1 do
        local notifIndex = safeNumberMethod(pPlayer, "GetNotificationIndex", i, i)
        local typeId = safeNumberMethod(pPlayer, "GetNotificationType", -1, i)
        local okSum, rawSum = safeCallMethod(pPlayer, "GetNotificationSummaryStr", i)
        local okMsg, rawMsg = safeCallMethod(pPlayer, "GetNotificationStr", i)
        local okX, rawX = safeCallMethod(pPlayer, "GetNotificationPlotX", i)
        local okY, rawY = safeCallMethod(pPlayer, "GetNotificationPlotY", i)
        local notifTurn = safeNumberMethod(pPlayer, "GetNotificationTurn", turnNumber, i)
        local okDis, rawDis = safeCallMethod(pPlayer, "GetNotificationDismissed", i)

        local xVal = (okX and isInteger(rawX) and rawX >= 0) and rawX or nil
        local yVal = (okY and isInteger(rawY) and rawY >= 0) and rawY or nil
        local isDismissed = (okDis and rawDis == true) or false

        table.insert(notifications, {
            __is_object = true,
            slot_index = i,
            notif_index = notifIndex,
            type_id = typeId,
            type_name = resolveNotificationTypeName(typeId),
            summary = (okSum and type(rawSum) == "string") and rawSum or "",
            message = (okMsg and type(rawMsg) == "string") and rawMsg or "",
            x = xVal,
            y = yVal,
            turn = notifTurn,
            is_dismissable = not isDismissed,
        })
    end

    return {
        __is_object = true,
        turn_number = turnNumber,
        count = #notifications,
        notifications = notifications,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetTechTree(activePlayerID)
-- 做什么：采集完整科技树节点、当前研究状态、前置依赖边及解锁建筑/单位/改良/资源摘要。
-- 为什么：V1 的 GetResearchOptions 仅列出当前可直选科技，无法规划跨时代科技路线；
--         本接口补齐完整 DAG 拓扑供长期规划与可视化。
-- 输入：activePlayerID（玩家 ID）。
-- 输出：TechTreeDTO（带 __is_object = true）；非法/非存活玩家返回 error DTO。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetTechTree(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    local okTT, pTeamTechs = safeCallMethod(pActiveTeam, "GetTeamTechs")
    if not okTT then
        pTeamTechs = nil
    end

    -- 1. 预聚合前置依赖表（TechType -> { PrereqTech, ... }）
    local prereqMap = {}
    if GameInfo ~= nil and GameInfo.Technology_PrereqTechs ~= nil then
        for row in GameInfo.Technology_PrereqTechs() do
            if row ~= nil and type(row.TechType) == "string" and type(row.PrereqTech) == "string" then
                if prereqMap[row.TechType] == nil then
                    prereqMap[row.TechType] = {}
                end
                table.insert(prereqMap[row.TechType], row.PrereqTech)
            end
        end
    end

    -- 2. 预聚合各类科技解锁摘要（buildings / units / improvements / resources）
    local unlocksMap = {}
    local function addUnlock(techType, bucket, itemType)
        if type(techType) ~= "string" or techType == "" or type(itemType) ~= "string" or itemType == "" then
            return
        end
        if unlocksMap[techType] == nil then
            unlocksMap[techType] = {
                __is_object = true,
                buildings = {},
                units = {},
                improvements = {},
                resources = {},
            }
        end
        table.insert(unlocksMap[techType][bucket], itemType)
    end

    if GameInfo ~= nil then
        if GameInfo.Buildings ~= nil then
            for b in GameInfo.Buildings() do
                if b ~= nil and b.PrereqTech ~= nil and b.Type ~= nil then
                    addUnlock(b.PrereqTech, "buildings", b.Type)
                end
            end
        end
        if GameInfo.Units ~= nil then
            for u in GameInfo.Units() do
                if u ~= nil and u.PrereqTech ~= nil and u.Type ~= nil then
                    addUnlock(u.PrereqTech, "units", u.Type)
                end
            end
        end
        if GameInfo.Builds ~= nil then
            for bd in GameInfo.Builds() do
                if bd ~= nil and bd.PrereqTech ~= nil and bd.Type ~= nil then
                    addUnlock(bd.PrereqTech, "improvements", bd.Type)
                end
            end
        end
        if GameInfo.Resources ~= nil then
            for r in GameInfo.Resources() do
                if r ~= nil and r.TechReveal ~= nil and r.Type ~= nil then
                    addUnlock(r.TechReveal, "resources", r.Type)
                end
            end
        end
    end

    -- 3. 遍历全部科技节点
    local currentTechId = safeNumberMethod(pPlayer, "GetCurrentResearch", -1)
    local currentTechType = (currentTechId >= 0) and resolveRowType(GameInfo and GameInfo.Technologies, currentTechId) or nil
    local sciencePerTurn = safeNumberMethod(pPlayer, "GetScience", 0)

    local techs = {}
    local researchedCount = 0
    if GameInfo ~= nil and GameInfo.Technologies ~= nil then
        for tech in GameInfo.Technologies() do
            if tech ~= nil and isInteger(tech.ID) and type(tech.Type) == "string" then
                local hasTech = false
                if pTeamTechs ~= nil then
                    local okH, hRes = safeCallMethod(pTeamTechs, "HasTech", tech.ID)
                    hasTech = okH and hRes == true
                end
                local canRes = false
                if not hasTech then
                    local okC, cRes = safeCallMethod(pPlayer, "CanResearch", tech.ID)
                    canRes = okC and cRes == true
                end

                local status = "LOCKED"
                if hasTech then
                    status = "RESEARCHED"
                    researchedCount = researchedCount + 1
                elseif tech.ID == currentTechId then
                    status = "RESEARCHING"
                elseif canRes then
                    status = "AVAILABLE"
                end

                local cost = safeNumberMethod(pPlayer, "GetResearchCost", tech.Cost or 0, tech.ID)
                local progress = (pTeamTechs ~= nil) and safeNumberMethod(pTeamTechs, "GetResearchProgress", 0, tech.ID) or 0
                local turnsLeft = 0
                if not hasTech then
                    turnsLeft = safeNumberMethod(pPlayer, "GetResearchTurnsLeft", 0, tech.ID, true)
                end

                local unlocks = unlocksMap[tech.Type] or {
                    __is_object = true,
                    buildings = {},
                    units = {},
                    improvements = {},
                    resources = {},
                }

                table.insert(techs, {
                    __is_object = true,
                    tech_id = tech.ID,
                    tech_type = tech.Type,
                    name = safeLocale(tech.Description),
                    era = tech.Era or "",
                    cost = cost,
                    progress = progress,
                    turns_left = turnsLeft,
                    status = status,
                    grid_x = isInteger(tech.GridX) and tech.GridX or 0,
                    grid_y = isInteger(tech.GridY) and tech.GridY or 0,
                    prereqs = prereqMap[tech.Type] or {},
                    unlocks = unlocks,
                })
            end
        end
    end

    return {
        __is_object = true,
        current_research_id = currentTechId,
        current_research_type = currentTechType,
        science_per_turn = sciencePerTurn,
        researched_count = researchedCount,
        total_count = #techs,
        techs = techs,
    }
end

-- -----------------------------------------------------------------------------
-- 第 6 节：M4-P1 单单位理想路线只读采集接口（PreviewUnitPath）
-- -----------------------------------------------------------------------------

-- 单次批量路径预览允许的最大目标数量（对齐《M4-P1工作计划》契约）
local MAX_PATH_PREVIEW_TARGETS = 16

-- -----------------------------------------------------------------------------
-- 函数：validatePreviewTargets(rawTargets)
-- 做什么：校验并规范化 preview_unit_path 的 targets 数组（1~16 项、连续数组、整数坐标、
--         可选字符串 label）。
-- 为什么：在采集层与调度层执行双重入参防御，拦截稀疏表、越界数量或非法坐标，防止异常输入
--         污染回执或导致越界访问。
-- 输入：rawTargets（任意 Lua 值）。
-- 输出：(normalizedTargets, nil) 或 (nil, errMsg)。
-- -----------------------------------------------------------------------------
local function validatePreviewTargets(rawTargets)
    if type(rawTargets) ~= "table" then
        return nil, "Invalid or missing 'targets': expected non-empty array of 1..16 targets"
    end

    local count = #rawTargets
    if count < 1 or count > MAX_PATH_PREVIEW_TARGETS then
        return nil, "Invalid 'targets' length: expected 1..16 targets, got " .. tostring(count)
    end

    -- 检查是否存在非连续键或非整数索引，拒绝稀疏/字典畸形输入
    local totalKeys = 0
    for k, _ in pairs(rawTargets) do
        if not isInteger(k) or k < 1 or k > count then
            return nil, "Invalid 'targets': expected dense 1-based array"
        end
        totalKeys = totalKeys + 1
    end
    if totalKeys ~= count then
        return nil, "Invalid 'targets': array must not contain holes"
    end

    local normalized = {}
    for idx = 1, count do
        local item = rawTargets[idx]
        if type(item) ~= "table" then
            return nil, "Invalid targets[" .. tostring(idx) .. "]: expected object table"
        end
        if not isInteger(item.target_x) then
            return nil, "Invalid targets[" .. tostring(idx) .. "].target_x: expected finite integer"
        end
        if not isInteger(item.target_y) then
            return nil, "Invalid targets[" .. tostring(idx) .. "].target_y: expected finite integer"
        end
        if item.label ~= nil and type(item.label) ~= "string" then
            return nil, "Invalid targets[" .. tostring(idx) .. "].label: expected string or nil"
        end
        normalized[idx] = {
            target_x = item.target_x,
            target_y = item.target_y,
            label = item.label,
        }
    end

    return normalized, nil
end

-- -----------------------------------------------------------------------------
-- 函数：collectAdjacentPlots(originX, originY)
-- 做什么：收集指定坐标周围全部有效相邻地块（最多 6 格）。
-- 为什么：真实 BNW 优先经 Map.PlotDirection（原生支持 X 轴地图卷绕）；离线测试桩若未实现
--         PlotDirection，则安全回退为周围坐标扫描 + Map.PlotDistance == 1 过滤。
-- 输入：originX, originY（整数坐标）。
-- 输出：Plot 对象数组。
-- -----------------------------------------------------------------------------
local function collectAdjacentPlots(originX, originY)
    local plots = {}
    if Map == nil then
        return plots
    end

    if type(Map.PlotDirection) == "function" then
        local numDirs = (DirectionTypes ~= nil and isInteger(DirectionTypes.NUM_DIRECTION_TYPES))
            and DirectionTypes.NUM_DIRECTION_TYPES or 6
        local seen = {}
        for dir = 0, numDirs - 1 do
            local okD, pAdj = pcall(Map.PlotDirection, originX, originY, dir)
            if okD and pAdj ~= nil then
                local ax = pAdj:GetX()
                local ay = pAdj:GetY()
                local key = tostring(ax) .. ":" .. tostring(ay)
                if not seen[key] then
                    seen[key] = true
                    table.insert(plots, pAdj)
                end
            end
        end
        return plots
    end

    -- 兼容离线测试桩回退路径
    if type(Map.GetPlot) == "function" and type(Map.PlotDistance) == "function" then
        local mapW, mapH = 0, 0
        if type(Map.GetGridSize) == "function" then
            local okG, w, h = pcall(Map.GetGridSize)
            if okG then
                mapW = isInteger(w) and w or 0
                mapH = isInteger(h) and h or 0
            end
        end
        local wrapX = (type(Map.IsWrapX) == "function" and Map.IsWrapX() == true) or false
        local seen = {}
        for dy = -1, 1 do
            for dx = -1, 1 do
                if dx ~= 0 or dy ~= 0 then
                    local nx = originX + dx
                    local ny = originY + dy
                    if wrapX and mapW > 0 then
                        nx = ((nx % mapW) + mapW) % mapW
                    end
                    if (mapH <= 0 or (ny >= 0 and ny < mapH)) and (mapW <= 0 or (nx >= 0 and nx < mapW)) then
                        local pAdj = Map.GetPlot(nx, ny)
                        if pAdj ~= nil and Map.PlotDistance(originX, originY, nx, ny) == 1 then
                            local key = tostring(nx) .. ":" .. tostring(ny)
                            if not seen[key] then
                                seen[key] = true
                                table.insert(plots, pAdj)
                            end
                        end
                    end
                end
            end
        end
    end

    return plots
end

-- -----------------------------------------------------------------------------
-- 函数：collectUnitMovementProfile(pPlayer, pUnit, activePlayerID, activeTeam, pActiveTeam)
-- 做什么：采集单位的权威只读移动能力元数据与实时可见邻格的原生合法性信号。
-- 为什么：实机探针证实 BNW 无安全无头多回合寻路 API（GeneratePath="NYI"、Plot:MovementCost CTD、
--         GetPathEndTurnPlot 为陈旧缓存），故 M1 通过本函数输出完整只读移动能力画像供 M2 Python
--         规划器做玩家视野确定性推演。严禁调用 Plot:MovementCost / GeneratePath / GetPathEndTurnPlot。
-- 输入：玩家对象、存活单位对象、玩家 ID、队伍 ID、队伍对象。
-- 输出：UnitMovementProfile 表（带 __is_object = true）。
-- -----------------------------------------------------------------------------
local function collectUnitMovementProfile(pPlayer, pUnit, activePlayerID, activeTeam, pActiveTeam)
    local unitTypeId = pUnit:GetUnitType()
    local unitTypeStr = resolveUnitTypeStr(unitTypeId)
    local domainStr = "LAND"
    local dType = pUnit:GetDomainType()
    if DomainTypes ~= nil then
        if dType == DomainTypes.DOMAIN_AIR then
            domainStr = "AIR"
        elseif dType == DomainTypes.DOMAIN_SEA then
            domainStr = "SEA"
        end
    end

    local denom = getMoveDenominator()
    local rawMovesLeft = pUnit:MovesLeft() or 0
    local rawMaxMoves = pUnit:MaxMoves() or 0
    local selfIsCombat = (pUnit.IsCombatUnit ~= nil and pUnit:IsCombatUnit() == true) or false

    local okEmb, isEmbarked = safeCallMethod(pUnit, "IsEmbarked")
    local okFlat, flatMoveCost = safeCallMethod(pUnit, "FlatMovementCost")
    local okIgn, ignoreTerrainCost = safeCallMethod(pUnit, "IgnoreTerrainCost")
    local okImp, canMoveImpassable = safeCallMethod(pUnit, "CanMoveImpassable")
    local okAll, canMoveAllTerrain = safeCallMethod(pUnit, "CanMoveAllTerrain")

    -- 判定陆军登船能力与进洋能力（全部使用纯只读队伍/单位查询）
    local canEmbark = false
    if domainStr == "LAND" then
        local okTeamEmb, teamEmb = safeCallMethod(pActiveTeam, "IsAllowEmbarking")
        if okTeamEmb and teamEmb == true then
            canEmbark = true
        else
            local okUnitEmb, unitEmb = safeCallMethod(pUnit, "CanEmbark")
            canEmbark = (okUnitEmb and unitEmb == true) or false
        end
    end

    local canEnterOcean = false
    if domainStr == "SEA" then
        canEnterOcean = true
        local okHasOceanImp, hasOceanImp = false, false
        if GameInfo ~= nil and GameInfo.UnitPromotions ~= nil then
            local promoRow = GameInfo.UnitPromotions["PROMOTION_OCEAN_IMPASSABLE"]
            if promoRow ~= nil and isInteger(promoRow.ID) then
                okHasOceanImp, hasOceanImp = safeCallMethod(pUnit, "IsHasPromotion", promoRow.ID)
            end
        end
        if okHasOceanImp and hasOceanImp == true then
            canEnterOcean = false
        end
    elseif domainStr == "LAND" and canEmbark then
        local okOceanEmb, oceanEmb = safeCallMethod(pActiveTeam, "IsEmbarkAllWaterPassage")
        canEnterOcean = (okOceanEmb and oceanEmb == true) or false
    elseif domainStr == "AIR" then
        canEnterOcean = true
    end

    -- 采集单位已持有的全部晋升 Type（供 Python 规划器识别林地/山地/跨河/移动力等规则）
    local activePromotions = {}
    if GameInfo ~= nil and type(GameInfo.UnitPromotions) == "table" and type(pUnit.IsHasPromotion) == "function" then
        local okIter, iterFn = pcall(function() return GameInfo.UnitPromotions() end)
        if okIter and type(iterFn) == "function" then
            for promo in iterFn do
                if promo ~= nil and isInteger(promo.ID) and type(promo.Type) == "string" then
                    local okHas, hasPromo = safeCallMethod(pUnit, "IsHasPromotion", promo.ID)
                    if okHas and hasPromo == true then
                        table.insert(activePromotions, promo.Type)
                    end
                end
            end
        end
    end

    -- 仅对实时可见（IsVisible == true）的相邻格采集原生单步合法性，绝不对迷雾/黑雾格探测（Fog-Safe 红线）
    local originX = pUnit:GetX()
    local originY = pUnit:GetY()
    local pOriginPlot = (Map ~= nil and type(Map.GetPlot) == "function") and Map.GetPlot(originX, originY) or nil
    local adjacentLegality = {}
    local adjPlots = collectAdjacentPlots(originX, originY)
    for _, pAdj in ipairs(adjPlots) do
        local isVis = (activeTeam ~= nil and pAdj.IsVisible ~= nil and pAdj:IsVisible(activeTeam, false) == true) or false
        if isVis then
            local _, enemyDto = CAB_Collector.InspectPlotUnits(pAdj, activePlayerID)
            local canMoveThrough = CAB_Collector.CanUnitMoveThrough(pUnit, pAdj)
            local hasSameClassFriendly = CAB_Collector.HasSameClassFriendlyUnit(pAdj, activePlayerID, selfIsCombat)

            local canEmbarkOnto = false
            local canDisembarkOnto = false
            if pOriginPlot ~= nil then
                local okCE, ceRes = safeCallMethod(pUnit, "CanEmbarkOnto", pOriginPlot, pAdj)
                canEmbarkOnto = (okCE and ceRes == true) or false
                local okCD, cdRes = safeCallMethod(pUnit, "CanDisembarkOnto", pOriginPlot, pAdj)
                canDisembarkOnto = (okCD and cdRes == true) or false
            end

            table.insert(adjacentLegality, {
                __is_object = true,
                x = pAdj:GetX(),
                y = pAdj:GetY(),
                can_move_through = canMoveThrough,
                has_same_class_friendly = hasSameClassFriendly,
                has_visible_enemy = (enemyDto ~= nil),
                can_embark_onto = canEmbarkOnto,
                can_disembark_onto = canDisembarkOnto,
            })
        end
    end

    return {
        __is_object = true,
        unit_type = unitTypeStr,
        domain = domainStr,
        is_combat_unit = selfIsCombat,
        move_denominator = denom,
        raw_moves_left = rawMovesLeft,
        raw_max_moves = rawMaxMoves,
        is_embarked = (okEmb and isEmbarked == true) or false,
        can_embark = canEmbark,
        can_enter_ocean = canEnterOcean,
        flat_movement_cost = (okFlat and flatMoveCost == true) or false,
        ignore_terrain_cost = (okIgn and ignoreTerrainCost == true) or false,
        can_move_impassable = (okImp and canMoveImpassable == true) or false,
        can_move_all_terrain = (okAll and canMoveAllTerrain == true) or false,
        active_promotions = activePromotions,
        adjacent_step_legality = adjacentLegality,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：collectTargetKnownPlotSummary(pPlot, activeTeam, isVis)
-- 做什么：采集已探明目标格中严格符合迷雾红线的玩家已知地块属性。
-- 为什么：核查迷雾可变字段口径——REVEALED_FOG 下仅取引擎按队伍保存的 GetRevealedOwner /
--         GetRevealedRouteType（缺失不回退实时接口，按未知 nil 处理）；IsRoutePillaged() 无按队伍
--         查询版本，因此在迷雾下固定返回 nil，防止泄露隐藏敌军掠夺动向。
-- 输入：pPlot（已探明 Plot 对象）、activeTeam（队伍 ID）、isVis（boolean，是否实时可见）。
-- 输出：KnownPlotSummary 表（带 __is_object = true）。
-- -----------------------------------------------------------------------------
local function collectTargetKnownPlotSummary(pPlot, activeTeam, isVis)
    local isWater = (pPlot.IsWater ~= nil and pPlot:IsWater() == true) or false
    local isHills = (pPlot.IsHills ~= nil and pPlot:IsHills() == true) or false
    local okMtn, mtnRes = safeCallMethod(pPlot, "IsMountain")
    local isMountain = (okMtn and mtnRes == true) or false
    local isImpassable = nil
    if isVis then
        local okImp, impRes = safeCallMethod(pPlot, "IsImpassable")
        if okImp then
            isImpassable = (impRes == true)
        end
    end

    local ownerId = nil
    local routeType = nil
    local isRoutePillaged = nil

    if isVis then
        local okOwner, valOwner = safeCallMethod(pPlot, "GetOwner")
        if okOwner and isInteger(valOwner) then
            ownerId = valOwner
        end
        local okRoute, valRoute = safeCallMethod(pPlot, "GetRouteType")
        local routes = GameInfo and GameInfo.Routes
        if okRoute and isInteger(valRoute) and valRoute >= 0 and (type(routes) == "table" or type(routes) == "userdata") then
            routeType = resolveRowType(routes, valRoute)
        end
        if routeType ~= nil then
            local okPil, valPil = safeCallMethod(pPlot, "IsRoutePillaged")
            isRoutePillaged = (okPil and valPil == true) or false
        else
            isRoutePillaged = false
        end
    else
        -- REVEALED_FOG 严格迷雾口径：仅读 GetRevealed*，缺失按 nil（未知）处理，绝不回退实时接口
        if activeTeam ~= nil then
            ownerId, routeType = getPathRevealedOwnerAndRoute(pPlot, activeTeam)
        end
        -- Plot:IsRoutePillaged() 为实时全局接口，迷雾格固定留空（nil）表示未知
        isRoutePillaged = nil
    end

    return {
        __is_object = true,
        is_water = isWater,
        is_hills = isHills,
        is_mountain = isMountain,
        is_impassable = isImpassable,
        owner_id = ownerId,
        route_type = routeType,
        is_route_pillaged = isRoutePillaged,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：buildSingleTargetPreview(originX, originY, rawMovesLeft, activeTeam, targetSpec)
-- 做什么：为单个目标坐标构造符合 M4-P1 契约的原生回执项与逐字段 sources 标注。
-- 为什么：严格对齐会话 1 实机探针锁定结论——仅输出实机证实安全的原生字段（黑雾/越界/原地/
--         零移动力 turn1_end），其余多回合路线与 ETA 字段留空标 UNKNOWN 交由 M2 Python 规划器补齐。
-- 输入：起点坐标、单位原始剩余移动力、队伍 ID、单目标规格 { target_x, target_y, label }。
-- 输出：SingleTargetPathPreview 表（带 __is_object = true）。
-- -----------------------------------------------------------------------------
local function buildSingleTargetPreview(originX, originY, rawMovesLeft, activeTeam, targetSpec)
    local tx = targetSpec.target_x
    local ty = targetSpec.target_y
    local label = targetSpec.label

    local pPlot = (Map ~= nil and type(Map.GetPlot) == "function") and Map.GetPlot(tx, ty) or nil

    -- 分支 1：越界目标格
    if pPlot == nil then
        return {
            __is_object = true,
            target_x = tx,
            target_y = ty,
            label = label,
            destination_visibility = "UNEXPLORED",
            reachability = "UNREACHABLE",
            next_step = nil,
            turn1_end = nil,
            estimated_turns = nil,
            waypoints = {},
            blocked_reason = "TARGET_OUT_OF_BOUNDS",
            sources = {
                __is_object = true,
                reachability = "NATIVE",
                next_step = "UNKNOWN",
                turn1_end = "UNKNOWN",
                estimated_turns = "UNKNOWN",
                waypoints = "UNKNOWN",
            },
        }
    end

    -- 分支 2：未探索黑雾格（零地形/单位/道路读取，直接返回 UNKNOWN）
    local isRev = (activeTeam ~= nil and pPlot.IsRevealed ~= nil and pPlot:IsRevealed(activeTeam, false) == true) or false
    if not isRev then
        return {
            __is_object = true,
            target_x = tx,
            target_y = ty,
            label = label,
            destination_visibility = "UNEXPLORED",
            reachability = "UNKNOWN",
            next_step = nil,
            turn1_end = nil,
            estimated_turns = nil,
            waypoints = {},
            blocked_reason = "TARGET_UNEXPLORED",
            sources = {
                __is_object = true,
                reachability = "NATIVE",
                next_step = "UNKNOWN",
                turn1_end = "UNKNOWN",
                estimated_turns = "UNKNOWN",
                waypoints = "UNKNOWN",
            },
        }
    end

    local isVis = (activeTeam ~= nil and pPlot.IsVisible ~= nil and pPlot:IsVisible(activeTeam, false) == true) or false
    local destVisibility = isVis and "VISIBLE" or "REVEALED_FOG"
    local knownPlot = collectTargetKnownPlotSummary(pPlot, activeTeam, isVis)

    -- 分支 3：原地同格目标（契约约定已在目标格 ETA=0，next_step=null，turn1_end=起点）
    if tx == originX and ty == originY then
        return {
            __is_object = true,
            target_x = tx,
            target_y = ty,
            label = label,
            destination_visibility = destVisibility,
            reachability = "REACHABLE",
            next_step = nil,
            turn1_end = {
                __is_object = true,
                x = originX,
                y = originY,
            },
            estimated_turns = 0,
            waypoints = {},
            blocked_reason = nil,
            target_known = knownPlot,
            sources = {
                __is_object = true,
                reachability = "NATIVE",
                next_step = "NATIVE",
                turn1_end = "NATIVE",
                estimated_turns = "NATIVE",
                waypoints = "NATIVE",
            },
        }
    end

    -- 分支 4：非原地已探明目标（纯 Lua 无安全无头多回合寻路，仅当 moves_left==0 时原生确定 turn1_end=起点）
    local turn1End = nil
    local turn1EndSource = "UNKNOWN"
    if rawMovesLeft <= 0 then
        turn1End = {
            __is_object = true,
            x = originX,
            y = originY,
        }
        turn1EndSource = "NATIVE"
    end

    return {
        __is_object = true,
        target_x = tx,
        target_y = ty,
        label = label,
        destination_visibility = destVisibility,
        reachability = "UNKNOWN",
        next_step = nil,
        turn1_end = turn1End,
        estimated_turns = nil,
        waypoints = {},
        blocked_reason = "NATIVE_PATHFINDER_UNAVAILABLE",
        target_known = knownPlot,
        sources = {
            __is_object = true,
            reachability = "UNKNOWN",
            next_step = "UNKNOWN",
            turn1_end = turn1EndSource,
            estimated_turns = "UNKNOWN",
            waypoints = "UNKNOWN",
        },
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.PreviewUnitPath(activePlayerID, params)
-- 做什么：M4-P1 第 58 项只读 IPC 采集入口，校验玩家、单位归属与存活态及 1~16 个目标参数，
--         回传单位权威移动能力元数据（unit_movement_profile）与逐目标原生安全预览结果。
-- 为什么：严格遵守会话 1 BNW 实机探针红线（严禁调用 Plot:MovementCost / Unit:GeneratePath /
--         Unit:GetPathEndTurnPlot）及战争迷雾防泄露红线，为 M2 path_planner.py 提供权威单位
--         移动能力与已证实原生字段。
-- 输入：
--   activePlayerID (int) - 当前活动玩家 ID
--   params (table)       - { unit_id: int, targets: list[{target_x, target_y, label?}], ignore_friendly_blocking?: bool }
-- 输出：UnitPathPreviewNativeDTO（带 __is_object = true）；非法入参返回 makeErrorDto(errMsg)。
-- -----------------------------------------------------------------------------
function CAB_Collector.PreviewUnitPath(activePlayerID, params)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end
    if Map == nil then
        return makeErrorDto("Map global is unavailable")
    end
    if type(params) ~= "table" then
        return makeErrorDto("Invalid params: expected object table")
    end

    local unitId = params.unit_id
    if not isInteger(unitId) then
        return makeErrorDto("Invalid or missing 'unit_id': expected finite integer")
    end

    if params.ignore_friendly_blocking ~= nil and type(params.ignore_friendly_blocking) ~= "boolean" then
        return makeErrorDto("Invalid 'ignore_friendly_blocking': expected boolean")
    end
    local ignoreFriendlyBlocking = (params.ignore_friendly_blocking ~= false)

    local targets, targetErr = validatePreviewTargets(params.targets)
    if targets == nil then
        return makeErrorDto(targetErr)
    end

    local pUnit = pPlayer:GetUnitByID(unitId)
    if not isUnitAlive(pUnit) then
        return makeErrorDto("Unit not found or not alive: " .. tostring(unitId))
    end
    if pUnit:GetOwner() ~= activePlayerID then
        return makeErrorDto("Unit does not belong to active player: " .. tostring(unitId))
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil

    local originX = pUnit:GetX()
    local originY = pUnit:GetY()
    local denom = getMoveDenominator()
    local rawMovesLeft = pUnit:MovesLeft() or 0
    local rawMaxMoves = pUnit:MaxMoves() or 0

    local movementProfile = collectUnitMovementProfile(pPlayer, pUnit, activePlayerID, activeTeam, pActiveTeam)

    local results = {}
    for idx = 1, #targets do
        results[idx] = buildSingleTargetPreview(originX, originY, rawMovesLeft, activeTeam, targets[idx])
    end

    return {
        __is_object = true,
        unit_id = pUnit:GetID(),
        origin_x = originX,
        origin_y = originY,
        moves_left = trunc2(rawMovesLeft / denom),
        max_moves = trunc2(rawMaxMoves / denom),
        ignore_friendly_blocking = ignoreFriendlyBlocking,
        unit_movement_profile = movementProfile,
        results = results,
    }
end


