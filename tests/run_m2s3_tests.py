# -*- coding: utf-8 -*-
"""
M2S3（快照存储层与全工具离线 MOCK 沙盘）独立一键自动化验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，依次执行两阶段检查：
  1. 阶段 1（环境依赖与静态 AST 审计）：
     - 核验 Python >= 3.14、`pytest`、`pydantic`、`civ5_agent_console.mcp_server.snapshot_store`
       （以及 `mock_sandbox.py` 存在时的 `civ5_agent_console.mcp_server.mock_sandbox`）可正常导入；
     - 对 `snapshot_store.py`（及存在时的 `mock_sandbox.py`）执行专项静态 AST 审计
       （零 `print()`、零 `sys.stdout` 访问、严格遵循 M2-R01 单向依赖白名单）；
     - 核验 `src/civ5_agent_console/mcp_server/__init__.py` 未重导出或隐式导入
       `snapshot_store` 或 `mock_sandbox`。
  2. 阶段 2（`pytest` 单测与集成测试）：
     运行 `tests/m2/test_mock_sandbox_and_snapshots.py` 全部测试。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m2s3_tests.py
    python Civ5AgentBridge/tests/run_m2s3_tests.py --filter hydrate
    python Civ5AgentBridge/tests/run_m2s3_tests.py -k "not atomic"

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
TEST_FILE = PROJECT_ROOT / "tests" / "m2" / "test_mock_sandbox_and_snapshots.py"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
MCP_SERVER_DIR = SRC_ROOT / "mcp_server"
SNAPSHOT_STORE_FILE = MCP_SERVER_DIR / "snapshot_store.py"
MOCK_SANDBOX_FILE = MCP_SERVER_DIR / "mock_sandbox.py"
MCP_INIT_FILE = MCP_SERVER_DIR / "__init__.py"

FORBIDDEN_IMPORT_ROOTS = frozenset({"mcp", "sqlite3", "asyncio", "httpx", "anyio"})
FORBIDDEN_MCP_SUBMODULES_BASE = frozenset(
    {
        "sqlite_ipc",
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


def _is_schemas_module(module_name: str) -> bool:
    """判断模块名是否为 `civ5_agent_console.schemas` 或其子模块。"""
    return module_name == "civ5_agent_console.schemas" or module_name.startswith(
        "civ5_agent_console.schemas."
    )


def _is_allowed_snapshot_store_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `snapshot_store.py` 导入是否严格满足 M2-R01 单向依赖白名单。"""
    if is_relative:
        return module_name in {"config", "errors"}

    root = module_name.split(".")[0]
    if root in FORBIDDEN_IMPORT_ROOTS:
        return False
    if root in sys.stdlib_module_names:
        return True
    if module_name == "pydantic" or module_name.startswith("pydantic."):
        return True
    if _is_schemas_module(module_name):
        return True
    return module_name in {
        "civ5_agent_console.mcp_server.config",
        "civ5_agent_console.mcp_server.errors",
    }


def _is_allowed_mock_sandbox_import(module_name: str, *, is_relative: bool = False) -> bool:
    """校验 `mock_sandbox.py` 导入是否严格满足 M2-R01 单向依赖白名单。"""
    if is_relative:
        return module_name in {"errors", "snapshot_store"} or module_name.startswith("_mock_v2_")

    root = module_name.split(".")[0]
    if root in FORBIDDEN_IMPORT_ROOTS:
        return False
    if root in sys.stdlib_module_names:
        return True
    if _is_schemas_module(module_name):
        return True
    if module_name.startswith("civ5_agent_console.mcp_server._mock_v2_"):
        return True
    return module_name in {
        "civ5_agent_console.mcp_server.errors",
        "civ5_agent_console.mcp_server.snapshot_store",
    }


def _audit_module_ast(
    file_path: Path,
    *,
    label: str,
    import_checker: object,
) -> list[str]:
    """对指定 M2S3 源文件执行 AST 审计（零 `print()`、零 `sys.stdout`、白名单导入）。"""
    violations: list[str] = []
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"{label}:{node.lineno} 禁止调用 print()")
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
            and node.attr == "stdout"
        ):
            violations.append(f"{label}:{node.lineno} 禁止访问 sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if not import_checker(alias.name, is_relative=False):  # type: ignore[operator]
                    violations.append(f"{label}:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            if node.level > 0:
                if node.level != 1 or not import_checker(mod_name, is_relative=True):  # type: ignore[operator]
                    violations.append(
                        f"{label}:{node.lineno} 禁止相对导入 level={node.level} module={mod_name!r}"
                    )
            elif not import_checker(mod_name, is_relative=False):  # type: ignore[operator]
                violations.append(f"{label}:{node.lineno} 禁止从 {mod_name} 导入")

    return violations


def _audit_m2s3_ast() -> list[str]:
    """静态审计 `snapshot_store.py`、（存在时的）`mock_sandbox.py` 与 `mcp_server/__init__.py`。"""
    violations: list[str] = []

    if not SNAPSHOT_STORE_FILE.is_file():
        violations.append(f"缺少目标源文件: {SNAPSHOT_STORE_FILE}")
    else:
        violations.extend(
            _audit_module_ast(
                SNAPSHOT_STORE_FILE,
                label="snapshot_store.py",
                import_checker=_is_allowed_snapshot_store_import,
            )
        )

    if MOCK_SANDBOX_FILE.is_file():
        violations.extend(
            _audit_module_ast(
                MOCK_SANDBOX_FILE,
                label="mock_sandbox.py",
                import_checker=_is_allowed_mock_sandbox_import,
            )
        )

    if MCP_INIT_FILE.is_file():
        init_tree = ast.parse(MCP_INIT_FILE.read_text(encoding="utf-8"), filename=str(MCP_INIT_FILE))
        for node in ast.walk(init_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if "snapshot_store" in alias.name or "mock_sandbox" in alias.name:
                        violations.append(f"__init__.py:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                names_str = ",".join(alias.name for alias in node.names)
                if (
                    "snapshot_store" in mod_name
                    or "snapshot_store" in names_str
                    or "mock_sandbox" in mod_name
                    or "mock_sandbox" in names_str
                ):
                    violations.append(
                        f"__init__.py:{node.lineno} 禁止从 {mod_name!r} 导入 {names_str!r}"
                    )
    else:
        violations.append(f"缺少 mcp_server/__init__.py: {MCP_INIT_FILE}")

    return violations


def _run_stage1_checks() -> tuple[int, int]:
    """阶段 1：环境依赖与 M2S3 静态 AST 审计。返回 (通过数, 失败数)。"""
    print("—— 阶段 1：环境依赖与 M2S3 静态 AST 审计 ——")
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

    modules_to_check = [
        "pytest",
        "pydantic",
        "civ5_agent_console.mcp_server.snapshot_store",
    ]
    if MOCK_SANDBOX_FILE.is_file():
        modules_to_check.append("civ5_agent_console.mcp_server.mock_sandbox")

    for mod_name in modules_to_check:
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", "ok")
            _record(f"导入 {mod_name}", True, f"version={ver}" if ver != "ok" else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    violations = _audit_m2s3_ast()
    audited_targets = ["snapshot_store.py"]
    if MOCK_SANDBOX_FILE.is_file():
        audited_targets.append("mock_sandbox.py")
    audited_targets.append("mcp_server/__init__.py")
    _record(
        "S3-01 静态 AST 零 print() / 零 sys.stdout / 单向依赖白名单审计",
        not violations,
        " + ".join(audited_targets) if not violations else "; ".join(violations),
    )

    return passed, failed


def _run_stage2_pytest(filter_expr: str | None, extra_args: list[str]) -> int:
    """阶段 2：在 `.venv` 中执行 M2S3 pytest 测试套件。"""
    print("\n—— 阶段 2：pytest 单元测试 ——")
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

    parser = argparse.ArgumentParser(description="M2S3 独立一键验收脚本")
    parser.add_argument("--filter", "-k", dest="filter_expr", default=None, help="pytest -k 用例过滤表达式")
    args, extra_args = parser.parse_known_args(argv)

    print(f"M2S3 验收入口（Python: {sys.executable}）")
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
