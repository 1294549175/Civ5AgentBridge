"""MCP 工具域注册模块：全图探索、元数据、通知/科技树与全量单位任务（`M2V2-WPA`，+5 Tools）。

模块职责：
    向 `MCPServer` 实例注册 `M2V2-WPA` 新增的 5 个清晰具名标准 MCP Tools：
    1. `get_game_metadata`
    2. `get_explored_map`
    3. `get_notifications`
    4. `get_tech_tree`
    5. `execute_unit_mission`

依赖边界与关联红线（M2-R01 / M2-R06 / 防作弊隔离）：
    - 仅允许依赖 Python 标准库、`mcp`、`civ5_agent_console.schemas` 及同包 `.runtime` / `.errors`；
    - 严禁注册、导入或引用任何 Oracle 后台评判通道；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from pydantic import WithJsonSchema

from civ5_agent_console.schemas import UnitMissionCategoryLiteral

from .runtime import Civ5BridgeRuntime

InvokeDtoToolFn = Callable[[str, Awaitable[Any]], Awaitable[Any]]


def register_world_unit_tools(
    server: MCPServer,
    runtime: Civ5BridgeRuntime,
    invoke_dto_tool: InvokeDtoToolFn,
) -> None:
    """向 `MCPServer` 注册 `M2V2-WPA` 全图探索与全量单位任务 5 个标准 MCP Tools。

    参数：
        server: 目标 `MCPServer` 实例。
        runtime: 双模运行时门面 `Civ5BridgeRuntime`。
        invoke_dto_tool: 来自 `server.py` 的统一 DTO 序列化与错误封装协程。
    """

    @server.tool(name="get_game_metadata")
    async def get_game_metadata() -> Any:
        """获取当前对局静态与半静态元数据（速度、难度、时代、地图尺寸/卷绕、启用胜利、文明特性与黄金时代进度）。"""
        return await invoke_dto_tool("get_game_metadata", runtime.get_game_metadata())

    @server.tool(name="get_explored_map")
    async def get_explored_map(
        page: int = 1,
        page_size: int = 200,
        x1: int | None = None,
        y1: int | None = None,
        x2: int | None = None,
        y2: int | None = None,
        only_visible: bool = False,
    ) -> Any:
        """分页或按矩形窗口无状态查询已探索地图地块（严守战争迷雾，实现等价于人类玩家的无状态感知）。

        视野分层语义（无需调用方维护跨回合缓存）：
            1. 未探索黑雾格绝不返回；已探索格通过 `visibility` 区分 `VISIBLE`（有视野）与 `REVEALED_FOG`（迷雾无视野）；
            2. `VISIBLE` 与 `REVEALED_FOG` 均无状态直出地形、规范河流边位 `river_edges`（`["E","SE","SW"]`）、
               湖泊 `is_lake`、已揭盲归属 `owner_id`、科技过滤资源、已揭盲改良 `improvement` 与道路 `route_type`、
               掠夺态、古代遗迹及城市摘要 `city`；
            3. 仅 `VISIBLE` 格返回实时兵力与工人单位（`friendly_unit_id`、`enemy_unit` 及完整叠栈 `friendly_units`、`enemy_units`）。

        参数：
            page: 页码（从 1 开始，默认 1）。
            page_size: 每页返回地块数（默认 200，上限受服务端配置钳制，默认最大 400）。
            x1: 可选矩形窗口起点 X 坐标（x1/y1/x2/y2 须同时提供或同时省略）。
            y1: 可选矩形窗口起点 Y 坐标。
            x2: 可选矩形窗口终点 X 坐标。
            y2: 可选矩形窗口终点 Y 坐标。
            only_visible: 是否仅返回当前实时可见（VISIBLE）地块（默认 False，包含已探索迷雾格）。
        """
        return await invoke_dto_tool(
            "get_explored_map",
            runtime.get_explored_map(
                page=page,
                page_size=page_size,
                x1=x1,
                y1=y1,
                x2=x2,
                y2=y2,
                only_visible=only_visible,
            ),
        )

    @server.tool(name="get_notifications")
    async def get_notifications() -> Any:
        """获取本回合游戏右侧全部事件通知流（蛮族营地、奇观建成、伟人诞生、敌军告警等）。"""
        return await invoke_dto_tool("get_notifications", runtime.get_notifications())

    @server.tool(name="get_tech_tree")
    async def get_tech_tree() -> Any:
        """获取完整科技树 DAG 节点、研究进度、前置依赖边及解锁建筑/单位/改良/资源摘要。"""
        return await invoke_dto_tool("get_tech_tree", runtime.get_tech_tree())

    @server.tool(name="execute_unit_mission")
    async def execute_unit_mission(
        unit_id: int,
        mission_category: UnitMissionCategoryLiteral,
        target_x: int | None = None,
        target_y: int | None = None,
        build_type: str | None = None,
        allow_declare_war: bool = False,
        settle_delay_sec: float | None = None,
        confirm_token: str | None = None,
    ) -> Any:
        """执行全量 31 类扩展单位任务（建城/改良/掠夺/升级/解散/休眠唤醒/换位/空军/核武/伟人技能等）。

        当 `mission_category` 为 `FOUND_CITY` / `DELETE` / `NUKE` / `GIFT_UNIT` 或
        `allow_declare_war=True` 时，强制触发两步 `confirm_token` 二次确认。

        参数：
            unit_id: 己方存活单位 ID。
            mission_category: 31 类标准单位任务类别枚举（如 FOUND_CITY / BUILD_IMPROVEMENT / UPGRADE / NUKE 等）。
            target_x: 可选目标格 X 坐标（SWAP_UNITS / REBASE / AIR_SWEEP / NUKE / PARADROP / AIRLIFT / EMBARK 必填）。
            target_y: 可选目标格 Y 坐标（同上定向任务必填）。
            build_type: 可选工人建造类型（如 BUILD_FARM / BUILD_MINE / BUILD_ROAD；BUILD_IMPROVEMENT 必填）。
            allow_declare_war: 是否允许核爆/空中扫荡对中立势力触发显式宣战（默认 False）。
            settle_delay_sec: 可选异步结算等待覆盖时长（秒，须 > 0）。
            confirm_token: 高危任务二次确认令牌；首次触发高危任务时留空以获取预览与令牌。
        """
        return await invoke_dto_tool(
            "execute_unit_mission",
            runtime.execute_unit_mission(
                unit_id=unit_id,
                mission_category=mission_category,
                target_x=target_x,
                target_y=target_y,
                build_type=build_type,
                allow_declare_war=allow_declare_war,
                settle_delay_sec=settle_delay_sec,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="preview_unit_path")
    async def preview_unit_path(
        unit_id: Annotated[Any, WithJsonSchema({"type": "integer"})],
        targets: list[dict[str, Any]],
        ignore_friendly_blocking: Annotated[Any, WithJsonSchema({"type": "boolean"})] = True,
    ) -> Any:
        """只读预览单个我方存活单位前往 1~16 个目标格的理想路线与到达回合数（ETA），支持 `--read-only`。

        视野与口径约定：
            1. 严格遵守战争迷雾，未探索黑雾目标返回 `destination_visibility="UNEXPLORED"`、`reachability="UNKNOWN"`；
            2. 按输入顺序返回逐目标结果，含 `next_step`（与起点相邻）、`turn1_end`、`estimated_turns`
               （已在目标格为 0，本回合可到为 1）、有序 `waypoints`、`blocked_reason` 及逐项 `sources`
               （`NATIVE` / `PYTHON_ESTIMATE` / `MOCK` / `UNKNOWN`）；
            3. LIVE 模式默认限玩家活动回合，AI 回合返回 `AI_TURN_LOCKED`。

        参数：
            unit_id: 己方存活单位 ID。
            targets: 目标格数组（1~16 项），每项含必填整数 `target_x`、`target_y` 及可选字符串 `label`。
            ignore_friendly_blocking: 理想路线估算中是否假设可让路的友军腾位（默认 True）。
        """
        # 保留请求原始类型，让运行时统一返回 INVALID_PARAMS，避免 SDK 提前把字符串等值强转。
        return await invoke_dto_tool(
            "preview_unit_path",
            runtime.preview_unit_path(
                unit_id=unit_id,
                targets=targets,
                ignore_friendly_blocking=ignore_friendly_blocking,
            ),
        )


__all__ = ["register_world_unit_tools"]
