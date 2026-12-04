-- =============================================================================
-- 文件：tests/m1v2_wpa/test_wpa.lua
-- 职责：M1-V2 WP-A（全图探索传感器、通知/科技树、精确战损预测与全量单位动作）
--       离线专项验收测试集（基于 tests/m1sub3/engine_stubs.lua 有状态桩）。
-- =============================================================================

local S = CAB_TEST_STUBS
assert(type(S) == "table", "需先加载 tests/m1sub3/engine_stubs.lua")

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

local function ensureModulesLoaded()
    if CAB_Config == nil then include("CAB_Config") end
    if CAB_Collector == nil then include("CAB_InfoCollector") end
    if CAB_Executor == nil then include("CAB_TaskExecutor") end
    if CAB_Dispatcher == nil then include("CAB_Dispatcher") end
end

local function findCandidateByType(list, actionType, pred)
    local out = {}
    for _, item in ipairs(list or {}) do
        if item.action_type == actionType and (pred == nil or pred(item)) then
            out[#out + 1] = item
        end
    end
    return out
end

-- 为 WP-A 构造可扩展的原生 BNW 模拟对象补丁（仅挂在当前测试用例的局部对象上）
local function buildMockGameInfoList(rows)
    local tbl = {}
    for idx, row in ipairs(rows) do
        local id = row.ID
        if id == nil then id = idx - 1; row.ID = id end
        tbl[id] = row
        if row.Type ~= nil then
            tbl[row.Type] = row
        end
    end
    return setmetatable(tbl, {
        __call = function()
            local i = 0
            return function()
                i = i + 1
                return rows[i]
            end
        end,
    })
end

local cases = {}
local function test(id, title, fn)
    cases[#cases + 1] = { id = id, title = title, fn = fn }
end

-- =============================================================================
-- WPA-01：GetGameMetadata 元数据、胜利条件、文明特性与黄金时代
-- =============================================================================
test("WPA-01", "GetGameMetadata：对局元数据、胜利条件、文明特性与黄金时代字段校验", function()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 16,
        height = 10,
        turn = 42,
        players = {
            { id = 0, team = 0, name = "Augustus", civ = "Rome", gold = 200 },
        },
    })

    -- 补充元数据表与只读方法
    local savedGame = Game
    local savedMap = Map
    local savedGI = GameInfo
    local p0 = Players[0]

    local okCase, errCase = pcall(function()
        Game = setmetatable({
            GetGameSpeedType = function() return 1 end,
            GetHandicapType = function() return 4 end,
            GetMaxTurns = function() return 500 end,
            GetGameTurn = function() return 42 end,
            IsVictoryValid = function(vid) return vid ~= 2 end,
        }, { __index = savedGame })

        Map = setmetatable({
            GetGridSize = function() return 16, 10 end,
            IsWrapX = function() return true end,
            IsWrapY = function() return false end,
        }, { __index = savedMap })

        GameInfo = setmetatable({
            GameSpeeds = buildMockGameInfoList({
                { ID = 1, Type = "GAMESPEED_STANDARD" },
            }),
            HandicapInfos = buildMockGameInfoList({
                { ID = 4, Type = "HANDICAP_KING" },
            }),
            Eras = buildMockGameInfoList({
                { ID = 1, Type = "ERA_CLASSICAL" },
            }),
            Victories = buildMockGameInfoList({
                { ID = 0, Type = "VICTORY_DOMINATION" },
                { ID = 1, Type = "VICTORY_SPACE_RACE" },
                { ID = 2, Type = "VICTORY_TIME" },
            }),
            Civilizations = buildMockGameInfoList({
                { ID = 0, Type = "CIVILIZATION_ROME" },
            }),
            Leaders = buildMockGameInfoList({
                { ID = 0, Type = "LEADER_AUGUSTUS" },
            }),
            Leader_Traits = buildMockGameInfoList({
                { LeaderType = "LEADER_AUGUSTUS", TraitType = "TRAIT_CAPITAL_BUILDINGS_CHEAPER" },
            }),
            Traits = buildMockGameInfoList({
                { ID = 0, Type = "TRAIT_CAPITAL_BUILDINGS_CHEAPER", ShortDescription = "The Glory of Rome", Description = "+25% Production" },
            }),
        }, { __index = savedGI })

        local mt = getmetatable(p0)
        local origIdx = mt.__index
        local extraP = {
            GetCurrentEra = function() return 1 end,
            GetCivilizationType = function() return 0 end,
            GetLeaderType = function() return 0 end,
            GetGoldenAgeProgressMeter = function() return 350 end,
            GetGoldenAgeProgressThreshold = function() return 500 end,
            GetGoldenAgeTurns = function() return 0 end,
        }
        Players[0] = setmetatable({}, {
            __index = function(_, k)
                if extraP[k] ~= nil then return extraP[k] end
                return p0[k]
            end,
        })

        local meta = CAB_Collector.GetGameMetadata(0)
        isNil(meta.error, "GetGameMetadata 不应报错")
        eq(meta.game_speed, "GAMESPEED_STANDARD", "game_speed")
        eq(meta.handicap, "HANDICAP_KING", "handicap")
        eq(meta.current_era, "ERA_CLASSICAL", "current_era")
        eq(meta.current_turn, 42, "current_turn")
        eq(meta.max_turns, 500, "max_turns")
        eq(meta.map_width, 16, "map_width")
        eq(meta.map_height, 10, "map_height")
        truthy(meta.is_wrap_x, "is_wrap_x")
        falsy(meta.is_wrap_y, "is_wrap_y")
        eq(#meta.enabled_victories, 2, "禁用的 VICTORY_TIME 应被过滤")
        eq(meta.civ_type, "CIVILIZATION_ROME", "civ_type")
        eq(meta.leader_type, "LEADER_AUGUSTUS", "leader_type")
        eq(#meta.civ_traits, 1, "应解析出 1 条文明特性")
        eq(meta.civ_traits[1].trait_type, "TRAIT_CAPITAL_BUILDINGS_CHEAPER", "trait_type")
        eq(meta.golden_age_progress, 350, "golden_age_progress")
        eq(meta.golden_age_threshold, 500, "golden_age_threshold")

        -- 非法玩家兜底
        local bad = CAB_Collector.GetGameMetadata(99)
        notNil(bad.error, "非法玩家应返回 error")
    end)

    Game = savedGame
    Map = savedMap
    GameInfo = savedGI
    Players[0] = p0
    if not okCase then error(errCase, 0) end
end)

-- =============================================================================
-- WPA-02：GetExploredMapSnapshot 分页、矩形窗口、科技资源过滤与迷雾红线
-- =============================================================================
test("WPA-02", "GetExploredMapSnapshot：分页、矩形窗口、科技资源过滤与迷雾红线（F-01~F-06）", function()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 8,
        height = 8,
        players = {
            { id = 0, team = 0, name = "Rome" },
            { id = 1, team = 1, name = "Carthage" },
        },
    })

    -- (1,1) 实时可见：带己方可见资源、改良、隐形敌军 + 普通敌军
    w:show(0, 1, 1)
    w:setPlot(1, 1, {
        terrain = 0,
        hills = true,
        river = true,
        wOfRiver = true,
        neOfRiver = true,
        improvement = 0,
        resource = 0,
        resourceKnownBy = { [0] = true },
    })
    w:addUnit({ owner = 0, id = 1, unitType = "UNIT_WARRIOR", x = 1, y = 1 })
    w:addUnit({ owner = 0, id = 2, unitType = "UNIT_WORKER", x = 1, y = 1 })
    w:addUnit({ owner = 1, id = 10, unitType = "UNIT_WARRIOR", x = 1, y = 1, invisibleTo = { [0] = true } })

    -- (2,1) 已探索迷雾：带已揭盲农田（但敌方后来在迷雾里改建成矿场，未重新探明不应泄露新矿场）、敌城与敌军
    w:reveal(0, 2, 1)
    w:setPlot(2, 1, {
        terrain = 1,
        river = true,
        nwOfRiver = true,
        improvement = 1,
        revealedImprovement = { [0] = 0 },
        owner = 1,
        revealedOwner = { [0] = -1 },
        resource = 1,
        resourceKnownBy = { [0] = false },
    })
    w:addCity({ owner = 1, id = 20, name = "Sparta", x = 2, y = 1, pop = 4, damage = 20, maxHp = 200 })
    w:addUnit({ owner = 1, id = 11, unitType = "UNIT_WARRIOR", x = 2, y = 1 })
    w:addUnit({ owner = 1, id = 12, unitType = "UNIT_WORKER", x = 2, y = 1 })

    -- (3,1) 实时可见
    w:show(0, 3, 1)
    -- (4,1) 未探索黑雾：严禁导出

    -- 1. 分页查询（page_size = 2，共 3 个已探索格 -> 2 页）
    local p1 = CAB_Collector.GetExploredMapSnapshot(0, { page = 1, page_size = 2 })
    isNil(p1.error, "page 1 不应报错")
    eq(p1.revealed_total, 3, "共 3 个已探索格")
    eq(p1.matched_total, 3, "matched_total == 3")
    eq(#p1.tiles, 2, "第 1 页返回 2 格")
    eq(p1.total_pages, 2, "共 2 页")
    truthy(p1.has_more, "第 1 页 has_more == true")

    local p2 = CAB_Collector.GetExploredMapSnapshot(0, { page = 2, page_size = 2 })
    eq(#p2.tiles, 1, "第 2 页返回 1 格")
    falsy(p2.has_more, "第 2 页 has_more == false")

    -- 2. 矩形窗口查询 + 迷雾红线核查
    local rectRes = CAB_Collector.GetExploredMapSnapshot(0, { x1 = 1, y1 = 1, x2 = 4, y2 = 1 })
    eq(rectRes.matched_total, 3, "黑雾格 (4,1) 严禁导出")
    local byCoord = {}
    for _, t in ipairs(rectRes.tiles) do
        byCoord[t.x .. ":" .. t.y] = t
    end
    isNil(byCoord["4:1"], "F-05：黑雾格 (4,1) 绝不出现")

    -- 校验可见格 (1,1)：隐形敌军屏蔽、资源按科技可见、河流边位与军民叠栈完整导出
    local t11 = byCoord["1:1"]
    notNil(t11)
    eq(t11.visibility, "VISIBLE")
    eq(t11.resource_type, "RESOURCE_HORSE", "已解锁资源应导出")
    eq(t11.improvement, "IMPROVEMENT_FARM", "可见格导出改良")
    eq(#t11.river_edges, 2, "可见格导出 2 条规范河流边")
    eq(t11.river_edges[1], "E")
    eq(t11.river_edges[2], "SW")
    eq(#t11.friendly_units, 2, "可见格完整导出战斗兵力与叠栈工人")
    isNil(t11.enemy_unit, "F-02：隐形敌军严禁导出")
    eq(#t11.enemy_units, 0, "F-02：隐形敌军不进入 enemy_units")

    -- 校验迷雾格 (2,1)：无状态保留已揭盲改良/河流边/城市/已揭盲归属，严禁泄露新建改良与任何单位
    local t21 = byCoord["2:1"]
    notNil(t21)
    eq(t21.visibility, "REVEALED_FOG")
    isNil(t21.resource_type, "F-06：未解锁科技资源严禁导出")
    eq(t21.improvement, "IMPROVEMENT_FARM", "迷雾格保留上次所见农田，且不泄露未探明的新矿场")
    eq(t21.owner_id, -1, "迷雾格返回 GetRevealedOwner 而非实时扩边归属")
    eq(#t21.river_edges, 1, "迷雾格保留河流边位")
    eq(t21.river_edges[1], "SE")
    notNil(t21.city, "迷雾格无状态导出已探索城市")
    eq(t21.city.name, "Sparta")
    truthy(t21.city.in_fog, "迷雾中城市标记 in_fog == true")
    isNil(t21.friendly_unit_id, "F-01：迷雾格严禁导出友军")
    isNil(t21.friendly_units, "F-01：迷雾格 friendly_units 恒为 nil")
    isNil(t21.enemy_unit, "F-01：迷雾格严禁导出敌军")
    isNil(t21.enemy_units, "F-01：迷雾格 enemy_units 恒为 nil")

    -- 3. only_visible 过滤
    local visOnly = CAB_Collector.GetExploredMapSnapshot(0, { only_visible = true })
    eq(visOnly.matched_total, 2, "仅 2 个实时可见格")

    -- 4. 非法矩形参数报错
    local badRect = CAB_Collector.GetExploredMapSnapshot(0, { x1 = 1, y1 = 1 })
    notNil(badRect.error, "不完整矩形边界应返回错误")
end)

-- =============================================================================
-- WPA-03：GetNotifications 完整通知流采集
-- =============================================================================
test("WPA-03", "GetNotifications：完整通知流类型名、摘要、正文与坐标采集", function()
    ensureModulesLoaded()
    S.newWorld({ players = { { id = 0, team = 0, name = "Rome" } }, turn = 18 })
    local savedNotifTypes = NotificationTypes
    NotificationTypes = { NOTIFICATION_BARBARIAN_CAMP = 7, NOTIFICATION_WONDER_COMPLETED = 12 }

    local p0 = Players[0]
    local mockNotifs = {
        [0] = { idx = 101, tid = 7, sum = "Barbarian Camp", msg = "Camp spotted near Rome", x = 5, y = 6, turn = 18, dismissed = false },
        [1] = { idx = 102, tid = 12, sum = "Wonder Built", msg = "Great Library built", x = -1, y = -1, turn = 17, dismissed = true },
    }
    Players[0] = setmetatable({}, {
        __index = function(_, k)
            if k == "GetNumNotifications" then return function() return 2 end end
            if k == "GetNotificationIndex" then return function(_, i) return mockNotifs[i].idx end end
            if k == "GetNotificationType" then return function(_, i) return mockNotifs[i].tid end end
            if k == "GetNotificationSummaryStr" then return function(_, i) return mockNotifs[i].sum end end
            if k == "GetNotificationStr" then return function(_, i) return mockNotifs[i].msg end end
            if k == "GetNotificationPlotX" then return function(_, i) return mockNotifs[i].x end end
            if k == "GetNotificationPlotY" then return function(_, i) return mockNotifs[i].y end end
            if k == "GetNotificationTurn" then return function(_, i) return mockNotifs[i].turn end end
            if k == "GetNotificationDismissed" then return function(_, i) return mockNotifs[i].dismissed end end
            return p0[k]
        end,
    })

    local okCall, res = pcall(CAB_Collector.GetNotifications, 0)
    NotificationTypes = savedNotifTypes
    Players[0] = p0
    truthy(okCall, "GetNotifications 不应抛错：" .. tostring(res))
    isNil(res.error)
    eq(res.count, 2, "应返回 2 条通知")
    eq(res.notifications[1].type_name, "NOTIFICATION_BARBARIAN_CAMP")
    eq(res.notifications[1].x, 5)
    eq(res.notifications[1].y, 6)
    truthy(res.notifications[1].is_dismissable)
    eq(res.notifications[2].type_name, "NOTIFICATION_WONDER_COMPLETED")
    isNil(res.notifications[2].x, "x=-1 时应省略坐标")
    falsy(res.notifications[2].is_dismissable)
end)

-- =============================================================================
-- WPA-04：GetTechTree 完整科技节点、前置依赖与解锁摘要
-- =============================================================================
test("WPA-04", "GetTechTree：科技状态机、前置依赖边与解锁摘要", function()
    ensureModulesLoaded()
    S.newWorld({ players = { { id = 0, team = 0, name = "Rome", science = 10 } }, turn = 20 })
    local savedGI = GameInfo
    local p0 = Players[0]
    local t0 = Teams[0]

    local okCase, errCase = pcall(function()
        GameInfo = setmetatable({
            Technologies = buildMockGameInfoList({
                { ID = 0, Type = "TECH_AGRICULTURE", Description = "Agriculture", Era = "ERA_ANCIENT", Cost = 20, GridX = 0, GridY = 5 },
                { ID = 1, Type = "TECH_POTTERY", Description = "Pottery", Era = "ERA_ANCIENT", Cost = 35, GridX = 1, GridY = 2 },
                { ID = 2, Type = "TECH_WRITING", Description = "Writing", Era = "ERA_ANCIENT", Cost = 55, GridX = 2, GridY = 2 },
                { ID = 3, Type = "TECH_PHILOSOPHY", Description = "Philosophy", Era = "ERA_CLASSICAL", Cost = 175, GridX = 3, GridY = 2 },
            }),
            Technology_PrereqTechs = buildMockGameInfoList({
                { TechType = "TECH_POTTERY", PrereqTech = "TECH_AGRICULTURE" },
                { TechType = "TECH_WRITING", PrereqTech = "TECH_POTTERY" },
                { TechType = "TECH_PHILOSOPHY", PrereqTech = "TECH_WRITING" },
            }),
            Buildings = buildMockGameInfoList({
                { ID = 0, Type = "BUILDING_GRANARY", PrereqTech = "TECH_POTTERY" },
                { ID = 1, Type = "BUILDING_LIBRARY", PrereqTech = "TECH_WRITING" },
            }),
            Units = buildMockGameInfoList({
                { ID = 0, Type = "UNIT_WARRIOR", PrereqTech = nil },
            }),
            Builds = buildMockGameInfoList({
                { ID = 0, Type = "BUILD_FARM", PrereqTech = "TECH_AGRICULTURE" },
            }),
            Resources = buildMockGameInfoList({
                { ID = 0, Type = "RESOURCE_IRON", TechReveal = "TECH_WRITING" },
            }),
        }, { __index = savedGI })

        local teamTechs = {
            HasTech = function(_, tid) return tid == 0 end,
            GetResearchProgress = function(_, tid) return (tid == 1) and 15 or 0 end,
        }
        Teams[0] = setmetatable({}, {
            __index = function(_, k)
                if k == "GetTeamTechs" then return function() return teamTechs end end
                return t0[k]
            end,
        })
        Players[0] = setmetatable({}, {
            __index = function(_, k)
                if k == "GetCurrentResearch" then return function() return 1 end end
                if k == "CanResearch" then return function(_, tid) return tid == 1 or tid == 2 end end
                if k == "GetResearchCost" then return function(_, tid) return GameInfo.Technologies[tid].Cost end end
                if k == "GetResearchTurnsLeft" then return function(_, tid) return (tid == 1) and 2 or 6 end end
                return p0[k]
            end,
        })

        local tree = CAB_Collector.GetTechTree(0)
        isNil(tree.error)
        eq(tree.current_research_type, "TECH_POTTERY")
        eq(tree.researched_count, 1)
        eq(tree.total_count, 4)

        local byType = {}
        for _, node in ipairs(tree.techs) do byType[node.tech_type] = node end
        eq(byType.TECH_AGRICULTURE.status, "RESEARCHED")
        eq(byType.TECH_POTTERY.status, "RESEARCHING")
        eq(byType.TECH_POTTERY.progress, 15)
        eq(byType.TECH_POTTERY.prereqs[1], "TECH_AGRICULTURE")
        eq(byType.TECH_POTTERY.unlocks.buildings[1], "BUILDING_GRANARY")
        eq(byType.TECH_WRITING.status, "AVAILABLE")
        eq(byType.TECH_WRITING.unlocks.resources[1], "RESOURCE_IRON")
        eq(byType.TECH_PHILOSOPHY.status, "LOCKED")
    end)

    GameInfo = savedGI
    Players[0] = p0
    Teams[0] = t0
    if not okCase then error(errCase, 0) end
end)

-- =============================================================================
-- WPA-05：GetEmpireEconomy(id, true) 财政明细与资源账本 + V1 默认 11 键兼容
-- =============================================================================
test("WPA-05", "GetEmpireEconomy：默认保持 V1 精确 11 键，includeDetails=true 附带收支与资源明细", function()
    ensureModulesLoaded()
    S.newWorld({
        players = {
            {
                id = 0, team = 0, name = "Rome", gold = 300, goldRate = 12,
                resourcesAvailable = { [0] = 4, [2] = 1 },
            },
        },
    })

    -- 默认调用（V1 兼容）：不含 gold_breakdown / resource_details
    local v1 = CAB_Collector.GetEmpireEconomy(0)
    isNil(v1.gold_breakdown, "默认模式不得包含 gold_breakdown")
    isNil(v1.resource_details, "默认模式不得包含 resource_details")

    -- 扩展调用（includeDetails = true）
    local p0 = Players[0]
    Players[0] = setmetatable({}, {
        __index = function(_, k)
            if k == "CalculateGrossGold" then return function() return 25 end end
            if k == "GetGoldFromCities" then return function() return 18 end end
            if k == "GetInternationalTradeRouteGold" then return function() return 7 end end
            if k == "CalculateUnitCost" then return function() return 5 end end
            if k == "GetBuildingGoldMaintenance" then return function() return 8 end end
            if k == "CalculateTotalCosts" then return function() return 13 end end
            if k == "GetNumResourceTotal" then return function(_, rid) return (rid == 0) and 6 or 1 end end
            if k == "GetNumResourceUsed" then return function(_, rid) return (rid == 0) and 2 or 0 end end
            if k == "GetResourceImport" then return function(_, rid) return (rid == 2) and 1 or 0 end end
            if k == "GetResourceExport" then return function() return 0 end end
            return p0[k]
        end,
    })

    local okCall, v2 = pcall(CAB_Collector.GetEmpireEconomy, 0, true)
    Players[0] = p0
    truthy(okCall, "GetEmpireEconomy(0, true) 不应抛错：" .. tostring(v2))
    notNil(v2.gold_breakdown)
    eq(v2.gold_breakdown.gross_gold, 25)
    eq(v2.gold_breakdown.trade_route_gold, 7)
    eq(v2.gold_breakdown.total_expense, 13)
    notNil(v2.resource_details)
    eq(v2.resource_details.strategic.RESOURCE_HORSE.total, 6)
    eq(v2.resource_details.strategic.RESOURCE_HORSE.used, 2)
    eq(v2.resource_details.strategic.RESOURCE_HORSE.available, 4)
    eq(v2.resource_details.luxury.RESOURCE_FUR.imported, 1)
end)

-- =============================================================================
-- WPA-06：BuildUnitContextAndCandidates 精确战损预测与全量扩展候选动作枚举
-- =============================================================================
test("WPA-06", "BuildUnitContextAndCandidates：EnemyUnitPanel 同源精确战损预测与扩展候选动作", function()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 12,
        height = 12,
        players = {
            { id = 0, team = 0, name = "Rome" },
            { id = 1, team = 1, name = "Enemy" },
        },
        wars = { { 0, 1 } },
        visibleAll = 0,
    })
    w:show(0, 5, 5)
    w:show(0, 6, 5)
    w:show(0, 4, 5)

    -- 近战单位 + 可建改良/升级/换位探测
    local warrior = w:addUnit({
        owner = 0, id = 1, unitType = "UNIT_WARRIOR", x = 5, y = 5,
        canHandleActions = {
            MISSION_PILLAGE = true,
            COMMAND_UPGRADE = true,
            COMMAND_DELETE = true,
            MISSION_FOUND = true,
            BUILD_FARM = true,
            MISSION_DISCOVER = true,
        },
    })
    warrior._s.maxAttackStrength = 12
    warrior._s.combatDamage = 38
    warrior._s.upgradeUnitType = 1
    warrior._s.upgradePrice = 80
    warrior._s.canSwapWithUnitHere = { ["4:5"] = true }

    -- 邻格己方同类战斗单位（换位目标）
    w:addUnit({ owner = 0, id = 2, unitType = "UNIT_WARRIOR", x = 4, y = 5 })
    -- 邻格可见敌军（近战战损预测目标）
    local enemy = w:addUnit({ owner = 1, id = 10, unitType = "UNIT_WARRIOR", x = 6, y = 5 })
    enemy._s.maxDefenseStrength = 8
    enemy._s.combatDamage = 19

    -- 注册 BUILD_FARM 等扩展动作到 w.actionRows（0-based + .n）
    local function addActionRow(row)
        w.actionRows[w.actionRows.n] = row
        w.actionRows.n = w.actionRows.n + 1
    end
    addActionRow({ Type = "BUILD_FARM", BuildType = "BUILD_FARM" })
    addActionRow({ Type = "MISSION_PILLAGE" })
    addActionRow({ Type = "COMMAND_UPGRADE" })
    addActionRow({ Type = "COMMAND_DELETE" })
    addActionRow({ Type = "MISSION_FOUND" })
    addActionRow({ Type = "MISSION_DISCOVER" })

    local ctx = CAB_Collector.BuildUnitContextAndCandidates(0, warrior:GetID(), 2)
    isNil(ctx.error)

    local melee = findCandidateByType(ctx.candidate_actions, "MELEE_ATTACK")
    eq(#melee, 1, "应枚举 1 条 MELEE_ATTACK")
    eq(melee[1].combat_preview.predicted_defender_damage, 38, "精确我方对敌预测伤")
    eq(melee[1].combat_preview.predicted_attacker_damage, 19, "精确敌方反击预测伤")
    eq(melee[1].combat_preview.attacker_strength, 12, "有效攻击力")
    eq(melee[1].combat_preview.defender_strength, 8, "有效防御力")

    eq(#findCandidateByType(ctx.candidate_actions, "FOUND_CITY"), 1, "应枚举 FOUND_CITY")
    eq(#findCandidateByType(ctx.candidate_actions, "PILLAGE"), 1, "应枚举 PILLAGE")
    eq(#findCandidateByType(ctx.candidate_actions, "DELETE"), 1, "应枚举 DELETE")
    eq(#findCandidateByType(ctx.candidate_actions, "GREAT_SCIENTIST_DISCOVER"), 1, "应枚举 GREAT_SCIENTIST_DISCOVER")
    eq(#findCandidateByType(ctx.candidate_actions, "SWAP_UNITS"), 1, "应枚举相邻 SWAP_UNITS")

    local upg = findCandidateByType(ctx.candidate_actions, "UPGRADE")
    eq(#upg, 1, "应枚举 UPGRADE")
    eq(upg[1].upgrade_cost, 80, "UPGRADE 附带 upgrade_cost")

    local bld = findCandidateByType(ctx.candidate_actions, "BUILD_IMPROVEMENT")
    eq(#bld, 1, "应枚举 BUILD_IMPROVEMENT")
    eq(bld[1].build_type, "BUILD_FARM", "附带 build_type")
end)

-- =============================================================================
-- WPA-07：ExecuteUnitMission A 类任务（建城 / 改良 / 掠夺 / 升级 / 解散 / 唤醒）
-- =============================================================================
test("WPA-07", "ExecuteUnitMission：建城新生城定位、改良、掠夺、升级换 ID 扣费、解散与唤醒闭环", function()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 12,
        height = 12,
        players = { { id = 0, team = 0, name = "Rome", gold = 500 } },
        visibleAll = 0,
    })
    w:show(0, 3, 3)
    w:show(0, 4, 3)
    w:show(0, 5, 3)

    -- 补充 GameInfo.Builds 与 w.actionRows（0-based + .n）
    local savedGI = GameInfo
    GameInfo = setmetatable({
        Builds = buildMockGameInfoList({
            { ID = 0, Type = "BUILD_FARM" },
        }),
    }, { __index = savedGI })
    local function addActionRow(row)
        w.actionRows[w.actionRows.n] = row
        w.actionRows.n = w.actionRows.n + 1
    end
    addActionRow({ Type = "MISSION_FOUND" })
    addActionRow({ Type = "BUILD_FARM", BuildType = "BUILD_FARM" })
    addActionRow({ Type = "MISSION_PILLAGE" })
    addActionRow({ Type = "COMMAND_UPGRADE" })
    addActionRow({ Type = "COMMAND_DELETE" })
    addActionRow({ Type = "COMMAND_WAKE" })

    truthy(CAB_Executor.Initialize(), "Initialize 应成功")

    -- 1. FOUND_CITY：发包后模拟开拓者消失并新建城市
    local settler = w:addUnit({
        owner = 0, id = 10, unitType = "UNIT_WARRIOR", x = 3, y = 3,
        canHandleActions = { MISSION_FOUND = true },
    })
    local okF, errF, ctxF = CAB_Executor.ExecuteUnitMission(0, 10, "FOUND_CITY", {})
    truthy(okF, "FOUND_CITY 应成功：" .. tostring(errF))
    eq(ctxF.settlementKind, "UNIT_MISSION")
    truthy(CAB_Executor.IsSettlementBusy(ctxF), "建城未落地前 IsSettlementBusy 应为 true")
    -- 模拟跨帧建城落地
    settler._s.dead = true
    local newCity = w:addCity({ owner = 0, id = 77, name = "Antium", x = 3, y = 3 })
    falsy(CAB_Executor.IsSettlementBusy(ctxF), "新建城市落地后 IsSettlementBusy 应为 false")
    local resF = CAB_Executor.FinalizeActionSettlement(ctxF, 120)
    truthy(resF.applied and resF.unit_consumed)
    eq(resF.founded_city_id, 77, "应精准差分定位新建城市 ID=77")
    eq(resF.founded_city.name, "Antium")

    -- 2. BUILD_IMPROVEMENT（含未知 build_type 零写入拦截）
    local worker = w:addUnit({
        owner = 0, id = 11, unitType = "UNIT_WORKER", x = 4, y = 3,
        canHandleActions = { BUILD_FARM = true },
    })
    local okBadB = CAB_Executor.ExecuteUnitMission(0, 11, "BUILD_IMPROVEMENT", { build_type = "BUILD_INVALID_XYZ" })
    falsy(okBadB, "未知 build_type 必须拒绝")
    local okB, errB, ctxB = CAB_Executor.ExecuteUnitMission(0, 11, "BUILD_IMPROVEMENT", { build_type = "BUILD_FARM" })
    truthy(okB, "BUILD_FARM 应成功：" .. tostring(errB))
    local resB = CAB_Executor.FinalizeActionSettlement(ctxB, 100)
    eq(resB.build_type, "BUILD_FARM")
    notNil(resB.plot_after)

    -- 3. UPGRADE（旧单位消耗 + 同格新 ID 进阶单位 + 扣金币）
    local uOld = w:addUnit({
        owner = 0, id = 12, unitType = "UNIT_WARRIOR", x = 5, y = 3,
        canHandleActions = { COMMAND_UPGRADE = true },
    })
    uOld._s.upgradeUnitType = 1
    local okUp, errUp, ctxUp = CAB_Executor.ExecuteUnitMission(0, 12, "UPGRADE", {})
    truthy(okUp, "UPGRADE 应成功：" .. tostring(errUp))
    uOld._s.dead = true
    w:addUnit({ owner = 0, id = 88, unitType = "UNIT_ARCHER", x = 5, y = 3 })
    w:setPlayer(0, { gold = 420 })
    local resUp = CAB_Executor.FinalizeActionSettlement(ctxUp, 90)
    truthy(resUp.applied)
    falsy(resUp.unit_consumed, "升级替换出新单位时 unit_consumed 应为 false")
    eq(resUp.upgraded_unit_id, 88, "应定位新进阶单位 ID=88")
    eq(resUp.gold_spent, 80, "应准确回读扣费 80 金")

    -- 4. DELETE（允许 moves == 0 执行）与 WAKE
    local uDel = w:addUnit({
        owner = 0, id = 13, unitType = "UNIT_WARRIOR", x = 5, y = 4, moves = 0,
        canHandleActions = { COMMAND_DELETE = true, COMMAND_WAKE = true },
    })
    local okWk, errWk, ctxWk = CAB_Executor.ExecuteUnitMission(0, 13, "WAKE", {})
    truthy(okWk, "0 移动力单位应允许 WAKE：" .. tostring(errWk))
    local okDel, errDel, ctxDel = CAB_Executor.ExecuteUnitMission(0, 13, "DELETE", {})
    truthy(okDel, "0 移动力单位应允许 DELETE：" .. tostring(errDel))
    uDel._s.dead = true
    local resDel = CAB_Executor.FinalizeActionSettlement(ctxDel, 50)
    truthy(resDel.applied and resDel.unit_consumed)
    GameInfo = savedGI
end)

-- =============================================================================
-- WPA-08：ExecuteUnitMission B 类目标格任务、NUKE 2 格宣战护栏与伟人技能
-- =============================================================================
test("WPA-08", "ExecuteUnitMission：目标格任务（REBASE/SWAP/NUKE 2 格宣战护栏）与伟人技能", function()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 16,
        height = 16,
        players = {
            { id = 0, team = 0, name = "Rome", gold = 500, faith = 100 },
            { id = 1, team = 1, name = "NeutralNeighbor" }, -- 未宣战中立邻居
        },
        visibleAll = 0,
    })
    for x = 4, 10 do
        for y = 4, 10 do
            w:show(0, x, y)
        end
    end

    -- 确保 MissionTypes 包含目标格任务枚举
    MissionTypes.MISSION_REBASE = MissionTypes.MISSION_REBASE or 21
    MissionTypes.MISSION_NUKE = MissionTypes.MISSION_NUKE or 22
    MissionTypes.MISSION_SWAP_UNITS = MissionTypes.MISSION_SWAP_UNITS or 23
    w.actionRows[w.actionRows.n] = { Type = "MISSION_DISCOVER" }
    w.actionRows.n = w.actionRows.n + 1

    truthy(CAB_Executor.Initialize(), "Initialize 应成功")

    -- 1. NUKE 2 格溅射半径宣战护栏：目标 (7,7)，中立单位在 (8,7)（距核爆中心 1 格 <= 2）
    local nuke = w:addUnit({ owner = 0, id = 20, unitType = "UNIT_WARRIOR", x = 5, y = 5 })
    nuke._s.canNukeAt = { ["7:7"] = true }
    w:addUnit({ owner = 1, id = 99, unitType = "UNIT_WARRIOR", x = 8, y = 7 })

    local okNukeDeny, errNukeDeny = CAB_Executor.ExecuteUnitMission(0, 20, "NUKE", { target_x = 7, target_y = 7, allow_declare_war = false })
    falsy(okNukeDeny, "核爆 2 格内存在中立单位且 allow_declare_war=false 时必须拦截")
    truthy(tostring(errNukeDeny):find("neutral", 1, true) ~= nil, "报错应指出中立势力")

    local okNukeAllow, errNukeAllow, ctxNuke = CAB_Executor.ExecuteUnitMission(0, 20, "NUKE", { target_x = 7, target_y = 7, allow_declare_war = true })
    truthy(okNukeAllow, "allow_declare_war=true 时应显式宣战并放行 NUKE：" .. tostring(errNukeAllow))
    local resNuke = CAB_Executor.FinalizeActionSettlement(ctxNuke, 200)
    truthy(resNuke.war_declared, "结算结果应记录 war_declared = true")

    -- 2. 大科学家消耗技能（GREAT_SCIENTIST_DISCOVER）
    local gs = w:addUnit({
        owner = 0, id = 21, unitType = "UNIT_WARRIOR", x = 5, y = 6,
        canHandleActions = { MISSION_DISCOVER = true },
    })
    local okGs, errGs, ctxGs = CAB_Executor.ExecuteUnitMission(0, 21, "GREAT_SCIENTIST_DISCOVER", {})
    truthy(okGs, "GREAT_SCIENTIST_DISCOVER 应成功：" .. tostring(errGs))
    gs._s.dead = true
    local resGs = CAB_Executor.FinalizeActionSettlement(ctxGs, 110)
    truthy(resGs.applied and resGs.unit_consumed)
    notNil(resGs.end_turn_status, "伟人技能结算应回传最新 end_turn_status")
end)

-- =============================================================================
-- WPA-09：CAB_Dispatcher 5 项新 RPC 路由、AI 回合白名单门控与生产源码零 _G 审计
-- =============================================================================
test("WPA-09", "CAB_Dispatcher：5 项新 RPC 路由、AI 回合 4 项白名单放行与生产 Lua 零 _G 审计", function()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 8,
        height = 8,
        players = { { id = 0, team = 0, name = "Rome", gold = 300 } },
        visibleAll = 0,
    })
    w:show(0, 2, 2)
    w.actionRows[w.actionRows.n] = { Type = "MISSION_SLEEP" }
    w.actionRows.n = w.actionRows.n + 1
    local u = w:addUnit({
        owner = 0, id = 30, unitType = "UNIT_WARRIOR", x = 2, y = 2,
        canHandleActions = { MISSION_SLEEP = true },
    })

    -- 构造轻量内存 CAB_ExternalIO 桩与最小元数据 GameInfo 表
    local savedGI = GameInfo
    GameInfo = setmetatable({
        GameSpeeds = buildMockGameInfoList({ { ID = 1, Type = "GAMESPEED_STANDARD" } }),
        HandicapInfos = buildMockGameInfoList({ { ID = 4, Type = "HANDICAP_KING" } }),
        Eras = buildMockGameInfoList({ { ID = 0, Type = "ERA_ANCIENT" } }),
        Victories = buildMockGameInfoList({ { ID = 0, Type = "VICTORY_DOMINATION" } }),
        Civilizations = buildMockGameInfoList({ { ID = 0, Type = "CIVILIZATION_ROME" } }),
        Leaders = buildMockGameInfoList({ { ID = 0, Type = "LEADER_AUGUSTUS" } }),
        Leader_Traits = buildMockGameInfoList({}),
        Traits = buildMockGameInfoList({}),
        Technology_PrereqTechs = buildMockGameInfoList({}),
        Builds = buildMockGameInfoList({}),
        Routes = buildMockGameInfoList({}),
    }, { __index = savedGI })

    local responses = {}
    CAB_ExternalIO = {
        Initialize = function() return true end,
        WritePayload = function() return true end,
        ReadPayload = function() return nil end,
        PushTurnOverview = function() return true end,
        WriteHeartbeat = function() return true end,
        PollIncomingRequest = function() return nil end,
        SendRpcResponse = function(reqId, ok, data, err)
            responses[reqId] = { ok = ok, data = data, err = err }
            return true
        end,
    }

    truthy(CAB_Dispatcher.Initialize(), "CAB_Dispatcher.Initialize 应成功")

    -- 1. AI 回合门控：4 项新只读方法放行，execute_unit_mission 拦截
    CAB_Dispatcher.OnActivePlayerTurnEnd()
    CAB_Dispatcher.OnExternalRequestReceived({ req_id = 101, method = "get_game_metadata", params = {} })
    CAB_Dispatcher.OnExternalRequestReceived({ req_id = 102, method = "get_explored_map", params = { page = 1, page_size = 10 } })
    CAB_Dispatcher.OnExternalRequestReceived({ req_id = 103, method = "get_notifications", params = {} })
    CAB_Dispatcher.OnExternalRequestReceived({ req_id = 104, method = "get_tech_tree", params = {} })
    CAB_Dispatcher.OnExternalRequestReceived({ req_id = 105, method = "execute_unit_mission", params = { unit_id = 30, mission_category = "SLEEP" } })

    truthy(responses[101] and responses[101].ok, "AI 回合应放行 get_game_metadata")
    truthy(responses[102] and responses[102].ok, "AI 回合应放行 get_explored_map")
    truthy(responses[103] and responses[103].ok, "AI 回合应放行 get_notifications")
    truthy(responses[104] and responses[104].ok, "AI 回合应放行 get_tech_tree")
    falsy(responses[105] and responses[105].ok, "AI 回合必须拦截 execute_unit_mission")

    -- 2. 活动回合执行 execute_unit_mission 并经 OnFrameUpdate 完成帧结算
    CAB_Dispatcher.OnActivePlayerTurnStart()
    CAB_Dispatcher.OnExternalRequestReceived({
        req_id = 106,
        method = "execute_unit_mission",
        params = { unit_id = 30, mission_category = "SLEEP" },
    })
    eq(CAB_Dispatcher.GetRuntimeState().bridge_state, "WAITING_SETTLEMENT", "应切入 WAITING_SETTLEMENT")
    CAB_Dispatcher.OnFrameUpdate(0.15)
    truthy(responses[106] and responses[106].ok, "execute_unit_mission 帧结算应成功回写")
    eq(responses[106].data.mission_category, "SLEEP")

    -- 3. 静态红线审计：WP-A 修改的 4 个生产 Lua 文件严禁出现 _G 索引（Civ5 UI 沙箱 _G == nil）
    local prodFiles = {
        "mod/Lua/CAB_Collector_Core.lua",
        "mod/Lua/CAB_Collector_Tactical.lua",
        "mod/Lua/CAB_Executor_Unit.lua",
        "mod/Lua/CAB_Dispatcher.lua",
    }
    for _, relpath in ipairs(prodFiles) do
        local src, readErr = __py_read_file(relpath)
        truthy(src ~= nil, "读取失败：" .. tostring(readErr))
        -- 去除单行注释后检查是否引用 _G
        local codeOnly = src:gsub("%-%-[^\n]*", "")
        falsy(codeOnly:find("[^%w_]_G[^%w_]") ~= nil or codeOnly:find("^_G[^%w_]") ~= nil,
            relpath .. " 生产代码严禁索引 _G（Civ5 UI 沙箱中 _G == nil）")
    end
    GameInfo = savedGI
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
