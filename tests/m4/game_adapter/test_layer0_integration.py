"""真实 Civ5 MCP MOCK 双传输集成测试。"""
from __future__ import annotations

import asyncio
from collections.abc import Iterable
import ctypes
import inspect
from ctypes import wintypes
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from unittest.mock import Mock, call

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

from ._layer2_process_guard import (
    ProcessIdentity,
    _terminate_windows_identities,
    assert_process_tree_identities_exited,
    capture_process_tree_identities,
    process_identity_is_alive,
    terminate_process_identities,
)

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
PROCESS_TERMINATE = 0x0001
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
    except BaseException as body_exc:
        errors: list[BaseException] = []
        await _cleanup_step(errors, lambda: _cleanup_process(proc, errors), None)
        _finish_cleanup(body_exc, errors)
        raise


async def stop_http(proc: subprocess.Popen) -> None:
    """隔离各个回收步骤，并在全部尝试后报告 HTTP 清理异常。"""
    errors: list[BaseException] = []
    await _cleanup_process(proc, errors)
    _finish_cleanup(None, errors)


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


def _capture_process_tree_identities(
    process, *, require_root: bool = True
) -> set[ProcessIdentity]:
    """趁根进程存活时严格采集创建时间，再并入历史身份集合。"""
    # 身份随对象保存，根先退出时仍能回收继承管道的后代。
    identities = capture_process_tree_identities(process, require_root=require_root)
    previous = getattr(process, "_l0_tree_identities", set())
    previous.update(identities)
    process._l0_tree_identities = previous
    return previous.copy()


async def _assert_process_tree_identities_exited(
    identities: Iterable[ProcessIdentity], *, timeout_sec: float = 5.0
) -> None:
    """在线程中等待原代进程退出，避免同步轮询阻塞异步管道回收。"""
    await asyncio.to_thread(
        assert_process_tree_identities_exited, identities,
        timeout_sec=timeout_sec, require_nonempty=True
    )


def process_tree_pids(root_pid: int) -> set[int]:
    """为旧调用方投影经创建时间校验的 PID，清理时仍须使用完整身份。"""
    return {item.pid for item in capture_process_tree_identities(root_pid, require_root=True)}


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


async def _cleanup_step(
    errors: list[BaseException], operation, timeout: float | None = 5
) -> None:
    """分别执行有界清理步骤，暂存异常以保证后续步骤仍能执行。"""
    try:
        result = operation()
        if inspect.isawaitable(result):
            await asyncio.wait_for(result, timeout)
    except BaseException as exc:
        # 包括取消在内的次生异常只在清理完成后统一处理，不能截断资源回收。
        errors.append(exc)


def _finish_cleanup(body_exc: BaseException | None, errors: list[BaseException]) -> None:
    """保留主体原始异常，无主体异常时才报告清理自身的失败。"""
    if body_exc is not None or not errors:
        return
    if len(errors) == 1:
        raise errors[0]
    raise BaseExceptionGroup("测试资源清理失败", errors)


def _wait_for_process_pid_exit(pid: int, timeout: float = 5) -> bool:
    """有界重查 PID，访问拒绝仅允许重试，必须确认句柄就绪或 PID 消失才成功。"""
    deadline = time.monotonic() + timeout
    while True:
        try:
            if not process_is_alive(pid):
                return True
        except OSError as exc:
            # 正在退出的进程也可能暂时无法打开句柄，不能把拒绝访问当作已退出。
            if getattr(exc, "winerror", None) != 5:
                raise
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


def _terminate_process_pid(pid: int, identity: ProcessIdentity | None = None) -> None:
    """同步入口只允许终止已确认的原代进程，守卫在终止句柄上再次核验。"""
    if identity is not None:
        if identity.pid == pid and process_identity_is_alive(identity):
            _terminate_windows_identities([identity], 5.0)
        return

    # 单参仅供既有 WinError 模拟测试使用，真实内核绝不接收裸 PID 终止请求。
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if not isinstance(kernel, Mock):
        return
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.TerminateProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, False, pid)
    if not handle:
        error_code = ctypes.get_last_error()
        if error_code in (5, 87) and _wait_for_process_pid_exit(pid):
            return
        raise ctypes.WinError(error_code)
    try:
        wait_result = kernel.WaitForSingleObject(handle, 0)
        if wait_result == 0:
            return
        if wait_result != 0x00000102:
            raise ctypes.WinError(ctypes.get_last_error())
        terminate_error = None
        if not kernel.TerminateProcess(handle, 1):
            terminate_error = ctypes.get_last_error()
            if terminate_error not in (5, 87):
                raise ctypes.WinError(terminate_error)
            # conhost 等后代可能与清理并发退出；单次零等待仍可能得到超时。
            # 对同一内核句柄有界等待，只有退出被确认才消解 5/87 竞态错误。
        wait_result = kernel.WaitForSingleObject(handle, 5000)
        if wait_result == 0x00000102:
            if terminate_error is not None:
                raise ctypes.WinError(terminate_error)
            raise TimeoutError(f"Windows 进程未在终止后退出，PID={pid}")
        if wait_result != 0:
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


async def _wait_process(process, timeout: float) -> None:
    """统一同步 Popen 和 SDK 异步进程的有界退出等待。"""
    if isinstance(process, subprocess.Popen):
        process.wait(timeout=timeout)
    else:
        await asyncio.wait_for(process.wait(), timeout)


async def _close_process_resources(process, errors: list[BaseException]) -> None:
    """逐一关闭自有管道、SDK Job 和底层句柄，避免单步失败泄漏其他资源。"""
    popen = process if isinstance(process, subprocess.Popen) else getattr(process, "popen", None)
    streams_seen: set[int] = set()

    async def close_stream(owner, name: str) -> None:
        """隔离单条管道的读取与关闭异常，保持其余管道仍可关闭。"""
        stream = getattr(owner, name, None)
        if stream is None or id(stream) in streams_seen:
            return
        streams_seen.add(id(stream))
        if getattr(stream, "closed", False) or getattr(stream, "_closed", False):
            return
        close = getattr(stream, "aclose", None) or stream.close
        result = close()
        if inspect.isawaitable(result):
            await result

    for owner in (process, popen):
        for name in ("stdin", "stdout", "stderr"):
            await _cleanup_step(errors, lambda owner=owner, name=name: close_stream(owner, name))
    # SDK 的 AnyIO 包装器还持有 asyncio transport，单独关闭流不足以释放它。
    transport = getattr(getattr(process, "_process", None), "_transport", None)
    if transport is not None:
        await _cleanup_step(errors, transport.close)
    await _cleanup_step(errors, lambda: stdio_client.close_process_job(process))
    # Windows fallback 的 Popen 句柄不随 wait() 关闭，退出确认后显式释放。
    if popen is not None and popen.returncode is not None:
        handle = getattr(popen, "_handle", None)
        if handle is not None:
            await _cleanup_step(errors, handle.Close)


_DEFAULT_TERMINATE_PID = _terminate_process_pid


async def _cleanup_process(process, errors: list[BaseException]) -> None:
    """合并宽限期前后的身份，独立隔离树回收、根对象兜底和流关闭异常。"""
    identities: set[ProcessIdentity] = set(getattr(process, "_l0_tree_identities", ()))
    pids = {process.pid}
    # 只有替换了终止函数的虚拟进程才走单参路径，真实进程始终按身份清理。
    simulated = _terminate_process_pid is not _DEFAULT_TERMINATE_PID and not isinstance(
        process, (subprocess.Popen, asyncio.subprocess.Process)
    )

    def capture() -> None:
        """累积两次快照，根退出时保留先前采集的后代。"""
        if simulated:
            pids.update(process_tree_pids(process.pid))
        else:
            identities.update(_capture_process_tree_identities(process, require_root=False))

    await _cleanup_step(errors, capture)
    try:
        await _wait_process(process, 1)
    except (TimeoutError, subprocess.TimeoutExpired):
        pass  # 宽限期结束后进入强制兜底，超时本身不是回收失败。
    except BaseException as exc:
        errors.append(exc)
    await _cleanup_step(errors, capture)
    if simulated:
        for pid in sorted(pids - {process.pid}) + [process.pid]:
            await _cleanup_step(errors, lambda pid=pid: _terminate_process_pid(pid))
    elif identities:
        await _cleanup_step(errors, lambda: terminate_process_identities(identities))

    def kill_root_if_alive() -> None:
        """单独隔离根进程状态检查和 kill，避免影响 wait 与流关闭。"""
        if process.returncode is None:
            process.kill()

    await _cleanup_step(errors, kill_root_if_alive)
    await _cleanup_step(errors, lambda: _wait_process(process, 5), timeout=6)
    # 每个内部等待均已限时，此处不设置总超时，避免多个失败步骤耗尽时限后跳过资源关闭。
    await _cleanup_step(errors, lambda: _close_process_resources(process, errors), None)


async def _cleanup_test_session(
    manager, body_exc: BaseException | None, close_completed: bool, processes, http_process=None
) -> None:
    """失败时保护主体异常，且 manager 关闭失败后仍逐一执行进程兜底。"""
    errors: list[BaseException] = []
    if not close_completed:
        await _cleanup_step(errors, manager.aclose, timeout=15)
    for process in [*processes, *([http_process] if http_process is not None else [])]:
        await _cleanup_step(errors, lambda process=process: _cleanup_process(process, errors), None)
    _finish_cleanup(body_exc, errors)


@pytest.fixture
async def stdio_processes(monkeypatch):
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
        _capture_process_tree_identities(process)
        return process

    monkeypatch.setattr(stdio_client, "_create_platform_compatible_process", capture)
    yield processes
    # 测试断言或 manager.aclose() 失败时，统一回收 fixture 记录的服务进程。
    errors: list[BaseException] = []
    for process in processes:
        await _cleanup_step(errors, lambda process=process: _cleanup_process(process, errors), None)
    _finish_cleanup(None, errors)


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["stdio", "http"])
@pytest.mark.parametrize("explicit", [True, False])
async def test_real_concurrent_calls(tmp_path, stdio_processes, transport, explicit):
    """双传输分别验证显式和惰性启动及混合强类型并发响应。"""
    free_port_value = free_port()
    proc = await launch_http(free_port_value, tmp_path) if transport == "http" else None
    manager = McpSessionManager(http_config(free_port_value) if proc else stdio_config(tmp_path))
    process_identities: set[ProcessIdentity] = set()
    body_exc: BaseException | None = None
    close_completed = False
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
            process_identities = _capture_process_tree_identities(stdio_processes[0])
        await asyncio.wait_for(
            asyncio.gather(
                asyncio.create_task(manager.aclose()),
                manager.aclose(),
                manager.aclose(),
            ),
            15,
        )
        close_completed = True
        if transport == "stdio":
            await asyncio.wait_for(stdio_processes[0].wait(), 10)
            assert stdio_processes[0].returncode is not None
            await _assert_process_tree_identities_exited(process_identities)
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
    except BaseException as exc:
        body_exc = exc
        raise
    finally:
        await _cleanup_test_session(manager, body_exc, close_completed, stdio_processes, proc)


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
    reconnected_process_identities: set[ProcessIdentity] = set()
    body_exc: BaseException | None = None
    close_completed = False
    original_create = McpSessionManager._create_transport_context

    def record_transport(*args, **kwargs):
        """记录底层传输创建次数，核验故障态不触发建连。"""
        generations.append(1)
        return original_create(*args, **kwargs)

    monkeypatch.setattr(McpSessionManager, "_create_transport_context", record_transport)
    try:
        await manager.start()
        target = proc if proc else stdio_processes[0]
        process_identities = _capture_process_tree_identities(target)
        suspend_process(target.pid)
        calls = [
            asyncio.create_task(
                manager.call_tool(
                    "get_turn_overview", confirmation_sent=bool(i % 2)
                )
            )
            for i in range(5)
        ]
        injection_exc: BaseException | None = None
        try:
            deadline = time.monotonic() + 2.0
            while manager._pending_request_count < 4 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert manager._pending_request_count >= 4
            start = time.monotonic()
            target.kill()
            results = await asyncio.wait_for(asyncio.gather(*calls, return_exceptions=True), 10)
            assert time.monotonic() - start < 10
        except BaseException as exc:
            injection_exc = exc
            raise
        finally:
            errors: list[BaseException] = []
            def kill_target_if_alive() -> None:
                """隔离状态探测和终止异常，让后续 wait 与请求收尾都能执行。"""
                target_is_alive = (
                    target.poll() is None
                    if isinstance(target, subprocess.Popen)
                    else target.returncode is None
                )
                if target_is_alive:
                    target.kill()

            await _cleanup_step(errors, kill_target_if_alive)
            await _cleanup_step(errors, lambda: _wait_process(target, 10), timeout=11)
            await _cleanup_step(
                errors, lambda: asyncio.gather(*calls, return_exceptions=True), timeout=10
            )
            _finish_cleanup(injection_exc, errors)
        await _assert_process_tree_identities_exited(process_identities)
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
            await stop_http(proc)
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
            reconnected_process_identities = _capture_process_tree_identities(stdio_processes[1])
        error_text = " ".join(
            str(result)
            + repr(result.fault)
            + json.dumps(result.to_dict(), default=str)
            for result in results
        )
        for secret in ("url-secret-567", "header-secret-123"):
            assert secret not in error_text
        await asyncio.wait_for(
            asyncio.gather(
                asyncio.create_task(manager.aclose()), manager.aclose()
            ),
            15,
        )
        close_completed = True
        if transport == "stdio":
            for process in stdio_processes:
                await asyncio.wait_for(process.wait(), 10)
        assert all(process.returncode is not None for process in stdio_processes)
        if transport == "stdio":
            await _assert_process_tree_identities_exited(process_identities | reconnected_process_identities)
        for secret in ("url-secret-567", "header-secret-123"):
            assert secret not in caplog.text
    except BaseException as exc:
        body_exc = exc
        raise
    finally:
        await _cleanup_test_session(manager, body_exc, close_completed, stdio_processes, proc)


@pytest.mark.asyncio
async def test_real_snapshot_and_business_outcomes(tmp_path, stdio_processes):
    """验证真实标量快照、强类型误用与业务拒绝。"""
    data_before = {
        path.relative_to(ROOT / "data")
        for path in (ROOT / "data").rglob("*")
        if path.is_file()
    }
    manager = McpSessionManager(stdio_config(tmp_path))
    faulted_process_identities: set[ProcessIdentity] = set()
    body_exc: BaseException | None = None
    close_completed = False
    try:
        snapshot = await manager.call_tool("save_turn_snapshot", {"tag": "integration"})
        faulted_process_identities = _capture_process_tree_identities(stdio_processes[0])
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
        await asyncio.wait_for(manager.aclose(), 15)
        close_completed = True
        await asyncio.wait_for(stdio_processes[0].wait(), 5)
        assert stdio_processes[0].returncode is not None
        await _assert_process_tree_identities_exited(faulted_process_identities)
    except BaseException as exc:
        body_exc = exc
        raise
    finally:
        await _cleanup_test_session(manager, body_exc, close_completed, stdio_processes)
    readonly = McpSessionManager(stdio_config(tmp_path, read_only=True))
    readonly_process_identities: set[ProcessIdentity] = set()
    body_exc = None
    close_completed = False
    try:
        result = await readonly.call_tool("end_turn", {})
        readonly_process_identities = _capture_process_tree_identities(stdio_processes[-1])
        assert (
            result.kind is McpOutcomeKind.READ_ONLY_BLOCKED
            and result.read_only_blocked
            and result.remediation_hint
        )
        assert readonly.state is McpSessionStateEnum.READY
        await asyncio.wait_for(readonly.aclose(), 15)
        close_completed = True
        for process in stdio_processes:
            await asyncio.wait_for(process.wait(), 10)
        assert all(process.returncode is not None for process in stdio_processes)
        await _assert_process_tree_identities_exited(faulted_process_identities | readonly_process_identities)
    except BaseException as exc:
        body_exc = exc
        raise
    finally:
        await _cleanup_test_session(readonly, body_exc, close_completed, stdio_processes)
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
    body_exc: BaseException | None = None
    close_completed = False
    try:
        await manager.start()
        process = stdio_processes[0]
        process_identities = _capture_process_tree_identities(process)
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
        await asyncio.wait_for(manager.aclose(), 15)
        close_completed = True
        assert manager.state is McpSessionStateEnum.CLOSED
        assert process.returncode is not None
        await _assert_process_tree_identities_exited(process_identities)
    except BaseException as exc:
        body_exc = exc
        raise
    finally:
        await _cleanup_test_session(manager, body_exc, close_completed, stdio_processes)


@pytest.mark.asyncio
@pytest.mark.parametrize("close_completed", [False, True])
async def test_cleanup_preserves_body_exception(monkeypatch, close_completed):
    """主体失败后关闭与多个进程清理均可失败，原始异常和后续回收仍保留。"""
    events = []
    body_exc = AssertionError("主体原始异常")

    class FailingManager:
        """模拟失败的 manager 关闭，以覆盖次生异常隔离。"""

        async def aclose(self):
            """记录关闭调用，并稳定产生清理异常。"""
            events.append("close")
            raise RuntimeError("关闭失败")

    async def fail_cleanup(process, errors):
        """模拟单个进程回收失败，验证下一个进程仍会处理。"""
        events.append(process)
        raise OSError("回收失败")

    monkeypatch.setattr(sys.modules[__name__], "_cleanup_process", fail_cleanup)
    with pytest.raises(AssertionError) as caught:
        try:
            raise body_exc
        finally:
            await _cleanup_test_session(FailingManager(), body_exc, close_completed, [1, 2])
    assert caught.value is body_exc
    assert events == ([] if close_completed else ["close"]) + [1, 2]


@pytest.mark.asyncio
async def test_cleanup_retains_first_close_failure(monkeypatch):
    """首次正常关闭失败后即使重试和进程清理失败，也重新抛出同一个异常。"""
    events = []
    first_close_exc = RuntimeError("首次关闭异常")

    class FailingManager:
        """第一次和后续关闭分别抛出不同异常，便于核验身份。"""

        async def aclose(self):
            """记录关闭次序，并让重试异常与首次异常可区分。"""
            events.append("close")
            if len(events) == 1:
                raise first_close_exc
            raise OSError("重试关闭异常")

    async def fail_cleanup(process, errors):
        """记录关闭失败后仍执行的进程回收。"""
        events.append(process)
        raise OSError("进程回收异常")

    monkeypatch.setattr(sys.modules[__name__], "_cleanup_process", fail_cleanup)
    manager = FailingManager()
    body_exc = None
    with pytest.raises(RuntimeError) as caught:
        try:
            await manager.aclose()
        except BaseException as exc:
            body_exc = exc
            raise
        finally:
            await _cleanup_test_session(manager, body_exc, False, [1, 2])
    assert caught.value is first_close_exc
    assert events == ["close", "close", 1, 2]


@pytest.mark.asyncio
async def test_cleanup_process_isolates_each_step(monkeypatch):
    """树终止、kill、wait 和管道关闭失败时，其他 PID 与流仍逐一清理。"""
    events = []

    class FailingStream:
        """为每条管道构造独立失败，验证关闭之间没有短路。"""

        def __init__(self, name):
            """保存管道名称，供执行顺序断言使用。"""
            self.name = name

        async def aclose(self):
            """记录关闭并模拟异常。"""
            events.append(self.name)
            raise OSError(self.name)

    class FailingProcess:
        """模拟根存活且常规回收失败的 SDK 进程。"""

        pid = 100
        returncode = None
        stdin = FailingStream("stdin")
        stdout = FailingStream("stdout")
        stderr = FailingStream("stderr")

        async def wait(self):
            """模拟 wait 失败，仍应继续尝试后续清理。"""
            events.append("wait")
            raise OSError("wait")

        def kill(self):
            """模拟 kill 失败，仍应进入再次等待和管道关闭。"""
            events.append("kill")
            raise OSError("kill")

    def fail_terminate(pid):
        """记录每个 PID，并模拟后代终止失败。"""
        events.append(pid)
        if pid == 101:
            raise PermissionError("terminate")

    monkeypatch.setattr(sys.modules[__name__], "process_tree_pids", lambda pid: {100, 101, 102})
    monkeypatch.setattr(sys.modules[__name__], "_terminate_process_pid", fail_terminate)
    monkeypatch.setattr(stdio_client, "close_process_job", lambda process: events.append("job"))
    errors: list[BaseException] = []
    await _cleanup_process(FailingProcess(), errors)
    assert events == ["wait", 101, 102, 100, "kill", "wait", "stdin", "stdout", "stderr", "job"]
    assert len(errors) == 7


@pytest.mark.parametrize("operation", ["open", "terminate"])
@pytest.mark.parametrize("error_code", [5, 87, 6])
@pytest.mark.parametrize("exited", [False, True])
def test_terminate_process_pid_confirms_exit_after_winerror(
    monkeypatch, operation, error_code, exited
):
    """5/87 只有确认退出才可消解，真实权限错误和其他 WinError 必须保留。"""
    kernel = Mock()
    kernel.OpenProcess.return_value = None if operation == "open" else 123
    kernel.TerminateProcess.return_value = False
    kernel.WaitForSingleObject.side_effect = [0x00000102, 0 if exited else 0x00000102]
    wait_for_pid_exit = Mock(return_value=exited)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: kernel)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: error_code)
    monkeypatch.setattr(sys.modules[__name__], "_wait_for_process_pid_exit", wait_for_pid_exit)
    if error_code in (5, 87) and exited:
        _terminate_process_pid(1234)
    else:
        with pytest.raises(OSError) as caught:
            _terminate_process_pid(1234)
        assert caught.value.winerror == error_code
    if operation == "open":
        if error_code in (5, 87):
            wait_for_pid_exit.assert_called_once_with(1234)
        else:
            wait_for_pid_exit.assert_not_called()
        kernel.CloseHandle.assert_not_called()
    else:
        kernel.CloseHandle.assert_called_once_with(123)
        if error_code in (5, 87):
            assert kernel.WaitForSingleObject.call_args_list == [call(123, 0), call(123, 5000)]


@pytest.mark.parametrize("access_denied", [False, True])
@pytest.mark.parametrize("exited", [False, True])
def test_wait_for_process_pid_exit_requires_os_confirmation(monkeypatch, access_denied, exited):
    """重复访问拒绝或持续存活不能误判退出，退出竞态则必须重新探测成功。"""
    still_running = ctypes.WinError(5) if access_denied else True
    probe = Mock(side_effect=[still_running, False if exited else still_running])
    monkeypatch.setattr(sys.modules[__name__], "process_is_alive", probe)
    monkeypatch.setattr(time, "monotonic", Mock(side_effect=[0, 0, 1]))
    monkeypatch.setattr(time, "sleep", Mock())
    assert _wait_for_process_pid_exit(1234, timeout=1) is exited
    assert probe.call_args_list == [call(1234), call(1234)]


@pytest.mark.asyncio
async def test_cleanup_reaps_descendant_after_root_exits(stdio_processes):
    """根已退出时仍回收继承管道的真实后代，并关闭 Windows 句柄与所有流。"""
    child_code = (
        "import os, time; "
        "print(f'READY {os.getpid()}', flush=True); time.sleep(60)"
    )
    parent_code = (
        "import subprocess, sys, time; "
        f"child = subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
        "time.sleep(60)"
    )
    process = subprocess.Popen(
        [sys._base_executable, "-u", "-c", parent_code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    # 由同一个 fixture 再提供最后兜底，测试断言提前失败也不会遗漏进程。
    stdio_processes.append(process)
    assert process.stdout is not None
    # 由后代自身完成初始化后报告真实 PID，父进程创建成功不足以证明后代就绪。
    ready = await asyncio.wait_for(asyncio.to_thread(process.stdout.readline), 5)
    marker, child_pid_text = ready.decode("ascii").split()
    assert marker == "READY"
    child_pid = int(child_pid_text)
    identities = _capture_process_tree_identities(process)
    pids = {item.pid for item in identities}
    assert child_pid in pids and process_is_alive(child_pid)
    process.kill()
    process.wait(timeout=5)
    assert process_is_alive(child_pid)
    errors: list[BaseException] = []
    await _cleanup_process(process, errors)
    _finish_cleanup(None, errors)
    await _assert_process_tree_identities_exited(identities)
    assert all(stream.closed for stream in (process.stdin, process.stdout, process.stderr))
    assert process._handle.closed
