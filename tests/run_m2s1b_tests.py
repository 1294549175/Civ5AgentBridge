# -*- coding: utf-8 -*-
"""
M2S1B（配置层、异常基座与默认离线快照）独立一键自动化验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，依次执行两阶段检查：
  1. 阶段 1（环境依赖、静态 AST 审计与默认快照强校验）：
     - 核验 Python >= 3.14、`pydantic` v2、`pytest`、`civ5_agent_console`、
       `civ5_agent_console.schemas`、`civ5_agent_console.mcp_server` 及已实现子模块可正常导入；
     - 对 `src/civ5_agent_console/mcp_server/*.py` 与 `src/civ5_agent_console/__init__.py`
       执行静态 AST 审计（零 `print()`、零 `sys.stdout` 访问、零非法依赖/未实现子模块导入）；
     - 对 `data/snapshots/default_turn45_ambush.json` 执行存在性、
       `SnapshotV2Document.model_validate_json` 强校验、迷雾零泄露与经济数值一致核验。
  2. 阶段 2（`pytest` 单测）：运行 `tests/m2/test_config_and_errors.py` 全部单元测试。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m2s1b_tests.py
    python Civ5AgentBridge/tests/run_m2s1b_tests.py --filter errors
    python Civ5AgentBridge/tests/run_m2s1b_tests.py -k "not ast"

退出码：
    0 = 两阶段全部通过
    1 = 阶段 1 检查或阶段 2 pytest 用例失败
    2 = `.venv` 缺失或测试运行器自身异常
"""

from __future__ import annotations

import argparse
import ast
import importlib
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_ROOT / ".venv"
TEST_FILE = PROJECT_ROOT / "tests" / "m2" / "test_config_and_errors.py"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
MCP_SERVER_DIR = SRC_ROOT / "mcp_server"
M2S1B_MCP_FILES: tuple[str, ...] = ("__init__.py", "errors.py", "config.py")
TOP_INIT_FILE = SRC_ROOT / "__init__.py"
DEFAULT_SNAPSHOT_FILE = PROJECT_ROOT / "data" / "snapshots" / "default_turn45_ambush.json"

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


def _configure_stdio() -> None:
    """在非 TTY 管道环境下将标准输出/错误流切至 UTF-8，避免 Windows GBK 编码崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            is_utf8 = stream.encoding.lower().replace("-", "") == "utf8"
            if not stream.isatty() and not is_utf8:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _find_venv_python() -> Path | None:
    """定位 `.venv` 内的 Python 解释器路径。"""
    candidates = (
        VENV_DIR / "Scripts" / "python.exe",
        VENV_DIR / "bin" / "python",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _in_target_venv() -> bool:
    """判断当前进程是否已运行在目标 `Civ5AgentBridge/.venv` 中。"""
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def _is_forbidden_mcp_target(module_name: str) -> bool:
    """判断绝对或相对模块名是否指向未实现的 `mcp_server` 后续子模块。"""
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
    """校验 `mcp_server/{__init__,errors,config}.py` 的导入是否符合 `M2-R01` 边界。"""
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


def _audit_mcp_server_ast() -> tuple[list[str], int]:
    """静态扫描 M2S1B 专属 3 文件与顶层 `__init__.py` 的 print/stdout/导入红线。"""
    violations: list[str] = []
    py_files: list[Path] = []
    for name in M2S1B_MCP_FILES:
        candidate = MCP_SERVER_DIR / name
        if candidate.is_file():
            py_files.append(candidate)
        else:
            violations.append(f"缺少 M2S1B 目标文件: {candidate}")
    if not py_files:
        return violations, 0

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

    if TOP_INIT_FILE.is_file():
        top_tree = ast.parse(TOP_INIT_FILE.read_text(encoding="utf-8"), filename=str(TOP_INIT_FILE))
        for node in ast.walk(top_tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止调用 print()")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in FORBIDDEN_IMPORT_ROOTS or "mcp_server" in alias.name:
                        violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                mod_name = node.module or ""
                root = mod_name.split(".")[0]
                if root in FORBIDDEN_IMPORT_ROOTS or "mcp_server" in mod_name:
                    violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止从 {mod_name} 导入")
    else:
        violations.append(f"缺少顶层 __init__.py: {TOP_INIT_FILE}")

    return violations, len(py_files) + 1


def _run_stage1_checks() -> tuple[int, int]:
    """阶段 1：环境依赖、静态 AST 审计与 WP3 默认快照强校验。返回 (通过数, 失败数)。"""
    print("—— 阶段 1：环境依赖、静态 AST 审计与快照校验 ——")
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

    # 1. Python 版本
    _record(
        "Python >= 3.14",
        sys.version_info >= (3, 14),
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    )

    # 2. 核心与已实现子模块导入
    import_targets: list[str] = [
        "pydantic",
        "pytest",
        "civ5_agent_console",
        "civ5_agent_console.schemas",
        "civ5_agent_console.mcp_server",
        "civ5_agent_console.mcp_server.errors",
    ]
    if (MCP_SERVER_DIR / "config.py").is_file():
        import_targets.append("civ5_agent_console.mcp_server.config")

    for mod_name in import_targets:
        try:
            mod = importlib.import_module(mod_name)
            if mod_name == "pydantic":
                ver = getattr(mod, "__version__", "")
                _record(f"导入 {mod_name}", ver.split(".")[0] == "2", f"version={ver}")
            elif mod_name == "civ5_agent_console":
                ver = getattr(mod, "__version__", "")
                _record(f"导入 {mod_name}", bool(ver), f"__version__={ver}")
            else:
                ver = getattr(mod, "__version__", "ok")
                _record(f"导入 {mod_name}", True, f"version={ver}" if ver != "ok" else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    # 3. 静态 AST 审计
    ast_violations, scanned_count = _audit_mcp_server_ast()
    _record(
        "B-01 静态 AST 零 print() / 零 sys.stdout / 零非法依赖审计",
        not ast_violations,
        f"扫描 {scanned_count} 个文件" if not ast_violations else "; ".join(ast_violations),
    )

    # 4. WP3 默认离线快照强校验、迷雾零泄露与经济数值一致核验
    if DEFAULT_SNAPSHOT_FILE.is_file():
        try:
            from civ5_agent_console.schemas import SnapshotV2Document

            doc = SnapshotV2Document.model_validate_json(
                DEFAULT_SNAPSHOT_FILE.read_text(encoding="utf-8")
            )
            _record(
                "默认离线快照 SnapshotV2Document 强校验",
                True,
                f"scenario_id={doc.scenario_id}",
            )

            hidden_ids = {e.enemy_id for e in doc.hidden_fog_enemies}
            visible_ids = {e.enemy_id for e in doc.initial_overview.visible_enemies}
            fog_ok = len(hidden_ids) == 3 and hidden_ids.isdisjoint(visible_ids)
            _record(
                "默认离线快照迷雾零泄露核验",
                fog_ok,
                f"hidden={len(hidden_ids)}, visible={len(visible_ids)}, overlap={len(hidden_ids & visible_ids)}",
            )

            yields = doc.initial_overview.yields
            econ = doc.economy
            econ_ok = (
                econ is not None
                and econ.gold == yields.get("gold")
                and econ.gold_per_turn == yields.get("gold_per_turn")
                and econ.science_per_turn == yields.get("science_per_turn")
                and econ.happiness == yields.get("happiness")
                and econ.strategic_resources == yields.get("strategic_resources")
            )
            _record(
                "默认离线快照经济与态势数值一致核验",
                econ_ok,
                f"gold={econ.gold if econ else None}, gpt={econ.gold_per_turn if econ else None}",
            )
        except Exception as exc:
            _record("默认离线快照 SnapshotV2Document 强校验", False, str(exc))
    else:
        _record("默认离线快照文件存在性", False, f"文件缺失: {DEFAULT_SNAPSHOT_FILE}")

    return passed, failed


def _run_stage2_pytest(filter_expr: str | None, extra_args: list[str]) -> int:
    """阶段 2：在 `.venv` 中执行 M2S1B pytest 单测。"""
    print("\n—— 阶段 2：pytest 单测 ——")
    if not TEST_FILE.is_file():
        print(f"  [错误] 测试文件不存在: {TEST_FILE}", file=sys.stderr)
        return 2

    cmd = [sys.executable, "-m", "pytest", str(TEST_FILE), "-v"]
    if filter_expr:
        cmd.extend(["-k", filter_expr])
    if extra_args:
        cmd.extend(extra_args)

    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并依次执行两阶段验收。"""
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

    parser = argparse.ArgumentParser(description="M2S1B 独立一键验收脚本")
    parser.add_argument("--filter", "-k", dest="filter_expr", default=None, help="pytest -k 用例过滤表达式")
    args, extra_args = parser.parse_known_args(argv)

    print(f"M2S1B 验收入口（Python: {sys.executable}）")
    s1_passed, s1_failed = _run_stage1_checks()
    s2_code = _run_stage2_pytest(args.filter_expr, extra_args)

    print("\n—— 汇总 ——")
    print(f"  阶段 1 检查：通过 {s1_passed} 项，失败 {s1_failed} 项")
    print(f"  阶段 2 pytest 退出码：{s2_code}")

    if s2_code >= 2:
        return 2
    if s1_failed > 0 or s2_code != 0:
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
