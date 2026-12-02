-- =============================================================================
-- 文件：tests/m1v2_wpd/test_wpd.lua
-- 职责：M1-V2 WP-D（主外交、双边交易、AI 外交弹窗接管与城邦外交）专项离线测试。
--       基于 tests/m1sub3/engine_stubs.lua 扩展完整外交/交易/AI弹窗/城邦有状态桩，
--       验证采集层、执行层、调度层全链路契约与迷雾脱敏红线。
-- =============================================================================

local S = CAB_TEST_STUBS
assert(type(S) == "table", "engine_stubs.lua must be loaded before test_wpd.lua")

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

local function buildMockGameInfoList(rows)
    local tbl = {}
    for idx, row in ipairs(rows) do
        local id = row.ID
        if id == nil then
            id = idx - 1
            row.ID = id
        end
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

-- -----------------------------------------------------------------------------
-- 构造 WP-D 完整有状态外交与城邦世界
--   玩家 0（中国，人类，team 0）
--   玩家 1（俄国，已遇主要文明，team 1）
--   玩家 2（埃及，未遇主要文明，team 2 — 用于迷雾与城邦未遇盟友脱敏校验）
--   玩家 22（日内瓦，已遇城邦，team 22，盟友为未遇的埃及 player 2！）
--   玩家 23（瓦莱塔，未遇城邦，team 23 — 绝不可泄露）
-- -----------------------------------------------------------------------------
local function setupDiploWorld()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 10,
        height = 10,
        turn = 45,
        players = {
            { id = 0, team = 0, name = "Wu Zetian", civ = "China", gold = 1200 },
        },
        visibleAll = 0,
    })

    GameDefines.MAX_MAJOR_CIVS = 22
    GameDefines.MAX_PLAYERS = 26
    GameDefines.PEACE_TREATY_LENGTH = 10
    GameDefines.MINOR_GOLD_GIFT_SMALL = 250
    GameDefines.MINOR_GOLD_GIFT_MEDIUM = 500
    GameDefines.MINOR_GOLD_GIFT_LARGE = 1000

    MajorCivApproachTypes = {
        MAJOR_CIV_APPROACH_WAR = 0,
        MAJOR_CIV_APPROACH_HOSTILE = 1,
        MAJOR_CIV_APPROACH_GUARDED = 2,
        MAJOR_CIV_APPROACH_AFRAID = 3,
        MAJOR_CIV_APPROACH_FRIENDLY = 4,
        MAJOR_CIV_APPROACH_NEUTRAL = 5,
    }

    DiploUIStateTypes = {
        DIPLO_UI_STATE_DEFAULT_ROOT = 0,
        DIPLO_UI_STATE_TRADE = 1,
        DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER = 2,
        DIPLO_UI_STATE_TRADE_AI_MAKES_DEMAND = 3,
        DIPLO_UI_STATE_TRADE_AI_MAKES_REQUEST = 4,
        DIPLO_UI_STATE_TRADE_HUMAN_OFFERS_CONCESSIONS = 5,
        DIPLO_UI_STATE_TRADE_AI_ACCEPTS_OFFER = 6,
        DIPLO_UI_STATE_TRADE_AI_REJECTS_OFFER = 7,
        DIPLO_UI_STATE_HUMAN_DEMAND = 8,
        DIPLO_UI_STATE_PEACE_MADE_BY_HUMAN = 9,
        DIPLO_UI_STATE_DISCUSS_AGGRESSIVE_MILITARY_WARNING = 10,
        DIPLO_UI_STATE_DISCUSS_WORK_WITH_US = 11,
        DIPLO_UI_STATE_AI_DECLARED_WAR = 12,
    }

    FromUIDiploEventTypes = {
        FROM_UI_DIPLO_EVENT_HUMAN_NEGOTIATE_PEACE = 1,
        FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_WORK_WITH_US = 2,
        FROM_UI_DIPLO_EVENT_DENOUNCE = 3,
        FROM_UI_DIPLO_EVENT_COOP_WAR_OFFER = 4,
        FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_SHARE_INTRIGUE = 5,
        FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_DONT_SETTLE = 6,
        FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_STOP_SPREADING_RELIGION = 7,
        FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_STOP_SPYING = 8,
        FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_STOP_DIGGING = 9,
        FROM_UI_DIPLO_EVENT_DEMAND_HUMAN_REFUSAL = 10,
        FROM_UI_DIPLO_EVENT_REQUEST_HUMAN_REFUSAL = 11,
        FROM_UI_DIPLO_EVENT_AGGRESSIVE_MILITARY_WARNING_RESPONSE = 12,
        FROM_UI_DIPLO_EVENT_WORK_WITH_US_RESPONSE = 13,
    }

    TradeableItems = {
        TRADE_ITEM_GOLD = 0,
        TRADE_ITEM_GOLD_PER_TURN = 1,
        TRADE_ITEM_RESOURCES = 2,
        TRADE_ITEM_CITIES = 3,
        TRADE_ITEM_ALLOW_EMBASSY = 4,
        TRADE_ITEM_OPEN_BORDERS = 5,
        TRADE_ITEM_DEFENSIVE_PACT = 6,
        TRADE_ITEM_RESEARCH_AGREEMENT = 7,
        TRADE_ITEM_PEACE_TREATY = 8,
        TRADE_ITEM_THIRD_PARTY_WAR = 9,
        TRADE_ITEM_THIRD_PARTY_PEACE = 10,
    }

    MinorCivTraitTypes = {
        MINOR_CIV_TRAIT_CULTURED = 0,
        MINOR_CIV_TRAIT_MILITARISTIC = 1,
        MINOR_CIV_TRAIT_MARITIME = 2,
        MINOR_CIV_TRAIT_MERCANTILE = 3,
        MINOR_CIV_TRAIT_RELIGIOUS = 4,
    }

    MinorCivPersonalityTypes = {
        MINOR_CIV_PERSONALITY_FRIENDLY = 0,
        MINOR_CIV_PERSONALITY_NEUTRAL = 1,
        MINOR_CIV_PERSONALITY_HOSTILE = 2,
        MINOR_CIV_PERSONALITY_IRRATIONAL = 3,
    }

    MinorCivQuestTypes = {
        MINOR_CIV_QUEST_KILL_CAMP = 1,
        MINOR_CIV_QUEST_CONNECT_RESOURCE = 2,
        MINOR_CIV_QUEST_CONSTRUCT_WONDER = 3,
    }

    GameInfo.Civilizations = buildMockGameInfoList({
        { ID = 0, Type = "CIVILIZATION_CHINA" },
        { ID = 1, Type = "CIVILIZATION_RUSSIA" },
        { ID = 2, Type = "CIVILIZATION_EGYPT" },
    })
    GameInfo.Leaders = buildMockGameInfoList({
        { ID = 0, Type = "LEADER_WU_ZETIAN" },
        { ID = 1, Type = "LEADER_CATHERINE" },
        { ID = 2, Type = "LEADER_RAMESSES" },
    })
    GameInfo.MinorCivilizations = buildMockGameInfoList({
        { ID = 0, Type = "MINOR_CIV_GENEVA" },
        { ID = 1, Type = "MINOR_CIV_VALLETTA" },
    })
    GameInfo.Resources = buildMockGameInfoList({
        { ID = 0, Type = "RESOURCE_IRON" },
        { ID = 1, Type = "RESOURCE_SILK" },
        { ID = 2, Type = "RESOURCE_GOLD" },
    })
    Game.GetResourceUsageType = function(resID)
        if resID == 0 then return ResourceUsageTypes.RESOURCEUSAGE_STRATEGIC end
        return ResourceUsageTypes.RESOURCEUSAGE_LUXURY
    end
    Game.GetDealDuration = function() return 30 end

    local state = {
        met = { [0] = { [1] = true, [22] = true }, [1] = { [0] = true }, [22] = { [0] = true } },
        atWar = {},
        canDeclareWar = { [1] = true, [22] = true },
        peaceTurns = { [1] = 0 },
        dof = { [1] = false },
        denouncedByUs = { [1] = false },
        denouncedUs = { [1] = false },
        embassy = { [1] = false },
        openBorders = { [1] = false },
        diploEvents = {},
        leaveCount = 0,
        proposeCount = 0,
        equalizeCount = 0,
        demandCount = 0,
        minorInfluence = { [22] = 25 },
        minorProtected = { [22] = false },
        minorAlly = { [22] = 2 }, -- 未遇文明埃及为盟友
        minorSpawningDisabled = { [22] = false },
        minorAlive = { [22] = true },
        minorGiftUnitIds = {},
        minorGiftImpPlots = {},
        scratchItems = {},
        scratchFrom = 0,
        scratchTo = 1,
        currentDeals = {
            {
                otherPlayer = 1,
                startTurn = 30,
                duration = 30,
                items = {
                    { itemType = TradeableItems.TRADE_ITEM_GOLD_PER_TURN, duration = 30, finalTurn = 60, d1 = 7, d2 = 0, d3 = 0, f1 = false, fromPlayer = 1 },
                },
            },
        },
    }

    local function makeTeamObj(teamId)
        return {
            IsHasMet = function(_, otherTeam)
                return state.met[teamId] ~= nil and state.met[teamId][otherTeam] == true
            end,
            IsAtWar = function(_, otherTeam)
                return state.atWar[teamId .. ":" .. otherTeam] == true
            end,
            CanChangeWarPeace = function(_, otherTeam)
                return (state.peaceTurns[otherTeam] or 0) == 0
            end,
            CanDeclareWar = function(_, otherTeam)
                return state.canDeclareWar[otherTeam] == true and state.atWar[teamId .. ":" .. otherTeam] ~= true
            end,
            DeclareWar = function(_, otherTeam)
                state.atWar[teamId .. ":" .. otherTeam] = true
                state.atWar[otherTeam .. ":" .. teamId] = true
            end,
            IsPermanentWarPeace = function() return false end,
            GetPeaceTreatyTurns = function(_, otherTeam) return state.peaceTurns[otherTeam] or 0 end,
            HasEmbassyAtTeam = function(_, otherTeam)
                if teamId == 1 and otherTeam == 0 then return state.embassy[1] == true end
                return false
            end,
            IsAllowsOpenBordersToTeam = function(_, otherTeam)
                if teamId == 0 and otherTeam == 1 then return state.openBorders[1] == true end
                return false
            end,
            IsDefensivePact = function() return false end,
            IsHasResearchAgreement = function() return false end,
        }
    end

    Teams[0] = makeTeamObj(0)
    Teams[1] = makeTeamObj(1)
    Teams[2] = makeTeamObj(2)
    Teams[22] = makeTeamObj(22)
    Teams[23] = makeTeamObj(23)

    -- 人类玩家 0
    local p0 = Players[0]
    p0._gold = 1200
    p0.GetGold = function(self) return self._gold end
    p0.CalculateGoldRate = function() return 40 end
    p0.GetCivilizationType = function() return 0 end
    p0.GetLeaderType = function() return 0 end
    p0.GetScore = function() return 350 end
    p0.GetCurrentEra = function() return 2 end
    p0.GetApproachTowardsUsGuess = function(_, otherId)
        if otherId == 1 then return MajorCivApproachTypes.MAJOR_CIV_APPROACH_FRIENDLY end
        return MajorCivApproachTypes.MAJOR_CIV_APPROACH_NEUTRAL
    end
    p0.IsDoF = function(_, otherId) return state.dof[otherId] == true end
    p0.IsDenouncedPlayer = function(_, otherId) return state.denouncedByUs[otherId] == true end
    p0.GetDealMyValue = function() return 120 end
    p0.GetRecentIntrigueInfo = function(_, targetId)
        if targetId == 1 then return true, 2, 1 end
        return false, -1, -1
    end

    -- 单位 101（可远程赠给城邦）
    local unit101 = {
        GetID = function() return 101 end,
        IsDead = function() return false end,
        IsDelayedDeath = function() return false end,
        CanDistanceGift = function(_, minorId) return minorId == 22 end,
    }
    p0.GetUnitByID = function(_, uid)
        if uid == 101 then return unit101 end
        return nil
    end

    -- 已遇主要文明 1（俄国）
    local p1 = {
        IsAlive = function() return true end,
        IsMinorCiv = function() return false end,
        IsBarbarian = function() return false end,
        GetTeam = function() return 1 end,
        GetName = function() return "Catherine" end,
        GetCivilizationType = function() return 1 end,
        GetLeaderType = function() return 1 end,
        GetScore = function() return 410 end,
        GetCurrentEra = function() return 2 end,
        CalculateGoldRate = function() return 25 end,
        GetOpinionTable = function() return { "We traded recently.", "They desire friendly relations." } end,
        IsDoF = function(_, otherId) return otherId == 0 and state.dof[1] == true end,
        IsDoFMessageTooSoon = function() return false end,
        IsDenouncedPlayer = function(_, otherId) return otherId == 0 and state.denouncedUs[1] == true end,
        DoTradeScreenOpened = function() end,
        DoTradeScreenClosed = function() end,
        Cities = function() return function() return nil end end,
        Units = function() return function() return nil end end,
    }
    Players[1] = p1

    -- 未遇主要文明 2（埃及）
    Players[2] = {
        IsAlive = function() return true end,
        IsMinorCiv = function() return false end,
        IsBarbarian = function() return false end,
        GetTeam = function() return 2 end,
        GetName = function() return "Ramesses" end,
        GetCivilizationType = function() return 2 end,
        GetLeaderType = function() return 2 end,
        GetScore = function() return 500 end,
        Cities = function() return function() return nil end end,
        Units = function() return function() return nil end end,
    }

    -- 已遇城邦 22（日内瓦，首都格 (6,6) 已探索）
    local pCap22 = {
        GetID = function() return 22001 end,
        GetName = function() return "Geneva" end,
        GetX = function() return 6 end,
        GetY = function() return 6 end,
        Plot = function() return Map.GetPlot(6, 6) end,
        GetNumCityPlots = function() return 2 end,
        GetCityIndexPlot = function(_, idx)
            if idx == 0 then return Map.GetPlot(6, 6) end
            return Map.GetPlot(6, 7)
        end,
    }
    Players[22] = {
        IsAlive = function() return state.minorAlive[22] == true end,
        IsMinorCiv = function() return true end,
        IsBarbarian = function() return false end,
        GetTeam = function() return 22 end,
        GetName = function() return "Geneva" end,
        GetMinorCivType = function() return 0 end,
        GetMinorCivTrait = function() return MinorCivTraitTypes.MINOR_CIV_TRAIT_RELIGIOUS end,
        GetMinorCivPersonality = function() return MinorCivPersonalityTypes.MINOR_CIV_PERSONALITY_FRIENDLY end,
        GetCapitalCity = function() return pCap22 end,
        GetMinorCivFriendshipWithMajor = function(_, pid)
            if pid == 0 then return state.minorInfluence[22] end
            if pid == 2 then return 80 end
            return 0
        end,
        GetMinorCivFriendshipLevelWithMajor = function() return (state.minorInfluence[22] >= 60) and 2 or ((state.minorInfluence[22] >= 30) and 1 or 0) end,
        GetMinorCivFriendshipAnchorWithMajor = function() return state.minorProtected[22] and 5 or 0 end,
        GetFriendshipChangePerTurnTimes100 = function() return -100 end,
        GetAlly = function() return state.minorAlly[22] end,
        IsPermanentWar = function() return false end,
        IsProtectedByMajor = function(_, pid) return pid == 0 and state.minorProtected[22] == true end,
        CanMajorStartProtection = function(_, pid) return pid == 0 and not state.minorProtected[22] end,
        CanMajorWithdrawProtection = function(_, pid) return pid == 0 and state.minorProtected[22] == true end,
        GetNumResourceTotal = function(_, resId) return (resId == 2) and 1 or 0 end,
        IsMinorCivActiveQuestForPlayer = function(_, pid, qId) return pid == 0 and qId == MinorCivQuestTypes.MINOR_CIV_QUEST_KILL_CAMP end,
        GetQuestData1 = function() return 4 end,
        GetQuestData2 = function() return 5 end,
        GetQuestTurnsRemaining = function() return -1 end,
        IsMinorCivContestQuestForPlayer = function() return false end,
        GetFriendshipFromGoldGift = function(_, _, amt) return math.floor(amt / 10) end,
        CanMajorGiftTileImprovement = function() return true end,
        GetGiftTileImprovementCost = function() return 200 end,
        CanMajorGiftTileImprovementAtPlot = function(_, _, x, y) return x == 6 and y == 7 end,
        CanMajorBullyGold = function() return true end,
        GetMinorCivBullyGoldAmount = function() return 95 end,
        CanMajorBullyUnit = function() return true end,
        CanMajorBuyout = function() return true end,
        GetBuyoutCost = function() return 500 end,
        IsMinorCivUnitSpawningDisabled = function() return state.minorSpawningDisabled[22] == true end,
        Cities = function() return function() return nil end end,
        Units = function() return function() return nil end end,
    }

    -- 未遇城邦 23（瓦莱塔）
    Players[23] = {
        IsAlive = function() return true end,
        IsMinorCiv = function() return true end,
        IsBarbarian = function() return false end,
        GetTeam = function() return 23 end,
        GetName = function() return "Valletta" end,
        Cities = function() return function() return nil end end,
        Units = function() return function() return nil end end,
    }

    -- ScratchDeal 桩
    local iterIdx = 0
    local mockDeal = {
        ClearItems = function() state.scratchItems = {} end,
        SetFromPlayer = function(_, pid) state.scratchFrom = pid end,
        SetToPlayer = function(_, pid) state.scratchTo = pid end,
        GetFromPlayer = function() return state.scratchFrom end,
        GetToPlayer = function() return state.scratchTo end,
        GetNumItems = function() return #state.scratchItems end,
        GetOtherPlayer = function(_, pid) return (pid == 0) and 1 or 0 end,
        GetStartTurn = function() return 30 end,
        GetDuration = function() return 30 end,
        ResetIterator = function() iterIdx = 0 end,
        GetNextItem = function()
            iterIdx = iterIdx + 1
            local it = state.scratchItems[iterIdx]
            if it == nil then return nil end
            return it.itemType, it.duration, it.finalTurn, it.d1, it.d2, it.d3, it.f1, it.fromPlayer
        end,
        IsPossibleToTradeItem = function(_, fromID, toID, itemType)
            if itemType == TradeableItems.TRADE_ITEM_GOLD then return true end
            if itemType == TradeableItems.TRADE_ITEM_GOLD_PER_TURN then return true end
            if itemType == TradeableItems.TRADE_ITEM_RESOURCES then return true end
            if itemType == TradeableItems.TRADE_ITEM_OPEN_BORDERS then return true end
            if itemType == TradeableItems.TRADE_ITEM_ALLOW_EMBASSY then return true end
            return false
        end,
        GetGoldAvailable = function(_, pid) return (pid == 0) and p0._gold or 300 end,
        GetNumResource = function(_, pid, resID)
            if pid == 0 and resID == 1 then return 2 end
            if pid == 1 and resID == 2 then return 1 end
            return 0
        end,
        AddGoldTrade = function(_, fromID, amt)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_GOLD, duration = 0, finalTurn = 45, d1 = amt, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddGoldPerTurnTrade = function(_, fromID, amt, dur)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_GOLD_PER_TURN, duration = dur, finalTurn = 45 + dur, d1 = amt, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddResourceTrade = function(_, fromID, resID, amt, dur)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_RESOURCES, duration = dur, finalTurn = 45 + dur, d1 = resID, d2 = amt, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddOpenBorders = function(_, fromID, dur)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_OPEN_BORDERS, duration = dur, finalTurn = 45 + dur, d1 = 0, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddAllowEmbassy = function(_, fromID)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_ALLOW_EMBASSY, duration = 0, finalTurn = 45, d1 = 0, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddDefensivePact = function(_, fromID, dur)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_DEFENSIVE_PACT, duration = dur, finalTurn = 45 + dur, d1 = 0, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddResearchAgreement = function(_, fromID, dur)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_RESEARCH_AGREEMENT, duration = dur, finalTurn = 45 + dur, d1 = 0, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddPeaceTreaty = function(_, fromID, dur)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_PEACE_TREATY, duration = dur, finalTurn = 45 + dur, d1 = 0, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddCityTrade = function(_, fromID, cx, cy)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_CITIES, duration = 0, finalTurn = 45, d1 = cx, d2 = cy, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddThirdPartyWar = function(_, fromID, tTeam)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_THIRD_PARTY_WAR, duration = 0, finalTurn = 45, d1 = tTeam, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
        AddThirdPartyPeace = function(_, fromID, tTeam)
            table.insert(state.scratchItems, { itemType = TradeableItems.TRADE_ITEM_THIRD_PARTY_PEACE, duration = 0, finalTurn = 45, d1 = tTeam, d2 = 0, d3 = 0, f1 = false, fromPlayer = fromID })
        end,
    }

    UI.GetScratchDeal = function() return mockDeal end
    UI.GetNumCurrentDeals = function() return #state.currentDeals end
    UI.LoadCurrentDeal = function(_, idx)
        local d = state.currentDeals[idx + 1]
        state.scratchItems = {}
        if d ~= nil then
            for _, it in ipairs(d.items) do
                table.insert(state.scratchItems, it)
            end
        end
    end
    UI.OnHumanOpenedTradeScreen = function() end
    UI.OnHumanDemand = function() end
    UI.DoDemand = function() state.demandCount = state.demandCount + 1 end
    UI.SetOfferTradeRepeatCount = function() end
    UI.SetLeaderHeadRootUp = function() end
    UI.RequestLeaveLeader = function() state.leaveCount = state.leaveCount + 1 end
    UI.DoEqualizeDealWithHuman = function()
        state.equalizeCount = state.equalizeCount + 1
        mockDeal:AddGoldTrade(1, 50)
    end
    UI.DoWhatDoesAIWant = function() state.equalizeCount = state.equalizeCount + 1 end
    UI.DoWhatWillAIGive = function() state.equalizeCount = state.equalizeCount + 1 end
    UI.DoProposeDeal = function()
        state.proposeCount = state.proposeCount + 1
        for _, it in ipairs(state.scratchItems) do
            if it.itemType == TradeableItems.TRADE_ITEM_GOLD and it.fromPlayer == 0 then
                p0._gold = p0._gold - it.d1
            elseif it.itemType == TradeableItems.TRADE_ITEM_OPEN_BORDERS and it.fromPlayer == 0 then
                state.openBorders[1] = true
            elseif it.itemType == TradeableItems.TRADE_ITEM_ALLOW_EMBASSY and it.fromPlayer == 1 then
                state.embassy[1] = true
            elseif it.itemType == TradeableItems.TRADE_ITEM_PEACE_TREATY then
                state.atWar["0:1"] = false
                state.atWar["1:0"] = false
            end
        end
    end

    Game.DoFromUIDiploEvent = function(evId, targetID, d1, d2)
        table.insert(state.diploEvents, { ev = evId, target = targetID, d1 = d1, d2 = d2 })
        if evId == FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_DENOUNCE then
            state.denouncedByUs[targetID] = true
        elseif evId == FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_WORK_WITH_US then
            state.dof[targetID] = true
        end
    end

    Game.DoMinorGoldGift = function(minorID, amt)
        p0._gold = p0._gold - amt
        state.minorInfluence[minorID] = (state.minorInfluence[minorID] or 0) + math.floor(amt / 10)
    end
    Game.DoMinorPledgeProtection = function(_, minorID, bPledge)
        state.minorProtected[minorID] = (bPledge == true)
    end
    Game.DoMinorBullyGold = function(_, minorID)
        p0._gold = p0._gold + 95
        state.minorInfluence[minorID] = (state.minorInfluence[minorID] or 0) - 20
    end
    Game.DoMinorBullyUnit = function(_, minorID)
        state.minorInfluence[minorID] = (state.minorInfluence[minorID] or 0) - 20
    end
    Game.DoMinorBuyout = function(_, minorID)
        p0._gold = p0._gold - 500
        state.minorAlive[minorID] = false
    end
    Game.DoMinorGiftTileImprovement = function(_, minorID, x, y)
        p0._gold = p0._gold - 200
        table.insert(state.minorGiftImpPlots, { minor = minorID, x = x, y = y })
    end
    Network.SendGiftUnit = function(minorID, unitID)
        table.insert(state.minorGiftUnitIds, { minor = minorID, unit = unitID })
    end
    Network.SendChangeWar = function(teamID, bWar)
        state.atWar["0:" .. teamID] = (bWar == true)
        state.atWar[teamID .. ":0"] = (bWar == true)
    end
    Network.SendMinorNoUnitSpawning = function(minorID, bDisable)
        state.minorSpawningDisabled[minorID] = (bDisable == true)
    end

    -- 安装内存级 ExternalIO 桩驱动调度器
    local ioLog = { responses = {}, heartbeats = {}, overviews = 0 }
    CAB_ExternalIO = {
        Initialize = function() return true, nil end,
        WritePayload = function() return true end,
        ReadPayload = function() return nil end,
        PushTurnOverview = function() ioLog.overviews = ioLog.overviews + 1; return true end,
        WriteHeartbeat = function(statusStr) table.insert(ioLog.heartbeats, statusStr); return true end,
        SendRpcResponse = function(reqId, ok, data, err)
            ioLog.responses[reqId] = { ok = ok, data = data, error = err }
            return true
        end,
        PollIncomingRequest = function() return false end,
    }

    truthy(CAB_Dispatcher.Initialize(nil), "CAB_Dispatcher.Initialize should succeed")
    return state, ioLog
end

local function sendRpcAndSettle(ioLog, reqId, method, params)
    CAB_Dispatcher.OnExternalRequestReceived({ req_id = reqId, method = method, params = params or {} })
    local guard = 0
    while ioLog.responses[reqId] == nil and guard < 20 do
        guard = guard + 1
        CAB_Dispatcher.OnFrameUpdate(0.10)
    end
    local resp = ioLog.responses[reqId]
    truthy(resp ~= nil, "Missing RPC response for req_id=" .. tostring(reqId) .. " method=" .. tostring(method))
    return resp
end

local function registerTest(id, name, fn)
    local ok, err = xpcall(fn, function(e)
        if type(e) == "table" and e.__assert then return e.msg end
        return tostring(e)
    end)
    if ok then
        passedCount = passedCount + 1
        table.insert(results, { id = id, name = name, passed = true })
    else
        failedCount = failedCount + 1
        table.insert(results, { id = id, name = name, passed = false, error = tostring(err) })
    end
end

-- =============================================================================
-- 用例 WPD-01 ~ WPD-09
-- =============================================================================

registerTest("WPD-01", "GetDiplomacyOverview：迷雾过滤未遇文明、观点修饰符、当前交易与可交易池", function()
    local _, ioLog = setupDiploWorld()
    local r = sendRpcAndSettle(ioLog, 1, "get_diplomacy_overview", {})
    truthy(r.ok == true, "get_diplomacy_overview should succeed")
    eq(r.data.met_major_civ_count, 1, "only 1 met major civ (Russia); unmet Egypt must be hidden")
    local rus = r.data.major_civs[1]
    eq(rus.player_id, 1, "Russia player_id")
    eq(rus.approach_guess_name, "MAJOR_CIV_APPROACH_FRIENDLY", "approach guess")
    eq(#rus.opinion_modifiers, 2, "opinion modifiers count")
    eq(rus.tradeable_from_us.max_gold, 1200, "our max gold")
    eq(#rus.tradeable_from_us.resources, 1, "our tradeable luxury Silk")
    eq(rus.tradeable_from_us.resources[1].resource_type, "RESOURCE_SILK", "Silk type")
    eq(#r.data.current_deals, 1, "1 active current deal")
    eq(r.data.current_deals[1].turns_remaining, 15, "turns remaining")
end)

registerTest("WPD-02", "GetPendingDiploPrompt：捕获 AILeaderMessage、ScratchDeal 与合法回应枚举", function()
    local state, ioLog = setupDiploWorld()
    local deal = UI.GetScratchDeal()
    deal:ClearItems()
    deal:AddGoldTrade(0, 100)
    deal:AddResourceTrade(1, 2, 1, 30)

    CAB_Dispatcher.OnAILeaderMessage(1, DiploUIStateTypes.DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER, "Would you like Gold?", 0, 0)
    eq(ioLog.heartbeats[#ioLog.heartbeats], "AI_DIPLO_PROMPT_WAITING", "heartbeat should report AI_DIPLO_PROMPT_WAITING")

    -- 领袖视图态下调用 get_diplomacy_overview 不应破坏 ScratchDeal
    local rDip = sendRpcAndSettle(ioLog, 2, "get_diplomacy_overview", {})
    truthy(rDip.ok == true and rDip.data.scratch_deal_skipped_in_leader_view == true, "should skip ScratchDeal rewrite in leader view")
    eq(#state.scratchItems, 2, "ScratchDeal must remain intact")

    local r = sendRpcAndSettle(ioLog, 3, "get_pending_diplo_prompt", {})
    truthy(r.ok == true and r.data.has_pending_prompt == true and r.data.in_leader_view == true, "pending prompt present")
    eq(r.data.prompt.from_player, 1, "from Russia")
    eq(r.data.scratch_deal_now.num_items, 2, "2 items in AI offer")
    truthy(#r.data.available_responses >= 4, "trade offer should expose ACCEPT/EQUALIZE/COUNTER/REJECT")
end)

registerTest("WPD-03", "GetCityStatesOverview：迷雾过滤未遇城邦、未遇盟友脱敏红线、任务与操作费用", function()
    local _, ioLog = setupDiploWorld()
    local r = sendRpcAndSettle(ioLog, 4, "get_city_states_overview", {})
    truthy(r.ok == true, "get_city_states_overview should succeed")
    eq(r.data.met_city_state_count, 1, "only Geneva met; Valletta must be hidden")
    local cs = r.data.city_states[1]
    eq(cs.player_id, 22, "Geneva player_id")
    eq(cs.ally_player_id, -1, "unmet ally Egypt must be anonymized to -1")
    eq(cs.ally_name, "UNMET", "unmet ally name must be UNMET")
    truthy(cs.ally_is_unmet == true and cs.ally_influence == nil, "ally_is_unmet=true and influence hidden")
    eq(cs.capital_x, 6, "revealed capital_x")
    eq(#cs.active_quests, 1, "1 active quest")
    eq(#cs.gold_gift_tiers, 3, "3 gold gift tiers")
    eq(#cs.improvable_plots, 1, "1 improvable plot (6,7)")
end)

registerTest("WPD-04", "ProposeOrExecuteDeal：询价评估、正式成交（金币+开放边界+使馆）与非法条目拦截", function()
    local state, ioLog = setupDiploWorld()
    -- 1. 仅询价评估
    local rEval = sendRpcAndSettle(ioLog, 10, "propose_or_execute_deal", {
        target_player_id = 1,
        evaluate_only = true,
        deal_spec = { from_us = { { type = "RESOURCE", resource = "RESOURCE_SILK", amount = 1 } } },
    })
    truthy(rEval.ok == true and rEval.data.evaluate_only == true, "evaluate_only ok")
    eq(state.equalizeCount, 1, "DoEqualizeDealWithHuman called")
    eq(state.proposeCount, 0, "DoProposeDeal not called on evaluate_only")

    -- 2. 正式提交成交
    local rDeal = sendRpcAndSettle(ioLog, 11, "propose_or_execute_deal", {
        target_player_id = 1,
        evaluate_only = false,
        deal_spec = {
            from_us = { { type = "GOLD", amount = 100 }, { type = "OPEN_BORDERS" } },
            from_them = { { type = "EMBASSY" } },
        },
    })
    truthy(rDeal.ok == true and rDeal.data.applied == true, "deal applied")
    eq(rDeal.data.gold_delta, -100, "gold deducted 100")
    truthy(rDeal.data.open_borders_after == true and rDeal.data.embassy_after == true, "open borders and embassy active")

    -- 3. 未遇文明拦截
    local rUnmet = sendRpcAndSettle(ioLog, 12, "propose_or_execute_deal", {
        target_player_id = 2,
        deal_spec = { from_us = { { type = "GOLD", amount = 10 } } },
    })
    truthy(rUnmet.ok == false, "unmet civ deal must fail")
end)

registerTest("WPD-05", "ExecuteDiplomacyAction：宣友、谴责、主动宣战与和约拦截", function()
    local state, ioLog = setupDiploWorld()
    local rDof = sendRpcAndSettle(ioLog, 20, "execute_diplomacy_action", { target_player_id = 1, action_type = "MAKE_DOF" })
    truthy(rDof.ok == true and rDof.data.is_dof_after == true, "MAKE_DOF applied")

    local rDen = sendRpcAndSettle(ioLog, 21, "execute_diplomacy_action", { target_player_id = 1, action_type = "DENOUNCE" })
    truthy(rDen.ok == true and rDen.data.is_denounced_after == true, "DENOUNCE applied")

    -- 和约期禁止宣战
    state.canDeclareWar[1] = false
    local rWarFail = sendRpcAndSettle(ioLog, 22, "execute_diplomacy_action", { target_player_id = 1, action_type = "DECLARE_WAR" })
    truthy(rWarFail.ok == false, "DECLARE_WAR blocked when CanDeclareWar=false")

    -- 允许宣战
    state.canDeclareWar[1] = true
    local rWar = sendRpcAndSettle(ioLog, 23, "execute_diplomacy_action", { target_player_id = 1, action_type = "DECLARE_WAR" })
    truthy(rWar.ok == true and rWar.data.is_at_war_after == true, "DECLARE_WAR applied")
end)

registerTest("WPD-06", "RespondToDiploPrompt：AI 回合无弹窗严禁、有弹窗特批放行与自动清理", function()
    local state, ioLog = setupDiploWorld()
    -- 切入 AI 回合
    Players[0]._isTurnActive = false
    Players[0].IsTurnActive = function() return false end
    CAB_Dispatcher.OnActivePlayerTurnEnd()

    -- 无弹窗时应严禁 respond_to_diplo_prompt
    local rBlocked = sendRpcAndSettle(ioLog, 30, "respond_to_diplo_prompt", { response_action = "LEAVE" })
    truthy(rBlocked.ok == false, "must block respond_to_diplo_prompt in AI turn without prompt")

    -- 触发 AI 边境屯兵质问弹窗
    CAB_Dispatcher.OnAILeaderMessage(1, DiploUIStateTypes.DIPLO_UI_STATE_DISCUSS_AGGRESSIVE_MILITARY_WARNING, "Move your troops!", 0, 0)
    local rResp = sendRpcAndSettle(ioLog, 31, "respond_to_diplo_prompt", {
        response_action = "DISCUSS_RESPONSE",
        button_id = 1,
    })
    truthy(rResp.ok == true and rResp.data.applied == true, "AI diplo prompt response should be allowed and applied")
    truthy(#state.diploEvents >= 1, "DoFromUIDiploEvent invoked")
    eq(state.diploEvents[#state.diploEvents].ev, FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_AGGRESSIVE_MILITARY_WARNING_RESPONSE, "mapped response event")
    truthy(state.leaveCount >= 1, "RequestLeaveLeader invoked")
    local rt = CAB_Dispatcher.GetRuntimeState()
    truthy(rt.in_leader_view == false and rt.has_pending_diplo_prompt == false, "leader view & prompt cleared after leave")
end)

registerTest("WPD-07", "ExecuteCityStateAction：送金、保护/撤保、送单位、资助改良、勒索、禁赠兵、停战与买断", function()
    local state, ioLog = setupDiploWorld()
    local rGold = sendRpcAndSettle(ioLog, 40, "execute_city_state_action", { minor_player_id = 22, action_type = "GIFT_GOLD", gold_amount = 250 })
    truthy(rGold.ok == true and rGold.data.gold_delta == -250 and rGold.data.influence_delta == 25, "GIFT_GOLD applied")

    local rProt = sendRpcAndSettle(ioLog, 41, "execute_city_state_action", { minor_player_id = 22, action_type = "PLEDGE_PROTECTION" })
    truthy(rProt.ok == true and rProt.data.is_protected_after == true, "PLEDGE_PROTECTION applied")

    local rRev = sendRpcAndSettle(ioLog, 42, "execute_city_state_action", { minor_player_id = 22, action_type = "REVOKE_PROTECTION" })
    truthy(rRev.ok == true and rRev.data.is_protected_after == false, "REVOKE_PROTECTION applied")

    local rUnit = sendRpcAndSettle(ioLog, 43, "execute_city_state_action", { minor_player_id = 22, action_type = "GIFT_UNIT", unit_id = 101 })
    truthy(rUnit.ok == true and #state.minorGiftUnitIds == 1, "GIFT_UNIT applied")

    local rImp = sendRpcAndSettle(ioLog, 44, "execute_city_state_action", { minor_player_id = 22, action_type = "GIFT_TILE_IMPROVEMENT", plot_x = 6, plot_y = 7 })
    truthy(rImp.ok == true and #state.minorGiftImpPlots == 1 and rImp.data.gold_delta == -200, "GIFT_TILE_IMPROVEMENT applied")

    local rBully = sendRpcAndSettle(ioLog, 45, "execute_city_state_action", { minor_player_id = 22, action_type = "BULLY_GOLD" })
    truthy(rBully.ok == true and rBully.data.gold_delta == 95, "BULLY_GOLD applied")

    local rSp = sendRpcAndSettle(ioLog, 46, "execute_city_state_action", { minor_player_id = 22, action_type = "TOGGLE_UNIT_SPAWNING", disable = true })
    truthy(rSp.ok == true and rSp.data.unit_spawning_disabled_after == true, "TOGGLE_UNIT_SPAWNING applied")

    -- 交战与停战
    state.atWar["0:22"] = true
    state.atWar["22:0"] = true
    local rPeace = sendRpcAndSettle(ioLog, 47, "execute_city_state_action", { minor_player_id = 22, action_type = "MAKE_PEACE" })
    truthy(rPeace.ok == true and rPeace.data.is_at_war_after == false, "MAKE_PEACE applied")

    -- 买断城邦
    local rBuy = sendRpcAndSettle(ioLog, 48, "execute_city_state_action", { minor_player_id = 22, action_type = "BUYOUT" })
    truthy(rBuy.ok == true and rBuy.data.minor_alive_after == false, "BUYOUT applied")
end)

registerTest("WPD-08", "AI 回合白名单门控：放行 3 项只读查询、拦截普通写指令", function()
    local _, ioLog = setupDiploWorld()
    Players[0].IsTurnActive = function() return false end
    CAB_Dispatcher.OnActivePlayerTurnEnd()

    truthy(sendRpcAndSettle(ioLog, 50, "get_diplomacy_overview", {}).ok == true, "get_diplomacy_overview allowed in AI turn")
    truthy(sendRpcAndSettle(ioLog, 51, "get_pending_diplo_prompt", {}).ok == true, "get_pending_diplo_prompt allowed in AI turn")
    truthy(sendRpcAndSettle(ioLog, 52, "get_city_states_overview", {}).ok == true, "get_city_states_overview allowed in AI turn")

    truthy(sendRpcAndSettle(ioLog, 53, "propose_or_execute_deal", { target_player_id = 1, deal_spec = { from_us = { { type = "GOLD", amount = 10 } } } }).ok == false, "propose_or_execute_deal blocked in AI turn")
    truthy(sendRpcAndSettle(ioLog, 54, "execute_diplomacy_action", { target_player_id = 1, action_type = "DENOUNCE" }).ok == false, "execute_diplomacy_action blocked in AI turn")
    truthy(sendRpcAndSettle(ioLog, 55, "execute_city_state_action", { minor_player_id = 22, action_type = "GIFT_GOLD", gold_amount = 250 }).ok == false, "execute_city_state_action blocked in AI turn")
end)

registerTest("WPD-09", "DIPLO 伴生上下文初始化：不递增 turn_event_seq、不覆盖 turn_overview_auto", function()
    local _, ioLog = setupDiploWorld()
    local beforeSeq = CAB_Dispatcher.GetRuntimeState().turn_event_seq
    local beforeOverviews = ioLog.overviews
    truthy(CAB_Dispatcher.Initialize(nil, { contextRole = "DIPLO" }) == true, "DIPLO Initialize ok")
    local rt = CAB_Dispatcher.GetRuntimeState()
    eq(rt.context_role, "DIPLO", "context_role should be DIPLO")
    eq(rt.turn_event_seq, beforeSeq, "DIPLO context must not increment turn_event_seq")
    eq(ioLog.overviews, beforeOverviews, "DIPLO context must not push turn_overview_auto")
end)

return {
    passed = passedCount,
    failed = failedCount,
    results = results,
    guardViolations = S.getGuardViolations and S.getGuardViolations() or 0,
    unimplementedCalls = S.getUnimplementedCalls and S.getUnimplementedCalls() or 0,
}
