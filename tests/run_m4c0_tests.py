# -*- coding: utf-8 -*-
"""M4-C0（前置契约与环境基线）多阶段一键验收测试运行器。

做什么：
    自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，默认 100% 离线依次执行：
    1. 阶段 1（环境依赖、零 `fakes/` 禁令、静态 AST 隔离审计与干净子进程零急切加载）：
       - 核验 Python >= 3.14 及 `pydantic` v2、`langgraph`、`langgraph-checkpoint-sqlite`、
         `PIL.Image`、`pytest` 可用并打印实测版本；
       - 核验不存在 `tests/m4/fakes/` 跨子包共享替身目录；
       - 核验 M4-C0 测试文件清单（S1~S4 渐进执行；传入 `--strict-all` 时强制 4 份齐全）；
       - 静态 AST 审计已存在的 `schemas/{orchestrator,jev,events}.py` 与 `orchestrator/{__init__,ports}.py`；
       - 干净子进程执行轻量导入探针，核验顶层 `__all__` 零泄露及 `sys.modules` 零急切加载；
    2. 阶段 2（M4-C0 `pytest` 单元测试与 SQLite 冒烟套件）：
       按固定顺序执行已就绪的 `tests/m4/test_m4c0_*.py` 文件（支持 `-k / --filter` 与透传参数）；
    3. 可选阶段 3（仅显式传入 `--with-regression` 时启用）：
       依次以独立子进程运行 `run_m2_tests.py`、`run_m3_tests.py`、`run_m4p1_tests.py`、`run_m4p2_tests.py`
       验证上游全量历史测试零回归。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m4c0_tests.py
    python Civ5AgentBridge/tests/run_m4c0_tests.py -k "ast"
    python Civ5AgentBridge/tests/run_m4c0_tests.py --strict-all
    python Civ5AgentBridge/tests/run_m4c0_tests.py --with-regression

退出码：
    0 = 所选全部检查与测试通过
    1 = 存在静态审计失败或测试用例失败
    2 = `.venv` 缺失、必需测试文件缺失或运行器自身异常
"""

from __future__ import annotations

import argparse
import ast
import importlib
import importlib.metadata
import os
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_ROOT / ".venv"
TESTS_DIR = PROJECT_ROOT / "tests"
M4_TESTS_DIR = TESTS_DIR / "m4"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
SCHEMAS_DIR = SRC_ROOT / "schemas"
ORCHESTRATOR_DIR = SRC_ROOT / "orchestrator"

M4C0_PYTEST_FILES: tuple[Path, ...] = (
    M4_TESTS_DIR / "test_m4c0_env_and_ast.py",
    M4_TESTS_DIR / "test_m4c0_orchestrator_schemas.py",
    M4_TESTS_DIR / "test_m4c0_jev_and_events_schemas.py",
    M4_TESTS_DIR / "test_m4c0_ports_and_sqlite_smoke.py",
)

M4C0_SCHEMA_FILES: tuple[str, ...] = ("orchestrator.py", "jev.py", "events.py")
M4C0_ORCHESTRATOR_FILES: tuple[str, ...] = ("__init__.py", "ports.py")

REGRESSION_RUNNERS: tuple[tuple[str, Path], ...] = (
    ("M2 (Schemas + MCP Server)", TESTS_DIR / "run_m2_tests.py"),
    ("M3 (LLM Gateway)", TESTS_DIR / "run_m3_tests.py"),
    ("M4-P1 (Path Preview)", TESTS_DIR / "run_m4p1_tests.py"),
    ("M4-P2 (Multimodal & Dual-Track Tools)", TESTS_DIR / "run_m4p2_tests.py"),
)

EAGER_IMPORT_BANNED_MODULES: tuple[str, ...] = (
    "langgraph",
    "aiosqlite",
    "mcp",
    "openai",
    "httpx",
    "PIL",
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.llm_gateway",
)

SCHEMA_FORBIDDEN_ROOTS: frozenset[str] = frozenset(
    {
        "mcp",
        "sqlite3",
        "asyncio",
        "httpx",
        "anyio",
        "openai",
        "langgraph",
        "PIL",
        "textual",
        "tests",
    }
)
SCHEMA_FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.llm_gateway",
    "civ5_agent_console.orchestrator",
    "civ5_agent_console.cli_console",
)
PORT_FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.llm_gateway",
    "civ5_agent_console.orchestrator.foundation",
    "civ5_agent_console.orchestrator.game_adapter",
    "civ5_agent_console.orchestrator.agent_graph",
    "civ5_agent_console.orchestrator.control_plane",
    "civ5_agent_console.cli_console",
)
PORT_FORBIDDEN_ROOTS: frozenset[str] = frozenset(
    {
        "textual",
        "fastapi",
        "flask",
        "django",
        "streamlit",
        "gradio",
        "tests",
        "mcp",
        "openai",
        "httpx",
        "PIL",
        "aiosqlite",
    }
)


def _configure_stdio() -> None:
    """在非 TTY 管道环境下将标准输出/错误流切至 UTF-8，避免 Windows GBK 编码异常。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            is_utf8 = (stream.encoding or "").lower().replace("-", "") == "utf8"
            if not stream.isatty() and not is_utf8:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _find_venv_python() -> Path | None:
    """定位 `Civ5AgentBridge/.venv` 内的 Python 解释器路径。"""
    for candidate in (VENV_DIR / "Scripts" / "python.exe", VENV_DIR / "bin" / "python"):
        if candidate.is_file():
            return candidate
    return None


def _in_target_venv() -> bool:
    """判断当前进程是否已运行在目标 `Civ5AgentBridge/.venv` 虚拟环境中。"""
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def _utf8_env() -> dict[str, str]:
    """返回确保子进程使用 UTF-8 I/O 的环境变量副本。"""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _collect_type_checking_import_ids(tree: ast.AST) -> set[int]:
    """收集位于 `if TYPE_CHECKING:` 或 `if typing.TYPE_CHECKING:` 分支体内的导入节点 ID。"""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            test = node.test
            is_tc = (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
                isinstance(test, ast.Attribute)
                and isinstance(test.value, ast.Name)
                and test.value.id == "typing"
                and test.attr == "TYPE_CHECKING"
            )
            if is_tc:
                for stmt in node.body:
                    for sub in ast.walk(stmt):
                        if isinstance(sub, (ast.Import, ast.ImportFrom)):
                            ids.add(id(sub))
    return ids


def _matches_prefix(mod_name: str, prefixes: tuple[str, ...]) -> bool:
    """判断模块名是否精确匹配或属于任一前缀子包。"""
    return any(mod_name == p or mod_name.startswith(f"{p}.") for p in prefixes)


def _audit_m4c0_ast() -> tuple[int, list[str]]:
    """静态 AST 审计已存在的 `M4-C0` 共享 DTO 与抽象端口源码文件。

    返回：
        `(scanned_file_count, violation_messages)`。
    """
    violations: list[str] = []
    scanned = 0

    for rel_name in M4C0_SCHEMA_FILES:
        file_path = SCHEMAS_DIR / rel_name
        if not file_path.is_file():
            continue
        scanned += 1
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        if not ast.get_docstring(tree):
            violations.append(f"schemas/{rel_name}:1 缺少模块级中文 docstring")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                violations.append(f"schemas/{rel_name}:{node.lineno} 禁止调用 print()")
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "sys"
                and node.attr == "stdout"
            ):
                violations.append(f"schemas/{rel_name}:{node.lineno} 禁止访问 sys.stdout")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in SCHEMA_FORBIDDEN_ROOTS or _matches_prefix(
                        alias.name, SCHEMA_FORBIDDEN_PREFIXES
                    ):
                        violations.append(f"schemas/{rel_name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                mod_name = node.module or ""
                root = mod_name.split(".")[0] if mod_name else ""
                if root in SCHEMA_FORBIDDEN_ROOTS or _matches_prefix(
                    mod_name, SCHEMA_FORBIDDEN_PREFIXES
                ):
                    violations.append(f"schemas/{rel_name}:{node.lineno} 禁止从 {mod_name} 导入")

    orchestrator_init = ORCHESTRATOR_DIR / "__init__.py"
    if not orchestrator_init.is_file():
        violations.append(f"缺少编排器包骨架文件: {orchestrator_init}")

    for rel_name in M4C0_ORCHESTRATOR_FILES:
        file_path = ORCHESTRATOR_DIR / rel_name
        if not file_path.is_file():
            continue
        scanned += 1
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        tc_ids = _collect_type_checking_import_ids(tree)
        if not ast.get_docstring(tree):
            violations.append(f"orchestrator/{rel_name}:1 缺少模块级中文 docstring")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                violations.append(f"orchestrator/{rel_name}:{node.lineno} 禁止调用 print()")
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "sys"
                and node.attr == "stdout"
            ):
                violations.append(f"orchestrator/{rel_name}:{node.lineno} 禁止访问 sys.stdout")
            elif isinstance(node, ast.Import):
                in_tc = id(node) in tc_ids
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root == "langgraph":
                        if not in_tc:
                            violations.append(
                                f"orchestrator/{rel_name}:{node.lineno} langgraph 必须在 if TYPE_CHECKING: 内导入"
                            )
                    elif root in PORT_FORBIDDEN_ROOTS or _matches_prefix(
                        alias.name, PORT_FORBIDDEN_PREFIXES
                    ):
                        violations.append(
                            f"orchestrator/{rel_name}:{node.lineno} 禁止导入 {alias.name}"
                        )
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                in_tc = id(node) in tc_ids
                mod_name = node.module or ""
                root = mod_name.split(".")[0] if mod_name else ""
                if root == "langgraph":
                    if not in_tc:
                        violations.append(
                            f"orchestrator/{rel_name}:{node.lineno} langgraph 必须在 if TYPE_CHECKING: 内导入"
                        )
                elif root in PORT_FORBIDDEN_ROOTS or _matches_prefix(
                    mod_name, PORT_FORBIDDEN_PREFIXES
                ):
                    violations.append(
                        f"orchestrator/{rel_name}:{node.lineno} 禁止从 {mod_name} 导入"
                    )

    return scanned, violations


def _run_stage1_static_and_subprocess_audit(strict_all: bool) -> tuple[int, int]:
    """阶段 1：执行环境依赖探测、零 `fakes/` 核验、静态 AST 审计与干净子进程零急切加载验证。"""
    print("—— 阶段 1：环境依赖、静态 AST 隔离与干净子进程零急切加载审计 ——")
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

    # 1. Python 版本与核心依赖导入及版本探测
    _record(
        "Python >= 3.14",
        sys.version_info >= (3, 14),
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    )

    dep_probes: tuple[tuple[str, str, str], ...] = (
        ("pydantic", "pydantic", "BaseModel"),
        ("langgraph", "langgraph.graph", "StateGraph"),
        ("langgraph-checkpoint-sqlite", "langgraph.checkpoint.sqlite.aio", "AsyncSqliteSaver"),
        ("pillow", "PIL.Image", "open"),
        ("pytest", "pytest", "main"),
    )
    for dist_name, mod_name, attr_name in dep_probes:
        try:
            mod = importlib.import_module(mod_name)
            has_attr = hasattr(mod, attr_name)
            ver = importlib.metadata.version(dist_name)
            ok = has_attr and (ver.startswith("2.") if dist_name == "pydantic" else True)
            _record(f"依赖 {dist_name} ({mod_name}.{attr_name})", ok, f"version={ver}")
        except Exception as exc:
            _record(f"依赖 {dist_name} ({mod_name}.{attr_name})", False, str(exc))

    # 2. 零共享 fakes/ 禁令核验
    fakes_dir = M4_TESTS_DIR / "fakes"
    _record(
        "零共享 tests/m4/fakes/ 目录禁令（AC-03）",
        not fakes_dir.exists(),
        "未发现违禁目录" if not fakes_dir.exists() else f"存在违禁目录: {fakes_dir}",
    )

    # 3. 测试文件清单核验
    present_tests = [p for p in M4C0_PYTEST_FILES if p.is_file()]
    missing_tests = [p.name for p in M4C0_PYTEST_FILES if not p.is_file()]
    if strict_all:
        tests_ok = not missing_tests
        detail = (
            f"全部 {len(M4C0_PYTEST_FILES)} 份测试文件就绪"
            if tests_ok
            else f"严格模式缺失: {missing_tests}"
        )
    else:
        tests_ok = M4C0_PYTEST_FILES[0].is_file()
        detail = (
            f"已就绪 {len(present_tests)}/{len(M4C0_PYTEST_FILES)} 份"
            + (f"（待后续阶段落地: {missing_tests}）" if missing_tests else "（全部齐全）")
            if tests_ok
            else f"缺少基础测试文件: {M4C0_PYTEST_FILES[0].name}"
        )
    _record("M4-C0 测试文件清单核验", tests_ok, detail)

    # 4. 静态 AST 零循环依赖与零 print() 审计
    scanned, violations = _audit_m4c0_ast()
    _record(
        "M4-C0 静态 AST 隔离审计（AC-02）",
        not violations,
        f"扫描 {scanned} 个源码文件，零违规" if not violations else "; ".join(violations),
    )

    # 5. 干净子进程零急切加载探针
    import_targets = [
        "civ5_agent_console",
        "civ5_agent_console.schemas",
        "civ5_agent_console.orchestrator",
    ]
    if (ORCHESTRATOR_DIR / "ports.py").is_file():
        import_targets.append("civ5_agent_console.orchestrator.ports")

    probe_code = (
        "import importlib, sys\n"
        f"for m in {import_targets!r}: importlib.import_module(m)\n"
        "top = sys.modules['civ5_agent_console']\n"
        "assert top.__all__ == ['__version__'], f'top_all={top.__all__}'\n"
        f"banned = {EAGER_IMPORT_BANNED_MODULES!r}\n"
        "leaked = [m for m in sys.modules if any(m == b or m.startswith(b + '.') for b in banned)]\n"
        "assert not leaked, f'leaked={sorted(leaked)}'\n"
        "print('OK')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(PROJECT_ROOT),
        env=_utf8_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    _record(
        "干净子进程零急切加载核验（AC-03）",
        proc.returncode == 0 and "OK" in proc.stdout,
        f"导入 {len(import_targets)} 个模块，sys.modules 隔离干净"
        if proc.returncode == 0
        else (proc.stderr.strip() or proc.stdout.strip()),
    )

    return passed, failed


def _run_stage2_pytest(
    filter_expr: str | None,
    extra_args: list[str],
    strict_all: bool,
) -> tuple[int, float]:
    """阶段 2：在 `.venv` 中运行已就绪的 `M4-C0` pytest 测试套件。"""
    print("\n—— 阶段 2：M4-C0 pytest 单元测试与冒烟套件 ——")
    present_files = [p for p in M4C0_PYTEST_FILES if p.is_file()]
    missing_files = [p.name for p in M4C0_PYTEST_FILES if not p.is_file()]

    if not present_files or (strict_all and missing_files):
        print(
            f"  [错误] 缺少必需的 M4-C0 测试文件: {missing_files}",
            file=sys.stderr,
        )
        return 2, 0.0

    cmd = [sys.executable, "-m", "pytest", *(str(p) for p in present_files), "-v"]
    if filter_expr:
        cmd.extend(["-k", filter_expr])
    if extra_args:
        cmd.extend(extra_args)

    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=_utf8_env())
    return proc.returncode, time.perf_counter() - t0


def _run_stage3_regression() -> tuple[int, float]:
    """可选阶段 3：依次以独立子进程执行 M2 / M3 / M4-P1 / M4-P2 全量历史回归脚本。"""
    print("\n—— 阶段 3（可选）：上游全量历史回归（M2 / M3 / M4-P1 / M4-P2） ——")
    t0 = time.perf_counter()
    worst_code = 0

    for label, script_path in REGRESSION_RUNNERS:
        print(f"\n>>> 启动上游回归：{label} ({script_path.name})")
        if not script_path.is_file():
            print(f"  [错误] 回归脚本不存在: {script_path}", file=sys.stderr)
            worst_code = max(worst_code, 2)
            continue

        proc = subprocess.run(
            [sys.executable, str(script_path)],
            cwd=str(PROJECT_ROOT),
            env=_utf8_env(),
        )
        tag = "通过" if proc.returncode == 0 else "失败"
        print(f"<<< 上游回归 {label} [{tag}]（exit={proc.returncode}）")
        if proc.returncode >= 2:
            worst_code = 2
        elif proc.returncode != 0 and worst_code == 0:
            worst_code = 1

    return worst_code, time.perf_counter() - t0


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并按阶段编排 `M4-C0` 验收流程。"""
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

    parser = argparse.ArgumentParser(
        description="M4-C0（前置契约与环境基线）多阶段一键验收测试运行器",
    )
    parser.add_argument(
        "--filter",
        "-k",
        dest="filter_expr",
        default=None,
        help="透传给阶段 2 pytest -k 的用例过滤表达式",
    )
    parser.add_argument(
        "--with-regression",
        action="store_true",
        default=False,
        help="可选连跑 M2 / M3 / M4-P1 / M4-P2 全量历史回归脚本",
    )
    parser.add_argument(
        "--strict-all",
        action="store_true",
        default=False,
        help="强制要求 M4-C0 全部 4 份测试文件均已就绪（用于 S5 全量验收）",
    )
    args, extra_args = parser.parse_known_args(argv)

    print(f"M4-C0 前置契约与环境基线一键验收入口（Python: {sys.executable}）")

    s1_passed, s1_failed = _run_stage1_static_and_subprocess_audit(args.strict_all)
    s2_code, s2_elapsed = _run_stage2_pytest(args.filter_expr, extra_args, args.strict_all)

    s3_code = 0
    s3_elapsed = 0.0
    if args.with_regression:
        s3_code, s3_elapsed = _run_stage3_regression()

    print("\n================ M4-C0 验收汇总 ================")
    print(f"  阶段 1（环境依赖、AST 审计与零急切加载）：通过 {s1_passed} 项，失败 {s1_failed} 项")
    print(f"  阶段 2（M4-C0 pytest 套件）：exit={s2_code} ({s2_elapsed:.2f}s)")
    if args.with_regression:
        print(f"  阶段 3（上游全量历史回归）：exit={s3_code} ({s3_elapsed:.2f}s)")
    else:
        print("  阶段 3（上游全量历史回归）：默认跳过（可加 --with-regression 启用）")

    if s2_code >= 2 or s3_code >= 2:
        return 2
    if s1_failed > 0 or s2_code != 0 or s3_code != 0:
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[异常] M4-C0 测试运行器内部错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
