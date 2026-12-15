"""E3-1 写通道纯核验、递归脱敏与故障/回执归一底座单元测试。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Mapping
from enum import IntEnum, StrEnum
import json
from pathlib import Path
import time
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel
import pytest

from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.layer2_write_faults import (
    KNOWN_HIGH_RISK_DOMAINS,
    ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES,
    UnresolvedWriteRecord,
    WriteSettlementStatus,
    _normalize_key_name,
    _strict_value_equal,
    assert_no_embedded_confirm_token,
    build_committed_receipt,
    build_rejected_receipt,
    collect_state_secrets,
    ensure_pure_json_payload,
    make_standard_write_evaluator,
    normalize_write_fault,
    redact_write_data,
    redact_write_text,
    validate_confirm_required_outcome,
    validate_strict_write_ok_outcome,
)
from civ5_agent_console.orchestrator.game_adapter.protocol import (
    McpOutcomeKind,
    McpToolCallOutcome,
    build_adapter_fault_error,
)
from civ5_agent_console.orchestrator.ports import REDACTED_PLACEHOLDER, GameAdapterFaultError
from civ5_agent_console.schemas.actions import (
    ActionExecutionResultDTO,
    AdoptPolicyResultDTO,
    PromoteUnitResultDTO,
    PurchaseItemResultDTO,
)
from civ5_agent_console.schemas.bridge import LoadSnapshotResultDTO
from civ5_agent_console.schemas.common import ConfirmRequiredDTO
from civ5_agent_console.schemas.game_state import TurnOverviewDTO
from civ5_agent_console.schemas.orchestrator import HighRiskDomainEnum, ImageRefDTO


class _SampleStrEnum(StrEnum):
    """验证 JSON 严格模式兼容 StrEnum 的测试枚举。"""

    ALPHA = "ALPHA"
    BETA = "BETA"


class _SampleIntEnum(IntEnum):
    """验证纯 JSON 校验拒绝 IntEnum 子类的测试枚举。"""

    ONE = 1


class _StrictSampleDTO(BaseModel):
    """覆盖 StrEnum 与 int-to-float 合法 JSON 序列化场景的测试模型。"""

    applied: bool
    mode: _SampleStrEnum
    ratio: float
    count: int
    timed_out: bool = False
    error_reason: str | None = None


class _BoolIntSampleDTO(BaseModel):
    """用于回归测试 `1 == True` 严格身份区分的测试模型。"""

    executed: bool
    count: int


class _HostileObject:
    """读取 repr/str/eq 即抛异常的恶意对象，验证零盲调安全边界。"""

    def __repr__(self) -> str:
        raise RuntimeError("SECRET_REPR_SHOULD_NOT_BE_CALLED")

    def __str__(self) -> str:
        raise RuntimeError("SECRET_STR_SHOULD_NOT_BE_CALLED")

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("SECRET_EQ_SHOULD_NOT_BE_CALLED")


class _HostileMeta(type):
    """重写元类 `__eq__` 即抛异常，用于捕获任何 `type(x) in (...)` 退化回归。"""

    def __eq__(cls, other: object) -> bool:
        raise RuntimeError("METACLASS_EQ_DISPATCHED")

    def __hash__(cls) -> int:
        return object.__hash__(cls)


class _HostileMetaInstance(metaclass=_HostileMeta):
    """挂载 `_HostileMeta` 元类的实例，验证全模块严格使用 `is` 身份比较。"""


class _HostileClassAttrObject:
    """读取 `__class__` 属性即抛 `RuntimeError('class probe')` 的恶意对象，验证全模块零 `isinstance` 逃逸。"""

    @property
    def __class__(self) -> type[Any]:  # type: ignore[override]
        raise RuntimeError("class probe")


class _BadItemsDict(dict):
    """重写 `items()` 即抛异常的 `dict` 子类，用于验证拒绝 `MappingProxyType` 包装子类。"""

    def items(self) -> Any:
        raise RuntimeError("items dispatched")


class _HostileMapping(Mapping[str, Any]):
    """任意迭代或读取即抛异常的恶意 `Mapping`，验证 `normalize_write_fault` 安全降级。"""

    def __getitem__(self, key: str) -> Any:
        raise RuntimeError("mapping getitem dispatched")

    def __iter__(self) -> Iterator[str]:
        raise RuntimeError("mapping iter dispatched")

    def __len__(self) -> int:
        raise RuntimeError("mapping len dispatched")

    def items(self) -> Any:
        raise RuntimeError("mapping items dispatched")


class _BrokenStrException(RuntimeError):
    """`__str__` 抛 `RuntimeError` 的恶意异常，验证故障归一安全兜底。"""

    def __str__(self) -> str:
        raise RuntimeError("EXCEPTION_STR_BOOM")


class _BrokenBaseStrException(RuntimeError):
    """`__str__` 抛自定义 `BaseException` 子类的极端恶意异常。"""

    class _RawBaseBoom(BaseException):
        pass

    def __str__(self) -> str:
        raise self._RawBaseBoom("BASE_EXCEPTION_STR_BOOM")


class _EvilStr(str):
    """自定义 str 子类，模拟恶意键与子类绕过。"""

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("EVIL_STR_EQ")

    def __hash__(self) -> int:
        return super().__hash__()


class _EvilInt(int):
    """自定义 int 子类。"""


class _EvilDict(dict):
    """自定义 dict 子类。"""


class _EvilList(list):
    """自定义 list 子类。"""


class _DummyAssetStore:
    """满足 MediaAssetStorePort 协议的最小桩。"""

    async def put_png(self, *args: Any, **kwargs: Any) -> ImageRefDTO:
        raise NotImplementedError

    def resolve_local_path(self, image_ref_id: str) -> Path:
        return Path(image_ref_id)

    async def get_asset_meta(self, image_ref_id: str) -> tuple[ImageRefDTO, list[Any]]:
        raise NotImplementedError

    async def list_turn_assets(self, game_id: str, turn_number: int) -> list[ImageRefDTO]:
        return []


def _make_confirm_payload(**overrides: Any) -> dict[str, Any]:
    """构造可覆写字段的 ConfirmRequiredDTO 原始载荷字典。"""
    payload: dict[str, Any] = {
        "requires_confirmation": True,
        "status": "CONFIRMATION_REQUIRED",
        "tool_name": "execute_unit_step",
        "risk_category": "DECLARE_WAR",
        "confirm_token": "tok_a1b2c3d4e5f6",
        "expires_at_epoch": 1700000060.0,
        "ttl_sec": 60.0,
        "action_summary": "确认宣战",
    }
    payload.update(overrides)
    return payload


def test_layer2_write_faults_constants_and_unresolved_record() -> None:
    """核验 8 类高危域、零副作用错误码白名单（排除 LUA_RPC_ERROR/LUA_EXECUTION_ERROR）及追踪记录结构。"""
    assert KNOWN_HIGH_RISK_DOMAINS == frozenset(m.value for m in HighRiskDomainEnum)
    assert len(KNOWN_HIGH_RISK_DOMAINS) == 8
    assert ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES == frozenset(
        {
            "INVALID_PARAMS", "UNKNOWN_TOOL", "UNIT_NOT_FOUND", "CITY_NOT_FOUND",
            "NO_MOVES_LEFT", "INSUFFICIENT_GOLD", "CANNOT_UPGRADE", "INVALID_TARGET",
        }
    )
    assert "LUA_RPC_ERROR" not in ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES
    assert "LUA_EXECUTION_ERROR" not in ZERO_SIDE_EFFECT_BUSINESS_ERROR_CODES

    rec = UnresolvedWriteRecord(
        command_id="cmd-1", tool_name="end_turn", confirmation_sent=True,
        phase="CONFIRM_CALL", reason_code="RPC_TIMEOUT", cancelled=False,
    )
    assert not hasattr(rec, "confirm_token")
    assert rec.confirmation_sent is True and rec.phase == "CONFIRM_CALL"


def test_layer2_write_faults_pure_json_valid_and_dag() -> None:
    """合法深层嵌套与非循环共享引用（DAG）均应通过纯 JSON 校验。"""
    shared = {"k": [1, 2.5, True, False, None, "ok"]}
    ensure_pure_json_payload({"a": shared, "b": [shared, shared], "nested": {"x": {"y": [0]}}}, max_depth=16)


def test_layer2_write_faults_pure_json_rejects_cycles_depth_subclasses_and_hostiles() -> None:
    """拒绝循环引用、超深嵌套、各类子类、BaseModel、NaN/Inf、恶意元类与恶意对象，且报错不回显原始键名。"""
    cyc_list: list[Any] = []
    cyc_list.append(cyc_list)
    with pytest.raises(ValueError, match="循环引用"):
        ensure_pure_json_payload(cyc_list)

    cyc_dict: dict[str, Any] = {}
    cyc_dict["secret_self_key"] = cyc_dict
    with pytest.raises(ValueError, match="循环引用") as cyc_exc:
        ensure_pure_json_payload(cyc_dict)
    assert "secret_self_key" not in str(cyc_exc.value)

    deep: Any = 1
    for _ in range(10):
        deep = [deep]
    with pytest.raises(ValueError, match="嵌套深度"):
        ensure_pure_json_payload(deep, max_depth=5)
    with pytest.raises(ValueError, match="max_depth"):
        ensure_pure_json_payload({}, max_depth=-1)

    with pytest.raises(ValueError) as key_leak_exc:
        ensure_pure_json_payload({"abc": {"x": object()}})
    assert "abc" not in str(key_leak_exc.value)
    assert ".x" not in str(key_leak_exc.value)
    assert "$[<key>][<key>]" in str(key_leak_exc.value)

    for bad in (
        float("nan"), float("inf"), float("-inf"), _EvilInt(1), _EvilStr("abc"),
        _EvilDict({"a": 1}), _EvilList([1]), _SampleIntEnum.ONE, _SampleStrEnum.ALPHA,
        (1, 2), {1, 2}, _StrictSampleDTO(applied=True, mode=_SampleStrEnum.ALPHA, ratio=1.0, count=1),
        _HostileObject(), _HostileMetaInstance(), MappingProxyType(_BadItemsDict({"a": 1})),
        {_EvilStr("bad_key"): 1}, {123: "non_str_key"},
    ):
        with pytest.raises(ValueError):
            ensure_pure_json_payload(bad)


def test_layer2_write_faults_no_embedded_confirm_token() -> None:
    """拦截顶层/深层/大小写/驼峰/空白变体 confirm_token 且零回显，拒绝 MappingProxyType/恶意元类/循环容器。"""
    secret_tok = "tok_deadbeef12345678"
    assert_no_embedded_confirm_token({"unit_id": 7, "nested": [{"x": 1, "c": (2, 3)}]})

    for bad_args in (
        {"confirm_token": secret_tok},
        {" CONFIRM_TOKEN ": secret_tok},
        {"confirmToken": secret_tok},
        {"nested": [{"deep": {"Confirm_Token": secret_tok}}]},
        {"tuple_wrap": ({"  confirm_token\t": secret_tok},)},
    ):
        with pytest.raises(ValueError) as exc_info:
            assert_no_embedded_confirm_token(bad_args)
        assert secret_tok not in str(exc_info.value)

    cyc: dict[str, Any] = {}
    cyc["loop"] = cyc
    for bad_container in (
        MappingProxyType({"unit_id": 7}),
        MappingProxyType(_BadItemsDict({"unit_id": 7})),
        {"nested": MappingProxyType(_BadItemsDict({"unit_id": 7}))},
        {"hostile_meta": _HostileMetaInstance()},
        _EvilDict({"unit_id": 1}),
        {"sub": _EvilList([1])},
        {"sub": _StrictSampleDTO(applied=True, mode=_SampleStrEnum.ALPHA, ratio=1.0, count=1)},
        cyc,
        {"a": {"b": {"c": {"d": 1}}}},
    ):
        with pytest.raises(ValueError):
            assert_no_embedded_confirm_token(bad_container, max_depth=3)


def test_layer2_write_faults_collect_state_secrets_and_redaction_matrix() -> None:
    """验证 HTTP 配置敏感明文提取、引号值完整消费、camelCase 敏感键与敏感容器整值替换。"""
    http_cfg = StreamableHttpTransportConfig(
        url="https://user:urlpass-9988@bridge.local/mcp?api_key=qsecret-7766",
        headers={
            "Authorization": "Bearer hdr-bearer-secret-4455",
            "X-Bridge-Auth": "custom-header-secret-3322",
            "X-Trace-Id": "trace-public-001",
        },
    )
    cfg = GameAdapterTransportConfig(
        transport="streamable-http", streamable_http=http_cfg, extra_secret_values=("extra-secret-long-1100",),
    )
    state = AdapterState(config=cfg, asset_store=_DummyAssetStore())
    secrets = collect_state_secrets(state, extra_secrets=("  ", "ab", "runtime-secret-8899"))

    for expected in (
        "hdr-bearer-secret-4455", "custom-header-secret-3322", "urlpass-9988",
        "qsecret-7766", "extra-secret-long-1100", "runtime-secret-8899", "ab",
    ):
        assert expected in secrets
    assert "  " not in secrets
    assert list(secrets) == sorted(secrets, key=len, reverse=True)

    raw_text = (
        "Authorization: Bearer hdr-bearer-secret-4455\n"
        "Proxy-Authorization: Basic dXNlcjpwYXNz\n"
        "Cookie: sid=cookie-val-123; theme=dark\n"
        "Set-Cookie: sid=set-cookie-456; HttpOnly\n"
        "X-API-Key: header-key-789\n"
        "X-Auth-Token: header-auth-000\n"
        "sk-1234567890abcdef tok_0123456789abcdef "
        "confirm_token=my_tok_val api_key=my_api_key_val custom-header-secret-3322\n"
        "api_key=\"one two three\" api_key='four five six' "
        "\"api_key\": \"seven eight nine\" confirmToken=\"opaque demo\""
    )
    redacted_text = redact_write_text(raw_text, secret_values=secrets)
    for leaked in (
        "hdr-bearer-secret-4455", "dXNlcjpwYXNz", "cookie-val-123", "set-cookie-456",
        "header-key-789", "header-auth-000", "sk-1234567890abcdef", "tok_0123456789abcdef",
        "my_tok_val", "my_api_key_val", "custom-header-secret-3322",
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "opaque", "demo",
    ):
        assert leaked not in redacted_text
    assert REDACTED_PLACEHOLDER in redacted_text
    assert redact_write_text(_HostileObject(), secret_values=secrets) == "<unprintable>"
    assert redact_write_text(_HostileMetaInstance(), secret_values=secrets) == "<unprintable>"
    assert redact_write_text(_BrokenStrException("boom"), secret_values=secrets) == "<unprintable>"
    assert redact_write_text(_BrokenBaseStrException("boom"), secret_values=secrets) == "<unprintable>"

    # 缺陷 1 精确反例：敏感容器整体替换（消除子键泄密）+ camelCase 键名识别 + 恶意代理/元类安全占位
    cred_out = redact_write_data({"credential": {"plain-demo": "x"}}, secret_values=("plain-demo",))
    assert cred_out == {"credential": REDACTED_PLACEHOLDER}
    assert "plain-demo" not in str(cred_out)

    nested: dict[str, Any] = {
        "confirm_token": "tok_abcdef012345",
        "confirmToken": "opaque-demo",
        "xApiKey": "camel-api-key",
        "confirm_token_auto_consumed": True,
        "headers": {"X-Api-Key": "secret-api-key", "Cookie": "sid=abc"},
        "items": [{"password": "pw-secret", "msg": "Bearer secret-token-9999"}],
        "hostile": _HostileObject(),
        "hostile_meta": _HostileMetaInstance(),
        "proxy_bad": MappingProxyType(_BadItemsDict({"k": "v"})),
    }
    out = redact_write_data(nested, secret_values=secrets)
    assert nested["confirm_token"] == "tok_abcdef012345"
    assert out["confirm_token"] == REDACTED_PLACEHOLDER
    assert out["confirmToken"] == REDACTED_PLACEHOLDER
    assert out["xApiKey"] == REDACTED_PLACEHOLDER
    assert out["confirm_token_auto_consumed"] is True
    assert out["headers"]["X-Api-Key"] == REDACTED_PLACEHOLDER
    assert out["headers"]["Cookie"] == REDACTED_PLACEHOLDER
    assert out["items"][0]["password"] == REDACTED_PLACEHOLDER
    assert "secret-token-9999" not in out["items"][0]["msg"]
    assert out["hostile"] == "<unprintable>"
    assert out["hostile_meta"] == "<unprintable>"
    assert out["proxy_bad"] == "<unprintable>"

    cyc: dict[str, Any] = {"ok": "val"}
    cyc["self"] = cyc
    assert redact_write_data(cyc)["self"] == "<circular_ref>"


@pytest.mark.parametrize("domain", sorted(KNOWN_HIGH_RISK_DOMAINS))
def test_layer2_write_faults_validate_confirm_required_all_eight_domains(domain: str) -> None:
    """全部 8 类高危域合法 ConfirmRequiredDTO 均应通过严格核验。"""
    raw = _make_confirm_payload(
        risk_category=domain, confirm_token="tok_1234abcd5678",
        ttl_sec=60, expires_at_epoch=1700000060, preview_details={"domain": domain},
    )
    outcome = McpToolCallOutcome(
        kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step",
        raw_payload=raw, confirm_required=ConfirmRequiredDTO.model_validate(raw),
    )
    checked = validate_confirm_required_outcome(outcome, expected_tool="execute_unit_step")
    assert checked.risk_category == domain and checked.confirm_token == "tok_1234abcd5678"


def test_layer2_write_faults_validate_confirm_required_rejects_invalid_without_token_leak() -> None:
    """非法二次确认回包均抛脱敏故障（confirmation_sent=False），含短令牌与大整数溢出零泄漏/零逃逸。"""
    tok = "tok_ffeeddccbbaa9988"
    valid_raw = _make_confirm_payload(confirm_token=tok)
    valid_dto = ConfirmRequiredDTO.model_validate(valid_raw)

    bad_cases: list[Any] = [
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="other_tool", raw_payload=valid_raw, confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(risk_category="UNKNOWN", confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(confirm_token=f" {tok} "), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(ttl_sec=0, confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(ttl_sec=True, confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(ttl_sec="60", confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(ttl_sec=10**400, confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(expires_at_epoch=10**400, confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(expires_at_epoch=float("nan"), confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(status="OTHER", confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step", raw_payload=_make_confirm_payload(action_summary="篡改", confirm_token=tok), confirm_required=valid_dto),
        McpToolCallOutcome(
            kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step",
            raw_payload=valid_raw,
            confirm_required=ConfirmRequiredDTO.model_construct(**{**valid_raw, "requires_confirmation": 1}),
        ),
    ]
    for bad_reply in bad_cases:
        with pytest.raises(GameAdapterFaultError) as exc_info:
            validate_confirm_required_outcome(bad_reply, expected_tool="execute_unit_step")
        err = exc_info.value
        assert err.confirmation_sent is False and err.retryable is False
        assert tok not in f"{err} {err.message} {err.details} {err.to_dict()}"

    # 缺陷 2 精确反例：短确认令牌 "abc" + 非纯 JSON 键 {"abc": {"x": object()}} 零泄漏
    short_raw = _make_confirm_payload(confirm_token="abc")
    short_raw["abc"] = {"x": object()}
    short_dto = ConfirmRequiredDTO.model_validate(_make_confirm_payload(confirm_token="abc"))
    short_reply = McpToolCallOutcome(
        kind=McpOutcomeKind.CONFIRM_REQUIRED, tool_name="execute_unit_step",
        raw_payload=short_raw, confirm_required=short_dto,
    )
    with pytest.raises(GameAdapterFaultError) as short_exc:
        validate_confirm_required_outcome(short_reply, expected_tool="execute_unit_step")
    short_err = short_exc.value
    assert short_err.confirmation_sent is False and short_err.retryable is False
    assert "abc" not in f"{short_err} {short_err.message} {short_err.details} {short_err.to_dict()}"


def test_layer2_write_faults_validate_strict_write_ok_outcome_valid_models() -> None:
    """真实写结果 DTO（actions/bridge）与含 StrEnum/int-to-float 字段模型均应通过严格核验。"""
    action_raw = {"executed": True, "action_type": "MOVE_STEP", "target_x": 3, "target_y": 4}
    action_model = ActionExecutionResultDTO.model_validate(action_raw)
    checked_action, raw_out = validate_strict_write_ok_outcome(
        McpToolCallOutcome(kind=McpOutcomeKind.OK, tool_name="execute_unit_step", raw_payload=action_raw, model=action_model),
        expected_tool="execute_unit_step", expected_model=ActionExecutionResultDTO, confirmation_sent=False,
    )
    assert checked_action == action_model and raw_out is action_raw

    snap_raw = {
        "loaded": True, "runtime_mode": "MOCK", "snapshot_path": "/tmp/s.json",
        "overview": TurnOverviewDTO(turn_number=1, active_player_id=0, player_civ="CIVILIZATION_ROME").model_dump(mode="json"),
    }
    snap_model = LoadSnapshotResultDTO.model_validate(snap_raw)
    checked_snap, _ = validate_strict_write_ok_outcome(
        McpToolCallOutcome(kind=McpOutcomeKind.OK, tool_name="load_turn_snapshot", raw_payload=snap_raw, model=snap_model),
        expected_tool="load_turn_snapshot", expected_model=LoadSnapshotResultDTO, confirmation_sent=False,
    )
    assert checked_snap.loaded is True

    sample_raw = {"applied": True, "mode": "ALPHA", "ratio": 2, "count": 3}
    sample_model = _StrictSampleDTO.model_validate(sample_raw)
    checked_sample, _ = validate_strict_write_ok_outcome(
        McpToolCallOutcome(kind=McpOutcomeKind.OK, tool_name="custom_write", raw_payload=sample_raw, model=sample_model),
        expected_tool="custom_write", expected_model=_StrictSampleDTO, confirmation_sent=True,
    )
    assert checked_sample.mode is _SampleStrEnum.ALPHA and checked_sample.ratio == 2.0


def test_layer2_write_faults_validate_strict_write_ok_outcome_rejects_coercion_and_mismatch() -> None:
    """拒绝 bool 冒充 int/float、字符串冒充数字、`1 == True` 构造绕过，且绝不盲调未知 `__eq__`。"""
    good_model = _StrictSampleDTO(applied=True, mode=_SampleStrEnum.ALPHA, ratio=1.0, count=1)
    for bad_raw in (
        {"applied": True, "mode": "ALPHA", "ratio": 1.0, "count": True},
        {"applied": True, "mode": "ALPHA", "ratio": True, "count": 1},
        {"applied": True, "mode": "ALPHA", "ratio": "1.0", "count": 1},
        {"applied": True, "mode": "ALPHA", "ratio": 1.0, "count": "1"},
        {"applied": True, "mode": "ALPHA", "ratio": 1.0, "count": 2},
    ):
        reply = McpToolCallOutcome(kind=McpOutcomeKind.OK, tool_name="custom_write", raw_payload=bad_raw, model=good_model)
        with pytest.raises(GameAdapterFaultError) as exc_info:
            validate_strict_write_ok_outcome(reply, expected_tool="custom_write", expected_model=_StrictSampleDTO, confirmation_sent=True)
        assert exc_info.value.confirmation_sent is True and exc_info.value.retryable is False

    # 缺陷 4 精确反例：model_construct(executed=1, count=True) 与 raw={"executed": True, "count": 1} 必须拒绝
    forged_bool_int = _BoolIntSampleDTO.model_construct(executed=1, count=True)  # type: ignore[arg-type]
    forged_reply = McpToolCallOutcome(
        kind=McpOutcomeKind.OK, tool_name="custom_write",
        raw_payload={"executed": True, "count": 1}, model=forged_bool_int,
    )
    with pytest.raises(GameAdapterFaultError) as forged_exc:
        validate_strict_write_ok_outcome(
            forged_reply, expected_tool="custom_write", expected_model=_BoolIntSampleDTO, confirmation_sent=False,
        )
    assert forged_exc.value.code == "WRITE_OK_MISMATCH"

    # 缺陷 4：严禁调度自定义 __eq__（字段一致时不触发模型 __eq__；塞入恶意对象时不触发对象 __eq__ 且判不匹配）
    class _BrokenEqDTO(_StrictSampleDTO):
        def __eq__(self, other: object) -> bool:
            raise RuntimeError("BROKEN_EQ")

    raw_eq = {"applied": True, "mode": "ALPHA", "ratio": 1.0, "count": 1}
    valid_broken_reply = McpToolCallOutcome(
        kind=McpOutcomeKind.OK, tool_name="custom_write",
        raw_payload=raw_eq, model=_BrokenEqDTO.model_validate(raw_eq),
    )
    checked_broken, _ = validate_strict_write_ok_outcome(
        valid_broken_reply, expected_tool="custom_write", expected_model=_BrokenEqDTO, confirmation_sent=False,
    )
    assert checked_broken.applied is True and checked_broken.count == 1

    hostile_field_model = _StrictSampleDTO.model_construct(
        applied=True, mode=_SampleStrEnum.ALPHA, ratio=1.0, count=_HostileObject(),  # type: ignore[arg-type]
    )
    hostile_reply = McpToolCallOutcome(
        kind=McpOutcomeKind.OK, tool_name="custom_write", raw_payload=raw_eq, model=hostile_field_model,
    )
    with pytest.raises(GameAdapterFaultError) as hostile_exc:
        validate_strict_write_ok_outcome(
            hostile_reply, expected_tool="custom_write", expected_model=_StrictSampleDTO, confirmation_sent=False,
        )
    assert hostile_exc.value.code == "WRITE_OK_MISMATCH"


def test_layer2_write_faults_standard_evaluator_five_success_fields_and_fault_rules() -> None:
    """覆盖 5 类成功位、显式 timed_out=None/True/非布尔、False 无证明、成功带 error_reason 与领域校验。"""
    with pytest.raises(ValueError):
        make_standard_write_evaluator(success_field="invalid_field")  # type: ignore[arg-type]

    cases: list[tuple[Any, BaseModel, dict[str, Any]]] = [
        ("executed", ActionExecutionResultDTO(executed=True), {"executed": True}),
        ("applied", _StrictSampleDTO(applied=True, mode=_SampleStrEnum.BETA, ratio=1.5, count=2), {"applied": True, "mode": "BETA", "ratio": 1.5, "count": 2}),
        ("purchased", PurchaseItemResultDTO(purchased=True, city_id=1, item_category="UNIT", item_type="UNIT_WARRIOR"), {"purchased": True, "city_id": 1, "item_category": "UNIT", "item_type": "UNIT_WARRIOR"}),
        ("adopted", AdoptPolicyResultDTO(adopted=True, target_type="POLICY_TRADITION"), {"adopted": True, "target_type": "POLICY_TRADITION"}),
        ("promoted", PromoteUnitResultDTO(promoted=True, unit_id=9, promotion_type="PROMOTION_SHOCK_1"), {"promoted": True, "unit_id": 9, "promotion_type": "PROMOTION_SHOCK_1"}),
    ]
    for field_name, model, raw in cases:
        ev = make_standard_write_evaluator(
            success_field=field_name, summary_builder=lambda m: f"done:{type(m).__name__}",
            delta_extractor=lambda _: {"changed": True}, prompts_extractor=lambda _: ["PROMPT_A"],
            turn_seq_extractor=lambda _: 12,
        )
        verdict = ev(model, raw)
        assert verdict.status is WriteSettlementStatus.COMMITTED
        assert verdict.delta_observation == {"changed": True}
        assert verdict.derived_pending_prompts == ("PROMPT_A",) and verdict.new_turn_seq == 12

    eval_exec = make_standard_write_evaluator(success_field="executed")
    assert eval_exec(ActionExecutionResultDTO(executed=True, timed_out=True), {"executed": True, "timed_out": True}).status is WriteSettlementStatus.AMBIGUOUS_FAULT
    assert eval_exec(ActionExecutionResultDTO(executed=False, error_reason="fail"), {"executed": False, "error_reason": "fail"}).status is WriteSettlementStatus.AMBIGUOUS_FAULT
    assert eval_exec(ActionExecutionResultDTO(executed=True, error_reason="partial"), {"executed": True, "error_reason": "partial"}).status is WriteSettlementStatus.AMBIGUOUS_FAULT

    # 缺陷 6 精确反例：显式 timed_out=None 与模型 timed_out=None/1 均必须返回 AMBIGUOUS_FAULT
    m_ok = ActionExecutionResultDTO(executed=True)
    assert eval_exec(m_ok, {"executed": True, "timed_out": None}).status is WriteSettlementStatus.AMBIGUOUS_FAULT
    assert eval_exec(m_ok, {"executed": True, "timed_out": 0}).status is WriteSettlementStatus.AMBIGUOUS_FAULT
    assert eval_exec(ActionExecutionResultDTO.model_construct(executed=True, timed_out=None), {"executed": True}).status is WriteSettlementStatus.AMBIGUOUS_FAULT  # type: ignore[arg-type]
    assert eval_exec(ActionExecutionResultDTO.model_construct(executed=True, timed_out=1), {"executed": True}).status is WriteSettlementStatus.AMBIGUOUS_FAULT  # type: ignore[arg-type]

    assert eval_exec(m_ok, {"executed": 1}).status is WriteSettlementStatus.AMBIGUOUS_FAULT
    assert eval_exec(m_ok, {}).status is WriteSettlementStatus.AMBIGUOUS_FAULT
    assert make_standard_write_evaluator(success_field="executed", turn_seq_extractor=lambda _: True)(m_ok, {"executed": True}).status is WriteSettlementStatus.AMBIGUOUS_FAULT  # type: ignore[arg-type,return-value]
    assert make_standard_write_evaluator(success_field="executed", domain_validator=lambda _m, _r: (_ for _ in ()).throw(ValueError("bad")))(m_ok, {"executed": True}).status is WriteSettlementStatus.AMBIGUOUS_FAULT


def test_layer2_write_faults_normalize_write_fault_and_cancellation() -> None:
    """验证确认位单调升级、取消类异常透传、恶意异常 `__str__` 与恶意 `Mapping` details 安全降级。"""
    for exc in (asyncio.CancelledError(), KeyboardInterrupt(), SystemExit(1)):
        with pytest.raises(type(exc)):
            normalize_write_fault(exc, tool_name="end_turn", confirmation_sent=True, default_code="W", default_message="失败")

    base = build_adapter_fault_error(
        code="RPC_TIMEOUT", message="超时 tok_112233445566 sk-secretkey99999",
        tool_name=None, retryable=True, confirmation_sent=False, details={"confirm_token": "tok_112233445566"},
    )
    upgraded = normalize_write_fault(
        base, tool_name="execute_unit_step", confirmation_sent=True, default_code="FALLBACK",
        default_message="默认失败", details={"phase": "CONFIRM_CALL", "api_key": "raw-api-key-777"},
        secret_values=("raw-api-key-777",),
    )
    assert upgraded.code == "RPC_TIMEOUT" and upgraded.fault.tool_name == "execute_unit_step"
    assert upgraded.confirmation_sent is True and upgraded.retryable is False
    for leaked in ("tok_112233445566", "sk-secretkey99999", "raw-api-key-777"):
        assert leaked not in f"{upgraded} {upgraded.details}"

    kept = normalize_write_fault(upgraded, tool_name="execute_unit_step", confirmation_sent=False, default_code="FALLBACK", default_message="默认失败")
    assert kept.confirmation_sent is True and kept.retryable is False

    generic = normalize_write_fault(
        RuntimeError("boom Bearer secret-runtime-token-1234"),
        tool_name="set_city_production", confirmation_sent=False,
        default_code="WRITE_INTERNAL_ERROR", default_message="写通道内部异常",
    )
    assert generic.code == "WRITE_INTERNAL_ERROR" and generic.confirmation_sent is False and generic.retryable is False
    assert "secret-runtime-token-1234" not in generic.message

    # 补充加固 1：恶意异常 __str__ 与恶意 Mapping/MappingProxyType details 均安全降级
    for bad_exc in (_BrokenStrException("x"), _BrokenBaseStrException("y")):
        safe_err = normalize_write_fault(
            bad_exc, tool_name="end_turn", confirmation_sent=False,
            default_code="WRITE_STR_BOOM", default_message="默认安全消息",
            details=_HostileMapping(),
        )
        assert safe_err.code == "WRITE_STR_BOOM"
        assert safe_err.message == "默认安全消息"
        assert safe_err.fault.details == {"details": "<unprintable>"}
        assert safe_err.details["details"] == "<unprintable>"

    proxy_err = normalize_write_fault(
        RuntimeError("ok"), tool_name="end_turn", confirmation_sent=True,
        default_code="WRITE_PROXY_DETAILS", default_message="代理详情降级",
        details=MappingProxyType(_BadItemsDict({"k": "v"})),
    )
    assert proxy_err.confirmation_sent is True and proxy_err.retryable is False
    assert proxy_err.fault.details == {"details": "<unprintable>"}
    assert proxy_err.details["details"] == "<unprintable>"


def test_layer2_write_faults_receipt_builders_defaults_and_redaction() -> None:
    """验证前拒/成功回执固定字段、严格布尔与 command_id 可信边界校验（拒绝静默改写与强转）。"""
    rej = build_rejected_receipt(
        command_id="cmd-rej-1", error_code="INSUFFICIENT_GOLD",
        error_message="金币不足 Authorization: Bearer secret-gold-token-999",
        summary="拦截 tok_998877665544", secret_values=("secret-gold-token-999",),
    )
    assert rej.command_id == "cmd-rej-1"
    assert rej.ok is False and rej.side_effect_committed is False and rej.confirm_token_auto_consumed is False
    assert rej.delta_observation == {} and rej.derived_pending_prompts == [] and rej.new_turn_seq is None
    assert "secret-gold-token-999" not in (rej.error_message or "") and "tok_998877665544" not in rej.summary

    min_ok = build_committed_receipt(command_id="cmd-ok-1")
    assert min_ok.command_id == "cmd-ok-1"
    assert min_ok.ok is True and min_ok.side_effect_committed is True and min_ok.confirm_token_auto_consumed is False
    assert min_ok.delta_observation == {} and min_ok.derived_pending_prompts == [] and min_ok.new_turn_seq is None

    rich_ok = build_committed_receipt(
        command_id="cmd-ok-2", confirm_token_auto_consumed=True, summary="完成 sk-abcdef1234567890",
        delta_observation={"hp_after": 80, "confirm_token": "tok_1234567890ab"},
        derived_pending_prompts=["PENDING_CAPTURE tok_1234567890ab"], new_turn_seq=5,
        secret_values=("tok_1234567890ab",),
    )
    assert rich_ok.command_id == "cmd-ok-2"
    assert rich_ok.confirm_token_auto_consumed is True and rich_ok.new_turn_seq == 5
    assert "sk-abcdef1234567890" not in rich_ok.summary
    assert rich_ok.delta_observation["confirm_token"] == REDACTED_PLACEHOLDER
    assert "tok_1234567890ab" not in rich_ok.derived_pending_prompts[0]

    # 缺陷 7 精确反例：confirm_token_auto_consumed 非布尔值拒绝强转
    for bad_flag in ("false", "true", 1, 0, None):
        with pytest.raises(ValueError, match="confirm_token_auto_consumed"):
            build_committed_receipt(command_id="cmd-ok-flag", confirm_token_auto_consumed=bad_flag)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        build_committed_receipt(command_id="cmd-ok-3", new_turn_seq=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        build_committed_receipt(command_id="cmd-ok-4", new_turn_seq=-1)

    # 缺陷 7 精确反例：command_id 含敏感明文或首尾空白/空串时直接抛 ValueError，绝不静默改写且不回显原值
    bad_command_ids: list[tuple[Any, tuple[str, ...]]] = [
        ("", ()),
        ("   ", ()),
        (" cmd-leading ", ()),
        (123, ()),
        ("cmd-tok_a1b2c3d4e5f6", ()),
        ("cmd-api_key=secretval", ()),
        ("cmd-mysecret-999", ("mysecret-999",)),
    ]
    for bad_cid, sec in bad_command_ids:
        with pytest.raises(ValueError) as rej_exc:
            build_rejected_receipt(
                command_id=bad_cid, error_code="INVALID_PARAMS", error_message="bad", secret_values=sec,
            )
        if type(bad_cid) is str and bad_cid.strip():
            assert bad_cid.strip() not in str(rej_exc.value)
        with pytest.raises(ValueError) as ok_exc:
            build_committed_receipt(command_id=bad_cid, secret_values=sec)
        if type(bad_cid) is str and bad_cid.strip():
            assert bad_cid.strip() not in str(ok_exc.value)


def test_layer2_write_faults_single_use_secret_iterator_not_exhausted() -> None:
    """回归阻塞 1：一次性敏感词迭代器仅在入口物化一次，全字段脱敏与校验不耗尽失效。"""
    rej = build_rejected_receipt(
        command_id="cmd-iter-rej",
        error_code="ERR_plain-demo",
        error_message="拒绝原因 plain-demo",
        summary="摘要 plain-demo",
        secret_values=iter(["plain-demo"]),
    )
    assert rej.command_id == "cmd-iter-rej"
    assert "plain-demo" not in (rej.error_code or "")
    assert "plain-demo" not in (rej.error_message or "")
    assert "plain-demo" not in rej.summary

    ok_rec = build_committed_receipt(
        command_id="cmd-iter-ok",
        summary="提交摘要 plain-demo",
        delta_observation={"note": "观测 plain-demo", "nested": ["plain-demo"]},
        derived_pending_prompts=["提示 plain-demo"],
        secret_values=iter(["plain-demo"]),
    )
    assert ok_rec.command_id == "cmd-iter-ok"
    assert "plain-demo" not in ok_rec.summary
    assert "plain-demo" not in str(ok_rec.delta_observation)
    assert "plain-demo" not in ok_rec.derived_pending_prompts[0]

    fault = normalize_write_fault(
        RuntimeError("故障 plain-demo"),
        tool_name="tool_plain-demo",
        confirmation_sent=False,
        default_code="CODE_plain-demo",
        default_message="默认 plain-demo",
        details={"detail": "详情 plain-demo"},
        secret_values=iter(["plain-demo"]),
    )
    assert "plain-demo" not in f"{fault} {fault.code} {fault.message} {fault.details} {fault.fault.tool_name}"

    data_out = redact_write_data(
        {"a": "plain-demo", "b": ["plain-demo"], "plain-demo": "v"},
        secret_values=iter(["plain-demo"]),
    )
    assert "plain-demo" not in str(data_out)


def test_layer2_write_faults_explicit_short_secrets_and_placeholder_protection() -> None:
    """回归阻塞 2：显式短敏感词贯穿全链路脱敏与 command_id 校验，且极短词不破坏占位符。"""
    assert redact_write_text("value=abc", secret_values=["abc"]) == f"value={REDACTED_PLACEHOLDER}"
    assert redact_write_data({"summary": "abc"}, secret_values=["abc"]) == {"summary": REDACTED_PLACEHOLDER}

    # 极短敏感词（含占位符子串 'R'/'ED'）替换时必须保护 REDACTED_PLACEHOLDER 不被自破坏
    redacted_short = redact_write_text(
        'api_key="top secret" R ED abc',
        secret_values=["abc", "ED", "R"],
    )
    assert redacted_short == f'api_key="{REDACTED_PLACEHOLDER}" {REDACTED_PLACEHOLDER} {REDACTED_PLACEHOLDER} {REDACTED_PLACEHOLDER}'
    assert redacted_short.count(REDACTED_PLACEHOLDER) == 4

    short_fault = normalize_write_fault(
        RuntimeError("boom R ED abc"),
        tool_name="end_turn",
        confirmation_sent=False,
        default_code="SHORT_SECRET_TEST",
        default_message="故障 abc",
        details={"k": "abc", "r": "R"},
        secret_values=["abc", "ED", "R"],
    )
    assert "abc" not in f"{short_fault.message} {short_fault.details}"
    assert REDACTED_PLACEHOLDER in short_fault.message
    assert short_fault.details["k"] == REDACTED_PLACEHOLDER
    assert short_fault.details["r"] == REDACTED_PLACEHOLDER

    with pytest.raises(ValueError) as ok_short_exc:
        build_committed_receipt(command_id="abc", secret_values=["abc"])
    assert "abc" not in str(ok_short_exc.value)

    with pytest.raises(ValueError) as rej_short_exc:
        build_rejected_receipt(
            command_id="abc", error_code="INVALID_PARAMS", error_message="bad", secret_values=["abc"],
        )
    assert "abc" not in str(rej_short_exc.value)


def test_layer2_write_faults_inline_sensitive_key_variants_match_structured_rules() -> None:
    """回归阻塞 3：内联文本与结构化数据同源调用 `_is_sensitive_write_key`，驼峰/短横/自定义敏感键一致脱敏。"""
    sample = (
        'error: sessionToken="one two three" '
        '"sessionToken": "one two three" '
        'session-token="four five six" '
        "myCustomSecret='a b c' "
        'status="OK" confirm_token_auto_consumed=True'
    )
    redacted = redact_write_text(sample)
    for leaked in ("one", "two", "three", "four", "five", "six", "a b c"):
        assert leaked not in redacted
    assert f'sessionToken="{REDACTED_PLACEHOLDER}"' in redacted
    assert f'"sessionToken": "{REDACTED_PLACEHOLDER}"' in redacted
    assert f'session-token="{REDACTED_PLACEHOLDER}"' in redacted
    assert f"myCustomSecret='{REDACTED_PLACEHOLDER}'" in redacted
    assert 'status="OK"' in redacted
    assert "confirm_token_auto_consumed=True" in redacted

    # 覆盖故障消息、details 与回执摘要
    fault = normalize_write_fault(
        RuntimeError('sessionToken="one two three" myCustomSecret=\'a b c\''),
        tool_name="execute_unit_step",
        confirmation_sent=False,
        default_code="INLINE_KEY_TEST",
        default_message='失败 "sessionToken": "one two three"',
        details={"sessionToken": "one two three", "session-token": "four five six", "myCustomSecret": "a b c"},
    )
    for leaked in ("one two three", "four five six", "a b c"):
        assert leaked not in f"{fault.message} {fault.details}"
    assert fault.details["sessionToken"] == REDACTED_PLACEHOLDER
    assert fault.details["session-token"] == REDACTED_PLACEHOLDER
    assert fault.details["myCustomSecret"] == REDACTED_PLACEHOLDER

    rec = build_committed_receipt(
        command_id="cmd-inline-1",
        summary='sessionToken="one two three" session-token="four five six" myCustomSecret=\'a b c\'',
        delta_observation={"sessionToken": "one two three", "note": 'msg: "sessionToken": "one two three"'},
    )
    for leaked in ("one two three", "four five six", "a b c"):
        assert leaked not in rec.summary
        assert leaked not in str(rec.delta_observation)


def test_layer2_write_faults_hostile_class_property_does_not_escape() -> None:
    """回归阻塞 4：恶意 `__class__` 属性抛异常的对象在全链路安全降级，绝不逃逸 `RuntimeError('class probe')`。"""
    hostile = _HostileClassAttrObject()
    hostile2 = _HostileClassAttrObject()

    assert redact_write_text(hostile) == "<unprintable>"
    assert redact_write_data({"bad": hostile, "items": [hostile]}) == {
        "bad": "<unprintable>",
        "items": ["<unprintable>"],
    }

    fault = normalize_write_fault(
        RuntimeError("ok"),
        tool_name="end_turn",
        confirmation_sent=False,
        default_code="HOSTILE_CLASS_ATTR",
        default_message="恶意类属性测试",
        details={"obj": hostile, "nested": [hostile]},
    )
    assert fault.fault.details == {"obj": "<unprintable>", "nested": ["<unprintable>"]}
    assert fault.details["obj"] == "<unprintable>"
    assert fault.details["nested"] == ["<unprintable>"]

    receipt = build_committed_receipt(
        command_id="cmd-hostile-class",
        delta_observation={"obj": hostile, "nested": [hostile]},
    )
    assert receipt.delta_observation == {"obj": "<unprintable>", "nested": ["<unprintable>"]}

    with pytest.raises(ValueError, match="非纯 JSON"):
        ensure_pure_json_payload({"obj": hostile})
    with pytest.raises(ValueError, match="非纯 JSON"):
        ensure_pure_json_payload([hostile])

    assert _strict_value_equal(hostile, hostile2) is False
    assert _strict_value_equal({"a": hostile}, {"a": hostile2}) is False
    assert _strict_value_equal({hostile: 1}, {hostile2: 1}) is False


def test_layer2_write_faults_short_secret_tool_name_redacted_across_validators_and_normalizer() -> None:
    """回归第 3 轮阻塞 1：一次性迭代器 `iter(['R'])` 下各故障入口 `fault.tool_name` 必须脱敏为完整占位符。"""
    # 1. validate_confirm_required_outcome
    bad_confirm_reply = McpToolCallOutcome(
        kind=McpOutcomeKind.CONFIRM_REQUIRED,
        tool_name="other_tool",
        raw_payload=_make_confirm_payload(tool_name="R"),
        confirm_required=ConfirmRequiredDTO.model_validate(_make_confirm_payload(tool_name="R")),
    )
    with pytest.raises(GameAdapterFaultError) as confirm_exc:
        validate_confirm_required_outcome(
            bad_confirm_reply,
            expected_tool="R",
            secret_values=iter(["R"]),
        )
    confirm_err = confirm_exc.value
    assert confirm_err.fault.tool_name == REDACTED_PLACEHOLDER
    assert "R" not in confirm_err.fault.tool_name.replace(REDACTED_PLACEHOLDER, "")

    # 2. validate_strict_write_ok_outcome
    bad_ok_reply = McpToolCallOutcome(
        kind=McpOutcomeKind.OK,
        tool_name="other_tool",
        raw_payload={"executed": True},
        model=ActionExecutionResultDTO(executed=True),
    )
    with pytest.raises(GameAdapterFaultError) as ok_exc:
        validate_strict_write_ok_outcome(
            bad_ok_reply,
            expected_tool="R",
            expected_model=ActionExecutionResultDTO,
            confirmation_sent=True,
            secret_values=iter(["R"]),
        )
    ok_err = ok_exc.value
    assert ok_err.fault.tool_name == REDACTED_PLACEHOLDER
    assert ok_err.confirmation_sent is True
    assert "R" not in ok_err.fault.tool_name.replace(REDACTED_PLACEHOLDER, "")

    # 3. normalize_write_fault（普通异常分支与已有 GameAdapterFaultError 分支）
    norm_generic = normalize_write_fault(
        RuntimeError("boom R"),
        tool_name="R",
        confirmation_sent=False,
        default_code="FAULT_CODE",
        default_message="失败 R",
        details={"k": "R"},
        secret_values=iter(["R"]),
    )
    assert norm_generic.fault.tool_name == REDACTED_PLACEHOLDER
    assert "R" not in norm_generic.fault.tool_name.replace(REDACTED_PLACEHOLDER, "")
    assert "R" not in norm_generic.message.replace(REDACTED_PLACEHOLDER, "")
    assert norm_generic.details["k"] == REDACTED_PLACEHOLDER

    upstream_fault = build_adapter_fault_error(
        code="UPSTREAM_FAULT",
        message="上游故障 R",
        tool_name="R",
        retryable=True,
        confirmation_sent=False,
    )
    norm_wrapped = normalize_write_fault(
        upstream_fault,
        tool_name="R",
        confirmation_sent=True,
        default_code="FAULT_CODE",
        default_message="失败",
        secret_values=iter(["R"]),
    )
    assert norm_wrapped.fault.tool_name == REDACTED_PLACEHOLDER
    assert "R" not in norm_wrapped.fault.tool_name.replace(REDACTED_PLACEHOLDER, "")
    assert "R" not in norm_wrapped.message.replace(REDACTED_PLACEHOLDER, "")


def test_layer2_write_faults_huge_int_degrades_safely_without_value_error() -> None:
    """回归第 3 轮阻塞 2：原生大整数 `10**5000` 在文本脱敏、回执构造与严格核验中均安全降级不抛 ValueError。"""
    huge = 10**5000

    assert redact_write_text(huge) == "<unprintable>"
    assert redact_write_text(huge, secret_values=iter(["u", "un", "R"])) == "<unprintable>"

    rej = build_rejected_receipt(
        command_id="cmd-huge-rej",
        error_code="INVALID_PARAMS",
        error_message="参数超界",
        summary=huge,  # type: ignore[arg-type]
    )
    assert rej.summary == "<unprintable>"

    ok_rec = build_committed_receipt(
        command_id="cmd-huge-ok",
        summary=huge,  # type: ignore[arg-type]
    )
    assert ok_rec.summary == "<unprintable>"

    # 含 10**5000 的 raw_payload 在严格核验中收敛为 GameAdapterFaultError（不逃逸原始 ValueError）
    huge_confirm_raw = _make_confirm_payload(preview_details={"huge": huge})
    huge_confirm_reply = McpToolCallOutcome(
        kind=McpOutcomeKind.CONFIRM_REQUIRED,
        tool_name="execute_unit_step",
        raw_payload=huge_confirm_raw,
        confirm_required=ConfirmRequiredDTO.model_validate(_make_confirm_payload()),
    )
    with pytest.raises(GameAdapterFaultError) as confirm_huge_exc:
        validate_confirm_required_outcome(huge_confirm_reply, expected_tool="execute_unit_step")
    assert confirm_huge_exc.value.code == "WRITE_CONFIRM_STRICT_FAILED"
    assert confirm_huge_exc.value.confirmation_sent is False

    huge_ok_raw = {"applied": True, "mode": "ALPHA", "ratio": 1.0, "count": huge}
    huge_ok_reply = McpToolCallOutcome(
        kind=McpOutcomeKind.OK,
        tool_name="custom_write",
        raw_payload=huge_ok_raw,
        model=_StrictSampleDTO.model_construct(applied=True, mode=_SampleStrEnum.ALPHA, ratio=1.0, count=huge),
    )
    with pytest.raises(GameAdapterFaultError) as ok_huge_exc:
        validate_strict_write_ok_outcome(
            huge_ok_reply,
            expected_tool="custom_write",
            expected_model=_StrictSampleDTO,
            confirmation_sent=True,
        )
    assert ok_huge_exc.value.code == "WRITE_OK_STRICT_FAILED"
    assert ok_huge_exc.value.confirmation_sent is True


def test_layer2_write_faults_quoted_whitespace_keys_consistent_between_text_and_data() -> None:
    """回归第 3 轮阻塞 3：含首尾/中间空白的引号敏感键在文本与结构化脱敏中行为一致，非敏感键原样保留。"""
    sensitive_keys = (
        " confirm_token ",
        " session token ",
        " api key ",
        "sessionToken",
        "session-token",
    )
    structured_input: dict[str, Any] = {
        " confirm_token ": "tok-secret-01",
        " session token ": "sess secret 02",
        " api key ": "key secret 03",
        "sessionToken": "camel secret 04",
        "session-token": "kebab secret 05",
        " display name ": "hello world",
    }
    redacted_data = redact_write_data(structured_input)
    for k in sensitive_keys:
        assert redacted_data[k] == REDACTED_PLACEHOLDER
    assert redacted_data[" display name "] == "hello world"

    inline_text = (
        '" confirm_token ": "tok-secret-01", '
        '" session token ": "sess secret 02", '
        "' api key ': 'key secret 03', "
        '"sessionToken": "camel secret 04", '
        '"session-token": "kebab secret 05", '
        '" display name ": "hello world"'
    )
    redacted_text = redact_write_text(inline_text)
    for leaked in (
        "tok-secret-01",
        "sess secret 02",
        "key secret 03",
        "camel secret 04",
        "kebab secret 05",
    ):
        assert leaked not in redacted_text
    assert f'" confirm_token ": "{REDACTED_PLACEHOLDER}"' in redacted_text
    assert f'" session token ": "{REDACTED_PLACEHOLDER}"' in redacted_text
    assert f"' api key ': '{REDACTED_PLACEHOLDER}'" in redacted_text
    assert f'"sessionToken": "{REDACTED_PLACEHOLDER}"' in redacted_text
    assert f'"session-token": "{REDACTED_PLACEHOLDER}"' in redacted_text
    assert '" display name ": "hello world"' in redacted_text


def test_layer2_write_faults_json_escaped_and_overlong_quoted_keys() -> None:
    """回归第 4 轮阻塞：JSON 转义（\\t/\\uXXXX）与超长（>64 字符）引号敏感键均脱敏，非敏感对应键原样保留。"""
    tab_sensitive_key = " session\ttoken "
    overlong_sensitive_key = " " * 65 + "confirm_token"
    tab_benign_key = " display\tname "
    overlong_benign_key = " " * 65 + "display_name"

    for sensitive_key in (tab_sensitive_key, overlong_sensitive_key):
        payload = {sensitive_key: "DEMO_VALUE"}
        assert redact_write_data(payload)[sensitive_key] == REDACTED_PLACEHOLDER
        redacted_json = redact_write_text(json.dumps(payload))
        assert "DEMO_VALUE" not in redacted_json
        assert json.loads(redacted_json)[sensitive_key] == REDACTED_PLACEHOLDER

    # JSON Unicode 转义敏感键（如 "confirm\u005ftoken"）同样识别并脱敏
    unicode_escaped_json = r'{"confirm\u005ftoken": "DEMO_UNICODE_SECRET"}'
    redacted_unicode = redact_write_text(unicode_escaped_json)
    assert "DEMO_UNICODE_SECRET" not in redacted_unicode
    assert json.loads(redacted_unicode)["confirm_token"] == REDACTED_PLACEHOLDER

    # 非敏感含制表符/超长引号键原样保留，且前置非敏感键的值不会吞掉后续敏感键
    mixed_payload = {
        tab_benign_key: "benign value: keep",
        overlong_benign_key: "overlong benign keep",
        tab_sensitive_key: "DEMO_TAB_SECRET",
        overlong_sensitive_key: "DEMO_LONG_SECRET",
    }
    redacted_mixed_data = redact_write_data(mixed_payload)
    assert redacted_mixed_data[tab_benign_key] == "benign value: keep"
    assert redacted_mixed_data[overlong_benign_key] == "overlong benign keep"
    assert redacted_mixed_data[tab_sensitive_key] == REDACTED_PLACEHOLDER
    assert redacted_mixed_data[overlong_sensitive_key] == REDACTED_PLACEHOLDER

    redacted_mixed_text = redact_write_text(json.dumps(mixed_payload))
    assert "DEMO_TAB_SECRET" not in redacted_mixed_text
    assert "DEMO_LONG_SECRET" not in redacted_mixed_text
    parsed_mixed = json.loads(redacted_mixed_text)
    assert parsed_mixed[tab_benign_key] == "benign value: keep"
    assert parsed_mixed[overlong_benign_key] == "overlong benign keep"
    assert parsed_mixed[tab_sensitive_key] == REDACTED_PLACEHOLDER
    assert parsed_mixed[overlong_sensitive_key] == REDACTED_PLACEHOLDER

    # 单引号转义与超长键同样按线性扫描同源处理
    sq_text = (
        f"' display\\tname ': 'keep sq', "
        f"'{overlong_benign_key}': 'keep long sq', "
        f"' session\\ttoken ': 'SQ_TAB_SECRET', "
        f"'{overlong_sensitive_key}': 'SQ_LONG_SECRET', "
        r"'confirm\u005ftoken': 'SQ_UNI_SECRET'"
    )
    redacted_sq = redact_write_text(sq_text)
    assert "SQ_TAB_SECRET" not in redacted_sq
    assert "SQ_LONG_SECRET" not in redacted_sq
    assert "SQ_UNI_SECRET" not in redacted_sq
    assert "' display\\tname ': 'keep sq'" in redacted_sq
    assert f"'{overlong_benign_key}': 'keep long sq'" in redacted_sq
    assert f"' session\\ttoken ': '{REDACTED_PLACEHOLDER}'" in redacted_sq
    assert f"'{overlong_sensitive_key}': '{REDACTED_PLACEHOLDER}'" in redacted_sq
    assert f"'confirm\\u005ftoken': '{REDACTED_PLACEHOLDER}'" in redacted_sq


def test_layer2_write_faults_json_multiline_colon_whitespace_and_benign_multiline() -> None:
    """回归第 5 轮阻塞 1：JSON 冒号前后换行/缩进（LF/CRLF）均完整脱敏且与结构化一致，非敏感键保持原样。"""
    cases = (
        '{"confirm_token"\n: "reviewSecret"}',
        '{"confirm_token":\n"reviewSecret"}',
        '{"confirm_token"\r\n  :\r\n  "reviewSecret"}',
        '{"display_name"\n  :\r\n  "keepVisible",\n  "confirm_token"\r\n\t:\n\t"reviewSecret"}',
    )
    for raw_json in cases:
        expected_data = redact_write_data(json.loads(raw_json))
        redacted_text = redact_write_text(raw_json)
        assert "reviewSecret" not in redacted_text
        assert json.loads(redacted_text) == expected_data

    # 非敏感键冒号前后换行保持原样，且多行无引号非敏感键不误吞下一行敏感或非敏感键
    benign_json = '{"display_name"\n: "hello",\r\n "note"\r\n:\n  "world"}'
    assert redact_write_text(benign_json) == benign_json

    multiline_unquoted = "label:\nother_key: keep_val\nconfirm_token: same_line_secret\ntail: ok"
    redacted_multiline = redact_write_text(multiline_unquoted)
    assert "label:\nother_key: keep_val" in redacted_multiline
    assert "same_line_secret" not in redacted_multiline
    assert f"confirm_token: {REDACTED_PLACEHOLDER}\ntail: ok" in redacted_multiline


def test_layer2_write_faults_overlong_uppercase_key_linear_performance_and_key_normalization() -> None:
    """回归第 5 轮阻塞 2：超长全大写键保持线性 O(n) 性能且不回溯超时，驼峰与缩写键归一化语义一致。"""
    assert _normalize_key_name("confirmToken") == "confirm_token"
    assert _normalize_key_name("x2Auth") == "x2_auth"
    assert _normalize_key_name("HTTPAuthToken") == "http_auth_token"
    assert _normalize_key_name("XAPIKey") == "xapi_key"
    assert _normalize_key_name("  X-API.Key__ ") == "x_api_key"
    assert _normalize_key_name("---___...") == ""

    long_upper_key = "A" * 16384
    payload = {long_upper_key: "visible", "confirm_token": "reviewSecret"}
    raw_json = json.dumps(payload)

    start = time.perf_counter()
    redacted_text = redact_write_text(raw_json)
    elapsed_sec = time.perf_counter() - start

    assert elapsed_sec < 0.5, f"超长全大写键脱敏耗时异常: {elapsed_sec:.4f}s"
    assert "reviewSecret" not in redacted_text
    parsed = json.loads(redacted_text)
    assert parsed[long_upper_key] == "visible"
    assert parsed["confirm_token"] == REDACTED_PLACEHOLDER
    assert parsed == redact_write_data(payload)

    # 缩写/驼峰敏感键在文本与结构化脱敏中均命中
    camel_json = '{"HTTPAuthToken": "httpSecret", "confirmToken": "tokSecret", "XAPIKey": "nonSensitiveAcronym"}'
    redacted_camel = redact_write_text(camel_json)
    assert "httpSecret" not in redacted_camel
    assert "tokSecret" not in redacted_camel
    assert json.loads(redacted_camel) == redact_write_data(json.loads(camel_json))


def test_layer2_write_faults_sensitive_container_and_scalar_json_parity() -> None:
    """回归第 6 轮阻塞：敏感键对应 JSON 对象/数组/无引号标量整值脱敏，输出合法 JSON 且与结构化脱敏一致。"""
    json_cases = (
        '{"confirm_token": {"a": "reviewSecret", "b": "two"}}',
        '{"confirm_token": {"a": "reviewSecret } \\"} ]", "nested": {"x": "[secret]"}}}',
        '{\n  "confirm_token": {\n    "a": "reviewSecret",\n    "b": "two"\n  }\n}',
        '{"confirm_token": ["reviewSecret", "two", {"nested": "three"}]}',
        '{"credential": {"plain-demo": "x"}, "label": "visible"}',
        '{"confirm_token": 12345, "api_key": true, "password": null, "label": "visible"}',
    )
    for raw_json in json_cases:
        parsed_raw = json.loads(raw_json)
        expected_data = redact_write_data(parsed_raw)
        redacted_text = redact_write_text(raw_json)
        for leaked in ("reviewSecret", "plain-demo", "three", "12345"):
            assert leaked not in redacted_text
        assert json.loads(redacted_text) == expected_data

    # 单引号键与无引号键对应容器值同样整值脱敏且保留后续非敏感字段
    sq_container = "{'confirm_token': {'a': 'reviewSecret }', 'b': ['two']}, 'label': 'visible'}"
    redacted_sq = redact_write_text(sq_container)
    assert "reviewSecret" not in redacted_sq
    assert "two" not in redacted_sq
    assert redacted_sq == f"{{'confirm_token': '{REDACTED_PLACEHOLDER}', 'label': 'visible'}}"

    bare_container = 'confirm_token={"a": "reviewSecret", "b": [1, 2]} label=visible'
    redacted_bare = redact_write_text(bare_container)
    assert "reviewSecret" not in redacted_bare
    assert redacted_bare == f"confirm_token={REDACTED_PLACEHOLDER} label=visible"


def test_layer2_write_faults_unclosed_sensitive_container_zero_leak_and_linear_perf() -> None:
    """回归第 6 轮阻塞：截断未闭合容器与大量未闭合括号保守遮盖零泄漏，且保持线性 O(n) 性能。"""
    truncated = '{"confirm_token": {"a": "reviewSecret"'
    redacted_truncated = redact_write_text(truncated)
    assert "reviewSecret" not in redacted_truncated
    assert redacted_truncated == f'{{"confirm_token": "{REDACTED_PLACEHOLDER}"'

    # 大量未闭合括号（纯括号与敏感键后大量未闭合括号）均应线性完成且零泄漏
    many_open_only = "{" * 4096
    start_only = time.perf_counter()
    assert redact_write_text(many_open_only) == many_open_only
    assert (time.perf_counter() - start_only) < 0.5

    many_open_sensitive = '{"confirm_token": ' + ("{" * 4096) + '"a": "reviewSecret"'
    start_sensitive = time.perf_counter()
    redacted_many = redact_write_text(many_open_sensitive)
    elapsed_sensitive = time.perf_counter() - start_sensitive

    assert elapsed_sensitive < 0.5, f"大量未闭合括号脱敏耗时异常: {elapsed_sensitive:.4f}s"
    assert "reviewSecret" not in redacted_many
    assert redacted_many == f'{{"confirm_token": "{REDACTED_PLACEHOLDER}"'


def test_layer2_write_faults_unclosed_quoted_sensitive_value_zero_leak() -> None:
    """回归第 10 轮阻塞：双/单引号未闭合敏感值（文本与字典叶子及多行续扫）保守遮盖至行尾且零泄漏。"""
    # 双引号与单引号未闭合敏感值（纯文本）
    dq_unclosed = 'log: {"confirm_token": "reviewSecret'
    redacted_dq = redact_write_text(dq_unclosed)
    assert "reviewSecret" not in redacted_dq
    assert f'"{REDACTED_PLACEHOLDER}"' in redacted_dq
    assert redacted_dq == f'log: {{"confirm_token": "{REDACTED_PLACEHOLDER}"'

    sq_unclosed = "log: {'confirm_token': 'reviewSecret"
    redacted_sq = redact_write_text(sq_unclosed)
    assert "reviewSecret" not in redacted_sq
    assert f"'{REDACTED_PLACEHOLDER}'" in redacted_sq
    assert redacted_sq == f"log: {{'confirm_token': '{REDACTED_PLACEHOLDER}'"

    # 结构化字典字符串叶子同样零泄漏
    redacted_data_dq = redact_write_data({"msg": dq_unclosed})
    assert "reviewSecret" not in redacted_data_dq["msg"]
    assert f'"{REDACTED_PLACEHOLDER}"' in redacted_data_dq["msg"]
    assert redacted_data_dq["msg"] == redacted_dq

    redacted_data_sq = redact_write_data({"msg": sq_unclosed})
    assert "reviewSecret" not in redacted_data_sq["msg"]
    assert f"'{REDACTED_PLACEHOLDER}'" in redacted_data_sq["msg"]
    assert redacted_data_sq["msg"] == redacted_sq

    # 未闭合敏感值后换行跟正常内容：仅遮盖至当前行尾并保留后续正常字段
    multiline_keep = 'log: {"confirm_token": "reviewSecret\nkeep=5'
    redacted_keep = redact_write_text(multiline_keep)
    assert "reviewSecret" not in redacted_keep
    assert "keep=5" in redacted_keep
    assert redacted_keep == f'log: {{"confirm_token": "{REDACTED_PLACEHOLDER}"\nkeep=5'

    multiline_crlf_keep = "log: {'confirm_token': 'reviewSecret\r\nkeep=5"
    redacted_crlf_keep = redact_write_text(multiline_crlf_keep)
    assert "reviewSecret" not in redacted_crlf_keep
    assert "keep=5" in redacted_crlf_keep
    assert redacted_crlf_keep == f"log: {{'confirm_token': '{REDACTED_PLACEHOLDER}'\r\nkeep=5"

    # 未闭合敏感值后换行跟第二个敏感键：后续行继续扫描且均无泄密
    multiline_two_secrets = 'log: {"confirm_token": "reviewSecret\napi_key="secondSecret"'
    redacted_two = redact_write_text(multiline_two_secrets)
    assert "reviewSecret" not in redacted_two
    assert "secondSecret" not in redacted_two
    assert redacted_two == (
        f'log: {{"confirm_token": "{REDACTED_PLACEHOLDER}"\n'
        f'api_key="{REDACTED_PLACEHOLDER}"'
    )


def test_layer2_write_faults_nested_json_string_and_array_element_redaction_parity() -> None:
    """回归第 7 轮阻塞 1/2：非敏感键双引号 JSON 串值与 JSON 数组字符串元素先解码再脱敏再重编码，与结构化 100% 一致。"""
    # 复现反例 A：非敏感键值为转义后的嵌套 JSON 对象字符串
    raw_nested_json = json.dumps({"note": '{"confirm_token":{"a":"reviewSecret"}}', "keep": 5})
    redacted_nested_json = redact_write_text(raw_nested_json)
    assert "reviewSecret" not in redacted_nested_json
    parsed_nested_json = json.loads(redacted_nested_json)
    assert parsed_nested_json == redact_write_data(json.loads(raw_nested_json))
    assert parsed_nested_json["keep"] == 5

    # 复现反例 B：非敏感键值为含转义引号的平衡容器内联键值 + 同串尾随字段
    raw_inline_container = json.dumps({"note": 'confirm_token={"a":"reviewSecret"} keep=5', "keep": 5})
    redacted_inline_container = redact_write_text(raw_inline_container)
    assert "reviewSecret" not in redacted_inline_container
    parsed_inline_container = json.loads(redacted_inline_container)
    assert parsed_inline_container == redact_write_data(json.loads(raw_inline_container))
    assert parsed_inline_container["note"] == f"confirm_token={REDACTED_PLACEHOLDER} keep=5"
    assert parsed_inline_container["keep"] == 5

    # 复现反例 C：JSON 数组中的多个字符串元素（混合内联容器与嵌套 JSON 串），外层结构与后续字段毫发无损
    raw_array_payload = json.dumps(
        {
            "note": [
                'confirm_token={"a":"reviewSecret"} keep=5',
                '{"api_key":"topSecret"}',
            ],
            "keep": 5,
        }
    )
    redacted_array_payload = redact_write_text(raw_array_payload)
    assert "reviewSecret" not in redacted_array_payload
    assert "topSecret" not in redacted_array_payload
    parsed_array_payload = json.loads(redacted_array_payload)
    assert parsed_array_payload == redact_write_data(json.loads(raw_array_payload))
    assert parsed_array_payload["keep"] == 5
    assert parsed_array_payload["note"][0] == f"confirm_token={REDACTED_PLACEHOLDER} keep=5"
    assert json.loads(parsed_array_payload["note"][1]) == {"api_key": REDACTED_PLACEHOLDER}

    # 变体验证：单引号值与单引号数组元素（含转义单引号与英文缩写 don't）、嵌套键形态、以及 40 万未闭合 `{` 线性耗时
    sq_note = "note='confirm_token={\\'a\\':\\'reviewSecret\\'} keep=5' keep=5"
    redacted_sq_note = redact_write_text(sq_note)
    assert "reviewSecret" not in redacted_sq_note
    assert redacted_sq_note == f"note='confirm_token={REDACTED_PLACEHOLDER} keep=5' keep=5"

    sq_array = "items=['confirm_token={\"a\":\"reviewSecret\"} keep=5', 'don\\'t touch'] keep=5"
    redacted_sq_array = redact_write_text(sq_array)
    assert "reviewSecret" not in redacted_sq_array
    assert f"'confirm_token={REDACTED_PLACEHOLDER} keep=5'" in redacted_sq_array
    assert "'don\\'t touch'" in redacted_sq_array
    assert redacted_sq_array.endswith("keep=5")

    contraction_text = "don't leak confirm_token=reviewSecret keep=5"
    redacted_contraction = redact_write_text(contraction_text)
    assert "reviewSecret" not in redacted_contraction
    assert redacted_contraction == f"don't leak confirm_token={REDACTED_PLACEHOLDER} keep=5"

    nested_key_text = 'msg: "sessionToken": "secretVal" keep=5'
    redacted_nested_key = redact_write_text(nested_key_text)
    assert "secretVal" not in redacted_nested_key
    assert redacted_nested_key == f'msg: "sessionToken": "{REDACTED_PLACEHOLDER}" keep=5'

    huge_unclosed = '{"confirm_token": ' + ("{" * 400_000) + '"a": "reviewSecret"'
    start_huge = time.perf_counter()
    redacted_huge = redact_write_text(huge_unclosed)
    elapsed_huge = time.perf_counter() - start_huge
    assert elapsed_huge < 1.0, f"40 万未闭合括号脱敏耗时异常: {elapsed_huge:.4f}s"
    assert "reviewSecret" not in redacted_huge
    assert redacted_huge == f'{{"confirm_token": "{REDACTED_PLACEHOLDER}"'


def test_layer2_write_faults_quoted_http_header_redaction_and_mixed_log_parity() -> None:
    """回归第 8 轮阻塞 1：JSON 字符串与数组元素内 `Cookie:` 等 HTTP 敏感头及混排日志均完整脱敏且双路径一致。"""
    raw_scalar_cookie = json.dumps({"note": "Cookie: a=demo; b=reviewSecret", "keep": 5})
    raw_array_cookie = json.dumps({"note": ["Cookie: a=demo; b=reviewSecret"], "keep": 5})

    for raw in (raw_scalar_cookie, raw_array_cookie):
        redacted_text = redact_write_text(raw)
        expected_data = redact_write_data(json.loads(raw))
        assert "reviewSecret" not in redacted_text
        assert "a=demo" not in redacted_text
        parsed = json.loads(redacted_text)
        assert parsed["keep"] == 5
        assert parsed == expected_data

        # 混排前缀（非纯 JSON）走线性文本扫描 + 引号内统一纯文本管线，同样完整脱敏且保持内嵌 JSON 合法
        prefixed = f"log: {raw}"
        redacted_prefixed = redact_write_text(prefixed)
        assert redacted_prefixed.startswith("log: ")
        assert "reviewSecret" not in redacted_prefixed
        assert "a=demo" not in redacted_prefixed
        parsed_prefixed = json.loads(redacted_prefixed[len("log: ") :])
        assert parsed_prefixed["keep"] == 5
        assert parsed_prefixed == expected_data

    # 重复键与非标准 JSON 常量（NaN）安全回退文本扫描：不静默丢键且完整脱敏
    dup_key_json = '{"confirm_token": "firstSecret", "confirm_token": "secondSecret", "keep": 5}'
    redacted_dup = redact_write_text(dup_key_json)
    assert "firstSecret" not in redacted_dup
    assert "secondSecret" not in redacted_dup
    assert redacted_dup.count(REDACTED_PLACEHOLDER) == 2

    nan_json = '{"note": "Cookie: a=demo; b=reviewSecret", "val": NaN, "keep": 5}'
    redacted_nan = redact_write_text(nan_json)
    assert "reviewSecret" not in redacted_nan
    assert '"keep": 5' in redacted_nan

    # 回归第 9 轮阻塞 2：原文无明文 `:`/`=` 但引号字面量内含转义 `\u003a`/`\u003d` 的混排日志仍须完整解码脱敏
    escaped_cookie_log = r'[INFO] ["Cookie\u003a a\u003ddemo; b\u003dreviewSecret", 5]'
    redacted_escaped_log = redact_write_text(escaped_cookie_log)
    assert redacted_escaped_log.startswith("[INFO] ")
    assert "reviewSecret" not in redacted_escaped_log
    assert "a=demo" not in redacted_escaped_log
    parsed_escaped_array = json.loads(redacted_escaped_log[len("[INFO] ") :])
    assert parsed_escaped_array[1] == 5
    assert parsed_escaped_array == redact_write_data(["Cookie: a=demo; b=reviewSecret", 5])

    # 非敏感含引号且无 `:`/`=` 的转义字符串应原样保留，不发生无谓重编码
    benign_escaped_log = r'[INFO] ["hello\u0020world", 5]'
    assert redact_write_text(benign_escaped_log) == benign_escaped_log


def test_layer2_write_faults_deep_nested_json_and_single_quote_fail_closed() -> None:
    """回归第 8 轮阻塞 2：4 层嵌套精确脱敏、10 层超深嵌套双路径 Fail-Closed 一致，以及单引号超深 Fail-Closed。"""
    base = 'confirm_token={"a":"reviewSecret"} keep=5'

    # 1. 连续 4 次嵌套：未超上限，精确脱敏且双路径 100% 恒等
    s4 = base
    for _ in range(4):
        s4 = json.dumps({"note": s4})
    raw4 = json.dumps({"note": s4, "keep": 5})

    redacted_text_4 = redact_write_text(raw4)
    expected_data_4 = redact_write_data(json.loads(raw4))
    assert "reviewSecret" not in redacted_text_4
    parsed_4 = json.loads(redacted_text_4)
    assert parsed_4 == expected_data_4
    assert parsed_4["keep"] == 5

    # 解包 4 层确认最内层精确保留 `confirm_token=[REDACTED] keep=5`
    inner_4: Any = parsed_4["note"]
    for _ in range(4):
        inner_4 = json.loads(inner_4)["note"]
    assert inner_4 == f"confirm_token={REDACTED_PLACEHOLDER} keep=5"

    # 混排前缀 4 层嵌套同样精确脱敏且内嵌 JSON 合法
    prefixed_4 = f"log: {raw4}"
    redacted_prefixed_4 = redact_write_text(prefixed_4)
    assert redacted_prefixed_4.startswith("log: ")
    assert "reviewSecret" not in redacted_prefixed_4
    parsed_prefixed_4 = json.loads(redacted_prefixed_4[len("log: ") :])
    assert parsed_prefixed_4["keep"] == 5
    assert parsed_prefixed_4 == expected_data_4

    # 2. 连续 10 次嵌套（超过深度上限 8）：结构化、纯 JSON、混排前缀三条路径在完全同一层 Fail-Closed 且完全相等
    def _unwrap_json_note_depth(note_value: str) -> int:
        """逐层解包 JSON 包装的 `{"note": ...}`，返回命中 `REDACTED_PLACEHOLDER` 时的解包层数。"""
        cur: Any = note_value
        depth_hits = 0
        while isinstance(cur, str) and cur != REDACTED_PLACEHOLDER:
            cur = json.loads(cur)["note"]
            depth_hits += 1
        assert cur == REDACTED_PLACEHOLDER
        return depth_hits

    def _unwrap_single_quoted_note_depth(note_value: str) -> int:
        """逐层解包单引号包装的 `{'note': '...'}`，返回命中 `REDACTED_PLACEHOLDER` 时的解包层数。"""
        cur = note_value
        depth_hits = 0
        while cur != REDACTED_PLACEHOLDER:
            assert cur.startswith("{'note': '") and cur.endswith("'}")
            inner_escaped = cur[len("{'note': '") : -len("'}")]
            # 按单引号字面量解码规则还原一层转义
            decoded_parts: list[str] = []
            idx = 0
            while idx < len(inner_escaped):
                if inner_escaped[idx] == "\\" and idx + 1 < len(inner_escaped):
                    decoded_parts.append(inner_escaped[idx + 1])
                    idx += 2
                else:
                    decoded_parts.append(inner_escaped[idx])
                    idx += 1
            cur = "".join(decoded_parts)
            depth_hits += 1
        return depth_hits

    s10 = base
    for _ in range(10):
        s10 = json.dumps({"note": s10})

    # 2a. 1 层容器 `{"note": s10, "keep": 5}` 与 2 层容器 `{"outer": {"note": s10}, "keep": 5}` 三路径严格对齐
    for container_payload, extract_note in (
        ({"note": s10, "keep": 5}, lambda obj: obj["note"]),
        ({"outer": {"note": s10}, "keep": 5}, lambda obj: obj["outer"]["note"]),
    ):
        raw10 = json.dumps(container_payload)
        expected_data_10 = redact_write_data(json.loads(raw10))
        redacted_text_10 = redact_write_text(raw10)
        redacted_prefixed_10 = redact_write_text(f"log: {raw10}")

        assert redacted_prefixed_10.startswith("log: ")
        assert "reviewSecret" not in str(expected_data_10)
        assert "reviewSecret" not in redacted_text_10
        assert "reviewSecret" not in redacted_prefixed_10

        parsed_10 = json.loads(redacted_text_10)
        parsed_prefixed_10 = json.loads(redacted_prefixed_10[len("log: ") :])
        assert parsed_10["keep"] == 5
        assert parsed_prefixed_10["keep"] == 5
        assert parsed_10 == expected_data_10
        assert parsed_prefixed_10 == expected_data_10

        depth_data = _unwrap_json_note_depth(extract_note(expected_data_10))
        depth_json = _unwrap_json_note_depth(extract_note(parsed_10))
        depth_prefixed = _unwrap_json_note_depth(extract_note(parsed_prefixed_10))
        assert depth_data == depth_json == depth_prefixed == 8

    # 3. 单引号 10 层超深嵌套：结构化、纯 JSON、混排前缀三路径同层（第 8 层）Fail-Closed 且完全相等
    sq_nested = "confirm_token={'a':'reviewSecret'} keep=5"
    for _ in range(10):
        escaped = sq_nested.replace("\\", "\\\\").replace("'", "\\'")
        sq_nested = f"{{'note': '{escaped}'}}"

    raw_sq10 = json.dumps({"note": sq_nested, "keep": 5})
    expected_sq_data = redact_write_data(json.loads(raw_sq10))
    redacted_sq_json = redact_write_text(raw_sq10)
    redacted_sq_prefixed = redact_write_text(f"log: {raw_sq10}")

    assert redacted_sq_prefixed.startswith("log: ")
    assert "reviewSecret" not in str(expected_sq_data)
    assert "reviewSecret" not in redacted_sq_json
    assert "reviewSecret" not in redacted_sq_prefixed

    parsed_sq_json = json.loads(redacted_sq_json)
    parsed_sq_prefixed = json.loads(redacted_sq_prefixed[len("log: ") :])
    assert parsed_sq_json["keep"] == 5
    assert parsed_sq_prefixed["keep"] == 5
    assert parsed_sq_json == expected_sq_data
    assert parsed_sq_prefixed == expected_sq_data

    sq_depth_data = _unwrap_single_quoted_note_depth(expected_sq_data["note"])
    sq_depth_json = _unwrap_single_quoted_note_depth(parsed_sq_json["note"])
    sq_depth_prefixed = _unwrap_single_quoted_note_depth(parsed_sq_prefixed["note"])
    assert sq_depth_data == sq_depth_json == sq_depth_prefixed == 8

    # 裸单引号键值对超深嵌套文本同样在第 8 层 Fail-Closed 且外层结构完整保留
    outer_sq = f"note='{sq_nested.replace(chr(92), chr(92) * 2).replace(chr(39), chr(92) + chr(39))}' keep=5"
    redacted_sq_deep = redact_write_text(outer_sq)
    assert "reviewSecret" not in redacted_sq_deep
    assert redacted_sq_deep.startswith("note='")
    assert redacted_sq_deep.endswith("' keep=5")
    assert REDACTED_PLACEHOLDER in redacted_sq_deep


def test_layer2_write_faults_cr_lf_crlf_http_header_and_quoted_header_redaction() -> None:
    """回归第 11 轮阻塞 1/2：单独 CR/LF/CRLF 换行后的 HTTP 敏感头整行脱敏，且带引号/未闭合头值保留引号类型。"""
    # 1. 单独 CR、LF、CRLF 三种换行下：首行未闭合敏感值 + 次行 HTTP Cookie 敏感头 + 尾行正常字段
    for sep in ("\r", "\n", "\r\n"):
        sample = f'log: {{"confirm_token": "reviewSecret{sep}Cookie: a=demo; b=secondSecret{sep}keep=5'
        expected = (
            f'log: {{"confirm_token": "{REDACTED_PLACEHOLDER}"{sep}'
            f'Cookie: {REDACTED_PLACEHOLDER}{sep}'
            f'keep=5'
        )
        redacted_text = redact_write_text(sample)
        redacted_data = redact_write_data({"msg": sample})

        for out in (redacted_text, redacted_data["msg"]):
            assert "reviewSecret" not in out
            assert "secondSecret" not in out
            assert "a=demo" not in out
            assert out.endswith(f"{sep}keep=5")
            assert out == expected

    # 2. 未闭合或带引号的 HTTP 敏感头值：保留原双引号/单引号并补齐闭合引号，且遮盖整行余下内容、保留下一行
    quoted_cases = (
        (
            'Authorization: "reviewSecret\nkeep=5',
            f'Authorization: "{REDACTED_PLACEHOLDER}"\nkeep=5',
            ("reviewSecret",),
        ),
        (
            "Cookie: 'a=demo; b=reviewSecret\rkeep=5",
            f"Cookie: '{REDACTED_PLACEHOLDER}'\rkeep=5",
            ("a=demo", "reviewSecret"),
        ),
        (
            'Authorization: "Bearer reviewSecret"; extra=secondSecret\r\nkeep=5',
            f'Authorization: "{REDACTED_PLACEHOLDER}"\r\nkeep=5',
            ("reviewSecret", "secondSecret", "extra="),
        ),
    )
    for raw_header, expected_header, forbidden_tokens in quoted_cases:
        redacted_text = redact_write_text(raw_header)
        redacted_data = redact_write_data({"msg": raw_header})

        for out in (redacted_text, redacted_data["msg"]):
            for secret in forbidden_tokens:
                assert secret not in out
            assert out == expected_header


def test_layer2_write_faults_empty_header_and_bare_key_do_not_swallow_next_line() -> None:
    """回归第 12 轮阻塞：空/纯空白敏感头与无引号裸键在 LF/CR/CRLF 下绝不跨行吞掉下一行正常内容。"""
    # 1. 空值与纯空白值敏感头/裸键 + 三种换行（\n、\r、\r\n）+ 下一行正常字段：原样保留
    preserved_cases = (
        "Authorization:",
        "Authorization:   ",
        "Cookie:\t ",
        "Authorization:\nkeep=5",
        "Authorization:   \rkeep=5",
        "Authorization:\t\r\nkeep=5",
        "Cookie:\t \r\nkeep=5",
        "confirm_token:\nkeep=5",
        "api_key=\rkeep=5",
        "api_key:   \r\nkeep=5",
    )
    for sample in preserved_cases:
        redacted_text = redact_write_text(sample)
        redacted_data = redact_write_data({"msg": sample})
        assert redacted_text == sample
        assert redacted_data["msg"] == sample

    # 2. 空值/纯空白敏感头后紧跟另一敏感头或敏感键：空头原样保留，下一行敏感内容正常脱敏，尾行完整保留
    for sep in ("\n", "\r", "\r\n"):
        nested_header = f"Authorization:{sep}Cookie: a=demo; b=secondSecret{sep}keep=5"
        expected_nested_header = f"Authorization:{sep}Cookie: {REDACTED_PLACEHOLDER}{sep}keep=5"
        for out in (redact_write_text(nested_header), redact_write_data({"msg": nested_header})["msg"]):
            assert "a=demo" not in out
            assert "secondSecret" not in out
            assert out == expected_nested_header

        nested_bare_key = f"Authorization:   {sep}confirm_token=secondSecret{sep}keep=5"
        expected_nested_bare_key = f"Authorization:   {sep}confirm_token={REDACTED_PLACEHOLDER}{sep}keep=5"
        for out in (redact_write_text(nested_bare_key), redact_write_data({"msg": nested_bare_key})["msg"]):
            assert "secondSecret" not in out
            assert out == expected_nested_bare_key

    # 3. 确认带引号键（双引号 JSON / 单引号字典字面量）冒号前后换行仍正常跨行脱敏，不回归
    dq_multiline = 'log: {"Authorization"\n:\r\n"reviewSecret", "keep": 5}'
    redacted_dq = redact_write_text(dq_multiline)
    assert "reviewSecret" not in redacted_dq
    assert redacted_dq == f'log: {{"Authorization"\n:\r\n"{REDACTED_PLACEHOLDER}", "keep": 5}}'

    sq_multiline = "log: {'confirm_token'\r\n:\n'reviewSecret', 'keep': 5}"
    redacted_sq = redact_write_text(sq_multiline)
    assert "reviewSecret" not in redacted_sq
    assert redacted_sq == f"log: {{'confirm_token'\r\n:\n'{REDACTED_PLACEHOLDER}', 'keep': 5}}"


def test_layer2_write_faults_normalize_write_fault_preserves_multiline_empty_headers_without_ports_reredact() -> None:
    """回归第 13 轮阻塞：`normalize_write_fault` 构造故障时不被封版 `ports` 跨行正则二次误改写，且真凭据仍全量脱敏。"""
    # 1. 空值/纯空白敏感头 + LF / CR / CRLF：message、details、fault 与 to_dict() 全部原样保留下一行 keep=5
    preserved_samples = (
        "Authorization:\nkeep=5",
        "Authorization:\rkeep=5",
        "Authorization:\r\nkeep=5",
        "Authorization:   \rkeep=5",
        "Cookie:\t \r\nkeep=5",
    )
    for sample in preserved_samples:
        fault = normalize_write_fault(
            RuntimeError(sample),
            tool_name="execute_unit_step",
            confirmation_sent=False,
            default_code="WRITE_FAULT",
            default_message="default",
            details={"msg": sample},
        )
        expected_message = f"default：{sample}"
        assert isinstance(fault, GameAdapterFaultError)
        assert fault.code == "WRITE_FAULT"
        assert fault.message == expected_message
        assert fault.fault.message == expected_message
        assert fault.details["msg"] == sample
        assert fault.fault.details["msg"] == sample
        assert REDACTED_PLACEHOLDER not in fault.message
        assert REDACTED_PLACEHOLDER not in fault.details["msg"]

        snapshot = fault.to_dict()
        assert snapshot["error_type"] == "GameAdapterFaultError"
        assert snapshot["message"] == expected_message
        assert snapshot["details"]["msg"] == sample
        assert snapshot["fault"]["message"] == expected_message
        assert snapshot["fault"]["details"]["msg"] == sample

        # 再次经过 normalize_write_fault 包装（confirmation_sent 单调升级）仍不发生跨行误改写
        rewrapped = normalize_write_fault(
            fault,
            tool_name="execute_unit_step",
            confirmation_sent=True,
            default_code="FALLBACK",
            default_message="fallback",
        )
        assert rewrapped.confirmation_sent is True
        assert rewrapped.retryable is False
        assert rewrapped.message == expected_message
        assert rewrapped.details["msg"] == sample
        assert rewrapped.to_dict()["message"] == expected_message
        assert rewrapped.to_dict()["details"]["msg"] == sample

    # 2. 真实含凭据的多行异常与 details 仍完整脱敏且精确保留下一行 keep=5
    cred_fault = normalize_write_fault(
        RuntimeError("Authorization: Bearer secret123\nkeep=5"),
        tool_name="execute_unit_step",
        confirmation_sent=False,
        default_code="WRITE_CRED_TEST",
        default_message="default",
        details={"msg": "Cookie: a=demo; b=secret456\rkeep=5"},
    )
    assert "secret123" not in cred_fault.message
    assert "secret456" not in cred_fault.details["msg"]
    assert "a=demo" not in cred_fault.details["msg"]
    assert cred_fault.message == f"default：Authorization: {REDACTED_PLACEHOLDER}\nkeep=5"
    assert cred_fault.details["msg"] == f"Cookie: {REDACTED_PLACEHOLDER}\rkeep=5"
    cred_snapshot = cred_fault.to_dict()
    assert cred_snapshot["message"] == cred_fault.message
    assert cred_snapshot["details"]["msg"] == cred_fault.details["msg"]
    assert cred_snapshot["fault"]["message"] == cred_fault.message
    assert cred_snapshot["fault"]["details"]["msg"] == cred_fault.details["msg"]

    # 3. 核验 validate_confirm_required_outcome 与 validate_strict_write_ok_outcome 故障路径契约与短词脱敏保持一致
    bad_confirm = McpToolCallOutcome(
        kind=McpOutcomeKind.CONFIRM_REQUIRED,
        tool_name="other_tool",
        raw_payload=_make_confirm_payload(tool_name="R"),
        confirm_required=ConfirmRequiredDTO.model_validate(_make_confirm_payload(tool_name="R")),
    )
    with pytest.raises(GameAdapterFaultError) as confirm_exc:
        validate_confirm_required_outcome(bad_confirm, expected_tool="R", secret_values=iter(["R"]))
    assert confirm_exc.value.fault.tool_name == REDACTED_PLACEHOLDER
    assert confirm_exc.value.confirmation_sent is False
    assert confirm_exc.value.retryable is False
    assert confirm_exc.value.to_dict()["error_type"] == "GameAdapterFaultError"

    bad_ok = McpToolCallOutcome(
        kind=McpOutcomeKind.OK,
        tool_name="other_tool",
        raw_payload={"executed": True},
        model=ActionExecutionResultDTO(executed=True),
    )
    with pytest.raises(GameAdapterFaultError) as ok_exc:
        validate_strict_write_ok_outcome(
            bad_ok,
            expected_tool="R",
            expected_model=ActionExecutionResultDTO,
            confirmation_sent=True,
            secret_values=iter(["R"]),
        )
    assert ok_exc.value.fault.tool_name == REDACTED_PLACEHOLDER
    assert ok_exc.value.confirmation_sent is True
    assert ok_exc.value.retryable is False
    assert ok_exc.value.to_dict()["error_type"] == "GameAdapterFaultError"



