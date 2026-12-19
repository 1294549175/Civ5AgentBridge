"""M2S1B（配置层、异常基座与默认离线快照）自动化测试套件。

模块职责：
    - WP1：校验统一分层异常基座（`Civ5McpError` 与 6 个子类）、DTO 转换方法、
      `mcp_server/__init__.py` 轻量导出与零运行时泄露，以及 `B-01` 静态 AST 审计；
    - WP2/WP3（后续扩充）：校验 `McpServerConfig` 优先级/互斥拦截/路径推导/钳制与越界报错，
      以及默认离线快照 `default_turn45_ambush.json` 强校验与迷雾合规。

依赖边界与关联红线：
    - 严格遵守 `M2-R01`（`errors.py` 仅依赖标准库与 `schemas`，`config.py` 仅依赖标准库、`pydantic`、`schemas` 与 `.errors`）；
    - 严格遵守 `M2-R06`（`mcp_server/{__init__,config,errors}.py` 零 `print()`、零 `sys.stdout` 访问）。
"""

from __future__ import annotations

import ast
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

import civ5_agent_console
import civ5_agent_console.mcp_server as mcp_server_pkg
from civ5_agent_console.mcp_server import (
    BridgeConnectionError,
    BridgeTimeoutError,
    Civ5McpError,
    ConfigValidationError,
    LuaRpcError,
    McpServerConfig,
    ReadOnlyViolationError,
    SnapshotError,
    resolve_default_live_db_path,
    resolve_default_mock_snapshot_path,
    resolve_default_snapshots_dir,
    resolve_repo_root,
)
from civ5_agent_console.mcp_server import config as mcp_config_mod
from civ5_agent_console.mcp_server import errors as mcp_errors_mod
from civ5_agent_console.schemas import (
    EarnedPromotionDTO,
    ReadOnlyBlockedDTO,
    SnapshotV2Document,
    ToolErrorDTO,
    UnlockableBranchDTO,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
MCP_SERVER_DIR = SRC_ROOT / "mcp_server"
TOP_INIT_FILE = SRC_ROOT / "__init__.py"

FORBIDDEN_IMPORT_ROOTS = frozenset({"mcp", "sqlite3", "asyncio", "httpx", "anyio"})
FORBIDDEN_MCP_SUBMODULES = frozenset(
    {
        "sqlite_ipc",
        "snapshot_store",
        "mock_sandbox",
        "normalizer",
        "safety_guard",
        "runtime",
        "server",
        "cli",
        "__main__",
    }
)


def _is_forbidden_mcp_target(module_name: str) -> bool:
    """判断模块路径是否指向未实现的 `mcp_server` 后续子模块。"""
    parts = [part for part in module_name.split(".") if part]
    if not parts:
        return False
    if parts[0] == "civ5_agent_console" and len(parts) >= 3 and parts[1] == "mcp_server":
        return parts[2] in FORBIDDEN_MCP_SUBMODULES
    return parts[0] in FORBIDDEN_MCP_SUBMODULES


def _is_allowed_mcp_server_import(
    filename: str,
    module_name: str,
    *,
    is_relative: bool = False,
) -> bool:
    """校验 `mcp_server/{__init__,errors,config}.py` 的导入白名单。"""
    if is_relative:
        if filename == "__init__.py":
            return module_name in {"errors", "config"}
        if filename == "config.py":
            return module_name == "errors"
        return False

    root = module_name.split(".")[0]
    if root in FORBIDDEN_IMPORT_ROOTS or _is_forbidden_mcp_target(module_name):
        return False

    is_schemas = module_name == "civ5_agent_console.schemas" or module_name.startswith(
        "civ5_agent_console.schemas."
    )
    is_stdlib = root in sys.stdlib_module_names

    if filename == "errors.py":
        return is_stdlib or is_schemas
    if filename == "__init__.py":
        return is_stdlib or module_name in {
            "civ5_agent_console.mcp_server.errors",
            "civ5_agent_console.mcp_server.config",
        }
    if filename == "config.py":
        return (
            is_stdlib
            or root == "pydantic"
            or is_schemas
            or module_name == "civ5_agent_console.mcp_server.errors"
        )
    return False


def test_civ5_mcp_error_base_behavior_and_details_isolation() -> None:
    """验证 `Civ5McpError` 基类属性、字符串格式、空白 code 防御与 details 浅拷贝隔离。"""
    source_details = {"turn": 45, "unit_id": 101}
    err = Civ5McpError("  CUSTOM_CODE  ", "测试错误消息", details=source_details)

    assert err.code == "CUSTOM_CODE"
    assert err.message == "测试错误消息"
    assert str(err) == "[CUSTOM_CODE] 测试错误消息"
    assert err.details == {"turn": 45, "unit_id": 101}
    assert err.details is not source_details

    # 外部修改入参或实例修改 details 互不影响
    source_details["turn"] = 99
    assert err.details["turn"] == 45
    err.details["extra"] = True
    assert "extra" not in source_details

    # 未传 details 时默认为独立空字典
    err_default = Civ5McpError("PLAIN_ERR", "无附加详情")
    assert err_default.details == {}

    # 空串或纯空白 code 抛出 ValueError
    with pytest.raises(ValueError, match="不能为空"):
        Civ5McpError("", "空错误码")
    with pytest.raises(ValueError, match="不能为空"):
        Civ5McpError("   \t\n ", "空白错误码")


def test_to_tool_error_dto_conversion_and_isolation() -> None:
    """验证 `to_tool_error_dto` 输出合法 `ToolErrorDTO` 且内部 `details` 隔离。"""
    err = Civ5McpError("SAMPLE_ERR", "工具执行失败", details={"req_id": 7})

    dto_no_tool = err.to_tool_error_dto()
    assert isinstance(dto_no_tool, ToolErrorDTO)
    assert dto_no_tool.ok is False
    assert dto_no_tool.code == "SAMPLE_ERR"
    assert dto_no_tool.message == "工具执行失败"
    assert dto_no_tool.tool_name is None
    assert dto_no_tool.details == {"req_id": 7}

    dto_no_tool.details["mutated"] = True
    assert "mutated" not in err.details

    dto_with_tool = err.to_tool_error_dto(tool_name="execute_unit_action")
    assert dto_with_tool.tool_name == "execute_unit_action"
    assert dto_with_tool.ok is False


@pytest.mark.parametrize(
    ("exc_cls", "expected_code"),
    [
        (ConfigValidationError, "CONFIG_INVALID"),
        (BridgeConnectionError, "BRIDGE_UNAVAILABLE"),
        (BridgeTimeoutError, "RPC_TIMEOUT"),
        (LuaRpcError, "LUA_RPC_ERROR"),
        (ReadOnlyViolationError, "READ_ONLY_MODE"),
        (SnapshotError, "SNAPSHOT_INVALID"),
    ],
)
def test_all_error_subclasses_defaults_and_overrides(
    exc_cls: type[Civ5McpError],
    expected_code: str,
) -> None:
    """验证全部 6 个异常子类的继承关系、默认错误码、关键字覆盖与参数校验。"""
    assert issubclass(exc_cls, Civ5McpError)
    assert getattr(exc_cls, "DEFAULT_CODE") == expected_code

    err = exc_cls("默认错误描述")
    assert err.code == expected_code
    assert err.message == "默认错误描述"
    assert str(err) == f"[{expected_code}] 默认错误描述"

    dto = err.to_tool_error_dto(tool_name="ping_bridge")
    assert isinstance(dto, ToolErrorDTO)
    assert dto.code == expected_code
    assert dto.message == "默认错误描述"
    assert dto.tool_name == "ping_bridge"

    custom = exc_cls("细分错误", code="SUB_CODE", details={"k": "v"})
    assert custom.code == "SUB_CODE"
    assert custom.details == {"k": "v"}

    # 统一要求显式传入 message，缺省时抛 TypeError
    with pytest.raises(TypeError):
        exc_cls()  # type: ignore[call-arg]

    # 传入空 code 时触发基类 ValueError 防御
    with pytest.raises(ValueError, match="不能为空"):
        exc_cls("合法消息", code="  ")


def test_lua_rpc_error_keyword_code_override() -> None:
    """验证 `LuaRpcError` 支持按关键字 `code=` 透传模块 1 细分错误码。"""
    err = LuaRpcError(
        "AI 回合锁定，禁止执行写指令",
        code="AI_TURN_LOCKED",
        details={"method": "execute_unit_action", "req_id": 12},
    )
    assert err.code == "AI_TURN_LOCKED"
    assert err.message == "AI 回合锁定，禁止执行写指令"
    assert err.details == {"method": "execute_unit_action", "req_id": 12}

    dto = err.to_tool_error_dto(tool_name="execute_unit_action")
    assert dto.code == "AI_TURN_LOCKED"
    assert dto.details["req_id"] == 12


def test_read_only_violation_error_to_read_only_blocked_dto() -> None:
    """验证 `ReadOnlyViolationError` 可同时转换为 `ReadOnlyBlockedDTO` 与 `ToolErrorDTO`。"""
    err = ReadOnlyViolationError("当前处于 --read-only 模式，禁止执行写操作")

    blocked = err.to_read_only_blocked_dto(tool_name="end_turn")
    assert isinstance(blocked, ReadOnlyBlockedDTO)
    assert blocked.executed is False
    assert blocked.blocked_by == "READ_ONLY_MODE"
    assert blocked.tool_name == "end_turn"
    assert blocked.error_reason == err.message

    tool_err = err.to_tool_error_dto(tool_name="end_turn")
    assert isinstance(tool_err, ToolErrorDTO)
    assert tool_err.code == "READ_ONLY_MODE"
    assert tool_err.tool_name == "end_turn"


def test_mcp_server_init_exports_and_top_level_isolation() -> None:
    """验证 `mcp_server/__init__.py` 轻量重导出完整且不污染顶层包 `civ5_agent_console`。"""
    expected_error_exports = {
        "BridgeConnectionError",
        "BridgeTimeoutError",
        "Civ5McpError",
        "ConfigValidationError",
        "LuaRpcError",
        "ReadOnlyViolationError",
        "SnapshotError",
    }
    expected_config_exports = {
        "McpServerConfig",
        "resolve_default_live_db_path",
        "resolve_default_mock_snapshot_path",
        "resolve_default_snapshots_dir",
        "resolve_repo_root",
    }
    expected_exports = expected_error_exports | expected_config_exports
    assert set(mcp_server_pkg.__all__) == expected_exports
    for name in expected_error_exports:
        assert getattr(mcp_server_pkg, name) is getattr(mcp_errors_mod, name)
    for name in expected_config_exports:
        assert getattr(mcp_server_pkg, name) is getattr(mcp_config_mod, name)

    # 顶层包 __all__ 不得暴露 mcp_server，且在全新进程中仅导入顶层包不会触发 mcp_server 加载；
    # 显式隔离 PYTHONPATH / safe-path(-P) 并以 sys.exit 替代裸 assert，确保 PYTHONOPTIMIZE=1 下仍严格生效
    assert civ5_agent_console.__all__ == ["__version__"]
    probe_env = os.environ.copy()
    probe_env["PYTHONPATH"] = str((PROJECT_ROOT / "src").resolve())
    expected_top_init = str(TOP_INIT_FILE.resolve())
    top_probe_code = (
        "import sys; "
        "from pathlib import Path; "
        "import civ5_agent_console; "
        f"expected = Path({expected_top_init!r}).resolve(); "
        "actual = Path(getattr(civ5_agent_console, '__file__', '') or '').resolve(); "
        "actual == expected or sys.exit(f'顶层包导入来源不匹配: actual={actual}, expected={expected}'); "
        "civ5_agent_console.__all__ == ['__version__'] or sys.exit(f'__all__ 异常: {civ5_agent_console.__all__!r}'); "
        "not hasattr(civ5_agent_console, 'mcp_server') or sys.exit('顶层包意外暴露 mcp_server 属性'); "
        "'civ5_agent_console.mcp_server' not in sys.modules or sys.exit('隐式加载了 civ5_agent_console.mcp_server')"
    )
    probe = subprocess.run(
        [sys.executable, "-P", "-c", top_probe_code],
        cwd=str(PROJECT_ROOT),
        env=probe_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        pytest.fail(f"顶层包隔离检查失败: {probe.stderr or probe.stdout}")

    # 在独立干净子进程中验证仅导入 mcp_server 时不会隐式加载重型子模块，避免同进程其他测试 collection 污染 sys.modules
    forbidden_list = sorted(FORBIDDEN_MCP_SUBMODULES)
    expected_mcp_init = str((MCP_SERVER_DIR / "__init__.py").resolve())
    submod_probe_code = (
        "import sys; "
        "from pathlib import Path; "
        "import civ5_agent_console.mcp_server as mcp_pkg; "
        f"expected = Path({expected_mcp_init!r}).resolve(); "
        "actual = Path(getattr(mcp_pkg, '__file__', '') or '').resolve(); "
        "actual == expected or sys.exit(f'mcp_server 导入来源不匹配: actual={actual}, expected={expected}'); "
        f"forbidden = {forbidden_list!r}; "
        "leaked = [s for s in forbidden if f'civ5_agent_console.mcp_server.{s}' in sys.modules]; "
        "not leaked or sys.exit(f'隐式加载了禁止子模块: {leaked}')"
    )
    submod_probe = subprocess.run(
        [sys.executable, "-P", "-c", submod_probe_code],
        cwd=str(PROJECT_ROOT),
        env=probe_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if submod_probe.returncode != 0:
        pytest.fail(
            f"mcp_server 子模块懒加载隔离检查失败: {submod_probe.stderr or submod_probe.stdout}"
        )


def test_ast_no_print_no_stdout_and_strict_import_boundary() -> None:
    """B-01 静态 AST 审计：零 `print()`、零 `sys.stdout` 访问、零非法依赖。"""
    py_files = [MCP_SERVER_DIR / name for name in ("__init__.py", "errors.py", "config.py")]
    missing = [str(path) for path in py_files if not path.is_file()]
    assert not missing, f"缺少 M2S1B 源文件：{missing}"

    violations: list[str] = []
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                violations.append(f"{py_file.name}:{node.lineno} 禁止调用 print()")
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "sys"
                and node.attr == "stdout"
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止访问 sys.stdout")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if not _is_allowed_mcp_server_import(py_file.name, alias.name):
                        violations.append(f"{py_file.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                if node.level > 0:
                    if node.level != 1 or not _is_allowed_mcp_server_import(
                        py_file.name, mod_name, is_relative=True
                    ):
                        violations.append(
                            f"{py_file.name}:{node.lineno} 禁止相对导入 level={node.level} module={mod_name!r}"
                        )
                elif not _is_allowed_mcp_server_import(py_file.name, mod_name):
                    violations.append(f"{py_file.name}:{node.lineno} 禁止从 {mod_name} 导入")

    top_tree = ast.parse(TOP_INIT_FILE.read_text(encoding="utf-8"), filename=str(TOP_INIT_FILE))
    for node in ast.walk(top_tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止调用 print()")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if "mcp_server" in alias.name or alias.name.split(".")[0] in FORBIDDEN_IMPORT_ROOTS:
                    violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            mod_name = node.module or ""
            if "mcp_server" in mod_name or mod_name.split(".")[0] in FORBIDDEN_IMPORT_ROOTS:
                violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止从 {mod_name} 导入")

    assert not violations, f"发现静态 AST 违规项：{violations}"

    # 确认 importlib 可干净导入当前已实现的模块
    importlib.import_module("civ5_agent_console.mcp_server.errors")
    importlib.import_module("civ5_agent_console.mcp_server.config")


# ==============================================================================
# WP2：集中配置层 `McpServerConfig` 与动态路径推导全量单测（B-03 / B-04 / B-05）
# ==============================================================================


def test_config_defaults_immutability_and_extra_forbid() -> None:
    """验证默认 15 项字段值、`frozen=True` 不可变性及 `extra='forbid'` 校验。"""
    cfg = McpServerConfig.from_env_and_args(env={})

    assert cfg.runtime_mode == "MOCK"
    assert cfg.live_db_path == resolve_default_live_db_path()
    assert cfg.snapshots_dir == resolve_default_snapshots_dir()
    assert cfg.mock_snapshot_path == resolve_default_mock_snapshot_path(cfg.snapshots_dir)
    assert cfg.read_only is False
    assert cfg.confirm_token_ttl_sec == 60.0
    assert cfg.rpc_timeout_sec == 12.0
    assert cfg.rpc_poll_interval_sec == 0.025
    assert cfg.chunk_size_bytes == 3000
    assert cfg.sqlite_busy_retries == 20
    assert cfg.end_turn_skip_retry_delay_sec == 0.20
    assert cfg.transport == "stdio"
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 8765
    assert cfg.log_level == "WARNING"

    with pytest.raises(ValidationError):
        cfg.port = 9999  # type: ignore[misc]

    with pytest.raises(ValidationError):
        McpServerConfig(unknown_field="x")  # type: ignore[call-arg]


def test_dynamic_path_resolution_and_non_standard_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """B-04：验证仓库根定位、标准目录动态推导与非标准目录回退至 Path.home()。"""
    repo_root = resolve_repo_root()
    assert repo_root == PROJECT_ROOT

    live_db = resolve_default_live_db_path()
    assert live_db.name == "Civ5AgentBridge-1.db"
    assert live_db.parent.name == "ModUserData"
    assert "Admin" not in str(live_db)

    snapshots_dir = resolve_default_snapshots_dir()
    assert snapshots_dir == PROJECT_ROOT / "data" / "snapshots"
    assert resolve_default_mock_snapshot_path() == snapshots_dir / "default_turn45_ambush.json"
    assert resolve_default_mock_snapshot_path(tmp_path) == tmp_path / "default_turn45_ambush.json"

    # 模拟仓库位于非标准目录时，安全回退至 Path.home() / Documents / My Games / Sid Meier's Civilization 5
    fake_repo = tmp_path / "workspace" / "Civ5AgentBridge"
    fake_repo.mkdir(parents=True)
    fake_home = tmp_path / "mock_home"
    monkeypatch.setattr(mcp_config_mod, "resolve_repo_root", lambda: fake_repo)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    fallback_db = resolve_default_live_db_path()
    expected_fallback = (
        fake_home
        / "Documents"
        / "My Games"
        / "Sid Meier's Civilization 5"
        / "ModUserData"
        / "Civ5AgentBridge-1.db"
    )
    assert fallback_db == expected_fallback


def test_cli_over_env_over_default_all_15_fields(tmp_path: Path) -> None:
    """B-03：验证全量 15 个配置项严格遵守 `CLI > Env > Default` 优先级及环境变量空串忽略。"""
    env_all = {
        "CIV5_BRIDGE_MODE": "live",
        "CIV5_LIVE_DB": str(tmp_path / "env.db"),
        "CIV5_MOCK_SNAPSHOT": str(tmp_path / "env_snap.json"),
        "CIV5_SNAPSHOTS_DIR": str(tmp_path / "env_snaps"),
        "CIV5_READ_ONLY": "yes",
        "CIV5_CONFIRM_TTL_SEC": "120",
        "CIV5_RPC_TIMEOUT": "25.5",
        "CIV5_RPC_POLL_INTERVAL": "0.1",
        "CIV5_CHUNK_SIZE_BYTES": "4096",
        "CIV5_SQLITE_BUSY_RETRIES": "35",
        "CIV5_END_TURN_RETRY_DELAY": "0.5",
        "CIV5_MCP_TRANSPORT": "STREAMABLE-HTTP",
        "CIV5_MCP_HOST": "0.0.0.0",
        "CIV5_MCP_PORT": "9001",
        "CIV5_LOG_LEVEL": "info",
    }

    cfg_env = McpServerConfig.from_env_and_args(env=env_all)
    assert cfg_env.runtime_mode == "LIVE"
    assert cfg_env.live_db_path == tmp_path / "env.db"
    assert cfg_env.mock_snapshot_path == tmp_path / "env_snap.json"
    assert cfg_env.snapshots_dir == tmp_path / "env_snaps"
    assert cfg_env.read_only is True
    assert cfg_env.confirm_token_ttl_sec == 120.0
    assert cfg_env.rpc_timeout_sec == 25.5
    assert cfg_env.rpc_poll_interval_sec == 0.1
    assert cfg_env.chunk_size_bytes == 4096
    assert cfg_env.sqlite_busy_retries == 35
    assert cfg_env.end_turn_skip_retry_delay_sec == 0.5
    assert cfg_env.transport == "streamable-http"
    assert cfg_env.host == "0.0.0.0"
    assert cfg_env.port == 9001
    assert cfg_env.log_level == "INFO"

    # CLI 覆盖（含 5 项别名与 None 值忽略）：以 mock_snapshot 为例验证 CLI 覆盖 Env
    cli_overrides = {
        "mock_snapshot": str(tmp_path / "cli_snap.json"),
        "snapshots_dir": str(tmp_path / "cli_snaps"),
        "read_only": False,
        "confirm_ttl": 90.0,
        "rpc_timeout": 30.0,
        "rpc_poll_interval": 0.05,
        "chunk_size_bytes": 2048,
        "sqlite_busy_retries": 10,
        "end_turn_skip_retry_delay_sec": 0.35,
        "transport": "STDIO",
        "host": "localhost",
        "port": 7777,
        "log_level": "debug",
        "live_db": None,  # None 视作未传入，不触发互斥冲突
    }
    cfg_cli = McpServerConfig.from_env_and_args(cli_overrides=cli_overrides, env=env_all)
    assert cfg_cli.runtime_mode == "MOCK"
    assert cfg_cli.mock_snapshot_path == tmp_path / "cli_snap.json"
    assert cfg_cli.snapshots_dir == tmp_path / "cli_snaps"
    assert cfg_cli.live_db_path == tmp_path / "env.db"
    assert cfg_cli.read_only is False
    assert cfg_cli.confirm_token_ttl_sec == 90.0
    assert cfg_cli.rpc_timeout_sec == 30.0
    assert cfg_cli.rpc_poll_interval_sec == 0.05
    assert cfg_cli.chunk_size_bytes == 2048
    assert cfg_cli.sqlite_busy_retries == 10
    assert cfg_cli.end_turn_skip_retry_delay_sec == 0.35
    assert cfg_cli.transport == "stdio"
    assert cfg_cli.host == "localhost"
    assert cfg_cli.port == 7777
    assert cfg_cli.log_level == "DEBUG"

    # CLI 规范名 live_db_path 覆盖 Env
    cfg_live_cli = McpServerConfig.from_env_and_args(
        cli_overrides={"live_db_path": str(tmp_path / "cli.db")},
        env={"CIV5_BRIDGE_MODE": "MOCK"},
    )
    assert cfg_live_cli.runtime_mode == "LIVE"
    assert cfg_live_cli.live_db_path == tmp_path / "cli.db"

    # 纯空白或空串环境变量视作未设置，安全回退 Default
    cfg_blank_env = McpServerConfig.from_env_and_args(
        env={
            "CIV5_BRIDGE_MODE": "   ",
            "CIV5_LIVE_DB": "",
            "CIV5_READ_ONLY": " ",
            "CIV5_MCP_PORT": "",
        }
    )
    assert cfg_blank_env.runtime_mode == "MOCK"
    assert cfg_blank_env.read_only is False
    assert cfg_blank_env.port == 8765


def test_relative_mock_snapshot_preserved_and_snapshots_dir_derivation(tmp_path: Path) -> None:
    """验证显式相对路径原样保留为 Path，未指定时基于 `snapshots_dir` 推导默认快照路径。"""
    cfg_rel_cli = McpServerConfig.from_env_and_args(
        cli_overrides={"mock_snapshot": "sub/turn45.json", "snapshots_dir": str(tmp_path / "snaps")},
        env={},
    )
    assert cfg_rel_cli.mock_snapshot_path == Path("sub/turn45.json")
    assert not cfg_rel_cli.mock_snapshot_path.is_absolute()

    cfg_rel_env = McpServerConfig.from_env_and_args(
        env={"CIV5_MOCK_SNAPSHOT": "custom.json", "CIV5_SNAPSHOTS_DIR": str(tmp_path / "snaps")},
    )
    assert cfg_rel_env.mock_snapshot_path == Path("custom.json")

    custom_dir = tmp_path / "custom_snaps"
    cfg_derived_factory = McpServerConfig.from_env_and_args(
        cli_overrides={"snapshots_dir": custom_dir},
        env={},
    )
    assert cfg_derived_factory.mock_snapshot_path == custom_dir / "default_turn45_ambush.json"

    cfg_derived_direct = McpServerConfig(snapshots_dir=custom_dir)
    assert cfg_derived_direct.mock_snapshot_path == custom_dir / "default_turn45_ambush.json"


def test_runtime_mode_6_level_precedence_and_mutex_conflicts(tmp_path: Path) -> None:
    """B-03：验证 6 级 `runtime_mode` 判定顺序及全部互斥/冲突拦截规则。"""
    db_file = str(tmp_path / "bridge.db")
    snap_file = str(tmp_path / "snap.json")

    # 1. CLI live_db > Env CIV5_BRIDGE_MODE=MOCK
    assert (
        McpServerConfig.from_env_and_args(
            cli_overrides={"live_db": db_file},
            env={"CIV5_BRIDGE_MODE": "MOCK"},
        ).runtime_mode
        == "LIVE"
    )
    # 2. CLI mock_snapshot > Env CIV5_BRIDGE_MODE=LIVE
    assert (
        McpServerConfig.from_env_and_args(
            cli_overrides={"mock_snapshot": snap_file},
            env={"CIV5_BRIDGE_MODE": "LIVE"},
        ).runtime_mode
        == "MOCK"
    )
    # 3. CLI runtime_mode > Env CIV5_BRIDGE_MODE
    assert (
        McpServerConfig.from_env_and_args(
            cli_overrides={"runtime_mode": "live"},
            env={"CIV5_BRIDGE_MODE": "MOCK"},
        ).runtime_mode
        == "LIVE"
    )
    # 4. Env CIV5_BRIDGE_MODE > Env CIV5_LIVE_DB
    assert (
        McpServerConfig.from_env_and_args(
            env={"CIV5_BRIDGE_MODE": "mock", "CIV5_LIVE_DB": db_file},
        ).runtime_mode
        == "MOCK"
    )
    # 5. 仅 Env CIV5_LIVE_DB（无 CIV5_MOCK_SNAPSHOT）-> LIVE；同时存在 CIV5_MOCK_SNAPSHOT -> MOCK
    assert McpServerConfig.from_env_and_args(env={"CIV5_LIVE_DB": db_file}).runtime_mode == "LIVE"
    assert (
        McpServerConfig.from_env_and_args(
            env={"CIV5_LIVE_DB": db_file, "CIV5_MOCK_SNAPSHOT": snap_file},
        ).runtime_mode
        == "MOCK"
    )
    # 6. 均未设置 -> 默认 MOCK
    assert McpServerConfig.from_env_and_args(env={}).runtime_mode == "MOCK"

    # 互斥冲突 1：同时传 mock_snapshot 与 live_db
    with pytest.raises(ConfigValidationError) as exc_mutex:
        McpServerConfig.from_env_and_args(
            cli_overrides={"mock_snapshot": snap_file, "live_db": db_file},
            env={},
        )
    assert exc_mutex.value.code == "CONFIG_INVALID"

    # 互斥冲突 2：live_db + runtime_mode='MOCK'
    with pytest.raises(ConfigValidationError):
        McpServerConfig.from_env_and_args(
            cli_overrides={"live_db_path": db_file, "runtime_mode": "MOCK"},
            env={},
        )

    # 互斥冲突 3：mock_snapshot + runtime_mode='LIVE'
    with pytest.raises(ConfigValidationError):
        McpServerConfig.from_env_and_args(
            cli_overrides={"mock_snapshot_path": snap_file, "runtime_mode": "LIVE"},
            env={},
        )


def test_cli_unknown_keys_duplicate_aliases_and_blank_paths_rejected() -> None:
    """验证 CLI 未知键、别名与规范名同时非空传入、纯空白路径一律抛 `ConfigValidationError`。"""
    with pytest.raises(ConfigValidationError) as exc_unknown:
        McpServerConfig.from_env_and_args(cli_overrides={"typo_port": 8080}, env={})
    assert "unknown_keys" in exc_unknown.value.details

    with pytest.raises(ConfigValidationError) as exc_dup:
        McpServerConfig.from_env_and_args(
            cli_overrides={"live_db": "a.db", "live_db_path": "b.db"},
            env={},
        )
    assert exc_dup.value.details["field"] == "live_db_path"

    with pytest.raises(ConfigValidationError):
        McpServerConfig.from_env_and_args(cli_overrides={"live_db": "   "}, env={})

    with pytest.raises(ConfigValidationError):
        McpServerConfig.from_env_and_args(cli_overrides={"mock_snapshot": ""}, env={})


def test_three_clamped_thresholds_and_invalid_numeric_rejection() -> None:
    """B-05：验证 3 项静默钳制阈值（含直接构造与工厂方法）及 NaN/Inf/布尔/非整数拒绝。"""
    # 低于下界 -> 钳制到最小值
    low = McpServerConfig.from_env_and_args(
        cli_overrides={
            "confirm_ttl": 0.5,
            "rpc_timeout": -3.0,
            "chunk_size_bytes": 2,
        },
        env={},
    )
    assert low.confirm_token_ttl_sec == 5.0
    assert low.rpc_timeout_sec == 1.0
    assert low.chunk_size_bytes == 4

    # 高于上界 -> 钳制到最大值（chunk_size_bytes 无上界）
    high = McpServerConfig.from_env_and_args(
        env={
            "CIV5_CONFIRM_TTL_SEC": "9999.0",
            "CIV5_RPC_TIMEOUT": "500",
            "CIV5_CHUNK_SIZE_BYTES": "65536",
        }
    )
    assert high.confirm_token_ttl_sec == 600.0
    assert high.rpc_timeout_sec == 120.0
    assert high.chunk_size_bytes == 65536

    # 直接构造 McpServerConfig(...) 同样执行 3 项静默钳制
    direct = McpServerConfig(
        confirm_token_ttl_sec=1.0,
        rpc_timeout_sec=999.0,
        chunk_size_bytes=1,
    )
    assert direct.confirm_token_ttl_sec == 5.0
    assert direct.rpc_timeout_sec == 120.0
    assert direct.chunk_size_bytes == 4

    # NaN / Inf / bool / 小数字符串均不可解析，必须抛出 ConfigValidationError
    for bad_ttl in ("nan", "inf", "-inf", "abc", True):
        with pytest.raises(ConfigValidationError):
            McpServerConfig.from_env_and_args(cli_overrides={"confirm_ttl": bad_ttl}, env={})

    for bad_chunk in (3000.5, "3000.5", False, "not_int"):
        with pytest.raises(ConfigValidationError):
            McpServerConfig.from_env_and_args(cli_overrides={"chunk_size_bytes": bad_chunk}, env={})


@pytest.mark.parametrize(
    ("cli_overrides", "env"),
    [
        ({"rpc_poll_interval_sec": 0.0009}, {}),
        ({"rpc_poll_interval_sec": 5.01}, {}),
        ({}, {"CIV5_RPC_POLL_INTERVAL": "nan"}),
        ({"sqlite_busy_retries": -1}, {}),
        ({"sqlite_busy_retries": 201}, {}),
        ({}, {"CIV5_SQLITE_BUSY_RETRIES": "12.5"}),
        ({"end_turn_skip_retry_delay_sec": -0.01}, {}),
        ({"end_turn_skip_retry_delay_sec": 10.1}, {}),
        ({"port": 0}, {}),
        ({"port": 65536}, {}),
        ({}, {"CIV5_MCP_PORT": "8765.0"}),
        ({"host": "   "}, {}),
        ({}, {"CIV5_BRIDGE_MODE": "SANDBOX"}),
        ({}, {"CIV5_MCP_TRANSPORT": "websocket"}),
        ({}, {"CIV5_LOG_LEVEL": "TRACE"}),
        ({}, {"CIV5_READ_ONLY": "maybe"}),
        ({"read_only": 1}, {}),
    ],
)
def test_strict_validation_rejects_out_of_range_and_illegal_values(
    cli_overrides: dict[str, object],
    env: dict[str, str],
) -> None:
    """B-05 / D-02：验证非钳制配置项越界、非法布尔、非法枚举一律抛 `ConfigValidationError`。"""
    with pytest.raises(ConfigValidationError) as exc_info:
        McpServerConfig.from_env_and_args(cli_overrides=cli_overrides, env=env)
    assert exc_info.value.code == "CONFIG_INVALID"


def test_direct_init_preserves_pydantic_validation_error_and_boundary_values() -> None:
    """验证合法边界极值可通过，且直接构造 `McpServerConfig(...)` 越界保留 Pydantic `ValidationError`。"""
    boundary = McpServerConfig(
        rpc_poll_interval_sec=0.001,
        sqlite_busy_retries=0,
        end_turn_skip_retry_delay_sec=0.0,
        port=1,
    )
    assert boundary.rpc_poll_interval_sec == 0.001
    assert boundary.sqlite_busy_retries == 0
    assert boundary.end_turn_skip_retry_delay_sec == 0.0
    assert boundary.port == 1

    boundary_max = McpServerConfig(
        rpc_poll_interval_sec=5.0,
        sqlite_busy_retries=200,
        end_turn_skip_retry_delay_sec=10.0,
        port=65535,
    )
    assert boundary_max.rpc_poll_interval_sec == 5.0
    assert boundary_max.sqlite_busy_retries == 200
    assert boundary_max.end_turn_skip_retry_delay_sec == 10.0
    assert boundary_max.port == 65535

    with pytest.raises(ValidationError):
        McpServerConfig(port=70000)

    with pytest.raises(ValidationError):
        McpServerConfig(rpc_poll_interval_sec=0.0)

    with pytest.raises(ValidationError):
        McpServerConfig(sqlite_busy_retries=-1)

    with pytest.raises(ValidationError):
        McpServerConfig(end_turn_skip_retry_delay_sec=11.0)


# ==============================================================================
# WP3：默认离线示例快照 `default_turn45_ambush.json` 与端到端校验（B-04 / B-06）
# ==============================================================================


def test_default_config_mock_snapshot_exists_and_roundtrips_v2() -> None:
    """B-04 / B-06：默认配置指向真实存在的 `default_turn45_ambush.json` 且往返无损。"""
    cfg = McpServerConfig.from_env_and_args(env={})
    expected_path = PROJECT_ROOT / "data" / "snapshots" / "default_turn45_ambush.json"

    assert cfg.mock_snapshot_path == expected_path
    assert cfg.mock_snapshot_path.is_file()

    raw_text = cfg.mock_snapshot_path.read_text(encoding="utf-8")
    doc = SnapshotV2Document.model_validate_json(raw_text)

    assert doc.schema_version == "civ5_snapshot_v2"
    assert doc.scenario_id == "DEFAULT_TURN45_NORTH_RIVER_AMBUSH"
    assert doc.recorded_from_mode == "MOCK"
    assert doc.recorded_at == "2026-11-29T00:00:00Z"
    assert doc.sight_radius == 2
    assert doc.unit_contexts == {}

    roundtrip = SnapshotV2Document.model_validate_json(doc.model_dump_json())
    assert roundtrip == doc


def test_default_snapshot_preserves_exp05_truth_and_zero_fog_leakage() -> None:
    """B-06 / M2-R02：完整保留 EXP-05 战场/地形/迷雾真值，且隐藏敌军零泄露。"""
    exp05_path = PROJECT_ROOT / "tests" / "exp05" / "snapshots" / "turn45_ambush_snapshot.json"
    exp05_raw = json.loads(exp05_path.read_text(encoding="utf-8"))

    default_path = McpServerConfig.from_env_and_args(env={}).mock_snapshot_path
    doc = SnapshotV2Document.model_validate_json(default_path.read_text(encoding="utf-8"))

    # prev_handoff 与 map_tiles 100% 继承 EXP-05
    assert doc.prev_handoff == exp05_raw["prev_handoff"]
    assert doc.map_tiles == exp05_raw["map_tiles"]

    unrevealed_coords = {
        (tile["x"], tile["y"])
        for tile in doc.map_tiles
        if tile.get("initially_revealed") is False
    }
    assert unrevealed_coords == {(17, 17), (17, 18), (17, 19), (18, 18)}

    # 己方单位与可见蛮族敌军完全保留 EXP-05
    assert [u.unit_id for u in doc.initial_overview.our_units] == [101, 102, 103]
    for unit_doc, unit_exp05 in zip(
        doc.initial_overview.our_units,
        exp05_raw["initial_overview"]["our_units"],
        strict=True,
    ):
        assert unit_doc.x == unit_exp05["x"]
        assert unit_doc.y == unit_exp05["y"]
        assert unit_doc.hp == unit_exp05["hp"]
        assert unit_doc.unit_type == unit_exp05["unit_type"]

    assert [e.enemy_id for e in doc.initial_overview.visible_enemies] == ["63:501"]
    assert doc.initial_overview.visible_enemies[0].hp == 35

    # hidden_fog_enemies 完整保留 3 支匈奴军团，且与 visible_enemies 零交集
    hidden_ids = {e.enemy_id for e in doc.hidden_fog_enemies}
    visible_ids = {e.enemy_id for e in doc.initial_overview.visible_enemies}
    assert hidden_ids == {"2:901", "2:902", "2:903"}
    assert hidden_ids.isdisjoint(visible_ids)

    # 所有隐藏敌军必须处于未探索地块上
    for hidden_enemy in doc.hidden_fog_enemies:
        assert (hidden_enemy.x, hidden_enemy.y) in unrevealed_coords


def test_default_snapshot_domestic_depth_int_keys_and_consistency() -> None:
    """B-06：验证整型字典键反序列化、内政 7 大深度段完整性与经济数值一致性。"""
    default_path = McpServerConfig.from_env_and_args(env={}).mock_snapshot_path
    doc = SnapshotV2Document.model_validate_json(default_path.read_text(encoding="utf-8"))

    # 1. 整型键反序列化核验
    assert all(isinstance(k, int) for k in doc.city_details)
    assert all(isinstance(k, int) for k in doc.unit_promotions)
    assert set(doc.city_details) == {1}
    assert set(doc.unit_promotions) == {101, 102, 103}

    # 2. 北京 CityDetailDTO 9 段与 overview 一致性
    beijing = doc.city_details[1]
    assert beijing.city.city_id == 1
    assert beijing.city.name == "北京"
    assert beijing.city.is_capital is True
    assert beijing.production_state.current_item == "UNIT_COMPOSITE_BOWMAN"
    assert beijing.production_state.turns_left == 2
    assert len(beijing.built_buildings) >= 3
    assert len(beijing.purchasable_buildings) >= 2
    assert len(beijing.purchasable_units) >= 2
    assert len(beijing.purchasable_plots) >= 2
    assert beijing.ranged_attack_targets == []
    assert doc.initial_overview.our_cities[0].can_range_strike is True

    # 3. 帝国经济与 initial_overview.yields 数值一致
    assert doc.economy is not None
    ov_yields = doc.initial_overview.yields
    assert doc.economy.gold == ov_yields["gold"] == 265
    assert doc.economy.gold_per_turn == ov_yields["gold_per_turn"] == 15
    assert doc.economy.science_per_turn == ov_yields["science_per_turn"] == 42
    assert doc.economy.culture_per_turn == ov_yields["culture_per_turn"] == 18
    assert doc.economy.faith_per_turn == ov_yields["faith_per_turn"] == 6
    assert doc.economy.faith_total == ov_yields["faith_total"] == 95
    assert doc.economy.happiness == ov_yields["happiness"] == 7
    assert doc.economy.strategic_resources == ov_yields["strategic_resources"]
    assert doc.economy.luxury_resources == ov_yields["luxury_resources"]

    # 4. 科研、政策与单位晋升深度段
    assert doc.research_options is not None
    assert doc.research_options.current_research is not None
    assert doc.research_options.current_research.tech_type == "TECH_CONSTRUCTION"
    assert len(doc.research_options.available_techs) >= 2
    assert len(doc.research_options.researched_techs) >= 3

    assert doc.policy_options is not None
    assert doc.policy_options.can_adopt_now is True
    assert len(doc.policy_options.unlockable_branches) >= 1
    assert all(isinstance(b, UnlockableBranchDTO) for b in doc.policy_options.unlockable_branches)
    assert len(doc.policy_options.adoptable_policies) >= 1

    promo_103 = doc.unit_promotions[103]
    assert promo_103.is_promotion_ready is True
    assert promo_103.can_promote is True
    assert all(isinstance(p, EarnedPromotionDTO) for p in promo_103.earned_promotions)
    assert any(p.promotion_type == "PROMOTION_INSTA_HEAL" and p.is_insta_heal for p in promo_103.available_promotions)
    assert any(not p.is_insta_heal for p in promo_103.available_promotions)

    # 5. 回合阻塞与交战阵营
    assert doc.end_turn_status is not None
    assert doc.end_turn_status == doc.initial_overview.end_turn_status
    assert doc.end_turn_status.is_turn_active is True
    assert doc.end_turn_status.can_end_turn_now is False
    assert doc.end_turn_status.blocking_type_name == "ENDTURN_BLOCKING_UNITS"
    assert doc.end_turn_status.blocking_unit_id == 101
    assert doc.war_teams == [63]
