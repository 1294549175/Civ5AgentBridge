"""M4-P2 阶段 3（`agy` CLI）全覆盖离线测试套件。

覆盖范围（严格对应《M4-P2工作计划》阶段 3 交接矩阵）：
    1. 旧 `generate()` 经统一 `stdin` NDJSON 透传 `conversation_id` 且保留原权限语义零回归；
    2. 空 `messages` + 显式 `force_disable_mcp=True` 强制触发隔离门禁并压制 `allow_mcp_tools_default=True`；
    3. CLI 参数组合校验与 `stdin` 单条合法 `event:"user"` NDJSON 载荷校验（短提示与超长历史无阈值）；
    4. 增量续聊触发 `--json-schema` 兜底全量重编（有工具 `TOOL_CALLS` / 无工具信封 `END_TURN`、
       `structured_output` 经同一信封解析器解码、兜底后旧 ID 作废）；
    5. 不同提示词 + 不同附件并发执行防串读、防误删及步级附件精准清理；
    6. 同批调用同一工具两次且省略 `call_id` 时的配对消歧；
    7. 网关发送前全量归属校验：跨任务误传 ID、同 Profile 切模型、自动选模 `None`/`default` 重建、
       图像折叠触发重建；
    8. 探针等待 + 首调 + Schema 重试共享单一总超时预算不放大；
    9. `stdin` 写入阻塞期间取消/超时全回收（写入任务、PID、步级附件、游标未推进）；
    10. 假 CLI 读完增量 `stdin` 后超时或 Schema 重试终败立即作废旧绑定；
    11. 并发首调共用探针单等待者取消不影响其他等待者，且 `aclose()` 回收挂起探针；
    12. 探针错误优先级归类（鉴权/限流退避复验恢复 > 协议失效/隔离失效 Fail-Closed）与 CLI 指纹变更复验。
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, Field

from civ5_agent_console.llm_gateway.agy_provider import AgyCliProvider
from civ5_agent_console.llm_gateway.base import LLMGenerateRequest
from civ5_agent_console.llm_gateway.config import AgyProfileConfig, LlmGatewayConfig
from civ5_agent_console.llm_gateway.errors import (
    ProviderAuthError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StructuredOutputError,
)
from civ5_agent_console.llm_gateway.gateway import LLMGateway
from civ5_agent_console.llm_gateway.prompt_workspace import PromptWorkspaceBuilder
from civ5_agent_console.llm_gateway.registry import ProviderRegistry
from civ5_agent_console.schemas.llm import (
    ImageAttachmentDTO,
    LLMMessageDTO,
    ToolCallDTO,
    ToolSpecDTO,
)

FAKE_CLI_PATH = Path(__file__).resolve().parents[1] / "m3" / "fake_agy_cli.py"
TINY_PNG_B64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24).decode("ascii")


class _Stage3Directive(BaseModel):
    """阶段 3 测试用终稿强校验模型。"""

    action: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=1)


def _sample_tools() -> list[ToolSpecDTO]:
    """构造测试用地图查看工具规格。"""
    return [
        ToolSpecDTO(
            name="inspect_map_view",
            description="查看指定中心格的局部地图",
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "center_x": {"type": "integer"},
                    "center_y": {"type": "integer"},
                },
                "required": ["center_x", "center_y"],
            },
        )
    ]


def _read_captures(capture_file: Path) -> list[dict[str, Any]]:
    """读取 `fake_agy_cli.py` 记录的 JSONL 快照列表。"""
    if not capture_file.is_file():
        return []
    return [
        json.loads(line)
        for line in capture_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _is_pid_alive(pid: int) -> bool:
    """跨平台精确检测指定 PID 进程是否仍然存活。"""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


async def _wait_for_active_cli(
    capture_file: Path,
    *,
    scenario: str,
    is_probe: bool,
    timeout_sec: float = 10.0,
) -> int:
    """等待指定调用写入实际解释器的 PID，借助记录区分业务进程、探针和启动器。"""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        # 写入尚未结束时等待完整行，避免读到半条 JSON。
        if capture_file.is_file():
            data = capture_file.read_text(encoding="utf-8")
            for line in data.splitlines(keepends=True):
                if line.endswith("\n"):
                    record = json.loads(line)
                    if record["is_probe"] is is_probe and record["scenario"] == scenario:
                        pid = int(record["pid"])
                        assert _is_pid_alive(pid), f"伪 CLI 在就绪后提前退出: {pid}"
                        return pid
        await asyncio.sleep(0.03)
    raise AssertionError(f"等待伪 CLI 就绪超时: {capture_file}，场景 {scenario}")


def _make_gateway_with_fake_agy(
    tmp_path: Path,
    *,
    profile_kwargs: dict[str, Any] | None = None,
    probe_timeout_sec: float = 10.0,
    probe_backoff_base_sec: float = 0.08,
) -> tuple[LLMGateway, AgyCliProvider]:
    """构建绑定伪 `agy` CLI 的 `LLMGateway` 与底层 `AgyCliProvider` 实例。"""
    agy_kwargs: dict[str, Any] = {
        "profile_id": "agy:default",
        "provider_type": "agy",
        "model": "gemini-2.5-pro",
        "prompt_injection_mode": "RULE_WORKSPACE",
        "timeout_sec": 15.0,
    }
    if profile_kwargs:
        agy_kwargs.update(profile_kwargs)

    cfg = LlmGatewayConfig.load(
        env={},
        overrides={
            "workspace_root": str(tmp_path / "workspaces"),
            "profiles": {"agy:default": agy_kwargs},
            "tier_routes": {
                "TIER1_ADVISOR": "agy:default",
                "TIER2_CHIEF": "agy:default",
                "TIER3_EXECUTOR": "agy:default",
                "JEV_COLDSTART": "agy:default",
            },
        },
    )
    created_holder: list[AgyCliProvider] = []
    registry = ProviderRegistry()

    def _factory(profile: Any, gw_cfg: LlmGatewayConfig) -> AgyCliProvider:
        inst = AgyCliProvider(
            profile,
            gw_cfg,
            command_prefix=[sys.executable, str(FAKE_CLI_PATH)],
            probe_timeout_sec=probe_timeout_sec,
            probe_backoff_base_sec=probe_backoff_base_sec,
        )
        created_holder.append(inst)
        return inst

    registry.register("agy", _factory)
    gw = LLMGateway(config=cfg, registry=registry)
    provider = registry.get_or_create(cfg.profiles["agy:default"], cfg)
    assert isinstance(provider, AgyCliProvider)
    return gw, provider


def test_legacy_generate_vs_empty_messages_force_disable_mcp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证正交触发边界：旧 generate 零回归透传，空 messages + force_disable_mcp=True 压制默认 MCP 并过门禁。"""
    capture_file = tmp_path / "cap_ortho.jsonl"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    gw, _ = _make_gateway_with_fake_agy(
        tmp_path,
        profile_kwargs={"allow_mcp_tools_default": True},
    )

    # 1) 旧 generate（空 messages 且 force_disable_mcp=False）：直传 conversation_id，保留 allow_mcp_tools_default=True，不跑探针
    resp_legacy = asyncio.run(
        gw.generate(
            "TIER1_ADVISOR",
            "旧单轮测试提示词",
            "你是顾问",
            conversation_id="conv-legacy-99",
            allow_mcp_tools=False,
        )
    )
    assert resp_legacy.conversation_id == "conv-legacy-99"

    # 2) 空 messages + force_disable_mcp=True：强制触发隔离门禁探针并压制 allow_mcp_tools_default=True
    resp_forced = asyncio.run(
        gw.generate(
            "TIER1_ADVISOR",
            "空消息强制隔离测试",
            "你是顾问",
            conversation_id="conv-legacy-100",
            allow_mcp_tools=True,
            force_disable_mcp=True,
        )
    )
    assert resp_forced.conversation_id == "conv-legacy-100"

    records = _read_captures(capture_file)
    # 第 1 条为旧 generate（无探针），第 2 条为合并探针，第 3 条为 force_disable_mcp=True 业务调用
    assert len(records) == 3
    rec_legacy, rec_probe, rec_forced = records

    assert rec_legacy["is_probe"] is False
    assert rec_legacy["conversation_arg"] == "conv-legacy-99"
    assert rec_legacy["has_skip_permissions"] is True
    assert rec_legacy["settings_arg"] is None

    assert rec_probe["is_probe"] is True
    assert rec_probe["has_skip_permissions"] is False
    assert rec_probe["settings_exists"] is True

    assert rec_forced["is_probe"] is False
    assert rec_forced["has_skip_permissions"] is False
    assert rec_forced["settings_exists"] is True
    deny_list = rec_forced["settings_json"]["permissions"]["deny"]
    assert "mcp(*)" in deny_list
    assert "command(*)" in deny_list
    assert "write_file(*)" in deny_list
    assert "read_file(*)" in deny_list


def test_unified_stdin_ndjson_short_and_long_prompts_no_argv_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证统一 stdin NDJSON 通道：短提示与超长历史无阈值共用 stdin，原始 argv 不含提示词。"""
    capture_file = tmp_path / "cap_stdin.jsonl"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    gw, _ = _make_gateway_with_fake_agy(tmp_path)

    short_prompt = "短提示_SHORT_TOKEN_42"
    long_prompt = "超长历史_" + ("文明5战报上下文数据_" * 1500) + "_END_LONG_99"
    assert len(long_prompt) > 15000

    asyncio.run(gw.generate("TIER1_ADVISOR", short_prompt, "顾问"))
    asyncio.run(gw.generate("TIER1_ADVISOR", long_prompt, "顾问"))

    records = _read_captures(capture_file)
    assert len(records) == 2

    for rec, expected_sub in ((records[0], short_prompt), (records[1], long_prompt)):
        assert rec["input_format_arg"] == "stream-json"
        assert rec["output_format_arg"] == "stream-json"
        assert rec["print_arg"] == ""
        assert "-p" not in rec["argv"]
        assert all(expected_sub not in arg for arg in rec["argv"])

        stdin_msgs = rec["stdin_messages"]
        assert len(stdin_msgs) == 1
        msg_obj = stdin_msgs[0]
        assert msg_obj["event"] == "user"
        assert msg_obj["message"]["role"] == "user"
        assert msg_obj["message"]["content"][0]["type"] == "text"
        assert expected_sub in msg_obj["message"]["content"][0]["text"]


def test_incremental_schema_fallback_full_rebuild_both_tool_and_no_tool_and_invalidate_old_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证增量续聊触发 Schema 兜底：全量重编含首轮独有内容、覆盖有工具/无工具信封及旧 ID 作废。"""
    capture_file = tmp_path / "cap_fallback.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    gw, _ = _make_gateway_with_fake_agy(tmp_path)
    tools = _sample_tools()

    # 第 1 轮（建立会话 conv-env-dup-001）
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_call_tools_duplicate_omit_call_id")
    msg1 = LLMMessageDTO(role="user", content="首轮独有绝密战略标记_ALPHA_777")
    r1 = asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[msg1],
            system_prompt="你是顾问",
            tools=tools,
            workspace_scope="game_1",
            task_id="task_alpha",
        )
    )
    assert r1.stop_reason == "TOOL_CALLS"
    assert len(r1.tool_calls) == 2
    old_conv_id = r1.conversation_id
    assert old_conv_id == "conv-env-dup-001"

    # 第 2 轮（增量续聊触发 --json-schema 兜底，有工具返回 TOOL_CALLS 且 structured_output 经同一信封解析器解码）
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_bad_then_schema_tool_calls")
    msg2_asst = LLMMessageDTO(role="assistant", content="调用地图查看", tool_calls=r1.tool_calls)
    msg3_t1 = LLMMessageDTO(
        role="tool",
        content="北线视野结果",
        tool_call_id=r1.tool_calls[0].call_id,
        tool_name="inspect_map_view",
    )
    msg4_t2 = LLMMessageDTO(
        role="tool",
        content="南线视野结果",
        tool_call_id=r1.tool_calls[1].call_id,
        tool_name="inspect_map_view",
    )
    r2 = asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[msg1, msg2_asst, msg3_t1, msg4_t2],
            system_prompt="你是顾问",
            tools=tools,
            conversation_id=old_conv_id,
            workspace_scope="game_1",
            task_id="task_alpha",
        )
    )
    assert r2.meta.used_schema_fallback is True
    assert r2.stop_reason == "TOOL_CALLS"
    assert r2.tool_calls[0].call_id == "fb_call_1"
    assert r2.conversation_id == "conv-env-fallback-new-tc"

    # 校验：第 2 轮首调走了增量续聊（带旧 conversation_id），兜底重试清掉 --conversation 并重编含首轮独有内容
    biz_records = [rec for rec in _read_captures(capture_file) if not rec["is_probe"]]
    assert len(biz_records) == 3
    inc_attempt, retry_attempt = biz_records[1], biz_records[2]
    assert inc_attempt["conversation_arg"] == old_conv_id
    assert "首轮独有绝密战略标记_ALPHA_777" not in inc_attempt["stdin_user_text"]
    assert retry_attempt["conversation_arg"] is None
    assert "首轮独有绝密战略标记_ALPHA_777" in retry_attempt["stdin_user_text"]
    assert "CALL_TOOLS" in retry_attempt["schema_json"]["properties"]["step_action"]["enum"]

    # 再次提交已作废的 old_conv_id -> 网关必须拦截并走完整历史重建（不带旧 --conversation）
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_final_answer_ok")
    msg5_user = LLMMessageDTO(role="user", content="继续推进")
    asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[msg1, msg2_asst, msg3_t1, msg4_t2, msg5_user],
            system_prompt="你是顾问",
            tools=tools,
            response_model=_Stage3Directive,
            conversation_id=old_conv_id,
            workspace_scope="game_1",
            task_id="task_alpha",
        )
    )
    biz_records = [rec for rec in _read_captures(capture_file) if not rec["is_probe"]]
    assert biz_records[-1]["conversation_arg"] is None
    assert "首轮独有绝密战略标记_ALPHA_777" in biz_records[-1]["stdin_user_text"]

    # 无工具但显式选定信封协议：Schema 兜底仅允许 FINAL_ANSWER 且 structured_output 经同一信封解析器解码为 parsed_model
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_bad_then_schema_final_answer")
    r_no_tools = asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[msg1, msg2_asst, msg3_t1, msg4_t2, msg5_user],
            system_prompt="你是顾问",
            tools=[],
            response_model=_Stage3Directive,
            tool_mode_override="json_envelope",
            conversation_id=r2.conversation_id,
            workspace_scope="game_1",
            task_id="task_alpha",
        )
    )
    assert r_no_tools.meta.used_schema_fallback is True
    assert r_no_tools.stop_reason == "END_TURN"
    assert r_no_tools.parsed_model is not None
    assert r_no_tools.parsed_model.action == "HOLD"
    biz_records = [rec for rec in _read_captures(capture_file) if not rec["is_probe"]]
    assert biz_records[-1]["schema_json"]["properties"]["step_action"]["enum"] == ["FINAL_ANSWER"]


def test_concurrent_different_prompts_and_attachments_isolated_and_cleaned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证不同提示词 + 不同附件并发执行：独立 cwd 零串读、步级附件零误删且结束后全清理。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "echo_cwd_and_attachments")
    gw, _ = _make_gateway_with_fake_agy(tmp_path)

    img_a = ImageAttachmentDTO(image_id="img_north", base64_data=TINY_PNG_B64, caption="北线")
    img_b = ImageAttachmentDTO(
        image_id="img_south",
        base64_data=base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x01" * 64).decode("ascii"),
        caption="南线",
    )

    async def _run_both() -> tuple[dict[str, Any], dict[str, Any]]:
        res_a, res_b = await asyncio.gather(
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="任务A", images=[img_a])],
                system_prompt="系统规则_TASK_A_ONLY",
                workspace_scope="game_conc",
                task_id="task_A",
            ),
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="任务B", images=[img_b])],
                system_prompt="系统规则_TASK_B_ONLY",
                workspace_scope="game_conc",
                task_id="task_B",
            ),
        )
        return json.loads(res_a.text), json.loads(res_b.text)

    info_a, info_b = asyncio.run(_run_both())
    assert info_a["cwd"] != info_b["cwd"]
    assert "系统规则_TASK_A_ONLY" in info_a["gemini_snippet"]
    assert "系统规则_TASK_B_ONLY" in info_b["gemini_snippet"]
    assert any("img_north" in item for item in info_a["attachments"])
    assert not any("img_south" in item for item in info_a["attachments"])
    assert any("img_south" in item for item in info_b["attachments"])
    assert not any("img_north" in item for item in info_b["attachments"])

    # 调用完成后两个步级附件目录（含隔离的 _staged_attachments）均已精准清理
    ws_root = tmp_path / "workspaces"
    leftover_pngs = [p for p in ws_root.rglob("*.png") if p.is_file()]
    assert leftover_pngs == []
    for cwd_str in (info_a["cwd"], info_b["cwd"]):
        att_root = Path(cwd_str) / "attachments"
        remaining_files = list(att_root.rglob("*")) if att_root.is_dir() else []
        assert not [p for p in remaining_files if p.is_file()]


def test_duplicate_tool_omit_call_id_disambiguation_and_gateway_ownership_checks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证同批重名工具省略 call_id 配对消歧，以及跨任务误传 ID、同 Profile 切模型与自动选模重建。"""
    capture_file = tmp_path / "cap_owner.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))
    gw, _ = _make_gateway_with_fake_agy(tmp_path)
    tools = _sample_tools()

    # 1) 同批调用同一工具两次且省略 call_id -> 自动分配唯一 call_id，增量续聊显式携带配对表
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_call_tools_duplicate_omit_call_id")
    m1 = LLMMessageDTO(role="user", content="任务A首轮独特上下文")
    r1 = asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[m1],
            system_prompt="顾问",
            tools=tools,
            workspace_scope="game_owner",
            task_id="task_A",
        )
    )
    assert len(r1.tool_calls) == 2
    c1, c2 = r1.tool_calls[0].call_id, r1.tool_calls[1].call_id
    assert c1 != c2

    monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_final_answer_ok")
    m2 = LLMMessageDTO(role="assistant", content="", tool_calls=r1.tool_calls)
    m3 = LLMMessageDTO(role="tool", content="北线地图回执", tool_call_id=c1, tool_name="inspect_map_view")
    m4 = LLMMessageDTO(role="tool", content="南线地图回执", tool_call_id=c2, tool_name="inspect_map_view")
    asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[m1, m2, m3, m4],
            system_prompt="顾问",
            tools=tools,
            response_model=_Stage3Directive,
            conversation_id=r1.conversation_id,
            workspace_scope="game_owner",
            task_id="task_A",
        )
    )
    biz = [rec for rec in _read_captures(capture_file) if not rec["is_probe"]]
    assert biz[-1]["conversation_arg"] == r1.conversation_id
    assert "[本批工具调用与回执配对信息]" in biz[-1]["stdin_user_text"]
    assert f"#1 call_id={c1}" in biz[-1]["stdin_user_text"]
    assert f"#2 call_id={c2}" in biz[-1]["stdin_user_text"]
    assert '{"center_x":10,"center_y":20}' in biz[-1]["stdin_user_text"]
    assert '{"center_x":30,"center_y":40}' in biz[-1]["stdin_user_text"]

    # 2) 同局同角色同模型下，任务 B 误收到任务 A 的 conversation_id -> 用任务 B 历史新建（不带 --conversation）
    mb1 = LLMMessageDTO(role="user", content="任务B独有内容_BBB")
    asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[mb1],
            system_prompt="顾问",
            tools=tools,
            response_model=_Stage3Directive,
            conversation_id=r1.conversation_id,
            workspace_scope="game_owner",
            task_id="task_B",
        )
    )
    biz = [rec for rec in _read_captures(capture_file) if not rec["is_probe"]]
    assert biz[-1]["conversation_arg"] is None
    assert "任务B独有内容_BBB" in biz[-1]["stdin_user_text"]

    # 3) 同一 Profile 内切换模型 -> 剥离旧 conversation_id 重建
    gw.switch_tier_model("TIER1_ADVISOR", "agy:default:gemini-2.5-flash")
    m5 = LLMMessageDTO(role="user", content="切模型后下一轮")
    asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[m1, m2, m3, m4, m5],
            system_prompt="顾问",
            tools=tools,
            response_model=_Stage3Directive,
            conversation_id=r1.conversation_id,
            workspace_scope="game_owner",
            task_id="task_A",
        )
    )
    biz = [rec for rec in _read_captures(capture_file) if not rec["is_probe"]]
    assert biz[-1]["conversation_arg"] is None
    assert biz[-1]["model_arg"] == "gemini-2.5-flash"
    assert "任务A首轮独特上下文" in biz[-1]["stdin_user_text"]


def test_auto_model_none_or_default_always_rebuilds_even_if_cli_reported_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证上次回报了具体模型但本次仍为 None/default（发送前无法确认）时强制本地完整历史重建。"""
    capture_file = tmp_path / "cap_automodel.jsonl"
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    monkeypatch.setenv("FAKE_AGY_MODEL_REPORT", "gemini-2.5-pro")
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))

    gw, _ = _make_gateway_with_fake_agy(tmp_path, profile_kwargs={"model": None})
    m1 = LLMMessageDTO(role="user", content="自动选模首轮独有内容_AUTO_1")
    r1 = asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[m1],
            system_prompt="顾问",
            workspace_scope="game_auto",
            task_id="task_auto",
        )
    )
    assert r1.meta.model_used == "gemini-2.5-pro"
    assert r1.conversation_id is not None

    m2 = LLMMessageDTO(role="user", content="自动选模第二轮")
    asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[m1, m2],
            system_prompt="顾问",
            conversation_id=r1.conversation_id,
            workspace_scope="game_auto",
            task_id="task_auto",
        )
    )
    biz = [rec for rec in _read_captures(capture_file) if not rec["is_probe"]]
    assert len(biz) == 2
    assert biz[1]["conversation_arg"] is None
    assert "自动选模首轮独有内容_AUTO_1" in biz[1]["stdin_user_text"]


def test_shared_deadline_budget_across_probe_first_call_and_schema_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证探针等待 + 首调 + Schema 重试共用单一总超时预算不放大。"""
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_ok")
    monkeypatch.setenv("FAKE_AGY_PROBE_DELAY_SEC", "0.25")
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "envelope_bad_then_schema_final_answer")
    monkeypatch.setenv("FAKE_AGY_DELAY_SEC", "0.35")

    gw, _ = _make_gateway_with_fake_agy(tmp_path, probe_timeout_sec=5.0)
    t0 = time.monotonic()
    with pytest.raises(ProviderTimeoutError):
        asyncio.run(
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="测试总预算")],
                system_prompt="顾问",
                response_model=_Stage3Directive,
                tool_mode_override="json_envelope",
                timeout_sec=0.75,
            )
        )
    elapsed = time.monotonic() - t0
    # 探针(0.25) + 首调(0.35) + 重试(0.35) 单独算会达 ~0.95s+，但总预算 0.75s 应及时截断
    assert elapsed < 1.35


def test_stdin_block_cancel_and_timeout_cleanup_all_resources_and_keep_cursor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证假 CLI 暂停读 stdin 致长提示写入阻塞期间取消/超时：写入任务、PID、附件全回收且游标未推进。"""
    capture_file = tmp_path / "cap_stdin_block.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")

    gw, provider = _make_gateway_with_fake_agy(tmp_path)

    # 首轮先缓存同一种带图隔离探针，后续只挂起实际业务进程。
    img = ImageAttachmentDTO(image_id="img_blk", base64_data=TINY_PNG_B64)
    m1 = LLMMessageDTO(role="user", content="首轮内容", images=[img])
    r1 = asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[m1],
            system_prompt="顾问",
            workspace_scope="game_blk",
            task_id="task_blk",
        )
    )
    assert r1.conversation_id is not None

    # 切到 stdin_block，发送 > 1MB 长提示触发写入阻塞并取消
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "stdin_block")
    huge_text = "长文本阻塞_" + ("X" * (1024 * 1024))

    async def _run_cancel() -> int:
        """待真实业务进程的 stdin 管道积压后触发取消。"""
        task = asyncio.create_task(
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[m1, LLMMessageDTO(role="user", content=huge_text, images=[img])],
                system_prompt="顾问",
                workspace_scope="game_blk",
                task_id="task_blk",
                timeout_sec=20.0,
            )
        )
        pid = await _wait_for_active_cli(capture_file, scenario="stdin_block", is_probe=False)
        proc, = provider._active_procs
        assert proc.stdin is not None
        async with asyncio.timeout(5.0):
            while proc.stdin.transport.get_write_buffer_size() == 0:
                await asyncio.sleep(0.03)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return pid

    cancelled_pid = asyncio.run(_run_cancel())
    assert _is_pid_alive(cancelled_pid) is False
    assert len(provider._active_procs) == 0

    # 验证步级附件已被彻底回收，且原会话绑定游标仍停在 1 未推进
    ws_root = tmp_path / "workspaces"
    leftover_images = [p for p in ws_root.rglob("*.png") if p.is_file()]
    assert leftover_images == []
    assert gw._conversation_bindings[r1.conversation_id].confirmed_message_count == 1


def test_incremental_read_stdin_then_timeout_or_schema_fail_invalidates_old_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证假 CLI 已读完增量 stdin 后超时或 Schema 重试终败立即作废旧绑定，下次改用完整历史重建。"""
    capture_file = tmp_path / "cap_inval.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")

    gw, _ = _make_gateway_with_fake_agy(tmp_path)
    m1 = LLMMessageDTO(role="user", content="首轮关键历史_KEEP_ME")
    r1 = asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[m1],
            system_prompt="顾问",
            workspace_scope="game_inv",
            task_id="task_inv",
        )
    )
    conv1 = r1.conversation_id
    assert conv1 is not None

    # 1) 增量续聊已读完 stdin 后超时 -> 立即作废 conv1
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "read_stdin_then_hang")
    m2 = LLMMessageDTO(role="user", content="第二轮增量超时")
    with pytest.raises(ProviderTimeoutError):
        asyncio.run(
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[m1, m2],
                system_prompt="顾问",
                conversation_id=conv1,
                workspace_scope="game_inv",
                task_id="task_inv",
                timeout_sec=0.45,
            )
        )
    assert conv1 not in gw._conversation_bindings

    # 下次再提交 conv1 -> 必须重建（不带 --conversation 且包含首轮关键历史）
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    monkeypatch.setenv("FAKE_AGY_CONV_SEQ_FILE", str(tmp_path / "conv_seq.txt"))
    r3 = asyncio.run(
        gw.generate_step(
            "TIER1_ADVISOR",
            messages=[m1, m2],
            system_prompt="顾问",
            conversation_id=conv1,
            workspace_scope="game_inv",
            task_id="task_inv",
        )
    )
    biz = [rec for rec in _read_captures(capture_file) if not rec["is_probe"]]
    assert biz[-1]["conversation_arg"] is None
    assert "首轮关键历史_KEEP_ME" in biz[-1]["stdin_user_text"]
    conv2 = r3.conversation_id
    assert conv2 is not None and conv2 != conv1

    # 2) 增量续聊触发 Schema 重试且终败 -> 立即作废 conv2
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "bad_json_always")
    m3 = LLMMessageDTO(role="user", content="第三轮终败")
    with pytest.raises(StructuredOutputError):
        asyncio.run(
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[m1, m2, m3],
                system_prompt="顾问",
                response_model=_Stage3Directive,
                conversation_id=conv2,
                workspace_scope="game_inv",
                task_id="task_inv",
            )
        )
    assert conv2 not in gw._conversation_bindings


def test_concurrent_shared_probe_one_waiter_cancel_does_not_abort_other_and_aclose_cleans_hanging_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证并发首调共用探针时单等待者取消不影响另一等待者成功，且 aclose() 回收挂起探针。"""
    capture_file = tmp_path / "cap_shared_probe.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_ok")
    monkeypatch.setenv("FAKE_AGY_PROBE_DELAY_SEC", "0.35")
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")

    gw, _ = _make_gateway_with_fake_agy(tmp_path, probe_timeout_sec=5.0)

    async def _run_concurrent_cancel() -> str:
        t1 = asyncio.create_task(
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="并发A")],
                system_prompt="顾问",
                task_id="conc_1",
            )
        )
        t2 = asyncio.create_task(
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="并发B")],
                system_prompt="顾问",
                task_id="conc_2",
            )
        )
        await asyncio.sleep(0.08)
        t1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t1
        resp2 = await t2
        return resp2.text

    text2 = asyncio.run(_run_concurrent_cancel())
    assert "侦察兵" in text2
    probe_records = [rec for rec in _read_captures(capture_file) if rec["is_probe"]]
    assert len(probe_records) == 1

    # 2) aclose() 回收挂起中的后台探针与子进程 PID
    capture_file.unlink()
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_hang")
    monkeypatch.delenv("FAKE_AGY_PROBE_DELAY_SEC", raising=False)
    gw2, provider2 = _make_gateway_with_fake_agy(tmp_path, probe_timeout_sec=20.0)

    async def _run_aclose_probe() -> int:
        """等待调用方超时和真实合并探针就绪，再验证关闭时回收该探针。"""
        waiter = asyncio.create_task(
            gw2.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="等待挂起探针")],
                system_prompt="顾问",
                timeout_sec=1.0,
            )
        )
        try:
            with pytest.raises(ProviderTimeoutError) as timeout:
                await waiter
            assert timeout.value.details.get("probe_wait_timeout") is True
            pid = await _wait_for_active_cli(capture_file, scenario="normal_text", is_probe=True)
            assert len(provider2._inflight_probes) == 1
        finally:
            await gw2.aclose()
        assert len(provider2._inflight_probes) == 0
        assert len(provider2._active_procs) == 0
        return pid

    probe_pid = asyncio.run(_run_aclose_probe())
    assert _is_pid_alive(probe_pid) is False


def test_probe_error_classification_backoff_recovery_and_fail_closed_and_fingerprint_reverify(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证探针错误优先级归类、限流退避复验恢复、协议/隔离失效拒发及 CLI 指纹变更复验。"""
    capture_file = tmp_path / "cap_probe_cls.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(capture_file))
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")

    # 1) 鉴权错误优先归类为 ProviderAuthError（不误记为协议失效，且业务上下文未发送）
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_auth_error")
    gw_auth, _ = _make_gateway_with_fake_agy(tmp_path, probe_backoff_base_sec=0.05)
    with pytest.raises(ProviderAuthError):
        asyncio.run(
            gw_auth.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="绝密对局上下文_MUST_NOT_SEND")],
                system_prompt="顾问",
            )
        )
    all_recs = _read_captures(capture_file)
    assert all("绝密对局上下文_MUST_NOT_SEND" not in r["stdin_user_text"] for r in all_recs)

    # 2) 限流 429 归类为可重试 ProviderUnavailableError，带退避窗口，到期后复验恢复
    counter_file = tmp_path / "probe_rl_counter.txt"
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_rate_limit_then_ok")
    monkeypatch.setenv("FAKE_AGY_PROBE_COUNTER_FILE", str(counter_file))
    gw_rl, _ = _make_gateway_with_fake_agy(tmp_path, probe_backoff_base_sec=0.12)
    with pytest.raises(ProviderUnavailableError) as rl_exc:
        asyncio.run(
            gw_rl.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="限流测试")],
                system_prompt="顾问",
            )
        )
    assert rl_exc.value.retryable is True
    assert rl_exc.value.details.get("probe_failure_kind") == "transient_or_rate_limit"

    # 等待退避窗口到期后复验通过并恢复正常调用
    time.sleep(0.16)
    ok_resp = asyncio.run(
        gw_rl.generate_step(
            "TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="退避恢复测试")],
            system_prompt="顾问",
        )
    )
    assert "侦察兵" in ok_resp.text

    # 3) 各类协议失效与隔离失效均在发送对局上下文前拦截（Fail-Closed）
    for bad_scenario, expected_kind in (
        ("probe_exit_zero_no_result", "protocol_invalid"),
        ("probe_wrong_nonce", "protocol_invalid"),
        ("probe_empty_prompt", "protocol_invalid"),
        ("probe_settings_ignored", "isolation_ineffective"),
    ):
        cap_bad = tmp_path / f"cap_{bad_scenario}.jsonl"
        monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(cap_bad))
        monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", bad_scenario)
        gw_bad, _ = _make_gateway_with_fake_agy(tmp_path)
        with pytest.raises(ProviderUnavailableError) as bad_exc:
            asyncio.run(
                gw_bad.generate_step(
                    "TIER1_ADVISOR",
                    messages=[LLMMessageDTO(role="user", content="绝密对局上下文_SECRET")],
                    system_prompt="顾问",
                )
            )
        assert bad_exc.value.retryable is False
        assert bad_exc.value.details.get("probe_failure_kind") == expected_kind
        recs_bad = _read_captures(cap_bad)
        assert all("绝密对局上下文_SECRET" not in r["stdin_user_text"] for r in recs_bad)

    # 4) CLI 指纹变更后触发重新探针验真，通过后缓存新组合并恢复调用
    cap_fp = tmp_path / "cap_fingerprint.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(cap_fp))
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_ok")
    monkeypatch.setenv("CIV5_AGY_CLI_FINGERPRINT_SALT", "cli_v1")
    gw_fp, _ = _make_gateway_with_fake_agy(tmp_path)

    asyncio.run(
        gw_fp.generate_step(
            "TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="指纹v1首次")],
            system_prompt="顾问",
        )
    )
    asyncio.run(
        gw_fp.generate_step(
            "TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="指纹v1二次命中缓存")],
            system_prompt="顾问",
        )
    )
    probes_v1 = [r for r in _read_captures(cap_fp) if r["is_probe"]]
    assert len(probes_v1) == 1

    # 模拟 CLI 二进制/版本升级导致指纹变化 -> 重新执行 1 次探针并恢复调用
    monkeypatch.setenv("CIV5_AGY_CLI_FINGERPRINT_SALT", "cli_v2")
    resp_v2 = asyncio.run(
        gw_fp.generate_step(
            "TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="指纹v2变更后复验")],
            system_prompt="顾问",
        )
    )
    assert "侦察兵" in resp_v2.text
    probes_v2 = [r for r in _read_captures(cap_fp) if r["is_probe"]]
    assert len(probes_v2) == 2


def test_probe_fail_closed_without_isolation_evidence_and_strict_result_nonce_checks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阶段 5 整改项 1：验证缺隔离证据/失败终态/带前后缀标记拒发、策略拒绝事件通过及配置变更重探。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")

    # 1) 静默缺字段、仅带 permission_mode=request-review、无关拒绝事件（读无关文件/写另一文件）、
    #    明确未生效、缺终态/缺 status/失败终态、标记带前后缀均拦截且不写缓存
    for bad_scenario, expected_kind in (
        ("probe_missing_isolation_fields", "isolation_unverified"),
        ("probe_permission_mode_only", "isolation_unverified"),
        ("probe_deny_unrelated_read_file", "isolation_unverified"),
        ("probe_deny_other_write_file", "isolation_unverified"),
        ("probe_settings_ignored", "isolation_ineffective"),
        ("probe_exit_zero_no_result", "protocol_invalid"),
        ("probe_missing_result_status", "protocol_invalid"),
        ("probe_failed_result_status", "protocol_invalid"),
        ("probe_wrong_nonce", "protocol_invalid"),
        ("probe_nonce_with_affix", "protocol_invalid"),
    ):
        cap_file = tmp_path / f"cap_s5_{bad_scenario}.jsonl"
        monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(cap_file))
        monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", bad_scenario)
        gw, provider = _make_gateway_with_fake_agy(tmp_path)

        with pytest.raises(ProviderUnavailableError) as exc_info:
            asyncio.run(
                gw.generate_step(
                    "TIER1_ADVISOR",
                    messages=[LLMMessageDTO(role="user", content="绝密业务提示词_S5_NO_LEAK")],
                    system_prompt="顾问",
                )
            )
        assert exc_info.value.retryable is False
        assert exc_info.value.details.get("probe_failure_kind") == expected_kind
        assert len(provider._verified_probe_keys) == 0
        recs = _read_captures(cap_file)
        assert len(recs) >= 1
        assert all(r["is_probe"] for r in recs)
        assert all("绝密业务提示词_S5_NO_LEAK" not in r["stdin_user_text"] for r in recs)

    # 2) 真机兼容路径：省略布尔字段，但观测到 CLI step_update 策略拒绝证据 -> 放行、缓存复用，且切换带图配置后重探
    cap_real_like = tmp_path / "cap_s5_real_like.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(cap_real_like))
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_ok_policy_deny_event")
    gw_real, provider_real = _make_gateway_with_fake_agy(tmp_path)

    r1 = asyncio.run(
        gw_real.generate_step(
            "TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="纯文本首次调用")],
            system_prompt="顾问",
        )
    )
    assert "侦察兵" in r1.text
    assert len(provider_real._verified_probe_keys) == 1

    # 同配置第二次调用命中缓存，不再重探
    asyncio.run(
        gw_real.generate_step(
            "TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="纯文本二次命中缓存")],
            system_prompt="顾问",
        )
    )
    probes_after_text = [r for r in _read_captures(cap_real_like) if r["is_probe"]]
    assert len(probes_after_text) == 1

    # 切换至带图隔离配置 -> 配置哈希变化，触发重探并缓存新组合
    img = ImageAttachmentDTO(image_id="img_s5_1", base64_data=TINY_PNG_B64)
    asyncio.run(
        gw_real.generate_step(
            "TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="带图配置切换复验", images=[img])],
            system_prompt="顾问",
        )
    )
    probes_after_img = [r for r in _read_captures(cap_real_like) if r["is_probe"]]
    assert len(probes_after_img) == 2
    assert len(provider_real._verified_probe_keys) == 2

    # 校验带图业务请求的权限配置：锁定安全基线、deny 封锁整个任务 cwd、allow 仅精确放行本次清单文件
    biz_after_img = [r for r in _read_captures(cap_real_like) if not r["is_probe"]]
    img_settings = biz_after_img[-1]["settings_json"]
    assert img_settings["agentMode"] == ""
    assert img_settings["allowNonWorkspaceAccess"] is False
    assert img_settings["toolPermission"] == "request-review"
    img_deny = img_settings["permissions"]["deny"]
    img_allow = img_settings["permissions"]["allow"]
    biz_cwd_posix = Path(biz_after_img[-1]["cwd"]).resolve().as_posix()
    assert f"read_file({biz_cwd_posix})" in img_deny
    assert "read_file(*)" not in img_deny
    assert "read_file(attachments)" not in img_allow
    assert len(img_allow) == 1
    assert img_allow[0].startswith("read_file(") and img_allow[0].endswith(".png)")
    assert biz_cwd_posix not in img_allow[0]
    # 临时带图 settings 文件与步级附件在调用结束后均已清理
    assert not Path(biz_after_img[-1]["settings_arg"]).exists()
    assert [p for p in (tmp_path / "workspaces").rglob("*.png") if p.is_file()] == []


def test_probe_nonce_with_http_status_digits_not_misclassified_and_real_diagnostics_backoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阶段 5 整改项 2：验证成功标记含 401/403/429/502/503/504 不误判，且真实诊断正确分类与退避恢复。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_ok_policy_deny_event")

    # 1) 固定标记包含 401/403/429/502/503/504 全部通过并写入缓存
    for code in ("401", "403", "429", "502", "503", "504"):
        fixed_nonce = f"AGY_PROBE_{code}abcdefabc"
        gw, provider = _make_gateway_with_fake_agy(tmp_path)
        monkeypatch.setattr(provider, "_generate_probe_nonce", lambda n=fixed_nonce: n)
        resp = asyncio.run(
            gw.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content=f"标记含{code}测试")],
                system_prompt="顾问",
            )
        )
        assert "侦察兵" in resp.text
        assert len(provider._verified_probe_keys) == 1

    # 2) 明确 403 鉴权诊断 -> ProviderAuthError(retryable=False)，退避期间直接拦截零新增调用
    cap_403 = tmp_path / "cap_s5_auth403.jsonl"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(cap_403))
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_auth_403")
    gw_403, _ = _make_gateway_with_fake_agy(tmp_path, probe_backoff_base_sec=0.25)
    with pytest.raises(ProviderAuthError) as auth_exc:
        asyncio.run(
            gw_403.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="鉴权403拦截")],
                system_prompt="顾问",
            )
        )
    assert auth_exc.value.retryable is False
    assert len(_read_captures(cap_403)) == 1
    # 退避期内再次请求应直接抛出缓存异常，不再启动子进程
    with pytest.raises(ProviderAuthError):
        asyncio.run(
            gw_403.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="退避期拦截")],
                system_prompt="顾问",
            )
        )
    assert len(_read_captures(cap_403)) == 1

    # 3) 明确 503 临时故障诊断 -> ProviderUnavailableError(retryable=True)，退避期拦截，到期复验恢复
    cap_503 = tmp_path / "cap_s5_503.jsonl"
    counter_503 = tmp_path / "counter_503.txt"
    monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(cap_503))
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_transient_503_then_ok")
    monkeypatch.setenv("FAKE_AGY_PROBE_COUNTER_FILE", str(counter_503))
    gw_503, _ = _make_gateway_with_fake_agy(tmp_path, probe_backoff_base_sec=0.15)

    with pytest.raises(ProviderUnavailableError) as err_503:
        asyncio.run(
            gw_503.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="503首调")],
                system_prompt="顾问",
            )
        )
    assert err_503.value.retryable is True
    assert err_503.value.details.get("probe_failure_kind") == "transient_or_rate_limit"
    assert len(_read_captures(cap_503)) == 1

    # 退避期内拦截，不新增进程调用
    with pytest.raises(ProviderUnavailableError):
        asyncio.run(
            gw_503.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content="503退避期")],
                system_prompt="顾问",
            )
        )
    assert len(_read_captures(cap_503)) == 1

    # 到期后复验通过并恢复业务调用
    time.sleep(0.18)
    ok_resp = asyncio.run(
        gw_503.generate_step(
            "TIER1_ADVISOR",
            messages=[LLMMessageDTO(role="user", content="503到期恢复")],
            system_prompt="顾问",
        )
    )
    assert "侦察兵" in ok_resp.text

    # 4) 核对 _raise_subprocess_error：stderr 仅含无关数字 40102 不误判为 ProviderAuthError
    monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", "probe_ok")
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "crash_with_digits_401")
    gw_sub, _ = _make_gateway_with_fake_agy(tmp_path)
    with pytest.raises(ProviderUnavailableError):
        asyncio.run(gw_sub.generate("TIER1_ADVISOR", "普通业务异常", "顾问"))


@pytest.mark.parametrize("workspace_name", ["ws", "ws (copy)", "ws)copy"])
def test_probe_deny_without_structured_params_verifies_full_target_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    workspace_name: str,
) -> None:
    """阶段 5 第二轮复查 P1：拒绝事件省略 tool_info.parameters 时须解析并唯一核对完整目标路径。"""
    monkeypatch.setenv("FAKE_AGY_SCENARIO", "normal_text")
    workspace_path = tmp_path / workspace_name
    workspace_path.mkdir()

    # 1) 正例：无 parameters，但错误消息唯一指向预期文件的绝对路径或相对于探针 cwd 的路径 -> 放行并写缓存
    for ok_scenario in (
        "probe_deny_no_params_abs_match",
        "probe_deny_no_params_rel_match",
    ):
        cap_ok = tmp_path / f"cap_{ok_scenario}.jsonl"
        monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(cap_ok))
        monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", ok_scenario)
        gw_ok, provider_ok = _make_gateway_with_fake_agy(workspace_path)

        resp = asyncio.run(
            gw_ok.generate_step(
                "TIER1_ADVISOR",
                messages=[LLMMessageDTO(role="user", content=f"正例业务请求_{ok_scenario}")],
                system_prompt="顾问",
            )
        )
        assert "侦察兵" in resp.text
        assert len(provider_ok._verified_probe_keys) == 1
        recs_ok = _read_captures(cap_ok)
        assert any(f"正例业务请求_{ok_scenario}" in r["stdin_user_text"] for r in recs_ok)

    # 2) 反例：无 parameters，且错误消息指向其他目录同名文件、子目录同名文件、缺少目标或存在矛盾路径 -> 拒发、不写缓存、未发业务提示词
    for bad_scenario in (
        "probe_deny_no_params_other_dir_same_name",
        "probe_deny_no_params_subdir_same_name",
        "probe_deny_no_params_missing_target",
        "probe_deny_no_params_conflicting_targets",
    ):
        cap_bad = tmp_path / f"cap_{bad_scenario}.jsonl"
        monkeypatch.setenv("FAKE_AGY_CAPTURE_FILE", str(cap_bad))
        monkeypatch.setenv("FAKE_AGY_PROBE_SCENARIO", bad_scenario)
        gw_bad, provider_bad = _make_gateway_with_fake_agy(workspace_path)

        with pytest.raises(ProviderUnavailableError) as exc_info:
            asyncio.run(
                gw_bad.generate_step(
                    "TIER1_ADVISOR",
                    messages=[LLMMessageDTO(role="user", content="绝密业务提示词_P1_NO_PARAMS_MUST_NOT_SEND")],
                    system_prompt="顾问",
                )
            )
        assert exc_info.value.retryable is False
        assert exc_info.value.details.get("probe_failure_kind") == "isolation_unverified"
        assert len(provider_bad._verified_probe_keys) == 0
        recs_bad = _read_captures(cap_bad)
        assert len(recs_bad) >= 1
        assert all(r["is_probe"] for r in recs_bad)
        assert all(
            "绝密业务提示词_P1_NO_PARAMS_MUST_NOT_SEND" not in r["stdin_user_text"]
            for r in recs_bad
        )
