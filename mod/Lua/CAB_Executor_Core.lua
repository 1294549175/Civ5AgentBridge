-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_Core.lua
-- 职责：CAB_TaskExecutor 任务执行层核心底座（横向拆分域 1/6）。
--       承载全部跨领域写护栏、选区恢复、宣战前置校验、通用异步结算辅助、
--       可扩展异步结算处理器注册表（s_SettlementHandlers）、Initialize（含
--       AdvisorModal 新手顾问攻击弹窗屏蔽）、IsSettlementBusy、
--       FinalizeActionSettlement 与 ExecuteEndTurn。
-- 依赖：由门面 CAB_TaskExecutor.lua 装配调用，通过临时内部交接表
--       __CAB_Executor_Internal 向同层 5 个领域执行子文件共享核心句柄。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_Core.lua must be loaded via CAB_TaskExecutor.lua facade")
end

local s_Initialized = false

-- -----------------------------------------------------------------------------
-- 第 1 节：内部基础工具与安全守卫（全部声明为 local，严禁污染 _G）
-- -----------------------------------------------------------------------------

-- Initialize 依赖校验清单：CAB_Config 核心键与 CAB_Collector 全部 14 项公开函数
local REQUIRED_CONFIG_KEYS = {
    "DEFAULT_UNIT_SETTLE_SEC",
    "PLOT_BUY_SETTLE_SEC",
    "MAX_SETTLE_TIMEOUT_SEC",
    "DELTA_REVEAL_SCAN_RADIUS",
    "MAX_SCAN_RADIUS",
    "ENABLE_DEBUG_LOG",
}

local REQUIRED_COLLECTOR_FUNCS = {
    "SerializeUnitSummary",
    "SerializeEnemyUnit",
    "SerializeCitySummary",
    "InspectPlotUnits",
    "CanUnitMoveThrough",
    "HasSameClassFriendlyUnit",
    "FindGameActionIndex",
    "GetEmpireEconomy",
    "GetVisibilitySummary",
    "CaptureRevealedPlotsSet",
    "GetEndTurnStatus",
    "BuildTurnOverview",
    "BuildUnitContextAndCandidates",
    "GetCityDetail",
    "GetResearchOptions",
    "GetPolicyOptions",
    "GetUnitPromotions",
}

-- -----------------------------------------------------------------------------
-- 函数：debugLog(msg)
-- 做什么：按 CAB_Config.ENABLE_DEBUG_LOG 开关输出带模块前缀的调试日志。
-- 为什么：避免生产关闭日志时产生多余输出，且在 CAB_Config 缺失时不抛出运行时错误。
-- 输入：msg（日志文本）。
-- 输出：nil。
-- -----------------------------------------------------------------------------
local function debugLog(msg)
    if type(CAB_Config) == "table" and CAB_Config.ENABLE_DEBUG_LOG == true then
        print("[CAB_Executor] " .. tostring(msg))
    end
end

-- -----------------------------------------------------------------------------
-- 函数：isInteger(v)
-- 做什么：判断给定值是否为有限整数。
-- 为什么：对外部传入的 playerID / unitID / cityID / 坐标做严格类型守卫，避免引擎崩溃。
-- 输入：v（任意 Lua 值）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isInteger(v)
    return type(v) == "number"
        and v == v
        and v ~= math.huge
        and v ~= -math.huge
        and v == math.floor(v)
end

-- -----------------------------------------------------------------------------
-- 函数：isUnitAlive(pUnit)
-- 做什么：判定单位对象是否有效存活（非 nil、非 IsDead 且非 IsDelayedDeath）。
-- 为什么：遵循 E-06，过滤已阵亡或处于延迟死亡态的幽灵单位引用。
-- 输入：pUnit（Civ5 Unit 对象或 nil）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isUnitAlive(pUnit)
    if pUnit == nil then
        return false
    end
    if pUnit.IsDead ~= nil and pUnit:IsDead() == true then
        return false
    end
    if pUnit.IsDelayedDeath ~= nil and pUnit:IsDelayedDeath() == true then
        return false
    end
    return true
end

-- -----------------------------------------------------------------------------
-- 函数：validateActivePlayerWriteGate(activePlayerID)
-- 做什么：执行写操作前统一门控校验（合法玩家 ID、玩家存活、处于活动回合、消息队列非忙）。
-- 为什么：严格落实红线 E-01（非活动回合零写入），防止在 AI 回合或消息队列拥塞时发包。
-- 输入：activePlayerID（预期当前人类玩家整数 ID）。
-- 输出：(ok: boolean, errMsg: string | nil, pPlayer: Player | nil,
--        activeTeam: number | nil, pActiveTeam: Team | nil)。
-- -----------------------------------------------------------------------------
local function validateActivePlayerWriteGate(activePlayerID)
    if not isInteger(activePlayerID) or activePlayerID < 0 then
        return false, "Invalid activePlayerID", nil, nil, nil
    end
    if Players == nil then
        return false, "Players global table is unavailable", nil, nil, nil
    end
    local pPlayer = Players[activePlayerID]
    if pPlayer == nil or pPlayer:IsAlive() ~= true then
        return false, "Active player does not exist or is not alive", nil, nil, nil
    end
    if pPlayer.IsTurnActive == nil or pPlayer:IsTurnActive() ~= true then
        return false, "Player turn is not active", nil, nil, nil
    end
    if Game ~= nil and Game.IsProcessingMessages ~= nil and Game.IsProcessingMessages() == true then
        return false, "Game is currently processing messages", nil, nil, nil
    end
    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil) and Teams[activeTeam] or nil
    if pActiveTeam == nil then
        return false, "Active player team is unavailable", nil, nil, nil
    end
    return true, nil, pPlayer, activeTeam, pActiveTeam
end

-- -----------------------------------------------------------------------------
-- 函数：withTempUnitSelection(pUnit, fn)
-- 做什么：在 pcall 保护下临时选中目标单位执行探测或只读校验，退出前无条件恢复原 UI 选区。
-- 为什么：落实红线 E-02（前置校验失败零副作用）与 E-06（不调用 UI.SetInterfaceMode）。
-- 输入：pUnit（待临时选中的存活单位）、fn（待执行闭包函数）。
-- 输出：(ok: boolean, ...fn 的返回值或错误信息)。
-- -----------------------------------------------------------------------------
local function withTempUnitSelection(pUnit, fn)
    local prevUnit = nil
    if UI ~= nil and UI.GetHeadSelectedUnit ~= nil then
        prevUnit = UI.GetHeadSelectedUnit()
    end

    local function restoreSelection()
        if UI == nil then
            return
        end
        if isUnitAlive(prevUnit) then
            if UI.SelectUnit ~= nil then
                pcall(UI.SelectUnit, prevUnit)
            end
        else
            if UI.ClearSelectionList ~= nil then
                pcall(UI.ClearSelectionList)
            end
        end
    end

    if UI ~= nil and UI.SelectUnit ~= nil then
        UI.SelectUnit(pUnit)
    end
    local results = { pcall(fn) }
    restoreSelection()
    return unpack(results)
end

-- -----------------------------------------------------------------------------
-- 函数：checkHostileOrWarPrecondition(activePlayerID, pActiveTeam, targetOwnerID, allowDeclareWar)
-- 做什么：校验目标归属势力是否处于可攻击的交战态；若为非交战中立势力，按 allowDeclareWar
--         与 pActiveTeam:CanDeclareWar(targetTeam) 决定拦截或生成待提交宣战计划（零写入）。
-- 为什么：拆分为“零写入前置检查 + 发包前显式提交”两步，同时满足 E-02（校验失败零副作用）
--         与 E-04 / D-03（默认防误宣战、allowDeclareWar=true 时无弹窗显式宣战、和约期拦截）。
-- 输入：activePlayerID（己方玩家 ID）、pActiveTeam（己方 Team 对象）、
--       targetOwnerID（目标归属玩家 ID）、allowDeclareWar（boolean | nil）。
-- 输出：(ok: boolean, errMsg: string | nil, warPlan: table | nil)。
--       warPlan 若非 nil 则为 { needDeclare = true, targetOwnerID = int, targetTeam = int }。
-- -----------------------------------------------------------------------------
local function checkHostileOrWarPrecondition(activePlayerID, pActiveTeam, targetOwnerID, allowDeclareWar)
    if not isInteger(targetOwnerID) or targetOwnerID < 0 then
        return false, "Invalid target owner ID", nil
    end
    if targetOwnerID == activePlayerID then
        return false, "Cannot attack own unit or city", nil
    end
    local pTargetPlayer = Players and Players[targetOwnerID] or nil
    if pTargetPlayer == nil or pTargetPlayer:IsAlive() ~= true then
        return false, "Target owner does not exist or is not alive", nil
    end
    -- 蛮族天然处于敌对交战态，无需宣战
    if pTargetPlayer.IsBarbarian ~= nil and pTargetPlayer:IsBarbarian() == true then
        return true, nil, nil
    end

    local activeTeam = Players[activePlayerID]:GetTeam()
    local targetTeam = pTargetPlayer:GetTeam()
    if targetTeam == activeTeam then
        return false, "Cannot attack allied team unit or city", nil
    end
    if pActiveTeam:IsAtWar(targetTeam) == true then
        return true, nil, nil
    end

    -- 非交战中立势力：默认拦截，仅 allowDeclareWar == true 且 CanDeclareWar 通过才放行
    if allowDeclareWar ~= true then
        return false, "Target belongs to neutral player (allowDeclareWar is false)", nil
    end
    if pActiveTeam.CanDeclareWar == nil or pActiveTeam:CanDeclareWar(targetTeam) ~= true then
        return false, "Cannot declare war on target team (e.g. active peace treaty)", nil
    end
    return true, nil, {
        needDeclare = true,
        targetOwnerID = targetOwnerID,
        targetTeam = targetTeam,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：commitDeclareWarIfNeeded(pActiveTeam, warPlan)
-- 做什么：在全部前置校验通过、即将下发攻击指令前，按 warPlan 显式执行 DeclareWar。
-- 为什么：规避 Civ5 引擎在直接攻击中立单位时弹出模态“是否宣战”确认框卡死自动化流程（D-03）。
-- 输入：pActiveTeam（己方 Team 对象）、warPlan（checkHostileOrWarPrecondition 返回值）。
-- 输出：(warDeclared: boolean, declaredInfo: table | nil)。
-- -----------------------------------------------------------------------------
local function commitDeclareWarIfNeeded(pActiveTeam, warPlan)
    if warPlan == nil or warPlan.needDeclare ~= true then
        return false, nil
    end
    pActiveTeam:DeclareWar(warPlan.targetTeam)
    debugLog(
        "Explicitly declared war on player=" .. tostring(warPlan.targetOwnerID)
            .. " team=" .. tostring(warPlan.targetTeam)
    )
    return true, {
        target_owner_id = warPlan.targetOwnerID,
        target_team_id = warPlan.targetTeam,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：getCityAttackRange() / getMaxCityHp(pCity) / getDeltaRevealParams()
-- 做什么：实时读取 GameDefines 与 CAB_Config 结算/射程参数，不做模块顶层缓存。
-- 为什么：严格落实红线 E-06（原生 BNW + IGE 零跨调用缓存），兼容动态配置变更。
-- 输入：可选 pCity（城市对象）。
-- 输出：对应正整数或数值配置。
-- -----------------------------------------------------------------------------
local function getCityAttackRange()
    local r = GameDefines and GameDefines.CITY_ATTACK_RANGE
    if type(r) == "number" and r >= 1 then
        return math.floor(r)
    end
    return 2
end

local function getMaxCityHp(pCity)
    if pCity ~= nil and pCity.GetMaxHitPoints ~= nil then
        local ok, hp = pcall(function() return pCity:GetMaxHitPoints() end)
        if ok and type(hp) == "number" and hp > 0 then
            return hp
        end
    end
    local cfg = GameDefines and GameDefines.MAX_CITY_HIT_POINTS
    if type(cfg) == "number" and cfg > 0 then
        return cfg
    end
    return 200
end

local function getDeltaRevealParams()
    local r = (type(CAB_Config) == "table" and tonumber(CAB_Config.DELTA_REVEAL_SCAN_RADIUS)) or 5
    local maxR = (type(CAB_Config) == "table" and tonumber(CAB_Config.MAX_SCAN_RADIUS)) or 8
    r = math.max(0, math.min(math.floor(r), math.floor(maxR)))
    local rBefore = math.min(r + 1, math.floor(maxR))
    return r, rBefore
end

-- -----------------------------------------------------------------------------
-- 函数：captureDualCenterRevealedSet(activePlayerID, beforeX, beforeY, targetX, targetY)
-- 做什么：按决策 D-04 采集双圆心联合已探索地块集合：
--         CaptureRevealedPlotsSet(id, beforeX, beforeY, min(r+1, MAX_SCAN_RADIUS))
--         ∪ CaptureRevealedPlotsSet(id, targetX, targetY, r)。
-- 为什么：彻底消除单位移动 1 格后，圆周前沿原本已探索格进入新圆心范围造成的揭盲假阳性。
-- 输入：activePlayerID、移动前坐标 (beforeX, beforeY)、目标坐标 (targetX, targetY)。
-- 输出：(revealedBefore: table, scanRadius: number)。
-- -----------------------------------------------------------------------------
local function captureDualCenterRevealedSet(activePlayerID, beforeX, beforeY, targetX, targetY)
    local r, rBefore = getDeltaRevealParams()
    local unionSet = CAB_Collector.CaptureRevealedPlotsSet(activePlayerID, beforeX, beforeY, rBefore)
    if targetX ~= beforeX or targetY ~= beforeY then
        local targetSet = CAB_Collector.CaptureRevealedPlotsSet(activePlayerID, targetX, targetY, r)
        for k, v in pairs(targetSet) do
            if v then
                unionSet[k] = true
            end
        end
    end
    return unionSet, r
end

-- -----------------------------------------------------------------------------
-- 函数：captureTargetCitySnapshot(pPlot, activePlayerID, activeTeam)
-- 做什么：当已探索目标格存在非己方城市时，采集战前城市快照供 WP3 结算比对。
-- 为什么：遵循 D-04 为攻城与城市炮击提供 target_city_after 基线，同时严守 E-05 不窥探黑雾。
-- 输入：pPlot（目标地块）、activePlayerID（当前玩家 ID）、activeTeam（当前队伍 ID）。
-- 输出：战前城市快照表或 nil。
-- -----------------------------------------------------------------------------
local function captureTargetCitySnapshot(pPlot, activePlayerID, activeTeam)
    if pPlot == nil or pPlot:IsRevealed(activeTeam, false) ~= true then
        return nil
    end
    local pPlotCity = pPlot:GetPlotCity()
    if pPlotCity == nil then
        return nil
    end
    local cOwner = pPlotCity:GetOwner()
    if cOwner == activePlayerID then
        return nil
    end
    local maxHp = getMaxCityHp(pPlotCity)
    local dmg = pPlotCity:GetDamage() or 0
    return {
        city_id = tostring(cOwner) .. ":" .. tostring(pPlotCity:GetID()),
        raw_city_id = pPlotCity:GetID(),
        owner_id = cOwner,
        name = pPlotCity:GetName() or "",
        x = pPlotCity:GetX(),
        y = pPlotCity:GetY(),
        hp = math.max(0, maxHp - dmg),
        max_hp = maxHp,
    }
end

-- 支持的 8 种单位战术动作白名单
local VALID_UNIT_ACTIONS = {
    MOVE_STEP = true,
    MELEE_ATTACK = true,
    RANGE_ATTACK = true,
    AIR_STRIKE = true,
    SETUP_FOR_RANGED = true,
    FORTIFY = true,
    HEAL = true,
    SKIP_TURN = true,
}

local IN_PLACE_UNIT_ACTIONS = {
    SETUP_FOR_RANGED = true,
    FORTIFY = true,
    HEAL = true,
    SKIP_TURN = true,
}

-- 保留对基础守卫的局部引用（WP2~WP4 各公开接口直接复用）
local _INTERNAL_GUARDS = {
    debugLog = debugLog,
    isInteger = isInteger,
    isUnitAlive = isUnitAlive,
    validateActivePlayerWriteGate = validateActivePlayerWriteGate,
    withTempUnitSelection = withTempUnitSelection,
    checkHostileOrWarPrecondition = checkHostileOrWarPrecondition,
    commitDeclareWarIfNeeded = commitDeclareWarIfNeeded,
}


-- 异步结算处理器注册表：按 settlementKind (string) 映射到 { isBusy, finalize }
local s_SettlementHandlers = {}

-- -----------------------------------------------------------------------------
-- 函数：suppressAdvisorCombatInterrupts()
-- 做什么：在模块初始化时安全关闭原生新手顾问的攻城/弱打强二次确认中断开关。
-- 为什么：WP-0 实机验证（AdvisorModal.lua:83-102）证实，开启新手顾问时近战攻城或
--         弱打强会被 BUTTONPOPUP_ADVISOR_MODAL 静默拦截；经 pcall 判空调用可同时
--         兼容原生 BNW 实机与离线测试桩环境。
-- 输入：无。
-- 输出：无。
-- -----------------------------------------------------------------------------
local function suppressAdvisorCombatInterrupts()
    if Game == nil then
        return
    end
    if type(Game.SetAdvisorCityAttackInterrupt) == "function" then
        pcall(Game.SetAdvisorCityAttackInterrupt, false)
    end
    if type(Game.SetAdvisorBadAttackInterrupt) == "function" then
        pcall(Game.SetAdvisorBadAttackInterrupt, false)
    end
end

-- -----------------------------------------------------------------------------
-- 函数：markCombatWarned()
-- 做什么：在执行近战移动/攻城发包前兜底调用 Game.SetCombatWarned(true)。
-- 为什么：与 suppressAdvisorCombatInterrupts 形成双保险，确保单步近战攻城或弱打强
--         不会被原生 AdvisorModal 二次确认弹窗打断。
-- 输入：无。
-- 输出：无。
-- -----------------------------------------------------------------------------
local function markCombatWarned()
    if Game ~= nil and type(Game.SetCombatWarned) == "function" then
        pcall(Game.SetCombatWarned, true)
    end
end

-- -----------------------------------------------------------------------------
-- 函数：registerSettlementHandler(kind, handlerSpec)
-- 做什么：向 s_SettlementHandlers 注册指定 settlementKind 的异步结算回调对。
-- 为什么：将 V1 的长 if/elseif 链升级为可扩展派发表，各领域子文件加载时自注册
--         isBusy(pPlayer, baselineContext) 与 finalize(pPlayer, baselineContext, waitMs, timedOut)，
--         后续工作包扩展新异步写动作时无需修改 Core 文件。
-- 输入：
--   kind (string)        - 非空结算类别标识符（如 "UNIT_ACTION"）
--   handlerSpec (table)  - 必须包含 isBusy (function) 与 finalize (function)
-- 输出：boolean（注册是否成功）。
-- -----------------------------------------------------------------------------
local function registerSettlementHandler(kind, handlerSpec)
    if type(kind) ~= "string" or kind == "" then
        error("RegisterSettlementHandler: kind must be a non-empty string")
    end
    if type(handlerSpec) ~= "table"
        or type(handlerSpec.isBusy) ~= "function"
        or type(handlerSpec.finalize) ~= "function"
    then
        error("RegisterSettlementHandler: handlerSpec for " .. kind .. " must provide isBusy and finalize functions")
    end
    if s_SettlementHandlers[kind] ~= nil then
        debugLog("RegisterSettlementHandler: overwriting existing handler for " .. kind)
    end
    s_SettlementHandlers[kind] = {
        isBusy = handlerSpec.isBusy,
        finalize = handlerSpec.finalize,
    }
    return true
end

-- -----------------------------------------------------------------------------
-- 第 2 节：公开接口 E1 — CAB_Executor.Initialize
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.Initialize()
-- 做什么：校验 CAB_Config 与 CAB_Collector 全部依赖项已加载就绪，关闭新手顾问
--         攻城/弱打强中断弹窗，并置位初始化标记。
-- 为什么：确保调度层在运行期调用任何执行接口前可明确感知依赖完整性；同时根治
--         AdvisorModal 静默拦截近战攻击的问题，且严守原生 BNW 零侵入基线。
-- 输入：无。
-- 输出：boolean（依赖全部完备返回 true，任一缺失返回 false）。
-- -----------------------------------------------------------------------------
function CAB_Executor.Initialize()
    s_Initialized = false

    if type(CAB_Config) ~= "table" then
        debugLog("Initialize failed: CAB_Config is not loaded")
        return false
    end
    for _, key in ipairs(REQUIRED_CONFIG_KEYS) do
        if CAB_Config[key] == nil then
            debugLog("Initialize failed: CAB_Config." .. tostring(key) .. " is missing")
            return false
        end
    end

    if type(CAB_Collector) ~= "table" then
        debugLog("Initialize failed: CAB_Collector is not loaded")
        return false
    end
    for _, fnName in ipairs(REQUIRED_COLLECTOR_FUNCS) do
        if type(CAB_Collector[fnName]) ~= "function" then
            debugLog("Initialize failed: CAB_Collector." .. tostring(fnName) .. " is missing")
            return false
        end
    end

    if _INTERNAL_GUARDS == nil then
        return false
    end

    suppressAdvisorCombatInterrupts()

    s_Initialized = true
    debugLog("Initialized successfully (native BNW v1.0.3.279 modular baseline)")
    return s_Initialized
end

-- -----------------------------------------------------------------------------
-- 第 3 节：跨领域通用结算辅助与可扩展结算注册表派发（E8 / E9）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：safeCallBool(obj, methodName)
-- 做什么：经 pcall 安全调用引擎对象的无参布尔方法（如 IsBusy / IsFighting）。
-- 为什么：避免在部分对象缺省方法或边缘状态下抛出未捕获 Lua 运行时错误。
-- 输入：obj（引擎对象或 nil）、methodName（方法名字符串）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function safeCallBool(obj, methodName)
    if obj == nil or obj[methodName] == nil then
        return false
    end
    local ok, res = pcall(function() return obj[methodName](obj) end)
    return ok and res == true
end

-- -----------------------------------------------------------------------------
-- 函数：normalizeWaitMs(settleWaitMs)
-- 做什么：将外部传入的结算等待毫秒数规范化为有限数值，非法值回退为 0。
-- 为什么：确保序列化 DTO 中 settle_wait_ms 始终为合法 JSON 数值，零异常。
-- 输入：settleWaitMs（number | nil）。
-- 输出：number。
-- -----------------------------------------------------------------------------
local function normalizeWaitMs(settleWaitMs)
    if type(settleWaitMs) == "number" and settleWaitMs == settleWaitMs then
        return settleWaitMs
    end
    return 0
end

-- -----------------------------------------------------------------------------
-- 函数：resolvePlotFromCoords(x, y)
-- 做什么：校验整数坐标并通过 Map.GetPlot 安全获取地块对象。
-- 为什么：避免非法或越界坐标传入 Map.GetPlot 触发异常。
-- 输入：x, y（坐标）。
-- 输出：Plot 对象或 nil。
-- -----------------------------------------------------------------------------
local function resolvePlotFromCoords(x, y)
    if Map == nil or Map.GetPlot == nil then
        return nil
    end
    if not isInteger(x) or not isInteger(y) then
        return nil
    end
    return Map.GetPlot(x, y)
end

-- -----------------------------------------------------------------------------
-- 函数：resolveBuyPlotCoords(baselineContext)
-- 做什么：提取 BUY_PLOT 基线中的目标地块坐标，兼容 targetX/targetY 与 plotX/plotY。
-- 为什么：保持与 UNIT_ACTION / CITY_ATTACK 一致的字段规范，同时兼容 WP4 扩展调用。
-- 输入：baselineContext（表）。

--         精确统计本步动作真正新揭开的迷雾地块数。
-- 为什么：严格落实 D-04（双圆心联合基线消除移动 1 格前沿已探索格假阳性），并与采集层
--         保持同一六边形半径口径。
-- 输入：activePlayerID、动作后采样中心 (centerX, centerY)、scanRadius、revealedBefore。
-- 输出：integer（>= 0）。
-- -----------------------------------------------------------------------------
local function countNewlyRevealedTiles(activePlayerID, centerX, centerY, scanRadius, revealedBefore)
    if not isInteger(centerX) or not isInteger(centerY) then
        return 0
    end
    local r = scanRadius
    if not isInteger(r) or r < 0 then
        r = getDeltaRevealParams()
    end
    local revealedAfter = CAB_Collector.CaptureRevealedPlotsSet(activePlayerID, centerX, centerY, r)
    local beforeSet = (type(revealedBefore) == "table") and revealedBefore or {}
    local count = 0
    for key, isRev in pairs(revealedAfter) do
        if isRev and not beforeSet[key] then
            count = count + 1
        end
    end
    return count
end

-- -----------------------------------------------------------------------------
-- 函数：buildTargetEnemyAfter(prevEnemy, currentEnemyMap)
-- 做什么：根据动作前受击敌军快照与动作后全局可见敌军映射，生成 target_enemy_after DTO。
-- 为什么：严格遵循《03》§2.3 与战争迷雾红线（仅依据可见映射判定存活残血或击杀，绝不
--         直接读取迷雾下隐匿敌军对象，并浅拷贝避免污染可见敌军原表）。
-- 输入：prevEnemy（战前敌军快照或 nil）、currentEnemyMap（战后可见敌军映射表）。
-- 输出：table（带 __is_object = true 与 enemy_killed）或 nil。
-- -----------------------------------------------------------------------------
local function buildTargetEnemyAfter(prevEnemy, currentEnemyMap)
    if type(prevEnemy) ~= "table" then
        return nil
    end
    local liveEnemy = (type(currentEnemyMap) == "table") and currentEnemyMap[prevEnemy.enemy_id] or nil
    if liveEnemy ~= nil then
        local copy = {}
        for k, v in pairs(liveEnemy) do
            copy[k] = v
        end
        copy.__is_object = true
        copy.enemy_killed = false
        return copy
    end
    return {
        __is_object = true,
        enemy_id = prevEnemy.enemy_id,
        owner_id = prevEnemy.owner_id,
        owner_name = prevEnemy.owner_name,
        is_barbarian = prevEnemy.is_barbarian,
        unit_type = prevEnemy.unit_type,
        x = prevEnemy.x,
        y = prevEnemy.y,
        hp = 0,
        combat_str = prevEnemy.combat_str,
        ranged_str = prevEnemy.ranged_str,
        enemy_killed = true,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：buildTargetCityAfter(prevCity, activePlayerID)
-- 做什么：根据战前已探索目标敌城快照，核验动作后该地块城市状态（残血 / 占领 / 毁城）。
-- 为什么：落实决策 D-04（攻城或城市炮击敌城时补充 target_city_after 精准反馈）。
-- 输入：prevCity（战前目标城市快照或 nil）、activePlayerID（己方玩家 ID）。
-- 输出：table（带 __is_object = true 及 captured / destroyed）或 nil。
-- -----------------------------------------------------------------------------
local function buildTargetCityAfter(prevCity, activePlayerID)
    if type(prevCity) ~= "table" then
        return nil
    end
    local pPlot = resolvePlotFromCoords(prevCity.x, prevCity.y)
    local pCityNow = (pPlot ~= nil) and pPlot:GetPlotCity() or nil
    if pCityNow == nil then
        return {
            __is_object = true,
            city_id = prevCity.city_id,
            owner_id = prevCity.owner_id,
            name = prevCity.name or "",
            x = prevCity.x,
            y = prevCity.y,
            hp = 0,
            max_hp = prevCity.max_hp or 200,
            captured = false,
            destroyed = true,
        }
    end

    local newOwner = pCityNow:GetOwner()
    local maxHp = getMaxCityHp(pCityNow)
    local dmg = pCityNow:GetDamage() or 0
    local hp = math.max(0, maxHp - dmg)
    local captured = (newOwner == activePlayerID)
    return {
        __is_object = true,
        city_id = tostring(newOwner) .. ":" .. tostring(pCityNow:GetID()),
        owner_id = newOwner,
        name = pCityNow:GetName() or prevCity.name or "",
        x = pCityNow:GetX(),
        y = pCityNow:GetY(),
        hp = hp,
        max_hp = maxHp,
        captured = captured,
        destroyed = false,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：collectDeltaObservation(baselineContext, activePlayerID, centerX, centerY, includeTargetEnemy)
-- 做什么：采集动作后可见敌军增量（过滤隐形）、精准新揭盲地块数以及受击敌军/敌城结果。
-- 为什么：复用于 UNIT_ACTION 与 CITY_ATTACK 两类异步结算，确保增量口径 100% 一致。
-- 输入：baselineContext、activePlayerID、采样中心 (centerX, centerY)、includeTargetEnemy（bool）。
-- 输出：DeltaObservationDTO（带 __is_object = true）。
-- -----------------------------------------------------------------------------
local function collectDeltaObservation(baselineContext, activePlayerID, centerX, centerY, includeTargetEnemy)
    local visSummary, currentEnemyMap = CAB_Collector.GetVisibilitySummary(activePlayerID)
    local baselineEnemyMap = (type(baselineContext.baselineEnemyMap) == "table")
        and baselineContext.baselineEnemyMap or {}

    local newlySpotted = {}
    local visEnemies = (type(visSummary) == "table" and type(visSummary.visible_enemies) == "table")
        and visSummary.visible_enemies or {}
    for _, eDto in ipairs(visEnemies) do
        if eDto ~= nil and eDto.enemy_id ~= nil and baselineEnemyMap[eDto.enemy_id] == nil then
            table.insert(newlySpotted, eDto)
        end
    end

    local newlyRevealedCount = countNewlyRevealedTiles(
        activePlayerID,
        centerX,
        centerY,
        baselineContext.revealScanRadius,
        baselineContext.revealedBefore
    )
    local targetEnemyAfter = includeTargetEnemy
        and buildTargetEnemyAfter(baselineContext.targetEnemyBefore, currentEnemyMap) or nil
    local targetCityAfter = buildTargetCityAfter(baselineContext.targetCityBefore, activePlayerID)

    return {
        __is_object = true,
        newly_revealed_tiles_count = newlyRevealedCount,
        newly_spotted_enemies = newlySpotted,
        newly_spotted_count = #newlySpotted,
        target_enemy_after = targetEnemyAfter,
        target_city_after = targetCityAfter,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：attachWarDeclaredFields(resultDto, baselineContext)
-- 做什么：当动作触发可控显式宣战时，向结算结果 DTO 附带 war_declared 与目标玩家/团队 ID。
-- 为什么：严格落实 D-03（未宣战时省略键以保持与《03》§2.3 精简兼容）。
-- 输入：resultDto（待补充字段的结果表）、baselineContext。
-- 输出：nil（原地写入）。
-- -----------------------------------------------------------------------------
local function attachWarDeclaredFields(resultDto, baselineContext)
    if baselineContext.warDeclared == true then
        resultDto.war_declared = true
        if type(baselineContext.warDeclaredInfo) == "table" then
            resultDto.war_declared_target_player_id = baselineContext.warDeclaredInfo.target_owner_id
            resultDto.war_declared_target_team_id = baselineContext.warDeclaredInfo.target_team_id
        end
    end
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.IsSettlementBusy(baselineContext)  [E8]
-- 做什么：供调度层帧轮询只读检测当前挂起的异步动作是否仍处于动画或网络结算忙碌态。
-- 为什么：区分三类 settlementKind（UNIT_ACTION / CITY_ATTACK / BUY_PLOT），在单位阵亡
--         时仍继续观测目标格战斗动画并在买地时以实时领土归属翻转作为完成信号；非法入参
--         安全返回 false，严守只读零写入。
-- 输入：baselineContext（StartUnitAction / StartCityRangeAttack / PurchaseCityPlot 返回值）。
-- -----------------------------------------------------------------------------
-- 函数：snapshotAliveUnitIds(pPlayer) / findNewlySpawnedUnitId(...)
-- 做什么：记录购买单位前的己方存活单位 ID 集合，并在异步结算阶段精准识别新生成的单位 ID。
-- 为什么：Game.CityPurchaseUnit 无返回值且经引擎消息队列跨帧生效，需通过购买前后
--         pPlayer:Units() 存活集合差分定位新生 spawned_unit_id（优先匹配城格与单位类型）。
-- 输入：pPlayer、beforeIds、cityX、cityY、expectedUnitTypeId。

-- -----------------------------------------------------------------------------
-- 函数：resolveGameInfoEntry(infoTable, itemKeyOrId)
-- 做什么：按 Type 字符串或非负整数 ID 在指定 GameInfo 表视图中解析条目的 (ID, Type)。
-- 为什么：Civ5 GameInfo 表对越界整数或未知字符串会返回空表 {} 而非 nil，需显式核验
--         row.ID 与 row.Type 合法性，防止误将空表当作有效条目传入引擎写接口。
-- 输入：infoTable（GameInfo 子表视图）、itemKeyOrId（string | int）。
-- 输出：(itemId: int | nil, itemType: string | nil)。
-- -----------------------------------------------------------------------------
local function resolveGameInfoEntry(infoTable, itemKeyOrId)
    if infoTable == nil then
        return nil, nil
    end
    if type(itemKeyOrId) == "string" then
        if itemKeyOrId == "" then
            return nil, nil
        end
        local row = infoTable[itemKeyOrId]
        if row ~= nil and isInteger(row.ID) and row.ID >= 0 and row.Type == itemKeyOrId then
            return row.ID, row.Type
        end
        return nil, nil
    end
    if isInteger(itemKeyOrId) and itemKeyOrId >= 0 then
        local row = infoTable[itemKeyOrId]
        if row ~= nil and isInteger(row.ID) and row.ID == itemKeyOrId
            and type(row.Type) == "string" and row.Type ~= ""
        then
            return row.ID, row.Type
        end
        return nil, nil
    end
    return nil, nil
end

-- -----------------------------------------------------------------------------
-- 函数：isGameOptionEnabled(optionName)
-- 做什么：安全查询 Game.IsOption(GameOptionTypes[optionName]) 开关态。
-- 为什么：用于拦截 GAMEOPTION_NO_SCIENCE / GAMEOPTION_NO_POLICIES / GAMEOPTION_NO_RELIGION
--         禁用的规则写指令，并在测试桩或精简环境下保持零异常。
-- 输入：optionName（GameOptionTypes 枚举键名）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isGameOptionEnabled(optionName)
    if Game == nil or Game.IsOption == nil or GameOptionTypes == nil then
        return false
    end
    local optId = GameOptionTypes[optionName]
    if optId == nil then
        return false
    end
    local ok, res = pcall(Game.IsOption, optId)
    return ok and res == true
end

-- -----------------------------------------------------------------------------
-- 函数：findPromotionGameActionIndex(promoId, promoType)

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.IsSettlementBusy(baselineContext)  [E8]
-- 做什么：通过 s_SettlementHandlers 派发查询指定异步动作是否仍在跨帧结算忙碌中。
-- 为什么：由调度层每帧调用以决定是否提前结束等待；非法输入或未注册类型安全返回 false。
-- 输入：baselineContext (table) - 动作启动阶段返回的基线上下文。
-- 输出：boolean（true 表示仍在忙碌，false 表示结算完成或输入无效）。
-- -----------------------------------------------------------------------------
function CAB_Executor.IsSettlementBusy(baselineContext)
    if type(baselineContext) ~= "table" then
        return false
    end
    local activePlayerID = baselineContext.activePlayerID
    if not isInteger(activePlayerID) or activePlayerID < 0 or Players == nil then
        return false
    end
    local pPlayer = Players[activePlayerID]
    if pPlayer == nil or pPlayer:IsAlive() ~= true then
        return false
    end

    local kind = baselineContext.settlementKind
    local handler = (type(kind) == "string") and s_SettlementHandlers[kind] or nil
    if handler == nil then
        return false
    end
    return handler.isBusy(pPlayer, baselineContext) == true
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.FinalizeActionSettlement(baselineContext, settleWaitMs)  [E9]
-- 做什么：在异步等待结束（或超时兜底）后，按 settlementKind 经由注册表派发至对应
--         领域结算处理器，对比 baselineContext 与最新引擎状态并组装标准结果 DTO。
-- 为什么：
--   1. 全程只读零写入，零迷雾侧信道，直接复用 CAB_Collector 保持与采集层 100% 同源；
--   2. 统一附带 settle_wait_ms 与 timed_out，支持既有 8 类及未来 V2 全部异步动作；
--   3. 对非法或未注册 settlementKind 返回结构化错返 DTO，绝不抛未捕获 Lua 异常。
-- 输入：
--   baselineContext (table) - 动作启动阶段返回的基线上下文
--   settleWaitMs (number)   - 调度层实际等待的结算耗时（毫秒）
-- 输出：table（带 __is_object = true 的结算结果 DTO）。
-- -----------------------------------------------------------------------------
function CAB_Executor.FinalizeActionSettlement(baselineContext, settleWaitMs)
    local waitMs = normalizeWaitMs(settleWaitMs)
    if type(baselineContext) ~= "table" then
        return {
            __is_object = true,
            executed = false,
            error_reason = "Invalid baselineContext",
            settle_wait_ms = waitMs,
            timed_out = false,
        }
    end

    local kind = baselineContext.settlementKind
    local handler = (type(kind) == "string") and s_SettlementHandlers[kind] or nil
    if handler == nil then
        return {
            __is_object = true,
            executed = false,
            error_reason = "Unsupported settlementKind: " .. tostring(kind),
            settle_wait_ms = waitMs,
            timed_out = false,
        }
    end

    local activePlayerID = baselineContext.activePlayerID
    local pPlayer = (isInteger(activePlayerID) and activePlayerID >= 0 and Players ~= nil)
        and Players[activePlayerID] or nil
    local timedOut = CAB_Executor.IsSettlementBusy(baselineContext)

    return handler.finalize(pPlayer, baselineContext, waitMs, timedOut)
end

-- -----------------------------------------------------------------------------
-- 第 4 节：安全结束回合（E7）
-- -----------------------------------------------------------------------------

-- 允许在 ExecuteEndTurn(autoSkipReadyUnits == true) 时触发守卫式自动跳过的阻塞类型
local SKIPPABLE_ENDTURN_BLOCKING = {
    ENDTURN_BLOCKING_UNITS = true,
    ENDTURN_BLOCKING_UNIT_NEEDS_ORDERS = true,
}

-- 做什么：判断待命单位当前所在格是否存在另一同类别（同战斗或同民用）的非空军己方存活单位。
-- 为什么：
--   1. 不能对自身所在格直接调用 CAB_Collector.HasSameClassFriendlyUnit（会命中单位自身）；
--   2. 严格落实决策 D-05：ExecuteEndTurn 自动跳过时必须保护同格非法叠栈单位，同时允许
--      合法的军民叠栈及城内空军叠栈单位被正常跳过。
-- 输入：pUnit（待检查存活单位）、activePlayerID（玩家 ID）。
-- 输出：boolean（true 表示处于同类非法叠栈，严禁自动跳过）。
-- -----------------------------------------------------------------------------
local function isUnitIllegallyStacked(pUnit, activePlayerID)
    local pPlot = (pUnit.GetPlot ~= nil) and pUnit:GetPlot() or nil
    if pPlot == nil then
        return false
    end
    local uDomain = pUnit:GetDomainType()
    if DomainTypes ~= nil and uDomain == DomainTypes.DOMAIN_AIR then
        return false
    end

    local selfId = pUnit:GetID()
    local selfIsCombat = (pUnit.IsCombatUnit ~= nil and pUnit:IsCombatUnit() == true) or false
    local numUnits = pPlot:GetNumUnits() or 0
    for i = 0, numUnits - 1 do
        local pOther = pPlot:GetUnit(i)
        if isUnitAlive(pOther)
            and pOther:GetOwner() == activePlayerID
            and pOther:GetID() ~= selfId
        then
            local otherDomain = pOther:GetDomainType()
            if not (DomainTypes ~= nil and otherDomain == DomainTypes.DOMAIN_AIR) then
                local otherIsCombat = (pOther.IsCombatUnit ~= nil and pOther:IsCombatUnit() == true) or false
                if otherIsCombat == selfIsCombat then
                    return true
                end
            end
        end
    end
    return false
end

-- -----------------------------------------------------------------------------
-- 函数：dispatchSkipMission(pUnit)
-- 做什么：选中指定待命单位并下发原版跳过本回合指令（优先 HandleAction，回退 PUSH_MISSION）。
-- 为什么：供 ExecuteEndTurn 守卫式自动跳过复用，与 StartUnitAction 的 SKIP_TURN 保持同源口径。
-- 输入：pUnit（待跳过存活单位）。
-- 输出：boolean（是否成功下发跳过指令）。
-- -----------------------------------------------------------------------------
local function dispatchSkipMission(pUnit)
    if UI ~= nil and UI.SelectUnit ~= nil then
        UI.SelectUnit(pUnit)
    end
    local iAction = CAB_Collector.FindGameActionIndex("MISSION_SKIP")
    if iAction ~= nil then
        Game.HandleAction(iAction)
        return true
    end
    local skipMission = (MissionTypes and MissionTypes.MISSION_SKIP)
        or (GameInfoTypes and GameInfoTypes.MISSION_SKIP)
    if skipMission ~= nil and GameMessageTypes ~= nil then
        Game.SelectionListGameNetMessage(
            GameMessageTypes.GAMEMESSAGE_PUSH_MISSION,
            skipMission,
            pUnit:GetID(), 0, 0, false
        )
        return true
    end
    return false
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.PurchaseCityItem(activePlayerID, cityID, itemCategory, itemKeyOrId, yieldTypeStr)  [E4]
-- 做什么：校验并在指定己方城市使用金币（默认）或信仰购买建筑或单位，触发城市刷新事件，
--         返回 PURCHASE_ITEM 短延迟异步结算基线（联动 IsSettlementBusy / FinalizeActionSettlement）。
-- 为什么：
--   1. 严格落实 E-01（活动回合与消息队列门控）与 E-02（前置失败零写副作用）；
--   2. 参照官方 ProductionPopup.lua:136-161 双层 IsCanPurchase 校验，精准区分
--      “科技/前置未满足或已拥有”与“金币/信仰不足或城内驻军叠栈”两类失败原因；

-- 做什么：安全执行下一回合：先诊断当前回合阻塞态，仅在显式开启 autoSkipReadyUnits 且
--         当前为待命单位类阻塞时执行守卫式自动跳过并复查，无阻塞时提交 CONTROL_ENDTURN。
-- 为什么：
--   1. 严格落实决策 D-05 与官方 ActionInfoPanel.lua:174-175 逻辑：默认不跳过任何单位；
--   2. 当存在硬阻塞（生产/科研/政策/待晋升/叠栈等）时绝不浪费待命单位行动力；
--   3. 自动跳过严格避开死亡/延迟死亡、自动化、待晋升与同格非法叠栈单位，并经 pcall 无条件
--      恢复原 UI 选区（满足 E-02 / E-06）。
-- 输入：
--   activePlayerID (int)            - 当前人类玩家 ID
--   autoSkipReadyUnits (bool | nil) - 可选，默认 false
-- 输出：(ok: boolean, errMsg: string | nil, EndTurnResultDTO | nil)。
--       门控失败（非法玩家/非活动回合/消息队列忙）第 3 项返回 nil；
--       阻塞拒绝第 3 项返回带 blocking_info 的 EndTurnResultDTO。
-- -----------------------------------------------------------------------------
function CAB_Executor.ExecuteEndTurn(activePlayerID, autoSkipReadyUnits)
    -- 1. E-01 活动回合与消息队列门控
    local gateOk, gateErr, pPlayer = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end

    local turnNumber = (Game ~= nil and Game.GetGameTurn ~= nil and Game.GetGameTurn()) or 0

    -- 2. 先查询最新回合阻塞状态（决策 D-05：诊断优先）
    local endTurnStatus = CAB_Collector.GetEndTurnStatus(activePlayerID)
    if type(endTurnStatus) ~= "table" or endTurnStatus.error ~= nil then
        return false, (type(endTurnStatus) == "table" and endTurnStatus.error) or "Failed to query end turn status", nil
    end

    local autoSkippedUnitIds = {}

    -- 3. 决策 D-05 守卫式自动跳过：仅当显式开启且当前为可跳过的待命单位阻塞时才执行
    if autoSkipReadyUnits == true
        and endTurnStatus.can_end_turn_now ~= true
        and SKIPPABLE_ENDTURN_BLOCKING[endTurnStatus.blocking_type_name] == true
    then
        local unitsToSkip = {}
        for pUnit in pPlayer:Units() do
            if isUnitAlive(pUnit)
                and pUnit:GetOwner() == activePlayerID
                and safeCallBool(pUnit, "IsReadyToMove")
                and (not safeCallBool(pUnit, "IsAutomated"))
                and (not safeCallBool(pUnit, "IsPromotionReady"))
                and (not isUnitIllegallyStacked(pUnit, activePlayerID))
            then
                table.insert(unitsToSkip, pUnit)
            end
        end

        if #unitsToSkip > 0 then
            local prevUnit = (UI ~= nil and UI.GetHeadSelectedUnit ~= nil) and UI.GetHeadSelectedUnit() or nil

            pcall(function()
                for _, pUnit in ipairs(unitsToSkip) do
                    if isUnitAlive(pUnit) and safeCallBool(pUnit, "IsReadyToMove") then
                        if dispatchSkipMission(pUnit) then
                            table.insert(autoSkippedUnitIds, pUnit:GetID())
                        end
                    end
                end
            end)

            -- 无条件恢复原 UI 选区（E-02 / E-06，绝不触碰 UI.SetInterfaceMode）
            if UI ~= nil then
                if isUnitAlive(prevUnit) then
                    if UI.SelectUnit ~= nil then
                        pcall(UI.SelectUnit, prevUnit)
                    end
                else
                    if UI.ClearSelectionList ~= nil then
                        pcall(UI.ClearSelectionList)
                    end
                end
            end

            -- 跳过后重新复查阻塞态
            endTurnStatus = CAB_Collector.GetEndTurnStatus(activePlayerID)
        end
    end

    -- 4. 复查仍存在阻塞：安全拒绝，绝不强行调用 CONTROL_ENDTURN
    if type(endTurnStatus) ~= "table" or endTurnStatus.can_end_turn_now ~= true then
        local blockingName = (type(endTurnStatus) == "table" and endTurnStatus.blocking_type_name) or "UNKNOWN_BLOCKING"
        return false, "End turn blocked: " .. blockingName, {
            __is_object = true,
            turn_ended = false,
            ended_turn_number = turnNumber,
            auto_skipped_unit_ids = autoSkippedUnitIds,
            status = "BLOCKED",
            blocking_info = endTurnStatus,
        }
    end

    -- 5. 无任何阻塞：提交官方 CONTROL_ENDTURN 并立即返回 WAITING_NEXT_TURN
    local ctrlEndTurn = (GameInfoTypes and GameInfoTypes.CONTROL_ENDTURN)
        or (ControlTypes and ControlTypes.CONTROL_ENDTURN)
    Game.DoControl(ctrlEndTurn)

    debugLog("ExecuteEndTurn submitted CONTROL_ENDTURN for turn=" .. tostring(turnNumber))
    return true, nil, {
        __is_object = true,
        turn_ended = true,
        ended_turn_number = turnNumber,
        auto_skipped_unit_ids = autoSkippedUnitIds,
        status = "WAITING_NEXT_TURN",
    }
end


-- -----------------------------------------------------------------------------
-- 向同层领域执行子文件导出内部句柄（装载完毕后门面立即销毁临时全局引用）
-- -----------------------------------------------------------------------------
Core.VALID_UNIT_ACTIONS = VALID_UNIT_ACTIONS
Core.IN_PLACE_UNIT_ACTIONS = IN_PLACE_UNIT_ACTIONS
Core.debugLog = debugLog
Core.isInteger = isInteger
Core.isUnitAlive = isUnitAlive
Core.validateActivePlayerWriteGate = validateActivePlayerWriteGate
Core.withTempUnitSelection = withTempUnitSelection
Core.checkHostileOrWarPrecondition = checkHostileOrWarPrecondition
Core.commitDeclareWarIfNeeded = commitDeclareWarIfNeeded
Core.getCityAttackRange = getCityAttackRange
Core.getMaxCityHp = getMaxCityHp
Core.getDeltaRevealParams = getDeltaRevealParams
Core.captureDualCenterRevealedSet = captureDualCenterRevealedSet
Core.captureTargetCitySnapshot = captureTargetCitySnapshot
Core.safeCallBool = safeCallBool
Core.normalizeWaitMs = normalizeWaitMs
Core.resolvePlotFromCoords = resolvePlotFromCoords
Core.countNewlyRevealedTiles = countNewlyRevealedTiles
Core.buildTargetEnemyAfter = buildTargetEnemyAfter
Core.buildTargetCityAfter = buildTargetCityAfter
Core.collectDeltaObservation = collectDeltaObservation
Core.attachWarDeclaredFields = attachWarDeclaredFields
Core.resolveGameInfoEntry = resolveGameInfoEntry
Core.isGameOptionEnabled = isGameOptionEnabled
Core.suppressAdvisorCombatInterrupts = suppressAdvisorCombatInterrupts
Core.markCombatWarned = markCombatWarned
Core.RegisterSettlementHandler = registerSettlementHandler
