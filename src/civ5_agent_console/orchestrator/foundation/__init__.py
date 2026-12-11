"""Civ5 Agent Console 模块 4 基础支撑子包（`orchestrator.foundation`）统一导出入口。

模块职责：
    作为 `orchestrator/foundation/` 子包的公开聚合出口，按阶段渐进重导出已落地的基础支撑实现类：
    - S1 阶段：导出 `MediaAssetStore`（实现 `MediaAssetStorePort`）；
    - S2 阶段：导出 `HandoffStore`（实现 `HandoffStorePort`）；
    - S3 阶段：导出 `TrajectoryLogger`（实现 `TrajectoryLoggerPort` + 幂等异步 `aclose()`）；
    - 后续阶段（S4）将追加导出 `ModelFactory` 与 `ModelFactoryConfig`。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R08 / AC-02）：
    - 仅允许重导出本包内公开实现类，严禁直接、相对或动态导入 `mcp`、`mcp_server.*`、
      `langgraph`、`PIL`、`textual`、`cli_console.*` 或兄弟编排子包；
    - S1 ~ S3 阶段严禁急切导入 `llm_gateway.*` 或任何重依赖；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`。
"""

from __future__ import annotations

from .handoff_store import HandoffStore
from .media_asset_store import MediaAssetStore
from .trajectory_logger import TrajectoryLogger

__all__: list[str] = [
    "HandoffStore",
    "MediaAssetStore",
    "TrajectoryLogger",
]
