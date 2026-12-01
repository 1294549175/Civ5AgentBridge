# -*- coding: utf-8 -*-
"""纯 Python 伪 `agy.exe` 异步子进程测试桩（`tests/m3/fake_agy_cli.py`）。

模块职责：
    供 `AgyCliProvider` 离线集成测试通过 `command_prefix=[sys.executable, str(fake_agy_cli)]`
    直接启动，彻底避免 Windows 下 `.cmd` 包装导致的多层进程树回收不确定性。
    通过环境变量 `FAKE_AGY_SCENARIO` 确定性切换各类正常与异常分支，并支持：
    - `FAKE_AGY_CAPTURE_FILE`：按 JSONL 追加记录每次调用的 `argv`、`cwd`、目录文件清单与
      `--json-schema` 文件核查结果；
    - `FAKE_AGY_PID_FILE`：启动时立即写入当前进程 PID，供单测在超时/取消后验真零孤儿残留。

依赖边界：
    仅依赖 Python 标准库，严禁导入任何项目业务模块或第三方包。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any


def _configure_stdio() -> None:
    """将标准输出与标准错误流切换为 UTF-8，确保 Windows 管道传输中文 NDJSON 不乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _emit_json(payload: dict[str, Any]) -> None:
    """向 stdout 写入单行 NDJSON 并立即刷新缓冲区。"""
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _extract_option_value(argv: list[str], flag: str) -> str | None:
    """从参数列表中提取指定 `--flag <value>` 的值。"""
    try:
        idx = argv.index(flag)
    except ValueError:
        return None
    if idx + 1 < len(argv):
        return argv[idx + 1]
    return None


def _list_cwd_files(cwd: Path) -> list[str]:
    """递归列出当前工作目录下的相对文件路径（按字母排序），用于断言隔离注入效果。"""
    result: list[str] = []
    for path in sorted(cwd.rglob("*")):
        if path.is_file():
            result.append(path.relative_to(cwd).as_posix())
    return result


def _write_pid_file() -> None:
    """若配置了 `FAKE_AGY_PID_FILE`，立即写入当前进程 PID 供单测追踪存活状态。"""
    pid_file_raw = os.environ.get("FAKE_AGY_PID_FILE", "").strip()
    if not pid_file_raw:
        return
    pid_path = Path(pid_file_raw)
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.write_text(str(os.getpid()), encoding="utf-8")


def _append_capture_record(argv: list[str], scenario: str) -> None:
    """若配置了 `FAKE_AGY_CAPTURE_FILE`，按 JSONL 追加本次调用的参数与工作区快照。"""
    capture_raw = os.environ.get("FAKE_AGY_CAPTURE_FILE", "").strip()
    if not capture_raw:
        return

    cwd = Path.cwd()
    schema_arg = _extract_option_value(argv, "--json-schema")
    schema_exists = False
    schema_valid_json = False
    if schema_arg:
        schema_path = Path(schema_arg)
        schema_exists = schema_path.is_file()
        if schema_exists:
            try:
                json.loads(schema_path.read_text(encoding="utf-8"))
                schema_valid_json = True
            except (OSError, json.JSONDecodeError):
                schema_valid_json = False

    record: dict[str, Any] = {
        "pid": os.getpid(),
        "scenario": scenario,
        "argv": argv,
        "cwd": str(cwd),
        "files": _list_cwd_files(cwd),
        "conversation_arg": _extract_option_value(argv, "--conversation"),
        "model_arg": _extract_option_value(argv, "--model"),
        "effort_arg": _extract_option_value(argv, "--effort"),
        "prompt_arg": _extract_option_value(argv, "-p"),
        "has_skip_permissions": "--dangerously-skip-permissions" in argv,
        "schema_arg": schema_arg,
        "schema_file_exists": schema_exists,
        "schema_valid_json": schema_valid_json,
    }
    capture_path = Path(capture_raw)
    capture_path.parent.mkdir(parents=True, exist_ok=True)
    with capture_path.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(record, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    """伪 `agy` CLI 主入口。"""
    _configure_stdio()
    args = list(sys.argv[1:] if argv is None else argv)
    scenario = os.environ.get("FAKE_AGY_SCENARIO", "normal_text").strip() or "normal_text"

    _write_pid_file()

    if "--version" in args:
        if scenario == "version_hang":
            while True:
                time.sleep(0.1)
        if scenario == "version_fail":
            sys.stderr.write("agy-fake: broken installation\n")
            sys.stderr.flush()
            return 3
        sys.stdout.write("agy-fake 0.1.0\n")
        sys.stdout.flush()
        return 0

    _append_capture_record(args, scenario)

    conv_arg = _extract_option_value(args, "--conversation")
    schema_arg = _extract_option_value(args, "--json-schema")

    if scenario == "hang_forever":
        _emit_json({"event": "init", "conversation_id": conv_arg or "conv-hang-001"})
        while True:
            time.sleep(0.1)

    if scenario == "auth_error":
        sys.stderr.write(
            "Error: Unauthorized - not logged in (sk-secret-token-12345678)\n"
        )
        sys.stderr.flush()
        return 1

    if scenario == "crash_nonzero":
        sys.stderr.write("Internal CLI crash: unexpected pipe failure\n")
        sys.stderr.flush()
        return 2

    if scenario == "normal_text":
        conv_id = conv_arg or "conv-normal-001"
        _emit_json({"event": "init", "conversation_id": conv_id})
        # 注入非 JSON 噪声行与语法损坏 JSON 行，验证驱动稳健忽略
        sys.stdout.write("[agy-debug] warming up runtime...\n")
        sys.stdout.write("{not-valid-json-line\n")
        sys.stdout.flush()
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "thinking_delta": "分析北线局势...",
                    "usage": {"prompt_tokens": 120, "thinking_tokens": 30},
                },
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "text_delta": "建议先派侦察兵",
                },
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "text_delta": "探明东北迷雾。",
                    "usage": {
                        "prompt_tokens": 120,
                        "completion_tokens": 45,
                        "thinking_tokens": 30,
                        "total_tokens": 195,
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": conv_id,
                    "response": "建议先派侦察兵探明东北迷雾。",
                    "usage": {
                        "prompt_tokens": 120,
                        "completion_tokens": 45,
                        "thinking_tokens": 30,
                        "total_tokens": 195,
                    },
                },
            }
        )
        return 0

    if scenario == "structured_ok":
        conv_id = conv_arg or "conv-struct-001"
        payload = {"action": "SCOUT", "confidence": 0.92, "reason": "优先揭盲"}
        _emit_json({"event": "init", "conversation_id": conv_id})
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "thinking_delta": "生成结构化指令",
                    "text_delta": json.dumps(payload, ensure_ascii=False),
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": conv_id,
                    "response": json.dumps(payload, ensure_ascii=False),
                    "structured_output": payload,
                    "usage": {
                        "prompt_tokens": 80,
                        "completion_tokens": 20,
                        "thinking_tokens": 10,
                        "total_tokens": 110,
                    },
                },
            }
        )
        return 0

    if scenario == "bad_json_then_schema_ok":
        if not schema_arg:
            # 首轮无 --json-schema：故意输出坏 JSON 触发兜底重试
            _emit_json({"event": "init", "conversation_id": conv_arg or "conv-bad-round1"})
            _emit_json(
                {
                    "event": "step_update",
                    "step_update": {
                        "thinking_delta": "首轮尝试",
                        "text_delta": "这不是合法 JSON 输出",
                    },
                }
            )
            _emit_json(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": conv_arg or "conv-bad-round1",
                        "response": "这不是合法 JSON 输出",
                        "usage": {
                            "prompt_tokens": 50,
                            "completion_tokens": 10,
                            "thinking_tokens": 5,
                            "total_tokens": 65,
                        },
                    },
                }
            )
            return 0

        # 重试轮带有 --json-schema：核查文件存在可读后返回合法 structured_output
        schema_path = Path(schema_arg)
        if not schema_path.is_file():
            sys.stderr.write(f"schema file missing: {schema_arg}\n")
            sys.stderr.flush()
            return 4
        json.loads(schema_path.read_text(encoding="utf-8"))

        repaired = {"action": "DEFEND", "confidence": 0.88, "reason": "Schema兜底修正成功"}
        _emit_json({"event": "init", "conversation_id": "conv-schema-round2"})
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "thinking_delta": "按Schema严格生成",
                    "text_delta": json.dumps(repaired, ensure_ascii=False),
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-schema-round2",
                    "response": json.dumps(repaired, ensure_ascii=False),
                    "structured_output": repaired,
                    "usage": {
                        "prompt_tokens": 70,
                        "completion_tokens": 25,
                        "thinking_tokens": 15,
                        "total_tokens": 110,
                    },
                },
            }
        )
        return 0

    if scenario == "bad_json_always":
        _emit_json({"event": "init", "conversation_id": "conv-always-bad"})
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-always-bad",
                    "response": "仍然无法解析为有效结构化对象 (sk-leak-preview-99999999)",
                    "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
                },
            }
        )
        return 0

    sys.stderr.write(f"Unknown FAKE_AGY_SCENARIO: {scenario}\n")
    sys.stderr.flush()
    return 9


if __name__ == "__main__":
    raise SystemExit(main())
