-- =============================================================================
-- 文件：mod/Lua/CAB_Collector_World.lua
-- 职责：CAB_Collector BNW 世界特色系统与后台评判采集域骨架（横向拆分域 6/6）。
--       由 WP-0B 预先固化 VFS 装配占位，供 WP-E（商路/间谍/世界议会/文化巨作/
--       统计与胜利）及 WP-F（独立隔离 Oracle 评判通道）直接填充，零门面冲突。
-- 依赖：由门面 CAB_InfoCollector.lua 在 CAB_Collector_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Collector_Internal
if type(Core) ~= "table" or type(CAB_Collector) ~= "table" then
    error("CAB_Collector_World.lua must be loaded via CAB_InfoCollector.lua facade")
end
