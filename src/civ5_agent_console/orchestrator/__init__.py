"""Civ5 Agent Console 模块 4 编排器（`orchestrator`）包初始化入口。

模块职责：
    作为模块 4（基于 LangGraph 的三层指挥链编排引擎）的顶层命名空间，
    在 `M4-C0` 阶段统一重导出 `orchestrator.ports` 中的全部跨包抽象端口、回调委托类型别名、
    脱敏工具与分层领域异常契约，供四大无头子包与外部交互壳零耦合引用。

依赖边界与关联红线（M4-R01 ~ M4-R08 / C0-D3 / AC-02 / AC-03）：
    - 仅允许使用 Python 标准库、`civ5_agent_console.schemas.*` 及同包 `ports.py` 的轻量抽象契约；
    - 严禁急切导入 `langgraph`、`aiosqlite`、`mcp`、`openai`、`httpx`、`PIL` 或任何子包运行态实现；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`civ5_agent_console.llm_gateway.*`、`cli_console.*` 或任何 UI 框架；
    - 严禁调用 `print()`、直接访问 `sys.stdout` 或执行任何磁盘/网络 I/O。
"""

from __future__ import annotations

from .ports import (
    REDACTED_PLACEHOLDER,
    AgentGraphBuilderPort,
    AgentReadOnlyToolsPort,
    Civ5OrchestratorError,
    ControlPlaneFacadePort,
    DeterministicGamePort,
    EventSubscriberStream,
    GameAdapterFaultError,
    GateInterruptMismatchError,
    HandoffStorePort,
    LlmCancelScopePort,
    LlmCancelTrigger,
    MediaAssetNotFoundError,
    MediaAssetStorePort,
    ModelFactoryPort,
    OrchestratorConfigError,
    OrchestratorEventSinkPort,
    RuntimeControlPort,
    ShortCodeResolverPort,
    StreamEventCallback,
    TrajectoryLoggerPort,
    redact_orchestrator_secrets,
)

__all__: list[str] = [
    # 回调委托类型别名（3）
    "EventSubscriberStream",
    "LlmCancelTrigger",
    "StreamEventCallback",
    # 脱敏常量与助手（2）
    "REDACTED_PLACEHOLDER",
    "redact_orchestrator_secrets",
    # 跨包统一异常体系（5）
    "Civ5OrchestratorError",
    "GameAdapterFaultError",
    "GateInterruptMismatchError",
    "MediaAssetNotFoundError",
    "OrchestratorConfigError",
    # foundation 端口（4）
    "HandoffStorePort",
    "MediaAssetStorePort",
    "ModelFactoryPort",
    "TrajectoryLoggerPort",
    # game_adapter 端口（3）
    "AgentReadOnlyToolsPort",
    "DeterministicGamePort",
    "ShortCodeResolverPort",
    # agent_graph 端口（1）
    "AgentGraphBuilderPort",
    # control_plane 端口（4）
    "ControlPlaneFacadePort",
    "LlmCancelScopePort",
    "OrchestratorEventSinkPort",
    "RuntimeControlPort",
]
