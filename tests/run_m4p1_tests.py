# -*- coding: utf-8 -*-
"""
M4-P1（BNW 单单位理想路线与 ETA）离线全量回归一键验收入口。

做什么：自动定位并切换至仓库独立虚拟环境 `Civ5AgentBridge/.venv`，执行全部 M4-P1
Python 单元测试与双模 MCP 集成测试：
  1. `tests/m4/test_p1_dto_and_path_planner.py`（DTO 契约、规划器算法与一致性合并）；
  2. `tests/m4/test_p1_native_path_preview.py`（DEV-05 归一化、MOCK/模拟 LIVE/只读模式与真实 MCP 闭环）。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m4p1_tests.py
    python Civ5AgentBridge/tests/run_m4p1_tests.py -k read_only

退出码：
    0 = 全部测试通过
    1 = 存在测试失败
    2 = `.venv` 缺失或运行器内部异常
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = PROJECT_ROOT / "tests"
VENV_DIR = PROJECT_ROOT / ".venv"
M4_TESTS_DIR = TESTS_DIR / "m4"

M4P1_PYTEST_FILES: tuple[Path, ...] = (
    M4_TESTS_DIR / "test_p1_dto_and_path_planner.py",
    M4_TESTS_DIR / "test_p1_native_path_preview.py",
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
    for candidate in (
        VENV_DIR / "Scripts" / "python.exe",
        VENV_DIR / "bin" / "python",
    ):
        if candidate.is_file():
            return candidate
    return None


def _in_target_venv() -> bool:
    """判断当前进程是否已运行在目标 `Civ5AgentBridge/.venv` 中。"""
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并运行 M4-P1 全量 pytest 套件。"""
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

    parser = argparse.ArgumentParser(description="M4-P1 单单位理想路线预览离线回归入口")
    parser.add_argument(
        "--filter",
        "-k",
        dest="filter_expr",
        default=None,
        help="透传给 pytest -k 的用例过滤表达式",
    )
    args, extra_args = parser.parse_known_args(argv)

    missing = [str(p) for p in M4P1_PYTEST_FILES if not p.is_file()]
    if missing:
        print(f"[错误] 缺少目标测试文件: {missing}", file=sys.stderr)
        return 2

    print(f"M4-P1 全量离线回归（Python: {sys.executable}）")
    cmd = [sys.executable, "-m", "pytest", *(str(p) for p in M4P1_PYTEST_FILES), "-v"]
    if args.filter_expr:
        cmd.extend(["-k", args.filter_expr])
    if extra_args:
        cmd.extend(extra_args)

    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    return proc.returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[异常] M4-P1 测试运行器内部错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
