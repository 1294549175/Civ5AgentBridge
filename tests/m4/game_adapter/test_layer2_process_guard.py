"""验证 Layer 2 进程守卫的真实 Windows 生命周期和 PID 复用边界。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import ctypes
from pathlib import Path
import subprocess
import sys
import time

import pytest

from . import _layer2_process_guard as guard

_WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 进程创建时间")
_WAIT_FOR_EOF = "import sys; sys.stdin.buffer.read()"
_PARENT_SCRIPT = """
from pathlib import Path
import subprocess
import sys

ready = Path(sys.argv[1])
with subprocess.Popen([sys.executable, "-c", sys.argv[2]], stdin=subprocess.PIPE) as child:
    pending = ready.with_suffix(".tmp")
    pending.write_text(str(child.pid), encoding="ascii")
    pending.replace(ready)
    sys.stdin.buffer.read()
    child.communicate(timeout=5)
    sys.exit(child.returncode)
"""


@contextmanager
def _python_process(code: str, *args: str) -> Iterator[subprocess.Popen[bytes]]:
    """启动等待输入结束的 Python 进程，失败时用 Popen 原始句柄回收测试进程。"""
    with subprocess.Popen([sys.executable, "-c", code, *args], stdin=subprocess.PIPE) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate(timeout=5)


def _wait_for_child_pid(ready: Path, parent: subprocess.Popen[bytes]) -> int:
    """有界等待父进程公布孙进程 PID，使快照时父子进程均已启动。"""
    deadline = time.monotonic() + 5
    while not ready.is_file():
        assert parent.poll() is None, "父进程在公布孙进程 PID 前退出"
        assert time.monotonic() < deadline, "等待孙进程启动超时"
        time.sleep(0.02)
    return int(ready.read_text(encoding="ascii"))


@_WINDOWS_ONLY
def test_layer2_process_guard_captures_tree_and_observes_graceful_exit(tmp_path: Path) -> None:
    """采集真实父子身份，并确认两代进程收到输入结束后都已退出。"""
    ready = tmp_path / "grandchild.pid"
    with _python_process(_PARENT_SCRIPT, str(ready), _WAIT_FOR_EOF) as parent:
        child_pid = _wait_for_child_pid(ready, parent)
        captured = guard.capture_process_tree_identities(parent)
        by_pid = {identity.pid: identity for identity in captured}
        parent_creation = by_pid[parent.pid].creation_time_100ns
        child_creation = by_pid[child_pid].creation_time_100ns
        assert parent_creation is not None and child_creation is not None
        assert 0 < parent_creation <= child_creation
        assert all(guard.process_identity_is_alive(identity) for identity in captured)

        parent.communicate(timeout=5)
        assert parent.returncode == 0
        guard.assert_process_tree_identities_exited(captured)
        assert guard.capture_process_tree_identities(parent) == set()


@_WINDOWS_ONLY
async def test_layer2_process_guard_terminates_exact_identity() -> None:
    """按真实创建时间终止指定进程，并用其原始 Popen 句柄验证退出。"""
    with _python_process(_WAIT_FOR_EOF) as process:
        captured = guard.capture_process_tree_identities(process.pid)
        target = next(identity for identity in captured if identity.pid == process.pid)
        assert guard.process_identity_is_alive(target)

        await guard.terminate_process_identities([target])
        guard.assert_process_tree_identities_exited([target])
        assert process.wait(timeout=5) == 1


@_WINDOWS_ONLY
async def test_layer2_process_guard_ignores_wrong_or_missing_creation_time() -> None:
    """模拟 PID 已复用及身份缺失，确保三种操作都跳过同 PID 的存活进程。"""
    with _python_process(_WAIT_FOR_EOF) as process:
        captured = guard.capture_process_tree_identities(process)
        actual = next(identity for identity in captured if identity.pid == process.pid)
        assert actual.creation_time_100ns is not None

        for wrong_creation in (actual.creation_time_100ns - 1, None):
            wrong = guard.ProcessIdentity(process.pid, wrong_creation)
            assert not guard.process_identity_is_alive(wrong)
            guard.assert_process_tree_identities_exited([wrong], timeout_sec=0)
            await guard.terminate_process_identities([wrong])
            assert process.poll() is None
            assert guard.process_identity_is_alive(actual)


def test_layer2_process_guard_filters_children_older_than_their_parent() -> None:
    """过滤历史父 PID 的旧分支，并对每一层按各自父进程创建时间判断。"""
    root = guard.ProcessIdentity(10, 21_00)
    parent_by_pid = {10: 1, 20: 10, 30: 10, 21: 20, 31: 30, 32: 30, 33: 30, 34: 33}
    creation_by_pid = {20: 13_22, 30: 21_01, 21: 21_50, 31: 21_01, 32: 21_00, 34: 21_50}

    assert guard._collect_tree_identities(root, parent_by_pid, creation_by_pid.get) == {
        root,
        guard.ProcessIdentity(30, 21_01),
        guard.ProcessIdentity(31, 21_01),
    }


@_WINDOWS_ONLY
@pytest.mark.parametrize("winerror", [5, 87], ids=["access-denied", "invalid-parameter"])
async def test_layer2_process_guard_skips_unavailable_process(
    monkeypatch: pytest.MonkeyPatch, winerror: int
) -> None:
    """模拟 PID 查询被拒绝或已消失，验证保护流程可安全跳过。"""
    kernel = guard._kernel32()

    def refuse_open(*_args: object) -> None:
        """模拟 OpenProcess 返回空句柄并设置对应的线程局部错误码。"""
        ctypes.set_last_error(winerror)

    monkeypatch.setattr(kernel, "OpenProcess", refuse_open)
    unavailable = guard.ProcessIdentity(10, 100)
    assert guard.capture_process_tree_identities(unavailable.pid) == set()
    assert not guard.process_identity_is_alive(unavailable)
    guard.assert_process_tree_identities_exited([unavailable], timeout_sec=0)
    await guard.terminate_process_identities([unavailable])


@_WINDOWS_ONLY
def test_required_root_missing_from_initial_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    """严格捕获必须在首次快照中确认根 PID，避免仅根提前返回掩盖快照缺失。"""
    monkeypatch.setattr(guard, "_open_process", lambda _kernel, _handles, pid, _access: pid)
    monkeypatch.setattr(guard, "_active_creation_time", lambda *_args: 100)
    monkeypatch.setattr(guard, "_snapshot_parent_pids", lambda *_args: {})
    with pytest.raises(AssertionError, match="首次 Toolhelp 快照"):
        guard.capture_process_tree_identities(10, require_root=True)


@_WINDOWS_ONLY
def test_required_root_missing_from_second_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    """严格捕获必须在二次快照中再次确认根 PID，避免复核期间根身份消失。"""
    monkeypatch.setattr(guard, "_open_process", lambda _kernel, _handles, pid, _access: pid)
    snapshots = iter(({1: 0, 10: 1, 20: 10}, {20: 10}))
    monkeypatch.setattr(guard, "_active_creation_time", lambda _kernel, _handle: 100)
    monkeypatch.setattr(guard, "_snapshot_parent_pids", lambda _kernel: next(snapshots))
    with pytest.raises(AssertionError, match="二次 Toolhelp 快照"):
        guard.capture_process_tree_identities(10, require_root=True)


@_WINDOWS_ONLY
@pytest.mark.parametrize("winerror", [5, 87], ids=["access-denied", "invalid-parameter"])
def test_required_root_open_unavailable(
    monkeypatch: pytest.MonkeyPatch, winerror: int
) -> None:
    """严格模式报告根查询句柄不可用，宽松模式仍返回兼容空集。"""
    def refuse_open(*_args: object) -> None:
        """让真实的句柄封装读取指定错误码，覆盖两种不可用分支。"""
        ctypes.set_last_error(winerror)

    monkeypatch.setattr(guard._kernel32(), "OpenProcess", refuse_open)
    with pytest.raises(AssertionError, match="根进程 PID 10 无法打开查询句柄"):
        guard.capture_process_tree_identities(10, require_root=True)
    assert guard.capture_process_tree_identities(10) == set()


@_WINDOWS_ONLY
def test_required_root_creation_time_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """严格模式拒绝已打开句柄却无法读取创建时间的根进程。"""
    monkeypatch.setattr(guard, "_open_process", lambda *_args: 1)
    monkeypatch.setattr(guard, "_active_creation_time", lambda *_args: None)
    with pytest.raises(AssertionError, match="创建时间"):
        guard.capture_process_tree_identities(10, require_root=True)


@_WINDOWS_ONLY
def test_required_root_already_exited(monkeypatch: pytest.MonkeyPatch) -> None:
    """严格模式在原进程对象退出后立即失败，禁止重新绑定复用 PID。"""
    from types import SimpleNamespace

    process = SimpleNamespace(pid=10, returncode=0)
    monkeypatch.setattr(guard, "_open_process", lambda *_args: pytest.fail("禁止重新打开 PID"))
    with pytest.raises(AssertionError, match="已退出"):
        guard.capture_process_tree_identities(process, require_root=True)


def test_required_exit_rejects_empty_identities() -> None:
    """严格退出确认拒绝空身份集合，默认模式继续兼容空集静默返回。"""
    with pytest.raises(AssertionError, match="身份集合为空"):
        guard.assert_process_tree_identities_exited([], require_nonempty=True)
    guard.assert_process_tree_identities_exited([])


@_WINDOWS_ONLY
def test_required_capture_rejects_reused_child_pid(monkeypatch: pytest.MonkeyPatch) -> None:
    """双快照父子边变化时排除复用子 PID，仅保留仍匹配的根身份。"""
    monkeypatch.setattr(guard, "_open_process", lambda _kernel, _handles, pid, _access: pid)
    snapshots = iter(({1: 0, 10: 1, 20: 10}, {1: 0, 10: 1, 20: 99}))
    creation_times = iter((100, 200))
    monkeypatch.setattr(
        guard, "_active_creation_time", lambda _kernel, _handle: next(creation_times)
    )
    monkeypatch.setattr(guard, "_snapshot_parent_pids", lambda _kernel: next(snapshots))
    assert guard.capture_process_tree_identities(10, require_root=True) == {
        guard.ProcessIdentity(10, 100)
    }
