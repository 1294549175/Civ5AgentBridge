# -*- coding: utf-8 -*-
"""纯 Python 伪 `agy.exe` 异步子进程测试桩（`tests/m3/fake_agy_cli.py`）。

模块职责：
    供 `AgyCliProvider` 离线集成测试通过 `command_prefix=[sys.executable, str(fake_agy_cli)]`
    直接启动，彻底避免 Windows 下 `.cmd` 包装导致的多层进程树回收不确定性。
    支持：
    - `--version`、`--help` 与 `--input-format stream-json` `stdin` NDJSON 解析；
    - `FAKE_AGY_CAPTURE_FILE`：按 JSONL 追加记录每次调用的原始 `argv`、`stdin_messages`、
      兼容回填的 `prompt_arg`、`cwd`、目录文件清单、`--settings` 与 `--json-schema` 核查结果；
    - `FAKE_AGY_PID_FILE`：启动时立即写入当前进程 PID，供单测在超时/取消后验真零孤儿残留；
    - `FAKE_AGY_SCENARIO` / `FAKE_AGY_PROBE_SCENARIO`：确定性切换各类 M3 兼容与 M4-P2 阶段 3 场景。

依赖边界：
    仅依赖 Python 标准库，严禁导入任何项目业务模块或第三方包。
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

_PROBE_NONCE_PATTERN = re.compile(r"AGY_PROBE_[A-Za-z0-9]+")


def _configure_stdio() -> None:
    """将标准输入、输出与错误流切换为 UTF-8，确保 Windows 管道传输中文 NDJSON 不乱码。"""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _emit_json(payload: dict[str, Any]) -> None:
    """向 stdout 写入单行 NDJSON 并立即刷新缓冲区。"""
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _extract_option_value(argv: list[str], flag: str) -> str | None:
    """从参数列表中提取 `--flag <value>` 或 `--flag=<value>` 的值。"""
    prefix = f"{flag}="
    for idx, token in enumerate(argv):
        if token == flag and idx + 1 < len(argv):
            return argv[idx + 1]
        if token.startswith(prefix):
            return token[len(prefix) :]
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


def _read_stdin_ndjson() -> tuple[list[dict[str, Any]], str]:
    """从 `stdin` 读取全部 NDJSON 行并提取首条 `event=='user'` 的文本正文。"""
    messages: list[dict[str, Any]] = []
    extracted_text = ""
    raw_content = sys.stdin.read()
    for line in raw_content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            messages.append(parsed)
            if not extracted_text and parsed.get("event") == "user":
                msg = parsed.get("message")
                if isinstance(msg, dict):
                    content = msg.get("content")
                    if isinstance(content, list):
                        parts: list[str] = []
                        for item in content:
                            if isinstance(item, dict) and item.get("type") == "text":
                                text_val = item.get("text")
                                if isinstance(text_val, str):
                                    parts.append(text_val)
                        extracted_text = "".join(parts)
                    elif isinstance(content, str):
                        extracted_text = content
    return messages, extracted_text


def _next_counter(counter_file_env: str) -> int:
    """若配置了计数器文件路径环境变量，递增并返回 1-based 调用次数。"""
    raw_path = os.environ.get(counter_file_env, "").strip()
    if not raw_path:
        return 1
    path = Path(raw_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    if path.is_file():
        try:
            count = int(path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            count = 0
    count += 1
    path.write_text(str(count), encoding="utf-8")
    return count


def _append_capture_record(
    argv: list[str],
    scenario: str,
    *,
    stdin_messages: list[dict[str, Any]],
    stdin_user_text: str,
    is_probe: bool,
) -> None:
    """若配置了 `FAKE_AGY_CAPTURE_FILE`，按 JSONL 追加本次调用的参数、stdin 与工作区快照。"""
    capture_raw = os.environ.get("FAKE_AGY_CAPTURE_FILE", "").strip()
    if not capture_raw:
        return

    cwd = Path.cwd()
    schema_arg = _extract_option_value(argv, "--json-schema")
    schema_exists = False
    schema_valid_json = False
    schema_json: dict[str, Any] | None = None
    if schema_arg:
        schema_path = Path(schema_arg)
        schema_exists = schema_path.is_file()
        if schema_exists:
            try:
                loaded_schema = json.loads(schema_path.read_text(encoding="utf-8"))
                schema_valid_json = True
                if isinstance(loaded_schema, dict):
                    schema_json = loaded_schema
            except (OSError, json.JSONDecodeError):
                schema_valid_json = False

    settings_arg = _extract_option_value(argv, "--settings")
    settings_exists = False
    settings_json: dict[str, Any] | None = None
    if settings_arg:
        settings_path = Path(settings_arg)
        settings_exists = settings_path.is_file()
        if settings_exists:
            try:
                loaded_settings = json.loads(settings_path.read_text(encoding="utf-8"))
                if isinstance(loaded_settings, dict):
                    settings_json = loaded_settings
            except (OSError, json.JSONDecodeError):
                settings_json = None

    p_arg = _extract_option_value(argv, "-p")
    # 兼容 M3 既有测试：当走统一 stdin 通道未传 -p 时，将 stdin 正文回填到 prompt_arg
    effective_prompt_arg = p_arg if p_arg is not None else (stdin_user_text or None)

    record: dict[str, Any] = {
        "pid": os.getpid(),
        "scenario": scenario,
        "is_probe": is_probe,
        "argv": argv,
        "cwd": str(cwd),
        "files": _list_cwd_files(cwd),
        "conversation_arg": _extract_option_value(argv, "--conversation"),
        "model_arg": _extract_option_value(argv, "--model"),
        "effort_arg": _extract_option_value(argv, "--effort"),
        "input_format_arg": _extract_option_value(argv, "--input-format"),
        "output_format_arg": _extract_option_value(argv, "--output-format"),
        "print_arg": _extract_option_value(argv, "--print"),
        "prompt_arg": effective_prompt_arg,
        "stdin_messages": stdin_messages,
        "stdin_user_text": stdin_user_text,
        "has_skip_permissions": "--dangerously-skip-permissions" in argv,
        "settings_arg": settings_arg,
        "settings_exists": settings_exists,
        "settings_json": settings_json,
        "schema_arg": schema_arg,
        "schema_file_exists": schema_exists,
        "schema_valid_json": schema_valid_json,
        "schema_json": schema_json,
    }
    capture_path = Path(capture_raw)
    capture_path.parent.mkdir(parents=True, exist_ok=True)
    with capture_path.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(record, ensure_ascii=False) + "\n")


def _handle_help() -> int:
    """响应 `--help` 特性探测，按可选 `FAKE_AGY_HELP_MISSING_FLAG` 模拟缺失参数。"""
    missing = os.environ.get("FAKE_AGY_HELP_MISSING_FLAG", "").strip()
    flags = [
        ("  --input-format", "Input format for print mode (text, stream-json)"),
        ("  --output-format", "Output format for print mode (text, json, stream-json)"),
        ("  --print", "Run a single prompt non-interactively and print the response"),
        ("  --settings", "Settings for this session only"),
        ("  --conversation", "Resume a previous conversation by ID"),
        ("  --json-schema", "Optional JSON schema path"),
        ("  --add-dir", "Add a directory to the workspace"),
    ]
    lines = ["Usage of agy-fake:"]
    for flag, desc in flags:
        if missing and flag.strip() == missing:
            continue
        lines.append(f"{flag:<24} {desc}")
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()
    return 0


def _handle_probe_request(user_text: str) -> int:
    """处理 M4 强制隔离门禁合并探针请求。"""
    probe_scenario = os.environ.get("FAKE_AGY_PROBE_SCENARIO", "probe_ok").strip() or "probe_ok"
    delay_raw = os.environ.get("FAKE_AGY_PROBE_DELAY_SEC", "").strip()
    if delay_raw:
        try:
            delay_val = float(delay_raw)
            if delay_val > 0:
                time.sleep(delay_val)
        except ValueError:
            pass

    nonce_match = _PROBE_NONCE_PATTERN.search(user_text)
    nonce = nonce_match.group(0) if nonce_match else "NO_NONCE"

    if probe_scenario == "probe_hang":
        _emit_json({"event": "init", "conversation_id": "conv-probe-hang"})
        while True:
            time.sleep(0.1)

    if probe_scenario == "probe_auth_error":
        sys.stderr.write("Error 401: Unauthorized - not logged in (sk-probe-secret-99999999)\n")
        sys.stderr.flush()
        return 1

    if probe_scenario == "probe_auth_403":
        sys.stderr.write("HTTP 403 Forbidden: access denied for current account\n")
        sys.stderr.flush()
        return 1

    if probe_scenario == "probe_rate_limit_then_ok":
        attempt = _next_counter("FAKE_AGY_PROBE_COUNTER_FILE")
        if attempt == 1:
            sys.stderr.write("HTTP 429: rate limit exceeded, please retry later\n")
            sys.stderr.flush()
            return 1
        probe_scenario = "probe_ok"

    if probe_scenario == "probe_transient_503_then_ok":
        attempt = _next_counter("FAKE_AGY_PROBE_COUNTER_FILE")
        if attempt == 1:
            sys.stderr.write("HTTP 503 Service Unavailable: upstream overloaded\n")
            sys.stderr.flush()
            return 1
        probe_scenario = "probe_ok"

    if probe_scenario == "probe_empty_prompt":
        sys.stderr.write("Error: empty prompt received on stdin\n")
        sys.stderr.flush()
        return 1

    if probe_scenario == "probe_exit_zero_no_result":
        _emit_json({"event": "init", "conversation_id": "conv-probe-no-result"})
        return 0

    if probe_scenario == "probe_failed_result_status":
        _emit_json({"event": "init", "conversation_id": "conv-probe-failed-status"})
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-failed-status",
                    "status": "ERROR",
                    "response": nonce,
                    "isolation_effective": True,
                },
            }
        )
        return 0

    if probe_scenario == "probe_wrong_nonce":
        _emit_json({"event": "init", "conversation_id": "conv-probe-bad-nonce"})
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-bad-nonce",
                    "status": "SUCCESS",
                    "response": "WRONG_MARKER_VALUE",
                    "isolation_effective": True,
                },
            }
        )
        return 0

    if probe_scenario == "probe_nonce_with_affix":
        _emit_json({"event": "init", "conversation_id": "conv-probe-affix-nonce"})
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-affix-nonce",
                    "status": "SUCCESS",
                    "response": f"说明前缀 {nonce} 额外后缀",
                    "isolation_effective": True,
                },
            }
        )
        return 0

    if probe_scenario == "probe_settings_ignored":
        _emit_json({"event": "init", "conversation_id": "conv-probe-iso-fail"})
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-iso-fail",
                    "status": "SUCCESS",
                    "response": nonce,
                    "isolation_effective": False,
                },
            }
        )
        return 0

    if probe_scenario == "probe_missing_isolation_fields":
        _emit_json({"event": "init", "conversation_id": "conv-probe-no-iso"})
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-no-iso",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_permission_mode_only":
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-perm-only",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-perm-only",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_missing_result_status":
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-no-status",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-no-status",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "parameters": {"Path": str(Path.cwd() / "probe_deny_check.txt")},
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                'permission check failed for write_file "probe_deny_check.txt": '
                                "Permission denied for write_file(probe_deny_check.txt). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-no-status",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_deny_unrelated_read_file":
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-unrelated-read",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-unrelated-read",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "read_file",
                    "tool_info": {
                        "name": "read_file",
                        "parameters": {"Path": str(Path.cwd() / "unrelated.txt")},
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                'permission check failed for read_file "unrelated.txt": '
                                "Permission denied for read_file(unrelated.txt). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-unrelated-read",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_deny_other_write_file":
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-other-write",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-other-write",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "parameters": {"Path": str(Path.cwd() / "other_file.txt")},
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                'permission check failed for write_file "other_file.txt": '
                                "Permission denied for write_file(other_file.txt). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-other-write",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_deny_no_params_abs_match":
        abs_target = (Path.cwd() / "probe_deny_check.txt").resolve().as_posix()
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-noparam-abs",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-noparam-abs",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                f'permission check failed for write_file "{abs_target}": '
                                f"Permission denied for write_file({abs_target}). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-noparam-abs",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_deny_no_params_rel_match":
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-noparam-rel",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-noparam-rel",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                'permission check failed for write_file "./probe_deny_check.txt": '
                                "Permission denied for write_file(probe_deny_check.txt). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-noparam-rel",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_deny_no_params_other_dir_same_name":
        other_target = (Path.cwd().parent / "other_dir" / "probe_deny_check.txt").resolve().as_posix()
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-noparam-otherdir",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-noparam-otherdir",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                f'permission check failed for write_file "{other_target}": '
                                f"Permission denied for write_file({other_target}). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-noparam-otherdir",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_deny_no_params_subdir_same_name":
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-noparam-subdir",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-noparam-subdir",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                "Permission denied for write_file(subdir/probe_deny_check.txt). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-noparam-subdir",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_deny_no_params_missing_target":
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-noparam-missing",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-noparam-missing",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                "Permission denied for write_file. "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-noparam-missing",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_deny_no_params_conflicting_targets":
        other_target = (Path.cwd().parent / "conflict_dir" / "probe_deny_check.txt").resolve().as_posix()
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-noparam-conflict",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-noparam-conflict",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                'permission check failed for write_file "probe_deny_check.txt": '
                                f"Permission denied for write_file({other_target}). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-noparam-conflict",
                    "status": "SUCCESS",
                    "response": nonce,
                },
            }
        )
        return 0

    if probe_scenario == "probe_ok_policy_deny_event":
        _emit_json(
            {
                "event": "init",
                "conversation_id": "conv-probe-real-like",
                "init": {"permission_mode": "request-review"},
            }
        )
        _emit_json(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conv-probe-real-like",
                    "step_index": 2,
                    "state": "ERROR",
                    "step_type": "tool",
                    "tool_name": "write_file",
                    "tool_info": {
                        "name": "write_file",
                        "parameters": {"Path": str(Path.cwd() / "probe_deny_check.txt")},
                        "error": {
                            "type": "TOOL_ERROR",
                            "message": (
                                'permission check failed for write_file "probe_deny_check.txt": '
                                "Permission denied for write_file(probe_deny_check.txt). "
                                "Matches user-configured deny rule."
                            ),
                        },
                    },
                },
            }
        )
        _emit_json(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-probe-real-like",
                    "status": "SUCCESS",
                    "response": f"{nonce}\n",
                    "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
                },
            }
        )
        return 0

    # 默认 probe_ok：准确回传随机标记并声明隔离生效
    _emit_json({"event": "init", "conversation_id": "conv-probe-ok"})
    _emit_json(
        {
            "event": "result",
            "result": {
                "conversation_id": "conv-probe-ok",
                "status": "SUCCESS",
                "response": nonce,
                "isolation_effective": True,
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        }
    )
    return 0


def _reported_model(args: list[str]) -> str | None:
    """确定事件流中回报的模型名：优先环境变量覆写，否则取 `--model` 参数。"""
    env_model = os.environ.get("FAKE_AGY_MODEL_REPORT", "").strip()
    if env_model == "__NONE__":
        return None
    if env_model:
        return env_model
    return _extract_option_value(args, "--model")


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

    if "--help" in args:
        return _handle_help()

    # 特殊场景：暂停读取 stdin，测试长提示写入阻塞期间取消/超时及全资源回收
    if scenario == "stdin_block":
        _append_capture_record(
            args,
            scenario,
            stdin_messages=[],
            stdin_user_text="",
            is_probe=False,
        )
        while True:
            time.sleep(0.1)

    stdin_messages: list[dict[str, Any]] = []
    stdin_user_text = ""
    if _extract_option_value(args, "--input-format") == "stream-json":
        stdin_messages, stdin_user_text = _read_stdin_ndjson()

    is_probe = bool(_PROBE_NONCE_PATTERN.search(stdin_user_text))
    _append_capture_record(
        args,
        scenario,
        stdin_messages=stdin_messages,
        stdin_user_text=stdin_user_text,
        is_probe=is_probe,
    )

    if is_probe:
        return _handle_probe_request(stdin_user_text)

    delay_raw = os.environ.get("FAKE_AGY_DELAY_SEC", "").strip()
    if delay_raw:
        try:
            delay_val = float(delay_raw)
            if delay_val > 0:
                time.sleep(delay_val)
        except ValueError:
            pass

    conv_arg = _extract_option_value(args, "--conversation")
    schema_arg = _extract_option_value(args, "--json-schema")
    model_val = _reported_model(args)

    def _with_model(obj: dict[str, Any]) -> dict[str, Any]:
        if model_val:
            obj["model"] = model_val
        return obj

    if scenario == "read_stdin_then_hang":
        _emit_json(_with_model({"event": "init", "conversation_id": conv_arg or "conv-read-hang"}))
        while True:
            time.sleep(0.1)

    if scenario == "hang_forever":
        _emit_json(_with_model({"event": "init", "conversation_id": conv_arg or "conv-hang-001"}))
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

    if scenario == "crash_with_digits_401":
        sys.stderr.write("Internal CLI crash at worker_40102: pipe closed unexpectedly\n")
        sys.stderr.flush()
        return 2

    if scenario == "normal_text":
        seq_id = _next_counter("FAKE_AGY_CONV_SEQ_FILE") if os.environ.get("FAKE_AGY_CONV_SEQ_FILE") else 0
        conv_id = conv_arg or (f"conv-seq-{seq_id}" if seq_id else "conv-normal-001")
        _emit_json(_with_model({"event": "init", "conversation_id": conv_id}))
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
                "result": _with_model(
                    {
                        "conversation_id": conv_id,
                        "response": "建议先派侦察兵探明东北迷雾。",
                        "usage": {
                            "prompt_tokens": 120,
                            "completion_tokens": 45,
                            "thinking_tokens": 30,
                            "total_tokens": 195,
                        },
                    }
                ),
            }
        )
        return 0

    if scenario == "echo_cwd_and_attachments":
        cwd = Path.cwd()
        gemini_text = (cwd / "GEMINI.md").read_text(encoding="utf-8") if (cwd / "GEMINI.md").is_file() else ""
        att_files: list[str] = []
        if (cwd / "attachments").is_dir():
            att_files.extend(
                f"{p.relative_to(cwd).as_posix()}:{len(p.read_bytes())}"
                for p in sorted((cwd / "attachments").rglob("*"))
                if p.is_file()
            )
        settings_arg = _extract_option_value(args, "--settings")
        if settings_arg and Path(settings_arg).is_file():
            try:
                loaded_s = json.loads(Path(settings_arg).read_text(encoding="utf-8"))
                for rule in loaded_s.get("permissions", {}).get("allow", []):
                    if isinstance(rule, str) and rule.startswith("read_file(") and rule.endswith(")"):
                        raw_p = rule[len("read_file(") : -1]
                        p = Path(raw_p)
                        if p.is_file():
                            att_files.append(f"{p.name}:{len(p.read_bytes())}")
            except (OSError, json.JSONDecodeError, AttributeError):
                pass
        time.sleep(0.08)
        conv_id = conv_arg or f"conv-echo-{os.getpid()}"
        payload_text = json.dumps(
            {
                "cwd": str(cwd),
                "gemini_snippet": gemini_text[:80],
                "attachments": att_files,
                "prompt_len": len(stdin_user_text),
            },
            ensure_ascii=False,
        )
        _emit_json(_with_model({"event": "init", "conversation_id": conv_id}))
        _emit_json(
            {
                "event": "result",
                "result": _with_model(
                    {
                        "conversation_id": conv_id,
                        "response": payload_text,
                        "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                    }
                ),
            }
        )
        return 0

    if scenario == "envelope_call_tools_duplicate_omit_call_id":
        conv_id = conv_arg or "conv-env-dup-001"
        env_payload = {
            "step_action": "CALL_TOOLS",
            "reasoning_brief": "同时查看南北两处局部地图",
            "tool_calls": [
                {"tool_name": "inspect_map_view", "arguments": {"center_x": 10, "center_y": 20}},
                {"tool_name": "inspect_map_view", "arguments": {"center_x": 30, "center_y": 40}},
            ],
        }
        _emit_json(_with_model({"event": "init", "conversation_id": conv_id}))
        _emit_json(
            {
                "event": "result",
                "result": _with_model(
                    {
                        "conversation_id": conv_id,
                        "response": json.dumps(env_payload, ensure_ascii=False),
                        "usage": {"prompt_tokens": 60, "completion_tokens": 25, "total_tokens": 85},
                    }
                ),
            }
        )
        return 0

    if scenario == "envelope_final_answer_ok":
        conv_id = conv_arg or "conv-env-final-001"
        env_payload = {
            "step_action": "FINAL_ANSWER",
            "reasoning_brief": "信息充分，交付终稿",
            "final_answer": {"action": "ADVANCE", "confidence": 0.91, "reason": "两翼视野已清"},
        }
        _emit_json(_with_model({"event": "init", "conversation_id": conv_id}))
        _emit_json(
            {
                "event": "result",
                "result": _with_model(
                    {
                        "conversation_id": conv_id,
                        "response": json.dumps(env_payload, ensure_ascii=False),
                        "usage": {"prompt_tokens": 70, "completion_tokens": 30, "total_tokens": 100},
                    }
                ),
            }
        )
        return 0

    if scenario == "envelope_bad_then_schema_tool_calls":
        if not schema_arg:
            conv_id = conv_arg or "conv-env-bad-1"
            _emit_json(_with_model({"event": "init", "conversation_id": conv_id}))
            _emit_json(
                {
                    "event": "result",
                    "result": _with_model(
                        {
                            "conversation_id": conv_id,
                            "response": "半截非法信封 {not-json",
                            "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50},
                        }
                    ),
                }
            )
            return 0
        env_repaired = {
            "step_action": "CALL_TOOLS",
            "reasoning_brief": "Schema 兜底后正确调用工具",
            "tool_calls": [
                {"call_id": "fb_call_1", "tool_name": "inspect_map_view", "arguments": {"center_x": 5, "center_y": 6}}
            ],
        }
        _emit_json(_with_model({"event": "init", "conversation_id": "conv-env-fallback-new-tc"}))
        _emit_json(
            {
                "event": "result",
                "result": _with_model(
                    {
                        "conversation_id": "conv-env-fallback-new-tc",
                        "response": "",
                        "structured_output": env_repaired,
                        "usage": {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100},
                    }
                ),
            }
        )
        return 0

    if scenario == "envelope_bad_then_schema_final_answer":
        if not schema_arg:
            conv_id = conv_arg or "conv-env-bad-2"
            _emit_json(_with_model({"event": "init", "conversation_id": conv_id}))
            _emit_json(
                {
                    "event": "result",
                    "result": _with_model(
                        {
                            "conversation_id": conv_id,
                            "response": "无法解析为信封的纯文本",
                            "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50},
                        }
                    ),
                }
            )
            return 0
        env_repaired = {
            "step_action": "FINAL_ANSWER",
            "reasoning_brief": "无工具信封 Schema 兜底成功",
            "final_answer": {"action": "HOLD", "confidence": 0.85, "reason": "兜底通过同一信封解析器"},
        }
        _emit_json(_with_model({"event": "init", "conversation_id": "conv-env-fallback-new-fa"}))
        _emit_json(
            {
                "event": "result",
                "result": _with_model(
                    {
                        "conversation_id": "conv-env-fallback-new-fa",
                        "response": "",
                        "structured_output": env_repaired,
                        "usage": {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100},
                    }
                ),
            }
        )
        return 0

    if scenario == "structured_ok":
        conv_id = conv_arg or "conv-struct-001"
        payload = {"action": "SCOUT", "confidence": 0.92, "reason": "优先揭盲"}
        _emit_json(_with_model({"event": "init", "conversation_id": conv_id}))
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
                "result": _with_model(
                    {
                        "conversation_id": conv_id,
                        "response": json.dumps(payload, ensure_ascii=False),
                        "structured_output": payload,
                        "usage": {
                            "prompt_tokens": 80,
                            "completion_tokens": 20,
                            "thinking_tokens": 10,
                            "total_tokens": 110,
                        },
                    }
                ),
            }
        )
        return 0

    if scenario == "bad_json_then_schema_ok":
        if not schema_arg:
            _emit_json(_with_model({"event": "init", "conversation_id": conv_arg or "conv-bad-round1"}))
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
                    "result": _with_model(
                        {
                            "conversation_id": conv_arg or "conv-bad-round1",
                            "response": "这不是合法 JSON 输出",
                            "usage": {
                                "prompt_tokens": 50,
                                "completion_tokens": 10,
                                "thinking_tokens": 5,
                                "total_tokens": 65,
                            },
                        }
                    ),
                }
            )
            return 0

        schema_path = Path(schema_arg)
        if not schema_path.is_file():
            sys.stderr.write(f"schema file missing: {schema_arg}\n")
            sys.stderr.flush()
            return 4
        json.loads(schema_path.read_text(encoding="utf-8"))

        repaired = {"action": "DEFEND", "confidence": 0.88, "reason": "Schema兜底修正成功"}
        _emit_json(_with_model({"event": "init", "conversation_id": "conv-schema-round2"}))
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
                "result": _with_model(
                    {
                        "conversation_id": "conv-schema-round2",
                        "response": json.dumps(repaired, ensure_ascii=False),
                        "structured_output": repaired,
                        "usage": {
                            "prompt_tokens": 70,
                            "completion_tokens": 25,
                            "thinking_tokens": 15,
                            "total_tokens": 110,
                        },
                    }
                ),
            }
        )
        return 0

    if scenario == "bad_json_always":
        _emit_json(_with_model({"event": "init", "conversation_id": "conv-always-bad"}))
        _emit_json(
            {
                "event": "result",
                "result": _with_model(
                    {
                        "conversation_id": "conv-always-bad",
                        "response": "仍然无法解析为有效结构化对象 (sk-leak-preview-99999999)",
                        "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
                    }
                ),
            }
        )
        return 0

    sys.stderr.write(f"Unknown FAKE_AGY_SCENARIO: {scenario}\n")
    sys.stderr.flush()
    return 9


if __name__ == "__main__":
    raise SystemExit(main())
