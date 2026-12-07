# -*- coding: utf-8 -*-
"""
模块 2（Civ5 MCP Server）离线全量总回归一键验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，按三阶段子进程隔离执行：
  1. 阶段 1（M2S1A ~ M2S4 独立子进程串行回归）：
     依次以独立子进程运行 `run_m2s1a_tests.py` ~ `run_m2s4_tests.py`，确保 `test_schemas.py`
     在洁净 `sys.modules` 进程中运行，不修改已冻结前序测试彻底闭环 `M2S1B-SYNC-07`；
  2. 阶段 2（M2-V2 环境、AST 红线与 54 标准工具契约审计）：
     - 核验 Python >= 3.14、`mcp`、`pydantic`、`pytest`、`server`、`cli` 可正常导入；
     - 核验 `civ5-mcp` console_scripts 入口可解析且可执行文件存在；
     - 静态 AST 审计 `schemas/*.py`、`server.py`、`_tools_v2_*.py`、`_runtime_v2_*.py`、
       `_mock_v2_*.py`、`cli.py`、`_oracle_cli.py`、`__main__.py` 与 `mcp_server/__init__.py`
       （严格对齐 M2-R01 依赖白名单、M2-R06 零 print / stdout 约束与零 Oracle 暴露防作弊红线）；
     - 核验 `create_civ5_mcp_server` 精确注册 54 个标准 MCP Tools 且不含任何 Oracle 工具；
  3. 阶段 3（M2-V2 全量 E2E、WP0~WPF 专项与人类 GUI 等价性测试集）：
     以独立子进程执行 `pytest` 覆盖 `test_mcp_server_e2e.py`、`test_m2v2_wp0_foundation.py` ~
     `test_m2v2_wpf_oracle_cli.py` 以及 `test_m2v2_human_gui_parity_e2e.py`。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m2_tests.py
    python Civ5AgentBridge/tests/run_m2_tests.py --m2s6-only
    python Civ5AgentBridge/tests/run_m2_tests.py --m2s6-only --filter diag_chunk

退出码：
    0 = 全部阶段通过
    1 = 任意阶段检查、审计或测试失败
    2 = `.venv` 缺失或测试运行器自身异常
"""

from __future__ import annotations

import argparse
import ast
import asyncio
from collections.abc import Callable
import importlib
import importlib.metadata
from pathlib import Path
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = PROJECT_ROOT / "tests"
VENV_DIR = PROJECT_ROOT / ".venv"
M2_TESTS_DIR = TESTS_DIR / "m2"
E2E_TEST_FILE = M2_TESTS_DIR / "test_mcp_server_e2e.py"
M2V2_PYTEST_FILES: tuple[Path, ...] = (
    M2_TESTS_DIR / "test_mcp_server_e2e.py",
    M2_TESTS_DIR / "test_m2v2_wp0_foundation.py",
    M2_TESTS_DIR / "test_m2v2_wpa_world_unit.py",
    M2_TESTS_DIR / "test_m2v2_wpb_city_gov.py",
    M2_TESTS_DIR / "test_m2v2_wpc_domestic.py",
    M2_TESTS_DIR / "test_m2v2_wpd_diplomacy.py",
    M2_TESTS_DIR / "test_m2v2_wpe_world_systems.py",
    M2_TESTS_DIR / "test_m2v2_wpf_oracle_cli.py",
    M2_TESTS_DIR / "test_m2v2_human_gui_parity_e2e.py",
)
SCHEMAS_DIR = PROJECT_ROOT / "src" / "civ5_agent_console" / "schemas"
MCP_SERVER_DIR = PROJECT_ROOT / "src" / "civ5_agent_console" / "mcp_server"

SERVER_FILE = MCP_SERVER_DIR / "server.py"
CLI_FILE = MCP_SERVER_DIR / "cli.py"
ORACLE_CLI_FILE = MCP_SERVER_DIR / "_oracle_cli.py"
MAIN_FILE = MCP_SERVER_DIR / "__main__.py"
MCP_INIT_FILE = MCP_SERVER_DIR / "__init__.py"

PRIOR_RUNNER_SCRIPTS: tuple[str, ...] = (
    "run_m2s1a_tests.py",
    "run_m2s1b_tests.py",
    "run_m2s2_tests.py",
    "run_m2s3_tests.py",
    "run_m2s4_tests.py",
)

EXPECTED_TOOL_NAMES: frozenset[str] = frozenset(
    {
        # V1 基线（18 项）
        "get_turn_overview",
        "get_unit_context_and_candidates",
        "execute_unit_step",
        "save_turn_snapshot",
        "load_turn_snapshot",
        "get_bridge_status",
        "switch_to_live",
        "wait_for_next_turn",
        "get_empire_intel",
        "get_city_detail",
        "get_progression_options",
        "execute_city_attack",
        "purchase_city_asset",
        "set_city_production",
        "set_research_tech",
        "adopt_policy",
        "promote_unit",
        "end_turn",
        # M2V2-WPA（+5 项，累计 23 项）
        "get_game_metadata",
        "get_explored_map",
        "get_notifications",
        "get_tech_tree",
        "execute_unit_mission",
        # M4-P1（+1 项，单单位理想路线预览）
        "preview_unit_path",
        # M2V2-WPB（+7 项，累计 30 项）
        "get_city_production_options",
        "get_city_citizens",
        "get_pending_city_capture",
        "resolve_city_capture",
        "manage_city_status",
        "manage_city_citizens",
        "manage_city_queue_and_buildings",
        # M2V2-WPC（+8 项，累计 38 项）
        "get_religion_overview",
        "get_ideology_and_special_choices",
        "found_pantheon",
        "found_or_enhance_religion",
        "set_faith_purchase_preference",
        "choose_ideology",
        "choose_free_great_person",
        "choose_archaeology_action",
        # M2V2-WPD（+7 项，累计 45 项）
        "get_diplomacy_overview",
        "get_pending_diplo_prompt",
        "get_city_states_overview",
        "propose_or_execute_deal",
        "execute_diplomacy_action",
        "respond_to_diplo_prompt",
        "execute_city_state_action",
        # M2V2-WPE（+9 项，累计永久固定 54 项）
        "get_trade_routes_overview",
        "get_espionage_overview",
        "get_world_congress_overview",
        "get_culture_and_tourism_overview",
        "get_victory_and_demographics",
        "manage_trade_unit",
        "manage_espionage",
        "execute_world_congress_action",
        "manage_great_works",
    }
)

_SERVER_ALLOWED_LOCAL: frozenset[str] = frozenset({"config", "errors", "runtime"})
_CLI_ALLOWED_LOCAL: frozenset[str] = frozenset({"config", "errors", "sqlite_ipc", "runtime", "server", "_oracle_cli"})
_ORACLE_CLI_ALLOWED_LOCAL: frozenset[str] = frozenset({"config", "errors", "normalizer", "sqlite_ipc"})
_COMMON_FORBIDDEN_ROOTS: frozenset[str] = frozenset({"sqlite3", "httpx", "anyio"})
_INIT_FORBIDDEN_NAMES: frozenset[str] = frozenset({"server", "cli", "__main__", "_oracle_cli"})
_ORACLE_FORBIDDEN_TOKENS: tuple[str, ...] = ("get_oracle_eval_snapshot", "_oracle_cli")


def _configure_stdio() -> None:
    """在非 TTY 管道环境下将标准输出/错误流切至 UTF-8，避免 Windows GBK 编码崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            is_utf8 = (stream.encoding or "").lower().replace("-", "") == "utf8"
            if not stream.isatty() and not is_utf8:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _find_venv_python() -> Path | None:
    """定位 `.venv` 内的 Python 解释器路径。"""
    for candidate in (
        VENV_DIR / "Scripts" / "python.exe",
        VENV_DIR / "bin" / "python",
    ):
        if candidate.is_file():
            return candidate
    return None


def _in_target_venv() -> bool:
    """判断当前进程是否已运行在目标 `Civ5AgentBridge/.venv` 中。"""
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def _is_schemas_module(module_name: str) -> bool:
    """判断模块名是否为 `civ5_agent_console.schemas` 或其子模块。"""
    return module_name == "civ5_agent_console.schemas" or module_name.startswith(
        "civ5_agent_console.schemas."
    )


def _is_allowed_server_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `server.py` 与 `_tools_v2_*.py` 导入白名单（严禁导入 `_oracle_cli` 等越界模块）。"""
    if is_relative:
        return module_name in _SERVER_ALLOWED_LOCAL or module_name.startswith("_tools_v2_")
    root = module_name.split(".")[0]
    if root in _COMMON_FORBIDDEN_ROOTS:
        return False
    if root in sys.stdlib_module_names or root in {"mcp", "pydantic"}:
        return True
    if _is_schemas_module(module_name):
        return True
    if module_name.startswith("civ5_agent_console.mcp_server._tools_v2_"):
        return True
    return module_name in {f"civ5_agent_console.mcp_server.{sub}" for sub in _SERVER_ALLOWED_LOCAL}


def _is_allowed_runtime_domain_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `_runtime_v2_*.py` 导入白名单（禁止 `mcp`/`sqlite3`/`server`/`cli`/`_oracle_cli`）。"""
    if is_relative:
        return module_name in {"config", "errors", "normalizer", "path_planner", "safety_guard"}
    root = module_name.split(".")[0]
    if root in _COMMON_FORBIDDEN_ROOTS or root == "mcp":
        return False
    if root in sys.stdlib_module_names:
        return True
    if _is_schemas_module(module_name):
        return True
    return module_name in {
        "civ5_agent_console.mcp_server.config",
        "civ5_agent_console.mcp_server.errors",
        "civ5_agent_console.mcp_server.normalizer",
        "civ5_agent_console.mcp_server.path_planner",
        "civ5_agent_console.mcp_server.safety_guard",
    }


def _is_allowed_mock_domain_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `_mock_v2_*.py` 导入白名单（禁止 `mcp`/`sqlite3`/`asyncio`/`pydantic`/`runtime`/`server`/`cli`）。"""
    if is_relative:
        return module_name in {"errors", "path_planner", "snapshot_store"}
    root = module_name.split(".")[0]
    if root in _COMMON_FORBIDDEN_ROOTS or root in {"mcp", "asyncio", "pydantic"}:
        return False
    if root in sys.stdlib_module_names:
        return True
    if _is_schemas_module(module_name):
        return True
    return module_name in {
        "civ5_agent_console.mcp_server.errors",
        "civ5_agent_console.mcp_server.path_planner",
        "civ5_agent_console.mcp_server.snapshot_store",
    }


def _is_allowed_cli_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `cli.py` 导入白名单（仅 stdlib、`schemas` 与 `.config/.errors/.sqlite_ipc/.runtime/.server/._oracle_cli`）。"""
    if is_relative:
        return module_name in _CLI_ALLOWED_LOCAL
    root = module_name.split(".")[0]
    if root in _COMMON_FORBIDDEN_ROOTS or root == "mcp":
        return False
    if root in sys.stdlib_module_names:
        return True
    if _is_schemas_module(module_name):
        return True
    return module_name in {f"civ5_agent_console.mcp_server.{sub}" for sub in _CLI_ALLOWED_LOCAL}


def _is_allowed_oracle_cli_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `_oracle_cli.py` 导入白名单（仅 stdlib、`schemas` 与 `.config/.errors/.normalizer/.sqlite_ipc`）。"""
    if is_relative:
        return module_name in _ORACLE_CLI_ALLOWED_LOCAL
    root = module_name.split(".")[0]
    if root in _COMMON_FORBIDDEN_ROOTS or root == "mcp":
        return False
    if root in sys.stdlib_module_names:
        return True
    if _is_schemas_module(module_name):
        return True
    return module_name in {f"civ5_agent_console.mcp_server.{sub}" for sub in _ORACLE_CLI_ALLOWED_LOCAL}


def _is_allowed_schemas_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `schemas/*.py` 纯 DTO 契约层导入白名单（严禁反向依赖 mcp_server/sqlite3/mcp/httpx）。"""
    if is_relative:
        return True
    root = module_name.split(".")[0]
    if root in _COMMON_FORBIDDEN_ROOTS or root == "mcp":
        return False
    if root in sys.stdlib_module_names or root in {"pydantic", "typing_extensions"}:
        return True
    return _is_schemas_module(module_name)


def _is_allowed_main_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `__main__.py` 导入白名单（仅 stdlib 与 `.cli`）。"""
    if is_relative:
        return module_name == "cli"
    root = module_name.split(".")[0]
    return root in sys.stdlib_module_names or module_name == "civ5_agent_console.mcp_server.cli"


def _audit_module_ast(
    file_path: Path,
    *,
    label: str,
    import_checker: Callable[..., bool],
    forbid_stdout: bool,
) -> list[str]:
    """对 M2S6 源文件执行 AST 静态审计（零 `print()`、可选零 `sys.stdout`、白名单导入）。"""
    violations: list[str] = []
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"{label}:{node.lineno} 禁止调用 print()")
        elif (
            forbid_stdout
            and isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
            and node.attr == "stdout"
        ):
            violations.append(f"{label}:{node.lineno} 禁止访问 sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if not import_checker(alias.name, is_relative=False):
                    violations.append(f"{label}:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            if forbid_stdout and node.level == 0 and mod_name == "sys":
                if any(alias.name == "stdout" for alias in node.names):
                    violations.append(f"{label}:{node.lineno} 禁止从 sys 导入 stdout")
            if node.level > 0:
                if node.level != 1 or not import_checker(mod_name, is_relative=True):
                    violations.append(
                        f"{label}:{node.lineno} 禁止相对导入 level={node.level} module={mod_name!r}"
                    )
            elif not import_checker(mod_name, is_relative=False):
                violations.append(f"{label}:{node.lineno} 禁止从 {mod_name} 导入")

    return violations


def _audit_m2s6_ast() -> list[str]:
    """静态审计 `server.py`、`cli.py`、`__main__.py` 与 `mcp_server/__init__.py`。"""
    violations: list[str] = []

    targets: list[tuple[Path, str, Callable[..., bool], bool]] = [
        (SERVER_FILE, "server.py", _is_allowed_server_import, True),
        (CLI_FILE, "cli.py", _is_allowed_cli_import, False),
        (ORACLE_CLI_FILE, "_oracle_cli.py", _is_allowed_oracle_cli_import, True),
        (MAIN_FILE, "__main__.py", _is_allowed_main_import, True),
    ]
    for p in sorted(MCP_SERVER_DIR.glob("_tools_v2_*.py")):
        targets.append((p, p.name, _is_allowed_server_import, True))
    for p in sorted(MCP_SERVER_DIR.glob("_runtime_v2_*.py")):
        targets.append((p, p.name, _is_allowed_runtime_domain_import, True))
    for p in sorted(MCP_SERVER_DIR.glob("_mock_v2_*.py")):
        targets.append((p, p.name, _is_allowed_mock_domain_import, True))
    for p in sorted(SCHEMAS_DIR.glob("*.py")):
        targets.append((p, f"schemas/{p.name}", _is_allowed_schemas_import, True))

    for file_path, label, checker, forbid_stdout in targets:
        if not file_path.is_file():
            violations.append(f"缺少目标源文件: {file_path}")
        else:
            violations.extend(
                _audit_module_ast(
                    file_path,
                    label=label,
                    import_checker=checker,
                    forbid_stdout=forbid_stdout,
                )
            )
            # 防作弊红线：server.py 与 _tools_v2_*.py 永久禁止引用 Oracle 通道
            if label == "server.py" or label.startswith("_tools_v2_"):
                src_text = file_path.read_text(encoding="utf-8")
                for forbidden_tok in _ORACLE_FORBIDDEN_TOKENS:
                    if forbidden_tok in src_text:
                        violations.append(f"{label} 违反防作弊红线：禁止出现 {forbidden_tok!r}")

    # 防作弊红线补强：runtime.py 与 _runtime_v2_*.py AST 级禁止引用 Oracle RPC 或 _oracle_cli
    for rt_path in [MCP_SERVER_DIR / "runtime.py", *sorted(MCP_SERVER_DIR.glob("_runtime_v2_*.py"))]:
        if rt_path.is_file():
            rt_tree = ast.parse(rt_path.read_text(encoding="utf-8"), filename=str(rt_path))
            for node in ast.walk(rt_tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if node.value in _ORACLE_FORBIDDEN_TOKENS:
                        violations.append(
                            f"{rt_path.name}:{node.lineno} 违反防作弊红线：禁止硬编码 {node.value!r}"
                        )
                elif isinstance(node, ast.Name) and node.id in _ORACLE_FORBIDDEN_TOKENS:
                    violations.append(
                        f"{rt_path.name}:{node.lineno} 违反防作弊红线：禁止引用 {node.id!r}"
                    )

    if MCP_INIT_FILE.is_file():
        init_tree = ast.parse(MCP_INIT_FILE.read_text(encoding="utf-8"), filename=str(MCP_INIT_FILE))
        for node in ast.walk(init_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = set(alias.name.split("."))
                    if parts & _INIT_FORBIDDEN_NAMES:
                        violations.append(f"__init__.py:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_parts = set((node.module or "").split("."))
                names = {alias.name for alias in node.names}
                if (mod_parts & _INIT_FORBIDDEN_NAMES) or (names & _INIT_FORBIDDEN_NAMES):
                    violations.append(
                        f"__init__.py:{node.lineno} 禁止导入或重导出 {node.module!r}: {sorted(names)}"
                    )
    else:
        violations.append(f"缺少 mcp_server/__init__.py: {MCP_INIT_FILE}")

    return violations


def _run_stage1_prior_suites() -> tuple[int, int]:
    """阶段 1：通过独立子进程依次执行 M2S1A ~ M2S4 验收脚本，避免 `sys.modules` 污染。"""
    print("—— 阶段 1：M2S1A ~ M2S4 独立子进程回归 ——")
    passed = 0
    failed = 0

    for script_name in PRIOR_RUNNER_SCRIPTS:
        script_path = TESTS_DIR / script_name
        if not script_path.is_file():
            failed += 1
            print(f"  [失败] 缺少前序验收脚本: {script_path}")
            continue

        print(f"  [运行] {script_name} ...")
        proc = subprocess.run([sys.executable, str(script_path)], cwd=str(PROJECT_ROOT))
        if proc.returncode == 0:
            passed += 1
            print(f"  [通过] {script_name}（退出码 0）")
        else:
            failed += 1
            print(f"  [失败] {script_name}（退出码 {proc.returncode}）")

    return passed, failed


def _run_stage2_m2s6_audit() -> tuple[int, int]:
    """阶段 2：M2-V2 环境依赖、console script、AST 红线与 54 工具契约审计。"""
    print("\n—— 阶段 2：M2-V2 环境依赖、AST 红线与 54 标准工具契约审计 ——")
    passed = 0
    failed = 0

    def _record(label: str, ok: bool, detail: str = "") -> None:
        nonlocal passed, failed
        if ok:
            passed += 1
            suffix = f"（{detail}）" if detail else ""
            print(f"  [通过] {label}{suffix}")
        else:
            failed += 1
            suffix = f"：{detail}" if detail else ""
            print(f"  [失败] {label}{suffix}")

    _record(
        "Python >= 3.14",
        sys.version_info >= (3, 14),
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    )

    for mod_name in (
        "pytest",
        "pydantic",
        "mcp",
        "civ5_agent_console.mcp_server.server",
        "civ5_agent_console.mcp_server.cli",
    ):
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", "ok")
            _record(f"导入 {mod_name}", True, f"version={ver}" if ver != "ok" else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    # 校验 civ5-mcp console script 入口与可执行文件
    eps = [ep for ep in importlib.metadata.entry_points(group="console_scripts") if ep.name == "civ5-mcp"]
    scripts_dir = Path(sys.executable).resolve().parent
    exe_exists = any((scripts_dir / name).is_file() for name in ("civ5-mcp.exe", "civ5-mcp"))
    ep_ok = bool(eps) and eps[0].value == "civ5_agent_console.mcp_server.cli:main" and exe_exists
    _record(
        "civ5-mcp console script 入口绑定",
        ep_ok,
        f"{eps[0].value}" if ep_ok else f"entry_points={eps!r}, exe_exists={exe_exists}",
    )

    # AST 红线与单向依赖白名单审计
    violations = _audit_m2s6_ast()
    _record(
        "S6-01 静态 AST 零 print() / stdout 隔离 / 单向依赖白名单与防作弊审计",
        not violations,
        "schemas/* + server + _tools/_runtime/_mock_v2_* + cli + _oracle_cli + __main__ + __init__"
        if not violations
        else "; ".join(violations),
    )

    # 校验 54 个标准 MCP Tools 注册名称集合与零 Oracle 暴露
    try:
        from civ5_agent_console.mcp_server.config import (
            McpServerConfig,
            resolve_default_mock_snapshot_path,
        )
        from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime
        from civ5_agent_console.mcp_server.server import create_civ5_mcp_server

        cfg = McpServerConfig.from_env_and_args(
            cli_overrides={"mock_snapshot_path": str(resolve_default_mock_snapshot_path())},
            env={},
        )
        runtime = Civ5BridgeRuntime.from_config(cfg)
        mcp_server = create_civ5_mcp_server(runtime)
        tools = asyncio.run(mcp_server.list_tools())
        actual_names = {tool.name for tool in tools}
        expected_count = len(EXPECTED_TOOL_NAMES)
        contract_ok = (
            len(tools) == expected_count
            and actual_names == EXPECTED_TOOL_NAMES
            and "get_oracle_eval_snapshot" not in actual_names
        )
        detail = (
            f"{expected_count}/{expected_count} 精确匹配且零 Oracle 暴露"
            if contract_ok
            else f"count={len(tools)}, missing={sorted(EXPECTED_TOOL_NAMES - actual_names)}, extra={sorted(actual_names - EXPECTED_TOOL_NAMES)}"
        )
        _record(f"S6-02 {expected_count} 个标准 MCP Tools 契约核验", contract_ok, detail)
    except Exception as exc:
        _record("S6-02 标准 MCP Tools 契约核验", False, str(exc))

    return passed, failed


def _run_stage3_e2e_pytest(filter_expr: str | None, extra_args: list[str]) -> int:
    """阶段 3：在 `.venv` 中以独立子进程执行 M2-V2 全量 E2E、WP0~WPF 专项与人类 GUI 等价性测试集。"""
    print("\n—— 阶段 3：M2-V2 全量 E2E、WP0~WPF 专项与人类 GUI 等价性 pytest 测试 ——")
    missing = [str(path) for path in M2V2_PYTEST_FILES if not path.is_file()]
    if missing:
        print(f"  [错误] 缺少目标测试文件: {missing}", file=sys.stderr)
        return 2

    cmd = [sys.executable, "-m", "pytest", *(str(path) for path in M2V2_PYTEST_FILES), "-v"]
    if filter_expr:
        cmd.extend(["-k", filter_expr])
    if extra_args:
        cmd.extend(extra_args)

    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并依次执行三阶段全量回归与审计。"""
    _configure_stdio()

    if not _in_target_venv():
        venv_python = _find_venv_python()
        if venv_python is None:
            print(
                f"[错误] 未找到独立虚拟环境 {VENV_DIR}，请先创建并安装依赖：\n"
                f'  python -m venv "{VENV_DIR}"\n'
                f'  "{VENV_DIR / "Scripts" / "python.exe"}" -m pip install -e ".[dev]"',
                file=sys.stderr,
            )
            return 2
        reexec_cmd = [
            str(venv_python),
            str(Path(__file__).resolve()),
            *(argv if argv is not None else sys.argv[1:]),
        ]
        return subprocess.run(reexec_cmd).returncode

    parser = argparse.ArgumentParser(description="模块 2（Civ5 MCP Server）离线全量总回归入口")
    parser.add_argument(
        "--m2s6-only",
        action="store_true",
        help="跳过阶段 1（M2S1A~M2S4 子进程回归），仅运行阶段 2 审计与阶段 3 E2E",
    )
    parser.add_argument(
        "--filter",
        "-k",
        dest="filter_expr",
        default=None,
        help="透传给阶段 3 pytest -k 的用例过滤表达式",
    )
    args, extra_args = parser.parse_known_args(argv)

    print(f"模块 2 全量总回归（Python: {sys.executable}）")

    if args.m2s6_only:
        s1_passed, s1_failed = 0, 0
        print("—— 阶段 1：已按 --m2s6-only 跳过 M2S1A ~ M2S4 前序回归 ——")
    else:
        s1_passed, s1_failed = _run_stage1_prior_suites()

    s2_passed, s2_failed = _run_stage2_m2s6_audit()
    s3_code = _run_stage3_e2e_pytest(args.filter_expr, extra_args)

    print("\n—— 模块 2 总回归汇总 ——")
    if not args.m2s6_only:
        print(f"  阶段 1（M2S1A~M2S4 子进程）：通过 {s1_passed} 套，失败 {s1_failed} 套")
    print(f"  阶段 2（M2S6 环境/AST/契约审计）：通过 {s2_passed} 项，失败 {s2_failed} 项")
    print(f"  阶段 3（M2S6 E2E pytest）：退出码 {s3_code}")

    if s3_code >= 2:
        return 2
    if s1_failed > 0 or s2_failed > 0 or s3_code != 0:
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[异常] 测试运行器内部错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
