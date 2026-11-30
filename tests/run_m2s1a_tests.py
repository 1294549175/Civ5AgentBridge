# -*- coding: utf-8 -*-
"""
M2S1A（工程底座与共享 DTO 契约层 `schemas/`）独立一键自动化验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，依次执行两阶段检查：
  1. 阶段 1（环境依赖与静态零耦合检查）：核验 Python >= 3.14、`pydantic` v2、
     `mcp.server.mcpserver.MCPServer`、`anyio`、`pytest`、`civ5_agent_console` 与
     `civ5_agent_console.schemas` 可正常导入，并对 `schemas/*.py` 与顶层 `__init__.py`
     执行静态 AST 零耦合与零 `print()` 审计；
  2. 阶段 2（`pytest` 契约单测）：运行 `tests/m2/test_schemas.py` 全部单元测试。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m2s1a_tests.py
    python Civ5AgentBridge/tests/run_m2s1a_tests.py --filter ast
    python Civ5AgentBridge/tests/run_m2s1a_tests.py -k "not gitignore"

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
TEST_FILE = PROJECT_ROOT / "tests" / "m2" / "test_schemas.py"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
SCHEMAS_DIR = SRC_ROOT / "schemas"
TOP_INIT_FILE = SRC_ROOT / "__init__.py"
GITIGNORE_FILE = PROJECT_ROOT / ".gitignore"

FORBIDDEN_IMPORT_ROOTS = frozenset({"mcp", "sqlite3", "asyncio", "httpx", "anyio"})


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


def _is_allowed_schemas_import(module_name: str, imported_names: list[str] | None = None) -> bool:
    """校验 `schemas/*.py` 的绝对导入是否符合 `M2-R01` / `A-02` 白名单。"""
    root = module_name.split(".")[0]
    if root in FORBIDDEN_IMPORT_ROOTS:
        return False
    if module_name == "civ5_agent_console.mcp_server" or module_name.startswith("civ5_agent_console.mcp_server."):
        return False
    if module_name == "civ5_agent_console.schemas" or module_name.startswith("civ5_agent_console.schemas."):
        return True
    if module_name == "civ5_agent_console" and imported_names is not None:
        return all(name == "schemas" for name in imported_names)
    return root == "pydantic" or root in sys.stdlib_module_names


def _run_stage1_checks() -> tuple[int, int]:
    """阶段 1：环境依赖与静态零耦合检查。返回 (通过数, 失败数)。"""
    print("—— 阶段 1：环境依赖与静态零耦合检查 ——")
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

    # 2. 核心与开发依赖导入
    for mod_name, check_desc in (
        ("pydantic", "v2"),
        ("mcp.server.mcpserver", "MCPServer"),
        ("anyio", ""),
        ("pytest", ""),
        ("civ5_agent_console", "__version__"),
        ("civ5_agent_console.schemas", ""),
    ):
        try:
            mod = importlib.import_module(mod_name)
            if mod_name == "pydantic":
                ver = getattr(mod, "__version__", "")
                ok = ver.split(".")[0] == "2"
                _record(f"导入 {mod_name}", ok, f"version={ver}")
            elif mod_name == "mcp.server.mcpserver":
                ok = hasattr(mod, "MCPServer")
                _record(f"导入 {mod_name}.{check_desc}", ok)
            elif mod_name == "civ5_agent_console":
                ver = getattr(mod, "__version__", "")
                _record(f"导入 {mod_name}", bool(ver), f"__version__={ver}")
            else:
                ver = getattr(mod, "__version__", "ok")
                _record(f"导入 {mod_name}", True, f"version={ver}" if ver != "ok" else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    # 3. 静态 AST 审计（schemas/*.py 与顶层 __init__.py）
    ast_violations: list[str] = []
    schema_files = sorted(SCHEMAS_DIR.glob("*.py")) if SCHEMAS_DIR.is_dir() else []
    if not schema_files:
        ast_violations.append(f"未找到 schemas 目录或 .py 文件: {SCHEMAS_DIR}")

    for py_file in schema_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                ast_violations.append(f"{py_file.name}:{node.lineno} 禁止调用 print()")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if not _is_allowed_schemas_import(alias.name):
                        ast_violations.append(f"{py_file.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                mod_name = node.module or ""
                names = [alias.name for alias in node.names]
                if not _is_allowed_schemas_import(mod_name, imported_names=names):
                    ast_violations.append(f"{py_file.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}")

    if TOP_INIT_FILE.is_file():
        top_tree = ast.parse(TOP_INIT_FILE.read_text(encoding="utf-8"), filename=str(TOP_INIT_FILE))
        for node in ast.walk(top_tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                ast_violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止调用 print()")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in FORBIDDEN_IMPORT_ROOTS or "mcp_server" in alias.name:
                        ast_violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                mod_name = node.module or ""
                root = mod_name.split(".")[0]
                if root in FORBIDDEN_IMPORT_ROOTS or "mcp_server" in mod_name:
                    ast_violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止从 {mod_name} 导入")
    else:
        ast_violations.append(f"缺少顶层 __init__.py: {TOP_INIT_FILE}")

    _record(
        "A-02 静态 AST 零耦合与零 print() 审计",
        not ast_violations,
        f"扫描 {len(schema_files) + 1} 个文件" if not ast_violations else "; ".join(ast_violations),
    )

    # 4. .gitignore 检查
    if GITIGNORE_FILE.is_file():
        non_empty = {
            line.split("#", 1)[0].strip()
            for line in GITIGNORE_FILE.read_text(encoding="utf-8").splitlines()
            if line.split("#", 1)[0].strip()
        }
        missing = [rule for rule in (".venv/", "data/runtime/") if rule not in non_empty]
        _record(
            ".gitignore 忽略规则检查",
            not missing,
            "已覆盖 .venv/ 与 data/runtime/" if not missing else f"缺少 {missing}",
        )
    else:
        _record(".gitignore 忽略规则检查", False, f"文件不存在: {GITIGNORE_FILE}")

    return passed, failed


def _run_stage2_pytest(filter_expr: str | None, extra_args: list[str]) -> int:
    """阶段 2：在 `.venv` 中执行 pytest 契约单测。"""
    print("\n—— 阶段 2：pytest 契约单测 ——")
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
                f"  python -m venv \"{VENV_DIR}\"\n"
                f"  \"{VENV_DIR / 'Scripts' / 'python.exe'}\" -m pip install -e \".[dev]\"",
                file=sys.stderr,
            )
            return 2
        reexec_cmd = [str(venv_python), str(Path(__file__).resolve()), *(argv if argv is not None else sys.argv[1:])]
        return subprocess.run(reexec_cmd).returncode

    parser = argparse.ArgumentParser(description="M2S1A 独立一键验收脚本")
    parser.add_argument("--filter", "-k", dest="filter_expr", default=None, help="pytest -k 用例过滤表达式")
    args, extra_args = parser.parse_known_args(argv)

    print(f"M2S1A 验收入口（Python: {sys.executable}）")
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
