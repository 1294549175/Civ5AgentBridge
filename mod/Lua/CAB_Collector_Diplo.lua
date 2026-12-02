-- =============================================================================
-- 文件：mod/Lua/CAB_Collector_Diplo.lua
-- 职责：CAB_Collector 外交与城邦采集域（横向拆分域 5/6，WP-D）。
--       提供 3 项只读零状态主查询接口：
--         1. GetDiplomacyOverview(activePlayerID, options)
--            主外交态势全览（已遇主要文明关系姿态、观点修饰符、条约、当前生效交易与可交易池）；
--         2. GetPendingDiploPrompt(activePlayerID, promptMeta, inLeaderView)
--            AI 主动外交弹窗详情（结合调度层瞬态元数据、实时 ScratchDeal 与合法回应枚举）；
--         3. GetCityStatesOverview(activePlayerID)
--            城邦外交全览（已遇城邦影响力、盟友迷雾脱敏、资源、生效任务与可执行操作费用）。
-- 依赖：由门面 CAB_InfoCollector.lua 在 CAB_Collector_Core 之后装配加载。
-- 约束：严守零 _G 索引、纯只读零状态、战争迷雾 6 红线（未遇文明与未遇城邦不泄露）。
-- =============================================================================

local Core = __CAB_Collector_Internal
if type(Core) ~= "table" or type(CAB_Collector) ~= "table" then
    error("CAB_Collector_Diplo.lua must be loaded via CAB_InfoCollector.lua facade")
end

local isValidAlivePlayer = Core.isValidAlivePlayer
local makeErrorDto = Core.makeErrorDto
local isInteger = Core.isInteger
local safeCallMethod = Core.safeCallMethod
local safeNumberMethod = Core.safeNumberMethod
local safeLocale = Core.safeLocale
local resolveRowType = Core.resolveRowType
local getMaxPlayers = Core.getMaxPlayers

-- -----------------------------------------------------------------------------
-- 第 1 节：内部只读辅助工具（全部声明为 local）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：getMaxMajorCivs()
-- 做什么：实时读取主要文明槽位上限（默认 22）。
-- 为什么：遵循原生 BNW 零缓存规范，避免硬编码在不同地图配置下越界。
-- 输入：无。
-- 输出：number（正整数）。
-- -----------------------------------------------------------------------------
local function getMaxMajorCivs()
    local m = GameDefines and GameDefines.MAX_MAJOR_CIVS
    if type(m) == "number" and m >= 1 then
        return math.floor(m)
    end
    return 22
end

-- -----------------------------------------------------------------------------
-- 函数：resolveEnumName(enumTbl, val, fallbackPrefix)
-- 做什么：将引擎整数枚举值反向解析为可读枚举名称。
-- 为什么：用于外交姿态、交易条目类型、弹窗状态、城邦特质与任务类型的可读序列化。
-- 输入：enumTbl（引擎枚举表或 nil）、val（整数值）、fallbackPrefix（回退前缀）。
-- 输出：string。
-- -----------------------------------------------------------------------------
local function resolveEnumName(enumTbl, val, fallbackPrefix)
    if val == nil then
        return "UNKNOWN"
    end
    if type(enumTbl) == "table" then
        for k, v in pairs(enumTbl) do
            if v == val then
                return tostring(k)
            end
        end
    end
    return tostring(fallbackPrefix or "ENUM_") .. tostring(val)
end

-- -----------------------------------------------------------------------------
-- 函数：safeBoolMethod(obj, methodName, ...)
-- 做什么：经 pcall 安全调用对象的布尔返回方法。
-- 为什么：兼容原生 BNW 实机与离线测试桩，防止部分方法在精简桩中缺失导致崩溃。
-- 输入：obj、methodName、变长参数。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function safeBoolMethod(obj, methodName, ...)
    local ok, res = safeCallMethod(obj, methodName, ...)
    return ok and res == true
end

-- -----------------------------------------------------------------------------
-- 函数：getCurrentTurn()
-- 做什么：安全读取当前游戏回合号。
-- 为什么：在引擎 Game 未就绪时回退为 0。
-- 输入：无。
-- 输出：number。
-- -----------------------------------------------------------------------------
local function getCurrentTurn()
    if Game ~= nil and type(Game.GetGameTurn) == "function" then
        local ok, t = pcall(Game.GetGameTurn)
        if ok and isInteger(t) then
            return t
        end
    end
    return 0
end

-- -----------------------------------------------------------------------------
-- 函数：serializeDealItems(deal)
-- 做什么：只读遍历指定 Deal 对象（通常为 UI.GetScratchDeal()）中的全部交易条目。
-- 为什么：复用于当前生效交易、AI 来访报价单与交易询价结果序列化，统一字段口径。
-- 输入：deal（Civ5 Deal 对象或 nil）。
-- 输出：table（带 __is_object = true 的 Deal 快照表，含 available/num_items/items[]）。
-- -----------------------------------------------------------------------------
local function serializeDealItems(deal)
    local result = {
        __is_object = true,
        available = false,
        num_items = 0,
        from_player = -1,
        to_player = -1,
        items = {},
    }
    if deal == nil then
        return result
    end
    result.available = true
    result.num_items = safeNumberMethod(deal, "GetNumItems", 0)
    result.from_player = safeNumberMethod(deal, "GetFromPlayer", -1)
    result.to_player = safeNumberMethod(deal, "GetToPlayer", -1)

    local okIter = pcall(function()
        if type(deal.ResetIterator) ~= "function" or type(deal.GetNextItem) ~= "function" then
            return
        end
        deal:ResetIterator()
        local itemType, duration, finalTurn, d1, d2, d3, f1, fromPlayer = deal:GetNextItem()
        local guard = 0
        while itemType ~= nil and guard < 64 do
            guard = guard + 1
            local typeName = resolveEnumName(TradeableItems, itemType, "TRADE_ITEM_")
            local entry = {
                __is_object = true,
                item_type = itemType,
                item_type_name = typeName,
                from_player = fromPlayer,
                duration = duration,
                final_turn = finalTurn,
                data1 = d1,
                data2 = d2,
                data3 = d3,
                flag1 = f1,
            }
            if TradeableItems ~= nil then
                if itemType == TradeableItems.TRADE_ITEM_GOLD then
                    entry.gold_amount = d1
                elseif itemType == TradeableItems.TRADE_ITEM_GOLD_PER_TURN then
                    entry.gold_per_turn = d1
                elseif itemType == TradeableItems.TRADE_ITEM_RESOURCES then
                    entry.resource_id = d1
                    entry.resource_type = resolveRowType(GameInfo and GameInfo.Resources, d1, "RESOURCE_")
                    entry.resource_amount = d2
                elseif itemType == TradeableItems.TRADE_ITEM_CITIES then
                    entry.city_x = d1
                    entry.city_y = d2
                    if Map ~= nil and type(Map.GetPlot) == "function" and isInteger(d1) and isInteger(d2) then
                        local okP, pPlot = pcall(Map.GetPlot, d1, d2)
                        if okP and pPlot ~= nil and type(pPlot.GetPlotCity) == "function" then
                            local pCity = pPlot:GetPlotCity()
                            if pCity ~= nil then
                                entry.city_name = safeLocale(pCity:GetName())
                            end
                        end
                    end
                elseif itemType == TradeableItems.TRADE_ITEM_THIRD_PARTY_WAR
                    or itemType == TradeableItems.TRADE_ITEM_THIRD_PARTY_PEACE
                then
                    entry.third_party_team = d1
                end
            end
            table.insert(result.items, entry)
            itemType, duration, finalTurn, d1, d2, d3, f1, fromPlayer = deal:GetNextItem()
        end
    end)
    if not okIter then
        result.read_error = true
    end
    return result
end

-- -----------------------------------------------------------------------------
-- 函数：collectSideTradeables(deal, fromPlayerID, toPlayerID, activeTeam)
-- 做什么：借助临时 ScratchDeal 探测某一方（fromPlayerID）可向另一方（toPlayerID）提供的
--         金币、回合金、奢侈/战略资源与可交易非首都城市清单。
-- 为什么：严格使用原生 Deal:IsPossibleToTradeItem / GetGoldAvailable / GetNumResource，
--         确保外部智能体构建交易单时与游戏交易面板 100% 一致。
-- 输入：deal（ScratchDeal）、fromPlayerID、toPlayerID、activeTeam。
-- 输出：table（可交易项摘要表）。
-- -----------------------------------------------------------------------------
local function collectSideTradeables(deal, fromPlayerID, toPlayerID, activeTeam)
    local pFrom = Players and Players[fromPlayerID] or nil
    local side = {
        __is_object = true,
        max_gold = 0,
        max_gpt = 0,
        can_trade_gold = false,
        can_trade_gpt = false,
        can_allow_embassy = false,
        can_open_borders = false,
        can_defensive_pact = false,
        can_research_agreement = false,
        can_peace_treaty = false,
        resources = {},
        tradeable_cities = {},
    }
    if deal == nil or pFrom == nil or TradeableItems == nil then
        return side
    end

    local function canTrade(itemEnum, ...)
        if itemEnum == nil then
            return false
        end
        return safeBoolMethod(deal, "IsPossibleToTradeItem", fromPlayerID, toPlayerID, itemEnum, ...)
    end

    side.can_trade_gold = canTrade(TradeableItems.TRADE_ITEM_GOLD)
    if side.can_trade_gold then
        side.max_gold = math.max(0, safeNumberMethod(deal, "GetGoldAvailable", 0, fromPlayerID, -1))
    end
    side.can_trade_gpt = canTrade(TradeableItems.TRADE_ITEM_GOLD_PER_TURN)
    if side.can_trade_gpt then
        local gpt = safeNumberMethod(pFrom, "CalculateGoldRate", 0)
        if gpt > 0 then
            side.max_gpt = gpt
        end
    end

    side.can_allow_embassy = canTrade(TradeableItems.TRADE_ITEM_ALLOW_EMBASSY)
    side.can_open_borders = canTrade(TradeableItems.TRADE_ITEM_OPEN_BORDERS)
    side.can_defensive_pact = canTrade(TradeableItems.TRADE_ITEM_DEFENSIVE_PACT)
    side.can_research_agreement = canTrade(TradeableItems.TRADE_ITEM_RESEARCH_AGREEMENT)
    side.can_peace_treaty = canTrade(TradeableItems.TRADE_ITEM_PEACE_TREATY)

    -- 枚举双方可交易的奢侈与战略资源
    if GameInfo ~= nil and GameInfo.Resources ~= nil and ResourceUsageTypes ~= nil then
        for res in GameInfo.Resources() do
            if res ~= nil and isInteger(res.ID) and res.Type ~= nil then
                local okUsage, iUsage = pcall(Game.GetResourceUsageType, res.ID)
                if okUsage and (
                    iUsage == ResourceUsageTypes.RESOURCEUSAGE_LUXURY
                    or iUsage == ResourceUsageTypes.RESOURCEUSAGE_STRATEGIC
                ) then
                    local qty = safeNumberMethod(deal, "GetNumResource", 0, fromPlayerID, res.ID)
                    if qty > 0 and canTrade(TradeableItems.TRADE_ITEM_RESOURCES, res.ID, 1) then
                        table.insert(side.resources, {
                            __is_object = true,
                            resource_id = res.ID,
                            resource_type = res.Type,
                            usage = (iUsage == ResourceUsageTypes.RESOURCEUSAGE_LUXURY) and "LUXURY" or "STRATEGIC",
                            available_quantity = qty,
                        })
                    end
                end
            end
        end
    end

    -- 枚举可交易的非首都城市（迷雾红线：非己方城市仅在已探索或由引擎允许交易时返回）
    if type(pFrom.Cities) == "function" then
        for pCity in pFrom:Cities() do
            if pCity ~= nil and not safeBoolMethod(pCity, "IsCapital") then
                local cx = safeNumberMethod(pCity, "GetX", -1)
                local cy = safeNumberMethod(pCity, "GetY", -1)
                if cx >= 0 and cy >= 0 and canTrade(TradeableItems.TRADE_ITEM_CITIES, cx, cy) then
                    local cPlot = pCity:Plot()
                    local revealed = (cPlot ~= nil and safeBoolMethod(cPlot, "IsRevealed", activeTeam, false))
                    table.insert(side.tradeable_cities, {
                        __is_object = true,
                        city_id = safeNumberMethod(pCity, "GetID", -1),
                        name = safeLocale(pCity:GetName()),
                        x = revealed and cx or nil,
                        y = revealed and cy or nil,
                        population = safeNumberMethod(pCity, "GetPopulation", 0),
                    })
                end
            end
        end
    end

    return side
end

-- -----------------------------------------------------------------------------
-- 函数：collectCurrentDeals(activePlayerID)
-- 做什么：通过 UI.GetNumCurrentDeals + UI.LoadCurrentDeal 序列化所有生效中交易。
-- 为什么：严格复刻原生 DiploCurrentDeals.lua，仅在非领袖界面态调用，完毕后清空 ScratchDeal。
-- 输入：activePlayerID（玩家 ID）。
-- 输出：table（生效交易数组）。
-- -----------------------------------------------------------------------------
local function collectCurrentDeals(activePlayerID)
    local deals = {}
    if UI == nil
        or type(UI.GetNumCurrentDeals) ~= "function"
        or type(UI.LoadCurrentDeal) ~= "function"
        or type(UI.GetScratchDeal) ~= "function"
    then
        return deals
    end
    local okNum, numDeals = pcall(UI.GetNumCurrentDeals, activePlayerID)
    if not okNum or not isInteger(numDeals) or numDeals <= 0 then
        return deals
    end
    local okDeal, deal = pcall(UI.GetScratchDeal)
    if not okDeal or deal == nil then
        return deals
    end

    local curTurn = getCurrentTurn()
    for i = 0, numDeals - 1 do
        local okLoad = pcall(UI.LoadCurrentDeal, activePlayerID, i)
        if okLoad then
            local otherId = safeNumberMethod(deal, "GetOtherPlayer", -1, activePlayerID)
            local startTurn = safeNumberMethod(deal, "GetStartTurn", 0)
            local duration = safeNumberMethod(deal, "GetDuration", 0)
            local endTurn = startTurn + duration
            local snap = serializeDealItems(deal)
            table.insert(deals, {
                __is_object = true,
                deal_index = i,
                other_player_id = otherId,
                start_turn = startTurn,
                duration = duration,
                turns_remaining = math.max(0, endTurn - curTurn),
                items = snap.items,
            })
        end
    end
    pcall(function()
        if type(deal.ClearItems) == "function" then
            deal:ClearItems()
        end
    end)
    return deals
end

-- -----------------------------------------------------------------------------
-- 函数：inferAvailableDiploResponses(diploUiState)
-- 做什么：根据当前 AI 外交弹窗的 DiploUIStateTypes 枚举，映射出所有合法回应动作说明。
-- 为什么：让外部智能体无需硬编码 Civ5 全部外交状态枚举，即可准确决定 respond_to_diplo_prompt 参数。
-- 输入：diploUiState（number | nil）。
-- 输出：table（回应动作描述数组）。
-- -----------------------------------------------------------------------------
local function inferAvailableDiploResponses(diploUiState)
    local responses = {}
    if diploUiState == nil or DiploUIStateTypes == nil then
        table.insert(responses, { __is_object = true, action = "LEAVE", description = "退出领袖界面" })
        return responses
    end

    local D = DiploUIStateTypes
    if diploUiState == D.DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER
        or diploUiState == D.DIPLO_UI_STATE_TRADE
        or diploUiState == D.DIPLO_UI_STATE_TRADE_HUMAN_OFFERS_CONCESSIONS
    then
        table.insert(responses, { __is_object = true, action = "ACCEPT_DEAL", description = "接受当前交易报价" })
        table.insert(responses, { __is_object = true, action = "EQUALIZE_DEAL", description = "询问 AI 平衡条件" })
        table.insert(responses, { __is_object = true, action = "COUNTER_DEAL", description = "提交修改后的还价单" })
        table.insert(responses, { __is_object = true, action = "REJECT_DEAL", description = "拒绝交易并退出" })
    elseif diploUiState == D.DIPLO_UI_STATE_TRADE_AI_MAKES_DEMAND then
        table.insert(responses, { __is_object = true, action = "ACCEPT_DEAL", description = "屈服并接受 AI 索贡" })
        table.insert(responses, { __is_object = true, action = "REFUSE_DEMAND", description = "拒绝 AI 索贡" })
    elseif diploUiState == D.DIPLO_UI_STATE_TRADE_AI_MAKES_REQUEST then
        table.insert(responses, { __is_object = true, action = "ACCEPT_DEAL", description = "答应 AI 无偿请求" })
        table.insert(responses, { __is_object = true, action = "REFUSE_REQUEST", description = "拒绝 AI 无偿请求" })
    elseif diploUiState == D.DIPLO_UI_STATE_DISCUSS_AGGRESSIVE_MILITARY_WARNING then
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 1, description = "承诺部队仅是路过（无害）" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 2, description = "直接对 AI 宣战" })
    elseif diploUiState == D.DIPLO_UI_STATE_DISCUSS_I_ATTACKED_YOUR_MINOR_CIV
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_I_BULLIED_YOUR_MINOR_CIV
    then
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 1, description = "原谅 AI 对受保护城邦的行为" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 2, description = "严厉谴责并算账" })
    elseif diploUiState == D.DIPLO_UI_STATE_DISCUSS_YOU_EXPANSION_SERIOUS_WARNING
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_YOU_EXPANSION_WARNING
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_YOU_PLOT_BUYING_SERIOUS_WARNING
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_YOU_PLOT_BUYING_WARNING
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_YOU_ATTACKED_MINOR_CIV
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_YOU_BULLIED_MINOR_CIV
    then
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 1, description = "承诺不再继续该行为" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 2, description = "强硬拒绝承诺" })
    elseif diploUiState == D.DIPLO_UI_STATE_DISCUSS_WORK_WITH_US
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_AI_REQUEST_DENOUNCE
    then
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 1, description = "同意 AI 提议（宣友/共同谴责）" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 2, description = "礼貌拒绝" })
    elseif diploUiState == D.DIPLO_UI_STATE_DISCUSS_COOP_WAR_REQUEST then
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 1, description = "拒绝共战" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 2, description = "怒拒共战" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 3, description = "同意 10 回合后共同宣战" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 4, description = "立即共同宣战" })
    elseif diploUiState == D.DIPLO_UI_STATE_DISCUSS_COOP_WAR_TIME then
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 1, description = "履行承诺立即宣战" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 2, description = "毁约拒绝宣战" })
    elseif diploUiState == D.DIPLO_UI_STATE_DISCUSS_CAUGHT_YOUR_SPY
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_KILLED_YOUR_SPY
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_STOP_CONVERSIONS
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_STOP_DIGGING
    then
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 1, description = "道歉/承诺停止" })
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 2, description = "强硬拒绝/无视" })
    elseif diploUiState == D.DIPLO_UI_STATE_DISCUSS_PROTECTED_MINOR_FORGIVE
        or diploUiState == D.DIPLO_UI_STATE_DISCUSS_PROTECTED_MINOR_DISPUTE
    then
        table.insert(responses, { __is_object = true, action = "DISCUSS_RESPONSE", button_id = 1, description = "确认回应" })
        table.insert(responses, { __is_object = true, action = "LEAVE", description = "退出领袖界面" })
    else
        -- 包括 AI_DECLARED_WAR / BLANK_DISCUSSION_* / TRADE_AI_ACCEPTS_OFFER / REJECTS_OFFER / DEFAULT_ROOT
        table.insert(responses, { __is_object = true, action = "LEAVE", description = "确认并退出领袖界面" })
    end

    return responses
end

-- -----------------------------------------------------------------------------
-- 第 2 节：对外公开只读主查询接口（挂载至 CAB_Collector）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetDiplomacyOverview(activePlayerID, options)
-- 做什么：采集当前玩家所有已遇存活主要文明的完整外交态势、观点修饰符、条约状态、
--         当前生效交易清单与双方可交易项报价池。
-- 为什么：严格遵守战争迷雾红线（未遇文明完全不可见），并在领袖界面打开期间自动跳过
--         会改写 UI.GetScratchDeal() 的探测逻辑以保护正在进行的 AI 报价单。
-- 输入：
--   activePlayerID (int) - 人类激活玩家 ID
--   options (table | nil) - 可选 { include_tradeable = bool, include_current_deals = bool, in_leader_view = bool }
-- 输出：DiplomacyOverviewDTO（带 __is_object = true）。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetDiplomacyOverview(activePlayerID, options)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local opts = (type(options) == "table") and options or {}
    local includeTradeable = (opts.include_tradeable ~= false)
    local includeCurrentDeals = (opts.include_current_deals ~= false)
    local inLeaderView = (opts.in_leader_view == true)

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    if pActiveTeam == nil then
        return makeErrorDto("Active player team is unavailable")
    end

    local scratchDeal = nil
    if not inLeaderView and UI ~= nil and type(UI.GetScratchDeal) == "function" then
        local okD, d = pcall(UI.GetScratchDeal)
        if okD and d ~= nil then
            scratchDeal = d
        end
    end

    local majorCivs = {}
    local maxMajor = getMaxMajorCivs()

    for otherID = 0, maxMajor - 1 do
        if otherID ~= activePlayerID and Players ~= nil then
            local pOther = Players[otherID]
            if pOther ~= nil and safeBoolMethod(pOther, "IsAlive") and not safeBoolMethod(pOther, "IsMinorCiv") then
                local otherTeam = safeNumberMethod(pOther, "GetTeam", -1)
                local pOtherTeam = (Teams ~= nil and otherTeam >= 0) and Teams[otherTeam] or nil
                if pOtherTeam ~= nil and safeBoolMethod(pActiveTeam, "IsHasMet", otherTeam) then
                    local approachGuess = safeNumberMethod(pPlayer, "GetApproachTowardsUsGuess", -1, otherID)
                    local opinions = {}
                    local okOp, rawOpinions = safeCallMethod(pOther, "GetOpinionTable", activePlayerID)
                    if okOp and type(rawOpinions) == "table" then
                        for _, opText in ipairs(rawOpinions) do
                            if type(opText) == "string" and opText ~= "" then
                                table.insert(opinions, opText)
                            end
                        end
                    end

                    local isAtWar = safeBoolMethod(pActiveTeam, "IsAtWar", otherTeam)
                    local canChangeWarPeace = safeBoolMethod(pActiveTeam, "CanChangeWarPeace", otherTeam)
                    local canDeclareWar = (not isAtWar) and safeBoolMethod(pActiveTeam, "CanDeclareWar", otherTeam)
                    local canMakePeace = isAtWar and canChangeWarPeace and (not safeBoolMethod(pActiveTeam, "IsPermanentWarPeace", otherTeam))
                    local peaceTreatyTurns = safeNumberMethod(pActiveTeam, "GetPeaceTreatyTurns", 0, otherTeam)

                    local isDoF = safeBoolMethod(pPlayer, "IsDoF", otherID)
                    local isDoFTooSoon = safeBoolMethod(pOther, "IsDoFMessageTooSoon", activePlayerID)
                    local civEntry = {
                        __is_object = true,
                        player_id = otherID,
                        team_id = otherTeam,
                        name = safeLocale(pOther:GetName()),
                        civ_type = resolveRowType(GameInfo and GameInfo.Civilizations, safeNumberMethod(pOther, "GetCivilizationType", -1), "CIVILIZATION_"),
                        leader_type = resolveRowType(GameInfo and GameInfo.Leaders, safeNumberMethod(pOther, "GetLeaderType", -1), "LEADER_"),
                        score = safeNumberMethod(pOther, "GetScore", 0),
                        era_id = safeNumberMethod(pOther, "GetCurrentEra", 0),
                        approach_guess = approachGuess,
                        approach_guess_name = resolveEnumName(MajorCivApproachTypes, approachGuess, "APPROACH_"),
                        opinion_modifiers = opinions,
                        is_at_war = isAtWar,
                        can_declare_war = canDeclareWar,
                        can_make_peace = canMakePeace,
                        peace_treaty_turns = peaceTreatyTurns,
                        is_dof = isDoF,
                        can_ask_dof = (not isAtWar) and (not isDoF) and (not isDoFTooSoon),
                        we_denounced_them = safeBoolMethod(pPlayer, "IsDenouncedPlayer", otherID),
                        they_denounced_us = safeBoolMethod(pOther, "IsDenouncedPlayer", activePlayerID),
                        we_have_embassy_there = safeBoolMethod(pOtherTeam, "HasEmbassyAtTeam", activeTeam),
                        they_have_embassy_here = safeBoolMethod(pActiveTeam, "HasEmbassyAtTeam", otherTeam),
                        we_allow_open_borders = safeBoolMethod(pActiveTeam, "IsAllowsOpenBordersToTeam", otherTeam),
                        they_allow_open_borders = safeBoolMethod(pOtherTeam, "IsAllowsOpenBordersToTeam", activeTeam),
                        has_defensive_pact = safeBoolMethod(pActiveTeam, "IsDefensivePact", otherTeam),
                        has_research_agreement = safeBoolMethod(pActiveTeam, "IsHasResearchAgreement", otherTeam),
                    }

                    if includeTradeable and scratchDeal ~= nil then
                        pcall(function()
                            if type(scratchDeal.ClearItems) == "function" then
                                scratchDeal:ClearItems()
                            end
                            if type(scratchDeal.SetFromPlayer) == "function" then
                                scratchDeal:SetFromPlayer(activePlayerID)
                            end
                            if type(scratchDeal.SetToPlayer) == "function" then
                                scratchDeal:SetToPlayer(otherID)
                            end
                        end)
                        civEntry.tradeable_from_us = collectSideTradeables(scratchDeal, activePlayerID, otherID, activeTeam)
                        civEntry.tradeable_from_them = collectSideTradeables(scratchDeal, otherID, activePlayerID, activeTeam)
                        pcall(function()
                            if type(scratchDeal.ClearItems) == "function" then
                                scratchDeal:ClearItems()
                            end
                        end)
                    end

                    table.insert(majorCivs, civEntry)
                end
            end
        end
    end

    local currentDeals = {}
    if includeCurrentDeals and not inLeaderView then
        currentDeals = collectCurrentDeals(activePlayerID)
    end

    return {
        __is_object = true,
        turn = getCurrentTurn(),
        active_player = activePlayerID,
        met_major_civ_count = #majorCivs,
        major_civs = majorCivs,
        current_deals = currentDeals,
        scratch_deal_skipped_in_leader_view = inLeaderView,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetPendingDiploPrompt(activePlayerID, promptMeta, inLeaderView)
-- 做什么：汇总当前由 Events.AILeaderMessage 捕获的 AI 主动外交弹窗信息、实时 ScratchDeal
--         报价单内容以及该弹窗状态下的全部合法回应动作列表。
-- 为什么：由调度层私有托管 promptMeta 与 inLeaderView，维持采集层 100% 纯只读零状态；
--         支持在 AI 回合待外交应答态经 DiplomacyUIAddin 无卡死查询。
-- 输入：
--   activePlayerID (int) - 人类激活玩家 ID
--   promptMeta (table | nil) - 调度层私有 s_PendingDiploPrompt 浅拷贝
--   inLeaderView (boolean) - 当前是否处于领袖界面视图
-- 输出：PendingDiploPromptDTO（带 __is_object = true）。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetPendingDiploPrompt(activePlayerID, promptMeta, inLeaderView)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local hasPrompt = (type(promptMeta) == "table")
    local promptDto = nil
    local availableResponses = {}

    if hasPrompt then
        local fromID = promptMeta.from_player
        local pFrom = (Players ~= nil and isInteger(fromID)) and Players[fromID] or nil
        local fromName = promptMeta.from_name
        if (fromName == nil or fromName == "") and pFrom ~= nil then
            fromName = safeLocale(pFrom:GetName())
        end
        local civType = nil
        if pFrom ~= nil then
            civType = resolveRowType(GameInfo and GameInfo.Civilizations, safeNumberMethod(pFrom, "GetCivilizationType", -1), "CIVILIZATION_")
        end

        promptDto = {
            __is_object = true,
            from_player = fromID,
            from_name = fromName or "Unknown",
            civ_type = civType,
            diplo_ui_state = promptMeta.diplo_ui_state,
            diplo_ui_state_name = promptMeta.diplo_ui_state_name
                or resolveEnumName(DiploUIStateTypes, promptMeta.diplo_ui_state, "DIPLO_UI_STATE_"),
            message = tostring(promptMeta.message or ""),
            anim_action = promptMeta.anim_action,
            data1 = promptMeta.data1,
            received_turn = promptMeta.received_turn,
            context_tag = promptMeta.context_tag,
        }
        availableResponses = inferAvailableDiploResponses(promptMeta.diplo_ui_state)
    end

    local scratchDealNow = { __is_object = true, available = false, num_items = 0, items = {} }
    if UI ~= nil and type(UI.GetScratchDeal) == "function" then
        local okD, deal = pcall(UI.GetScratchDeal)
        if okD and deal ~= nil then
            scratchDealNow = serializeDealItems(deal)
        end
    end

    return {
        __is_object = true,
        turn = getCurrentTurn(),
        active_player = activePlayerID,
        in_leader_view = (inLeaderView == true),
        has_pending_prompt = hasPrompt,
        prompt = promptDto,
        scratch_deal_now = scratchDealNow,
        available_responses = availableResponses,
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Collector.GetCityStatesOverview(activePlayerID)
-- 做什么：采集当前玩家所有已遇存活城邦的完整状态，包括性格特质、影响力与衰减、
--         盟友（未遇主要文明严格脱敏）、保护态、持有资源、生效任务及全套操作可行性与费用。
-- 为什么：严格遵守战争迷雾红线（未遇城邦不导出；未遇主要文明盟友匿名化；首都坐标仅在
--         已探索时返回），全部 API 签名均已按原生 BNW CityStateDiploPopup.lua 核实。
-- 输入：activePlayerID (int) - 人类激活玩家 ID。
-- 输出：CityStatesOverviewDTO（带 __is_object = true）。
-- -----------------------------------------------------------------------------
function CAB_Collector.GetCityStatesOverview(activePlayerID)
    local pPlayer, errMsg = isValidAlivePlayer(activePlayerID)
    if pPlayer == nil then
        return makeErrorDto(errMsg)
    end

    local activeTeam = pPlayer:GetTeam()
    local pActiveTeam = (Teams ~= nil and activeTeam ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
    if pActiveTeam == nil then
        return makeErrorDto("Active player team is unavailable")
    end

    local maxMajor = getMaxMajorCivs()
    local maxPlayers = getMaxPlayers()
    local goldGiftSmall = (GameDefines and GameDefines.MINOR_GOLD_GIFT_SMALL) or 250
    local goldGiftMed = (GameDefines and GameDefines.MINOR_GOLD_GIFT_MEDIUM) or 500
    local goldGiftLarge = (GameDefines and GameDefines.MINOR_GOLD_GIFT_LARGE) or 1000
    local playerGold = safeNumberMethod(pPlayer, "GetGold", 0)

    local cityStates = {}

    for minorID = maxMajor, maxPlayers - 1 do
        local pMinor = Players and Players[minorID] or nil
        if pMinor ~= nil and safeBoolMethod(pMinor, "IsAlive") and safeBoolMethod(pMinor, "IsMinorCiv") then
            local minorTeam = safeNumberMethod(pMinor, "GetTeam", -1)
            if minorTeam >= 0 and safeBoolMethod(pActiveTeam, "IsHasMet", minorTeam) then
                local isAtWar = safeBoolMethod(pActiveTeam, "IsAtWar", minorTeam)
                local isPermanentWar = safeBoolMethod(pMinor, "IsPermanentWar", activeTeam)
                    or safeBoolMethod(pActiveTeam, "IsPermanentWarPeace", minorTeam)
                local canMakePeace = isAtWar and (not isPermanentWar) and safeBoolMethod(pActiveTeam, "CanChangeWarPeace", minorTeam)

                local influence = safeNumberMethod(pMinor, "GetMinorCivFriendshipWithMajor", 0, activePlayerID)
                local friendLevel = safeNumberMethod(pMinor, "GetMinorCivFriendshipLevelWithMajor", 0, activePlayerID)
                local influenceAnchor = safeNumberMethod(pMinor, "GetMinorCivFriendshipAnchorWithMajor", 0, activePlayerID)
                local deltaTimes100 = safeNumberMethod(pMinor, "GetFriendshipChangePerTurnTimes100", 0, activePlayerID)

                -- 盟友信息严格遵循迷雾红线：若盟友为未遇主要文明，匿名脱敏处理
                local rawAllyID = safeNumberMethod(pMinor, "GetAlly", -1)
                local allyPlayerID = -1
                local allyName = nil
                local allyIsUnmet = false
                local allyInfluence = nil
                if isInteger(rawAllyID) and rawAllyID >= 0 and Players[rawAllyID] ~= nil then
                    if rawAllyID == activePlayerID then
                        allyPlayerID = activePlayerID
                        allyName = safeLocale(pPlayer:GetName())
                        allyInfluence = influence
                    else
                        local allyTeam = safeNumberMethod(Players[rawAllyID], "GetTeam", -1)
                        if allyTeam >= 0 and safeBoolMethod(pActiveTeam, "IsHasMet", allyTeam) then
                            allyPlayerID = rawAllyID
                            allyName = safeLocale(Players[rawAllyID]:GetName())
                            allyInfluence = safeNumberMethod(pMinor, "GetMinorCivFriendshipWithMajor", 0, rawAllyID)
                        else
                            allyPlayerID = -1
                            allyName = "UNMET"
                            allyIsUnmet = true
                            allyInfluence = nil
                        end
                    end
                end

                -- 首都坐标仅当已探索时导出（迷雾红线）
                local capX, capY = nil, nil
                local okCap, pCap = safeCallMethod(pMinor, "GetCapitalCity")
                if okCap and pCap ~= nil then
                    local capPlot = pCap:Plot()
                    if capPlot ~= nil and safeBoolMethod(capPlot, "IsRevealed", activeTeam, false) then
                        capX = safeNumberMethod(pCap, "GetX", nil)
                        capY = safeNumberMethod(pCap, "GetY", nil)
                    end
                end

                -- 城邦持有奢侈与战略资源
                local minorResources = {}
                if GameInfo ~= nil and GameInfo.Resources ~= nil and ResourceUsageTypes ~= nil then
                    for res in GameInfo.Resources() do
                        if res ~= nil and isInteger(res.ID) and res.Type ~= nil then
                            local okU, iUsage = pcall(Game.GetResourceUsageType, res.ID)
                            if okU and (
                                iUsage == ResourceUsageTypes.RESOURCEUSAGE_LUXURY
                                or iUsage == ResourceUsageTypes.RESOURCEUSAGE_STRATEGIC
                            ) then
                                local totalQty = safeNumberMethod(pMinor, "GetNumResourceTotal", 0, res.ID, false)
                                if totalQty > 0 then
                                    table.insert(minorResources, {
                                        __is_object = true,
                                        resource_id = res.ID,
                                        resource_type = res.Type,
                                        usage = (iUsage == ResourceUsageTypes.RESOURCEUSAGE_LUXURY) and "LUXURY" or "STRATEGIC",
                                        quantity = totalQty,
                                    })
                                end
                            end
                        end
                    end
                end

                -- 生效中的城邦任务清单
                local activeQuests = {}
                if MinorCivQuestTypes ~= nil then
                    for qName, qId in pairs(MinorCivQuestTypes) do
                        if isInteger(qId) and qId >= 0
                            and safeBoolMethod(pMinor, "IsMinorCivActiveQuestForPlayer", activePlayerID, qId)
                        then
                            local qEntry = {
                                __is_object = true,
                                quest_type_id = qId,
                                quest_type_name = tostring(qName),
                                data1 = safeNumberMethod(pMinor, "GetQuestData1", 0, activePlayerID, qId),
                                data2 = safeNumberMethod(pMinor, "GetQuestData2", 0, activePlayerID, qId),
                                turns_remaining = safeNumberMethod(pMinor, "GetQuestTurnsRemaining", -1, activePlayerID, qId, getCurrentTurn()),
                            }
                            if safeBoolMethod(pMinor, "IsMinorCivContestQuestForPlayer", activePlayerID, qId) then
                                qEntry.our_contest_score = safeNumberMethod(pMinor, "GetMinorCivContestValueForPlayer", 0, activePlayerID, qId)
                                qEntry.leader_contest_score = safeNumberMethod(pMinor, "GetMinorCivContestValueForLeader", 0, qId)
                            end
                            table.insert(activeQuests, qEntry)
                        end
                    end
                end

                -- 送金三档影响力预测
                local goldTiers = {}
                for _, amt in ipairs({ goldGiftSmall, goldGiftMed, goldGiftLarge }) do
                    local predInf = safeNumberMethod(pMinor, "GetFriendshipFromGoldGift", 0, activePlayerID, amt)
                    table.insert(goldTiers, {
                        __is_object = true,
                        gold = amt,
                        predicted_influence = predInf,
                        can_afford = (not isAtWar) and (playerGold >= amt),
                    })
                end

                -- 资助改良资源可行性与可改良地块列表
                local canGiftImp = (not isAtWar) and safeBoolMethod(pMinor, "CanMajorGiftTileImprovement", activePlayerID)
                local giftImpCost = safeNumberMethod(pMinor, "GetGiftTileImprovementCost", 0, activePlayerID)
                local improvablePlots = {}
                if canGiftImp and okCap and pCap ~= nil and Map ~= nil and type(Map.GetPlot) == "function" then
                    local numCityPlots = safeNumberMethod(pCap, "GetNumCityPlots", 0)
                    for idx = 0, numCityPlots - 1 do
                        local okPl, pPlot = safeCallMethod(pCap, "GetCityIndexPlot", idx)
                        if okPl and pPlot ~= nil then
                            local px = safeNumberMethod(pPlot, "GetX", -1)
                            local py = safeNumberMethod(pPlot, "GetY", -1)
                            if px >= 0 and py >= 0
                                and safeBoolMethod(pPlot, "IsRevealed", activeTeam, false)
                                and safeBoolMethod(pMinor, "CanMajorGiftTileImprovementAtPlot", activePlayerID, px, py)
                            then
                                table.insert(improvablePlots, {
                                    __is_object = true,
                                    x = px,
                                    y = py,
                                    resource_type = resolveRowType(GameInfo and GameInfo.Resources, safeNumberMethod(pPlot, "GetResourceType", -1, activeTeam), "RESOURCE_"),
                                })
                            end
                        end
                    end
                end

                local isProtected = safeBoolMethod(pMinor, "IsProtectedByMajor", activePlayerID)
                local canPledge = (not isAtWar) and (not isProtected) and safeBoolMethod(pMinor, "CanMajorStartProtection", activePlayerID)
                local canRevoke = isProtected and safeBoolMethod(pMinor, "CanMajorWithdrawProtection", activePlayerID)
                local canBullyGold = (not isAtWar) and safeBoolMethod(pMinor, "CanMajorBullyGold", activePlayerID)
                local canBullyUnit = (not isAtWar) and safeBoolMethod(pMinor, "CanMajorBullyUnit", activePlayerID)
                local canBuyout = (not isAtWar) and safeBoolMethod(pMinor, "CanMajorBuyout", activePlayerID)

                table.insert(cityStates, {
                    __is_object = true,
                    player_id = minorID,
                    team_id = minorTeam,
                    name = safeLocale(pMinor:GetName()),
                    minor_civ_type = resolveRowType(GameInfo and GameInfo.MinorCivilizations, safeNumberMethod(pMinor, "GetMinorCivType", -1), "MINOR_CIV_"),
                    trait = resolveEnumName(MinorCivTraitTypes, safeNumberMethod(pMinor, "GetMinorCivTrait", -1), "TRAIT_"),
                    personality = resolveEnumName(MinorCivPersonalityTypes, safeNumberMethod(pMinor, "GetMinorCivPersonality", -1), "PERSONALITY_"),
                    capital_x = capX,
                    capital_y = capY,
                    influence = influence,
                    friendship_level = friendLevel,
                    influence_anchor = influenceAnchor,
                    influence_delta_per_turn = deltaTimes100 / 100.0,
                    is_at_war = isAtWar,
                    can_make_peace = canMakePeace,
                    is_permanent_war = isPermanentWar,
                    ally_player_id = allyPlayerID,
                    ally_name = allyName,
                    ally_is_unmet = allyIsUnmet,
                    ally_influence = allyInfluence,
                    is_protected_by_us = isProtected,
                    can_pledge_protection = canPledge,
                    can_revoke_protection = canRevoke,
                    resources = minorResources,
                    active_quests = activeQuests,
                    gold_gift_tiers = goldTiers,
                    can_gift_tile_improvement = canGiftImp,
                    gift_tile_improvement_cost = giftImpCost,
                    improvable_plots = improvablePlots,
                    can_bully_gold = canBullyGold,
                    bully_gold_amount = safeNumberMethod(pMinor, "GetMinorCivBullyGoldAmount", 0, activePlayerID),
                    can_bully_unit = canBullyUnit,
                    can_buyout = canBuyout,
                    buyout_cost = canBuyout and safeNumberMethod(pMinor, "GetBuyoutCost", 0, activePlayerID) or 0,
                    unit_spawning_disabled = safeBoolMethod(pMinor, "IsMinorCivUnitSpawningDisabled", activePlayerID),
                })
            end
        end
    end

    return {
        __is_object = true,
        turn = getCurrentTurn(),
        active_player = activePlayerID,
        met_city_state_count = #cityStates,
        city_states = cityStates,
    }
end
