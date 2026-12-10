"""Civ5 Agent Console 模块 4 编排器（`orchestrator`）包初始化入口。

模块职责：
    作为模块 4（基于 LangGraph 的三层指挥链编排引擎）的顶层命名空间，
    在 `M4-C0` 阶段仅承载轻量包骨架与后续 `ports.py` 跨包抽象契约导出。

依赖边界与关联红线（M4-R01 ~ M4-R08 / C0-D3）：
    - 仅允许使用 Python 标准库与 `civ5_agent_console.schemas.*`（以及同包 `ports.py` 的轻量抽象契约）；
    - 严禁急切导入 `langgraph`、`aiosqlite`、`mcp`、`openai`、`httpx`、`PIL` 或任何子包运行态实现；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`civ5_agent_console.llm_gateway.*`、`cli_console.*` 或任何 UI 框架；
    - 严禁调用 `print()`、直接访问 `sys.stdout` 或执行任何磁盘/网络 I/O。
"""

from __future__ import annotations

__all__: list[str] = []
