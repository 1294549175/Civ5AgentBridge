"""LIVE 载荷归一化器（`civ5_agent_console.mcp_server.normalizer`）。

模块职责：
    承接 `AsyncSqliteIpcClient` 从《文明5》模块 1 Lua 桥接层读取的原始 JSON 载荷，
    集中完成 `DEV-05` Lua `nil` 省略键补齐、Lua 5.1 空表 `{}` 与 `[]` 二义性定向清洗，
    以及 Pydantic v2 强校验与异常包装，输出全量 20 项业务与诊断 DTO。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R04 / M2-R06 / D-02）：
    - 仅允许依赖 Python 标准库、`pydantic`（`BaseModel`、`ValidationError`、`PydanticUndefined`）、
      `civ5_agent_console.schemas` 及同包 `.errors`（`BridgeConnectionError`）；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio` 或同包
      `sqlite_ipc`、`mock_sandbox`、`snapshot_store`、`safety_guard`、`runtime`、`server`、`cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`；
    - 严禁原地修改调用方传入的 `raw` 字典或其任何嵌套容器；
    - 严格保留 `BLOCKED`、`timed_out=True`、`executed=False` 等合法业务拒绝/超时状态，
      不伪造缺失必填业务字段，不向响应注入任何战争迷雾未揭盲信息。
"""

from __future__ import annotations

from collections.abc import Mapping
from types import UnionType
from typing import Annotated, Any, TypeVar, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError
from pydantic.fields import PydanticUndefined

from civ5_agent_console.schemas import (
    ActionExecutionResultDTO,
    AdoptPolicyResultDTO,
    CityAttackResultDTO,
    CityDetailDTO,
    DeltaObservationDTO,
    EconomyDTO,
    EndTurnResultDTO,
    EndTurnStatusDTO,
    HeartbeatDTO,
    PingResultDTO,
    PolicyOptionsDTO,
    PromoteUnitResultDTO,
    PurchaseItemResultDTO,
    PurchasePlotResultDTO,
    ResearchOptionsDTO,
    SetProductionResultDTO,
    SetResearchResultDTO,
    TurnOverviewDTO,
    UnitPromotionsDTO,
    UnitTacticalContextDTO,
    VisibilitySummaryDTO,
)

from .errors import BridgeConnectionError

TModel = TypeVar("TModel", bound=BaseModel)


def _is_basemodel_subclass(annotation: Any) -> bool:
    """判断给定类型注解是否为 `pydantic.BaseModel` 的具体子类。"""
    return isinstance(annotation, type) and issubclass(annotation, BaseModel)


def _unwrap_optional(annotation: Any) -> tuple[bool, Any]:
    """拆解 `T | None` 或 `Optional[T]` 注解，返回 `(是否允许None, 内部目标类型)`。"""
    origin = get_origin(annotation)
    if origin is Annotated:
        args = get_args(annotation)
        if args:
            return _unwrap_optional(args[0])
        return False, annotation

    if origin in (Union, UnionType):
        args = get_args(annotation)
        allows_none = type(None) in args
        non_none_args = [arg for arg in args if arg is not type(None)]
        if len(non_none_args) == 1:
            return allows_none, non_none_args[0]
        return allows_none, annotation

    return annotation is type(None), annotation


def _clone_plain(value: Any) -> Any:
    """深拷贝普通嵌套 `Mapping`/`list`，确保不与调用方 `raw` 共享可变引用。"""
    if isinstance(value, Mapping):
        return {k: _clone_plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clone_plain(item) for item in value]
    return value


def _coerce_value(value: Any, annotation: Any) -> Any:
    """依据目标 Pydantic 字段类型注解递归定向清洗 Lua 5.1 空表二义性。

    为什么要这样做：
        Lua 5.1 不区分空数组 `[]` 与空字典 `{}`，JSON 序列化时常出现列表字段为 `{}`
        或字典/嵌套对象字段为 `[]` 的情况。通过严格对照目标模型字段类型做定向空容器转换
        （而非全局盲目替换），既能修复 Lua 空表二义性，又能让真实非空类型错配暴露为校验错误。
    """
    if value is None:
        return None

    origin = get_origin(annotation)
    if origin is Annotated:
        args = get_args(annotation)
        if args:
            return _coerce_value(value, args[0])
        return _clone_plain(value)

    if origin in (Union, UnionType):
        args = get_args(annotation)
        allows_none = type(None) in args
        non_none_args = [arg for arg in args if arg is not type(None)]
        if len(non_none_args) == 1:
            inner = non_none_args[0]
            if (
                allows_none
                and _is_basemodel_subclass(inner)
                and (
                    (isinstance(value, Mapping) and len(value) == 0)
                    or (isinstance(value, list) and len(value) == 0)
                )
            ):
                return None
            return _coerce_value(value, inner)
        return _clone_plain(value)

    if origin is list or annotation is list:
        type_args = get_args(annotation)
        elem_type = type_args[0] if type_args else Any
        if isinstance(value, Mapping):
            if len(value) == 0:
                return []
            return _clone_plain(value)
        if isinstance(value, list):
            return [_coerce_value(item, elem_type) for item in value]
        return _clone_plain(value)

    if origin is dict or annotation is dict:
        type_args = get_args(annotation)
        val_type = type_args[1] if len(type_args) == 2 else Any
        if isinstance(value, list):
            if len(value) == 0:
                return {}
            return _clone_plain(value)
        if isinstance(value, Mapping):
            return {k: _coerce_value(v, val_type) for k, v in value.items()}
        return _clone_plain(value)

    if _is_basemodel_subclass(annotation):
        if isinstance(value, list) and len(value) == 0:
            return _coerce_for_model(annotation, {})
        if isinstance(value, Mapping):
            return _coerce_for_model(annotation, value)
        return _clone_plain(value)

    return _clone_plain(value)


def _coerce_for_model(model_cls: type[BaseModel], raw: Mapping[str, Any]) -> dict[str, Any]:
    """为目标 `Civ5BaseDTO` 子类构造无副作用清洗后的新字典副本。"""
    coerced: dict[str, Any] = {}
    fields = model_cls.model_fields

    for key, val in raw.items():
        if key not in fields:
            coerced[key] = _clone_plain(val)
            continue

        field_info = fields[key]
        if val is None:
            allows_none, _ = _unwrap_optional(field_info.annotation)
            has_default = (
                field_info.default is not PydanticUndefined
                or field_info.default_factory is not None
            )
            if not allows_none and has_default:
                continue
            coerced[key] = None
            continue

        coerced[key] = _coerce_value(val, field_info.annotation)

    if model_cls is DeltaObservationDTO:
        spotted = coerced.get("newly_spotted_enemies")
        if isinstance(spotted, list) and "newly_spotted_count" not in coerced:
            coerced["newly_spotted_count"] = len(spotted)

    return coerced


class LivePayloadNormalizer:
    """模块 1 Lua 原始 JSON 载荷同步归一化器（全量覆盖 20 项业务与诊断 DTO）。

    为什么要这样做：
        将 `DEV-05` Lua `nil` 省略键补齐、Lua 5.1 空表 `{}` 与 `[]` 错位修复、
        以及 Pydantic 校验异常向 `BridgeConnectionError(code="INVALID_LUA_PAYLOAD")`
        的统一包装全部收敛在单点边界层，使上层 `Civ5BridgeRuntime` 在 `LIVE` 与
        `MOCK` 双模式下获得完全同构的强类型 DTO。
    """

    def _normalize(self, model_cls: type[TModel], raw: Any) -> TModel:
        """通用归一化入口：校验根映射、执行无副作用定向清洗并统一包装校验异常。

        参数：
            model_cls: 目标 Pydantic v2 DTO 类。
            raw: 来自 `AsyncSqliteIpcClient` 的原始解码载荷。

        返回：
            通过强校验的 `model_cls` 实例。

        抛出：
            BridgeConnectionError: 当根对象非 `Mapping` 或清洗后仍未通过 Pydantic 校验时，
                统一以 `code="INVALID_LUA_PAYLOAD"` 抛出。
        """
        if not isinstance(raw, Mapping):
            raise BridgeConnectionError(
                f"Lua 载荷归一化失败 ({model_cls.__name__}): 根载荷必须为 Mapping，实际为 {type(raw).__name__}",
                code="INVALID_LUA_PAYLOAD",
                details={
                    "target_model": model_cls.__name__,
                    "raw_type": type(raw).__name__,
                },
            )

        coerced = _coerce_for_model(model_cls, raw)
        try:
            return model_cls.model_validate(coerced)
        except ValidationError as exc:
            errors = exc.errors(include_url=False)
            if errors:
                first_err = errors[0]
                loc_path = ".".join(str(part) for part in first_err.get("loc", ())) or "<root>"
                first_summary = f"{loc_path}: {first_err.get('msg', 'validation failed')}"
            else:
                first_summary = "validation failed"

            raise BridgeConnectionError(
                f"Lua 载荷归一化失败 ({model_cls.__name__}): {first_summary}",
                code="INVALID_LUA_PAYLOAD",
                details={
                    "target_model": model_cls.__name__,
                    "error_count": len(errors),
                    "errors": errors[:5],
                },
            ) from exc

    # -----------------------------------------------------------------------
    # 诊断载荷（2 项）
    # -----------------------------------------------------------------------

    def normalize_heartbeat(self, raw: Any) -> HeartbeatDTO:
        """归一化 `bridge_heartbeat` 桥接心跳载荷为 `HeartbeatDTO`（允许 `active_player=-1`）。"""
        return self._normalize(HeartbeatDTO, raw)

    def normalize_ping_result(self, raw: Any) -> PingResultDTO:
        """归一化 `ping` 连通性探针响应为 `PingResultDTO`。"""
        return self._normalize(PingResultDTO, raw)

    # -----------------------------------------------------------------------
    # 核心态势（2 项）
    # -----------------------------------------------------------------------

    def normalize_turn_overview(self, raw: Any) -> TurnOverviewDTO:
        """归一化 `get_turn_overview` / `turn_overview_auto` 态势载荷为 `TurnOverviewDTO`。"""
        return self._normalize(TurnOverviewDTO, raw)

    def normalize_unit_context(self, raw: Any) -> UnitTacticalContextDTO:
        """归一化 `get_unit_context` 局部战场与候选动作载荷为 `UnitTacticalContextDTO`。"""
        return self._normalize(UnitTacticalContextDTO, raw)

    # -----------------------------------------------------------------------
    # 信息查询（7 项）
    # -----------------------------------------------------------------------

    def normalize_economy(self, raw: Any) -> EconomyDTO:
        """归一化 `get_empire_economy` 帝国经济与资源载荷为 `EconomyDTO`。"""
        return self._normalize(EconomyDTO, raw)

    def normalize_visibility_summary(self, raw: Any) -> VisibilitySummaryDTO:
        """归一化 `get_visibility_summary` 全图可见敌军与城池载荷为 `VisibilitySummaryDTO`。"""
        return self._normalize(VisibilitySummaryDTO, raw)

    def normalize_city_detail(self, raw: Any) -> CityDetailDTO:
        """归一化 `get_city_detail` 城市内政、建筑、城防目标与购买报价载荷为 `CityDetailDTO`。"""
        return self._normalize(CityDetailDTO, raw)

    def normalize_end_turn_status(self, raw: Any) -> EndTurnStatusDTO:
        """归一化 `get_end_turn_status` 回合阻塞诊断载荷为 `EndTurnStatusDTO`。"""
        return self._normalize(EndTurnStatusDTO, raw)

    def normalize_research_options(self, raw: Any) -> ResearchOptionsDTO:
        """归一化 `get_research_options` 科研与可选科技列表载荷为 `ResearchOptionsDTO`。"""
        return self._normalize(ResearchOptionsDTO, raw)

    def normalize_policy_options(self, raw: Any) -> PolicyOptionsDTO:
        """归一化 `get_policy_options` 社会政策分支与可采纳清单载荷为 `PolicyOptionsDTO`。"""
        return self._normalize(PolicyOptionsDTO, raw)

    def normalize_unit_promotions(self, raw: Any) -> UnitPromotionsDTO:
        """归一化 `get_unit_promotions` 单位经验与晋升选项载荷为 `UnitPromotionsDTO`。"""
        return self._normalize(UnitPromotionsDTO, raw)

    # -----------------------------------------------------------------------
    # 战术写动作（2 项）
    # -----------------------------------------------------------------------

    def normalize_unit_action_result(self, raw: Any) -> ActionExecutionResultDTO:
        """归一化 `execute_unit_action` 单位战术动作结算载荷为 `ActionExecutionResultDTO`。"""
        return self._normalize(ActionExecutionResultDTO, raw)

    def normalize_city_attack_result(self, raw: Any) -> CityAttackResultDTO:
        """归一化 `execute_city_attack` 城防炮击结算载荷为 `CityAttackResultDTO`。"""
        return self._normalize(CityAttackResultDTO, raw)

    # -----------------------------------------------------------------------
    # 内政与回合写动作（7 项）
    # -----------------------------------------------------------------------

    def normalize_purchase_item_result(self, raw: Any) -> PurchaseItemResultDTO:
        """归一化 `purchase_city_item` 城市购买建筑/单位结算载荷为 `PurchaseItemResultDTO`。"""
        return self._normalize(PurchaseItemResultDTO, raw)

    def normalize_purchase_plot_result(self, raw: Any) -> PurchasePlotResultDTO:
        """归一化 `purchase_city_plot` 购地结算载荷为 `PurchasePlotResultDTO`（兼容 `x/y` 与 `target_x/target_y`）。"""
        return self._normalize(PurchasePlotResultDTO, raw)

    def normalize_set_production_result(self, raw: Any) -> SetProductionResultDTO:
        """归一化 `set_city_production` 城市排产结算载荷为 `SetProductionResultDTO`。"""
        return self._normalize(SetProductionResultDTO, raw)

    def normalize_set_research_result(self, raw: Any) -> SetResearchResultDTO:
        """归一化 `set_research_tech` 科研设定结算载荷为 `SetResearchResultDTO`。"""
        return self._normalize(SetResearchResultDTO, raw)

    def normalize_adopt_policy_result(self, raw: Any) -> AdoptPolicyResultDTO:
        """归一化 `adopt_policy` 政策采纳/开分支结算载荷为 `AdoptPolicyResultDTO`。"""
        return self._normalize(AdoptPolicyResultDTO, raw)

    def normalize_promote_unit_result(self, raw: Any) -> PromoteUnitResultDTO:
        """归一化 `promote_unit` 单位晋升/立即治疗结算载荷为 `PromoteUnitResultDTO`。"""
        return self._normalize(PromoteUnitResultDTO, raw)

    def normalize_end_turn_result(self, raw: Any) -> EndTurnResultDTO:
        """归一化 `end_turn` 回合结束结算载荷为 `EndTurnResultDTO`（保真 `BLOCKED` 与阻塞详情）。"""
        return self._normalize(EndTurnResultDTO, raw)


__all__: list[str] = ["LivePayloadNormalizer"]
