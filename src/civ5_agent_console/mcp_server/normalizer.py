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
    ChooseArchaeologyResultDTO,
    ChooseGreatPersonResultDTO,
    ChooseIdeologyResultDTO,
    CityAttackResultDTO,
    CityCitizensDTO,
    CityDetailDTO,
    CityProductionOptionsDTO,
    CityStateActionResultDTO,
    CityStatesOverviewDTO,
    CultureTourismOverviewDTO,
    DeltaObservationDTO,
    DiplomacyActionResultDTO,
    DiplomacyOverviewDTO,
    EconomyDTO,
    EndTurnResultDTO,
    EndTurnStatusDTO,
    EspionageOverviewDTO,
    ExploredMapDTO,
    FoundOrEnhanceReligionResultDTO,
    FoundPantheonResultDTO,
    GameMetadataDTO,
    HeartbeatDTO,
    IdeologyAndSpecialChoicesDTO,
    ManageCityCitizensResultDTO,
    ManageCityQueueBuildingResultDTO,
    ManageCityStatusResultDTO,
    ManageEspionageResultDTO,
    ManageGreatWorksResultDTO,
    ManageTradeUnitResultDTO,
    NotificationsDTO,
    OracleEvalSnapshotDTO,
    PendingCityCaptureDTO,
    PendingDiploPromptDTO,
    PingResultDTO,
    PolicyOptionsDTO,
    PreviewUnitPathResultDTO,
    PromoteUnitResultDTO,
    ProposeDealResultDTO,
    PurchaseItemResultDTO,
    PurchasePlotResultDTO,
    ReligionOverviewDTO,
    ResearchOptionsDTO,
    ResolveCityCaptureResultDTO,
    RespondDiploPromptResultDTO,
    SetFaithPurchasePrefResultDTO,
    SetProductionResultDTO,
    SetResearchResultDTO,
    TechTreeDTO,
    TradeRoutesOverviewDTO,
    TurnOverviewDTO,
    UnitMissionResultDTO,
    UnitPromotionsDTO,
    UnitTacticalContextDTO,
    VictoryDemographicsDTO,
    VisibilitySummaryDTO,
    WorldCongressActionResultDTO,
    WorldCongressOverviewDTO,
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

    # -----------------------------------------------------------------------
    # M2V2-WPA：全图探索、元数据、通知/科技树与全量单位任务（5 项）
    # -----------------------------------------------------------------------

    def normalize_game_metadata(self, raw: Any) -> GameMetadataDTO:
        """归一化 `get_game_metadata` 对局元数据载荷为 `GameMetadataDTO`。"""
        return self._normalize(GameMetadataDTO, raw)

    def normalize_explored_map(self, raw: Any) -> ExploredMapDTO:
        """归一化 `get_explored_map` 全图分页/矩形窗探索载荷为 `ExploredMapDTO`（严守迷雾分层）。"""
        return self._normalize(ExploredMapDTO, raw)

    def normalize_notifications(self, raw: Any) -> NotificationsDTO:
        """归一化 `get_notifications` 本回合右侧事件通知流载荷为 `NotificationsDTO`。"""
        return self._normalize(NotificationsDTO, raw)

    def normalize_tech_tree(self, raw: Any) -> TechTreeDTO:
        """归一化 `get_tech_tree` 完整科技树 DAG 载荷为 `TechTreeDTO`。"""
        return self._normalize(TechTreeDTO, raw)

    def normalize_unit_mission_result(self, raw: Any) -> UnitMissionResultDTO:
        """归一化 `execute_unit_mission` 全量 31 类单位任务异步结算载荷为 `UnitMissionResultDTO`。"""
        return self._normalize(UnitMissionResultDTO, raw)

    # -----------------------------------------------------------------------
    # M4-P1：单单位理想路线预览（第 58 项只读 IPC / 第 55 个 MCP 工具）
    # -----------------------------------------------------------------------

    @staticmethod
    def _sanitize_unit_movement_profile(raw_profile: Any) -> dict[str, Any] | None:
        """无副作用深拷贝并清洗原生 `unit_movement_profile` 中的 Lua 5.1 空表二义性。

        为什么要这样做：
            `PreviewUnitPathResultDTO` 遵循对外最小暴露原则会自动裁剪内部画像字段，
            但 LIVE 路径规划合并阶段仍需消费 `unit_movement_profile`；且 Lua 5.1 会将空列表
            `active_promotions` / `adjacent_step_legality` 序列化为空字典 `{}`，须定向转为 `[]`。
        """
        if not isinstance(raw_profile, Mapping) or len(raw_profile) == 0:
            return None
        profile_copy: dict[str, Any] = _clone_plain(raw_profile)
        for list_key in ("active_promotions", "adjacent_step_legality"):
            val = profile_copy.get(list_key)
            if isinstance(val, Mapping) and len(val) == 0:
                profile_copy[list_key] = []
        return profile_copy

    def normalize_preview_unit_path_result(self, raw: Any) -> PreviewUnitPathResultDTO:
        """归一化 `preview_unit_path` 公开路径预览载荷为 `PreviewUnitPathResultDTO`。

        按 DEV-05 规则清洗 `results` / `waypoints` 的空表 `{}` 为 `[]`，清洗可空嵌套对象
        `next_step` / `turn1_end` 的空容器为 `None`，并自动裁剪内部辅助字段。
        """
        return self._normalize(PreviewUnitPathResultDTO, raw)

    def normalize_preview_unit_path_native_payload(
        self, raw: Any
    ) -> tuple[PreviewUnitPathResultDTO, dict[str, Any] | None]:
        """归一化原生 `preview_unit_path` IPC 载荷，同时提取清洗后的 `unit_movement_profile`。

        返回：
            `(normalized_dto, sanitized_profile_dict)` 二元组，供 LIVE 运行时与 Python 规划器合并。
        """
        normalized_dto = self.normalize_preview_unit_path_result(raw)
        # `_normalize` 已确保 raw 为 Mapping，此处安全提取内部画像而不修改调用方输入
        raw_profile = raw.get("unit_movement_profile") if isinstance(raw, Mapping) else None
        sanitized_profile = self._sanitize_unit_movement_profile(raw_profile)
        return normalized_dto, sanitized_profile

    # -----------------------------------------------------------------------
    # M2V2-WPB：完整城市治理、攻城占领弹窗与市民/专家微操（7 项）
    # -----------------------------------------------------------------------

    def normalize_city_production_options(self, raw: Any) -> CityProductionOptionsDTO:
        """归一化 `get_city_production_options` 城市可生产清单与队列载荷为 `CityProductionOptionsDTO`。"""
        return self._normalize(CityProductionOptionsDTO, raw)

    def normalize_city_citizens(self, raw: Any) -> CityCitizensDTO:
        """归一化 `get_city_citizens` 城市 3 环市民、专家与伟人进度载荷为 `CityCitizensDTO`。"""
        return self._normalize(CityCitizensDTO, raw)

    def normalize_pending_city_capture(self, raw: Any) -> PendingCityCaptureDTO:
        """归一化 `get_pending_city_capture` 攻城占领挂起弹窗载荷为 `PendingCityCaptureDTO`。"""
        return self._normalize(PendingCityCaptureDTO, raw)

    def normalize_resolve_city_capture_result(self, raw: Any) -> ResolveCityCaptureResultDTO:
        """归一化 `resolve_city_capture` 攻城占领处置结算载荷为 `ResolveCityCaptureResultDTO`。"""
        return self._normalize(ResolveCityCaptureResultDTO, raw)

    def normalize_manage_city_status_result(self, raw: Any) -> ManageCityStatusResultDTO:
        """归一化 `manage_city_status` 城市状态变更结算载荷为 `ManageCityStatusResultDTO`。"""
        return self._normalize(ManageCityStatusResultDTO, raw)

    def normalize_manage_city_citizens_result(self, raw: Any) -> ManageCityCitizensResultDTO:
        """归一化 `manage_city_citizens` 市民与专家微操结算载荷为 `ManageCityCitizensResultDTO`。"""
        return self._normalize(ManageCityCitizensResultDTO, raw)

    def normalize_manage_city_queue_building_result(self, raw: Any) -> ManageCityQueueBuildingResultDTO:
        """归一化 `manage_city_queue_and_buildings` 队列编辑/卖建筑结算载荷为 `ManageCityQueueBuildingResultDTO`。"""
        return self._normalize(ManageCityQueueBuildingResultDTO, raw)

    # -----------------------------------------------------------------------
    # M2V2-WPC：宗教全系统、意识形态与非议会类硬阻塞闭环（8 项）
    # -----------------------------------------------------------------------

    def normalize_religion_overview(self, raw: Any) -> ReligionOverviewDTO:
        """归一化 `get_religion_overview` 完整宗教态势载荷为 `ReligionOverviewDTO`。"""
        return self._normalize(ReligionOverviewDTO, raw)

    def normalize_ideology_and_special_choices(self, raw: Any) -> IdeologyAndSpecialChoicesDTO:
        """归一化 `get_ideology_and_special_choices` 意识形态/伟人/考古抉择载荷为 `IdeologyAndSpecialChoicesDTO`。"""
        return self._normalize(IdeologyAndSpecialChoicesDTO, raw)

    def normalize_found_pantheon_result(self, raw: Any) -> FoundPantheonResultDTO:
        """归一化 `found_pantheon` 创立万神殿结算载荷为 `FoundPantheonResultDTO`。"""
        return self._normalize(FoundPantheonResultDTO, raw)

    def normalize_found_or_enhance_religion_result(
        self, raw: Any
    ) -> FoundOrEnhanceReligionResultDTO:
        """归一化 `found_or_enhance_religion` 创教/强教/改革结算载荷为 `FoundOrEnhanceReligionResultDTO`。"""
        return self._normalize(FoundOrEnhanceReligionResultDTO, raw)

    def normalize_set_faith_purchase_pref_result(
        self, raw: Any
    ) -> SetFaithPurchasePrefResultDTO:
        """归一化 `set_faith_purchase_preference` 自动信仰购买偏好结算载荷为 `SetFaithPurchasePrefResultDTO`。"""
        return self._normalize(SetFaithPurchasePrefResultDTO, raw)

    def normalize_choose_ideology_result(self, raw: Any) -> ChooseIdeologyResultDTO:
        """归一化 `choose_ideology` 意识形态首立/革命结算载荷为 `ChooseIdeologyResultDTO`。"""
        return self._normalize(ChooseIdeologyResultDTO, raw)

    def normalize_choose_great_person_result(self, raw: Any) -> ChooseGreatPersonResultDTO:
        """归一化 `choose_free_great_person` 自由/信仰/玛雅伟人结算载荷为 `ChooseGreatPersonResultDTO`。"""
        return self._normalize(ChooseGreatPersonResultDTO, raw)

    def normalize_choose_archaeology_result(self, raw: Any) -> ChooseArchaeologyResultDTO:
        """归一化 `choose_archaeology_action` 考古发掘抉择结算载荷为 `ChooseArchaeologyResultDTO`。"""
        return self._normalize(ChooseArchaeologyResultDTO, raw)

    # -----------------------------------------------------------------------
    # M2V2-WPD：主外交、双边交易、AI 外交弹窗与城邦外交（7 项）
    # -----------------------------------------------------------------------

    def normalize_diplomacy_overview(self, raw: Any) -> DiplomacyOverviewDTO:
        """归一化 `get_diplomacy_overview` 主外交态势、生效交易与可交易池载荷为 `DiplomacyOverviewDTO`。"""
        return self._normalize(DiplomacyOverviewDTO, raw)

    def normalize_pending_diplo_prompt(self, raw: Any) -> PendingDiploPromptDTO:
        """归一化 `get_pending_diplo_prompt` AI 主动外交弹窗载荷为 `PendingDiploPromptDTO`。"""
        return self._normalize(PendingDiploPromptDTO, raw)

    def normalize_city_states_overview(self, raw: Any) -> CityStatesOverviewDTO:
        """归一化 `get_city_states_overview` 城邦外交全览载荷为 `CityStatesOverviewDTO`。"""
        return self._normalize(CityStatesOverviewDTO, raw)

    def normalize_propose_deal_result(self, raw: Any) -> ProposeDealResultDTO:
        """归一化 `propose_or_execute_deal` 双边交易询价/成交结算载荷为 `ProposeDealResultDTO`。"""
        return self._normalize(ProposeDealResultDTO, raw)

    def normalize_diplomacy_action_result(self, raw: Any) -> DiplomacyActionResultDTO:
        """归一化 `execute_diplomacy_action` 主动外交动作结算载荷为 `DiplomacyActionResultDTO`。"""
        return self._normalize(DiplomacyActionResultDTO, raw)

    def normalize_respond_diplo_prompt_result(self, raw: Any) -> RespondDiploPromptResultDTO:
        """归一化 `respond_to_diplo_prompt` AI 弹窗应答结算载荷为 `RespondDiploPromptResultDTO`。"""
        return self._normalize(RespondDiploPromptResultDTO, raw)

    def normalize_city_state_action_result(self, raw: Any) -> CityStateActionResultDTO:
        """归一化 `execute_city_state_action` 城邦 10 类操作结算载荷为 `CityStateActionResultDTO`。"""
        return self._normalize(CityStateActionResultDTO, raw)

    # -----------------------------------------------------------------------
    # M2V2-WPE：BNW 世界系统（商路 / 间谍 / 世界议会 / 文化巨作 / 统计胜利，9 项）
    # -----------------------------------------------------------------------

    def normalize_trade_routes_overview(self, raw: Any) -> TradeRoutesOverviewDTO:
        """归一化 `get_trade_routes_overview` 商路总览载荷为 `TradeRoutesOverviewDTO`。"""
        return self._normalize(TradeRoutesOverviewDTO, raw)

    def normalize_espionage_overview(self, raw: Any) -> EspionageOverviewDTO:
        """归一化 `get_espionage_overview` 间谍总览载荷为 `EspionageOverviewDTO`。"""
        return self._normalize(EspionageOverviewDTO, raw)

    def normalize_world_congress_overview(self, raw: Any) -> WorldCongressOverviewDTO:
        """归一化 `get_world_congress_overview` 世界议会总览载荷为 `WorldCongressOverviewDTO`。"""
        return self._normalize(WorldCongressOverviewDTO, raw)

    @staticmethod
    def _sanitize_great_work_detail(work: Any) -> Any:
        """清洗单件巨作载荷中 Civ5 原生 `Game.GetGreatWorkEra` 返回的非整数时代文本。

        《文明5：BNW》原生 API `Game.GetGreatWorkEra(workIndex)` 实机返回本地化时代字符串
        （如 `"文藝復興時代 (西元前3880)"`），而非整数 `era_id`。此方法在不修改入参的前提下，
        将非整数字符串安全降级为 `era_id=None`，并在 `era_short` 为空时保留该文本，防止
        `CultureTourismOverviewDTO` 强类型校验失败。
        """
        if not isinstance(work, dict):
            return work
        era_val = work.get("era_id")
        if era_val is None or (isinstance(era_val, int) and not isinstance(era_val, bool)):
            return work
        copied = dict(work)
        if isinstance(era_val, str):
            stripped = era_val.strip()
            try:
                copied["era_id"] = int(stripped)
            except ValueError:
                copied["era_id"] = None
                if stripped and not copied.get("era_short"):
                    copied["era_short"] = stripped
        else:
            copied["era_id"] = None
        return copied

    def normalize_culture_and_tourism_overview(self, raw: Any) -> CultureTourismOverviewDTO:
        """归一化 `get_culture_and_tourism_overview` 文化旅游与巨作总览载荷为 `CultureTourismOverviewDTO`。"""
        if isinstance(raw, dict):
            sanitized = dict(raw)
            if isinstance(raw.get("my_great_work_slots"), list):
                new_buildings: list[Any] = []
                for bld in raw["my_great_work_slots"]:
                    if isinstance(bld, dict) and isinstance(bld.get("slots"), list):
                        new_bld = dict(bld)
                        new_bld["slots"] = [
                            (
                                {**slot, "work": self._sanitize_great_work_detail(slot.get("work"))}
                                if isinstance(slot, dict) and "work" in slot
                                else slot
                            )
                            for slot in bld["slots"]
                        ]
                        new_buildings.append(new_bld)
                    else:
                        new_buildings.append(bld)
                sanitized["my_great_work_slots"] = new_buildings
            if isinstance(raw.get("global_swappable_works"), list):
                sanitized["global_swappable_works"] = [
                    (
                        {**item, "work": self._sanitize_great_work_detail(item.get("work"))}
                        if isinstance(item, dict) and "work" in item
                        else item
                    )
                    for item in raw["global_swappable_works"]
                ]
            return self._normalize(CultureTourismOverviewDTO, sanitized)
        return self._normalize(CultureTourismOverviewDTO, raw)

    def normalize_victory_and_demographics(self, raw: Any) -> VictoryDemographicsDTO:
        """归一化 `get_victory_and_demographics` F9 统计与五大胜利进度载荷为 `VictoryDemographicsDTO`。"""
        return self._normalize(VictoryDemographicsDTO, raw)

    def normalize_manage_trade_unit_result(self, raw: Any) -> ManageTradeUnitResultDTO:
        """归一化 `manage_trade_unit` 商路单位操作结算载荷为 `ManageTradeUnitResultDTO`。"""
        return self._normalize(ManageTradeUnitResultDTO, raw)

    def normalize_manage_espionage_result(self, raw: Any) -> ManageEspionageResultDTO:
        """归一化 `manage_espionage` 间谍操作结算载荷为 `ManageEspionageResultDTO`。"""
        return self._normalize(ManageEspionageResultDTO, raw)

    def normalize_world_congress_action_result(
        self, raw: Any
    ) -> WorldCongressActionResultDTO:
        """归一化 `execute_world_congress_action` 世界议会操作结算载荷为 `WorldCongressActionResultDTO`。"""
        return self._normalize(WorldCongressActionResultDTO, raw)

    def normalize_manage_great_works_result(self, raw: Any) -> ManageGreatWorksResultDTO:
        """归一化 `manage_great_works` 巨作管理操作结算载荷为 `ManageGreatWorksResultDTO`。"""
        return self._normalize(ManageGreatWorksResultDTO, raw)

    # -----------------------------------------------------------------------
    # M2V2-WPF：Oracle 超人类后台评判通道（仅限 CLI 调用，严禁注册为 MCP Tool）
    # -----------------------------------------------------------------------

    def normalize_oracle_eval_snapshot(self, raw: Any) -> OracleEvalSnapshotDTO:
        """归一化 `get_oracle_eval_snapshot` 超人类后台评判快照载荷为 `OracleEvalSnapshotDTO`。"""
        return self._normalize(OracleEvalSnapshotDTO, raw)


__all__: list[str] = ["LivePayloadNormalizer"]
