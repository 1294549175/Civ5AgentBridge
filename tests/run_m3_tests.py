# -*- coding: utf-8 -*-
"""模块 3（多模型统一网关 `llm_gateway`）多阶段子进程隔离总回归验收入口。

做什么：
    自动定位并切换至 `Civ5AgentBridge/.venv`，默认 100% 离线依次执行以下多阶段验收：
    1. 阶段 1（前序子模块子进程隔离回归，可通过 `--skip-subsuites` 跳过）：
       依次以独立子进程运行 `run_m3s1_tests.py`、`run_m3s2_tests.py`、
       `run_m3s3a_tests.py`、`run_m3s3b_tests.py`；
    2. 阶段 2（M3-S4 静态 AST 审计、轻量导入与 CLI 入口核验 — `A-01`）：
       - 静态 AST 扫描 `router.py`、`gateway.py`、`__init__.py`、`cli.py`、`__main__.py`：
         核验零 `mcp_server`/`tests.*`/`openai`/`httpx` 导入、零非 docstring 禁止参数、
         零具体驱动 `isinstance` 硬编码，且非 `cli.py` 文件零 `print()`/`sys.stdout`；
       - 干净子进程执行 `import civ5_agent_console.llm_gateway`，核验导出 `ModelRouter`、
         `LLMGateway`、`create_default_gateway` 且零加载 `openai`/`httpx`/`cli`/实体驱动；
       - 核验 `civ5-llm --help` 与 `python -m civ5_agent_console.llm_gateway --help` 退出码 `0`；
    3. 阶段 3（M3-S4 `pytest` 离线单元测试）：
       子进程执行 `pytest tests/m3/test_router_gateway_cli.py -v`；
    4. 阶段 4（可选网关级实机冒烟，默认跳过）：
       仅当显式传入 `--live-agy` 或 `--live-api <profile_id>` 时，子进程调用
       `tests/m3/live_llm_smoke.py` 并汇总结果。

运行方式（任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m3_tests.py
    python Civ5AgentBridge/tests/run_m3_tests.py --skip-subsuites -k "router"
    python Civ5AgentBridge/tests/run_m3_tests.py --live-agy
    python Civ5AgentBridge/tests/run_m3_tests.py --live-api api:deepseek --config path/to/llm.json

退出码：
    0 = 所选必选阶段（及可选实机阶段）全部通过
    1 = 任一阶段检查或测试失败
    2 = `.venv` 缺失或运行器自身异常
"""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_ROOT / ".venv"
TESTS_DIR = PROJECT_ROOT / "tests"
LLM_GATEWAY_DIR = PROJECT_ROOT / "src" / "civ5_agent_console" / "llm_gateway"

SUBSUITE_SCRIPTS: tuple[tuple[str, Path], ...] = (
    ("M3-S1 (Schemas/Config/Errors)", TESTS_DIR / "run_m3s1_tests.py"),
    ("M3-S2 (Base/Registry/Workspace/Mock)", TESTS_DIR / "run_m3s2_tests.py"),
    ("M3-S3A (AgyCliProvider)", TESTS_DIR / "run_m3s3a_tests.py"),
    ("M3-S3B (OpenAICompatibleApiProvider)", TESTS_DIR / "run_m3s3b_tests.py"),
)

S4_TEST_FILE = TESTS_DIR / "m3" / "test_router_gateway_cli.py"
LIVE_SMOKE_SCRIPT = TESTS_DIR / "m3" / "live_llm_smoke.py"

S4_AUDIT_FILES: tuple[str, ...] = (
    "router.py",
    "gateway.py",
    "__init__.py",
    "cli.py",
    "__main__.py",
)

CONCRETE_PROVIDER_CLASS_NAMES: frozenset[str] = frozenset(
    {
        "AgyCliProvider",
        "OpenAICompatibleApiProvider",
        "DeterministicMockProvider",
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
    for candidate in (VENV_DIR / "Scripts" / "python.exe", VENV_DIR / "bin" / "python"):
        if candidate.is_file():
            return candidate
    return None


def _find_venv_cli_exe() -> Path | None:
    """定位 `.venv` 内安装的 `civ5-llm` 控制台脚本路径。"""
    for candidate in (VENV_DIR / "Scripts" / "civ5-llm.exe", VENV_DIR / "bin" / "civ5-llm"):
        if candidate.is_file():
            return candidate
    return None


def _in_target_venv() -> bool:
    """判断当前进程是否已运行在目标 `Civ5AgentBridge/.venv` 中。"""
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


def _node_mentions_concrete_provider(node: ast.AST) -> str | None:
    """检查 `isinstance()` 第二参数表达式中是否引用了具体 Provider 驱动类名。"""
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id in CONCRETE_PROVIDER_CLASS_NAMES:
            return child.id
        if isinstance(child, ast.Attribute) and child.attr in CONCRETE_PROVIDER_CLASS_NAMES:
            return child.attr
    return None


def _audit_m3s4_ast() -> list[str]:
    """静态 AST 审计 M3-S4 全部 5 个核心源码文件（`A-01` / `M3-R02` / `M3-R03`）。"""
    violations: list[str] = []
    forbidden_flag = "-" * 2 + "agent"

    for rel_name in S4_AUDIT_FILES:
        file_path = LLM_GATEWAY_DIR / rel_name
        if not file_path.is_file():
            violations.append(f"缺失目标文件: {file_path}")
            continue

        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        docstring_ids = _collect_docstring_node_ids(tree)
        allow_stdout = rel_name == "cli.py"

        # 各文件专属禁止导入子模块名
        forbidden_submods: set[str] = {"mcp_server", "agy_provider", "openai_api_provider"}
        if rel_name in {"router.py", "gateway.py"}:
            forbidden_submods.update({"mock_provider", "cli"})
        elif rel_name == "__init__.py":
            forbidden_submods.add("cli")
        elif rel_name == "cli.py":
            forbidden_submods.add("mock_provider")

        for node in ast.walk(tree):
            if (
                not allow_stdout
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                violations.append(f"{rel_name}:{node.lineno} 禁止调用 print()")
            elif not allow_stdout and _is_sys_stdout_attr(node):
                violations.append(f"{rel_name}:{node.lineno} 禁止直接访问 sys.stdout")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in {"tests", "openai", "httpx"} or any(
                        sub in alias.name for sub in forbidden_submods
                    ):
                        violations.append(f"{rel_name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                root = mod_name.split(".")[0] if mod_name else ""
                names = [alias.name for alias in node.names]
                if (
                    root in {"tests", "openai", "httpx"}
                    or any(sub in mod_name for sub in forbidden_submods)
                    or any(
                        any(sub == name or sub in name for sub in forbidden_submods)
                        for name in names
                    )
                ):
                    violations.append(
                        f"{rel_name}:{node.lineno} 禁止从 {mod_name} 导入 {names}"
                    )
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "isinstance"
                and len(node.args) >= 2
            ):
                hit = _node_mentions_concrete_provider(node.args[1])
                if hit is not None:
                    violations.append(
                        f"{rel_name}:{node.lineno} 禁止具体驱动硬编码分支 isinstance(..., {hit})"
                    )
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstring_ids
                and forbidden_flag in node.value
            ):
                violations.append(f"{rel_name}:{node.lineno} 代码字面量包含禁止参数")

    return violations


def _run_stage1_subsuites() -> list[tuple[str, int, float]]:
    """阶段 1：依次以独立子进程执行 M3-S1 ~ M3-S3B 离线验收脚本。"""
    print("—— 阶段 1：前序子模块（M3-S1 ~ M3-S3B）子进程隔离回归 ——")
    results: list[tuple[str, int, float]] = []
    env = _utf8_env()

    for label, script_path in SUBSUITE_SCRIPTS:
        print(f"\n>>> 启动子套件：{label} ({script_path.name})")
        if not script_path.is_file():
            print(f"  [失败] 子套件脚本不存在: {script_path}", file=sys.stderr)
            results.append((label, 2, 0.0))
            continue

        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, str(script_path)],
            cwd=str(PROJECT_ROOT),
            env=env,
        )
        elapsed = time.perf_counter() - t0
        status_tag = "通过" if proc.returncode == 0 else "失败"
        print(f"<<< 子套件 {label} [{status_tag}]（exit={proc.returncode}, {elapsed:.2f}s）")
        results.append((label, proc.returncode, elapsed))

    return results


def _run_stage2_s4_static_and_import() -> tuple[int, int]:
    """阶段 2：M3-S4 静态 AST 审计、干净子进程轻量导入与 CLI 入口核验。"""
    print("\n—— 阶段 2：M3-S4 静态 AST 审计、轻量导入与 CLI 入口核验（A-01） ——")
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

    # 1. 静态 AST 审计
    violations = _audit_m3s4_ast()
    _record(
        "M3-S4 五文件静态 AST 红线审计",
        not violations,
        f"共审计 {len(S4_AUDIT_FILES)} 个文件，零违规"
        if not violations
        else "; ".join(violations),
    )

    # 2. 干净子进程轻量导入验证
    probe_code = (
        "import sys, civ5_agent_console.llm_gateway as lg; "
        "exports = ('ModelRouter', 'LLMGateway', 'create_default_gateway'); "
        "missing = [e for e in exports if not hasattr(lg, e) or e not in lg.__all__]; "
        "banned = [m for m in ('openai', 'httpx', "
        "'civ5_agent_console.llm_gateway.cli', "
        "'civ5_agent_console.llm_gateway.agy_provider', "
        "'civ5_agent_console.llm_gateway.openai_api_provider') if m in sys.modules]; "
        "assert not missing, f'missing={missing}'; "
        "assert not banned, f'banned={banned}'; "
        "print('OK')"
    )
    env = _utf8_env()
    proc_import = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    _record(
        "干净子进程轻量导入（零加载 openai/httpx/cli/实体驱动）",
        proc_import.returncode == 0 and "OK" in proc_import.stdout,
        "导出完整且 sys.modules 隔离干净"
        if proc_import.returncode == 0
        else (proc_import.stderr.strip() or proc_import.stdout.strip()),
    )

    # 3. `python -m civ5_agent_console.llm_gateway --help`
    proc_mod = subprocess.run(
        [sys.executable, "-m", "civ5_agent_console.llm_gateway", "--help"],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    _record(
        "模块入口 python -m civ5_agent_console.llm_gateway --help",
        proc_mod.returncode == 0 and "models" in proc_mod.stdout and "smoke" in proc_mod.stdout,
        "exit=0" if proc_mod.returncode == 0 else proc_mod.stderr.strip(),
    )

    # 4. `civ5-llm --help` 控制台脚本入口
    cli_exe = _find_venv_cli_exe()
    if cli_exe is None:
        _record("控制台脚本入口 civ5-llm --help", False, "未在 .venv 中找到 civ5-llm 可执行入口")
    else:
        proc_cli = subprocess.run(
            [str(cli_exe), "--help"],
            cwd=str(PROJECT_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        _record(
            "控制台脚本入口 civ5-llm --help",
            proc_cli.returncode == 0 and "models" in proc_cli.stdout and "smoke" in proc_cli.stdout,
            f"{cli_exe.name} exit=0" if proc_cli.returncode == 0 else proc_cli.stderr.strip(),
        )

    return passed, failed


def _run_stage3_s4_pytest(filter_expr: str | None, extra_args: list[str]) -> int:
    """阶段 3：在 `.venv` 子进程中执行 M3-S4 离线 pytest 测试套件。"""
    print("\n—— 阶段 3：M3-S4 pytest 离线单元测试 ——")
    if not S4_TEST_FILE.is_file():
        print(f"  [错误] 测试文件不存在: {S4_TEST_FILE}", file=sys.stderr)
        return 2

    cmd = [sys.executable, "-m", "pytest", str(S4_TEST_FILE), "-v"]
    if filter_expr:
        cmd.extend(["-k", filter_expr])
    if extra_args:
        cmd.extend(extra_args)

    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=_utf8_env())
    return proc.returncode


def _run_stage4_live_smoke(
    *,
    live_agy: bool,
    live_api: str | None,
    agy_model: str | None,
    config_path: str | None,
    timeout_sec: float,
) -> int:
    """阶段 4（可选）：调用 `tests/m3/live_llm_smoke.py` 执行网关级实机冒烟。"""
    print("\n—— 阶段 4（可选）：网关级实机冒烟（live_llm_smoke.py） ——")
    if not LIVE_SMOKE_SCRIPT.is_file():
        print(f"  [错误] 实机冒烟脚本不存在: {LIVE_SMOKE_SCRIPT}", file=sys.stderr)
        return 2

    cmd = [sys.executable, str(LIVE_SMOKE_SCRIPT), "--timeout", str(timeout_sec)]
    if config_path:
        cmd.extend(["--config", config_path])
    if live_agy:
        cmd.append("--live-agy")
    if agy_model:
        cmd.extend(["--agy-model", agy_model])
    if live_api:
        cmd.extend(["--live-api", live_api])

    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=_utf8_env())
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并编排模块 3 多阶段总回归。"""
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

    parser = argparse.ArgumentParser(
        description="模块 3（多模型统一网关）多阶段子进程隔离总回归验收入口（默认 100% 离线）",
    )
    parser.add_argument(
        "--filter",
        "-k",
        dest="filter_expr",
        default=None,
        help="仅作用于阶段 3（M3-S4）的 pytest -k 用例过滤表达式",
    )
    parser.add_argument(
        "--skip-subsuites",
        action="store_true",
        default=False,
        help="跳过阶段 1 前序子模块（M3-S1 ~ M3-S3B）回归，仅运行 M3-S4 阶段",
    )
    parser.add_argument(
        "--live-agy",
        action="store_true",
        default=False,
        help="可选启用阶段 4：透传至 live_llm_smoke.py 执行真实 Antigravity CLI 端到端冒烟",
    )
    parser.add_argument(
        "--live-api",
        dest="live_api",
        default=None,
        metavar="PROFILE_ID",
        help="可选启用阶段 4：透传至 live_llm_smoke.py 执行指定 OpenAI 兼容 API Profile 冒烟",
    )
    parser.add_argument(
        "--agy-model",
        dest="agy_model",
        default=None,
        help="仅配合 --live-agy 使用：可选覆写 Antigravity 模型名称",
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        default=None,
        help="仅配合阶段 4 实机冒烟使用：显式指定网关 JSON 配置文件路径",
    )
    parser.add_argument(
        "--live-timeout",
        type=float,
        default=45.0,
        help="仅配合阶段 4 实机冒烟使用：单次实机调用超时秒数（默认 45.0）",
    )
    args, extra_args = parser.parse_known_args(argv)

    print(f"模块 3 总回归验收入口（Python: {sys.executable}）")

    # 阶段 1
    s1_results: list[tuple[str, int, float]] = []
    if args.skip_subsuites:
        print("—— 阶段 1：已按 --skip-subsuites 跳过前序子模块回归 ——")
    else:
        s1_results = _run_stage1_subsuites()

    # 阶段 2
    s2_passed, s2_failed = _run_stage2_s4_static_and_import()

    # 阶段 3
    s3_code = _run_stage3_s4_pytest(args.filter_expr, extra_args)

    # 阶段 4（可选）
    run_live = bool(args.live_agy or args.live_api)
    s4_code = 0
    if run_live:
        s4_code = _run_stage4_live_smoke(
            live_agy=bool(args.live_agy),
            live_api=args.live_api,
            agy_model=args.agy_model,
            config_path=args.config_path,
            timeout_sec=args.live_timeout,
        )

    print("\n================ 模块 3 总回归汇总 ================")
    if args.skip_subsuites:
        print("  阶段 1（M3-S1 ~ M3-S3B）：已跳过")
    else:
        for label, code, elapsed in s1_results:
            tag = "通过" if code == 0 else f"失败(exit={code})"
            print(f"  阶段 1 | {label}: {tag} ({elapsed:.2f}s)")
    print(f"  阶段 2（M3-S4 静态审计与轻量导入）：通过 {s2_passed} 项，失败 {s2_failed} 项")
    print(f"  阶段 3（M3-S4 pytest 单元测试）：exit={s3_code}")
    if run_live:
        print(f"  阶段 4（可选实机冒烟）：exit={s4_code}")
    else:
        print("  阶段 4（可选实机冒烟）：默认跳过（严格离线）")

    s1_failed = any(code != 0 for _, code, _ in s1_results)
    if s3_code >= 2 or s4_code >= 2:
        return 2
    if s1_failed or s2_failed > 0 or s3_code != 0 or s4_code != 0:
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[异常] 模块 3 总回归运行器内部错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
