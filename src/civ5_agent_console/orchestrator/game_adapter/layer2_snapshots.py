"""仅供 A 测试扩展复用的 MOCK 快照操作。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

import ntpath
import os
import posixpath
from pathlib import PurePosixPath, PureWindowsPath

from civ5_agent_console.schemas.bridge import LoadSnapshotResultDTO

from .config import GameAdapterTransportConfig
from .layer2_state import AdapterState
from .protocol import McpOutcomeKind, build_adapter_fault_error


def _ordinary_windows_request(path: PureWindowsPath) -> PureWindowsPath | None:
    """仅折叠普通 Win32 请求中的尾字符，保留盘符、共享根及每个有效路径分量。"""
    parts = list(path.parts)
    for i in range(int(bool(path.anchor)), len(parts)):
        part = parts[i]
        if part == "..":
            continue
        if i == len(parts) - 1:
            part = part.rstrip(" .")
            # Windows 将未命名数据流解析为文件本身。保留流分隔符前的点和空格，不再二次折叠。
            if part.lower().endswith("::$data"):
                part = part[:-len("::$data")]
                if part.endswith((" ", ".")):
                    return None
        elif part.endswith(".") and not part.endswith(("..", " .")):
            # 中间目录的单个尾点可折叠，不能把任意目录尾空格也视为等价。
            part = part[:-1]
        if not part or part in (".", "..") or ":" in part:
            return None
        parts[i] = part
    return PureWindowsPath(*parts)


def _local_short_path(actual: PureWindowsPath, indices: list[int]) -> PureWindowsPath | None:
    """逐段读取真实备用名，避免要求整条路径的所有祖先目录都能枚举。"""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        kernel = ctypes.WinDLL("kernel32")
        drive_type = kernel.GetDriveTypeW
        drive_type.argtypes = (wintypes.LPCWSTR,)
        drive_type.restype = wintypes.UINT
        if drive_type(actual.anchor) not in (2, 3, 6):  # 本地可移动盘、固定盘及内存盘
            return None
        attributes = kernel.GetFileAttributesW
        attributes.argtypes = (wintypes.LPCWSTR,)
        attributes.restype = wintypes.DWORD
        for part in (*reversed(actual.parents), actual):
            flags = attributes(str(part))
            if flags == 0xFFFFFFFF or flags & 0x400:  # 不沿链接或联接点访问其他位置
                return None
        if flags & 0x10:
            return None
        find = kernel.FindFirstFileW
        find.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.WIN32_FIND_DATAW))
        find.restype = wintypes.HANDLE
        close = kernel.FindClose
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        parts = list(actual.parts)
        for index in indices:
            entry = wintypes.WIN32_FIND_DATAW()
            path = PureWindowsPath(*actual.parts[:index + 1])
            handle = find(str(path), ctypes.byref(entry))
            if handle == wintypes.HANDLE(-1).value:
                return None
            try:
                if (entry.dwFileAttributes & 0x400 or entry.cFileName.lower() != path.name.lower()
                        or not entry.cAlternateFileName):
                    return None
                parts[index] = entry.cAlternateFileName
            finally:
                close(handle)
        return PureWindowsPath(*parts)
    except (OSError, ValueError, AttributeError):
        return None


def _matches_short_path(wanted: PureWindowsPath, actual: PureWindowsPath) -> bool:
    """先以纯路径排除非本地命名空间，再按同一文件每段真实长短名核对混用请求。"""
    drive = actual.drive
    if (len(drive) != 2 or not drive[0].isascii() or not drive[0].isalpha() or drive[1] != ":"
            or not actual.name or ntpath.isreserved(str(actual)) or ntpath.isreserved(str(wanted))
            or (wanted.drive and wanted.drive.lower() != drive.lower())):
        return False
    offset = 0 if wanted.is_absolute() else len(actual.parts) - len(wanted.parts)
    if offset < 0 or len(actual.parts) - offset != len(wanted.parts) or (not wanted.is_absolute() and offset == 0):
        return False
    indices = [index for index, part in enumerate(wanted.parts, offset)
               if part.lower() != actual.parts[index].lower()]
    short = _local_short_path(actual, indices)
    if short is None or short.anchor.lower() != actual.anchor.lower() or len(short.parts) != len(actual.parts):
        return False
    return all(part.lower() in (long.lower(), alias.lower()) for part, long, alias in zip(
        wanted.parts, actual.parts[offset:], short.parts[offset:], strict=True,
    ))


def _matches_device_drive(path: str, actual: PureWindowsPath) -> bool:
    """仅核对点设备前缀后的本地盘符绝对路径，禁止将其他设备名解释为文件或查询短名。"""
    if (len(path) < 4 or not path[0].isascii() or not path[0].isalpha() or path[1:3] != ":\\"
            or path[:2].lower() != actual.drive.lower() or not actual.name or ntpath.isreserved(str(actual))):
        return False
    # M2 解析此类请求后回显普通盘符路径。保留盘根核对全路径，不允许退化成后缀匹配。
    wanted = _ordinary_windows_request(PureWindowsPath(path))
    if wanted is None or wanted.name == ".." or ntpath.isreserved(str(wanted)):
        return False
    return PureWindowsPath(ntpath.normpath(str(wanted))) == actual


def _matches_path(requested: str, returned: str, *, local_stdio: bool = False) -> bool:
    """优先使用纯路径核对，仅可信本地 stdio 允许额外查询 Windows 文件别名。"""
    path_type = PureWindowsPath if PureWindowsPath(returned).drive else PurePosixPath
    actual = path_type(returned)
    wanted = path_type(requested.strip())
    if not actual.is_absolute() or ".." in actual.parts or "\x00" in returned or "\x00" in requested:
        return False
    windows_request = requested.strip().replace("/", "\\")
    if windows_request.startswith("\\\\.\\"):
        return isinstance(actual, PureWindowsPath) and _matches_device_drive(windows_request[4:], actual)
    if path_type is PureWindowsPath:
        # 扩展命名空间及设备回显仍保留各自的路径语义。
        prefixes = ("\\\\?\\", "\\\\.\\")
        if not actual.drive.startswith(prefixes) and not wanted.drive.startswith(prefixes):
            if any(":" in part for part in actual.parts[1:]):
                return False
            normalized = _ordinary_windows_request(wanted)
            if normalized is None:
                return False
            wanted = normalized
        if wanted.root and not wanted.drive:
            # 单根请求沿用服务端当前盘符，必须从盘根逐段相等，禁止以相对后缀匹配。
            drive = actual.drive
            if (len(drive) != 2 or not drive[0].isascii() or not drive[0].isalpha() or drive[1] != ":"
                    or windows_request.startswith("\\\\")
                    or len(wanted.parts) <= 1 or ".." in wanted.parts):
                return False
            wanted = PureWindowsPath(drive + str(wanted))
    if wanted.is_absolute():
        # M2 对绝对路径执行 resolve。只折叠路径分量，符号链接与允许根目录由服务端验证。
        syntax = ntpath if path_type is PureWindowsPath else posixpath
        wanted = path_type(syntax.normpath(str(wanted)))
        if wanted == actual:
            return True
    elif not wanted.parts or wanted.anchor or ".." in wanted.parts:
        return False
    elif path_type(*actual.parts[-len(wanted.parts):]) == wanted:
        return True
    return local_stdio and path_type is PureWindowsPath and _matches_short_path(wanted, actual)


def _checked_load(raw: object, model: object, requested: str, *, local_stdio: bool = False) -> bool:
    """严格复核未转换的协议载荷，拒绝布尔冒充整数、默认补值与串档。"""
    if (not isinstance(raw, dict) or not isinstance(model, LoadSnapshotResultDTO)
            or raw.get("loaded") is not True or raw.get("runtime_mode") != "MOCK"
            or not isinstance(raw.get("overview"), dict)
            or not {"turn_number", "active_player_id", "player_civ"} <= raw["overview"].keys()):
        return False
    try:
        checked = LoadSnapshotResultDTO.model_validate(raw, strict=True)
    except (ValueError, TypeError):
        return False
    return (checked == model and checked.overview.active_player_id >= 0 and bool(checked.overview.player_civ.strip())
            and _matches_path(requested, checked.snapshot_path, local_stdio=local_stdio))


class SnapshotOperations:
    """由具体 A 实现组合或继承，快照与其他操作共用同一把锁。"""

    def __init__(self, state: AdapterState) -> None:
        """复用构造方传入的状态，禁止另起会话。"""
        self._state = state
        # 信任边界来自已校验的本地配置，协议回包不能自行宣称使用 stdio。
        config = getattr(state._session, "config", None)
        self._local_stdio = isinstance(config, GameAdapterTransportConfig) and config.transport == "stdio"

    async def save_turn_snapshot(self, tag: str) -> str:
        """仅接收明确的标量路径，保存不改变当前对局。"""
        async with self._state.operation():
            if not isinstance(tag, str) or not tag.strip():
                raise ValueError("tag 必须是非空字符串")
            name = "save_turn_snapshot"
            result = await self._state.call_tool(name, {"tag": tag}, allow_scalar_str=True)
            path = result.raw_payload
            if (result.kind is not McpOutcomeKind.OK or result.tool_name != name
                    or not isinstance(path, str) or not path.strip()):
                raise build_adapter_fault_error(code="SNAPSHOT_SAVE_FAILED", message="快照保存未返回有效路径",
                                                tool_name=name, retryable=False)
            return path

    async def load_turn_snapshot(self, snapshot_path: str) -> LoadSnapshotResultDTO:
        """只发起一次加载，发出前屏蔽旧索引，返回或取消时切换分支。

        切分支时拒绝未决排队请求入场。若原回合已先达 READY，同基线排队重复请求
        仅返回既有 READY 回执的深副本，不发起新的下行调用。
        """
        async with self._state.operation():
            if not isinstance(snapshot_path, str) or not snapshot_path.strip():
                raise ValueError("snapshot_path 必须是非空路径")
            name = "load_turn_snapshot"
            self._state.invalidate(turn_advanced=True)
            try:
                result = await self._state.call_tool(
                    name, {"snapshot_path": snapshot_path}, expected_model=LoadSnapshotResultDTO,
                )
                model = result.model
                if (result.kind is not McpOutcomeKind.OK or result.tool_name != name
                        or not _checked_load(result.raw_payload, model, snapshot_path, local_stdio=self._local_stdio)):
                    raise build_adapter_fault_error(code="SNAPSHOT_LOAD_FAILED", message="未证实已加载有效 MOCK 快照",
                                                    tool_name=name, retryable=False)
                return model
            finally:
                self._state.perception.clear_upgrades()
                self._state.invalidate(new_branch=True)
