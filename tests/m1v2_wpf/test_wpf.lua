-- =============================================================================
-- 文件：tests/m1v2_wpf/test_wpf.lua
-- 职责：M1-V2 WP-F（超人类后台评判与训练特权通道 Oracle Eval Channel）
--       离线专项验收测试套件（WPF-01 ~ WPF-06）。
--       验证默认关闭 Fail-Closed 隔离、开启态无迷雾全文明真值与外交态度采集、
--       全图宏观摘要与城市/单位/城邦裁剪截断、AI 回合白名单放行、终态胜负特征、
--       以及开启 Oracle 通道时常规采集通道 100% 严守迷雾红线零污染。
-- =============================================================================

local S = CAB_TEST_STUBS
assert(type(S) == "table", "engine_stubs.lua must be loaded before test_wpf.lua")

local results = {}
local passedCount = 0
local failedCount = 0

local function fail(msg)
    error({ __assert = true, msg = tostring(msg) }, 0)
end

local function truthy(cond, msg)
    if not cond then
        fail(msg or "expected truthy value")
    end
end

local function falsy(cond, msg)
    if cond then
        fail(msg or "expected falsy value")
    end
end

local function eq(actual, expected, msg)
    if actual ~= expected then
        fail(string.format("%s: expected=%s actual=%s", tostring(msg or "eq"), tostring(expected), tostring(actual)))
    end
end

local function ensureModulesLoaded()
    if CAB_Config == nil then include("CAB_Config") end
    if CAB_Collector == nil then include("CAB_InfoCollector") end
    if CAB_Executor == nil then include("CAB_TaskExecutor") end
    if CAB_Dispatcher == nil then include("CAB_Dispatcher") end
end

local function makeGameInfoTable(rows)
    local t = {}
    for i, r in ipairs(rows) do
        local id = r.ID ~= nil and r.ID or (i - 1)
        r.ID = id
        t[id] = r
        if r.Type ~= nil then
            t[r.Type] = r
        end
    end
    setmetatable(t, {
        __call = function()
            local idx = 0
            return function()
                idx = idx + 1
                return rows[idx]
            end
        end,
    })
    return t
end

-- -----------------------------------------------------------------------------
-- 构造有状态 WP-F 综合世界环境：
--   0: 中国（人类玩家，得分 260，军力 12000，已遇 1，未遇 2，未遇城邦 22）
--   1: 俄罗斯（已遇主要文明，得分 220，军力 9000，与 0 交战，隐藏态度 WAR）
--   2: 巴西（未遇主要文明，得分 410，军力 25000，隐藏态度 DECEPTIVE，用于验真无迷雾采集与常规通道脱敏）
--  22: 墨尔本（未遇城邦，盟友为 2）
-- -----------------------------------------------------------------------------
local g_IoResponses = {}
local g_IsTurnActive = true
local g_UnfoggedTouchCount = 0

local function setupWorldEnv(opts)
    opts = opts or {}
    ensureModulesLoaded()
    S.newWorld({
        width = 8,
        height = 6,
        turn = 145,
        players = {
            { id = 0, team = 0, name = "Wu Zetian", civ = "China", gold = 850 },
        },
        visibleAll = -1,
    })
    g_IoResponses = {}
    g_IsTurnActive = true
    g_UnfoggedTouchCount = 0

    CAB_ExternalIO = {
        Initialize = function() return true, nil end,
        WritePayload = function() return true, nil end,
        ReadPayload = function() return nil, nil end,
        PushTurnOverview = function() return true, nil end,
        WriteHeartbeat = function() return true, nil end,
        SendRpcResponse = function(reqId, ok, data, errMsg, isAsync)
            g_IoResponses[reqId] = {
                ok = ok,
                data = data,
                error = errMsg,
                is_async = isAsync,
            }
            return true, nil
        end,
        PollIncomingRequest = function() return nil end,
    }

    GameDefines = GameDefines or {}
    GameDefines.MAX_MAJOR_CIVS = 22
    GameDefines.MAX_CIV_PLAYERS = 63
    GameDefines.MAX_HIT_POINTS = 100
    GameDefines.MAX_CITY_HIT_POINTS = 200
    GameDefines.MOVE_DENOMINATOR = 60

    GameStateTypes = {
        GAMESTATE_ON = 0,
        GAMESTATE_OVER = 1,
    }

    MajorCivApproachTypes = {
        MAJOR_CIV_APPROACH_WAR = 0,
        MAJOR_CIV_APPROACH_HOSTILE = 1,
        MAJOR_CIV_APPROACH_DECEPTIVE = 2,
        MAJOR_CIV_APPROACH_GUARDED = 3,
        MAJOR_CIV_APPROACH_AFRAID = 4,
        MAJOR_CIV_APPROACH_FRIENDLY = 5,
        MAJOR_CIV_APPROACH_NEUTRAL = 6,
    }

    GameInfoTypes = {
        TECH_WRITING = 0,
        TECH_BRONZE_WORKING = 1,
        TECH_POTTERY = 2,
        IMPROVEMENT_BARBARIAN_CAMP = 10,
        PROJECT_APOLLO_PROGRAM = 100,
        PROJECT_SS_COCKPIT = 101,
        PROJECT_SS_STASIS_CHAMBER = 102,
        PROJECT_SS_ENGINE = 103,
        PROJECT_SS_BOOSTER = 104,
        VICTORY_DOMINATION = 0,
        VICTORY_SPACE_RACE = 1,
        VICTORY_CULTURAL = 2,
        VICTORY_DIPLOMATIC = 3,
        VICTORY_TIME = 4,
    }

    GameInfo = {
        Technologies = makeGameInfoTable({
            { ID = 0, Type = "TECH_WRITING", Description = "Writing" },
            { ID = 1, Type = "TECH_BRONZE_WORKING", Description = "Bronze Working" },
            { ID = 2, Type = "TECH_POTTERY", Description = "Pottery" },
        }),
        Policies = makeGameInfoTable({
            { ID = 0, Type = "POLICY_TRADITION" },
            { ID = 1, Type = "POLICY_LIBERTY" },
            { ID = 2, Type = "POLICY_HONOR" },
        }),
        Eras = makeGameInfoTable({
            { ID = 0, Type = "ERA_ANCIENT" },
            { ID = 1, Type = "ERA_CLASSICAL" },
            { ID = 2, Type = "ERA_MEDIEVAL" },
        }),
        Victories = makeGameInfoTable({
            { ID = 0, Type = "VICTORY_DOMINATION" },
            { ID = 1, Type = "VICTORY_SPACE_RACE" },
            { ID = 2, Type = "VICTORY_CULTURAL" },
            { ID = 3, Type = "VICTORY_DIPLOMATIC" },
            { ID = 4, Type = "VICTORY_TIME" },
        }),
        Units = makeGameInfoTable({
            { ID = 0, Type = "UNIT_WARRIOR" },
            { ID = 1, Type = "UNIT_WORKER" },
            { ID = 2, Type = "UNIT_KNIGHT" },
        }),
        Features = makeGameInfoTable({
            { ID = 0, Type = "FEATURE_FOREST", NaturalWonder = false },
            { ID = 1, Type = "FEATURE_CRATER", NaturalWonder = true },
        }),
    }

    -- 构造 8x6 = 48 格地图（仅前 12 格对玩家 0 已探索，其余 36 格黑雾）
    local plots = {}
    for idx = 0, 47 do
        local px = idx % 8
        local py = math.floor(idx / 8)
        local isWater = (idx >= 36)
        local ownerId = -1
        if idx < 10 then
            ownerId = 0
        elseif idx < 18 then
            ownerId = 1
        elseif idx < 32 then
            ownerId = 2
        end
        local impId = (idx == 20 or idx == 25) and 10 or -1
        local featId = (idx == 28) and 1 or -1
        local revealed0 = (idx < 12)
        plots[idx] = {
            GetX = function() return px end,
            GetY = function() return py end,
            IsWater = function() return isWater end,
            IsRevealed = function(_, tid) return tid == 0 and revealed0 end,
            IsVisible = function(_, tid) return tid == 0 and (idx < 6) end,
            GetImprovementType = function()
                if not revealed0 then
                    g_UnfoggedTouchCount = g_UnfoggedTouchCount + 1
                end
                return impId
            end,
            GetFeatureType = function() return featId end,
            GetOwner = function() return ownerId end,
            GetTerrainType = function() return 0 end,
            GetPlotType = function() return isWater and 3 or 2 end,
            GetResourceType = function() return -1 end,
            GetNumResource = function() return 0 end,
            GetRouteType = function() return -1 end,
            IsRoutePillaged = function() return false end,
            IsImprovementPillaged = function() return false end,
            IsCity = function() return false end,
            GetPlotCity = function() return nil end,
            GetNumUnits = function() return 0 end,
            GetYield = function() return 1 end,
        }
    end
    Map = {
        GetGridSize = function() return 8, 6 end,
        GetNumPlots = function() return 48 end,
        GetPlotByIndex = function(i) return plots[i] end,
        GetPlot = function(x, y)
            if x < 0 or x >= 8 or y < 0 or y >= 6 then return nil end
            return plots[y * 8 + x]
        end,
    }

    local function makeTeam(teamId, metSet, warSet, techSet, projects)
        local tt = {
            HasTech = function(_, techId) return techSet[techId] == true end,
        }
        return {
            GetID = function() return teamId end,
            IsHasMet = function(_, otherTeam) return metSet[otherTeam] == true end,
            IsAtWar = function(_, otherTeam) return warSet[otherTeam] == true end,
            GetTeamTechs = function() return tt end,
            GetProjectCount = function(_, projId) return (projects and projects[projId]) or 0 end,
        }
    end

    Teams = {
        [0] = makeTeam(0, { [1] = true }, { [1] = true }, { [0] = true, [1] = true }, {}),
        [1] = makeTeam(1, { [0] = true }, { [0] = true }, { [0] = true }, {}),
        [2] = makeTeam(2, {}, {}, { [0] = true, [1] = true, [2] = true }, { [100] = 1, [101] = 1, [104] = 2 }),
        [22] = makeTeam(22, {}, {}, {}, {}),
    }

    local function makeUnit(uid, uTypeId, x, y, hp, isCombat, str)
        return {
            GetID = function() return uid end,
            GetUnitType = function() return uTypeId end,
            GetX = function() return x end,
            GetY = function() return y end,
            IsDead = function() return false end,
            IsDelayedDeath = function() return false end,
            GetMaxHitPoints = function() return 100 end,
            GetDamage = function() return 100 - hp end,
            IsCombatUnit = function() return isCombat end,
            GetBaseCombatStrength = function() return str end,
            GetBaseRangedCombatStrength = function() return 0 end,
        }
    end

    local function makeCity(cid, name, x, y, pop, isCap, isOrigCap)
        return {
            GetID = function() return cid end,
            GetName = function() return name end,
            GetX = function() return x end,
            GetY = function() return y end,
            GetPopulation = function() return pop end,
            IsCapital = function() return isCap end,
            IsOriginalCapital = function() return isOrigCap end,
            IsPuppet = function() return false end,
            GetMaxHitPoints = function() return 200 end,
            GetDamage = function() return 0 end,
            GetStrengthValue = function() return 28 end,
        }
    end

    local function iterList(arr)
        local i = 0
        return function()
            i = i + 1
            return arr[i]
        end
    end

    local function makePlayer(cfg)
        local cities = cfg.cities or {}
        local units = cfg.units or {}
        local p = {
            GetID = function() return cfg.id end,
            GetTeam = function() return cfg.team end,
            IsAlive = function() return cfg.alive ~= false end,
            IsEverAlive = function() return true end,
            IsHuman = function() return cfg.isHuman == true end,
            IsTurnActive = function() return g_IsTurnActive end,
            GetName = function() return cfg.leader end,
            GetCivilizationShortDescription = function() return cfg.civ end,
            GetCurrentEra = function() return cfg.era or 1 end,
            GetGold = function() return cfg.gold or 0 end,
            CalculateGoldRate = function() return cfg.gpt or 0 end,
            CalculateGrossGold = function() return (cfg.gpt or 0) + 10 end,
            GetScience = function() return cfg.science or 0 end,
            GetTotalJONSCulturePerTurn = function() return cfg.culture or 0 end,
            GetFaith = function() return cfg.faith or 0 end,
            GetTotalFaithPerTurn = function() return cfg.fpt or 0 end,
            GetTourism = function() return cfg.tourism or 0 end,
            GetHappiness = function() return cfg.happiness or 10 end,
            GetExcessHappiness = function() return cfg.excessHappiness or 4 end,
            GetGoldenAgeTurns = function() return cfg.gaTurns or 0 end,
            GetRealPopulation = function() return cfg.realPop or 100000 end,
            GetNumPlots = function() return cfg.numPlots or 10 end,
            GetMilitaryMight = function() return cfg.might or 1000 end,
            GetNumPolicies = function() return cfg.policies or 2 end,
            GetNumWorldWonders = function() return cfg.wonders or 0 end,
            GetScore = function() return cfg.score or 100 end,
            GetScoreFromCities = function() return 40 end,
            GetScoreFromPopulation = function() return 30 end,
            GetScoreFromLand = function() return 20 end,
            GetScoreFromWonders = function() return (cfg.wonders or 0) * 25 end,
            GetScoreFromTechs = function() return 24 end,
            GetScoreFromFutureTech = function() return 0 end,
            GetScoreFromPolicies = function() return 12 end,
            GetScoreFromReligion = function() return 10 end,
            GetScoreFromGreatWorks = function() return 8 end,
            GetNumCivsInfluentialOn = function() return cfg.influential or 0 end,
            CalculateTotalYield = function() return 20 end,
            GetNumCities = function() return #cities end,
            GetNumUnits = function() return #units end,
            Cities = function() return iterList(cities) end,
            Units = function() return iterList(units) end,
            IsDoF = function(_, otherId) return cfg.dofWith == otherId end,
            IsDenouncedPlayer = function(_, otherId) return cfg.denounced == otherId end,
            GetApproachTowardsUsGuess = function(_, otherId)
                return (cfg.approachGuess and cfg.approachGuess[otherId]) or -1
            end,
            GetAlly = function() return cfg.allyId or -1 end,
            GetMinorCivFriendshipWithMajor = function() return cfg.influence or 0 end,
        }
        if not opts.omitTrueApproach then
            p.GetMajorCivApproach = function(_, otherId)
                return (cfg.trueApproach and cfg.trueApproach[otherId]) or -1
            end
        end
        return p
    end

    local p2Units = {
        makeUnit(201, 2, 5, 3, 100, true, 20),
        makeUnit(202, 2, 6, 3, 85, true, 20),
        makeUnit(203, 1, 6, 4, 100, false, 0),
        makeUnit(204, 0, 7, 4, 90, true, 8),
    }

    Players = {
        [0] = makePlayer({
            id = 0, team = 0, isHuman = true, leader = "Wu Zetian", civ = "China",
            era = 1, gold = 850, gpt = 32, science = 45, culture = 24, faith = 180, fpt = 12,
            tourism = 6, happiness = 14, excessHappiness = 5, gaTurns = 3,
            realPop = 320000, numPlots = 10, might = 12000, policies = 4, wonders = 1, score = 260,
            cities = { makeCity(8192, "Beijing", 1, 1, 8, true, true) },
            units = { makeUnit(101, 0, 1, 2, 100, true, 8) },
            approachGuess = { [1] = 0, [2] = -1 },
        }),
        [1] = makePlayer({
            id = 1, team = 1, isHuman = false, leader = "Catherine", civ = "Russia",
            era = 1, gold = 420, gpt = 15, science = 30, culture = 18, faith = 60, fpt = 4,
            tourism = 2, happiness = 10, excessHappiness = 2,
            realPop = 210000, numPlots = 8, might = 9000, policies = 3, wonders = 0, score = 220,
            cities = { makeCity(9001, "Moscow", 4, 1, 6, true, true) },
            units = { makeUnit(151, 0, 3, 1, 75, true, 8) },
            trueApproach = { [0] = 0 },
        }),
        [2] = makePlayer({
            id = 2, team = 2, isHuman = false, leader = "Pedro II", civ = "Brazil",
            era = 2, gold = 1600, gpt = 68, science = 95, culture = 55, faith = 310, fpt = 20,
            tourism = 28, happiness = 20, excessHappiness = 11, gaTurns = 8,
            realPop = 750000, numPlots = 14, might = 25000, policies = 7, wonders = 3, score = 410,
            influential = 1,
            cities = {
                makeCity(9501, "Rio de Janeiro", 6, 3, 12, true, true),
                makeCity(9502, "Sao Paulo", 7, 3, 7, false, false),
            },
            units = p2Units,
            trueApproach = { [0] = 2 },
        }),
        [22] = makePlayer({
            id = 22, team = 22, isHuman = false, leader = "Melbourne", civ = "Melbourne",
            allyId = 2, influence = 15,
            cities = { makeCity(9901, "Melbourne", 7, 5, 5, true, true) },
            units = { makeUnit(901, 0, 7, 4, 100, true, 8) },
        }),
    }

    local mockLeague = {
        GetRemainingVotesForMember = function(_, pid)
            if pid == 2 then return 6 elseif pid == 0 then return 4 else return 2 end
        end,
        GetSpentVotesForMember = function() return 0 end,
    }

    Game = {
        GetActivePlayer = function() return 0 end,
        GetGameTurn = function() return 145 end,
        GetMaxTurns = function() return 500 end,
        GetGameState = function() return opts.gameState or 0 end,
        GetWinner = function() return opts.winnerTeamId ~= nil and opts.winnerTeamId or -1 end,
        GetVictory = function() return opts.victoryId ~= nil and opts.victoryId or -1 end,
        IsVictoryValid = function() return true end,
        IsUnitedNationsActive = function() return false end,
        GetVotesNeededForDiploVictory = function() return 0 end,
        GetActiveLeague = function() return mockLeague end,
    }

    CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL = (opts.enableOracle == true)
    truthy(CAB_Dispatcher.Initialize(), "CAB_Dispatcher.Initialize should succeed")
end

local function callRpc(reqId, method, params)
    g_IoResponses[reqId] = nil
    CAB_Dispatcher.OnExternalRequestReceived({
        req_id = reqId,
        method = method,
        params = params or {},
    })
    local resp = g_IoResponses[reqId]
    truthy(resp ~= nil, "RPC should produce response for " .. tostring(method))
    return resp
end

local function test(id, title, fn)
    local ok, err = pcall(fn)
    if ok then
        passedCount = passedCount + 1
        table.insert(results, { id = id, title = title, ok = true })
    else
        failedCount = failedCount + 1
        local msg = type(err) == "table" and err.msg or tostring(err)
        table.insert(results, { id = id, title = title, ok = false, err = msg })
    end
end

-- =============================================================================
-- 用例集：WPF-01 ~ WPF-06
-- =============================================================================

test("WPF-01", "默认关闭 Fail-Closed 物理隔离：直调与 RPC 均拒绝且零无迷雾探测", function()
    ensureModulesLoaded()
    -- 首先核验默认加载配置本身即为 false
    eq(CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL, false, "默认 ENABLE_ORACLE_EVAL_CHANNEL 应为 false")

    setupWorldEnv({ enableOracle = false })

    local direct = CAB_Collector.GetOracleEvalSnapshot(0, {})
    eq(direct.error, "Oracle eval channel is disabled", "直调应返回禁用错误")
    eq(g_UnfoggedTouchCount, 0, "关闭态直调不得访问任何黑雾地块")

    local rpc = callRpc(901, "get_oracle_eval_snapshot", {})
    falsy(rpc.ok, "关闭态 RPC 应返回 ok=false")
    eq(rpc.error, "Oracle eval channel is disabled", "关闭态 RPC 错误文案应严格匹配")
    eq(g_UnfoggedTouchCount, 0, "关闭态 RPC 不得访问任何黑雾地块")

    -- 非布尔真值（如字符串/数字）亦必须 Fail-Closed 拦截
    CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL = "true"
    local rpcStr = callRpc(902, "get_oracle_eval_snapshot", {})
    falsy(rpcStr.ok, "非布尔值必须 Fail-Closed 拒绝")
    CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL = false
end)

test("WPF-02", "开启态无迷雾主要文明真值采集（含未遇文明与真实外交态度）与 eval_features", function()
    setupWorldEnv({ enableOracle = true })

    local resp = callRpc(910, "get_oracle_eval_snapshot", {})
    truthy(resp.ok, "开启态 RPC 应成功：" .. tostring(resp.error))
    local d = resp.data
    eq(d.oracle_channel, true, "应显式标注 oracle_channel=true")
    eq(d.turn, 145, "turn 应为 145")
    eq(d.active_player_id, 0, "active_player_id 应为 0")

    -- major_civs 按 total_score 降序：[Brazil(410), China(260), Russia(220)]
    eq(#d.major_civs, 3, "应包含全部 3 个存活主要文明（含未遇巴西）")
    eq(d.major_civs[1].player_id, 2, "得分第一应为未遇文明巴西(2)")
    eq(d.major_civs[1].civ_name, "Brazil", "Oracle 通道下未遇文明应暴露真实名称")
    eq(d.major_civs[1].leader_name, "Pedro II", "Oracle 通道下应暴露真实领袖名")
    eq(d.major_civs[1].era_name, "ERA_MEDIEVAL", "时代名应正确解析")
    eq(d.major_civs[1].tech_count, 3, "巴西科技数应为 3")
    eq(d.major_civs[1].policy_count, 7, "巴西政策数应为 7")
    eq(d.major_civs[1].apollo_completed, true, "巴西阿波罗完成态应为 true")
    eq(d.major_civs[1].spaceship_parts_completed, 3, "巴西飞船部件应为 3")
    eq(d.major_civs[1].league_votes, 6, "巴西议会票数应为 6")
    eq(d.major_civs[1].diplomacy_to_active.is_met, false, "巴西对玩家0应为未遇")
    eq(d.major_civs[1].diplomacy_to_active.true_approach_name, "DECEPTIVE", "应采集 AI 隐藏真实态度 DECEPTIVE")

    -- 默认不附带高体积城市/单位/城邦列表
    eq(d.major_civs[1].cities, nil, "默认不导出 cities 明细")
    eq(d.major_civs[1].units, nil, "默认不导出 units 明细")
    eq(d.minor_civs, nil, "默认不导出 minor_civs 明细")

    -- eval_features 聚合特征校验
    local ef = d.eval_features
    eq(ef.alive_major_count, 3, "alive_major_count 应为 3")
    eq(ef.active_score, 260, "active_score 应为 260")
    eq(ef.active_score_rank, 2, "中国总分排名应为第 2")
    eq(ef.score_lead_over_best_rival, -150, "相对最强对手巴西分差应为 -150")
    eq(ef.military_rank, 2, "军力排名应为第 2")
    eq(ef.military_ratio_to_best_rival, 0.48, "相对巴西军力比应为 12000/25000=0.48")
    eq(ef.tech_lead_over_best_rival, -1, "相对巴西科技差应为 2-3=-1")
    eq(ef.active_at_war_major_count, 1, "当前交战主要文明数应为 1（俄罗斯）")
end)

test("WPF-03", "全图无迷雾 map_summary 与可选 cities / units 截断 / minor_civs 裁剪", function()
    setupWorldEnv({ enableOracle = true })

    local resp = callRpc(920, "get_oracle_eval_snapshot", {
        include_map_summary = true,
        include_cities = true,
        include_units = true,
        include_minor_civs = true,
        max_units_per_player = 2,
    })
    truthy(resp.ok, "全量选项 RPC 应成功：" .. tostring(resp.error))
    local d = resp.data

    -- map_summary 校验
    local ms = d.map_summary
    eq(ms.width, 8, "地图宽应为 8")
    eq(ms.height, 6, "地图高应为 6")
    eq(ms.total_plots, 48, "总格数应为 48")
    eq(ms.land_plots, 36, "陆地格应为 36")
    eq(ms.water_plots, 12, "水域格应为 12")
    eq(ms.active_player_revealed_plots, 12, "参考玩家已揭盲应为 12")
    eq(ms.active_player_explored_ratio, 0.25, "探索率应为 0.25")
    eq(ms.barbarian_camp_count, 2, "无迷雾应检出全部 2 个野蛮人营地")
    eq(ms.natural_wonder_count, 1, "无迷雾应检出 1 个自然奇观")
    eq(ms.owner_plot_counts[1].player_id, 2, "领土最大应为巴西(14格)")
    eq(ms.owner_plot_counts[1].plot_count, 14, "巴西领土应为 14 格")

    -- 巴西(player 2) 城市与单位截断验证（共 4 单位，上限 2）
    local brazil = d.major_civs[1]
    eq(#brazil.cities, 2, "巴西应导出 2 座城市")
    eq(brazil.cities[1].name, "Rio de Janeiro", "巴西首都名称应匹配")
    eq(brazil.num_units, 4, "巴西真实单位总数应为 4")
    eq(brazil.combat_unit_count, 3, "巴西战斗单位数应为 3")
    eq(#brazil.units, 2, "max_units_per_player=2 时应截断为 2 条")
    eq(brazil.units_truncated, true, "截断标记应为 true")

    -- 城邦明细验证
    eq(#d.minor_civs, 1, "应导出 1 个存活城邦")
    eq(d.minor_civs[1].player_id, 22, "城邦 ID 应为 22")
    eq(d.minor_civs[1].name, "Melbourne", "城邦名应为 Melbourne")
    eq(d.minor_civs[1].ally_id, 2, "城邦盟友应为巴西(2)")
end)

test("WPF-04", "AI 回合只读白名单放行与非法入参校验", function()
    setupWorldEnv({ enableOracle = true })
    g_IsTurnActive = false
    CAB_Dispatcher.OnActivePlayerTurnEnd()

    -- AI 回合开启态允许只读采集
    local okResp = callRpc(930, "get_oracle_eval_snapshot", { include_map_summary = false })
    truthy(okResp.ok, "AI 回合下开启 Oracle 通道应放行")
    eq(okResp.data.map_summary, nil, "include_map_summary=false 时不返回 map_summary")

    -- 非法参数类型拦截
    local badBool = callRpc(931, "get_oracle_eval_snapshot", { include_cities = "yes" })
    falsy(badBool.ok, "非布尔 include_cities 应被拦截")
    local badMax = callRpc(932, "get_oracle_eval_snapshot", { max_units_per_player = 0 })
    falsy(badMax.ok, "max_units_per_player <= 0 应被拦截")

    -- AI 回合关闭态依然严格拒绝
    CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL = false
    local denied = callRpc(933, "get_oracle_eval_snapshot", {})
    falsy(denied.ok, "AI 回合下关闭 Oracle 通道仍应拒绝")
    eq(denied.error, "Oracle eval channel is disabled", "关闭错误文案一致")
end)

test("WPF-05", "终态胜负特征采集与缺失 GetMajorCivApproach 优雅降级", function()
    setupWorldEnv({
        enableOracle = true,
        gameState = 1,
        winnerTeamId = 0,
        victoryId = 1,
        omitTrueApproach = true,
    })

    local resp = callRpc(940, "get_oracle_eval_snapshot", { include_map_summary = false })
    truthy(resp.ok, "终态且缺失部分 API 时应优雅降级成功")
    local gs = resp.data.game_state
    eq(gs.is_game_over, true, "is_game_over 应为 true")
    eq(gs.state_name, "GAMESTATE_OVER", "state_name 应为 GAMESTATE_OVER")
    eq(gs.winner_team_id, 0, "winner_team_id 应为 0")
    eq(gs.victory_type_name, "VICTORY_SPACE_RACE", "victory_type_name 应为 VICTORY_SPACE_RACE")
    eq(gs.active_player_won, true, "参考玩家所在队伍获胜应为 true")

    -- 缺失 GetMajorCivApproach 时应降级为 -1 / UNKNOWN 而非崩溃
    local brazil = resp.data.major_civs[1]
    eq(brazil.diplomacy_to_active.true_approach_id, -1, "缺失 API 时 true_approach_id 应降级为 -1")
    eq(brazil.diplomacy_to_active.true_approach_name, "UNKNOWN", "缺失 API 时 true_approach_name 应为 UNKNOWN")
end)

test("WPF-06", "常规通道零污染：开启 Oracle 开关时常规采集仍 100% 严守战争迷雾红线", function()
    setupWorldEnv({ enableOracle = true })

    -- 1. 常规 GetVictoryAndDemographics 对未遇文明巴西(2) 必须继续脱敏为 UNKNOWN 且隐藏 player_id
    local regVic = callRpc(950, "get_victory_and_demographics", {})
    truthy(regVic.ok, "常规 get_victory_and_demographics 应成功")
    local topScore = regVic.data.scores[1]
    eq(topScore.total_score, 410, "得分榜第一仍为 410")
    eq(topScore.is_met, false, "巴西在常规通道应标记 is_met=false")
    eq(topScore.player_id, nil, "常规通道不得泄露未遇文明 player_id")
    eq(topScore.civ_name, "UNKNOWN", "常规通道未遇文明名称必须脱敏为 UNKNOWN")
    eq(topScore.leader_name, "UNKNOWN", "常规通道未遇领袖名称必须脱敏为 UNKNOWN")

    -- 2. 常规 GetExploredMapSnapshot 仅返回已探索 12 格，绝不泄露黑雾 36 格
    local regMap = callRpc(951, "get_explored_map", { page = 1, page_size = 100 })
    truthy(regMap.ok, "常规 get_explored_map 应成功")
    eq(regMap.data.revealed_total, 12, "常规全图查询仅应返回参考玩家已揭盲的 12 格")
    eq(#regMap.data.tiles, 12, "常规全图查询 tiles 长度应精确为 12")

    -- 恢复默认关闭态，确保不污染后续用例
    CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL = false
end)

function runAllTests()
    return {
        passed = passedCount,
        failed = failedCount,
        results = results,
    }
end
