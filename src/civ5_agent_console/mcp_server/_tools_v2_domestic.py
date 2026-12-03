"""MCP 工具域注册模块：宗教全系统、意识形态与非议会类硬阻塞闭环（`M2V2-WPC`，+8 Tools）。

模块职责：
    向 `MCPServer` 实例注册 `M2V2-WPC` 新增的 8 个清晰具名标准 MCP Tools：
    1. `get_religion_overview`
    2. `get_ideology_and_special_choices`
    3. `found_pantheon`
    4. `found_or_enhance_religion`
    5. `set_faith_purchase_preference`
    6. `choose_ideology`
    7. `choose_free_great_person`
    8. `choose_archaeology_action`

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
    GreatPersonSourceLiteral,
    ReligionActionModeLiteral,
)

from .runtime import Civ5BridgeRuntime

InvokeDtoToolFn = Callable[[str, Awaitable[Any]], Awaitable[Any]]


def register_domestic_tools(
    server: MCPServer,
    runtime: Civ5BridgeRuntime,
    invoke_dto_tool: InvokeDtoToolFn,
) -> None:
    """向 `MCPServer` 注册 `M2V2-WPC` 宗教、意识形态、伟人与考古 8 个标准 MCP Tools。

    参数：
        server: 目标 `MCPServer` 实例。
        runtime: 双模运行时门面 `Civ5BridgeRuntime`。
        invoke_dto_tool: 来自 `server.py` 的统一 DTO 序列化与错误封装协程。
    """

    @server.tool(name="get_religion_overview")
    async def get_religion_overview() -> Any:
        """查询完整宗教态势：信仰分项、万神殿/先知阈值、自动信仰购买偏好及可选池、全球宗教（未遇文明匿名化）、剩余宗教图标、己方与可见他国城市信徒分布及 5 类待选信条池。"""
        return await invoke_dto_tool(
            "get_religion_overview",
            runtime.get_religion_overview(),
        )

    @server.tool(name="get_ideology_and_special_choices")
    async def get_ideology_and_special_choices() -> Any:
        """查询意识形态首立/革命预测（仅暴露已遇文明）、自由/信仰/玛雅三类待选伟人资格与挂起考古发掘站点抉择池。"""
        return await invoke_dto_tool(
            "get_ideology_and_special_choices",
            runtime.get_ideology_and_special_choices(),
        )

    @server.tool(name="found_pantheon")
    async def found_pantheon(belief: str | int) -> Any:
        """创立万神殿并自动解除 `ENDTURN_BLOCKING_FOUND_PANTHEON` 回合阻塞。

        参数：
            belief: 目标万神殿信条标识（如 `"BELIEF_DESERT_FOLKLORE"` 或整数 `belief_id`）。
        """
        return await invoke_dto_tool(
            "found_pantheon",
            runtime.found_pantheon(belief=belief),
        )

    @server.tool(name="found_or_enhance_religion")
    async def found_or_enhance_religion(
        mode: ReligionActionModeLiteral,
        religion: str | int | None = None,
        custom_name: str | None = None,
        pantheon_belief: str | int | None = None,
        founder_belief: str | int | None = None,
        follower_belief: str | int | None = None,
        bonus_belief: str | int | None = None,
        enhancer_belief: str | int | None = None,
        reformation_belief: str | int | None = None,
        city_x: int | None = None,
        city_y: int | None = None,
    ) -> Any:
        """执行创立宗教（`FOUND`）、强化宗教（`ENHANCE`）或添加改革信条（`REFORMATION`）。

        参数：
            mode: 操作模式（`FOUND` / `ENHANCE` / `REFORMATION`）。
            religion: 创教目标宗教标识（`FOUND` 必填，如 `"RELIGION_BUDDHISM"` 或整数 ID）。
            custom_name: 可选自定义宗教名称。
            pantheon_belief: 未创万神殿时创教必填的万神殿信条标识。
            founder_belief: `FOUND` 必填的创教者信条标识。
            follower_belief: `FOUND` 与 `ENHANCE` 必填的信徒信条标识。
            bonus_belief: 拜占庭文明 UA 创教时必填的额外信条标识。
            enhancer_belief: `ENHANCE` 必填的强化信条标识。
            reformation_belief: `REFORMATION` 必填的改革信条标识。
            city_x: 可选创教/强教城市 X 坐标（须与 `city_y` 成对提供）。
            city_y: 可选创教/强教城市 Y 坐标（须与 `city_x` 成对提供）。
        """
        return await invoke_dto_tool(
            "found_or_enhance_religion",
            runtime.found_or_enhance_religion(
                mode=mode,
                religion=religion,
                custom_name=custom_name,
                pantheon_belief=pantheon_belief,
                founder_belief=founder_belief,
                follower_belief=follower_belief,
                bonus_belief=bonus_belief,
                enhancer_belief=enhancer_belief,
                reformation_belief=reformation_belief,
                city_x=city_x,
                city_y=city_y,
            ),
        )

    @server.tool(name="set_faith_purchase_preference")
    async def set_faith_purchase_preference(
        purchase_type: str,
        item: str | int | None = None,
    ) -> Any:
        """设置自动信仰购买偏好（停用 / 自动存先知 / 自动购指定单位 / 自动购指定建筑）。

        参数：
            purchase_type: 偏好类别（`NONE` / `SAVE_PROPHET` / `UNIT` / `BUILDING`，兼容引擎全称）。
            item: 当 `purchase_type` 为 `UNIT` 或 `BUILDING` 时必填的目标单位或建筑标识（类型名或整数 ID）。
        """
        return await invoke_dto_tool(
            "set_faith_purchase_preference",
            runtime.set_faith_purchase_preference(
                purchase_type=purchase_type,
                item=item,
            ),
        )

    @server.tool(name="choose_ideology")
    async def choose_ideology(
        ideology: str | int | None = None,
        is_revolution: bool = False,
        confirm_token: str | None = None,
    ) -> Any:
        """首次选择后期意识形态（自由/秩序/独裁），或在高不满度下发动意识形态革命切换。

        当 `is_revolution=True` 时，因将触发无政府停摆与信条损失，强制触发 `IDEOLOGY_REVOLUTION`
        两步 `confirm_token` 确认。

        参数：
            ideology: 目标意识形态分支标识（如 `"POLICY_BRANCH_FREEDOM"` 或整数 ID；`is_revolution=False` 时必填）。
            is_revolution: 是否执行革命切换意识形态（默认 False）。
            confirm_token: 意识形态革命二次确认令牌；首次触发革命时留空以获取预览与令牌。
        """
        return await invoke_dto_tool(
            "choose_ideology",
            runtime.choose_ideology(
                ideology=ideology,
                is_revolution=is_revolution,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="choose_free_great_person")
    async def choose_free_great_person(
        unit_type: str | int,
        source_kind: GreatPersonSourceLiteral | None = None,
    ) -> Any:
        """选择自由伟人（`FREE`）、信仰伟人（`FAITH`）或玛雅长计历伟人（`MAYA`）并解除对应回合阻塞。

        参数：
            unit_type: 目标伟人单位标识（如 `"UNIT_SCIENTIST"` 或整数 `unit_id`）。
            source_kind: 可选伟人来源类别（`FREE` / `FAITH` / `MAYA`）；缺省时按当前阻塞与待选计数自动推断。
        """
        return await invoke_dto_tool(
            "choose_free_great_person",
            runtime.choose_free_great_person(
                unit_type=unit_type,
                source_kind=source_kind,
            ),
        )

    @server.tool(name="choose_archaeology_action")
    async def choose_archaeology_action(
        choice: int | str,
        plot_x: int | None = None,
        plot_y: int | None = None,
        unit_id: int | None = None,
    ) -> Any:
        """提交考古发掘完成后的处置抉择（地标 / 玩家1文物 / 玩家2文物 / 文化复兴 / 书面文物）并解除考古阻塞。

        参数：
            choice: 抉择 ID（`1..5`）或语义名（`LANDMARK` / `ARTIFACT_PLAYER1` / `ARTIFACT_PLAYER2` / `CULTURAL_RENAISSANCE` / `WRITTEN_ARTIFACT`）。
            plot_x: 可选校验挖掘地块 X 坐标（须与 `plot_y` 成对提供）。
            plot_y: 可选校验挖掘地块 Y 坐标（须与 `plot_x` 成对提供）。
            unit_id: 可选考古学家单位 ID。
        """
        return await invoke_dto_tool(
            "choose_archaeology_action",
            runtime.choose_archaeology_action(
                choice=choice,
                plot_x=plot_x,
                plot_y=plot_y,
                unit_id=unit_id,
            ),
        )


__all__: list[str] = ["register_domestic_tools"]
