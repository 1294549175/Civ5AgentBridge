# -*- coding: utf-8 -*-
"""
M3S1（共享 LLM DTO 契约、多源配置、脱敏异常与工程底座）独立一键自动化验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，依次执行两阶段检查：
  1. 阶段 1（环境依赖、配置清单与静态红线审计）：
     - 核验 Python >= 3.14、`openai.AsyncOpenAI`、`httpx.AsyncClient`、`pydantic` v2、
       `pytest` 与 `civ5_agent_console.llm_gateway` 可正常导入；
     - 核验 `pyproject.toml` 声明了 `openai>=1.60`、`httpx>=0.27`、`civ5-llm` 入口与 `tests/m3`；
     - 静态 AST 审计 `llm_gateway/*.py`（零 `mcp_server` 导入、零 `print()`/`sys.stdout`、
       非 docstring 字面量零 `--agent`）以及 `schemas/llm.py`（若已创建则检查零耦合）；
  2. 阶段 2（`pytest` 契约单测）：运行 `tests/m3/test_llm_schemas_and_config.py` 全部单元测试。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m3s1_tests.py
    python Civ5AgentBridge/tests/run_m3s1_tests.py --filter ast
    python Civ5AgentBridge/tests/run_m3s1_tests.py -k "pyproject"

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
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_ROOT / ".venv"
PYPROJECT_FILE = PROJECT_ROOT / "pyproject.toml"
TEST_FILE = PROJECT_ROOT / "tests" / "m3" / "test_llm_schemas_and_config.py"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
LLM_GATEWAY_DIR = SRC_ROOT / "llm_gateway"
SCHEMAS_LLM_FILE = SRC_ROOT / "schemas" / "llm.py"

SCHEMAS_FORBIDDEN_ROOTS = frozenset({"openai", "httpx", "mcp", "sqlite3", "asyncio", "anyio"})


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


def _collect_docstring_node_ids(tree: ast.AST) -> set[int]:
    """收集模块、类、函数与异步函数首个 docstring 常量节点 ID，避免将红线说明误报为代码参数。"""
    docstring_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr):
                expr_val = body[0].value
                if isinstance(expr_val, ast.Constant) and isinstance(expr_val.value, str):
                    docstring_ids.add(id(expr_val))
    return docstring_ids


def _is_sys_stdout_attr(node: ast.AST) -> bool:
    """判断 AST 节点是否为 `sys.stdout` 属性访问。"""
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
        and node.attr == "stdout"
    )


def _is_allowed_schemas_llm_import(
    module_name: str,
    *,
    level: int = 0,
    imported_names: list[str] | None = None,
) -> bool:
    """校验 `schemas/llm.py` 的导入是否仅限标准库、`pydantic` 与同包 `.common` / `.schemas`。"""
    if level > 0:
        if level != 1:
            return False
        if module_name == "common":
            return True
        if module_name == "" and imported_names is not None:
            return all(name == "common" for name in imported_names)
        return False

    root = module_name.split(".")[0]
    if root in SCHEMAS_FORBIDDEN_ROOTS:
        return False
    if module_name == "civ5_agent_console.mcp_server" or module_name.startswith("civ5_agent_console.mcp_server."):
        return False
    if module_name == "civ5_agent_console.llm_gateway" or module_name.startswith("civ5_agent_console.llm_gateway."):
        return False
    if module_name in {"civ5_agent_console.schemas", "civ5_agent_console.schemas.common"}:
        return True
    if module_name == "civ5_agent_console" and imported_names is not None:
        return all(name == "schemas" for name in imported_names)
    return root == "pydantic" or root in sys.stdlib_module_names


def _audit_llm_gateway_ast() -> tuple[int, list[str]]:
    """静态 AST 审计 `llm_gateway/*.py`。返回 (扫描文件数, 违规消息列表)。"""
    py_files = sorted(LLM_GATEWAY_DIR.glob("*.py")) if LLM_GATEWAY_DIR.is_dir() else []
    if not py_files:
        return 0, [f"未找到 llm_gateway 目录或 .py 文件: {LLM_GATEWAY_DIR}"]

    violations: list[str] = []
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        docstring_ids = _collect_docstring_node_ids(tree)
        # D-05 / M3S4-SYNC-05 特批：仅对终端诊断 CLI（cli.py）豁免 print()/sys.stdout 审计
        allow_stdout = py_file.name == "cli.py"
        for node in ast.walk(tree):
            if (
                not allow_stdout
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止调用 print()")
            elif not allow_stdout and _is_sys_stdout_attr(node):
                violations.append(f"{py_file.name}:{node.lineno} 禁止直接访问 sys.stdout")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if "mcp_server" in alias.name:
                        violations.append(f"{py_file.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                names = [alias.name for alias in node.names]
                if "mcp_server" in mod_name or any("mcp_server" in name for name in names):
                    violations.append(f"{py_file.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}")
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstring_ids
                and "--agent" in node.value
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止在代码字面量中出现 '--agent'")

    return len(py_files), violations


def _audit_schemas_llm_ast() -> tuple[bool, list[str]]:
    """若 `schemas/llm.py` 已存在则执行 AST 零耦合审计。返回 (文件是否存在, 违规消息列表)。"""
    if not SCHEMAS_LLM_FILE.is_file():
        return False, []

    tree = ast.parse(SCHEMAS_LLM_FILE.read_text(encoding="utf-8"), filename=str(SCHEMAS_LLM_FILE))
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"llm.py:{node.lineno} 禁止调用 print()")
        elif _is_sys_stdout_attr(node):
            violations.append(f"llm.py:{node.lineno} 禁止直接访问 sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if not _is_allowed_schemas_llm_import(alias.name):
                    violations.append(f"llm.py:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            names = [alias.name for alias in node.names]
            if not _is_allowed_schemas_llm_import(mod_name, level=node.level, imported_names=names):
                violations.append(f"llm.py:{node.lineno} 禁止从 {mod_name} 导入 {names}")

    return True, violations


def _run_stage1_checks() -> tuple[int, int]:
    """阶段 1：环境依赖、配置清单与静态红线审计。返回 (通过数, 失败数)。"""
    print("—— 阶段 1：环境依赖、配置清单与静态红线审计 ——")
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
    for mod_name, attr_name in (
        ("openai", "AsyncOpenAI"),
        ("httpx", "AsyncClient"),
        ("pydantic", None),
        ("pytest", None),
        ("civ5_agent_console.llm_gateway", "__all__"),
    ):
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", "")
            if mod_name == "pydantic":
                ok = ver.split(".")[0] == "2"
                _record(f"导入 {mod_name}", ok, f"version={ver}")
            elif attr_name is not None:
                ok = hasattr(mod, attr_name)
                detail = f"version={ver}" if ver else f"has {attr_name}"
                _record(f"导入 {mod_name}.{attr_name}", ok, detail)
            else:
                _record(f"导入 {mod_name}", True, f"version={ver}" if ver else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    # 3. pyproject.toml 关键声明检查
    try:
        pyproject_data = tomllib.loads(PYPROJECT_FILE.read_text(encoding="utf-8"))
        project = pyproject_data.get("project", {})
        deps = project.get("dependencies", [])
        scripts = project.get("scripts", {})
        testpaths = pyproject_data.get("tool", {}).get("pytest", {}).get("ini_options", {}).get("testpaths")
        missing_items: list[str] = []
        if "openai>=1.60" not in deps:
            missing_items.append("dependencies缺少openai>=1.60")
        if "httpx>=0.27" not in deps:
            missing_items.append("dependencies缺少httpx>=0.27")
        if scripts.get("civ5-llm") != "civ5_agent_console.llm_gateway.cli:main":
            missing_items.append("scripts缺少civ5-llm")
        if not isinstance(testpaths, list) or testpaths[:2] != ["tests/m2", "tests/m3"]:
            missing_items.append(f"testpaths不匹配:{testpaths}")
        _record(
            "A-01 pyproject.toml 依赖/脚本/testpaths 核验",
            not missing_items,
            "openai>=1.60, httpx>=0.27, civ5-llm, testpaths=[tests/m2, tests/m3]"
            if not missing_items
            else "; ".join(missing_items),
        )
    except Exception as exc:
        _record("A-01 pyproject.toml 依赖/脚本/testpaths 核验", False, str(exc))

    # 4. 静态 AST 红线审计
    gw_count, gw_violations = _audit_llm_gateway_ast()
    _record(
        "A-02 llm_gateway 静态 AST 零耦合与红线审计",
        not gw_violations,
        f"扫描 {gw_count} 个文件" if not gw_violations else "; ".join(gw_violations),
    )

    schemas_exists, schemas_violations = _audit_schemas_llm_ast()
    if schemas_exists:
        _record(
            "A-02 schemas/llm.py 静态 AST 零耦合审计",
            not schemas_violations,
            "零违规" if not schemas_violations else "; ".join(schemas_violations),
        )
    else:
        _record(
            "A-02 schemas/llm.py 静态 AST 零耦合审计",
            True,
            "WP1 阶段文件尚未创建，待 WP2 激活",
        )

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

    parser = argparse.ArgumentParser(description="M3S1 独立一键验收脚本")
    parser.add_argument("--filter", "-k", dest="filter_expr", default=None, help="pytest -k 用例过滤表达式")
    args, extra_args = parser.parse_known_args(argv)

    print(f"M3S1 验收入口（Python: {sys.executable}）")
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
