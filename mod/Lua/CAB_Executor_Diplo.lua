-- =============================================================================
-- 文件：mod/Lua/CAB_Executor_Diplo.lua
-- 职责：CAB_TaskExecutor 外交与城邦写执行域骨架（横向拆分域 5/6）。
--       由 WP-0B 预先固化 VFS 装配占位，供 WP-D 直接填充双边交易与议和、外交表态、
--       AI 主动外交弹窗应答与城邦全套操作，零门面与 .modinfo 冲突。
-- 依赖：由门面 CAB_TaskExecutor.lua 在 CAB_Executor_Core 之后装配加载。
-- =============================================================================

local Core = __CAB_Executor_Internal
if type(Core) ~= "table" or type(CAB_Executor) ~= "table" then
    error("CAB_Executor_Diplo.lua must be loaded via CAB_TaskExecutor.lua facade")
end
