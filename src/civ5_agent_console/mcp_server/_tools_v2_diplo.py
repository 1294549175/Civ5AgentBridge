"""MCP 工具域注册模块：主外交、双边交易、AI 外交弹窗与城邦外交（`M2V2-WPD`，+7 Tools）。

模块职责：
    向 `MCPServer` 实例注册 `M2V2-WPD` 新增的 7 个清晰具名标准 MCP Tools：
    1. `get_diplomacy_overview`
    2. `get_pending_diplo_prompt`
    3. `get_city_states_overview`
    4. `propose_or_execute_deal`
    5. `execute_diplomacy_action`
    6. `respond_to_diplo_prompt`
    7. `execute_city_state_action`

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
    CityStateActionTypeLiteral,
    DealEvaluateModeLiteral,
    DiplomacyActionTypeLiteral,
    DiploPromptResponseActionLiteral,
)

from .runtime import Civ5BridgeRuntime

InvokeDtoToolFn = Callable[[str, Awaitable[Any]], Awaitable[Any]]


def register_diplo_tools(
    server: MCPServer,
    runtime: Civ5BridgeRuntime,
    invoke_dto_tool: InvokeDtoToolFn,
) -> None:
    """向 `MCPServer` 注册 `M2V2-WPD` 主外交、双边交易、AI 弹窗与城邦 7 个标准 MCP Tools。

    参数：
        server: 目标 `MCPServer` 实例。
        runtime: 双模运行时门面 `Civ5BridgeRuntime`。
        invoke_dto_tool: 来自 `server.py` 的统一 DTO 序列化与错误封装协程。
    """

    @server.tool(name="get_diplomacy_overview")
    async def get_diplomacy_overview(
        include_tradeable: bool = True,
        include_current_deals: bool = True,
    ) -> Any:
        """查询所有已遇存活主要文明的外交关系姿态、观点修饰符、条约、生效交易与可交易报价池（AI 回合放行，严守战争迷雾）。

        参数：
            include_tradeable: 是否包含双方可交易金币/回合金/资源/非首都城市池（默认 True；领袖界面态自动跳过保护报价单）。
            include_current_deals: 是否包含当前生效中的双边持续交易清单（默认 True）。
        """
        return await invoke_dto_tool(
            "get_diplomacy_overview",
            runtime.get_diplomacy_overview(
                include_tradeable=include_tradeable,
                include_current_deals=include_current_deals,
            ),
        )

    @server.tool(name="get_pending_diplo_prompt")
    async def get_pending_diplo_prompt() -> Any:
        """查询当前由 AI 主动弹出的外交领袖界面详情、实时 ScratchDeal 报价单及合法回应动作清单（AI 回合放行）。"""
        return await invoke_dto_tool(
            "get_pending_diplo_prompt",
            runtime.get_pending_diplo_prompt(),
        )

    @server.tool(name="get_city_states_overview")
    async def get_city_states_overview() -> Any:
        """查询所有已遇存活城邦的影响力、性格特质、盟友（未遇主要文明严格脱敏为 UNMET）、持有资源、生效任务及全套操作费用（AI 回合放行）。"""
        return await invoke_dto_tool(
            "get_city_states_overview",
            runtime.get_city_states_overview(),
        )

    @server.tool(name="propose_or_execute_deal")
    async def propose_or_execute_deal(
        target_player_id: int,
        deal_spec: dict[str, Any],
        evaluate_only: bool = False,
        evaluate_mode: DealEvaluateModeLiteral | None = None,
        is_peace_negotiation: bool = False,
        close_after: bool = True,
        confirm_token: str | None = None,
    ) -> Any:
        """向已遇主要文明发起双边交易询价评估或正式提交成交（支持战时议和停战）。

        参数：
            target_player_id: 目标已遇主要文明玩家 ID。
            deal_spec: 结构化报价单 `{"from_us": [...], "from_them": [...]}`，每项含 `type`（GOLD/GPT/RESOURCE/OPEN_BORDERS/EMBASSY/DEFENSIVE_PACT/RESEARCH_AGREEMENT/PEACE_TREATY/CITY/THIRD_PARTY_WAR/THIRD_PARTY_PEACE）及对应参数。
            evaluate_only: True 仅向 AI 询价评估不成交（可写模式下免二次确认）；False 正式提交成交（强制触发 DIPLOMACY_HIGH_RISK 两步确认）。
            evaluate_mode: 询价模式（EQUALIZE / WHAT_AI_WANTS / WHAT_AI_GIVES，默认 EQUALIZE）。
            is_peace_negotiation: 是否显式作为战时议和停战谈判（默认 False；交战态自动启用并补齐双方和约）。
            close_after: 执行完毕后是否自动退出静默交易上下文（默认 True）。
            confirm_token: 二次确认令牌；正式成交首次留空获取预览与令牌。
        """
        return await invoke_dto_tool(
            "propose_or_execute_deal",
            runtime.propose_or_execute_deal(
                target_player_id=target_player_id,
                deal_spec=deal_spec,
                evaluate_only=evaluate_only,
                evaluate_mode=evaluate_mode,
                is_peace_negotiation=is_peace_negotiation,
                close_after=close_after,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="execute_diplomacy_action")
    async def execute_diplomacy_action(
        target_player_id: int,
        action_type: DiplomacyActionTypeLiteral,
        extra_params: dict[str, Any] | None = None,
        confirm_token: str | None = None,
    ) -> Any:
        """向已遇主要文明执行主动外交动作（宣战、宣友、谴责、索贡、共战邀约、分享密谋与外交质询）。

        参数：
            target_player_id: 目标已遇主要文明玩家 ID。
            action_type: 动作类型（DECLARE_WAR / MAKE_DOF / DENOUNCE / DEMAND / COOP_WAR_OFFER / SHARE_INTRIGUE / DISCUSS_DONT_SETTLE / DISCUSS_STOP_DIGGING / DISCUSS_STOP_RELIGION / DISCUSS_STOP_SPYING）。
            extra_params: 动作附加参数字典（如 DEMAND 需传 `deal_spec`，COOP_WAR_OFFER 需传 `third_party_player_id`，SHARE_INTRIGUE 可传 `plotter_id`/`intrigue_type`）。
            confirm_token: 二次确认令牌；DECLARE_WAR、DENOUNCE、DEMAND 强制触发两步确认。
        """
        return await invoke_dto_tool(
            "execute_diplomacy_action",
            runtime.execute_diplomacy_action(
                target_player_id=target_player_id,
                action_type=action_type,
                extra_params=extra_params,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="respond_to_diplo_prompt")
    async def respond_to_diplo_prompt(
        response_action: DiploPromptResponseActionLiteral,
        counter_deal_spec: dict[str, Any] | None = None,
        response_index: int | None = None,
        target_player_id: int | None = None,
        event_name: str | None = None,
        data2: int | None = None,
        leave_after: bool | None = None,
        confirm_token: str | None = None,
    ) -> Any:
        """响应 AI 主动外交弹窗并干净退出领袖界面（AI 回合待应答态特批放行，配合 wait_for_next_turn 弹窗唤醒实现无人值守闭环）。

        参数：
            response_action: 回应动作（ACCEPT_DEAL / REJECT_DEAL / COUNTER_DEAL / EQUALIZE_DEAL / REFUSE_DEMAND / REFUSE_REQUEST / DISCUSS_RESPONSE / LEAVE）。
            counter_deal_spec: `COUNTER_DEAL` 必填的还价单（格式同 `deal_spec`）。
            response_index: `DISCUSS_RESPONSE` 的选项按钮序号（1..4，映射为 Lua `button_id`）。
            target_player_id: 可选对方文明 ID（缺省时由 Lua 自动从挂起弹窗元数据读取）。
            event_name: 可选显式 `FromUIDiploEventTypes` 枚举名（特殊讨论弹窗兜底）。
            data2: 可选附加整数参数 `data2`。
            leave_after: 可选应答后是否离开领袖界面（`EQUALIZE_DEAL` 默认 False，其余默认 True）。
            confirm_token: 二次确认令牌；`ACCEPT_DEAL` 与 `COUNTER_DEAL` 强制触发两步确认。
        """
        return await invoke_dto_tool(
            "respond_to_diplo_prompt",
            runtime.respond_to_diplo_prompt(
                response_action=response_action,
                counter_deal_spec=counter_deal_spec,
                response_index=response_index,
                target_player_id=target_player_id,
                event_name=event_name,
                data2=data2,
                leave_after=leave_after,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="execute_city_state_action")
    async def execute_city_state_action(
        minor_player_id: int,
        action_type: CityStateActionTypeLiteral,
        gold_amount: int | None = None,
        unit_id: int | None = None,
        plot_x: int | None = None,
        plot_y: int | None = None,
        disable: bool | None = None,
        confirm_token: str | None = None,
    ) -> Any:
        """向已遇城邦执行全套 10 类外交操作（送金、远程送兵、资助改良、保护/撤保、勒索、买断、停战、禁赠兵）。

        参数：
            minor_player_id: 目标已遇城邦玩家 ID。
            action_type: 城邦动作类型（GIFT_GOLD / GIFT_UNIT / GIFT_TILE_IMPROVEMENT / PLEDGE_PROTECTION / REVOKE_PROTECTION / BULLY_GOLD / BULLY_UNIT / BUYOUT / MAKE_PEACE / TOGGLE_UNIT_SPAWNING）。
            gold_amount: `GIFT_GOLD` 必填正整数金币数。
            unit_id: `GIFT_UNIT` 必填己方单位 ID。
            plot_x: `GIFT_TILE_IMPROVEMENT` 必填目标地块 X 坐标。
            plot_y: `GIFT_TILE_IMPROVEMENT` 必填目标地块 Y 坐标。
            disable: `TOGGLE_UNIT_SPAWNING` 可选布尔开关（缺省时取反切换）。
            confirm_token: 二次确认令牌；GIFT_GOLD / GIFT_UNIT / BULLY_GOLD / BULLY_UNIT / BUYOUT 强制触发两步确认。
        """
        return await invoke_dto_tool(
            "execute_city_state_action",
            runtime.execute_city_state_action(
                minor_player_id=minor_player_id,
                action_type=action_type,
                gold_amount=gold_amount,
                unit_id=unit_id,
                plot_x=plot_x,
                plot_y=plot_y,
                disable=disable,
                confirm_token=confirm_token,
            ),
        )


__all__: list[str] = ["register_diplo_tools"]
