-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_Diplo.lua
-- 职责：CAB_TaskExecutor 外交与城邦写执行域（横向拆分域 5/6，WP-D）。
--       提供 4 项外交/城邦写执行接口并向核心注册 4 类短延迟异步结算处理器：
--         1. ProposeOrExecuteDeal(activePlayerID, targetPlayerID, dealSpec, evaluateOnly, options)
--            主动双边交易与议和停战（支持先询价评估后成交，复用 EXP-V2-03 静默通道）；
--         2. ExecuteDiplomacyAction(activePlayerID, targetPlayerID, actionType, params)
--            主动宣战、宣友、谴责、索贡、共战邀约、分享密谋与外交质询；
--         3. RespondToDiploPrompt(activePlayerID, responseAction, params, promptMeta, inLeaderView)
--            AI 主动外交弹窗应答与干净退出领袖界面（支持 AI 回合待外交应答态特批放行）；
--         4. ExecuteCityStateAction(activePlayerID, minorPlayerID, actionType, params)
--            城邦全套 10 类操作（送金、远程送单位、资助改良、保护/撤保、勒索、买断、停战、禁赠兵）。
-- 依赖：由门面 CAB_TaskExecutor.lua 在 CAB_Executor_Core 之后装配加载。
-- 约束：严守零 _G 索引、前置校验失败零副作用、严格遵循 WP-0 实机定论与原生 BNW API 签名。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_Diplo.lua must be loaded via CAB_TaskExecutor.lua facade")
end

local debugLog = Core.debugLog
local isInteger = Core.isInteger
local isUnitAlive = Core.isUnitAlive
local validateActivePlayerWriteGate = Core.validateActivePlayerWriteGate
local safeCallBool = Core.safeCallBool
local normalizeWaitMs = Core.normalizeWaitMs
local resolveGameInfoEntry = Core.resolveGameInfoEntry
local RegisterSettlementHandler = Core.RegisterSettlementHandler

-- -----------------------------------------------------------------------------
-- 第 1 节：内部通用辅助与校验函数（全部声明为 local）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：safeNum(obj, methodName, defaultVal, ...)
-- 做什么：经 pcall 安全调用引擎对象的数值返回方法。
-- 为什么：避免部分方法在离线测试桩或极端状态下返回 nil/抛错。
-- 输入：obj、methodName、defaultVal、变长参数。
-- 输出：number。
-- -----------------------------------------------------------------------------
local function safeNum(obj, methodName, defaultVal, ...)
    if obj == nil or type(obj[methodName]) ~= "function" then
        return defaultVal
    end
    local ok, res = pcall(obj[methodName], obj, ...)
    if ok and type(res) == "number" then
        return res
    end
    return defaultVal
end

-- -----------------------------------------------------------------------------
-- 函数：getShortSettleWait() / getMaxTimeout()
-- 做什么：实时读取 CAB_Config 中的短结算与硬超时阈值。
-- 为什么：遵循原生零缓存规范，支持动态配置覆盖。
-- 输入：无。
-- 输出：number（秒）。
-- -----------------------------------------------------------------------------
local function getShortSettleWait()
    local v = (type(CAB_Config) == "table" and tonumber(CAB_Config.PLOT_BUY_SETTLE_SEC)) or 0.10
    return math.max(0, v)
end

local function getMaxTimeout()
    local v = (type(CAB_Config) == "table" and tonumber(CAB_Config.MAX_SETTLE_TIMEOUT_SEC)) or 1.50
    return math.max(0.10, v)
end

-- -----------------------------------------------------------------------------
-- 函数：getDefaultDealDuration() / getPeaceTreatyLength()
-- 做什么：实时读取当前游戏速度下的标准交易持续回合数与和约长度。
-- 为什么：不同游戏速度（快速/标准/史诗/马拉松）交易持续回合不同，严禁写死 30。
-- 输入：无。
-- 输出：number（正整数）。
-- -----------------------------------------------------------------------------
local function getDefaultDealDuration()
    if Game ~= nil and type(Game.GetDealDuration) == "function" then
        local ok, dur = pcall(Game.GetDealDuration)
        if ok and isInteger(dur) and dur > 0 then
            return dur
        end
    end
    return 30
end

local function getPeaceTreatyLength()
    local pLen = GameDefines and GameDefines.PEACE_TREATY_LENGTH
    if type(pLen) == "number" and pLen >= 1 then
        return math.floor(pLen)
    end
    return 10
end

-- -----------------------------------------------------------------------------
-- 函数：validateMetMajorTarget(activePlayerID, pActiveTeam, targetPlayerID)
-- 做什么：校验目标玩家为非己方、存活、已遇的主要文明。
-- 为什么：防止对未遇文明、城邦或已灭亡文明发起外交/交易违背迷雾与规则红线。
-- 输入：activePlayerID、pActiveTeam、targetPlayerID。
-- 输出：(ok: boolean, errMsg: string | nil, pTarget, targetTeam, pTargetTeam)。
-- -----------------------------------------------------------------------------
local function validateMetMajorTarget(activePlayerID, pActiveTeam, targetPlayerID)
    if not isInteger(targetPlayerID) or targetPlayerID < 0 then
        return false, "Invalid target_player_id", nil, nil, nil
    end
    if targetPlayerID == activePlayerID then
        return false, "Cannot perform diplomacy with self", nil, nil, nil
    end
    local pTarget = Players and Players[targetPlayerID] or nil
    if pTarget == nil or not safeCallBool(pTarget, "IsAlive") then
        return false, "Target player does not exist or is not alive", nil, nil, nil
    end
    if safeCallBool(pTarget, "IsMinorCiv") or safeCallBool(pTarget, "IsBarbarian") then
        return false, "Target player is not a major civilization", nil, nil, nil
    end
    local targetTeam = safeNum(pTarget, "GetTeam", -1)
    local pTargetTeam = (Teams ~= nil and targetTeam >= 0) and Teams[targetTeam] or nil
    if pTargetTeam == nil then
        return false, "Target team is unavailable", nil, nil, nil
    end
    if not safeCallBool(pActiveTeam, "IsHasMet", targetTeam) then
        return false, "Have not met target civilization", nil, nil, nil
    end
    return true, nil, pTarget, targetTeam, pTargetTeam
end

-- -----------------------------------------------------------------------------
-- 函数：validateMetMinorTarget(activePlayerID, pActiveTeam, minorPlayerID)
-- 做什么：校验目标玩家为存活、已遇的城邦。
-- 为什么：确保城邦操作仅作用于已遇城邦，严守战争迷雾红线。
-- 输入：activePlayerID、pActiveTeam、minorPlayerID。
-- 输出：(ok: boolean, errMsg: string | nil, pMinor, minorTeam, pMinorTeam)。
-- -----------------------------------------------------------------------------
local function validateMetMinorTarget(activePlayerID, pActiveTeam, minorPlayerID)
    if not isInteger(minorPlayerID) or minorPlayerID < 0 then
        return false, "Invalid minor_player_id", nil, nil, nil
    end
    local pMinor = Players and Players[minorPlayerID] or nil
    if pMinor == nil or not safeCallBool(pMinor, "IsAlive") then
        return false, "Target city-state does not exist or is not alive", nil, nil, nil
    end
    if not safeCallBool(pMinor, "IsMinorCiv") then
        return false, "Target player is not a city-state", nil, nil, nil
    end
    local minorTeam = safeNum(pMinor, "GetTeam", -1)
    local pMinorTeam = (Teams ~= nil and minorTeam >= 0) and Teams[minorTeam] or nil
    if pMinorTeam == nil then
        return false, "City-state team is unavailable", nil, nil, nil
    end
    if not safeCallBool(pActiveTeam, "IsHasMet", minorTeam) then
        return false, "Have not met target city-state", nil, nil, nil
    end
    return true, nil, pMinor, minorTeam, pMinorTeam
end

-- -----------------------------------------------------------------------------
-- 函数：closeDiploSessionCleanly(targetPlayerID, isAIMakingOffer, closeTradeScreen)
-- 做什么：按 EXP-V2-01 与 EXP-V2-03 实机定论安全退出交易态与领袖界面。
-- 为什么：避免残留 LeaderHeadRoot / DiploTrade / DiscussionDialog 遮挡主地图或锁定回合。
-- 输入：targetPlayerID (int | nil)、isAIMakingOffer (bool)、closeTradeScreen (bool)。
-- 输出：nil。
-- -----------------------------------------------------------------------------
local function closeDiploSessionCleanly(targetPlayerID, isAIMakingOffer, closeTradeScreen)
    if closeTradeScreen == true
        and isInteger(targetPlayerID)
        and Players ~= nil
        and Players[targetPlayerID] ~= nil
    then
        local pTarget = Players[targetPlayerID]
        if type(pTarget.DoTradeScreenClosed) == "function" then
            pcall(pTarget.DoTradeScreenClosed, pTarget, isAIMakingOffer == true)
        end
    end
    if UI ~= nil then
        if type(UI.SetOfferTradeRepeatCount) == "function" then
            pcall(UI.SetOfferTradeRepeatCount, 0)
        end
        if type(UI.SetLeaderHeadRootUp) == "function" then
            pcall(UI.SetLeaderHeadRootUp, false)
        end
        if type(UI.RequestLeaveLeader) == "function" then
            pcall(UI.RequestLeaveLeader)
        end
    end
end

-- -----------------------------------------------------------------------------
-- 函数：snapshotScratchDealBrief()
-- 做什么：只读读取当前 UI.GetScratchDeal() 的简要条目数组用于结算回执。
-- 为什么：便于评估询价（EQUALIZE / WHAT_AI_WANTS / WHAT_AI_GIVES）返回 AI 真实报价。
-- 输入：无。
-- 输出：table（含 num_items 与 items[]）。
-- -----------------------------------------------------------------------------
local function snapshotScratchDealBrief()
    local res = { __is_object = true, available = false, num_items = 0, items = {} }
    if UI == nil or type(UI.GetScratchDeal) ~= "function" then
        return res
    end
    local okD, deal = pcall(UI.GetScratchDeal)
    if not okD or deal == nil then
        return res
    end
    res.available = true
    res.num_items = safeNum(deal, "GetNumItems", 0)
    pcall(function()
        if type(deal.ResetIterator) ~= "function" or type(deal.GetNextItem) ~= "function" then
            return
        end
        deal:ResetIterator()
        local itemType, duration, finalTurn, d1, d2, d3, f1, fromPlayer = deal:GetNextItem()
        local guard = 0
        while itemType ~= nil and guard < 64 do
            guard = guard + 1
            table.insert(res.items, {
                __is_object = true,
                item_type = itemType,
                from_player = fromPlayer,
                duration = duration,
                final_turn = finalTurn,
                data1 = d1,
                data2 = d2,
                data3 = d3,
                flag1 = f1,
            })
            itemType, duration, finalTurn, d1, d2, d3, f1, fromPlayer = deal:GetNextItem()
        end
    end)
    return res
end

-- -----------------------------------------------------------------------------
-- 函数：addSingleDealItem(deal, fromID, toID, item, defaultDur, peaceLen)
-- 做什么：校验并将单条交易项写入指定 ScratchDeal 对象。
-- 为什么：集中处理全部 11 类原生 Deal 条目，任一参数不合法即返回结构化错误。
-- 输入：deal、fromID、toID、item (table)、defaultDur (int)、peaceLen (int)。
-- 输出：(ok: boolean, errMsg: string | nil)。
-- -----------------------------------------------------------------------------
local function addSingleDealItem(deal, fromID, toID, item, defaultDur, peaceLen)
    if type(item) ~= "table" then
        return false, "Deal item must be an object table"
    end
    local kind = string.upper(tostring(item.type or item.item_type or ""))
    if kind == "" then
        return false, "Deal item missing 'type'"
    end

    local dur = isInteger(item.duration) and item.duration > 0 and item.duration or defaultDur

    if kind == "GOLD" then
        local amt = item.amount or item.gold
        if not isInteger(amt) or amt <= 0 then
            return false, "GOLD item requires positive integer 'amount'"
        end
        if type(deal.AddGoldTrade) ~= "function" then
            return false, "Deal:AddGoldTrade is unavailable"
        end
        deal:AddGoldTrade(fromID, amt)
        return true, nil

    elseif kind == "GPT" or kind == "GOLD_PER_TURN" then
        local amt = item.amount or item.gpt or item.gold_per_turn
        if not isInteger(amt) or amt <= 0 then
            return false, "GPT item requires positive integer 'amount'"
        end
        if type(deal.AddGoldPerTurnTrade) ~= "function" then
            return false, "Deal:AddGoldPerTurnTrade is unavailable"
        end
        deal:AddGoldPerTurnTrade(fromID, amt, dur)
        return true, nil

    elseif kind == "RESOURCE" then
        local resKey = item.resource or item.resource_type or item.resource_id
        local resID = resolveGameInfoEntry(GameInfo and GameInfo.Resources, resKey)
        if resID == nil then
            return false, "Unknown resource in deal item: " .. tostring(resKey)
        end
        local amt = isInteger(item.amount) and item.amount > 0 and item.amount or 1
        if type(deal.AddResourceTrade) ~= "function" then
            return false, "Deal:AddResourceTrade is unavailable"
        end
        deal:AddResourceTrade(fromID, resID, amt, dur)
        return true, nil

    elseif kind == "OPEN_BORDERS" then
        if type(deal.AddOpenBorders) ~= "function" then
            return false, "Deal:AddOpenBorders is unavailable"
        end
        deal:AddOpenBorders(fromID, dur)
        return true, nil

    elseif kind == "EMBASSY" or kind == "ALLOW_EMBASSY" then
        if type(deal.AddAllowEmbassy) ~= "function" then
            return false, "Deal:AddAllowEmbassy is unavailable"
        end
        deal:AddAllowEmbassy(fromID)
        return true, nil

    elseif kind == "DEFENSIVE_PACT" then
        if type(deal.AddDefensivePact) ~= "function" then
            return false, "Deal:AddDefensivePact is unavailable"
        end
        deal:AddDefensivePact(fromID, dur)
        return true, nil

    elseif kind == "RESEARCH_AGREEMENT" then
        if type(deal.AddResearchAgreement) ~= "function" then
            return false, "Deal:AddResearchAgreement is unavailable"
        end
        deal:AddResearchAgreement(fromID, dur)
        return true, nil

    elseif kind == "PEACE_TREATY" then
        if type(deal.AddPeaceTreaty) ~= "function" then
            return false, "Deal:AddPeaceTreaty is unavailable"
        end
        deal:AddPeaceTreaty(fromID, peaceLen)
        return true, nil

    elseif kind == "CITY" then
        local cx, cy = item.x or item.city_x, item.y or item.city_y
        if (not isInteger(cx) or not isInteger(cy)) and isInteger(item.city_id) then
            local pOwner = Players and Players[fromID] or nil
            local pCity = (pOwner ~= nil and type(pOwner.GetCityByID) == "function")
                and pOwner:GetCityByID(item.city_id) or nil
            if pCity ~= nil then
                cx = safeNum(pCity, "GetX", nil)
                cy = safeNum(pCity, "GetY", nil)
            end
        end
        if not isInteger(cx) or not isInteger(cy) then
            return false, "CITY item requires valid (x, y) or city_id"
        end
        if type(deal.AddCityTrade) ~= "function" then
            return false, "Deal:AddCityTrade is unavailable"
        end
        deal:AddCityTrade(fromID, cx, cy)
        return true, nil

    elseif kind == "THIRD_PARTY_WAR" then
        local thirdTeam = item.third_party_team
        if not isInteger(thirdTeam) and isInteger(item.third_party_player_id) then
            local pThird = Players and Players[item.third_party_player_id] or nil
            thirdTeam = (pThird ~= nil) and safeNum(pThird, "GetTeam", nil) or nil
        end
        if not isInteger(thirdTeam) or thirdTeam < 0 then
            return false, "THIRD_PARTY_WAR requires valid third_party_player_id or third_party_team"
        end
        if type(deal.AddThirdPartyWar) ~= "function" then
            return false, "Deal:AddThirdPartyWar is unavailable"
        end
        deal:AddThirdPartyWar(fromID, thirdTeam)
        return true, nil

    elseif kind == "THIRD_PARTY_PEACE" then
        local thirdTeam = item.third_party_team
        if not isInteger(thirdTeam) and isInteger(item.third_party_player_id) then
            local pThird = Players and Players[item.third_party_player_id] or nil
            thirdTeam = (pThird ~= nil) and safeNum(pThird, "GetTeam", nil) or nil
        end
        if not isInteger(thirdTeam) or thirdTeam < 0 then
            return false, "THIRD_PARTY_PEACE requires valid third_party_player_id or third_party_team"
        end
        if type(deal.AddThirdPartyPeace) ~= "function" then
            return false, "Deal:AddThirdPartyPeace is unavailable"
        end
        deal:AddThirdPartyPeace(fromID, thirdTeam)
        return true, nil
    end

    return false, "Unsupported deal item type: " .. kind
end

-- -----------------------------------------------------------------------------
-- 函数：populateDealFromSpec(deal, activePlayerID, targetPlayerID, dealSpec, isPeace)
-- 做什么：清空并按 dealSpec（from_us[] 与 from_them[]）填充 ScratchDeal。
-- 为什么：确保任一条目不合法时自动 ClearItems 保持零副作用，避免残余脏交易单。
-- 输入：deal、activePlayerID、targetPlayerID、dealSpec (table)、isPeace (bool)。
-- 输出：(ok: boolean, errMsg: string | nil, addedCount: int)。
-- -----------------------------------------------------------------------------
local function populateDealFromSpec(deal, activePlayerID, targetPlayerID, dealSpec, isPeace)
    if deal == nil then
        return false, "UI.GetScratchDeal() returned nil", 0
    end
    if type(dealSpec) ~= "table" then
        return false, "deal_spec must be an object table", 0
    end

    local defaultDur = getDefaultDealDuration()
    local peaceLen = getPeaceTreatyLength()

    if type(deal.ClearItems) == "function" then
        deal:ClearItems()
    end
    if type(deal.SetFromPlayer) == "function" then
        deal:SetFromPlayer(activePlayerID)
    end
    if type(deal.SetToPlayer) == "function" then
        deal:SetToPlayer(targetPlayerID)
    end

    local added = 0
    local hasPeaceUs, hasPeaceThem = false, false

    local fromUs = (type(dealSpec.from_us) == "table") and dealSpec.from_us or {}
    for _, item in ipairs(fromUs) do
        local kind = type(item) == "table" and string.upper(tostring(item.type or item.item_type or "")) or ""
        if kind == "PEACE_TREATY" then
            hasPeaceUs = true
        end
        local okItem, errItem = addSingleDealItem(deal, activePlayerID, targetPlayerID, item, defaultDur, peaceLen)
        if not okItem then
            if type(deal.ClearItems) == "function" then
                pcall(deal.ClearItems, deal)
            end
            return false, "from_us: " .. tostring(errItem), 0
        end
        added = added + 1
    end

    local fromThem = (type(dealSpec.from_them) == "table") and dealSpec.from_them or {}
    for _, item in ipairs(fromThem) do
        local kind = type(item) == "table" and string.upper(tostring(item.type or item.item_type or "")) or ""
        if kind == "PEACE_TREATY" then
            hasPeaceThem = true
        end
        local okItem, errItem = addSingleDealItem(deal, targetPlayerID, activePlayerID, item, defaultDur, peaceLen)
        if not okItem then
            if type(deal.ClearItems) == "function" then
                pcall(deal.ClearItems, deal)
            end
            return false, "from_them: " .. tostring(errItem), 0
        end
        added = added + 1
    end

    -- 若显式议和模式且双方尚未写入和约项，自动补齐双方和约
    if isPeace == true then
        if not hasPeaceUs and type(deal.AddPeaceTreaty) == "function" then
            deal:AddPeaceTreaty(activePlayerID, peaceLen)
            added = added + 1
        end
        if not hasPeaceThem and type(deal.AddPeaceTreaty) == "function" then
            deal:AddPeaceTreaty(targetPlayerID, peaceLen)
            added = added + 1
        end
    end

    if added == 0 then
        return false, "deal_spec contains no valid items", 0
    end
    return true, nil, added
end

-- -----------------------------------------------------------------------------
-- 函数：resolveDiscussEventForState(diploUiState)
-- 做什么：将 AI 被动讨论弹窗的 DiploUIStateTypes 自动映射为对应的 FromUIDiploEventTypes 枚举值。
-- 为什么：覆盖 DiscussionDialog.lua 全部主要被动讨论弹窗，外部只需传 button_id=1..4 即可精准应答。
-- 输入：diploUiState（number | nil）。
-- 输出：(eventId: number | nil, eventName: string | nil)。
-- -----------------------------------------------------------------------------
local function resolveDiscussEventForState(diploUiState)
    if diploUiState == nil or DiploUIStateTypes == nil or FromUIDiploEventTypes == nil then
        return nil, nil
    end
    local D = DiploUIStateTypes
    local F = FromUIDiploEventTypes
    local mapping = {
        { D.DIPLO_UI_STATE_DISCUSS_AGGRESSIVE_MILITARY_WARNING, "FROM_UI_DIPLO_EVENT_AGGRESSIVE_MILITARY_WARNING_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_I_ATTACKED_YOUR_MINOR_CIV, "FROM_UI_DIPLO_EVENT_I_ATTACKED_YOUR_MINOR_CIV_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_I_BULLIED_YOUR_MINOR_CIV, "FROM_UI_DIPLO_EVENT_I_BULLIED_YOUR_MINOR_CIV_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_YOU_EXPANSION_SERIOUS_WARNING, "FROM_UI_DIPLO_EVENT_EXPANSION_SERIOUS_WARNING_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_YOU_EXPANSION_WARNING, "FROM_UI_DIPLO_EVENT_EXPANSION_WARNING_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_YOU_PLOT_BUYING_SERIOUS_WARNING, "FROM_UI_DIPLO_EVENT_PLOT_BUYING_SERIOUS_WARNING_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_YOU_PLOT_BUYING_WARNING, "FROM_UI_DIPLO_EVENT_PLOT_BUYING_WARNING_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_YOU_ATTACKED_MINOR_CIV, "FROM_UI_DIPLO_EVENT_ATTACKED_MINOR_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_YOU_BULLIED_MINOR_CIV, "FROM_UI_DIPLO_EVENT_BULLIED_MINOR_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_WORK_WITH_US, "FROM_UI_DIPLO_EVENT_WORK_WITH_US_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_AI_REQUEST_DENOUNCE, "FROM_UI_DIPLO_EVENT_AI_REQUEST_DENOUNCE_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_COOP_WAR_REQUEST, "FROM_UI_DIPLO_EVENT_COOP_WAR_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_COOP_WAR_TIME, "FROM_UI_DIPLO_EVENT_COOP_WAR_NOW_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_CAUGHT_YOUR_SPY, "FROM_UI_DIPLO_EVENT_CAUGHT_YOUR_SPY_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_KILLED_YOUR_SPY, "FROM_UI_DIPLO_EVENT_KILLED_MY_SPY_RESPONSE" },
        { D.DIPLO_UI_STATE_DISCUSS_STOP_CONVERSIONS, "FROM_UI_DIPLO_EVENT_STOP_CONVERSIONS" },
        { D.DIPLO_UI_STATE_DISCUSS_STOP_DIGGING, "FROM_UI_DIPLO_EVENT_STOP_DIGGING" },
    }
    for _, pair in ipairs(mapping) do
        if pair[1] ~= nil and diploUiState == pair[1] and F[pair[2]] ~= nil then
            return F[pair[2]], pair[2]
        end
    end
    return nil, nil
end

-- -----------------------------------------------------------------------------
-- 第 2 节：对外公开写执行接口（挂载至 CAB_Executor）
-- -----------------------------------------------------------------------------

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ProposeOrExecuteDeal(activePlayerID, targetPlayerID, dealSpec, evaluateOnly, options)
-- 做什么：通过 EXP-V2-03 实证静默双边交易通道构造交易单，支持先询价评估（evaluateOnly=true）
--         或正式提交成交（evaluateOnly=false），覆盖普通交易与战时议和停战。
-- 为什么：不弹全屏 3D 领袖视图即可稳定完成双边交易与议和，发包完毕按 close_after 清理交易态。
-- 输入：
--   activePlayerID (int) - 人类激活玩家 ID
--   targetPlayerID (int) - 已遇主要文明 ID
--   dealSpec (table)     - { from_us = [...], from_them = [...] }
--   evaluateOnly (bool)  - true 仅询价不成交，false 提交成交
--   options (table | nil)- { evaluate_mode = "EQUALIZE"|"WHAT_AI_WANTS"|"WHAT_AI_GIVES",
--                            is_peace_negotiation = bool, close_after = bool (默认 true) }
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ProposeOrExecuteDeal(activePlayerID, targetPlayerID, dealSpec, evaluateOnly, options)
    local gateOk, gateErr, pPlayer, activeTeam, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    local tOk, tErr, pTarget, targetTeam, pTargetTeam = validateMetMajorTarget(activePlayerID, pActiveTeam, targetPlayerID)
    if not tOk then
        return false, tErr, nil
    end
    if UI == nil or type(UI.GetScratchDeal) ~= "function" then
        return false, "UI.GetScratchDeal is unavailable", nil
    end

    local opts = (type(options) == "table") and options or {}
    local isAtWarBefore = safeCallBool(pActiveTeam, "IsAtWar", targetTeam)
    local isPeaceNeg = (opts.is_peace_negotiation == true) or isAtWarBefore
    if isAtWarBefore and not safeCallBool(pActiveTeam, "CanChangeWarPeace", targetTeam) then
        return false, "Cannot negotiate peace right now (locked into war)", nil
    end

    local closeAfter = (opts.close_after ~= false)
    local evalMode = string.upper(tostring(opts.evaluate_mode or "EQUALIZE"))
    local goldBefore = safeNum(pPlayer, "GetGold", 0)
    local openBordersBefore = safeCallBool(pActiveTeam, "IsAllowsOpenBordersToTeam", targetTeam)
    local embassyBefore = safeCallBool(pTargetTeam, "HasEmbassyAtTeam", activeTeam)

    local okOpen, errOpen = pcall(function()
        if isPeaceNeg then
            if FromUIDiploEventTypes ~= nil and FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_HUMAN_NEGOTIATE_PEACE ~= nil then
                Game.DoFromUIDiploEvent(FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_HUMAN_NEGOTIATE_PEACE, targetPlayerID, 0, 0)
            end
        else
            if type(pTarget.DoTradeScreenOpened) == "function" then
                pTarget:DoTradeScreenOpened()
            end
            if type(UI.OnHumanOpenedTradeScreen) == "function" then
                UI.OnHumanOpenedTradeScreen(targetPlayerID)
            end
        end
    end)
    if not okOpen then
        return false, "Failed to open silent trade context: " .. tostring(errOpen), nil
    end

    local deal = UI.GetScratchDeal()
    local popOk, popErr, addedCount = populateDealFromSpec(deal, activePlayerID, targetPlayerID, dealSpec, isPeaceNeg)
    if not popOk then
        closeDiploSessionCleanly(targetPlayerID, false, not isPeaceNeg)
        return false, popErr, nil
    end

    local okSubmit, errSubmit = pcall(function()
        if evaluateOnly == true then
            if evalMode == "WHAT_AI_WANTS" and type(UI.DoWhatDoesAIWant) == "function" then
                UI.DoWhatDoesAIWant()
            elseif evalMode == "WHAT_AI_GIVES" and type(UI.DoWhatWillAIGive) == "function" then
                UI.DoWhatWillAIGive()
            elseif type(UI.DoEqualizeDealWithHuman) == "function" then
                UI.DoEqualizeDealWithHuman()
            else
                error("Requested deal evaluation API is unavailable")
            end
        else
            if type(UI.DoProposeDeal) ~= "function" then
                error("UI.DoProposeDeal is unavailable")
            end
            UI.DoProposeDeal()
        end
    end)

    local dealSnapAfter = snapshotScratchDealBrief()

    if not okSubmit then
        return false, "Deal submission failed: " .. tostring(errSubmit), nil
    end

    debugLog(
        "ProposeOrExecuteDeal target=" .. tostring(targetPlayerID)
            .. " evaluateOnly=" .. tostring(evaluateOnly == true)
            .. " items=" .. tostring(addedCount)
    )

    return true, nil, {
        settlementKind = "DIPLO_DEAL",
        activePlayerID = activePlayerID,
        targetPlayerID = targetPlayerID,
        targetTeam = targetTeam,
        evaluateOnly = (evaluateOnly == true),
        evaluateMode = evalMode,
        isPeaceNegotiation = isPeaceNeg,
        closeAfter = closeAfter,
        addedItemCount = addedCount,
        goldBefore = goldBefore,
        isAtWarBefore = isAtWarBefore,
        openBordersBefore = openBordersBefore,
        embassyBefore = embassyBefore,
        dealSnapshotImmediate = dealSnapAfter,
        minWaitSec = getShortSettleWait(),
        maxTimeoutSec = getMaxTimeout(),
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ExecuteDiplomacyAction(activePlayerID, targetPlayerID, actionType, params)
-- 做什么：执行面向主要文明的主动外交动作（宣战、宣友、谴责、索贡、共战邀约、分享密谋、外交质询）。
-- 为什么：严格按原生 BNW DiscussionDialog.lua / LeaderHeadRoot.lua / TradeLogic.lua 核实签名发包，
--         确保主动外交无卡死且具备清晰前置护栏。
-- 输入：
--   activePlayerID (int) - 人类激活玩家 ID
--   targetPlayerID (int) - 已遇主要文明 ID
--   actionType (string)  - 动作类型枚举字符串
--   params (table | nil) - 附加参数（如 third_party_player_id、deal_spec、close_after 等）
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ExecuteDiplomacyAction(activePlayerID, targetPlayerID, actionType, params)
    local gateOk, gateErr, pPlayer, activeTeam, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    local tOk, tErr, pTarget, targetTeam = validateMetMajorTarget(activePlayerID, pActiveTeam, targetPlayerID)
    if not tOk then
        return false, tErr, nil
    end

    local act = string.upper(tostring(actionType or ""))
    local p = (type(params) == "table") and params or {}
    local closeAfter = (p.close_after ~= false)

    local isAtWarBefore = safeCallBool(pActiveTeam, "IsAtWar", targetTeam)
    local isDoFBefore = safeCallBool(pPlayer, "IsDoF", targetPlayerID)
    local isDenouncedBefore = safeCallBool(pPlayer, "IsDenouncedPlayer", targetPlayerID)
    local F = FromUIDiploEventTypes or {}

    local function dispatchDiploEvent(evKey, d1, d2)
        if Game == nil or type(Game.DoFromUIDiploEvent) ~= "function" then
            return false, "Game.DoFromUIDiploEvent is unavailable"
        end
        local evId = F[evKey]
        if evId == nil then
            return false, "Unknown FromUIDiploEventTypes: " .. tostring(evKey)
        end
        local okCall, errCall = pcall(Game.DoFromUIDiploEvent, evId, targetPlayerID, d1 or 0, d2 or 0)
        if not okCall then
            return false, "DoFromUIDiploEvent failed: " .. tostring(errCall)
        end
        return true, nil
    end

    local okExec, errExec = false, nil

    if act == "DECLARE_WAR" then
        if isAtWarBefore then
            return false, "Already at war with target civilization", nil
        end
        if not safeCallBool(pActiveTeam, "CanDeclareWar", targetTeam) then
            return false, "Cannot declare war on target civilization (e.g. active peace treaty)", nil
        end
        local okW, errW = pcall(pActiveTeam.DeclareWar, pActiveTeam, targetTeam)
        if not okW then
            return false, "DeclareWar failed: " .. tostring(errW), nil
        end
        okExec = true

    elseif act == "MAKE_DOF" then
        if isAtWarBefore then
            return false, "Cannot declare friendship while at war", nil
        end
        if isDoFBefore then
            return false, "Already have Declaration of Friendship with target", nil
        end
        if safeCallBool(pTarget, "IsDoFMessageTooSoon", activePlayerID) then
            return false, "Too soon to ask for Declaration of Friendship again", nil
        end
        okExec, errExec = dispatchDiploEvent("FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_WORK_WITH_US", 0, 0)

    elseif act == "DENOUNCE" then
        if isDenouncedBefore then
            return false, "Already denounced target civilization", nil
        end
        okExec, errExec = dispatchDiploEvent("FROM_UI_DIPLO_EVENT_DENOUNCE", 0, 0)

    elseif act == "DEMAND" then
        if isAtWarBefore then
            return false, "Cannot make demand while at war", nil
        end
        if UI == nil or type(UI.OnHumanDemand) ~= "function" or type(UI.DoDemand) ~= "function" or type(UI.GetScratchDeal) ~= "function" then
            return false, "Demand UI APIs are unavailable", nil
        end
        local dealSpec = p.deal_spec
        if type(dealSpec) ~= "table" then
            return false, "DEMAND requires 'deal_spec' with 'from_them' items", nil
        end
        pcall(UI.OnHumanDemand, targetPlayerID)
        local deal = UI.GetScratchDeal()
        local popOk, popErr = populateDealFromSpec(deal, activePlayerID, targetPlayerID, dealSpec, false)
        if not popOk then
            closeDiploSessionCleanly(targetPlayerID, false, true)
            return false, popErr, nil
        end
        local okDem, errDem = pcall(UI.DoDemand)
        if not okDem then
            return false, "UI.DoDemand failed: " .. tostring(errDem), nil
        end
        okExec = true

    elseif act == "COOP_WAR_OFFER" then
        local thirdID = p.third_party_player_id
        local thOk, thErr = validateMetMajorTarget(activePlayerID, pActiveTeam, thirdID)
        if not thOk then
            return false, "Invalid third_party_player_id: " .. tostring(thErr), nil
        end
        if thirdID == targetPlayerID then
            return false, "third_party_player_id cannot equal target_player_id", nil
        end
        okExec, errExec = dispatchDiploEvent("FROM_UI_DIPLO_EVENT_COOP_WAR_OFFER", thirdID, -1)

    elseif act == "SHARE_INTRIGUE" then
        local plotterID = p.plotter_id
        local intrigueType = p.intrigue_type
        if (not isInteger(plotterID) or not isInteger(intrigueType))
            and type(pPlayer.GetRecentIntrigueInfo) == "function"
        then
            local okI, _, rPlotter, rType = pcall(pPlayer.GetRecentIntrigueInfo, pPlayer, targetPlayerID)
            if okI and isInteger(rPlotter) and isInteger(rType) then
                plotterID = rPlotter
                intrigueType = rType
            end
        end
        if not isInteger(plotterID) or not isInteger(intrigueType) then
            return false, "No recent intrigue info available to share with target", nil
        end
        okExec, errExec = dispatchDiploEvent("FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_SHARE_INTRIGUE", plotterID, intrigueType)

    elseif act == "DISCUSS_DONT_SETTLE" then
        okExec, errExec = dispatchDiploEvent("FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_DONT_SETTLE", 0, 0)
    elseif act == "DISCUSS_STOP_RELIGION" then
        okExec, errExec = dispatchDiploEvent("FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_STOP_SPREADING_RELIGION", 0, 0)
    elseif act == "DISCUSS_STOP_SPYING" then
        okExec, errExec = dispatchDiploEvent("FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_STOP_SPYING", 0, 0)
    elseif act == "DISCUSS_STOP_DIGGING" then
        okExec, errExec = dispatchDiploEvent("FROM_UI_DIPLO_EVENT_HUMAN_DISCUSSION_STOP_DIGGING", 0, 0)
    else
        return false, "Unsupported diplomacy action_type: " .. act, nil
    end

    if not okExec then
        return false, tostring(errExec or "Diplomacy action failed"), nil
    end

    debugLog("ExecuteDiplomacyAction target=" .. tostring(targetPlayerID) .. " action=" .. act)
    return true, nil, {
        settlementKind = "DIPLO_ACTION",
        activePlayerID = activePlayerID,
        targetPlayerID = targetPlayerID,
        targetTeam = targetTeam,
        actionType = act,
        closeAfter = (act ~= "DECLARE_WAR") and closeAfter,
        isAtWarBefore = isAtWarBefore,
        isDoFBefore = isDoFBefore,
        isDenouncedBefore = isDenouncedBefore,
        minWaitSec = getShortSettleWait(),
        maxTimeoutSec = getMaxTimeout(),
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.RespondToDiploPrompt(activePlayerID, responseAction, params, promptMeta, inLeaderView)
-- 做什么：响应 AI 主动外交弹窗（接受/拒绝/询价/还价/拒绝索贡或请求/讨论应答/退出领袖界面）。
-- 为什么：支持在 AI 回合待外交应答态（inLeaderView 或 promptMeta 非空）特批执行，配合
--         DiplomacyUIAddin 实现全自动无人值守推进回合零卡死。
-- 输入：
--   activePlayerID (int) - 人类激活玩家 ID
--   responseAction (string) - ACCEPT_DEAL / REJECT_DEAL / EQUALIZE_DEAL / COUNTER_DEAL /
--                             REFUSE_DEMAND / REFUSE_REQUEST / DISCUSS_RESPONSE / LEAVE
--   params (table | nil)    - 可选 { target_player_id, button_id, data1, data2, event_name,
--                                    counter_deal_spec, leave_after }
--   promptMeta (table | nil)- 调度层私有 s_PendingDiploPrompt
--   inLeaderView (boolean)  - 当前是否处于领袖界面
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.RespondToDiploPrompt(activePlayerID, responseAction, params, promptMeta, inLeaderView)
    if not isInteger(activePlayerID) or activePlayerID < 0 or Players == nil then
        return false, "Invalid activePlayerID", nil
    end
    local pPlayer = Players[activePlayerID]
    if pPlayer == nil or not safeCallBool(pPlayer, "IsAlive") then
        return false, "Active player does not exist or is not alive", nil
    end

    local isTurnActive = safeCallBool(pPlayer, "IsTurnActive")
    local hasPrompt = (type(promptMeta) == "table")
    if (not isTurnActive) and (not (inLeaderView == true)) and (not hasPrompt) then
        return false, "No active diplomacy prompt to respond to during AI turn", nil
    end

    local respAct = string.upper(tostring(responseAction or ""))
    local p = (type(params) == "table") and params or {}
    local targetID = p.target_player_id
    if not isInteger(targetID) and hasPrompt and isInteger(promptMeta.from_player) then
        targetID = promptMeta.from_player
    end
    local diploState = hasPrompt and promptMeta.diplo_ui_state or nil

    -- EQUALIZE_DEAL 默认不立刻退出以便查看还价；其余默认退出领袖界面
    local leaveAfter
    if p.leave_after ~= nil then
        leaveAfter = (p.leave_after == true)
    else
        leaveAfter = (respAct ~= "EQUALIZE_DEAL")
    end

    local F = FromUIDiploEventTypes or {}
    local isTradeState = (
        respAct == "ACCEPT_DEAL"
        or respAct == "REJECT_DEAL"
        or respAct == "EQUALIZE_DEAL"
        or respAct == "COUNTER_DEAL"
        or respAct == "REFUSE_DEMAND"
        or respAct == "REFUSE_REQUEST"
    )

    local okExec, errExec = pcall(function()
        if respAct == "ACCEPT_DEAL" then
            if UI == nil or type(UI.DoProposeDeal) ~= "function" then
                error("UI.DoProposeDeal is unavailable")
            end
            UI.DoProposeDeal()

        elseif respAct == "REJECT_DEAL" then
            -- 直接走下方 closeDiploSessionCleanly 关闭交易并离开

        elseif respAct == "EQUALIZE_DEAL" then
            if UI == nil or type(UI.DoEqualizeDealWithHuman) ~= "function" then
                error("UI.DoEqualizeDealWithHuman is unavailable")
            end
            UI.DoEqualizeDealWithHuman()

        elseif respAct == "COUNTER_DEAL" then
            if not isInteger(targetID) then
                error("COUNTER_DEAL requires target_player_id")
            end
            if type(p.counter_deal_spec) ~= "table" then
                error("COUNTER_DEAL requires 'counter_deal_spec'")
            end
            if UI == nil or type(UI.GetScratchDeal) ~= "function" or type(UI.DoProposeDeal) ~= "function" then
                error("ScratchDeal/DoProposeDeal unavailable")
            end
            local deal = UI.GetScratchDeal()
            local popOk, popErr = populateDealFromSpec(deal, activePlayerID, targetID, p.counter_deal_spec, false)
            if not popOk then
                error(popErr)
            end
            UI.DoProposeDeal()

        elseif respAct == "REFUSE_DEMAND" then
            if not isInteger(targetID) then
                error("REFUSE_DEMAND requires target_player_id")
            end
            local evId = F.FROM_UI_DIPLO_EVENT_DEMAND_HUMAN_REFUSAL
            if evId == nil then
                error("FROM_UI_DIPLO_EVENT_DEMAND_HUMAN_REFUSAL unavailable")
            end
            Game.DoFromUIDiploEvent(evId, targetID, 0, 0)

        elseif respAct == "REFUSE_REQUEST" then
            if not isInteger(targetID) then
                error("REFUSE_REQUEST requires target_player_id")
            end
            local evId = F.FROM_UI_DIPLO_EVENT_REQUEST_HUMAN_REFUSAL
            if evId == nil then
                error("FROM_UI_DIPLO_EVENT_REQUEST_HUMAN_REFUSAL unavailable")
            end
            local dealVal = 0
            if UI ~= nil and type(UI.GetScratchDeal) == "function" then
                local deal = UI.GetScratchDeal()
                if deal ~= nil then
                    dealVal = safeNum(pPlayer, "GetDealMyValue", 0, deal)
                end
            end
            Game.DoFromUIDiploEvent(evId, targetID, dealVal, 0)

        elseif respAct == "DISCUSS_RESPONSE" then
            if not isInteger(targetID) then
                error("DISCUSS_RESPONSE requires target_player_id")
            end
            local evId = nil
            if type(p.event_name) == "string" and p.event_name ~= "" then
                evId = F[p.event_name]
                if evId == nil then
                    error("Unknown FromUIDiploEventTypes: " .. p.event_name)
                end
            else
                evId = resolveDiscussEventForState(diploState)
                if evId == nil then
                    error("Cannot infer discussion response event for current diplo_ui_state; provide 'event_name'")
                end
            end
            local d1 = isInteger(p.button_id) and p.button_id or (isInteger(p.data1) and p.data1 or 1)
            local d2 = isInteger(p.data2) and p.data2 or (hasPrompt and isInteger(promptMeta.data1) and promptMeta.data1 or 0)
            Game.DoFromUIDiploEvent(evId, targetID, d1, d2)

        elseif respAct == "LEAVE" then
            -- 直接退出领袖界面
        else
            error("Unsupported response_action: " .. respAct)
        end

        if leaveAfter then
            closeDiploSessionCleanly(targetID, isTradeState, isTradeState)
        end
    end)

    if not okExec then
        return false, "RespondToDiploPrompt failed: " .. tostring(errExec), nil
    end

    debugLog("RespondToDiploPrompt action=" .. respAct .. " target=" .. tostring(targetID) .. " leaveAfter=" .. tostring(leaveAfter))
    return true, nil, {
        settlementKind = "DIPLO_RESPONSE",
        activePlayerID = activePlayerID,
        targetPlayerID = targetID,
        responseAction = respAct,
        leaveAfter = leaveAfter,
        dealSnapshotImmediate = snapshotScratchDealBrief(),
        minWaitSec = getShortSettleWait(),
        maxTimeoutSec = getMaxTimeout(),
    }
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_Executor.ExecuteCityStateAction(activePlayerID, minorPlayerID, actionType, params)
-- 做什么：执行面向已遇城邦的全套 10 类外交操作。
-- 为什么：严格按原生 BNW CityStateDiploPopup.lua / InGame.lua / ConfirmGiftPopup.lua
--         核实签名执行前置合法性校验与发包，确保零误扣费、零非法调用。
-- 输入：
--   activePlayerID (int) - 人类激活玩家 ID
--   minorPlayerID (int)  - 已遇城邦玩家 ID
--   actionType (string)  - GIFT_GOLD / GIFT_UNIT / GIFT_TILE_IMPROVEMENT / PLEDGE_PROTECTION /
--                          REVOKE_PROTECTION / BULLY_GOLD / BULLY_UNIT / BUYOUT /
--                          MAKE_PEACE / TOGGLE_UNIT_SPAWNING
--   params (table | nil) - 动作专属参数（gold_amount / unit_id / plot_x / plot_y / disable）
-- 输出：(ok: boolean, errMsg: string | nil, baselineContext: table | nil)。
-- -----------------------------------------------------------------------------
function CAB_Executor.ExecuteCityStateAction(activePlayerID, minorPlayerID, actionType, params)
    local gateOk, gateErr, pPlayer, activeTeam, pActiveTeam = validateActivePlayerWriteGate(activePlayerID)
    if not gateOk then
        return false, gateErr, nil
    end
    local mOk, mErr, pMinor, minorTeam = validateMetMinorTarget(activePlayerID, pActiveTeam, minorPlayerID)
    if not mOk then
        return false, mErr, nil
    end

    local act = string.upper(tostring(actionType or ""))
    local p = (type(params) == "table") and params or {}

    local goldBefore = safeNum(pPlayer, "GetGold", 0)
    local influenceBefore = safeNum(pMinor, "GetMinorCivFriendshipWithMajor", 0, activePlayerID)
    local allyBefore = safeNum(pMinor, "GetAlly", -1)
    local isAtWarBefore = safeCallBool(pActiveTeam, "IsAtWar", minorTeam)
    local isProtectedBefore = safeCallBool(pMinor, "IsProtectedByMajor", activePlayerID)
    local unitSpawningDisabledBefore = safeCallBool(pMinor, "IsMinorCivUnitSpawningDisabled", activePlayerID)

    local okExec, errExec = false, nil

    if act == "GIFT_GOLD" then
        if isAtWarBefore then
            return false, "Cannot gift gold to a city-state at war", nil
        end
        local amt = p.gold_amount or p.amount
        if not isInteger(amt) or amt <= 0 then
            return false, "GIFT_GOLD requires positive integer 'gold_amount'", nil
        end
        if goldBefore < amt then
            return false, "Insufficient gold for city-state gift", nil
        end
        if Game == nil or type(Game.DoMinorGoldGift) ~= "function" then
            return false, "Game.DoMinorGoldGift is unavailable", nil
        end
        okExec, errExec = pcall(Game.DoMinorGoldGift, minorPlayerID, amt)

    elseif act == "GIFT_UNIT" then
        if isAtWarBefore then
            return false, "Cannot gift unit to a city-state at war", nil
        end
        local unitID = p.unit_id
        if not isInteger(unitID) then
            return false, "GIFT_UNIT requires integer 'unit_id'", nil
        end
        local pUnit = (type(pPlayer.GetUnitByID) == "function") and pPlayer:GetUnitByID(unitID) or nil
        if not isUnitAlive(pUnit) then
            return false, "Specified unit does not exist or is not alive", nil
        end
        if not safeCallBool(pUnit, "CanDistanceGift", minorPlayerID) then
            return false, "Unit cannot be distance-gifted to this city-state", nil
        end
        if Network == nil or type(Network.SendGiftUnit) ~= "function" then
            return false, "Network.SendGiftUnit is unavailable", nil
        end
        okExec, errExec = pcall(Network.SendGiftUnit, minorPlayerID, unitID)

    elseif act == "GIFT_TILE_IMPROVEMENT" then
        if isAtWarBefore then
            return false, "Cannot gift tile improvement while at war", nil
        end
        local px, py = p.plot_x or p.x, p.plot_y or p.y
        if not isInteger(px) or not isInteger(py) then
            return false, "GIFT_TILE_IMPROVEMENT requires integer (plot_x, plot_y)", nil
        end
        if not safeCallBool(pMinor, "CanMajorGiftTileImprovement", activePlayerID)
            or not safeCallBool(pMinor, "CanMajorGiftTileImprovementAtPlot", activePlayerID, px, py)
        then
            return false, "Cannot gift tile improvement at specified plot", nil
        end
        if Game == nil or type(Game.DoMinorGiftTileImprovement) ~= "function" then
            return false, "Game.DoMinorGiftTileImprovement is unavailable", nil
        end
        okExec, errExec = pcall(Game.DoMinorGiftTileImprovement, activePlayerID, minorPlayerID, px, py)

    elseif act == "PLEDGE_PROTECTION" then
        if isAtWarBefore then
            return false, "Cannot pledge protection while at war", nil
        end
        if isProtectedBefore then
            return false, "Already pledging protection to this city-state", nil
        end
        if not safeCallBool(pMinor, "CanMajorStartProtection", activePlayerID) then
            return false, "Cannot start protection for this city-state right now", nil
        end
        if Game == nil or type(Game.DoMinorPledgeProtection) ~= "function" then
            return false, "Game.DoMinorPledgeProtection is unavailable", nil
        end
        okExec, errExec = pcall(Game.DoMinorPledgeProtection, activePlayerID, minorPlayerID, true)

    elseif act == "REVOKE_PROTECTION" then
        if not isProtectedBefore then
            return false, "Not currently protecting this city-state", nil
        end
        if not safeCallBool(pMinor, "CanMajorWithdrawProtection", activePlayerID) then
            return false, "Cannot withdraw protection right now (cooldown active)", nil
        end
        if Game == nil or type(Game.DoMinorPledgeProtection) ~= "function" then
            return false, "Game.DoMinorPledgeProtection is unavailable", nil
        end
        okExec, errExec = pcall(Game.DoMinorPledgeProtection, activePlayerID, minorPlayerID, false)

    elseif act == "BULLY_GOLD" then
        if isAtWarBefore then
            return false, "Cannot bully city-state while at war", nil
        end
        if not safeCallBool(pMinor, "CanMajorBullyGold", activePlayerID) then
            return false, "Cannot bully gold from this city-state", nil
        end
        if Game == nil or type(Game.DoMinorBullyGold) ~= "function" then
            return false, "Game.DoMinorBullyGold is unavailable", nil
        end
        okExec, errExec = pcall(Game.DoMinorBullyGold, activePlayerID, minorPlayerID)

    elseif act == "BULLY_UNIT" then
        if isAtWarBefore then
            return false, "Cannot bully city-state while at war", nil
        end
        if not safeCallBool(pMinor, "CanMajorBullyUnit", activePlayerID) then
            return false, "Cannot bully unit from this city-state", nil
        end
        if Game == nil or type(Game.DoMinorBullyUnit) ~= "function" then
            return false, "Game.DoMinorBullyUnit is unavailable", nil
        end
        okExec, errExec = pcall(Game.DoMinorBullyUnit, activePlayerID, minorPlayerID)

    elseif act == "BUYOUT" then
        if isAtWarBefore then
            return false, "Cannot buy out city-state while at war", nil
        end
        if not safeCallBool(pMinor, "CanMajorBuyout", activePlayerID) then
            return false, "Cannot buy out this city-state", nil
        end
        if Game == nil or type(Game.DoMinorBuyout) ~= "function" then
            return false, "Game.DoMinorBuyout is unavailable", nil
        end
        okExec, errExec = pcall(Game.DoMinorBuyout, activePlayerID, minorPlayerID)

    elseif act == "MAKE_PEACE" then
        if not isAtWarBefore then
            return false, "Not at war with this city-state", nil
        end
        if safeCallBool(pMinor, "IsPermanentWar", activeTeam)
            or safeCallBool(pActiveTeam, "IsPermanentWarPeace", minorTeam)
        then
            return false, "Cannot make peace: permanent war with city-state", nil
        end
        if Network == nil or type(Network.SendChangeWar) ~= "function" then
            return false, "Network.SendChangeWar is unavailable", nil
        end
        okExec, errExec = pcall(Network.SendChangeWar, minorTeam, false)

    elseif act == "TOGGLE_UNIT_SPAWNING" then
        local disableFlag
        if p.disable ~= nil then
            disableFlag = (p.disable == true)
        else
            disableFlag = not unitSpawningDisabledBefore
        end
        if Network == nil or type(Network.SendMinorNoUnitSpawning) ~= "function" then
            return false, "Network.SendMinorNoUnitSpawning is unavailable", nil
        end
        okExec, errExec = pcall(Network.SendMinorNoUnitSpawning, minorPlayerID, disableFlag)
    else
        return false, "Unsupported city-state action_type: " .. act, nil
    end

    if not okExec then
        return false, "City-state action failed: " .. tostring(errExec), nil
    end

    debugLog("ExecuteCityStateAction minor=" .. tostring(minorPlayerID) .. " action=" .. act)
    return true, nil, {
        settlementKind = "CITY_STATE_ACTION",
        activePlayerID = activePlayerID,
        minorPlayerID = minorPlayerID,
        minorTeam = minorTeam,
        actionType = act,
        goldBefore = goldBefore,
        influenceBefore = influenceBefore,
        allyBefore = allyBefore,
        isAtWarBefore = isAtWarBefore,
        isProtectedBefore = isProtectedBefore,
        unitSpawningDisabledBefore = unitSpawningDisabledBefore,
        minWaitSec = getShortSettleWait(),
        maxTimeoutSec = getMaxTimeout(),
    }
end

-- -----------------------------------------------------------------------------
-- 第 3 节：注册 4 类外交与城邦短延迟异步结算处理器
-- -----------------------------------------------------------------------------

local function isMessageQueueBusy()
    return Game ~= nil and type(Game.IsProcessingMessages) == "function" and Game.IsProcessingMessages() == true
end

-- 1. DIPLO_DEAL 结算处理器
RegisterSettlementHandler("DIPLO_DEAL", {
    isBusy = function()
        return isMessageQueueBusy()
    end,
    finalize = function(pPlayer, baseline, waitMs, timedOut)
        local activeTeam = safeNum(pPlayer, "GetTeam", -1)
        local pActiveTeam = (Teams ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
        local pTargetTeam = (Teams ~= nil and isInteger(baseline.targetTeam)) and Teams[baseline.targetTeam] or nil

        local goldAfter = safeNum(pPlayer, "GetGold", baseline.goldBefore or 0)
        local isAtWarAfter = (pActiveTeam ~= nil and isInteger(baseline.targetTeam))
            and safeCallBool(pActiveTeam, "IsAtWar", baseline.targetTeam) or false
        local openBordersAfter = (pActiveTeam ~= nil and isInteger(baseline.targetTeam))
            and safeCallBool(pActiveTeam, "IsAllowsOpenBordersToTeam", baseline.targetTeam) or false
        local embassyAfter = (pTargetTeam ~= nil and activeTeam >= 0)
            and safeCallBool(pTargetTeam, "HasEmbassyAtTeam", activeTeam) or false

        local applied
        if baseline.evaluateOnly == true then
            applied = true
        else
            applied = (goldAfter ~= baseline.goldBefore)
                or (isAtWarAfter ~= baseline.isAtWarBefore)
                or (openBordersAfter ~= baseline.openBordersBefore)
                or (embassyAfter ~= baseline.embassyBefore)
                or (not timedOut)
        end

        return {
            __is_object = true,
            settlement_kind = "DIPLO_DEAL",
            target_player_id = baseline.targetPlayerID,
            evaluate_only = baseline.evaluateOnly == true,
            evaluate_mode = baseline.evaluateMode,
            applied = applied,
            gold_before = baseline.goldBefore,
            gold_after = goldAfter,
            gold_delta = goldAfter - (baseline.goldBefore or 0),
            is_at_war_before = baseline.isAtWarBefore,
            is_at_war_after = isAtWarAfter,
            open_borders_after = openBordersAfter,
            embassy_after = embassyAfter,
            deal_snapshot = baseline.dealSnapshotImmediate,
            settle_wait_ms = normalizeWaitMs(waitMs),
            timed_out = (timedOut == true),
        }
    end,
})

-- 2. DIPLO_ACTION 结算处理器
RegisterSettlementHandler("DIPLO_ACTION", {
    isBusy = function()
        return isMessageQueueBusy()
    end,
    finalize = function(pPlayer, baseline, waitMs, timedOut)
        local activeTeam = safeNum(pPlayer, "GetTeam", -1)
        local pActiveTeam = (Teams ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
        local isAtWarAfter = (pActiveTeam ~= nil and isInteger(baseline.targetTeam))
            and safeCallBool(pActiveTeam, "IsAtWar", baseline.targetTeam) or false
        local isDoFAfter = safeCallBool(pPlayer, "IsDoF", baseline.targetPlayerID)
        local isDenouncedAfter = safeCallBool(pPlayer, "IsDenouncedPlayer", baseline.targetPlayerID)

        local applied = true
        if baseline.actionType == "DECLARE_WAR" then
            applied = (isAtWarAfter == true)
        elseif baseline.actionType == "DENOUNCE" then
            applied = (isDenouncedAfter == true)
        end

        return {
            __is_object = true,
            settlement_kind = "DIPLO_ACTION",
            target_player_id = baseline.targetPlayerID,
            action_type = baseline.actionType,
            applied = applied,
            is_at_war_after = isAtWarAfter,
            is_dof_after = isDoFAfter,
            is_denounced_after = isDenouncedAfter,
            settle_wait_ms = normalizeWaitMs(waitMs),
            timed_out = (timedOut == true),
        }
    end,
})

-- 3. DIPLO_RESPONSE 结算处理器
RegisterSettlementHandler("DIPLO_RESPONSE", {
    isBusy = function()
        return isMessageQueueBusy()
    end,
    finalize = function(_, baseline, waitMs, timedOut)
        return {
            __is_object = true,
            settlement_kind = "DIPLO_RESPONSE",
            target_player_id = baseline.targetPlayerID,
            response_action = baseline.responseAction,
            leave_after = baseline.leaveAfter == true,
            applied = true,
            scratch_deal_after = snapshotScratchDealBrief(),
            settle_wait_ms = normalizeWaitMs(waitMs),
            timed_out = (timedOut == true),
        }
    end,
})

-- 4. CITY_STATE_ACTION 结算处理器
RegisterSettlementHandler("CITY_STATE_ACTION", {
    isBusy = function()
        return isMessageQueueBusy()
    end,
    finalize = function(pPlayer, baseline, waitMs, timedOut)
        local activeTeam = safeNum(pPlayer, "GetTeam", -1)
        local pActiveTeam = (Teams ~= nil and activeTeam >= 0) and Teams[activeTeam] or nil
        local pMinor = (Players ~= nil and isInteger(baseline.minorPlayerID)) and Players[baseline.minorPlayerID] or nil

        local goldAfter = safeNum(pPlayer, "GetGold", baseline.goldBefore or 0)
        local minorAliveAfter = (pMinor ~= nil and safeCallBool(pMinor, "IsAlive"))
        local influenceAfter = minorAliveAfter and safeNum(pMinor, "GetMinorCivFriendshipWithMajor", 0, baseline.activePlayerID) or 0
        local allyAfter = minorAliveAfter and safeNum(pMinor, "GetAlly", -1) or -1
        local isAtWarAfter = (pActiveTeam ~= nil and isInteger(baseline.minorTeam))
            and safeCallBool(pActiveTeam, "IsAtWar", baseline.minorTeam) or false
        local isProtectedAfter = minorAliveAfter and safeCallBool(pMinor, "IsProtectedByMajor", baseline.activePlayerID) or false
        local spawningDisabledAfter = minorAliveAfter and safeCallBool(pMinor, "IsMinorCivUnitSpawningDisabled", baseline.activePlayerID) or false

        local applied = (goldAfter ~= baseline.goldBefore)
            or (influenceAfter ~= baseline.influenceBefore)
            or (isAtWarAfter ~= baseline.isAtWarBefore)
            or (isProtectedAfter ~= baseline.isProtectedBefore)
            or (spawningDisabledAfter ~= baseline.unitSpawningDisabledBefore)
            or (not minorAliveAfter)
            or (not timedOut)

        return {
            __is_object = true,
            settlement_kind = "CITY_STATE_ACTION",
            minor_player_id = baseline.minorPlayerID,
            action_type = baseline.actionType,
            applied = applied,
            minor_alive_after = minorAliveAfter,
            gold_before = baseline.goldBefore,
            gold_after = goldAfter,
            gold_delta = goldAfter - (baseline.goldBefore or 0),
            influence_before = baseline.influenceBefore,
            influence_after = influenceAfter,
            influence_delta = influenceAfter - (baseline.influenceBefore or 0),
            ally_before = baseline.allyBefore,
            ally_after = allyAfter,
            is_at_war_after = isAtWarAfter,
            is_protected_after = isProtectedAfter,
            unit_spawning_disabled_after = spawningDisabledAfter,
            settle_wait_ms = normalizeWaitMs(waitMs),
            timed_out = (timedOut == true),
        }
    end,
})
