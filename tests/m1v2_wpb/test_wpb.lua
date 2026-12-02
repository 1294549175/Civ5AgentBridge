-- =============================================================================
-- 文件：tests/m1v2_wpb/test_wpb.lua
-- 职责：M1-V2 WP-B（完整城市治理、攻城占领弹窗处置与市民/专家微操）专项离线测试。
--       基于 tests/m1sub3/engine_stubs.lua 扩展 WP-B 所需的城市生产、市民、专家、
--       队列删改、卖建筑、攻城弹窗与关窗信号量模拟，端到端验证采集/执行/调度/UI 闭环。
-- =============================================================================

local S = CAB_TEST_STUBS
assert(type(S) == "table", "engine_stubs.lua must be loaded before test_wpb.lua")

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
-- 构造 WP-B 有状态城市治理与攻城弹窗模拟世界
-- -----------------------------------------------------------------------------
local function setupWpbWorld()
    ensureModulesLoaded()
    local w = S.newWorld({
        width = 20,
        height = 20,
        turn = 35,
        players = {
            { id = 0, team = 0, name = "Wu Zetian", civ = "China", gold = 300 },
            { id = 1, team = 1, name = "Catherine", civ = "Russia", gold = 100 },
            { id = 2, team = 2, name = "Geneva", civ = "Minor", gold = 50 },
        },
        visibleAll = 0,
    })

    ButtonPopupTypes = ButtonPopupTypes or {}
    ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED = 15

    CityAIFocusTypes = {
        CITY_AI_FOCUS_TYPE_DEFAULT = -1,
        CITY_AI_FOCUS_TYPE_FOOD = 0,
        CITY_AI_FOCUS_TYPE_PRODUCTION = 1,
        CITY_AI_FOCUS_TYPE_GOLD = 2,
        CITY_AI_FOCUS_TYPE_SCIENCE = 3,
        CITY_AI_FOCUS_TYPE_CULTURE = 4,
        CITY_AI_FOCUS_TYPE_GREAT_PEOPLE = 5,
        CITY_AI_FOCUS_TYPE_PRODUCTION_GROWTH = 6,
        CITY_AI_FOCUS_TYPE_GOLD_GROWTH = 7,
        CITY_AI_FOCUS_TYPE_FAITH = 8,
    }

    TaskTypes.TASK_CREATE_PUPPET = 101
    TaskTypes.TASK_ANNEX_PUPPET = 102
    TaskTypes.TASK_RAZE = 103
    TaskTypes.TASK_UNRAZE = 104
    TaskTypes.TASK_CHANGE_WORKING_PLOT = 105
    TaskTypes.TASK_ADD_SPECIALIST = 106
    TaskTypes.TASK_REMOVE_SPECIALIST = 107
    TaskTypes.TASK_NO_AUTO_ASSIGN_SPECIALISTS = 108
    TaskTypes.TASK_REMOVE_SLACKER = 109

    GameMessageTypes.GAMEMESSAGE_POP_ORDER = 201
    GameMessageTypes.GAMEMESSAGE_SWAP_ORDER = 202
    GameDefines.DEFAULT_SPECIALIST = 0

    local savedGI = GameInfo
    local buildingRows = {
        { ID = 0, Type = "BUILDING_GRANARY", Description = "粮仓", BuildingClass = "BUILDINGCLASS_GRANARY" },
        { ID = 20, Type = "BUILDING_UNIVERSITY", Description = "大学", BuildingClass = "BUILDINGCLASS_UNIVERSITY", SpecialistType = "SPECIALIST_SCIENTIST" },
        { ID = 21, Type = "BUILDING_GREAT_LIBRARY", Description = "大图书馆", BuildingClass = "BUILDINGCLASS_GREAT_LIBRARY" },
        { ID = 22, Type = "BUILDING_NATIONAL_COLLEGE", Description = "国立学院", BuildingClass = "BUILDINGCLASS_NATIONAL_COLLEGE" },
    }
    GameInfo = setmetatable({
        Buildings = buildMockGameInfoList(buildingRows),
        BuildingClasses = buildMockGameInfoList({
            { ID = 0, Type = "BUILDINGCLASS_GRANARY", MaxGlobalInstances = -1, MaxPlayerInstances = -1, MaxTeamInstances = -1 },
            { ID = 1, Type = "BUILDINGCLASS_UNIVERSITY", MaxGlobalInstances = -1, MaxPlayerInstances = -1, MaxTeamInstances = -1 },
            { ID = 2, Type = "BUILDINGCLASS_GREAT_LIBRARY", MaxGlobalInstances = 1, MaxPlayerInstances = -1, MaxTeamInstances = -1 },
            { ID = 3, Type = "BUILDINGCLASS_NATIONAL_COLLEGE", MaxGlobalInstances = -1, MaxPlayerInstances = 1, MaxTeamInstances = -1 },
        }),
        Specialists = buildMockGameInfoList({
            { ID = 0, Type = "SPECIALIST_CITIZEN", GreatPeopleUnitClass = nil, GreatPeopleRateChange = 0 },
            { ID = 1, Type = "SPECIALIST_SCIENTIST", GreatPeopleUnitClass = "UNITCLASS_SCIENTIST", GreatPeopleRateChange = 3 },
        }),
        UnitClasses = buildMockGameInfoList({
            { ID = 10, Type = "UNITCLASS_SCIENTIST" },
        }),
    }, { __index = savedGI })

    local pCapital = w:addCity({
        owner = 0, id = 1001, name = "北京", x = 10, y = 10, pop = 6, isCapital = true,
    })
    local pCaptured = w:addCity({
        owner = 0, id = 2002, name = "莫斯科", x = 14, y = 14, pop = 4, isCapital = false, isOccupied = true,
    })

    local pPlayer = Players[0]
    local plotCenter = Map.GetPlot(10, 10)
    local plotTile1 = Map.GetPlot(11, 10)
    local plotTile2 = Map.GetPlot(10, 11)
    local plotHidden = Map.GetPlot(12, 10)

    local function patchPlot(pPlot, ownerId, revealed)
        rawset(pPlot, "GetOwner", function() return ownerId end)
        rawset(pPlot, "IsRevealed", function(_, teamId) return teamId == 0 and revealed == true end)
    end
    patchPlot(plotCenter, 0, true)
    patchPlot(plotTile1, 0, true)
    patchPlot(plotTile2, 0, true)
    patchPlot(plotHidden, 0, false)

    -- 覆盖 plotTile1.GetResourceType 检验 F-06（未解锁科技对 team 0 返回 -1）
    rawset(plotTile1, "GetResourceType", function(_, teamId)
        if teamId == nil or teamId == -1 then
            table.insert(w.violations, "F-06: GetResourceType called without activeTeam")
            return 1
        end
        return -1
    end)

    local function enhanceCity(pCity, opts)
        pCity._focus = CityAIFocusTypes.CITY_AI_FOCUS_TYPE_DEFAULT
        pCity._avoidGrowth = false
        pCity._noAutoSpecialists = false
        pCity._slackerCount = opts.slackers or 1
        pCity._specialists = opts.specialists or { [20] = 0 }
        pCity._worked = opts.worked or { [1] = true }
        pCity._forced = opts.forced or {}
        pCity._plots = opts.plots or { [0] = plotCenter, [1] = plotTile1, [2] = plotTile2, [3] = plotHidden }
        pCity._queue = opts.queue or {
            { orderType = OrderTypes.ORDER_CONSTRUCT, data1 = 21 },
            { orderType = OrderTypes.ORDER_TRAIN, data1 = 0 },
        }
        pCity._realBuildings = opts.realBuildings or { [0] = 1, [20] = 1 }
        pCity._originalOwner = opts.originalOwner or 0
        pCity._previousOwner = opts.previousOwner or 0
        pCity._sellable = opts.sellable or { [0] = true }
        pCity._canRaze = (opts.canRaze ~= false)
        pCity._isPuppet = (opts.isPuppet == true)
        pCity._isRazing = (opts.isRazing == true)
        pCity._isResistance = false

        function pCity:IsPuppet() return self._isPuppet end
        function pCity:IsRazing() return self._isRazing end
        function pCity:IsResistance() return self._isResistance end
        function pCity:GetNumRealBuilding(bldId) return self._realBuildings[bldId] or 0 end
        function pCity:GetOrderQueueLength() return #self._queue end
        function pCity:GetOrderFromQueue(idx)
            local item = self._queue[idx + 1]
            if not item then return nil end
            return item.orderType, item.data1, -1, false, false
        end
        function pCity:CanConstruct(bldId, _, bTestVisible)
            if bldId == 21 then return true end
            if bldId == 22 then return bTestVisible == 1 end
            return false
        end
        function pCity:CanConstructTooltip(bldId)
            if bldId == 22 then return "[COLOR_WARNING_TEXT]需要所有城市建成图书馆[ENDCOLOR][NEWLINE]无法建造" end
            return ""
        end
        function pCity:GetBuildingProductionNeeded(bldId) return (bldId == 21) and 185 or 125 end
        function pCity:GetBuildingProduction(bldId) return (bldId == 21) and 50 or 0 end
        function pCity:GetBuildingProductionTurnsLeft(bldId) return (bldId == 21) and 9 or 12 end
        function pCity:CanTrain(uId) return uId == 0 end
        function pCity:GetUnitProductionNeeded() return 40 end
        function pCity:GetUnitProduction() return 10 end
        function pCity:GetUnitProductionTurnsLeft() return 3 end
        function pCity:CanCreate() return false end
        function pCity:CanMaintain() return false end

        function pCity:GetFocusType() return self._focus end
        function pCity:IsForcedAvoidGrowth() return self._avoidGrowth end
        function pCity:IsNoAutoAssignSpecialists() return self._noAutoSpecialists end
        function pCity:GetSpecialistCount(specId)
            if specId == 0 then return self._slackerCount end
            if specId == 1 then return self._specialists[20] or 0 end
            return 0
        end
        function pCity:GetNumSpecialistsAllowedByBuilding(bldId) return (bldId == 20) and 2 or 0 end
        function pCity:GetNumSpecialistsInBuilding(bldId) return self._specialists[bldId] or 0 end
        function pCity:IsCanAddSpecialistToBuilding(bldId)
            return (self._specialists[bldId] or 0) < self:GetNumSpecialistsAllowedByBuilding(bldId)
        end
        function pCity:GetSpecialistGreatPersonProgress(specId) return (specId == 1) and 45 or 0 end
        function pCity:GetSpecialistUpgradeThreshold() return 100 end
        function pCity:IsCapitalConnectedToCapital() return true end
        function pCity:GetWeLoveTheKingDayCounter() return 12 end
        function pCity:GetResourceDemanded() return -1 end

        function pCity:GetNumCityPlots() return 4 end
        function pCity:GetCityIndexPlot(i) return self._plots[i] end
        function pCity:IsWorkingPlot(pPlot)
            for idx, p in pairs(self._plots) do
                if p == pPlot then return idx == 0 or self._worked[idx] == true end
            end
            return false
        end
        function pCity:IsForcedWorkingPlot(pPlot)
            for idx, p in pairs(self._plots) do
                if p == pPlot then return self._forced[idx] == true end
            end
            return false
        end
        function pCity:CanWork() return true end
        function pCity:GetOriginalOwner() return self._originalOwner end
        function pCity:GetPreviousOwner() return self._previousOwner end
        function pCity:ChooseProduction() self._choseProduction = true end
        function pCity:IsBuildingSellable(bldId) return self._sellable[bldId] == true end
        function pCity:GetSellBuildingRefund(bldId) return (bldId == 0) and 20 or 0 end
    end

    enhanceCity(pCapital, { slackers = 1, canRaze = false })
    enhanceCity(pCaptured, { originalOwner = 2, previousOwner = 1, canRaze = true, queue = {}, realBuildings = {} })

    local playerGold = 300
    local liberatedCityIds = {}
    local origGetCityByID = pPlayer.GetCityByID
    rawset(pPlayer, "GetGold", function() return playerGold end)
    rawset(pPlayer, "GetCityByID", function(self, cid)
        if liberatedCityIds[cid] then return nil end
        return origGetCityByID(self, cid)
    end)
    rawset(pPlayer, "MayNotAnnex", function() return false end)
    rawset(pPlayer, "CanRaze", function(_, pCity) return pCity._canRaze == true end)
    rawset(pPlayer, "GetUnhappiness", function() return 10 end)
    rawset(pPlayer, "GetUnhappinessForecast", function(_, pAnnex, pPuppet)
        if pAnnex ~= nil then return 16 end
        if pPuppet ~= nil then return 13 end
        return 10
    end)

    local trace = {
        tasks = {},
        liberates = {},
        sells = {},
        dequeuedPopups = 0,
        popupProcessedCalls = 0,
        selectedCity = nil,
    }

    function Network.SendDoTask(cityId, taskType, data1)
        table.insert(trace.tasks, { cityId = cityId, taskType = taskType, data1 = data1 })
        local pCity = pPlayer:GetCityByID(cityId)
        if pCity ~= nil then
            if taskType == TaskTypes.TASK_CREATE_PUPPET then
                pCity._isPuppet = true
                pCity._isRazing = false
            elseif taskType == TaskTypes.TASK_ANNEX_PUPPET then
                pCity._isPuppet = false
            elseif taskType == TaskTypes.TASK_RAZE then
                pCity._isRazing = true
                pCity._isPuppet = false
            elseif taskType == TaskTypes.TASK_UNRAZE then
                pCity._isRazing = false
            elseif taskType == TaskTypes.TASK_CHANGE_WORKING_PLOT then
                if data1 == 0 then
                    pCity._forced = {}
                else
                    pCity._forced[data1] = not (pCity._forced[data1] == true)
                    pCity._worked[data1] = true
                end
            elseif taskType == TaskTypes.TASK_REMOVE_SLACKER then
                pCity._slackerCount = math.max(0, (pCity._slackerCount or 0) - 1)
            end
        end
    end

    function Network.SendLiberateMinor(libPlayerId, cityId)
        table.insert(trace.liberates, { liberatedPlayerId = libPlayerId, cityId = cityId })
        local pCity = pPlayer:GetCityByID(cityId)
        if pCity ~= nil then
            liberatedCityIds[cityId] = true
            rawset(pCity, "GetOwner", function() return libPlayerId end)
        end
    end

    function Network.SendUpdateCityCitizens() end
    function Network.SendSetCityAIFocus(cityId, focusEnum)
        local pCity = pPlayer:GetCityByID(cityId)
        if pCity ~= nil then pCity._focus = focusEnum end
    end
    function Network.SendSetCityAvoidGrowth(cityId, bAvoid)
        local pCity = pPlayer:GetCityByID(cityId)
        if pCity ~= nil then pCity._avoidGrowth = (bAvoid == true) end
    end
    function Network.SendSellBuilding(cityId, bldId)
        table.insert(trace.sells, { cityId = cityId, bldId = bldId })
        local pCity = pPlayer:GetCityByID(cityId)
        if pCity ~= nil and (pCity._realBuildings[bldId] or 0) > 0 then
            pCity._realBuildings[bldId] = pCity._realBuildings[bldId] - 1
            pCity._sellable[bldId] = false
            playerGold = playerGold + pCity:GetSellBuildingRefund(bldId)
        end
    end

    function UI.SelectCity(pCity) trace.selectedCity = pCity end
    function UI.ClearSelectedCities() trace.selectedCity = nil end
    function Game.SelectedCitiesGameNetMessage(msgType, data1, data2, data3, flag1)
        local pCity = trace.selectedCity
        if pCity == nil then return end
        if msgType == GameMessageTypes.GAMEMESSAGE_POP_ORDER then
            table.remove(pCity._queue, data1 + 1)
        elseif msgType == GameMessageTypes.GAMEMESSAGE_SWAP_ORDER then
            local a = pCity._queue[data1 + 1]
            pCity._queue[data1 + 1] = pCity._queue[data1 + 2]
            pCity._queue[data1 + 2] = a
        elseif msgType == GameMessageTypes.GAMEMESSAGE_DO_TASK then
            if data1 == TaskTypes.TASK_NO_AUTO_ASSIGN_SPECIALISTS then
                pCity._noAutoSpecialists = (flag1 == true)
            elseif data1 == TaskTypes.TASK_ADD_SPECIALIST then
                pCity._specialists[data3] = (pCity._specialists[data3] or 0) + 1
            elseif data1 == TaskTypes.TASK_REMOVE_SPECIALIST then
                pCity._specialists[data3] = math.max(0, (pCity._specialists[data3] or 0) - 1)
            end
        end
    end

    ContextPtr = {
        LookUpControl = function(_, path)
            if path == "/InGame/GenericPopup" then return { _name = "GenericPopup" } end
            return nil
        end,
    }
    UIManager = {
        DequeuePopup = function(_, ctrl)
            if ctrl ~= nil then trace.dequeuedPopups = trace.dequeuedPopups + 1 end
        end,
    }
    Events.SerialEventGameMessagePopupProcessed = {
        CallImmediate = function(popupType, data1)
            trace.popupProcessedCalls = trace.popupProcessedCalls + 1
            if CAB_Dispatcher and CAB_Dispatcher.OnGameMessagePopupProcessed then
                CAB_Dispatcher.OnGameMessagePopupProcessed(popupType, data1)
            end
        end,
    }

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

    truthy(CAB_Dispatcher.Initialize(nil), "CAB_Dispatcher.Initialize 应成功")

    local nextReqId = 100
    local function invokeRpc(method, params, advanceSec)
        nextReqId = nextReqId + 1
        local rid = nextReqId
        CAB_Dispatcher.OnExternalRequestReceived({
            req_id = rid,
            method = method,
            params = params or {},
        })
        if advanceSec and advanceSec > 0 then
            CAB_Dispatcher.OnFrameUpdate(advanceSec)
        end
        return responses[rid]
    end

    return w, pPlayer, pCapital, pCaptured, trace, invokeRpc
end

-- -----------------------------------------------------------------------------
-- WP-B 专项测试用例（WPB-01 ~ WPB-08）
-- -----------------------------------------------------------------------------

test("WPB-01", "静态安全审计：WP-B 变更生产文件零 _G 索引", function()
    local files = {
        "mod/Lua/CAB_Collector_City.lua",
        "mod/Lua/CAB_Executor_City.lua",
        "mod/Lua/CAB_Dispatcher.lua",
        "mod/Lua/Civ5AgentBridgeUI.lua",
    }
    for _, rel in ipairs(files) do
        local src, err = __py_read_file(rel)
        truthy(src ~= nil, "应能读取 " .. rel .. ": " .. tostring(err))
        for line in string.gmatch(src, "[^\r\n]+") do
            local codePart = string.gsub(line, "%-%-.*$", "")
            truthy(not string.match(codePart, "[^%w_]_G[^%w_]"), rel .. " 含非法 _G 引用: " .. line)
            truthy(not string.match(codePart, "^_G[^%w_]"), rel .. " 含非法 _G 引用: " .. line)
        end
    end
end)

test("WPB-02", "GetCityProductionOptions：队列明细、世界/国家奇观分类与不可建造原因", function()
    setupWpbWorld()
    local dtoAll = CAB_Collector.GetCityProductionOptions(0, 1001, true)
    truthy(dtoAll.error == nil, "查询应无错误: " .. tostring(dtoAll.error))
    eq(#dtoAll.production_queue, 2, "生产队列应含 2 项")
    eq(dtoAll.production_queue[1].order_category, "BUILDING", "队首应为建筑")
    eq(dtoAll.production_queue[1].item_type, "BUILDING_GREAT_LIBRARY", "队首应为大图书馆")
    eq(dtoAll.production_queue[2].order_category, "UNIT", "第二项应为单位")

    eq(#dtoAll.producible_buildings, 2, "include_unavailable=true 应含可建与不可建共 2 座建筑")
    local gl, nc = nil, nil
    for _, b in ipairs(dtoAll.producible_buildings) do
        if b.building_type == "BUILDING_GREAT_LIBRARY" then gl = b end
        if b.building_type == "BUILDING_NATIONAL_COLLEGE" then nc = b end
    end
    truthy(gl ~= nil and gl.is_world_wonder == true and gl.can_build_now == true, "大图书馆应标记为世界奇观且可建")
    truthy(nc ~= nil and nc.is_national_wonder == true and nc.can_build_now == false, "国立学院应标记为国家奇观且当前不可建")
    truthy(type(nc.disabled_reason) == "string" and not string.find(nc.disabled_reason, "%[COLOR_"), "不可建原因应清理 Civ5 标记")

    local dtoAvail = CAB_Collector.GetCityProductionOptions(0, 1001, false)
    eq(#dtoAvail.producible_buildings, 1, "include_unavailable=false 仅导出当前可建项")
end)

test("WPB-03", "GetCityCitizens：3 环工作格、黑雾屏蔽、F-06 科技资源过滤与专家伟人进度", function()
    setupWpbWorld()
    local dto = CAB_Collector.GetCityCitizens(0, 1001)
    truthy(dto.error == nil, "查询应无错误")
    eq(#dto.worked_plots, 3, "应仅导出 3 个已揭盲己方地块，屏蔽黑雾格(index=3)")
    eq(dto.worked_plots[1].is_city_center, true, "plot_index=0 应标记城心")
    eq(dto.worked_plots[2].resource_type, nil, "F-06：未解锁战略资源应过滤为 nil")
    eq(#dto.specialist_buildings, 1, "应识别大学专家建筑")
    eq(dto.specialist_buildings[1].building_type, "BUILDING_UNIVERSITY", "建筑类型应为大学")
    eq(dto.specialist_buildings[1].slots_total, 2, "大学应有 2 个科学家槽位")
    eq(#dto.great_person_progress, 1, "应采集大科学家伟人进度")
    eq(dto.great_person_progress[1].progress, 45, "大科学家进度应为 45")
    eq(dto.great_person_progress[1].threshold, 100, "大科学家阈值应为 100")
    eq(dto.slacker_count, 1, "空闲市民数应为 1")
    eq(dto.we_love_the_king_turns_left, 12, "爱戴国王日剩余回合应为 12")
end)

test("WPB-04", "攻城占领弹窗全闭环：OnGameMessagePopup -> GetPendingCityCapture -> ResolveCityCapture", function()
    local _, _, _, pCaptured, trace, invokeRpc = setupWpbWorld()
    CAB_Dispatcher.OnGameMessagePopup({
        Type = ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED,
        Data1 = 2002,
        Data2 = 88,
        Data3 = 12,
        Data4 = 1,
        Data5 = 2,
        Option1 = false,
        Option2 = true,
    })
    truthy(CAB_Dispatcher.GetRuntimeState().has_pending_city_capture == true, "调度器应记录挂起攻城弹窗")

    local capRec = invokeRpc("get_pending_city_capture", {})
    truthy(capRec.ok == true and capRec.data.has_pending_capture == true, "get_pending_city_capture 应返回待处置城市")
    eq(capRec.data.city_id, 2002, "城市 ID 应为 2002")
    eq(capRec.data.capture_gold, 88, "劫掠金币应为 88")
    eq(capRec.data.unhappiness_delta_annex, 6, "吞并不快乐增量应为 6")
    eq(capRec.data.unhappiness_delta_puppet, 3, "傀儡不快乐增量应为 3")
    truthy(capRec.data.can_annex and capRec.data.can_puppet and capRec.data.can_raze and capRec.data.can_liberate, "4 项决策均应合法")

    local resRec = invokeRpc("resolve_city_capture", { decision = "PUPPET" }, 0.15)
    truthy(resRec.ok == true and resRec.data.applied == true, "resolve_city_capture(PUPPET) 应跨帧结算成功")
    truthy(pCaptured:IsPuppet() == true, "城市应变为傀儡态")
    eq(trace.dequeuedPopups, 1, "应调用 DequeuePopup 关窗 1 次")
    eq(trace.popupProcessedCalls, 1, "应派发 SerialEventGameMessagePopupProcessed 1 次")
    truthy(CAB_Dispatcher.GetRuntimeState().has_pending_city_capture == false, "处置后挂起攻城弹窗应清空")

    -- 再次测试 LIBERATE 路径
    CAB_Dispatcher.OnGameMessagePopup({
        Type = ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED,
        Data1 = 2002, Data2 = 0, Data3 = 0, Data4 = 0, Data5 = 2, Option1 = false, Option2 = true,
    })
    local libRec = invokeRpc("resolve_city_capture", { city_id = 2002, decision = "LIBERATE" }, 0.15)
    truthy(libRec.ok == true and libRec.data.applied == true, "resolve_city_capture(LIBERATE) 应成功移交城市")
    eq(#trace.liberates, 1, "应调用 Network.SendLiberateMinor 1 次")
end)

test("WPB-05", "ManageCityStatus：傀儡转吞并、开始焚城、停止焚城与非法状态拦截", function()
    local _, _, _, pCaptured, _, invokeRpc = setupWpbWorld()
    pCaptured._isPuppet = true

    local r1 = invokeRpc("manage_city_status", { city_id = 2002, action = "ANNEX_PUPPET" }, 0.15)
    truthy(r1.ok == true and r1.data.applied == true, "ANNEX_PUPPET 应成功")
    truthy(pCaptured:IsPuppet() == false, "吞并后不再是傀儡")

    local rBad = invokeRpc("manage_city_status", { city_id = 2002, action = "ANNEX_PUPPET" }, 0)
    truthy(rBad.ok == false, "对非傀儡城再次 ANNEX_PUPPET 应报错拒绝")

    local r2 = invokeRpc("manage_city_status", { city_id = 2002, action = "START_RAZE" }, 0.15)
    truthy(r2.ok == true and r2.data.applied == true and pCaptured:IsRazing() == true, "START_RAZE 应成功")

    local r3 = invokeRpc("manage_city_status", { city_id = 2002, action = "STOP_RAZE" }, 0.15)
    truthy(r3.ok == true and r3.data.applied == true and pCaptured:IsRazing() == false, "STOP_RAZE 应成功")
end)

test("WPB-06", "ManageCityCitizens：聚焦、避涨、锁格、重置、专家增减、消空闲与傀儡拦截", function()
    local _, _, pCapital, pCaptured, trace, invokeRpc = setupWpbWorld()
    pCaptured._isPuppet = true

    local rPup = invokeRpc("manage_city_citizens", { city_id = 2002, operation = "SET_FOCUS", focus_type = "FOOD" }, 0)
    truthy(rPup.ok == false, "傀儡城应禁止市民微操")

    local rFocus = invokeRpc("manage_city_citizens", { city_id = 1001, operation = "SET_FOCUS", focus_type = "PRODUCTION" }, 0.15)
    truthy(rFocus.ok == true and rFocus.data.applied == true, "SET_FOCUS(PRODUCTION) 应成功")
    eq(pCapital:GetFocusType(), CityAIFocusTypes.CITY_AI_FOCUS_TYPE_PRODUCTION, "焦点应切换为产能")

    local rAvoid = invokeRpc("manage_city_citizens", { city_id = 1001, operation = "SET_AVOID_GROWTH", avoid_growth = true }, 0.15)
    truthy(rAvoid.ok == true and rAvoid.data.applied == true and pCapital:IsForcedAvoidGrowth() == true, "SET_AVOID_GROWTH 应成功")

    local rToggle = invokeRpc("manage_city_citizens", { city_id = 1001, operation = "TOGGLE_PLOT", x = 11, y = 10 }, 0.15)
    truthy(rToggle.ok == true and rToggle.data.applied == true and pCapital._forced[1] == true, "TOGGLE_PLOT 按坐标锁格应成功")

    local rReset = invokeRpc("manage_city_citizens", { city_id = 1001, operation = "RESET_CITIZENS" }, 0.15)
    truthy(rReset.ok == true and rReset.data.applied == true and pCapital._forced[1] == nil, "RESET_CITIZENS 应清空锁格")

    local rAdd = invokeRpc("manage_city_citizens", { city_id = 1001, operation = "ADD_SPECIALIST", building_type = "BUILDING_UNIVERSITY" }, 0.15)
    truthy(rAdd.ok == true and rAdd.data.applied == true, "ADD_SPECIALIST 应成功")
    eq(pCapital:GetNumSpecialistsInBuilding(20), 1, "大学应指派 1 名科学家")
    truthy(pCapital:IsNoAutoAssignSpecialists() == true, "增加专家前应自动关闭自动专家分配")
    eq(trace.selectedCity, nil, "选区保护：操作完毕后不应残留选中城市")

    local rRem = invokeRpc("manage_city_citizens", { city_id = 1001, operation = "REMOVE_SPECIALIST", building_type = "BUILDING_UNIVERSITY" }, 0.15)
    truthy(rRem.ok == true and rRem.data.applied == true and pCapital:GetNumSpecialistsInBuilding(20) == 0, "REMOVE_SPECIALIST 应成功")

    local rSlack = invokeRpc("manage_city_citizens", { city_id = 1001, operation = "REMOVE_SLACKER" }, 0.15)
    truthy(rSlack.ok == true and rSlack.data.applied == true and pCapital._slackerCount == 0, "REMOVE_SLACKER 应成功")
end)

test("WPB-07", "ManageCityQueueAndBuildings：队列交换、队列移除、越界拦截与出售建筑退款", function()
    local _, pPlayer, pCapital, _, _, invokeRpc = setupWpbWorld()
    local goldBefore = pPlayer:GetGold()

    local rSwap = invokeRpc("manage_city_queue_and_buildings", { city_id = 1001, operation = "SWAP_QUEUE_ITEM", queue_index = 0 }, 0.15)
    truthy(rSwap.ok == true and rSwap.data.applied == true, "SWAP_QUEUE_ITEM(0) 应成功")
    local ord0 = pCapital:GetOrderFromQueue(0)
    eq(ord0, OrderTypes.ORDER_TRAIN, "交换后队首应变为单位训练")

    local rSwapBad = invokeRpc("manage_city_queue_and_buildings", { city_id = 1001, operation = "SWAP_QUEUE_ITEM", queue_index = 1 }, 0)
    truthy(rSwapBad.ok == false, "越界 SWAP_QUEUE_ITEM(1) 应拒绝")

    local rPop = invokeRpc("manage_city_queue_and_buildings", { city_id = 1001, operation = "POP_QUEUE_ITEM", queue_index = 1 }, 0.15)
    truthy(rPop.ok == true and rPop.data.applied == true and rPop.data.queue_length_after == 1, "POP_QUEUE_ITEM 应成功使队列减 1")

    local rSell = invokeRpc("manage_city_queue_and_buildings", { city_id = 1001, operation = "SELL_BUILDING", building_id = 0 }, 0.15)
    truthy(rSell.ok == true and rSell.data.applied == true, "SELL_BUILDING 应成功")
    eq(rSell.data.gold_refunded, 20, "应精确回读退款 20 金币")
    eq(pPlayer:GetGold(), goldBefore + 20, "玩家金币应增加 20")

    local rSellBad = invokeRpc("manage_city_queue_and_buildings", { city_id = 1001, operation = "SELL_BUILDING", building_type = "BUILDING_UNIVERSITY" }, 0)
    truthy(rSellBad.ok == false, "不可卖建筑应被零写入拦截")
end)

test("WPB-08", "AI 回合白名单门控：3 项 WP-B 只读查询放行，4 项 WP-B 写指令严禁执行", function()
    local _, _, _, _, _, invokeRpc = setupWpbWorld()
    CAB_Dispatcher.OnActivePlayerTurnEnd()

    local r1 = invokeRpc("get_city_production_options", { city_id = 1001 }, 0)
    local r2 = invokeRpc("get_city_citizens", { city_id = 1001 }, 0)
    local r3 = invokeRpc("get_pending_city_capture", {}, 0)
    truthy(r1.ok and r2.ok and r3.ok, "AI 回合 3 项 WP-B 只读查询应全部白名单放行")

    local w1 = invokeRpc("resolve_city_capture", { city_id = 2002, decision = "PUPPET" }, 0)
    local w2 = invokeRpc("manage_city_status", { city_id = 2002, action = "START_RAZE" }, 0)
    local w3 = invokeRpc("manage_city_citizens", { city_id = 1001, operation = "RESET_CITIZENS" }, 0)
    local w4 = invokeRpc("manage_city_queue_and_buildings", { city_id = 1001, operation = "POP_QUEUE_ITEM", queue_index = 0 }, 0)
    truthy((not w1.ok) and (not w2.ok) and (not w3.ok) and (not w4.ok), "AI 回合 4 项 WP-B 写指令应全部拦截")
end)

return {
    passed = passedCount,
    failed = failedCount,
    skipped = 0,
    violations = S.world and #S.world.violations or 0,
    unimplemented = S.world and #S.world.unimplemented or 0,
    results = results,
}
