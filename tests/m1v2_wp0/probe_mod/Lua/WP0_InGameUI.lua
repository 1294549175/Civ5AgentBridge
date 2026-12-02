-- =============================================================================
-- 文件：Lua/WP0_InGameUI.lua
-- 职责：InGameUIAddin 侧探针宿主，挂载主界面帧更新与全局弹窗/外交事件。
-- =============================================================================

if WP0_Probe == nil then
    include("WP0_ProbeCore")
end

local function onUpdate(deltaTime)
    WP0_Probe.OnFrameUpdate(deltaTime)
end

if WP0_Probe.Initialize("INGAME") then
    if Controls and Controls.WP0StatusLabel then
        Controls.WP0StatusLabel:SetText("WP0 InGame: Ready")
    end
    ContextPtr:SetUpdate(onUpdate)
    Events.AILeaderMessage.Add(WP0_Probe.OnAILeaderMessage)
    Events.LeavingLeaderViewMode.Add(WP0_Probe.OnLeavingLeaderViewMode)
    Events.SerialEventGameMessagePopup.Add(WP0_Probe.OnPopup)
end
