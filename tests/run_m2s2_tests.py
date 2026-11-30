# -*- coding: utf-8 -*-
"""
M2S2（SQLite IPC 异步通信层与模拟双进程验证）独立一键自动化验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，依次执行两阶段检查：
  1. 阶段 1（环境依赖与静态 AST 审计）：
     - 核验 Python >= 3.14、`pytest`、`pytest_asyncio` 及 `civ5_agent_console.mcp_server.sqlite_ipc` 可正常导入；
     - 对 `src/civ5_agent_console/mcp_server/sqlite_ipc.py` 执行专项静态 AST 审计
       （零 `print()`、零 `sys.stdout` 访问、仅允许标准库与 `.config`/`.errors` 单向依赖）；
     - 核验 `src/civ5_agent_console/mcp_server/__init__.py` 未重导出或隐式导入 `sqlite_ipc`。
  2. 阶段 2（`pytest` 单测与集成测试）：运行 `tests/m2/test_sqlite_ipc.py` 全部测试。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m2s2_tests.py
    python Civ5AgentBridge/tests/run_m2s2_tests.py --filter split
    python Civ5AgentBridge/tests/run_m2s2_tests.py -k "not busy"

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
TEST_FILE = PROJECT_ROOT / "tests" / "m2" / "test_sqlite_ipc.py"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
MCP_SERVER_DIR = SRC_ROOT / "mcp_server"
SQLITE_IPC_FILE = MCP_SERVER_DIR / "sqlite_ipc.py"
MCP_INIT_FILE = MCP_SERVER_DIR / "__init__.py"

FORBIDDEN_IMPORT_ROOTS = frozenset({"mcp", "pydantic", "httpx", "anyio"})
FORBIDDEN_MCP_SUBMODULES = frozenset(
    {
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
ALLOWED_ABS_MCP_IMPORTS = frozenset(
    {
        "civ5_agent_console.mcp_server.config",
        "civ5_agent_console.mcp_server.errors",
    }
)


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
    """判断绝对或相对模块名是否指向不允许的 `mcp_server` 同级子模块。"""
    parts = [part for part in module_name.split(".") if part]
    if not parts:
        return False
    if parts[0] == "civ5_agent_console" and len(parts) >= 3 and parts[1] == "mcp_server":
        return parts[2] in FORBIDDEN_MCP_SUBMODULES
    return parts[0] in FORBIDDEN_MCP_SUBMODULES


def _is_allowed_sqlite_ipc_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `sqlite_ipc.py` 导入是否严格满足 M2-R01 单向依赖白名单。"""
    if is_relative:
        return module_name in {"config", "errors"}

    root = module_name.split(".")[0]
    if root in FORBIDDEN_IMPORT_ROOTS or _is_forbidden_mcp_target(module_name):
        return False
    if root in sys.stdlib_module_names:
        return True
    return module_name in ALLOWED_ABS_MCP_IMPORTS


def _audit_sqlite_ipc_ast() -> list[str]:
    """静态审计 `sqlite_ipc.py` 与 `mcp_server/__init__.py` 边界隔离。"""
    violations: list[str] = []

    if not SQLITE_IPC_FILE.is_file():
        return [f"缺少目标源文件: {SQLITE_IPC_FILE}"]

    tree = ast.parse(SQLITE_IPC_FILE.read_text(encoding="utf-8"), filename=str(SQLITE_IPC_FILE))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"sqlite_ipc.py:{node.lineno} 禁止调用 print()")
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
            and node.attr == "stdout"
        ):
            violations.append(f"sqlite_ipc.py:{node.lineno} 禁止访问 sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if not _is_allowed_sqlite_ipc_import(alias.name):
                    violations.append(f"sqlite_ipc.py:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            if node.level > 0:
                if node.level != 1 or not _is_allowed_sqlite_ipc_import(mod_name, is_relative=True):
                    violations.append(
                        f"sqlite_ipc.py:{node.lineno} 禁止相对导入 level={node.level} module={mod_name!r}"
                    )
            elif not _is_allowed_sqlite_ipc_import(mod_name):
                violations.append(f"sqlite_ipc.py:{node.lineno} 禁止从 {mod_name} 导入")

    if MCP_INIT_FILE.is_file():
        init_tree = ast.parse(MCP_INIT_FILE.read_text(encoding="utf-8"), filename=str(MCP_INIT_FILE))
        for node in ast.walk(init_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if "sqlite_ipc" in alias.name:
                        violations.append(f"__init__.py:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                names_str = ",".join(alias.name for alias in node.names)
                if "sqlite_ipc" in mod_name or "sqlite_ipc" in names_str:
                    violations.append(
                        f"__init__.py:{node.lineno} 禁止从 {mod_name!r} 导入 {names_str!r}"
                    )
    else:
        violations.append(f"缺少 mcp_server/__init__.py: {MCP_INIT_FILE}")

    return violations


def _run_stage1_checks() -> tuple[int, int]:
    """阶段 1：环境依赖与 `sqlite_ipc.py` 静态 AST 审计。返回 (通过数, 失败数)。"""
    print("—— 阶段 1：环境依赖与 sqlite_ipc 静态 AST 审计 ——")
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
        "pytest_asyncio",
        "civ5_agent_console.mcp_server.sqlite_ipc",
    ):
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", "ok")
            _record(f"导入 {mod_name}", True, f"version={ver}" if ver != "ok" else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    violations = _audit_sqlite_ipc_ast()
    _record(
        "C-01 静态 AST 零 print() / 零 sys.stdout / 单向依赖白名单审计",
        not violations,
        "sqlite_ipc.py + mcp_server/__init__.py" if not violations else "; ".join(violations),
    )

    return passed, failed


def _run_stage2_pytest(filter_expr: str | None, extra_args: list[str]) -> int:
    """阶段 2：在 `.venv` 中执行 M2S2 pytest 测试套件。"""
    print("\n—— 阶段 2：pytest 单测与集成测试 ——")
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

    parser = argparse.ArgumentParser(description="M2S2 独立一键验收脚本")
    parser.add_argument("--filter", "-k", dest="filter_expr", default=None, help="pytest -k 用例过滤表达式")
    args, extra_args = parser.parse_known_args(argv)

    print(f"M2S2 验收入口（Python: {sys.executable}）")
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
