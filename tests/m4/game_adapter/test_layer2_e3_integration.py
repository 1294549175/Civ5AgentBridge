"""E3-3 真实可写与只读 stdio MOCK 端到端集成实证测试。

做什么：
    基于默认第 45 回合快照的临时隔离副本启动真实 stdio MOCK 进程，端到端验证：
    1. 真可写模式直接写工具（无确认令牌）经 `WriteConfirmationKernel` 单下行提交、
       E1 缓存失效并重新同步查询证实游戏态发生真实变更；
    2. 真可写模式两步确认写（`purchase_city_asset` 购地）自动核销服务端签发令牌，
       底层恰发 2 次调用且第 2 次仅新增顶层 `confirm_token` 字段，金币与地块归属真实变化，
       同时完整结果与日志零令牌明文泄漏；
    3. 真 `--read-only` 模式对写工具的零副作用前拒：三假回执、只读拒绝码、不触发未决隔离、
       E1 视野缓存保持有效且后续只读查询正常；
    4. 通过真实 stdio 透明包装脚本在二发带令牌 `purchase_city_asset` 请求实际到达
       客户端 stdout 管道时写入脱敏哈希证据并强杀内层 MCP 子进程触发真实 EOF/断连故障，
       验证 `GameAdapterFaultError.fault.confirmation_sent is True`、未决写隔离登记、
       断连态 `kernel.assert_not_isolated(...)` 严格抛 `UNRESOLVED_WRITE_ISOLATED` 且
       实际写入口在断连态零新增下行并严格抛 `ADAPTER_UNAVAILABLE`；
    5. 在真实健康在线 stdio 会话中二发提交成功后由 `post_confirm_hook` 抛出受控异常触发
       `POST_PROCESS` 未决隔离，验证只读对账查询不锁死，而实际写入口
       `kernel.execute(...)` 由未决写隔离门卫严格零下行拦截（`UNRESOLVED_WRITE_ISOLATED`）。

为什么这么做：
    上述场景覆盖 Layer 2 写确认内核在真实子进程传输边界上的成功、零副作用前拒与未决隔离语义。
    全部用例使用 `tmp_path` 派生快照副本，绝不修改仓库 `data/` 原始快照，且每个用例在 `finally`
    中关闭适配器并核验关联子进程树完全退出。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
import re
import sys
from typing import Any

import pytest

from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.layer2_write_confirm import (
    WriteConfirmationKernel,
    WriteDispatchRequest,
    WriteExecutionResult,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_write_faults import (
    WriteSettlementStatus,
    make_standard_write_evaluator,
)
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas import (
    CityDetailDTO,
    ProgressionOptionsDTO,
    PurchasePlotResultDTO,
    SetResearchResultDTO,
    TurnOverviewDTO,
)

from ._layer2_process_guard import (
    ProcessIdentity,
    assert_process_tree_identities_exited,
    capture_process_tree_identities,
)
from .test_layer0_integration import (
    MOCK,
    PYTHON_ENV,
    ROOT,
    stdio_processes,
)
from .test_layer1_perception_unit import DiskStore

_INITIAL_GOLD = 265
"""默认第 45 回合快照中己方国库初始金币真值。"""
_EXPECTED_BOUGHT_PLOT = (12, 16)
"""默认第 45 回合快照中北京城首个可购买地块坐标真值。"""
_EXPECTED_PLOT_COST = 65
"""默认第 45 回合快照中北京城地块 (12,16) 购地报价真值。"""
_ACTIVE_PLAYER_ID = 0
"""默认第 45 回合快照中己方玩家 ID 真值。"""
_TOKEN_PATTERN = re.compile(r"tok_[0-9a-fA-F]{8,}")
"""服务端签发确认令牌的形态匹配模式。"""


def _isolated_snapshot(tmp_path: Path) -> Path:
    """将默认快照派生到临时目录作为 `--mock-snapshot` 隔离副本，绝不修改仓库原始数据。"""
    document = json.loads(MOCK.read_text(encoding="utf-8"))
    target = tmp_path / "e3_mock_snapshot.json"
    target.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return target


def _stdio_config(
    snapshot_path: Path, tmp_path: Path, *, read_only: bool = False
) -> GameAdapterTransportConfig:
    """以临时隔离快照启动生产默认解释器的真实 stdio MOCK 进程并隔离快照输出目录。"""
    return GameAdapterTransportConfig(
        stdio=StdioTransportConfig.for_civ5_mcp(
            mock_snapshot_path=snapshot_path,
            snapshots_dir=tmp_path,
            read_only=read_only,
            cwd=ROOT,
        )
    )


def _write_fault_wrapper_script(tmp_path: Path) -> Path:
    """在 `tmp_path` 写入真实 stdio 透明包装脚本，转发请求并在带令牌购地请求到达管道时记证强杀。"""
    script_path = tmp_path / "e3_stdio_kill_wrapper.py"
    script_path.write_text(
        '''"""真实 stdio 透明包装器：透传 JSON-RPC 行，并在带确认令牌的购地请求到达时记证强杀内层服务。"""
import hashlib
import json
import os
import subprocess
import sys
import threading


def _write_json_atomic(path, payload):
    """以临时文件替换方式原子写入 JSON 证据，并刷盘保证强杀前落盘。"""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, path)


def _extract_confirm_token_request(line):
    """解析单行 JSON-RPC 2.0 请求，仅识别带非空确认令牌的 tools/call purchase_city_asset 调用。"""
    try:
        payload = json.loads(line.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("jsonrpc") != "2.0":
        return None
    if payload.get("method") != "tools/call":
        return None
    if "id" not in payload:
        return None
    request_id = payload["id"]
    if type(request_id) not in (int, str):
        return None
    if type(request_id) is str and not request_id:
        return None
    params = payload.get("params")
    if not isinstance(params, dict):
        return None
    if params.get("name") != "purchase_city_asset":
        return None
    arguments = params.get("arguments")
    if not isinstance(arguments, dict):
        return None
    token = arguments.get("confirm_token")
    if not isinstance(token, str) or not token:
        return None
    return (payload["jsonrpc"], payload["method"], request_id, token)


def main():
    """启动真实 MCP 子进程并透明转发 stdio，命中二发带令牌请求时记录哈希证据后强制退出。"""
    evidence_path = sys.argv[1]
    pid_path = sys.argv[2]
    child_argv = sys.argv[3:]
    child = subprocess.Popen(
        child_argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=None,
        bufsize=0,
    )
    _write_json_atomic(pid_path, {"wrapper_pid": os.getpid(), "child_pid": child.pid})

    def _pump_stdout():
        """持续把内层 MCP 子进程 stdout 原样透传回客户端 stdout。"""
        try:
            while True:
                chunk = child.stdout.readline()
                if not chunk:
                    break
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
        except Exception:
            pass

    threading.Thread(target=_pump_stdout, daemon=True).start()

    try:
        while True:
            line = sys.stdin.buffer.readline()
            if not line:
                break
            detected = _extract_confirm_token_request(line)
            if detected is not None:
                jsonrpc, method, request_id, token = detected
                token_sha256 = hashlib.sha256(token.encode("utf-8")).hexdigest()
                child_alive_before_kill = child.poll() is None
                try:
                    child.kill()
                    rc = child.wait(timeout=5.0)
                except Exception as exc:
                    child_killed = False
                    kill_error = repr(exc)
                    child_returncode = child.poll()
                else:
                    child_killed = True
                    kill_error = None
                    child_returncode = rc
                _write_json_atomic(
                    evidence_path,
                    {
                        "wrapper_pid": os.getpid(),
                        "child_pid": child.pid,
                        "jsonrpc": jsonrpc,
                        "method": method,
                        "request_id": request_id,
                        "tool_name": "purchase_city_asset",
                        "has_confirm_token": True,
                        "confirm_token_sha256": token_sha256,
                        "child_alive_before_kill": child_alive_before_kill,
                        "child_killed": child_killed,
                        "child_returncode": child_returncode,
                        "kill_error": kill_error,
                    },
                )
                os._exit(137)
            child.stdin.write(line)
            child.stdin.flush()
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            child.stdin.close()
        except Exception:
            pass
        try:
            child.wait(timeout=1.5)
        except Exception:
            try:
                child.kill()
            except Exception:
                pass
            try:
                child.wait(timeout=2)
            except Exception:
                pass
        os._exit(0)


if __name__ == "__main__":
    main()
''',
        encoding="utf-8",
    )
    return script_path


def _fault_wrapper_stdio_config(
    snapshot_path: Path,
    tmp_path: Path,
    wrapper_path: Path,
    evidence_path: Path,
    pid_path: Path,
) -> GameAdapterTransportConfig:
    """以真实 stdio 透明包装脚本拉起内层可强杀 MCP 子进程，并透传证据与 PID 文件路径。"""
    inner_command = (
        sys._base_executable,
        "-m",
        "civ5_agent_console.mcp_server",
        "serve",
        "--transport",
        "stdio",
        "--mock-snapshot",
        str(snapshot_path),
        "--snapshots-dir",
        str(tmp_path),
    )
    return GameAdapterTransportConfig(
        stdio=StdioTransportConfig(
            command=sys._base_executable,
            args=(
                str(wrapper_path),
                str(evidence_path),
                str(pid_path),
                *inner_command,
            ),
            env=PYTHON_ENV,
            cwd=ROOT,
        )
    )


def _research_evaluator():
    """构造 `set_research_tech` 标准写结果评估器：核对 executed 并提取科研变更摘要。"""
    return make_standard_write_evaluator(
        success_field="executed",
        summary_builder=lambda model: f"已切换研究科技为 {model.tech_type}",
        delta_extractor=lambda model: {
            "tech_id": model.tech_id,
            "tech_type": model.tech_type,
            "current_research_type": model.current_research_type,
            "turns_left": model.turns_left,
        },
    )


def _purchase_plot_evaluator():
    """构造 `purchase_city_asset(PLOT)` 标准写结果评估器：核对 purchased 并提取金币与归属变更。"""
    return make_standard_write_evaluator(
        success_field="purchased",
        summary_builder=lambda model: (
            f"城市 {model.city_id} 购买地块 ({model.x},{model.y}) 花费 {model.cost_paid} 金币"
        ),
        delta_extractor=lambda model: {
            "gold_before": model.gold_before,
            "gold_after": model.gold_after,
            "cost_paid": model.cost_paid,
            "new_owner_id": model.new_owner_id,
        },
    )


def _record_process_pids(
    processes: list[Any], seen_identities: set[ProcessIdentity]
) -> None:
    """在进程存活期间累积 PID 和创建时间，避免退出后将复用的 PID 误认作原进程。"""
    for process in list(processes):
        seen_identities.update(capture_process_tree_identities(process))


async def _close_and_verify_processes(
    state: AdapterState, processes: list[Any], seen_identities: set[ProcessIdentity]
) -> None:
    """关闭适配器、等待托管子进程退出并断言全部关联进程树已从内核彻底退出。"""
    _record_process_pids(processes, seen_identities)
    errors: list[BaseException] = []
    try:
        await asyncio.wait_for(state.aclose(), 15)
    except BaseException as exc:
        errors.append(exc)
    _record_process_pids(processes, seen_identities)
    for process in list(processes):
        if getattr(process, "returncode", None) is None:
            try:
                await asyncio.wait_for(process.wait(), 10)
            except BaseException as exc:
                errors.append(exc)
    _record_process_pids(processes, seen_identities)
    for process in list(processes):
        if process.returncode is None:
            errors.append(AssertionError("MCP 子进程关闭后缺少退出码"))
    try:
        await asyncio.to_thread(assert_process_tree_identities_exited, seen_identities)
    except BaseException as exc:
        errors.append(exc)
    if errors:
        if len(errors) == 1:
            raise errors[0]
        raise BaseExceptionGroup("MCP 进程回收与退出校验失败", errors)


async def _load_beijing_purchasable_plot(state: AdapterState) -> tuple[int, Any]:
    """从已同步缓存获取北京城 ID，并经真实只读工具查询首个当前买得起的可购买地块报价。"""
    cache = state.require_cache()
    city = next((item for item in cache.overview.our_cities if item.name == "北京"), None)
    assert city is not None, "同步缓存中缺少北京城摘要"
    async with state.operation():
        reply = await asyncio.wait_for(
            state.call_tool(
                "get_city_detail",
                {"city_id": city.city_id, "include_purchasable": True},
                expected_model=CityDetailDTO,
            ),
            20,
        )
    assert reply.kind is McpOutcomeKind.OK
    assert isinstance(reply.model, CityDetailDTO)
    plot = next((item for item in reply.model.purchasable_plots if item.can_afford_now), None)
    assert plot is not None, "北京城缺少当前可购买地块"
    return city.city_id, plot


def _result_leak_blob(result: WriteExecutionResult[Any]) -> str:
    """把完整写执行结果（含 outcome、verdict、receipt 与 repr/str）序列化为单一泄漏扫描文本。"""
    outcome = result.outcome
    outcome_payload: dict[str, Any] | None = None
    if outcome is not None:
        model = outcome.model
        if model is not None and hasattr(model, "model_dump"):
            dumped_model: Any = model.model_dump(mode="json")
        elif isinstance(model, (dict, str, int, float, bool)) or model is None:
            dumped_model = model
        else:
            dumped_model = repr(model)
        outcome_payload = {
            "kind": outcome.kind.value,
            "tool_name": outcome.tool_name,
            "raw_payload": outcome.raw_payload,
            "model": dumped_model,
            "confirm_required": (
                outcome.confirm_required.model_dump(mode="json")
                if outcome.confirm_required is not None
                else None
            ),
            "read_only_blocked": (
                outcome.read_only_blocked.model_dump(mode="json")
                if outcome.read_only_blocked is not None
                else None
            ),
            "tool_error": (
                outcome.tool_error.model_dump(mode="json")
                if outcome.tool_error is not None
                else None
            ),
            "remediation_hint": outcome.remediation_hint,
        }
    verdict = result.verdict
    verdict_payload = {
        "status": verdict.status.value,
        "summary": verdict.summary,
        "delta_observation": verdict.delta_observation,
        "derived_pending_prompts": list(verdict.derived_pending_prompts),
        "error_code": verdict.error_code,
        "error_message": verdict.error_message,
        "new_turn_seq": verdict.new_turn_seq,
        "invalidate_cache": verdict.invalidate_cache,
    }
    receipt_payload = (
        result.receipt.model_dump(mode="json") if result.receipt is not None else None
    )
    payload = {
        "status": result.status.value,
        "tool_name": result.tool_name,
        "confirmation_sent": result.confirmation_sent,
        "confirm_token_auto_consumed": result.confirm_token_auto_consumed,
        "call_count": result.call_count,
        "outcome": outcome_payload,
        "verdict": verdict_payload,
        "receipt": receipt_payload,
    }
    return "\n".join(
        (
            repr(result),
            str(result),
            json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
        )
    )


def _assert_no_token_leak(blob: str, token: str) -> None:
    """断言扫描文本既无该确认令牌明文，也无任何 `tok_` 形态未脱敏令牌片段残留。"""
    assert token not in blob, "检测到确认令牌明文泄漏"
    assert _TOKEN_PATTERN.search(blob) is None, "检测到未脱敏令牌片段残留"


@pytest.mark.asyncio
async def test_layer2_e3_integration_writable_mock_direct_write_zero_token(
    tmp_path: Path,
    stdio_processes: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真可写 MOCK 零令牌直写：单下行提交、回执三字段正确、缓存失效且重同步证实科研切换生效。"""
    snapshot_path = _isolated_snapshot(tmp_path)
    state = AdapterState(
        config=_stdio_config(snapshot_path, tmp_path),
        asset_store=DiskStore(tmp_path),
    )
    kernel = WriteConfirmationKernel(state)
    calls: list[dict[str, Any]] = []
    seen_identities: set[ProcessIdentity] = set()
    original_call = state.call_tool

    async def record_call(name, args, **options):
        """记录每次真实下行工具名与参数快照并原样转发，同时实时采样子进程树。"""
        calls.append(
            {
                "name": name,
                "arguments": json.loads(json.dumps(args)),
                "confirmation_sent": options.get("confirmation_sent", False),
            }
        )
        _record_process_pids(stdio_processes, seen_identities)
        try:
            return await original_call(name, args, **options)
        finally:
            _record_process_pids(stdio_processes, seen_identities)

    monkeypatch.setattr(state, "call_tool", record_call)
    body_exc: BaseException | None = None
    try:
        context = await asyncio.wait_for(
            state.synchronize("e3-mock-direct-write"), 30
        )
        assert context.game_id == "e3-mock-direct-write"
        assert context.turn_number == 45
        assert len(stdio_processes) == 1
        _record_process_pids(stdio_processes, seen_identities)
        before_cache = state.require_cache()
        assert before_cache.game_id == "e3-mock-direct-write"
        assert before_cache.turn_number == 45

        kernel_start = len(calls)
        result = await asyncio.wait_for(
            kernel.execute(
                WriteDispatchRequest(
                    tool_name="set_research_tech",
                    arguments={"tech": "TECH_PHILOSOPHY"},
                    expected_model=SetResearchResultDTO,
                    evaluator=_research_evaluator(),
                    command_id="cmd-e3-direct-research",
                )
            ),
            30,
        )
        kernel_calls = calls[kernel_start:]
        assert len(kernel_calls) == 1, "直接写场景底层必须恰发 1 次写下行"
        assert kernel_calls[0]["name"] == "set_research_tech"
        assert kernel_calls[0]["arguments"] == {"tech": "TECH_PHILOSOPHY"}
        assert "confirm_token" not in kernel_calls[0]["arguments"]
        assert kernel_calls[0]["confirmation_sent"] is False

        assert result.status is WriteSettlementStatus.COMMITTED
        assert result.tool_name == "set_research_tech"
        assert result.confirmation_sent is False
        assert result.confirm_token_auto_consumed is False
        assert result.call_count == 1
        assert result.receipt is not None
        assert result.receipt.command_id == "cmd-e3-direct-research"
        assert result.receipt.ok is True
        assert result.receipt.side_effect_committed is True
        assert result.receipt.confirm_token_auto_consumed is False
        assert result.receipt.error_code is None
        assert result.verdict.status is WriteSettlementStatus.COMMITTED
        assert result.verdict.invalidate_cache is True
        assert result.verdict.error_code is None
        assert result.outcome is not None
        assert result.outcome.kind is McpOutcomeKind.OK
        assert isinstance(result.outcome.model, SetResearchResultDTO)
        assert result.outcome.model.executed is True
        assert result.outcome.model.tech_type == "TECH_PHILOSOPHY"
        assert result.outcome.model.tech_id == 19
        assert result.receipt.delta_observation["tech_type"] == "TECH_PHILOSOPHY"
        assert kernel.is_isolated is False
        assert kernel.unresolved_writes == ()

        with pytest.raises(ValueError):
            state.require_cache()
        assert state.require_turn().turn_number == 45

        resync = await asyncio.wait_for(
            state.synchronize("e3-mock-direct-write"), 30
        )
        assert resync.turn_number == 45
        assert state.require_cache().game_id == "e3-mock-direct-write"
        async with state.operation():
            reply = await asyncio.wait_for(
                state.call_tool(
                    "get_progression_options",
                    {"scope": "RESEARCH"},
                    expected_model=ProgressionOptionsDTO,
                ),
                20,
            )
        assert reply.kind is McpOutcomeKind.OK
        assert isinstance(reply.model, ProgressionOptionsDTO)
        research = reply.model.research
        assert research is not None
        assert research.current_research is not None
        assert research.current_research.tech_type == "TECH_PHILOSOPHY"
        assert research.current_research.tech_id == 19
        assert research.current_research.is_current is True
    except BaseException as exc:
        body_exc = exc
    finally:
        cleanup_exc: BaseException | None = None
        try:
            await _close_and_verify_processes(state, stdio_processes, seen_identities)
        except BaseException as exc:
            cleanup_exc = exc
        if body_exc is not None:
            if cleanup_exc is not None:
                raise BaseExceptionGroup(
                    "直接写测试主体与进程回收均失败", [body_exc, cleanup_exc]
                ) from None
            raise body_exc
        if cleanup_exc is not None:
            raise cleanup_exc


@pytest.mark.asyncio
async def test_layer2_e3_integration_writable_mock_confirm_token_auto_consumed(
    tmp_path: Path,
    stdio_processes: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """真可写 MOCK 两步写：自动核销服务端令牌、仅二次新增顶层字段、金币与地块归属真实变更且零泄漏。"""
    caplog.set_level(logging.DEBUG)
    snapshot_path = _isolated_snapshot(tmp_path)
    state = AdapterState(
        config=_stdio_config(snapshot_path, tmp_path),
        asset_store=DiskStore(tmp_path),
    )
    kernel = WriteConfirmationKernel(state)
    calls: list[dict[str, Any]] = []
    issued_tokens: list[str] = []
    seen_identities: set[ProcessIdentity] = set()
    original_call = state.call_tool

    async def record_call(name, args, **options):
        """记录真实下行调用与参数快照，并静默采集服务端签发令牌供精确断言。"""
        calls.append(
            {
                "name": name,
                "arguments": json.loads(json.dumps(args)),
                "confirmation_sent": options.get("confirmation_sent", False),
            }
        )
        _record_process_pids(stdio_processes, seen_identities)
        try:
            outcome = await original_call(name, args, **options)
        finally:
            _record_process_pids(stdio_processes, seen_identities)
        confirm = getattr(outcome, "confirm_required", None)
        if getattr(outcome, "kind", None) is McpOutcomeKind.CONFIRM_REQUIRED and confirm is not None:
            issued_tokens.append(confirm.confirm_token)
        return outcome

    monkeypatch.setattr(state, "call_tool", record_call)
    body_exc: BaseException | None = None
    try:
        context = await asyncio.wait_for(
            state.synchronize("e3-mock-confirm-write"), 30
        )
        assert context.game_id == "e3-mock-confirm-write"
        assert context.turn_number == 45
        assert len(stdio_processes) == 1
        _record_process_pids(stdio_processes, seen_identities)
        before_cache = state.require_cache()
        assert before_cache.intel.economy is not None
        assert before_cache.intel.economy.gold == _INITIAL_GOLD

        city_id, plot = await _load_beijing_purchasable_plot(state)
        assert city_id == 1
        assert (plot.x, plot.y) == _EXPECTED_BOUGHT_PLOT
        assert plot.gold_cost == _EXPECTED_PLOT_COST
        assert (plot.x, plot.y) not in before_cache.tiles
        arguments = {
            "city_id": city_id,
            "asset_kind": "PLOT",
            "target_x": plot.x,
            "target_y": plot.y,
        }

        kernel_start = len(calls)
        result = await asyncio.wait_for(
            kernel.execute(
                WriteDispatchRequest(
                    tool_name="purchase_city_asset",
                    arguments=arguments,
                    expected_model=PurchasePlotResultDTO,
                    evaluator=_purchase_plot_evaluator(),
                    command_id="cmd-e3-buy-plot",
                )
            ),
            30,
        )
        kernel_calls = calls[kernel_start:]
        assert len(kernel_calls) == 2, "两步写场景底层必须恰发 2 次工具调用"
        assert [entry["name"] for entry in kernel_calls] == [
            "purchase_city_asset",
            "purchase_city_asset",
        ]
        first_args = kernel_calls[0]["arguments"]
        second_args = kernel_calls[1]["arguments"]
        assert first_args == arguments
        assert "confirm_token" not in first_args
        assert kernel_calls[0]["confirmation_sent"] is False
        assert kernel_calls[1]["confirmation_sent"] is True
        assert set(second_args) - set(first_args) == {"confirm_token"}
        assert set(first_args) - set(second_args) == set()
        assert {key: second_args[key] for key in first_args} == first_args
        token = second_args["confirm_token"]
        assert isinstance(token, str)
        assert _TOKEN_PATTERN.fullmatch(token) is not None
        assert len(issued_tokens) == 1
        assert token == issued_tokens[0]

        assert result.status is WriteSettlementStatus.COMMITTED
        assert result.tool_name == "purchase_city_asset"
        assert result.confirmation_sent is True
        assert result.confirm_token_auto_consumed is True
        assert result.call_count == 2
        assert result.receipt is not None
        assert result.receipt.command_id == "cmd-e3-buy-plot"
        assert result.receipt.ok is True
        assert result.receipt.side_effect_committed is True
        assert result.receipt.confirm_token_auto_consumed is True
        assert result.receipt.error_code is None
        assert result.receipt.delta_observation["gold_before"] == _INITIAL_GOLD
        assert result.receipt.delta_observation["gold_after"] == (
            _INITIAL_GOLD - _EXPECTED_PLOT_COST
        )
        assert result.receipt.delta_observation["cost_paid"] == _EXPECTED_PLOT_COST
        assert result.receipt.delta_observation["new_owner_id"] == _ACTIVE_PLAYER_ID
        assert result.receipt.derived_pending_prompts == []
        assert result.receipt.summary.strip() != ""
        assert result.verdict.status is WriteSettlementStatus.COMMITTED
        assert result.verdict.error_code is None
        assert result.verdict.invalidate_cache is True
        assert result.outcome is not None
        assert result.outcome.kind is McpOutcomeKind.OK
        assert isinstance(result.outcome.model, PurchasePlotResultDTO)
        purchased = result.outcome.model
        assert purchased.purchased is True
        assert purchased.city_id == city_id
        assert (purchased.x, purchased.y) == _EXPECTED_BOUGHT_PLOT
        assert purchased.expected_cost == _EXPECTED_PLOT_COST
        assert purchased.cost_paid == _EXPECTED_PLOT_COST
        assert purchased.gold_before == _INITIAL_GOLD
        assert purchased.gold_after == _INITIAL_GOLD - _EXPECTED_PLOT_COST
        assert purchased.new_owner_id == _ACTIVE_PLAYER_ID
        assert purchased.timed_out is False
        assert kernel.is_isolated is False
        assert kernel.unresolved_writes == ()

        _assert_no_token_leak(_result_leak_blob(result), token)
        assert "写确认内核发起自动二次确认" in caplog.text
        _assert_no_token_leak(caplog.text, token)

        resync = await asyncio.wait_for(
            state.synchronize("e3-mock-confirm-write"), 30
        )
        assert resync.turn_number == 45
        after_cache = state.require_cache()
        assert after_cache.intel.economy is not None
        assert after_cache.intel.economy.gold == _INITIAL_GOLD - _EXPECTED_PLOT_COST
        assert after_cache.intel.economy.gold == purchased.gold_after
        bought_tile = after_cache.tiles.get(_EXPECTED_BOUGHT_PLOT)
        assert bought_tile is not None
        assert bought_tile.owner_id == _ACTIVE_PLAYER_ID
        assert bought_tile.owner_id == purchased.new_owner_id
        assert (bought_tile.x, bought_tile.y) == _EXPECTED_BOUGHT_PLOT
    except BaseException as exc:
        body_exc = exc
    finally:
        cleanup_exc: BaseException | None = None
        try:
            await _close_and_verify_processes(state, stdio_processes, seen_identities)
        except BaseException as exc:
            cleanup_exc = exc
        if body_exc is not None:
            if cleanup_exc is not None:
                raise BaseExceptionGroup(
                    "两步确认写测试主体与进程回收均失败", [body_exc, cleanup_exc]
                ) from None
            raise body_exc
        if cleanup_exc is not None:
            raise cleanup_exc


@pytest.mark.asyncio
async def test_layer2_e3_integration_readonly_mock_intercepts_write(
    tmp_path: Path,
    stdio_processes: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真 `--read-only` MOCK：写工具单下行零副作用前拒、未决隔离不触发、缓存有效且只读查询正常。"""
    snapshot_path = _isolated_snapshot(tmp_path)
    state = AdapterState(
        config=_stdio_config(snapshot_path, tmp_path, read_only=True),
        asset_store=DiskStore(tmp_path),
    )
    kernel = WriteConfirmationKernel(state)
    calls: list[dict[str, Any]] = []
    seen_identities: set[ProcessIdentity] = set()
    original_call = state.call_tool

    async def record_call(name, args, **options):
        """记录只读进程下的全部工具调用并原样转发，同时实时采样子进程树。"""
        calls.append(
            {
                "name": name,
                "arguments": json.loads(json.dumps(args)),
                "confirmation_sent": options.get("confirmation_sent", False),
            }
        )
        _record_process_pids(stdio_processes, seen_identities)
        try:
            return await original_call(name, args, **options)
        finally:
            _record_process_pids(stdio_processes, seen_identities)

    monkeypatch.setattr(state, "call_tool", record_call)
    body_exc: BaseException | None = None
    try:
        context = await asyncio.wait_for(
            state.synchronize("e3-mock-readonly"), 30
        )
        assert context.game_id == "e3-mock-readonly"
        assert context.turn_number == 45
        assert len(stdio_processes) == 1
        _record_process_pids(stdio_processes, seen_identities)
        before_cache = state.require_cache()
        generation_before = state.perception._generation
        resolved_before = state.resolve_entity(101, "UNIT")
        assert resolved_before is not None and resolved_before.short_code == "U1"

        kernel_start = len(calls)
        result = await asyncio.wait_for(
            kernel.execute(
                WriteDispatchRequest(
                    tool_name="set_research_tech",
                    arguments={"tech": "TECH_PHILOSOPHY"},
                    expected_model=SetResearchResultDTO,
                    evaluator=_research_evaluator(),
                    command_id="cmd-e3-readonly-write",
                )
            ),
            30,
        )
        kernel_calls = calls[kernel_start:]
        assert len(kernel_calls) == 1, "只读拦截场景底层必须恰发 1 次写下行"
        assert kernel_calls[0]["name"] == "set_research_tech"
        assert kernel_calls[0]["arguments"] == {"tech": "TECH_PHILOSOPHY"}
        assert "confirm_token" not in kernel_calls[0]["arguments"]
        assert kernel_calls[0]["confirmation_sent"] is False

        assert result.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
        assert result.tool_name == "set_research_tech"
        assert result.confirmation_sent is False
        assert result.confirm_token_auto_consumed is False
        assert result.call_count == 1
        assert result.receipt is not None
        assert result.receipt.command_id == "cmd-e3-readonly-write"
        assert result.receipt.ok is False
        assert result.receipt.side_effect_committed is False
        assert result.receipt.confirm_token_auto_consumed is False
        assert result.receipt.error_code == "READ_ONLY_MODE"
        assert result.receipt.error_message is not None
        assert result.receipt.error_message.strip() != ""
        assert result.receipt.summary.strip() != ""
        assert result.receipt.delta_observation == {}
        assert result.receipt.derived_pending_prompts == []
        assert result.receipt.new_turn_seq is None
        assert result.verdict.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
        assert result.verdict.error_code == "READ_ONLY_MODE"
        assert result.verdict.invalidate_cache is False
        assert result.outcome is not None
        assert result.outcome.kind is McpOutcomeKind.READ_ONLY_BLOCKED
        assert result.outcome.read_only_blocked is not None
        assert result.outcome.read_only_blocked.executed is False
        assert result.outcome.read_only_blocked.blocked_by == "READ_ONLY_MODE"
        assert result.outcome.read_only_blocked.tool_name == "set_research_tech"
        assert result.outcome.read_only_blocked.error_reason.strip() != ""

        assert kernel.is_isolated is False
        assert kernel.unresolved_writes == ()
        assert state.perception._generation == generation_before
        after_cache = state.require_cache()
        assert after_cache.game_id == before_cache.game_id
        assert after_cache.turn_number == before_cache.turn_number
        assert after_cache.intel == before_cache.intel
        resolved_after = state.resolve_entity(101, "UNIT")
        assert resolved_after is not None and resolved_after.short_code == "U1"

        read_start = len(calls)
        async with state.operation():
            overview_reply = await asyncio.wait_for(
                state.call_tool(
                    "get_turn_overview", {}, expected_model=TurnOverviewDTO
                ),
                20,
            )
        assert calls[read_start]["name"] == "get_turn_overview"
        assert overview_reply.kind is McpOutcomeKind.OK
        assert overview_reply.model is not None
        assert overview_reply.model.turn_number == 45
        async with state.operation():
            research_reply = await asyncio.wait_for(
                state.call_tool(
                    "get_progression_options",
                    {"scope": "RESEARCH"},
                    expected_model=ProgressionOptionsDTO,
                ),
                20,
            )
        assert research_reply.kind is McpOutcomeKind.OK
        assert isinstance(research_reply.model, ProgressionOptionsDTO)
        assert research_reply.model.research is not None
        assert research_reply.model.research.current_research is not None
        assert (
            research_reply.model.research.current_research.tech_type
            == "TECH_CONSTRUCTION"
        )
    except BaseException as exc:
        body_exc = exc
    finally:
        cleanup_exc: BaseException | None = None
        try:
            await _close_and_verify_processes(state, stdio_processes, seen_identities)
        except BaseException as exc:
            cleanup_exc = exc
        if body_exc is not None:
            if cleanup_exc is not None:
                raise BaseExceptionGroup(
                    "只读拦截测试主体与进程回收均失败", [body_exc, cleanup_exc]
                ) from None
            raise body_exc
        if cleanup_exc is not None:
            raise cleanup_exc


@pytest.mark.asyncio
async def test_layer2_e3_integration_fault_mid_confirm_process_kill_isolates(
    tmp_path: Path,
    stdio_processes: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实 stdio 包装器于二发带令牌请求到达管道后记证强杀内层服务，验证确认位、隔离与断连态门禁拆分。"""
    snapshot_path = _isolated_snapshot(tmp_path)
    wrapper_path = _write_fault_wrapper_script(tmp_path)
    evidence_path = tmp_path / "e3_confirm_request_evidence.json"
    pid_path = tmp_path / "e3_stdio_wrapper_pids.json"
    state = AdapterState(
        config=_fault_wrapper_stdio_config(
            snapshot_path, tmp_path, wrapper_path, evidence_path, pid_path
        ),
        asset_store=DiskStore(tmp_path),
    )
    kernel = WriteConfirmationKernel(state)
    calls: list[dict[str, Any]] = []
    issued_tokens: list[str] = []
    seen_identities: set[ProcessIdentity] = set()
    original_call = state.call_tool

    async def record_call(name, args, **options):
        """记录真实下行调用与参数快照，静默采集首发令牌并原样转发真实 stdio 请求。"""
        calls.append(
            {
                "name": name,
                "arguments": json.loads(json.dumps(args)),
                "confirmation_sent": options.get("confirmation_sent", False),
            }
        )
        _record_process_pids(stdio_processes, seen_identities)
        try:
            outcome = await original_call(name, args, **options)
        finally:
            _record_process_pids(stdio_processes, seen_identities)
        confirm = getattr(outcome, "confirm_required", None)
        if getattr(outcome, "kind", None) is McpOutcomeKind.CONFIRM_REQUIRED and confirm is not None:
            issued_tokens.append(confirm.confirm_token)
        return outcome

    monkeypatch.setattr(state, "call_tool", record_call)
    body_exc: BaseException | None = None
    try:
        context = await asyncio.wait_for(
            state.synchronize("e3-mock-fault-mid-confirm"), 30
        )
        assert context.game_id == "e3-mock-fault-mid-confirm"
        assert context.turn_number == 45
        assert len(stdio_processes) == 1
        _record_process_pids(stdio_processes, seen_identities)
        assert pid_path.is_file(), "stdio 包装器未记录内层 MCP 子进程 PID"
        pid_payload = json.loads(pid_path.read_text(encoding="utf-8"))
        wrapper_pid = pid_payload["wrapper_pid"]
        child_pid = pid_payload["child_pid"]
        assert wrapper_pid == stdio_processes[0].pid
        assert type(child_pid) is int and child_pid != wrapper_pid
        tree = capture_process_tree_identities(stdio_processes[0])
        seen_identities.update(tree)
        assert child_pid in {item.pid for item in tree}
        assert state._session.state is McpSessionStateEnum.READY
        assert not evidence_path.exists()

        city_id, plot = await _load_beijing_purchasable_plot(state)
        arguments = {
            "city_id": city_id,
            "asset_kind": "PLOT",
            "target_x": plot.x,
            "target_y": plot.y,
        }

        kernel_start = len(calls)
        with pytest.raises(GameAdapterFaultError) as caught:
            await asyncio.wait_for(
                kernel.execute(
                    WriteDispatchRequest(
                        tool_name="purchase_city_asset",
                        arguments=arguments,
                        expected_model=PurchasePlotResultDTO,
                        evaluator=_purchase_plot_evaluator(),
                        command_id="cmd-e3-fault-confirm",
                        timeout_sec=10,
                    )
                ),
                30,
            )
        fault_exc = caught.value
        kernel_calls = calls[kernel_start:]
        assert len(kernel_calls) == 2
        assert [entry["name"] for entry in kernel_calls] == [
            "purchase_city_asset",
            "purchase_city_asset",
        ]
        first_args = kernel_calls[0]["arguments"]
        second_args = kernel_calls[1]["arguments"]
        assert first_args == arguments
        assert "confirm_token" not in first_args
        assert kernel_calls[0]["confirmation_sent"] is False
        assert kernel_calls[1]["confirmation_sent"] is True
        assert set(second_args) - set(first_args) == {"confirm_token"}
        token = second_args["confirm_token"]
        assert isinstance(token, str)
        assert _TOKEN_PATTERN.fullmatch(token) is not None
        assert len(issued_tokens) == 1
        assert token == issued_tokens[0]

        assert evidence_path.is_file(), "真实 stdio 包装器未从 stdin 管道收到带令牌购地请求"
        evidence_text = evidence_path.read_text(encoding="utf-8")
        evidence = json.loads(evidence_text)
        assert evidence["wrapper_pid"] == wrapper_pid
        assert evidence["child_pid"] == child_pid
        assert evidence["jsonrpc"] == "2.0"
        assert evidence["method"] == "tools/call"
        assert type(evidence["request_id"]) in (int, str)
        if type(evidence["request_id"]) is str:
            assert evidence["request_id"] != ""
        assert evidence["tool_name"] == "purchase_city_asset"
        assert evidence["has_confirm_token"] is True
        assert evidence["confirm_token_sha256"] == hashlib.sha256(
            issued_tokens[0].encode("utf-8")
        ).hexdigest()
        assert evidence["child_alive_before_kill"] is True
        assert evidence["child_killed"] is True
        assert evidence["kill_error"] is None
        assert (
            type(evidence["child_returncode"]) is int
            and evidence["child_returncode"] != 0
        )
        _assert_no_token_leak(evidence_text, token)

        assert fault_exc.fault.confirmation_sent is True
        assert fault_exc.confirmation_sent is True
        assert fault_exc.retryable is False
        assert fault_exc.fault.tool_name == "purchase_city_asset"
        assert fault_exc.fault.details.get("phase") == "CONFIRM_CALL"
        fault_blob = "\n".join(
            (
                str(fault_exc),
                repr(fault_exc),
                json.dumps(fault_exc.to_dict(), ensure_ascii=False, default=str),
                fault_exc.fault.model_dump_json(),
            )
        )
        _assert_no_token_leak(fault_blob, token)

        assert kernel.is_isolated is True
        assert len(kernel.unresolved_writes) == 1
        record = kernel.unresolved_writes[0]
        assert record.tool_name == "purchase_city_asset"
        assert record.confirmation_sent is True
        assert record.phase == "CONFIRM_CALL"
        assert record.cancelled is False
        assert record.reason_code == fault_exc.fault.code
        record_blob = "\n".join((str(record), repr(record)))
        _assert_no_token_leak(record_blob, token)

        with pytest.raises(GameAdapterFaultError) as cache_exc:
            state.require_cache()
        assert cache_exc.value.code == "ADAPTER_UNAVAILABLE"
        assert state._session.state is McpSessionStateEnum.FAULTED

        calls_before_block = len(calls)
        with pytest.raises(GameAdapterFaultError) as isolated_exc:
            kernel.assert_not_isolated(tool_name="set_research_tech")
        assert isolated_exc.value.code == "UNRESOLVED_WRITE_ISOLATED"
        assert isolated_exc.value.fault.confirmation_sent is True
        assert isolated_exc.value.retryable is False
        with pytest.raises(GameAdapterFaultError) as blocked_exc:
            await asyncio.wait_for(
                kernel.execute(
                    WriteDispatchRequest(
                        tool_name="set_research_tech",
                        arguments={"tech": "TECH_PHILOSOPHY"},
                        expected_model=SetResearchResultDTO,
                        evaluator=_research_evaluator(),
                        command_id="cmd-e3-after-fault",
                    )
                ),
                10,
            )
        assert len(calls) == calls_before_block, "断连态禁止产生任何新增写下行"
        assert blocked_exc.value.code == "ADAPTER_UNAVAILABLE", (
            "强杀断连后实际写入口应由会话健康门禁严格返回 ADAPTER_UNAVAILABLE"
        )
        assert blocked_exc.value.retryable is False
        assert state._session.state is McpSessionStateEnum.FAULTED
        assert kernel.is_isolated is True
        _record_process_pids(stdio_processes, seen_identities)
    except BaseException as exc:
        body_exc = exc
    finally:
        # 证据文件只有 PID，退出后不能据此重新采样，否则可能绑定到复用该 PID 的进程。
        recorded_pids: set[int] = set()
        if pid_path.is_file():
            try:
                pid_payload = json.loads(pid_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            else:
                for key in ("wrapper_pid", "child_pid"):
                    value = pid_payload.get(key)
                    if type(value) is int:
                        recorded_pids.add(value)
        cleanup_exc: BaseException | None = None
        try:
            await _close_and_verify_processes(state, stdio_processes, seen_identities)
            assert recorded_pids <= {item.pid for item in seen_identities}
        except BaseException as exc:
            cleanup_exc = exc
        if body_exc is not None:
            if cleanup_exc is not None:
                raise BaseExceptionGroup(
                    "二发强杀故障测试主体与进程回收均失败", [body_exc, cleanup_exc]
                ) from None
            raise body_exc
        if cleanup_exc is not None:
            raise cleanup_exc


@pytest.mark.asyncio
async def test_layer2_e3_integration_live_session_unresolved_write_blocks_execute_allows_readonly(
    tmp_path: Path,
    stdio_processes: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """在线健康 stdio 会话提交后钩子异常触发未决隔离：只读对账不锁死，实际写入口由隔离门卫严格零下行拦截。"""
    caplog.set_level(logging.DEBUG)
    snapshot_path = _isolated_snapshot(tmp_path)
    state = AdapterState(
        config=_stdio_config(snapshot_path, tmp_path),
        asset_store=DiskStore(tmp_path),
    )
    kernel = WriteConfirmationKernel(state)
    calls: list[dict[str, Any]] = []
    issued_tokens: list[str] = []
    hook_invocations: list[dict[str, Any]] = []
    seen_identities: set[ProcessIdentity] = set()
    original_call = state.call_tool

    async def record_call(name, args, **options):
        """记录真实下行调用与参数快照，静默采集服务端签发令牌并原样转发。"""
        calls.append(
            {
                "name": name,
                "arguments": json.loads(json.dumps(args)),
                "confirmation_sent": options.get("confirmation_sent", False),
            }
        )
        _record_process_pids(stdio_processes, seen_identities)
        try:
            outcome = await original_call(name, args, **options)
        finally:
            _record_process_pids(stdio_processes, seen_identities)
        confirm = getattr(outcome, "confirm_required", None)
        if getattr(outcome, "kind", None) is McpOutcomeKind.CONFIRM_REQUIRED and confirm is not None:
            issued_tokens.append(confirm.confirm_token)
        return outcome

    async def post_confirm_fail_hook(outcome, confirmation_sent):
        """在真实二发提交成功后记录提交事实并抛出受控异常，触发 POST_PROCESS 未决写隔离。"""
        model = outcome.model
        hook_invocations.append(
            {
                "confirmation_sent": confirmation_sent,
                "kind": outcome.kind,
                "tool_name": outcome.tool_name,
                "purchased": getattr(model, "purchased", None),
                "gold_after": getattr(model, "gold_after", None),
                "cost_paid": getattr(model, "cost_paid", None),
                "new_owner_id": getattr(model, "new_owner_id", None),
            }
        )
        raise RuntimeError("受控提交后处理钩子异常")

    monkeypatch.setattr(state, "call_tool", record_call)
    body_exc: BaseException | None = None
    try:
        context = await asyncio.wait_for(
            state.synchronize("e3-mock-live-isolation"), 30
        )
        assert context.game_id == "e3-mock-live-isolation"
        assert context.turn_number == 45
        assert len(stdio_processes) == 1
        _record_process_pids(stdio_processes, seen_identities)
        assert state._session.state is McpSessionStateEnum.READY
        before_cache = state.require_cache()
        assert before_cache.intel.economy is not None
        assert before_cache.intel.economy.gold == _INITIAL_GOLD

        city_id, plot = await _load_beijing_purchasable_plot(state)
        assert city_id == 1
        assert (plot.x, plot.y) == _EXPECTED_BOUGHT_PLOT
        assert plot.gold_cost == _EXPECTED_PLOT_COST
        assert (plot.x, plot.y) not in before_cache.tiles
        arguments = {
            "city_id": city_id,
            "asset_kind": "PLOT",
            "target_x": plot.x,
            "target_y": plot.y,
        }

        kernel_start = len(calls)
        with pytest.raises(GameAdapterFaultError) as caught:
            await asyncio.wait_for(
                kernel.execute(
                    WriteDispatchRequest(
                        tool_name="purchase_city_asset",
                        arguments=arguments,
                        expected_model=PurchasePlotResultDTO,
                        evaluator=_purchase_plot_evaluator(),
                        command_id="cmd-e3-live-post-hook",
                        timeout_sec=10,
                        post_confirm_hook=post_confirm_fail_hook,
                    )
                ),
                30,
            )
        fault_exc = caught.value
        kernel_calls = calls[kernel_start:]
        assert len(kernel_calls) == 2
        assert [entry["name"] for entry in kernel_calls] == [
            "purchase_city_asset",
            "purchase_city_asset",
        ]
        first_args = kernel_calls[0]["arguments"]
        second_args = kernel_calls[1]["arguments"]
        assert first_args == arguments
        assert "confirm_token" not in first_args
        assert kernel_calls[0]["confirmation_sent"] is False
        assert kernel_calls[1]["confirmation_sent"] is True
        assert set(second_args) - set(first_args) == {"confirm_token"}
        assert set(first_args) - set(second_args) == set()
        assert {key: second_args[key] for key in first_args} == first_args
        token = second_args["confirm_token"]
        assert isinstance(token, str)
        assert _TOKEN_PATTERN.fullmatch(token) is not None
        assert len(issued_tokens) == 1
        assert token == issued_tokens[0]

        assert fault_exc.fault.confirmation_sent is True
        assert fault_exc.confirmation_sent is True
        assert fault_exc.retryable is False
        assert fault_exc.fault.code == "WRITE_POST_HOOK_FAILED"
        assert fault_exc.fault.tool_name == "purchase_city_asset"
        assert fault_exc.fault.details.get("phase") == "POST_PROCESS"
        assert len(hook_invocations) == 1
        hook_invocation = hook_invocations[0]
        assert hook_invocation["confirmation_sent"] is True
        assert hook_invocation["kind"] is McpOutcomeKind.OK
        assert hook_invocation["tool_name"] == "purchase_city_asset"
        assert hook_invocation["purchased"] is True
        assert hook_invocation["gold_after"] == _INITIAL_GOLD - _EXPECTED_PLOT_COST
        assert hook_invocation["cost_paid"] == _EXPECTED_PLOT_COST
        assert hook_invocation["new_owner_id"] == _ACTIVE_PLAYER_ID

        fault_blob = "\n".join(
            (
                str(fault_exc),
                repr(fault_exc),
                json.dumps(fault_exc.to_dict(), ensure_ascii=False, default=str),
                fault_exc.fault.model_dump_json(),
            )
        )
        _assert_no_token_leak(fault_blob, token)

        assert kernel.is_isolated is True
        assert len(kernel.unresolved_writes) == 1
        record = kernel.unresolved_writes[0]
        assert record.command_id == "cmd-e3-live-post-hook"
        assert record.tool_name == "purchase_city_asset"
        assert record.confirmation_sent is True
        assert record.phase == "POST_PROCESS"
        assert record.cancelled is False
        assert record.reason_code == fault_exc.fault.code
        record_blob = "\n".join((str(record), repr(record)))
        _assert_no_token_leak(record_blob, token)
        _assert_no_token_leak(caplog.text, token)

        with pytest.raises(ValueError):
            state.require_cache()
        assert state._session.state is McpSessionStateEnum.READY
        assert len(stdio_processes) == 1
        _record_process_pids(stdio_processes, seen_identities)

        resync = await asyncio.wait_for(
            state.synchronize("e3-mock-live-isolation"), 30
        )
        assert resync.turn_number == 45
        assert state._session.state is McpSessionStateEnum.READY
        after_cache = state.require_cache()
        assert after_cache.intel.economy is not None
        assert after_cache.intel.economy.gold == _INITIAL_GOLD - _EXPECTED_PLOT_COST
        bought_tile = after_cache.tiles.get(_EXPECTED_BOUGHT_PLOT)
        assert bought_tile is not None
        assert bought_tile.owner_id == _ACTIVE_PLAYER_ID
        assert kernel.is_isolated is True

        read_only_start = len(calls)
        async with state.operation():
            overview_reply = await asyncio.wait_for(
                state.call_tool(
                    "get_turn_overview", {}, expected_model=TurnOverviewDTO
                ),
                20,
            )
        assert [entry["name"] for entry in calls[read_only_start:]] == [
            "get_turn_overview"
        ]
        assert overview_reply.kind is McpOutcomeKind.OK
        assert isinstance(overview_reply.model, TurnOverviewDTO)
        assert overview_reply.model.turn_number == 45
        assert state._session.state is McpSessionStateEnum.READY

        calls_before_write = len(calls)
        with pytest.raises(GameAdapterFaultError) as blocked_exc:
            await asyncio.wait_for(
                kernel.execute(
                    WriteDispatchRequest(
                        tool_name="set_research_tech",
                        arguments={"tech": "TECH_PHILOSOPHY"},
                        expected_model=SetResearchResultDTO,
                        evaluator=_research_evaluator(),
                        command_id="cmd-e3-live-isolated-write",
                    )
                ),
                10,
            )
        blocked = blocked_exc.value
        assert blocked.code == "UNRESOLVED_WRITE_ISOLATED"
        assert blocked.fault.confirmation_sent is True
        assert blocked.confirmation_sent is True
        assert blocked.retryable is False
        assert blocked.fault.details.get("latest_tool_name") == "purchase_city_asset"
        assert blocked.fault.details.get("latest_phase") == "POST_PROCESS"
        assert len(calls) == calls_before_write, "未决隔离下实际写入口禁止产生任何新增写下行"
        assert state._session.state is McpSessionStateEnum.READY
        assert kernel.is_isolated is True
        assert state.require_cache().intel.economy is not None
        assert state.require_cache().intel.economy.gold == _INITIAL_GOLD - _EXPECTED_PLOT_COST
        blocked_blob = "\n".join(
            (
                str(blocked),
                repr(blocked),
                json.dumps(blocked.to_dict(), ensure_ascii=False, default=str),
                blocked.fault.model_dump_json(),
            )
        )
        _assert_no_token_leak(blocked_blob, token)
        _assert_no_token_leak(caplog.text, token)
    except BaseException as exc:
        body_exc = exc
    finally:
        cleanup_exc: BaseException | None = None
        try:
            await _close_and_verify_processes(state, stdio_processes, seen_identities)
        except BaseException as exc:
            cleanup_exc = exc
        if body_exc is not None:
            if cleanup_exc is not None:
                raise BaseExceptionGroup(
                    "在线未决隔离测试主体与进程回收均失败", [body_exc, cleanup_exc]
                ) from None
            raise body_exc
        if cleanup_exc is not None:
            raise cleanup_exc
