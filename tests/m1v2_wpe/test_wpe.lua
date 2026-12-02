-- =============================================================================
-- 文件：tests/m1v2_wpe/test_wpe.lua
-- 职责：M1-V2 WP-E（BNW 特色系统：商路、间谍、世界议会、文化巨作、统计与胜利）
--       离线专项验收测试套件（WPE-01 ~ WPE-08）。
--       基于 tests/m1sub3/engine_stubs.lua 扩展有状态 BNW 世界特色系统桩，
--       全面验证采集层、执行层、异步结算、硬阻塞解除、迷雾脱敏与 AI 回合门控。
-- =============================================================================

local S = CAB_TEST_STUBS
assert(type(S) == "table", "engine_stubs.lua must be loaded before test_wpe.lua")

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
-- 构造有状态 WP-E 综合世界环境（复用 engine_stubs 基础盘面并扩展 BNW 特色系统）
-- 玩家布局：
--   0: 中国（人类玩家，已遇 1、未遇 2、已遇城邦 22）
--   1: 俄罗斯（已遇主要文明，拥有领先科技与挂牌巨作）
--   2: 巴西（未遇主要文明，人口/得分/军事均为世界第一，用于验证 F9 与文化脱敏）
--  22: 墨尔本（已遇城邦，当前盟友为 1，用于验证间谍政变）
-- -----------------------------------------------------------------------------
local g_IoResponses = {}
local g_IsTurnActive = true

local function setupWorldEnv()
    ensureModulesLoaded()
    S.newWorld({
        width = 16,
        height = 16,
        turn = 120,
        players = {
            { id = 0, team = 0, name = "Wu Zetian", civ = "China", gold = 1200 },
        },
        visibleAll = 0,
    })
    g_IoResponses = {}
    g_IsTurnActive = true
    CAB_ExternalIO = {
        Initialize = function() return true, nil end,
        WritePayload = function() return true, nil end,
        ReadPayload = function() return nil, nil end,
        PushTurnOverview = function() return true, nil end,
        WriteHeartbeat = function() return true, nil end,
        SendRpcResponse = function(reqId, ok, data, errMsg)
            table.insert(g_IoResponses, {
                req_id = reqId,
                ok = ok,
                data = data,
                error = errMsg,
            })
            return true, nil
        end,
        PollIncomingRequest = function() return false end,
    }

    GameDefines.MAX_MAJOR_CIVS = 22
    GameDefines.MAX_PLAYERS = 64

    DomainTypes = { DOMAIN_SEA = 0, DOMAIN_AIR = 1, DOMAIN_LAND = 2 }
    YieldTypes = { YIELD_FOOD = 0, YIELD_PRODUCTION = 1, YIELD_GOLD = 2, YIELD_SCIENCE = 3, YIELD_CULTURE = 4, YIELD_FAITH = 5 }
    TradeConnectionTypes = {
        TRADE_CONNECTION_INTERNATIONAL = 0,
        TRADE_CONNECTION_FOOD = 1,
        TRADE_CONNECTION_PRODUCTION = 2,
    }
    InfluenceLevelTypes = {
        INFLUENCE_LEVEL_UNKNOWN = 0,
        INFLUENCE_LEVEL_EXOTIC = 1,
        INFLUENCE_LEVEL_FAMILIAR = 2,
        INFLUENCE_LEVEL_POPULAR = 3,
        INFLUENCE_LEVEL_INFLUENTIAL = 4,
        INFLUENCE_LEVEL_DOMINANT = 5,
    }
    PublicOpinionTypes = {
        PUBLIC_OPINION_CONTENT = 0,
        PUBLIC_OPINION_DISSIDENTS = 1,
        PUBLIC_OPINION_CIVIL_RESISTANCE = 2,
        PUBLIC_OPINION_REVOLUTIONARY_WAVE = 3,
    }
    GameMessageTypes = GameMessageTypes or {}
    GameMessageTypes.GAMEMESSAGE_PUSH_MISSION = 2
    MissionTypes = MissionTypes or {}
    MissionTypes.MISSION_ESTABLISH_TRADE_ROUTE = 40
    MissionTypes.MISSION_CHANGE_TRADE_UNIT_HOME_CITY = 41
    FromUIDiploEventTypes = FromUIDiploEventTypes or {}
    FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_SHARE_INTRIGUE = 19

    GameInfoTypes = GameInfoTypes or {}
    GameInfoTypes.TECH_WRITING = 0
    GameInfoTypes.TECH_EDUCATION = 1
    GameInfoTypes.PROJECT_APOLLO_PROGRAM = 10
    GameInfoTypes.PROJECT_SS_COCKPIT = 11
    GameInfoTypes.PROJECT_SS_STASIS_CHAMBER = 12
    GameInfoTypes.PROJECT_SS_ENGINE = 13
    GameInfoTypes.PROJECT_SS_BOOSTER = 14
    GameInfoTypes.VICTORY_DOMINATION = 0
    GameInfoTypes.VICTORY_SPACE_RACE = 1
    GameInfoTypes.VICTORY_CULTURAL = 2
    GameInfoTypes.VICTORY_DIPLOMATIC = 3
    GameInfoTypes.VICTORY_TIME = 4

    GameInfo = GameInfo or {}
    GameInfo.Units = makeGameInfoTable({
        { ID = 0, Type = "UNIT_WARRIOR", Description = "Warrior" },
        { ID = 1, Type = "UNIT_CARAVAN", Description = "Caravan", Trade = true },
        { ID = 2, Type = "UNIT_CARGO_SHIP", Description = "Cargo Ship", Trade = true },
    })
    GameInfo.Technologies = makeGameInfoTable({
        { ID = 0, Type = "TECH_WRITING", Description = "Writing", Cost = 55 },
        { ID = 1, Type = "TECH_EDUCATION", Description = "Education", Cost = 485 },
        { ID = 2, Type = "TECH_PRINTING_PRESS", Description = "Printing Press", Cost = 780 },
    })
    GameInfo.BuildingClasses = makeGameInfoTable({
        { ID = 0, Type = "BUILDINGCLASS_PALACE", Description = "Palace" },
        { ID = 1, Type = "BUILDINGCLASS_AMPHITHEATER", Description = "Amphitheater" },
        { ID = 2, Type = "BUILDINGCLASS_MUSEUM", Description = "Museum" },
    })
    GameInfo.Buildings = makeGameInfoTable({
        { ID = 0, Type = "BUILDING_PALACE", BuildingClass = "BUILDINGCLASS_PALACE", Description = "Palace", GreatWorkCount = 1, GreatWorkSlotType = "GREAT_WORK_SLOT_ART_ARTIFACT" },
        { ID = 1, Type = "BUILDING_AMPHITHEATER", BuildingClass = "BUILDINGCLASS_AMPHITHEATER", Description = "Amphitheater", GreatWorkCount = 1, GreatWorkSlotType = "GREAT_WORK_SLOT_LITERATURE" },
        { ID = 2, Type = "BUILDING_MUSEUM", BuildingClass = "BUILDINGCLASS_MUSEUM", Description = "Museum", GreatWorkCount = 2, GreatWorkSlotType = "GREAT_WORK_SLOT_ART_ARTIFACT" },
    })
    GameInfo.GreatWorkClasses = makeGameInfoTable({
        { ID = 0, Type = "GREAT_WORK_CLASS_WRITING", Description = "Great Writing" },
        { ID = 1, Type = "GREAT_WORK_CLASS_ART", Description = "Great Art" },
        { ID = 2, Type = "GREAT_WORK_CLASS_ARTIFACT", Description = "Artifact" },
        { ID = 3, Type = "GREAT_WORK_CLASS_MUSIC", Description = "Great Music" },
    })
    GameInfo.GreatWorks = makeGameInfoTable({
        { ID = 0, Type = "GREAT_WORK_ART_OF_WAR", Description = "The Art of War" },
        { ID = 1, Type = "GREAT_WORK_WAR_AND_PEACE", Description = "War and Peace" },
        { ID = 2, Type = "GREAT_WORK_MONA_LISA", Description = "Mona Lisa" },
    })
    GameInfo.Eras = makeGameInfoTable({
        { ID = 0, Type = "ERA_ANCIENT", Description = "Ancient" },
        { ID = 1, Type = "ERA_CLASSICAL", Description = "Classical" },
        { ID = 2, Type = "ERA_RENAISSANCE", Description = "Renaissance" },
    })
    GameInfo.ResolutionDecisions = makeGameInfoTable({
        { ID = 0, Type = "RESOLUTION_DECISION_NONE" },
        { ID = 1, Type = "RESOLUTION_DECISION_YES_OR_NO" },
        { ID = 2, Type = "RESOLUTION_DECISION_MAJOR_CIV_MEMBER" },
    })
    GameInfo.Resolutions = makeGameInfoTable({
        { ID = 0, Type = "RESOLUTION_WORLD_FAIR", Description = "World's Fair", ProposerDecision = "RESOLUTION_DECISION_NONE", VoterDecision = "RESOLUTION_DECISION_YES_OR_NO" },
        { ID = 1, Type = "RESOLUTION_EMBARGO", Description = "Embargo", ProposerDecision = "RESOLUTION_DECISION_MAJOR_CIV_MEMBER", VoterDecision = "RESOLUTION_DECISION_YES_OR_NO" },
        { ID = 2, Type = "RESOLUTION_ARTS_FUNDING", Description = "Arts Funding", ProposerDecision = "RESOLUTION_DECISION_NONE", VoterDecision = "RESOLUTION_DECISION_YES_OR_NO" },
    })
    GameInfo.LeagueProjects = makeGameInfoTable({
        { ID = 0, Type = "LEAGUE_PROJECT_WORLD_FAIR", Description = "World's Fair" },
    })

    local state = {
        turn = 120,
        maxTurns = 500,
        blockingType = EndTurnBlockingTypes.NO_BLOCKING,
        routesUsed = 1,
        routesAvail = 3,
        caravanAlive = true,
        caravanX = 2,
        caravanY = 2,
        spies = {
            { AgentID = 0, Name = "Li", Rank = 2, State = "TXT_KEY_SPY_STATE_SURVEILLANCE", TurnsLeft = 5, IsDiplomat = false, CityX = 8, CityY = 8 },
            { AgentID = 1, Name = "Chen", Rank = 3, State = "TXT_KEY_SPY_STATE_RIG_ELECTION", TurnsLeft = 4, IsDiplomat = false, CityX = 9, CityY = 9 },
        },
        numTechsToSteal = { [1] = 1 },
        playerTechs = {
            [0] = { [0] = true },
            [1] = { [0] = true, [1] = true },
            [2] = { [0] = true, [1] = true, [2] = true },
        },
        minorAlly = 1,
        intrigueSharedCount = 0,
        leagueFounded = false,
        leagueRemProposals = 1,
        leagueRemVotes = 4,
        leagueSpentVotes = 0,
        diploVoted = nil,
        greatWorkSlots = {
            ["100:0:0"] = 2,   -- Beijing Palace slot 0 -> work 2 (Art)
            ["100:1:0"] = 0,   -- Beijing Amphitheater slot 0 -> work 0 (Writing)
            ["101:2:0"] = -1,  -- Shanghai Museum slot 0 -> empty
            ["101:2:1"] = -1,  -- Shanghai Museum slot 1 -> empty
        },
        swappable = {
            [0] = { writing = -1, art = -1, artifact = -1, music = -1 },
            [1] = { writing = 1, art = -1, artifact = -1, music = -1 },
            [2] = { writing = 0, art = -1, artifact = -1, music = -1 },
        },
        swapCount = 0,
    }

    -- 构造城市对象
    local function makeCity(id, owner, name, x, y, isOrigCap, isCoastal)
        return {
            GetID = function() return id end,
            GetOwner = function() return owner end,
            GetName = function() return name end,
            GetX = function() return x end,
            GetY = function() return y end,
            IsOriginalCapital = function() return isOrigCap == true end,
            IsCoastal = function() return isCoastal == true end,
            IsHasBuilding = function(_, bldId)
                if id == 100 then return bldId == 0 or bldId == 1 end
                if id == 101 then return bldId == 2 end
                return false
            end,
            GetThemingBonus = function(_, bcId) return bcId == 2 and 2 or 0 end,
            GetBuildingGreatWork = function(_, bcId, slotIdx)
                local key = tostring(id) .. ":" .. tostring(bcId) .. ":" .. tostring(slotIdx)
                local v = state.greatWorkSlots[key]
                return v ~= nil and v or -1
            end,
            IsPuppet = function() return false end,
            IsResistance = function() return false end,
            IsRazing = function() return false end,
            GetOrderQueueLength = function() return 1 end,
        }
    end

    local cBeijing = makeCity(100, 0, "Beijing", 2, 2, true, true)
    local cShanghai = makeCity(101, 0, "Shanghai", 4, 4, false, true)
    local cMoscow = makeCity(200, 1, "Moscow", 8, 8, true, false)
    local cRio = makeCity(300, 2, "Rio", 12, 12, true, true)
    local cMelbourne = makeCity(400, 22, "Melbourne", 9, 9, false, true)

    local citiesByPlot = {
        ["2,2"] = cBeijing,
        ["4,4"] = cShanghai,
        ["8,8"] = cMoscow,
        ["12,12"] = cRio,
        ["9,9"] = cMelbourne,
    }

    Map = {
        GetPlot = function(x, y)
            local key = tostring(x) .. "," .. tostring(y)
            return {
                GetX = function() return x end,
                GetY = function() return y end,
                GetPlotIndex = function() return y * 20 + x end,
                GetPlotCity = function() return citiesByPlot[key] end,
            }
        end,
    }

    -- 构造商队单位
    local uCaravan = {
        GetID = function() return 501 end,
        GetUnitType = function() return 1 end,
        GetDomainType = function() return DomainTypes.DOMAIN_LAND end,
        GetX = function() return state.caravanX end,
        GetY = function() return state.caravanY end,
        IsDead = function() return not state.caravanAlive end,
        IsDelayedDeath = function() return false end,
        IsTrade = function() return true end,
        IsReadyToMove = function() return state.caravanAlive end,
        GetMoves = function() return 120 end,
    }

    -- 构造 Teams
    local function makeTeam(tid, metSet, apollo, parts)
        return {
            GetID = function() return tid end,
            IsHasMet = function(_, otherTeam) return metSet[otherTeam] == true end,
            IsAtWar = function() return false end,
            GetTeamTechs = function()
                return {
                    HasTech = function(_, techId)
                        return state.playerTechs[tid] ~= nil and state.playerTechs[tid][techId] == true
                    end,
                }
            end,
            GetProjectCount = function(_, projId)
                if projId == GameInfoTypes.PROJECT_APOLLO_PROGRAM then return apollo and 1 or 0 end
                if projId == GameInfoTypes.PROJECT_SS_COCKPIT then return parts or 0 end
                return 0
            end,
        }
    end
    Teams = {
        [0] = makeTeam(0, { [0] = true, [1] = true, [22] = true }, true, 2),
        [1] = makeTeam(1, { [0] = true, [1] = true }, false, 0),
        [2] = makeTeam(2, { [2] = true }, true, 5),
        [22] = makeTeam(22, { [0] = true, [1] = true, [22] = true }, false, 0),
    }

    local function iterList(list)
        local i = 0
        return function()
            i = i + 1
            return list[i]
        end
    end

    -- 构造 Players
    local p0 = {
        GetID = function() return 0 end,
        GetTeam = function() return 0 end,
        IsAlive = function() return true end,
        IsEverAlive = function() return true end,
        IsTurnActive = function() return g_IsTurnActive end,
        IsMinorCiv = function() return false end,
        GetName = function() return "Wu Zetian" end,
        GetCivilizationShortDescriptionKey = function() return "China" end,
        GetEndTurnBlockingType = function() return state.blockingType end,
        GetEndTurnBlockingNotificationIndex = function() return -1 end,
        GetNumNotifications = function() return 0 end,
        Cities = function() return iterList({ cBeijing, cShanghai }) end,
        GetCityByID = function(_, cid)
            if cid == 100 then return cBeijing end
            if cid == 101 then return cShanghai end
            return nil
        end,
        Units = function()
            return iterList(state.caravanAlive and { uCaravan } or {})
        end,
        GetUnitByID = function(_, uid)
            if uid == 501 and state.caravanAlive then return uCaravan end
            return nil
        end,
        -- 商路
        GetNumInternationalTradeRoutesUsed = function() return state.routesUsed end,
        GetNumInternationalTradeRoutesAvailable = function() return state.routesAvail end,
        GetTradeRoutes = function()
            return {
                {
                    FromID = 0, ToID = 1, FromCiv = "China", ToCiv = "Russia",
                    FromCity = cBeijing, ToCity = cMoscow, Domain = DomainTypes.DOMAIN_LAND,
                    TurnsLeft = 18, FromGPT = 650, ToGPT = 225, FromScience = 200, ToScience = 100,
                },
            }
        end,
        GetTradeRoutesToYou = function() return {} end,
        GetPotentialInternationalTradeRouteDestinations = function(_, u)
            if u == nil then return {} end
            return {
                {
                    X = 8, Y = 8, TradeConnectionType = TradeConnectionTypes.TRADE_CONNECTION_INTERNATIONAL,
                    eDomain = DomainTypes.DOMAIN_LAND,
                    Yields = {
                        { Mine = 0, Theirs = 0 },       -- food
                        { Mine = 0, Theirs = 0 },       -- prod
                        { Mine = 875, Theirs = 350 },   -- gold (8.75 / 3.50)
                        { Mine = 300, Theirs = 100 },   -- science (3.00 / 1.00)
                    },
                    FromReligion = 1, FromPressureAmount = 6, ToReligion = 0, ToPressureAmount = 0,
                },
                {
                    X = 4, Y = 4, TradeConnectionType = TradeConnectionTypes.TRADE_CONNECTION_FOOD,
                    eDomain = DomainTypes.DOMAIN_LAND,
                    Yields = {
                        { Mine = 400, Theirs = 0 },
                        { Mine = 0, Theirs = 0 },
                        { Mine = 0, Theirs = 0 },
                        { Mine = 0, Theirs = 0 },
                    },
                },
            }
        end,
        -- 间谍
        GetEspionageSpies = function() return state.spies end,
        GetCoupChanceOfSuccess = function(_, pCity) return pCity == cMelbourne and 72 or 0 end,
        GetEspionageCityStatus = function()
            return {
                { PlayerID = 1, CityID = 200, Name = "Moscow", Potential = 4, Population = 14, IsCapital = true, HasSpy = true },
                { PlayerID = 22, CityID = 400, Name = "Melbourne", Potential = 2, Population = 8, IsCapital = true, HasSpy = true },
            }
        end,
        GetIntrigueMessages = function()
            return { { DiscoveringPlayer = 0, Turn = 119, Message = "Catherine is plotting against Wu Zetian" } }
        end,
        GetRecentIntrigueInfo = function(_, otherId)
            if otherId == 1 then return 2, 1 end
            return -1, -1
        end,
        GetNumTechsToSteal = function(_, otherId) return state.numTechsToSteal[otherId] or 0 end,
        CanResearch = function(_, techId) return techId == 1 end,
        -- 文化与巨作
        GetTourism = function() return 48 end,
        GetPublicOpinionType = function() return PublicOpinionTypes.PUBLIC_OPINION_CONTENT end,
        GetPublicOpinionUnhappiness = function() return 0 end,
        GetPublicOpinionPreferredIdeology = function() return -1 end,
        GetInfluenceOn = function(_, otherId) return otherId == 1 and 500 or 0 end,
        GetInfluencePercent = function(_, otherId) return otherId == 1 and 65 or 0 end,
        GetInfluenceLevel = function(_, otherId) return otherId == 1 and InfluenceLevelTypes.INFLUENCE_LEVEL_POPULAR or 0 end,
        GetTourismModifierWith = function(_, otherId) return otherId == 1 and 25 or 0 end,
        GetNumCivsInfluentialOn = function() return 1 end,
        GetSwappableGreatWriting = function() return state.swappable[0].writing end,
        GetSwappableGreatArt = function() return state.swappable[0].art end,
        GetSwappableGreatArtifact = function() return state.swappable[0].artifact end,
        GetSwappableGreatMusic = function() return state.swappable[0].music end,
        -- 人口统计与得分
        GetRealPopulation = function() return 1500000 end,
        CalculateTotalYield = function(_, y) return y == 0 and 45 or 38 end,
        CalculateGrossGold = function() return 120 end,
        GetNumPlots = function() return 35 end,
        GetMilitaryMight = function() return 400 end,
        GetExcessHappiness = function() return 8 end,
        GetScore = function() return 420 end,
        GetScoreFromCities = function() return 16 end,
        GetScoreFromPopulation = function() return 80 end,
        GetScoreFromLand = function() return 35 end,
        GetScoreFromWonders = function() return 75 end,
        GetScoreFromTechs = function() return 64 end,
        GetScoreFromFutureTech = function() return 0 end,
        GetScoreFromPolicies = function() return 40 end,
        GetScoreFromGreatWorks = function() return 20 end,
        GetScoreFromReligion = function() return 10 end,
    }

    local p1 = {
        GetID = function() return 1 end,
        GetTeam = function() return 1 end,
        IsAlive = function() return true end,
        IsEverAlive = function() return true end,
        IsMinorCiv = function() return false end,
        GetName = function() return "Catherine" end,
        GetCivilizationShortDescriptionKey = function() return "Russia" end,
        GetCityByID = function(_, cid) return cid == 200 and cMoscow or nil end,
        GetTourism = function() return 20 end,
        GetInfluenceOn = function() return 100 end,
        GetInfluencePercent = function() return 15 end,
        GetInfluenceLevel = function() return InfluenceLevelTypes.INFLUENCE_LEVEL_EXOTIC end,
        GetSwappableGreatWriting = function() return state.swappable[1].writing end,
        GetSwappableGreatArt = function() return -1 end,
        GetSwappableGreatArtifact = function() return -1 end,
        GetSwappableGreatMusic = function() return -1 end,
        GetRealPopulation = function() return 1000000 end,
        CalculateTotalYield = function(_, y) return y == 0 and 30 or 25 end,
        CalculateGrossGold = function() return 80 end,
        GetNumPlots = function() return 25 end,
        GetMilitaryMight = function() return 225 end,
        GetExcessHappiness = function() return 2 end,
        GetScore = function() return 310 end,
    }

    -- 玩家 2：未遇巴西（全项世界第一，专门验证 F9 / 分数榜 / 文化 / 议会严格脱敏）
    local p2 = {
        GetID = function() return 2 end,
        GetTeam = function() return 2 end,
        IsAlive = function() return true end,
        IsEverAlive = function() return true end,
        IsMinorCiv = function() return false end,
        GetName = function() return "Pedro II" end,
        GetCivilizationShortDescriptionKey = function() return "Brazil" end,
        GetTourism = function() return 999 end,
        GetInfluenceOn = function() return 999 end,
        GetInfluencePercent = function() return 100 end,
        GetInfluenceLevel = function() return InfluenceLevelTypes.INFLUENCE_LEVEL_INFLUENTIAL end,
        GetSwappableGreatWriting = function() return state.swappable[2].writing end,
        GetSwappableGreatArt = function() return -1 end,
        GetSwappableGreatArtifact = function() return -1 end,
        GetSwappableGreatMusic = function() return -1 end,
        GetRealPopulation = function() return 5000000 end,
        CalculateTotalYield = function(_, y) return y == 0 and 90 or 85 end,
        CalculateGrossGold = function() return 300 end,
        GetNumPlots = function() return 60 end,
        GetMilitaryMight = function() return 900 end,
        GetExcessHappiness = function() return 20 end,
        GetScore = function() return 999 end,
    }

    local p22 = {
        GetID = function() return 22 end,
        GetTeam = function() return 22 end,
        IsAlive = function() return true end,
        IsEverAlive = function() return true end,
        IsMinorCiv = function() return true end,
        GetName = function() return "Melbourne" end,
        GetCivilizationShortDescriptionKey = function() return "Melbourne" end,
        GetAlly = function() return state.minorAlly end,
        GetCityByID = function(_, cid) return cid == 400 and cMelbourne or nil end,
    }

    Players = { [0] = p0, [1] = p1, [2] = p2, [22] = p22 }

    -- 构造世界议会桩对象
    local mockLeague = {
        GetID = function() return 1 end,
        GetName = function() return "World Congress" end,
        GetHostMember = function() return 0 end,
        GetTurnsUntilSession = function() return 5 end,
        GetTurnsUntilVictorySession = function() return 15 end,
        GetRemainingVotesForMember = function(_, pid) return pid == 0 and state.leagueRemVotes or 2 end,
        GetSpentVotesForMember = function(_, pid) return pid == 0 and state.leagueSpentVotes or 0 end,
        GetRemainingProposalsForMember = function(_, pid) return pid == 0 and state.leagueRemProposals or 0 end,
        CanPropose = function(_, pid) return pid == 0 and state.leagueRemProposals > 0 end,
        IsMember = function() return true end,
        GetActiveResolutions = function()
            return { { ID = 50, Type = 2, ProposerDecision = -1 } }
        end,
        CanProposeRepeal = function(_, resId, pid) return pid == 0 and resId == 50 and state.leagueRemProposals > 0 end,
        GetInactiveResolutions = function()
            return { { Type = 0 }, { Type = 1 } }
        end,
        CanProposeEnactAnyChoice = function(_, resType, pid) return pid == 0 and state.leagueRemProposals > 0 and (resType == 0 or resType == 1) end,
        CanProposeEnact = function(_, resType, pid, ch)
            if pid ~= 0 or state.leagueRemProposals <= 0 then return false end
            if resType == 0 then return true end
            if resType == 1 then return ch == 1 end
            return false
        end,
        GetChoicesForDecision = function(_, decId)
            if decId == 2 then return { 1 } end
            return {}
        end,
        GetTextForChoice = function(_, _, cid) return "Player " .. tostring(cid) end,
        GetResolutionName = function(_, resType)
            local r = GameInfo.Resolutions[resType]
            return r and r.Description or "Resolution"
        end,
        GetEnactProposals = function()
            return { { ID = 60, Type = 0, ProposalPlayer = 0, ProposerDecision = -1 } }
        end,
        GetRepealProposals = function() return {} end,
        GetEnactProposalsOnHold = function() return {} end,
        GetRepealProposalsOnHold = function() return {} end,
        IsProjectActive = function(_, projId) return projId == 0 end,
        IsProjectComplete = function() return false end,
        GetMemberContribution = function() return 180 end,
        GetProjectProgressPercent = function() return 45 end,
    }

    -- 构造 Game / Network / UI 全局桩
    Game.GetActivePlayer = function() return 0 end
    Game.GetGameTurn = function() return state.turn end
    Game.GetMaxTurns = function() return state.maxTurns end
    Game.IsOption = function() return false end
    Game.IsVictoryValid = function() return true end
    Game.IsUnitedNationsActive = function() return state.leagueFounded end
    Game.GetVotesNeededForDiploVictory = function() return 30 end
    Game.GetActiveLeague = function() return state.leagueFounded and mockLeague or nil end
    Game.GetGreatWorkType = function(idx) return idx end
    Game.GetGreatWorkClass = function(idx) return idx == 2 and 1 or 0 end
    Game.GetGreatWorkName = function(idx)
        local r = GameInfo.GreatWorks[idx]
        return r and r.Description or ("GW_" .. tostring(idx))
    end
    Game.GetGreatWorkCreator = function(idx) return idx == 1 and 1 or 0 end
    Game.GetGreatWorkEra = function() return 1 end
    Game.GetGreatWorkEraShort = function() return "CLAS" end

    Game.SelectionListGameNetMessage = function(msgType, missionId, d1, d2)
        if msgType == GameMessageTypes.GAMEMESSAGE_PUSH_MISSION then
            if missionId == MissionTypes.MISSION_ESTABLISH_TRADE_ROUTE then
                state.routesUsed = state.routesUsed + 1
                state.caravanAlive = false
            elseif missionId == MissionTypes.MISSION_CHANGE_TRADE_UNIT_HOME_CITY then
                state.caravanX = d1
                state.caravanY = d2
            end
        end
    end

    Game.DoFromUIDiploEvent = function(ev, targetId)
        if ev == FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_SHARE_INTRIGUE then
            state.intrigueSharedCount = state.intrigueSharedCount + 1
        end
    end

    Network = Network or {}
    Network.SendMoveSpy = function(_, agentIdx, targetPid, targetCid, isDip)
        for _, sp in ipairs(state.spies) do
            if sp.AgentID == agentIdx then
                if targetPid == -1 then
                    sp.CityX, sp.CityY, sp.State, sp.IsDiplomat = -1, -1, "TXT_KEY_SPY_STATE_UNASSIGNED", false
                else
                    sp.CityX, sp.CityY, sp.State, sp.IsDiplomat = 8, 8, "TXT_KEY_SPY_STATE_TRAVELLING", isDip == true
                end
            end
        end
    end
    Network.SendStageCoup = function(_, agentIdx)
        state.minorAlly = 0
    end
    Network.SendResearch = function(techId, _, stealTarget)
        if stealTarget ~= nil and stealTarget >= 0 then
            state.numTechsToSteal[stealTarget] = math.max(0, (state.numTechsToSteal[stealTarget] or 1) - 1)
            state.playerTechs[0][techId] = true
            state.blockingType = EndTurnBlockingTypes.NO_BLOCKING
        end
    end
    Network.SendLeagueProposeEnact = function()
        state.leagueRemProposals = math.max(0, state.leagueRemProposals - 1)
        state.blockingType = EndTurnBlockingTypes.NO_BLOCKING
    end
    Network.SendLeagueProposeRepeal = function()
        state.leagueRemProposals = math.max(0, state.leagueRemProposals - 1)
        state.blockingType = EndTurnBlockingTypes.NO_BLOCKING
    end
    Network.SendLeagueVoteEnact = function(_, _, _, votes)
        local n = math.abs(votes)
        state.leagueRemVotes = math.max(0, state.leagueRemVotes - n)
        state.leagueSpentVotes = state.leagueSpentVotes + n
        if state.leagueRemVotes == 0 then
            state.blockingType = EndTurnBlockingTypes.NO_BLOCKING
        end
    end
    Network.SendLeagueVoteRepeal = Network.SendLeagueVoteEnact
    Network.SendLeagueVoteAbstain = function(_, _, votes)
        state.leagueRemVotes = math.max(0, state.leagueRemVotes - votes)
        state.blockingType = EndTurnBlockingTypes.NO_BLOCKING
    end
    Network.SendDiploVote = function(votePid)
        state.diploVoted = votePid
        state.blockingType = EndTurnBlockingTypes.NO_BLOCKING
    end
    Network.SendMoveGreatWorks = function(_, fCity, fBC, fSlot, tCity, tBC, tSlot)
        local fk = tostring(fCity) .. ":" .. tostring(fBC) .. ":" .. tostring(fSlot)
        local tk = tostring(tCity) .. ":" .. tostring(tBC) .. ":" .. tostring(tSlot)
        local tmp = state.greatWorkSlots[fk]
        state.greatWorkSlots[fk] = state.greatWorkSlots[tk]
        state.greatWorkSlots[tk] = tmp
    end
    Network.SendSetSwappableGreatWork = function(_, classId, workIdx)
        if classId == 0 then state.swappable[0].writing = workIdx
        elseif classId == 1 then state.swappable[0].art = workIdx
        elseif classId == 2 then state.swappable[0].artifact = workIdx
        elseif classId == 3 then state.swappable[0].music = workIdx end
    end
    Network.SendSwapGreatWorks = function()
        state.swapCount = state.swapCount + 1
    end

    UI.GetHeadSelectedUnit = function() return nil end
    UI.SelectUnit = function(u) state.lastSelectedUnit = u end
    UI.ClearSelectionList = function() state.selectionCleared = true end
    UI.CanEndTurn = function() return state.blockingType == EndTurnBlockingTypes.NO_BLOCKING end

    -- 初始化 Dispatcher
    local initOk = CAB_Dispatcher.Initialize(nil)
    truthy(initOk, "CAB_Dispatcher.Initialize should succeed")

    return state
end

-- 辅助：通过 Dispatcher 发送 RPC 并按需推进帧结算
local function callRpc(reqId, method, params, settleFrames)
    g_IoResponses = {}
    CAB_Dispatcher.OnExternalRequestReceived({
        req_id = reqId,
        method = method,
        params = params or {},
    })
    if settleFrames and settleFrames > 0 then
        for _ = 1, settleFrames do
            CAB_Dispatcher.OnFrameUpdate(0.06)
        end
    end
    local resp = g_IoResponses[#g_IoResponses]
    truthy(resp ~= nil, "RPC should produce response for " .. tostring(method))
    return resp
end

local function runCase(name, fn)
    local ok, err = pcall(fn)
    if ok then
        passedCount = passedCount + 1
        table.insert(results, { name = name, passed = true })
    else
        failedCount = failedCount + 1
        local msg = (type(err) == "table" and err.__assert) and err.msg or tostring(err)
        table.insert(results, { name = name, passed = false, error = msg })
    end
end

-- =============================================================================
-- WPE-01: 商路查询（百倍数值换算）+ ESTABLISH_ROUTE 异步结算与选区恢复
-- =============================================================================
runCase("WPE-01_TradeRoutesQueryAndEstablish", function()
    local st = setupWorldEnv()
    local r1 = callRpc(101, "get_trade_routes_overview", { unit_id = 501 })
    truthy(r1.ok, "get_trade_routes_overview ok")
    eq(r1.data.num_routes_used, 1, "num_routes_used")
    eq(r1.data.num_routes_available, 3, "num_routes_available")
    eq(r1.data.active_routes[1].from_gold_per_turn, 6.5, "active route FromGPT / 100")
    eq(r1.data.active_routes[1].to_gold_per_turn, 2.25, "active route ToGPT / 100")
    eq(#r1.data.potential_destinations, 2, "potential_destinations count")
    eq(r1.data.potential_destinations[1].my_gold, 8.75, "potential my_gold / 100")
    eq(r1.data.potential_destinations[1].my_science, 3, "potential my_science / 100")
    eq(r1.data.potential_destinations[2].category, "DOMESTIC", "domestic route category")
    eq(r1.data.potential_destinations[2].my_food, 4, "domestic food / 100")

    local r2 = callRpc(102, "manage_trade_unit", {
        unit_id = 501,
        operation = "ESTABLISH_ROUTE",
        target_x = 8,
        target_y = 8,
        trade_connection_type = "INTERNATIONAL",
    }, 3)
    truthy(r2.ok, "manage_trade_unit ok")
    truthy(r2.data.applied, "ESTABLISH_ROUTE applied")
    eq(r2.data.routes_used_after, 2, "routes_used_after incremented")
    truthy(st.selectionCleared == true, "UI selection restored/cleared")
end)

-- =============================================================================
-- WPE-02: 商队更换母城 CHANGE_HOME_CITY 异步结算与非法坐标拦截
-- =============================================================================
runCase("WPE-02_TradeUnitChangeHomeCity", function()
    local st = setupWorldEnv()
    -- 非法目标（敌方城市）应被前置拦截
    local rBad = callRpc(201, "manage_trade_unit", {
        unit_id = 501,
        operation = "CHANGE_HOME_CITY",
        target_x = 8,
        target_y = 8,
    })
    truthy(not rBad.ok, "enemy city rejected for CHANGE_HOME_CITY")

    -- 合法目标（己方上海 city_id=101）
    local rOk = callRpc(202, "manage_trade_unit", {
        unit_id = 501,
        operation = "CHANGE_HOME_CITY",
        target_city_id = 101,
    }, 3)
    truthy(rOk.ok, "CHANGE_HOME_CITY ok")
    truthy(rOk.data.applied, "CHANGE_HOME_CITY applied")
    eq(st.caravanX, 4, "caravan moved to Shanghai X")
    eq(st.caravanY, 4, "caravan moved to Shanghai Y")
end)

-- =============================================================================
-- WPE-03: 间谍总览 + MOVE_SPY / STAGE_COUP / SHARE_INTRIGUE
-- =============================================================================
runCase("WPE-03_EspionageOverviewAndActions", function()
    local st = setupWorldEnv()
    local r1 = callRpc(301, "get_espionage_overview", {})
    truthy(r1.ok, "get_espionage_overview ok")
    truthy(r1.data.espionage_enabled, "espionage enabled")
    eq(#r1.data.spies, 2, "2 spies")
    truthy(r1.data.spies[2].can_stage_coup, "spy 1 in Melbourne can stage coup")
    eq(r1.data.spies[2].coup_chance, 72, "coup chance 72%")
    eq(#r1.data.shareable_intrigues, 1, "1 shareable intrigue")
    eq(#r1.data.pending_steal_techs, 1, "1 pending steal tech target")

    -- 调动间谍至藏身处
    local rMove = callRpc(302, "manage_espionage", {
        operation = "MOVE_SPY",
        agent_index = 0,
        target_player_id = -1,
        target_city_id = -1,
    }, 3)
    truthy(rMove.ok and rMove.data.applied, "MOVE_SPY to hideout applied")

    -- 发动城邦政变
    local rCoup = callRpc(303, "manage_espionage", {
        operation = "STAGE_COUP",
        agent_index = 1,
    }, 3)
    truthy(rCoup.ok and rCoup.data.applied, "STAGE_COUP applied")
    eq(rCoup.data.minor_ally_after, 0, "Melbourne ally switched to player 0")

    -- 分享密谋
    local rShare = callRpc(304, "manage_espionage", {
        operation = "SHARE_INTRIGUE",
        target_player_id = 1,
    }, 3)
    truthy(rShare.ok and rShare.data.applied, "SHARE_INTRIGUE applied")
    eq(st.intrigueSharedCount, 1, "intrigue shared counter incremented")
end)

-- =============================================================================
-- WPE-04: 间谍偷科技 STEAL_TECH 消除 ENDTURN_BLOCKING_STEAL_TECH 硬阻塞
-- =============================================================================
runCase("WPE-04_EspionageStealTechClearsBlocking", function()
    local st = setupWorldEnv()
    st.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_STEAL_TECH

    local rSteal = callRpc(401, "manage_espionage", {
        operation = "STEAL_TECH",
        tech_type = "TECH_EDUCATION",
    }, 3)
    truthy(rSteal.ok and rSteal.data.applied, "STEAL_TECH applied with auto-inferred target")
    eq(rSteal.data.blocking_after, "NO_BLOCKING", "ENDTURN_BLOCKING_STEAL_TECH cleared")
    truthy(st.playerTechs[0][1] == true, "player 0 acquired TECH_EDUCATION")
end)

-- =============================================================================
-- WPE-05: 世界议会未成立降级 + 提案/投票/弃权/DIPLO_VOTE 与超票数拦截
-- =============================================================================
runCase("WPE-05_WorldCongressLifecycleAndBlocking", function()
    local st = setupWorldEnv()
    -- 1. 未成立议会时优雅降级
    local rNone = callRpc(501, "get_world_congress_overview", {})
    truthy(rNone.ok, "get_world_congress_overview ok when unfounded")
    eq(rNone.data.league_founded, false, "league_founded=false")

    -- 2. 成立议会并验证查询（未遇巴西脱敏）
    st.leagueFounded = true
    st.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_LEAGUE_CALL_FOR_PROPOSALS
    local rFound = callRpc(502, "get_world_congress_overview", {})
    truthy(rFound.ok and rFound.data.league_founded, "league_founded=true")
    eq(rFound.data.my_remaining_votes, 4, "my_remaining_votes=4")
    eq(#rFound.data.world_projects, 1, "1 active world project")
    local sawUnmetMember = false
    for _, m in ipairs(rFound.data.members) do
        if m.civ_name == "UNKNOWN" and m.player_id == nil then
            sawUnmetMember = true
        end
    end
    truthy(sawUnmetMember, "unmet Brazil sanitized in World Congress members")

    -- 3. 提交颁布提案消除 LEAGUE_CALL_FOR_PROPOSALS
    local rProp = callRpc(503, "execute_world_congress_action", {
        operation = "PROPOSE_ENACT",
        resolution_type = "RESOLUTION_WORLD_FAIR",
        choice_data = -1,
    }, 3)
    truthy(rProp.ok and rProp.data.applied, "PROPOSE_ENACT applied")
    eq(rProp.data.blocking_after, "NO_BLOCKING", "proposal blocking cleared")

    -- 4. 超票数投票应被前置拦截
    st.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_LEAGUE_CALL_FOR_VOTES
    local rOver = callRpc(504, "execute_world_congress_action", {
        operation = "VOTE",
        resolution_id = 60,
        votes = 99,
    })
    truthy(not rOver.ok, "over-allocating votes rejected")

    -- 5. 合法投票消除 LEAGUE_CALL_FOR_VOTES
    local rVote = callRpc(505, "execute_world_congress_action", {
        operation = "VOTE",
        allocations = {
            { direction = "ENACT", resolution_id = 60, votes = 4, choice = 1 },
        },
    }, 3)
    truthy(rVote.ok and rVote.data.applied, "VOTE applied")
    eq(rVote.data.remaining_votes_after, 0, "remaining votes=0")
    eq(rVote.data.blocking_after, "NO_BLOCKING", "vote blocking cleared")

    -- 6. 旧版 DIPLO_VOTE 兼容
    st.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_DIPLO_VOTE
    local rDiplo = callRpc(506, "execute_world_congress_action", {
        operation = "DIPLO_VOTE",
        vote_player_id = 0,
    }, 3)
    truthy(rDiplo.ok and rDiplo.data.applied, "DIPLO_VOTE applied")
    eq(st.diploVoted, 0, "diploVoted=0")
end)

-- =============================================================================
-- WPE-06: 文化旅游影响矩阵（未遇隔离）、巨作槽位 + MOVE/SET_SWAPPABLE/SWAP
-- =============================================================================
runCase("WPE-06_CultureAndGreatWorks", function()
    local st = setupWorldEnv()
    local r1 = callRpc(601, "get_culture_and_tourism_overview", {})
    truthy(r1.ok, "get_culture_and_tourism_overview ok")
    eq(r1.data.my_tourism, 48, "my_tourism=48")
    -- 仅包含已遇的俄罗斯（player 1），绝不泄露未遇巴西（player 2）
    eq(#r1.data.influence_matrix, 1, "only met civs in influence_matrix")
    eq(r1.data.influence_matrix[1].player_id, 1, "met Russia in matrix")
    eq(#r1.data.global_swappable_works, 1, "only met Russia swappable works")
    eq(#r1.data.my_great_work_slots, 3, "3 buildings with GW slots")

    -- 移动巨作：北京宫殿(100, class 0, slot 0) -> 上海博物馆(101, class 2, slot 0)
    local rMove = callRpc(602, "manage_great_works", {
        operation = "MOVE",
        from_city_id = 100,
        from_building_class = "BUILDINGCLASS_PALACE",
        from_slot_index = 0,
        to_city_id = 101,
        to_building_class = "BUILDINGCLASS_MUSEUM",
        to_slot_index = 0,
    }, 3)
    truthy(rMove.ok and rMove.data.applied, "MOVE great work applied")
    eq(st.greatWorkSlots["101:2:0"], 2, "work 2 moved to Shanghai Museum slot 0")

    -- 挂牌可交换巨作
    local rSet = callRpc(603, "manage_great_works", {
        operation = "SET_SWAPPABLE",
        work_class = "WRITING",
        work_index = 0,
    }, 3)
    truthy(rSet.ok and rSet.data.applied, "SET_SWAPPABLE applied")
    eq(st.swappable[0].writing, 0, "writing work 0 set swappable")

    -- 禁止与未遇文明交换
    local rUnmet = callRpc(604, "manage_great_works", {
        operation = "SWAP",
        your_work_index = 0,
        partner_player_id = 2,
        their_work_index = 0,
    })
    truthy(not rUnmet.ok, "cannot swap with unmet civ")

    -- 与已遇俄罗斯交换成功
    local rSwap = callRpc(605, "manage_great_works", {
        operation = "SWAP",
        your_work_index = 0,
        partner_player_id = 1,
        their_work_index = 1,
    }, 3)
    truthy(rSwap.ok and rSwap.data.applied, "SWAP applied")
    eq(st.swapCount, 1, "swapCount incremented")
end)

-- =============================================================================
-- WPE-07: F9 人口统计 8 项指标、得分榜与五大胜利进度（严格验证未遇文明脱敏）
-- =============================================================================
runCase("WPE-07_VictoryAndDemographicsFogSanitization", function()
    setupWorldEnv()
    local r1 = callRpc(701, "get_victory_and_demographics", {})
    truthy(r1.ok, "get_victory_and_demographics ok")

    -- 巴西(player 2)人口 5,000,000 世界第一但未遇见：极值公开、身份脱敏
    local pop = r1.data.demographics.population
    eq(pop.value, 1500000, "China pop")
    eq(pop.best_value, 5000000, "best pop value public as native F9")
    eq(pop.best_player_id, nil, "unmet best_player_id sanitized to nil")
    eq(pop.best_civ_name, "UNKNOWN", "unmet best_civ_name sanitized to UNKNOWN")
    eq(pop.rank, 2, "China rank 2")
    -- 俄罗斯(player 1)人口最末且已遇见：身份可见
    eq(pop.worst_player_id, 1, "met worst_player_id visible")
    eq(pop.worst_civ_name, "Russia", "met worst_civ_name visible")

    -- 得分榜按总分降序，榜首未遇巴西必须脱敏
    eq(#r1.data.scores, 3, "3 major civs in score table")
    eq(r1.data.scores[1].total_score, 999, "top score 999")
    eq(r1.data.scores[1].is_met, false, "top score is unmet")
    eq(r1.data.scores[1].player_id, nil, "unmet score player_id nil")
    eq(r1.data.scores[1].civ_name, "UNKNOWN", "unmet score civ_name UNKNOWN")

    -- 五大胜利进度：科技胜利仅含己方与已遇俄罗斯（不含未遇巴西）
    eq(r1.data.victories.domination.my_original_capitals_controlled, 1, "my original capitals")
    eq(r1.data.victories.domination.total_original_capitals, 3, "total original capitals")
    eq(#r1.data.victories.science.known_civs_progress, 2, "science progress excludes unmet Brazil")
    eq(r1.data.victories.science.my_spaceship_parts_completed, 2, "my spaceship parts=2")
    eq(r1.data.victories.cultural.my_civs_influential_on, 1, "cultural influential=1")
    eq(r1.data.victories.time.max_turns, 500, "max_turns=500")
end)

-- =============================================================================
-- WPE-08: AI 回合白名单门控（5 查询放行、4 写操作拦截）
-- =============================================================================
runCase("WPE-08_AiTurnWhitelistGating", function()
    setupWorldEnv()
    g_IsTurnActive = false
    CAB_Dispatcher.OnActivePlayerTurnEnd()

    local readonlyMethods = {
        "get_trade_routes_overview",
        "get_espionage_overview",
        "get_world_congress_overview",
        "get_culture_and_tourism_overview",
        "get_victory_and_demographics",
    }
    for i, m in ipairs(readonlyMethods) do
        local r = callRpc(800 + i, m, {})
        truthy(r.ok, "AI turn readonly allowed: " .. m)
    end

    local writeCalls = {
        { method = "manage_trade_unit", params = { unit_id = 501, operation = "ESTABLISH_ROUTE", target_x = 8, target_y = 8 } },
        { method = "manage_espionage", params = { operation = "MOVE_SPY", agent_index = 0, target_player_id = -1, target_city_id = -1 } },
        { method = "execute_world_congress_action", params = { operation = "DIPLO_VOTE", vote_player_id = 0 } },
        { method = "manage_great_works", params = { operation = "SET_SWAPPABLE", work_class = "WRITING", work_index = 0 } },
    }
    for i, wc in ipairs(writeCalls) do
        local r = callRpc(820 + i, wc.method, wc.params)
        truthy(not r.ok, "AI turn write rejected: " .. wc.method)
    end
end)

function runAllTests()
    return {
        passed = passedCount,
        failed = failedCount,
        results = results,
    }
end
