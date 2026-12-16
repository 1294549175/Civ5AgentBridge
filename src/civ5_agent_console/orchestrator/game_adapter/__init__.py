"""Civ5 Agent Console 模块 4 游戏适配器子包（`orchestrator.game_adapter`）统一导出入口。

模块职责：
    作为模块 4 三层指挥链中 **Layer 0（协议与翻译底座层）** 的公开聚合出口，把 M2
    `civ5-mcp` 的 MCP 传输细节与 JSON 载荷翻译为上层可直接消费的强类型契约：
    - `config`：`stdio` 与 `streamable-http` 双传输的不可变配置、运行期强校验与敏感明文提取；
    - `protocol`：`CallToolResult` 强类型解包、四类受控业务态分层、可自愈拒绝纠偏提示与
      不可自愈故障构造（全链路强制脱敏）；
    - `mcp_session`：单协程 Owner Task 双传输会话托管、串行请求队列、`FAULTED` 雪崩排空、
      显式 `reconnect()` 与跨 Task 幂等 `aclose()`。

    S1 冻结的 11 项 Layer 0 符号继续直接导出，`__all__` 保持原样以兼容星号导入。
    S2 的 32 项 Layer 1 符号支持显式导入与属性访问，首次使用时才加载对应子模块。
    S3（E7）的 4 项 Layer 2 公开符号（`create_game_adapter`、`GameAdapterBundle`、
    `DeterministicGameAdapter`、`AgentReadOnlyToolsAdapter`）同样支持显式导入与属性访问
    惰性加载，首次访问时才加载 `layer2_adapter` 子模块；既有 `__all__`、
    `LAYER_1_PUBLIC_EXPORTS` 与 `__dir__()` 的精确返回值保持不变。
    枚举公开名称不会触发渲染依赖，只有 `map_renderer.py` 可以直接导入 `PIL`。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R08 / S1-AC-01 / S1-AC-08）：
    - 仅允许重导出本包内公开符号，严禁直接、相对或动态导入 `mcp_server.*`、
      `PIL`、`langgraph`、`textual`、`cli_console.*` 或兄弟编排子包；
    - Layer 0 不依赖 Layer 1/2，Layer 1 不依赖 Layer 2，各层内部直接引用具体子模块；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`；
    - `civ5_agent_console`、`orchestrator` 与 `orchestrator.ports` 保持零急切加载本包，
      独立干净子进程导入本包后禁导包与 `PIL` 命中数为 0。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .config import (
    GameAdapterTransportConfig,
    McpTransportModeLiteral,
    StdioTransportConfig,
    StreamableHttpTransportConfig,
)
from .mcp_session import (
    McpSessionManager,
    McpSessionStateEnum,
)
from .protocol import (
    McpOutcomeKind,
    McpToolCallOutcome,
    build_adapter_fault_error,
    build_remediation_hint,
    unpack_mcp_tool_result,
)

__all__: list[str] = [
    # `config.py` 公开配置符号（4）
    "GameAdapterTransportConfig",
    "McpTransportModeLiteral",
    "StdioTransportConfig",
    "StreamableHttpTransportConfig",
    # `protocol.py` 公开解包与故障符号（5）
    "McpOutcomeKind",
    "McpToolCallOutcome",
    "build_adapter_fault_error",
    "build_remediation_hint",
    "unpack_mcp_tool_result",
    # `mcp_session.py` 公开会话管理符号（2）
    "McpSessionManager",
    "McpSessionStateEnum",
]

if TYPE_CHECKING:
    from .short_codes import (
        EntityKey as EntityKey,
        EntityObservation as EntityObservation,
        UpgradeBinding as UpgradeBinding,
        StickyShortCodeResolver as StickyShortCodeResolver,
        parse_entity_raw_id as parse_entity_raw_id,
    )
    from .digest import (
        DigestLimits as DigestLimits,
        build_scalar_digest as build_scalar_digest,
        build_unit_survival_snapshot as build_unit_survival_snapshot,
    )
    from .hex_geometry import (
        MapGeometry as MapGeometry,
        ViewportTransform as ViewportTransform,
        normalize_coord as normalize_coord,
        hex_distance as hex_distance,
        build_viewport as build_viewport,
        hex_center as hex_center,
        hex_vertices as hex_vertices,
        river_edge_segment as river_edge_segment,
        split_wrap_rect as split_wrap_rect,
    )
    from .map_legend import (
        VISUAL_SPEC_VERSION as VISUAL_SPEC_VERSION,
        VisualSpec as VisualSpec,
        BadgeStyle as BadgeStyle,
        BadgeShapeEnum as BadgeShapeEnum,
        RenderedViewMetadata as RenderedViewMetadata,
        get_visual_spec as get_visual_spec,
        build_static_legend_prompt as build_static_legend_prompt,
        build_dynamic_view_description as build_dynamic_view_description,
    )
    from .map_renderer import (
        TacticalOverlayInput as TacticalOverlayInput,
        RenderedMap as RenderedMap,
        render_map as render_map,
    )
    from .perception import (
        TurnPerceptionCache as TurnPerceptionCache,
        LocalMapResult as LocalMapResult,
        PerceptionServiceConfig as PerceptionServiceConfig,
        PerceptionService as PerceptionService,
    )
    from .layer2_adapter import (
        GameAdapterBundle as GameAdapterBundle,
        DeterministicGameAdapter as DeterministicGameAdapter,
        AgentReadOnlyToolsAdapter as AgentReadOnlyToolsAdapter,
        create_game_adapter as create_game_adapter,
    )

LAYER_1_PUBLIC_EXPORTS: tuple[str, ...] = (
    # short_codes.py
    "EntityKey",
    "EntityObservation",
    "UpgradeBinding",
    "StickyShortCodeResolver",
    "parse_entity_raw_id",
    # digest.py
    "DigestLimits",
    "build_scalar_digest",
    "build_unit_survival_snapshot",
    # hex_geometry.py
    "MapGeometry",
    "ViewportTransform",
    "normalize_coord",
    "hex_distance",
    "build_viewport",
    "hex_center",
    "hex_vertices",
    "river_edge_segment",
    "split_wrap_rect",
    # map_legend.py
    "VISUAL_SPEC_VERSION",
    "VisualSpec",
    "BadgeStyle",
    "BadgeShapeEnum",
    "RenderedViewMetadata",
    "get_visual_spec",
    "build_static_legend_prompt",
    "build_dynamic_view_description",
    # map_renderer.py
    "TacticalOverlayInput",
    "RenderedMap",
    "render_map",
    # perception.py
    "TurnPerceptionCache",
    "LocalMapResult",
    "PerceptionServiceConfig",
    "PerceptionService",
)


def __getattr__(name: str) -> object:
    """首次访问时用静态相对导入解析指定符号，缓存原对象以免重复分派。"""
    value: object
    match name:
        case "EntityKey":
            from .short_codes import EntityKey as value
        case "EntityObservation":
            from .short_codes import EntityObservation as value
        case "UpgradeBinding":
            from .short_codes import UpgradeBinding as value
        case "StickyShortCodeResolver":
            from .short_codes import StickyShortCodeResolver as value
        case "parse_entity_raw_id":
            from .short_codes import parse_entity_raw_id as value
        case "DigestLimits":
            from .digest import DigestLimits as value
        case "build_scalar_digest":
            from .digest import build_scalar_digest as value
        case "build_unit_survival_snapshot":
            from .digest import build_unit_survival_snapshot as value
        case "MapGeometry":
            from .hex_geometry import MapGeometry as value
        case "ViewportTransform":
            from .hex_geometry import ViewportTransform as value
        case "normalize_coord":
            from .hex_geometry import normalize_coord as value
        case "hex_distance":
            from .hex_geometry import hex_distance as value
        case "build_viewport":
            from .hex_geometry import build_viewport as value
        case "hex_center":
            from .hex_geometry import hex_center as value
        case "hex_vertices":
            from .hex_geometry import hex_vertices as value
        case "river_edge_segment":
            from .hex_geometry import river_edge_segment as value
        case "split_wrap_rect":
            from .hex_geometry import split_wrap_rect as value
        case "VISUAL_SPEC_VERSION":
            from .map_legend import VISUAL_SPEC_VERSION as value
        case "VisualSpec":
            from .map_legend import VisualSpec as value
        case "BadgeStyle":
            from .map_legend import BadgeStyle as value
        case "BadgeShapeEnum":
            from .map_legend import BadgeShapeEnum as value
        case "RenderedViewMetadata":
            from .map_legend import RenderedViewMetadata as value
        case "get_visual_spec":
            from .map_legend import get_visual_spec as value
        case "build_static_legend_prompt":
            from .map_legend import build_static_legend_prompt as value
        case "build_dynamic_view_description":
            from .map_legend import build_dynamic_view_description as value
        case "TacticalOverlayInput":
            from .map_renderer import TacticalOverlayInput as value
        case "RenderedMap":
            from .map_renderer import RenderedMap as value
        case "render_map":
            from .map_renderer import render_map as value
        case "TurnPerceptionCache":
            from .perception import TurnPerceptionCache as value
        case "LocalMapResult":
            from .perception import LocalMapResult as value
        case "PerceptionServiceConfig":
            from .perception import PerceptionServiceConfig as value
        case "PerceptionService":
            from .perception import PerceptionService as value
        case "create_game_adapter":
            from .layer2_adapter import create_game_adapter as value
        case "GameAdapterBundle":
            from .layer2_adapter import GameAdapterBundle as value
        case "DeterministicGameAdapter":
            from .layer2_adapter import DeterministicGameAdapter as value
        case "AgentReadOnlyToolsAdapter":
            from .layer2_adapter import AgentReadOnlyToolsAdapter as value
        case _:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """列出两层公开符号，让补全和反射无需提前加载感知及渲染模块。"""
    return sorted(set(__all__).union(LAYER_1_PUBLIC_EXPORTS))
