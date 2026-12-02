-- =============================================================================
-- 文件：mod/Lua/Civ5AgentBridgeDiploUI.lua
-- 职责：DiplomacyUIAddin 外交伴生壳层（WP-D，严格复刻 EXP-V2-01 实机封板机制）。
--       仅负责：
--         1. 自底向上守卫式按需加载 6 个正式 Lua 模块；
--         2. 以 { contextRole = "DIPLO" } 调用 CAB_Dispatcher.Initialize；
--         3. 在 Events.AILeaderMessage 触发时按 iDiploUIState 动态 ContextPtr:ChangeParent
--            挂载至当前栈顶外交面板（/LeaderHeadRoot/DiploTrade | /LeaderHeadRoot/DiscussionDialog |
--            /LeaderHeadRoot），保持 60Hz 帧循环存活以轮询 SQLite 并响应 AI 外交弹窗；
--         4. 在 Events.LeavingLeaderViewMode 时归位 /LeaderHeadRoot 自动休眠（主地图态 0 开销）。
-- 约束：零全局变量导出、零 _G 索引、严守红线 I-01（所有业务逻辑转发 CAB_Dispatcher）。
-- =============================================================================

if CAB_Config == nil then
    include("CAB_Config")
end
if CAB_Json == nil then
    include("Civ5AgentBridgeJson")
end
if CAB_ExternalIO == nil then
    include("CAB_ExternalIO")
end
if CAB_Collector == nil then
    include("CAB_InfoCollector")
end
if CAB_Executor == nil then
    include("CAB_TaskExecutor")
end
if CAB_Dispatcher == nil then
    include("CAB_Dispatcher")
end

local s_DiploHooksRegistered = false
local s_TradePopupActive = false

-- -----------------------------------------------------------------------------
-- 函数：CAB_UpdateDiploStatusLabel(statusText)
-- 做什么：安全更新外交伴生状态标签文本。
-- 为什么：在控件未就绪或离线测试桩环境下前置判空防止运行时异常。
-- 输入：statusText（任意值）。
-- 输出：nil。
-- -----------------------------------------------------------------------------
local function CAB_UpdateDiploStatusLabel(statusText)
    if Controls ~= nil
        and Controls.DiploBridgeStatusLabel ~= nil
        and type(Controls.DiploBridgeStatusLabel.SetText) == "function"
    then
        Controls.DiploBridgeStatusLabel:SetText(tostring(statusText or ""))
    end
end

-- -----------------------------------------------------------------------------
-- 函数：resolveTopDiploControlPath(iDiploUIState)
-- 做什么：依据 DiploUIStateTypes 解析当前位于视觉栈顶的外交面板控件路径。
-- 为什么：WP-0 EXP-V2-01 实机证实，UIManager:QueuePopup 弹出 DiploTrade 或
--         DiscussionDialog 时会隐藏底层 LeaderHeadRoot，唯有挂载到栈顶面板方可保活。
-- 输入：iDiploUIState（number | nil）。
-- 输出：(controlPath: string, tagName: string)。
-- -----------------------------------------------------------------------------
local function resolveTopDiploControlPath(iDiploUIState)
    if DiploUIStateTypes == nil or iDiploUIState == nil then
        return "/LeaderHeadRoot", "LeaderHeadRoot"
    end
    local D = DiploUIStateTypes
    if iDiploUIState == D.DIPLO_UI_STATE_TRADE
        or iDiploUIState == D.DIPLO_UI_STATE_TRADE_AI_MAKES_DEMAND
        or iDiploUIState == D.DIPLO_UI_STATE_TRADE_AI_MAKES_REQUEST
        or iDiploUIState == D.DIPLO_UI_STATE_TRADE_HUMAN_OFFERS_CONCESSIONS
        or iDiploUIState == D.DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER
        or iDiploUIState == D.DIPLO_UI_STATE_TRADE_AI_ACCEPTS_OFFER
        or iDiploUIState == D.DIPLO_UI_STATE_TRADE_AI_REJECTS_OFFER
        or iDiploUIState == D.DIPLO_UI_STATE_HUMAN_DEMAND
    then
        return "/LeaderHeadRoot/DiploTrade", "DiploTrade"
    elseif iDiploUIState == D.DIPLO_UI_STATE_DEFAULT_ROOT
        or iDiploUIState == D.DIPLO_UI_STATE_PEACE_MADE_BY_HUMAN
    then
        return "/LeaderHeadRoot", "LeaderHeadRoot"
    else
        return "/LeaderHeadRoot/DiscussionDialog", "DiscussionDialog"
    end
end

-- -----------------------------------------------------------------------------
-- 函数：isControlVisible(ctrl) / reparentToControlPath(targetPath, preferVisible)
-- 做什么：安全执行 ContextPtr:LookUpControl 与 ContextPtr:ChangeParent；当
--         preferVisible == true 时，若首选路径面板仍处于隐藏态，则自动按
--         DiploTrade -> DiscussionDialog -> LeaderHeadRoot 顺序回退至首个可见面板。
-- 为什么：实机证实连续触发 DIPLO_UI_STATE_TRADE 与 BLANK_DISCUSSION 时，视觉栈顶仍
--         停留在 DiploTrade 而 DiscussionDialog 为隐藏态，避免误挂隐藏面板导致帧循环停摆。
-- 输入：targetPath（首选控件路径）、preferVisible（可选 boolean）。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function isControlVisible(ctrl)
    if ctrl == nil then
        return false
    end
    local okH, hidden = pcall(function()
        if type(ctrl.IsHidden) == "function" then
            return ctrl:IsHidden()
        end
        return false
    end)
    return okH and (hidden ~= true)
end

local function tryAttachPath(path)
    if ContextPtr == nil then
        return false, nil
    end
    local okLookup, ctrl = pcall(function()
        return ContextPtr:LookUpControl(path)
    end)
    if not okLookup or ctrl == nil then
        return false, nil
    end
    return true, ctrl
end

local function reparentToControlPath(targetPath, preferVisible)
    if ContextPtr == nil then
        return false
    end
    local chosenPath = nil
    local chosenCtrl = nil

    -- Civ5 UIManager:QueuePopup 为 FIFO 队列：若 DiploTrade 已在队头可见，优先挂载/留在 DiploTrade
    if preferVisible == true and targetPath == "/LeaderHeadRoot/DiscussionDialog" then
        local okTr, trCtrl = tryAttachPath("/LeaderHeadRoot/DiploTrade")
        if okTr and trCtrl ~= nil and isControlVisible(trCtrl) then
            chosenPath = "/LeaderHeadRoot/DiploTrade"
            chosenCtrl = trCtrl
        end
    end

    if chosenCtrl == nil then
        local okPref, prefCtrl = tryAttachPath(targetPath)
        if okPref and prefCtrl ~= nil and (preferVisible ~= true or isControlVisible(prefCtrl)) then
            chosenPath = targetPath
            chosenCtrl = prefCtrl
        elseif preferVisible == true then
            local fallbacks = {
                "/LeaderHeadRoot/DiploTrade",
                "/LeaderHeadRoot/DiscussionDialog",
                "/LeaderHeadRoot",
            }
            for _, fbPath in ipairs(fallbacks) do
                local okFb, fbCtrl = tryAttachPath(fbPath)
                if okFb and fbCtrl ~= nil and isControlVisible(fbCtrl) then
                    chosenPath = fbPath
                    chosenCtrl = fbCtrl
                    break
                end
            end
            if chosenCtrl == nil and okPref and prefCtrl ~= nil then
                chosenPath = targetPath
                chosenCtrl = prefCtrl
            end
        end
    end

    if chosenCtrl == nil then
        return false
    end
    local okChg = pcall(function()
        ContextPtr:ChangeParent(chosenCtrl)
    end)
    if okChg and print ~= nil and type(CAB_Config) == "table" and CAB_Config.ENABLE_DEBUG_LOG == true then
        print("[Civ5AgentBridgeDiploUI] Reparented to " .. tostring(chosenPath))
    end
    return okChg == true
end

-- -----------------------------------------------------------------------------
-- 函数：onDiploLeaderMessage / onDiploLeavingLeader / onDiploUpdate
-- 做什么：先完成动态可见栈顶挂载/归位，再将事件与帧循环薄转发给 CAB_Dispatcher。
-- 为什么：遵循 EXP-V2-01 实机定论，确保外交界面 60Hz 保活与退出零开销。
-- -----------------------------------------------------------------------------
local function onDiploLeaderMessage(iPlayer, iDiploUIState, szLeaderMessage, iAnimationAction, iData1)
    local targetPath, tagName = resolveTopDiploControlPath(iDiploUIState)
    if tagName == "DiploTrade" then
        s_TradePopupActive = true
        reparentToControlPath("/LeaderHeadRoot/DiploTrade", false)
    elseif s_TradePopupActive == true and tagName == "DiscussionDialog" then
        -- Civ5 UIManager:QueuePopup 为 FIFO 队列：交易态激活期间保持留在队头 DiploTrade 绝不挪去队尾
        reparentToControlPath("/LeaderHeadRoot/DiploTrade", false)
    else
        reparentToControlPath(targetPath, true)
    end
    if type(CAB_Dispatcher) == "table" and type(CAB_Dispatcher.OnAILeaderMessage) == "function" then
        CAB_Dispatcher.OnAILeaderMessage(iPlayer, iDiploUIState, szLeaderMessage, iAnimationAction, iData1)
    end
end

local function onDiploLeavingLeader()
    s_TradePopupActive = false
    reparentToControlPath("/LeaderHeadRoot", false)
    if type(CAB_Dispatcher) == "table" and type(CAB_Dispatcher.OnLeavingLeaderViewMode) == "function" then
        CAB_Dispatcher.OnLeavingLeaderViewMode()
    end
end

local function onDiploUpdate(deltaTime)
    if type(CAB_Dispatcher) == "table" and type(CAB_Dispatcher.OnFrameUpdate) == "function" then
        CAB_Dispatcher.OnFrameUpdate(deltaTime)
    end
end

-- -----------------------------------------------------------------------------
-- 函数：CAB_DiploBootstrap()
-- 做什么：初始化 DiplomacyUIAddin 伴生上下文并一次性挂载外交事件与帧循环。
-- 为什么：防重入且在初始化失败时不挂帧循环。
-- 输入：无。
-- 输出：boolean。
-- -----------------------------------------------------------------------------
local function CAB_DiploBootstrap()
    if s_DiploHooksRegistered then
        return true
    end
    if type(CAB_Dispatcher) ~= "table"
        or type(CAB_Dispatcher.Initialize) ~= "function"
        or type(CAB_Dispatcher.OnFrameUpdate) ~= "function"
    then
        CAB_UpdateDiploStatusLabel("Agent Diplo: Init Failed")
        return false
    end

    local okCall, okInit = pcall(CAB_Dispatcher.Initialize, CAB_UpdateDiploStatusLabel, { contextRole = "DIPLO" })
    if not okCall or okInit ~= true then
        CAB_UpdateDiploStatusLabel("Agent Diplo: Init Failed")
        if print ~= nil then
            print("[Civ5AgentBridge][ERROR] Civ5AgentBridgeDiploUI bootstrap failed: " .. tostring(okInit))
        end
        return false
    end

    if Events ~= nil
        and (type(Events.AILeaderMessage) == "table" or type(Events.AILeaderMessage) == "userdata")
        and type(Events.AILeaderMessage.Add) == "function"
    then
        Events.AILeaderMessage.Add(onDiploLeaderMessage)
    end

    if Events ~= nil
        and (type(Events.LeavingLeaderViewMode) == "table" or type(Events.LeavingLeaderViewMode) == "userdata")
        and type(Events.LeavingLeaderViewMode.Add) == "function"
    then
        Events.LeavingLeaderViewMode.Add(onDiploLeavingLeader)
    end

    if ContextPtr ~= nil and type(ContextPtr.SetUpdate) == "function" then
        ContextPtr:SetUpdate(onDiploUpdate)
    end

    s_DiploHooksRegistered = true
    if print ~= nil then
        print("[Civ5AgentBridge] Civ5AgentBridgeDiploUI initialized (DiplomacyUIAddin companion active).")
    end
    return true
end

CAB_DiploBootstrap()
