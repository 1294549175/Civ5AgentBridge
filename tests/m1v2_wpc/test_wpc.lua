-- =============================================================================
-- 文件：tests/m1v2_wpc/test_wpc.lua
-- 职责：M1-V2 WP-C（宗教全系统、意识形态与非议会类硬阻塞闭环）专项离线测试。
--       基于 tests/m1sub3/engine_stubs.lua 构建宗教、信条、自动信仰购买、意识形态、
--       三类伟人阻塞与考古挖掘弹窗的完整有状态桩，端到端验证采集/执行/调度闭环。
-- =============================================================================

local S = CAB_TEST_STUBS
assert(type(S) == "table", "engine_stubs.lua must be loaded before test_wpc.lua")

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

local function test(id, title, fn)
    local ok, err = pcall(fn)
    if ok then
        passedCount = passedCount + 1
        table.insert(results, { id = id, title = title, status = "PASS", message = "" })
    else
        failedCount = failedCount + 1
        local msg = (type(err) == "table" and err.__assert) and err.msg or tostring(err)
        table.insert(results, { id = id, title = title, status = "FAIL", message = msg })
    end
end

-- -----------------------------------------------------------------------------
-- 构造 WP-C 宗教、意识形态、伟人与考古有状态模拟世界
-- -----------------------------------------------------------------------------
local function setupWpcWorld()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 20,
        height = 20,
        turn = 120,
        players = {
            { id = 0, team = 0, name = "Wu Zetian", civ = "China", gold = 500 },
            { id = 1, team = 1, name = "Catherine", civ = "Russia", gold = 300 },
            { id = 2, team = 2, name = "Pacal", civ = "Maya", gold = 200 },
        },
        visibleAll = 0,
    })

    -- 玩家 0 仅遇见玩家 1，未遇见玩家 2（验证宗教与意识形态迷雾红线）
    local metMap = {
        [0] = { [0] = true, [1] = true, [2] = false },
        [1] = { [0] = true, [1] = true },
        [2] = { [2] = true },
    }
    for tid = 0, 2 do
        rawset(Teams[tid], "IsHasMet", function(_, otherTid)
            return metMap[tid] ~= nil and metMap[tid][otherTid] == true
        end)
    end

    -- 城市布局：己方北京 (5,5)，已遇俄国莫斯科 (8,8 可见)，未遇玛雅帕伦克 (15,15 不可见)
    local cBeijing = w:addCity({ owner = 0, id = 1001, name = "Beijing", x = 5, y = 5, pop = 10, isCapital = true })
    local cMoscow = w:addCity({ owner = 1, id = 2001, name = "Moscow", x = 8, y = 8, pop = 8, isCapital = true })
    local cPalenque = w:addCity({ owner = 2, id = 3001, name = "Palenque", x = 15, y = 15, pop = 7, isCapital = true })

    -- 将 (15,15) 设为对玩家 0 不可见/未揭盲，验证他国城市迷雾过滤
    local pPalPlot = Map.GetPlot(15, 15)
    rawset(pPalPlot, "IsVisible", function(_, tid) return tid == 2 end)
    rawset(pPalPlot, "IsRevealed", function(_, tid) return tid == 2 end)

    -- 枚举补全
    ButtonPopupTypes = ButtonPopupTypes or {}
    ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED = 15
    ButtonPopupTypes.BUTTONPOPUP_CHOOSE_ARCHAEOLOGY = 42
    ButtonPopupTypes.BUTTONPOPUP_FOUND_RELIGION = 43

    ReligionTypes = {
        RELIGION_PANTHEON = 0,
        RELIGION_BUDDHISM = 1,
        RELIGION_CHRISTIANITY = 2,
        RELIGION_ISLAM = 3,
        RELIGION_TAOISM = 4,
    }
    BeliefTypes = { NO_BELIEF = -1 }
    FaithPurchaseTypes = {
        NO_AUTOMATIC_FAITH_PURCHASE = 0,
        FAITH_PURCHASE_SAVE_PROPHET = 1,
        FAITH_PURCHASE_UNIT = 2,
        FAITH_PURCHASE_BUILDING = 3,
    }
    PublicOpinionTypes = {
        PUBLIC_OPINION_CONTENT = 0,
        PUBLIC_OPINION_DISSIDENTS = 1,
        PUBLIC_OPINION_CIVIL_RESISTANCE = 2,
        PUBLIC_OPINION_REVOLUTIONARY_WAVE = 3,
    }
    YieldTypes = YieldTypes or {}
    YieldTypes.YIELD_FAITH = 5

    EndTurnBlockingTypes.ENDTURN_BLOCKING_FOUND_PANTHEON = 12
    EndTurnBlockingTypes.ENDTURN_BLOCKING_FOUND_RELIGION = 13
    EndTurnBlockingTypes.ENDTURN_BLOCKING_ENHANCE_RELIGION = 14
    EndTurnBlockingTypes.ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF = 15
    EndTurnBlockingTypes.ENDTURN_BLOCKING_FAITH_GREAT_PERSON = 16
    EndTurnBlockingTypes.ENDTURN_BLOCKING_MAYA_LONG_COUNT = 18
    EndTurnBlockingTypes.ENDTURN_BLOCKING_FREE_ITEMS = 19
    EndTurnBlockingTypes.ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY = 22
    EndTurnBlockingTypes.ENDTURN_BLOCKING_CHOOSE_IDEOLOGY = 23

    GameDefines.MAX_CIV_PLAYERS = 3
    GameDefines.SWITCH_POLICY_BRANCHES_ANARCHY_TURNS = 2
    GameDefines.SWITCH_POLICY_BRANCHES_TENETS_LOST = 2

    -- 扩展 GameInfo 表
    GameInfo.Religions = buildMockGameInfoList({
        { ID = 0, Type = "RELIGION_PANTHEON", Description = "Pantheon" },
        { ID = 1, Type = "RELIGION_BUDDHISM", Description = "Buddhism" },
        { ID = 2, Type = "RELIGION_CHRISTIANITY", Description = "Christianity" },
        { ID = 3, Type = "RELIGION_ISLAM", Description = "Islam" },
        { ID = 4, Type = "RELIGION_TAOISM", Description = "Taoism" },
    })
    GameInfo.Beliefs = buildMockGameInfoList({
        { ID = 0, Type = "BELIEF_DESERT_FOLKLORE", Pantheon = true, ShortDescription = "Desert Folklore", Description = "+1 Faith from Desert" },
        { ID = 1, Type = "BELIEF_GOD_KING", Pantheon = true, ShortDescription = "God-King", Description = "+1 all yields in Capital" },
        { ID = 10, Type = "BELIEF_TITHE", Founder = true, ShortDescription = "Tithe", Description = "+1 Gold per 4 followers" },
        { ID = 11, Type = "BELIEF_WORLD_CHURCH", Founder = true, ShortDescription = "World Church", Description = "+1 Culture per 5 foreign followers" },
        { ID = 20, Type = "BELIEF_PAGODAS", Follower = true, ShortDescription = "Pagodas", Description = "Buy Pagodas with Faith" },
        { ID = 21, Type = "BELIEF_RELIGIOUS_COMMUNITY", Follower = true, ShortDescription = "Religious Community", Description = "+1% Prod per follower" },
        { ID = 30, Type = "BELIEF_ITINERANT_PREACHERS", Enhancer = true, ShortDescription = "Itinerant Preachers", Description = "Religion spreads 30% further" },
        { ID = 40, Type = "BELIEF_JESUIT_EDUCATION", Reformation = true, ShortDescription = "Jesuit Education", Description = "Buy Universities with Faith" },
    })
    GameInfo.Eras = buildMockGameInfoList({
        { ID = 0, Type = "ERA_ANCIENT", Description = "Ancient Era" },
        { ID = 1, Type = "ERA_CLASSICAL", Description = "Classical Era" },
        { ID = 4, Type = "ERA_INDUSTRIAL", Description = "Industrial Era" },
        { ID = 5, Type = "ERA_MODERN", Description = "Modern Era" },
    })
    GameInfo.PolicyBranchTypes = buildMockGameInfoList({
        { ID = 0, Type = "POLICY_BRANCH_TRADITION", Description = "Tradition", PurchaseByLevel = false },
        { ID = 1, Type = "POLICY_BRANCH_RATIONALISM", Description = "Rationalism", PurchaseByLevel = false },
        { ID = 9, Type = "POLICY_BRANCH_FREEDOM", Description = "Freedom", PurchaseByLevel = true },
        { ID = 10, Type = "POLICY_BRANCH_ORDER", Description = "Order", PurchaseByLevel = true },
        { ID = 11, Type = "POLICY_BRANCH_AUTOCRACY", Description = "Autocracy", PurchaseByLevel = true },
    })
    GameInfo.Units = buildMockGameInfoList({
        { ID = 100, Type = "UNIT_PROPHET", Description = "Great Prophet", Special = "SPECIALUNIT_PEOPLE", FoundReligion = true },
        { ID = 101, Type = "UNIT_SCIENTIST", Description = "Great Scientist", Special = "SPECIALUNIT_PEOPLE" },
        { ID = 102, Type = "UNIT_ENGINEER", Description = "Great Engineer", Special = "SPECIALUNIT_PEOPLE" },
        { ID = 103, Type = "UNIT_MISSIONARY", Description = "Missionary", Special = nil },
        { ID = 104, Type = "UNIT_ARCHAEOLOGIST", Description = "Archaeologist", Special = nil },
    })
    GameInfo.Buildings = buildMockGameInfoList({
        { ID = 200, Type = "BUILDING_PAGODA", Description = "Pagoda" },
    })
    GameInfo.GreatWorkSlots = buildMockGameInfoList({
        { ID = 0, Type = "GREAT_WORK_SLOT_ART_ARTIFACT" },
        { ID = 1, Type = "GREAT_WORK_SLOT_LITERATURE" },
    })
    GameInfo.GreatWorkArtifactClasses = buildMockGameInfoList({
        { ID = 0, Type = "ARTIFACT_BATTLE_MELEE" },
        { ID = 1, Type = "ARTIFACT_BARBARIAN_CAMP" },
        { ID = 2, Type = "ARTIFACT_WRITING" },
    })

    -- 有状态世界数据结构
    local st = {
        faith = { [0] = 50, [1] = 200, [2] = 200 },
        hasPantheon = { [0] = false, [1] = true, [2] = true },
        canPantheonNow = { [0] = true, [1] = false, [2] = false },
        pantheonBelief = { [0] = -1, [1] = 1, [2] = -1 },
        hasReligion = { [0] = false, [1] = true, [2] = true },
        religionId = { [0] = -1, [1] = 1, [2] = 2 },
        byzantineBonus = { [0] = false },
        religionBeliefs = {
            [1] = { 1, 11 },
            [2] = { 21 },
        },
        availablePantheon = { 0 },
        availableFounder = { 10 },
        availableFollower = { 20, 21 },
        availableEnhancer = { 30 },
        availableReformation = { 40 },
        faithPrefType = { [0] = 0 },
        faithPrefItem = { [0] = 0 },
        playerEra = { [0] = 1, [1] = 5, [2] = 5 },
        ideology = { [0] = -1, [1] = 10, [2] = 11 },
        freePoliciesByBranch = { [9] = 2, [10] = 1, [11] = 1 },
        opinionType = { [0] = 0 },
        opinionUnhappiness = { [0] = 0 },
        preferredIdeology = { [0] = -1 },
        freeTenets = { [0] = 0 },
        finishedBranches = { [0] = { [1] = true } }, -- 完成理性，未完成传统
        freeGp = { [0] = 0 },
        faithGp = { [0] = 0 },
        mayaBoosts = { [0] = 0 },
        mayaBaktun = { [0] = { [101] = 1 } }, -- 大科已在第 1 巴克图选过
        digPlot = nil,
        hasArtSlot = true,
        hasWritingSlot = true,
        closedPopups = {},
    }

    -- 原生弹窗关窗模拟
    local mockPopups = {
        ["/InGame/ChoosePantheonPopup"] = { _hidden = false },
        ["/InGame/ChooseReligionPopup"] = { _hidden = false },
        ["/InGame/ChooseIdeologyPopup"] = { _hidden = false },
        ["/InGame/ChooseArchaeologyPopup"] = { _hidden = false },
    }
    for path, ctrl in pairs(mockPopups) do
        ctrl._path = path
        ctrl.IsHidden = function(self) return self._hidden end
    end
    ContextPtr = {
        LookUpControl = function(_, path) return mockPopups[path] end,
    }
    UIManager = {
        DequeuePopup = function(_, ctrl)
            if ctrl ~= nil then
                ctrl._hidden = true
                table.insert(st.closedPopups, ctrl._path)
            end
        end,
    }

    -- 注入玩家方法
    for pid = 0, 2 do
        local p = Players[pid]
        p.IsEverAlive = function() return true end
        p.GetCivilizationShortDescription = function()
            return (pid == 0 and "China") or (pid == 1 and "Russia") or "Maya"
        end
        p.GetFaith = function() return st.faith[pid] or 0 end
        p.GetTotalFaithPerTurn = function() return 12 end
        p.GetFaithPerTurnFromCities = function() return 8 end
        p.GetFaithPerTurnFromMinorCivs = function() return 2 end
        p.GetFaithPerTurnFromReligion = function() return 2 end
        p.GetMinimumFaithNextGreatProphet = function() return 200 end
        p.CanCreatePantheon = function(_, checkFaith)
            if st.hasPantheon[pid] then return false end
            if checkFaith then return st.canPantheonNow[pid] == true end
            return true
        end
        p.HasCreatedPantheon = function() return st.hasPantheon[pid] == true end
        p.GetBeliefInPantheon = function() return st.pantheonBelief[pid] or -1 end
        p.HasCreatedReligion = function() return st.hasReligion[pid] == true end
        p.GetReligionCreatedByPlayer = function() return st.religionId[pid] or -1 end
        p.IsTraitBonusReligiousBelief = function() return st.byzantineBonus[pid] == true end
        p.GetFaithPurchaseType = function() return st.faithPrefType[pid] or 0 end
        p.GetFaithPurchaseIndex = function() return st.faithPrefItem[pid] or 0 end
        p.GetCurrentEra = function() return st.playerEra[pid] or 0 end
        p.IsCanPurchaseAnyCity = function(_, _, _, uId, bId)
            return uId == 103 or bId == 200
        end
        p.DoesUnitPassFaithPurchaseCheck = function(_, uId) return uId == 103 end
        p.GetLateGamePolicyTree = function() return st.ideology[pid] or -1 end
        p.GetPublicOpinionType = function() return st.opinionType[pid] or 0 end
        p.GetPublicOpinionUnhappiness = function() return st.opinionUnhappiness[pid] or 0 end
        p.GetPublicOpinionPreferredIdeology = function() return st.preferredIdeology[pid] or -1 end
        p.GetNumPoliciesInBranch = function() return 4 end
        p.GetNumFreeTenets = function() return st.freeTenets[pid] or 0 end
        p.IsPolicyBranchFinished = function(_, bId)
            return st.finishedBranches[pid] ~= nil and st.finishedBranches[pid][bId] == true
        end
        p.CanTrain = function(_, uId)
            return uId == 100 or uId == 101 or uId == 102
        end
        p.GetNumFreeGreatPeople = function() return st.freeGp[pid] or 0 end
        p.GetNumFaithGreatPeople = function() return st.faithGp[pid] or 0 end
        p.GetNumMayaBoosts = function() return st.mayaBoosts[pid] or 0 end
        p.IsFreeMayaGreatPersonChoice = function() return false end
        p.GetUnitBaktun = function(_, uId)
            return (st.mayaBaktun[pid] and st.mayaBaktun[pid][uId]) or 0
        end
        p.GetNextDigCompletePlot = function() return (pid == 0) and st.digPlot or nil end
        p.HasAvailableGreatWorkSlot = function(_, slotId)
            if slotId == 0 then return st.hasArtSlot end
            if slotId == 1 then return st.hasWritingSlot end
            return false
        end
        p.GetWrittenArtifactCulture = function() return 350 end
    end

    -- 注入城市方法
    local function attachCityReligionMethods(cityObj, majRel, followersMap, pressureMap, isHoly)
        cityObj.GetReligiousMajority = function() return majRel end
        cityObj.IsHolyCityAnyReligion = function() return isHoly == true end
        cityObj.GetNumFollowers = function(_, relId) return followersMap[relId] or 0 end
        cityObj.GetPressurePerTurn = function(_, relId)
            local p = pressureMap[relId] or 0
            return p, (p > 0 and 1 or 0)
        end
        cityObj.GetUnitFaithPurchaseCost = function(_, uId) return (uId == 103) and 200 or 0 end
        cityObj.GetBuildingFaithPurchaseCost = function(_, bId) return (bId == 200) and 200 or 0 end
    end
    attachCityReligionMethods(cBeijing, 0, { [0] = 6, [1] = 2 }, { [1] = 12 }, false)
    attachCityReligionMethods(cMoscow, 1, { [1] = 7 }, { [1] = 30 }, true)
    attachCityReligionMethods(cPalenque, 2, { [2] = 6 }, { [2] = 24 }, true)

    -- 注入 Game 宗教与意识形态方法（故意不定义 Game.GetAvailableReligions 以验证 WP-0 避坑）
    Game.GetAvailableReligions = nil
    Game.GetMinimumFaithNextPantheon = function() return 10 end
    Game.GetNumReligionsStillToFound = function() return 3 end
    Game.HasBeenFounded = function(relId) return relId == 1 or relId == 2 or st.religionId[0] == relId end
    Game.GetReligionName = function(relId)
        local row = GameInfo.Religions[relId]
        return row and row.Description or tostring(relId)
    end
    Game.GetBeliefsInReligion = function(relId) return st.religionBeliefs[relId] or {} end
    Game.GetHolyCityForReligion = function(relId, pid)
        if pid == 0 and st.hasReligion[0] then return cBeijing end
        if pid == 1 then return cMoscow end
        if pid == 2 then return cPalenque end
        return nil
    end
    Game.GetNumCitiesFollowing = function(relId) return (relId == 1 and 4) or (relId == 2 and 3) or 1 end
    Game.GetAvailablePantheonBeliefs = function() return st.availablePantheon end
    Game.GetAvailableFounderBeliefs = function() return st.availableFounder end
    Game.GetAvailableFollowerBeliefs = function() return st.availableFollower end
    Game.GetAvailableEnhancerBeliefs = function() return st.availableEnhancer end
    Game.GetAvailableReformationBeliefs = function() return st.availableReformation end
    Game.GetNumFreePolicies = function(branchId) return st.freePoliciesByBranch[branchId] or 0 end
    Game.GetArtifactName = function() return "Ancient Sword" end

    -- 注入 Network 发包桩（模拟跨帧生效）
    local function removeVal(list, v)
        for i = #list, 1, -1 do
            if list[i] == v then table.remove(list, i) end
        end
    end

    Network.SendFoundPantheon = function(pid, beliefId)
        local isRef = false
        for _, id in ipairs(st.availableReformation) do
            if id == beliefId then isRef = true break end
        end
        if isRef then
            removeVal(st.availableReformation, beliefId)
            local relId = st.religionId[pid]
            st.religionBeliefs[relId] = st.religionBeliefs[relId] or {}
            table.insert(st.religionBeliefs[relId], beliefId)
            Players[pid]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
        else
            st.hasPantheon[pid] = true
            st.canPantheonNow[pid] = false
            st.pantheonBelief[pid] = beliefId
            st.faith[pid] = math.max(0, (st.faith[pid] or 0) - 10)
            removeVal(st.availablePantheon, beliefId)
            Players[pid]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
        end
    end

    Network.SendFoundReligion = function(pid, relId, _, b1, b2, b3, b4)
        st.hasReligion[pid] = true
        st.religionId[pid] = relId
        local list = {}
        if st.hasPantheon[pid] and st.pantheonBelief[pid] >= 0 then
            table.insert(list, st.pantheonBelief[pid])
        end
        for _, b in ipairs({ b1, b2, b3, b4 }) do
            if type(b) == "number" and b >= 0 then
                table.insert(list, b)
                removeVal(st.availablePantheon, b)
                removeVal(st.availableFounder, b)
                removeVal(st.availableFollower, b)
                removeVal(st.availableEnhancer, b)
            end
        end
        st.religionBeliefs[relId] = list
        Players[pid]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
    end

    Network.SendEnhanceReligion = function(pid, relId, _, b4, b5)
        st.religionBeliefs[relId] = st.religionBeliefs[relId] or {}
        table.insert(st.religionBeliefs[relId], b4)
        table.insert(st.religionBeliefs[relId], b5)
        removeVal(st.availableFollower, b4)
        removeVal(st.availableEnhancer, b5)
        Players[pid]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
    end

    Network.SendFaithPurchase = function(pid, pType, itemId)
        st.faithPrefType[pid] = pType
        st.faithPrefItem[pid] = itemId
    end

    Network.SendIdeologyChoice = function(pid, branchId)
        st.ideology[pid] = branchId
        st.freeTenets[pid] = st.freePoliciesByBranch[branchId] or 0
        Players[pid]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
    end

    Network.SendChangeIdeology = function()
        local pref = st.preferredIdeology[0]
        if pref ~= nil and pref >= 0 then
            st.ideology[0] = pref
            st.opinionUnhappiness[0] = 0
        end
    end

    Network.SendGreatPersonChoice = function(pid)
        st.freeGp[pid] = math.max(0, (st.freeGp[pid] or 0) - 1)
        Players[pid]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
    end

    Network.SendFaithGreatPersonChoice = function(pid)
        st.faithGp[pid] = math.max(0, (st.faithGp[pid] or 0) - 1)
        Players[pid]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
    end

    Network.SendMayaBonusChoice = function(pid, unitId)
        st.mayaBoosts[pid] = math.max(0, (st.mayaBoosts[pid] or 0) - 1)
        st.mayaBaktun[pid][unitId] = 2
        Players[pid]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
    end

    Network.SendArchaeologyChoice = function(_, _, _)
        st.digPlot = nil
        Players[0]._s.blockingType = EndTurnBlockingTypes.NO_ENDTURN_BLOCKING_TYPE
    end

    local ioStub = {
        responses = {},
        Initialize = function() return true end,
        WritePayload = function() return true end,
        ReadPayload = function() return nil end,
        PushTurnOverview = function() return true end,
        WriteHeartbeat = function() return true end,
        PollIncomingRequest = function() return false end,
    }
    ioStub.SendRpcResponse = function(reqId, ok, data, errMsg)
        table.insert(ioStub.responses, { req_id = reqId, ok = ok, data = data, error = errMsg })
        return true
    end
    CAB_ExternalIO = ioStub
    local initOk = CAB_Dispatcher.Initialize(nil)
    truthy(initOk, "CAB_Dispatcher.Initialize should succeed")

    local function callRpc(reqId, method, params, settleFrames)
        ioStub.responses = {}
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
        truthy(#ioStub.responses >= 1, "RPC " .. method .. " must send response")
        return ioStub.responses[#ioStub.responses]
    end

    return w, st, ioStub, callRpc
end

-- =============================================================================
-- 用例 1：宗教总览查询 + 迷雾红线（未遇文明匿名化、不可见城市过滤、无 GetAvailableReligions）
-- =============================================================================
test("WPC-01", "GetReligionOverview 迷雾红线与可用宗教差集", function()
    local _, _, _, callRpc = setupWpcWorld()
    local resp = callRpc(1, "get_religion_overview", {})
    truthy(resp.ok, "get_religion_overview should succeed: " .. tostring(resp.error))
    local d = resp.data
    eq(d.faith, 50, "faith")
    eq(d.can_create_pantheon_now, true, "can_create_pantheon_now")
    eq(#d.world_religions, 2, "world_religions count")

    -- 检查已遇俄国 vs 未遇玛雅的迷雾脱敏
    local foundRussia, foundUnknown = false, false
    for _, wr in ipairs(d.world_religions) do
        if wr.religion_type == "RELIGION_BUDDHISM" then
            eq(wr.founder_id, 1, "met founder_id")
            eq(wr.holy_city_name, "Moscow", "met holy city")
            foundRussia = true
        elseif wr.religion_type == "RELIGION_CHRISTIANITY" then
            eq(wr.founder_id, -1, "unmet founder_id must be -1")
            eq(wr.founder_name, "Unknown", "unmet founder_name must be Unknown")
            eq(wr.holy_city_name, "Unknown", "unmet holy_city_name must be Unknown")
            eq(wr.holy_city_x, nil, "unmet holy_city_x must be nil")
            foundUnknown = true
        end
    end
    truthy(foundRussia and foundUnknown, "both met and unmet religions checked")

    -- 可用宗教应排除 PANTHEON(0) 及已创的 BUDDHISM(1) / CHRISTIANITY(2)，仅剩 ISLAM(3) & TAOISM(4)
    eq(#d.available_religions, 2, "available_religions count")

    -- city_religions 应仅含己方 Beijing 与可见 Moscow，不含不可见 Palenque
    eq(#d.city_religions, 2, "city_religions excludes hidden Palenque")
end)

-- =============================================================================
-- 用例 2：创立万神殿 + 跨帧结算 + 负向门控（重复创立拒绝）
-- =============================================================================
test("WPC-02", "FoundPantheon 跨帧结算与重复创立拦截", function()
    local w, st, _, callRpc = setupWpcWorld()
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_FOUND_PANTHEON

    local r1 = callRpc(2, "found_pantheon", { belief = "BELIEF_DESERT_FOLKLORE" }, 3)
    truthy(r1.ok, "found_pantheon ok")
    eq(r1.data.applied, true, "pantheon applied")
    eq(r1.data.faith_after, 40, "faith deducted")
    eq(r1.data.blocking_after, "NO_BLOCKING", "blocking cleared")
    truthy(#st.closedPopups >= 1, "native pantheon popup closed")

    local r2 = callRpc(3, "found_pantheon", { belief = "BELIEF_DESERT_FOLKLORE" })
    eq(r2.ok, false, "duplicate pantheon must fail")
end)

-- =============================================================================
-- 用例 3：创立宗教（含拜占庭 4 信条）+ 强化宗教 + 宗教改革信条闭环
-- =============================================================================
test("WPC-03", "FoundOrEnhanceReligion 创教/强教/改革全链路", function()
    local w, st, _, callRpc = setupWpcWorld()
    -- 先创万神殿
    callRpc(10, "found_pantheon", { belief = "BELIEF_DESERT_FOLKLORE" }, 3)

    -- 创立宗教
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_FOUND_RELIGION
    local rf = callRpc(11, "found_or_enhance_religion", {
        mode = "FOUND",
        religion = "RELIGION_TAOISM",
        founder_belief = "BELIEF_TITHE",
        follower_belief = "BELIEF_PAGODAS",
    }, 3)
    truthy(rf.ok and rf.data.applied == true, "found religion applied")
    eq(rf.data.religion_id, 4, "taoism id")
    eq(rf.data.blocking_after, "NO_BLOCKING", "found religion blocking cleared")

    -- 强化宗教
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_ENHANCE_RELIGION
    local re = callRpc(12, "found_or_enhance_religion", {
        mode = "ENHANCE",
        follower_belief = "BELIEF_RELIGIOUS_COMMUNITY",
        enhancer_belief = "BELIEF_ITINERANT_PREACHERS",
    }, 3)
    truthy(re.ok and re.data.applied == true, "enhance religion applied: " .. tostring(re.error))
    truthy(re.data.belief_count_after > re.data.belief_count_before, "belief count increased")

    -- 添加宗教改革信条（复用 SendFoundPantheon）
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF
    local rr = callRpc(13, "found_or_enhance_religion", {
        mode = "REFORMATION",
        reformation_belief = "BELIEF_JESUIT_EDUCATION",
    }, 3)
    truthy(rr.ok and rr.data.applied == true, "reformation belief applied")
    eq(rr.data.blocking_after, "NO_BLOCKING", "reformation blocking cleared")
end)

-- =============================================================================
-- 用例 4：自动信仰购买偏好设置（SAVE_PROPHET / UNIT / BUILDING / NONE）
-- =============================================================================
test("WPC-04", "SetFaithPurchasePreference 四种模式切换", function()
    local _, _, _, callRpc = setupWpcWorld()

    local r1 = callRpc(20, "set_faith_purchase_preference", { purchase_type = "SAVE_PROPHET" }, 3)
    truthy(r1.ok and r1.data.applied == true, "SAVE_PROPHET applied")
    eq(r1.data.current_type_after, FaithPurchaseTypes.FAITH_PURCHASE_SAVE_PROPHET, "type=SAVE_PROPHET")

    local r2 = callRpc(21, "set_faith_purchase_preference", { purchase_type = "UNIT", item = "UNIT_MISSIONARY" }, 3)
    truthy(r2.ok and r2.data.applied == true, "UNIT applied")
    eq(r2.data.current_item_after, 103, "unit=103")

    local r3 = callRpc(22, "set_faith_purchase_preference", { purchase_type = "BUILDING", item = "BUILDING_PAGODA" }, 3)
    truthy(r3.ok and r3.data.applied == true, "BUILDING applied")
    eq(r3.data.current_item_after, 200, "building=200")

    local r4 = callRpc(23, "set_faith_purchase_preference", { purchase_type = "NONE" }, 3)
    truthy(r4.ok and r4.data.applied == true, "NONE applied")
    eq(r4.data.current_type_after, 0, "type=NONE")
end)

-- =============================================================================
-- 用例 5：首次选择意识形态 + 迷雾脱敏 + 高不满革命切换意识形态
-- =============================================================================
test("WPC-05", "ChooseIdeology 首立与革命切换 + 迷雾脱敏", function()
    local w, st, _, callRpc = setupWpcWorld()
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_CHOOSE_IDEOLOGY

    local q = callRpc(30, "get_ideology_and_special_choices", {})
    truthy(q.ok, "query ideology ok: " .. tostring(q.error))
    eq(q.data.ideology.can_choose_ideology_now, true, "can_choose_ideology_now")
    -- 检查未遇玛雅(id=2)采纳 Autocracy(11) 时 adopted_count=1 但 adopted_by_met_players 为空
    for _, ideo in ipairs(q.data.ideology.available_ideologies) do
        if ideo.branch_type == "POLICY_BRANCH_AUTOCRACY" then
            eq(ideo.adopted_count, 1, "autocracy total count")
            eq(#ideo.adopted_by_met_players, 0, "unmet maya hidden from met list")
        elseif ideo.branch_type == "POLICY_BRANCH_FREEDOM" then
            eq(ideo.free_tenets_bonus, 2, "freedom early adopter 2 tenets")
        end
    end

    -- 首次选择自由
    local r1 = callRpc(31, "choose_ideology", { ideology = "POLICY_BRANCH_FREEDOM" }, 3)
    truthy(r1.ok and r1.data.applied == true, "first ideology applied")
    eq(r1.data.ideology_branch_type, "POLICY_BRANCH_FREEDOM", "branch=FREEDOM")
    eq(r1.data.free_tenets_after, 2, "2 free tenets granted")

    -- 无民众不满时革命必须被拒
    local rBad = callRpc(32, "choose_ideology", { is_revolution = true })
    eq(rBad.ok, false, "revolution blocked when unhappiness==0")

    -- 构造高不满度，优选秩序(10)，执行革命
    st.opinionType[0] = PublicOpinionTypes.PUBLIC_OPINION_REVOLUTIONARY_WAVE
    st.opinionUnhappiness[0] = 18
    st.preferredIdeology[0] = 10
    local rRev = callRpc(33, "choose_ideology", { is_revolution = true, ideology = "POLICY_BRANCH_ORDER" }, 3)
    truthy(rRev.ok and rRev.data.applied == true, "revolution applied")
    eq(rRev.data.ideology_branch_type, "POLICY_BRANCH_ORDER", "switched to ORDER")
end)

-- =============================================================================
-- 用例 6：自由伟人 / 信仰伟人（政策完成度校验）/ 玛雅长计历（巴克图去重）
-- =============================================================================
test("WPC-06", "ChooseFreeGreatPerson 三类伟人阻塞与资格守卫", function()
    local w, st, _, callRpc = setupWpcWorld()

    -- 1) 自由伟人（无万神殿不可选大预言家，可选大科）
    st.freeGp[0] = 1
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_FREE_ITEMS
    local rBadProphet = callRpc(40, "choose_free_great_person", { unit_type = "UNIT_PROPHET", source_kind = "FREE" })
    eq(rBadProphet.ok, false, "prophet blocked without pantheon")
    local rFree = callRpc(41, "choose_free_great_person", { unit_type = "UNIT_SCIENTIST" }, 3)
    truthy(rFree.ok and rFree.data.applied == true, "free scientist applied")
    eq(rFree.data.source_kind, "FREE", "auto-inferred FREE")

    -- 2) 信仰伟人（未完成传统不可选大工，已完成理性可选大科）
    st.faithGp[0] = 1
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_FAITH_GREAT_PERSON
    local rBadEng = callRpc(42, "choose_free_great_person", { unit_type = "UNIT_ENGINEER", source_kind = "FAITH" })
    eq(rBadEng.ok, false, "faith engineer blocked without finished Tradition")
    local rFaith = callRpc(43, "choose_free_great_person", { unit_type = "UNIT_SCIENTIST" }, 3)
    truthy(rFaith.ok and rFaith.data.applied == true, "faith scientist applied")
    eq(rFaith.data.source_kind, "FAITH", "auto-inferred FAITH")

    -- 3) 玛雅长计历（大科已在第 1 巴克图选过不可重复，大工可选）
    st.mayaBoosts[0] = 1
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_MAYA_LONG_COUNT
    local rBadMaya = callRpc(44, "choose_free_great_person", { unit_type = "UNIT_SCIENTIST", source_kind = "MAYA" })
    eq(rBadMaya.ok, false, "maya scientist blocked due to earlier baktun")
    local rMaya = callRpc(45, "choose_free_great_person", { unit_type = "UNIT_ENGINEER" }, 3)
    truthy(rMaya.ok and rMaya.data.applied == true, "maya engineer applied")
    eq(rMaya.data.source_kind, "MAYA", "auto-inferred MAYA")
end)

-- =============================================================================
-- 用例 7：考古挖掘抉择（弹窗捕获 + 普通文物/地标 + 书面文物槽位校验）
-- =============================================================================
test("WPC-07", "ChooseArchaeologyAction 弹窗捕获与普通/书面文物抉择", function()
    local w, st, _, callRpc = setupWpcWorld()
    local digPlot = Map.GetPlot(6, 6)
    digPlot.HasWrittenArtifact = function() return false end
    digPlot.GetArchaeologyArtifactType = function() return 0 end -- ARTIFACT_BATTLE_MELEE
    digPlot.GetArchaeologyArtifactPlayer1 = function() return 0 end
    digPlot.GetArchaeologyArtifactPlayer2 = function() return 1 end
    digPlot.GetArchaeologyArtifactEra = function() return 1 end
    st.digPlot = digPlot
    Players[0]._s.blockingType = EndTurnBlockingTypes.ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY

    -- 模拟引擎弹出 BUTTONPOPUP_CHOOSE_ARCHAEOLOGY（Data2 = 8888 为考古学家 ID）
    CAB_Dispatcher.OnGameMessagePopup({
        Type = ButtonPopupTypes.BUTTONPOPUP_CHOOSE_ARCHAEOLOGY,
        Data2 = 8888,
    })

    local q = callRpc(50, "get_ideology_and_special_choices", {})
    truthy(q.ok and q.data.archaeology.has_pending_dig == true, "pending dig visible")
    eq(q.data.archaeology.unit_id, 8888, "unit_id captured from popup")
    eq(#q.data.archaeology.available_choices, 3, "choices 1/2/3 available")

    -- 普通遗址拒绝 choice=4
    local rBad = callRpc(51, "choose_archaeology_action", { choice = "CULTURAL_RENAISSANCE" })
    eq(rBad.ok, false, "standard site rejects choice 4")

    -- 合法选择 LANDMARK(1)
    local rOk = callRpc(52, "choose_archaeology_action", { plot_x = 6, plot_y = 6, choice = "LANDMARK" }, 3)
    truthy(rOk.ok and rOk.data.applied == true, "landmark applied")
    eq(rOk.data.unit_id, 8888, "dispatched with captured unit_id")
    eq(rOk.data.blocking_after, "NO_BLOCKING", "archaeology blocking cleared")
end)

-- =============================================================================
-- 用例 8：AI 回合白名单放行新增 2 项只读查询、拦截新增 6 项写接口
-- =============================================================================
test("WPC-08", "AI 回合白名单门控：放行 2 只读、拦截 6 写指令", function()
    local w, _, _, callRpc = setupWpcWorld()
    Players[0]._s.isTurnActive = false
    CAB_Dispatcher.OnActivePlayerTurnEnd()

    local q1 = callRpc(60, "get_religion_overview", {})
    local q2 = callRpc(61, "get_ideology_and_special_choices", {})
    truthy(q1.ok and q2.ok, "both WP-C readonly queries allowed during AI turn")

    local writeMethods = {
        { "found_pantheon", { belief = "BELIEF_DESERT_FOLKLORE" } },
        { "found_or_enhance_religion", { mode = "FOUND" } },
        { "set_faith_purchase_preference", { purchase_type = "NONE" } },
        { "choose_ideology", { ideology = "POLICY_BRANCH_FREEDOM" } },
        { "choose_free_great_person", { unit_type = "UNIT_SCIENTIST" } },
        { "choose_archaeology_action", { choice = 1 } },
    }
    for idx, item in ipairs(writeMethods) do
        local r = callRpc(61 + idx, item[1], item[2])
        eq(r.ok, false, item[1] .. " must be blocked during AI turn")
    end
end)

return {
    passed = passedCount,
    failed = failedCount,
    results = results,
}
