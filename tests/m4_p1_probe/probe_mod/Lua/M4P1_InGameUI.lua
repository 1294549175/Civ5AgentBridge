-- =============================================================================
-- 文件：Lua/M4P1_InGameUI.lua
-- 职责：InGameUIAddin 侧探针宿主，挂载主界面帧更新与 Events.UIPathFinderUpdate
--       原版 UI 寻路推送监听器。
-- 为什么：在不干扰原版 UI 正常绘制的前提下，实时捕获引擎向 PathHelpManager 推送的
--         逐格路径与回合数序列，用于与纯 Lua API 返回值逐项对照。
-- =============================================================================

if M4P1_Probe == nil then
    include("M4P1_ProbeCore")
end

-- -----------------------------------------------------------------------------
-- 函数：onUpdate(deltaTime)
-- 做什么：每帧驱动探针心跳更新与 SQLite RPC 轮询。
-- 为什么：确保外部 Python 驱动客户端可在任意时刻向游戏发起探针查询。
-- -----------------------------------------------------------------------------
local function onUpdate(deltaTime)
    M4P1_Probe.OnFrameUpdate(deltaTime)
end

if M4P1_Probe.Initialize() then
    if Controls and Controls.M4P1StatusLabel then
        Controls.M4P1StatusLabel:SetText("M4-P1 Path Probe: Ready")
    end
    ContextPtr:SetUpdate(onUpdate)
    if Events and Events.UIPathFinderUpdate then
        Events.UIPathFinderUpdate.Add(M4P1_Probe.OnUIPathFinderUpdate)
    end
end
