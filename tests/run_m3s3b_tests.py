# -*- coding: utf-8 -*-
"""
M3S3 赛道 B（`OpenAICompatibleApiProvider`）独立一键自动化验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，依次执行两阶段离线检查：
  1. 阶段 1（环境依赖、S3B 模块清单与静态 AST 红线审计）：
     - 核验 Python >= 3.14、`pydantic` v2、`openai.AsyncOpenAI`、`httpx.AsyncClient` 与 `pytest` 可用；
     - 核验 `openai_api_provider.py` 已落地、可导入且导出 `OpenAICompatibleApiProvider`；
     - 静态 AST 审计 `openai_api_provider.py`：零 `mcp_server` 导入、零 `tests.*` 导入、
       零 `agy_provider` 导入、零 `print()`/`sys.stdout`、非 docstring 字面量零 `--agent`；
     - 核验 `llm_gateway/__init__.py` 保持轻量导入（未急切导入 `openai`/`httpx`）；
  2. 阶段 2（`pytest` 离线单元测试）：运行 `tests/m3/test_openai_api_provider.py` 全部用例。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m3s3b_tests.py
    python Civ5AgentBridge/tests/run_m3s3b_tests.py --filter stream_options
    python Civ5AgentBridge/tests/run_m3s3b_tests.py -k "health_check"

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
TEST_FILE = PROJECT_ROOT / "tests" / "m3" / "test_openai_api_provider.py"
LLM_GATEWAY_DIR = PROJECT_ROOT / "src" / "civ5_agent_console" / "llm_gateway"
PROVIDER_FILE = LLM_GATEWAY_DIR / "openai_api_provider.py"
INIT_FILE = LLM_GATEWAY_DIR / "__init__.py"

S3B_FORBIDDEN_IMPORT_ROOTS = frozenset({"tests"})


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
    for candidate in (VENV_DIR / "Scripts" / "python.exe", VENV_DIR / "bin" / "python"):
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
    """收集模块、类、函数与异步函数首个 docstring 常量节点 ID。"""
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


def _audit_s3b_ast() -> list[str]:
    """静态 AST 审计 `openai_api_provider.py` 与 `llm_gateway/__init__.py`。返回违规消息列表。"""
    if not PROVIDER_FILE.is_file():
        return [f"缺失目标模块文件: {PROVIDER_FILE}"]

    violations: list[str] = []
    forbidden_flag = "-" * 2 + "agent"

    tree = ast.parse(PROVIDER_FILE.read_text(encoding="utf-8"), filename=str(PROVIDER_FILE))
    docstring_ids = _collect_docstring_node_ids(tree)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"{PROVIDER_FILE.name}:{node.lineno} 禁止调用 print()")
        elif _is_sys_stdout_attr(node):
            violations.append(f"{PROVIDER_FILE.name}:{node.lineno} 禁止直接访问 sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if (
                    root in S3B_FORBIDDEN_IMPORT_ROOTS
                    or "mcp_server" in alias.name
                    or "agy_provider" in alias.name
                ):
                    violations.append(f"{PROVIDER_FILE.name}:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            root = mod_name.split(".")[0] if mod_name else ""
            names = [alias.name for alias in node.names]
            if (
                root in S3B_FORBIDDEN_IMPORT_ROOTS
                or "mcp_server" in mod_name
                or "agy_provider" in mod_name
                or any("mcp_server" in name or "agy_provider" in name for name in names)
            ):
                violations.append(
                    f"{PROVIDER_FILE.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}"
                )
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstring_ids
            and forbidden_flag in node.value
        ):
            violations.append(f"{PROVIDER_FILE.name}:{node.lineno} 代码字面量包含禁止参数")

    if INIT_FILE.is_file():
        init_tree = ast.parse(INIT_FILE.read_text(encoding="utf-8"), filename=str(INIT_FILE))
        for node in ast.walk(init_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in {"openai", "httpx"}:
                        violations.append(f"__init__.py:{node.lineno} 禁止急切导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                names = [alias.name for alias in node.names]
                if (
                    mod_name.split(".")[0] in {"openai", "httpx"}
                    or "openai_api_provider" in mod_name
                    or "openai_api_provider" in names
                ):
                    violations.append(
                        f"__init__.py:{node.lineno} 禁止急切导入 {mod_name} ({names})"
                    )

    return violations


def _run_stage1_checks() -> tuple[int, int]:
    """阶段 1：环境依赖、S3B 模块清单与静态 AST 红线审计。返回 (通过数, 失败数)。"""
    print("—— 阶段 1：环境依赖、S3B 模块清单与静态 AST 红线审计 ——")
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

    for mod_name, attr_name in (
        ("pydantic", None),
        ("openai", "AsyncOpenAI"),
        ("httpx", "AsyncClient"),
        ("pytest", None),
    ):
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", "")
            if mod_name == "pydantic":
                ok = ver.split(".")[0] == "2"
                _record(f"导入 {mod_name}", ok, f"version={ver}")
            elif attr_name is not None:
                ok = hasattr(mod, attr_name)
                _record(f"导入 {mod_name}.{attr_name}", ok, f"version={ver}" if ver else "ok")
            else:
                _record(f"导入 {mod_name}", True, f"version={ver}" if ver else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    try:
        mod = importlib.import_module("civ5_agent_console.llm_gateway.openai_api_provider")
        exported = getattr(mod, "__all__", None)
        ok = (
            isinstance(exported, list)
            and "OpenAICompatibleApiProvider" in exported
            and hasattr(mod, "OpenAICompatibleApiProvider")
        )
        _record(
            "S3B 核心模块 openai_api_provider.py",
            ok,
            f"exports={exported}" if ok else "缺少 OpenAICompatibleApiProvider 导出",
        )
    except Exception as exc:
        _record("S3B 核心模块 openai_api_provider.py", False, str(exc))

    violations = _audit_s3b_ast()
    _record(
        "A-01 S3B 静态 AST 零耦合与红线审计",
        not violations,
        "openai_api_provider.py 与 __init__.py 零违规" if not violations else "; ".join(violations),
    )

    return passed, failed


def _run_stage2_pytest(filter_expr: str | None, extra_args: list[str]) -> int:
    """阶段 2：在 `.venv` 中执行 S3B pytest 离线单元测试。"""
    print("\n—— 阶段 2：S3B pytest 离线单元测试 ——")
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
    """主入口：自动切入 `.venv` 并依次执行 S3B 两阶段离线验收。"""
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
        reexec_cmd = [
            str(venv_python),
            str(Path(__file__).resolve()),
            *(argv if argv is not None else sys.argv[1:]),
        ]
        return subprocess.run(reexec_cmd).returncode

    parser = argparse.ArgumentParser(description="M3S3 赛道 B（OpenAI 兼容 API）独立一键验收脚本")
    parser.add_argument("--filter", "-k", dest="filter_expr", default=None, help="pytest -k 用例过滤表达式")
    args, extra_args = parser.parse_known_args(argv)

    print(f"M3S3-B 验收入口（Python: {sys.executable}）")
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
