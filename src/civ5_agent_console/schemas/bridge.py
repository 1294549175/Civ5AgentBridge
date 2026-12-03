"""桥接健康诊断、双模热切换、跨回合同步与 SnapshotV2Document 共享 DTO 契约层。

模块职责：
    定义模块 1 桥接心跳（`bridge_heartbeat`）与连通性探针（`ping`），
    以及模块 2 MCP 工具 `get_bridge_status`、`load_turn_snapshot`、`switch_to_live`、
    `wait_for_next_turn` 与离线沙盘深度快照规范 `civ5_snapshot_v2` 的强类型数据契约。

依赖边界与关联红线（M2-R01 / M2-R04 / D-02 / D-03）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common`、`.game_state`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或 `civ5_agent_console.mcp_server.*`；
    - 严禁包含任何磁盘/网络 I/O、环境变量读取、全局可变运行态或业务逻辑；
    - `SnapshotV2Document.prev_handoff` 暂按 D-02 以 `dict[str, Any] | None` 兼容，不提前引入 M4/M5 DTO。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import Civ5BaseDTO, RuntimeMode
from .diplomacy import PendingDiploPromptDTO
from .game_state import (
    CityDetailDTO,
    EconomyDTO,
    EndTurnStatusDTO,
    EnemyUnitDTO,
    PolicyOptionsDTO,
    ResearchOptionsDTO,
    TurnOverviewDTO,
    UnitPromotionsDTO,
    UnitTacticalContextDTO,
)


class HeartbeatDTO(Civ5BaseDTO):
    """模块 1 `CAB_ExternalIO.WriteHeartbeat` 写入的 7 字段桥接心跳载荷。

    注意：`active_player` 在引擎未就绪或异常回退时可能为 `-1`（`CAB_Dispatcher.getActivePlayerID`），
    因此不施加 `ge=0` 约束。
    """

    turn: int = Field(default=0, ge=0)
    active_player: int = 0
    is_turn_active: bool = False
    status: str = "IDLE"
    turn_seq: int = Field(default=0, ge=0)
    last_req_id: int = Field(default=0, ge=0)
    clock_ms: int = Field(default=0, ge=0)


class PingResultDTO(Civ5BaseDTO):
    """模块 1 `ping` IPC 响应载荷（6 字段，对齐 `CAB_Dispatcher.RPC_HANDLERS.ping`）。"""

    pong: str
    turn: int = Field(default=0, ge=0)
    active_player: int = 0
    is_turn_active: bool = False
    status: str = "IDLE"
    turn_seq: int = Field(default=0, ge=0)


class BridgeStatusDTO(Civ5BaseDTO):
    """MCP 工具 `get_bridge_status` 返回的桥接健康与运行模式诊断快照。"""

    runtime_mode: RuntimeMode
    read_only: bool = False
    connected: bool = False
    active_session_id: str = ""
    turn_overview_auto_seq: int = Field(default=0, ge=0)
    db_path: str | None = None
    snapshot_path: str | None = None
    heartbeat: HeartbeatDTO | None = None
    ping: PingResultDTO | None = None
    end_turn_status: EndTurnStatusDTO | None = None


class LoadSnapshotResultDTO(Civ5BaseDTO):
    """MCP 工具 `load_turn_snapshot` 切入离线 `MOCK` 沙盘后返回的结果载荷。"""

    loaded: bool = True
    runtime_mode: Literal["MOCK"] = "MOCK"
    snapshot_path: str
    overview: TurnOverviewDTO


class SwitchModeResultDTO(Civ5BaseDTO):
    """MCP 工具 `switch_to_live` 热切换至《文明5》实机模式后的返回载荷。"""

    switched: bool = True
    runtime_mode: RuntimeMode = "LIVE"
    db_path: str
    ping: PingResultDTO | None = None


class NextTurnSyncResultDTO(Civ5BaseDTO):
    """MCP 工具 `wait_for_next_turn` 跨回合同步或 AI 外交弹窗唤醒后的返回载荷。

    说明：
        - 正常跨回合同步完成时：`synced=True`、`interrupted_by_diplo_prompt=False`、`overview` 非空；
        - AI 回合主动弹出领袖外交界面唤醒时：`synced=False`、`interrupted_by_diplo_prompt=True`、
          `pending_diplo_prompt` 携带挂起弹窗详情、`overview` 允许为 `None`。
    """

    synced: bool = True
    runtime_mode: RuntimeMode
    turn_seq: int = Field(default=0, ge=0)
    waited_ms: int = Field(default=0, ge=0)
    overview: TurnOverviewDTO | None = None
    interrupted_by_diplo_prompt: bool = False
    pending_diplo_prompt: PendingDiploPromptDTO | dict[str, Any] | None = None


class SnapshotV2Document(Civ5BaseDTO):
    """`civ5_snapshot_v2` / `civ5_snapshot_v3` 离线全量深度快照文档契约。

    契约来源：《模块2设计说明.md》§5.2、《模块2内部接口设计.md》§2.3 与 M2-V2 总纲 §3.2：
        兼容 EXP-05 战场真值字段（`initial_overview`、`map_tiles`、`hidden_fog_enemies`）、
        模块 2 V1 扩展内政/科研/政策/晋升/单兵上下文深度段，以及 V2 可选领域断点 `v2_extensions`。
    """

    schema_version: Literal["civ5_snapshot_v2", "civ5_snapshot_v3"] = "civ5_snapshot_v2"
    scenario_id: str = ""
    description: str = ""
    recorded_from_mode: RuntimeMode = "MOCK"
    recorded_at: str = ""
    sight_radius: int = Field(default=2, ge=1)
    prev_handoff: dict[str, Any] | None = None
    initial_overview: TurnOverviewDTO
    map_tiles: list[dict[str, Any]] = Field(default_factory=list)
    hidden_fog_enemies: list[EnemyUnitDTO] = Field(default_factory=list)
    economy: EconomyDTO | None = None
    city_details: dict[int, CityDetailDTO] = Field(default_factory=dict)
    research_options: ResearchOptionsDTO | None = None
    policy_options: PolicyOptionsDTO | None = None
    unit_promotions: dict[int, UnitPromotionsDTO] = Field(default_factory=dict)
    end_turn_status: EndTurnStatusDTO | None = None
    unit_contexts: dict[int, UnitTacticalContextDTO] = Field(default_factory=dict)
    war_teams: list[int] = Field(default_factory=list)
    v2_extensions: dict[str, Any] = Field(default_factory=dict)


__all__ = [
    "BridgeStatusDTO",
    "HeartbeatDTO",
    "LoadSnapshotResultDTO",
    "NextTurnSyncResultDTO",
    "PingResultDTO",
    "SnapshotV2Document",
    "SwitchModeResultDTO",
]
