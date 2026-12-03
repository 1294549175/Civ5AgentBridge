"""Civ5 MCP Server 集中配置层（`civ5_agent_console.mcp_server.config`）。

模块职责：
    提供 `McpServerConfig` 不可变冻结配置模型、动态路径推导函数
    （`resolve_repo_root`、`resolve_default_live_db_path`、
    `resolve_default_snapshots_dir`、`resolve_default_mock_snapshot_path`），
    以及按 `CLI > Env > Default` 优先级解析、互斥冲突拦截、3 项阈值静默钳制与
    其余字段严格校验的工厂方法 `McpServerConfig.from_env_and_args`。

依赖边界与关联红线（M2-R01 / M2-R06 / D-02）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）、`civ5_agent_console.schemas`（`RuntimeMode`）
      与同包 `.errors`（`ConfigValidationError`）；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或尚未实现的同级子模块；
    - 严禁包含任何 `print()` 调用、向 `sys.stdout` 写入、网络/数据库 I/O 或硬编码用户名路径。
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from civ5_agent_console.schemas import RuntimeMode

from .errors import ConfigValidationError

DEFAULT_LIVE_DB_FILENAME = "Civ5AgentBridge-1.db"
DEFAULT_MOCK_SNAPSHOT_FILENAME = "default_turn45_ambush.json"
DEFAULT_ORACLE_AUDIT_LOG_FILENAME = "oracle_audit.jsonl"
CIV5_USER_DIR_NAME = "Sid Meier's Civilization 5"

_BOOL_TRUE_LITERALS = frozenset({"1", "true", "yes", "on"})
_BOOL_FALSE_LITERALS = frozenset({"0", "false", "no", "off"})

_RUNTIME_MODES: tuple[str, ...] = ("MOCK", "LIVE")
_TRANSPORTS: tuple[str, ...] = ("stdio", "streamable-http")
_LOG_LEVELS: tuple[str, ...] = ("DEBUG", "INFO", "WARNING", "ERROR")

# CLI 覆盖键名（含 15 个规范字段名与 5 个上位文档/CLI 常用别名）
_CLI_ALIAS_TO_CANONICAL: dict[str, str] = {
    "runtime_mode": "runtime_mode",
    "live_db_path": "live_db_path",
    "live_db": "live_db_path",
    "mock_snapshot_path": "mock_snapshot_path",
    "mock_snapshot": "mock_snapshot_path",
    "snapshots_dir": "snapshots_dir",
    "read_only": "read_only",
    "confirm_token_ttl_sec": "confirm_token_ttl_sec",
    "confirm_ttl": "confirm_token_ttl_sec",
    "rpc_timeout_sec": "rpc_timeout_sec",
    "rpc_timeout": "rpc_timeout_sec",
    "rpc_poll_interval_sec": "rpc_poll_interval_sec",
    "rpc_poll_interval": "rpc_poll_interval_sec",
    "chunk_size_bytes": "chunk_size_bytes",
    "sqlite_busy_retries": "sqlite_busy_retries",
    "end_turn_skip_retry_delay_sec": "end_turn_skip_retry_delay_sec",
    "transport": "transport",
    "host": "host",
    "port": "port",
    "log_level": "log_level",
    "oracle_audit_log_path": "oracle_audit_log_path",
    "oracle_audit_log": "oracle_audit_log_path",
    "diplo_prompt_poll_interval_sec": "diplo_prompt_poll_interval_sec",
    "explored_map_max_page_size": "explored_map_max_page_size",
}

_CANONICAL_TO_ALIASES: dict[str, tuple[str, ...]] = {
    "live_db_path": ("live_db", "live_db_path"),
    "mock_snapshot_path": ("mock_snapshot", "mock_snapshot_path"),
    "confirm_token_ttl_sec": ("confirm_ttl", "confirm_token_ttl_sec"),
    "rpc_timeout_sec": ("rpc_timeout", "rpc_timeout_sec"),
    "rpc_poll_interval_sec": ("rpc_poll_interval", "rpc_poll_interval_sec"),
    "oracle_audit_log_path": ("oracle_audit_log", "oracle_audit_log_path"),
}


def resolve_repo_root() -> Path:
    """动态向上定位 `Civ5AgentBridge` 仓库根目录。

    为什么要这样做：
        避免在任何地方写死盘符或用户名路径，确保包以 editable 或普通安装运行时，
        都能准确找到 `pyproject.toml` 或 `src/civ5_agent_console` 所在的仓库根路径。

    返回：
        `Civ5AgentBridge` 仓库根目录的绝对 `Path`。
    """
    current = Path(__file__).resolve().parent
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file() or (candidate / "src" / "civ5_agent_console").is_dir():
            return candidate
    return Path(__file__).resolve().parents[3]


def resolve_default_live_db_path() -> Path:
    """动态推导《文明5》实机 SQLite 桥接数据库默认路径。

    为什么要这样做：
        严格消除 `C:\\Users\\Admin` 等硬编码用户名路径。优先从仓库父目录向上检测是否位于
        `<Civ5 用户目录>` 下；若仓库不在标准游戏目录中，则安全回退至当前用户的
        `Documents/My Games/Sid Meier's Civilization 5/ModUserData/Civ5AgentBridge-1.db`。

    返回：
        默认实机数据库文件 `Civ5AgentBridge-1.db` 的绝对 `Path`。
    """
    repo_parent = resolve_repo_root().parent
    if repo_parent.name == CIV5_USER_DIR_NAME or (repo_parent / "ModUserData").is_dir():
        return repo_parent / "ModUserData" / DEFAULT_LIVE_DB_FILENAME
    return (
        Path.home()
        / "Documents"
        / "My Games"
        / CIV5_USER_DIR_NAME
        / "ModUserData"
        / DEFAULT_LIVE_DB_FILENAME
    )


def resolve_default_snapshots_dir() -> Path:
    """返回默认离线快照目录路径（`<repo_root>/data/snapshots`）。"""
    return resolve_repo_root() / "data" / "snapshots"


def resolve_default_mock_snapshot_path(snapshots_dir: Path | None = None) -> Path:
    """推导默认离线示例快照路径（`default_turn45_ambush.json`）。

    参数：
        snapshots_dir: 可选的自定义快照根目录；为 `None` 时使用 `resolve_default_snapshots_dir()`。

    返回：
        默认快照文件路径 `<snapshots_dir>/default_turn45_ambush.json`。
    """
    base_dir = snapshots_dir if snapshots_dir is not None else resolve_default_snapshots_dir()
    return base_dir / DEFAULT_MOCK_SNAPSHOT_FILENAME


def resolve_default_oracle_audit_log_path() -> Path:
    """返回 Oracle 独立 CLI 强制持久化审计日志的默认路径（`<repo_root>/data/runtime/oracle_audit.jsonl`）。

    为什么要这样做：
        将 Oracle 后台评判通道的审计日志默认落盘到 `.gitignore` 已覆盖的运行时目录，
        杜绝硬编码用户名路径，供后续 `civ5-mcp oracle-snapshot` CLI 强制审计留痕使用。
    """
    return resolve_repo_root() / "data" / "runtime" / DEFAULT_ORACLE_AUDIT_LOG_FILENAME


def _parse_bool(raw: Any, *, field_name: str, source: str) -> bool:
    """严格解析布尔配置值，拒绝布尔白名单之外的字符串或整型。"""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in _BOOL_TRUE_LITERALS:
            return True
        if normalized in _BOOL_FALSE_LITERALS:
            return False
    raise ConfigValidationError(
        f"配置项 {field_name} 的布尔值非法：{raw!r}",
        details={"field": field_name, "source": source, "value": repr(raw)},
    )


def _parse_float(raw: Any, *, field_name: str, source: str) -> float:
    """严格解析浮点数配置值，拒绝 bool、NaN、Inf 与不可解析字符串。"""
    if isinstance(raw, bool):
        raise ConfigValidationError(
            f"配置项 {field_name} 不接受布尔值作为浮点数：{raw!r}",
            details={"field": field_name, "source": source, "value": repr(raw)},
        )
    value: float
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            raise ConfigValidationError(
                f"配置项 {field_name} 不能为空白字符串",
                details={"field": field_name, "source": source, "value": repr(raw)},
            )
        try:
            value = float(stripped)
        except ValueError as exc:
            raise ConfigValidationError(
                f"配置项 {field_name} 无法解析为浮点数：{raw!r}",
                details={"field": field_name, "source": source, "value": repr(raw)},
            ) from exc
    else:
        raise ConfigValidationError(
            f"配置项 {field_name} 类型非法，期望浮点数：{type(raw).__name__}",
            details={"field": field_name, "source": source, "value": repr(raw)},
        )

    if math.isnan(value) or math.isinf(value):
        raise ConfigValidationError(
            f"配置项 {field_name} 不能为 NaN 或 Inf：{raw!r}",
            details={"field": field_name, "source": source, "value": repr(raw)},
        )
    return value


def _parse_int(raw: Any, *, field_name: str, source: str) -> int:
    """严格解析整数配置值，拒绝 bool、浮点数及含小数点的字符串。"""
    if isinstance(raw, bool) or isinstance(raw, float):
        raise ConfigValidationError(
            f"配置项 {field_name} 必须为整数，收到 {type(raw).__name__}：{raw!r}",
            details={"field": field_name, "source": source, "value": repr(raw)},
        )
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            raise ConfigValidationError(
                f"配置项 {field_name} 不能为空白字符串",
                details={"field": field_name, "source": source, "value": repr(raw)},
            )
        try:
            return int(stripped, 10)
        except ValueError as exc:
            raise ConfigValidationError(
                f"配置项 {field_name} 无法解析为整数：{raw!r}",
                details={"field": field_name, "source": source, "value": repr(raw)},
            ) from exc
    raise ConfigValidationError(
        f"配置项 {field_name} 类型非法，期望整数：{type(raw).__name__}",
        details={"field": field_name, "source": source, "value": repr(raw)},
    )


def _parse_path(raw: Any, *, field_name: str, source: str) -> Path:
    """解析路径配置值，拒绝纯空白字符串或空路径对象。"""
    if isinstance(raw, Path):
        if not str(raw).strip():
            raise ConfigValidationError(
                f"配置项 {field_name} 路径不能为空",
                details={"field": field_name, "source": source, "value": repr(raw)},
            )
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            raise ConfigValidationError(
                f"配置项 {field_name} 路径不能为空或纯空白字符串",
                details={"field": field_name, "source": source, "value": repr(raw)},
            )
        return Path(stripped)
    raise ConfigValidationError(
        f"配置项 {field_name} 类型非法，期望 Path 或 str：{type(raw).__name__}",
        details={"field": field_name, "source": source, "value": repr(raw)},
    )


def _normalize_enum_str(
    raw: Any,
    *,
    field_name: str,
    source: str,
    allowed: tuple[str, ...],
    upper: bool,
) -> str:
    """大小写不敏感规范化并校验枚举字符串。"""
    if not isinstance(raw, str):
        raise ConfigValidationError(
            f"配置项 {field_name} 必须为字符串：{raw!r}",
            details={"field": field_name, "source": source, "value": repr(raw)},
        )
    stripped = raw.strip()
    normalized = stripped.upper() if upper else stripped.lower()
    if normalized not in allowed:
        raise ConfigValidationError(
            f"配置项 {field_name} 非法枚举值 {raw!r}，允许值为 {allowed}",
            details={"field": field_name, "source": source, "value": repr(raw), "allowed": list(allowed)},
        )
    return normalized


def _get_non_empty_env(env_map: Mapping[str, str], key: str) -> str | None:
    """读取环境变量；未设置或纯空白字符串视作未配置（返回 `None`）。"""
    val = env_map.get(key)
    if val is None or not val.strip():
        return None
    return val


class McpServerConfig(BaseModel):
    """Civ5 MCP Server 不可变集中配置模型（`frozen=True, extra="forbid"`）。

    为什么要这样做：
        将运行模式、SQLite/快照路径、写安全令牌有效期、RPC 超时/轮询、分片大小与
        传输协议配置集中为单一不可变事实源，避免各子模块散落读取环境变量导致行为漂移。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    runtime_mode: RuntimeMode = "MOCK"
    live_db_path: Path = Field(default_factory=resolve_default_live_db_path)
    mock_snapshot_path: Path = Field(default_factory=resolve_default_mock_snapshot_path)
    snapshots_dir: Path = Field(default_factory=resolve_default_snapshots_dir)
    read_only: bool = False
    confirm_token_ttl_sec: float = 60.0
    rpc_timeout_sec: float = 12.0
    rpc_poll_interval_sec: float = 0.025
    chunk_size_bytes: int = 3000
    sqlite_busy_retries: int = 20
    end_turn_skip_retry_delay_sec: float = 0.20
    transport: Literal["stdio", "streamable-http"] = "stdio"
    host: str = "127.0.0.1"
    port: int = 8765
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "WARNING"
    oracle_audit_log_path: Path = Field(default_factory=resolve_default_oracle_audit_log_path)
    diplo_prompt_poll_interval_sec: float = 0.5
    explored_map_max_page_size: int = 400

    @model_validator(mode="before")
    @classmethod
    def _derive_default_mock_snapshot_from_snapshots_dir(cls, data: Any) -> Any:
        """未显式指定 `mock_snapshot_path` 时，基于 `snapshots_dir` 推导默认快照路径。"""
        if not isinstance(data, Mapping):
            return data
        updated = dict(data)
        has_snapshots_dir = "snapshots_dir" in updated and updated["snapshots_dir"] is not None
        has_mock_snapshot = "mock_snapshot_path" in updated and updated["mock_snapshot_path"] is not None
        if has_snapshots_dir and not has_mock_snapshot:
            raw_dir = updated["snapshots_dir"]
            if isinstance(raw_dir, Path) and str(raw_dir).strip():
                updated["mock_snapshot_path"] = resolve_default_mock_snapshot_path(raw_dir)
            elif isinstance(raw_dir, str) and raw_dir.strip():
                updated["mock_snapshot_path"] = resolve_default_mock_snapshot_path(Path(raw_dir.strip()))
        return updated

    @field_validator(
        "live_db_path",
        "mock_snapshot_path",
        "snapshots_dir",
        "oracle_audit_log_path",
        mode="before",
    )
    @classmethod
    def _validate_path_fields(cls, v: Any) -> Path:
        if isinstance(v, Path):
            if not str(v).strip():
                raise ValueError("路径不能为空")
            return v
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                raise ValueError("路径不能为空或纯空白字符串")
            return Path(stripped)
        raise ValueError(f"路径字段仅支持 Path 或 str，收到 {type(v).__name__}")

    @field_validator("runtime_mode", mode="before")
    @classmethod
    def _normalize_runtime_mode(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("runtime_mode 必须为字符串")
        return v.strip().upper()

    @field_validator("transport", mode="before")
    @classmethod
    def _normalize_transport(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("transport 必须为字符串")
        return v.strip().lower()

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("log_level 必须为字符串")
        return v.strip().upper()

    @field_validator("read_only", mode="before")
    @classmethod
    def _validate_read_only(cls, v: Any) -> bool:
        if not isinstance(v, bool):
            raise ValueError("read_only 必须为 bool")
        return v

    @field_validator("host", mode="before")
    @classmethod
    def _validate_host(cls, v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("host 必须为字符串")
        stripped = v.strip()
        if not stripped:
            raise ValueError("host 不能为空或纯空白字符串")
        return stripped

    @field_validator("confirm_token_ttl_sec", mode="before")
    @classmethod
    def _clamp_confirm_ttl(cls, v: Any) -> float:
        val = cls._coerce_finite_float(v, "confirm_token_ttl_sec")
        return min(600.0, max(5.0, val))

    @field_validator("rpc_timeout_sec", mode="before")
    @classmethod
    def _clamp_rpc_timeout(cls, v: Any) -> float:
        val = cls._coerce_finite_float(v, "rpc_timeout_sec")
        return min(120.0, max(1.0, val))

    @field_validator("chunk_size_bytes", mode="before")
    @classmethod
    def _clamp_chunk_size(cls, v: Any) -> int:
        val = cls._coerce_strict_int(v, "chunk_size_bytes")
        return max(4, val)

    @field_validator("rpc_poll_interval_sec", mode="before")
    @classmethod
    def _validate_poll_interval(cls, v: Any) -> float:
        val = cls._coerce_finite_float(v, "rpc_poll_interval_sec")
        if not (0.001 <= val <= 5.0):
            raise ValueError("rpc_poll_interval_sec 必须位于 [0.001, 5.0] 区间内")
        return val

    @field_validator("sqlite_busy_retries", mode="before")
    @classmethod
    def _validate_busy_retries(cls, v: Any) -> int:
        val = cls._coerce_strict_int(v, "sqlite_busy_retries")
        if not (0 <= val <= 200):
            raise ValueError("sqlite_busy_retries 必须位于 [0, 200] 区间内")
        return val

    @field_validator("end_turn_skip_retry_delay_sec", mode="before")
    @classmethod
    def _validate_end_turn_retry_delay(cls, v: Any) -> float:
        val = cls._coerce_finite_float(v, "end_turn_skip_retry_delay_sec")
        if not (0.0 <= val <= 10.0):
            raise ValueError("end_turn_skip_retry_delay_sec 必须位于 [0.0, 10.0] 区间内")
        return val

    @field_validator("port", mode="before")
    @classmethod
    def _validate_port(cls, v: Any) -> int:
        val = cls._coerce_strict_int(v, "port")
        if not (1 <= val <= 65535):
            raise ValueError("port 必须位于 [1, 65535] 区间内")
        return val

    @field_validator("diplo_prompt_poll_interval_sec", mode="before")
    @classmethod
    def _clamp_diplo_prompt_poll_interval(cls, v: Any) -> float:
        """校验并静默钳制 AI 外交弹窗轮询节流周期至 `[0.1, 5.0]` 秒。"""
        val = cls._coerce_finite_float(v, "diplo_prompt_poll_interval_sec")
        return min(5.0, max(0.1, val))

    @field_validator("explored_map_max_page_size", mode="before")
    @classmethod
    def _validate_explored_map_max_page_size(cls, v: Any) -> int:
        """校验全图分页单页上限位于 `[1, 800]` 区间内（对齐 M1 `MAX_MAP_PAGE_SIZE = 800`）。"""
        val = cls._coerce_strict_int(v, "explored_map_max_page_size")
        if not (1 <= val <= 800):
            raise ValueError("explored_map_max_page_size 必须位于 [1, 800] 区间内")
        return val

    @staticmethod
    def _coerce_finite_float(v: Any, field_name: str) -> float:
        if isinstance(v, bool):
            raise ValueError(f"{field_name} 不接受布尔值")
        if isinstance(v, (int, float)):
            val = float(v)
        elif isinstance(v, str) and v.strip():
            val = float(v.strip())
        else:
            raise ValueError(f"{field_name} 必须为有限浮点数")
        if math.isnan(val) or math.isinf(val):
            raise ValueError(f"{field_name} 不能为 NaN 或 Inf")
        return val

    @staticmethod
    def _coerce_strict_int(v: Any, field_name: str) -> int:
        if isinstance(v, bool) or isinstance(v, float):
            raise ValueError(f"{field_name} 必须为整数，不接受 {type(v).__name__}")
        if isinstance(v, int):
            return v
        if isinstance(v, str) and v.strip():
            return int(v.strip(), 10)
        raise ValueError(f"{field_name} 必须为整数")

    @classmethod
    def from_env_and_args(
        cls,
        cli_overrides: Mapping[str, Any] | None = None,
        env: Mapping[str, str] | None = None,
    ) -> McpServerConfig:
        """按 `CLI > Env > Default` 优先级构建并校验 `McpServerConfig`。

        参数：
            cli_overrides: 可选 CLI 覆盖映射（允许规范字段名及 5 项常用别名；`None` 值视作未传）。
            env: 可选环境变量映射；为 `None` 时读取 `os.environ`，传入 `{}` 时完全隔离宿主机环境。

        返回：
            校验并冻结后的 `McpServerConfig` 实例。

        异常：
            ConfigValidationError: 当存在未知 CLI 键、别名冲突、互斥参数冲突、
                非法枚举/布尔值、不可解析数字或非钳制字段越界时抛出。
        """
        env_map: Mapping[str, str] = os.environ if env is None else env
        cli_canonical = cls._extract_cli_canonical(cli_overrides)

        # 1. 先行解析 CLI 路径（保证空白路径字符串在互斥检查前立即报错）
        cli_live_db = (
            _parse_path(cli_canonical["live_db_path"], field_name="live_db_path", source="CLI")
            if "live_db_path" in cli_canonical
            else None
        )
        cli_mock_snapshot = (
            _parse_path(cli_canonical["mock_snapshot_path"], field_name="mock_snapshot_path", source="CLI")
            if "mock_snapshot_path" in cli_canonical
            else None
        )

        # 2. 互斥拦截：同时传入 --mock-snapshot 与 --live-db
        if cli_live_db is not None and cli_mock_snapshot is not None:
            raise ConfigValidationError(
                "CLI 参数冲突：不能同时指定 mock_snapshot 与 live_db",
                details={"conflicting_keys": ["mock_snapshot_path", "live_db_path"]},
            )

        # 3. 规范化 CLI runtime_mode 并拦截路径-模式语义矛盾
        cli_runtime_mode = (
            _normalize_enum_str(
                cli_canonical["runtime_mode"],
                field_name="runtime_mode",
                source="CLI",
                allowed=_RUNTIME_MODES,
                upper=True,
            )
            if "runtime_mode" in cli_canonical
            else None
        )
        if cli_live_db is not None and cli_runtime_mode == "MOCK":
            raise ConfigValidationError(
                "CLI 参数冲突：已指定 live_db，不能同时设置 runtime_mode='MOCK'",
                details={"conflicting_keys": ["live_db_path", "runtime_mode"]},
            )
        if cli_mock_snapshot is not None and cli_runtime_mode == "LIVE":
            raise ConfigValidationError(
                "CLI 参数冲突：已指定 mock_snapshot，不能同时设置 runtime_mode='LIVE'",
                details={"conflicting_keys": ["mock_snapshot_path", "runtime_mode"]},
            )

        # 4. 6 级 runtime_mode 判定顺序
        env_bridge_mode_raw = _get_non_empty_env(env_map, "CIV5_BRIDGE_MODE")
        env_live_db_raw = _get_non_empty_env(env_map, "CIV5_LIVE_DB")
        env_mock_snapshot_raw = _get_non_empty_env(env_map, "CIV5_MOCK_SNAPSHOT")

        if cli_live_db is not None:
            resolved_mode: str = "LIVE"
        elif cli_mock_snapshot is not None:
            resolved_mode = "MOCK"
        elif cli_runtime_mode is not None:
            resolved_mode = cli_runtime_mode
        elif env_bridge_mode_raw is not None:
            resolved_mode = _normalize_enum_str(
                env_bridge_mode_raw,
                field_name="runtime_mode",
                source="ENV:CIV5_BRIDGE_MODE",
                allowed=_RUNTIME_MODES,
                upper=True,
            )
        elif env_live_db_raw is not None and env_mock_snapshot_raw is None:
            resolved_mode = "LIVE"
        else:
            resolved_mode = "MOCK"

        # 5. 按 CLI > Env > Default 解析其余全部 14 项字段
        resolved: dict[str, Any] = {"runtime_mode": resolved_mode}

        # snapshots_dir 优先解析，供默认 mock_snapshot_path 推导使用
        snapshots_dir = cls._resolve_path_field(
            cli_canonical,
            env_map,
            field_name="snapshots_dir",
            env_name="CIV5_SNAPSHOTS_DIR",
            default_factory=resolve_default_snapshots_dir,
        )
        resolved["snapshots_dir"] = snapshots_dir

        if cli_live_db is not None:
            resolved["live_db_path"] = cli_live_db
        elif env_live_db_raw is not None:
            resolved["live_db_path"] = _parse_path(
                env_live_db_raw, field_name="live_db_path", source="ENV:CIV5_LIVE_DB"
            )
        else:
            resolved["live_db_path"] = resolve_default_live_db_path()

        if cli_mock_snapshot is not None:
            resolved["mock_snapshot_path"] = cli_mock_snapshot
        elif env_mock_snapshot_raw is not None:
            resolved["mock_snapshot_path"] = _parse_path(
                env_mock_snapshot_raw, field_name="mock_snapshot_path", source="ENV:CIV5_MOCK_SNAPSHOT"
            )
        else:
            resolved["mock_snapshot_path"] = resolve_default_mock_snapshot_path(snapshots_dir)

        resolved["read_only"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="read_only",
            env_name="CIV5_READ_ONLY",
            default=False,
            parser=_parse_bool,
        )
        resolved["confirm_token_ttl_sec"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="confirm_token_ttl_sec",
            env_name="CIV5_CONFIRM_TTL_SEC",
            default=60.0,
            parser=_parse_float,
        )
        resolved["rpc_timeout_sec"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="rpc_timeout_sec",
            env_name="CIV5_RPC_TIMEOUT",
            default=12.0,
            parser=_parse_float,
        )
        resolved["rpc_poll_interval_sec"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="rpc_poll_interval_sec",
            env_name="CIV5_RPC_POLL_INTERVAL",
            default=0.025,
            parser=_parse_float,
        )
        resolved["chunk_size_bytes"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="chunk_size_bytes",
            env_name="CIV5_CHUNK_SIZE_BYTES",
            default=3000,
            parser=_parse_int,
        )
        resolved["sqlite_busy_retries"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="sqlite_busy_retries",
            env_name="CIV5_SQLITE_BUSY_RETRIES",
            default=20,
            parser=_parse_int,
        )
        resolved["end_turn_skip_retry_delay_sec"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="end_turn_skip_retry_delay_sec",
            env_name="CIV5_END_TURN_RETRY_DELAY",
            default=0.20,
            parser=_parse_float,
        )
        resolved["transport"] = cls._resolve_enum_field(
            cli_canonical,
            env_map,
            field_name="transport",
            env_name="CIV5_MCP_TRANSPORT",
            default="stdio",
            allowed=_TRANSPORTS,
            upper=False,
        )
        resolved["host"] = cls._resolve_host(cli_canonical, env_map)
        resolved["port"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="port",
            env_name="CIV5_MCP_PORT",
            default=8765,
            parser=_parse_int,
        )
        resolved["log_level"] = cls._resolve_enum_field(
            cli_canonical,
            env_map,
            field_name="log_level",
            env_name="CIV5_LOG_LEVEL",
            default="WARNING",
            allowed=_LOG_LEVELS,
            upper=True,
        )
        resolved["oracle_audit_log_path"] = cls._resolve_path_field(
            cli_canonical,
            env_map,
            field_name="oracle_audit_log_path",
            env_name="CIV5_MCP_ORACLE_AUDIT_LOG_PATH",
            default_factory=resolve_default_oracle_audit_log_path,
        )
        resolved["diplo_prompt_poll_interval_sec"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="diplo_prompt_poll_interval_sec",
            env_name="CIV5_MCP_DIPLO_PROMPT_POLL_INTERVAL_SEC",
            default=0.5,
            parser=_parse_float,
        )
        resolved["explored_map_max_page_size"] = cls._resolve_typed_field(
            cli_canonical,
            env_map,
            field_name="explored_map_max_page_size",
            env_name="CIV5_MCP_EXPLORED_MAP_MAX_PAGE_SIZE",
            default=400,
            parser=_parse_int,
        )

        try:
            return cls(**resolved)
        except ValidationError as exc:
            raise ConfigValidationError(
                f"配置校验失败：{exc}",
                details={"validation_errors": exc.errors(include_url=False)},
            ) from exc

    @classmethod
    def _extract_cli_canonical(cls, cli_overrides: Mapping[str, Any] | None) -> dict[str, Any]:
        """校验并规范化 CLI 覆盖字典，严格拦截未知键与别名/规范名同时传入冲突。"""
        if not cli_overrides:
            return {}

        unknown_keys = sorted(key for key in cli_overrides if key not in _CLI_ALIAS_TO_CANONICAL)
        if unknown_keys:
            raise ConfigValidationError(
                f"CLI 覆盖包含未知配置键：{unknown_keys}",
                details={"unknown_keys": unknown_keys},
            )

        canonical_values: dict[str, Any] = {}
        seen_source_keys: dict[str, str] = {}
        for raw_key, raw_val in cli_overrides.items():
            if raw_val is None:
                continue
            canonical_key = _CLI_ALIAS_TO_CANONICAL[raw_key]
            if canonical_key in seen_source_keys:
                raise ConfigValidationError(
                    f"CLI 参数冲突：同一配置项同时传入 {seen_source_keys[canonical_key]} 与 {raw_key}",
                    details={
                        "field": canonical_key,
                        "conflicting_keys": sorted(
                            _CANONICAL_TO_ALIASES.get(canonical_key, (seen_source_keys[canonical_key], raw_key))
                        ),
                    },
                )
            seen_source_keys[canonical_key] = raw_key
            canonical_values[canonical_key] = raw_val
        return canonical_values

    @staticmethod
    def _resolve_path_field(
        cli_canonical: Mapping[str, Any],
        env_map: Mapping[str, str],
        *,
        field_name: str,
        env_name: str,
        default_factory: Any,
    ) -> Path:
        if field_name in cli_canonical:
            return _parse_path(cli_canonical[field_name], field_name=field_name, source="CLI")
        env_raw = _get_non_empty_env(env_map, env_name)
        if env_raw is not None:
            return _parse_path(env_raw, field_name=field_name, source=f"ENV:{env_name}")
        return default_factory()

    @staticmethod
    def _resolve_typed_field(
        cli_canonical: Mapping[str, Any],
        env_map: Mapping[str, str],
        *,
        field_name: str,
        env_name: str,
        default: Any,
        parser: Any,
    ) -> Any:
        if field_name in cli_canonical:
            return parser(cli_canonical[field_name], field_name=field_name, source="CLI")
        env_raw = _get_non_empty_env(env_map, env_name)
        if env_raw is not None:
            return parser(env_raw, field_name=field_name, source=f"ENV:{env_name}")
        return default

    @staticmethod
    def _resolve_enum_field(
        cli_canonical: Mapping[str, Any],
        env_map: Mapping[str, str],
        *,
        field_name: str,
        env_name: str,
        default: str,
        allowed: tuple[str, ...],
        upper: bool,
    ) -> str:
        if field_name in cli_canonical:
            return _normalize_enum_str(
                cli_canonical[field_name],
                field_name=field_name,
                source="CLI",
                allowed=allowed,
                upper=upper,
            )
        env_raw = _get_non_empty_env(env_map, env_name)
        if env_raw is not None:
            return _normalize_enum_str(
                env_raw,
                field_name=field_name,
                source=f"ENV:{env_name}",
                allowed=allowed,
                upper=upper,
            )
        return default

    @staticmethod
    def _resolve_host(cli_canonical: Mapping[str, Any], env_map: Mapping[str, str]) -> str:
        if "host" in cli_canonical:
            raw = cli_canonical["host"]
            if not isinstance(raw, str) or not raw.strip():
                raise ConfigValidationError(
                    f"配置项 host 必须为非空字符串：{raw!r}",
                    details={"field": "host", "source": "CLI", "value": repr(raw)},
                )
            return raw.strip()
        env_raw = _get_non_empty_env(env_map, "CIV5_MCP_HOST")
        if env_raw is not None:
            return env_raw.strip()
        return "127.0.0.1"


__all__: list[str] = [
    "McpServerConfig",
    "resolve_default_live_db_path",
    "resolve_default_mock_snapshot_path",
    "resolve_default_oracle_audit_log_path",
    "resolve_default_snapshots_dir",
    "resolve_repo_root",
]
