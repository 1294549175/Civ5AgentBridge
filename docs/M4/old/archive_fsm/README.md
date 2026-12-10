# 旧版 M4 手写状态机设计归档说明（已废弃）

> [!WARNING]
> 本目录（`docs/M4/archive_fsm/`）存放 2026-12-07 ~ 2026-12-08 期间基于**手写状态机（`OrchestratorEngine + CognitiveAgentKernel`）**编制的旧版模块 4 设计文档，仅作历史演进留档备查，**后续开发会话严禁按本目录文档实施编码**。

## 当前有效基线与最新设计入口

1. **最新总体架构与模块 4（LangGraph 版）顶层规范**：请参阅 [`docs/02_软件总体设计说明书_V2.md`](../../02_软件总体设计说明书_V2.md)。
2. **保留有效的已落地前置能力档案**：
   * [`docs/M4/M4前置上下游整改方案.md`](../M4前置上下游整改方案.md)
   * [`docs/M4/docs/M4-P1工作计划.md`](../docs/M4-P1工作计划.md)（已在 M1/M2 落地第 58 项 IPC 与第 55 个 MCP 工具 `preview_unit_path`）
   * [`docs/M4/docs/M4-P2工作计划.md`](../docs/M4-P2工作计划.md) 与 [`docs/M4/docs/M4-P2阶段5整改清单.md`](../docs/M4-P2阶段5整改清单.md)（已在 `llm_gateway` 落地多模态与双轨 Tool 底层通信能力，供新版 M4 `ModelFactory` 薄封装复用）
