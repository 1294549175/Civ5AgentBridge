-- =============================================================================
-- 文件：mod/Lua/CAB_InfoCollector.lua
-- 职责：模块 1 信息收集子模块的唯一对外装配门面（严格只读、零状态缓存）。
--       按自底向上顺序聚合 6 个领域横向子文件，对外导出唯一全局表 CAB_Collector：
--         1. CAB_Collector_Core     —— 纯工具 / H1~H7 / 经济 / 视野 / 揭盲 / 回合阻塞
--         2. CAB_Collector_Tactical —— 全局概览 / 单位上下文与候选动作
--         3. CAB_Collector_City     —— 城市详情与可购买项
--         4. CAB_Collector_Domestic —— 科研 / 社会政策与意识形态 / 单位晋升
--         5. CAB_Collector_Diplo    —— 外交与城邦采集域（WP-D 扩展）
--         6. CAB_Collector_World    —— 商路/间谍/世界议会/文化/统计/Oracle（WP-E/F 扩展）
--
-- 依赖：仅单向依赖 CAB_Config 及同层 6 个 CAB_Collector_* 子文件。
-- 对外契约：
--   * 加载完成后 _G 仅导出唯一全局表 CAB_Collector，临时内部交接表立即销毁；
--   * 100% 向后兼容 V1 既有全部 17 项公开查询/辅助函数，严守战争迷雾 6 红线。
-- =============================================================================

if CAB_Config == nil then
    include("CAB_Config")
end

CAB_Collector = {}

-- -----------------------------------------------------------------------------
-- 函数：loadCollectorSubmodules()
-- 做什么：通过临时内部交接表 __CAB_Collector_Internal 按序装配 6 个领域子文件，
--         并在 pcall 保护下确保无论成功或异常均彻底清理临时全局变量，杜绝 _G 污染。
-- 为什么：Civ5 VFS 的 include() 不返回值且共享全局环境；子文件顶部以 local upvalue
--         捕获内部工具表后，门面即可安全销毁全局引用，对外保持零全局污染。
-- 输入：无。
-- 输出：无（子文件异常时重新抛出错误）。
-- -----------------------------------------------------------------------------
local function loadCollectorSubmodules()
    local submodules = {
        "CAB_Collector_Core",
        "CAB_Collector_Tactical",
        "CAB_Collector_City",
        "CAB_Collector_Domestic",
        "CAB_Collector_Diplo",
        "CAB_Collector_World",
    }
    __CAB_Collector_Internal = {}
    local ok, err = pcall(function()
        for _, modName in ipairs(submodules) do
            include(modName)
        end
    end)
    __CAB_Collector_Internal = nil
    if not ok then
        error(err, 2)
    end
end

loadCollectorSubmodules()
