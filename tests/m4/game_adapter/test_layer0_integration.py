"""真实 Civ5 MCP MOCK 双传输集成测试。"""
from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import mcp.client.stdio as stdio_client
import pytest

from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.mcp_session import (
    McpSessionManager,
    McpSessionStateEnum,
)
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas import BridgeStatusDTO, GameMetadataDTO, TurnOverviewDTO

ROOT = Path(__file__).resolve().parents[3]
MOCK = ROOT / "data" / "snapshots" / "default_turn45_ambush.json"
PYTHON_ENV = {
    "PYTHONPATH": os.pathsep.join(
        (
            str(ROOT / "src"),
            str(Path(sys.prefix) / "Lib" / "site-packages"),
            str(Path(sys.prefix) / "Lib" / "site-packages" / "win32"),
            str(Path(sys.prefix) / "Lib" / "site-packages" / "win32" / "lib"),
            str(Path(sys.prefix) / "Lib" / "site-packages" / "pywin32_system32"),
        )
    )
}
TOOLS = (
    ("get_turn_overview", TurnOverviewDTO),
    ("get_bridge_status", BridgeStatusDTO),
    ("get_game_metadata", GameMetadataDTO),
)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000


def stdio_config(tmp_path: Path, read_only: bool = False) -> GameAdapterTransportConfig:
    """使用生产默认解释器与环境启动真实服务，并隔离快照输出目录。"""
    return GameAdapterTransportConfig(
        stdio=StdioTransportConfig.for_civ5_mcp(
            mock_snapshot_path=MOCK,
            snapshots_dir=tmp_path,
            read_only=read_only,
            cwd=ROOT,
        )
    )


def fault_injection_stdio_config(tmp_path: Path) -> GameAdapterTransportConfig:
    """为 Windows 暂停与强杀故障注入绕过 venv 启动器 stub。"""
    # venv 的 python.exe 在 Windows 上可能先运行 redirector launcher stub，
    # 单独暂停 Popen 返回的 PID 会让真实服务继续运行，故障注入直接启动基础解释器。
    return GameAdapterTransportConfig(
        stdio=StdioTransportConfig.for_civ5_mcp(
            python_executable=sys._base_executable,
            env=PYTHON_ENV,
            mock_snapshot_path=MOCK,
            snapshots_dir=tmp_path,
            cwd=ROOT,
        )
    )


def free_port() -> int:
    """获取本机动态端口，避免与已有服务冲突。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def launch_http(port: int, tmp_path: Path) -> subprocess.Popen:
    """启动真实 HTTP 服务并等待监听，失败时回收子进程。"""
    command = [
        sys._base_executable,
        "-m",
        "civ5_agent_console.mcp_server",
        "serve",
        "--transport",
        "streamable-http",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--mock-snapshot",
        str(MOCK),
        "--snapshots-dir",
        str(tmp_path),
    ]
    proc = subprocess.Popen(
        command,
        cwd=ROOT,
        env={**os.environ, **PYTHON_ENV},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(150):
            if proc.poll() is not None:
                raise RuntimeError(f"HTTP 服务提前退出 {proc.returncode}")
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                return proc
            except OSError:
                await asyncio.sleep(0.1)
        raise TimeoutError("HTTP 服务未监听")
    except BaseException:
        proc.kill()
        proc.wait(timeout=10)
        raise


def stop_http(proc: subprocess.Popen) -> None:
    """在任何退出路径回收测试 HTTP 子进程。"""
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)


def http_config(port: int, credentials: bool = False) -> GameAdapterTransportConfig:
    """构造本地 HTTP 配置，必要时注入测试凭据。"""
    userinfo = "tester:url-secret-567@" if credentials else ""
    headers = {"X-Bridge-Auth": "header-secret-123"} if credentials else {}
    http_config = StreamableHttpTransportConfig(
        url=f"http://{userinfo}127.0.0.1:{port}/mcp",
        headers=headers,
        http_timeout_sec=2,
        sse_read_timeout_sec=2,
    )
    return GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=http_config,
    )


def suspend_process(pid: int) -> None:
    """暂停真实 Windows 服务以稳定构造在途请求，之后由测试强杀。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x0800, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        status = ctypes.WinDLL("ntdll").NtSuspendProcess(ctypes.c_void_p(handle))
        if status:
            raise OSError(f"NtSuspendProcess failed: {status}")
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


class _ProcessEntry32W(ctypes.Structure):
    """Windows Toolhelp 进程快照中的进程条目。"""

    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def process_tree_pids(root_pid: int) -> set[int]:
    """读取指定 Windows 进程及其当前所有后代 PID。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL

    snapshot = kernel.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        parent_by_pid: dict[int, int] = {}
        if kernel.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                parent_by_pid[entry.th32ProcessID] = entry.th32ParentProcessID
                if not kernel.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
        result = {root_pid}
        while True:
            descendants = {
                pid for pid, parent_pid in parent_by_pid.items() if parent_pid in result
            }
            expanded = result | descendants
            if expanded == result:
                return result
            result = expanded
    finally:
        kernel.CloseHandle(snapshot)


def process_is_alive(pid: int) -> bool:
    """通过 Windows 进程句柄判断 PID 对应进程是否仍在运行。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE,
        False,
        pid,
    )
    if not handle:
        error_code = ctypes.get_last_error()
        if error_code == 87:
            return False
        raise ctypes.WinError(error_code)
    try:
        wait_result = kernel.WaitForSingleObject(handle, 0)
        if wait_result == 0:
            return False
        if wait_result == 0x00000102:
            return True
        raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


async def assert_process_tree_exited(pids: set[int]) -> None:
    """断言托管 PID 及采集到的关联进程均已从 Windows 内核退出。"""
    deadline = time.monotonic() + 5.0
    alive_pids = sorted(pid for pid in pids if process_is_alive(pid))
    while alive_pids and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
        alive_pids = sorted(pid for pid in pids if process_is_alive(pid))
    assert not alive_pids, f"Windows 仍检测到存活的 MCP 进程 PID: {alive_pids}"


def capture_process_tree(process: subprocess.Popen) -> set[int]:
    """采集由 SDK 托管的子进程及其当前后代 PID。"""
    return process_tree_pids(process.pid)


@pytest.fixture
def stdio_processes(monkeypatch):
    """记录 SDK 创建的真实进程，便于核验 PID 与代际。"""
    inherited_pythonpath = os.environ.get("PYTHONPATH", "")
    source_pythonpath = PYTHON_ENV["PYTHONPATH"]
    if inherited_pythonpath:
        source_pythonpath = os.pathsep.join((source_pythonpath, inherited_pythonpath))
    monkeypatch.setenv("PYTHONPATH", source_pythonpath)
    processes = []
    original = stdio_client._create_platform_compatible_process

    async def capture(*args, **kwargs):
        """保留原始创建行为并记录返回的进程对象。"""
        process = await original(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(stdio_client, "_create_platform_compatible_process", capture)
    return processes


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["stdio", "http"])
@pytest.mark.parametrize("explicit", [True, False])
async def test_real_concurrent_calls(tmp_path, stdio_processes, transport, explicit):
    """双传输分别验证显式和惰性启动及混合强类型并发响应。"""
    free_port_value = free_port()
    proc = await launch_http(free_port_value, tmp_path) if transport == "http" else None
    manager = McpSessionManager(http_config(free_port_value) if proc else stdio_config(tmp_path))
    process_pids: set[int] = set()
    try:
        if explicit:
            await manager.start()
        calls = [manager.call_tool(name, expected_model=model) for name, model in TOOLS * 4]
        outcomes = await asyncio.wait_for(asyncio.gather(*calls), 30)
        for outcome, (name, model) in zip(outcomes, TOOLS * 4):
            assert outcome.kind is McpOutcomeKind.OK
            assert outcome.tool_name == name
            assert isinstance(outcome.model, model)
        assert manager.state is McpSessionStateEnum.READY
        if transport == "stdio":
            assert len(stdio_processes) == 1
            process_pids = capture_process_tree(stdio_processes[0])
    finally:
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    asyncio.create_task(manager.aclose()),
                    manager.aclose(),
                    manager.aclose(),
                ),
                15,
            )
        finally:
            if proc:
                stop_http(proc)
            else:
                for process in stdio_processes:
                    if process.returncode is None:
                        try:
                            process.kill()
                        except (ProcessLookupError, PermissionError):
                            pass
                    await asyncio.wait_for(process.wait(), 10)
    await manager.aclose()
    if transport == "stdio":
        assert stdio_processes[0].returncode is not None
        await assert_process_tree_exited(process_pids)
    for operation in (
        lambda: manager.start(),
        lambda: manager.reconnect(),
        lambda: manager.call_tool("get_turn_overview"),
    ):
        start = time.monotonic()
        with pytest.raises(GameAdapterFaultError) as error:
            await asyncio.wait_for(operation(), 1)
        assert time.monotonic() - start < 1
        assert error.value.code == "MCP_SESSION_CLOSED" and not error.value.retryable


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["stdio", "http"])
async def test_real_fault_and_explicit_reconnect(
    tmp_path, stdio_processes, transport, caplog, monkeypatch
):
    """强杀真实服务，验证在途雪崩、禁重启、脱敏与显式重连。"""
    port = free_port()
    proc = await launch_http(port, tmp_path) if transport == "http" else None
    manager = McpSessionManager(
        http_config(port, True) if proc else fault_injection_stdio_config(tmp_path)
    )
    caplog.set_level(logging.DEBUG)
    generations = []
    reconnected_process_pids: set[int] = set()
    original_create = McpSessionManager._create_transport_context

    def record_transport(*args, **kwargs):
        """记录底层传输创建次数，核验故障态不触发建连。"""
        generations.append(1)
        return original_create(*args, **kwargs)

    monkeypatch.setattr(McpSessionManager, "_create_transport_context", record_transport)
    try:
        await manager.start()
        target = proc if proc else stdio_processes[0]
        process_pids = capture_process_tree(target)
        suspend_process(target.pid)
        calls = [
            asyncio.create_task(
                manager.call_tool(
                    "get_turn_overview", confirmation_sent=bool(i % 2)
                )
            )
            for i in range(5)
        ]
        try:
            deadline = time.monotonic() + 2.0
            while manager._pending_request_count < 4 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert manager._pending_request_count >= 4
            start = time.monotonic()
            target.kill()
            results = await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), 10)
            assert time.monotonic() - start < 10
        finally:
            target_is_alive = (
                target.poll() is None
                if isinstance(target, subprocess.Popen)
                else target.returncode is None
            )
            if target_is_alive:
                try:
                    target.kill()
                except (ProcessLookupError, PermissionError):
                    pass
            if isinstance(target, subprocess.Popen):
                target.wait(timeout=10)
            else:
                await asyncio.wait_for(target.wait(), 10)
            await asyncio.gather(*calls, return_exceptions=True)
        await assert_process_tree_exited(process_pids)
        assert all(isinstance(result, GameAdapterFaultError) for result in results)
        assert [result.confirmation_sent for result in results] == [bool(i % 2) for i in range(5)]
        assert manager.state is McpSessionStateEnum.FAULTED and manager.last_fault is not None
        generation = manager._generation_id
        for operation in (
            lambda: manager.start(),
            lambda: manager.call_tool("get_turn_overview"),
        ):
            start = time.monotonic()
            with pytest.raises(GameAdapterFaultError):
                await asyncio.wait_for(operation(), 1)
            assert time.monotonic() - start < 1
        assert manager._generation_id == generation
        assert len(generations) == 1
        if transport == "http":
            assert manager.last_fault is not None
            fault_text = " ".join(
                (
                    str(manager.last_fault),
                    repr(manager.last_fault),
                    json.dumps(vars(manager.last_fault), default=str),
                )
            )
            for secret in ("url-secret-567", "header-secret-123"):
                assert secret not in fault_text
        if proc:
            stop_http(proc)
            proc = await launch_http(port, tmp_path)
        else:
            assert len(stdio_processes) == 1
            await asyncio.wait_for(stdio_processes[0].wait(), 5)
            assert stdio_processes[0].returncode is not None
        await asyncio.wait_for(manager.reconnect(), 20)
        assert manager.state is McpSessionStateEnum.READY and manager.last_fault is None
        assert len(generations) == 2
        outcome = await manager.call_tool(
            "get_turn_overview", expected_model=TurnOverviewDTO
        )
        assert outcome.kind is McpOutcomeKind.OK
        if transport == "stdio":
            assert len(stdio_processes) == 2
            reconnected_process_pids = capture_process_tree(stdio_processes[1])
        error_text = " ".join(
            str(result)
            + repr(result.fault)
            + json.dumps(result.to_dict(), default=str)
            for result in results
        )
        for secret in ("url-secret-567", "header-secret-123"):
            assert secret not in error_text
    finally:
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    asyncio.create_task(manager.aclose()), manager.aclose()
                ),
                15,
            )
        finally:
            if proc:
                stop_http(proc)
            else:
                for process in stdio_processes:
                    if process.returncode is None:
                        try:
                            process.kill()
                        except (ProcessLookupError, PermissionError):
                            pass
                    await asyncio.wait_for(process.wait(), 10)
    assert all(process.returncode is not None for process in stdio_processes)
    if transport == "stdio":
        await assert_process_tree_exited(process_pids | reconnected_process_pids)
    for secret in ("url-secret-567", "header-secret-123"):
        assert secret not in caplog.text


@pytest.mark.asyncio
async def test_real_snapshot_and_business_outcomes(tmp_path, stdio_processes):
    """验证真实标量快照、强类型误用与业务拒绝。"""
    data_before = {
        path.relative_to(ROOT / "data")
        for path in (ROOT / "data").rglob("*")
        if path.is_file()
    }
    manager = McpSessionManager(stdio_config(tmp_path))
    faulted_process_pids: set[int] = set()
    try:
        snapshot = await manager.call_tool("save_turn_snapshot", {"tag": "integration"})
        faulted_process_pids = capture_process_tree(stdio_processes[0])
        assert snapshot.kind is McpOutcomeKind.OK and isinstance(snapshot.raw_payload, str)
        path = Path(snapshot.raw_payload)
        assert path.is_file() and path.resolve().is_relative_to(tmp_path.resolve())
        confirm = await manager.call_tool("end_turn", {})
        assert confirm.kind is McpOutcomeKind.CONFIRM_REQUIRED and confirm.confirm_required
        invalid_requests = (
            ("unknown_tool_xyz", {}),
            ("get_unit_context_and_candidates", {"unit_id": "invalid"}),
            ("get_unit_context_and_candidates", {"unit_id": -1}),
        )
        for name, args in invalid_requests:
            result = await manager.call_tool(name, args)
            assert (
                result.kind is McpOutcomeKind.BUSINESS_REJECTED
                and result.tool_error
                and result.remediation_hint
            )
            assert manager.state is McpSessionStateEnum.READY
        with pytest.raises(GameAdapterFaultError) as error:
            await manager.call_tool(
                "save_turn_snapshot",
                {"tag": "bad-model"},
                expected_model=TurnOverviewDTO,
            )
        assert error.value.code == "MCP_RESPONSE_SCHEMA_INVALID"
        assert manager.state is McpSessionStateEnum.FAULTED
        await asyncio.wait_for(stdio_processes[0].wait(), 5)
        assert stdio_processes[0].returncode is not None
        await assert_process_tree_exited(faulted_process_pids)
    finally:
        await manager.aclose()
    readonly = McpSessionManager(stdio_config(tmp_path, read_only=True))
    readonly_process_pids: set[int] = set()
    try:
        result = await readonly.call_tool("end_turn", {})
        readonly_process_pids = capture_process_tree(stdio_processes[-1])
        assert (
            result.kind is McpOutcomeKind.READ_ONLY_BLOCKED
            and result.read_only_blocked
            and result.remediation_hint
        )
        assert readonly.state is McpSessionStateEnum.READY
    finally:
        await readonly.aclose()
    assert all(process.returncode is not None for process in stdio_processes)
    await assert_process_tree_exited(faulted_process_pids | readonly_process_pids)
    data_after = {
        path.relative_to(ROOT / "data")
        for path in (ROOT / "data").rglob("*")
        if path.is_file()
    }
    assert data_after == data_before


@pytest.mark.asyncio
async def test_real_faulted_close_from_external_tasks(tmp_path, stdio_processes):
    """真实子进程故障后跨 Task 并发关闭，验证回收和幂等。"""
    manager = McpSessionManager(stdio_config(tmp_path))
    try:
        await manager.start()
        process = stdio_processes[0]
        process.kill()
        await asyncio.wait_for(process.wait(), 5)
        with pytest.raises(GameAdapterFaultError):
            await asyncio.wait_for(manager.call_tool("get_turn_overview"), 10)
        assert manager.state is McpSessionStateEnum.FAULTED
        await asyncio.wait_for(
            asyncio.gather(
                asyncio.create_task(manager.aclose()),
                manager.aclose(),
                manager.aclose(),
            ),
            15,
        )
        await manager.aclose()
        assert manager.state is McpSessionStateEnum.CLOSED
        assert process.returncode is not None
    finally:
        await manager.aclose()

