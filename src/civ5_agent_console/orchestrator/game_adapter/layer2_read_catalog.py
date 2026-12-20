"""声明 E6 原生只读工具及参数规则，供列举和调用校验共同使用。

依赖红线
禁止导入 civ5_agent_console.{mcp_server,llm_gateway,cli_console}、
civ5_agent_console.orchestrator.{foundation,agent_graph,control_plane}、
裸包 mcp_server/llm_gateway/cli_console 及 langgraph/textual。
禁止动态导入、直接标准输出及直接依赖 PIL。通道 B 只读，零游戏写入，
不核销确认令牌，不发起签约或状态变更写操作，仅复用既有的工具规格与回包模型只读辅助依赖。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, get_args

from pydantic import BaseModel

from civ5_agent_console.schemas.bridge import BridgeStatusDTO, NextTurnSyncResultDTO
from civ5_agent_console.schemas.city_gov import (
    CityCitizensDTO,
    CityProductionOptionsDTO,
    PendingCityCaptureDTO,
)
from civ5_agent_console.schemas.common import EmpireIntelScopeLiteral, ProgressionScopeLiteral
from civ5_agent_console.schemas.diplomacy import (
    CityStatesOverviewDTO,
    DiplomacyOverviewDTO,
    PendingDiploPromptDTO,
)
from civ5_agent_console.schemas.domestic import IdeologyAndSpecialChoicesDTO, ReligionOverviewDTO
from civ5_agent_console.schemas.game_state import (
    CityDetailDTO,
    EmpireIntelDTO,
    ProgressionOptionsDTO,
    TurnOverviewDTO,
    UnitTacticalContextDTO,
)
from civ5_agent_console.schemas.llm import ToolSpecDTO
from civ5_agent_console.schemas.world_map import (
    ExploredMapDTO,
    GameMetadataDTO,
    NotificationsDTO,
    PreviewUnitPathResultDTO,
    TechTreeDTO,
)
from civ5_agent_console.schemas.world_systems import (
    CultureTourismOverviewDTO,
    EspionageOverviewDTO,
    TradeRoutesOverviewDTO,
    VictoryDemographicsDTO,
    WorldCongressOverviewDTO,
)

ParamKind = Literal["int", "float", "bool", "str", "literal", "entity", "path_targets"]
EntitySlot = Literal["OUR_UNIT", "OUR_CITY"]
ProjectionKind = Literal["DEFAULT", "BRIDGE_STATUS", "WAIT_NEXT_TURN"]
Scalar = int | float | bool | str


@dataclass(frozen=True, slots=True)
class ReadParamRule:
    """记录字段结构与约束，使运行时可以按公开规格复验参数。"""

    name: str
    kind: ParamKind
    description: str
    required: bool = False
    nullable: bool = False
    default: Scalar | None = None
    ge: int | float | None = None
    gt: int | float | None = None
    le: int | float | None = None
    lt: int | float | None = None
    enum_values: tuple[str, ...] = ()
    const_value: bool | None = None
    entity_slot: EntitySlot | None = None
    min_items: int | None = None
    max_items: int | None = None
    item_fields: tuple[ReadParamRule, ...] = ()


@dataclass(frozen=True, slots=True)
class RequiredWhenRule:
    """记录触发值及条件必填的字段，供 Schema 和调用校验共用。"""

    field: str
    value: Scalar
    required_field: str


@dataclass(frozen=True, slots=True)
class NativeReadDefinition:
    """绑定工具用途、入参规则、响应类型和输出投影。"""

    name: str
    description: str
    expected_model: type[BaseModel]
    params: tuple[ReadParamRule, ...] = ()
    projection_kind: ProjectionKind = "DEFAULT"
    all_or_none: tuple[str, ...] = ()
    required_when: RequiredWhenRule | None = None

    @property
    def requires_cache(self) -> bool:
        """从必填实体槽推导缓存前置条件，可选槽仅在传入非空值时解析。"""
        return any(rule.required and rule.entity_slot is not None for rule in self.params)


_OUR_UNIT = ReadParamRule(
    "unit_id", "entity", "己方单位 ID、短码或语义引用。", required=True, entity_slot="OUR_UNIT",
)
_OPTIONAL_OUR_UNIT = ReadParamRule(
    "unit_id", "entity", "可选的己方单位 ID、短码或语义引用。",
    nullable=True, entity_slot="OUR_UNIT",
)
_OUR_CITY = ReadParamRule(
    "city_id", "entity", "己方城市 ID、短码或语义引用。", required=True, entity_slot="OUR_CITY",
)
_PATH_TARGET = (
    ReadParamRule("target_x", "int", "目标格横坐标。", required=True),
    ReadParamRule("target_y", "int", "目标格纵坐标。", required=True),
    ReadParamRule("label", "str", "可选目标标签。", nullable=True),
)
_MAP_WINDOW = ("x1", "y1", "x2", "y2")

# 顺序与 M4-Pkg1-S3 §5.1 一致。响应模型直接引用领域契约。
_NATIVE_DEFINITIONS: tuple[NativeReadDefinition, ...] = (
    NativeReadDefinition(
        "get_turn_overview", "只读查询当前回合态势、己方单位与城市，以及视野内的敌军。",
        TurnOverviewDTO,
    ),
    NativeReadDefinition(
        "get_unit_context_and_candidates",
        "查询指定己方单位周边地块、合法行动与战损预估，单位情报受当前视野限制。",
        UnitTacticalContextDTO,
        (_OUR_UNIT, ReadParamRule("radius", "int", "局部地块探测半径。", default=3)),
    ),
    NativeReadDefinition(
        "get_bridge_status",
        "仅返回回合序号与按需请求的结束回合阻塞信息，不含路径、运行模式、会话、心跳或运维信息。",
        BridgeStatusDTO,
        (ReadParamRule("include_end_turn_status", "bool", "是否附带结束回合阻塞。", default=True),),
        projection_kind="BRIDGE_STATUS",
    ),
    NativeReadDefinition(
        "wait_for_next_turn",
        "只读等待下一回合或外交来访，最多等待 5 秒。无结束权或确认权，不消费 A 收尾进度。",
        NextTurnSyncResultDTO,
        (
            ReadParamRule("timeout_sec", "float", "最长等待秒数。", default=1.0, gt=0, le=5),
            ReadParamRule("after_turn_seq", "int", "可选的基准回合序号。", nullable=True, ge=0),
            ReadParamRule(
                "interrupt_on_diplo_prompt", "bool", "遇外交弹窗立即中断等待，必须为 true。",
                default=True, const_value=True,
            ),
        ),
        projection_kind="WAIT_NEXT_TURN",
    ),
    NativeReadDefinition(
        "get_empire_intel", "按范围查询己方经济、资源与视野内的敌情，可选财政和资源明细。",
        EmpireIntelDTO,
        (
            ReadParamRule(
                "scope", "literal", "帝国情报范围。", default="ALL",
                enum_values=get_args(EmpireIntelScopeLiteral),
            ),
            ReadParamRule("include_details", "bool", "是否包含经济与资源明细。", default=False),
        ),
    ),
    NativeReadDefinition(
        "get_city_detail", "查询指定己方城市的产出、建筑、城防炮击目标和可选购买报价。",
        CityDetailDTO,
        (_OUR_CITY, ReadParamRule("include_purchasable", "bool", "是否包含可购买项目。", default=True)),
    ),
    NativeReadDefinition(
        "get_progression_options",
        "只读查询科技、社会政策与己方单位晋升。scope 为 UNIT_PROMOTIONS 时必须传入非空 unit_id。",
        ProgressionOptionsDTO,
        (
            ReadParamRule(
                "scope", "literal", "科技、政策与晋升的查询范围。", default="ALL",
                enum_values=get_args(ProgressionScopeLiteral),
            ),
            _OPTIONAL_OUR_UNIT,
        ),
        required_when=RequiredWhenRule("scope", "UNIT_PROMOTIONS", "unit_id"),
    ),
    NativeReadDefinition(
        "get_city_production_options", "只读查询单座己方城市的生产候选、队列和可选不可用原因。",
        CityProductionOptionsDTO,
        (_OUR_CITY, ReadParamRule("include_unavailable", "bool", "是否包含不可用候选。", default=True)),
    ),
    NativeReadDefinition(
        "get_city_citizens", "只读查询单座己方城市的市民、专家与地块分配。",
        CityCitizensDTO, (_OUR_CITY,),
    ),
    NativeReadDefinition(
        "get_pending_city_capture", "查看当前待决的城市占领与候选处置，无权处置城市。",
        PendingCityCaptureDTO,
    ),
    NativeReadDefinition(
        "get_diplomacy_overview", "查看已遇存活主要文明的外交关系与条约，可选报价池和生效交易。",
        DiplomacyOverviewDTO,
        (
            ReadParamRule("include_tradeable", "bool", "是否包含可交易项目。", default=True),
            ReadParamRule("include_current_deals", "bool", "是否包含当前生效交易。", default=True),
        ),
    ),
    NativeReadDefinition(
        "get_pending_diplo_prompt", "只读查看当前外交来访弹窗与候选回应。",
        PendingDiploPromptDTO,
    ),
    NativeReadDefinition(
        "get_city_states_overview", "只读查看已遇城邦的关系、影响力与已知任务。",
        CityStatesOverviewDTO,
    ),
    NativeReadDefinition(
        "get_religion_overview", "只读查看己方信仰、当前宗教状态与可用选项。",
        ReligionOverviewDTO,
    ),
    NativeReadDefinition(
        "get_ideology_and_special_choices", "只读查看己方意识形态状态与当前待决的特殊选择。",
        IdeologyAndSpecialChoicesDTO,
    ),
    NativeReadDefinition(
        "get_trade_routes_overview",
        "查看己方商路槽位与现行商路。指定己方空闲商队或货船可查看合法路线报价与可换母城。",
        TradeRoutesOverviewDTO, (_OPTIONAL_OUR_UNIT,),
    ),
    NativeReadDefinition(
        "get_espionage_overview", "只读查看己方间谍及其可见的行动和目标信息。",
        EspionageOverviewDTO,
    ),
    NativeReadDefinition(
        "get_world_congress_overview", "只读查看当前世界议会、提案、表决与已知决议。",
        WorldCongressOverviewDTO,
    ),
    NativeReadDefinition(
        "get_culture_and_tourism_overview", "只读查看文化、旅游、巨作及可见的影响力进度。",
        CultureTourismOverviewDTO,
    ),
    NativeReadDefinition(
        "get_victory_and_demographics", "只读查看可见的胜利进度和人口统计。",
        VictoryDemographicsDTO,
    ),
    NativeReadDefinition(
        "get_game_metadata", "只读查看地图尺寸、游戏速度等本局基础信息。",
        GameMetadataDTO,
    ),
    NativeReadDefinition(
        "get_explored_map",
        "分页查询已探索地块，可限制为当前可见地块。矩形窗口的四个坐标须全部非空或全部留空。",
        ExploredMapDTO,
        (
            ReadParamRule("page", "int", "从 1 起算的页码。", default=1, ge=1),
            ReadParamRule("page_size", "int", "每页地块上限。", default=200, ge=1, le=400),
            ReadParamRule("x1", "int", "窗口起点横坐标。", nullable=True),
            ReadParamRule("y1", "int", "窗口起点纵坐标。", nullable=True),
            ReadParamRule("x2", "int", "窗口终点横坐标。", nullable=True),
            ReadParamRule("y2", "int", "窗口终点纵坐标。", nullable=True),
            ReadParamRule("only_visible", "bool", "是否仅包含当前可见地块。", default=False),
        ),
        all_or_none=_MAP_WINDOW,
    ),
    NativeReadDefinition(
        "get_notifications", "只读查看当前玩家收到的游戏通知。", NotificationsDTO,
    ),
    NativeReadDefinition(
        "get_tech_tree", "只读查看科技树及依赖，供研究规划使用。", TechTreeDTO,
    ),
    NativeReadDefinition(
        "preview_unit_path",
        "只读预估己方单位到 1 至 16 个目标格的路线与到达回合，未探索目标的可达性未知。",
        PreviewUnitPathResultDTO,
        (
            _OUR_UNIT,
            ReadParamRule(
                "targets", "path_targets", "按输入顺序预览目标格。", required=True,
                min_items=1, max_items=16, item_fields=_PATH_TARGET,
            ),
            ReadParamRule(
                "ignore_friendly_blocking", "bool", "是否忽略友军占位阻挡。", default=True,
            ),
        ),
    ),
)

NATIVE_READ_TOOL_NAMES: tuple[str, ...] = tuple(d.name for d in _NATIVE_DEFINITIONS)


def native_definitions() -> tuple[NativeReadDefinition, ...]:
    """返回不可变目录，供调用层按 §5.1 的固定顺序使用。"""
    return _NATIVE_DEFINITIONS


def get_native_definition(name: str) -> NativeReadDefinition | None:
    """按精确工具名查找规则，目录外名称返回空值。"""
    return next((definition for definition in _NATIVE_DEFINITIONS if definition.name == name), None)


_JSON_TYPES = {
    "int": "integer",
    "float": "number",
    "bool": "boolean",
    "str": "string",
    "literal": "string",
    "path_targets": "array",
}
_JSON_BOUNDS = (
    ("ge", "minimum"),
    ("gt", "exclusiveMinimum"),
    ("le", "maximum"),
    ("lt", "exclusiveMaximum"),
    ("min_items", "minItems"),
    ("max_items", "maxItems"),
)


def _parameter_schema(rule: ReadParamRule) -> dict[str, Any]:
    """将字段规则转换为新字典，使每份规格独立携带嵌套结构。"""
    types = ["integer", "string"] if rule.kind == "entity" else [_JSON_TYPES[rule.kind]]
    if rule.nullable:
        types.append("null")
    schema: dict[str, Any] = {
        "type": types[0] if len(types) == 1 else types,
        "description": rule.description,
    }
    if not rule.required:
        schema["default"] = rule.default
    if rule.enum_values:
        schema["enum"] = list(rule.enum_values)
    if rule.const_value is not None:
        schema["const"] = rule.const_value
    for attr, keyword in _JSON_BOUNDS:
        bound = getattr(rule, attr)
        if bound is not None:
            schema[keyword] = bound
    if rule.item_fields:
        schema["items"] = _object_schema(rule.item_fields)
    return schema


def _object_schema(rules: tuple[ReadParamRule, ...]) -> dict[str, Any]:
    """生成封闭对象规格，让顶层参数和嵌套目标共同拒绝未知字段。"""
    return {
        "type": "object",
        "properties": {rule.name: _parameter_schema(rule) for rule in rules},
        "required": [rule.name for rule in rules if rule.required],
        "additionalProperties": False,
    }


def _tool_schema(definition: NativeReadDefinition) -> dict[str, Any]:
    """把工具级依赖附到字段规格上，使条件必填可以由 Schema 复验。"""
    schema = _object_schema(definition.params)
    if fields := definition.all_or_none:
        schema["anyOf"] = [
            {"properties": {name: {"type": "null"} for name in fields}},
            {
                "properties": {name: {"not": {"type": "null"}} for name in fields},
                "required": list(fields),
            },
        ]
    if condition := definition.required_when:
        schema["if"] = {
            "properties": {condition.field: {"const": condition.value}},
            "required": [condition.field],
        }
        schema["then"] = {
            "properties": {condition.required_field: {"not": {"type": "null"}}},
            "required": [condition.required_field],
        }
    return schema


def build_native_specs() -> list[ToolSpecDTO]:
    """每次从不可变目录生成独立规格，调用方可安全修改返回值。"""
    return [
        ToolSpecDTO(
            name=definition.name,
            description=definition.description,
            parameters_json_schema=_tool_schema(definition),
        )
        for definition in _NATIVE_DEFINITIONS
    ]


def _check_catalog() -> None:
    """导入时核对目录规模和公开边界，并让 DTO 校验覆盖全部规格。"""
    names = set(NATIVE_READ_TOOL_NAMES)
    forbidden = {
        "end_turn", "save_turn_snapshot", "load_turn_snapshot", "switch_to_live",
        "inspect_local_map", "evaluate_diplomatic_deal", "get_heartbeat",
        "get_end_turn_status",
    }
    if len(NATIVE_READ_TOOL_NAMES) != 25 or len(names) != 25:
        raise AssertionError("原生只读目录必须恰好包含 25 个不同工具。")
    if names & forbidden or any(
        not name.startswith("get_") and name not in {"wait_for_next_turn", "preview_unit_path"}
        for name in names
    ):
        raise AssertionError("原生只读目录包含禁止列举的工具。")
    build_native_specs()


_check_catalog()
