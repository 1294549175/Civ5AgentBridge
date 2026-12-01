"""Civ5 多模型统一网关终端诊断与冒烟 CLI（`civ5_agent_console.llm_gateway.cli`）。

模块职责：
    提供面向开发者与运维诊断的 `civ5-llm` 命令行工具，支持 4 个子命令：
    1. `models`：展示配置来源、已注册 Provider 类型、全部 Profile（密钥仅显状态零明文）及 4 角色路由表；
    2. `ping`：并发探活全部或指定 Profile 并返回健康报告与退出码；
    3. `probe`：向指定角色层级发起单次文本或结构化探针调用，默认实时渲染 `[THINKING]`/`[TEXT]` 流；
    4. `smoke`：默认执行 100% 离线自检（配置/注册表/Mock 流式与结构化/路由原子校验），
       仅在显式传入 `--live-agy` 或 `--live-api <profile_id>` 时发起真实外部调用。

依赖边界与关联红线（M3-R02 / M3-R04 / M3-R05 / D-03 / D-05）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas.llm` 及同包 `.config`、`.errors`、
      `.gateway`、`.registry`、`.router`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`、`openai`、`httpx` 或具体 Provider 类；
    - 全程通过可注入的 `out_stream` / `err_stream` 输出（默认绑定标准流），支持 `--json` 机器可读输出；
    - 严禁打印任何环境变量明文密钥，全部异常与诊断文本均须脱敏；
    - 代码字面量严禁出现禁止参数。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal, NoReturn, TextIO

from civ5_agent_console.schemas.llm import (
    Civ5LlmBaseDTO,
    EffortLevel,
    ProviderHealthDTO,
    RoleTier,
    StreamEvent,
)

from .config import (
    ALL_ROLE_TIERS,
    DEFAULT_AGY_PROFILE_ID,
    DEFAULT_MOCK_PROFILE_ID,
    AgyProfileConfig,
    CustomProfileConfig,
    MockProfileConfig,
    OpenAIApiProfileConfig,
    ProviderProfileConfig,
)
from .errors import (
    Civ5LlmError,
    LlmConfigError,
    QuotaProtectionViolationError,
    redact_secrets,
)
from .gateway import LLMGateway, create_default_gateway

EXIT_OK: int = 0
"""CLI 执行成功退出码。"""

EXIT_RUNTIME_ERROR: int = 1
"""运行时失败退出码（如后端不可用、鉴权失败、超时、结构化失败、探活不可用或冒烟失败）。"""

EXIT_USAGE_OR_CONFIG_ERROR: int = 2
"""命令行参数语法错误、配置非法或触发额度保护红线退出码。"""

_DEFAULT_PROBE_PROMPT: str = "请简短回复确认 Civ5 LLM 网关链路连通。"
_DEFAULT_PROBE_SYSTEM_PROMPT: str = "你是 Civ5 多模型统一网关连通性探针，请用简洁中文作答。"


class _CliProbeOutput(Civ5LlmBaseDTO):
    """CLI 内置轻量结构化探针输出模型（专供 `probe --structured` 与 `smoke` 自检）。

    为什么这么做（D-03）：
        保持 `civ5-llm` 为纯生产库、零 `tests.*` 依赖，无需引入外部测试契约即可完成结构化验证。
    """

    status: Literal["ok"]
    summary: str


class _StreamAwareArgumentParser(argparse.ArgumentParser):
    """支持将帮助与报错信息定向写入指定流的 `ArgumentParser` 子类。

    做什么：
        覆写 `_print_message` 与 `exit`，使单测或嵌入式调用传入 `out_stream` / `err_stream`
        时不会污染进程全局标准流。
    """

    def __init__(
        self,
        *args: Any,
        out_stream: TextIO | None = None,
        err_stream: TextIO | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._out_stream: TextIO | None = out_stream
        self._err_stream: TextIO | None = err_stream

    def _print_message(self, message: str, file: Any = None) -> None:
        if not message:
            return
        if file is sys.stderr:
            target = self._err_stream if self._err_stream is not None else sys.stderr
        else:
            target = self._out_stream if self._out_stream is not None else (file or sys.stdout)
        _safe_write(target, message)

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if message:
            target = self._err_stream if status else self._out_stream
            _safe_write(target or (sys.stderr if status else sys.stdout), message)
        raise SystemExit(status)


def _safe_write(stream: TextIO, text: str) -> None:
    """向目标文本流安全写入字符串，兼容 Windows GBK 控制台编码回退。

    为什么这么做：
        Windows 终端默认代码页可能为 GBK，直接输出特殊 Unicode 字符会触发 `UnicodeEncodeError`；
        先按流原生编码直写，失败时按 `replace` 策略降级写入确保诊断信息不丢失。
    """
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "utf-8"
        safe_text = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        stream.write(safe_text)
    try:
        stream.flush()
    except OSError:
        pass


def _write_line(stream: TextIO, text: str = "") -> None:
    """向目标文本流写入一行内容并自动附加换行符。"""
    _safe_write(stream, f"{text}\n")


def _write_json(stream: TextIO, payload: Mapping[str, Any]) -> None:
    """将脱敏字典格式化为 UTF-8 友好 JSON 输出至目标文本流。"""
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    _write_line(stream, rendered)


def _add_shared_flags(parser: argparse.ArgumentParser, *, is_subcommand: bool) -> None:
    """在主解析器与子命令解析器上注册共享全局选项（`--config`、`--json`）。

    为什么这么做：
        主解析器与子命令使用不同 `dest` 并避免子命令默认值覆盖主解析器，
        从而自然支持 `--config`/`--json` 放在子命令之前或之后的任意顺序。
    """
    config_dest = "sub_config" if is_subcommand else "global_config"
    json_dest = "sub_json" if is_subcommand else "global_json"
    parser.add_argument(
        "--config",
        dest=config_dest,
        default=None,
        metavar="PATH",
        help="显式指定网关 JSON 配置文件路径（覆盖环境变量与默认路径）",
    )
    parser.add_argument(
        "--json",
        dest=json_dest,
        action="store_true",
        default=False,
        help="以机器可读 JSON 格式输出诊断结果",
    )


def build_parser(
    *,
    out_stream: TextIO | None = None,
    err_stream: TextIO | None = None,
) -> argparse.ArgumentParser:
    """构造 `civ5-llm` 诊断 CLI 的 `ArgumentParser`。

    做什么：
        声明全局选项 `--config` / `--json`（支持置于子命令前或后）以及
        `models`、`ping`、`probe`、`smoke` 四个子命令及其参数。

    返回：
        完成配置的 `ArgumentParser` 实例。
    """
    parser = _StreamAwareArgumentParser(
        prog="civ5-llm",
        description="Civ5 多模型统一网关诊断与冒烟 CLI（models / ping / probe / smoke）",
        out_stream=out_stream,
        err_stream=err_stream,
    )
    _add_shared_flags(parser, is_subcommand=False)

    subparsers = parser.add_subparsers(dest="command", metavar="<subcommand>")
    subparsers.required = True

    def _new_subparser(name: str, *, help_text: str, description: str) -> argparse.ArgumentParser:
        sub = subparsers.add_parser(
            name,
            help=help_text,
            description=description,
            out_stream=out_stream,
            err_stream=err_stream,
        )
        _add_shared_flags(sub, is_subcommand=True)
        return sub

    # 1. models
    _new_subparser(
        "models",
        help_text="列出已加载配置来源、已注册驱动、Profile 脱敏清单与 4 角色路由表",
        description="列出网关配置来源、已注册 Provider 类型、全部 Profile（密钥零明文）及当前 4 角色路由映射。",
    )

    # 2. ping
    ping_parser = _new_subparser(
        "ping",
        help_text="并发探活全部或指定 Profile 的健康可用性",
        description="调用 LLMGateway.check_health() 并发探测全部或指定 Profile 的连通性与延迟。",
    )
    ping_parser.add_argument(
        "--profile",
        dest="profiles",
        action="append",
        default=None,
        metavar="PROFILE_ID",
        help="仅探测指定 profile_id（可重复指定多个；不传则探测全部已声明 Profile）",
    )
    ping_parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        metavar="SEC",
        help="单个 Profile 探活最大等待秒数（默认 10.0）",
    )

    # 3. probe
    probe_parser = _new_subparser(
        "probe",
        help_text="向指定角色层级发起单次文本或结构化探针调用",
        description="通过 LLMGateway.generate() 向指定角色发起单次探针调用，支持流式输出与结构化校验。",
    )
    probe_parser.add_argument(
        "--tier",
        required=True,
        choices=list(ALL_ROLE_TIERS),
        help="目标角色层级（TIER1_ADVISOR / TIER2_CHIEF / TIER3_EXECUTOR / JEV_COLDSTART）",
    )
    probe_parser.add_argument(
        "--profile",
        dest="profile_override",
        default=None,
        metavar="TARGET_SPEC",
        help="可选单次调用目标覆盖简写（如 agy:default@medium 或 mock:deterministic）",
    )
    probe_parser.add_argument(
        "--prompt",
        default=_DEFAULT_PROBE_PROMPT,
        help="用户提示词内容",
    )
    probe_parser.add_argument(
        "--system-prompt",
        default=_DEFAULT_PROBE_SYSTEM_PROMPT,
        help="系统提示词内容",
    )
    probe_parser.add_argument(
        "--effort",
        choices=["low", "medium"],
        default=None,
        help="可选单次推理强度覆写（缺省遵循路由表与 Profile 默认配置）",
    )
    probe_parser.add_argument(
        "--enable-thinking",
        action="store_true",
        default=None,
        help="显式开启思考流输出（不传则遵循路由表默认配置）",
    )
    probe_parser.add_argument(
        "--structured",
        action="store_true",
        default=False,
        help="启用内置 _CliProbeOutput Pydantic 结构化输出校验",
    )
    probe_parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SEC",
        help="可选单次调用超时秒数（缺省使用 Profile 默认超时）",
    )

    # 4. smoke
    smoke_parser = _new_subparser(
        "smoke",
        help_text="执行默认离线自检（可选追加 --live-agy / --live-api 实机探针）",
        description="默认运行 100% 离线配置/注册表/Mock 流式与结构化/路由原子自检；仅显式传 --live-* 时发起实机调用。",
    )
    smoke_parser.add_argument(
        "--live-agy",
        action="store_true",
        default=False,
        help="可选附加真实 Antigravity CLI（agy:default）探活与文本生成冒烟",
    )
    smoke_parser.add_argument(
        "--live-api",
        dest="live_api_profile",
        default=None,
        metavar="PROFILE_ID",
        help="可选附加指定 OpenAI 兼容 API Profile 的实机探活与文本生成冒烟",
    )
    smoke_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        metavar="SEC",
        help="单个冒烟探针的最大超时秒数（默认 30.0）",
    )

    return parser


def _validate_positive_timeout(timeout_sec: float | None, *, label: str) -> float | None:
    """校验 CLI 传入的可选超时参数必须为有限正数，非法时抛 `LlmConfigError`。"""
    if timeout_sec is None:
        return None
    if not math.isfinite(timeout_sec) or timeout_sec <= 0:
        raise LlmConfigError(f"{label} 必须为大于 0 的有限数值，收到: {timeout_sec!r}")
    return timeout_sec


def _serialize_profile_safe(
    profile: ProviderProfileConfig,
    env_map: Mapping[str, str],
) -> dict[str, Any]:
    """将单个 Profile 序列化为绝对不含明文密钥的脱敏诊断字典。

    为什么这么做（M3-R05）：
        对 `OpenAIApiProfileConfig` 仅输出环境变量名及 `SET` / `UNSET` / `LOCAL_NO_KEY` 状态，
        杜绝在 `civ5-llm models` 或 `--json` 输出中泄露真实 API 密钥。
    """
    base: dict[str, Any] = {
        "profile_id": profile.profile_id,
        "provider_type": profile.provider_type,
    }
    if isinstance(profile, AgyProfileConfig):
        base.update(
            {
                "model": profile.model,
                "default_effort": profile.default_effort,
                "prompt_injection_mode": profile.prompt_injection_mode,
                "timeout_sec": profile.timeout_sec,
                "executable_path": profile.executable_path,
                "allow_mcp_tools_default": profile.allow_mcp_tools_default,
            }
        )
    elif isinstance(profile, OpenAIApiProfileConfig):
        if profile.api_key_env is None:
            key_status = "LOCAL_NO_KEY"
        elif env_map.get(profile.api_key_env, "").strip():
            key_status = "SET"
        else:
            key_status = "UNSET"
        base.update(
            {
                "base_url": profile.base_url,
                "model": profile.model,
                "api_key_env": profile.api_key_env,
                "api_key_status": key_status,
                "proxy_url": redact_secrets(profile.proxy_url) if profile.proxy_url else None,
                "json_mode": profile.json_mode,
                "timeout_sec": profile.timeout_sec,
            }
        )
    elif isinstance(profile, MockProfileConfig):
        base.update({"simulated_delay_ms": profile.simulated_delay_ms})
    elif isinstance(profile, CustomProfileConfig):
        base.update({"option_keys": sorted(profile.options.keys())})
    return base


def _handle_models(
    gateway: LLMGateway,
    *,
    as_json: bool,
    out_stream: TextIO,
    env_map: Mapping[str, str],
) -> int:
    """执行 `civ5-llm models` 子命令并输出结果。"""
    registered_types = gateway.registry.list_registered_types()
    profiles_payload = [
        _serialize_profile_safe(profile, env_map) for profile in gateway.list_profiles()
    ]
    snapshot = gateway.get_routing_snapshot()
    tier_routes_payload = {
        tier: snapshot[tier].model_dump(mode="json") for tier in ALL_ROLE_TIERS
    }

    if as_json:
        _write_json(
            out_stream,
            {
                "ok": True,
                "command": "models",
                "config_source": gateway.config.config_source,
                "registered_provider_types": registered_types,
                "profiles": profiles_payload,
                "tier_routes": tier_routes_payload,
            },
        )
        return EXIT_OK

    _write_line(out_stream, f"配置来源: {gateway.config.config_source}")
    _write_line(out_stream, f"已注册驱动类型: {', '.join(registered_types) if registered_types else '(无)'}")
    _write_line(out_stream, "")
    _write_line(out_stream, "已声明 Profiles:")
    for item in profiles_payload:
        ptype = item["provider_type"]
        pid = item["profile_id"]
        if ptype == "openai_api":
            key_env = item.get("api_key_env") or "None"
            key_status = item.get("api_key_status", "UNSET")
            _write_line(
                out_stream,
                f"  - {pid} [openai_api] model={item.get('model')} base_url={item.get('base_url')} "
                f"api_key_env={key_env} ({key_status})",
            )
        elif ptype == "agy":
            _write_line(
                out_stream,
                f"  - {pid} [agy] model={item.get('model') or 'default'} "
                f"effort={item.get('default_effort')} mode={item.get('prompt_injection_mode')}",
            )
        elif ptype == "mock":
            _write_line(
                out_stream,
                f"  - {pid} [mock] simulated_delay_ms={item.get('simulated_delay_ms')}",
            )
        else:
            _write_line(
                out_stream,
                f"  - {pid} [{ptype}] option_keys={item.get('option_keys', [])}",
            )

    _write_line(out_stream, "")
    _write_line(out_stream, "四角色当前路由 (tier_routes):")
    for tier in ALL_ROLE_TIERS:
        target = snapshot[tier]
        parts = [target.profile_id]
        if target.model_override:
            parts.append(f"model={target.model_override}")
        if target.effort:
            parts.append(f"effort={target.effort}")
        if target.enable_thinking is not None:
            parts.append(f"thinking={target.enable_thinking}")
        _write_line(out_stream, f"  - {tier:<15} -> {' | '.join(parts)}")

    return EXIT_OK


async def _handle_ping(
    gateway: LLMGateway,
    *,
    profiles: Sequence[str] | None,
    timeout_sec: float,
    as_json: bool,
    out_stream: TextIO,
) -> int:
    """执行 `civ5-llm ping` 子命令并按探活结果返回 `0` 或 `1`。"""
    _validate_positive_timeout(timeout_sec, label="--timeout")
    reports: list[ProviderHealthDTO] = await gateway.check_health(
        profile_ids=profiles,
        timeout_sec=timeout_sec,
    )
    all_available = all(item.available for item in reports)

    if as_json:
        _write_json(
            out_stream,
            {
                "ok": all_available,
                "command": "ping",
                "results": [item.model_dump(mode="json") for item in reports],
            },
        )
        return EXIT_OK if all_available else EXIT_RUNTIME_ERROR

    _write_line(out_stream, f"探活结果（共 {len(reports)} 个 Profile）:")
    for item in reports:
        status_tag = "OK" if item.available else "FAIL"
        latency_str = f"{item.latency_ms}ms" if item.latency_ms is not None else "n/a"
        err_part = f" code={item.error_code}" if item.error_code else ""
        detail_part = f" detail={redact_secrets(item.detail)}" if item.detail else ""
        _write_line(
            out_stream,
            f"  [{status_tag}] {item.profile_id} ({item.provider_type}) latency={latency_str}{err_part}{detail_part}",
        )

    return EXIT_OK if all_available else EXIT_RUNTIME_ERROR


async def _handle_probe(
    gateway: LLMGateway,
    *,
    role_tier: RoleTier,
    profile_override: str | None,
    prompt: str,
    system_prompt: str,
    effort: EffortLevel | None,
    enable_thinking: bool | None,
    structured: bool,
    timeout_sec: float | None,
    as_json: bool,
    out_stream: TextIO,
) -> int:
    """执行 `civ5-llm probe` 子命令，支持实时流式文本渲染与结构化校验。"""
    _validate_positive_timeout(timeout_sec, label="--timeout")

    stream_event_count = 0
    last_chunk_type: str | None = None
    wrote_stream = False

    async def _on_stream_event(event: StreamEvent) -> None:
        nonlocal stream_event_count, last_chunk_type, wrote_stream
        stream_event_count += 1
        if as_json:
            return
        if event.chunk_type != last_chunk_type:
            prefix = "\n" if wrote_stream else ""
            _safe_write(out_stream, f"{prefix}[{event.chunk_type}] ")
            last_chunk_type = event.chunk_type
        _safe_write(out_stream, redact_secrets(event.content))
        wrote_stream = True

    response = await gateway.generate(
        role_tier=role_tier,
        prompt=prompt,
        system_prompt=system_prompt,
        response_model=_CliProbeOutput if structured else None,
        effort=effort,
        enable_thinking=enable_thinking,
        on_stream_event=_on_stream_event,
        timeout_sec=timeout_sec,
        call_tag="CLI_PROBE",
        profile_override=profile_override,
    )

    if as_json:
        _write_json(
            out_stream,
            {
                "ok": True,
                "command": "probe",
                "role_tier": role_tier,
                "structured": structured,
                "stream_event_count": stream_event_count,
                "text": redact_secrets(response.text),
                "structured_data": response.structured_data,
                "thinking_log": redact_secrets(response.thinking_log),
                "meta": response.meta.model_dump(mode="json"),
            },
        )
        return EXIT_OK

    if wrote_stream:
        _write_line(out_stream, "")
    elif response.text:
        _write_line(out_stream, f"[TEXT] {redact_secrets(response.text)}")

    if structured and response.parsed_model is not None:
        _write_line(
            out_stream,
            f"[STRUCTURED] {response.parsed_model.model_dump_json()}",
        )

    meta = response.meta
    _write_line(out_stream, "--- Meta ---")
    _write_line(
        out_stream,
        f"profile={meta.profile_id} provider={meta.provider_type} backend={meta.backend_used} "
        f"latency_ms={meta.latency_ms} schema_fallback={meta.used_schema_fallback} "
        f"stream_events={stream_event_count}",
    )
    _write_line(
        out_stream,
        f"usage: prompt={meta.usage.prompt_tokens} completion={meta.usage.completion_tokens} "
        f"thinking={meta.usage.thinking_tokens} total={meta.usage.total_tokens}",
    )
    return EXIT_OK


async def _run_live_smoke_target(
    gateway: LLMGateway,
    *,
    check_prefix: str,
    profile_id: str,
    timeout_sec: float,
) -> list[dict[str, Any]]:
    """对指定的真实后端 Profile 执行 `health_check` + 单次文本生成冒烟检查。"""
    results: list[dict[str, Any]] = []

    # 1. 探活检查
    t0 = time.perf_counter()
    try:
        health_list = await gateway.check_health(profile_ids=[profile_id], timeout_sec=timeout_sec)
        health = health_list[0]
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        results.append(
            {
                "name": f"{check_prefix}_health",
                "passed": health.available,
                "latency_ms": health.latency_ms if health.latency_ms is not None else elapsed_ms,
                "detail": redact_secrets(health.detail or (health.error_code or "ok")),
            }
        )
        if not health.available:
            return results
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        results.append(
            {
                "name": f"{check_prefix}_health",
                "passed": False,
                "latency_ms": elapsed_ms,
                "detail": redact_secrets(f"{type(exc).__name__}: {exc}"),
            }
        )
        return results

    # 2. 真实文本生成检查
    t1 = time.perf_counter()
    try:
        resp = await gateway.generate(
            role_tier="TIER1_ADVISOR",
            prompt="请仅回复：OK",
            system_prompt="你是连通性冒烟探针，请简短回复。",
            profile_override=profile_id,
            timeout_sec=timeout_sec,
            call_tag="CLI_SMOKE_LIVE",
        )
        elapsed_ms = int((time.perf_counter() - t1) * 1000)
        ok = bool(resp.text.strip())
        results.append(
            {
                "name": f"{check_prefix}_generate",
                "passed": ok,
                "latency_ms": elapsed_ms,
                "detail": f"backend={resp.meta.backend_used}, text_len={len(resp.text)}"
                if ok
                else "返回空文本",
            }
        )
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t1) * 1000)
        results.append(
            {
                "name": f"{check_prefix}_generate",
                "passed": False,
                "latency_ms": elapsed_ms,
                "detail": redact_secrets(f"{type(exc).__name__}: {exc}"),
            }
        )

    return results


async def _handle_smoke(
    gateway: LLMGateway,
    *,
    live_agy: bool,
    live_api_profile: str | None,
    timeout_sec: float,
    as_json: bool,
    out_stream: TextIO,
) -> int:
    """执行 `civ5-llm smoke` 子命令（默认 100% 离线自检 + 可选实机冒烟）。"""
    _validate_positive_timeout(timeout_sec, label="--timeout")

    # 若指定了 --live-api，前置校验 Profile 存在且类型为 openai_api（配置错误返回退出码 2）
    if live_api_profile is not None:
        api_profile = gateway.router.get_profile(live_api_profile)
        if not isinstance(api_profile, OpenAIApiProfileConfig):
            raise LlmConfigError(
                f"--live-api 目标 {live_api_profile!r} 的 provider_type 为 {api_profile.provider_type!r}，必须为 'openai_api'",
                provider_id=live_api_profile,
            )

    checks: list[dict[str, Any]] = []

    # 1. 配置完整性检查
    snapshot_init = gateway.get_routing_snapshot()
    config_ok = all(tier in snapshot_init for tier in ALL_ROLE_TIERS)
    checks.append(
        {
            "name": "config_load",
            "passed": config_ok,
            "latency_ms": 0,
            "detail": f"source={gateway.config.config_source}, profiles={len(gateway.list_profiles())}",
        }
    )

    # 2. 注册表三类核心驱动就绪检查
    registered = set(gateway.registry.list_registered_types())
    required_types = {"agy", "openai_api", "mock"}
    missing_types = sorted(required_types - registered)
    checks.append(
        {
            "name": "registry_ready",
            "passed": not missing_types,
            "latency_ms": 0,
            "detail": f"registered={sorted(registered)}"
            if not missing_types
            else f"missing={missing_types}",
        }
    )

    # 3. Mock 流式文本生成 + 0-based seq 归一化自检
    t_stream = time.perf_counter()
    stream_events: list[StreamEvent] = []

    async def _collect_stream(event: StreamEvent) -> None:
        stream_events.append(event)

    try:
        text_resp = await gateway.generate(
            role_tier="TIER1_ADVISOR",
            prompt="civ5-llm smoke 离线流式自检",
            system_prompt=_DEFAULT_PROBE_SYSTEM_PROMPT,
            enable_thinking=True,
            on_stream_event=_collect_stream,
            profile_override=DEFAULT_MOCK_PROFILE_ID,
            timeout_sec=timeout_sec,
            call_tag="CLI_SMOKE_TEXT",
        )
        expected_seqs = list(range(len(stream_events)))
        actual_seqs = [ev.seq for ev in stream_events]
        provider_ids_ok = all(ev.provider_id == DEFAULT_MOCK_PROFILE_ID for ev in stream_events)
        stream_ok = bool(text_resp.text.strip()) and len(stream_events) > 0 and actual_seqs == expected_seqs and provider_ids_ok
        checks.append(
            {
                "name": "mock_stream_text",
                "passed": stream_ok,
                "latency_ms": int((time.perf_counter() - t_stream) * 1000),
                "detail": f"events={len(stream_events)}, seq_0_based={actual_seqs == expected_seqs}, text_len={len(text_resp.text)}",
            }
        )
    except Exception as exc:
        checks.append(
            {
                "name": "mock_stream_text",
                "passed": False,
                "latency_ms": int((time.perf_counter() - t_stream) * 1000),
                "detail": redact_secrets(f"{type(exc).__name__}: {exc}"),
            }
        )

    # 4. Mock 结构化 Pydantic 输出自检
    t_struct = time.perf_counter()
    try:
        struct_resp = await gateway.generate(
            role_tier="TIER2_CHIEF",
            prompt="civ5-llm smoke 离线结构化自检",
            system_prompt=_DEFAULT_PROBE_SYSTEM_PROMPT,
            response_model=_CliProbeOutput,
            profile_override=DEFAULT_MOCK_PROFILE_ID,
            timeout_sec=timeout_sec,
            call_tag="CLI_SMOKE_STRUCTURED",
        )
        parsed_ok = isinstance(struct_resp.parsed_model, _CliProbeOutput) and struct_resp.parsed_model.status == "ok"
        checks.append(
            {
                "name": "mock_structured_output",
                "passed": parsed_ok,
                "latency_ms": int((time.perf_counter() - t_struct) * 1000),
                "detail": "parsed=_CliProbeOutput(status='ok')" if parsed_ok else "结构化模型校验未通过",
            }
        )
    except Exception as exc:
        checks.append(
            {
                "name": "mock_structured_output",
                "passed": False,
                "latency_ms": int((time.perf_counter() - t_struct) * 1000),
                "detail": redact_secrets(f"{type(exc).__name__}: {exc}"),
            }
        )

    # 5. 路由非法热切换原子无污染自检
    before_snapshot = gateway.get_routing_snapshot()
    guard_passed = False
    guard_detail = ""
    try:
        gateway.switch_tier_model("TIER3_EXECUTOR", "nonexistent:profile")
        guard_detail = "非法热切换未抛出 LlmConfigError"
    except LlmConfigError:
        after_snapshot = gateway.get_routing_snapshot()
        guard_passed = before_snapshot == after_snapshot
        guard_detail = "非法热切换已拦截且原路由严格不变" if guard_passed else "非法热切换后原路由被污染"
    except Exception as exc:
        guard_detail = redact_secrets(f"意外异常 {type(exc).__name__}: {exc}")

    checks.append(
        {
            "name": "router_atomic_guard",
            "passed": guard_passed,
            "latency_ms": 0,
            "detail": guard_detail,
        }
    )

    # 6. 可选实机阶段（仅显式传参时执行）
    if live_agy:
        checks.extend(
            await _run_live_smoke_target(
                gateway,
                check_prefix="live_agy",
                profile_id=DEFAULT_AGY_PROFILE_ID,
                timeout_sec=timeout_sec,
            )
        )
    if live_api_profile is not None:
        checks.extend(
            await _run_live_smoke_target(
                gateway,
                check_prefix=f"live_api:{live_api_profile}",
                profile_id=live_api_profile,
                timeout_sec=timeout_sec,
            )
        )

    all_passed = all(bool(item["passed"]) for item in checks)
    if as_json:
        _write_json(
            out_stream,
            {
                "ok": all_passed,
                "command": "smoke",
                "live_agy": live_agy,
                "live_api": live_api_profile,
                "checks": checks,
            },
        )
        return EXIT_OK if all_passed else EXIT_RUNTIME_ERROR

    _write_line(out_stream, f"civ5-llm smoke 自检结果（共 {len(checks)} 项）:")
    for item in checks:
        tag = "PASS" if item["passed"] else "FAIL"
        _write_line(
            out_stream,
            f"  [{tag}] {item['name']} ({item['latency_ms']}ms) - {item['detail']}",
        )
    _write_line(out_stream, f"总体结论: {'通过' if all_passed else '失败'}")
    return EXIT_OK if all_passed else EXIT_RUNTIME_ERROR


def _emit_error(
    exc: BaseException,
    *,
    as_json: bool,
    err_stream: TextIO,
) -> int:
    """统一将异常脱敏输出至错误流并映射为规范退出码（`1` 或 `2`）。"""
    if isinstance(exc, (LlmConfigError, QuotaProtectionViolationError)):
        exit_code = EXIT_USAGE_OR_CONFIG_ERROR
    else:
        exit_code = EXIT_RUNTIME_ERROR

    if isinstance(exc, Civ5LlmError):
        if as_json:
            _write_json(err_stream, {"ok": False, "error": exc.to_dict()})
        else:
            _write_line(err_stream, f"[错误][{exc.code}] {exc.message}")
    else:
        safe_msg = redact_secrets(f"{type(exc).__name__}: {exc}")
        if as_json:
            _write_json(
                err_stream,
                {
                    "ok": False,
                    "error": {
                        "code": "CLI_UNEXPECTED_ERROR",
                        "message": safe_msg,
                        "provider_id": None,
                        "retryable": False,
                        "details": {},
                    },
                },
            )
        else:
            _write_line(err_stream, f"[错误] {safe_msg}")

    return exit_code


async def run_cli_async(
    argv: Sequence[str] | None = None,
    *,
    out_stream: TextIO | None = None,
    err_stream: TextIO | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """异步执行 `civ5-llm` CLI 参数解析、网关装配、子命令分发与资源回收。

    做什么：
        1. 使用可注入输出流的 `ArgumentParser` 解析命令行参数（支持 `--config` / `--json` 任意位置）；
        2. 通过 `async with create_default_gateway(...)` 确保退出时必调用 `aclose()` 释放全部资源；
        3. 分发至 `models` / `ping` / `probe` / `smoke` 子命令，并将领域异常统一映射为退出码 `1` 或 `2`。

    参数：
        argv: 可选命令行参数序列；传 `None` 时读取 `sys.argv[1:]`。
        out_stream: 可选标准输出流（默认 `sys.stdout`），便于单元测试无副作用捕获。
        err_stream: 可选错误输出流（默认 `sys.stderr`）。
        env: 可选环境变量映射；传 `None` 读取 `os.environ`，传 `{}` 可完全隔离宿主机环境。

    返回：
        规范整数退出码（`0` 成功、`1` 运行失败、`2` 参数/配置/额度红线错误）。
    """
    stdout = out_stream if out_stream is not None else sys.stdout
    stderr = err_stream if err_stream is not None else sys.stderr
    env_map: Mapping[str, str] = os.environ if env is None else env

    parser = build_parser(out_stream=stdout, err_stream=stderr)
    try:
        ns = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return EXIT_OK
        return int(code) if isinstance(code, int) else EXIT_USAGE_OR_CONFIG_ERROR

    config_path: str | None = ns.sub_config or ns.global_config
    as_json: bool = bool(ns.global_json or ns.sub_json)

    try:
        async with create_default_gateway(config_path=config_path, env=env) as gateway:
            if ns.command == "models":
                return _handle_models(
                    gateway,
                    as_json=as_json,
                    out_stream=stdout,
                    env_map=env_map,
                )
            if ns.command == "ping":
                return await _handle_ping(
                    gateway,
                    profiles=ns.profiles,
                    timeout_sec=ns.timeout,
                    as_json=as_json,
                    out_stream=stdout,
                )
            if ns.command == "probe":
                return await _handle_probe(
                    gateway,
                    role_tier=ns.tier,
                    profile_override=ns.profile_override,
                    prompt=ns.prompt,
                    system_prompt=ns.system_prompt,
                    effort=ns.effort,
                    enable_thinking=ns.enable_thinking,
                    structured=bool(ns.structured),
                    timeout_sec=ns.timeout,
                    as_json=as_json,
                    out_stream=stdout,
                )
            if ns.command == "smoke":
                return await _handle_smoke(
                    gateway,
                    live_agy=bool(ns.live_agy),
                    live_api_profile=ns.live_api_profile,
                    timeout_sec=ns.timeout,
                    as_json=as_json,
                    out_stream=stdout,
                )
            raise LlmConfigError(f"未识别的子命令: {ns.command!r}")
    except Civ5LlmError as exc:
        return _emit_error(exc, as_json=as_json, err_stream=stderr)
    except Exception as exc:
        return _emit_error(exc, as_json=as_json, err_stream=stderr)


def main(
    argv: Sequence[str] | None = None,
    *,
    out_stream: TextIO | None = None,
    err_stream: TextIO | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """`civ5-llm` 同步控制台脚本入口函数（对应 `pyproject.toml` 的 `civ5-llm` 声明）。

    做什么：
        在同步上下文中通过 `asyncio.run()` 执行 `run_cli_async()` 并返回整数退出码。
    """
    return asyncio.run(
        run_cli_async(
            argv=argv,
            out_stream=out_stream,
            err_stream=err_stream,
            env=env,
        )
    )


__all__: list[str] = [
    "EXIT_OK",
    "EXIT_RUNTIME_ERROR",
    "EXIT_USAGE_OR_CONFIG_ERROR",
    "build_parser",
    "main",
    "run_cli_async",
]

if __name__ == "__main__":
    raise SystemExit(main())
