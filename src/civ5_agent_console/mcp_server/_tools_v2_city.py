"""MCP 工具域注册模块：完整城市治理、攻城占领弹窗与市民/专家微操（`M2V2-WPB`，+7 Tools）。

模块职责：
    向 `MCPServer` 实例注册 `M2V2-WPB` 新增的 7 个清晰具名标准 MCP Tools：
    1. `get_city_production_options`
    2. `get_city_citizens`
    3. `get_pending_city_capture`
    4. `resolve_city_capture`
    5. `manage_city_status`
    6. `manage_city_citizens`
    7. `manage_city_queue_and_buildings`

依赖边界与关联红线（M2-R01 / M2-R06 / 防作弊隔离）：
    - 仅允许依赖 Python 标准库、`mcp`、`civ5_agent_console.schemas` 及同包 `.runtime` / `.errors`；
    - 严禁注册、导入或引用任何后台评判通道；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.mcpserver import MCPServer

from civ5_agent_console.schemas import (
    CityCaptureDecisionLiteral,
    CityCitizenOperationLiteral,
    CityQueueBuildingOperationLiteral,
    CityStatusActionLiteral,
)

from .runtime import Civ5BridgeRuntime

InvokeDtoToolFn = Callable[[str, Awaitable[Any]], Awaitable[Any]]


def register_city_gov_tools(
    server: MCPServer,
    runtime: Civ5BridgeRuntime,
    invoke_dto_tool: InvokeDtoToolFn,
) -> None:
    """向 `MCPServer` 注册 `M2V2-WPB` 城市治理与攻城弹窗 7 个标准 MCP Tools。

    参数：
        server: 目标 `MCPServer` 实例。
        runtime: 双模运行时门面 `Civ5BridgeRuntime`。
        invoke_dto_tool: 来自 `server.py` 的统一 DTO 序列化与错误封装协程。
    """

    @server.tool(name="get_city_production_options")
    async def get_city_production_options(
        city_id: int,
        include_unavailable: bool = True,
    ) -> Any:
        """查询单座己方城市全量可生产建筑（含世界/国家/团队奇观标记）、单位、项目、进程及完整队列。

        参数：
            city_id: 己方城市整数 ID。
            include_unavailable: 是否包含当前前置未满足项及不可建原因（默认 True）。
        """
        return await invoke_dto_tool(
            "get_city_production_options",
            runtime.get_city_production_options(
                city_id=city_id,
                include_unavailable=include_unavailable,
            ),
        )

    @server.tool(name="get_city_citizens")
    async def get_city_citizens(city_id: int) -> Any:
        """查询单座己方城市 3 环己方地块工作/锁定态、建筑专家槽位、伟人进度、聚焦与避涨设置。

        参数：
            city_id: 己方城市整数 ID。
        """
        return await invoke_dto_tool(
            "get_city_citizens",
            runtime.get_city_citizens(city_id=city_id),
        )

    @server.tool(name="get_pending_city_capture")
    async def get_pending_city_capture() -> Any:
        """查询当前是否存在挂起的攻城占领弹窗，返回合法处置选项（ANNEX/PUPPET/RAZE/LIBERATE）与不快乐度预测。"""
        return await invoke_dto_tool(
            "get_pending_city_capture",
            runtime.get_pending_city_capture(),
        )

    @server.tool(name="resolve_city_capture")
    async def resolve_city_capture(
        decision: CityCaptureDecisionLiteral,
        city_id: int | None = None,
        confirm_token: str | None = None,
    ) -> Any:
        """处置攻城占领后的城市归属（吞并/傀儡/焚城/解放），并自动关闭游戏内占领弹窗。

        当 `decision` 为 `RAZE` 或 `LIBERATE` 时，强制触发 `CITY_DESTRUCTIVE` 两步 `confirm_token` 确认。

        参数：
            decision: 处置决策（`ANNEX` / `PUPPET` / `RAZE` / `LIBERATE`）。
            city_id: 可选被攻占城市 ID；缺省时由游戏端自动取当前挂起的攻城弹窗目标城。
            confirm_token: 高危处置二次确认令牌；首次触发时留空以获取预览与令牌。
        """
        return await invoke_dto_tool(
            "resolve_city_capture",
            runtime.resolve_city_capture(
                decision=decision,
                city_id=city_id,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="manage_city_status")
    async def manage_city_status(
        city_id: int,
        action: CityStatusActionLiteral,
        confirm_token: str | None = None,
    ) -> Any:
        """变更既有己方城市状态（傀儡转吞并 `ANNEX_PUPPET`、开始焚城 `START_RAZE`、停止焚城 `STOP_RAZE`）。

        当 `action` 为 `START_RAZE` 或 `ANNEX_PUPPET` 时，强制触发 `CITY_DESTRUCTIVE` 两步 `confirm_token` 确认。

        参数：
            city_id: 己方城市整数 ID。
            action: 状态变更动作（`ANNEX_PUPPET` / `START_RAZE` / `STOP_RAZE`）。
            confirm_token: 高危动作二次确认令牌；首次触发时留空以获取预览与令牌。
        """
        return await invoke_dto_tool(
            "manage_city_status",
            runtime.manage_city_status(
                city_id=city_id,
                action=action,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="manage_city_citizens")
    async def manage_city_citizens(
        city_id: int,
        operation: CityCitizenOperationLiteral,
        plot_index: int | None = None,
        x: int | None = None,
        y: int | None = None,
        building: str | int | None = None,
        focus_type: str | int | None = None,
        avoid_growth: bool | None = None,
        enabled: bool | None = None,
    ) -> Any:
        """执行城市 8 类市民与专家微操（锁/解地块、增/减专家、移除空闲市民、聚焦、避涨、手动专家、重置市民）。

        参数：
            city_id: 己方非受限城市整数 ID。
            operation: 微操类型（`TOGGLE_PLOT` / `ADD_SPECIALIST` / `REMOVE_SPECIALIST` /
                `REMOVE_SLACKER` / `SET_FOCUS` / `SET_AVOID_GROWTH` / `SET_MANUAL_SPECIALISTS` / `RESET_CITIZENS`）。
            plot_index: `TOGGLE_PLOT` 可选城市 3 环地块索引（与 `(x, y)` 二选一）。
            x: `TOGGLE_PLOT` 可选目标地块 X 坐标（需与 `y` 同时提供）。
            y: `TOGGLE_PLOT` 可选目标地块 Y 坐标（需与 `x` 同时提供）。
            building: `ADD_SPECIALIST` / `REMOVE_SPECIALIST` 必填建筑类型名（如 `BUILDING_UNIVERSITY`）或整数 ID。
            focus_type: `SET_FOCUS` 必填聚焦类型（如 `FOOD`、`PRODUCTION`、`CITY_AI_FOCUS_TYPE_SCIENCE` 或整数枚举）。
            avoid_growth: `SET_AVOID_GROWTH` 必填布尔开关。
            enabled: `SET_MANUAL_SPECIALISTS` 必填布尔开关（`True` 表示开启手动专家管理）。
        """
        return await invoke_dto_tool(
            "manage_city_citizens",
            runtime.manage_city_citizens(
                city_id=city_id,
                operation=operation,
                plot_index=plot_index,
                x=x,
                y=y,
                building=building,
                focus_type=focus_type,
                avoid_growth=avoid_growth,
                enabled=enabled,
            ),
        )

    @server.tool(name="manage_city_queue_and_buildings")
    async def manage_city_queue_and_buildings(
        city_id: int,
        operation: CityQueueBuildingOperationLiteral,
        queue_index: int | None = None,
        building: str | int | None = None,
        confirm_token: str | None = None,
    ) -> Any:
        """管理城市生产队列（弹出指定项、交换相邻两项）或出售已建成建筑。

        当 `operation == "SELL_BUILDING"` 时，强制触发 `CITY_DESTRUCTIVE` 两步 `confirm_token` 确认。

        参数：
            city_id: 己方非受限城市整数 ID。
            operation: 操作类型（`POP_QUEUE_ITEM` / `SWAP_QUEUE_ITEM` / `SELL_BUILDING`）。
            queue_index: `POP_QUEUE_ITEM` / `SWAP_QUEUE_ITEM` 必填 0-based 队列索引（`SWAP_QUEUE_ITEM` 交换 `queue_index` 与 `queue_index + 1`）。
            building: `SELL_BUILDING` 必填已建成建筑类型名（如 `BUILDING_GRANARY`）或整数 ID。
            confirm_token: `SELL_BUILDING` 二次确认令牌；首次触发时留空以获取预览与令牌。
        """
        return await invoke_dto_tool(
            "manage_city_queue_and_buildings",
            runtime.manage_city_queue_and_buildings(
                city_id=city_id,
                operation=operation,
                queue_index=queue_index,
                building=building,
                confirm_token=confirm_token,
            ),
        )


__all__: list[str] = ["register_city_gov_tools"]
