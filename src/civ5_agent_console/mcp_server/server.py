"""Civ5 MCP 协议服务层（`civ5_agent_console.mcp_server.server`）。

模块职责：
    提供子模块 5A MCP 协议服务工厂 `create_civ5_mcp_server` 与双传输启动函数
    `run_civ5_mcp_server`：
    1. 基于官方 `mcp 2.x`（`MCPServer`）注册全部 18 个标准 MCP Tools，参数签名、
       类型注解与默认值严格对齐《模块2内部接口设计.md》§七；
    2. 统一将 `Civ5BridgeRuntime` 返回的强类型 Pydantic v2 DTO（含
       `ReadOnlyBlockedDTO`、`ConfirmRequiredDTO` 安全门控态及 `BLOCKED` 业务态）
       序列化为 JSON 字典返回，`save_turn_snapshot` 保持返回落盘绝对路径 `str`；
    3. 遵循 D-02 协议层报错契约：捕获 `Civ5McpError` 与未预期系统异常时统一封装为
       `CallToolResult(is_error=True)`，文本正文为标准 `ToolErrorDTO` JSON，严禁泄露
       原始堆栈或污染 `stdout`；
    4. 支持 `stdio` 与 `streamable-http`（固定路径 `/mcp`）双传输协议。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / M2-R05 / M2-R06 / D-02）：
    - 仅允许依赖 Python 标准库、`mcp`、`pydantic`、`civ5_agent_console.schemas` 及同包
      `.config`、`.errors`、`.runtime`；
    - 严禁直接导入或绕过 `Civ5BridgeRuntime` 调用 `.sqlite_ipc`、`.mock_sandbox`、
      `.snapshot_store`、`.normalizer`、`.safety_guard`、`.cli` 或 `sqlite3`；
    - 全文件严禁包含任何 `print()` 调用或访问 `sys.stdout`，所有日志统一走
      `logging.getLogger(__name__)`。
"""

from __future__ import annotations

from collections.abc import Awaitable
import logging
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel

from civ5_agent_console.schemas import (
    AssetKindLiteral,
    EmpireIntelScopeLiteral,
    OrderCategoryLiteral,
    PolicyTargetCategoryLiteral,
    ProgressionScopeLiteral,
    ToolErrorDTO,
    YieldTypeLiteral,
)

from ._tools_v2_city import register_city_gov_tools
from ._tools_v2_diplo import register_diplo_tools
from ._tools_v2_domestic import register_domestic_tools
from ._tools_v2_world_sys import register_world_sys_tools
from ._tools_v2_world_unit import register_world_unit_tools
from .errors import Civ5McpError
from .runtime import Civ5BridgeRuntime

logger = logging.getLogger(__name__)

SERVER_NAME: str = "civ5-agent-bridge"
STREAMABLE_HTTP_PATH: str = "/mcp"
SERVER_INSTRUCTIONS: str = (
    "Civ5 Agent Bridge MCP 服务契约与操作指南：\n"
    "1. 人类等价与战争迷雾零泄露：所有态势查询严格限定于当前玩家已探索或可见范围，绝不泄露未探索迷雾真值，"
    "且 MCP 协议层永久不暴露任何超人类 Oracle 评判工具。\n"
    "2. 写安全双层护栏（双模兼容人在环审批与无人值守自执行）：在 --read-only 模式下，写工具将直接返回 "
    "ReadOnlyBlockedDTO；在可写模式下，高危/不可逆动作（如宣战攻击、城市购买、结束回合及 V2 扩展高危操作）"
    "首次未带 confirm_token 时返回 ConfirmRequiredDTO 预览与令牌——人在环模式可交由人类审阅决策，"
    "无人值守模式由智能体核对预览无误后以相同参数附带 confirm_token 复调单次核销执行。\n"
    "3. 跨回合异步同步：调用 end_turn 成功后（LIVE 模式返回 WAITING_NEXT_TURN）应接着调用 "
    "wait_for_next_turn 等待 AI 回合结算完成并获取下一回合初始态势。\n"
    "4. 双模热切换：可通过 load_turn_snapshot 加载离线快照切入 MOCK 推演，"
    "也可通过 switch_to_live 经 ping 验活后原子切回实机 LIVE 模式。"
)

_LogLevelLiteral = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def _serialize_dto(result: Any) -> dict[str, Any]:
    """将 Pydantic v2 DTO 或映射对象序列化为可被 MCP 传输的 JSON 字典。

    为什么要这样做：
        统一将 `Civ5BridgeRuntime` 返回的强类型 DTO（包含 `ReadOnlyBlockedDTO` 与
        `ConfirmRequiredDTO` 等安全门控响应）转换为纯 JSON 兼容字典，确保协议层返回结构一致。
    """
    if isinstance(result, BaseModel):
        return result.model_dump(mode="json")
    if isinstance(result, dict):
        return dict(result)
    raise TypeError(f"期望 Pydantic BaseModel 或 dict，收到 {type(result).__name__}")


def _build_error_result(tool_name: str, exc: Exception) -> CallToolResult:
    """将工具执行异常转换为标准的 MCP `CallToolResult(is_error=True)` 错误载荷。

    为什么要这样做：
        落实 D-02 协议层报错契约：`Civ5McpError` 无损转换为 `ToolErrorDTO` JSON；
        未预期系统异常仅记录 `stderr` 日志并返回脱敏的 `INTERNAL_ERROR`，杜绝裸堆栈泄露。
    """
    if isinstance(exc, Civ5McpError):
        dto = exc.to_tool_error_dto(tool_name=tool_name)
    else:
        logger.exception("MCP 工具 %s 执行发生未预期内部错误", tool_name)
        dto = ToolErrorDTO(
            code="INTERNAL_ERROR",
            message=f"工具 {tool_name} 执行发生未预期内部错误: {type(exc).__name__}",
            tool_name=tool_name,
            details={"exception_type": type(exc).__name__},
        )
    return CallToolResult(
        is_error=True,
        content=[TextContent(type="text", text=dto.model_dump_json())],
    )


async def _invoke_dto_tool(tool_name: str, awaitable: Awaitable[Any]) -> Any:
    """统一执行返回 DTO 的运行时协程，并完成正常序列化或协议层错误封装。"""
    try:
        result = await awaitable
        return _serialize_dto(result)
    except Exception as exc:  # noqa: BLE001 - 统一在协议边界拦截并转为 ToolErrorDTO
        return _build_error_result(tool_name, exc)


async def _invoke_str_tool(tool_name: str, awaitable: Awaitable[str]) -> Any:
    """统一执行返回纯字符串的运行时协程，并完成类型保障或协议层错误封装。"""
    try:
        result = await awaitable
        if not isinstance(result, str):
            raise TypeError(f"期望 str 返回值，收到 {type(result).__name__}")
        return result
    except Exception as exc:  # noqa: BLE001 - 统一在协议边界拦截并转为 ToolErrorDTO
        return _build_error_result(tool_name, exc)


def _register_all_tools(server: MCPServer, runtime: Civ5BridgeRuntime) -> None:
    """向 `MCPServer` 实例注册全部 18 个标准 Civ5 MCP Tools。

    为什么要这样做：
        将工具注册集中管理，确保每个工具的名称、参数签名与默认值严格对齐
        《模块2内部接口设计.md》§七；由于 `mcp 2.3.0` 禁止 `CallToolResult` 出现在
        `Union` 返回类型注解中，所有工具函数声明为 `-> Any` 以兼容正常字典/`str` 与
        `CallToolResult(is_error=True)` 错误透传。
    """

    @server.tool(name="get_turn_overview")
    async def get_turn_overview() -> Any:
        """获取当前回合全局可见态势快照（TurnOverviewDTO，严格遵守战争迷雾边界）。"""
        return await _invoke_dto_tool("get_turn_overview", runtime.get_turn_overview())

    @server.tool(name="get_unit_context_and_candidates")
    async def get_unit_context_and_candidates(unit_id: int, radius: int = 3) -> Any:
        """获取指定己方单位周围局部地块（无状态含河流规范边位、已揭盲改良/道路与城市，仅实时视野含单位）及合法候选动作。

        参数：
            unit_id: 己方单位 ID。
            radius: 探测半径（默认 3 格）。
        """
        return await _invoke_dto_tool(
            "get_unit_context_and_candidates",
            runtime.get_unit_context_and_candidates(unit_id=unit_id, radius=radius),
        )

    @server.tool(name="execute_unit_step")
    async def execute_unit_step(
        unit_id: int,
        action_type: str,
        target_x: int,
        target_y: int,
        allow_declare_war: bool = False,
        confirm_token: str | None = None,
    ) -> Any:
        """执行指定单位的单步战术动作；当 `allow_declare_war=True` 时强制触发两步 confirm_token 二次确认。

        参数：
            unit_id: 己方单位 ID。
            action_type: 动作类型（如 MOVE_STEP / MELEE_ATTACK / RANGE_ATTACK / FORTIFY / HEAL / SKIP_TURN 等）。
            target_x: 目标格 X 坐标。
            target_y: 目标格 Y 坐标。
            allow_declare_war: 是否允许该动作触发对中立势力宣战（默认 False）。
            confirm_token: 二次确认令牌；首次触发高危动作时留空以获取预览与令牌。
        """
        return await _invoke_dto_tool(
            "execute_unit_step",
            runtime.execute_unit_step(
                unit_id=unit_id,
                action_type=action_type,
                target_x=target_x,
                target_y=target_y,
                allow_declare_war=allow_declare_war,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="save_turn_snapshot")
    async def save_turn_snapshot(tag: str) -> Any:
        """采集并原子保存当前回合离线快照（civ5_snapshot_v2），返回落盘文件绝对路径字符串。

        参数：
            tag: 快照文件名标签（将自动清洗非法字符）。
        """
        return await _invoke_str_tool(
            "save_turn_snapshot",
            runtime.save_turn_snapshot(tag=tag),
        )

    @server.tool(name="load_turn_snapshot")
    async def load_turn_snapshot(snapshot_path: str) -> Any:
        """校验并加载离线快照文件切入 MOCK 推演模式（热切换成功时自动清空旧确认令牌）。

        参数：
            snapshot_path: 快照文件路径（支持相对 snapshots_dir 的文件名或路径）。
        """
        return await _invoke_dto_tool(
            "load_turn_snapshot",
            runtime.load_turn_snapshot(snapshot_path=snapshot_path),
        )

    @server.tool(name="get_bridge_status")
    async def get_bridge_status(include_end_turn_status: bool = True) -> Any:
        """查询当前桥接运行模式（MOCK/LIVE）、连通性、心跳、回合序号与可选回合阻塞诊断。

        参数：
            include_end_turn_status: 是否附带采集当前回合阻塞诊断状态（默认 True）。
        """
        return await _invoke_dto_tool(
            "get_bridge_status",
            runtime.get_bridge_status(include_end_turn_status=include_end_turn_status),
        )

    @server.tool(name="switch_to_live")
    async def switch_to_live(live_db_path: str | None = None) -> Any:
        """热切换至 LIVE 实机模式：先执行 ping 验活，成功后再原子切换并清空旧确认令牌。

        参数：
            live_db_path: 可选目标 SQLite 数据库路径；为 None 时使用配置默认路径。
        """
        return await _invoke_dto_tool(
            "switch_to_live",
            runtime.switch_to_live(live_db_path=live_db_path),
        )

    @server.tool(name="wait_for_next_turn")
    async def wait_for_next_turn(
        timeout_sec: float = 60.0,
        after_turn_seq: int | None = None,
        interrupt_on_diplo_prompt: bool = True,
    ) -> Any:
        """等待 AI 回合结算完成并获取下一回合最新全局态势，支持遇 AI 主动外交弹窗即时唤醒。

        参数：
            timeout_sec: 最大等待超时秒数（默认 60.0）。
            after_turn_seq: 可选基线回合序号；为 None 时自动读取当前序号。
            interrupt_on_diplo_prompt: 是否在等待期间检测 AI 主动外交弹窗并即时唤醒返回（默认 True）。
        """
        return await _invoke_dto_tool(
            "wait_for_next_turn",
            runtime.wait_for_next_turn(
                timeout_sec=timeout_sec,
                after_turn_seq=after_turn_seq,
                interrupt_on_diplo_prompt=interrupt_on_diplo_prompt,
            ),
        )

    @server.tool(name="get_empire_intel")
    async def get_empire_intel(
        scope: EmpireIntelScopeLiteral = "ALL",
        include_details: bool = False,
    ) -> Any:
        """按范围查询帝国宏观经济、战略/奢侈资源储量与全图可见敌情摘要。

        参数：
            scope: 查询范围（ALL / ECONOMY / VISIBILITY，默认 ALL）。
            include_details: 是否在经济段附带财政收支明细（gold_breakdown）与完整资源账本（resource_details），默认 False。
        """
        return await _invoke_dto_tool(
            "get_empire_intel",
            runtime.get_empire_intel(scope=scope, include_details=include_details),
        )

    @server.tool(name="get_city_detail")
    async def get_city_detail(city_id: int, include_purchasable: bool = True) -> Any:
        """查询指定己方城市的深度内政产量、已建建筑、城防炮击目标与可购买报价清单。

        参数：
            city_id: 己方城市 ID。
            include_purchasable: 是否包含可购买建筑/单位/地块报价（默认 True）。
        """
        return await _invoke_dto_tool(
            "get_city_detail",
            runtime.get_city_detail(city_id=city_id, include_purchasable=include_purchasable),
        )

    @server.tool(name="get_progression_options")
    async def get_progression_options(
        scope: ProgressionScopeLiteral = "ALL",
        unit_id: int | None = None,
    ) -> Any:
        """聚合查询当前科技研究、社会政策分支与（可选）指定单位可晋升选项。

        参数：
            scope: 查询范围（ALL / RESEARCH / POLICY / UNIT_PROMOTIONS，默认 ALL）。
            unit_id: 单位 ID；当 scope='UNIT_PROMOTIONS' 时必须提供。
        """
        return await _invoke_dto_tool(
            "get_progression_options",
            runtime.get_progression_options(scope=scope, unit_id=unit_id),
        )

    @server.tool(name="execute_city_attack")
    async def execute_city_attack(
        city_id: int,
        target_x: int,
        target_y: int,
        allow_declare_war: bool = False,
        confirm_token: str | None = None,
    ) -> Any:
        """执行己方城市城防远程炮击；当 `allow_declare_war=True` 时强制触发两步 confirm_token 二次确认。

        参数：
            city_id: 己方城市 ID。
            target_x: 目标格 X 坐标。
            target_y: 目标格 Y 坐标。
            allow_declare_war: 是否允许触发对中立势力宣战（默认 False）。
            confirm_token: 二次确认令牌；首次高危调用留空获取。
        """
        return await _invoke_dto_tool(
            "execute_city_attack",
            runtime.execute_city_attack(
                city_id=city_id,
                target_x=target_x,
                target_y=target_y,
                allow_declare_war=allow_declare_war,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="purchase_city_asset")
    async def purchase_city_asset(
        city_id: int,
        asset_kind: AssetKindLiteral,
        item: str | int | None = None,
        yield_type: YieldTypeLiteral = "GOLD",
        target_x: int | None = None,
        target_y: int | None = None,
        confirm_token: str | None = None,
    ) -> Any:
        """在指定城市购买建筑、单位或领土地块（强制两步 confirm_token 二次确认，首次调用仅返回预览与令牌）。

        参数：
            city_id: 己方城市 ID。
            asset_kind: 购买类别（BUILDING / UNIT / PLOT）。
            item: 建筑或单位标识（BUILDING/UNIT 时必填，支持类型字符串或数字 ID）。
            yield_type: 支付货币类型（GOLD / FAITH，默认 GOLD）。
            target_x: 目标地块 X 坐标（PLOT 时必填）。
            target_y: 目标地块 Y 坐标（PLOT 时必填）。
            confirm_token: 二次确认令牌；首次调用留空获取。
        """
        return await _invoke_dto_tool(
            "purchase_city_asset",
            runtime.purchase_city_asset(
                city_id=city_id,
                asset_kind=asset_kind,
                item=item,
                yield_type=yield_type,
                target_x=target_x,
                target_y=target_y,
                confirm_token=confirm_token,
            ),
        )

    @server.tool(name="set_city_production")
    async def set_city_production(
        city_id: int,
        order_category: OrderCategoryLiteral,
        item: str | int,
        clear_queue: bool = True,
    ) -> Any:
        """设置指定己方城市的当前生产项目或排产队列。

        参数：
            city_id: 己方城市 ID。
            order_category: 生产订单类别（BUILDING / UNIT / PROJECT / PROCESS）。
            item: 项目类型字符串或数字 ID。
            clear_queue: 是否清空原有队列（默认 True）。
        """
        return await _invoke_dto_tool(
            "set_city_production",
            runtime.set_city_production(
                city_id=city_id,
                order_category=order_category,
                item=item,
                clear_queue=clear_queue,
            ),
        )

    @server.tool(name="set_research_tech")
    async def set_research_tech(tech: str | int) -> Any:
        """选择当前研究科技或领取待选免费科技。

        参数：
            tech: 科技类型字符串（如 TECH_PHILOSOPHY）或数字 ID。
        """
        return await _invoke_dto_tool(
            "set_research_tech",
            runtime.set_research_tech(tech=tech),
        )

    @server.tool(name="adopt_policy")
    async def adopt_policy(
        target: str | int,
        target_category: PolicyTargetCategoryLiteral = "POLICY",
    ) -> Any:
        """开启社会政策分支或采纳具体政策/意识形态信条。

        参数：
            target: 政策或分支类型字符串或数字 ID。
            target_category: 目标类别（BRANCH 或 POLICY，默认 POLICY）。
        """
        return await _invoke_dto_tool(
            "adopt_policy",
            runtime.adopt_policy(target=target, target_category=target_category),
        )

    @server.tool(name="promote_unit")
    async def promote_unit(unit_id: int, promotion: str | int) -> Any:
        """为指定已获得足够经验的己方单位执行晋升或立即治疗。

        参数：
            unit_id: 己方单位 ID。
            promotion: 晋升类型字符串（如 PROMOTION_SHOCK_1）或数字 ID。
        """
        return await _invoke_dto_tool(
            "promote_unit",
            runtime.promote_unit(unit_id=unit_id, promotion=promotion),
        )

    @server.tool(name="end_turn")
    async def end_turn(
        auto_skip_ready_units: bool = False,
        confirm_token: str | None = None,
    ) -> Any:
        """提交结束当前玩家回合（强制两步 confirm_token 二次确认；LIVE 下自动吸收 1 帧 MISSION_SKIP 重试）。

        参数：
            auto_skip_ready_units: 是否自动跳过所有仍可行动的就绪单位（默认 False）。
            confirm_token: 二次确认令牌；首次调用留空获取阻塞预检与令牌。
        """
        return await _invoke_dto_tool(
            "end_turn",
            runtime.end_turn(
                auto_skip_ready_units=auto_skip_ready_units,
                confirm_token=confirm_token,
            ),
        )

    _register_v2_domain_tools(server, runtime)


def _register_v2_domain_tools(server: MCPServer, runtime: Civ5BridgeRuntime) -> None:
    """横向装配 M2-V2 常规对局业务域工具的唯一预留入口（严禁注册或引用 Oracle 通道）。

    为什么要这样做：
        将后续 `M2V2-WPA` ~ `M2V2-WPE` 的 5 个常规对局域（全图与单位任务、城市治理、
        宗教与意识形态、外交与城邦、BNW 世界系统）统一收口于本装配钩子，避免 `server.py`
        膨胀为巨石文件，同时以结构化边界永久隔离后台评判通道。
    """
    register_world_unit_tools(server, runtime, _invoke_dto_tool)
    register_city_gov_tools(server, runtime, _invoke_dto_tool)
    register_domestic_tools(server, runtime, _invoke_dto_tool)
    register_diplo_tools(server, runtime, _invoke_dto_tool)
    register_world_sys_tools(server, runtime, _invoke_dto_tool)


def create_civ5_mcp_server(
    runtime: Civ5BridgeRuntime,
    *,
    log_level: _LogLevelLiteral | None = None,
) -> MCPServer:
    """创建并装配注册了全部 18 个标准 MCP Tools 的 `MCPServer` 实例。

    参数：
        runtime: 双模运行时门面 `Civ5BridgeRuntime` 实例。
        log_level: 可选覆盖日志级别；为 `None` 时沿用 `runtime.config.log_level`。

    返回：
        已注册全部 18 个工具与 `SERVER_INSTRUCTIONS` 的 `MCPServer` 实例。
    """
    effective_log_level: _LogLevelLiteral = (
        log_level if log_level is not None else runtime.config.log_level
    )
    server = MCPServer(
        name=SERVER_NAME,
        instructions=SERVER_INSTRUCTIONS,
        log_level=effective_log_level,
    )
    _register_all_tools(server, runtime)
    return server


def run_civ5_mcp_server(
    runtime: Civ5BridgeRuntime,
    *,
    transport: Literal["stdio", "streamable-http"] | None = None,
    host: str | None = None,
    port: int | None = None,
    log_level: _LogLevelLiteral | None = None,
) -> None:
    """按指定传输协议启动 Civ5 MCP Server（支持 `stdio` 与 `streamable-http`）。

    参数：
        runtime: 双模运行时门面 `Civ5BridgeRuntime` 实例。
        transport: 传输协议（`"stdio"` 或 `"streamable-http"`）；为 `None` 时取配置值。
        host: `streamable-http` 监听主机；为 `None` 时取 `runtime.config.host`。
        port: `streamable-http` 监听端口；为 `None` 时取 `runtime.config.port`。
        log_level: 可选日志级别覆盖。
    """
    effective_transport = transport if transport is not None else runtime.config.transport
    if effective_transport not in ("stdio", "streamable-http"):
        raise ValueError(f"不支持的 MCP 传输协议: {effective_transport!r}")

    server = create_civ5_mcp_server(runtime, log_level=log_level)
    if effective_transport == "stdio":
        server.run(transport="stdio")
        return

    effective_host = host if host is not None else runtime.config.host
    effective_port = port if port is not None else runtime.config.port
    server.run(
        transport="streamable-http",
        host=effective_host,
        port=effective_port,
        streamable_http_path=STREAMABLE_HTTP_PATH,
    )


__all__: list[str] = [
    "SERVER_INSTRUCTIONS",
    "SERVER_NAME",
    "STREAMABLE_HTTP_PATH",
    "create_civ5_mcp_server",
    "run_civ5_mcp_server",
]
