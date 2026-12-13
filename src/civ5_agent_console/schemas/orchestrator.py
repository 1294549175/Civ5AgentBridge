"""模块 4（基于 LangGraph 的三层指挥链编排引擎）核心编排共享纯 DTO 契约层。

模块职责：
    定义模块 4 四大无头核心子包（`foundation`、`game_adapter`、`agent_graph`、`control_plane`）
    与伴生交互壳（`M6-Lite` / 未来 `M6 TUI`）之间跨边界共享的纯数据契约模型：
    1. 模块 4 专属强校验基类 `Civ5OrchestratorBaseDTO`（继承 `Civ5BaseDTO`，覆写 `extra="forbid"`）；
    2. 全部 15 个编排领域 `enum.StrEnum` 枚举（自治档位、战术图层、短码类别、对齐 M2 8 类高危域、
       双轨任务类型、战术姿态、微预案触发与动作、Tier 1/2 唤醒原因、五大闸门类别、故障源节点、
       闸门批复动作、收尾同步状态、原子控制指令分类）；
    3. 四大分组共 30 个核心编排 DTO（媒体引用与短码同步、战略文书/账本/两段式交接/双轨任务包、
       原子游戏指令/执行回执/只读回执/清障/收尾/适配器故障、隔离消息轨/模型单步产出/统一人类闸门）。

依赖边界与关联红线（M4-R01 ~ M4-R08 / C0-D1 / AC-02 / AC-04）：
    - 仅允许依赖 Python 标准库、`pydantic`（v2）及同包 `.common`、`.llm`；
    - 严禁导入 `langgraph`、`mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`openai`、`PIL`、`textual`
      或任何运行态子包（`mcp_server`、`llm_gateway`、`orchestrator`、`cli_console`）；
    - 严禁调用 `print()`、直接访问 `sys.stdout`、读取环境变量或执行任何磁盘/网络 I/O；
    - 严守 `M4-R04` 媒体外置铁律：图像引用仅允许短标识符，严格阻断二进制字节与 Base64 混入图状态；
    - 严守决策 5 用户显式裁定：`AtomicGameCommandDTO` 绝不携带任何 `HighRiskGrantDTO` 授权字段。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
import json
import math
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .common import Civ5BaseDTO
from .llm import LLMMessageRole, StopReasonEnum, TokenUsageDTO, ToolCallDTO

# 不可变图像引用 ID 的最大允许字符长度（阻断伪装成 ID 的长 Base64 图像载荷）
_MAX_IMAGE_REF_ID_LEN: int = 128

# 常见图像格式（PNG / GIF / WebP / BMP）的原始 Base64 头部特征前缀
_BASE64_IMAGE_SIGNATURES: tuple[str, ...] = (
    "iVBORw0KGgo",
    "R0lGODlh",
    "R0lGODdh",
    "UklGR",
)

# 标准 SHA-256 十六进制摘要正则
_SHA256_HEX_RE: re.Pattern[str] = re.compile(r"^[0-9a-fA-F]{64}$")

# AtomicGameCommandDTO.params 中严禁夹带的授权键名（去除非字母数字并转小写后的归一化集合）
_FORBIDDEN_NORMALIZED_GRANT_KEYS: frozenset[str] = frozenset(
    {
        "grant",
        "grants",
        "grantid",
        "grantids",
        "highriskgrant",
        "highriskgrants",
        "expectedgrantid",
        "expectedgrantids",
        "approvedgrant",
        "approvedgrants",
        "proposedgrant",
        "proposedgrants",
    }
)

# HighRiskGrantDTO 除 domain 外的结构特征字段集合（用于识别无显式外层键名的序列化授权字典）
_GRANT_SIGNATURE_SIBLING_KEYS: frozenset[str] = frozenset(
    {
        "grant_id",
        "target_refs",
        "max_gold_cost",
        "max_uses",
        "rationale",
        "expires_turn",
    }
)


# =============================================================================
# 一、 内部通用字段清洗与安全护栏校验助手
# =============================================================================


def _reject_bool_as_int(value: Any, field_label: str) -> Any:
    """拦截布尔值伪装成整数（因 Python 中 `bool` 是 `int` 的子类）。

    做什么：
        在 Pydantic 字段前置校验阶段检查输入是否为 `bool`，若是则立即抛出 `ValueError`。

    为什么这么做：
        实体 ID、回合号与引用字段（`str | int`）在非严格模式下可能将 `True`/`False` 静默转为 `1`/`0`，
        前置显式拦截可消除跨层调用中的隐式类型污染。
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_label} 不允许传入布尔值")
    return value


def _validate_non_blank_str(value: str, field_label: str, *, forbid_inner_ws: bool = False) -> str:
    """校验字符串去除首尾空白后非空，并可选禁止内部空白字符。

    做什么：
        清理首尾空白并验证非空；当 `forbid_inner_ws=True` 时进一步拒绝包含空格、换行或制表符的标识符。

    为什么这么做：
        编排状态中的各类 ID（`game_id`、`grant_id`、`task_id`、`interrupt_id`、工具名等）是跨节点对账与
        幂等去重的锚点，必须杜绝空串或纯空白键值。
    """
    if not isinstance(value, str):
        raise ValueError(f"{field_label} 必须为字符串")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_label} 不能为空或纯空白字符串")
    if forbid_inner_ws and any(ch.isspace() for ch in stripped):
        raise ValueError(f"{field_label} 内部不能包含空白字符")
    return stripped


def _validate_entity_ref(value: Any, field_label: str) -> str | int:
    """校验兼容实体短码（如 `'U1'`、`'C2'`）与真实整数 ID 的双模实体引用。

    做什么：
        拒绝布尔值与空/含空白字符串，仅放行纯净的整数 ID 或紧致短码字符串。

    为什么这么做（决策 4）：
        `game_adapter` 与 `agent_graph` 的所有实体引用同时兼容地图短码与真实数字 ID，
        统一在此收敛格式校验可防止脏引用流入短码解析表或高危授权比对器。
    """
    _reject_bool_as_int(value, field_label)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return _validate_non_blank_str(value, field_label, forbid_inner_ws=True)
    raise ValueError(f"{field_label} 必须为非空短码字符串或整数 ID")


def _validate_entity_ref_list(values: Any, field_label: str) -> list[str | int]:
    """批量校验实体引用列表中的每一个元素合法且非布尔值。

    做什么：
        确认输入为列表（非字典/字符串），并逐元素执行 `_validate_entity_ref` 清洗。

    为什么这么做：
        供 `HighRiskGrantDTO.target_refs`、`TaskPackageDTO.actor_refs` 等列表字段复用，
        防止列表中混入空短码或布尔值。
    """
    if not isinstance(values, list):
        raise ValueError(f"{field_label} 必须为列表")
    return [_validate_entity_ref(item, f"{field_label}[{idx}]") for idx, item in enumerate(values)]


def _validate_safe_image_ref_id(value: str, field_label: str = "image_ref_id") -> str:
    """严格校验不可变态势图引用 ID，拦截 Base64 图像载荷、Data URL、空白与本地路径。

    做什么：
        1. 校验非空且长度不超过 `_MAX_IMAGE_REF_ID_LEN`（128）；
        2. 拒绝任何首尾或内部空白字符（空格、制表符、换行）；
        3. 拒绝 `data:` / `data:image/` 前缀；
        4. 拒绝路径分隔符与盘符/Base64 特征符（`/`、`\\`、`:`、`=`、`+`）；
        5. 拒绝常见图像魔数的 Base64 编码前缀（如 PNG `iVBORw0KGgo`）以及长度 >= 64 且无分隔符的疑似裸编码块。

    为什么这么做（M4-R04 / AC-04.4）：
        LangGraph `State` 与 SQLite Checkpointer 严禁持久化 PNG 二进制字节或 Base64 字符串，
        否则会严重破坏 KV-Cache 前缀并导致百回合 Checkpoint 库急剧膨胀；在契约层硬性拦截可从源头杜绝误塞。
    """
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field_label} 不能为空字符串")
    if len(value) > _MAX_IMAGE_REF_ID_LEN:
        raise ValueError(
            f"{field_label} 长度不能超过 {_MAX_IMAGE_REF_ID_LEN} 字符（严禁传入原始或 Base64 图像载荷）"
        )
    if any(ch.isspace() for ch in value):
        raise ValueError(f"{field_label} 不能包含任何空白字符")
    if value.lower().startswith("data:"):
        raise ValueError(f"{field_label} 严禁传入 data: URL 或 Base64 图像数据（违反 M4-R04）")
    if any(forbidden in value for forbidden in ("/", "\\", ":", "=", "+")):
        raise ValueError(
            f"{field_label} 严禁包含路径分隔符、盘符或 Base64 编码特征字符（'/'、'\\\\'、':'、'='、'+'）"
        )
    if any(value.startswith(sig) for sig in _BASE64_IMAGE_SIGNATURES):
        raise ValueError(f"{field_label} 疑似包含原始图像魔数 Base64 头（违反 M4-R04）")
    if len(value) >= 64 and "-" not in value and "_" not in value:
        raise ValueError(f"{field_label} 疑似为无分隔符的长编码载荷串，请使用规范短引用 ID")
    return value


def _normalize_alnum_key(key: str) -> str:
    """将字典键名去除非字母数字字符并转为小写，用于防驼峰/连字符变形的授权键名比对。

    做什么：
        移除下划线、连字符与空白等分隔符后统一转小写（如 `'high_risk_grant'` 与 `'highRiskGrant'` 均归为 `'highriskgrant'`）。

    为什么这么做（决策 5 / AC-04.4）：
        防止调用方通过大小写或驼峰变形键名在 `AtomicGameCommandDTO.params` 中偷带序列化高危授权载荷。
    """
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _is_serialized_high_risk_grant_mapping(mapping: Mapping[Any, Any]) -> bool:
    """判断字典/映射对象是否包含高危授权专用键名或匹配 `HighRiskGrantDTO` 的序列化结构。

    做什么：
        1. 检查映射中是否存在归一化后命中 `_FORBIDDEN_NORMALIZED_GRANT_KEYS` 的授权专用键名；
        2. 检查映射自身是否携带属于 `HighRiskDomainEnum` 的 `domain` 值并伴随 `HighRiskGrantDTO` 特征字段。

    为什么这么做（决策 5 / AC-04.4）：
        当 `HighRiskGrantDTO` 经 `model_dump()` 或 JSON 反序列化进入 `params: dict[str, Any]` 时已退化为普通 `dict`，
        仅靠 `isinstance(..., HighRiskGrantDTO)` 无法拦截；结合归一化授权键名与字段结构指纹可从契约层彻底阻断序列化偷带。
    """
    str_keys: set[str] = set()
    for raw_key in mapping.keys():
        if isinstance(raw_key, str):
            str_keys.add(raw_key)
            if _normalize_alnum_key(raw_key) in _FORBIDDEN_NORMALIZED_GRANT_KEYS:
                return True

    if "domain" in str_keys:
        raw_domain = mapping.get("domain")
        domain_val = raw_domain.value if isinstance(raw_domain, StrEnum) else raw_domain
        valid_domains = {member.value for member in HighRiskDomainEnum}
        if isinstance(domain_val, str) and domain_val in valid_domains:
            if str_keys & _GRANT_SIGNATURE_SIBLING_KEYS:
                return True
            if str_keys <= ({"domain"} | _GRANT_SIGNATURE_SIBLING_KEYS):
                return True
    return False


def _contains_high_risk_grant_payload(obj: Any, _seen: set[int] | None = None) -> bool:
    """递归检查任意嵌套容器、模型或 JSON 字符串中是否夹带了 `HighRiskGrantDTO` 实例或其序列化载荷。

    做什么：
        深度遍历 `BaseModel`、`Mapping`、序列/集合及疑似 JSON 编码字符串，同时检测 `HighRiskGrantDTO` 实例、
        授权专用键名与序列化授权字典指纹，并通过 `_seen` 集合防御自引用容器无限递归。

    为什么这么做（决策 5 / AC-04.4）：
        确保 `AtomicGameCommandDTO` 无论是构造期直接传参、`model_dump()` 字典嵌套还是 `model_validate_json()` 反序列化，
        均绝不可能将任何高危授权数据偷渡过 `agent_graph -> game_adapter` 契约边界。
    """
    if isinstance(obj, HighRiskGrantDTO):
        return True

    if isinstance(obj, str):
        stripped = obj.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            try:
                parsed = json.loads(stripped)
            except ValueError:
                return False
            return _contains_high_risk_grant_payload(parsed, _seen)
        return False

    if isinstance(obj, BaseModel):
        seen = _seen if _seen is not None else set()
        obj_id = id(obj)
        if obj_id in seen:
            return False
        seen.add(obj_id)
        return _contains_high_risk_grant_payload(obj.model_dump(), seen)

    if isinstance(obj, Mapping):
        seen = _seen if _seen is not None else set()
        obj_id = id(obj)
        if obj_id in seen:
            return False
        seen.add(obj_id)
        if _is_serialized_high_risk_grant_mapping(obj):
            return True
        return any(
            _contains_high_risk_grant_payload(k, seen)
            or _contains_high_risk_grant_payload(v, seen)
            for k, v in obj.items()
        )

    if isinstance(obj, (list, tuple, set, frozenset)):
        seen = _seen if _seen is not None else set()
        obj_id = id(obj)
        if obj_id in seen:
            return False
        seen.add(obj_id)
        return any(_contains_high_risk_grant_payload(item, seen) for item in obj)

    return False


# =============================================================================
# 二、 模块 4 统一强校验 DTO 基类与 15 个编排领域 StrEnum
# =============================================================================


class Civ5OrchestratorBaseDTO(Civ5BaseDTO):
    """模块 4（LangGraph 三层指挥链编排引擎）专属 Pydantic v2 强校验 DTO 基类。

    做什么：
        继承全仓统一基类 `Civ5BaseDTO` 以保持 `isinstance(obj, Civ5BaseDTO)` 家族兼容，
        并显式覆写 `model_config = ConfigDict(extra="forbid", populate_by_name=True)` 拒绝未知字段。

    为什么这么做（C0-D1 / AC-04.1）：
        已封版的 `schemas/common.py` 中 `Civ5BaseDTO` 采用 `extra="ignore"` 以容忍游戏侧 Lua 诊断元键，
        而模块 4 跨包契约、高危授权与状态图载荷必须严格拦截字段拼写错误或越权夹带字段（如向游戏指令塞入授权对象），
        通过子类收紧可在零修改 `common.py` 的前提下实现严格契约保护。
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class AutonomyModeEnum(StrEnum):
    """三档运行期自治模式枚举。

    做什么：
        标识系统当前处于“严格人在环”“仅异常介入”或“全自动无人值守”档位。

    为什么这么做（M4-R05）：
        供独立内存态 `RuntimeControlService` 托管热切换，由 `HumanGateNode` 与越权申请路由边只读查询。
    """

    STRICT_HUMAN_IN_LOOP = "STRICT_HUMAN_IN_LOOP"
    INTERVENE_ON_ANOMALY = "INTERVENE_ON_ANOMALY"
    FULL_AUTONOMOUS = "FULL_AUTONOMOUS"


class TacticalOverlayEnum(StrEnum):
    """离屏尖顶六边形态势图可选战术叠加图层枚举。

    做什么：
        声明在基础地形/河流/道路/迷雾底图之上按需叠加绘制的战术可视化图层类别。

    为什么这么做：
        供 `MapViewportSpecDTO` 记录每张渲染 PNG 的图层构成，支撑局部高亮看图工具与 Web HUD 检索。
    """

    SHORT_CODE_BADGES = "SHORT_CODE_BADGES"
    THREAT_AND_RANGE = "THREAT_AND_RANGE"
    MOVEMENT_AND_PATH = "MOVEMENT_AND_PATH"
    ZOC_HIGHLIGHT = "ZOC_HIGHLIGHT"
    RESOURCE_MARKERS = "RESOURCE_MARKERS"
    YIELD_ICONS = "YIELD_ICONS"
    BORDER_AND_FOG = "BORDER_AND_FOG"
    FOCUS_TARGETS = "FOCUS_TARGETS"


class ShortCodeEntityKindEnum(StrEnum):
    """本回合态势图实体短码类别枚举。

    做什么：
        区分我方单位（`U*`）、可见敌军（`E*`）、我方城市（`C*`）、敌方城市（`X*`）与城邦（`S*`）五类实体。

    为什么这么做（决策 4）：
        使 `ShortCodeResolverPort` 能在双向解析时执行类型安全校验（如防止将城市短码误传给单位动作）。
    """

    OUR_UNIT = "OUR_UNIT"
    ENEMY_UNIT = "ENEMY_UNIT"
    OUR_CITY = "OUR_CITY"
    ENEMY_CITY = "ENEMY_CITY"
    CITY_STATE = "CITY_STATE"


class HighRiskDomainEnum(StrEnum):
    """高危写操作授权领域枚举（100% 对齐模块 2 全部 8 类 `RiskCategoryLiteral`）。

    做什么：
        枚举需要 Tier 1《工作文书》显式签发 `HighRiskGrantDTO` 方可放行的 8 类高危游戏写操作域。

    为什么这么做（决策 5 / AC-04.2）：
        与 `schemas.common.RiskCategoryLiteral` 保持 1:1 严格同名对齐，确保 `PlanAuditNode` 与
        `Tier3ExecutorNode` 在核对高危授权与三态消费账本时零映射歧义。
    """

    DECLARE_WAR = "DECLARE_WAR"
    CITY_PURCHASE = "CITY_PURCHASE"
    END_TURN = "END_TURN"
    UNIT_MISSION_HIGH_RISK = "UNIT_MISSION_HIGH_RISK"
    CITY_DESTRUCTIVE = "CITY_DESTRUCTIVE"
    IDEOLOGY_REVOLUTION = "IDEOLOGY_REVOLUTION"
    DIPLOMACY_HIGH_RISK = "DIPLOMACY_HIGH_RISK"
    ESPIONAGE_COUP = "ESPIONAGE_COUP"


class TaskKindEnum(StrEnum):
    """Tier 2 参谋长任务包双轨分类枚举。

    做什么：
        区分单步确定性内政/外交宏指令（`MACRO_ATOMIC`）与需步进展开的空间单位战术任务（`TACTICAL_UNIT`）。

    为什么这么做：
        驱动 `TaskPackageDTO` 双轨必填校验以及 `Tier3ExecutorNode` 内部“直通执行 vs 快通道/Kev 战术微循环”分流。
    """

    MACRO_ATOMIC = "MACRO_ATOMIC"
    TACTICAL_UNIT = "TACTICAL_UNIT"


class TacticalPostureEnum(StrEnum):
    """空间单位战术任务包执行姿态枚举。

    做什么：
        表达参谋长赋予该战术任务包的机动与交战姿态（推进、固守、撤退保命、侦察、护卫、平民作业、转场）。

    为什么这么做：
        为 `Tier3ExecutorNode` 规则快通道准入、18 维候选动作特征提取与微预案兜底提供结构化意图锚点。
    """

    OFFENSIVE_PUSH = "OFFENSIVE_PUSH"
    DEFENSIVE_HOLD = "DEFENSIVE_HOLD"
    RETREAT_PRESERVE = "RETREAT_PRESERVE"
    RECON_EXPLORE = "RECON_EXPLORE"
    ESCORT_PROTECT = "ESCORT_PROTECT"
    CIVILIAN_WORK = "CIVILIAN_WORK"
    REDEPLOY_TRANSIT = "REDEPLOY_TRANSIT"


class MicroContingencyTriggerEnum(StrEnum):
    """战术任务包枚举化微预案触发条件枚举。

    做什么：
        定义 `Tier3ExecutorNode` 步前预检可直接用确定性规则判定的局部战场微扰情形。

    为什么这么做：
        当集火目标已被前序友军消灭或落点被占时，无需中断队列重唤醒大模型，即可匹配预置微预案就地消化。
    """

    PRIMARY_TARGET_ELIMINATED = "PRIMARY_TARGET_ELIMINATED"
    TARGET_TILE_OCCUPIED = "TARGET_TILE_OCCUPIED"
    INSUFFICIENT_MOVEMENT = "INSUFFICIENT_MOVEMENT"
    HP_BELOW_THRESHOLD = "HP_BELOW_THRESHOLD"
    UNFAVORABLE_COMBAT_ODDS = "UNFAVORABLE_COMBAT_ODDS"
    NEW_ADJACENT_THREAT = "NEW_ADJACENT_THREAT"


class MicroContingencyActionEnum(StrEnum):
    """战术任务包枚举化微预案命中后的确定性处置动作枚举。

    做什么：
        规定微预案触发条件命中时 `Tier3ExecutorNode` 应采取的确定性替代动作或主动升格策略。

    为什么这么做：
        将微预案严格收敛为有限确定性动作集合，杜绝自由文本微预案在零 LLM 执行器中无法可靠解释的问题。
    """

    SWITCH_FALLBACK_TARGET = "SWITCH_FALLBACK_TARGET"
    MOVE_FALLBACK_TILE = "MOVE_FALLBACK_TILE"
    FORTIFY_IN_PLACE = "FORTIFY_IN_PLACE"
    HEAL_IN_PLACE = "HEAL_IN_PLACE"
    SKIP_UNIT_TURN = "SKIP_UNIT_TURN"
    ABORT_AND_ESCALATE_LEVEL1 = "ABORT_AND_ESCALATE_LEVEL1"


class AdvisorWakeupReasonEnum(StrEnum):
    """唤醒 `Tier1Subgraph`（战略顾问子图）的上下文原因枚举。

    做什么：
        标识本次进入顾问子图是由回合初开局、人类修订意见、提问已答复、紧急插入、Tier 3 `LEVEL 2` 警报、
        全自动越权审批、清障超限升格、AI 回合外交弹窗、进程崩溃残局重扫或故障恢复重试触发。

    为什么这么做（M4-R07 / M4-SYNC-01）：
        让 `Tier1Subgraph` 在同一 append-only 消息轨尾部精准拼接增量唤醒提示词，避免丢失同回合前序记忆。
    """

    TURN_INITIAL = "TURN_INITIAL"
    HUMAN_DIRECTIVE_REVISION = "HUMAN_DIRECTIVE_REVISION"
    HUMAN_QUESTION_ANSWERED = "HUMAN_QUESTION_ANSWERED"
    URGENT_HUMAN_INTERJECTION = "URGENT_HUMAN_INTERJECTION"
    TIER3_LEVEL2_ESCALATION = "TIER3_LEVEL2_ESCALATION"
    AUTO_GRANT_ESCALATION_REVIEW = "AUTO_GRANT_ESCALATION_REVIEW"
    BLOCKER_SWEEP_ESCALATION = "BLOCKER_SWEEP_ESCALATION"
    AI_TURN_DIPLO_PROMPT = "AI_TURN_DIPLO_PROMPT"
    CRASH_RECOVERY_RESYNC = "CRASH_RECOVERY_RESYNC"
    INFRA_FAULT_RETRY = "INFRA_FAULT_RETRY"


class ChiefWakeupReasonEnum(StrEnum):
    """唤醒 `Tier2Subgraph`（战术参谋长子图）的上下文原因枚举。

    做什么：
        标识本次进入参谋长子图是由工作文书首次下发、静态预审打回自纠、越权裁决返回、Tier 3 `LEVEL 1` 重排、
        回合末硬阻塞清障补单、进程崩溃残局重扫或故障恢复重试触发。

    为什么这么做：
        支撑参谋长在隔离 `chief_messages` 轨迹上按具体打回/异常原因定向补单或重拆，最大化 KV-Cache 复用。
    """

    DIRECTIVE_DISPATCHED = "DIRECTIVE_DISPATCHED"
    PLAN_AUDIT_REJECTED = "PLAN_AUDIT_REJECTED"
    GRANT_ESCALATION_RESOLVED = "GRANT_ESCALATION_RESOLVED"
    TIER3_LEVEL1_REPLAN = "TIER3_LEVEL1_REPLAN"
    TURN_BLOCKER_SWEEP = "TURN_BLOCKER_SWEEP"
    CRASH_RECOVERY_RESYNC = "CRASH_RECOVERY_RESYNC"
    INFRA_FAULT_RETRY = "INFRA_FAULT_RETRY"


class GateKindEnum(StrEnum):
    """统一纯确定性人类闸门（`HumanGateNode`）五大挂起/代决场景类别枚举。

    做什么：
        区分工作文书草案审批、模型主动提问、高危越权增补申请、AI 回合外交弹窗拍板以及基础设施故障恢复五类闸门。

    为什么这么做（M4-R06）：
        全图唯一 `interrupt()` 节点凭此枚举结合当前自治模式判定：基础设施故障强制挂起，其余四类按档位挂起或自动代决。
    """

    DIRECTIVE_APPROVAL = "DIRECTIVE_APPROVAL"
    MODEL_QUESTION = "MODEL_QUESTION"
    GRANT_ESCALATION = "GRANT_ESCALATION"
    AI_DIPLO_PROMPT = "AI_DIPLO_PROMPT"
    INFRA_FAULT_RECOVERY = "INFRA_FAULT_RECOVERY"


class FaultSourceNodeEnum(StrEnum):
    """基础设施故障捕获源节点标识枚举。

    做什么：
        标记捕获到 `Civ5LlmError` 或不可自愈 MCP 断连的具体图节点（回合初、Tier 1、Tier 2、Tier 3、清障、收尾）。

    为什么这么做（决策 7 / M4-R06）：
        当玩家在 `HumanGateNode` 完成热切换模型或重连游戏并发出 `RETRY_FAILED_NODE` 后，父图凭此字段精准回跳原受阻节点续跑。
    """

    TURN_INIT = "TURN_INIT"
    TIER1_SUBGRAPH = "TIER1_SUBGRAPH"
    TIER2_SUBGRAPH = "TIER2_SUBGRAPH"
    TIER3_EXECUTOR = "TIER3_EXECUTOR"
    TURN_BLOCKER_SWEEP = "TURN_BLOCKER_SWEEP"
    TURN_TAIL_SYNC = "TURN_TAIL_SYNC"


class GateReplyActionEnum(StrEnum):
    """人类闸门恢复批复动作枚举。

    做什么：
        标准化玩家对挂起闸门下达的批准、修订驳回、拒绝、回答提问、故障修复后重试原节点或中止托管会话指令。

    为什么这么做：
        使 `HumanGateNode` 恢复后的条件路由边保持 100% 纯确定性分支判断，无需用自然语言解析玩家意图。
    """

    APPROVE = "APPROVE"
    REVISE = "REVISE"
    REJECT = "REJECT"
    ANSWER_QUESTION = "ANSWER_QUESTION"
    RETRY_FAILED_NODE = "RETRY_FAILED_NODE"
    ABORT_SESSION = "ABORT_SESSION"


class TailSyncStatusEnum(StrEnum):
    """广义单回合收尾结束回合与跨回合监听状态枚举。

    做什么：
        精确对应 `DeterministicGamePort.end_turn_and_wait_sync` 的四种确定性返回结局：
        新回合就绪、AI 回合外交弹窗打断、尚存阻塞未结束回合、分片轮询心跳超时。

    为什么这么做：
        供 `TurnTailSyncNode` 决定结束当前 `thread_id`、唤醒同回合 `Tier1Subgraph` 应答外交或继续下一分片轮询。
    """

    NEXT_TURN_READY = "NEXT_TURN_READY"
    DIPLO_PROMPT_INTERRUPTED = "DIPLO_PROMPT_INTERRUPTED"
    BLOCKED_NOT_ENDED = "BLOCKED_NOT_ENDED"
    WAIT_HEARTBEAT_TIMEOUT = "WAIT_HEARTBEAT_TIMEOUT"


class AtomicCommandCategoryEnum(StrEnum):
    """发往 `DeterministicGamePort.execute_command` 的原子游戏写指令领域分类枚举。

    做什么：
        完整覆盖模块 2 全部写工具域（单位步进/晋升/任务、城市生产/买断/市民与状态/占领处置、
        科研政策、宗教意识形态、双边外交交易与行动、外交弹窗应答、城邦行动、商队间谍议会巨作）。

    为什么这么做：
        辅助 `agent_graph` 高危分类核验器与 `game_adapter` 工具分发器按标准化领域路由并生成执行摘要。
    """

    UNIT_STEP = "UNIT_STEP"
    UNIT_PROMOTE = "UNIT_PROMOTE"
    UNIT_MISSION = "UNIT_MISSION"
    CITY_PRODUCTION = "CITY_PRODUCTION"
    CITY_PURCHASE = "CITY_PURCHASE"
    CITY_CITIZENS_AND_STATUS = "CITY_CITIZENS_AND_STATUS"
    CITY_CAPTURE_RESOLVE = "CITY_CAPTURE_RESOLVE"
    TECH_AND_POLICY = "TECH_AND_POLICY"
    RELIGION_AND_IDEOLOGY = "RELIGION_AND_IDEOLOGY"
    DIPLOMACY_DEAL_AND_ACTION = "DIPLOMACY_DEAL_AND_ACTION"
    DIPLO_PROMPT_RESPONSE = "DIPLO_PROMPT_RESPONSE"
    CITY_STATE_ACTION = "CITY_STATE_ACTION"
    WORLD_SYSTEMS = "WORLD_SYSTEMS"


# =============================================================================
# 三、 分组 A：媒体引用、短码映射与回合态势同步 DTO（6 个）
# =============================================================================


class MapViewportSpecDTO(Civ5OrchestratorBaseDTO):
    """离屏渲染六边形空间态势图的视口范围与图层元数据契约。

    做什么：
        记录态势图的中心地块坐标、视野半径、是否全景自适应、缩放倍率、叠加战术图层列表及输出像素尺寸。

    为什么这么做：
        与 `ImageRefDTO` 一并持久化在媒体资产索引中，供模型理解图片空间覆盖范围及 `M6-Lite` 看图窗展示元数据。
    """

    center_x: int = 0
    center_y: int = 0
    radius: int = Field(default=6, ge=0)
    is_full_overview: bool = False
    zoom_scale: float = Field(default=1.0, gt=0.0)
    overlays: list[TacticalOverlayEnum] = Field(default_factory=list)
    width_px: int = Field(default=1280, gt=0)
    height_px: int = Field(default=720, gt=0)

    @field_validator("center_x", "center_y", "radius", "width_px", "height_px", mode="before")
    @classmethod
    def _check_int_fields_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入视口整数坐标与像素宽高字段。"""
        return _reject_bool_as_int(value, "MapViewportSpecDTO 整数字段")

    @field_validator("zoom_scale")
    @classmethod
    def _check_finite_zoom(cls, value: float) -> float:
        """校验缩放系数为正有限浮点数，防止 `NaN` 或 `Inf` 破坏 JSON 序列化。"""
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError("MapViewportSpecDTO.zoom_scale 必须为大于 0 的有限浮点数")
        return value


class ImageRefDTO(Civ5OrchestratorBaseDTO):
    """不可变态势图资产轻量引用契约（严禁包含任何二进制字节或 Base64 图像载荷）。

    做什么：
        承载由 `MediaAssetStorePort.put_png` 签发的全局唯一 `image_ref_id`、所属对局与回合、视口规格、
        可选 SHA-256 校验和、文件字节大小及创建时间。

    为什么这么做（M4-R04 / AC-04.4）：
        作为 LangGraph `State` 与 Checkpointer 中唯一合法的图像载体，确保图像仅在 `ModelFactory` 出站前按需延迟读盘。
    """

    image_ref_id: str = Field(min_length=1)
    game_id: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    viewport: MapViewportSpecDTO
    sha256: str = ""
    byte_size: int = Field(default=0, ge=0)
    created_at_iso: str = ""

    @field_validator("turn_number", "byte_size", mode="before")
    @classmethod
    def _check_int_not_bool(cls, value: Any) -> Any:
        """拦截布尔值伪装为回合号或字节大小。"""
        return _reject_bool_as_int(value, "ImageRefDTO 整数字段")

    @field_validator("image_ref_id")
    @classmethod
    def _check_safe_image_ref_id(cls, value: str) -> str:
        """强制执行反 Base64、反 `data:image/`、反空白与反路径分隔符安全护栏。"""
        return _validate_safe_image_ref_id(value, "ImageRefDTO.image_ref_id")

    @field_validator("game_id")
    @classmethod
    def _check_game_id(cls, value: str) -> str:
        """校验 `game_id` 去除首尾空白后非空且不含路径或 `data:` 载荷。"""
        cleaned = _validate_non_blank_str(value, "ImageRefDTO.game_id", forbid_inner_ws=True)
        if cleaned.lower().startswith("data:"):
            raise ValueError("ImageRefDTO.game_id 严禁传入 data: URL")
        return cleaned

    @field_validator("sha256")
    @classmethod
    def _check_sha256_format(cls, value: str) -> str:
        """当提供 `sha256` 时校验其必须为标准 64 位十六进制哈希串，阻断借该字段偷塞 Base64。"""
        stripped = value.strip()
        if not stripped:
            return ""
        if not _SHA256_HEX_RE.fullmatch(stripped):
            raise ValueError("ImageRefDTO.sha256 若非空则必须为 64 位十六进制 SHA-256 字符串")
        return stripped.lower()


class ShortCodeEntryDTO(Civ5OrchestratorBaseDTO):
    """本回合地图实体短码与真实游戏实体双向映射条目契约。

    做什么：
        将地图短码映射到供 LLM 展示与查询的语义化实体标识字符串 `entity_id`。
        我军和敌军使用 `owner_id:raw_id:Type`，可用 `旧类型->新类型` 表示升级；
        我城和敌城使用 `owner_id:city_id(人口)`，城邦使用 `城邦短码:城邦ID(人口)`，未知人口写作 `(?)`。

    为什么这么做（决策 4）：
        为避免共享契约耦合各类实体的编码规则，本 DTO 仅约束标识为非空且无空白的字符串。
        语义标识与底层 MCP 数字 ID 之间的构造和反解由 Layer 1 的 `game_adapter/short_codes.py` 负责。
    """

    short_code: str = Field(min_length=1)
    entity_id: str = Field(description="供 LLM 展示与查询的语义化实体标识，必填且不得包含空白字符")
    entity_kind: ShortCodeEntityKindEnum
    display_name: str = ""
    x: int | None = None
    y: int | None = None
    owner_player_id: int | None = None

    @field_validator("entity_id", mode="before")
    @classmethod
    def _check_entity_id(cls, value: Any) -> str:
        """在类型转换前拒绝非字符串、空串及任何空白，原样保留合法标识以保证查询一致。

        统一抛出 ValueError，让 Pydantic 包装为 ValidationError，供媒体存储层按既有路径处理。
        """
        if not isinstance(value, str):
            raise ValueError("ShortCodeEntryDTO.entity_id 必须为字符串")
        if not value or any(ch.isspace() for ch in value):
            raise ValueError("ShortCodeEntryDTO.entity_id 不能为空或包含空白字符")
        return value

    @field_validator("x", "y", "owner_player_id", mode="before")
    @classmethod
    def _check_optional_ints_not_bool(cls, value: Any) -> Any:
        """在整数转换前拦截布尔值，避免将其误作坐标或归属玩家 ID。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "ShortCodeEntryDTO 整数字段")

    @field_validator("short_code")
    @classmethod
    def _check_short_code(cls, value: str) -> str:
        """校验短码非空且内部不含空白字符。"""
        return _validate_non_blank_str(value, "ShortCodeEntryDTO.short_code", forbid_inner_ws=True)


class UnitSurvivalSnapshotDTO(Civ5OrchestratorBaseDTO):
    """回合初我方单位存活与剩余生命值快照契约。

    做什么：
        记录单个我方单位在当前回合初的真实 `unit_id`、短码、兵种类型、当前/最大生命值、坐标及存活标志。

    为什么这么做：
        供 `TurnInitNode` 传给 `TrajectoryLoggerPort.backfill_turn_outcomes`，异步回填上一回合 `jev_traj_v1`
        战术样本的 `survived_next_turn` 与实战交换得分。
    """

    unit_id: int
    short_code: str = ""
    unit_type: str = Field(min_length=1)
    hp: int = Field(ge=0)
    max_hp: int = Field(default=100, ge=1)
    x: int | None = None
    y: int | None = None
    alive: bool = True

    @field_validator("unit_id", "hp", "max_hp", "x", "y", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入单位 ID、血量或坐标字段。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "UnitSurvivalSnapshotDTO 整数字段")

    @field_validator("unit_type")
    @classmethod
    def _check_unit_type(cls, value: str) -> str:
        """校验 `unit_type` 去除首尾空白后非空。"""
        return _validate_non_blank_str(value, "UnitSurvivalSnapshotDTO.unit_type")

    @model_validator(mode="after")
    def _check_hp_bounds_and_alive_consistency(self) -> UnitSurvivalSnapshotDTO:
        """校验当前生命值不超过 `max_hp`，且 `hp == 0` 时不得标记为 `alive=True`。"""
        if self.hp > self.max_hp:
            raise ValueError(
                f"UnitSurvivalSnapshotDTO.hp ({self.hp}) 不能大于 max_hp ({self.max_hp})"
            )
        if self.hp == 0 and self.alive:
            raise ValueError("UnitSurvivalSnapshotDTO 当 hp=0 时 alive 不能为 True")
        return self


class TurnSyncContextDTO(Civ5OrchestratorBaseDTO):
    """回合初全局态势同步数据包契约（`DeterministicGamePort.sync_turn_context` 返回载荷）。

    做什么：
        一次性聚合当前对局 ID、回合号、基准 `turn_seq`、新渲染的全景态势图 `ImageRefDTO`、
        Markdown 短码索引表、结构化短码条目、紧凑全局标量摘要及我方存活单位快照。

    为什么这么做：
        使 `TurnInitNode` 通过单次端口调用即可完成全景感知、记忆注入准备与 Turn `N+1` 轨迹回填。
    """

    game_id: str = Field(min_length=1)
    turn_number: int = Field(ge=0)
    turn_seq: int = Field(ge=0)
    overview_image_ref: ImageRefDTO
    short_code_table_md: str = ""
    short_codes: list[ShortCodeEntryDTO] = Field(default_factory=list)
    scalar_digest: str = ""
    survival_snapshot: list[UnitSurvivalSnapshotDTO] = Field(default_factory=list)

    @field_validator("turn_number", "turn_seq", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号与 `turn_seq`。"""
        return _reject_bool_as_int(value, "TurnSyncContextDTO 整数字段")

    @field_validator("game_id")
    @classmethod
    def _check_game_id(cls, value: str) -> str:
        """校验 `game_id` 去除首尾空白后非空且不含内部空白。"""
        return _validate_non_blank_str(value, "TurnSyncContextDTO.game_id", forbid_inner_ws=True)


class UnitTacticalSnapshotDTO(Civ5OrchestratorBaseDTO):
    """单单位实时战术候选动作与寻路预演聚合快照契约。

    做什么：
        封装 `DeterministicGamePort.get_tactical_candidates` 返回的解析后单位 ID、短码、原生候选上下文载荷
        （含战损预测）、`preview_unit_path` 路线预演结果列表及当前可见敌军数量。

    为什么这么做：
        为 `Tier3ExecutorNode` 判定“零敌情规则快通道 vs 提取 18 维特征调用 `evaluate_kev`”提供完备无状态输入。
    """

    unit_ref: str | int
    resolved_unit_id: int
    short_code: str = ""
    unit_context_payload: dict[str, Any] = Field(default_factory=dict)
    path_previews: list[dict[str, Any]] = Field(default_factory=list)
    visible_enemy_count: int = Field(default=0, ge=0)

    @field_validator("unit_ref", mode="before")
    @classmethod
    def _check_unit_ref(cls, value: Any) -> str | int:
        """校验 `unit_ref` 为合法短码字符串或整数 ID（拒绝布尔值）。"""
        return _validate_entity_ref(value, "UnitTacticalSnapshotDTO.unit_ref")

    @field_validator("resolved_unit_id", "visible_enemy_count", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入解析后单位 ID 与可见敌军计数。"""
        return _reject_bool_as_int(value, "UnitTacticalSnapshotDTO 整数字段")


# =============================================================================
# 四、 分组 B：战略文书、长期账本、两段式交接与双轨任务包 DTO（14 个）
# =============================================================================


class HighRiskGrantDTO(Civ5OrchestratorBaseDTO):
    """结构化高危写操作单项授权凭证契约。

    做什么：
        定义单条高危操作授权的唯一 `grant_id`、授权高危域（`HighRiskDomainEnum`）、限定目标引用集合、
        可选金币花费上限、允许核销次数上限、签发理由及可选过期回合号。

    为什么这么做（决策 5 / M4-SYNC-01）：
        作为 `agent_graph` 独占维护高危静态预审（`PlanAuditNode`）与三态消费账本（核销 / 零副作用释放 /
        `UNKNOWN` 冻结防双花）的唯一法定凭据。
    """

    grant_id: str = Field(min_length=1)
    domain: HighRiskDomainEnum
    target_refs: list[str | int] = Field(default_factory=list)
    max_gold_cost: int | None = Field(default=None, ge=0)
    max_uses: int = Field(default=1, ge=1)
    rationale: str = ""
    expires_turn: int | None = Field(default=None, ge=0)

    @field_validator("max_gold_cost", "max_uses", "expires_turn", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入金额上限、核销次数与过期回合字段。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "HighRiskGrantDTO 整数字段")

    @field_validator("grant_id")
    @classmethod
    def _check_grant_id(cls, value: str) -> str:
        """校验 `grant_id` 非空且不含内部空白字符。"""
        return _validate_non_blank_str(value, "HighRiskGrantDTO.grant_id", forbid_inner_ws=True)

    @field_validator("target_refs", mode="before")
    @classmethod
    def _check_target_refs(cls, value: Any) -> list[str | int]:
        """校验 `target_refs` 内每个目标引用均为合法短码或整数 ID。"""
        return _validate_entity_ref_list(value, "HighRiskGrantDTO.target_refs")


class TheaterDirectiveDTO(Civ5OrchestratorBaseDTO):
    """《本回合工作文书》中的分战区/分内政领域任务指示条目契约。

    做什么：
        描述单个战区或领域标识、优先级序号、涉及的我方/敌方实体引用列表及具体战略指示正文。

    为什么这么做：
        帮助 Tier 2 参谋长按战区优先级有序拆解 `TaskPackageDTO` 队列并设置 `dependency_group`。
    """

    theater_id: str = Field(min_length=1)
    priority: int = Field(default=1, ge=1)
    involved_refs: list[str | int] = Field(default_factory=list)
    directive_text: str = Field(min_length=1)

    @field_validator("priority", mode="before")
    @classmethod
    def _check_priority_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入优先级字段。"""
        return _reject_bool_as_int(value, "TheaterDirectiveDTO.priority")

    @field_validator("theater_id", "directive_text")
    @classmethod
    def _check_non_blank_text(cls, value: str) -> str:
        """校验战区 ID 与指示正文去除首尾空白后非空。"""
        return _validate_non_blank_str(value, "TheaterDirectiveDTO 文本字段")

    @field_validator("involved_refs", mode="before")
    @classmethod
    def _check_involved_refs(cls, value: Any) -> list[str | int]:
        """校验关联实体引用列表中无布尔值或空白短码。"""
        return _validate_entity_ref_list(value, "TheaterDirectiveDTO.involved_refs")


class WorkDirectiveDTO(Civ5OrchestratorBaseDTO):
    """Tier 1 顾问签发（经 `HumanGateNode` 放行生效）的《本回合工作文书》契约。

    做什么：
        汇总本回合指挥官总体意图、分战区指示列表、全局红线约束以及结构化高危动作授权清单 `high_risk_grants`，
        并强制校验授权清单内所有 `grant_id` 全局唯一。

    为什么这么做（AC-04.4）：
        作为 Tier 1 向 Tier 2 下达战略意图与授权边界的唯一强类型契约；强制 `grant_id` 唯一可彻底防止
        `consumed_grant_ids` 与 `pending_reconcile_grant_ids` 三态核销账本发生碰撞错账。
    """

    turn_number: int = Field(ge=0)
    commander_intent_summary: str = Field(min_length=1)
    theater_directives: list[TheaterDirectiveDTO] = Field(default_factory=list)
    redline_constraints: list[str] = Field(default_factory=list)
    high_risk_grants: list[HighRiskGrantDTO] = Field(default_factory=list)

    @field_validator("turn_number", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值伪装为回合号。"""
        return _reject_bool_as_int(value, "WorkDirectiveDTO.turn_number")

    @field_validator("commander_intent_summary")
    @classmethod
    def _check_intent_summary(cls, value: str) -> str:
        """校验总体战略意图摘要去除空白后非空。"""
        return _validate_non_blank_str(value, "WorkDirectiveDTO.commander_intent_summary")

    @model_validator(mode="after")
    def _validate_unique_grant_ids(self) -> WorkDirectiveDTO:
        """强制校验 `high_risk_grants` 内各条授权的 `grant_id` 严禁重复（AC-04.4）。"""
        seen: set[str] = set()
        for grant in self.high_risk_grants:
            if grant.grant_id in seen:
                raise ValueError(
                    f"WorkDirectiveDTO.high_risk_grants 存在重复的 grant_id: {grant.grant_id!r}"
                )
            seen.add(grant.grant_id)
        return self


class HandoffDraftDTO(Civ5OrchestratorBaseDTO):
    """Tier 1 顾问在回合中与《工作文书》同步提交的跨回合交接文书初稿契约。

    做什么：
        记录交接来源回合号、当前长线战略摘要、进行中的多回合行动、未解除威胁及战略账本增量备注。

    为什么这么做：
        采用两段式交接设计——Tier 1 在虚拟工具 `submit_advisor_directive` 中一次推理产出初稿，
        回合末由确定性节点融合实际执行结果与 AI 外交记录直接合成终稿，免去回合末额外唤醒大模型写总结的延迟。
    """

    from_turn: int = Field(ge=0)
    long_term_strategy: str = Field(min_length=1)
    active_operations: list[str] = Field(default_factory=list)
    unresolved_threats: list[str] = Field(default_factory=list)
    ledger_patch_notes: str = ""

    @field_validator("from_turn", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入来源回合号。"""
        return _reject_bool_as_int(value, "HandoffDraftDTO.from_turn")

    @field_validator("long_term_strategy")
    @classmethod
    def _check_long_term_strategy(cls, value: str) -> str:
        """校验长线战略摘要去除首尾空白后非空。"""
        return _validate_non_blank_str(value, "HandoffDraftDTO.long_term_strategy")


class DiploExchangeRecordDTO(Civ5OrchestratorBaseDTO):
    """广义单回合收尾期 AI 主动外交弹窗交涉记录契约。

    做什么：
        记录来访文明引用、AI 报价或诉求摘要、我方拍板应答动作、决策理由及是否成功执行。

    为什么这么做：
        由于 AI 回合外交弹窗被纳入当前 Turn `N` 收尾期处理，将其持久化入终版 `HandoffDocumentDTO`
        可确保 Turn `N+1` 开局记忆完整知晓夜间发生的外交签约、宣战或拒绝对话。
    """

    other_player_ref: str | int
    prompt_summary: str = Field(min_length=1)
    decision_action: str = Field(min_length=1)
    decision_reason: str = ""
    executed_ok: bool = True

    @field_validator("other_player_ref", mode="before")
    @classmethod
    def _check_other_player_ref(cls, value: Any) -> str | int:
        """校验对方文明引用为合法短码或玩家整数 ID。"""
        return _validate_entity_ref(value, "DiploExchangeRecordDTO.other_player_ref")

    @field_validator("prompt_summary", "decision_action")
    @classmethod
    def _check_non_blank_fields(cls, value: str) -> str:
        """校验弹窗摘要与应答动作非空。"""
        return _validate_non_blank_str(value, "DiploExchangeRecordDTO 必填文本字段")


class HandoffDocumentDTO(Civ5OrchestratorBaseDTO):
    """回合末正式封板落盘的终版跨回合交接档案契约。

    做什么：
        融合顾问战略初稿、参谋长战术纪要、Tier 3 实际执行摘要以及 AI 回合外交交涉记录，按对局与回合持久化。

    为什么这么做：
        供 `HandoffStorePort` 按 `game_id` 归档，为下一回合 `TurnInitNode` 记忆块与 `read_handoff_history`
        历史检索工具提供结构化事实源。
    """

    game_id: str = Field(min_length=1)
    from_turn: int = Field(ge=0)
    long_term_strategy: str = Field(min_length=1)
    active_operations: list[str] = Field(default_factory=list)
    unresolved_threats: list[str] = Field(default_factory=list)
    chief_tactical_notes: str = ""
    tier3_execution_summary: str = ""
    diplo_records: list[DiploExchangeRecordDTO] = Field(default_factory=list)
    finalized_at_iso: str = ""

    @field_validator("from_turn", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号。"""
        return _reject_bool_as_int(value, "HandoffDocumentDTO.from_turn")

    @field_validator("game_id")
    @classmethod
    def _check_game_id(cls, value: str) -> str:
        """校验 `game_id` 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "HandoffDocumentDTO.game_id", forbid_inner_ws=True)

    @field_validator("long_term_strategy")
    @classmethod
    def _check_strategy(cls, value: str) -> str:
        """校验长线战略摘要非空。"""
        return _validate_non_blank_str(value, "HandoffDocumentDTO.long_term_strategy")


class StrategicLedgerDTO(Civ5OrchestratorBaseDTO):
    """跨百回合持续演进的紧凑《长期战略账本》契约。

    做什么：
        按 `game_id` 记录最新更新回合、锁定的胜利路线、对各主要文明/城邦的外交姿态契约、
        关键奇观/扩城里程碑以及尚未达成的长线战略目标。

    为什么这么做：
        避免百回合长局仅靠最近几轮交接文书导致宏观胜利路线漂移，同时保持极低 Token 占用锚定长期记忆。
    """

    game_id: str = Field(min_length=1)
    updated_turn: int = Field(ge=0)
    victory_route: str = ""
    diplomatic_postures: dict[str, str] = Field(default_factory=dict)
    milestones: list[str] = Field(default_factory=list)
    open_long_term_goals: list[str] = Field(default_factory=list)

    @field_validator("updated_turn", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入更新回合号。"""
        return _reject_bool_as_int(value, "StrategicLedgerDTO.updated_turn")

    @field_validator("game_id")
    @classmethod
    def _check_game_id(cls, value: str) -> str:
        """校验 `game_id` 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "StrategicLedgerDTO.game_id", forbid_inner_ws=True)


class TurnMemoryBundleDTO(Civ5OrchestratorBaseDTO):
    """新回合初始化注入的跨回合静态记忆组合包契约（`HandoffStorePort.load_turn_memory` 返回载荷）。

    做什么：
        打包当前《长期战略账本》、上一回合完整 `HandoffDocumentDTO` 及近 3~5 回合精简摘要文本列表
        （开局首回合允许账本与上轮交接文书为 `None`）。

    为什么这么做（M4-R04）：
        作为紧跟在静态置顶前缀之后的回合级静态记忆块输入，在同回合多步工具推理期间保持字节级恒定以命中 KV-Cache。
    """

    strategic_ledger: StrategicLedgerDTO | None = None
    last_turn_handoff: HandoffDocumentDTO | None = None
    recent_turn_summaries: list[str] = Field(default_factory=list)


class MicroContingencyDTO(Civ5OrchestratorBaseDTO):
    """战术任务包内嵌的单条枚举化微预案契约。

    做什么：
        绑定微预案触发条件（`trigger`）、就地处置动作（`action`）以及可选的备选目标引用、备选落点坐标或生命值阈值。

    为什么这么做：
        使 `Tier3ExecutorNode` 遇到目标已死、落点被占或血量告警等常见微扰时能够零延迟按参谋长预案切换动作。
    """

    trigger: MicroContingencyTriggerEnum
    action: MicroContingencyActionEnum
    fallback_target_ref: str | int | None = None
    fallback_x: int | None = None
    fallback_y: int | None = None
    hp_threshold: int | None = Field(default=None, ge=1, le=100)

    @field_validator("fallback_target_ref", mode="before")
    @classmethod
    def _check_fallback_target_ref(cls, value: Any) -> str | int | None:
        """当提供备选目标引用时校验其为合法短码或整数 ID。"""
        if value is None:
            return None
        return _validate_entity_ref(value, "MicroContingencyDTO.fallback_target_ref")

    @field_validator("fallback_x", "fallback_y", "hp_threshold", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入备选坐标与生命值阈值。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "MicroContingencyDTO 整数字段")

    @model_validator(mode="after")
    def _validate_coordinate_pair(self) -> MicroContingencyDTO:
        """校验备选坐标 `fallback_x` 与 `fallback_y` 必须同时提供或同时省略，防止半截无效坐标。"""
        if (self.fallback_x is None) != (self.fallback_y is None):
            raise ValueError("MicroContingencyDTO 的 fallback_x 与 fallback_y 必须成对提供")
        return self


class AtomicGameCommandDTO(Civ5OrchestratorBaseDTO):
    """发往 `DeterministicGamePort.execute_command` 的标准化原子游戏控制指令契约。

    做什么：
        描述单次游戏写操作的唯一 `command_id`、指令分类、目标 M2 `mcp_tool_name`、可选行动主体/目标引用
        （兼容短码与真实数字 ID）、可选目标坐标及工具入参字典 `params`。

    为什么这么做（决策 5 / M4-R03 / AC-04.4 用户显式裁定）：
        高危授权核验完全收归 `agent_graph` 独占闭环，`game_adapter` 无条件信任上游并在内部自动核销 `confirm_token`。
        因此本模型**显式不包含任何 `HighRiskGrantDTO` 字段**，且在模型校验器中递归阻断通过 `params` 偷带授权对象。
    """

    command_id: str = Field(min_length=1)
    category: AtomicCommandCategoryEnum
    mcp_tool_name: str = Field(min_length=1)
    actor_ref: str | int | None = None
    target_ref: str | int | None = None
    target_x: int | None = None
    target_y: int | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("command_id", "mcp_tool_name")
    @classmethod
    def _check_identifiers(cls, value: str) -> str:
        """校验指令 ID 与 MCP 工具名非空且不含内部空白字符。"""
        return _validate_non_blank_str(value, "AtomicGameCommandDTO 标识字段", forbid_inner_ws=True)

    @field_validator("actor_ref", "target_ref", mode="before")
    @classmethod
    def _check_optional_entity_refs(cls, value: Any) -> str | int | None:
        """当提供行动主体或目标引用时校验其为合法短码或整数 ID。"""
        if value is None:
            return None
        return _validate_entity_ref(value, "AtomicGameCommandDTO 实体引用")

    @field_validator("target_x", "target_y", mode="before")
    @classmethod
    def _check_coords_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入目标地块坐标。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "AtomicGameCommandDTO 坐标字段")

    @model_validator(mode="after")
    def _forbid_embedded_high_risk_grant(self) -> AtomicGameCommandDTO:
        """递归拦截在 `params` 中夹带 `HighRiskGrantDTO` 实例或其序列化字典/JSON 载荷（严守决策 5 红线）。"""
        if _contains_high_risk_grant_payload(self.params):
            raise ValueError(
                "AtomicGameCommandDTO 严禁携带 HighRiskGrantDTO 及其序列化授权载荷（含 params 嵌套），高危授权完全归属 agent_graph"
            )
        return self


class TaskPackageDTO(Civ5OrchestratorBaseDTO):
    """Tier 2 参谋长提交的双轨战术/内政任务包契约。

    做什么：
        承载有序任务包的 `task_id`、执行顺位、双轨类别（`MACRO_ATOMIC` / `TACTICAL_UNIT`）、行动主体引用、
        战术意图、可选战术姿态、安全护栏列表、协同依赖组及前置依赖、枚举微预案、宏原子指令及预期关联授权 ID，
        并强制执行双轨必填交叉校验。

    为什么这么做（AC-04.4）：
        统一承载内政单步指令与多单位协同机动任务；在契约层强校验 `MACRO_ATOMIC` 必带 `macro_command`、
        `TACTICAL_UNIT` 必带非空 `actor_refs`，避免残缺任务包进入 `Tier3ExecutorNode` 引发运行期空指针。
    """

    task_id: str = Field(min_length=1)
    execution_order: int = Field(default=0, ge=0)
    task_kind: TaskKindEnum
    actor_refs: list[str | int] = Field(default_factory=list)
    intent: str = Field(min_length=1)
    tactical_posture: TacticalPostureEnum | None = None
    guardrails: list[str] = Field(default_factory=list)
    dependency_group: str | None = None
    depends_on_groups: list[str] = Field(default_factory=list)
    micro_contingencies: list[MicroContingencyDTO] = Field(default_factory=list)
    macro_command: AtomicGameCommandDTO | None = None
    expected_grant_ids: list[str] = Field(default_factory=list)

    @field_validator("execution_order", mode="before")
    @classmethod
    def _check_order_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入执行顺序字段。"""
        return _reject_bool_as_int(value, "TaskPackageDTO.execution_order")

    @field_validator("task_id")
    @classmethod
    def _check_task_id(cls, value: str) -> str:
        """校验 `task_id` 非空且不含内部空白字符。"""
        return _validate_non_blank_str(value, "TaskPackageDTO.task_id", forbid_inner_ws=True)

    @field_validator("intent")
    @classmethod
    def _check_intent(cls, value: str) -> str:
        """校验战术意图描述去除首尾空白后非空。"""
        return _validate_non_blank_str(value, "TaskPackageDTO.intent")

    @field_validator("actor_refs", mode="before")
    @classmethod
    def _check_actor_refs(cls, value: Any) -> list[str | int]:
        """校验行动主体列表中所有引用合法且不含布尔值。"""
        return _validate_entity_ref_list(value, "TaskPackageDTO.actor_refs")

    @field_validator("expected_grant_ids")
    @classmethod
    def _check_expected_grant_ids(cls, values: list[str]) -> list[str]:
        """校验预期绑定的高危授权 ID 列表内无空白字符串。"""
        return [
            _validate_non_blank_str(gid, f"TaskPackageDTO.expected_grant_ids[{idx}]", forbid_inner_ws=True)
            for idx, gid in enumerate(values)
        ]

    @model_validator(mode="after")
    def _validate_dual_track_requirements(self) -> TaskPackageDTO:
        """强制校验 `MACRO_ATOMIC` 必带 `macro_command`，`TACTICAL_UNIT` 必带非空 `actor_refs`（AC-04.4）。"""
        if self.task_kind == TaskKindEnum.MACRO_ATOMIC and self.macro_command is None:
            raise ValueError("TaskPackageDTO 当 task_kind='MACRO_ATOMIC' 时必须提供非空 macro_command")
        if self.task_kind == TaskKindEnum.TACTICAL_UNIT and not self.actor_refs:
            raise ValueError("TaskPackageDTO 当 task_kind='TACTICAL_UNIT' 时必须提供非空 actor_refs")
        return self


class PlanAuditViolationDTO(Civ5OrchestratorBaseDTO):
    """`PlanAuditNode` 静态预审拦截的单条违规明细契约。

    做什么：
        定位触发拦截的 `task_id`、违规错误码、缺失或超限的高危域（若属越权类违规）及可读纠偏说明。

    为什么这么做：
        使退回 `Tier2Subgraph` 的预审报告具备精确到任务包的诊断信息，引导参谋长直接重拆合规计划或发起越权申请。
    """

    task_id: str = Field(min_length=1)
    violation_code: str = Field(min_length=1)
    missing_grant_domain: HighRiskDomainEnum | None = None
    detail: str = Field(min_length=1)

    @field_validator("task_id", "violation_code")
    @classmethod
    def _check_codes(cls, value: str) -> str:
        """校验任务 ID 与违规码非空且不含内部空白。"""
        return _validate_non_blank_str(value, "PlanAuditViolationDTO 标识字段", forbid_inner_ws=True)

    @field_validator("detail")
    @classmethod
    def _check_detail(cls, value: str) -> str:
        """校验违规说明非空。"""
        return _validate_non_blank_str(value, "PlanAuditViolationDTO.detail")


class PlanAuditReportDTO(Civ5OrchestratorBaseDTO):
    """`PlanAuditNode` 对整批任务包队列的确定性静态预审报告契约。

    做什么：
        汇总静态授权配额核查与 `dependency_group` 拓扑校验的通过标志 `passed`、违规列表、受检任务包数与总结摘要。

    为什么这么做：
        在任何单位实际移动或扣减高危授权前把住第一道确定性安全关口，并保证 `passed` 与 `violations` 逻辑自洽。
    """

    passed: bool
    violations: list[PlanAuditViolationDTO] = Field(default_factory=list)
    checked_task_count: int = Field(default=0, ge=0)
    summary: str = ""

    @field_validator("checked_task_count", mode="before")
    @classmethod
    def _check_count_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入受检任务包计数。"""
        return _reject_bool_as_int(value, "PlanAuditReportDTO.checked_task_count")

    @model_validator(mode="after")
    def _validate_passed_consistency(self) -> PlanAuditReportDTO:
        """校验 `passed` 布尔结论与 `violations` 列表是否空集严格一致。"""
        if self.passed and self.violations:
            raise ValueError("PlanAuditReportDTO 当 passed=True 时 violations 必须为空列表")
        if not self.passed and not self.violations:
            raise ValueError("PlanAuditReportDTO 当 passed=False 时必须至少包含 1 条 PlanAuditViolationDTO")
        return self


class GrantEscalationRequestDTO(Civ5OrchestratorBaseDTO):
    """Tier 2 参谋长显式发起的高危授权增补申请单契约。

    做什么：
        封装申请单 ID、受阻 `task_id`、申请的高危域、目标实体引用列表、战场必要性理由及拟请签发的 `HighRiskGrantDTO`。

    为什么这么做：
        支撑参谋长通过声明式退出工具 `request_grant_escalation` 非阻塞上报：人在环模式路由至 `HumanGateNode`
        由玩家拍板，全自动模式路由至 `Tier1Subgraph` 由顾问审批补签。
    """

    request_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    requested_domain: HighRiskDomainEnum
    target_refs: list[str | int] = Field(default_factory=list)
    reason: str = Field(min_length=1)
    proposed_grant: HighRiskGrantDTO

    @field_validator("request_id", "task_id")
    @classmethod
    def _check_ids(cls, value: str) -> str:
        """校验申请单 ID 与任务 ID 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "GrantEscalationRequestDTO 标识字段", forbid_inner_ws=True)

    @field_validator("target_refs", mode="before")
    @classmethod
    def _check_target_refs(cls, value: Any) -> list[str | int]:
        """校验目标实体引用列表中无布尔值或空短码。"""
        return _validate_entity_ref_list(value, "GrantEscalationRequestDTO.target_refs")

    @field_validator("reason")
    @classmethod
    def _check_reason(cls, value: str) -> str:
        """校验越权增补申请理由去除空白后非空。"""
        return _validate_non_blank_str(value, "GrantEscalationRequestDTO.reason")


# =============================================================================
# 五、 分组 C：游戏执行回执、只读工具回执、清障、收尾与适配器故障 DTO（6 个）
# =============================================================================


class GameAdapterFaultDTO(Civ5OrchestratorBaseDTO):
    """游戏适配器不可自愈基础设施故障（MCP 断连/超时/子进程异常）结构化快照契约。

    做什么：
        记录故障错误码、脱敏错误描述、关联 MCP 工具名、是否可重试、**高危二次确认是否已发出（`confirmation_sent`）**
        以及诊断上下文字典。

    为什么这么做（M4-R06 / M4-SYNC-01）：
        供发生故障的图节点捕获并路由至 `HumanGateNode` 挂起恢复；其中 `confirmation_sent` 是区分“发令前断连零副作用”
        与“二次确认已发出但结果未知（`UNKNOWN` 需转入 `pending_reconcile_grant_ids` 冻结防双花）”的关键判据。
    """

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    tool_name: str | None = None
    retryable: bool = True
    confirmation_sent: bool = False
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("code")
    @classmethod
    def _check_code(cls, value: str) -> str:
        """校验故障错误码非空且不含内部空白。"""
        return _validate_non_blank_str(value, "GameAdapterFaultDTO.code", forbid_inner_ws=True)

    @field_validator("message")
    @classmethod
    def _check_message(cls, value: str) -> str:
        """校验故障描述消息去除首尾空白后非空。"""
        return _validate_non_blank_str(value, "GameAdapterFaultDTO.message")


class CommandExecReceiptDTO(Civ5OrchestratorBaseDTO):
    """`DeterministicGamePort.execute_command` 原子游戏写指令结算回执契约。

    做什么：
        反馈指令是否成功（`ok`）、是否已产生真实游戏写副作用（`side_effect_committed`）、适配器是否在内部自动核销了
        M2 `confirm_token`、可读状态变更摘要、`DeltaObservation` 增量观测载荷、即时衍生待决项（占领/考古弹窗等）、
        业务拒绝错误码/原因以及最新 `new_turn_seq`。

    为什么这么做（决策 5 / M4-SYNC-01）：
        `Tier3ExecutorNode` 凭 `ok` 与 `side_effect_committed` 驱动高危授权账本：结算成功（`side_effect_committed=True`）
        正式写入 `consumed_grant_ids` 核销；明确零副作用的前置业务拒绝（`side_effect_committed=False`）立即释放授权供重排复用。
    """

    command_id: str = Field(min_length=1)
    ok: bool
    side_effect_committed: bool = False
    confirm_token_auto_consumed: bool = False
    summary: str = ""
    delta_observation: dict[str, Any] = Field(default_factory=dict)
    derived_pending_prompts: list[str] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    new_turn_seq: int | None = Field(default=None, ge=0)

    @field_validator("new_turn_seq", mode="before")
    @classmethod
    def _check_turn_seq_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入 `new_turn_seq`。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "CommandExecReceiptDTO.new_turn_seq")

    @field_validator("command_id")
    @classmethod
    def _check_command_id(cls, value: str) -> str:
        """校验回执关联的 `command_id` 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "CommandExecReceiptDTO.command_id", forbid_inner_ws=True)


class ReadOnlyToolResultDTO(Civ5OrchestratorBaseDTO):
    """`AgentReadOnlyToolsPort.invoke_tool` 模型受限只读工具调用回执契约。

    做什么：
        封装与 `ToolCallDTO.call_id` 配对的文本回执、可选新渲染局部态势图 `ImageRefDTO`、关联局部短码表，
        以及底层不可自愈基础设施故障标志 `is_infra_fault` 与结构化 `fault` 详情。

    为什么这么做（AC-04.4）：
        普通参数/枚举偏差由适配器自愈转换为纠偏提示文本（`is_infra_fault=False`）交模型继续推理；
        仅当底层 MCP 彻底断连时置 `is_infra_fault=True` 并强制携带非空 `fault`，供子图配平消息协议后路由至 `HumanGateNode`。
    """

    call_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    ok: bool
    content_text: str = ""
    new_image_ref: ImageRefDTO | None = None
    local_short_codes: list[ShortCodeEntryDTO] = Field(default_factory=list)
    is_infra_fault: bool = False
    fault: GameAdapterFaultDTO | None = None

    @field_validator("call_id", "tool_name")
    @classmethod
    def _check_ids(cls, value: str) -> str:
        """校验 `call_id` 与工具名非空且不含内部空白。"""
        return _validate_non_blank_str(value, "ReadOnlyToolResultDTO 标识字段", forbid_inner_ws=True)

    @model_validator(mode="after")
    def _validate_infra_fault_consistency(self) -> ReadOnlyToolResultDTO:
        """强制校验 `is_infra_fault is True` 时必须携带非空 `fault` 对象（AC-04.4）。"""
        if self.is_infra_fault and self.fault is None:
            raise ValueError("ReadOnlyToolResultDTO 当 is_infra_fault=True 时必须提供非空 fault 详情")
        return self


class TurnBlockerSummaryDTO(Civ5OrchestratorBaseDTO):
    """回合末硬阻塞扫描单项摘要契约（`DeterministicGamePort.scan_turn_blockers` 元素）。

    做什么：
        描述阻塞结束回合的具体阻塞类别（覆盖 24 类 `EndTurnBlockingTypes` 与待决攻城占领弹窗）、关联实体引用、
        可读描述及是否涉及高危决策需直接升格 Tier 1 / 人类。

    为什么这么做：
        支撑 `TurnBlockerSweepNode` 区分常规漏排内政（限次退回 `Tier2Subgraph` 补单）与高危占领处置（升格 `Tier1Subgraph`）。
    """

    blocker_type: str = Field(min_length=1)
    entity_ref: str | int | None = None
    description: str = ""
    requires_human_or_tier1: bool = False

    @field_validator("blocker_type")
    @classmethod
    def _check_blocker_type(cls, value: str) -> str:
        """校验阻塞类别名非空且不含内部空白。"""
        return _validate_non_blank_str(value, "TurnBlockerSummaryDTO.blocker_type", forbid_inner_ws=True)

    @field_validator("entity_ref", mode="before")
    @classmethod
    def _check_entity_ref(cls, value: Any) -> str | int | None:
        """当存在关联阻塞实体时校验其为合法短码或整数 ID。"""
        if value is None:
            return None
        return _validate_entity_ref(value, "TurnBlockerSummaryDTO.entity_ref")


class DiploPromptContextDTO(Civ5OrchestratorBaseDTO):
    """AI 回合主动外交来访弹窗标准化上下文契约。

    做什么：
        封装当前待应答外交弹窗的唯一 `prompt_id`、来访文明引用、弹窗类型、交易报价或诉求摘要、
        合法应答动作列表及底层原始详情字典。

    为什么这么做：
        供 `TurnTailSyncNode` 写入 `ParentGraphState.pending_diplo_context`，在同回合热上下文中唤醒
        `Tier1Subgraph` 与 `HumanGateNode` 完成外交应答。
    """

    prompt_id: str = Field(min_length=1)
    from_player_ref: str | int
    prompt_type: str = Field(min_length=1)
    offer_summary: str = ""
    available_responses: list[str] = Field(default_factory=list)
    raw_detail: dict[str, Any] = Field(default_factory=dict)

    @field_validator("prompt_id", "prompt_type")
    @classmethod
    def _check_identifiers(cls, value: str) -> str:
        """校验弹窗 ID 与弹窗类型非空且不含内部空白。"""
        return _validate_non_blank_str(value, "DiploPromptContextDTO 标识字段", forbid_inner_ws=True)

    @field_validator("from_player_ref", mode="before")
    @classmethod
    def _check_from_player_ref(cls, value: Any) -> str | int:
        """校验来访文明引用为合法短码或玩家整数 ID。"""
        return _validate_entity_ref(value, "DiploPromptContextDTO.from_player_ref")


class TailSyncOutcomeDTO(Civ5OrchestratorBaseDTO):
    """回合末提交 `end_turn` 与跨回合/外交弹窗同步结果契约。

    做什么：
        承载 `DeterministicGamePort.end_turn_and_wait_sync` 的四态结局（`status`）、新回合号、最新 `new_turn_seq`、
        捕获的 AI 外交弹窗上下文（若被打断）、剩余硬阻塞清单（若未成功结束回合）及状态说明。

    为什么这么做：
        将复杂的两步 `END_TURN` 核销与 `wait_for_next_turn` 分片轮询收敛为单一确定性状态对象交父图条件边路由。
    """

    status: TailSyncStatusEnum
    new_turn_number: int | None = Field(default=None, ge=0)
    new_turn_seq: int | None = Field(default=None, ge=0)
    diplo_prompt: DiploPromptContextDTO | None = None
    remaining_blockers: list[TurnBlockerSummaryDTO] = Field(default_factory=list)
    message: str = ""

    @field_validator("new_turn_number", "new_turn_seq", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入新回合号与 `new_turn_seq`。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "TailSyncOutcomeDTO 整数字段")

    @model_validator(mode="after")
    def _validate_diplo_interrupt_payload(self) -> TailSyncOutcomeDTO:
        """校验当状态为 `DIPLO_PROMPT_INTERRUPTED` 时必须附带非空 `diplo_prompt` 上下文。"""
        if self.status == TailSyncStatusEnum.DIPLO_PROMPT_INTERRUPTED and self.diplo_prompt is None:
            raise ValueError(
                "TailSyncOutcomeDTO 当 status='DIPLO_PROMPT_INTERRUPTED' 时必须提供非空 diplo_prompt"
            )
        return self


# =============================================================================
# 六、 分组 D：隔离消息轨、模型单步产出、统一人类闸门与批复 DTO（4 个）
# =============================================================================


class GraphMessageRecordDTO(Civ5OrchestratorBaseDTO):
    """Tier 1 / Tier 2 子图持久化隔离消息轨单条记录契约。

    做什么：
        存储对话消息角色（`system`/`user`/`assistant`/`tool`）、文本内容、**仅含不可变短 ID 的 `image_ref_ids` 列表**、
        标准化工具调用列表 `tool_calls` 及工具回执配对 `tool_call_id` / `tool_name`。

    为什么这么做（M4-R04 / AC-04.4）：
        物理隔离于底层传输层的 `ImageAttachmentDTO`（后者出站时才填入本地路径或 Base64），确保写入 SQLite
        Checkpointer 的 `advisor_messages` / `chief_messages` 永久零图像字节，并严格保障 `assistant -> tool` 配平协议。
    """

    role: LLMMessageRole
    content: str = ""
    image_ref_ids: list[str] = Field(default_factory=list)
    tool_calls: list[ToolCallDTO] = Field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None

    @field_validator("image_ref_ids")
    @classmethod
    def _check_image_ref_ids(cls, values: list[str]) -> list[str]:
        """逐项校验 `image_ref_ids` 严禁混入 `data:image/`、空白、本地路径或疑似 Base64 图像载荷（AC-04.4）。"""
        return [
            _validate_safe_image_ref_id(ref_id, f"GraphMessageRecordDTO.image_ref_ids[{idx}]")
            for idx, ref_id in enumerate(values)
        ]

    @model_validator(mode="after")
    def _validate_role_and_tool_pairing(self) -> GraphMessageRecordDTO:
        """强制校验 `role == 'tool'` 必带非空 `tool_call_id`，且非 `assistant` 严禁携带 `tool_calls`（AC-04.4）。"""
        if self.role == "tool":
            if not isinstance(self.tool_call_id, str) or not self.tool_call_id.strip():
                raise ValueError(
                    "GraphMessageRecordDTO 当 role='tool' 时必须提供非空 tool_call_id"
                )
            self.tool_call_id = self.tool_call_id.strip()
        if self.tool_calls and self.role != "assistant":
            raise ValueError("GraphMessageRecordDTO 仅允许 role='assistant' 携带非空 tool_calls")
        return self


class ModelStepOutcomeDTO(Civ5OrchestratorBaseDTO):
    """`ModelFactoryPort.generate_step` 单步模型推理标准化输出契约。

    做什么：
        封装回复正文、思考链日志、标准化 `tool_calls`、停止原因、是否被人类紧急插入主动取消（`cancelled` / `cancel_reason`）、
        超上下文预算时触发的一次性折叠后消息轨建议（`folded_messages`）、Token 用量、`cached_tokens` 命中数及耗时。

    为什么这么做：
        使子图推理节点能在不接触底层驱动的前提下统一处理正常工具循环、思考期优雅取消配平以及 KV-Cache 观测统计。
    """

    content: str = ""
    thinking_content: str = ""
    tool_calls: list[ToolCallDTO] = Field(default_factory=list)
    stop_reason: StopReasonEnum = "END_TURN"
    cancelled: bool = False
    cancel_reason: str | None = None
    folded_messages: list[GraphMessageRecordDTO] | None = None
    usage: TokenUsageDTO = Field(default_factory=TokenUsageDTO)
    cached_tokens: int = Field(default=0, ge=0)
    provider_id: str = ""
    latency_ms: int = Field(default=0, ge=0)

    @field_validator("cached_tokens", "latency_ms", mode="before")
    @classmethod
    def _check_ints_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入缓存命中 Token 数与延迟毫秒数字段。"""
        return _reject_bool_as_int(value, "ModelStepOutcomeDTO 整数字段")


class GateInterruptPayloadDTO(Civ5OrchestratorBaseDTO):
    """送入全图唯一 `HumanGateNode` 的统一挂起请求载荷契约。

    做什么：
        聚合全局唯一幂等 `interrupt_id`、闸门类别（`GateKindEnum`）、当前回合号、标题与摘要、候选选项、
        **基础设施故障源节点标识 `failed_source`** 与故障详情、以及按场景附带的工作文书草案、越权申请单或外交弹窗上下文。

    为什么这么做（M4-R06 / 决策 7 / AC-04.4）：
        外层 `GraphRunner` 凭 `interrupt_id` 幂等防重广播挂起事件；强制校验 `gate_kind == INFRA_FAULT_RECOVERY`
        时必含非空 `failed_source`，确保玩家修复连接或热切换模型后状态图能 100% 确定性地回跳原受阻节点。
    """

    interrupt_id: str = Field(min_length=1)
    gate_kind: GateKindEnum
    turn_number: int = Field(ge=0)
    title: str = Field(min_length=1)
    summary: str = ""
    options: list[str] = Field(default_factory=list)
    failed_source: FaultSourceNodeEnum | None = None
    fault_detail: GameAdapterFaultDTO | None = None
    directive_draft: WorkDirectiveDTO | None = None
    escalation_request: GrantEscalationRequestDTO | None = None
    diplo_context: DiploPromptContextDTO | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("turn_number", mode="before")
    @classmethod
    def _check_turn_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入回合号。"""
        return _reject_bool_as_int(value, "GateInterruptPayloadDTO.turn_number")

    @field_validator("interrupt_id")
    @classmethod
    def _check_interrupt_id(cls, value: str) -> str:
        """校验幂等 `interrupt_id` 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "GateInterruptPayloadDTO.interrupt_id", forbid_inner_ws=True)

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        """校验闸门标题去除空白后非空。"""
        return _validate_non_blank_str(value, "GateInterruptPayloadDTO.title")

    @model_validator(mode="after")
    def _validate_fault_recovery_source(self) -> GateInterruptPayloadDTO:
        """强制校验 `gate_kind == INFRA_FAULT_RECOVERY` 时必含非空 `failed_source`（AC-04.4）。"""
        if self.gate_kind == GateKindEnum.INFRA_FAULT_RECOVERY and self.failed_source is None:
            raise ValueError(
                "GateInterruptPayloadDTO 当 gate_kind='INFRA_FAULT_RECOVERY' 时必须提供非空 failed_source"
            )
        return self


class HumanGateReplyDTO(Civ5OrchestratorBaseDTO):
    """外部控制面板经 `Command(resume=reply)` 注入 `HumanGateNode` 的玩家批复契约。

    做什么：
        携带目标挂起点的 `interrupt_id`、标准化批复动作（`GateReplyActionEnum`）、可选候选项索引、玩家批注/修订意见、
        可选直接编辑后的《工作文书》、批准增补的高危授权列表及故障恢复时可选指定的目标模型路由串。

    为什么这么做：
        保证 `ControlPlaneFacadePort.submit_gate_reply` 能校验 `interrupt_id` 精确匹配当前挂起闸门，
        并将人类决策无损持久化入 LangGraph Checkpoint。
    """

    interrupt_id: str = Field(min_length=1)
    action: GateReplyActionEnum
    selected_option_index: int | None = Field(default=None, ge=0)
    comment: str = ""
    edited_directive: WorkDirectiveDTO | None = None
    approved_grants: list[HighRiskGrantDTO] = Field(default_factory=list)
    target_model_spec: str | None = None

    @field_validator("selected_option_index", mode="before")
    @classmethod
    def _check_option_index_not_bool(cls, value: Any) -> Any:
        """拦截布尔值混入候选项索引。"""
        if value is None:
            return None
        return _reject_bool_as_int(value, "HumanGateReplyDTO.selected_option_index")

    @field_validator("interrupt_id")
    @classmethod
    def _check_interrupt_id(cls, value: str) -> str:
        """校验批复对应的 `interrupt_id` 非空且不含内部空白。"""
        return _validate_non_blank_str(value, "HumanGateReplyDTO.interrupt_id", forbid_inner_ws=True)


__all__: list[str] = [
    # 基类（1 个）
    "Civ5OrchestratorBaseDTO",
    # 领域枚举（15 个 StrEnum）
    "AdvisorWakeupReasonEnum",
    "AtomicCommandCategoryEnum",
    "AutonomyModeEnum",
    "ChiefWakeupReasonEnum",
    "FaultSourceNodeEnum",
    "GateKindEnum",
    "GateReplyActionEnum",
    "HighRiskDomainEnum",
    "MicroContingencyActionEnum",
    "MicroContingencyTriggerEnum",
    "ShortCodeEntityKindEnum",
    "TacticalOverlayEnum",
    "TacticalPostureEnum",
    "TailSyncStatusEnum",
    "TaskKindEnum",
    # 分组 A：媒体、短码与态势同步（6 个 DTO）
    "ImageRefDTO",
    "MapViewportSpecDTO",
    "ShortCodeEntryDTO",
    "TurnSyncContextDTO",
    "UnitSurvivalSnapshotDTO",
    "UnitTacticalSnapshotDTO",
    # 分组 B：战略文书、账本、两段式交接与双轨任务包（14 个 DTO）
    "AtomicGameCommandDTO",
    "DiploExchangeRecordDTO",
    "GrantEscalationRequestDTO",
    "HandoffDocumentDTO",
    "HandoffDraftDTO",
    "HighRiskGrantDTO",
    "MicroContingencyDTO",
    "PlanAuditReportDTO",
    "PlanAuditViolationDTO",
    "StrategicLedgerDTO",
    "TaskPackageDTO",
    "TheaterDirectiveDTO",
    "TurnMemoryBundleDTO",
    "WorkDirectiveDTO",
    # 分组 C：游戏回执、只读工具、清障、收尾与故障（6 个 DTO）
    "CommandExecReceiptDTO",
    "DiploPromptContextDTO",
    "GameAdapterFaultDTO",
    "ReadOnlyToolResultDTO",
    "TailSyncOutcomeDTO",
    "TurnBlockerSummaryDTO",
    # 分组 D：隔离消息轨、模型步输出、人类闸门与批复（4 个 DTO）
    "GateInterruptPayloadDTO",
    "GraphMessageRecordDTO",
    "HumanGateReplyDTO",
    "ModelStepOutcomeDTO",
]
