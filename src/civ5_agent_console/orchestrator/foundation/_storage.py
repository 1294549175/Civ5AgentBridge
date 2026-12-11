"""基础支撑子包（`orchestrator.foundation`）共享存储与路径安全底座。

模块职责：
    为 `MediaAssetStore`、`HandoffStore` 与 `TrajectoryLogger` 提供统一、可复用的底层存储安全基础设施：
    1. 默认落盘根目录探测与显式 `root_dir` 安全解析（词法阶段拦截 `".."` 与 Windows 盘符相对路径）；
    2. 严格非布尔整数校验与安全 `game_id` / 可逆无碰撞纯小写 Base32 目录名编码；
    3. Windows/POSIX 符号链接与目录 Junction 重解析点检测及目录包含性校验；
    4. UTC ISO-8601 时间戳生成与同目录临时文件 + `fsync` + `os.replace` 原子写盘；
    5. `ManagedLockedIoExecutor` 受管持锁异步 I/O 调度器（外层取消保护与关闭排空异常隔离）。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R08 / P4-D1 / AC-01）：
    - 仅允许导入 Python 标准库与 `civ5_agent_console.orchestrator.ports`；
    - 严禁导入 `llm_gateway`、`mcp`、`langgraph`、`PIL`、`textual` 或其他编排器子包；
    - 严禁使用 `__import__` / `importlib` 动态导入，严禁调用 `print()` 或访问 `sys.stdout`。
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any, TypeVar

from civ5_agent_console.orchestrator.ports import OrchestratorConfigError

T = TypeVar("T")

# 默认基础支撑数据目录（相对于 Civ5AgentBridge 仓库根目录）
DEFAULT_FOUNDATION_DATA_SUBDIR: Path = Path("data") / "m4_foundation"

# Windows 保留设备名集合（去除扩展名段后不区分大小写拦截）
_WINDOWS_RESERVED_DEVICE_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

# 允许的对局 ID 字符模式：首字符为 ASCII 字母或数字，总长度 1~96，仅含安全 ASCII 字符
_SAFE_GAME_ID_PATTERN: re.Pattern[str] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")

# 允许的固定子目录名模式（如 media / handoffs / trajectories）
_SAFE_SUBDIR_PATTERN: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# 匹配 Windows 盘符相对路径（例如 D:store 或 C:foo\bar，驱动器号后未紧跟路径分隔符）
_WINDOWS_DRIVE_RELATIVE_PATTERN: re.Pattern[str] = re.compile(r"^[A-Za-z]:(?![\\/])")


def _detect_repo_root() -> Path:
    """向上探测包含 `pyproject.toml` 或 `src/civ5_agent_console` 的仓库根目录。

    原因：
        当调用方未显式传入 `root_dir` 时，需要将默认数据目录锚定到 `Civ5AgentBridge` 仓库根目录，
        避免进程当前工作目录变化导致数据分散落盘。
    """
    anchor = Path(__file__).parent
    for candidate in (anchor, *anchor.parents):
        if (candidate / "pyproject.toml").is_file() or (
            candidate / "src" / "civ5_agent_console"
        ).is_dir():
            return candidate
    return Path.cwd()


def _is_half_anchored_relative_path(raw_str: str, raw_path: Path) -> bool:
    """判断原始路径是否为半锚定相对路径（Windows 盘符相对路径或无盘符根相对路径）。

    做什么：
        同时拦截以下两类依赖进程隐藏盘符上下文的非完整绝对路径：
        1. Windows 盘符相对路径（如 `D:store`、`C:foo\\bar`，驱动器号后未紧跟分隔符）；
        2. Windows 无盘符根相对路径（如 `\\store`、`/store`，`anchor` 非空但 `is_absolute()` 为 `False`）。

    原因：
        此类路径在 `Path.cwd() / raw_path` 或 `abs_base / target_path` 拼接时会静默重置到当前盘符根目录，
        必须在任何路径拼接或归一化之前直接拒绝。
    """
    if (bool(raw_path.drive) or bool(raw_path.anchor)) and not raw_path.is_absolute():
        return True
    return bool(_WINDOWS_DRIVE_RELATIVE_PATTERN.match(raw_str))


def resolve_foundation_root(
    root_dir: Path | str | None = None,
    *,
    subdir: str | None = None,
) -> Path:
    """解析基础支撑子包的物理存储根目录并保留原始路径段供重解析点检测。

    做什么：
        1. 若显式传入 `root_dir`，在任何归一化之前拦截非字符串/非 `Path`、空串、控制字符、
           原始 `".."` 路径段以及半锚定相对路径（如 Windows 盘符相对路径 `D:store`、无盘符根相对路径 `\\store`/`/store`）；
        2. 对无盘符相对路径仅执行 `Path.cwd() / raw_path`，不调用 `os.path.abspath()` 或 `Path.resolve()`，
           确保返回路径绝对化且完整保留祖先与自身重解析点信息；
        3. 若未传入 `root_dir`，向上探测仓库根目录并拼接 `data/m4_foundation`，必要时仅做词法绝对化兜底；
        4. 若指定 `subdir`，校验其合法性后拼入末尾返回。

    为什么这么做（P4-D1 / AC-01）：
        预先调用 `abspath()` 或 `resolve()` 会静默折叠 `".."` 或穿透符号链接/Junction，
        导致后续 `lstat` 重解析点检查失效；词法前置拦截配合保留原始路径段可彻底堵住逃逸漏洞。
    """
    if root_dir is not None:
        if isinstance(root_dir, str):
            raw_str = root_dir
            if not raw_str.strip():
                raise OrchestratorConfigError("root_dir 不能为空或纯空白字符串")
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_str):
                raise OrchestratorConfigError("root_dir 不能包含控制字符")
            raw_path = Path(raw_str)
        elif isinstance(root_dir, Path):
            raw_str = str(root_dir)
            if not raw_str.strip():
                raise OrchestratorConfigError("root_dir 不能为空路径")
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_str):
                raise OrchestratorConfigError("root_dir 不能包含控制字符")
            raw_path = root_dir
        else:
            raise OrchestratorConfigError(
                f"root_dir 必须为 Path、str 或 None，实际收到: {type(root_dir).__name__}"
            )

        if ".." in raw_path.parts:
            raise OrchestratorConfigError(
                "root_dir 严禁包含 '..' 上级目录穿越路径段",
                details={"root_dir": raw_str},
            )
        if _is_half_anchored_relative_path(raw_str, raw_path):
            raise OrchestratorConfigError(
                "root_dir 严禁使用半锚定相对路径（如 'D:store' 或无盘符根路径 '\\store'）",
                details={"root_dir": raw_str},
            )

        base = raw_path if raw_path.is_absolute() else (Path.cwd() / raw_path)
        if not base.is_absolute():
            raise OrchestratorConfigError(
                "root_dir 解析结果必须为绝对路径",
                details={"root_dir": raw_str},
            )
    else:
        detected_root = _detect_repo_root()
        if not detected_root.is_absolute():
            detected_root = Path.cwd() / detected_root
        base = detected_root / DEFAULT_FOUNDATION_DATA_SUBDIR

    if subdir is not None:
        if not isinstance(subdir, str) or not _SAFE_SUBDIR_PATTERN.fullmatch(subdir):
            raise OrchestratorConfigError(
                "subdir 必须为仅含字母、数字、下划线或连字符的非空单段目录名",
                details={"subdir": str(subdir)},
            )
        base = base / subdir

    return base


def validate_strict_int(value: Any, field_label: str, *, min_value: int = 0) -> int:
    """严格校验整数入参，拒绝 `bool`、浮点数与越界负值。

    做什么：
        校验 `value` 严格为非布尔 `int` 且满足 `value >= min_value`，不合法时统一抛 `OrchestratorConfigError`。

    为什么这么做（AC-01.3）：
        Python 中 `bool` 是 `int` 子类，且 `1.0` 在宽松比较下容易被误当整数；
        在存储层边界严格拦截可防止 `turn_number=True` 或 `limit=1.5` 污染目录名与查询逻辑。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise OrchestratorConfigError(
            f"{field_label} 必须为严格整数（拒绝 bool 与浮点数），实际收到: {type(value).__name__}",
            details={"field": field_label},
        )
    if value < min_value:
        raise OrchestratorConfigError(
            f"{field_label} 不能小于 {min_value}，实际收到: {value}",
            details={"field": field_label, "min_value": min_value, "value": value},
        )
    return value


def validate_safe_game_id(game_id: str) -> str:
    """严格校验对局 ID `game_id` 的跨平台路径与字符安全性。

    做什么：
        拦截非字符串、空/纯空白、超长（>96）、含路径分隔符/控制字符/非法字符、
        尾点、尾空格、连续点段 `".."` 及 Windows 保留设备名（去扩展名段后大小写不敏感比对）。

    为什么这么做（P4-D1 / AC-01.2）：
        `game_id` 同时作为内存锁键与磁盘隔离目录的编码源，在入口处严格阻断危险字符与保留名，
        可彻底消除路径穿越、文件系统非法命名及跨平台不一致问题。
    """
    if not isinstance(game_id, str):
        raise OrchestratorConfigError(
            f"game_id 必须为字符串，实际收到: {type(game_id).__name__}"
        )
    if not game_id or not game_id.strip():
        raise OrchestratorConfigError("game_id 不能为空或纯空白字符串")
    if len(game_id) > 96:
        raise OrchestratorConfigError(
            f"game_id 长度不能超过 96 字符，实际长度: {len(game_id)}"
        )
    if game_id.endswith(".") or game_id.endswith(" "):
        raise OrchestratorConfigError(
            "game_id 严禁以点号或空格结尾",
            details={"game_id": game_id},
        )
    if ".." in game_id:
        raise OrchestratorConfigError(
            "game_id 严禁包含连续点段 '..'",
            details={"game_id": game_id},
        )
    if not _SAFE_GAME_ID_PATTERN.fullmatch(game_id):
        raise OrchestratorConfigError(
            "game_id 包含非法字符（仅允许 ASCII 字母/数字开头，后续为字母/数字/点/下划线/连字符）",
            details={"game_id": game_id},
        )

    stem = game_id.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_DEVICE_NAMES:
        raise OrchestratorConfigError(
            f"game_id 命中 Windows 保留设备名: {stem}",
            details={"game_id": game_id},
        )
    return game_id


def encode_game_dir_name(game_id: str) -> str:
    """将合法 `game_id` 编码为 100% 可逆、无碰撞的纯小写 Base32 目录名。

    做什么：
        先通过 `validate_safe_game_id` 校验 `game_id`，再返回
        `f"g_{base64.b32encode(game_id.encode('ascii')).decode('ascii').rstrip('=').lower()}"`。

    为什么这么做（P4-D1 / AC-01.2）：
        Windows NTFS 默认大小写不敏感，`GameA` 与 `gamea` 直接做目录名会产生别名碰撞；
        纯小写 Base32 与原始 ASCII `game_id` 严格双射零碰撞，最大长度 156 <= 255，
        且与按原始精确 `game_id` 划分的并发锁键保持 1:1 严格对齐。
    """
    validated = validate_safe_game_id(game_id)
    encoded = base64.b32encode(validated.encode("ascii")).decode("ascii").rstrip("=").lower()
    return f"g_{encoded}"


def validate_safe_turn_number(turn_number: int) -> int:
    """严格校验回合号为非负整数（拒绝 `bool`、浮点数与负数）。

    原因：
        回合号直接用于拼接 `turn_{turn_number:04d}` 目录与文件名及历史窗口比较，
        复用 `validate_strict_int` 可确保全包整数校验口径完全一致。
    """
    return validate_strict_int(turn_number, "turn_number", min_value=0)


def assert_not_reparse_point(path: Path) -> None:
    """校验指定路径（若已存在）既不是符号链接也不是 Windows 重解析点（含目录 Junction）。

    做什么：
        使用不跟随链接的 `os.lstat(path)` 检查路径元数据：
        - 路径尚不存在时安全放行；
        - 命中 POSIX 符号链接（`stat.S_ISLNK`）或 Windows `FILE_ATTRIBUTE_REPARSE_POINT` 时
          立即抛出 `OrchestratorConfigError`。

    为什么这么做（AC-01.2）：
        Windows 上目录 Junction 并非总是被 `Path.is_symlink()` 全部覆盖，且悬空链接会被
        `Path.exists()` 误判为不存在；直接对 `os.lstat` 结果检测重解析点位可同时拦截 Symlink 与 Junction。
    """
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return
    except OSError as exc:
        raise OrchestratorConfigError(
            f"无法安全检查路径元数据: {path}",
            details={"path": str(path), "error": str(exc)},
        ) from exc

    is_symlink = stat.S_ISLNK(st.st_mode)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    is_reparse = bool(reparse_flag and (getattr(st, "st_file_attributes", 0) & reparse_flag))
    if is_symlink or is_reparse:
        raise OrchestratorConfigError(
            f"检测到符号链接或重解析点（Junction），拒绝访问: {path}",
            details={"path": str(path)},
        )


def _iter_path_chain_top_down(path: Path) -> tuple[Path, ...]:
    """生成从根锚点逐级向下直至 `path` 本身的路径序列。

    原因：
        自顶向下逐段检查可在遇到任一祖先目录为符号链接/Junction 时第一时间阻断，
        避免先解析子路径导致意外跟随重解析点。
    """
    return (*reversed(path.parents), path)


def ensure_contained_path(base_dir: Path, target_path: Path) -> Path:
    """校验 `target_path` 严格受限于可信根目录 `base_dir` 内且沿途无任何重解析点。

    做什么：
        1. 拒绝 `base_dir` 或 `target_path` 原始路径中的 `".."` 与半锚定相对路径（如 `D:store`、`\\store`）；
        2. 在调用 `resolve()` 之前，先自文件系统根/盘符逐级向下对 `base_dir` 所有已存在祖先段与 `base_dir`
           本身执行 `assert_not_reparse_point`；
        3. 在对 `target_path` 各段调用 `os.lstat` 前，先对未解析的 `abs_target` 与 `abs_base` 执行词法包含预检，
           越界路径立即拒绝，避免对根目录之外的无关路径触发 `os.lstat` 探测；
        4. 再对 `abs_base` 向下的 `abs_target` 各已存在子路径段逐级执行 `assert_not_reparse_point`；
        5. 全部通过后再调用 `resolve()` 并验证 `target_resolved.is_relative_to(base_resolved)`，返回安全绝对 `Path`。

    为什么这么做（P4-D1 / AC-01.2）：
        先逐段做不跟随链接的 `lstat` 审计并前置词法越界拦截，再做规范化包含性校验，可同时防御 `".."` 穿越、
        祖先目录 Junction、根目录自身 Junction、指向根内与根外的符号链接/Junction，且不向根外泄露 `lstat` 探测。
    """
    for label, candidate in (("base_dir", base_dir), ("target_path", target_path)):
        if not isinstance(candidate, Path):
            raise OrchestratorConfigError(
                f"{label} 必须为 Path 对象，实际收到: {type(candidate).__name__}"
            )
        raw_str = str(candidate)
        if ".." in candidate.parts:
            raise OrchestratorConfigError(
                f"{label} 严禁包含 '..' 路径段",
                details={label: raw_str},
            )
        if _is_half_anchored_relative_path(raw_str, candidate):
            raise OrchestratorConfigError(
                f"{label} 严禁使用半锚定相对路径（如 'D:store' 或无盘符根路径 '\\store'）",
                details={label: raw_str},
            )

    abs_base = base_dir if base_dir.is_absolute() else (Path.cwd() / base_dir)
    abs_target = target_path if target_path.is_absolute() else (abs_base / target_path)

    checked: set[Path] = set()
    for segment in _iter_path_chain_top_down(abs_base):
        if segment in checked:
            continue
        checked.add(segment)
        assert_not_reparse_point(segment)

    if not abs_target.is_relative_to(abs_base):
        raise OrchestratorConfigError(
            "目标路径词法越界，超出允许的存储根目录边界",
            details={
                "base_dir": str(abs_base),
                "target_path": str(abs_target),
            },
        )

    current = abs_base
    for part in abs_target.relative_to(abs_base).parts:
        current = current / part
        if current in checked:
            continue
        checked.add(current)
        assert_not_reparse_point(current)

    base_resolved = abs_base.resolve()
    target_resolved = abs_target.resolve()
    if not target_resolved.is_relative_to(base_resolved):
        raise OrchestratorConfigError(
            "目标路径逃逸出允许的存储根目录边界",
            details={
                "base_dir": str(base_resolved),
                "target_path": str(target_resolved),
            },
        )
    return target_resolved


def utc_now_iso() -> str:
    """生成标准 UTC ISO-8601 时间戳字符串（形如 `'2026-12-11T03:00:00Z'`）。

    原因：
        全包资产创建、交接落盘与轨迹审计统一使用无时区歧义的 UTC `Z` 后缀时间戳，
        保证按字典序排序与真实时间顺序完全一致。
    """
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_bytes(target_path: Path, data: bytes) -> None:
    """通过同目录唯一临时文件、`fsync` 与显式关闭句柄后 `os.replace` 原子写入字节流。

    做什么：
        自动创建父目录，在同一目录下创建唯一临时文件写入并刷盘，显式关闭文件句柄后
        调用 `os.replace` 原子替换目标文件；若写入或替换失败则在 `finally` 中尽力清理临时文件。

    为什么这么做（P4-D1 / AC-01.4）：
        Windows 下对未关闭句柄执行 `os.replace` 会触发共享冲突，且目标文件被外部占用时
        直接覆盖会破坏原文件内容；先写同盘临时文件并关闭后再原子替换可保证旧文件始终完好。
    """
    if not isinstance(data, bytes):
        raise OrchestratorConfigError(
            f"atomic_write_bytes 仅接受 bytes，实际收到: {type(data).__name__}"
        )

    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    replaced = False
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
        replaced = True
    finally:
        if not replaced and tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def atomic_write_text(target_path: Path, content: str, *, encoding: str = "utf-8") -> None:
    """以指定编码（默认 UTF-8）原子写入文本文件。

    原因：
        复用 `atomic_write_bytes` 的临时文件刷盘与原子替换协议，避免 JSON/JSONL 写入半行或截断。
    """
    if not isinstance(content, str):
        raise OrchestratorConfigError(
            f"atomic_write_text 仅接受 str，实际收到: {type(content).__name__}"
        )
    atomic_write_bytes(target_path, content.encode(encoding))


def atomic_write_json(target_path: Path, payload: Any) -> None:
    """将可 JSON 序列化对象以 UTF-8 格式化文本原子写入目标文件。

    原因：
        统一全包索引与元数据文件的缩进与换行格式，兼顾人工排障可读性与落盘原子性。
    """
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(target_path, serialized, encoding="utf-8")


class ManagedLockedIoExecutor:
    """受管持锁异步磁盘 I/O 调度器（支持外层取消保护与关闭排空异常隔离）。

    做什么：
        为各存储组件提供按 `key` 串行化互斥的线程池磁盘写入调度能力：
        1. `run_locked` 在同一同步边界内执行关闭检查并登记受管 Task，由受管 Task 持锁直至
           `asyncio.to_thread(func)` 工作线程真正返回后才放锁，外层以 `asyncio.shield` 等待；
        2. `aclose_and_drain` 同步置闭并懒创建共享排空任务，使用 `return_exceptions=True`
           隔离单条写入失败并循环排空全部在途与排队任务，外层同样受 `asyncio.shield` 保护。

    为什么这么做（P4-D1 / AC-01.4 / AC-05.7）：
        若外层协程被取消时直接提前释放 `asyncio.Lock`，正在后台线程池运行的旧写盘可能与后续新写盘
        产生乱序覆盖损坏；通过受管 Task 绑定锁生命周期并配合共享排空任务，可彻底消除此类并发竞态。
    """

    def __init__(self) -> None:
        """初始化按逻辑键隔离的锁表、在途受管任务集合与共享关闭任务句柄。"""
        self._locks: dict[str, asyncio.Lock] = {}
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._close_task: asyncio.Task[None] | None = None

    def _on_task_done(self, task: asyncio.Task[Any]) -> None:
        """在受管写盘任务结束时将其移出活跃集合并消费未取异常避免告警。"""
        self._active_tasks.discard(task)
        if not task.cancelled():
            _ = task.exception()

    async def run_locked(
        self,
        key: str,
        func: Callable[[], T],
        *,
        check_open: Callable[[], None] | None = None,
    ) -> T:
        """在按 `key` 隔离的互斥锁保护下于工作线程执行同步 I/O，并屏蔽外层取消对锁序的破坏。

        参数：
            key: 互斥锁逻辑键（例如对局 `game_id` 或全局索引键 `'__media_index__'`）。
            func: 无参同步 I/O 可调用对象，将在工作线程中执行。
            check_open: 可选同步关闭状态校验回调，在登记受管任务前同步触发。

        返回：
            `func()` 的返回值。
        """
        if check_open is not None:
            check_open()

        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock

        async def _locked_worker() -> T:
            async with lock:
                return await asyncio.to_thread(func)

        managed_task: asyncio.Task[T] = asyncio.create_task(_locked_worker())
        self._active_tasks.add(managed_task)
        managed_task.add_done_callback(self._on_task_done)
        return await asyncio.shield(managed_task)

    async def _drain_active_tasks(self) -> None:
        """循环等待全部在途与排队受管任务完成，并隔离单条任务的异常终态。"""
        while self._active_tasks:
            pending = tuple(self._active_tasks)
            await asyncio.gather(*pending, return_exceptions=True)

    async def aclose_and_drain(self, mark_closed: Callable[[], None]) -> None:
        """同步标记关闭以阻断新任务，并共享排空全部在途与排队写入任务。

        做什么：
            1. 在首个 `await` 前同步调用 `mark_closed()` 封锁新写入；
            2. 懒创建或复用唯一共享排空任务 `_close_task`；
            3. 通过 `await asyncio.shield(_close_task)` 等待排空完成，确保任一等待者被取消时
               不会中断正在持锁运行的受管写盘任务，且后续重调可安全汇合。
        """
        mark_closed()
        if self._close_task is None or (self._close_task.done() and self._active_tasks):
            self._close_task = asyncio.create_task(self._drain_active_tasks())
        await asyncio.shield(self._close_task)


__all__: list[str] = [
    "DEFAULT_FOUNDATION_DATA_SUBDIR",
    "ManagedLockedIoExecutor",
    "assert_not_reparse_point",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_text",
    "encode_game_dir_name",
    "ensure_contained_path",
    "resolve_foundation_root",
    "utc_now_iso",
    "validate_safe_game_id",
    "validate_safe_turn_number",
    "validate_strict_int",
]
