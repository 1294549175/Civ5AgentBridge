"""MCP 工具域注册模块：BNW 世界系统（商路 / 间谍 / 世界议会 / 文化巨作 / 统计胜利，`M2V2-WPE`，+9 Tools）。

模块职责：
    向 `MCPServer` 实例注册 `M2V2-WPE` 新增的 9 个清晰具名标准 MCP Tools：
    1. `get_trade_routes_overview`
    2. `get_espionage_overview`
    3. `get_world_congress_overview`
    4. `get_culture_and_tourism_overview`
    5. `get_victory_and_demographics`
    6. `manage_trade_unit`
    7. `manage_espionage`
    8. `execute_world_congress_action`
    9. `manage_great_works`

依赖边界与关联红线（M2-R01 / M2-R06 / 防作弊隔离）：
    - 仅允许依赖 Python 标准库、`mcp`、`civ5_agent_console.schemas` 及同包 `.runtime` / `.errors`；
    - 严禁注册、导入或引用任何后台评判特权通道；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.mcpserver import MCPServer

from civ5_agent_console.schemas import (
    EspionageOperationLiteral,
    GreatWorkOperationLiteral,
    TradeUnitOperationLiteral,
    WorldCongressDirectionLiteral,
    WorldCongressOperationLiteral,
)

from .runtime import Civ5BridgeRuntime

InvokeDtoToolFn = Callable[[str, Awaitable[Any]], Awaitable[Any]]


def register_world_sys_tools(
    server: MCPServer,
    runtime: Civ5BridgeRuntime,
    invoke_dto_tool: InvokeDtoToolFn,
) -> None:
    """向 `MCPServer` 注册 `M2V2-WPE` BNW 世界系统 9 个标准 MCP Tools。

    参数：
        server: 目标 `MCPServer` 实例。
        runtime: 双模运行时门面 `Civ5BridgeRuntime`。
        invoke_dto_tool: 来自 `server.py` 的统一 DTO 序列化与错误封装协程。
    """

    @server.tool(name="get_trade_routes_overview")
    async def get_trade_routes_overview(unit_id: int | None = None) -> Any:
        """查询己方商路槽位、现行内外商路与存活商路单位；传入 `unit_id` 时额外返回合法目标路线报价单（产出浮点值已由引擎除 100，勿二次缩放）与可换母城（AI 回合放行）。

        参数：
            unit_id: 可选空闲商队/货船单位 ID；传入时额外展开 `potential_destinations` 与 `potential_home_cities`。
        """
        return await invoke_dto_tool(
            "get_trade_routes_overview",
            runtime.get_trade_routes_overview(unit_id=unit_id),
        )

    @server.tool(name="get_espionage_overview")
    async def get_espionage_overview() -> Any:
        """查询间谍/外交官完整态势（含城邦政变资格与成功率）、可派驻城市池、密谋消息、可分享密谋及待偷取科技池（AI 回合放行）。"""
        return await invoke_dto_tool(
            "get_espionage_overview",
            runtime.get_espionage_overview(),
        )

    @server.tool(name="get_world_congress_overview")
    async def get_world_congress_overview() -> Any:
        """查询世界议会成立态、东道主、倒计时、代表票数、生效决议、待表决提案及选项、可提颁布/废除决议池与世界工程进度（AI 回合放行，未遇成员脱敏）。"""
        return await invoke_dto_tool(
            "get_world_congress_overview",
            runtime.get_world_congress_overview(),
        )

    @server.tool(name="get_culture_and_tourism_overview")
    async def get_culture_and_tourism_overview() -> Any:
        """查询旅游输出、意识形态舆论压力、已遇文明双向文化影响力矩阵、己方巨作槽位与主题化加成、以及全球已遇文明可交换巨作列表（AI 回合放行）。"""
        return await invoke_dto_tool(
            "get_culture_and_tourism_overview",
            runtime.get_culture_and_tourism_overview(),
        )

    @server.tool(name="get_victory_and_demographics")
    async def get_victory_and_demographics() -> Any:
        """查询 F9 人口统计学 8 项指标、各国总分与 9 项明细得分榜、以及征服/科技/文化/外交/时间五大胜利条件进度（AI 回合放行，未遇文明严格脱敏）。"""
        return await invoke_dto_tool(
            "get_victory_and_demographics",
            runtime.get_victory_and_demographics(),
        )

    @server.tool(name="manage_trade_unit")
    async def manage_trade_unit(
        unit_id: int,
        operation: TradeUnitOperationLiteral,
        target_city_id: int | None = None,
        target_x: int | None = None,
        target_y: int | None = None,
        trade_connection_type: str | int | None = None,
    ) -> Any:
        """执行商队/货船的建立指定商路（ESTABLISH_ROUTE）或更换母城（CHANGE_HOME_CITY）。

        参数：
            unit_id: 己方存活商路单位 ID。
            operation: 操作类型（ESTABLISH_ROUTE / CHANGE_HOME_CITY）。
            target_city_id: `CHANGE_HOME_CITY` 目标己方城市 ID（与 target_x/target_y 二选一）。
            target_x: 目标地块 X 坐标（`ESTABLISH_ROUTE` 必填）。
            target_y: 目标地块 Y 坐标（`ESTABLISH_ROUTE` 必填）。
            trade_connection_type: `ESTABLISH_ROUTE` 可选商路连接类型（INTERNATIONAL / FOOD / PRODUCTION 或整数枚举）。
        """
        return await invoke_dto_tool(
            "manage_trade_unit",
            runtime.manage_trade_unit(
                unit_id=unit_id,
                operation=operation,
                target_city_id=target_city_id,
                target_x=target_x,
                target_y=target_y,
                trade_connection_type=trade_connection_type,
            ),
        )

    @server.tool(name="manage_espionage")
    async def manage_espionage(
        operation: EspionageOperationLiteral,
        agent_index: int | None = None,
        target_player_id: int | None = None,
        target_city_id: int | None = None,
        as_diplomat: bool = False,
        tech: str | int | None = None,
        plotter_player_id: int | None = None,
        intrigue_type: int | None = None,
        confirm_token: str | None = None,
    ) -> Any:
        """执行间谍/外交官调动（MOVE_SPY）、城邦政变（STAGE_COUP）、偷取科技（STEAL_TECH，消除偷科技阻塞）或分享密谋（SHARE_INTRIGUE）。

        参数：
            operation: 操作类型（MOVE_SPY / STAGE_COUP / STEAL_TECH / SHARE_INTRIGUE）。
            agent_index: `MOVE_SPY` / `STAGE_COUP` 必填非负整数间谍序号。
            target_player_id: `MOVE_SPY` 目标文明 ID（-1 召回藏身处）；`STEAL_TECH` 可选目标文明 ID；`SHARE_INTRIGUE` 必填目标文明 ID。
            target_city_id: `MOVE_SPY` 目标城市 ID（-1 召回藏身处）。
            as_diplomat: `MOVE_SPY` 派往他国首都时是否以外交官身份入驻（默认 False）。
            tech: `STEAL_TECH` 必填科技类型字符串（如 TECH_BANKING）或整数 ID。
            plotter_player_id: `SHARE_INTRIGUE` 可选密谋发起者 ID（缺省自动查询最近密谋）。
            intrigue_type: `SHARE_INTRIGUE` 可选密谋类型枚举整数。
            confirm_token: 二次确认令牌；`STAGE_COUP` 强制触发 ESPIONAGE_COUP 两步确认并预检政变成功率。
        """
        return await invoke_dto_tool(
            "manage_espionage",
            runtime.manage_espionage(
                operation=operation,
                agent_index=agent_index,
                target_player_id=target_player_id,
                target_city_id=target_city_id,
                as_diplomat=as_diplomat,
                tech=tech,
                plotter_player_id=plotter_player_id,
                intrigue_type=intrigue_type,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="execute_world_congress_action")
    async def execute_world_congress_action(
        operation: WorldCongressOperationLiteral,
        resolution_type: str | int | None = None,
        resolution_id: int | None = None,
        choice: int | None = None,
        allocations: list[dict[str, Any]] | None = None,
        votes: int | None = None,
        direction: WorldCongressDirectionLiteral | None = None,
        abstain: bool = False,
        target_player_id: int | None = None,
    ) -> Any:
        """执行世界议会提案（PROPOSE_ENACT / PROPOSE_REPEAL）、投票或弃权（VOTE）及世界领袖外交投票（DIPLO_VOTE），闭环世界议会类回合阻塞。

        参数：
            operation: 操作类型（PROPOSE_ENACT / PROPOSE_REPEAL / VOTE / DIPLO_VOTE）。
            resolution_type: `PROPOSE_ENACT` 必填决议类型名（如 RESOLUTION_ARTS_FUNDING）或整数 ID。
            resolution_id: `PROPOSE_REPEAL` 必填已生效决议 ID，或 `VOTE` 单条投票的目标提案 ID。
            choice: `PROPOSE_ENACT` 或 `VOTE` 的二级决策选择 ID（默认 -1）。
            allocations: `VOTE` 批量票数分配数组，每项含 `{direction, resolution_id, votes, choice}`。
            votes: `VOTE` 弃权票数（`abstain=True` 时可选）或单条投票非零整数票数（正赞成/负反对）。
            direction: `VOTE` 单条投票方向（ENACT / REPEAL，默认 ENACT）。
            abstain: `VOTE` 是否弃权（默认 False）。
            target_player_id: `DIPLO_VOTE` 必填投票支持的文明玩家 ID。
        """
        return await invoke_dto_tool(
            "execute_world_congress_action",
            runtime.execute_world_congress_action(
                operation=operation,
                resolution_type=resolution_type,
                resolution_id=resolution_id,
                choice=choice,
                allocations=allocations,
                votes=votes,
                direction=direction,
                abstain=abstain,
                target_player_id=target_player_id,
            ),
        )

    @server.tool(name="manage_great_works")
    async def manage_great_works(
        operation: GreatWorkOperationLiteral,
        from_city_id: int | None = None,
        from_building: str | int | None = None,
        from_slot: int | None = None,
        to_city_id: int | None = None,
        to_building: str | int | None = None,
        to_slot: int | None = None,
        work_class: str | int | None = None,
        work_index: int | None = None,
        your_work_index: int | None = None,
        partner_player_id: int | None = None,
        their_work_index: int | None = None,
    ) -> Any:
        """执行己方巨作槽位移动重排（MOVE）、设置挂牌可交换巨作（SET_SWAPPABLE）或与已遇文明交换巨作（SWAP）。

        参数：
            operation: 操作类型（MOVE / SET_SWAPPABLE / SWAP）。
            from_city_id / from_building / from_slot: `MOVE` 源城市 ID、建筑类（ID / BUILDINGCLASS_* / BUILDING_*）与非负槽位序号。
            to_city_id / to_building / to_slot: `MOVE` 目标城市 ID、建筑类与非负槽位序号。
            work_class: `SET_SWAPPABLE` 必填巨作类别（支持原生 GREAT_WORK_LITERATURE 及别名 WRITING / GREAT_WORK_CLASS_WRITING / ART / ARTIFACT / MUSIC 或整数 ID）。
            work_index: `SET_SWAPPABLE` 必填巨作索引（>= -1，传 -1 表示取消挂牌）。
            your_work_index / partner_player_id / their_work_index: `SWAP` 必填己方巨作索引、已遇交换伙伴玩家 ID 与对方巨作索引。
        """
        return await invoke_dto_tool(
            "manage_great_works",
            runtime.manage_great_works(
                operation=operation,
                from_city_id=from_city_id,
                from_building=from_building,
                from_slot=from_slot,
                to_city_id=to_city_id,
                to_building=to_building,
                to_slot=to_slot,
                work_class=work_class,
                work_index=work_index,
                your_work_index=your_work_index,
                partner_player_id=partner_player_id,
                their_work_index=their_work_index,
            ),
        )


__all__: list[str] = ["register_world_sys_tools"]
