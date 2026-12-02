-- =============================================================================
-- 文件：tests/m1v2_wp0b/test_wp0b.lua
-- 职责：M1-V2 WP-0B（横向拆分骨架重构 + 异步结算注册表 + V1 遗留 P3/AdvisorModal 加固）
--       专项离线验收测试集（基于 tests/m1sub2/engine_stubs.lua 有状态桩）。
-- =============================================================================

local S = CAB_TEST_STUBS
assert(type(S) == "table", "需先加载 tests/m1sub2/engine_stubs.lua")

local passed = 0
local failed = 0
local skipped = 0
local results = {}

local function fail(msg)
    error(tostring(msg), 2)
end

local function truthy(v, msg)
    if not v then
        fail(msg or ("期望真值，实际：" .. tostring(v)))
    end
end

local function falsy(v, msg)
    if v then
        fail(msg or ("期望假值，实际：" .. tostring(v)))
    end
end

local function eq(actual, expected, msg)
    if actual ~= expected then
        fail((msg or "值不相等") .. string.format("（期望=%s，实际=%s）", tostring(expected), tostring(actual)))
    end
end

local function notNil(v, msg)
    if v == nil then
        fail(msg or "期望非 nil")
    end
end

local function isNil(v, msg)
    if v ~= nil then
        fail((msg or "期望 nil") .. "（实际=" .. tostring(v) .. "）")
    end
end

local function snapshotGlobals()
    local snap = {}
    for k in pairs(_G) do
        snap[k] = true
    end
    return snap
end

local function ensureModulesLoaded()
    if CAB_Config == nil then
        include("CAB_Config")
    end
    if CAB_Collector == nil then
        include("CAB_InfoCollector")
    end
    if CAB_Executor == nil then
        include("CAB_TaskExecutor")
    end
end

local BASE_PLAYERS = {
    { id = 0, team = 0, name = "Player", gold = 500, faith = 200, culture = 500 },
    { id = 1, team = 1, name = "AI", gold = 300 },
}

local cases = {}
local function test(id, title, fn)
    cases[#cases + 1] = { id = id, title = title, fn = fn }
end

-- =============================================================================
-- WP0B-01：横向拆分零全局污染、临时内部交接表自动销毁与子文件防直调守卫
-- =============================================================================
test("WP0B-01", "横向拆分零全局污染：临时交接表彻底销毁且子文件禁止绕过门面直调", function()
    local before = snapshotGlobals()
    include("CAB_InfoCollector")
    include("CAB_TaskExecutor")

    isNil(_G.__CAB_Collector_Internal, "CAB_InfoCollector 装配后必须销毁 _G.__CAB_Collector_Internal")
    isNil(_G.__CAB_Executor_Internal, "CAB_TaskExecutor 装配后必须销毁 _G.__CAB_Executor_Internal")

    local allowed = { CAB_Config = true, CAB_Collector = true, CAB_Executor = true }
    for k in pairs(_G) do
        if not before[k] then
            truthy(allowed[k] == true, "门面装配不得新增非法全局变量：" .. tostring(k))
        end
    end

    local colCount = 0
    for _, v in pairs(CAB_Collector) do
        colCount = colCount + 1
        eq(type(v), "function", "CAB_Collector 公开导出必须全为函数")
    end
    truthy(colCount >= 17, "CAB_Collector 至少应包含 V1 基线 17 项公开函数，实际=" .. tostring(colCount))

    local exeCount = 0
    for _, v in pairs(CAB_Executor) do
        exeCount = exeCount + 1
        eq(type(v), "function", "CAB_Executor 公开导出必须全为函数")
    end
    truthy(exeCount >= 12, "CAB_Executor 至少应包含 V1 基线 12 项公开函数，实际=" .. tostring(exeCount))

    -- 绕过门面直接 include 子文件必须报错拦截
    local subFiles = {
        "CAB_Collector_Core",
        "CAB_Collector_Diplo",
        "CAB_Collector_World",
        "CAB_Executor_Core",
        "CAB_Executor_Diplo",
        "CAB_Executor_World",
    }
    for _, modName in ipairs(subFiles) do
        local okDirect = pcall(include, modName)
        falsy(okDirect, "禁止绕过门面直接加载子文件：" .. modName)
    end
end)

-- =============================================================================
-- WP0B-02：异步结算注册表覆盖全部 8 类 settlementKind 且未知类型优雅兜底
-- =============================================================================
test("WP0B-02", "异步结算注册表：8 类既有 settlementKind 精准派发与未知类型安全兜底", function()
    ensureModulesLoaded()
    local w = S.newWorld({ players = BASE_PLAYERS, turn = 10, visibleAll = 0 })
    local city = w:addCity({ owner = 0, x = 2, y = 2, name = "Capital" })
    local unit = w:addUnit({ owner = 0, x = 2, y = 2, unitType = "UNIT_WARRIOR" })
    truthy(CAB_Executor.Initialize(), "Initialize 应成功")

    local allKinds = {
        "UNIT_ACTION",
        "CITY_ATTACK",
        "BUY_PLOT",
        "PURCHASE_ITEM",
        "SET_PRODUCTION",
        "SET_RESEARCH",
        "ADOPT_POLICY",
        "PROMOTE_UNIT",
    }
    for _, kind in ipairs(allKinds) do
        local ctx = {
            settlementKind = kind,
            activePlayerID = 0,
            unitID = unit:GetID(),
            cityID = city:GetID(),
            beforeX = 2,
            beforeY = 2,
            targetX = 3,
            targetY = 2,
            plotX = 3,
            plotY = 2,
            actionType = "MOVE_STEP",
            itemCategory = "BUILDING",
            itemId = 0,
            itemType = "BUILDING_MONUMENT",
            orderCategory = "BUILDING",
            techId = 0,
            techType = "TECH_POTTERY",
            targetCategory = "POLICY",
            targetId = 0,
            targetType = "POLICY_ARISTOCRACY",
            promotionId = 0,
            promotionType = "PROMOTION_SHOCK_1",
        }
        local dto = CAB_Executor.FinalizeActionSettlement(ctx, 50)
        eq(type(dto), "table", kind .. " 应返回结果表")
        truthy(dto.__is_object == true, kind .. " 结果必须携带 __is_object=true")
        eq(dto.settle_wait_ms, 50, kind .. " 应回传 settle_wait_ms")
        local errStr = tostring(dto.error_reason or "")
        falsy(errStr:find("Unsupported settlementKind", 1, true) ~= nil, kind .. " 必须已在注册表中注册")
    end

    local unknownDto = CAB_Executor.FinalizeActionSettlement({
        settlementKind = "UNKNOWN_V2_KIND",
        activePlayerID = 0,
    }, 25)
    falsy(unknownDto.executed, "未知 settlementKind 应返回 executed=false")
    truthy(tostring(unknownDto.error_reason):find("Unsupported settlementKind: UNKNOWN_V2_KIND", 1, true) ~= nil)
    falsy(CAB_Executor.IsSettlementBusy({ settlementKind = "UNKNOWN_V2_KIND", activePlayerID = 0 }))
end)

-- =============================================================================
-- WP0B-03：P3 修复验证 — isInteger 严格拦截 ±math.huge
-- =============================================================================
test("WP0B-03", "P3 修复：采集层与执行层 isInteger 严格拦截 +math.huge 与 -math.huge", function()
    ensureModulesLoaded()
    local w = S.newWorld({ players = BASE_PLAYERS, turn = 5 })
    local city = w:addCity({ owner = 0, x = 2, y = 2, name = "Capital" })
    local unit = w:addUnit({ owner = 0, x = 2, y = 2, unitType = "UNIT_WARRIOR" })
    truthy(CAB_Executor.Initialize(), "Initialize 应成功")

    -- 采集层拦截 ±math.huge
    local ecoPos = CAB_Collector.GetEmpireEconomy(math.huge)
    notNil(ecoPos.error, "GetEmpireEconomy(+math.huge) 应返回错误")
    local ecoNeg = CAB_Collector.GetEmpireEconomy(-math.huge)
    notNil(ecoNeg.error, "GetEmpireEconomy(-math.huge) 应返回错误")
    local cityInf = CAB_Collector.GetCityDetail(0, math.huge, false)
    notNil(cityInf.error, "GetCityDetail(cityID=+math.huge) 应返回错误")

    -- 执行层拦截 ±math.huge
    local okU1 = CAB_Executor.StartUnitAction(0, math.huge, "SKIP_TURN", nil, nil, false)
    falsy(okU1, "StartUnitAction(unitID=+math.huge) 应被拒绝")
    local okU2 = CAB_Executor.StartUnitAction(0, unit:GetID(), "MOVE_STEP", -math.huge, 2, false)
    falsy(okU2, "StartUnitAction(targetX=-math.huge) 应被拒绝")
    local okPlot = CAB_Executor.PurchaseCityPlot(0, city:GetID(), math.huge, 2)
    falsy(okPlot, "PurchaseCityPlot(plotX=+math.huge) 应被拒绝")
end)

-- =============================================================================
-- WP0B-04：P3 修复验证 — 意识形态 1 级信条 l1Count >= 7 槽位上限守卫
-- =============================================================================
test("WP0B-04", "P3 修复：AdoptPolicyOrBranch 拦截已满 7 个 1 级意识形态信条槽位", function()
    ensureModulesLoaded()
    local w = S.newWorld({ players = BASE_PLAYERS, turn = 120 })
    w:addCity({ owner = 0, x = 2, y = 2, name = "Capital" })
    w:setPlayer(0, {
        ideologyBranch = 5, -- 内建 POLICY_BRANCH_FREEDOM
        freeTenets = 1,
        availableTenets = { [1] = { 5 } }, -- 内建 POLICY_AVANT_GARDE (Level 1)
        tenets = {
            [1] = { [1] = 101, [2] = 102, [3] = 103, [4] = 104, [5] = 105, [6] = 106, [7] = 107 },
            [2] = {},
            [3] = {},
        },
    })
    truthy(CAB_Executor.Initialize(), "Initialize 应成功")

    local okFull, errFull, ctxFull = CAB_Executor.AdoptPolicyOrBranch(0, "POLICY", "POLICY_AVANT_GARDE")
    falsy(okFull, "1 级信条已满 7 个时必须拒绝采纳")
    isNil(ctxFull, "拒绝时不得返回 baselineContext")
    truthy(
        tostring(errFull):find("No open ideology tenet slot at level 1", 1, true) ~= nil,
        "错误信息应明确指出 1 级信条无空槽，实际：" .. tostring(errFull)
    )
    eq(w:writeCount(), 0, "拦截失败必须零写操作")

    -- 腾出第 7 个槽位后应允许采纳
    w:setPlayer(0, {
        tenets = {
            [1] = { [1] = 101, [2] = 102, [3] = 103, [4] = 104, [5] = 105, [6] = 106 },
            [2] = {},
            [3] = {},
        },
    })
    local okOpen, errOpen, ctxOpen = CAB_Executor.AdoptPolicyOrBranch(0, "POLICY", "POLICY_AVANT_GARDE")
    truthy(okOpen, "腾出 1 级槽位后应允许采纳，实际报错：" .. tostring(errOpen))
    notNil(ctxOpen, "成功采纳应返回 baselineContext")
end)

-- =============================================================================
-- WP0B-05：AdvisorModal 加固 — Initialize 关闭顾问中断 & 近战/移动前置 SetCombatWarned(true)
-- =============================================================================
test("WP0B-05", "AdvisorModal 加固：Initialize 关闭顾问攻击中断且 MOVE/MELEE 前置 SetCombatWarned(true)", function()
    ensureModulesLoaded()
    local w = S.newWorld({ players = BASE_PLAYERS, wars = { { 0, 1 } }, turn = 15, visibleAll = 0 })
    w.advisorCityAttackInterrupt = true
    w.advisorBadAttackInterrupt = true
    w.combatWarned = false

    local unit = w:addUnit({
        owner = 0,
        x = 5,
        y = 5,
        unitType = "UNIT_WARRIOR",
        combatOutcome = { damageToTarget = 100, counterDamage = 10, targetDies = true },
    })
    w:addUnit({ owner = 1, x = 4, y = 5, unitType = "UNIT_WARRIOR" })

    truthy(CAB_Executor.Initialize(), "Initialize 应成功")
    eq(w.advisorCityAttackInterrupt, false, "Initialize 必须调用 Game.SetAdvisorCityAttackInterrupt(false)")
    eq(w.advisorBadAttackInterrupt, false, "Initialize 必须调用 Game.SetAdvisorBadAttackInterrupt(false)")
    eq(w.combatWarned, false, "Initialize 不应提前置位 combatWarned")

    local okAtk, errAtk = CAB_Executor.StartUnitAction(0, unit:GetID(), "MELEE_ATTACK", 4, 5, false)
    truthy(okAtk, "MELEE_ATTACK 应成功，实际报错：" .. tostring(errAtk))
    eq(w.combatWarned, true, "执行 MELEE_ATTACK 调用 SelectionListMove 前必须置位 Game.SetCombatWarned(true)")

    -- 兼容精简环境：即使 Game 上不存在这三个方法，也不得抛异常
    local savedGame = Game
    Game = {
        GetActivePlayer = savedGame.GetActivePlayer,
        GetActiveTeam = savedGame.GetActiveTeam,
        GetGameTurn = savedGame.GetGameTurn,
        IsOption = savedGame.IsOption,
    }
    local okCompat, initRes = pcall(CAB_Executor.Initialize)
    Game = savedGame
    truthy(okCompat and initRes == true, "精简 Game 环境缺失 Advisor 方法时 Initialize 应安全降级返回 true")
end)

-- =============================================================================
-- 执行器入口
-- =============================================================================
local function runAll()
    for _, c in ipairs(cases) do
        local ok, err = xpcall(c.fn, function(e)
            return tostring(e) .. "\n" .. debug.traceback("", 2)
        end)
        if ok then
            passed = passed + 1
            results[#results + 1] = { id = c.id, title = c.title, status = "PASS" }
        else
            failed = failed + 1
            results[#results + 1] = { id = c.id, title = c.title, status = "FAIL", message = err }
        end
    end
    return {
        passed = passed,
        failed = failed,
        skipped = skipped,
        results = results,
        violations = S.world and #S.world.violations or 0,
        unimplemented = S.world and #S.world.unimplemented or 0,
    }
end

return runAll()
