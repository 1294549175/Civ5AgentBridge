-- =============================================================================
-- 文件：mod/Lua/CAB_Collector_Diplo.lua
-- 职责：CAB_Collector 外交与城邦采集域骨架（横向拆分域 5/6）。
--       由 WP-0B 预先固化 VFS 装配占位，供 WP-D 直接填充主外交态势、双边可交易项、
--       AI 主动外交弹窗快照与城邦态势/任务查询，零门面与 .modinfo 冲突。
-- 依赖：由门面 CAB_InfoCollector.lua 在 CAB_Collector_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Collector_Internal
if type(Core) ~= "table" or type(CAB_Collector) ~= "table" then
    error("CAB_Collector_Diplo.lua must be loaded via CAB_InfoCollector.lua facade")
end
