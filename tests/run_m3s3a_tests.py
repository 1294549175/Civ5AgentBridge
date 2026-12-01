# -*- coding: utf-8 -*-
"""
M3S3 赛道 A（`AgyCliProvider`）独立一键自动化验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，默认执行严格离线两阶段检查：
  1. 阶段 1（环境依赖、S3A 模块清单与静态 AST 红线审计）：
     - 核验 Python >= 3.14、`pydantic` v2 与 `pytest` 可用；
     - 核验 `src/civ5_agent_console/llm_gateway/agy_provider.py` 已落地且导出 `AgyCliProvider`；
     - 静态 AST 审计 `agy_provider.py`：零 `openai` / `httpx` / `mcp_server` / `tests.*` 导入、
       零 `print()` / `sys.stdout`、非 docstring 字面量零自定义智能体参数；
  2. 阶段 2（`pytest` 离线集成测试）：运行 `tests/m3/test_agy_provider.py` 全部用例；
  3. 阶段 3（可选 `--live-agy` 实机冒烟，默认关闭）：调用真实 `agy` CLI 执行 `health_check()`
     与一次轻量流式文本生成，验证真实环境端到端连通性。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m3s3a_tests.py
    python Civ5AgentBridge/tests/run_m3s3a_tests.py --filter fallback
    python Civ5AgentBridge/tests/run_m3s3a_tests.py -k "health_check"
    python Civ5AgentBridge/tests/run_m3s3a_tests.py --live-agy

退出码：
    0 = 所选阶段全部通过
    1 = 阶段 1 检查、阶段 2 pytest 或可选阶段 3 实机冒烟失败
    2 = `.venv` 缺失或测试运行器自身异常
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import importlib
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_ROOT / ".venv"
TEST_FILE = PROJECT_ROOT / "tests" / "m3" / "test_agy_provider.py"
AGY_PROVIDER_FILE = PROJECT_ROOT / "src" / "civ5_agent_console" / "llm_gateway" / "agy_provider.py"

S3A_FORBIDDEN_IMPORT_ROOTS = frozenset({"openai", "httpx", "tests"})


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


def _audit_s3a_ast() -> tuple[int, list[str]]:
    """静态 AST 审计 `agy_provider.py`。返回 `(扫描文件数, 违规消息列表)`。"""
    if not AGY_PROVIDER_FILE.is_file():
        return 0, [f"未找到 S3A 核心文件: {AGY_PROVIDER_FILE}"]

    violations: list[str] = []
    forbidden_flag = "-" * 2 + "agent"

    tree = ast.parse(AGY_PROVIDER_FILE.read_text(encoding="utf-8"), filename=str(AGY_PROVIDER_FILE))
    docstring_ids = _collect_docstring_node_ids(tree)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "print":
                violations.append(f"{AGY_PROVIDER_FILE.name}:{node.lineno} 禁止调用 print()")
        elif _is_sys_stdout_attr(node):
            violations.append(f"{AGY_PROVIDER_FILE.name}:{node.lineno} 禁止直接访问 sys.stdout")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in S3A_FORBIDDEN_IMPORT_ROOTS or "mcp_server" in alias.name:
                    violations.append(
                        f"{AGY_PROVIDER_FILE.name}:{node.lineno} 禁止导入 {alias.name}"
                    )
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            root = mod_name.split(".")[0] if mod_name else ""
            names = [alias.name for alias in node.names]
            if (
                root in S3A_FORBIDDEN_IMPORT_ROOTS
                or "mcp_server" in mod_name
                or any("mcp_server" in name for name in names)
            ):
                violations.append(
                    f"{AGY_PROVIDER_FILE.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}"
                )
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstring_ids
            and forbidden_flag in node.value
        ):
            violations.append(f"{AGY_PROVIDER_FILE.name}:{node.lineno} 代码字面量包含禁止参数")

    return 1, violations


def _run_stage1_checks() -> tuple[int, int]:
    """阶段 1：环境依赖、S3A 模块导入与静态 AST 红线审计。返回 `(通过数, 失败数)`。"""
    print("—— 阶段 1：环境依赖、S3A 模块清单与静态 AST 审计 ——")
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

    for mod_name in ("pydantic", "pytest"):
        try:
            mod = importlib.import_module(mod_name)
            ver = getattr(mod, "__version__", "")
            ok = (ver.split(".")[0] == "2") if mod_name == "pydantic" else True
            _record(f"导入 {mod_name}", ok, f"version={ver}" if ver else "ok")
        except Exception as exc:
            _record(f"导入 {mod_name}", False, str(exc))

    if not AGY_PROVIDER_FILE.is_file():
        _record("S3A 核心模块 agy_provider.py", False, f"文件缺失: {AGY_PROVIDER_FILE}")
    else:
        try:
            mod = importlib.import_module("civ5_agent_console.llm_gateway.agy_provider")
            exported = getattr(mod, "__all__", None)
            has_cls = hasattr(mod, "AgyCliProvider")
            ok = isinstance(exported, list) and "AgyCliProvider" in exported and has_cls
            _record(
                "S3A 核心模块 agy_provider.py",
                ok,
                f"exports={exported}" if ok else "缺少 AgyCliProvider 或 __all__",
            )
        except Exception as exc:
            _record("S3A 核心模块 agy_provider.py", False, str(exc))

    scanned_count, violations = _audit_s3a_ast()
    _record(
        "A-01 S3A 静态 AST 零耦合与红线审计",
        not violations,
        f"扫描 {scanned_count} 个文件，零违规" if not violations else "; ".join(violations),
    )

    return passed, failed


def _run_stage2_pytest(filter_expr: str | None, extra_args: list[str]) -> int:
    """阶段 2：在 `.venv` 中执行 S3A pytest 离线集成测试。"""
    print("\n—— 阶段 2：S3A pytest 离线集成测试 ——")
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


async def _execute_live_agy_smoke(
    *,
    model: str | None,
    timeout_sec: float,
) -> tuple[bool, str]:
    """执行真实 `agy` CLI 探活与一次轻量流式文本生成冒烟。"""
    from civ5_agent_console.llm_gateway.agy_provider import AgyCliProvider
    from civ5_agent_console.llm_gateway.base import LLMGenerateRequest
    from civ5_agent_console.llm_gateway.config import AgyProfileConfig
    from civ5_agent_console.llm_gateway.errors import redact_secrets
    from civ5_agent_console.llm_gateway.prompt_workspace import PromptWorkspaceBuilder
    from civ5_agent_console.schemas.llm import StreamEvent

    with tempfile.TemporaryDirectory(prefix="civ5_m3s3a_live_") as tmp_dir:
        profile = AgyProfileConfig(
            profile_id="agy:live-smoke",
            model=model or "default",
            prompt_injection_mode="RULE_WORKSPACE",
            timeout_sec=timeout_sec,
            allow_mcp_tools_default=False,
        )
        provider = AgyCliProvider(
            profile,
            workspace_builder=PromptWorkspaceBuilder(Path(tmp_dir) / "workspaces"),
        )
        try:
            health = await provider.health_check(timeout_sec=min(15.0, timeout_sec))
            print(
                f"  [探活] available={health.available}, latency_ms={health.latency_ms}, "
                f"detail={redact_secrets(health.detail)}"
            )
            if not health.available:
                return False, f"health_check 失败: {health.error_code} - {redact_secrets(health.detail)}"

            stream_chunks = 0

            async def _on_event(_evt: StreamEvent) -> None:
                nonlocal stream_chunks
                stream_chunks += 1

            req = LLMGenerateRequest(
                role_tier="TIER3_EXECUTOR",
                prompt="请仅回复英文单词 OK，不要附加任何其他字符。",
                system_prompt="你是简洁的连通性测试助手。",
                effort="low",
                enable_thinking=False,
                timeout_sec=timeout_sec,
            )
            resp = await provider.generate(req, on_stream_event=_on_event)
            preview = redact_secrets(resp.text.strip().replace("\n", " "))[:120]
            print(
                f"  [生成] latency_ms={resp.latency_ms}, chunks={stream_chunks}, "
                f"tokens={resp.meta.usage.total_tokens}, preview={preview!r}"
            )
            if not resp.text.strip():
                return False, "实机生成返回空文本"
            return True, f"实机冒烟通过（latency_ms={resp.latency_ms}）"
        except Exception as exc:
            return False, f"实机冒烟异常: {type(exc).__name__}: {redact_secrets(str(exc))}"
        finally:
            await provider.aclose()


def _run_stage3_live_agy(*, model: str | None, timeout_sec: float) -> int:
    """阶段 3（可选）：触发真实 `agy` CLI 冒烟校验。返回退出码（0=通过，1=失败）。"""
    print("\n—— 阶段 3（可选）：真实 agy CLI 实机冒烟 ——")
    ok, summary = asyncio.run(_execute_live_agy_smoke(model=model, timeout_sec=timeout_sec))
    if ok:
        print(f"  [通过] {summary}")
        return 0
    print(f"  [失败] {summary}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并依次执行默认两阶段离线验收（可选阶段 3 实机冒烟）。"""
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

    parser = argparse.ArgumentParser(description="M3S3 赛道 A（AgyCliProvider）独立一键验收脚本")
    parser.add_argument(
        "--filter",
        "-k",
        dest="filter_expr",
        default=None,
        help="pytest -k 用例过滤表达式",
    )
    parser.add_argument(
        "--live-agy",
        action="store_true",
        default=False,
        help="可选启用阶段 3：调用本机真实 agy CLI 执行探活与轻量流式生成冒烟（默认关闭，严格离线）",
    )
    parser.add_argument(
        "--live-model",
        default=None,
        help="仅配合 --live-agy 使用：指定实机冒烟模型名（默认跟随 agy CLI 默认模型）",
    )
    parser.add_argument(
        "--live-timeout",
        type=float,
        default=45.0,
        help="仅配合 --live-agy 使用：实机冒烟单次超时秒数（默认 45.0）",
    )
    args, extra_args = parser.parse_known_args(argv)

    print(f"M3S3-S3A 验收入口（Python: {sys.executable}）")
    s1_passed, s1_failed = _run_stage1_checks()
    s2_code = _run_stage2_pytest(args.filter_expr, extra_args)
    s3_code = 0
    if args.live_agy:
        s3_code = _run_stage3_live_agy(model=args.live_model, timeout_sec=args.live_timeout)

    print("\n—— 汇总 ——")
    print(f"  阶段 1 检查：通过 {s1_passed} 项，失败 {s1_failed} 项")
    print(f"  阶段 2 pytest 退出码：{s2_code}")
    if args.live_agy:
        print(f"  阶段 3 --live-agy 实机冒烟退出码：{s3_code}")

    if s2_code >= 2:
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
        print(f"[异常] 测试运行器内部错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
