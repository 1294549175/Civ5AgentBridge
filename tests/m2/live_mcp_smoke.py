# -*- coding: utf-8 -*-
"""真机《文明5：BNW》+ IGE LIVE 全工具双档 MCP 冒烟验收驱动脚本（`tests/m2/live_mcp_smoke.py`）。

模块职责：
    面向《文明5：美丽新世界》（BNW v1.0.3.279）+ IGE 正式部署态或离线模拟 Lua 桩，
    以真实 MCP `stdio` 子进程客户端（`mcp.client.stdio.stdio_client` + `ClientSession`）
    与运维 CLI 子进程驱动全链路冒烟验收，严格落实 D-03 双档安全策略：
    1. 默认安全档（零写副作用）：
       - Check Group A：MCP 握手信息与 18 个标准工具签名/必填参数 Schema 核验；
       - Check Group B：运维 CLI 三诊断（`status`、`diag-chunk` 36KB 多字节分片严检、`snapshot`）；
       - Check Group C：全量只读 MCP Tools、`save_turn_snapshot`、`load_turn_snapshot`（切入 MOCK）
         与 `switch_to_live`（热切回 LIVE）；
       - Check Group D：高危写动作（`purchase_city_asset`、`end_turn`、`execute_unit_step` 宣战）
         首次调用签发 `ConfirmRequiredDTO` 拦截验证，以及非法参数返回 `isError=True` +
         `ToolErrorDTO` JSON（零堆栈泄露）协议报错校验；
    2. 全量写验证档（显式传入 `--execute-writes`，面向专用 IGE 测试档）：
       - Check Group E：基于当前局面动态探测合法目标执行写动作（单位动作、城防炮击、
         城市设产、科研设定、社会政策、单位晋升、可负担资产两步购买核销、可选宣战验证），
         并完成 `end_turn(auto_skip_ready_units=True)` 两步核销 + `wait_for_next_turn` 跨回合闭环。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / M2-R05 / D-03）：
    - 仅允许依赖 Python 标准库、`mcp`、`civ5_agent_console.schemas` 与
      `civ5_agent_console.mcp_server.config`；
    - 严禁导入或访问 `OfflineCiv5Sandbox` 及任何战争迷雾内部私有属性；
    - 严禁硬编码玩家用户名路径、特定城市/单位 ID 或棋盘坐标，全部基于实时态势动态探测。

使用示例：
    python Civ5AgentBridge/tests/m2/live_mcp_smoke.py
    python Civ5AgentBridge/tests/m2/live_mcp_smoke.py --live-db path/to/db --json-report report.json
    python Civ5AgentBridge/tests/m2/live_mcp_smoke.py --execute-writes --next-turn-timeout 90
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import TYPE_CHECKING, Any, Literal

# 兼容在未以 editable 方式安装到全局环境时，直接执行脚本也能切入 .venv 并导入包
_THIS_FILE = Path(__file__).resolve()
_PROJECT_ROOT = _THIS_FILE.parents[2]
_SRC_ROOT = _PROJECT_ROOT / "src"
_VENV_DIR = _PROJECT_ROOT / ".venv"

if TYPE_CHECKING:
    from mcp import ClientSession
    from civ5_agent_console.schemas import (
        CityDetailDTO,
        ToolErrorDTO,
        TurnOverviewDTO,
        UnitTacticalContextDTO,
    )


def _configure_stdio() -> None:
    """在非 UTF-8 或管道环境下启用 UTF-8 与容错替换，避免 Windows GBK 编码崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                is_utf8 = (getattr(stream, "encoding", None) or "").lower().replace("-", "") == "utf8"
                if not is_utf8:
                    reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError):
                pass


def _find_venv_python() -> Path | None:
    """定位 `Civ5AgentBridge/.venv` 内的 Python 解释器路径。"""
    for candidate in (
        _VENV_DIR / "Scripts" / "python.exe",
        _VENV_DIR / "bin" / "python",
    ):
        if candidate.is_file():
            return candidate
    return None


def _in_target_venv() -> bool:
    """判断当前进程是否已运行在目标 `Civ5AgentBridge/.venv` 虚拟环境中。"""
    try:
        return Path(sys.prefix).resolve() == _VENV_DIR.resolve()
    except OSError:
        return False


def _ensure_venv(argv: Sequence[str] | None) -> int | None:
    """若当前未运行于 `.venv`，则自动拉起 `.venv` Python 重新执行自身并返回退出码。"""
    if _in_target_venv():
        return None
    venv_python = _find_venv_python()
    if venv_python is None:
        sys.stderr.write(
            f"[错误] 未找到目标虚拟环境 {_VENV_DIR}，请先创建并安装依赖：\n"
            f'  python -m venv "{_VENV_DIR}"\n'
            f'  "{_VENV_DIR / "Scripts" / "python.exe"}" -m pip install -e ".[dev]"\n'
        )
        return 2
    cmd = [
        str(venv_python),
        str(_THIS_FILE),
        *(list(sys.argv[1:]) if argv is None else list(argv)),
    ]
    return subprocess.run(cmd).returncode


def _load_runtime_deps() -> None:
    """在确认已进入目标 `.venv` 后加载 `mcp` 与 `civ5_agent_console` 依赖。"""
    if str(_SRC_ROOT) not in sys.path:
        sys.path.insert(0, str(_SRC_ROOT))

    global ClientSession, StdioServerParameters, stdio_client
    global resolve_default_live_db_path, resolve_default_snapshots_dir, resolve_repo_root
    global ActionExecutionResultDTO, AdoptPolicyResultDTO, BridgeStatusDTO
    global CityAttackResultDTO, CityCitizensDTO, CityDetailDTO
    global CityProductionOptionsDTO, CityStatesOverviewDTO, ConfirmRequiredDTO
    global CultureTourismOverviewDTO, DiplomacyOverviewDTO, EmpireIntelDTO
    global EndTurnResultDTO, EspionageOverviewDTO, ExploredMapDTO
    global GameMetadataDTO, IdeologyAndSpecialChoicesDTO, LoadSnapshotResultDTO
    global ManageCityCitizensResultDTO, NextTurnSyncResultDTO, NotificationsDTO
    global OracleAuditRecordDTO, PendingCityCaptureDTO, PendingDiploPromptDTO
    global ProgressionOptionsDTO, PromoteUnitResultDTO, PurchaseItemResultDTO
    global PurchasePlotResultDTO, ReligionOverviewDTO, RespondDiploPromptResultDTO
    global SetFaithPurchasePrefResultDTO, SetProductionResultDTO, SetResearchResultDTO
    global SnapshotV2Document, SwitchModeResultDTO, TechTreeDTO
    global ToolErrorDTO, TradeRoutesOverviewDTO, TurnOverviewDTO
    global UnitTacticalContextDTO, VictoryDemographicsDTO, WorldCongressOverviewDTO

    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    from civ5_agent_console.mcp_server.config import (
        resolve_default_live_db_path,
        resolve_default_snapshots_dir,
        resolve_repo_root,
    )
    from civ5_agent_console.schemas import (
        ActionExecutionResultDTO,
        AdoptPolicyResultDTO,
        BridgeStatusDTO,
        CityAttackResultDTO,
        CityCitizensDTO,
        CityDetailDTO,
        CityProductionOptionsDTO,
        CityStatesOverviewDTO,
        ConfirmRequiredDTO,
        CultureTourismOverviewDTO,
        DiplomacyOverviewDTO,
        EmpireIntelDTO,
        EndTurnResultDTO,
        EspionageOverviewDTO,
        ExploredMapDTO,
        GameMetadataDTO,
        IdeologyAndSpecialChoicesDTO,
        LoadSnapshotResultDTO,
        ManageCityCitizensResultDTO,
        NextTurnSyncResultDTO,
        NotificationsDTO,
        OracleAuditRecordDTO,
        PendingCityCaptureDTO,
        PendingDiploPromptDTO,
        ProgressionOptionsDTO,
        PromoteUnitResultDTO,
        PurchaseItemResultDTO,
        PurchasePlotResultDTO,
        ReligionOverviewDTO,
        RespondDiploPromptResultDTO,
        SetFaithPurchasePrefResultDTO,
        SetProductionResultDTO,
        SetResearchResultDTO,
        SnapshotV2Document,
        SwitchModeResultDTO,
        TechTreeDTO,
        ToolErrorDTO,
        TradeRoutesOverviewDTO,
        TurnOverviewDTO,
        UnitTacticalContextDTO,
        VictoryDemographicsDTO,
        WorldCongressOverviewDTO,
    )

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE_ERROR = 2

EXPECTED_SERVER_NAME = "civ5-agent-bridge"

# 与 M2-V2 永久固定 54 个标准 MCP 工具严格对齐的名称及最小必填参数集（严禁含 Oracle）
EXPECTED_54_TOOL_REQUIRED: dict[str, list[str]] = {
    # V1 基线（18 项）
    "get_turn_overview": [],
    "get_unit_context_and_candidates": ["unit_id"],
    "execute_unit_step": ["unit_id", "action_type", "target_x", "target_y"],
    "save_turn_snapshot": ["tag"],
    "load_turn_snapshot": ["snapshot_path"],
    "get_bridge_status": [],
    "switch_to_live": [],
    "wait_for_next_turn": [],
    "get_empire_intel": [],
    "get_city_detail": ["city_id"],
    "get_progression_options": [],
    "execute_city_attack": ["city_id", "target_x", "target_y"],
    "purchase_city_asset": ["city_id", "asset_kind"],
    "set_city_production": ["city_id", "order_category", "item"],
    "set_research_tech": ["tech"],
    "adopt_policy": ["target"],
    "promote_unit": ["unit_id", "promotion"],
    "end_turn": [],
    # M2V2-WPA（+5 项）
    "get_game_metadata": [],
    "get_explored_map": [],
    "get_notifications": [],
    "get_tech_tree": [],
    "execute_unit_mission": ["unit_id", "mission_category"],
    # M4-P1（+1 项）
    "preview_unit_path": ["unit_id", "targets"],
    # M2V2-WPB（+7 项）
    "get_city_production_options": ["city_id"],
    "get_city_citizens": ["city_id"],
    "get_pending_city_capture": [],
    "resolve_city_capture": ["decision"],
    "manage_city_status": ["city_id", "action"],
    "manage_city_citizens": ["city_id", "operation"],
    "manage_city_queue_and_buildings": ["city_id", "operation"],
    # M2V2-WPC（+8 项）
    "get_religion_overview": [],
    "get_ideology_and_special_choices": [],
    "found_pantheon": ["belief"],
    "found_or_enhance_religion": ["mode"],
    "set_faith_purchase_preference": ["purchase_type"],
    "choose_ideology": [],
    "choose_free_great_person": ["unit_type"],
    "choose_archaeology_action": ["choice"],
    # M2V2-WPD（+7 项）
    "get_diplomacy_overview": [],
    "get_pending_diplo_prompt": [],
    "get_city_states_overview": [],
    "propose_or_execute_deal": ["target_player_id", "deal_spec"],
    "execute_diplomacy_action": ["target_player_id", "action_type"],
    "respond_to_diplo_prompt": ["response_action"],
    "execute_city_state_action": ["minor_player_id", "action_type"],
    # M2V2-WPE（+9 项，累计 54 项）
    "get_trade_routes_overview": [],
    "get_espionage_overview": [],
    "get_world_congress_overview": [],
    "get_culture_and_tourism_overview": [],
    "get_victory_and_demographics": [],
    "manage_trade_unit": ["unit_id", "operation"],
    "manage_espionage": ["operation"],
    "execute_world_congress_action": ["operation"],
    "manage_great_works": ["operation"],
}


@dataclass(slots=True)
class CheckRecord:
    """单条冒烟检查项的执行结果记录。"""

    group: str
    name: str
    status: Literal["PASS", "FAIL", "SKIPPED"]
    elapsed_ms: float
    detail: str = ""


class SmokeRecorder:
    """冒烟测试结果收集器，负责统计计数、导出结构化 JSON 报告与可读中文摘要。"""

    def __init__(self) -> None:
        self.records: list[CheckRecord] = []
        self.created_snapshots: list[str] = []

    def record(
        self,
        group: str,
        name: str,
        status: Literal["PASS", "FAIL", "SKIPPED"],
        elapsed_ms: float,
        detail: str = "",
    ) -> None:
        """记录一条检查结果并实时输出简洁进度行。"""
        entry = CheckRecord(
            group=group,
            name=name,
            status=status,
            elapsed_ms=round(elapsed_ms, 2),
            detail=detail,
        )
        self.records.append(entry)
        suffix = f" — {detail}" if detail else ""
        sys.stdout.write(f"  [{status:<7}] [{group}] {name} ({entry.elapsed_ms:.1f} ms){suffix}\n")
        sys.stdout.flush()

    @property
    def pass_count(self) -> int:
        """统计通过项数量。"""
        return sum(1 for item in self.records if item.status == "PASS")

    @property
    def fail_count(self) -> int:
        """统计失败项数量。"""
        return sum(1 for item in self.records if item.status == "FAIL")

    @property
    def skip_count(self) -> int:
        """统计跳过项数量。"""
        return sum(1 for item in self.records if item.status == "SKIPPED")

    def to_report_dict(self, meta: dict[str, Any]) -> dict[str, Any]:
        """生成可落盘的完整结构化 JSON 报告字典。"""
        return {
            "meta": {
                **meta,
                "created_snapshots": list(self.created_snapshots),
                "total_checks": len(self.records),
                "pass_count": self.pass_count,
                "fail_count": self.fail_count,
                "skip_count": self.skip_count,
            },
            "checks": [asdict(item) for item in self.records],
        }

    def format_summary(self, meta: dict[str, Any]) -> str:
        """渲染人类可读的冒烟验收总结报告。"""
        lines = [
            "================ Civ5 MCP LIVE 冒烟验收汇总 ================",
            f"运行模式档位: {'FULL_WRITES (--execute-writes)' if meta.get('execute_writes') else 'SAFE_READ_ONLY (默认安全档)'}",
            f"目标数据库:   {meta.get('live_db_path')}",
            f"快照目录:     {meta.get('snapshots_dir')}",
            f"检查统计:     PASS={self.pass_count}, FAIL={self.fail_count}, SKIPPED={self.skip_count} (总计 {len(self.records)})",
            f"总耗时:       {meta.get('elapsed_ms', 0.0):.1f} ms",
        ]
        if self.created_snapshots:
            lines.append("本次新建快照:")
            for snap in self.created_snapshots:
                lines.append(f"  - {snap}")
        if self.fail_count > 0:
            lines.append("失败明细:")
            for item in self.records:
                if item.status == "FAIL":
                    lines.append(f"  * [{item.group}] {item.name}: {item.detail}")
        lines.append("============================================================")
        return "\n".join(lines)


async def _run_check(
    recorder: SmokeRecorder,
    group: str,
    name: str,
    fn: Callable[[], Awaitable[str]],
) -> Any:
    """统一计时并捕获单条检查异常，防止单项失败阻断全量验收报告采集。"""
    started = time.perf_counter()
    try:
        detail = await fn()
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        recorder.record(group, name, "FAIL", elapsed_ms, f"{type(exc).__name__}: {exc}")
        return None
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    recorder.record(group, name, "PASS", elapsed_ms, detail)
    return True


def _extract_text(result: Any) -> str:
    """从 MCP `CallToolResult` 提取首段文本内容。"""
    content = getattr(result, "content", None)
    if not content:
        raise AssertionError(f"期望非空 content，实际收到 {result!r}")
    first = content[0]
    text = getattr(first, "text", None)
    if not isinstance(text, str):
        raise AssertionError(f"期望 TextContent.text 为 str，实际收到 {first!r}")
    return text


async def _call_json_tool(
    session: ClientSession,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """调用返回 JSON 字典的 MCP 工具并断言协议层 `is_error=False`。"""
    result = await session.call_tool(tool_name, arguments or {})
    text = _extract_text(result)
    if result.is_error:
        raise AssertionError(f"工具 {tool_name} 返回协议错误 isError=True: {text}")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise AssertionError(f"工具 {tool_name} 期望返回 JSON 对象，实际收到 {type(data).__name__}")
    return data


async def _call_str_tool(
    session: ClientSession,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> str:
    """调用返回纯字符串的 MCP 工具（如 `save_turn_snapshot`）并断言 `is_error=False`。"""
    result = await session.call_tool(tool_name, arguments or {})
    text = _extract_text(result)
    if result.is_error:
        raise AssertionError(f"工具 {tool_name} 返回协议错误 isError=True: {text}")
    if not text.strip():
        raise AssertionError(f"工具 {tool_name} 返回了空字符串")
    return text


async def _call_error_tool(
    session: ClientSession,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> ToolErrorDTO:
    """调用预期报错的 MCP 工具并校验 `is_error=True` 与 `ToolErrorDTO` 载荷（零堆栈泄露）。"""
    result = await session.call_tool(tool_name, arguments or {})
    text = _extract_text(result)
    if not result.is_error:
        raise AssertionError(f"工具 {tool_name} 期望返回 isError=True，实际成功返回: {text}")
    dto = ToolErrorDTO.model_validate_json(text)
    if "Traceback" in dto.message:
        raise AssertionError(f"工具 {tool_name} 错误消息泄露了 Traceback: {dto.message}")
    return dto


def _resolve_cli_command() -> list[str]:
    """解析 `civ5-mcp` 运维 CLI 命令列表，优先使用 `.venv` 下可执行文件。"""
    for candidate in (
        _VENV_DIR / "Scripts" / "civ5-mcp.exe",
        _VENV_DIR / "bin" / "civ5-mcp",
    ):
        if candidate.is_file():
            return [str(candidate)]
    return [sys.executable, "-m", "civ5_agent_console.mcp_server"]


def _build_subprocess_env() -> dict[str, str]:
    """构造带 `PYTHONPATH` 与 UTF-8 IO 编码的子进程环境变量。"""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    src_str = str(_SRC_ROOT)
    env["PYTHONPATH"] = f"{src_str}{os.pathsep}{existing}" if existing else src_str
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _run_cli_json(cli_cmd: list[str], args: list[str], timeout_sec: float) -> dict[str, Any]:
    """同步运行 `civ5-mcp` 子命令并解析 stdout 纯 JSON 输出，非零退出码即抛异常。"""
    proc = subprocess.run(
        [*cli_cmd, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(_PROJECT_ROOT),
        env=_build_subprocess_env(),
        timeout=max(10.0, timeout_sec + 10.0),
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"CLI 命令退出码={proc.returncode}, stdout={proc.stdout!r}, stderr={proc.stderr!r}"
        )
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise AssertionError(f"CLI 未返回 JSON 对象: {proc.stdout!r}")
    return data


async def _run_group_a(session: ClientSession, recorder: SmokeRecorder) -> None:
    """Check Group A：核验 MCP 握手元信息与 18 个标准工具签名契约。"""
    init_res = await session.initialize()

    async def _check_handshake() -> str:
        server_name = init_res.server_info.name if init_res.server_info else ""
        if server_name != EXPECTED_SERVER_NAME:
            raise AssertionError(f"server_info.name={server_name!r} != {EXPECTED_SERVER_NAME!r}")
        if not (init_res.instructions and init_res.instructions.strip()):
            raise AssertionError("initialize.instructions 为空")
        return f"server={server_name}, instructions_len={len(init_res.instructions)}"

    await _run_check(recorder, "A", "mcp_initialize_handshake", _check_handshake)

    async def _check_list_tools() -> str:
        tools_res = await session.list_tools()
        tools_by_name = {tool.name: tool for tool in tools_res.tools}
        expected_names = set(EXPECTED_54_TOOL_REQUIRED.keys())
        actual_names = set(tools_by_name.keys())
        if "get_oracle_eval_snapshot" in actual_names or any(
            "oracle" in name.lower() for name in actual_names
        ):
            raise AssertionError(f"严重防作弊红线违规：tools/list 暴露了 Oracle 工具: {sorted(actual_names)}")
        if len(tools_res.tools) != 55 or actual_names != expected_names:
            raise AssertionError(
                f"工具列表不匹配: count={len(tools_res.tools)}, "
                f"missing={sorted(expected_names - actual_names)}, "
                f"extra={sorted(actual_names - expected_names)}"
            )
        for tool_name, exp_required in EXPECTED_54_TOOL_REQUIRED.items():
            schema = tools_by_name[tool_name].input_schema
            actual_required = schema.get("required", [])
            if actual_required != exp_required:
                raise AssertionError(
                    f"工具 {tool_name} required 不匹配: {actual_required!r} != {exp_required!r}"
                )
        return "55/55 标准工具名、必填 Schema 精确匹配且零 Oracle 暴露"

    await _run_check(recorder, "A", "list_tools_54_contract_zero_oracle", _check_list_tools)


async def _run_group_b(
    recorder: SmokeRecorder,
    *,
    cli_cmd: list[str],
    live_db_path: Path,
    snapshots_dir: Path,
    rpc_timeout: float,
) -> None:
    """Check Group B：通过独立子进程执行 `status`、`diag-chunk`、`snapshot` 三大运维 CLI。"""

    async def _check_status_cli() -> str:
        data = await asyncio.to_thread(
            _run_cli_json,
            cli_cmd,
            [
                "status",
                "--live-db",
                str(live_db_path),
                "--rpc-timeout",
                str(rpc_timeout),
                "--json",
            ],
            rpc_timeout,
        )
        if not data.get("connected"):
            raise AssertionError(f"status connected=False: {data!r}")
        if data.get("runtime_mode") != "LIVE":
            raise AssertionError(f"status runtime_mode={data.get('runtime_mode')!r}")
        if not data.get("heartbeat") or not data.get("ping"):
            raise AssertionError("status 缺少 heartbeat 或 ping 字段")
        hb = data["heartbeat"]
        return (
            f"turn={hb.get('turn')}, seq={data.get('turn_overview_auto_seq')}, "
            f"rtt={data.get('elapsed_ms')}ms"
        )

    await _run_check(recorder, "B", "cli_status_json", _check_status_cli)

    async def _check_diag_chunk_cli() -> str:
        data = await asyncio.to_thread(
            _run_cli_json,
            cli_cmd,
            [
                "diag-chunk",
                "--live-db",
                str(live_db_path),
                "--bytes",
                "36000",
                "--rpc-timeout",
                str(rpc_timeout),
                "--json",
            ],
            rpc_timeout,
        )
        if not data.get("ok"):
            raise AssertionError(f"diag-chunk ok=False: failures={data.get('failures')!r}")
        if data.get("generated_len") != 36000 or data.get("response_blob_bytes") != 36000:
            raise AssertionError(
                f"字节数异常: generated={data.get('generated_len')}, blob={data.get('response_blob_bytes')}"
            )
        resp_errs = data.get("response_audit", {}).get("strict_chunk_errors", [])
        req_errs = data.get("request_audit", {}).get("strict_chunk_errors", [])
        if resp_errs or req_errs:
            raise AssertionError(f"严检存在分片错误: resp={resp_errs!r}, req={req_errs!r}")
        return (
            f"36000B 往返无损, req_chunks={data['request_audit']['chunk_count']}, "
            f"resp_chunks={data['response_audit']['chunk_count']}, rtt={data.get('rtt_ms')}ms"
        )

    await _run_check(recorder, "B", "cli_diag_chunk_36kb", _check_diag_chunk_cli)

    async def _check_snapshot_cli() -> str:
        data = await asyncio.to_thread(
            _run_cli_json,
            cli_cmd,
            [
                "snapshot",
                "--tag",
                "live_smoke_cli",
                "--live-db",
                str(live_db_path),
                "--snapshots-dir",
                str(snapshots_dir),
                "--rpc-timeout",
                str(rpc_timeout),
                "--json",
            ],
            rpc_timeout,
        )
        if not data.get("saved"):
            raise AssertionError(f"snapshot saved=False: {data!r}")
        snap_path = Path(str(data["snapshot_path"]))
        if not snap_path.is_file():
            raise AssertionError(f"快照文件不存在: {snap_path}")
        doc = SnapshotV2Document.model_validate_json(snap_path.read_text(encoding="utf-8"))
        recorder.created_snapshots.append(str(snap_path))
        return f"saved={snap_path.name}, turn={doc.initial_overview.turn_number}"

    await _run_check(recorder, "B", "cli_snapshot_save", _check_snapshot_cli)

    async def _check_oracle_cli_default_closed() -> str:
        audit_path = snapshots_dir / f"live_smoke_oracle_audit_{int(time.time() * 1000)}.jsonl"
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                [
                    *cli_cmd,
                    "oracle-snapshot",
                    "--live-db",
                    str(live_db_path),
                    "--audit-log",
                    str(audit_path),
                    "--rpc-timeout",
                    str(rpc_timeout),
                    "--json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(_PROJECT_ROOT),
                env=_build_subprocess_env(),
                timeout=max(10.0, rpc_timeout + 10.0),
            )
            if proc.returncode == 0:
                raise AssertionError(
                    "期望 M1 默认闭锁态拒绝 oracle-snapshot 并返回非零退出码，实际返回 0"
                )
            if not audit_path.is_file():
                raise AssertionError(f"oracle-snapshot 未强制落盘审计日志: {audit_path}")
            lines = [ln for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if not lines:
                raise AssertionError("审计日志文件为空")
            rec = OracleAuditRecordDTO.model_validate_json(lines[-1])
            if rec.outcome != "DISABLED_BY_M1":
                raise AssertionError(f"期望审计 outcome='DISABLED_BY_M1'，实际 {rec.outcome!r}")
            return f"exit={proc.returncode}, audit_outcome={rec.outcome}, latency={rec.latency_ms:.1f}ms"
        finally:
            if audit_path.exists():
                try:
                    audit_path.unlink()
                except OSError:
                    pass

    await _run_check(recorder, "B", "cli_oracle_snapshot_default_closed", _check_oracle_cli_default_closed)


async def _run_group_c(
    session: ClientSession,
    recorder: SmokeRecorder,
    *,
    live_db_path: Path,
) -> dict[str, Any]:
    """Check Group C：执行全量只读 MCP Tools、快照采集与 `MOCK`/`LIVE` 热切换验证。"""
    context: dict[str, Any] = {
        "overview": None,
        "city_detail": None,
        "progression": None,
        "unit_contexts": {},
        "unit_promotions": {},
        "mcp_snapshot_path": None,
    }

    async def _check_bridge_status() -> str:
        dto = BridgeStatusDTO.model_validate(
            await _call_json_tool(session, "get_bridge_status", {"include_end_turn_status": True})
        )
        if dto.runtime_mode != "LIVE" or not dto.connected:
            raise AssertionError(f"期望 LIVE 已连接，实际 mode={dto.runtime_mode}, connected={dto.connected}")
        return f"mode={dto.runtime_mode}, seq={dto.turn_overview_auto_seq}, read_only={dto.read_only}"

    await _run_check(recorder, "C", "get_bridge_status", _check_bridge_status)

    async def _check_turn_overview() -> str:
        dto = TurnOverviewDTO.model_validate(await _call_json_tool(session, "get_turn_overview", {}))
        context["overview"] = dto
        return (
            f"turn={dto.turn_number}, civ={dto.player_civ}, "
            f"units={len(dto.our_units)}, cities={len(dto.our_cities)}, enemies={len(dto.visible_enemies)}"
        )

    await _run_check(recorder, "C", "get_turn_overview", _check_turn_overview)

    async def _check_empire_intel() -> str:
        for scope in ("ALL", "ECONOMY", "VISIBILITY"):
            dto = EmpireIntelDTO.model_validate(
                await _call_json_tool(
                    session,
                    "get_empire_intel",
                    {"scope": scope, "include_details": scope != "VISIBILITY"},
                )
            )
            if scope in ("ALL", "ECONOMY") and dto.economy is None:
                raise AssertionError(f"scope={scope} 时 economy 不应为 None")
            if scope in ("ALL", "VISIBILITY") and dto.visibility is None:
                raise AssertionError(f"scope={scope} 时 visibility 不应为 None")
        return "ALL(include_details=True) / ECONOMY / VISIBILITY 三档校验通过"

    await _run_check(recorder, "C", "get_empire_intel_scopes", _check_empire_intel)

    # ---------- M2-V2 WPA~WPE 全量无实体 ID 只读接口（15 项） ----------
    async def _check_game_metadata() -> str:
        dto = GameMetadataDTO.model_validate(await _call_json_tool(session, "get_game_metadata", {}))
        return f"map={dto.map_width}x{dto.map_height}, era={dto.current_era}, speed={dto.game_speed}"

    await _run_check(recorder, "C", "get_game_metadata", _check_game_metadata)

    async def _check_explored_map() -> str:
        dto = ExploredMapDTO.model_validate(
            await _call_json_tool(session, "get_explored_map", {"page": 1, "page_size": 50})
        )
        return f"revealed={dto.revealed_total}/{dto.total_plots}, page_tiles={len(dto.tiles)}"

    await _run_check(recorder, "C", "get_explored_map", _check_explored_map)

    async def _check_notifications() -> str:
        dto = NotificationsDTO.model_validate(await _call_json_tool(session, "get_notifications", {}))
        return f"count={dto.count}"

    await _run_check(recorder, "C", "get_notifications", _check_notifications)

    async def _check_tech_tree() -> str:
        dto = TechTreeDTO.model_validate(await _call_json_tool(session, "get_tech_tree", {}))
        return f"researched={dto.researched_count}/{dto.total_count}, current={dto.current_research_type}"

    await _run_check(recorder, "C", "get_tech_tree", _check_tech_tree)

    async def _check_pending_city_capture() -> str:
        dto = PendingCityCaptureDTO.model_validate(
            await _call_json_tool(session, "get_pending_city_capture", {})
        )
        return f"has_pending_capture={dto.has_pending_capture}"

    await _run_check(recorder, "C", "get_pending_city_capture", _check_pending_city_capture)

    async def _check_religion_overview() -> str:
        dto = ReligionOverviewDTO.model_validate(
            await _call_json_tool(session, "get_religion_overview", {})
        )
        return f"faith={dto.faith}(+{dto.faith_per_turn}), world_religions={len(dto.world_religions)}"

    await _run_check(recorder, "C", "get_religion_overview", _check_religion_overview)

    async def _check_ideology_and_special_choices() -> str:
        dto = IdeologyAndSpecialChoicesDTO.model_validate(
            await _call_json_tool(session, "get_ideology_and_special_choices", {})
        )
        return f"ideology={dto.ideology.current_ideology_type if dto.ideology else None}"

    await _run_check(recorder, "C", "get_ideology_and_special_choices", _check_ideology_and_special_choices)

    async def _check_diplomacy_overview() -> str:
        dto = DiplomacyOverviewDTO.model_validate(
            await _call_json_tool(session, "get_diplomacy_overview", {})
        )
        return f"met_majors={dto.met_major_civ_count}, deals={len(dto.current_deals)}"

    await _run_check(recorder, "C", "get_diplomacy_overview", _check_diplomacy_overview)

    async def _check_pending_diplo_prompt() -> str:
        dto = PendingDiploPromptDTO.model_validate(
            await _call_json_tool(session, "get_pending_diplo_prompt", {})
        )
        return f"has_pending_prompt={dto.has_pending_prompt}, in_leader_view={dto.in_leader_view}"

    await _run_check(recorder, "C", "get_pending_diplo_prompt", _check_pending_diplo_prompt)

    async def _check_city_states_overview() -> str:
        dto = CityStatesOverviewDTO.model_validate(
            await _call_json_tool(session, "get_city_states_overview", {})
        )
        return f"met_city_states={dto.met_city_state_count}"

    await _run_check(recorder, "C", "get_city_states_overview", _check_city_states_overview)

    async def _check_trade_routes_overview() -> str:
        dto = TradeRoutesOverviewDTO.model_validate(
            await _call_json_tool(session, "get_trade_routes_overview", {})
        )
        return f"active_routes={len(dto.active_routes)}, trade_units={len(dto.trade_units)}"

    await _run_check(recorder, "C", "get_trade_routes_overview", _check_trade_routes_overview)

    async def _check_espionage_overview() -> str:
        dto = EspionageOverviewDTO.model_validate(
            await _call_json_tool(session, "get_espionage_overview", {})
        )
        return f"spies={len(dto.spies)}, intrigue={len(dto.intrigue_messages)}"

    await _run_check(recorder, "C", "get_espionage_overview", _check_espionage_overview)

    async def _check_world_congress_overview() -> str:
        dto = WorldCongressOverviewDTO.model_validate(
            await _call_json_tool(session, "get_world_congress_overview", {})
        )
        return f"founded={dto.league_founded}, members={len(dto.members)}"

    await _run_check(recorder, "C", "get_world_congress_overview", _check_world_congress_overview)

    async def _check_culture_and_tourism_overview() -> str:
        dto = CultureTourismOverviewDTO.model_validate(
            await _call_json_tool(session, "get_culture_and_tourism_overview", {})
        )
        return f"my_tourism={dto.my_tourism}, slots={len(dto.my_great_work_slots)}"

    await _run_check(recorder, "C", "get_culture_and_tourism_overview", _check_culture_and_tourism_overview)

    async def _check_victory_and_demographics() -> str:
        dto = VictoryDemographicsDTO.model_validate(
            await _call_json_tool(session, "get_victory_and_demographics", {})
        )
        return f"turn={dto.current_turn}/{dto.max_turns}, scores={len(dto.scores)}"

    await _run_check(recorder, "C", "get_victory_and_demographics", _check_victory_and_demographics)

    async def _check_progression_options() -> str:
        dto_all = ProgressionOptionsDTO.model_validate(
            await _call_json_tool(session, "get_progression_options", {"scope": "ALL"})
        )
        _ = ProgressionOptionsDTO.model_validate(
            await _call_json_tool(session, "get_progression_options", {"scope": "RESEARCH"})
        )
        _ = ProgressionOptionsDTO.model_validate(
            await _call_json_tool(session, "get_progression_options", {"scope": "POLICY"})
        )
        context["progression"] = dto_all
        tech_cnt = len(dto_all.research.available_techs) if dto_all.research else 0
        pol_cnt = len(dto_all.policy.adoptable_policies) if dto_all.policy else 0
        return f"available_techs={tech_cnt}, adoptable_policies={pol_cnt}"

    await _run_check(recorder, "C", "get_progression_options_scopes", _check_progression_options)

    overview: TurnOverviewDTO | None = context["overview"]
    if overview is not None and overview.our_cities:
        first_city = overview.our_cities[0]

        async def _check_city_detail() -> str:
            dto = CityDetailDTO.model_validate(
                await _call_json_tool(
                    session,
                    "get_city_detail",
                    {"city_id": first_city.city_id, "include_purchasable": True},
                )
            )
            context["city_detail"] = dto
            return (
                f"city={dto.city.name}({dto.city.city_id}), pop={dto.city.pop}, "
                f"ranged_targets={len(dto.ranged_attack_targets)}, "
                f"buy_bld={len(dto.purchasable_buildings)}, buy_unit={len(dto.purchasable_units)}"
            )

        await _run_check(recorder, "C", "get_city_detail", _check_city_detail)

        async def _check_city_production_options() -> str:
            dto = CityProductionOptionsDTO.model_validate(
                await _call_json_tool(
                    session,
                    "get_city_production_options",
                    {"city_id": first_city.city_id, "include_unavailable": True},
                )
            )
            return (
                f"city_id={dto.city_id}, bld={len(dto.producible_buildings)}, "
                f"unit={len(dto.producible_units)}, queue={len(dto.production_queue)}"
            )

        await _run_check(recorder, "C", "get_city_production_options", _check_city_production_options)

        async def _check_city_citizens() -> str:
            dto = CityCitizensDTO.model_validate(
                await _call_json_tool(session, "get_city_citizens", {"city_id": first_city.city_id})
            )
            return f"city_id={dto.city_id}, pop={dto.population}, worked={len(dto.worked_plots)}"

        await _run_check(recorder, "C", "get_city_citizens", _check_city_citizens)
    else:
        recorder.record("C", "get_city_detail", "SKIPPED", 0.0, "当前局面无己方城市")
        recorder.record("C", "get_city_production_options", "SKIPPED", 0.0, "当前局面无己方城市")
        recorder.record("C", "get_city_citizens", "SKIPPED", 0.0, "当前局面无己方城市")

    if overview is not None and overview.our_units:
        first_unit = overview.our_units[0]

        async def _check_unit_context() -> str:
            dto = UnitTacticalContextDTO.model_validate(
                await _call_json_tool(
                    session,
                    "get_unit_context_and_candidates",
                    {"unit_id": first_unit.unit_id, "radius": 3},
                )
            )
            context["unit_contexts"][first_unit.unit_id] = dto
            return (
                f"unit={dto.unit.name}({dto.unit.unit_id}), tiles={len(dto.surrounding_tiles)}, "
                f"candidates={len(dto.candidate_actions)}"
            )

        await _run_check(recorder, "C", "get_unit_context_and_candidates", _check_unit_context)

        async def _check_unit_promotions() -> str:
            dto = ProgressionOptionsDTO.model_validate(
                await _call_json_tool(
                    session,
                    "get_progression_options",
                    {"scope": "UNIT_PROMOTIONS", "unit_id": first_unit.unit_id},
                )
            )
            if dto.unit_promotions is None:
                raise AssertionError("UNIT_PROMOTIONS 返回中 unit_promotions 为 None")
            context["unit_promotions"][first_unit.unit_id] = dto.unit_promotions
            return (
                f"unit_id={first_unit.unit_id}, can_promote={dto.unit_promotions.can_promote}, "
                f"available={len(dto.unit_promotions.available_promotions)}"
            )

        await _run_check(recorder, "C", "get_progression_options_unit_promotions", _check_unit_promotions)
    else:
        recorder.record("C", "get_unit_context_and_candidates", "SKIPPED", 0.0, "当前局面无己方单位")
        recorder.record("C", "get_progression_options_unit_promotions", "SKIPPED", 0.0, "当前局面无己方单位")

    async def _check_save_snapshot_mcp() -> str:
        saved_str = await _call_str_tool(session, "save_turn_snapshot", {"tag": "live_smoke_mcp"})
        snap_path = Path(saved_str)
        if not snap_path.is_absolute() or not snap_path.is_file():
            raise AssertionError(f"save_turn_snapshot 返回路径无效: {saved_str!r}")
        doc = SnapshotV2Document.model_validate_json(snap_path.read_text(encoding="utf-8"))
        if doc.recorded_from_mode != "LIVE":
            raise AssertionError(f"期望 recorded_from_mode='LIVE'，实际 {doc.recorded_from_mode!r}")
        context["mcp_snapshot_path"] = saved_str
        recorder.created_snapshots.append(saved_str)
        return f"saved={snap_path.name}, tiles={len(doc.map_tiles)}"

    await _run_check(recorder, "C", "save_turn_snapshot_mcp", _check_save_snapshot_mcp)

    if context["mcp_snapshot_path"]:
        async def _check_hot_switch() -> str:
            loaded = LoadSnapshotResultDTO.model_validate(
                await _call_json_tool(
                    session, "load_turn_snapshot", {"snapshot_path": context["mcp_snapshot_path"]}
                )
            )
            if loaded.runtime_mode != "MOCK" or not loaded.loaded:
                raise AssertionError(f"load_turn_snapshot 失败: {loaded!r}")

            switched = SwitchModeResultDTO.model_validate(
                await _call_json_tool(
                    session, "switch_to_live", {"live_db_path": str(live_db_path)}
                )
            )
            if switched.runtime_mode != "LIVE" or not switched.switched:
                raise AssertionError(f"switch_to_live 失败: {switched!r}")
            return f"MOCK(turn={loaded.overview.turn_number}) <-> LIVE(db={Path(switched.db_path).name})"

        await _run_check(recorder, "C", "hot_switch_mock_and_back_to_live", _check_hot_switch)
    else:
        recorder.record("C", "hot_switch_mock_and_back_to_live", "SKIPPED", 0.0, "前置快照录制失败")

    return context


async def _run_group_d(
    session: ClientSession,
    recorder: SmokeRecorder,
    context: dict[str, Any],
) -> None:
    """Check Group D：验证高危 `confirm_token` 拦截签发（零写副作用）与协议层 `isError=True` 报错。"""
    overview: TurnOverviewDTO | None = context.get("overview")
    city_detail: CityDetailDTO | None = context.get("city_detail")

    city_id = city_detail.city.city_id if city_detail is not None else (
        overview.our_cities[0].city_id if overview and overview.our_cities else 1
    )
    sample_item: str = "BUILDING_WALLS"
    if city_detail is not None and city_detail.purchasable_buildings:
        sample_item = city_detail.purchasable_buildings[0].building_type

    async def _check_confirm_purchase() -> str:
        dto = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(
                session,
                "purchase_city_asset",
                {
                    "city_id": city_id,
                    "asset_kind": "BUILDING",
                    "item": sample_item,
                    "yield_type": "GOLD",
                },
            )
        )
        if not dto.requires_confirmation or not dto.confirm_token or dto.risk_category != "CITY_PURCHASE":
            raise AssertionError(f"未按预期签发 CITY_PURCHASE 确认令牌: {dto!r}")
        return f"token={dto.confirm_token[:12]}..., ttl={dto.ttl_sec}s"

    await _run_check(recorder, "D", "confirm_guard_purchase_city_asset", _check_confirm_purchase)

    async def _check_confirm_end_turn() -> str:
        dto = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(session, "end_turn", {"auto_skip_ready_units": False})
        )
        if not dto.requires_confirmation or not dto.confirm_token or dto.risk_category != "END_TURN":
            raise AssertionError(f"未按预期签发 END_TURN 确认令牌: {dto!r}")
        return f"token={dto.confirm_token[:12]}..., summary={dto.action_summary}"

    await _run_check(recorder, "D", "confirm_guard_end_turn", _check_confirm_end_turn)

    unit_id = 1
    target_x, target_y = 0, 0
    if overview is not None and overview.our_units:
        first_unit = overview.our_units[0]
        unit_id = first_unit.unit_id
        target_x, target_y = first_unit.x, first_unit.y

    async def _check_confirm_declare_war() -> str:
        dto = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(
                session,
                "execute_unit_step",
                {
                    "unit_id": unit_id,
                    "action_type": "MELEE_ATTACK",
                    "target_x": target_x,
                    "target_y": target_y,
                    "allow_declare_war": True,
                },
            )
        )
        if not dto.requires_confirmation or not dto.confirm_token or dto.risk_category != "DECLARE_WAR":
            raise AssertionError(f"未按预期签发 DECLARE_WAR 确认令牌: {dto!r}")
        return f"token={dto.confirm_token[:12]}..., unit_id={unit_id}"

    await _run_check(recorder, "D", "confirm_guard_declare_war", _check_confirm_declare_war)

    # M2-V2 新增 5 类高危 confirm_token 拦截（覆全全部 8 类 RiskCategoryLiteral，零写副作用）
    async def _check_confirm_unit_mission_delete() -> str:
        dto = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(
                session,
                "execute_unit_mission",
                {"unit_id": unit_id, "mission_category": "DELETE"},
            )
        )
        if not dto.requires_confirmation or dto.risk_category != "UNIT_MISSION_HIGH_RISK":
            raise AssertionError(f"未按预期签发 UNIT_MISSION_HIGH_RISK 令牌: {dto!r}")
        return f"token={dto.confirm_token[:12]}..., risk={dto.risk_category}"

    await _run_check(recorder, "D", "confirm_guard_unit_mission_delete", _check_confirm_unit_mission_delete)

    async def _check_confirm_city_destructive() -> str:
        dto = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(
                session,
                "manage_city_queue_and_buildings",
                {"city_id": city_id, "operation": "SELL_BUILDING", "building": "BUILDING_MONUMENT"},
            )
        )
        if not dto.requires_confirmation or dto.risk_category != "CITY_DESTRUCTIVE":
            raise AssertionError(f"未按预期签发 CITY_DESTRUCTIVE 令牌: {dto!r}")
        return f"token={dto.confirm_token[:12]}..., risk={dto.risk_category}"

    await _run_check(recorder, "D", "confirm_guard_city_destructive", _check_confirm_city_destructive)

    async def _check_confirm_ideology_revolution() -> str:
        dto = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(
                session,
                "choose_ideology",
                {"ideology": "POLICY_BRANCH_FREEDOM", "is_revolution": True},
            )
        )
        if not dto.requires_confirmation or dto.risk_category != "IDEOLOGY_REVOLUTION":
            raise AssertionError(f"未按预期签发 IDEOLOGY_REVOLUTION 令牌: {dto!r}")
        return f"token={dto.confirm_token[:12]}..., risk={dto.risk_category}"

    await _run_check(recorder, "D", "confirm_guard_ideology_revolution", _check_confirm_ideology_revolution)

    async def _check_confirm_diplomacy_high_risk() -> str:
        dto = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(
                session,
                "execute_diplomacy_action",
                {"target_player_id": 1, "action_type": "DENOUNCE"},
            )
        )
        if not dto.requires_confirmation or dto.risk_category != "DIPLOMACY_HIGH_RISK":
            raise AssertionError(f"未按预期签发 DIPLOMACY_HIGH_RISK 令牌: {dto!r}")
        return f"token={dto.confirm_token[:12]}..., risk={dto.risk_category}"

    await _run_check(recorder, "D", "confirm_guard_diplomacy_high_risk", _check_confirm_diplomacy_high_risk)

    async def _check_confirm_espionage_coup() -> str:
        dto = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(
                session,
                "manage_espionage",
                {"operation": "STAGE_COUP", "agent_index": 0},
            )
        )
        if not dto.requires_confirmation or dto.risk_category != "ESPIONAGE_COUP":
            raise AssertionError(f"未按预期签发 ESPIONAGE_COUP 令牌: {dto!r}")
        return f"token={dto.confirm_token[:12]}..., risk={dto.risk_category}"

    await _run_check(recorder, "D", "confirm_guard_espionage_coup", _check_confirm_espionage_coup)

    async def _check_protocol_error_missing_unit_id() -> str:
        err = await _call_error_tool(
            session, "get_progression_options", {"scope": "UNIT_PROMOTIONS"}
        )
        if err.code != "INVALID_PARAMS":
            raise AssertionError(f"期望 code='INVALID_PARAMS'，实际 {err.code!r}")
        return f"code={err.code}, tool={err.tool_name}"

    await _run_check(recorder, "D", "protocol_error_missing_unit_id", _check_protocol_error_missing_unit_id)

    async def _check_protocol_error_invalid_action() -> str:
        err = await _call_error_tool(
            session,
            "execute_unit_step",
            {
                "unit_id": unit_id,
                "action_type": "INVALID_ACTION_SMOKE",
                "target_x": target_x,
                "target_y": target_y,
            },
        )
        if err.code != "INVALID_PARAMS":
            raise AssertionError(f"期望 code='INVALID_PARAMS'，实际 {err.code!r}")
        return f"code={err.code}, tool={err.tool_name}"

    await _run_check(recorder, "D", "protocol_error_invalid_action", _check_protocol_error_invalid_action)


def _find_safe_unit_candidate(
    overview: TurnOverviewDTO | None,
    unit_contexts: dict[int, UnitTacticalContextDTO],
) -> tuple[int, Any] | None:
    """从已采集单位上下文中动态筛选首个非攻击/非宣战的合法单步动作。"""
    if overview is None:
        return None
    preferred_order = ("MOVE_STEP", "FORTIFY", "HEAL", "SKIP_TURN", "SETUP_FOR_RANGED")
    for unit in overview.our_units:
        ctx = unit_contexts.get(unit.unit_id)
        if ctx is None:
            continue
        for action_type in preferred_order:
            for cand in ctx.candidate_actions:
                if cand.action_type == action_type:
                    return unit.unit_id, cand
    return None


def _pick_city_production_order(city_detail: CityDetailDTO | None) -> tuple[str, str | int] | None:
    """从城市详情动态推断一个合法的 `set_city_production` 测试订单。"""
    if city_detail is None:
        return None
    if city_detail.purchasable_buildings:
        return "BUILDING", city_detail.purchasable_buildings[0].building_type
    if city_detail.purchasable_units:
        # 《文明5》规则下人口 < 2 的城市禁止建造开拓者（即使列表包含 UNIT_SETTLER 也会被游戏拒绝），
        # 因此优先选择非开拓者单位，仅当城市人口 >= 2 时才允许回退选择 UNIT_SETTLER。
        non_settlers = [u for u in city_detail.purchasable_units if u.unit_type != "UNIT_SETTLER"]
        if non_settlers:
            return "UNIT", non_settlers[0].unit_type
        if city_detail.city.population >= 2:
            return "UNIT", city_detail.purchasable_units[0].unit_type
    cur = (city_detail.production_state.current_item or "").strip()
    if cur.startswith("BUILDING_"):
        return "BUILDING", cur
    if cur.startswith("UNIT_"):
        return "UNIT", cur
    if cur.startswith("PROJECT_"):
        return "PROJECT", cur
    if cur.startswith("PROCESS_"):
        return "PROCESS", cur
    return None


def _pick_affordable_purchase(city_detail: CityDetailDTO | None) -> dict[str, Any] | None:
    """从城市详情动态筛选首个当前货币买得起的建筑、单位或地块。"""
    if city_detail is None:
        return None
    cid = city_detail.city.city_id
    for bld in city_detail.purchasable_buildings:
        if bld.can_afford_gold_now:
            return {"city_id": cid, "asset_kind": "BUILDING", "item": bld.building_type, "yield_type": "GOLD"}
        if bld.can_afford_faith_now:
            return {"city_id": cid, "asset_kind": "BUILDING", "item": bld.building_type, "yield_type": "FAITH"}
    for unit in city_detail.purchasable_units:
        if unit.can_afford_gold_now:
            return {"city_id": cid, "asset_kind": "UNIT", "item": unit.unit_type, "yield_type": "GOLD"}
        if unit.can_afford_faith_now:
            return {"city_id": cid, "asset_kind": "UNIT", "item": unit.unit_type, "yield_type": "FAITH"}
    for plot in city_detail.purchasable_plots:
        if plot.can_afford_now:
            return {"city_id": cid, "asset_kind": "PLOT", "target_x": plot.x, "target_y": plot.y}
    return None


async def _run_group_e(
    session: ClientSession,
    recorder: SmokeRecorder,
    context: dict[str, Any],
    *,
    execute_writes: bool,
    allow_declare_war_test: bool,
    next_turn_timeout: float,
) -> None:
    """Check Group E：仅 `--execute-writes` 启用，动态探测局面执行全量写动作与跨回合闭环。"""
    if not execute_writes:
        recorder.record(
            "E",
            "execute_writes_gate",
            "SKIPPED",
            0.0,
            "默认安全档（未传入 --execute-writes），跳过真实写动作与回合推进",
        )
        return

    overview: TurnOverviewDTO | None = context.get("overview")
    city_detail: CityDetailDTO | None = context.get("city_detail")
    progression: ProgressionOptionsDTO | None = context.get("progression")
    unit_contexts: dict[int, UnitTacticalContextDTO] = dict(context.get("unit_contexts", {}))
    unit_promotions: dict[int, Any] = dict(context.get("unit_promotions", {}))

    # 补全其余己方单位上下文与晋升状态，确保尽量找到合法候选动作
    if overview is not None:
        for unit in overview.our_units:
            if unit.unit_id not in unit_contexts:
                try:
                    unit_contexts[unit.unit_id] = UnitTacticalContextDTO.model_validate(
                        await _call_json_tool(
                            session,
                            "get_unit_context_and_candidates",
                            {"unit_id": unit.unit_id, "radius": 3},
                        )
                    )
                except Exception:
                    pass
            if unit.unit_id not in unit_promotions:
                try:
                    prog_u = ProgressionOptionsDTO.model_validate(
                        await _call_json_tool(
                            session,
                            "get_progression_options",
                            {"scope": "UNIT_PROMOTIONS", "unit_id": unit.unit_id},
                        )
                    )
                    if prog_u.unit_promotions is not None:
                        unit_promotions[unit.unit_id] = prog_u.unit_promotions
                except Exception:
                    pass

    # E1. execute_unit_step（动态选取首个安全合法动作）
    unit_pick = _find_safe_unit_candidate(overview, unit_contexts)
    if unit_pick is not None:
        uid, cand = unit_pick

        async def _check_unit_step() -> str:
            res = ActionExecutionResultDTO.model_validate(
                await _call_json_tool(
                    session,
                    "execute_unit_step",
                    {
                        "unit_id": uid,
                        "action_type": cand.action_type,
                        "target_x": cand.target_x,
                        "target_y": cand.target_y,
                        "allow_declare_war": False,
                    },
                )
            )
            if not res.executed or res.timed_out:
                raise AssertionError(f"单位动作未成功结算: {res!r}")
            return f"unit_id={uid}, action={cand.action_type} -> ({cand.target_x},{cand.target_y})"

        await _run_check(recorder, "E", "execute_unit_step", _check_unit_step)
    else:
        recorder.record("E", "execute_unit_step", "SKIPPED", 0.0, "当前无非宣战合法单位候选动作")

    # E2. execute_city_attack（动态探测城防炮击合法目标）
    if city_detail is not None and city_detail.ranged_attack_targets:
        target = city_detail.ranged_attack_targets[0]

        async def _check_city_attack() -> str:
            res = CityAttackResultDTO.model_validate(
                await _call_json_tool(
                    session,
                    "execute_city_attack",
                    {
                        "city_id": city_detail.city.city_id,
                        "target_x": target.x,
                        "target_y": target.y,
                        "allow_declare_war": False,
                    },
                )
            )
            if not res.executed or res.timed_out:
                raise AssertionError(f"城防炮击未成功结算: {res!r}")
            return f"city_id={city_detail.city.city_id} -> ({target.x},{target.y})"

        await _run_check(recorder, "E", "execute_city_attack", _check_city_attack)
    else:
        recorder.record("E", "execute_city_attack", "SKIPPED", 0.0, "当前城市射程内无可炮击目标")

    # E3. purchase_city_asset 两步 confirm_token 核销
    # 必须置于 set_city_production 之前：在《文明5》中金币购买当前正在建造的建筑会立即完成并清空该城生产队列，
    # 从而导致后续 end_turn 触发 ENDTURN_BLOCKING_PRODUCTION。购买后立即刷新 city_detail 再设置城市生产。
    purchase_args = _pick_affordable_purchase(city_detail)
    if purchase_args is not None:
        purchase_succeeded = False

        async def _check_purchase_two_step() -> str:
            nonlocal purchase_succeeded
            confirm = ConfirmRequiredDTO.model_validate(
                await _call_json_tool(session, "purchase_city_asset", purchase_args)
            )
            exec_args = {**purchase_args, "confirm_token": confirm.confirm_token}
            raw_res = await _call_json_tool(session, "purchase_city_asset", exec_args)
            if purchase_args["asset_kind"] == "PLOT":
                res_plot = PurchasePlotResultDTO.model_validate(raw_res)
                if not res_plot.purchased or res_plot.timed_out:
                    raise AssertionError(f"购地未成功: {res_plot!r}")
                purchase_succeeded = True
                return f"PLOT ({res_plot.x},{res_plot.y}), paid={res_plot.cost_paid}"
            res_item = PurchaseItemResultDTO.model_validate(raw_res)
            if not res_item.purchased or res_item.timed_out:
                raise AssertionError(f"购买项目未成功: {res_item!r}")
            purchase_succeeded = True
            return f"{res_item.item_category}:{res_item.item_type}, paid={res_item.cost_paid}"

        await _run_check(recorder, "E", "purchase_city_asset_two_step", _check_purchase_two_step)
        if purchase_succeeded and city_detail is not None:
            city_detail = CityDetailDTO.model_validate(
                await _call_json_tool(
                    session,
                    "get_city_detail",
                    {"city_id": city_detail.city.city_id, "include_purchasable": True},
                )
            )
    else:
        recorder.record("E", "purchase_city_asset_two_step", "SKIPPED", 0.0, "当前国库/信仰无可负担购买项")

    # E4. set_city_production（基于购买刷新后的最新可建造列表设置队列，保证回合末生产非空）
    prod_pick = _pick_city_production_order(city_detail)
    if city_detail is not None and prod_pick is not None:
        order_cat, order_item = prod_pick

        async def _check_set_production() -> str:
            res = SetProductionResultDTO.model_validate(
                await _call_json_tool(
                    session,
                    "set_city_production",
                    {
                        "city_id": city_detail.city.city_id,
                        "order_category": order_cat,
                        "item": order_item,
                        "clear_queue": True,
                    },
                )
            )
            if not res.executed or res.timed_out:
                raise AssertionError(f"设置城市生产失败: {res!r}")
            return f"city_id={city_detail.city.city_id}, {order_cat}:{order_item}"

        await _run_check(recorder, "E", "set_city_production", _check_set_production)
    else:
        recorder.record("E", "set_city_production", "SKIPPED", 0.0, "当前无可用城市或生产项目")

    # E4. set_research_tech
    tech_choice: str | None = None
    if progression is not None and progression.research is not None:
        if progression.research.available_techs:
            tech_choice = progression.research.available_techs[0].tech_type
        elif progression.research.current_research is not None:
            tech_choice = progression.research.current_research.tech_type
    if tech_choice is not None:

        async def _check_set_research() -> str:
            res = SetResearchResultDTO.model_validate(
                await _call_json_tool(session, "set_research_tech", {"tech": tech_choice})
            )
            if not res.executed or res.timed_out:
                raise AssertionError(f"设置科研失败: {res!r}")
            return f"tech={res.tech_type}"

        await _run_check(recorder, "E", "set_research_tech", _check_set_research)
    else:
        recorder.record("E", "set_research_tech", "SKIPPED", 0.0, "当前无可研究科技选项")

    # E5. adopt_policy
    policy_pick: tuple[str, str] | None = None
    if progression is not None and progression.policy is not None and progression.policy.can_adopt_now:
        if progression.policy.adoptable_policies:
            policy_pick = ("POLICY", progression.policy.adoptable_policies[0].policy_type)
        elif progression.policy.unlockable_branches:
            policy_pick = ("BRANCH", progression.policy.unlockable_branches[0].branch_type)
    if policy_pick is not None:
        p_cat, p_target = policy_pick

        async def _check_adopt_policy() -> str:
            res = AdoptPolicyResultDTO.model_validate(
                await _call_json_tool(
                    session,
                    "adopt_policy",
                    {"target": p_target, "target_category": p_cat},
                )
            )
            if not res.adopted or res.timed_out:
                raise AssertionError(f"采纳政策失败: {res!r}")
            return f"{p_cat}:{res.target_type}"

        await _run_check(recorder, "E", "adopt_policy", _check_adopt_policy)
    else:
        recorder.record("E", "adopt_policy", "SKIPPED", 0.0, "当前文化不足或无可采纳政策/分支")

    # E6. promote_unit
    promo_pick: tuple[int, str] | None = None
    for uid, up in unit_promotions.items():
        # Civ5 原生 Unit:CanPromote() 在单位已行动后可能返回 false，但 IsPromotionReady() 仍为 true；
        # promote_unit 执行校验与回合结束 ENDTURN_BLOCKING_UNIT_PROMOTION 均以 IsPromotionReady() 为准。
        if (getattr(up, "is_promotion_ready", False) or getattr(up, "can_promote", False)) and getattr(
            up, "available_promotions", None
        ):
            non_heal = [p for p in up.available_promotions if not p.is_insta_heal]
            chosen = non_heal[0] if non_heal else up.available_promotions[0]
            promo_pick = (uid, chosen.promotion_type)
            break
    if promo_pick is not None:
        p_uid, p_type = promo_pick

        async def _check_promote_unit() -> str:
            res = PromoteUnitResultDTO.model_validate(
                await _call_json_tool(
                    session,
                    "promote_unit",
                    {"unit_id": p_uid, "promotion": p_type},
                )
            )
            if not res.promoted or res.timed_out:
                raise AssertionError(f"单位晋升失败: {res!r}")
            return f"unit_id={p_uid}, promotion={res.promotion_type}"

        await _run_check(recorder, "E", "promote_unit", _check_promote_unit)
    else:
        recorder.record("E", "promote_unit", "SKIPPED", 0.0, "当前无单位达到晋升条件")

    # E7b. M2-V2 安全城市市民重置与信仰购买偏好（低风险非破坏性写操作）
    if city_detail is not None:
        async def _check_manage_city_citizens_reset() -> str:
            res = ManageCityCitizensResultDTO.model_validate(
                await _call_json_tool(
                    session,
                    "manage_city_citizens",
                    {"city_id": city_detail.city.city_id, "operation": "RESET_CITIZENS"},
                )
            )
            if res.timed_out:
                raise AssertionError(f"manage_city_citizens 超时: {res!r}")
            return f"city_id={res.city_id}, op={res.operation}, applied={res.applied}"

        await _run_check(recorder, "E", "manage_city_citizens_reset", _check_manage_city_citizens_reset)
    else:
        recorder.record("E", "manage_city_citizens_reset", "SKIPPED", 0.0, "当前无可用己方城市")

    async def _check_set_faith_pref() -> str:
        res = SetFaithPurchasePrefResultDTO.model_validate(
            await _call_json_tool(
                session,
                "set_faith_purchase_preference",
                {"purchase_type": "NONE"},
            )
        )
        if res.timed_out:
            raise AssertionError(f"set_faith_purchase_preference 超时: {res!r}")
        return f"applied={res.applied}"

    await _run_check(recorder, "E", "set_faith_purchase_preference", _check_set_faith_pref)

    # E8. 可选宣战核销（仅显式 --allow-declare-war-test 且存在中立可攻击目标时触发）
    if not allow_declare_war_test:
        recorder.record(
            "E",
            "allow_declare_war_two_step",
            "SKIPPED",
            0.0,
            "未传入 --allow-declare-war-test，跳过高危宣战核销测试",
        )
    else:
        war_pick: tuple[int, Any] | None = None
        if overview is not None:
            for unit in overview.our_units:
                ctx = unit_contexts.get(unit.unit_id)
                if ctx is None:
                    continue
                for cand in ctx.candidate_actions:
                    if cand.action_type in ("MELEE_ATTACK", "RANGE_ATTACK"):
                        for tile in ctx.surrounding_tiles:
                            if (
                                tile.x == cand.target_x
                                and tile.y == cand.target_y
                                and tile.enemy_unit is not None
                                and not tile.enemy_unit.is_barbarian
                            ):
                                war_pick = (unit.unit_id, cand)
                                break
                    if war_pick is not None:
                        break
                if war_pick is not None:
                    break
        if war_pick is not None:
            w_uid, w_cand = war_pick

            async def _check_declare_war() -> str:
                base_args = {
                    "unit_id": w_uid,
                    "action_type": w_cand.action_type,
                    "target_x": w_cand.target_x,
                    "target_y": w_cand.target_y,
                    "allow_declare_war": True,
                }
                confirm = ConfirmRequiredDTO.model_validate(
                    await _call_json_tool(session, "execute_unit_step", base_args)
                )
                res = ActionExecutionResultDTO.model_validate(
                    await _call_json_tool(
                        session,
                        "execute_unit_step",
                        {**base_args, "confirm_token": confirm.confirm_token},
                    )
                )
                if not res.executed or res.timed_out:
                    raise AssertionError(f"宣战攻击动作未成功: {res!r}")
                return f"unit_id={w_uid}, war_declared={res.war_declared}"

            await _run_check(recorder, "E", "allow_declare_war_two_step", _check_declare_war)
        else:
            recorder.record("E", "allow_declare_war_two_step", "SKIPPED", 0.0, "未发现非蛮族攻击候选目标")

    # E9. end_turn(auto_skip_ready_units=True) 两步核销 + wait_for_next_turn 跨回合闭环
    before_status = BridgeStatusDTO.model_validate(
        await _call_json_tool(session, "get_bridge_status", {"include_end_turn_status": False})
    )
    before_seq = before_status.turn_overview_auto_seq
    before_turn = overview.turn_number if overview is not None else 0

    end_turn_ok = False

    async def _check_end_turn_two_step() -> str:
        nonlocal end_turn_ok
        confirm = ConfirmRequiredDTO.model_validate(
            await _call_json_tool(session, "end_turn", {"auto_skip_ready_units": True})
        )
        res = EndTurnResultDTO.model_validate(
            await _call_json_tool(
                session,
                "end_turn",
                {"auto_skip_ready_units": True, "confirm_token": confirm.confirm_token},
            )
        )
        if not res.turn_ended or res.status != "WAITING_NEXT_TURN":
            raise AssertionError(f"end_turn 未进入 WAITING_NEXT_TURN: {res!r}")
        end_turn_ok = True
        return (
            f"ended_turn={res.ended_turn_number}, status={res.status}, "
            f"auto_skipped={res.auto_skipped_unit_ids}"
        )

    await _run_check(recorder, "E", "end_turn_two_step_with_auto_skip", _check_end_turn_two_step)

    if end_turn_ok:
        async def _check_wait_for_next_turn() -> str:
            handled_prompts = 0
            cur_after_seq = before_seq
            while True:
                sync_res = NextTurnSyncResultDTO.model_validate(
                    await _call_json_tool(
                        session,
                        "wait_for_next_turn",
                        {
                            "timeout_sec": next_turn_timeout,
                            "after_turn_seq": cur_after_seq,
                            "interrupt_on_diplo_prompt": True,
                        },
                    )
                )
                if sync_res.interrupted_by_diplo_prompt:
                    handled_prompts += 1
                    resp = RespondDiploPromptResultDTO.model_validate(
                        await _call_json_tool(
                            session,
                            "respond_to_diplo_prompt",
                            {"response_action": "REJECT_DEAL"},
                        )
                    )
                    if not resp.applied:
                        raise AssertionError(f"AI 外交弹窗自动应答失败: {resp!r}")
                    cur_after_seq = sync_res.turn_seq
                    if handled_prompts >= 5:
                        raise AssertionError("连续收到超过 5 次 AI 外交弹窗，中止等待")
                    continue
                if not sync_res.synced or sync_res.turn_seq <= before_seq or sync_res.overview is None:
                    raise AssertionError(
                        f"跨回合同步序号未推进: {sync_res!r} (before_seq={before_seq})"
                    )
                if overview is not None and sync_res.overview.turn_number < before_turn + 1:
                    raise AssertionError(
                        f"新回合号未推进: before={before_turn}, after={sync_res.overview.turn_number}"
                    )
                return (
                    f"turn={before_turn}->{sync_res.overview.turn_number}, "
                    f"seq={before_seq}->{sync_res.turn_seq}, "
                    f"diplo_prompts_handled={handled_prompts}, waited={sync_res.waited_ms}ms"
                )

        await _run_check(recorder, "E", "wait_for_next_turn_sync", _check_wait_for_next_turn)
    else:
        recorder.record(
            "E",
            "wait_for_next_turn_sync",
            "FAIL",
            0.0,
            "前置 end_turn 未进入 WAITING_NEXT_TURN，中止等待跨回合推进",
        )


def _build_parser() -> argparse.ArgumentParser:
    """构造 `live_mcp_smoke.py` 命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        prog="live_mcp_smoke.py",
        description="Civ5 MCP Server 真机 BNW/IGE LIVE 全工具双档冒烟验收驱动",
    )
    parser.add_argument(
        "--live-db",
        default=None,
        help="实机 LIVE SQLite 数据库路径（默认动态推导 Civ5AgentBridge-1.db）",
    )
    parser.add_argument(
        "--execute-writes",
        action="store_true",
        help="启用全量写验证档（仅限专用 IGE 测试档；默认关闭以保证零写副作用）",
    )
    parser.add_argument(
        "--allow-declare-war-test",
        action="store_true",
        help="配合 --execute-writes 使用，当存在可攻击中立目标时验证宣战两步核销",
    )
    parser.add_argument(
        "--rpc-timeout",
        type=float,
        default=12.0,
        help="单次 SQLite RPC 超时秒数（默认 12.0）",
    )
    parser.add_argument(
        "--next-turn-timeout",
        type=float,
        default=90.0,
        help="wait_for_next_turn 跨回合同步超时秒数（默认 90.0）",
    )
    parser.add_argument(
        "--snapshots-dir",
        default=None,
        help="临时快照输出目录（默认使用 <repo>/data/snapshots）",
    )
    parser.add_argument(
        "--json-report",
        default=None,
        help="可选结构化 JSON 验收报告落盘路径",
    )
    return parser


async def _run_smoke_async(
    *,
    live_db_path: Path,
    snapshots_dir: Path,
    execute_writes: bool,
    allow_declare_war_test: bool,
    rpc_timeout: float,
    next_turn_timeout: float,
    recorder: SmokeRecorder,
    cli_cmd: list[str],
) -> None:
    """拉起真实 `stdio` MCP Server 子进程并依次执行 Check Group A ~ E。"""
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "civ5_agent_console.mcp_server",
            "serve",
            "--live-db",
            str(live_db_path),
            "--snapshots-dir",
            str(snapshots_dir),
            "--rpc-timeout",
            str(rpc_timeout),
            "--transport",
            "stdio",
            "--log-level",
            "WARNING",
        ],
        env=_build_subprocess_env(),
        cwd=str(resolve_repo_root()),
    )

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await _run_group_a(session, recorder)
            await _run_group_b(
                recorder,
                cli_cmd=cli_cmd,
                live_db_path=live_db_path,
                snapshots_dir=snapshots_dir,
                rpc_timeout=rpc_timeout,
            )
            context = await _run_group_c(session, recorder, live_db_path=live_db_path)
            await _run_group_d(session, recorder, context)
            await _run_group_e(
                session,
                recorder,
                context,
                execute_writes=execute_writes,
                allow_declare_war_test=allow_declare_war_test,
                next_turn_timeout=next_turn_timeout,
            )


def main(argv: Sequence[str] | None = None) -> int:
    """冒烟验收主入口（返回 0=全通过, 1=验收失败或DB缺失, 2=参数或环境错误）。"""
    _configure_stdio()
    reexec_code = _ensure_venv(argv)
    if reexec_code is not None:
        return reexec_code
    _load_runtime_deps()

    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        return EXIT_OK if (code is None or code == 0) else EXIT_USAGE_ERROR

    if args.allow_declare_war_test and not args.execute_writes:
        sys.stderr.write("[参数错误] --allow-declare-war-test 必须配合 --execute-writes 启用\n")
        return EXIT_USAGE_ERROR
    if args.rpc_timeout <= 0 or args.next_turn_timeout <= 0:
        sys.stderr.write("[参数错误] --rpc-timeout 与 --next-turn-timeout 必须大于 0\n")
        return EXIT_USAGE_ERROR

    live_db_path = (
        Path(args.live_db).expanduser().resolve()
        if args.live_db
        else resolve_default_live_db_path().resolve()
    )
    snapshots_dir = (
        Path(args.snapshots_dir).expanduser().resolve()
        if args.snapshots_dir
        else resolve_default_snapshots_dir().resolve()
    )
    if not live_db_path.is_file():
        sys.stderr.write(
            f"[环境阻塞] 未找到目标 LIVE SQLite 数据库文件: {live_db_path}\n"
            "请先启动《文明5：BNW》并加载游戏档，或通过 --live-db 指定模拟/实机数据库路径。\n"
        )
        return EXIT_FAIL

    snapshots_dir.mkdir(parents=True, exist_ok=True)
    cli_cmd = _resolve_cli_command()
    recorder = SmokeRecorder()
    started = time.perf_counter()

    sys.stdout.write(
        f"启动 Civ5 MCP LIVE 冒烟验收 (mode={'FULL_WRITES' if args.execute_writes else 'SAFE_READ_ONLY'}, "
        f"db={live_db_path})\n"
    )
    sys.stdout.flush()

    fatal_error: str | None = None
    try:
        asyncio.run(
            _run_smoke_async(
                live_db_path=live_db_path,
                snapshots_dir=snapshots_dir,
                execute_writes=bool(args.execute_writes),
                allow_declare_war_test=bool(args.allow_declare_war_test),
                rpc_timeout=float(args.rpc_timeout),
                next_turn_timeout=float(args.next_turn_timeout),
                recorder=recorder,
                cli_cmd=cli_cmd,
            )
        )
    except Exception as exc:
        fatal_error = f"{type(exc).__name__}: {exc}"
        recorder.record("FATAL", "mcp_stdio_session", "FAIL", 0.0, fatal_error)

    total_ms = round((time.perf_counter() - started) * 1000.0, 2)
    exit_code = EXIT_OK if (recorder.fail_count == 0 and fatal_error is None) else EXIT_FAIL
    meta: dict[str, Any] = {
        "mode": "FULL_WRITES" if args.execute_writes else "SAFE_READ_ONLY",
        "execute_writes": bool(args.execute_writes),
        "allow_declare_war_test": bool(args.allow_declare_war_test),
        "live_db_path": str(live_db_path),
        "snapshots_dir": str(snapshots_dir),
        "cli_command": cli_cmd,
        "elapsed_ms": total_ms,
        "exit_code": exit_code,
    }

    if args.json_report:
        report_path = Path(args.json_report).expanduser().resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(recorder.to_report_dict(meta), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    sys.stdout.write(recorder.format_summary(meta) + "\n")
    sys.stdout.flush()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
