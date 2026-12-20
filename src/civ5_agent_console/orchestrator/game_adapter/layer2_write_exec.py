"""核对原子写入回执、提取实际观测，并编排两阶段确认与单位升级。

依赖红线
禁止导入 `civ5_agent_console.{mcp_server,llm_gateway,cli_console}`、
`civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}`、
裸包 `mcp_server`、`llm_gateway`、`cli_console` 以及 `langgraph`、`textual`。
禁止动态导入、直接写入标准输出或直接依赖 `PIL`。
写通道禁止引入 `HighRiskGrantDTO`，禁止与授权记账或确认预览漂移比对耦合。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel

from civ5_agent_console.schemas.actions import PurchasePlotResultDTO
from civ5_agent_console.schemas.domestic import ChooseGreatPersonResultDTO
from civ5_agent_console.schemas.orchestrator import AtomicGameCommandDTO, CommandExecReceiptDTO

from .layer2_entities import UpgradeSource, prepare_upgrade, record_confirmed_upgrade
from .layer2_state import AdapterState
from .layer2_write_confirm import PostConfirmHook, WriteConfirmationKernel, WriteDispatchRequest
from .layer2_write_faults import (
    WriteOutcomeEvaluator,
    WriteSettlementStatus,
    WriteSettlementVerdict,
    build_rejected_receipt,
    collect_state_secrets,
    make_standard_write_evaluator,
)
from .layer2_write_params_core import CommandPrecheckError, PreparedWriteCommand
from .layer2_write_params_domains import WRITE_COMMAND_ROUTES, prepare_write_command
from .protocol import McpToolCallOutcome


@dataclass(frozen=True, slots=True)
class _ResultContract:
    """登记一路回显及其可空字段，按 Result DTO 保留必备的结算证据。"""

    summary: str
    echoes: tuple[str, ...] = ()
    identifiers: tuple[tuple[str, str | None, str | None], ...] = ()
    nullable_echoes: tuple[str, ...] = ()


_TARGET = ("target_x", "target_y")
_CONTRACTS = MappingProxyType({
    "execute_unit_step": _ResultContract(
        "单位行动已执行", ("action_type", *_TARGET), nullable_echoes=("action_type", *_TARGET),
    ),
    "promote_unit": _ResultContract("单位晋升已执行", ("unit_id",), (
        ("promotion", "promotion_id", "promotion_type"),
    ), nullable_echoes=("promotion_id",)),
    "execute_unit_mission": _ResultContract(
        "单位任务已执行", ("unit_id", "mission_category", *_TARGET), nullable_echoes=_TARGET,
    ),
    "set_city_production": _ResultContract("城市生产已设置", ("city_id", "order_category", "clear_queue"), (
        ("item", None, "item_type"),
    )),
    "purchase_city_asset": _ResultContract("城市购买已完成", ("city_id",)),
    "execute_city_attack": _ResultContract("城市炮击已执行", ("city_id", *_TARGET), nullable_echoes=_TARGET),
    "manage_city_status": _ResultContract("城市状态已调整", ("city_id", "action")),
    "manage_city_citizens": _ResultContract("城市市民配置已调整", ("city_id", "operation")),
    "manage_city_queue_and_buildings": _ResultContract("城市队列或建筑已调整", ("city_id", "operation"), (
        ("building", None, "building_type"),
    ), nullable_echoes=("building_type",)),
    "resolve_city_capture": _ResultContract("城市占领处置已执行", ("city_id", "decision")),
    "set_research_tech": _ResultContract(
        "科技选择已提交", identifiers=(("tech", "tech_id", "tech_type"),), nullable_echoes=("tech_id",),
    ),
    "adopt_policy": _ResultContract("政策采纳已执行", ("target_category",), (
        ("target", "target_id", "target_type"),
    ), nullable_echoes=("target_id",)),
    "found_pantheon": _ResultContract("万神殿已建立", identifiers=(("belief", "belief_id", "belief_type"),)),
    "found_or_enhance_religion": _ResultContract("宗教操作已执行", ("mode",), (
        ("religion", "religion_id", None),
    ), nullable_echoes=("religion_id",)),
    "set_faith_purchase_preference": _ResultContract("信仰购买偏好已设置", ("purchase_type",), (
        ("item", "item_id", "item_type"),
    ), nullable_echoes=("item_type",)),
    "choose_ideology": _ResultContract("意识形态选择已执行", ("is_revolution",), (
        ("ideology", "ideology_branch_id", "ideology_branch_type"),
    ), nullable_echoes=("ideology_branch_id", "ideology_branch_type")),
    "choose_free_great_person": _ResultContract("伟人选择已执行", ("source_kind",), (
        ("unit_type", "unit_id", "unit_type"),
    )),
    "choose_archaeology_action": _ResultContract("考古处置已执行", ("unit_id", "plot_x", "plot_y"), (
        ("choice", "choice_id", "choice_name"),
    )),
    "propose_or_execute_deal": _ResultContract("外交交易已执行", ("target_player_id", "evaluate_mode")),
    "execute_diplomacy_action": _ResultContract("外交行动已执行", ("target_player_id", "action_type")),
    "respond_to_diplo_prompt": _ResultContract(
        "外交弹窗已回应", ("response_action", "target_player_id", "leave_after"), nullable_echoes=("target_player_id",),
    ),
    "execute_city_state_action": _ResultContract("城邦行动已执行", ("minor_player_id", "action_type")),
    "manage_trade_unit": _ResultContract(
        "贸易单位操作已执行", ("unit_id", "operation", *_TARGET), nullable_echoes=_TARGET,
    ),
    "manage_espionage": _ResultContract("间谍行动已执行", (
        "operation", "agent_index", "target_player_id", "target_city_id",
    ), (("tech", "tech_id", "tech_type"),),
        nullable_echoes=("agent_index", "target_player_id", "target_city_id", "tech_id", "tech_type"),
    ),
    "execute_world_congress_action": _ResultContract("世界议会操作已执行", ("operation",)),
    "manage_great_works": _ResultContract("巨作操作已执行", ("operation",)),
})
assert _CONTRACTS.keys() == WRITE_COMMAND_ROUTES.keys()

_DELTA_FIELDS = frozenset({
    "delta_observation", "unit_after", "city_after", "city_summary_after", "founded_city", "founded_city_id",
    "spawned_unit_id", "upgraded_unit_id", "unit_consumed", "unit_died", "new_owner_id", "war_declared",
    "war_declared_target_player_id", "war_declared_target_team_id",
    "gold_before", "gold_after", "gold_delta", "gold_spent", "gold_refunded", "cost_paid",
    "faith_before", "faith_after", "culture_before", "culture_after",
    "influence_before", "influence_after", "influence_delta", "ally_before", "ally_after",
    "level_before", "level_after", "is_promotion_ready_after",
    "order_queue_length", "queue_length_after", "current_production", "turns_left", "building_type",
    "avoid_growth", "no_auto_assign_specialists",
    "current_research_id", "current_research_type", "free_techs_before", "free_techs_after",
    "free_policies_before", "free_policies_after", "next_policy_cost_after",
    "religion_id", "belief_count_before", "belief_count_after", "current_type_after", "current_item_after",
    "ideology_branch_id", "ideology_branch_type", "free_tenets_after", "remaining_before", "remaining_after",
    "is_at_war_before", "is_at_war_after", "open_borders_after", "embassy_after", "deal_snapshot",
    "is_dof_after", "is_denounced_after", "scratch_deal_after", "minor_alive_after",
    "is_protected_after", "unit_spawning_disabled_after", "routes_used_after", "minor_ally_after",
    "remaining_votes_after", "remaining_proposals_after",
})
_NON_BLOCKERS = frozenset({
    "", "NO_BLOCKING", "ENDTURN_BLOCKING_NONE", "END_TURN_BLOCKING_NONE", "UNKNOWN", "NONE",
    "ENDTURN_BLOCKING_UNKNOWN", "NO_BLOCKER", "UNDEFINED", "N/A",
})
_TACTICAL_EMPTY = {"newly_revealed_tiles_count": 0, "newly_spotted_count": 0}


def _match(
    field: str, expected: Any, actual: Any, *, optional: bool = False, identifier: bool = False,
) -> None:
    """以严格类型比对回显，字符串项目标识沿用 M2 的规范化规则。"""
    if optional and actual is None:
        return
    if type(actual) is type(expected):
        if identifier and type(expected) is str:
            actual, expected = actual.strip().upper(), expected.strip().upper()
        if actual == expected:
            return
    raise ValueError(f"写回执的 {field} 与下发命令不一致")


def _validate_domain(prepared: PreparedWriteCommand, model: BaseModel, raw: dict[str, Any]) -> None:
    """核对回显及后置主体，把升级后的新编号交给升级证据链解释。"""
    tool, args = prepared.tool_name, prepared.arguments
    contract = _CONTRACTS[tool]
    if prepared.require_applied_true:
        _match("applied", True, raw.get("applied"))
        _match("applied", True, model.applied)
    if tool == "propose_or_execute_deal":
        _match("evaluate_only", False, raw.get("evaluate_only"))
        _match("evaluate_only", False, model.evaluate_only)

    for field in contract.echoes:
        if field in args:
            _match(field, args[field], getattr(model, field), optional=field in contract.nullable_echoes)

    for argument, id_field, type_field in contract.identifiers:
        value = args.get(argument)
        field = id_field if type(value) is int else type_field
        if value is not None and field is not None:
            _match(field, value, getattr(model, field), optional=field in contract.nullable_echoes, identifier=True)

    if tool == "execute_unit_mission" and args["mission_category"] == "BUILD_IMPROVEMENT":
        # 建造类型是可空观测，部分回包也使用空字符串占位。
        if model.build_type and model.build_type.strip():
            _match("build_type", args["build_type"], model.build_type, identifier=True)
    elif tool == "purchase_city_asset":
        if isinstance(model, PurchasePlotResultDTO):
            for axis in ("x", "y"):
                target_axis = f"target_{axis}"
                _match(axis, args[target_axis], getattr(model, axis))
                if target_axis in raw:
                    _match(target_axis, args[target_axis], raw[target_axis])
        else:
            _match("item_category", args["asset_kind"], model.item_category)
            _match("yield_type", args["yield_type"], model.yield_type)
            if type(args["item"]) is str:
                _match("item_type", args["item"], model.item_type, identifier=True)
    elif tool == "execute_city_attack":
        _match("action_type", "CITY_RANGE_ATTACK", model.action_type)
    elif tool == "manage_city_citizens" and "avoid_growth" in args:
        _match("avoid_growth", args["avoid_growth"], model.avoid_growth)
    elif tool == "manage_city_citizens" and "enabled" in args:
        _match("no_auto_assign_specialists", args["enabled"], model.no_auto_assign_specialists)

    unit_after = getattr(model, "unit_after", None)
    if "unit_id" in args and unit_after is not None and prepared.upgrade_unit_short_code is None:
        _match("unit_after.unit_id", args["unit_id"], unit_after.unit_id)
    for field in ("city_after", "city_summary_after"):
        city_after = getattr(model, field, None)
        if "city_id" in args and city_after is not None:
            _match(f"{field}.city_id", args["city_id"], city_after.city_id)


def _delta_observation(model: BaseModel) -> dict[str, Any]:
    """取明确允许的实测字段，保留显式零值和布尔状态并滤除空观测。"""
    delta = model.model_dump(mode="json", include=_DELTA_FIELDS, exclude_unset=True, exclude_none=True)
    tactical = delta.pop("delta_observation", {})
    if any(value != _TACTICAL_EMPTY.get(key, []) for key, value in tactical.items()):
        delta["delta_observation"] = tactical
    if isinstance(model, ChooseGreatPersonResultDTO):
        delta.update(model.model_dump(mode="json", include={"unit_id", "unit_type"}, exclude_unset=True))
    return {key: value for key, value in delta.items() if value not in ("", {}, [])}


def _derived_prompts(model: BaseModel, raw: dict[str, Any]) -> tuple[str, ...]:
    """按观测顺序汇总捕获、回合阻塞和待用选择，并去除占位及重复值。"""
    prompts: list[str] = []
    city = getattr(getattr(model, "delta_observation", None), "target_city_after", None)
    if getattr(city, "captured", None) is True:
        prompts.append("PENDING_CITY_CAPTURE")
    turn_status = raw.get("end_turn_status")
    blocking_name = turn_status.get("blocking_type_name") if type(turn_status) is dict else None
    for blocker in (blocking_name, getattr(model, "blocking_after", None)):
        if type(blocker) is str and blocker.strip().upper() not in _NON_BLOCKERS:
            prompts.append(blocker.strip())
    if getattr(model, "is_promotion_ready_after", None) is True:
        prompts.append("ENDTURN_BLOCKING_UNIT_PROMOTION")
    if getattr(model, "free_techs_after", 0) > 0:
        prompts.append("ENDTURN_BLOCKING_FREE_TECH")
    if getattr(model, "free_policies_after", 0) > 0:
        prompts.append("ENDTURN_BLOCKING_FREE_POLICY")
    return tuple(dict.fromkeys(prompts))


def build_domain_write_evaluator(prepared: PreparedWriteCommand) -> WriteOutcomeEvaluator:
    """复用 E3 的成功位与超时判定，仅在确认提交后提取领域观测。"""
    contract = _CONTRACTS[prepared.tool_name]

    def validate(model: BaseModel, raw: dict[str, Any]) -> None:
        """绑定本次指令的实体与参数，供 E3 统一处理领域冲突。"""
        _validate_domain(prepared, model, raw)

    def summary(_model: BaseModel) -> str:
        """用固定中文文案标明操作，避免把请求或回包中的敏感值写入摘要。"""
        return contract.summary

    def turn_seq(_model: BaseModel) -> None:
        """这些写回执没有回合序号，因此交由下一次同步提供。"""
        return None

    standard = make_standard_write_evaluator(
        success_field=prepared.success_field,
        domain_validator=validate,
        summary_builder=summary,
        delta_extractor=_delta_observation,
        turn_seq_extractor=turn_seq,
    )

    def evaluate(model: BaseModel, raw: dict[str, Any]) -> WriteSettlementVerdict:
        """在已提交裁定中补入可由原始回包提供的回合阻塞观测。"""
        verdict = standard(model, raw)
        if verdict.status is WriteSettlementStatus.COMMITTED:
            verdict = replace(verdict, derived_pending_prompts=_derived_prompts(model, raw))
        return verdict

    return evaluate


class CommandExecutionOperations:
    """在共享状态锁内完成本地检查、写入确认和升级证据登记。"""

    def __init__(self, state: AdapterState, kernel: WriteConfirmationKernel) -> None:
        """绑定同一状态与内核，避免操作锁和隔离台账指向不同会话。"""
        if not issubclass(type(state), AdapterState) or not issubclass(type(kernel), WriteConfirmationKernel):
            raise TypeError("命令执行需要 AdapterState 与 WriteConfirmationKernel 实例")
        if kernel._state is not state:
            raise ValueError("命令执行与确认内核必须使用同一个 AdapterState")
        self._state = state
        self._kernel = kernel

    def _upgrade_hook(self, source: UpgradeSource) -> PostConfirmHook:
        """将发令时核实的原单位与回执连接到升级短码继承流程。"""
        async def record(reply: McpToolCallOutcome[Any], confirmation_sent: bool) -> None:
            """使用真实阶段位在持锁状态下核验升级证据。"""
            await record_confirmed_upgrade(self._state, source, reply, confirmation_sent=confirmation_sent)

        return record

    async def execute_command(self, command: AtomicGameCommandDTO) -> CommandExecReceiptDTO:
        """在隔离守卫之后做离线前检，并交给确认内核完成写入。"""
        if not issubclass(type(command), AtomicGameCommandDTO):
            raise ValueError("命令必须为 AtomicGameCommandDTO")
        async with self._state.operation():
            self._kernel.assert_not_isolated(tool_name=command.mcp_tool_name)
            source = None
            try:
                prepared = prepare_write_command(self._state, command)
                if prepared.upgrade_unit_short_code is not None:
                    source = prepare_upgrade(self._state, prepared.upgrade_unit_short_code)
            except ValueError as error:
                if isinstance(error, CommandPrecheckError):
                    code, message = error.error_code, error.message
                else:
                    code, message = "INVALID_PARAMS", str(error) or "写命令未通过本地检查"
                return build_rejected_receipt(
                    command_id=command.command_id, error_code=code, error_message=message,
                    secret_values=collect_state_secrets(self._state),
                )

            request = WriteDispatchRequest(
                tool_name=prepared.tool_name,
                arguments=prepared.arguments,
                expected_model=prepared.expected_model,
                evaluator=build_domain_write_evaluator(prepared),
                command_id=command.command_id,
                post_confirm_hook=self._upgrade_hook(source) if source is not None else None,
            )
            result = await self._kernel.execute_in_operation(request)
            assert result.receipt is not None
            return result.receipt
