# M4-P1 会话 1：BNW 原生寻路探针实机证据报告

> [!IMPORTANT]
> 本报告基于《文明 5：美丽新世界（BNW v1.0.3.279）》原版 DLL 与独立隔离探针 Mod（`Civ5M4P1Probe`，数据库 `ModUserData/Civ5M4P1Probe-1.db`）的实机验证数据，正式 `Civ5AgentBridge/mod/` 全程零修改。全部原始 JSON 证据归档于 `Civ5AgentBridge/tests/m4_p1_probe/results/`。

---

## 一、实机测试环境与存档基线

| 项目 | 实测值 |
| :--- | :--- |
| 游戏版本 | Sid Meier's Civilization V: BNW `v1.0.3.279` (DX11) |
| 启用 Mod | `Civ5 M4-P1 Path Probe (v1)` + `Ingame Editor (v 39)` |
| 测试存档 | `IGE2.Civ5Save`（Turn 2，活动玩家 `0`，活动队伍 `0`） |
| 地图参数 | `40 × 24`，`IsWrapX = true`，`IsWrapY = false`，`MOVE_DENOMINATOR = 60` |
| 探针 RPC 延迟 | `60 ms ~ 110 ms`（`Logs/Lua.log` 中探针 `Runtime Error = 0`） |
| 原始数据归档 | `results/api_surface_20261207_162209.json`<br>`results/probe_path_u114693_20261207_163544.json`<br>`results/ui_path_log_round2.json`<br>`results/probe_path_u114693_20261207_171010.json`<br>`results/probe_path_u114693_20261207_171028.json`<br>`results/probe_cache_20261207_171028.json` |

---

## 二、核心寻路 API 实机签名、返回值与稳定性结论

| 线索 API | 挂载对象与存在性（反射实测） | 实测调用方式与返回值 | 副作用 / 稳定性结论 | 能否用于生产 `preview_unit_path` |
| :--- | :--- | :--- | :--- | :---: |
| **`GeneratePath`** | `Unit.GeneratePath` = `function` | `pUnit:GeneratePath(pPlot, 0)` 与 `pUnit:GeneratePath(x, y, 0)` **均直接抛出 Lua 错误 `"NYI"`（Not Yet Implemented）** | `pcall` 可安全捕获，零选区/命令/UI 副作用，**不会更新** `GetPathEndTurnPlot()` | **不可用（引擎未实现）** |
| **`GetPathEndTurnPlot`** | `Unit.GetPathEndTurnPlot` = `function` | 无参调用返回 `Plot` userdata（坐标 `x, y`） | 安全、零副作用；但**仅返回该单位上次 UI 悬停或引擎任务残留的陈旧缓存格**，无法针对任意目标坐标刷新 | **不可用（陈旧缓存，不可指定目标）** |
| **`MovementCost`** | `Unit.MovementCost` = `nil`<br>`Plot.MovementCost` = `function` | 调用 `pPlot:MovementCost(pUnit, pFromPlot, ...)` 触发原版 DLL 底层 C++ 崩溃 | **高危：原生 C++ CTD 闪退**（绕过 Lua `pcall`，无 `Lua.log` 报错；原版 BNW DLL `BasicLuaMethod` 指针绑定缺陷） | **严禁调用（必崩）** |
| **`Events.UIPathFinderUpdate`** | `Events.UIPathFinderUpdate` = `table`（有效事件） | 仅在玩家选中单位并在 UI 预览移动（右键按住 / `M` 键悬停 / `UI.SendPathfinderUpdate()`）时推送 `[{x, y, turn}, ...]` | 强依赖实时 UI 选中态与鼠标悬停格，无法无头针对任意 `(unit_id, targets[])` 批量查询；且实测对黑雾目标也会绕行并推算路线（存在视野越权风险） | **不可作为后台查询入口**（仅作人工/UI 黄金对照基线） |
| **辅助安全能力 API** | `Unit`: `CanMoveOrAttackInto`, `CanEmbarkOnto`, `CanDisembarkOnto`, `FlatMovementCost`, `IgnoreTerrainCost`, `GetMoves`, `MaxMoves`, `GetActivityType`<br>`Plot`: `IsRevealed`, `IsVisible`, `GetRevealedOwner`, `GetRevealedRouteType`, `IsRoutePillaged`, `IsRoughGround`, `IsHills`, `IsMountain`, `IsWater`, `IsImpassable`, `IsWOfRiver`/`IsNWOfRiver`/`IsNEOfRiver`, `IsRiverCrossingToPlot` | 全部存在且可安全只读调用（已在 M1 与本轮探针实测验证） | 零副作用、零闪退 | **可用**：供会话 2 在只读 IPC 中补采单位移动能力与已探明地块已知字段，喂给会话 3 Python 规划器 |

> [!NOTE]
> `Unit` 对象上以下猜测方法经反射实测均为 `nil`：`MovementCost`、`GetLastPath`、`GetPathFirstPlot`、`GetPathLastPlot`、`TurnsToReachTarget`、`GetLengthMissionQueue`、`CanMoveInto`、`IsRoughTerrainEndsTurn`。

---

## 三、选区、寻路缓存与已有命令副作用核验表

基于 `results/probe_cache_20261207_171028.json`（当前 UI 选中单位为 `98314 UNIT_ARTIST`，交错查询 4 个单位，含未选中且处于警戒/驻扎态 `activity_type=4` 的 `16385 UNIT_WARRIOR`）：

| 参与单位 | 查询前选中态 | 查询前 `activity_type` | 查询前 `GetPathEndTurnPlot` | 交错调 `GeneratePath` 后返回值 | 回查 `GetPathEndTurnPlot` | 选区 / 命令 / `ui_path_seq` 是否变化 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `114693` (`UNIT_SETTLER`, `(31,12)`) | 未选中 | `0` | `(32, 12)` | `ok=false, error="NYI"` | `(32, 12)`（不变） | 否（全无变化） |
| `16385` (`UNIT_WARRIOR`, `(28,13)`) | 未选中 | `4`（已有命令） | `(28, 12)` | `ok=false, error="NYI"` | `(28, 12)`（不变） | 否（`activity_type` 保持 `4`） |
| `98314` (`UNIT_ARTIST`, `(29,12)`, `0/2` 移动力) | **当前选中** | `0` | `(29, 12)` | `ok=false, error="NYI"` | `(29, 12)`（不变） | 否（仍为选中单位） |
| `65542` (`UNIT_SCIENTIST`, `(27,12)`) | 未选中 | `0` | `(28, 10)` | `ok=false, error="NYI"` | `(28, 10)`（不变） | 否（全无变化） |

**缓存结论**：`GetPathEndTurnPlot()` 为**按单位独立保存的陈旧缓存**，不会跨单位串扰，但因 `GeneratePath` 为 `NYI`，纯 Lua 无法将其刷新至新目标坐标。

---

## 四、同存档、同单位、同目标对照原版 UI 实机证据表

以下数据均采自 `IGE2.Civ5Save` Turn 2，将原版 UI 捕获的 `Events.UIPathFinderUpdate`（`results/ui_path_log_round2.json` + 实机截图）与纯 Lua `GeneratePath`/`GetPathEndTurnPlot` 逐项对照：

| 场景类型 | 测试单位（起点 / 移动力） | 目标格（地形/占位） | 原版 UI 捕获路线、首步、首回合终点与 ETA | 纯 Lua `GeneratePath` + `GetPathEndTurnPlot` 实测 | 对照与口径校准结论 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **原地（同格）** | `114693` 开拓者 `(31,12)` `2/2` | `(31,12)` 丛林 | `#58`: `[(31,12)@T1]`，UI 标记 `T=1`，无 `next_step` | `GeneratePath="NYI"`；`EndTurn=(32,12)`（残留错值） | 契约约定已在目标格 `estimated_turns=0`、`next_step=null` |
| **相邻丛林（耗尽本回合移动力）** | `114693` 开拓者 `(31,12)` `2/2` | `(30,12)` / `(32,12)` 丛林 | `#25`/`#73`: `(31,12)@T1 -> (32,12)@T1`；`next=(32,12)`，`t1_end=(32,12)`，`ETA=1` | `GeneratePath="NYI"`；`(30,12)` 查询时 `EndTurn` 仍残留 `(32,12)` | 丛林消耗 2 移动点，1 回合到达并耗尽移动力 |
| **跨 2 回合丛林** | `114693` 开拓者 `(31,12)` `2/2` | `(32,13)` / `(33,12)` | `#54`: `(31,12)@T1 -> (32,12)@T1 -> (32,13)@T2`；`t1_end=(32,12)`，`ETA=2` | `GeneratePath="NYI"`；无航点与 ETA | 回合切换口径：首步入丛林结束 T1，次步在 T2 到达 |
| **跨多回合（含首都道路）** | `114693` 开拓者 `(31,12)` `2/2` | `(27,13)` 北京（`ROUTE_ROAD`） | 截图 `#36`: 穿越丛林抵达北京，`ETA=5` | `GeneratePath="NYI"`；`EndTurn=(32,12)`（反方向残留值） | 原生纯 Lua 完全无法规划跨回合路线 |
| **友军平民占位** | `114693` 开拓者 `(31,12)` `2/2` | `(28,12)` 大音乐家占位 | 截图 `#41`: UI 显示红圈禁止停留，不触发新 `UIPathFinderUpdate` | `GeneratePath="NYI"` | 当 `ignore_friendly_blocking=False` 时终点被同层友军占位不可停留；`=True` 时由 Python 规划器按可让路理想路线评估 |
| **敌方营地占位** | `114693` 开拓者 `(31,12)` `2/2` | `(33,11)` 蛮族营地 | 截图 `#56`: UI 显示红圈禁止平民进入，不触发新路径 | `GeneratePath="NYI"` | 可见敌军/蛮族营地对平民不可进入，Python 规划器须按敌对占位绕行或判不可达 |
| **0 移动力单位（移动力不足）** | `98314` 大艺术家 `(29,12)` `0/2` | `(28,12)` / `(27,13)` 北京 | `#77`: `(29,12)@T1 -> (28,12)@T2` (`ETA=2`)<br>`#78`: `(29,12)@T1 -> (28,12)@T2 -> (27,13)@T3` (`t1_end=(29,12)`, `ETA=3`) | `GeneratePath="NYI"`；`EndTurn=(29,12)` | **关键校准**：`moves_left == 0` 时本回合（T1）停在起点 `turn1_end=origin`，下回合（T2）才迈出首步，相邻格 `ETA=2` |
| **黑雾目标与视野防泄露** | `114693` 开拓者 `(31,12)` `2/2` | `(34,13)` / `(38,12)`（未探索黑雾） | `#63`: `(31,12)->(34,13)` 绕行 9 回合（`30,13 -> ... -> 34,13`）<br>`#67`: `(31,12)->(38,12)`（实为 `TERRAIN_OCEAN`）仍推算 `ETA=7` 直线路径 | `GeneratePath="NYI"` | **迷雾红线实证**：原版 UI 寻路会对黑雾目标生成路线并隐式绕行，绝不可用于迷雾安全推演；生产实现中黑雾目标必须返回 `reachability=UNKNOWN` 且黑雾格禁止进入规划图 |

---

## 五、各字段原生启用条件与 Python 回退结论（交接会话 2 / 会话 3）

由于原版 BNW v1.0.3.279 中 `Unit:GeneratePath` 未实现（`NYI`）、`Plot:MovementCost` 原生闪退（CTD）、`Unit:GetPathEndTurnPlot` 为陈旧缓存且不可指定目标、`Events.UIPathFinderUpdate` 强依赖 UI 选区与鼠标悬停且存在黑雾绕行风险，**五个路径输出字段的工程选型正式锁定如下**：

| 输出字段 | 可启用原生（`NATIVE`）的场景 | 必须回退至 Python（`PYTHON_ESTIMATE`）或 `UNKNOWN` 的条件 | 备注（给会话 2 & 会话 3） |
| :--- | :--- | :--- | :--- |
| **`reachability`** | **仅限**：(1) 原地同格（`REACHABLE`）；(2) 黑雾目标（由 M1 可见性直接判 `UNKNOWN`）；(3) 距离为 1 的已探明相邻格且 `ignore_friendly_blocking=False` 时，可结合 M1 原生 `CanMoveOrAttackInto` / 合法 `MOVE_STEP` 做交叉核验（可选） | **全部常规与跨格查询**（以及 `ignore_friendly_blocking=True` 场景）统一由 Python 玩家视野规划器判定（`PYTHON_ESTIMATE`）；黑雾目标或仅可能经黑雾连通的目标返回 `UNKNOWN` | 严禁调用 `GeneratePath` 或 `Plot:MovementCost` |
| **`next_step`** | 原地同格时固定 `null`；其余场景无可靠原生多回合首步 | **全部非原地可达目标**由 Python 规划器输出（`PYTHON_ESTIMATE`），并与起点严格相邻 | Tier 3 实际落步仍以最新合法 `MOVE_STEP` 候选为准 |
| **`turn1_end`** | 原地同格为起点；`moves_left == 0` 时确定为起点（本回合无法移动） | **全部有剩余移动力的非原地目标**由 Python 规划器按剩余移动力状态搜索输出（`PYTHON_ESTIMATE`） | 严禁读取 `GetPathEndTurnPlot()`，防止返回残留陈旧缓存 |
| **`estimated_turns`** | 原地同格固定为 `0` | **全部非原地可达目标**由 Python 规划器计算（`PYTHON_ESTIMATE`），采用经 `#77`/`#78` 校准的口径：本回合可到为 `1`，`moves_left == 0` 时次步从 T2 起算 | 不可达或未知目标返回 `null` |
| **`waypoints`** | 原地同格为空或仅起点（按 DTO 约定）；无无头原生航点 API | **全部非原地可达目标**由 Python 规划器输出完整有序航点列表 `[{x, y, turn}, ...]`（`PYTHON_ESTIMATE`）；不可达/未知返回 `[]` | 起点与每步相邻性由规划器与一致性合并器双重保证 |

### 会话 2（M1 只读 IPC `CAB_Collector.PreviewUnitPath`）直接承接建议
1. **绝对禁止**在 `CAB_Collector_Tactical.lua` 中调用 `Plot:MovementCost`（必崩）或依赖 `Unit:GeneratePath`（`NYI`）/ `Unit:GetPathEndTurnPlot`（陈旧缓存）。
2. `CAB_Collector.PreviewUnitPath(params)` 的真实高价值职责是：
   - 校验活动玩家、活动回合、单位存活归属、`targets`（1~16 项）合法性；
   - 采集该单位的**权威移动能力元数据**（`moves_left`、`max_moves`、`move_denominator`、`domain`、`is_embarked`、`can_embark`、`flat_movement_cost`、`ignore_terrain_cost`、晋升/特殊通行能力及可见邻格原生 `CanMoveOrAttackInto` 合法性信号）；
   - 采集各目标格的**玩家可见性**（`VISIBLE` / `REVEALED_FOG` / `UNEXPLORED`），对黑雾目标直接标记 `reachability="UNKNOWN"`、原地目标标记 `REACHABLE` + `estimated_turns=0`，其余多回合路径字段按契约留空交由 M2 `path_planner.py` 基于 M2 已探索地图分页 + 上述单位能力元数据完成确定性玩家视野搜索，并逐字段标注 `PYTHON_ESTIMATE` / `UNKNOWN`。
3. 验证结束后可运行 `Civ5AgentBridge/tests/m4_p1_probe/deploy_probe.ps1 -Clean -ClearCache` 一键移除 `MODS/Civ5M4P1Probe` 联接，保持游戏目录干净。
