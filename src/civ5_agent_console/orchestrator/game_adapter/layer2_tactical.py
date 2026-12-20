"""确定性 A 同步委托与单单位战术候选 / 路径预演查询（Layer 2）。

模块职责：
    面向 `DeterministicGamePort` 的 A 路同步与战术只读查询子域，组合共享 `AdapterState`
    提供：
    1. `validate_target_coords`：严格前置校验批量路径预演目标坐标序列（上限 16 个、
       仅接受二元整数元组，拦截布尔、浮点、非序列与映射）；
    2. `TacticalQueryOperations.sync_turn_context`：直接委托 `AdapterState.synchronize`
       并原样交付 `TurnSyncContextDTO`；
    3. `TacticalQueryOperations.get_tactical_candidates`：在共享操作锁内完成参数前拒、
       短码/语义串/原生编号解析、缓存存活复核、`get_unit_context_and_candidates` 与可选
       `preview_unit_path` 严格协议核验，输出脱耦的 `UnitTacticalSnapshotDTO`。

依赖红线：
    禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
    civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
    裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
    禁止动态导入、直接写入标准输出及直接依赖 PIL。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from typing import Any

from pydantic import ValidationError

from civ5_agent_console.orchestrator.ports import GameAdapterFaultError
from civ5_agent_console.schemas.game_state import UnitTacticalContextDTO
from civ5_agent_console.schemas.orchestrator import (
    ShortCodeEntityKindEnum as Kind,
    TurnSyncContextDTO,
    UnitTacticalSnapshotDTO,
)
from civ5_agent_console.schemas.world_map import PreviewUnitPathResultDTO

from .layer2_entities import resolve_target
from .layer2_state import AdapterState
from .layer2_write_faults import collect_state_secrets, redact_write_data, redact_write_text
from .perception import TurnPerceptionCache
from .protocol import McpOutcomeKind, McpToolCallOutcome, build_adapter_fault_error
from .short_codes import EntityKey

MAX_TACTICAL_PREVIEW_TARGETS: int = 16
"""单次 `get_tactical_candidates` 允许批量预演的最大目标坐标数量（对齐 M2 契约上限）。"""

_MAX_PURE_JSON_DEPTH: int = 128
"""原始 JSON 载荷显式栈校验允许的最大容器嵌套深度，防止超深嵌套触发递归溢出。"""

_GET_UNIT_CONTEXT_TOOL: str = "get_unit_context_and_candidates"
_PREVIEW_UNIT_PATH_TOOL: str = "preview_unit_path"
_UNIT_CONTEXT_REQUIRED_KEYS: frozenset[str] = frozenset(
    {"unit", "surrounding_tiles", "candidate_actions"}
)
_PATH_PREVIEW_REQUIRED_KEYS: frozenset[str] = frozenset({"unit_id", "results"})
_PATH_RESULT_ITEM_REQUIRED_KEYS: frozenset[str] = frozenset(
    {"target_x", "target_y", "destination_visibility", "reachability"}
)


def validate_target_coords(target_coords: Sequence[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    """严格校验批量路径预演目标坐标序列，合法时返回不可变坐标元组。

    做什么：
        1. 拒绝非 `Sequence` 以及 `str`/`bytes`/`bytearray`/`Mapping`；
        2. 拒绝声明长度超过 `MAX_TACTICAL_PREVIEW_TARGETS`（16），并在遍历时实时计数，
           防止自定义 `Sequence` 谎报 `__len__` 绕过数量上限；
        3. 逐项校验元素必须为长度为 2 的原生 `tuple`，且两坐标分量严格满足 `type(v) is int`。

    为什么这么做：
        在发出任何 MCP 请求之前拦截非法结构、超量批次（含伪造 `__len__`）及
        `bool`/`float`/`int` 子类伪装，防止把畸形参数下发至底层工具或触发宽松类型转换。
    """
    if isinstance(target_coords, (str, bytes, bytearray, Mapping)) or not isinstance(
        target_coords, Sequence
    ):
        raise ValueError("target_coords 必须为二元坐标元组序列")
    if len(target_coords) > MAX_TACTICAL_PREVIEW_TARGETS:
        raise ValueError(f"target_coords 目标数量不能超过 {MAX_TACTICAL_PREVIEW_TARGETS}")

    validated: list[tuple[int, int]] = []
    for index, item in enumerate(target_coords):
        if index >= MAX_TACTICAL_PREVIEW_TARGETS:
            raise ValueError(f"target_coords 目标数量不能超过 {MAX_TACTICAL_PREVIEW_TARGETS}")
        if type(item) is not tuple or len(item) != 2:
            raise ValueError(f"target_coords[{index}] 必须为长度为 2 的 tuple")
        coord_x, coord_y = item
        if type(coord_x) is not int or type(coord_y) is not int:
            raise ValueError(f"target_coords[{index}] 坐标分量必须严格为 int")
        validated.append((coord_x, coord_y))
    return tuple(validated)


def _validate_unit_ref(unit_ref: str | int) -> str | int:
    """前置校验单位引用必须严格为纯净整数或非空无空白字符串，拦截布尔值与非法类型。"""
    if type(unit_ref) is int:
        return unit_ref
    if type(unit_ref) is str:
        if not unit_ref or any(ch.isspace() for ch in unit_ref):
            raise ValueError("unit_ref 字符串不能为空或包含空白字符")
        return unit_ref
    raise ValueError("unit_ref 必须为非空无空白字符串或整数 ID")


def _ensure_unit_alive_in_cache(
    cache: TurnPerceptionCache,
    owner_id: int,
    unit_id: int,
) -> None:
    """复核当前感知缓存的观察列表与回合概览中该己方单位均唯一存在且存活。"""
    key = EntityKey(Kind.OUR_UNIT, owner_id, unit_id)
    obs_matches = [obs for obs in cache.observations if obs.key == key]
    if len(obs_matches) != 1 or obs_matches[0].hp is None or obs_matches[0].hp <= 0:
        raise ValueError("当前视野观察中不存在该存活己方单位")
    overview_matches = [unit for unit in cache.overview.our_units if unit.unit_id == unit_id]
    if len(overview_matches) != 1 or overview_matches[0].hp <= 0:
        raise ValueError("当前回合概览中不存在该存活己方单位")


def _tactical_fault(
    code: str,
    message: str,
    *,
    tool_name: str,
    secret_values: tuple[str, ...],
    details: dict[str, Any] | None = None,
) -> GameAdapterFaultError:
    """构造不可重试的只读协议故障，统一擦除详情键值和消息中的运行期凭据。"""
    # 动态诊断先完成全部脱敏，固定协议标识使用空凭据集以避免子串碰撞。
    return build_adapter_fault_error(
        code=code,
        message=redact_write_text(message, secret_values=secret_values),
        tool_name=tool_name,
        confirmation_sent=False,
        retryable=False,
        details=redact_write_data(details, secret_values=secret_values),
        secret_values=(),
    )


def _strict_validation_details(exc: Exception) -> dict[str, Any]:
    """保留严格校验的字段位置与错误类型，避免 Pydantic 截断的原始输入进入诊断。"""
    if isinstance(exc, ValidationError):
        return {
            "reason": "ValidationError",
            "errors": [
                {"loc": list(error["loc"]), "type": error["type"]}
                for error in exc.errors(include_input=False, include_context=False, include_url=False)
            ],
        }
    return {"reason": "模型严格校验异常"}


def _ensure_pure_json_payload(value: Any, *, max_depth: int = _MAX_PURE_JSON_DEPTH) -> None:
    """使用显式迭代栈校验原始载荷必须为纯 JSON 兼容结构，消除递归栈溢出并阻断非法对象绕过。

    做什么：
        通过显式入栈/出栈标记遍历 `value` 并维护当前活动祖先容器集合：
        1. 仅允许原生 `dict`（所有键严格满足 `type(k) is str`）、原生 `list`、`str`、
           `int`/`bool`/`None` 以及有限 `float`；
        2. 显式拒绝 `int`/`str`/`dict`/`list`/`float` 的自定义子类、`BaseModel`、`tuple`、
           `set`、非有限浮点（`NaN`/`Inf`）、循环引用以及超过 `max_depth` 的超深嵌套；
        3. 精准区分循环引用与非循环共享子对象，避免误杀合法 JSON 中复用的同引用对象。

    为什么这么做：
        Pydantic v2 的 `model_validate(payload, strict=True)` 在遇到嵌套的已构造
        `BaseModel` 实例（如通过 `model_construct` 构造的非法字段实例）时会直接复用实例
        而跳过字段校验；改用显式迭代栈与深度保护可在反序列化前封堵绕过路径，同时确保
        深层嵌套载荷绝不会抛出未受控的 `RecursionError`。
    """
    active_ids: set[int] = set()
    # 栈项格式：(是否出栈指令, 待校验值或待退出容器 id, 当前嵌套深度, 路径字符串)
    # 以独立布尔标记区分入栈数据与出栈指令，任何外部对象都不可能被误认为出栈哨兵。
    stack: list[tuple[bool, Any, int, str]] = [(False, value, 0, "$")]

    while stack:
        is_exit, current, depth, meta = stack.pop()
        if is_exit:
            active_ids.remove(current)
            continue

        current_type = type(current)
        if (
            current is None
            or current_type is bool
            or current_type is int
            or current_type is str
        ):
            continue

        if current_type is float:
            if not math.isfinite(current):
                raise ValueError(f"原始载荷 {meta} 包含非有限浮点数")
            continue

        if current_type is list:
            obj_id = id(current)
            if obj_id in active_ids:
                raise ValueError(f"原始载荷 {meta} 存在循环引用")
            if depth >= max_depth:
                raise ValueError(f"原始载荷 {meta} 嵌套深度超过上限 {max_depth}")
            active_ids.add(obj_id)
            stack.append((True, obj_id, depth, meta))
            next_depth = depth + 1
            for index in range(len(current) - 1, -1, -1):
                stack.append((False, current[index], next_depth, f"{meta}[{index}]"))
            continue

        if current_type is dict:
            obj_id = id(current)
            if obj_id in active_ids:
                raise ValueError(f"原始载荷 {meta} 存在循环引用")
            if depth >= max_depth:
                raise ValueError(f"原始载荷 {meta} 嵌套深度超过上限 {max_depth}")
            items = list(current.items())
            for key, _ in items:
                if type(key) is not str:
                    # 禁止读取不受信任键对象的 type(key).__name__ / repr / str，
                    # 防止自定义元类或魔术方法在诊断消息构造期间抛异常泄漏。
                    raise ValueError(f"原始载荷 {meta} 包含非原生字符串键")
            active_ids.add(obj_id)
            stack.append((True, obj_id, depth, meta))
            next_depth = depth + 1
            for key, item in reversed(items):
                # 用括号隔开原始键，便于故障出口识别键内的凭据标签。
                stack.append((False, item, next_depth, f"{meta}[{key}]"))
            continue

        # 禁止读取不受信任值的 current_type.__name__ / repr / str，
        # 防止自定义元类或魔术方法在诊断消息构造期间抛异常泄漏。
        raise ValueError(f"原始载荷 {meta} 包含非纯 JSON 类型值")


def _validate_unit_context_outcome(
    reply: McpToolCallOutcome[Any],
    expected_unit_id: int,
    *,
    secret_values: tuple[str, ...],
) -> UnitTacticalContextDTO:
    """严格核验 `get_unit_context_and_candidates` 回包协议、单位一致性与战争迷雾红线。

    做什么：
        验证回包为 `OK`、工具名精确匹配、`raw_payload` 显式携带顶层必填键且为递归纯 JSON
        结构，经 `strict=True` 重建后与 `reply.model` 完全相等；进一步确认返回单位编号一致、
        生命值大于 0，且没有任何非 `VISIBLE`（含 `REVEALED_FOG`）地块泄漏 `enemy_unit`
        或 `friendly_unit_id` 等实时单位字段。

    为什么这么做：
        防止底层受控拒绝、串号、死单位残留、嵌套 `model_construct` 实例绕过、宽松类型转换
        或迷雾泄漏实时敌友单位信息被静默放行至 `Tier3ExecutorNode`，所有异常一律按协议故障
        （`confirmation_sent=False`）快速阻断。
    """
    if (
        not isinstance(reply, McpToolCallOutcome)
        or reply.kind is not McpOutcomeKind.OK
        or reply.tool_name != _GET_UNIT_CONTEXT_TOOL
        or not isinstance(reply.model, UnitTacticalContextDTO)
        or type(reply.raw_payload) is not dict
    ):
        raise _tactical_fault(
            "TACTICAL_CONTEXT_INVALID",
            "单位战术上下文回包状态、工具名或原始载荷顶层结构不合法",
            tool_name=_GET_UNIT_CONTEXT_TOOL,
            secret_values=secret_values,
            details={"outcome_kind": reply.kind if type(reply) is McpToolCallOutcome else None},
        )

    raw_payload = reply.raw_payload
    # 在任何键查找（keys()/in/[]）之前完成纯 JSON 校验：含抛异常 __eq__ 的 str 子类键
    # 会在 dict 键比较时泄漏 RuntimeError，必须先由显式类型校验拦截并转为协议故障。
    try:
        _ensure_pure_json_payload(raw_payload)
    except ValueError as exc:
        raise _tactical_fault(
            "TACTICAL_CONTEXT_NON_JSON_PAYLOAD",
            "单位战术上下文原始载荷包含非纯 JSON 结构",
            tool_name=_GET_UNIT_CONTEXT_TOOL,
            secret_values=secret_values,
            details={"reason": str(exc)},
        ) from None

    if not (_UNIT_CONTEXT_REQUIRED_KEYS <= raw_payload.keys()):
        raise _tactical_fault(
            "TACTICAL_CONTEXT_INVALID",
            "单位战术上下文回包状态、工具名或原始载荷顶层结构不合法",
            tool_name=_GET_UNIT_CONTEXT_TOOL,
            secret_values=secret_values,
            details={"outcome_kind": reply.kind if type(reply) is McpToolCallOutcome else None},
        )

    try:
        checked = UnitTacticalContextDTO.model_validate(raw_payload, strict=True)
    except (ValidationError, TypeError, ValueError, RecursionError) as exc:
        raise _tactical_fault(
            "TACTICAL_CONTEXT_STRICT_FAILED",
            "单位战术上下文原始载荷未通过严格类型核验",
            tool_name=_GET_UNIT_CONTEXT_TOOL,
            secret_values=secret_values,
            details=_strict_validation_details(exc),
        ) from None

    try:
        is_equal = bool(checked == reply.model)
    except Exception:
        is_equal = False
    if not is_equal:
        raise _tactical_fault(
            "TACTICAL_CONTEXT_MISMATCH",
            "单位战术上下文原始载荷与模型不一致",
            tool_name=_GET_UNIT_CONTEXT_TOOL,
            secret_values=secret_values,
        )

    if checked.unit.unit_id != expected_unit_id:
        raise _tactical_fault(
            "TACTICAL_UNIT_ID_MISMATCH",
            "单位战术上下文返回了串号单位",
            tool_name=_GET_UNIT_CONTEXT_TOOL,
            secret_values=secret_values,
            details={"expected_unit_id": expected_unit_id, "actual_unit_id": checked.unit.unit_id},
        )

    if checked.unit.hp <= 0:
        raise _tactical_fault(
            "TACTICAL_UNIT_DEAD",
            "单位战术上下文返回了已阵亡单位",
            tool_name=_GET_UNIT_CONTEXT_TOOL,
            secret_values=secret_values,
            details={"unit_id": expected_unit_id, "hp": checked.unit.hp},
        )

    for tile in checked.surrounding_tiles:
        if tile.visibility != "VISIBLE":
            leaked_fields: list[str] = []
            if tile.enemy_unit is not None:
                leaked_fields.append("enemy_unit")
            if tile.friendly_unit_id is not None:
                leaked_fields.append("friendly_unit_id")
            if leaked_fields:
                raise _tactical_fault(
                    "TACTICAL_FOG_UNIT_LEAK",
                    "非实时可见地块非法泄漏实时单位信息",
                    tool_name=_GET_UNIT_CONTEXT_TOOL,
                    secret_values=secret_values,
                    details={
                        "x": tile.x,
                        "y": tile.y,
                        "visibility": tile.visibility,
                        "leaked_fields": leaked_fields,
                    },
                )

    return checked


def _count_visible_enemies(context: UnitTacticalContextDTO) -> int:
    """按 `(owner_id, enemy_id)` 统计周边实时可见地块中的去重存活敌军数量。"""
    visible_enemy_keys: set[tuple[int, str]] = set()
    for tile in context.surrounding_tiles:
        if tile.visibility != "VISIBLE" or tile.enemy_unit is None:
            continue
        enemy = tile.enemy_unit
        if enemy.enemy_killed or enemy.hp <= 0:
            continue
        visible_enemy_keys.add((enemy.owner_id, enemy.enemy_id))
    return len(visible_enemy_keys)


def _validate_path_preview_outcome(
    reply: McpToolCallOutcome[Any],
    expected_unit_id: int,
    expected_coords: tuple[tuple[int, int], ...],
    *,
    secret_values: tuple[str, ...],
) -> PreviewUnitPathResultDTO:
    """严格核验 `preview_unit_path` 批量回包的顺序、重复项、坐标与协议完整性。

    做什么：
        验证回包为 `OK`、工具名精确匹配、`raw_payload` 显式含 `unit_id`/`results` 且为递归
        纯 JSON 结构、经 `strict=True` 重建后与 `reply.model` 一致、`unit_id` 精确匹配，
        且 `results` 长度、逐下标坐标 `(target_x, target_y)` 以及每项必填原始键均与请求一一对应。

    为什么这么做：
        确保批量路径预演结果保序保重复，阻断截断、多返、重排、串号、嵌套 `model_construct`
        实例绕过或类型宽松伪装，且不替未知/不可达目标估造任何缺失字段。
    """
    if (
        not isinstance(reply, McpToolCallOutcome)
        or reply.kind is not McpOutcomeKind.OK
        or reply.tool_name != _PREVIEW_UNIT_PATH_TOOL
        or not isinstance(reply.model, PreviewUnitPathResultDTO)
        or type(reply.raw_payload) is not dict
    ):
        raise _tactical_fault(
            "PATH_PREVIEW_INVALID",
            "路径预演回包状态、工具名或原始载荷顶层结构不合法",
            tool_name=_PREVIEW_UNIT_PATH_TOOL,
            secret_values=secret_values,
            details={"outcome_kind": reply.kind if type(reply) is McpToolCallOutcome else None},
        )

    raw_payload = reply.raw_payload
    # 在任何键查找（keys()/get()/[]）之前完成纯 JSON 校验：含抛异常 __eq__ 的 str 子类键
    # 会在 dict 键比较时泄漏 RuntimeError，必须先由显式类型校验拦截并转为协议故障。
    try:
        _ensure_pure_json_payload(raw_payload)
    except ValueError as exc:
        raise _tactical_fault(
            "PATH_PREVIEW_NON_JSON_PAYLOAD",
            "路径预演原始载荷包含非纯 JSON 结构",
            tool_name=_PREVIEW_UNIT_PATH_TOOL,
            secret_values=secret_values,
            details={"reason": str(exc)},
        ) from None

    if (
        not (_PATH_PREVIEW_REQUIRED_KEYS <= raw_payload.keys())
        or type(raw_payload.get("results")) is not list
    ):
        raise _tactical_fault(
            "PATH_PREVIEW_INVALID",
            "路径预演回包状态、工具名或原始载荷顶层结构不合法",
            tool_name=_PREVIEW_UNIT_PATH_TOOL,
            secret_values=secret_values,
            details={"outcome_kind": reply.kind if type(reply) is McpToolCallOutcome else None},
        )

    try:
        checked = PreviewUnitPathResultDTO.model_validate(raw_payload, strict=True)
    except (ValidationError, TypeError, ValueError, RecursionError) as exc:
        raise _tactical_fault(
            "PATH_PREVIEW_STRICT_FAILED",
            "路径预演原始载荷未通过严格类型核验",
            tool_name=_PREVIEW_UNIT_PATH_TOOL,
            secret_values=secret_values,
            details=_strict_validation_details(exc),
        ) from None

    try:
        is_equal = bool(checked == reply.model)
    except Exception:
        is_equal = False
    if not is_equal:
        raise _tactical_fault(
            "PATH_PREVIEW_MISMATCH",
            "路径预演原始载荷与模型不一致",
            tool_name=_PREVIEW_UNIT_PATH_TOOL,
            secret_values=secret_values,
        )

    if checked.unit_id != expected_unit_id:
        raise _tactical_fault(
            "PATH_PREVIEW_UNIT_MISMATCH",
            "路径预演返回了串号单位",
            tool_name=_PREVIEW_UNIT_PATH_TOOL,
            secret_values=secret_values,
            details={"expected_unit_id": expected_unit_id, "actual_unit_id": checked.unit_id},
        )

    raw_results = raw_payload["results"]
    if len(checked.results) != len(expected_coords) or len(raw_results) != len(expected_coords):
        raise _tactical_fault(
            "PATH_PREVIEW_COUNT_MISMATCH",
            "路径预演结果数量与请求目标数量不一致",
            tool_name=_PREVIEW_UNIT_PATH_TOOL,
            secret_values=secret_values,
            details={"expected": len(expected_coords), "actual": len(checked.results)},
        )

    for index, (raw_item, item, expected_coord) in enumerate(
        zip(raw_results, checked.results, expected_coords, strict=True)
    ):
        if not isinstance(raw_item, dict) or not (_PATH_RESULT_ITEM_REQUIRED_KEYS <= raw_item.keys()):
            raise _tactical_fault(
                "PATH_PREVIEW_ITEM_INCOMPLETE",
                "路径预演单项原始载荷缺少必填键",
                tool_name=_PREVIEW_UNIT_PATH_TOOL,
                secret_values=secret_values,
                details={"index": index},
            )
        if (item.target_x, item.target_y) != expected_coord:
            raise _tactical_fault(
                "PATH_PREVIEW_COORD_MISMATCH",
                "路径预演结果坐标顺序或数值与请求不匹配",
                tool_name=_PREVIEW_UNIT_PATH_TOOL,
                secret_values=secret_values,
                details={
                    "index": index,
                    "expected": list(expected_coord),
                    "actual": [item.target_x, item.target_y],
                },
            )

    return checked


class TacticalQueryOperations:
    """确定性 A 路回合同步与单单位战术候选/路径预演组合操作类。

    做什么：
        组合共享 `AdapterState`，提供回合态势同步直通委托与单单位战术快照聚合查询，
        与写操作、快照操作共享同一把串行操作锁与短码视野生命周期。
    """

    def __init__(self, state: AdapterState) -> None:
        """校验并保存共享 `AdapterState` 引用，禁止私自创建独立会话。"""
        if not isinstance(state, AdapterState):
            raise TypeError("state 必须为 AdapterState 实例")
        self._state = state

    async def sync_turn_context(
        self,
        game_id_override: str | None = None,
    ) -> TurnSyncContextDTO:
        """委托共享状态执行回合全局态势同步，并原样交付 `TurnSyncContextDTO`。"""
        return await self._state.synchronize(game_id_override)

    async def get_tactical_candidates(
        self,
        unit_ref: str | int,
        *,
        target_coords: Sequence[tuple[int, int]] = (),
    ) -> UnitTacticalSnapshotDTO:
        """拉取指定存活己方单位的战术候选上下文、可见敌军计数及可选路径预演快照。

        做什么：
            1. 在最外层获取共享操作锁（关闭/故障实例快速抛 `GameAdapterFaultError`）；
            2. 本地严格前拒非法 `unit_ref` 与 `target_coords`（零 MCP 下行）；
            3. 校验缓存有效、解析己方存活单位并复核缓存观察与概览一致性（零 MCP 下行）；
            4. 下行拉取并严格核验 `get_unit_context_and_candidates`；
            5. 仅当 `target_coords` 非空时发起单次 `preview_unit_path` 批量调用并逐项核验；
            6. 返回携带独立 JSON 序列化副本的 `UnitTacticalSnapshotDTO`。
        """
        async with self._state.operation():
            _validate_unit_ref(unit_ref)
            coords = validate_target_coords(target_coords)
            cache = self._state.require_cache()
            owner_id = cache.overview.active_player_id
            entry, unit_id = resolve_target(
                self._state,
                unit_ref,
                "UNIT",
                required_kind=Kind.OUR_UNIT,
                owner_id=owner_id,
            )
            _ensure_unit_alive_in_cache(cache, owner_id, unit_id)

            # 同一次只读操作共用会话凭据清单，供两次回包核验的故障诊断脱敏。
            secret_values = collect_state_secrets(self._state)
            context_reply = await self._state.call_tool(
                _GET_UNIT_CONTEXT_TOOL,
                {"unit_id": unit_id},
                expected_model=UnitTacticalContextDTO,
            )
            context = _validate_unit_context_outcome(context_reply, unit_id, secret_values=secret_values)
            visible_enemy_count = _count_visible_enemies(context)
            unit_context_payload = context.model_dump(mode="json")

            path_previews: list[dict[str, Any]] = []
            if coords:
                preview_reply = await self._state.call_tool(
                    _PREVIEW_UNIT_PATH_TOOL,
                    {
                        "unit_id": unit_id,
                        "targets": [{"target_x": coord_x, "target_y": coord_y} for coord_x, coord_y in coords],
                    },
                    expected_model=PreviewUnitPathResultDTO,
                )
                preview = _validate_path_preview_outcome(preview_reply, unit_id, coords, secret_values=secret_values)
                path_previews = [item.model_dump(mode="json") for item in preview.results]

            return UnitTacticalSnapshotDTO(
                unit_ref=unit_ref,
                resolved_unit_id=unit_id,
                short_code=entry.short_code,
                unit_context_payload=unit_context_payload,
                path_previews=path_previews,
                visible_enemy_count=visible_enemy_count,
            )


__all__ = [
    "MAX_TACTICAL_PREVIEW_TARGETS",
    "TacticalQueryOperations",
    "validate_target_coords",
]
