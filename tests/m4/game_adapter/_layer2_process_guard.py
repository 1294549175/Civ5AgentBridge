"""用创建时间守卫 Layer 2 测试进程，避免 Windows PID 复用导致误判或误终止。"""

from __future__ import annotations

import asyncio
import ctypes
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from contextlib import ExitStack
from ctypes import wintypes
from dataclasses import dataclass
from functools import cache
import math
import subprocess
import sys
import time

__all__ = [
    "ProcessIdentity",
    "capture_process_tree_identities",
    "process_identity_is_alive",
    "assert_process_tree_identities_exited",
    "terminate_process_identities",
]

_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_TH32CS_SNAPPROCESS = 0x00000002
_STILL_ACTIVE = 259
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x00000102
_ERROR_NO_MORE_FILES = 18
_UNAVAILABLE_PROCESS_ERRORS = (5, 87)


@dataclass(frozen=True, slots=True)
class ProcessIdentity:
    """保存 PID 和精确的 Win32 创建时间，以便识别 PID 对应的那一代进程。"""

    pid: int
    creation_time_100ns: int | None


class _ProcessEntry32W(ctypes.Structure):
    """按 Win32 ABI 表示进程快照记录，以便读取 PID 和其记录的父 PID。"""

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


@cache
def _kernel32() -> ctypes.WinDLL:
    """设置并缓存 Win32 接口签名，以保留 64 位句柄和线程局部错误码。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
    entry_ptr = ctypes.POINTER(_ProcessEntry32W)
    filetime_ptr = ctypes.POINTER(wintypes.FILETIME)
    for name, result, arguments in (
        ("OpenProcess", handle, [dword, boolean, dword]),
        ("CloseHandle", boolean, [handle]),
        ("GetProcessTimes", boolean, [handle, filetime_ptr, filetime_ptr, filetime_ptr, filetime_ptr]),
        ("GetExitCodeProcess", boolean, [handle, ctypes.POINTER(dword)]),
        ("CreateToolhelp32Snapshot", handle, [dword, dword]),
        ("Process32FirstW", boolean, [handle, entry_ptr]),
        ("Process32NextW", boolean, [handle, entry_ptr]),
        ("TerminateProcess", boolean, [handle, wintypes.UINT]),
        ("WaitForSingleObject", dword, [handle, dword]),
    ):
        function = getattr(kernel, name)
        function.restype = result
        function.argtypes = arguments
    return kernel


def _open_process(
    kernel: ctypes.WinDLL,
    handles: ExitStack,
    pid: int,
    access: int,
    *,
    skip_open_failure: bool = False,
) -> int | None:
    """在指定权限下打开 PID，统一释放句柄并跳过无法识别的目标。"""
    if not 0 < pid <= 0xFFFFFFFF:
        return None
    handle = kernel.OpenProcess(access, False, pid)
    if handle:
        handles.callback(kernel.CloseHandle, handle)
        return handle
    error = ctypes.get_last_error()
    if skip_open_failure or error in _UNAVAILABLE_PROCESS_ERRORS:
        return None
    raise ctypes.WinError(error)


def _active_creation_time(kernel: ctypes.WinDLL, handle: int) -> int | None:
    """从同一个句柄读取状态和精确 FILETIME，访问拒绝或进程消失视为身份缺失。"""
    times = [wintypes.FILETIME() for _ in range(4)]
    exit_code = wintypes.DWORD()
    if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
        error = ctypes.get_last_error()
    elif not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
        error = ctypes.get_last_error()
    else:
        if exit_code.value != _STILL_ACTIVE:
            return None
        creation = times[0]
        return (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    if error in _UNAVAILABLE_PROCESS_ERRORS:
        return None
    raise ctypes.WinError(error)


def _snapshot_parent_pids(kernel: ctypes.WinDLL) -> dict[int, int]:
    """枚举同一份 Toolhelp 快照，提供广度优先遍历所需的父子 PID 关系。"""
    snapshot = kernel.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        parent_by_pid: dict[int, int] = {}
        found = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            parent_by_pid[entry.th32ProcessID] = entry.th32ParentProcessID
            found = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        error = ctypes.get_last_error()
        if error != _ERROR_NO_MORE_FILES:
            raise ctypes.WinError(error)
        return parent_by_pid
    finally:
        kernel.CloseHandle(snapshot)


def _collect_tree_identities(
    root: ProcessIdentity,
    parent_by_pid: dict[int, int],
    read_creation_time: Callable[[int], int | None],
) -> set[ProcessIdentity]:
    """逐层校验父子创建时间，拒绝旧父 PID 被复用后留下的整条历史分支。"""
    if root.creation_time_100ns is None:
        return set()
    children_by_pid: dict[int, list[int]] = defaultdict(list)
    for pid, parent_pid in parent_by_pid.items():
        children_by_pid[parent_pid].append(pid)

    captured = {root}
    pending = deque([(root.pid, root.creation_time_100ns)])
    seen = {root.pid}
    while pending:
        parent_pid, parent_creation = pending.popleft()
        for child_pid in children_by_pid[parent_pid]:
            if child_pid in seen:
                continue
            seen.add(child_pid)
            child_creation = read_creation_time(child_pid)
            if child_creation is not None and child_creation >= parent_creation:
                captured.add(ProcessIdentity(child_pid, child_creation))
                pending.append((child_pid, child_creation))
    return captured


def capture_process_tree_identities(
    process_or_pid: subprocess.Popen | asyncio.subprocess.Process | int,
    *,
    require_root: bool = False,
) -> set[ProcessIdentity]:
    """捕获当前可核验的父子进程身份，严格模式对根身份缺失直接失败。"""
    process = None if isinstance(process_or_pid, int) else process_or_pid
    root_pid = process.pid if process is not None else process_or_pid
    if sys.platform != "win32":
        if require_root:
            raise AssertionError(f"根进程 PID {root_pid} 所在平台 {sys.platform!r} 不支持 Win32 守卫")
        return set()

    # 先检查原对象，避免在原进程退出后按 PID 绑定到另一代进程。
    if process is not None:
        status = process.poll() if isinstance(process, subprocess.Popen) else process.returncode
        if status is not None:
            if require_root:
                raise AssertionError(f"根进程 PID {root_pid} 已退出，禁止重新绑定可能复用的 PID")
            return set()

    kernel = _kernel32()
    with ExitStack() as handles:
        def read_creation_time(pid: int) -> int | None:
            """保留查询句柄到快照比对完成，使已采集的身份持续关联同一个内核对象。"""
            handle = _open_process(kernel, handles, pid, _PROCESS_QUERY_LIMITED_INFORMATION)
            if handle is None:
                # 后代可并发退出，严格验收仅要求根进程可查询。
                if require_root and pid == root_pid:
                    raise AssertionError(f"根进程 PID {pid} 无法打开查询句柄")
                return None
            return _active_creation_time(kernel, handle)

        try:
            root_creation = read_creation_time(root_pid)
        except OSError as exc:
            # 其他系统错误在严格验收时附带根 PID，宽松调用保留原异常。
            if require_root:
                raise AssertionError(f"根进程 PID {root_pid} 查询失败：{exc}") from exc
            raise
        if root_creation is None:
            if require_root:
                raise AssertionError(f"根进程 PID {root_pid} 创建时间不可得")
            return set()
        root = ProcessIdentity(root_pid, root_creation)
        initial_parents = _snapshot_parent_pids(kernel)
        # 遍历会自动加入根身份，必须在仅根返回前独立核对快照。
        if require_root and root_pid not in initial_parents:
            raise AssertionError(f"根进程 PID {root_pid} 不在首次 Toolhelp 快照中")
        captured = _collect_tree_identities(root, initial_parents, read_creation_time)
        if len(captured) == 1:
            return captured

        # 用采集句柄后的快照复核每条边，排除首次快照到 OpenProcess 之间的子 PID 复用。
        current_parents = _snapshot_parent_pids(kernel)
        if require_root and root_pid not in current_parents:
            raise AssertionError(f"根进程 PID {root_pid} 不在二次 Toolhelp 快照中")
        confirmed_parents = {
            pid: parent_pid
            for pid, parent_pid in initial_parents.items()
            if current_parents.get(pid) == parent_pid
        }
        creation_by_pid = {identity.pid: identity.creation_time_100ns for identity in captured}
        return _collect_tree_identities(root, confirmed_parents, creation_by_pid.get)


def process_identity_is_alive(identity: ProcessIdentity) -> bool:
    """只确认创建时间完全匹配且内核对象仍在运行的进程。"""
    if sys.platform != "win32" or identity.creation_time_100ns is None:
        return False
    kernel = _kernel32()
    with ExitStack() as handles:
        handle = _open_process(
            kernel, handles, identity.pid, _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE
        )
        if handle is None or _active_creation_time(kernel, handle) != identity.creation_time_100ns:
            return False
        # 进程可能以 259 作为退出码，用已打开句柄的信号状态复核 STILL_ACTIVE。
        status = kernel.WaitForSingleObject(handle, 0)
        if status in (_WAIT_OBJECT_0, _WAIT_TIMEOUT):
            return status == _WAIT_TIMEOUT
        error = ctypes.get_last_error()
        if error in _UNAVAILABLE_PROCESS_ERRORS:
            return False
        raise ctypes.WinError(error)


def assert_process_tree_identities_exited(
    identities: Iterable[ProcessIdentity], *, timeout_sec: float = 5.0, require_nonempty: bool = False
) -> None:
    """有界轮询原进程身份，严格模式拒绝空集合静默通过。"""
    pending = set(identities)
    if require_nonempty and not pending:
        raise AssertionError("进程树身份集合为空，无法确认任何原代进程已退出")
    deadline = time.monotonic() + timeout_sec
    while pending:
        pending = {identity for identity in pending if process_identity_is_alive(identity)}
        if not pending:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            alive = sorted((identity.pid, identity.creation_time_100ns) for identity in pending)
            raise AssertionError(f"仍存活的进程 (pid, creation_time_100ns): {alive}")
        time.sleep(min(0.02, remaining))


def _terminate_windows_identities(
    identities: Iterable[ProcessIdentity], wait_timeout_sec: float
) -> None:
    """用同一句柄核验并发起终止，再在共享时限内等待这些内核对象退出。"""
    kernel = _kernel32()
    access = _PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_TERMINATE | _SYNCHRONIZE
    with ExitStack() as handles:
        pending: list[tuple[ProcessIdentity, int]] = []
        for identity in identities:
            if identity.creation_time_100ns is None:
                continue
            handle = _open_process(kernel, handles, identity.pid, access, skip_open_failure=True)
            if handle is None or _active_creation_time(kernel, handle) != identity.creation_time_100ns:
                continue
            if not kernel.TerminateProcess(handle, 1):
                error = ctypes.get_last_error()
                if error not in _UNAVAILABLE_PROCESS_ERRORS:
                    raise ctypes.WinError(error)
                # 已匹配的进程可能恰好并发退出，仍用原句柄确认信号状态。
            pending.append((identity, handle))

        deadline = time.monotonic() + wait_timeout_sec
        for identity, handle in pending:
            remaining_ms = max(0, math.ceil((deadline - time.monotonic()) * 1000))
            status = kernel.WaitForSingleObject(handle, remaining_ms)
            if status == _WAIT_OBJECT_0:
                continue
            if status == _WAIT_TIMEOUT:
                raise TimeoutError(f"终止后仍存活的进程: {identity}")
            raise ctypes.WinError(ctypes.get_last_error())


async def terminate_process_identities(
    identities: Iterable[ProcessIdentity], *, wait_timeout_sec: float = 3.0
) -> None:
    """异步清理可核验的 Windows 进程，缺少原始创建时间或可用句柄时跳过。"""
    if sys.platform == "win32":
        await asyncio.to_thread(_terminate_windows_identities, set(identities), wait_timeout_sec)
