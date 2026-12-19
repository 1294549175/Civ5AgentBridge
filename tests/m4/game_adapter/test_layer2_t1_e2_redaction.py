"""通过公开游戏端口验证 E2 协议故障的凭据脱敏和正常回包契约。"""

from __future__ import annotations

import json
import logging
from dataclasses import replace

import pytest

from civ5_agent_console.orchestrator.game_adapter import create_game_adapter, layer2_blockers, layer2_state
from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind, McpToolCallOutcome
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.world_map import PreviewUnitPathResultDTO

from .test_layer1_perception_unit import DiskStore
from .test_layer2_blockers import (
    BRIDGE_TOOL,
    CAPTURE_TOOL,
    OVERVIEW_TOOL,
    BlockerScript,
    _make_bridge_reply,
    _make_end_turn_status,
    _make_overview_reply,
)
from .test_layer2_tactical import CONTEXT_TOOL, PREVIEW_TOOL, TacticalScript, _build_preview_item


@pytest.fixture
def credential_config():
    """构造真实传输配置和合成值，区分运行期登记的凭据与仅靠格式识别的令牌。"""
    sources = ("stdio-env", "auth-bare", "api-key", "custom-header", "url-password", "extra", "confirm", "sk")
    values = {source: f"e2-{source}-regression-A42Z9" for source in sources}
    values["auth-full"] = f"Bearer {values['auth-bare']}"
    values["sk"] = f"sk-{values['sk']}"
    config = GameAdapterTransportConfig(
        stdio=StdioTransportConfig(command="offline", env={"CIV5_API_KEY": values["stdio-env"]}),
        streamable_http=StreamableHttpTransportConfig(
            url=f"https://fixture:{values['url-password']}@offline.invalid/mcp",
            headers={
                "Authorization": values["auth-full"],
                "X-Api-Key": values["api-key"],
                "X-Bridge-Private-Secret": values["custom-header"],
            },
        ),
        extra_secret_values=(values["extra"],),
    )
    return config, values


def _create_port(monkeypatch, tmp_path, script, config):
    """仅替换 MCP 会话，用真实工厂和共享状态运行公开端口上的操作。"""
    def session_factory(checked_config):
        """保存工厂实际传入的配置，使脚本与真实会话使用相同的凭据来源。"""
        script.config = checked_config
        return script

    monkeypatch.setattr(layer2_state, "McpSessionManager", session_factory)
    return create_game_adapter(config=config, asset_store=DiskStore(tmp_path)).game_port


def _preview_model():
    """创建与脚本请求坐标匹配的单项目标预演，便于注入故障和核对合法回包。"""
    return PreviewUnitPathResultDTO(
        unit_id=7, origin_x=3, origin_y=2, moves_left=2.0, max_moves=2.0,
        results=[_build_preview_item(0, 4, 2)],
    )


def _text_leaves(value):
    """遍历嵌套容器的键和字符串叶子，直接检查凭据以免被序列化转义掩盖。"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _text_leaves(key)
            yield from _text_leaves(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _text_leaves(item)


def _assert_no_leak(exc, values, fragments, caplog, capfd):
    """扫描公开诊断和进程输出，红测只报告出口名称以免 pytest 自身回显凭据。"""
    captured = capfd.readouterr()
    surfaces = {
        "exception": str(exc),
        "details": exc.details,
        "fault dict": exc.fault.model_dump(),
        "fault JSON": exc.fault.model_dump_json(),
        "logs": [caplog.text, [record.getMessage() for record in caplog.records]],
        "stdout": captured.out,
        "stderr": captured.err,
    }
    leaks = [
        surface for surface, payload in surfaces.items()
        if any(secret in item for item in _text_leaves(payload) for secret in (*values.values(), *fragments))
    ]
    if leaks:
        pytest.fail(f"发现合成凭据或截断片段泄漏，出口为 {', '.join(leaks)}", pytrace=False)


def _assert_fault_contract(exc, code, tool):
    """核对只读协议故障路由所需的固定字段，异常诊断已由调用方先扫描。"""
    assert exc.fault.code == code
    assert exc.fault.tool_name == tool
    assert exc.confirmation_sent is False
    assert exc.fault.confirmation_sent is False
    assert exc.fault.retryable is False


def _assert_collision_secret_redacted(exc, secret, *, code_contains_secret=False):
    """校验固定协议标识可保留与凭据碰撞的子串，而动态诊断仍已脱敏。"""
    rendered_message = str(exc).split("] ", maxsplit=1)[-1]
    assert secret not in rendered_message

    details = exc.details
    details.pop("tool_name", None)
    assert all(secret not in item for item in _text_leaves(details))

    fault = exc.fault.model_dump()
    fault.pop("tool_name", None)
    if code_contains_secret:
        fault.pop("code", None)
    assert all(secret not in item for item in _text_leaves(fault))

    fault_json = json.loads(exc.fault.model_dump_json())
    fault_json.pop("tool_name", None)
    if code_contains_secret:
        fault_json.pop("code", None)
    assert all(secret not in item for item in _text_leaves(fault_json))


_SOURCE_IDS = ("stdio-env", "auth-full", "auth-bare", "api-key", "custom-header", "url-password", "extra", "confirm", "sk")


@pytest.mark.asyncio
@pytest.mark.parametrize("source", _SOURCE_IDS, ids=_SOURCE_IDS)
@pytest.mark.parametrize(
    ("tool", "code_prefix", "field_path", "error_type"),
    [
        pytest.param(CONTEXT_TOOL, "TACTICAL_CONTEXT", ("unit", "unit_id"), "int_type", id="context"),
        pytest.param(PREVIEW_TOOL, "PATH_PREVIEW", ("results", 0, "target_x"), "int_type", id="preview"),
        pytest.param(BRIDGE_TOOL, "BRIDGE_STATUS", ("end_turn_status", "is_turn_active"), "bool_type", id="blocker"),
    ],
)
@pytest.mark.parametrize("defect", ["non-json", "strict-truncated"], ids=["non-json", "strict-truncated"])
async def test_layer2_e2_protocol_fault_redaction(
    monkeypatch, tmp_path, credential_config, caplog, capfd, source, tool, code_prefix, field_path, error_type, defect,
):
    """分别注入带凭据的非法键路径和过长非法字段值，覆盖三条真实只读协议校验链。"""
    caplog.set_level(logging.DEBUG, logger="civ5_agent_console")
    config, values = credential_config
    secret = values[source]
    echo = f"confirm_token={secret}" if source == "confirm" else secret
    if tool == BRIDGE_TOOL:
        script = BlockerScript()
        reply = _make_bridge_reply(_make_end_turn_status())
    else:
        script = TacticalScript()
        model = script.context_model if tool == CONTEXT_TOOL else _preview_model()
        reply = McpToolCallOutcome(McpOutcomeKind.OK, tool, model.model_dump(mode="json"), model=model)

    fragments = ()
    if defect == "non-json":
        reply.raw_payload["diagnostic_extension"] = {echo: {"invalid": object()}}
        expected_code = f"{code_prefix}_NON_JSON_PAYLOAD"
    else:
        # Pydantic 的异常字符串会保留长值两端的片段，完整凭据替换无法覆盖它们。
        parent = reply.raw_payload
        for part in field_path[:-1]:
            parent = parent[part]
        parent[field_path[-1]] = f"{echo}{'z' * 128}{echo}"
        fragments = (secret[:8], secret[-8:])
        expected_code = f"{code_prefix}_STRICT_FAILED"

    port = _create_port(monkeypatch, tmp_path, script, config)
    if tool == BRIDGE_TOOL:
        script.bridge_replies.append(reply)
        with pytest.raises(GameAdapterFaultError) as caught:
            await port.scan_turn_blockers()
        calls = script.scan_calls
        expected_calls = [(BRIDGE_TOOL, {"include_end_turn_status": True})]
    else:
        await port.sync_turn_context()
        if tool == CONTEXT_TOOL:
            script.context_reply_override = reply
        else:
            script.preview_reply_override = reply
        with pytest.raises(GameAdapterFaultError) as caught:
            await port.get_tactical_candidates("U1", target_coords=[(4, 2)])
        calls = script.tactical_calls
        expected_calls = [(CONTEXT_TOOL, {"unit_id": 7})]
        if tool == PREVIEW_TOOL:
            expected_calls.append((PREVIEW_TOOL, {"unit_id": 7, "targets": [{"target_x": 4, "target_y": 2}]}))

    exc = caught.value
    _assert_no_leak(exc, values, fragments, caplog, capfd)
    _assert_fault_contract(exc, expected_code, tool)
    assert calls == expected_calls
    if defect == "non-json":
        assert "diagnostic_extension" in exc.details["reason"]
        assert "非纯 JSON" in exc.details["reason"]
    else:
        if "input_value" in exc.fault.model_dump_json():
            pytest.fail("严格校验诊断包含原始输入字段", pytrace=False)
        assert "ValidationError" in exc.details["reason"]
        assert {"loc": list(field_path), "type": error_type} in exc.details["errors"]


@pytest.mark.asyncio
@pytest.mark.parametrize("source", _SOURCE_IDS, ids=_SOURCE_IDS)
async def test_layer2_e2_unresolved_blocking_name_redaction(
    monkeypatch, tmp_path, credential_config, caplog, capfd, source,
):
    """补查后仍矛盾的阻塞状态保留字段诊断，同时擦除混入动态类型名的凭据。"""
    caplog.set_level(logging.DEBUG, logger="civ5_agent_console")
    config, values = credential_config
    echo = f"confirm_token={values[source]}" if source == "confirm" else values[source]
    status = _make_end_turn_status(blocking_type_name=f"FUTURE_BLOCKER/{echo}")
    script = BlockerScript()
    script.bridge_replies.append(_make_bridge_reply(status))
    script.overview_replies.append(_make_overview_reply(status))
    port = _create_port(monkeypatch, tmp_path, script, config)

    with pytest.raises(GameAdapterFaultError) as caught:
        await port.scan_turn_blockers()

    exc = caught.value
    _assert_no_leak(exc, values, (), caplog, capfd)
    _assert_fault_contract(exc, "END_TURN_STATUS_UNRESOLVED", OVERVIEW_TOOL)
    assert exc.details["blocking_type_name"].startswith("FUTURE_BLOCKER/")
    assert exc.details["is_turn_active"] is True
    assert exc.details["can_end_turn_now"] is True
    assert script.scan_calls == [(BRIDGE_TOOL, {"include_end_turn_status": True}), (OVERVIEW_TOOL, {})]


@pytest.mark.asyncio
async def test_layer2_e2_valid_tactical_and_preview_unchanged(monkeypatch, tmp_path, credential_config):
    """验证启用凭据配置仍会原样发布合法战术快照与路径预演。"""
    config, _ = credential_config
    script = TacticalScript()
    port = _create_port(monkeypatch, tmp_path, script, config)
    await port.sync_turn_context()

    snapshot = await port.get_tactical_candidates("U1", target_coords=[(4, 2)])

    assert (snapshot.unit_ref, snapshot.resolved_unit_id, snapshot.short_code) == ("U1", 7, "U1")
    assert snapshot.unit_context_payload == script.context_model.model_dump(mode="json")
    assert snapshot.path_previews == [_preview_model().results[0].model_dump(mode="json")]
    assert script.tactical_calls == [
        (CONTEXT_TOOL, {"unit_id": 7}),
        (PREVIEW_TOOL, {"unit_id": 7, "targets": [{"target_x": 4, "target_y": 2}]}),
    ]


@pytest.mark.asyncio
async def test_layer2_e2_valid_unknown_blocker_unchanged(monkeypatch, tmp_path, credential_config):
    """核对确定态未知阻塞照旧保留类型并升级，调用顺序保持只读。"""
    config, _ = credential_config
    script = BlockerScript()
    script.default_bridge_status = _make_end_turn_status(
        can_end_turn_now=False, blocking_type_name="ENDTURN_BLOCKING_FUTURE_EVENT",
        notification_summary="  回合等待新事件  ",
    )
    port = _create_port(monkeypatch, tmp_path, script, config)

    blockers = await port.scan_turn_blockers()

    assert [blocker.model_dump() for blocker in blockers] == [{
        "blocker_type": "ENDTURN_BLOCKING_FUTURE_EVENT",
        "entity_ref": None,
        "description": "回合等待新事件",
        "requires_human_or_tier1": True,
    }]
    assert script.scan_calls == [(BRIDGE_TOOL, {"include_end_turn_status": True}), (CAPTURE_TOOL, {})]


@pytest.mark.asyncio
async def test_layer2_e2_preview_credential_collision_preserves_tool_name(
    monkeypatch, tmp_path, credential_config, caplog, capfd,
):
    """凭据值与路径预演工具名相同，故障详情脱敏且固定工具名保持原样。"""
    config, values = credential_config
    config = replace(config, extra_secret_values=(*config.extra_secret_values, "preview"))
    script = TacticalScript()
    port = _create_port(monkeypatch, tmp_path, script, config)
    await port.sync_turn_context()

    raw_payload = _preview_model().model_dump(mode="json")
    raw_payload["diagnostic_extension"] = {"preview": {"invalid": object()}}
    script.preview_reply_override = McpToolCallOutcome(
        McpOutcomeKind.OK,
        PREVIEW_TOOL,
        raw_payload,
        model=_preview_model(),
    )
    with pytest.raises(GameAdapterFaultError) as caught:
        await port.get_tactical_candidates("U1", target_coords=[(4, 2)])

    exc = caught.value
    _assert_no_leak(exc, values, (), caplog, capfd)
    _assert_collision_secret_redacted(exc, "preview")
    _assert_fault_contract(exc, "PATH_PREVIEW_NON_JSON_PAYLOAD", PREVIEW_TOOL)
    assert "***REDACTED***" in exc.details["reason"]


@pytest.mark.asyncio
async def test_layer2_e2_status_credential_collision_preserves_fault_code_and_tool(
    monkeypatch, tmp_path, credential_config, caplog, capfd,
):
    """配置凭据与固定状态故障码碰撞时，路由标识不变且动态诊断完整脱敏。"""
    config, values = credential_config
    config = replace(config, extra_secret_values=(*config.extra_secret_values, "STATUS"))
    script = BlockerScript()
    script.bridge_replies.append(
        McpToolCallOutcome(McpOutcomeKind.BUSINESS_REJECTED, BRIDGE_TOOL, {})
    )
    port = _create_port(monkeypatch, tmp_path, script, config)

    with pytest.raises(GameAdapterFaultError) as caught:
        await port.scan_turn_blockers()

    exc = caught.value
    _assert_no_leak(exc, values, (), caplog, capfd)
    _assert_collision_secret_redacted(exc, "STATUS", code_contains_secret=True)
    _assert_fault_contract(exc, "BRIDGE_STATUS_INVALID", BRIDGE_TOOL)

    dynamic_fault = layer2_blockers._blocker_fault(
        "BRIDGE_STATUS_INVALID",
        "诊断 Authorization: Bearer STATUS",
        tool_name=BRIDGE_TOOL,
        secret_values=config.collect_secret_values(),
        details={"nested": ["X-Api-Key: STATUS", {"credential": "STATUS"}]},
    )
    _assert_collision_secret_redacted(dynamic_fault, "STATUS", code_contains_secret=True)
    _assert_fault_contract(dynamic_fault, "BRIDGE_STATUS_INVALID", BRIDGE_TOOL)


def test_layer2_e2_blocker_validation_helpers_keep_default_secret_values():
    """兼容既有尾步读取模块不传 `secret_values` 的跨模块辅助函数调用。"""
    status = _make_end_turn_status()

    layer2_blockers._validate_raw_end_turn_status(status.model_dump(mode="json"), tool_name=BRIDGE_TOOL)
    layer2_blockers._validate_end_turn_entity_ids(status, tool_name=BRIDGE_TOOL)
