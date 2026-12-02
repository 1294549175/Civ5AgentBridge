-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_World.lua
-- 职责：CAB_TaskExecutor BNW 世界特色系统写执行域骨架（横向拆分域 6/6）。
--       由 WP-0B 预先固化 VFS 装配占位，供 WP-E 直接填充商路建立与改母城、间谍调动/
--       政变/偷科技、世界议会提案投票与巨作重排交换，零门面与 .modinfo 冲突。
-- 依赖：由门面 CAB_TaskExecutor.lua 在 CAB_Executor_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_World.lua must be loaded via CAB_TaskExecutor.lua facade")
end
