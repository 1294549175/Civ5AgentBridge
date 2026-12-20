"""验证回合收尾载荷判据及外交上下文映射的边界。"""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from typing import Any

import pytest

from civ5_agent_console.orchestrator.game_adapter.layer2_state import TurnIdentity
from civ5_agent_console.orchestrator.game_adapter.layer2_tail_payloads import (
    build_diplo_prompt_context,
    build_end_turn_evaluator,
    classify_wait_result,
    validate_tail_arguments,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_write_faults import WriteSettlementStatus
from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.actions import EndTurnResultDTO
from civ5_agent_console.schemas.bridge import NextTurnSyncResultDTO
from civ5_agent_console.schemas.diplomacy import PendingDiploPromptDTO
from civ5_agent_console.schemas.orchestrator import DiploPromptContextDTO, TailSyncStatusEnum

TURN = TurnIdentity(branch=object(), game_id="test-game", turn_number=40, turn_seq=18)


def _end_payload(**updates: Any) -> dict[str, Any]:
    """构造已结束的载荷，供各用例独立替换单项证据。"""
    return {
        "turn_ended": True,
        "status": "WAITING_NEXT_TURN",
        "ended_turn_number": TURN.turn_number,
        "auto_skipped_unit_ids": [0, 5],
        "blocking_info": None,
        **updates,
    }


def _wait_payload(**updates: Any) -> dict[str, Any]:
    """构造未推进的等待载荷，供就绪、中断和故障用例复用。"""
    return {
        "synced": False,
        "interrupted_by_diplo_prompt": False,
        "turn_seq": TURN.turn_seq,
        "runtime_mode": "MOCK",
        "waited_ms": 0,
        "overview": None,
        **updates,
    }


def _overview(turn_number: int) -> dict[str, Any]:
    """构造最小有效概览，以隔离回合推进条件。"""
    return {"turn_number": turn_number, "player_civ": "CIVILIZATION_ROME"}


def _pending_payload() -> dict[str, Any]:
    """构造含金币报价和多按钮同动作的挂起弹窗，验证真实字段映射。"""
    return {
        "turn": TURN.turn_number + 1,
        "active_player": 0,
        "in_leader_view": True,
        "has_pending_prompt": True,
        "prompt": {
            "from_player": 0,
            "from_name": "凯撒",
            "diplo_ui_state_name": "DIPLO_UI_STATE_TRADE_AI_MAKES_OFFER",
            "diplo_ui_state": 5,
            "message": "愿意交换吗？",
            "context_tag": "TRADE",
            "anim_action": 3,
            "data1": {"value": 19},
            "received_turn": 41,
        },
        "scratch_deal_now": {
            "available": True,
            "num_items": 1,
            "from_player": 0,
            "to_player": 1,
            "items": [{"item_type_name": "TRADE_ITEM_GOLD", "gold_amount": 45}],
        },
        "available_responses": [
            {"action": "DISCUSS_RESPONSE", "button_id": 1},
            {"action": "LEAVE", "button_id": 2},
            {"action": "DISCUSS_RESPONSE", "button_id": 3},
        ],
    }


def _context(
    pending_raw: dict[str, Any],
    *,
    embedded: dict[str, Any] | None = None,
    turn: TurnIdentity = TURN,
    waited_ms: int = 0,
    **kwargs: Any,
) -> DiploPromptContextDTO:
    """模拟等待回包与补读，从实际 DTO 入口构建上下文。"""
    wait_raw = _wait_payload(
        interrupted_by_diplo_prompt=True,
        turn_seq=18 + 1,
        pending_diplo_prompt=embedded,
        waited_ms=waited_ms,
    )
    return build_diplo_prompt_context(
        turn,
        NextTurnSyncResultDTO.model_validate(wait_raw),
        PendingDiploPromptDTO.model_validate(pending_raw),
        pending_raw=pending_raw,
        wait_raw=wait_raw,
        **kwargs,
    )


@pytest.mark.parametrize("seq,skip,timeout", [(None, True, 1), (0, False, 0.5), (24, True, 3.0)])
def test_validate_tail_arguments(seq: int | None, skip: bool, timeout: float) -> None:
    """保留合法参数并返回适合预算计算的浮点超时。"""
    result = validate_tail_arguments(seq, skip, timeout)
    assert type(result) is float
    assert result == timeout


@pytest.mark.parametrize(
    "field,value",
    [
        *(("after_turn_seq", value) for value in (True, False, -1, "1", 1.0, [])),
        *(("auto_skip_ready_units", value) for value in (1, 0, "true", None)),
        *(("wait_timeout_sec", value) for value in (
            True, False, float("nan"), float("inf"), -float("inf"), 0, -0.1, "2", None, 10**1000,
        )),
    ],
    ids=[
        "seq-true", "seq-false", "seq-negative", "seq-text", "seq-float", "seq-list",
        "skip-one", "skip-zero", "skip-text", "skip-none",
        "time-true", "time-false", "time-nan", "time-inf", "time-neg-inf", "time-zero",
        "time-negative", "time-text", "time-none", "time-overflow",
    ],
)
def test_validate_tail_arguments_rejects_invalid_types(field: str, value: Any) -> None:
    """统一拒绝隐式强转、越界数字与非有限预算。"""
    arguments = {"after_turn_seq": 0, "auto_skip_ready_units": False, "wait_timeout_sec": 1}
    arguments[field] = value
    with pytest.raises(ValueError, match=field):
        validate_tail_arguments(**arguments)


@pytest.mark.parametrize("with_diagnostics", [False, True])
def test_end_turn_committed(with_diagnostics: bool) -> None:
    """明确结束且无阻塞时可以结算，即使回包附带无阻塞诊断。"""
    raw = _end_payload()
    if with_diagnostics:
        raw["blocking_info"] = {"is_turn_active": True, "can_end_turn_now": True}
    verdict = build_end_turn_evaluator(TURN)(EndTurnResultDTO.model_validate(raw), raw)
    assert verdict.status is WriteSettlementStatus.COMMITTED


@pytest.mark.parametrize("skipped", [[], [0, 5]])
def test_end_turn_controlled_blocked(skipped: list[int]) -> None:
    """允许 MOCK 在部分单位已跳过后仍返回受控阻塞。"""
    raw = _end_payload(turn_ended=False, status="BLOCKED", auto_skipped_unit_ids=skipped)
    verdict = build_end_turn_evaluator(TURN)(EndTurnResultDTO.model_validate(raw), raw)
    assert verdict.status is WriteSettlementStatus.ZERO_SIDE_EFFECT_REJECTED
    assert verdict.invalidate_cache is bool(skipped)


@pytest.mark.parametrize(
    "updates",
    [
        {"ended_turn_number": 41}, {"ended_turn_number": "40"}, {"ended_turn_number": True},
        {"turn_ended": False}, {"status": "BLOCKED"}, {"status": "UNKNOWN"},
        {"turn_ended": 1}, {"auto_skipped_unit_ids": [True]}, {"auto_skipped_unit_ids": ["4"]},
        {"auto_skipped_unit_ids": [-1]}, {"auto_skipped_unit_ids": [1.0]},
        {"auto_skipped_unit_ids": (0, 5)}, {"extra": {"invalid": object()}},
        {"blocking_info": {"is_turn_active": True, "can_end_turn_now": False}},
        {"blocking_info": {
            "is_turn_active": True, "can_end_turn_now": True, "blocking_type_name": "ENDTURN_BLOCKING_UNITS",
        }},
        {"blocking_info": {"is_turn_active": True, "can_end_turn_now": True, "can_end_turn": False}},
    ],
)
def test_end_turn_ambiguous(updates: dict[str, Any]) -> None:
    """矛盾、强转、非 JSON 及错回合均不足以认定提交。"""
    valid = _end_payload()
    raw = _end_payload(**updates)
    # 模拟 E3 交给评估器的 DTO，也覆盖被直接构造出的异常模型。
    model = EndTurnResultDTO.model_validate(valid)
    if "blocking_info" in updates:
        model = EndTurnResultDTO.model_validate(raw)
    verdict = build_end_turn_evaluator(TURN)(model, raw)
    assert verdict.status is WriteSettlementStatus.AMBIGUOUS_FAULT


@pytest.mark.parametrize("missing", ["turn_ended", "status", "ended_turn_number", "auto_skipped_unit_ids"])
def test_end_turn_requires_explicit_evidence(missing: str) -> None:
    """默认值和已验证 DTO 均无法替代原始回包中的关键证据。"""
    raw = _end_payload(auto_skipped_unit_ids=[])
    model = EndTurnResultDTO.model_validate(raw)
    del raw[missing]
    assert build_end_turn_evaluator(TURN)(model, raw).status is WriteSettlementStatus.AMBIGUOUS_FAULT


@pytest.mark.parametrize(
    "updates,expected",
    [
        ({"synced": True, "turn_seq": 19, "overview": _overview(41)}, TailSyncStatusEnum.NEXT_TURN_READY),
        ({"interrupted_by_diplo_prompt": True}, TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED),
        ({"interrupted_by_diplo_prompt": True, "turn_seq": 19}, TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED),
        ({"overview": _overview(40)}, None),
        ({"pending_diplo_prompt": {"has_pending_prompt": False}}, None),
        ({"pending_diplo_prompt": {"turn": 40}}, None),
        ({"pending_diplo_prompt": {}}, None),
        ({"pending_diplo_prompt": None}, None),
        ({}, None),
    ],
)
def test_classify_wait_result(updates: dict[str, Any], expected: TailSyncStatusEnum | None) -> None:
    """覆盖就绪、外交中断及两种合法未推进载荷。"""
    raw = _wait_payload(**updates)
    assert classify_wait_result(
        NextTurnSyncResultDTO.model_validate(raw), raw, turn=TURN, baseline=TURN.turn_seq,
    ) is expected


@pytest.mark.parametrize(
    "updates",
    [
        {"turn_seq": 17}, {"turn_seq": -1}, {"turn_seq": True}, {"turn_seq": "18"}, {"turn_seq": 18.0},
        {"synced": True, "interrupted_by_diplo_prompt": True}, {"turn_seq": 19},
        {"overview": _overview(39)}, {"overview": _overview(41)}, {"synced": True, "turn_seq": 19},
        {"synced": True, "turn_seq": 19, "overview": _overview(40)},
        {"synced": True, "overview": _overview(41)},
        {"overview": {"player_civ": "ROME"}}, {"overview": _overview("40")},
        {"synced": 0}, {"interrupted_by_diplo_prompt": "false"}, {"extra": object()},
        {"pending_diplo_prompt": []}, {"pending_diplo_prompt": "false"},
    ],
)
def test_classify_wait_invalid(updates: dict[str, Any]) -> None:
    """非法组合和类型触发结构化故障，并保留确认发送位。"""
    raw = _wait_payload(**updates)
    try:
        model = NextTurnSyncResultDTO.model_validate(raw)
    except ValueError:
        model = NextTurnSyncResultDTO.model_validate(_wait_payload())
    with pytest.raises(GameAdapterFaultError) as caught:
        classify_wait_result(model, raw, turn=TURN, baseline=TURN.turn_seq, confirmation_sent=True)
    assert caught.value.fault.code == "WAIT_NEXT_TURN_PAYLOAD_INVALID"
    assert caught.value.fault.tool_name == "wait_for_next_turn"
    assert caught.value.fault.confirmation_sent is True
    assert caught.value.fault.retryable is False


@pytest.mark.parametrize(
    "synced,confirmation_sent,expected",
    [(True, False, TailSyncStatusEnum.NEXT_TURN_READY), (False, True, None)],
    ids=["synced", "waiting"],
)
def test_classify_wait_accepts_pending_dict_without_civ_type(
    synced: bool, confirmation_sent: bool, expected: TailSyncStatusEnum | None,
) -> None:
    """验证无挂起弹窗的两种等待状态都接受缺省 civ_type 的内嵌字典。"""
    pending_raw = PendingDiploPromptDTO.model_validate(_pending_payload()).model_dump()
    pending_raw["has_pending_prompt"] = False
    del pending_raw["prompt"]["civ_type"]
    advance = int(synced)
    raw = _wait_payload(
        synced=synced,
        turn_seq=TURN.turn_seq + advance,
        overview=_overview(TURN.turn_number + advance),
        pending_diplo_prompt=pending_raw,
    )
    model = NextTurnSyncResultDTO.model_validate(raw).model_copy(update={"pending_diplo_prompt": pending_raw})

    assert classify_wait_result(
        model, raw, turn=TURN, baseline=TURN.turn_seq, confirmation_sent=confirmation_sent,
    ) is expected


@pytest.mark.parametrize("synced", [False, True], ids=["waiting", "synced"])
@pytest.mark.parametrize("embedded_kind", ["dto", "dict"])
@pytest.mark.parametrize("confirmation_sent", [False, True])
@pytest.mark.parametrize(
    "pending_flag", [True, 1, "true", 0, "false", None],
    ids=["true", "int-one", "text-true", "int-zero", "text-false", "null"],
)
def test_classify_wait_rejects_pending_prompt_without_interruption(
    synced: bool, embedded_kind: str, confirmation_sent: bool, pending_flag: Any,
) -> None:
    """未中断时拒绝挂起弹窗或错型标志，并透传确认发送位。"""
    pending_dto = PendingDiploPromptDTO.model_validate(_pending_payload())
    pending_raw = pending_dto.model_dump()
    pending_raw["has_pending_prompt"] = pending_flag
    raw = _wait_payload(
        synced=synced,
        turn_seq=TURN.turn_seq + int(synced),
        overview=_overview(TURN.turn_number + int(synced)),
        pending_diplo_prompt=pending_raw,
    )
    # 让 DTO 保留原始错型，与 raw 一致，确保测试覆盖分类校验。
    embedded: PendingDiploPromptDTO | dict[str, Any] = pending_raw
    if embedded_kind == "dto":
        embedded = pending_dto.model_copy(update={"has_pending_prompt": pending_flag})
    model = NextTurnSyncResultDTO.model_validate(raw).model_copy(update={"pending_diplo_prompt": embedded})
    with pytest.raises(GameAdapterFaultError) as caught:
        classify_wait_result(model, raw, turn=TURN, baseline=TURN.turn_seq, confirmation_sent=confirmation_sent)
    assert caught.value.fault.code == "WAIT_NEXT_TURN_PAYLOAD_INVALID"
    assert caught.value.fault.confirmation_sent is confirmation_sent


@pytest.mark.parametrize("missing", ["synced", "interrupted_by_diplo_prompt", "turn_seq"])
def test_classify_wait_rejects_missing_raw_fields(missing: str) -> None:
    """等待状态与序号必须出现在原始载荷，即使 DTO 已正确。"""
    raw = _wait_payload()
    model = NextTurnSyncResultDTO.model_validate(raw)
    del raw[missing]
    with pytest.raises(GameAdapterFaultError):
        classify_wait_result(model, raw, turn=TURN, baseline=TURN.turn_seq)


def test_classify_wait_rejects_dto_mismatch() -> None:
    """拒绝两份各自合法但指向不同回包的原文与 DTO。"""
    raw = _wait_payload(overview=_overview(40))
    model = NextTurnSyncResultDTO.model_validate(_wait_payload(overview=_overview(39)))
    with pytest.raises(GameAdapterFaultError) as caught:
        classify_wait_result(model, raw, turn=TURN, baseline=TURN.turn_seq)
    assert caught.value.fault.confirmation_sent is False


def test_diplo_context_mapping_and_stability() -> None:
    """保留按钮顺序，并证明指纹与等待耗时、分支实例及字典键序无关。"""
    raw = _pending_payload()
    result = _context(raw, embedded=deepcopy(raw))
    reordered = json.loads(json.dumps(raw, sort_keys=True))
    again = _context(reordered, turn=replace(TURN, branch=object()), waited_ms=500)
    assert len(result.prompt_id) == 64
    assert result.prompt_id == again.prompt_id
    assert result.from_player_ref == 0
    assert result.prompt_type == raw["prompt"]["diplo_ui_state_name"]
    assert "愿意交换吗？" in result.offer_summary
    assert "45 金币" in result.offer_summary
    assert result.available_responses == ["DISCUSS_RESPONSE", "LEAVE", "DISCUSS_RESPONSE"]
    assert result.raw_detail["available_responses"][-1]["button_id"] == 3


@pytest.mark.parametrize("include_responses", [False, True])
def test_diplo_prompt_extension_cannot_override_top_level_detail(include_responses: bool) -> None:
    """弹窗扩展保留在子对象内，已验证的按钮详情只来自顶层回包。"""
    raw = _pending_payload()
    invalid_responses = [{"action": "INVALID"}]
    expected_responses = raw["available_responses"]
    raw["prompt"].update({
        "available_responses": invalid_responses,
        "turn": 99,
        "active_player": 7,
        "in_leader_view": False,
        "has_pending_prompt": False,
        "scratch_deal_now": {"available": False},
        "prompt": {"message": "覆盖尝试"},
    })
    if not include_responses:
        del raw["available_responses"]

    result = _context(raw)
    for field in ("turn", "active_player", "in_leader_view", "has_pending_prompt", "scratch_deal_now", "prompt"):
        assert result.raw_detail[field] == raw[field]
    if include_responses:
        assert result.raw_detail["available_responses"] == expected_responses
        assert result.available_responses == ["DISCUSS_RESPONSE", "LEAVE", "DISCUSS_RESPONSE"]
    else:
        assert "available_responses" not in result.raw_detail
        assert result.available_responses == []


def test_diplo_context_accepts_typed_models_without_raw() -> None:
    """无原文时使用显式设置的 DTO 字段，并允许内嵌弹窗为字典。"""
    raw = _pending_payload()
    model = PendingDiploPromptDTO.model_validate(raw)
    wait = NextTurnSyncResultDTO.model_validate(_wait_payload(interrupted_by_diplo_prompt=True))
    wait = wait.model_copy(update={"pending_diplo_prompt": raw})
    assert build_diplo_prompt_context(TURN, wait, model).prompt_id == _context(raw).prompt_id


@pytest.mark.parametrize(
    "field,value",
    [
        ("from_player", 2), ("diplo_ui_state_name", "DIPLO_UI_STATE_DISCUSSION"),
        ("diplo_ui_state", 7), ("message", "另一项提议"), ("context_tag", "REQUEST"),
        ("anim_action", 4), ("data1", {"value": 20}), ("received_turn", 42),
    ],
)
def test_diplo_event_fields_distinguish_events(field: str, value: Any) -> None:
    """身份或事件内容变化时生成不同指纹。"""
    first = _pending_payload()
    second = deepcopy(first)
    second["prompt"][field] = value
    assert _context(first).prompt_id != _context(second).prompt_id


def test_diplo_offer_responses_and_baseline_distinguish_events() -> None:
    """报价、按钮、对局、回合与原序号均参与事件身份。"""
    raw = _pending_payload()
    original = _context(raw).prompt_id
    updated_deal = deepcopy(raw)
    updated_deal["scratch_deal_now"]["items"][0]["gold_amount"] = 46
    updated_buttons = deepcopy(raw)
    updated_buttons["available_responses"][0]["button_id"] = 9
    assert _context(updated_deal).prompt_id != original
    assert _context(updated_buttons).prompt_id != original
    assert _context(raw, turn=replace(TURN, turn_seq=17)).prompt_id != original
    assert _context(raw, turn=replace(TURN, turn_number=39)).prompt_id != original
    assert _context(raw, turn=replace(TURN, game_id="other-game")).prompt_id != original


@pytest.mark.parametrize(
    "path,value",
    [
        (("has_pending_prompt",), False), (("prompt", "from_player"), 2),
        (("prompt", "diplo_ui_state_name"), "DIPLO_UI_STATE_DISCUSSION"),
        (("prompt", "message"), "消息已变化"), (("prompt", "context_tag"), "REQUEST"),
        (("available_responses",), [{"action": "LEAVE"}]),
    ],
)
def test_diplo_embedded_must_match_pending(path: tuple[str, ...], value: Any) -> None:
    """内嵌弹窗身份或业务内容冲突时保留经过确认的故障位。"""
    raw = _pending_payload()
    embedded = deepcopy(raw)
    target = embedded["prompt"] if len(path) == 2 else embedded
    target[path[-1]] = value
    with pytest.raises(GameAdapterFaultError) as caught:
        _context(raw, embedded=embedded, confirmation_sent=True)
    assert caught.value.fault.tool_name == "get_pending_diplo_prompt"
    assert caught.value.fault.confirmation_sent is True


@pytest.mark.parametrize("embedded_kind", ["wait_raw", "dto", "dict"])
@pytest.mark.parametrize(
    "field,pending_value,embedded_value,confirmation_sent",
    [
        ("turn", 41, 42, True),
        ("active_player", 0, 1, False),
        ("in_leader_view", True, False, True),
        ("turn", 1, True, False),
        ("active_player", 0, False, True),
        ("in_leader_view", True, 1, False),
    ],
)
def test_diplo_embedded_state_rejects_conflicts_and_wrong_types(
    embedded_kind: str, field: str, pending_value: Any, embedded_value: Any, confirmation_sent: bool,
) -> None:
    """显式状态冲突和等值的错误类型均拒绝，并保留调用方确认发送位。"""
    raw = _pending_payload()
    raw[field] = pending_value
    embedded_raw = {**raw, field: embedded_value}
    wait_raw = _wait_payload(
        interrupted_by_diplo_prompt=True,
        pending_diplo_prompt=embedded_raw,
    )
    wait = NextTurnSyncResultDTO.model_validate(wait_raw)
    pending = PendingDiploPromptDTO.model_validate(raw)
    if embedded_kind == "dto":
        # 直接构造未经校验的 DTO，保留测试输入中的原始类型。
        embedded_dto = pending.model_copy(update={field: embedded_value})
        wait = wait.model_copy(update={"pending_diplo_prompt": embedded_dto})
    elif embedded_kind == "dict":
        wait = wait.model_copy(update={"pending_diplo_prompt": embedded_raw})

    with pytest.raises(GameAdapterFaultError) as caught:
        build_diplo_prompt_context(
            TURN,
            wait,
            pending,
            pending_raw=raw if embedded_kind == "wait_raw" else None,
            wait_raw=wait_raw if embedded_kind == "wait_raw" else None,
            confirmation_sent=confirmation_sent,
        )
    assert caught.value.fault.code == "DIPLO_PROMPT_PAYLOAD_INVALID"
    assert caught.value.fault.confirmation_sent is confirmation_sent


@pytest.mark.parametrize("missing_from_wait", [False, True])
@pytest.mark.parametrize("use_raw", [False, True])
def test_diplo_embedded_state_allows_one_side_to_omit_fields(
    missing_from_wait: bool, use_raw: bool,
) -> None:
    """原始回包或 DTO 缺省的状态字段不参与两侧冲突判定。"""
    pending_raw = {**_pending_payload(), "active_player": 1}
    embedded_raw = deepcopy(pending_raw)
    incomplete = embedded_raw if missing_from_wait else pending_raw
    for field in ("turn", "active_player", "in_leader_view"):
        del incomplete[field]
    wait_raw = _wait_payload(
        interrupted_by_diplo_prompt=True,
        pending_diplo_prompt=embedded_raw,
    )
    result = build_diplo_prompt_context(
        TURN,
        NextTurnSyncResultDTO.model_validate(wait_raw),
        PendingDiploPromptDTO.model_validate(pending_raw),
        pending_raw=pending_raw if use_raw else None,
        wait_raw=wait_raw if use_raw else None,
    )
    assert result.prompt_id == _context(_pending_payload()).prompt_id


@pytest.mark.parametrize("missing", ["has_pending_prompt", "from_player", "diplo_ui_state_name"])
@pytest.mark.parametrize("use_raw", [False, True])
def test_diplo_context_requires_explicit_fields(missing: str, use_raw: bool) -> None:
    """原文与仅 DTO 两条路径都拒绝关键字段缺省。"""
    raw = _pending_payload()
    target = raw if missing == "has_pending_prompt" else raw["prompt"]
    del target[missing]
    wait = NextTurnSyncResultDTO.model_validate(_wait_payload(interrupted_by_diplo_prompt=True))
    with pytest.raises(GameAdapterFaultError):
        build_diplo_prompt_context(
            TURN, wait, PendingDiploPromptDTO.model_validate(raw), pending_raw=raw if use_raw else None,
        )


@pytest.mark.parametrize(
    "path,value",
    [
        (("has_pending_prompt",), 1), (("prompt", "from_player"), True), (("prompt", "from_player"), "0"),
        (("prompt", "from_player"), -1), (("prompt", "diplo_ui_state_name"), " "),
        (("available_responses",), [{"action": "LEAVE", "button_id": True}]),
        (("prompt", "data1"), {"invalid": object()}),
    ],
)
def test_diplo_context_rejects_non_strict_values(path: tuple[str, ...], value: Any) -> None:
    """外交关键字段使用原始类型，嵌套详情也必须是纯 JSON。"""
    raw = _pending_payload()
    target = raw["prompt"] if len(path) == 2 else raw
    target[path[-1]] = value
    with pytest.raises(GameAdapterFaultError):
        _context(raw)


def test_diplo_context_rejects_raw_dto_mismatch() -> None:
    """分别核对等待原文与补读原文，避免跨回包配对。"""
    wait_raw = _wait_payload(interrupted_by_diplo_prompt=True)
    wait = NextTurnSyncResultDTO.model_validate(wait_raw)
    pending_raw = _pending_payload()
    pending = PendingDiploPromptDTO.model_validate(pending_raw)
    different_wait = {**wait_raw, "waited_ms": 5}
    different_pending = deepcopy(pending_raw)
    different_pending["prompt"]["message"] = "另一条消息"
    for raw_wait, raw_pending in ((different_wait, pending_raw), (wait_raw, different_pending)):
        with pytest.raises(GameAdapterFaultError):
            build_diplo_prompt_context(TURN, wait, pending, wait_raw=raw_wait, pending_raw=raw_pending)


def test_diplo_context_redacts_recursive_detail_and_ignores_credentials_in_id() -> None:
    """凭据字段、键名、文本和深层详情都脱敏，凭据轮换不改变指纹。"""
    supplied_secret = "known-sensitive-text-927"
    first_token = "embedded-credential-402"
    second_token = "rotated-credential-613"

    def payload(token: str) -> dict[str, Any]:
        """将相同敏感明文放在多个出口，验证递归脱敏不会漏项。"""
        raw = _pending_payload()
        raw["prompt"]["message"] += f" {supplied_secret} {token}"
        raw["prompt"]["data1"] = {
            "nested": [{"confirmToken": token, supplied_secret: token}],
            "copy": f"引用 {token}",
        }
        raw["debug"] = {"list": [{"api_key": token, "note": supplied_secret}]}
        raw["scratch_deal_now"]["items"][0]["item_type_name"] += f" {supplied_secret}"
        return raw

    first = _context(payload(first_token), secret_values=iter([supplied_secret]))
    second = _context(payload(second_token), secret_values=[supplied_secret])
    assert first.prompt_id == second.prompt_id
    assert first.raw_detail["debug"]["list"]
    assert "愿意交换吗？" in first.offer_summary
    for result in (first, second):
        serialized = result.model_dump_json()
        assert all(secret not in serialized for secret in (supplied_secret, first_token, second_token))


@pytest.mark.parametrize(
    "credential", ["LEAVE", "action", "available_responses", "turn", "active_player", "in_leader_view",
                   "has_pending_prompt", "prompt", "button_id", "diplo_ui_state_name", "gold_amount"],
)
@pytest.mark.parametrize("confirmation_sent", [False, True])
def test_diplo_rejects_redaction_conflicts(credential: str, confirmation_sent: bool) -> None:
    """动作或详情结构与等待凭据冲突时，故障的各个出口都不能回显凭据。"""
    pending_raw = _pending_payload()
    wait_raw = _wait_payload(
        interrupted_by_diplo_prompt=True,
        debug={"api_key": credential},
    )
    with pytest.raises(GameAdapterFaultError) as caught:
        build_diplo_prompt_context(
            TURN,
            NextTurnSyncResultDTO.model_validate(wait_raw),
            PendingDiploPromptDTO.model_validate(pending_raw),
            pending_raw=pending_raw,
            wait_raw=wait_raw,
            confirmation_sent=confirmation_sent,
        )
    error = caught.value
    assert error.fault.code == "DIPLO_PROMPT_REDACTION_CONFLICT"
    assert error.fault.confirmation_sent is confirmation_sent
    assert credential not in str(error)
    assert credential not in json.dumps(error.to_dict(), ensure_ascii=False)


def test_diplo_context_uses_fallback_summary_for_empty_message() -> None:
    """空消息且无可信报价时仍给出非空的人类可读说明。"""
    raw = _pending_payload()
    raw["prompt"]["message"] = "   "
    raw["scratch_deal_now"]["read_error"] = True
    assert _context(raw).offer_summary == "AI 外交弹窗"



def test_diplo_wait_credentials_cannot_leak_via_pending_text() -> None:
    """从等待原文递归收集凭据，并遮盖补读摘要和详情里的所有引用。"""
    api_key = "wait-only-credential-03"
    nested_token = "nested-wait-credential-07"
    pending_raw = _pending_payload()
    pending_raw["prompt"]["message"] += f" {api_key} {nested_token}"
    pending_raw["prompt"]["data1"] = {"items": [{f"引用 {api_key}": f"说明 {nested_token}"}]}
    pending_raw["debug"] = {"items": [{"note": f"说明 {api_key} {nested_token}"}]}
    wait_raw = _wait_payload(
        interrupted_by_diplo_prompt=True,
        debug={"api_key": api_key, "nested": [{"confirmToken": nested_token}]},
    )
    result = build_diplo_prompt_context(
        TURN,
        NextTurnSyncResultDTO.model_validate(wait_raw),
        PendingDiploPromptDTO.model_validate(pending_raw),
        pending_raw=pending_raw,
        wait_raw=wait_raw,
    )
    assert "愿意交换吗？" in result.offer_summary
    assert "说明" in result.raw_detail["debug"]["items"][0]["note"]
    detail = json.dumps(result.raw_detail, ensure_ascii=False)
    for secret in (api_key, nested_token):
        assert secret not in result.offer_summary
        assert secret not in detail


def test_validate_tail_arguments_rejects_max_float_before_submission():
    """最大有限浮点数无法再预留传输余量，入口应在提交前拒绝。"""
    import sys

    with pytest.raises(ValueError, match="传输返回预留有限余量"):
        validate_tail_arguments(None, True, sys.float_info.max)


def test_validate_tail_arguments_accepts_max_float_predecessor():
    """确认最大有限数的前驱可通过入口校验，等待层仍有一个可表示的浮点间隔。"""
    import math
    import sys

    from civ5_agent_console.orchestrator.game_adapter.layer2_tail_payloads import TAIL_WAIT_TRANSPORT_MARGIN_SEC

    predecessor = math.nextafter(sys.float_info.max, 0.0)
    timeout = validate_tail_arguments(None, True, predecessor)
    assert timeout == predecessor
    assert max(timeout + TAIL_WAIT_TRANSPORT_MARGIN_SEC, math.nextafter(timeout, math.inf)) == sys.float_info.max
