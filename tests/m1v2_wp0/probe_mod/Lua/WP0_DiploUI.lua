-- =============================================================================
-- 文件：Lua/WP0_DiploUI.lua
-- 职责：DiplomacyUIAddin 侧探针宿主，挂入 LeaderHeadRoot 并在 AILeaderMessage 时
--       动态 ChangeParent 跟随当前栈顶外交面板（LeaderHeadRoot / DiploTrade /
--       DiscussionDialog），验证 EXP-V2-01 全外交子界面下 SetUpdate 持续存活！
-- =============================================================================

if WP0_Probe == nil then
    include("WP0_ProbeCore")
end

local s_CurrentParentName = "LeaderHeadRoot"

-- 根据 DiploUIState 判断当前处于栈顶的外交面板路径
local function resolveActiveDiploControlPath(iDiploUIState)
    if DiploUIStateTypes == nil then
        return "/LeaderHeadRoot", "LeaderHeadRoot"
    end
    if iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_TRADE
        or iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_TRADE_AI_MAKES_DEMAND
        or iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_TRADE_AI_MAKES_REQUEST
        or iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_TRADE_HUMAN_OFFERS_CONCESSIONS
        or iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER
        or iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_TRADE_AI_ACCEPTS_OFFER
        or iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_TRADE_AI_REJECTS_OFFER
        or iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_HUMAN_DEMAND then
        return "/LeaderHeadRoot/DiploTrade", "DiploTrade"
    elseif iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_DEFAULT_ROOT
        or iDiploUIState == DiploUIStateTypes.DIPLO_UI_STATE_PEACE_MADE_BY_HUMAN then
        return "/LeaderHeadRoot", "LeaderHeadRoot"
    else
        return "/LeaderHeadRoot/DiscussionDialog", "DiscussionDialog"
    end
end

local function attachToTopDiploParent(iDiploUIState)
    local targetPath, tagName = resolveActiveDiploControlPath(iDiploUIState)
    local ok, ctrl = pcall(function() return ContextPtr:LookUpControl(targetPath) end)
    if ok and ctrl ~= nil then
        local okChg = pcall(function() ContextPtr:ChangeParent(ctrl) end)
        if okChg then
            s_CurrentParentName = tagName
            WP0_Probe.SetParentTag(tagName)
            if Controls and Controls.WP0DiploLabel then
                Controls.WP0DiploLabel:SetText("WP0 DiploCtx -> " .. tagName)
            end
            print("[WP0_DiploUI] Reparented to " .. targetPath)
        end
    end
end

local function onDiploLeaderMsg(iPlayer, iDiploUIState, szLeaderMessage, iAnimationAction, iData1)
    attachToTopDiploParent(iDiploUIState)
    WP0_Probe.OnAILeaderMessage(iPlayer, iDiploUIState, szLeaderMessage, iAnimationAction, iData1)
end

local function onDiploLeavingLeader()
    local ok, rootCtrl = pcall(function() return ContextPtr:LookUpControl("/LeaderHeadRoot") end)
    if ok and rootCtrl ~= nil then
        pcall(function() ContextPtr:ChangeParent(rootCtrl) end)
        s_CurrentParentName = "LeaderHeadRoot"
        WP0_Probe.SetParentTag("LeaderHeadRoot")
    end
    WP0_Probe.OnLeavingLeaderViewMode()
end

local function onUpdate(deltaTime)
    WP0_Probe.OnFrameUpdate(deltaTime)
end

if WP0_Probe.Initialize("DIPLO") then
    WP0_Probe.SetParentTag(s_CurrentParentName)
    if Controls and Controls.WP0DiploLabel then
        Controls.WP0DiploLabel:SetText("WP0 DiploCtx: Ready")
    end
    ContextPtr:SetUpdate(onUpdate)
    Events.AILeaderMessage.Add(onDiploLeaderMsg)
    Events.LeavingLeaderViewMode.Add(onDiploLeavingLeader)
end
