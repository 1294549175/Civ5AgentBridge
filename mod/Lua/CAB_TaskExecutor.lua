-- =============================================================================
-- 文件：mod/Lua/CAB_TaskExecutor.lua
-- 职责：模块 1 任务执行子模块的唯一对外装配门面（严格原生 BNW v1.0.3.279 基线）。
--       按自底向上顺序聚合 6 个领域横向子文件，对外导出唯一全局表 CAB_Executor：
--         1. CAB_Executor_Core     —— 写门控 / 选区恢复 / 宣战护栏 / 结算注册表 / Initialize / EndTurn
--         2. CAB_Executor_Unit     —— 单位战术动作（含 AdvisorModal 加固）与晋升
--         3. CAB_Executor_City     —— 城防炮击 / 买建筑单位 / 设产 / 买地
--         4. CAB_Executor_Domestic —— 科研 / 政策与意识形态信条（含 1 级信条槽位守卫）
--         5. CAB_Executor_Diplo    —— 外交交易、AI 弹窗应答与城邦执行域（WP-D 扩展）
--         6. CAB_Executor_World    —— 商路 / 间谍 / 世界议会 / 巨作执行域（WP-E 扩展）
--
-- 依赖：仅单向依赖 CAB_Config、CAB_InfoCollector 及同层 6 个 CAB_Executor_* 子文件。
-- 对外契约：
--   * 加载完成后 _G 仅导出唯一全局表 CAB_Executor，临时内部交接表立即销毁；
--   * 100% 向后兼容 V1 既有全部 12 项公开执行与结算接口。
-- =============================================================================

if CAB_Config == nil then
    include("CAB_Config")
end
if CAB_Collector == nil then
    include("CAB_InfoCollector")
end

CAB_Executor = {}

-- -----------------------------------------------------------------------------
-- 函数：loadExecutorSubmodules()
-- 做什么：通过临时内部交接表 __CAB_Executor_Internal 按序装配 6 个领域子文件，
--         并在 pcall 保护下确保无论成功或异常均彻底清理临时全局变量，杜绝 _G 污染。
-- 为什么：Civ5 VFS 的 include() 不返回值且共享全局环境；子文件顶部以 local upvalue
--         捕获核心句柄与注册表函数后，门面即可安全销毁全局引用，对外保持零全局污染。
-- 输入：无。
-- 输出：无（子文件异常时重新抛出错误）。
-- -----------------------------------------------------------------------------
local function loadExecutorSubmodules()
    local submodules = {
        "CAB_Executor_Core",
        "CAB_Executor_Unit",
        "CAB_Executor_City",
        "CAB_Executor_Domestic",
        "CAB_Executor_Diplo",
        "CAB_Executor_World",
    }
    __CAB_Executor_Internal = {}
    local ok, err = pcall(function()
        for _, modName in ipairs(submodules) do
            include(modName)
        end
    end)
    __CAB_Executor_Internal = nil
    if not ok then
        error(err, 2)
    end
end

loadExecutorSubmodules()
