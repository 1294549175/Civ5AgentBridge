# -*- coding: utf-8 -*-
"""Civ5 多模型统一网关（`LLMGateway`）网关级可选实机冒烟脚本。

模块职责：
    面向开发与验收阶段的可选端到端实机冒烟入口，直接通过 `LLMGateway` 门面验证：
    1. 未传入 `--live-agy` 与 `--live-api` 时：打印清晰提示并以退出码 `0` 安全跳过，绝不误消耗额度；
    2. 启用 `--live-agy` 时：通过 `LLMGateway.switch_tier_model()` 将 `TIER1_ADVISOR` 热切换至
       `agy:default`（或 `--agy-model` 指定模型），验证 `check_health()`、流式文本生成（含 0-based
       `seq` 归一化校验）与 Pydantic 结构化输出；
    3. 启用 `--live-api <profile_id>` 时：优先使用 `--config` / 默认配置中的指定 `openai_api` Profile，
       若未声明但设置了 `CIV5_LLM_LIVE_BASE_URL` 与 `CIV5_LLM_LIVE_MODEL` 环境变量则动态构造 Profile，
       随后热切换 `TIER2_CHIEF` 至目标 Profile 并验证 `check_health()`、流式文本生成与结构化输出。

运行示例：
    python Civ5AgentBridge/tests/m3/live_llm_smoke.py
    python Civ5AgentBridge/tests/m3/live_llm_smoke.py --live-agy --timeout 60
    python Civ5AgentBridge/tests/m3/live_llm_smoke.py --live-api api:deepseek --config path/to/llm.json

退出码：
    0 = 跳过或全部选定实机冒烟通过
    1 = 任一实机冒烟项失败
    2 = 配置或命令行参数错误
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from civ5_agent_console.llm_gateway import (
    DEFAULT_AGY_PROFILE_ID,
    LLMGateway,
    LlmConfigError,
    LlmGatewayConfig,
    OpenAIApiProfileConfig,
    create_default_gateway,
    redact_secrets,
)
from civ5_agent_console.schemas.llm import RoleTier, StreamEvent


class _LiveSmokeStructuredResult(BaseModel):
    """网关级实机冒烟专用轻量 Pydantic v2 结构化契约。"""

    status: Literal["ok"]
    summary: str = Field(min_length=1)


def _configure_stdio() -> None:
    """在非 TTY 管道环境下将标准流切至 UTF-8，避免 Windows GBK 编码崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            is_utf8 = stream.encoding.lower().replace("-", "") == "utf8"
            if not stream.isatty() and not is_utf8:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _build_env_live_api_override(
    profile_id: str,
    *,
    timeout_sec: float,
) -> dict[str, Any] | None:
    """尝试从 `CIV5_LLM_LIVE_*` 环境变量构造动态 `OpenAIApiProfileConfig` 覆写字典。"""
    base_url = os.environ.get("CIV5_LLM_LIVE_BASE_URL", "").strip()
    model = os.environ.get("CIV5_LLM_LIVE_MODEL", "").strip()
    if not base_url or not model:
        return None

    raw_key_env = os.environ.get("CIV5_LLM_LIVE_API_KEY_ENV", "").strip()
    raw_proxy = os.environ.get("CIV5_LLM_LIVE_PROXY", "").strip()
    return {
        "profiles": {
            profile_id: {
                "profile_id": profile_id,
                "provider_type": "openai_api",
                "base_url": base_url,
                "api_key_env": raw_key_env if raw_key_env else None,
                "model": model,
                "proxy_url": raw_proxy if raw_proxy else None,
                "timeout_sec": timeout_sec,
            }
        }
    }


def _collect_secret_values(gateway: LLMGateway, profile_id: str) -> tuple[str, ...]:
    """提取指定 Profile 对应环境变量值用于日志脱敏（绝不打印原值）。"""
    try:
        profile = gateway.router.get_profile(profile_id)
    except LlmConfigError:
        return ()
    if isinstance(profile, OpenAIApiProfileConfig) and profile.api_key_env:
        val = os.environ.get(profile.api_key_env, "").strip()
        if val:
            return (val,)
    return ()


async def _run_gateway_live_suite(
    gateway: LLMGateway,
    *,
    label: str,
    role_tier: RoleTier,
    profile_id: str,
    target_spec: str,
    timeout_sec: float,
) -> tuple[bool, list[str]]:
    """通过 `LLMGateway` 对单个真实后端执行：热切换 -> 探活 -> 流式文本 -> 结构化输出。"""
    logs: list[str] = []
    secret_values = _collect_secret_values(gateway, profile_id)

    # 1. 热切换角色路由
    try:
        switched = gateway.switch_tier_model(role_tier, target_spec)
        logs.append(f"  [通过] {label} 热切换 {role_tier} -> {switched.profile_id}"
                    f"{f':{switched.model_override}' if switched.model_override else ''}")
    except Exception as exc:
        logs.append(
            f"  [失败] {label} 热切换失败: {type(exc).__name__}: "
            f"{redact_secrets(str(exc), secret_values)}"
        )
        return False, logs

    # 2. 健康探活
    try:
        health_list = await gateway.check_health(
            profile_ids=[profile_id],
            timeout_sec=min(15.0, timeout_sec),
        )
        health = health_list[0]
        detail_safe = redact_secrets(health.detail, secret_values)
        if not health.available:
            logs.append(
                f"  [失败] {label} health_check 不可用: code={health.error_code}, detail={detail_safe}"
            )
            return False, logs
        logs.append(
            f"  [通过] {label} health_check: latency_ms={health.latency_ms}, detail={detail_safe}"
        )
    except Exception as exc:
        logs.append(
            f"  [失败] {label} health_check 异常: {type(exc).__name__}: "
            f"{redact_secrets(str(exc), secret_values)}"
        )
        return False, logs

    # 3. 流式文本生成 + 0-based seq 归一化校验
    stream_events: list[StreamEvent] = []

    async def _on_event(ev: StreamEvent) -> None:
        stream_events.append(ev)

    t0 = time.perf_counter()
    try:
        resp_text = await gateway.generate(
            role_tier=role_tier,
            prompt="请仅回复英文单词 OK，不要附加任何其他解释。",
            system_prompt="你是 Civ5 网关连通性测试探针，请简短回复。",
            on_stream_event=_on_event,
            timeout_sec=timeout_sec,
            call_tag="LIVE_SMOKE_TEXT",
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        seqs = [ev.seq for ev in stream_events]
        seq_ok = seqs == list(range(len(stream_events)))
        if not resp_text.text.strip() or not seq_ok:
            logs.append(
                f"  [失败] {label} 流式文本生成校验未通过: "
                f"text_len={len(resp_text.text)}, events={len(stream_events)}, seq_0_based={seq_ok}"
            )
            return False, logs
        preview = redact_secrets(resp_text.text.strip().replace("\n", " "), secret_values)[:80]
        logs.append(
            f"  [通过] {label} 流式文本生成: latency_ms={elapsed_ms}, "
            f"backend={resp_text.meta.backend_used}, events={len(stream_events)}, preview={preview!r}"
        )
    except Exception as exc:
        logs.append(
            f"  [失败] {label} 流式文本生成异常: {type(exc).__name__}: "
            f"{redact_secrets(str(exc), secret_values)}"
        )
        return False, logs

    # 4. 结构化 Pydantic 输出验证
    t1 = time.perf_counter()
    try:
        resp_struct = await gateway.generate(
            role_tier=role_tier,
            prompt='请严格输出 JSON 对象：{"status": "ok", "summary": "gateway live smoke passed"}',
            system_prompt="你是 Civ5 网关结构化探针，请严格遵循 JSON Schema 输出。",
            response_model=_LiveSmokeStructuredResult,
            timeout_sec=timeout_sec,
            call_tag="LIVE_SMOKE_STRUCTURED",
        )
        elapsed_ms = int((time.perf_counter() - t1) * 1000)
        parsed = resp_struct.parsed_model
        if not isinstance(parsed, _LiveSmokeStructuredResult) or parsed.status != "ok":
            logs.append(f"  [失败] {label} 结构化输出未通过 Pydantic 校验")
            return False, logs
        logs.append(
            f"  [通过] {label} 结构化输出: latency_ms={elapsed_ms}, "
            f"fallback={resp_struct.meta.used_schema_fallback}, "
            f"summary={redact_secrets(parsed.summary, secret_values)!r}"
        )
    except Exception as exc:
        logs.append(
            f"  [失败] {label} 结构化输出异常: {type(exc).__name__}: "
            f"{redact_secrets(str(exc), secret_values)}"
        )
        return False, logs

    return True, logs


async def _run_async(args: argparse.Namespace) -> int:
    """装配网关并依次执行选定的实机冒烟目标。"""
    if args.timeout <= 0:
        print(f"[错误] --timeout 必须大于 0，收到: {args.timeout!r}", file=sys.stderr)
        return 2

    overrides: dict[str, Any] | None = None
    if args.live_api:
        # 先试探基础配置中是否已有该 profile_id；若没有则尝试从 CIV5_LLM_LIVE_* 环境变量注入
        base_cfg = LlmGatewayConfig.load(config_path=args.config_path)
        if args.live_api not in base_cfg.profiles:
            env_override = _build_env_live_api_override(
                args.live_api,
                timeout_sec=args.timeout,
            )
            if env_override is None:
                print(
                    f"[错误] 配置中未找到 --live-api 指定的 profile_id={args.live_api!r}，"
                    f"且未设置环境变量 CIV5_LLM_LIVE_BASE_URL / CIV5_LLM_LIVE_MODEL。",
                    file=sys.stderr,
                )
                return 2
            overrides = env_override

    all_ok = True
    async with create_default_gateway(
        config_path=args.config_path,
        overrides=overrides,
    ) as gateway:
        if args.live_agy:
            agy_spec = (
                f"{DEFAULT_AGY_PROFILE_ID}:{args.agy_model}"
                if args.agy_model
                else DEFAULT_AGY_PROFILE_ID
            )
            print("—— 实机冒烟 1：Antigravity CLI（--live-agy）——")
            ok_agy, agy_logs = await _run_gateway_live_suite(
                gateway,
                label="live-agy",
                role_tier="TIER1_ADVISOR",
                profile_id=DEFAULT_AGY_PROFILE_ID,
                target_spec=agy_spec,
                timeout_sec=args.timeout,
            )
            for line in agy_logs:
                print(line)
            all_ok = all_ok and ok_agy

        if args.live_api:
            target_profile = gateway.router.get_profile(args.live_api)
            if not isinstance(target_profile, OpenAIApiProfileConfig):
                print(
                    f"[错误] --live-api 目标 {args.live_api!r} 的类型为 "
                    f"{target_profile.provider_type!r}，必须为 'openai_api'。",
                    file=sys.stderr,
                )
                return 2
            print(f"—— 实机冒烟 2：OpenAI 兼容 API（--live-api {args.live_api}）——")
            ok_api, api_logs = await _run_gateway_live_suite(
                gateway,
                label=f"live-api:{args.live_api}",
                role_tier="TIER2_CHIEF",
                profile_id=args.live_api,
                target_spec=args.live_api,
                timeout_sec=args.timeout,
            )
            for line in api_logs:
                print(line)
            all_ok = all_ok and ok_api

    return 0 if all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    """构造实机冒烟脚本 CLI 参数解析器。"""
    parser = argparse.ArgumentParser(
        description="Civ5 多模型统一网关（LLMGateway）网关级可选实机冒烟脚本",
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        default=None,
        help="可选网关 JSON 配置文件路径",
    )
    parser.add_argument(
        "--live-agy",
        action="store_true",
        default=False,
        help="启用真实 Antigravity CLI 端到端冒烟（热切换 + 探活 + 流式文本 + 结构化输出）",
    )
    parser.add_argument(
        "--live-api",
        dest="live_api",
        default=None,
        metavar="PROFILE_ID",
        help="启用指定 OpenAI 兼容 API Profile 端到端冒烟（可配合配置或 CIV5_LLM_LIVE_* 环境变量）",
    )
    parser.add_argument(
        "--agy-model",
        dest="agy_model",
        default=None,
        help="仅配合 --live-agy 使用：可选覆写 Antigravity 模型名称",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=45.0,
        help="单次实机调用最大超时秒数（默认 45.0）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """脚本主入口：无 `--live-*` 参数时安全跳过退 `0`，否则执行选定实机冒烟。"""
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.live_agy and not args.live_api:
        print(
            "[跳过] 未指定 --live-agy 或 --live-api 参数，网关级实机冒烟已安全跳过（退出码 0，零额度消耗）。"
        )
        return 0

    try:
        return asyncio.run(_run_async(args))
    except LlmConfigError as exc:
        print(f"[配置错误] {exc.message}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[实机冒烟异常] {type(exc).__name__}: {redact_secrets(str(exc))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
