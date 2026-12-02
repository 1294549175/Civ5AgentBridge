-- =============================================================================
-- 文件：Lua/WP0_ProbeCore.lua
-- 职责：M1-V2 WP-0 前置技术验证探针核心逻辑（独立使用 Civ5WP0Probe-1.db）。
--       封装 UTF-8 安全分片读写、AILeaderMessage/ScratchDeal 快照、
--       BUTTONPOPUP_CITY_CAPTURED 捕获与处置、双边交易、回合硬阻塞解除、
--       单位特殊任务/战损预测及大地图探索压测。
-- 为什么：严格隔离于正式 Civ5AgentBridge，零侵入地对 EXP-V2-01 ~ EXP-V2-06
--         进行实机行为定论。
-- =============================================================================

if CAB_Json == nil then
    include("WP0_Json")
end

WP0_Probe = WP0_Probe or {}

local DB_NAME = "Civ5WP0Probe"
local DB_VERSION = 1
local CHUNK_BYTES = 3000

local s_DB = nil
local s_ContextTag = "UNKNOWN"
local s_ParentTag = "DEFAULT"
local s_Ticks = 0
local s_InLeaderView = false
local s_LastReqId = 0
local s_SessionId = ""
local s_LastLeaderMsg = nil
local s_LastCapturedCityPopup = nil
local s_LastPopupType = nil

function WP0_Probe.SetParentTag(tag)
    s_ParentTag = tostring(tag or "DEFAULT")
end

-- -----------------------------------------------------------------------------
-- 函数：openDb()
-- 做什么：延迟打开 WP-0 专用独立 SQLite 数据库。
-- 为什么：避免与正式 Civ5AgentBridge-1.db 发生任何键碰撞或锁竞争。
-- 输出：数据库句柄或 nil。
-- -----------------------------------------------------------------------------
local function openDb()
    if s_DB ~= nil then
        return s_DB
    end
    if Modding == nil or Modding.OpenUserData == nil then
        return nil
    end
    local ok, db = pcall(Modding.OpenUserData, DB_NAME, DB_VERSION)
    if ok and db ~= nil then
        s_DB = db
        return s_DB
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：writeChunked(key, strVal) / readChunked(key)
-- 做什么：带 UTF-8 首字节对齐的 3KB 分片写入与完整重组读取。
-- 为什么：复用 M1Sub4 实证的零乱码分片协议，支撑大地图压测与长 JSON 回传。
-- 输入：key（槽位键名）、strVal（UTF-8 字符串）。
-- 输出：布尔值 / 拼接字符串或 nil。
-- -----------------------------------------------------------------------------
local function writeChunked(key, strVal)
    local db = openDb()
    if db == nil then
        return false
    end
    local s = tostring(strVal or "")
    if #s <= CHUNK_BYTES then
        local ok1 = pcall(db.SetValue, key, s)
        local ok2 = pcall(db.SetValue, key .. "#chunk_count", "0")
        return ok1 and ok2
    end
    local startIdx = 1
    local len = #s
    local count = 0
    while startIdx <= len do
        local defaultEnd = math.min(startIdx + CHUNK_BYTES - 1, len)
        local endIdx = defaultEnd
        if endIdx < len then
            local back = 0
            while endIdx >= startIdx and back < 3 do
                local nextByte = string.byte(s, endIdx + 1)
                if nextByte ~= nil and nextByte >= 128 and nextByte <= 191 then
                    endIdx = endIdx - 1
                    back = back + 1
                else
                    break
                end
            end
            if endIdx < startIdx then
                endIdx = defaultEnd
            end
        end
        count = count + 1
        local piece = string.sub(s, startIdx, endIdx)
        local ok = pcall(db.SetValue, key .. "#chunk_" .. tostring(count), piece)
        if not ok then
            return false
        end
        startIdx = endIdx + 1
    end
    local okC = pcall(db.SetValue, key .. "#chunk_count", tostring(count))
    local okM = pcall(db.SetValue, key, "__CHUNKED__:" .. tostring(len))
    return okC and okM
end

local function readChunked(key)
    local db = openDb()
    if db == nil then
        return nil
    end
    local okCnt, rawCnt = pcall(db.GetValue, key .. "#chunk_count")
    local cnt = okCnt and tonumber(rawCnt) or 0
    if cnt ~= nil and cnt > 0 then
        local parts = {}
        for i = 1, cnt do
            local okP, piece = pcall(db.GetValue, key .. "#chunk_" .. tostring(i))
            if not okP or piece == nil then
                return nil
            end
            table.insert(parts, tostring(piece))
        end
        return table.concat(parts)
    end
    local okV, val = pcall(db.GetValue, key)
    if okV and val ~= nil then
        return tostring(val)
    end
    return nil
end

-- -----------------------------------------------------------------------------
-- 函数：resolveEnumName(enumTbl, val)
-- 做什么：反向解析引擎整数枚举对应的可读名称，便于日志与外部断言。
-- -----------------------------------------------------------------------------
local function resolveEnumName(enumTbl, val)
    if type(enumTbl) ~= "table" or val == nil then
        return tostring(val)
    end
    for k, v in pairs(enumTbl) do
        if v == val then
            return tostring(k)
        end
    end
    return tostring(val)
end

-- -----------------------------------------------------------------------------
-- 函数：snapshotScratchDeal()
-- 做什么：只读遍历当前 UI.GetScratchDeal() 中的所有交易条目。
-- 为什么：用于 EXP-V2-01（读取 AI 来访开价）与 EXP-V2-03（核验主动交易回填）。
-- 输出：Deal 快照表。
-- -----------------------------------------------------------------------------
local function snapshotScratchDeal()
    local res = { __is_object = true, available = false, num_items = 0, items = {} }
    if UI == nil or UI.GetScratchDeal == nil then
        return res
    end
    local okDeal, deal = pcall(UI.GetScratchDeal)
    if not okDeal or deal == nil then
        return res
    end
    res.available = true
    local okNum, numItems = pcall(function() return deal:GetNumItems() end)
    res.num_items = (okNum and tonumber(numItems)) or 0
    pcall(function()
        deal:ResetIterator()
        local itemType, duration, finalTurn, d1, d2, d3, f1, fromPlayer = deal:GetNextItem()
        local guard = 0
        while itemType ~= nil and guard < 64 do
            guard = guard + 1
            table.insert(res.items, {
                __is_object = true,
                item_type = itemType,
                item_type_name = resolveEnumName(TradeableItems, itemType),
                duration = duration,
                final_turn = finalTurn,
                data1 = d1,
                data2 = d2,
                data3 = d3,
                flag1 = f1,
                from_player = fromPlayer,
            })
            itemType, duration, finalTurn, d1, d2, d3, f1, fromPlayer = deal:GetNextItem()
        end
    end)
    return res
end

-- -----------------------------------------------------------------------------
-- 函数：WP0_Probe.Initialize(contextTag)
-- 做什么：初始化探针运行上下文（INGAME 或 DIPLO）并校准独立请求游标。
-- -----------------------------------------------------------------------------
function WP0_Probe.Initialize(contextTag)
    s_ContextTag = tostring(contextTag or "UNKNOWN")
    s_Ticks = 0
    local db = openDb()
    if db == nil then
        print("[WP0_Probe][" .. s_ContextTag .. "] OpenUserData failed")
        return false
    end
    local reqKey = (s_ContextTag == "DIPLO") and "wp0_diplo_req_id" or "wp0_ingame_req_id"
    local sesKey = (s_ContextTag == "DIPLO") and "wp0_diplo_session_id" or "wp0_ingame_session_id"
    local okS, rawS = pcall(db.GetValue, sesKey)
    s_SessionId = (okS and rawS ~= nil) and tostring(rawS) or ""
    local okR, rawR = pcall(db.GetValue, reqKey)
    s_LastReqId = (okR and tonumber(rawR)) or 0
    if s_ContextTag == "INGAME" and Game ~= nil then
        if Game.SetAdvisorCityAttackInterrupt ~= nil then
            pcall(Game.SetAdvisorCityAttackInterrupt, false)
        end
        if Game.SetAdvisorBadAttackInterrupt ~= nil then
            pcall(Game.SetAdvisorBadAttackInterrupt, false)
        end
    end
    WP0_Probe.WriteHeartbeat("INIT")
    print("[WP0_Probe][" .. s_ContextTag .. "] Initialized, lastReq=" .. tostring(s_LastReqId))
    return true
end

-- -----------------------------------------------------------------------------
-- 函数：WP0_Probe.WriteHeartbeat(stage)
-- 做什么：写入当前上下文的独立心跳快照，供 EXP-V2-01 实证两套上下文存活状态。
-- -----------------------------------------------------------------------------
function WP0_Probe.WriteHeartbeat(stage)
    local db = openDb()
    if db == nil then
        return false
    end
    local activeID = (Game and Game.GetActivePlayer) and Game.GetActivePlayer() or -1
    local pPlayer = (Players and activeID >= 0) and Players[activeID] or nil
    local hb = {
        __is_object = true,
        context = s_ContextTag,
        parent_tag = s_ParentTag,
        stage = stage or "TICK",
        ticks = s_Ticks,
        clock_ms = math.floor((os.clock() or 0) * 1000),
        turn = (Game and Game.GetGameTurn) and Game.GetGameTurn() or -1,
        active_player = activeID,
        gold = (pPlayer ~= nil and pPlayer:GetGold()) or 0,
        faith = (pPlayer ~= nil and pPlayer:GetFaith()) or 0,
        has_pantheon = (pPlayer ~= nil and pPlayer:HasCreatedPantheon() == true),
        pantheon_belief = (pPlayer ~= nil and pPlayer:GetBeliefInPantheon()) or -1,
        is_turn_active = (pPlayer ~= nil and pPlayer:IsTurnActive() == true),
        in_leader_view = s_InLeaderView,
        blocking_type = (pPlayer ~= nil and pPlayer:GetEndTurnBlockingType()) or -1,
        blocking_name = (pPlayer ~= nil and resolveEnumName(EndTurnBlockingTypes, pPlayer:GetEndTurnBlockingType())) or "NONE",
        can_end_turn = (UI and UI.CanEndTurn) and (UI.CanEndTurn() == true) or false,
        last_req_id = s_LastReqId,
        last_leader_msg = s_LastLeaderMsg,
        last_captured_city_popup = s_LastCapturedCityPopup,
        last_popup_type = s_LastPopupType,
    }
    local key = (s_ContextTag == "DIPLO") and "wp0_diplo_hb" or "wp0_ingame_hb"
    local okE, encoded = pcall(CAB_Json.Encode, hb)
    if okE and encoded ~= nil then
        return writeChunked(key, encoded)
    end
    return false
end

-- -----------------------------------------------------------------------------
-- 函数：事件捕获处理器（AILeaderMessage / LeavingLeaderViewMode / Popup）
-- 做什么：记录最新外交弹窗与攻城弹窗快照并立即刷新心跳。
-- -----------------------------------------------------------------------------
function WP0_Probe.OnAILeaderMessage(iPlayer, iDiploUIState, szLeaderMessage, iAnimationAction, iData1)
    s_InLeaderView = true
    local pOther = (Players and iPlayer ~= nil) and Players[iPlayer] or nil
    s_LastLeaderMsg = {
        __is_object = true,
        context = s_ContextTag,
        clock_ms = math.floor((os.clock() or 0) * 1000),
        from_player = iPlayer,
        from_name = (pOther ~= nil and pOther:GetName()) or "Unknown",
        diplo_ui_state = iDiploUIState,
        diplo_ui_state_name = resolveEnumName(DiploUIStateTypes, iDiploUIState),
        message = tostring(szLeaderMessage or ""),
        anim_action = iAnimationAction,
        data1 = iData1,
        scratch_deal = snapshotScratchDeal(),
    }
    WP0_Probe.WriteHeartbeat("AI_LEADER_MSG")
end

function WP0_Probe.OnLeavingLeaderViewMode()
    s_InLeaderView = false
    WP0_Probe.WriteHeartbeat("LEAVING_LEADER")
end

function WP0_Probe.OnPopup(popupInfo)
    if type(popupInfo) ~= "table" then
        return
    end
    s_LastPopupType = resolveEnumName(ButtonPopupTypes, popupInfo.Type)
    if ButtonPopupTypes ~= nil and popupInfo.Type == ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED then
        local activeID = Game.GetActivePlayer()
        local pPlayer = Players[activeID]
        local pCity = (pPlayer ~= nil and popupInfo.Data1 ~= nil) and pPlayer:GetCityByID(popupInfo.Data1) or nil
        s_LastCapturedCityPopup = {
            __is_object = true,
            clock_ms = math.floor((os.clock() or 0) * 1000),
            city_id = popupInfo.Data1,
            city_name = (pCity ~= nil and pCity:GetName()) or "Unknown",
            capture_gold = popupInfo.Data2,
            capture_culture = popupInfo.Data3,
            capture_great_works = popupInfo.Data4,
            liberated_player = popupInfo.Data5,
            can_liberate = (popupInfo.Data5 ~= nil and popupInfo.Data5 ~= -1),
            can_annex = (pPlayer ~= nil and not pPlayer:MayNotAnnex()),
            can_raze = (pPlayer ~= nil and pCity ~= nil and pPlayer:CanRaze(pCity) == true),
            minor_buyout = (popupInfo.Option1 == true),
            is_conquest = (popupInfo.Option2 == true),
        }
        WP0_Probe.WriteHeartbeat("CITY_CAPTURED_POPUP")
    end
end

-- -----------------------------------------------------------------------------
-- 函数：各类实机探针执行处理器（对应 EXP-V2-01 ~ EXP-V2-06）
-- -----------------------------------------------------------------------------
local function handleProbeStatus()
    local activeID = Game.GetActivePlayer()
    local pPlayer = Players[activeID]
    local metCivs = {}
    if pPlayer ~= nil then
        local pTeam = Teams[pPlayer:GetTeam()]
        for i = 0, (GameDefines.MAX_MAJOR_CIVS or 22) - 1 do
            if i ~= activeID and Players[i] ~= nil and Players[i]:IsAlive() then
                local oTeam = Players[i]:GetTeam()
                if pTeam:IsHasMet(oTeam) then
                    table.insert(metCivs, {
                        __is_object = true,
                        player_id = i,
                        name = Players[i]:GetName(),
                        at_war = pTeam:IsAtWar(oTeam),
                        can_change_war_peace = pTeam:CanChangeWarPeace(oTeam),
                    })
                end
            end
        end
    end
    local ourUnits = {}
    local enemyCities = {}
    if pPlayer ~= nil then
        for u in pPlayer:Units() do
            if u ~= nil and not u:IsDead() then
                local row = GameInfo.Units[u:GetUnitType()]
                table.insert(ourUnits, {
                    __is_object = true,
                    unit_id = u:GetID(),
                    unit_type = row and row.Type or tostring(u:GetUnitType()),
                    x = u:GetX(),
                    y = u:GetY(),
                    moves = u:MovesLeft(),
                    hp = (u:GetMaxHitPoints() or 100) - (u:GetDamage() or 0),
                })
            end
        end
        local activeTeam = pPlayer:GetTeam()
        local pTeam = Teams[activeTeam]
        for i = 0, (GameDefines.MAX_PLAYERS or 64) - 1 do
            if i ~= activeID and Players[i] ~= nil and Players[i]:IsAlive() then
                for c in Players[i]:Cities() do
                    if c ~= nil and c:Plot():IsRevealed(activeTeam, false) then
                        table.insert(enemyCities, {
                            __is_object = true,
                            owner_id = i,
                            city_id = c:GetID(),
                            name = c:GetName(),
                            x = c:GetX(),
                            y = c:GetY(),
                            at_war = pTeam:IsAtWar(Players[i]:GetTeam()),
                        })
                    end
                end
            end
        end
    end
    return true, {
        __is_object = true,
        handled_by = s_ContextTag,
        parent_tag = s_ParentTag,
        ticks = s_Ticks,
        turn = Game.GetGameTurn(),
        active_player = activeID,
        gold = (pPlayer ~= nil and pPlayer:GetGold()) or 0,
        faith = (pPlayer ~= nil and pPlayer:GetFaith()) or 0,
        has_pantheon = (pPlayer ~= nil and pPlayer:HasCreatedPantheon() == true),
        pantheon_belief = (pPlayer ~= nil and pPlayer:GetBeliefInPantheon()) or -1,
        is_turn_active = (pPlayer ~= nil and pPlayer:IsTurnActive() == true),
        in_leader_view = s_InLeaderView,
        blocking_type = (pPlayer ~= nil and pPlayer:GetEndTurnBlockingType()) or -1,
        blocking_name = (pPlayer ~= nil and resolveEnumName(EndTurnBlockingTypes, pPlayer:GetEndTurnBlockingType())) or "NONE",
        can_end_turn = (UI and UI.CanEndTurn) and (UI.CanEndTurn() == true) or false,
        met_major_civs = metCivs,
        our_units = ourUnits,
        enemy_cities = enemyCities,
        last_leader_msg = s_LastLeaderMsg,
        scratch_deal_now = snapshotScratchDeal(),
        last_captured_city_popup = s_LastCapturedCityPopup,
        last_popup_type = s_LastPopupType,
    }, nil
end

-- EXP-V2-01：响应领袖外交弹窗并退出领袖界面
local function handleDiploRespond(params)
    local mode = tostring(params.mode or "leave")
    local targetPlayer = tonumber(params.target_player)
    if targetPlayer == nil and s_LastLeaderMsg ~= nil then
        targetPlayer = s_LastLeaderMsg.from_player
    end
    local okExec, errExec = pcall(function()
        if mode == "leave" then
            if targetPlayer ~= nil and Players[targetPlayer] ~= nil then
                pcall(function() Players[targetPlayer]:DoTradeScreenClosed(false) end)
            end
            UI.SetLeaderHeadRootUp(false)
            UI.RequestLeaveLeader()
        elseif mode == "propose" then
            UI.DoProposeDeal()
        elseif mode == "equalize" then
            UI.DoEqualizeDealWithHuman()
        elseif mode == "refuse_demand" then
            Game.DoFromUIDiploEvent(FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_DEMAND_HUMAN_REFUSAL, targetPlayer, 0, 0)
        elseif mode == "refuse_request" then
            local pUs = Players[Game.GetActivePlayer()]
            local val = 0
            local deal = UI.GetScratchDeal()
            if deal ~= nil and pUs ~= nil then
                val = pUs:GetDealMyValue(deal) or 0
            end
            Game.DoFromUIDiploEvent(FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_REQUEST_HUMAN_REFUSAL, targetPlayer, val, 0)
        elseif mode == "diplo_event" then
            local evName = tostring(params.event_name or "")
            local evId = FromUIDiploEventTypes and FromUIDiploEventTypes[evName]
            if evId == nil then
                error("Unknown FromUIDiploEventTypes: " .. evName)
            end
            local d1 = tonumber(params.data1) or 0
            local d2 = tonumber(params.data2) or 0
            Game.DoFromUIDiploEvent(evId, targetPlayer, d1, d2)
        else
            error("Unsupported diplo respond mode: " .. mode)
        end
        if params.also_leave == true then
            UI.SetLeaderHeadRootUp(false)
            UI.RequestLeaveLeader()
        end
    end)
    if not okExec then
        return false, nil, tostring(errExec)
    end
    return true, {
        __is_object = true,
        handled_by = s_ContextTag,
        mode = mode,
        target_player = targetPlayer,
        in_leader_view_after = s_InLeaderView,
        scratch_deal_after = snapshotScratchDeal(),
    }, nil
end

-- EXP-V2-02：攻城占领弹窗处置（吞并 / 傀儡 / 焚城 / 解放）
local function handleCityCaptureResolve(params)
    local activeID = Game.GetActivePlayer()
    local pPlayer = Players[activeID]
    local cityID = tonumber(params.city_id) or (s_LastCapturedCityPopup and s_LastCapturedCityPopup.city_id)
    local decision = string.upper(tostring(params.decision or "PUPPET"))
    if cityID == nil then
        return false, nil, "No city_id provided or captured"
    end
    local pCity = pPlayer and pPlayer:GetCityByID(cityID) or nil
    local okExec, errExec = pcall(function()
        if decision == "ANNEX" then
            Network.SendDoTask(cityID, TaskTypes.TASK_ANNEX_PUPPET, -1, -1, false, false, false, false)
            if pCity ~= nil then
                pCity:ChooseProduction()
            end
        elseif decision == "PUPPET" then
            Network.SendDoTask(cityID, TaskTypes.TASK_CREATE_PUPPET, -1, -1, false, false, false, false)
        elseif decision == "RAZE" then
            Network.SendDoTask(cityID, TaskTypes.TASK_RAZE, -1, -1, false, false, false, false)
        elseif decision == "LIBERATE" then
            local libPlayer = tonumber(params.liberated_player) or (s_LastCapturedCityPopup and s_LastCapturedCityPopup.liberated_player) or -1
            if libPlayer < 0 then
                error("No valid liberated_player")
            end
            Network.SendLiberateMinor(libPlayer, cityID)
        else
            error("Unknown capture decision: " .. decision)
        end
        if params.dismiss_popup == true then
            local okGp, gpCtrl = pcall(function() return ContextPtr:LookUpControl("/InGame/GenericPopup") end)
            if okGp and gpCtrl ~= nil and UIManager ~= nil and UIManager.DequeuePopup ~= nil then
                pcall(function() UIManager:DequeuePopup(gpCtrl) end)
            end
            if Events and Events.SerialEventGameMessagePopupProcessed then
                Events.SerialEventGameMessagePopupProcessed.CallImmediate(ButtonPopupTypes.BUTTONPOPUP_CITY_CAPTURED, 0)
            end
        end
    end)
    if not okExec then
        return false, nil, tostring(errExec)
    end
    return true, {
        __is_object = true,
        handled_by = s_ContextTag,
        city_id = cityID,
        decision = decision,
        dismissed_popup = (params.dismiss_popup == true),
        can_end_turn_now = (UI and UI.CanEndTurn) and (UI.CanEndTurn() == true) or false,
    }, nil
end

-- EXP-V2-03：主动双边外交交易与议和停战探针
local function handleActiveDeal(params)
    local usID = Game.GetActivePlayer()
    local targetID = tonumber(params.target_player)
    if targetID == nil or Players[targetID] == nil then
        return false, nil, "Invalid target_player"
    end
    local mode = tostring(params.mode or "open_borders")
    local action = tostring(params.action or "equalize")
    local openLeader = (params.open_leader == true)
    local okExec, errExec = pcall(function()
        if openLeader then
            UI.SetRepeatActionPlayer(targetID)
            UI.ChangeStartDiploRepeatCount(1)
            Players[targetID]:DoBeginDiploWithHuman()
        end
        if mode == "peace" then
            Game.DoFromUIDiploEvent(FromUIDiploEventTypes.FROM_UI_DIPLO_EVENT_HUMAN_NEGOTIATE_PEACE, targetID, 0, 0)
        else
            Players[targetID]:DoTradeScreenOpened()
            UI.OnHumanOpenedTradeScreen(targetID)
        end
        local deal = UI.GetScratchDeal()
        if deal == nil then
            error("UI.GetScratchDeal() returned nil")
        end
        deal:ClearItems()
        deal:SetFromPlayer(usID)
        deal:SetToPlayer(targetID)
        local dur = (Game and Game.GetDealDuration) and Game.GetDealDuration() or 30
        if mode == "open_borders" then
            deal:AddOpenBorders(usID, dur)
            deal:AddOpenBorders(targetID, dur)
        elseif mode == "embassy" then
            deal:AddAllowEmbassy(usID)
            deal:AddAllowEmbassy(targetID)
        elseif mode == "gold_gift" then
            deal:AddGoldTrade(usID, tonumber(params.gold) or 10)
        elseif mode == "peace" then
            local pLen = (GameDefines and GameDefines.PEACE_TREATY_LENGTH) or 10
            deal:AddPeaceTreaty(usID, pLen)
            deal:AddPeaceTreaty(targetID, pLen)
        end
        if action == "equalize" then
            UI.DoEqualizeDealWithHuman()
        elseif action == "propose" then
            UI.DoProposeDeal()
        end
        if params.close_after == true then
            Players[targetID]:DoTradeScreenClosed(false)
            UI.SetLeaderHeadRootUp(false)
            UI.RequestLeaveLeader()
        end
    end)
    if not okExec then
        return false, nil, tostring(errExec)
    end
    return true, {
        __is_object = true,
        handled_by = s_ContextTag,
        target_player = targetID,
        mode = mode,
        action = action,
        in_leader_view = s_InLeaderView,
        scratch_deal_after = snapshotScratchDeal(),
        last_leader_msg = s_LastLeaderMsg,
    }, nil
end

-- EXP-V2-04：代表性回合硬阻塞解除探针
local function handleBlockingResolve(params)
    local usID = Game.GetActivePlayer()
    local pPlayer = Players[usID]
    local kind = tostring(params.kind or "")
    local beforeBlocking = pPlayer and resolveEnumName(EndTurnBlockingTypes, pPlayer:GetEndTurnBlockingType()) or "NONE"
    local okExec, errExec = pcall(function()
        if kind == "pantheon" or kind == "reformation" then
            local list = (kind == "pantheon") and Game.GetAvailablePantheonBeliefs() or Game.GetAvailableReformationBeliefs()
            local bId = tonumber(params.belief_id) or (list and list[1])
            if bId == nil then error("No available belief") end
            Network.SendFoundPantheon(usID, bId)
        elseif kind == "religion" then
            local rels = Game.GetAvailableReligions and Game.GetAvailableReligions() or {}
            local founders = Game.GetAvailableFounderBeliefs and Game.GetAvailableFounderBeliefs() or {}
            local followers = Game.GetAvailableFollowerBeliefs and Game.GetAvailableFollowerBeliefs() or {}
            local relId = tonumber(params.religion_id) or rels[1]
            local b1 = tonumber(params.founder_belief_id) or founders[1]
            local b2 = tonumber(params.follower_belief_id) or followers[1]
            if relId == nil or b1 == nil or b2 == nil then
                error("No available religion/founder/follower belief")
            end
            local pCap = pPlayer:GetCapitalCity()
            local cx = (pCap ~= nil) and pCap:GetX() or 0
            local cy = (pCap ~= nil) and pCap:GetY() or 0
            -- 按原生 ChooseReligionPopup.lua:620 传参（无拜占庭额外槽时 b3/b4 为 -1）
            Network.SendFoundReligion(usID, relId, "", b1, b2, -1, -1, cx, cy)
        elseif kind == "ideology" then
            local branchId = tonumber(params.branch_id) or GameInfoTypes["POLICY_BRANCH_FREEDOM"]
            Network.SendIdeologyChoice(usID, branchId)
        elseif kind == "free_gp" then
            local uId = tonumber(params.unit_type_id) or GameInfoTypes["UNIT_SCIENTIST"]
            Network.SendGreatPersonChoice(usID, uId)
        elseif kind == "faith_gp" then
            local uId = tonumber(params.unit_type_id) or GameInfoTypes["UNIT_SCIENTIST"]
            Network.SendFaithGreatPersonChoice(usID, uId)
        elseif kind == "maya" then
            local uId = tonumber(params.unit_type_id) or GameInfoTypes["UNIT_SCIENTIST"]
            Network.SendMayaBonusChoice(usID, uId)
        elseif kind == "archaeology" then
            local uIdx = tonumber(params.unit_index) or -1
            local ch = tonumber(params.choice) or 1
            Network.SendArchaeologyChoice(usID, uIdx, ch)
        elseif kind == "steal_tech" then
            local tId = tonumber(params.tech_id)
            local victim = tonumber(params.target_player)
            if tId == nil or victim == nil then error("Need tech_id and target_player") end
            Network.SendResearch(tId, 0, victim, false)
        elseif kind == "league_abstain" then
            local league = Game.GetActiveLeague()
            if league == nil then error("No active league") end
            Network.SendLeagueVoteAbstain(league:GetID(), usID, league:CalculateStartingVotesForMember(usID))
        else
            error("Unsupported blocking kind: " .. kind)
        end
    end)
    if not okExec then
        return false, nil, tostring(errExec)
    end
    return true, {
        __is_object = true,
        handled_by = s_ContextTag,
        kind = kind,
        blocking_before = beforeBlocking,
        blocking_after_immediate = pPlayer and resolveEnumName(EndTurnBlockingTypes, pPlayer:GetEndTurnBlockingType()) or "NONE",
    }, nil
end

-- EXP-V2-05：单位特殊任务与 EnemyUnitPanel 同源精确战损预测
local function handleUnitAndCombat(params)
    local usID = Game.GetActivePlayer()
    local pPlayer = Players[usID]
    local unitID = tonumber(params.unit_id)
    local pUnit = (pPlayer ~= nil and unitID ~= nil) and pPlayer:GetUnitByID(unitID) or nil
    if pUnit == nil then
        return false, nil, "Unit not found: " .. tostring(unitID)
    end
    local action = tostring(params.action or "list_actions")
    if action == "list_actions" then
        UI.SelectUnit(pUnit)
        local available = {}
        for iAction = 0, #GameInfoActions do
            local act = GameInfoActions[iAction]
            if act ~= nil and act.Visible and Game.CanHandleAction(iAction, 0, 1) then
                table.insert(available, {
                    __is_object = true,
                    action_index = iAction,
                    action_type = act.Type,
                    can_now = (Game.CanHandleAction(iAction) == true),
                })
            end
        end
        return true, { __is_object = true, unit_id = unitID, actions = available }, nil
    elseif action == "combat_preview" then
        local tx, ty = tonumber(params.target_x), tonumber(params.target_y)
        local pTo = (tx ~= nil and ty ~= nil) and Map.GetPlot(tx, ty) or nil
        if pTo == nil then return false, nil, "Invalid target plot" end
        local pFrom = pUnit:GetPlot()
        local pCity = pTo:GetPlotCity()
        local pEnemy = nil
        for i = 0, (pTo:GetNumUnits() or 0) - 1 do
            local u = pTo:GetUnit(i)
            if u ~= nil and u:GetOwner() ~= usID and not u:IsDead() then
                pEnemy = u
                break
            end
        end
        local isRanged = (pUnit:GetBaseRangedCombatStrength() or 0) > 0
        local myDmg, theirDmg = 0, 0
        if pCity ~= nil and pCity:GetOwner() ~= usID then
            if isRanged then
                myDmg = pUnit:GetRangeCombatDamage(nil, pCity, false)
                if pUnit:GetDomainType() == DomainTypes.DOMAIN_AIR then
                    theirDmg = pCity:GetAirStrikeDefenseDamage(pUnit, false)
                end
            else
                local myS = pUnit:GetMaxAttackStrength(pFrom, pTo, nil)
                local thS = pCity:GetStrengthValue()
                myDmg = pUnit:GetCombatDamage(myS, thS, pUnit:GetDamage(), false, true, false)
                theirDmg = pUnit:GetCombatDamage(thS, myS, pCity:GetDamage(), false, false, true)
            end
        elseif pEnemy ~= nil then
            if isRanged then
                myDmg = pUnit:GetRangeCombatDamage(pEnemy, nil, false)
                if pUnit:GetDomainType() == DomainTypes.DOMAIN_AIR then
                    theirDmg = pEnemy:GetAirStrikeDefenseDamage(pUnit, false)
                end
            else
                local myS = pUnit:GetMaxAttackStrength(pFrom, pTo, pEnemy)
                local thS = pEnemy:GetMaxDefenseStrength(pTo, pUnit)
                myDmg = pUnit:GetCombatDamage(myS, thS, pUnit:GetDamage(), false, false, false)
                theirDmg = pEnemy:GetCombatDamage(thS, myS, pEnemy:GetDamage(), false, false, false)
            end
        else
            return false, nil, "No enemy unit or city at target"
        end
        return true, {
            __is_object = true,
            unit_id = unitID,
            target_x = tx,
            target_y = ty,
            is_ranged = isRanged,
            predicted_damage_dealt = myDmg,
            predicted_damage_taken = theirDmg,
        }, nil
    elseif action == "handle_action" then
        local actType = tostring(params.action_type or "")
        UI.SelectUnit(pUnit)
        for iAction = 0, #GameInfoActions do
            local act = GameInfoActions[iAction]
            if act ~= nil and act.Type == actType and Game.CanHandleAction(iAction) then
                Game.HandleAction(iAction)
                return true, { __is_object = true, unit_id = unitID, executed_action = actType }, nil
            end
        end
        return false, nil, "Action not executable right now: " .. actType
    elseif action == "push_mission" then
        local mName = tostring(params.mission_type or "")
        local mId = (mName ~= "MOVE_INTO_PLOT") and (MissionTypes and MissionTypes[mName]) or 0
        if mName ~= "MOVE_INTO_PLOT" and mId == nil then return false, nil, "Unknown MissionTypes: " .. mName end
        local d1 = tonumber(params.data1) or 0
        local d2 = tonumber(params.data2) or 0
        if params.declare_war_player ~= nil then
            local targetP = Players[tonumber(params.declare_war_player)]
            if targetP ~= nil then
                local usTeam = Teams[pPlayer:GetTeam()]
                if not usTeam:IsAtWar(targetP:GetTeam()) then
                    usTeam:DeclareWar(targetP:GetTeam())
                end
            end
        end
        UI.SelectUnit(pUnit)
        if mName == "MOVE_INTO_PLOT" then
            if Game ~= nil and Game.SetCombatWarned ~= nil then
                pcall(Game.SetCombatWarned, true)
            end
            local pPlot = Map.GetPlot(d1, d2)
            Game.SelectionListMove(pPlot, false, false, false)
        else
            Game.SelectionListGameNetMessage(GameMessageTypes.GAMEMESSAGE_PUSH_MISSION, mId, d1, d2, 0, false, false)
        end
        return true, { __is_object = true, unit_id = unitID, mission = mName, data1 = d1, data2 = d2 }, nil
    end
    return false, nil, "Unsupported action: " .. action
end

-- EXP-V2-06：大地图已探索地块扫描与序列化毫秒压测
local function handleMapBench(params)
    local usID = Game.GetActivePlayer()
    local activeTeam = Players[usID]:GetTeam()
    local pageSize = tonumber(params.page_size) or 400
    local page = tonumber(params.page) or 1
    local t0 = os.clock()
    local totalPlots = Map.GetNumPlots()
    local revealedTotal = 0
    local startItem = (page - 1) * pageSize + 1
    local endItem = startItem + pageSize - 1
    local tiles = {}
    for idx = 0, totalPlots - 1 do
        local pPlot = Map.GetPlotByIndex(idx)
        if pPlot ~= nil and pPlot:IsRevealed(activeTeam, false) then
            revealedTotal = revealedTotal + 1
            if revealedTotal >= startItem and revealedTotal <= endItem then
                local isVis = pPlot:IsVisible(activeTeam, false) == true
                table.insert(tiles, {
                    __is_object = true,
                    x = pPlot:GetX(),
                    y = pPlot:GetY(),
                    t = pPlot:GetTerrainType(),
                    f = pPlot:GetFeatureType(),
                    h = pPlot:IsHills(),
                    r = pPlot:GetResourceType(activeTeam),
                    o = pPlot:GetOwner(),
                    rt = pPlot:GetRouteType(),
                    vis = isVis,
                    imp = isVis and pPlot:GetImprovementType() or -1,
                })
            end
        end
    end
    local tScan = os.clock()
    local encodedSample = CAB_Json.Encode(tiles)
    local tEnc = os.clock()
    return true, {
        __is_object = true,
        handled_by = s_ContextTag,
        total_map_plots = totalPlots,
        revealed_total = revealedTotal,
        page = page,
        page_size = pageSize,
        returned_tiles = #tiles,
        scan_ms = math.floor((tScan - t0) * 100000) / 100,
        encode_ms = math.floor((tEnc - tScan) * 100000) / 100,
        tiles_json_bytes = #encodedSample,
        tiles = (params.include_tiles == true) and tiles or {},
    }, nil
end

-- -----------------------------------------------------------------------------
-- 函数：WP0_Probe.PollAndDispatch()
-- 做什么：轮询本上下文专属请求槽位并执行对应探针命令。
-- -----------------------------------------------------------------------------
function WP0_Probe.PollAndDispatch()
    local db = openDb()
    if db == nil then
        return
    end
    local prefix = (s_ContextTag == "DIPLO") and "wp0_diplo" or "wp0_ingame"
    local okS, rawS = pcall(db.GetValue, prefix .. "_session_id")
    local ses = (okS and rawS ~= nil) and tostring(rawS) or ""
    if ses ~= "" and ses ~= s_SessionId then
        s_SessionId = ses
        s_LastReqId = 0
    end
    local okR, rawR = pcall(db.GetValue, prefix .. "_req_id")
    local reqId = okR and tonumber(rawR) or 0
    if reqId == nil or reqId <= s_LastReqId then
        return
    end
    s_LastReqId = reqId

    local rawPayload = readChunked(prefix .. "_request")
    local ok, data, errMsg = false, nil, nil
    local reqObj, decErr = CAB_Json.Decode(rawPayload or "")
    if type(reqObj) ~= "table" then
        errMsg = "Decode failed: " .. tostring(decErr)
    else
        local method = tostring(reqObj.method or "")
        local params = type(reqObj.params) == "table" and reqObj.params or {}
        local callOk, rOk, rData, rErr = pcall(function()
            if method == "probe_status" then
                return handleProbeStatus()
            elseif method == "probe_diplo_respond" then
                return handleDiploRespond(params)
            elseif method == "probe_city_capture_resolve" then
                return handleCityCaptureResolve(params)
            elseif method == "probe_active_deal" then
                return handleActiveDeal(params)
            elseif method == "probe_blocking_resolve" then
                return handleBlockingResolve(params)
            elseif method == "probe_unit_and_combat" then
                return handleUnitAndCombat(params)
            elseif method == "probe_map_bench" then
                return handleMapBench(params)
            else
                return false, nil, "Unknown WP0 method: " .. method
            end
        end)
        if callOk then
            ok, data, errMsg = rOk, rData, rErr
        else
            ok, data, errMsg = false, nil, "Unhandled Lua error: " .. tostring(rOk)
        end
    end

    local resp = {
        __is_object = true,
        req_id = reqId,
        ok = (ok == true),
        data = data,
        error = errMsg,
    }
    local okE, encoded = pcall(CAB_Json.Encode, resp)
    if okE and encoded ~= nil then
        writeChunked(prefix .. "_response", encoded)
        pcall(db.SetValue, prefix .. "_resp_id", tostring(reqId))
    end
end

-- -----------------------------------------------------------------------------
-- 函数：WP0_Probe.OnFrameUpdate(deltaTime)
-- 做什么：节流推进探针心跳与 SQLite 轮询。
-- -----------------------------------------------------------------------------
local s_PollAccum = 0
local s_HbAccum = 0

function WP0_Probe.OnFrameUpdate(deltaTime)
    local dt = (type(deltaTime) == "number" and deltaTime > 0 and deltaTime < 1.0) and deltaTime or 0.016
    s_Ticks = s_Ticks + 1
    s_PollAccum = s_PollAccum + dt
    s_HbAccum = s_HbAccum + dt
    if s_PollAccum >= 0.20 then
        s_PollAccum = 0
        WP0_Probe.PollAndDispatch()
    end
    if s_HbAccum >= 0.50 then
        s_HbAccum = 0
        WP0_Probe.WriteHeartbeat("TICK")
    end
end
