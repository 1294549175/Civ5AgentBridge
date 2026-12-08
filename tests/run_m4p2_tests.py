# -*- coding: utf-8 -*-
"""
M4-P2（多模型网关多模态输入与双轨工具协议）离线全量回归一键验收入口。

做什么：
    自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，默认 100% 离线依次执行：
    1. 阶段 1（环境依赖、M4-P2 测试文件清单、静态 AST 依赖边界审计与轻量导入核验）：
       - 核验 Python >= 3.14、`pydantic` v2 与 `pytest` 可用；
       - 核验阶段 1~4 全部 4 个离线测试文件齐全；
       - 静态 AST 审计 `src/civ5_agent_console/llm_gateway/*.py`：零 `mcp_server`、
         零 `orchestrator`、零 `tests.*` 导入，且非 `cli.py` 零 `print()`/`sys.stdout`；
       - 干净子进程执行 `import civ5_agent_console.llm_gateway`，核验 M4-P2 新增导出符号
         （含 `MockScriptedStep`、`build_step_envelope_schema`、`unpack_envelope_to_response_parts`）
         且零急切加载 `openai`/`httpx`/`cli`/实体驱动；
    2. 阶段 2（M4-P2 全量离线 pytest 套件）：
       依次运行以下全部 4 个测试文件：
       - `tests/m4/test_p2_stage1_contracts_and_envelope.py`（共享契约、网关与 JSON 信封）
       - `tests/m4/test_p2_stage2_openai_multimodal_and_tools.py`（OpenAI 兼容 API 多模态与双轨工具）
       - `tests/m4/test_p2_stage3_agy_cli.py`（`agy` CLI 统一 stdin、隔离门禁与增量续聊）
       - `tests/m4/test_p2_llm_multimodal_and_tools.py`（Mock 脚本队列与跨驱动四轨同构集成）
    3. 可选阶段 3（仅显式传入 `--with-m3-regression` 时启用）：
       以独立子进程连跑 `tests/run_m3_tests.py` 验证 M3 全量零回归。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m4p2_tests.py
    python Civ5AgentBridge/tests/run_m4p2_tests.py -k "mock_scripted"
    python Civ5AgentBridge/tests/run_m4p2_tests.py --with-m3-regression

退出码：
    0 = 所选全部检查与测试通过
    1 = 存在静态检查或测试用例失败
    2 = `.venv` 缺失、测试文件缺失或运行器自身异常
"""

from __future__ import annotations

import argparse
import ast
import importlib
import os
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_ROOT / ".venv"
TESTS_DIR = PROJECT_ROOT / "tests"
M4_TESTS_DIR = TESTS_DIR / "m4"
LLM_GATEWAY_DIR = PROJECT_ROOT / "src" / "civ5_agent_console" / "llm_gateway"
M3_RUNNER_SCRIPT = TESTS_DIR / "run_m3_tests.py"

M4P2_PYTEST_FILES: tuple[Path, ...] = (
    M4_TESTS_DIR / "test_p2_stage1_contracts_and_envelope.py",
    M4_TESTS_DIR / "test_p2_stage2_openai_multimodal_and_tools.py",
    M4_TESTS_DIR / "test_p2_stage3_agy_cli.py",
    M4_TESTS_DIR / "test_p2_llm_multimodal_and_tools.py",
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


def _utf8_env() -> dict[str, str]:
    """返回确保子进程使用 UTF-8 I/O 的环境变量副本。"""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _audit_m4p2_ast() -> tuple[int, list[str]]:
    """静态 AST 审计 `llm_gateway/` 全包依赖边界与无污染红线。"""
    py_files = sorted(LLM_GATEWAY_DIR.glob("*.py"))
    if not py_files:
        return 0, [f"未找到 llm_gateway 源码目录: {LLM_GATEWAY_DIR}"]

    violations: list[str] = []
    banned_segments = ("mcp_server", "orchestrator")

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        allow_stdout = py_file.name == "cli.py"

        for node in ast.walk(tree):
            if (
                not allow_stdout
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止调用 print()")
            elif (
                not allow_stdout
                and isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "sys"
                and node.attr == "stdout"
            ):
                violations.append(f"{py_file.name}:{node.lineno} 禁止直接访问 sys.stdout")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root == "tests" or any(seg in alias.name for seg in banned_segments):
                        violations.append(f"{py_file.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod_name = node.module or ""
                root = mod_name.split(".")[0] if mod_name else ""
                names = [alias.name for alias in node.names]
                if (
                    root == "tests"
                    or any(seg in mod_name for seg in banned_segments)
                    or any(any(seg in name for seg in banned_segments) for name in names)
                ):
                    violations.append(f"{py_file.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}")

    return len(py_files), violations


def _run_stage1_static_and_import() -> tuple[int, int]:
    """阶段 1：环境依赖、测试清单、静态 AST 边界审计与轻量导入核验。"""
    print("—— 阶段 1：环境依赖、静态 AST 边界审计与轻量导入核验 ——")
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

    # 1. Python 版本与基础依赖
    _record(
        "Python >= 3.14",
        sys.version_info >= (3, 14),
        f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    )
    for mod_name in ("pydantic", "pytest"):
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", "")
            ok = (ver.split(".")[0] == "2") if mod_name == "pydantic" else True
            _record(f"导入 {mod_name}", ok, f"version={ver}" if ver else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    # 2. M4-P2 四份离线测试文件清单核验
    missing_tests = [p.name for p in M4P2_PYTEST_FILES if not p.is_file()]
    _record(
        "M4-P2 四阶段离线测试文件齐全",
        not missing_tests,
        f"共 {len(M4P2_PYTEST_FILES)} 份测试文件就绪"
        if not missing_tests
        else f"缺失: {missing_tests}",
    )

    # 3. 静态 AST 依赖边界审计
    scanned, violations = _audit_m4p2_ast()
    _record(
        "llm_gateway 全包静态 AST 边界审计（零 mcp_server/orchestrator/tests 导入）",
        not violations,
        f"扫描 {scanned} 个源码文件，零违规" if not violations else "; ".join(violations),
    )

    # 4. 干净子进程轻量导入核验
    probe_code = (
        "import sys, civ5_agent_console.llm_gateway as lg, civ5_agent_console.schemas.llm as s; "
        "lg_exports = ('LLMGateway', 'DeterministicMockProvider', 'MockScriptedStep', "
        "'MockStepPredicate', 'build_step_envelope_schema', 'unpack_envelope_to_response_parts'); "
        "s_exports = ('ImageAttachmentDTO', 'LLMMessageDTO', 'ToolSpecDTO', 'ToolCallDTO'); "
        "missing_lg = [e for e in lg_exports if not hasattr(lg, e) or e not in lg.__all__]; "
        "missing_s = [e for e in s_exports if not hasattr(s, e) or e not in s.__all__]; "
        "banned = [m for m in ('openai', 'httpx', "
        "'civ5_agent_console.llm_gateway.cli', "
        "'civ5_agent_console.llm_gateway.agy_provider', "
        "'civ5_agent_console.llm_gateway.openai_api_provider') if m in sys.modules]; "
        "assert not missing_lg, f'missing_lg={missing_lg}'; "
        "assert not missing_s, f'missing_s={missing_s}'; "
        "assert not banned, f'banned={banned}'; "
        "print('OK')"
    )
    proc_import = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(PROJECT_ROOT),
        env=_utf8_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    _record(
        "干净子进程轻量导入（导出完整且零急切加载 openai/httpx/实体驱动）",
        proc_import.returncode == 0 and "OK" in proc_import.stdout,
        "导出完整且 sys.modules 隔离干净"
        if proc_import.returncode == 0
        else (proc_import.stderr.strip() or proc_import.stdout.strip()),
    )

    return passed, failed


def _run_stage2_pytest(filter_expr: str | None, extra_args: list[str]) -> tuple[int, float]:
    """阶段 2：在 `.venv` 中执行 M4-P2 全部 4 份离线 pytest 测试套件。"""
    print("\n—— 阶段 2：M4-P2 全量离线 pytest 套件（阶段 1 ~ 阶段 4） ——")
    missing = [str(p) for p in M4P2_PYTEST_FILES if not p.is_file()]
    if missing:
        print(f"  [错误] 缺少目标测试文件: {missing}", file=sys.stderr)
        return 2, 0.0

    cmd = [sys.executable, "-m", "pytest", *(str(p) for p in M4P2_PYTEST_FILES), "-v"]
    if filter_expr:
        cmd.extend(["-k", filter_expr])
    if extra_args:
        cmd.extend(extra_args)

    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=_utf8_env())
    return proc.returncode, time.perf_counter() - t0


def _run_optional_m3_regression() -> tuple[int, float]:
    """可选阶段 3：调用 `tests/run_m3_tests.py` 验证 M3 历史用例零回归。"""
    print("\n—— 阶段 3（可选）：M3 全量历史回归（run_m3_tests.py） ——")
    if not M3_RUNNER_SCRIPT.is_file():
        print(f"  [错误] M3 回归入口脚本不存在: {M3_RUNNER_SCRIPT}", file=sys.stderr)
        return 2, 0.0

    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(M3_RUNNER_SCRIPT)],
        cwd=str(PROJECT_ROOT),
        env=_utf8_env(),
    )
    return proc.returncode, time.perf_counter() - t0


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并编排 M4-P2 全量离线回归。"""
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
        description="M4-P2（多模型网关多模态与双轨工具协议）离线全量回归一键入口",
    )
    parser.add_argument(
        "--filter",
        "-k",
        dest="filter_expr",
        default=None,
        help="透传给阶段 2 pytest -k 的用例过滤表达式",
    )
    parser.add_argument(
        "--with-m3-regression",
        action="store_true",
        default=False,
        help="可选连跑 tests/run_m3_tests.py 验证 M3 全部历史用例零回归",
    )
    args, extra_args = parser.parse_known_args(argv)

    print(f"M4-P2 全量离线回归验收入口（Python: {sys.executable}）")

    s1_passed, s1_failed = _run_stage1_static_and_import()
    s2_code, s2_elapsed = _run_stage2_pytest(args.filter_expr, extra_args)

    s3_code = 0
    s3_elapsed = 0.0
    if args.with_m3_regression:
        s3_code, s3_elapsed = _run_optional_m3_regression()

    print("\n================ M4-P2 离线回归汇总 ================")
    print(f"  阶段 1（环境、静态 AST 审计与轻量导入）：通过 {s1_passed} 项，失败 {s1_failed} 项")
    print(f"  阶段 2（M4-P2 四阶段 pytest 套件）：exit={s2_code} ({s2_elapsed:.2f}s)")
    if args.with_m3_regression:
        print(f"  阶段 3（M3 全量历史回归）：exit={s3_code} ({s3_elapsed:.2f}s)")
    else:
        print("  阶段 3（M3 全量历史回归）：默认跳过（可加 --with-m3-regression 或单独运行 run_m3_tests.py）")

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
        print(f"[异常] M4-P2 测试运行器内部错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
