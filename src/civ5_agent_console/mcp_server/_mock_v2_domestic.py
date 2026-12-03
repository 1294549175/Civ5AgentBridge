"""离线 MOCK 沙盘域扩展：宗教全系统、意识形态与非议会类硬阻塞闭环（`M2V2-WPC`）。

模块职责：
    作为 `OfflineCiv5Sandbox` 的私有业务域协作模块，承接 `M2V2-WPC` 新增 8 项接口的
    同步内存沙盘模拟，确保 `MOCK` 与 `LIVE` 返回 100% 同构 DTO 且具备核心状态联动：
    1. `mock_get_religion_overview`：信仰分项、万神殿/宗教态、自动信仰购买偏好及可选池、
       全球宗教（未遇文明匿名化）、剩余宗教图标、己方与当前视野可见他国城市信徒分布与 5 类信条池；
    2. `mock_get_ideology_and_special_choices`：意识形态首立/革命预测（仅暴露已遇文明）、
       三类待选伟人资格过滤与挂起考古发掘站点抉择池；
    3. `mock_found_pantheon`：校验信仰阈值与万神殿池，创立万神殿并解除对应阻塞；
    4. `mock_found_or_enhance_religion`：支持 `FOUND`（含未创万神殿/拜占庭 UA）、`ENHANCE` 与
       `REFORMATION` 三模式，维护全球宗教与己方信条并解除对应阻塞；
    5. `mock_set_faith_purchase_preference`：支持停用/存先知/自动购单位/自动购建筑配置；
    6. `mock_choose_ideology`：支持首次选择意识形态（赠送 `free_tenets`）与高不满度革命切换；
    7. `mock_choose_free_great_person`：支持 `FREE`/`FAITH`/`MAYA` 三类伟人选择并在首都生成单位；
    8. `mock_choose_archaeology_action`：支持普通/书面文物 1..5 抉择、槽位校验与解阻。

依赖边界与关联红线（M2-R01 / M2-R02 / M2-R06）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`asyncio`、`httpx`、`anyio`、`pydantic`、
      `runtime`、`server`、`cli` 或 `_oracle_cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import copy
from typing import Any

from civ5_agent_console.schemas import (
    ArchaeologyChoiceDTO,
    ArchaeologyChoiceNameLiteral,
    ArchaeologyOptionDTO,
    AvailableIdeologyDTO,
    AvailableReligionDTO,
    BeliefOptionDTO,
    ChooseArchaeologyResultDTO,
    ChooseGreatPersonResultDTO,
    ChooseIdeologyResultDTO,
    CityReligionDTO,
    CityReligionFollowerDTO,
    FaithPurchaseOptionDTO,
    FaithPurchasePreferenceDTO,
    FoundOrEnhanceReligionResultDTO,
    FoundPantheonResultDTO,
    GreatPersonCandidateDTO,
    GreatPersonChoicesDTO,
    GreatPersonSourceLiteral,
    HolyCitySummaryDTO,
    IdeologyAndSpecialChoicesDTO,
    IdeologyRevolutionDTO,
    IdeologyStatusDTO,
    PendingBeliefPoolsDTO,
    ReligionActionModeLiteral,
    ReligionOverviewDTO,
    SetFaithPurchasePrefResultDTO,
    UnitSummaryDTO,
    WorldReligionDTO,
)

from .errors import LuaRpcError

# ---------------------------------------------------------------------------
# 内置 BNW 标准目录常量（宗教信条 / 宗教图标 / 意识形态 / 伟人 / 考古）
# ---------------------------------------------------------------------------

_DEFAULT_BELIEF_CATALOG: tuple[dict[str, Any], ...] = (
    # 万神殿信条（PANTHEON）
    {
        "belief_id": 1,
        "belief_type": "BELIEF_GODDESS_FESTIVALS",
        "category": "PANTHEON",
        "name": "丰收女神",
        "description": "每个葡萄酒与熏香地块 +1 文化 +1 信仰",
    },
    {
        "belief_id": 2,
        "belief_type": "BELIEF_DESERT_FOLKLORE",
        "category": "PANTHEON",
        "name": "沙漠民俗",
        "description": "每个沙漠地块 +1 信仰",
    },
    {
        "belief_id": 3,
        "belief_type": "BELIEF_ONE_WITH_NATURE",
        "category": "PANTHEON",
        "name": "天人合一",
        "description": "每个自然奇观 +4 信仰",
    },
    # 创教信条（FOUNDER）
    {
        "belief_id": 10,
        "belief_type": "BELIEF_TITHE",
        "category": "FOUNDER",
        "name": "什一税",
        "description": "每 4 名本教信徒 +1 金币",
    },
    {
        "belief_id": 11,
        "belief_type": "BELIEF_CEREMONIAL_BURIAL",
        "category": "FOUNDER",
        "name": "礼仪葬礼",
        "description": "每 2 座信奉本教的城市 +1 快乐",
    },
    # 信徒信条（FOLLOWER）
    {
        "belief_id": 20,
        "belief_type": "BELIEF_PAGODAS",
        "category": "FOLLOWER",
        "name": "佛塔",
        "description": "可用信仰购买佛塔（+2 信仰、+2 文化、+2 快乐）",
    },
    {
        "belief_id": 21,
        "belief_type": "BELIEF_RELIGIOUS_COMMUNITY",
        "category": "FOLLOWER",
        "name": "宗教社区",
        "description": "城市内每名信徒 +1% 产能（上限 15%）",
    },
    {
        "belief_id": 22,
        "belief_type": "BELIEF_MOSQUES",
        "category": "FOLLOWER",
        "name": "清真寺",
        "description": "可用信仰购买清真寺（+3 信仰、+2 文化、+1 快乐）",
    },
    # 强化信条（ENHANCER）
    {
        "belief_id": 30,
        "belief_type": "BELIEF_ITINERANT_PREACHERS",
        "category": "ENHANCER",
        "name": "巡回传教士",
        "description": "宗教自然传播距离增加 30%",
    },
    {
        "belief_id": 31,
        "belief_type": "BELIEF_RELIGIOUS_TEXTS",
        "category": "ENHANCER",
        "name": "宗教典籍",
        "description": "宗教传播速度加快 25%（印刷术后 50%）",
    },
    # 改革信条（REFORMATION）
    {
        "belief_id": 40,
        "belief_type": "BELIEF_JESUIT_EDUCATION",
        "category": "REFORMATION",
        "name": "耶稣会教育",
        "description": "可用信仰购买大学、公立学校与研究实验室",
    },
    {
        "belief_id": 41,
        "belief_type": "BELIEF_SACRED_SITES",
        "category": "REFORMATION",
        "name": "圣地",
        "description": "所有用信仰购买的建筑各 +2 旅游业绩",
    },
)

_DEFAULT_RELIGION_CATALOG: tuple[dict[str, Any], ...] = (
    {"religion_id": 1, "religion_type": "RELIGION_BUDDHISM", "name": "佛教"},
    {"religion_id": 2, "religion_type": "RELIGION_CHRISTIANITY", "name": "基督教"},
    {"religion_id": 3, "religion_type": "RELIGION_CONFUCIANISM", "name": "儒教"},
    {"religion_id": 4, "religion_type": "RELIGION_ISLAM", "name": "伊斯兰教"},
    {"religion_id": 5, "religion_type": "RELIGION_TAOISM", "name": "道教"},
)

_DEFAULT_IDEOLOGY_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "branch_id": 9,
        "branch_type": "POLICY_BRANCH_FREEDOM",
        "name": "自由",
        "free_tenets_bonus": 2,
    },
    {
        "branch_id": 10,
        "branch_type": "POLICY_BRANCH_ORDER",
        "name": "秩序",
        "free_tenets_bonus": 2,
    },
    {
        "branch_id": 11,
        "branch_type": "POLICY_BRANCH_AUTOCRACY",
        "name": "独裁",
        "free_tenets_bonus": 2,
    },
)

_DEFAULT_GREAT_PERSON_CATALOG: tuple[dict[str, Any], ...] = (
    {"unit_id": 80, "unit_type": "UNIT_SCIENTIST", "name": "大科学家", "found_religion": False},
    {"unit_id": 81, "unit_type": "UNIT_ENGINEER", "name": "大工程师", "found_religion": False},
    {"unit_id": 82, "unit_type": "UNIT_MERCHANT", "name": "大商业家", "found_religion": False},
    {"unit_id": 83, "unit_type": "UNIT_WRITER", "name": "大作家", "found_religion": False},
    {"unit_id": 84, "unit_type": "UNIT_ARTIST", "name": "大艺术家", "found_religion": False},
    {"unit_id": 85, "unit_type": "UNIT_MUSICIAN", "name": "大音乐家", "found_religion": False},
    {"unit_id": 86, "unit_type": "UNIT_GREAT_GENERAL", "name": "大军事家", "found_religion": False},
    {"unit_id": 87, "unit_type": "UNIT_GREAT_ADMIRAL", "name": "大海军上将", "found_religion": False},
    {"unit_id": 88, "unit_type": "UNIT_PROPHET", "name": "大预言家", "found_religion": True},
)

# 信仰购买伟人对应政策分支要求（对齐 CAB_Collector_Domestic.lua:L552-L561）
_FAITH_GP_POLICY_REQUIREMENTS: dict[str, str] = {
    "UNIT_MERCHANT": "POLICY_BRANCH_COMMERCE",
    "UNIT_SCIENTIST": "POLICY_BRANCH_RATIONALISM",
    "UNIT_WRITER": "POLICY_BRANCH_AESTHETICS",
    "UNIT_ARTIST": "POLICY_BRANCH_AESTHETICS",
    "UNIT_MUSICIAN": "POLICY_BRANCH_AESTHETICS",
    "UNIT_GREAT_GENERAL": "POLICY_BRANCH_HONOR",
    "UNIT_GREAT_ADMIRAL": "POLICY_BRANCH_EXPLORATION",
    "UNIT_ENGINEER": "POLICY_BRANCH_TRADITION",
}

_FAITH_PURCHASE_TYPE_ALIAS: dict[str, tuple[str, int, str]] = {
    "NONE": ("NONE", 0, "NO_AUTOMATIC_FAITH_PURCHASE"),
    "PROMPT": ("NONE", 0, "NO_AUTOMATIC_FAITH_PURCHASE"),
    "NO_AUTOMATIC_FAITH_PURCHASE": ("NONE", 0, "NO_AUTOMATIC_FAITH_PURCHASE"),
    "SAVE_PROPHET": ("SAVE_PROPHET", 1, "FAITH_PURCHASE_SAVE_PROPHET"),
    "FAITH_PURCHASE_SAVE_PROPHET": ("SAVE_PROPHET", 1, "FAITH_PURCHASE_SAVE_PROPHET"),
    "UNIT": ("UNIT", 2, "FAITH_PURCHASE_UNIT"),
    "FAITH_PURCHASE_UNIT": ("UNIT", 2, "FAITH_PURCHASE_UNIT"),
    "BUILDING": ("BUILDING", 3, "FAITH_PURCHASE_BUILDING"),
    "FAITH_PURCHASE_BUILDING": ("BUILDING", 3, "FAITH_PURCHASE_BUILDING"),
}

_ARCHAEOLOGY_CHOICE_BY_NAME: dict[str, int] = {
    "LANDMARK": 1,
    "ARTIFACT_PLAYER1": 2,
    "ARTIFACT_PLAYER2": 3,
    "CULTURAL_RENAISSANCE": 4,
    "WRITTEN_ARTIFACT": 5,
}

_ARCHAEOLOGY_NAME_BY_ID: dict[int, ArchaeologyChoiceNameLiteral] = {
    1: "LANDMARK",
    2: "ARTIFACT_PLAYER1",
    3: "ARTIFACT_PLAYER2",
    4: "CULTURAL_RENAISSANCE",
    5: "WRITTEN_ARTIFACT",
}

_RELIGION_BLOCKING_SET: frozenset[str] = frozenset(
    {
        "ENDTURN_BLOCKING_FOUND_PANTHEON",
        "ENDTURN_BLOCKING_FOUND_RELIGION",
        "ENDTURN_BLOCKING_ENHANCE_RELIGION",
        "ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF",
    }
)

_DOMESTIC_BLOCKING_META: dict[str, tuple[int, str]] = {
    "ENDTURN_BLOCKING_FOUND_PANTHEON": (16, "需要创立万神殿"),
    "ENDTURN_BLOCKING_FOUND_RELIGION": (17, "需要创立宗教"),
    "ENDTURN_BLOCKING_ENHANCE_RELIGION": (18, "需要强化宗教"),
    "ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF": (24, "需要选择宗教改革信条"),
    "ENDTURN_BLOCKING_CHOOSE_IDEOLOGY": (20, "需要选择后期意识形态"),
    "ENDTURN_BLOCKING_FREE_ITEMS": (15, "需要选择自由伟人"),
    "ENDTURN_BLOCKING_FAITH_GREAT_PERSON": (19, "需要选择信仰伟人"),
    "ENDTURN_BLOCKING_MAYA_LONG_COUNT": (21, "需要选择玛雅长计历伟人"),
    "ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY": (22, "需要决定考古发掘处置方案"),
}


# ---------------------------------------------------------------------------
# 内部状态初始化、目录检索与阻塞联动辅助函数
# ---------------------------------------------------------------------------


def ensure_domestic_state(sandbox: Any) -> dict[str, Any]:
    """惰性初始化或读取 `sandbox._v2_extensions["domestic"]` 内存状态字典。

    为什么要这样做：
        将 WP-C 的宗教、意识形态、伟人与考古状态统一保存在 `v2_extensions["domestic"]`，
        既保证旧版 `civ5_snapshot_v1/v2` 快照零侵入自动初始化，又能经 `civ5_snapshot_v3`
        完整往返持久化。
    """
    existing = sandbox._v2_extensions.get("domestic")
    if isinstance(existing, dict) and existing.get("_initialized") is True:
        return existing

    seed = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    state: dict[str, Any] = {
        "_initialized": True,
        "religion_disabled": bool(seed.get("religion_disabled", False)),
        "min_faith_next_pantheon": int(seed.get("min_faith_next_pantheon", 10)),
        "min_faith_next_prophet": int(seed.get("min_faith_next_prophet", 200)),
        "religions_still_to_found": int(seed.get("religions_still_to_found", 5)),
        "can_create_pantheon_ever": bool(seed.get("can_create_pantheon_ever", True)),
        "has_created_pantheon": bool(seed.get("has_created_pantheon", False)),
        "pantheon_belief_id": seed.get("pantheon_belief_id"),
        "has_created_religion": bool(seed.get("has_created_religion", False)),
        "player_religion_id": seed.get("player_religion_id"),
        "player_religion_type": seed.get("player_religion_type"),
        "player_religion_name": seed.get("player_religion_name"),
        "has_enhanced_religion": bool(seed.get("has_enhanced_religion", False)),
        "is_byzantine_bonus_belief": bool(seed.get("is_byzantine_bonus_belief", False)),
        "holy_city_id": seed.get("holy_city_id"),
        "player_belief_ids": list(seed.get("player_belief_ids", [])),
        "taken_belief_ids": list(seed.get("taken_belief_ids", [])),
        "faith_purchase_preference": copy.deepcopy(
            seed.get(
                "faith_purchase_preference",
                {
                    "type_id": 0,
                    "type_name": "NO_AUTOMATIC_FAITH_PURCHASE",
                    "item_id": 0,
                    "item_type": None,
                },
            )
        ),
        "faith_purchasable_units": copy.deepcopy(
            seed.get(
                "faith_purchasable_units",
                [
                    {
                        "item_id": 70,
                        "item_type": "UNIT_MISSIONARY",
                        "name": "传教士",
                        "faith_cost": 200,
                    },
                    {
                        "item_id": 71,
                        "item_type": "UNIT_INQUISITOR",
                        "name": "宗教裁判官",
                        "faith_cost": 200,
                    },
                ],
            )
        ),
        "faith_purchasable_buildings": copy.deepcopy(
            seed.get(
                "faith_purchasable_buildings",
                [
                    {
                        "item_id": 60,
                        "item_type": "BUILDING_PAGODA",
                        "name": "佛塔",
                        "faith_cost": 200,
                    },
                ],
            )
        ),
        # 全球已创立宗教（含未遇文明示例时可由测试注入 founder_met=False 验证迷雾匿名化）
        "world_religions": copy.deepcopy(seed.get("world_religions", [])),
        # 意识形态与革命状态
        "current_ideology_id": seed.get("current_ideology_id"),
        "current_ideology_type": seed.get("current_ideology_type"),
        "current_ideology_name": seed.get("current_ideology_name"),
        "ideology_adopted_by_players": copy.deepcopy(
            seed.get("ideology_adopted_by_players", {})
        ),
        "met_player_ids": list(seed.get("met_player_ids", [sandbox._active_player_id])),
        "public_opinion_type": str(seed.get("public_opinion_type", "CONTENT")),
        "public_opinion_unhappiness": int(seed.get("public_opinion_unhappiness", 0)),
        "preferred_ideology_id": seed.get("preferred_ideology_id"),
        "anarchy_turns": int(seed.get("anarchy_turns", 2)),
        "current_tenets_count": int(seed.get("current_tenets_count", 0)),
        "tenets_lost": int(seed.get("tenets_lost", 2)),
        "active_anarchy_turns": int(seed.get("active_anarchy_turns", 0)),
        # 三类待选伟人计数与玛雅已选记录
        "pending_free_great_people": int(seed.get("pending_free_great_people", 0)),
        "pending_faith_great_people": int(seed.get("pending_faith_great_people", 0)),
        "pending_maya_great_people": int(seed.get("pending_maya_great_people", 0)),
        "is_free_maya_choice": bool(seed.get("is_free_maya_choice", False)),
        "maya_chosen_unit_types": list(seed.get("maya_chosen_unit_types", [])),
        # 考古发掘挂起态（None 表示当前无挂起挖掘）
        "pending_archaeology": copy.deepcopy(seed.get("pending_archaeology")),
        # 显式挂起的内政回合硬阻塞名称（用于端到端解阻闭环测试；默认 None 不影响旧场景）
        "pending_blocking_name": seed.get("pending_blocking_name"),
    }
    sandbox._v2_extensions["domestic"] = state
    return state


def get_pending_domestic_blocking(sandbox: Any) -> tuple[int, str, str] | None:
    """读取当前挂起的 WP-C 内政回合硬阻塞 `(blocking_id, blocking_name, summary)`。

    为什么单独提供此函数：
        供 `OfflineCiv5Sandbox.get_end_turn_status()` 在既有 V1 阻塞判定之后检查是否存在
        WP-C 内政硬阻塞，确保默认旧快照零回归，同时支持 MOCK 下完整解阻闭环。
    """
    raw = sandbox._v2_extensions.get("domestic")
    if not isinstance(raw, dict):
        return None
    name = raw.get("pending_blocking_name")
    if not isinstance(name, str) or name not in _DOMESTIC_BLOCKING_META:
        return None
    blocking_id, summary = _DOMESTIC_BLOCKING_META[name]
    return blocking_id, name, summary


def _clear_domestic_blocking_if_matches(state: dict[str, Any], candidates: set[str]) -> None:
    """若当前挂起阻塞属于目标集合，则将其清空以模拟游戏内解阻。"""
    if state.get("pending_blocking_name") in candidates:
        state["pending_blocking_name"] = None


def _lookup_belief(key_or_id: str | int) -> dict[str, Any] | None:
    """按整数 ID 或 `BELIEF_*` 类型名查找内置信条目录条目。"""
    if isinstance(key_or_id, int) and not isinstance(key_or_id, bool):
        for row in _DEFAULT_BELIEF_CATALOG:
            if row["belief_id"] == key_or_id:
                return row
        return None
    if isinstance(key_or_id, str):
        norm = key_or_id.strip().upper()
        for row in _DEFAULT_BELIEF_CATALOG:
            if row["belief_type"] == norm:
                return row
    return None


def _belief_to_dto(row: dict[str, Any]) -> BeliefOptionDTO:
    """将内置信条字典转换为 `BeliefOptionDTO`。"""
    return BeliefOptionDTO(
        belief_id=int(row["belief_id"]),
        belief_type=str(row["belief_type"]),
        category=row["category"],
        name=str(row["name"]),
        description=str(row["description"]),
    )


def _lookup_religion(key_or_id: str | int) -> dict[str, Any] | None:
    """按整数 ID 或 `RELIGION_*` 类型名查找内置宗教目录条目。"""
    if isinstance(key_or_id, int) and not isinstance(key_or_id, bool):
        for row in _DEFAULT_RELIGION_CATALOG:
            if row["religion_id"] == key_or_id:
                return row
        return None
    if isinstance(key_or_id, str):
        norm = key_or_id.strip().upper()
        for row in _DEFAULT_RELIGION_CATALOG:
            if row["religion_type"] == norm:
                return row
    return None


def _lookup_ideology(key_or_id: str | int) -> dict[str, Any] | None:
    """按整数 ID 或 `POLICY_BRANCH_*` 类型名查找意识形态条目。"""
    if isinstance(key_or_id, int) and not isinstance(key_or_id, bool):
        for row in _DEFAULT_IDEOLOGY_CATALOG:
            if row["branch_id"] == key_or_id:
                return row
        return None
    if isinstance(key_or_id, str):
        norm = key_or_id.strip().upper()
        for row in _DEFAULT_IDEOLOGY_CATALOG:
            if row["branch_type"] == norm:
                return row
    return None


def _lookup_great_person(key_or_id: str | int) -> dict[str, Any] | None:
    """按整数 ID 或 `UNIT_*` 类型名查找伟人目录条目。"""
    if isinstance(key_or_id, int) and not isinstance(key_or_id, bool):
        for row in _DEFAULT_GREAT_PERSON_CATALOG:
            if row["unit_id"] == key_or_id:
                return row
        return None
    if isinstance(key_or_id, str):
        norm = key_or_id.strip().upper()
        for row in _DEFAULT_GREAT_PERSON_CATALOG:
            if row["unit_type"] == norm:
                return row
    return None


def _is_policy_branch_finished(sandbox: Any, branch_type: str) -> bool:
    """检查沙盘中指定政策分支是否已完成。"""
    for branch in sandbox._policy_options.policy_branches:
        if branch.branch_type == branch_type:
            return bool(branch.finished)
    return False


def _build_great_person_candidates(
    sandbox: Any,
    state: dict[str, Any],
    source_kind: GreatPersonSourceLiteral,
) -> list[GreatPersonCandidateDTO]:
    """按来源（FREE / FAITH / MAYA）构建带资格判定的伟人候选清单。"""
    out: list[GreatPersonCandidateDTO] = []
    has_pantheon = bool(state["has_created_pantheon"])
    has_religion = bool(state["has_created_religion"])
    still_to_found = int(state["religions_still_to_found"])
    is_free_maya = bool(state["is_free_maya_choice"])
    maya_chosen = set(state.get("maya_chosen_unit_types", []))

    for row in _DEFAULT_GREAT_PERSON_CATALOG:
        u_type = str(row["unit_type"])
        eligible = True
        disabled_reason: str | None = None

        if source_kind == "FREE":
            if row["found_religion"] and not has_pantheon:
                eligible = False
                disabled_reason = "Requires pantheon to choose Great Prophet"
        elif source_kind == "FAITH":
            if u_type == "UNIT_PROPHET":
                if (not has_pantheon) or ((not has_religion) and still_to_found <= 0):
                    eligible = False
                    disabled_reason = (
                        "Prophet unavailable from faith (no pantheon or no religions left)"
                    )
            else:
                req_branch = _FAITH_GP_POLICY_REQUIREMENTS.get(u_type)
                if req_branch is not None and not _is_policy_branch_finished(sandbox, req_branch):
                    eligible = False
                    disabled_reason = f"Requires finished policy branch: {req_branch}"
        elif source_kind == "MAYA":
            if u_type in maya_chosen and not is_free_maya:
                eligible = False
                disabled_reason = "Already chosen in earlier Maya Baktun"

        out.append(
            GreatPersonCandidateDTO(
                unit_id=int(row["unit_id"]),
                unit_type=u_type,
                name=str(row["name"]),
                eligible=eligible,
                disabled_reason=disabled_reason,
            )
        )
    return out


# ---------------------------------------------------------------------------
# 1 ~ 2. 只读查询模拟（`get_religion_overview` / `get_ideology_and_special_choices`）
# ---------------------------------------------------------------------------


def mock_get_religion_overview(sandbox: Any) -> ReligionOverviewDTO:
    """在 MOCK 沙盘中返回完整宗教全系统态势（严格遵守 `M2-R02` 战争迷雾边界）。"""
    state = ensure_domestic_state(sandbox)
    religion_disabled = bool(state["religion_disabled"])

    faith = int(sandbox._economy.faith_total)
    faith_per_turn = int(sandbox._economy.faith_per_turn)
    min_pantheon = int(state["min_faith_next_pantheon"])
    min_prophet = int(state["min_faith_next_prophet"])
    has_pantheon = bool(state["has_created_pantheon"])
    has_religion = bool(state["has_created_religion"])
    can_pantheon_ever = bool(state["can_create_pantheon_ever"]) and not religion_disabled
    can_pantheon_now = can_pantheon_ever and (not has_pantheon) and (faith >= min_pantheon)

    pantheon_dto: BeliefOptionDTO | None = None
    if has_pantheon and state.get("pantheon_belief_id") is not None:
        b_row = _lookup_belief(int(state["pantheon_belief_id"]))
        if b_row is not None:
            pantheon_dto = _belief_to_dto(b_row)

    player_beliefs: list[BeliefOptionDTO] = []
    for bid in state.get("player_belief_ids", []):
        b_row = _lookup_belief(int(bid))
        if b_row is not None:
            player_beliefs.append(_belief_to_dto(b_row))
    if not player_beliefs and pantheon_dto is not None:
        player_beliefs.append(pantheon_dto)

    holy_city_dto: HolyCitySummaryDTO | None = None
    if has_religion:
        h_cid = state.get("holy_city_id")
        target_city = (
            sandbox._our_cities.get(h_cid)
            if isinstance(h_cid, int)
            else next(iter(sandbox._our_cities.values()), None)
        )
        if target_city is not None:
            holy_city_dto = HolyCitySummaryDTO(
                city_id=target_city.city_id,
                name=target_city.name,
                x=target_city.x,
                y=target_city.y,
            )

    pref_raw = state["faith_purchase_preference"]
    faith_pref = FaithPurchasePreferenceDTO(
        type_id=int(pref_raw.get("type_id", 0)),
        type_name=str(pref_raw.get("type_name", "NO_AUTOMATIC_FAITH_PURCHASE")),
        item_id=int(pref_raw.get("item_id", 0)),
        item_type=pref_raw.get("item_type"),
    )

    avail_faith_opts: list[FaithPurchaseOptionDTO] = []
    if not religion_disabled:
        avail_faith_opts.append(
            FaithPurchaseOptionDTO(
                purchase_type="NONE",
                type_id=0,
                item_id=0,
                item_type=None,
                name="No automatic faith purchase",
                faith_cost=0,
            )
        )
        if has_religion or int(state["religions_still_to_found"]) > 0:
            avail_faith_opts.append(
                FaithPurchaseOptionDTO(
                    purchase_type="SAVE_PROPHET",
                    type_id=1,
                    item_id=0,
                    item_type=None,
                    name="Save for Great Prophet",
                    faith_cost=min_prophet,
                )
            )
        for u_opt in state.get("faith_purchasable_units", []):
            avail_faith_opts.append(
                FaithPurchaseOptionDTO(
                    purchase_type="UNIT",
                    type_id=2,
                    item_id=int(u_opt["item_id"]),
                    item_type=str(u_opt["item_type"]),
                    name=str(u_opt.get("name", u_opt["item_type"])),
                    faith_cost=int(u_opt.get("faith_cost", 200)),
                )
            )
        for b_opt in state.get("faith_purchasable_buildings", []):
            avail_faith_opts.append(
                FaithPurchaseOptionDTO(
                    purchase_type="BUILDING",
                    type_id=3,
                    item_id=int(b_opt["item_id"]),
                    item_type=str(b_opt["item_type"]),
                    name=str(b_opt.get("name", b_opt["item_type"])),
                    faith_cost=int(b_opt.get("faith_cost", 200)),
                )
            )

    # 全球已创立宗教（严格按迷雾红线对未遇文明匿名化）
    met_ids = set(state.get("met_player_ids", [sandbox._active_player_id]))
    world_religions: list[WorldReligionDTO] = []
    founded_rel_ids: set[int] = set()
    for wr in state.get("world_religions", []):
        rel_id = int(wr["religion_id"])
        founded_rel_ids.add(rel_id)
        raw_founder = int(wr.get("founder_id", -1))
        has_met = (raw_founder == sandbox._active_player_id) or (raw_founder in met_ids)
        beliefs_list: list[BeliefOptionDTO] = []
        for bid in wr.get("belief_ids", []):
            b_row = _lookup_belief(int(bid))
            if b_row is not None:
                beliefs_list.append(_belief_to_dto(b_row))
        holy_x = wr.get("holy_city_x")
        holy_y = wr.get("holy_city_y")
        holy_revealed = (
            has_met
            and isinstance(holy_x, int)
            and isinstance(holy_y, int)
            and (holy_x, holy_y) in sandbox._revealed_coords
        )
        world_religions.append(
            WorldReligionDTO(
                religion_id=rel_id,
                religion_type=wr.get("religion_type"),
                name=wr.get("name"),
                founder_id=raw_founder if has_met else -1,
                founder_name=str(wr.get("founder_name", "Unknown")) if has_met else "Unknown",
                holy_city_name=str(wr.get("holy_city_name", "Unknown")) if has_met else "Unknown",
                holy_city_x=holy_x if holy_revealed else None,
                holy_city_y=holy_y if holy_revealed else None,
                num_cities_following=int(wr.get("num_cities_following", 1)),
                beliefs=beliefs_list,
            )
        )

    available_religions: list[AvailableReligionDTO] = []
    if not religion_disabled:
        for rel_row in _DEFAULT_RELIGION_CATALOG:
            if rel_row["religion_id"] not in founded_rel_ids:
                available_religions.append(
                    AvailableReligionDTO(
                        religion_id=int(rel_row["religion_id"]),
                        religion_type=str(rel_row["religion_type"]),
                        name=str(rel_row["name"]),
                    )
                )

    # 己方城市 + 当前视野可见他国城市（严守 M2-R02 不泄露迷雾城）
    city_religions: list[CityReligionDTO] = []
    for cid in sorted(sandbox._our_cities):
        city = sandbox._our_cities[cid]
        followers: list[CityReligionFollowerDTO] = []
        maj_id: int | None = None
        maj_type: str | None = None
        if has_religion and state.get("player_religion_id") is not None:
            maj_id = int(state["player_religion_id"])
            maj_type = state.get("player_religion_type")
            followers.append(
                CityReligionFollowerDTO(
                    religion_id=maj_id,
                    religion_type=maj_type,
                    religion_name=state.get("player_religion_name"),
                    followers=max(1, city.pop),
                    pressure_per_turn=30 if (holy_city_dto and holy_city_dto.city_id == cid) else 6,
                    trade_routes_adding_pressure=0,
                )
            )
        elif has_pantheon:
            maj_id = 0
            maj_type = "RELIGION_PANTHEON"
            followers.append(
                CityReligionFollowerDTO(
                    religion_id=0,
                    religion_type="RELIGION_PANTHEON",
                    religion_name="万神殿",
                    followers=max(1, city.pop),
                    pressure_per_turn=0,
                    trade_routes_adding_pressure=0,
                )
            )
        city_religions.append(
            CityReligionDTO(
                city_id=city.city_id,
                owner_id=sandbox._active_player_id,
                name=city.name,
                x=city.x,
                y=city.y,
                population=city.pop,
                is_holy_city=bool(holy_city_dto and holy_city_dto.city_id == cid),
                majority_religion_id=maj_id,
                majority_religion_type=maj_type,
                followers=followers,
            )
        )

    for idx, enemy_city in enumerate(sandbox._get_visible_enemy_cities(), start=1):
        city_religions.append(
            CityReligionDTO(
                city_id=9000 + idx,
                owner_id=int(enemy_city.owner_id),
                name=enemy_city.name,
                x=enemy_city.x,
                y=enemy_city.y,
                population=enemy_city.pop,
                is_holy_city=False,
                majority_religion_id=None,
                majority_religion_type=None,
                followers=[],
            )
        )

    # 5 类待选信条池（排除已占用信条）
    taken_ids = set(state.get("taken_belief_ids", [])) | set(state.get("player_belief_ids", []))
    if state.get("pantheon_belief_id") is not None:
        taken_ids.add(int(state["pantheon_belief_id"]))

    pools = PendingBeliefPoolsDTO()
    if not religion_disabled:
        pools = PendingBeliefPoolsDTO(
            pantheon_beliefs=[
                _belief_to_dto(r)
                for r in _DEFAULT_BELIEF_CATALOG
                if r["category"] == "PANTHEON" and r["belief_id"] not in taken_ids
            ],
            founder_beliefs=[
                _belief_to_dto(r)
                for r in _DEFAULT_BELIEF_CATALOG
                if r["category"] == "FOUNDER" and r["belief_id"] not in taken_ids
            ],
            follower_beliefs=[
                _belief_to_dto(r)
                for r in _DEFAULT_BELIEF_CATALOG
                if r["category"] == "FOLLOWER" and r["belief_id"] not in taken_ids
            ],
            enhancer_beliefs=[
                _belief_to_dto(r)
                for r in _DEFAULT_BELIEF_CATALOG
                if r["category"] == "ENHANCER" and r["belief_id"] not in taken_ids
            ],
            reformation_beliefs=[
                _belief_to_dto(r)
                for r in _DEFAULT_BELIEF_CATALOG
                if r["category"] == "REFORMATION" and r["belief_id"] not in taken_ids
            ],
        )

    blocking_name = sandbox.get_end_turn_status().blocking_type_name
    cur_rel_blocking = blocking_name if blocking_name in _RELIGION_BLOCKING_SET else None

    return ReligionOverviewDTO(
        religion_disabled=religion_disabled,
        faith=faith,
        faith_per_turn=faith_per_turn,
        faith_from_cities=faith_per_turn,
        faith_from_minor_civs=0,
        faith_from_religion=0,
        min_faith_next_pantheon=min_pantheon,
        min_faith_next_prophet=min_prophet,
        religions_still_to_found=int(state["religions_still_to_found"]),
        can_create_pantheon_now=can_pantheon_now,
        can_create_pantheon_ever=can_pantheon_ever,
        has_created_pantheon=has_pantheon,
        pantheon_belief=pantheon_dto,
        has_created_religion=has_religion,
        player_religion_id=state.get("player_religion_id"),
        player_religion_type=state.get("player_religion_type"),
        player_religion_name=state.get("player_religion_name"),
        has_enhanced_religion=bool(state["has_enhanced_religion"]),
        is_byzantine_bonus_belief=bool(state["is_byzantine_bonus_belief"]),
        holy_city=holy_city_dto,
        player_beliefs=player_beliefs,
        faith_purchase_preference=faith_pref,
        available_faith_purchase_options=avail_faith_opts,
        world_religions=world_religions,
        available_religions=available_religions,
        city_religions=city_religions,
        pending_belief_pools=pools,
        current_religion_blocking=cur_rel_blocking,
    )


def mock_get_ideology_and_special_choices(sandbox: Any) -> IdeologyAndSpecialChoicesDTO:
    """在 MOCK 沙盘中返回意识形态、三类伟人与考古发掘特殊抉择态势（严守 `M2-R02`）。"""
    state = ensure_domestic_state(sandbox)
    blocking_name = sandbox.get_end_turn_status().blocking_type_name

    cur_ideo_id = state.get("current_ideology_id")
    cur_ideo_type = state.get("current_ideology_type")
    cur_ideo_name = state.get("current_ideology_name")

    adopted_map: dict[str, list[int]] = state.get("ideology_adopted_by_players", {})
    met_ids = set(state.get("met_player_ids", [sandbox._active_player_id]))

    avail_ideologies: list[AvailableIdeologyDTO] = []
    for row in _DEFAULT_IDEOLOGY_CATALOG:
        b_id = int(row["branch_id"])
        adopters = list(adopted_map.get(str(b_id), adopted_map.get(row["branch_type"], [])))
        if cur_ideo_id == b_id and sandbox._active_player_id not in adopters:
            adopters.append(sandbox._active_player_id)
        met_adopters = [pid for pid in adopters if pid == sandbox._active_player_id or pid in met_ids]
        avail_ideologies.append(
            AvailableIdeologyDTO(
                branch_id=b_id,
                branch_type=str(row["branch_type"]),
                name=str(row["name"]),
                free_tenets_bonus=max(0, int(row["free_tenets_bonus"]) - len(adopters)),
                adopted_count=len(adopters),
                adopted_by_met_players=met_adopters,
            )
        )

    pref_id = state.get("preferred_ideology_id")
    pref_row = _lookup_ideology(pref_id) if pref_id is not None else None
    opinion_unhappiness = int(state.get("public_opinion_unhappiness", 0))
    can_revolution = (
        isinstance(cur_ideo_id, int)
        and cur_ideo_id >= 0
        and opinion_unhappiness > 0
        and pref_row is not None
        and int(pref_row["branch_id"]) != cur_ideo_id
    )

    ideology_dto = IdeologyStatusDTO(
        current_ideology_id=cur_ideo_id,
        current_ideology_type=cur_ideo_type,
        current_ideology_name=cur_ideo_name,
        can_choose_ideology_now=(
            blocking_name == "ENDTURN_BLOCKING_CHOOSE_IDEOLOGY" and cur_ideo_id is None
        ),
        available_ideologies=avail_ideologies,
        revolution=IdeologyRevolutionDTO(
            can_revolution=can_revolution,
            public_opinion_type=state.get("public_opinion_type", "CONTENT"),
            public_opinion_unhappiness=opinion_unhappiness,
            preferred_ideology_id=int(pref_row["branch_id"]) if pref_row else None,
            preferred_ideology_type=str(pref_row["branch_type"]) if pref_row else None,
            preferred_ideology_name=str(pref_row["name"]) if pref_row else None,
            anarchy_turns=int(state.get("anarchy_turns", 2)),
            current_tenets_count=int(state.get("current_tenets_count", 0)),
            tenets_lost=int(state.get("tenets_lost", 2)),
        ),
    )

    free_cnt = int(state.get("pending_free_great_people", 0))
    faith_cnt = int(state.get("pending_faith_great_people", 0))
    maya_cnt = int(state.get("pending_maya_great_people", 0))
    gp_dto = GreatPersonChoicesDTO(
        pending_free_count=free_cnt,
        available_free_units=(
            _build_great_person_candidates(sandbox, state, "FREE") if free_cnt > 0 else []
        ),
        pending_faith_count=faith_cnt,
        available_faith_units=(
            _build_great_person_candidates(sandbox, state, "FAITH") if faith_cnt > 0 else []
        ),
        pending_maya_count=maya_cnt,
        is_free_maya_choice=bool(state.get("is_free_maya_choice", False)),
        available_maya_units=(
            _build_great_person_candidates(sandbox, state, "MAYA") if maya_cnt > 0 else []
        ),
    )

    pending_arch = state.get("pending_archaeology")
    if isinstance(pending_arch, dict):
        is_written = bool(pending_arch.get("is_written_artifact", False))
        has_art_slot = bool(pending_arch.get("has_art_slot", True))
        has_writing_slot = bool(pending_arch.get("has_writing_slot", True))
        p1_id = pending_arch.get("player1_id")
        p2_id = pending_arch.get("player2_id")
        a_type_name = pending_arch.get("artifact_type_name")
        show_2nd = (
            a_type_name not in {"ARTIFACT_BARBARIAN_CAMP", "ARTIFACT_ANCIENT_RUIN"}
            and isinstance(p2_id, int)
            and p2_id >= 0
        )

        choices: list[ArchaeologyOptionDTO] = []
        if not is_written:
            if has_art_slot:
                choices.append(
                    ArchaeologyOptionDTO(
                        choice_id=2,
                        choice_name="ARTIFACT_PLAYER1",
                        target_player_id=p1_id if isinstance(p1_id, int) and p1_id >= 0 else None,
                    )
                )
                if show_2nd:
                    choices.append(
                        ArchaeologyOptionDTO(
                            choice_id=3,
                            choice_name="ARTIFACT_PLAYER2",
                            target_player_id=p2_id,
                        )
                    )
            choices.append(
                ArchaeologyOptionDTO(
                    choice_id=1,
                    choice_name="LANDMARK",
                    target_player_id=None,
                )
            )
        else:
            if has_writing_slot:
                choices.append(
                    ArchaeologyOptionDTO(
                        choice_id=5,
                        choice_name="WRITTEN_ARTIFACT",
                        target_player_id=p1_id if isinstance(p1_id, int) and p1_id >= 0 else None,
                    )
                )
            choices.append(
                ArchaeologyOptionDTO(
                    choice_id=4,
                    choice_name="CULTURAL_RENAISSANCE",
                    target_player_id=None,
                )
            )

        arch_dto = ArchaeologyChoiceDTO(
            has_pending_dig=True,
            plot_x=int(pending_arch.get("plot_x", 0)),
            plot_y=int(pending_arch.get("plot_y", 0)),
            unit_id=pending_arch.get("unit_id"),
            is_written_artifact=is_written,
            artifact_type_id=pending_arch.get("artifact_type_id"),
            artifact_type_name=a_type_name,
            artifact_name=pending_arch.get("artifact_name", ""),
            artifact_era=pending_arch.get("artifact_era"),
            player1_id=p1_id,
            player2_id=p2_id,
            work_id=pending_arch.get("work_id"),
            written_culture_bonus=int(pending_arch.get("written_culture_bonus", 0)),
            has_art_slot=has_art_slot,
            has_writing_slot=has_writing_slot,
            available_choices=choices,
        )
    else:
        arch_dto = ArchaeologyChoiceDTO(has_pending_dig=False, available_choices=[])

    return IdeologyAndSpecialChoicesDTO(
        blocking_type_name=blocking_name,
        ideology=ideology_dto,
        great_person_choices=gp_dto,
        archaeology=arch_dto,
    )


# ---------------------------------------------------------------------------
# 3 ~ 8. 写执行状态机模拟
# ---------------------------------------------------------------------------


def mock_found_pantheon(sandbox: Any, *, belief: str | int) -> FoundPantheonResultDTO:
    """在 MOCK 沙盘中创立万神殿并自动解除 `ENDTURN_BLOCKING_FOUND_PANTHEON`。"""
    state = ensure_domestic_state(sandbox)
    if state["religion_disabled"]:
        raise LuaRpcError(
            "Religion is disabled by game options (GAMEOPTION_NO_RELIGION)",
            code="LUA_RPC_ERROR",
        )
    if state["has_created_pantheon"]:
        raise LuaRpcError("Player has already founded a pantheon", code="LUA_RPC_ERROR")

    faith_before = int(sandbox._economy.faith_total)
    min_faith = int(state["min_faith_next_pantheon"])
    if (not state["can_create_pantheon_ever"]) or faith_before < min_faith:
        raise LuaRpcError(
            "Player cannot create a pantheon right now (insufficient faith or too late)",
            code="LUA_RPC_ERROR",
        )

    b_row = _lookup_belief(belief)
    if b_row is None:
        raise LuaRpcError(f"Unknown belief identifier: {belief}", code="LUA_RPC_ERROR")
    taken = set(state.get("taken_belief_ids", [])) | set(state.get("player_belief_ids", []))
    if b_row["category"] != "PANTHEON" or b_row["belief_id"] in taken:
        raise LuaRpcError(
            f"Belief is not available in GetAvailablePantheonBeliefs: {b_row['belief_type']}",
            code="LUA_RPC_ERROR",
        )

    state["has_created_pantheon"] = True
    state["pantheon_belief_id"] = int(b_row["belief_id"])
    if int(b_row["belief_id"]) not in state["player_belief_ids"]:
        state["player_belief_ids"].append(int(b_row["belief_id"]))
    _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_FOUND_PANTHEON"})

    return FoundPantheonResultDTO(
        applied=True,
        error_reason=None,
        belief_id=int(b_row["belief_id"]),
        belief_type=str(b_row["belief_type"]),
        faith_before=faith_before,
        faith_after=int(sandbox._economy.faith_total),
        blocking_after=sandbox.get_end_turn_status().blocking_type_name,
        settle_wait_ms=0,
        timed_out=False,
    )


def mock_found_or_enhance_religion(
    sandbox: Any,
    *,
    mode: ReligionActionModeLiteral,
    religion: str | int | None = None,
    custom_name: str | None = None,
    pantheon_belief: str | int | None = None,
    founder_belief: str | int | None = None,
    follower_belief: str | int | None = None,
    bonus_belief: str | int | None = None,
    enhancer_belief: str | int | None = None,
    reformation_belief: str | int | None = None,
    city_x: int | None = None,
    city_y: int | None = None,
) -> FoundOrEnhanceReligionResultDTO:
    """在 MOCK 沙盘中执行创立宗教、强化宗教或添加改革信条。"""
    del city_x, city_y  # MOCK 沙盘以首都/圣城作为宗教归属城，坐标仅在 LIVE 引擎发包使用
    state = ensure_domestic_state(sandbox)
    if state["religion_disabled"]:
        raise LuaRpcError(
            "Religion is disabled by game options (GAMEOPTION_NO_RELIGION)",
            code="LUA_RPC_ERROR",
        )

    norm_mode = str(mode).upper()
    taken = set(state.get("taken_belief_ids", [])) | set(state.get("player_belief_ids", []))
    if state.get("pantheon_belief_id") is not None:
        taken.add(int(state["pantheon_belief_id"]))

    if norm_mode == "FOUND":
        if state["has_created_religion"]:
            raise LuaRpcError("Player has already founded a religion", code="LUA_RPC_ERROR")
        if religion is None:
            raise LuaRpcError("Missing religion identifier for FOUND mode", code="INVALID_PARAMS")
        if isinstance(religion, str) and religion.strip().upper() == "RELIGION_PANTHEON":
            raise LuaRpcError(
                "RELIGION_PANTHEON cannot be selected as a founded religion",
                code="LUA_RPC_ERROR",
            )
        rel_row = _lookup_religion(religion)
        if rel_row is None:
            raise LuaRpcError(f"Unknown religion identifier: {religion}", code="LUA_RPC_ERROR")
        founded_ids = {int(wr["religion_id"]) for wr in state.get("world_religions", [])}
        if int(rel_row["religion_id"]) in founded_ids:
            raise LuaRpcError(
                f"Religion has already been founded: {rel_row['religion_type']}",
                code="LUA_RPC_ERROR",
            )

        selected_ids: list[int] = []
        if not state["has_created_pantheon"]:
            if pantheon_belief is None:
                raise LuaRpcError(
                    "Player has no pantheon yet; valid pantheon_belief is required",
                    code="LUA_RPC_ERROR",
                )
            pan_row = _lookup_belief(pantheon_belief)
            if pan_row is None or pan_row["category"] != "PANTHEON" or pan_row["belief_id"] in taken:
                raise LuaRpcError(
                    f"Belief is not available in GetAvailablePantheonBeliefs: {pantheon_belief}",
                    code="LUA_RPC_ERROR",
                )
            selected_ids.append(int(pan_row["belief_id"]))
            state["has_created_pantheon"] = True
            state["pantheon_belief_id"] = int(pan_row["belief_id"])
        elif state.get("pantheon_belief_id") is not None:
            selected_ids.append(int(state["pantheon_belief_id"]))

        if founder_belief is None or follower_belief is None:
            raise LuaRpcError(
                "FOUND mode requires founder_belief and follower_belief",
                code="INVALID_PARAMS",
            )
        f_row = _lookup_belief(founder_belief)
        if f_row is None or f_row["category"] != "FOUNDER" or f_row["belief_id"] in taken:
            raise LuaRpcError(
                f"Belief is not available in GetAvailableFounderBeliefs: {founder_belief}",
                code="LUA_RPC_ERROR",
            )
        fl_row = _lookup_belief(follower_belief)
        if fl_row is None or fl_row["category"] != "FOLLOWER" or fl_row["belief_id"] in taken:
            raise LuaRpcError(
                f"Belief is not available in GetAvailableFollowerBeliefs: {follower_belief}",
                code="LUA_RPC_ERROR",
            )
        selected_ids.extend([int(f_row["belief_id"]), int(fl_row["belief_id"])])

        if state["is_byzantine_bonus_belief"]:
            if bonus_belief is None:
                raise LuaRpcError(
                    "Byzantine UA requires a valid bonus_belief",
                    code="LUA_RPC_ERROR",
                )
            b_row = _lookup_belief(bonus_belief)
            if b_row is None:
                raise LuaRpcError(
                    f"Byzantine UA requires a valid bonus_belief: {bonus_belief}",
                    code="LUA_RPC_ERROR",
                )
            if int(b_row["belief_id"]) in selected_ids:
                raise LuaRpcError(
                    f"bonus_belief duplicates another selected belief: {b_row['belief_type']}",
                    code="LUA_RPC_ERROR",
                )
            if int(b_row["belief_id"]) in taken or b_row["category"] == "REFORMATION":
                raise LuaRpcError(
                    f"bonus_belief is not currently available: {b_row['belief_type']}",
                    code="LUA_RPC_ERROR",
                )
            selected_ids.append(int(b_row["belief_id"]))

        capital = next(iter(sandbox._our_cities.values()), None)
        rel_name = custom_name.strip() if isinstance(custom_name, str) and custom_name.strip() else str(rel_row["name"])
        state["has_created_religion"] = True
        state["player_religion_id"] = int(rel_row["religion_id"])
        state["player_religion_type"] = str(rel_row["religion_type"])
        state["player_religion_name"] = rel_name
        state["holy_city_id"] = capital.city_id if capital is not None else None
        state["player_belief_ids"] = list(selected_ids)
        state["religions_still_to_found"] = max(0, int(state["religions_still_to_found"]) - 1)
        state["world_religions"].append(
            {
                "religion_id": int(rel_row["religion_id"]),
                "religion_type": str(rel_row["religion_type"]),
                "name": rel_name,
                "founder_id": sandbox._active_player_id,
                "founder_name": sandbox._player_civ,
                "holy_city_name": capital.name if capital is not None else "Unknown",
                "holy_city_x": capital.x if capital is not None else None,
                "holy_city_y": capital.y if capital is not None else None,
                "num_cities_following": max(1, len(sandbox._our_cities)),
                "belief_ids": list(selected_ids),
            }
        )
        _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_FOUND_RELIGION"})
        return FoundOrEnhanceReligionResultDTO(
            applied=True,
            error_reason=None,
            mode="FOUND",
            religion_id=int(rel_row["religion_id"]),
            belief_count_before=0,
            belief_count_after=len(selected_ids),
            blocking_after=sandbox.get_end_turn_status().blocking_type_name,
            settle_wait_ms=0,
            timed_out=False,
        )

    if norm_mode == "ENHANCE":
        if not state["has_created_religion"] or state.get("player_religion_id") is None:
            raise LuaRpcError(
                "Player must found a religion before enhancing it",
                code="LUA_RPC_ERROR",
            )
        if follower_belief is None or enhancer_belief is None:
            raise LuaRpcError(
                "ENHANCE mode requires follower_belief and enhancer_belief",
                code="INVALID_PARAMS",
            )
        fl_row = _lookup_belief(follower_belief)
        if fl_row is None or fl_row["category"] != "FOLLOWER" or fl_row["belief_id"] in taken:
            raise LuaRpcError(
                f"Belief is not available in GetAvailableFollowerBeliefs: {follower_belief}",
                code="LUA_RPC_ERROR",
            )
        en_row = _lookup_belief(enhancer_belief)
        if en_row is None or en_row["category"] != "ENHANCER" or en_row["belief_id"] in taken:
            raise LuaRpcError(
                f"Belief is not available in GetAvailableEnhancerBeliefs: {enhancer_belief}",
                code="LUA_RPC_ERROR",
            )

        count_before = len(state["player_belief_ids"])
        state["player_belief_ids"].extend([int(fl_row["belief_id"]), int(en_row["belief_id"])])
        state["has_enhanced_religion"] = True
        rel_id = int(state["player_religion_id"])
        for wr in state["world_religions"]:
            if int(wr["religion_id"]) == rel_id:
                wr["belief_ids"] = list(state["player_belief_ids"])
        _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_ENHANCE_RELIGION"})
        return FoundOrEnhanceReligionResultDTO(
            applied=True,
            error_reason=None,
            mode="ENHANCE",
            religion_id=rel_id,
            belief_count_before=count_before,
            belief_count_after=len(state["player_belief_ids"]),
            blocking_after=sandbox.get_end_turn_status().blocking_type_name,
            settle_wait_ms=0,
            timed_out=False,
        )

    if norm_mode == "REFORMATION":
        if not state["has_created_religion"] or state.get("player_religion_id") is None:
            raise LuaRpcError(
                "Player must found a religion to add a reformation belief",
                code="LUA_RPC_ERROR",
            )
        if reformation_belief is None:
            raise LuaRpcError(
                "REFORMATION mode requires reformation_belief",
                code="INVALID_PARAMS",
            )
        ref_row = _lookup_belief(reformation_belief)
        if ref_row is None or ref_row["category"] != "REFORMATION" or ref_row["belief_id"] in taken:
            raise LuaRpcError(
                f"Belief is not available in GetAvailableReformationBeliefs: {reformation_belief}",
                code="LUA_RPC_ERROR",
            )
        count_before = len(state["player_belief_ids"])
        state["player_belief_ids"].append(int(ref_row["belief_id"]))
        rel_id = int(state["player_religion_id"])
        for wr in state["world_religions"]:
            if int(wr["religion_id"]) == rel_id:
                wr["belief_ids"] = list(state["player_belief_ids"])
        _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_ADD_REFORMATION_BELIEF"})
        return FoundOrEnhanceReligionResultDTO(
            applied=True,
            error_reason=None,
            mode="REFORMATION",
            religion_id=rel_id,
            belief_count_before=count_before,
            belief_count_after=len(state["player_belief_ids"]),
            blocking_after=sandbox.get_end_turn_status().blocking_type_name,
            settle_wait_ms=0,
            timed_out=False,
        )

    raise LuaRpcError(f"Unsupported religion mode: {mode}", code="INVALID_PARAMS")


def mock_set_faith_purchase_preference(
    sandbox: Any,
    *,
    purchase_type: str,
    item: str | int | None = None,
) -> SetFaithPurchasePrefResultDTO:
    """在 MOCK 沙盘中设置自动信仰购买偏好。"""
    state = ensure_domestic_state(sandbox)
    if state["religion_disabled"]:
        raise LuaRpcError(
            "Religion is disabled by game options (GAMEOPTION_NO_RELIGION)",
            code="LUA_RPC_ERROR",
        )

    norm_key = str(purchase_type).strip().upper()
    spec = _FAITH_PURCHASE_TYPE_ALIAS.get(norm_key)
    if spec is None:
        raise LuaRpcError(f"Unsupported purchase_type: {purchase_type}", code="INVALID_PARAMS")
    canonical_type, type_id, type_name = spec

    target_item_id = 0
    target_item_type: str | None = None

    if canonical_type == "SAVE_PROPHET":
        if (not state["has_created_religion"]) and int(state["religions_still_to_found"]) <= 0:
            raise LuaRpcError(
                "Cannot save for Great Prophet in current era or religion state",
                code="LUA_RPC_ERROR",
            )
    elif canonical_type == "UNIT":
        matched = None
        for u_opt in state.get("faith_purchasable_units", []):
            if (isinstance(item, int) and not isinstance(item, bool) and int(u_opt["item_id"]) == item) or (
                isinstance(item, str) and str(u_opt["item_type"]).upper() == item.strip().upper()
            ):
                matched = u_opt
                break
        if matched is None:
            raise LuaRpcError(
                f"Unit is not available for faith purchase in any city: {item}",
                code="LUA_RPC_ERROR",
            )
        target_item_id = int(matched["item_id"])
        target_item_type = str(matched["item_type"])
    elif canonical_type == "BUILDING":
        matched = None
        for b_opt in state.get("faith_purchasable_buildings", []):
            if (isinstance(item, int) and not isinstance(item, bool) and int(b_opt["item_id"]) == item) or (
                isinstance(item, str) and str(b_opt["item_type"]).upper() == item.strip().upper()
            ):
                matched = b_opt
                break
        if matched is None:
            raise LuaRpcError(
                f"Building is not available for faith purchase in any city: {item}",
                code="LUA_RPC_ERROR",
            )
        target_item_id = int(matched["item_id"])
        target_item_type = str(matched["item_type"])

    state["faith_purchase_preference"] = {
        "type_id": type_id,
        "type_name": type_name,
        "item_id": target_item_id,
        "item_type": target_item_type,
    }
    return SetFaithPurchasePrefResultDTO(
        applied=True,
        error_reason=None,
        purchase_type=canonical_type,
        item_id=target_item_id,
        item_type=target_item_type,
        current_type_after=type_id,
        current_item_after=target_item_id,
        settle_wait_ms=0,
        timed_out=False,
    )


def mock_choose_ideology(
    sandbox: Any,
    *,
    ideology: str | int | None = None,
    is_revolution: bool = False,
) -> ChooseIdeologyResultDTO:
    """在 MOCK 沙盘中首次选择意识形态或在高不满度下革命切换意识形态。"""
    state = ensure_domestic_state(sandbox)
    if sandbox._policy_options.policies_disabled:
        raise LuaRpcError(
            "Policies/Ideologies are disabled by game options (GAMEOPTION_NO_POLICIES)",
            code="LUA_RPC_ERROR",
        )

    cur_ideo_id = state.get("current_ideology_id")

    if is_revolution:
        if not isinstance(cur_ideo_id, int) or cur_ideo_id < 0:
            raise LuaRpcError(
                "Player has not adopted an ideology yet; cannot trigger revolution",
                code="LUA_RPC_ERROR",
            )
        if int(state.get("public_opinion_unhappiness", 0)) <= 0:
            raise LuaRpcError(
                "Public opinion unhappiness is 0; ideology revolution is not allowed",
                code="LUA_RPC_ERROR",
            )
        pref_id = state.get("preferred_ideology_id")
        pref_row = _lookup_ideology(pref_id) if pref_id is not None else None
        if pref_row is None or int(pref_row["branch_id"]) == cur_ideo_id:
            raise LuaRpcError(
                "No valid preferred ideology available for revolution",
                code="LUA_RPC_ERROR",
            )
        if ideology is not None:
            req_row = _lookup_ideology(ideology)
            if req_row is None or int(req_row["branch_id"]) != int(pref_row["branch_id"]):
                raise LuaRpcError(
                    f"Requested ideology ({ideology}) does not match public opinion preferred ideology ({pref_row['branch_type']})",
                    code="LUA_RPC_ERROR",
                )

        new_id = int(pref_row["branch_id"])
        new_type = str(pref_row["branch_type"])
        new_name = str(pref_row["name"])
        state["current_ideology_id"] = new_id
        state["current_ideology_type"] = new_type
        state["current_ideology_name"] = new_name
        state["public_opinion_type"] = "CONTENT"
        state["public_opinion_unhappiness"] = 0
        state["preferred_ideology_id"] = None
        state["active_anarchy_turns"] = int(state.get("anarchy_turns", 2))
        state["current_tenets_count"] = max(
            0, int(state.get("current_tenets_count", 0)) - int(state.get("tenets_lost", 2))
        )
        sandbox._policy_options.ideology_branch_id = new_id
        sandbox._policy_options.ideology_branch_type = new_type
        _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_CHOOSE_IDEOLOGY"})

        return ChooseIdeologyResultDTO(
            applied=True,
            error_reason=None,
            is_revolution=True,
            ideology_branch_id=new_id,
            ideology_branch_type=new_type,
            free_tenets_after=int(sandbox._policy_options.free_tenets),
            blocking_after=sandbox.get_end_turn_status().blocking_type_name,
            settle_wait_ms=0,
            timed_out=False,
        )

    # 首次选择意识形态
    if isinstance(cur_ideo_id, int) and cur_ideo_id >= 0:
        raise LuaRpcError(
            "Player has already adopted an ideology; set is_revolution=true to switch",
            code="LUA_RPC_ERROR",
        )
    if ideology is None:
        raise LuaRpcError("Missing or invalid ideology branch identifier", code="INVALID_PARAMS")
    branch_row = _lookup_ideology(ideology)
    if branch_row is None:
        raise LuaRpcError(
            f"Unknown ideology branch identifier: {ideology}",
            code="LUA_RPC_ERROR",
        )

    b_id = int(branch_row["branch_id"])
    b_type = str(branch_row["branch_type"])
    adopted_map: dict[str, list[int]] = state.setdefault("ideology_adopted_by_players", {})
    existing_adopters = list(adopted_map.get(str(b_id), []))
    free_bonus = max(0, int(branch_row["free_tenets_bonus"]) - len(existing_adopters))

    state["current_ideology_id"] = b_id
    state["current_ideology_type"] = b_type
    state["current_ideology_name"] = str(branch_row["name"])
    sandbox._policy_options.ideology_branch_id = b_id
    sandbox._policy_options.ideology_branch_type = b_type
    sandbox._policy_options.free_tenets = int(sandbox._policy_options.free_tenets) + free_bonus
    _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_CHOOSE_IDEOLOGY"})

    return ChooseIdeologyResultDTO(
        applied=True,
        error_reason=None,
        is_revolution=False,
        ideology_branch_id=b_id,
        ideology_branch_type=b_type,
        free_tenets_after=int(sandbox._policy_options.free_tenets),
        blocking_after=sandbox.get_end_turn_status().blocking_type_name,
        settle_wait_ms=0,
        timed_out=False,
    )


def mock_choose_free_great_person(
    sandbox: Any,
    *,
    unit_type: str | int,
    source_kind: GreatPersonSourceLiteral | None = None,
) -> ChooseGreatPersonResultDTO:
    """在 MOCK 沙盘中选择自由/信仰/玛雅伟人，在首都生成单位并自动解阻。"""
    state = ensure_domestic_state(sandbox)
    gp_row = _lookup_great_person(unit_type)
    if gp_row is None:
        raise LuaRpcError(
            f"Unknown great person unit identifier: {unit_type}",
            code="LUA_RPC_ERROR",
        )

    free_cnt = int(state.get("pending_free_great_people", 0))
    faith_cnt = int(state.get("pending_faith_great_people", 0))
    maya_cnt = int(state.get("pending_maya_great_people", 0))

    resolved_kind: GreatPersonSourceLiteral
    if source_kind is not None:
        norm_kind = str(source_kind).strip().upper()
        if norm_kind not in {"FREE", "FAITH", "MAYA"}:
            raise LuaRpcError(
                f"Unsupported source_kind (expected FREE, FAITH, or MAYA): {source_kind}",
                code="INVALID_PARAMS",
            )
        resolved_kind = norm_kind  # type: ignore[assignment]
    else:
        blocking_name = sandbox.get_end_turn_status().blocking_type_name
        if blocking_name == "ENDTURN_BLOCKING_FREE_ITEMS" and free_cnt > 0:
            resolved_kind = "FREE"
        elif blocking_name == "ENDTURN_BLOCKING_FAITH_GREAT_PERSON" and faith_cnt > 0:
            resolved_kind = "FAITH"
        elif blocking_name == "ENDTURN_BLOCKING_MAYA_LONG_COUNT" and maya_cnt > 0:
            resolved_kind = "MAYA"
        elif free_cnt > 0:
            resolved_kind = "FREE"
        elif faith_cnt > 0:
            resolved_kind = "FAITH"
        elif maya_cnt > 0:
            resolved_kind = "MAYA"
        else:
            raise LuaRpcError(
                "No pending free/faith/maya great person choice available",
                code="LUA_RPC_ERROR",
            )

    # 校验待选计数与候选资格
    candidates = _build_great_person_candidates(sandbox, state, resolved_kind)
    matched_cand = next(
        (c for c in candidates if c.unit_id == int(gp_row["unit_id"])),
        None,
    )
    if matched_cand is None or not matched_cand.eligible:
        reason = matched_cand.disabled_reason if matched_cand else "Not eligible"
        raise LuaRpcError(
            f"Great Person {gp_row['unit_type']} is not eligible for {resolved_kind}: {reason}",
            code="LUA_RPC_ERROR",
        )

    if resolved_kind == "FREE":
        if free_cnt <= 0:
            raise LuaRpcError(
                "No pending free Great Person choice (GetNumFreeGreatPeople == 0)",
                code="LUA_RPC_ERROR",
            )
        count_before = free_cnt
        state["pending_free_great_people"] = free_cnt - 1
        remaining_after = state["pending_free_great_people"]
        if remaining_after == 0:
            _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_FREE_ITEMS"})
    elif resolved_kind == "FAITH":
        if faith_cnt <= 0:
            raise LuaRpcError(
                "No pending faith Great Person choice (GetNumFaithGreatPeople == 0)",
                code="LUA_RPC_ERROR",
            )
        count_before = faith_cnt
        state["pending_faith_great_people"] = faith_cnt - 1
        remaining_after = state["pending_faith_great_people"]
        if remaining_after == 0:
            _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_FAITH_GREAT_PERSON"})
    else:
        if maya_cnt <= 0:
            raise LuaRpcError(
                "No pending Maya Long Count choice (GetNumMayaBoosts == 0)",
                code="LUA_RPC_ERROR",
            )
        count_before = maya_cnt
        state["pending_maya_great_people"] = maya_cnt - 1
        remaining_after = state["pending_maya_great_people"]
        if str(gp_row["unit_type"]) not in state["maya_chosen_unit_types"]:
            state["maya_chosen_unit_types"].append(str(gp_row["unit_type"]))
        if remaining_after == 0:
            _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_MAYA_LONG_COUNT"})

    # 在首都生成对应伟人单位加入沙盘（便于后续查到该单位）
    capital = next(iter(sandbox._our_cities.values()), None)
    spawn_x = capital.x if capital is not None else 0
    spawn_y = capital.y if capital is not None else 0
    new_uid = sandbox._next_spawn_unit_id
    sandbox._next_spawn_unit_id += 1
    sandbox._our_units[new_uid] = UnitSummaryDTO(
        unit_id=new_uid,
        unit_type=str(gp_row["unit_type"]),
        name=str(gp_row["name"]),
        x=spawn_x,
        y=spawn_y,
        hp=100,
        max_hp=100,
        moves_left=2.0,
        max_moves=2.0,
        combat_strength=0,
        ranged_strength=0,
        domain="LAND",
        is_civilian=True,
        can_act=True,
    )
    sandbox._refresh_visibility()

    return ChooseGreatPersonResultDTO(
        applied=True,
        error_reason=None,
        source_kind=resolved_kind,
        unit_id=int(gp_row["unit_id"]),
        unit_type=str(gp_row["unit_type"]),
        remaining_before=count_before,
        remaining_after=remaining_after,
        blocking_after=sandbox.get_end_turn_status().blocking_type_name,
        settle_wait_ms=0,
        timed_out=False,
    )


def mock_choose_archaeology_action(
    sandbox: Any,
    *,
    choice: int | str,
    plot_x: int | None = None,
    plot_y: int | None = None,
    unit_id: int | None = None,
) -> ChooseArchaeologyResultDTO:
    """在 MOCK 沙盘中提交考古发掘抉择（1..5），校验普通/书面文物与槽位后解阻。"""
    state = ensure_domestic_state(sandbox)
    pending_arch = state.get("pending_archaeology")
    if not isinstance(pending_arch, dict):
        raise LuaRpcError("No pending archaeology dig complete plot", code="LUA_RPC_ERROR")

    dig_x = int(pending_arch.get("plot_x", 0))
    dig_y = int(pending_arch.get("plot_y", 0))
    if plot_x is not None or plot_y is not None:
        if plot_x != dig_x or plot_y != dig_y:
            raise LuaRpcError(
                f"Plot ({plot_x},{plot_y}) does not match pending dig plot ({dig_x},{dig_y})",
                code="LUA_RPC_ERROR",
            )

    choice_id: int | None = None
    if isinstance(choice, int) and not isinstance(choice, bool):
        choice_id = choice
    elif isinstance(choice, str) and choice.strip():
        choice_id = _ARCHAEOLOGY_CHOICE_BY_NAME.get(choice.strip().upper())
    if choice_id is None or choice_id not in _ARCHAEOLOGY_NAME_BY_ID:
        raise LuaRpcError(
            f"Invalid archaeology choice (expected 1..5 or choice name): {choice}",
            code="INVALID_PARAMS",
        )
    choice_name = _ARCHAEOLOGY_NAME_BY_ID[choice_id]

    is_written = bool(pending_arch.get("is_written_artifact", False))
    has_art_slot = bool(pending_arch.get("has_art_slot", True))
    has_writing_slot = bool(pending_arch.get("has_writing_slot", True))
    p2_id = pending_arch.get("player2_id")
    a_type_name = pending_arch.get("artifact_type_name")

    if is_written:
        if choice_id not in {4, 5}:
            raise LuaRpcError(
                "Written artifact site only supports choices 4 (CULTURAL_RENAISSANCE) or 5 (WRITTEN_ARTIFACT)",
                code="LUA_RPC_ERROR",
            )
        if choice_id == 5 and not has_writing_slot:
            raise LuaRpcError(
                "No available Great Work of Writing slot for WRITTEN_ARTIFACT",
                code="LUA_RPC_ERROR",
            )
        if choice_id == 4:
            bonus = int(pending_arch.get("written_culture_bonus", 0))
            if bonus > 0:
                sandbox._policy_options.culture += bonus
    else:
        if choice_id not in {1, 2, 3}:
            raise LuaRpcError(
                "Standard artifact site only supports choices 1 (LANDMARK), 2 (ARTIFACT_PLAYER1), or 3 (ARTIFACT_PLAYER2)",
                code="LUA_RPC_ERROR",
            )
        if choice_id in {2, 3} and not has_art_slot:
            raise LuaRpcError(
                f"No available Artifact slot for choice {choice_name}",
                code="LUA_RPC_ERROR",
            )
        if choice_id == 3 and (
            not isinstance(p2_id, int)
            or p2_id < 0
            or a_type_name in {"ARTIFACT_BARBARIAN_CAMP", "ARTIFACT_ANCIENT_RUIN"}
        ):
            raise LuaRpcError(
                "ARTIFACT_PLAYER2 is not available for this site",
                code="LUA_RPC_ERROR",
            )

    resolved_uid = (
        unit_id
        if isinstance(unit_id, int)
        else (int(pending_arch["unit_id"]) if isinstance(pending_arch.get("unit_id"), int) else -1)
    )
    state["pending_archaeology"] = None
    _clear_domestic_blocking_if_matches(state, {"ENDTURN_BLOCKING_CHOOSE_ARCHAEOLOGY"})

    return ChooseArchaeologyResultDTO(
        applied=True,
        error_reason=None,
        choice_id=choice_id,
        choice_name=choice_name,
        plot_x=dig_x,
        plot_y=dig_y,
        unit_id=resolved_uid,
        blocking_after=sandbox.get_end_turn_status().blocking_type_name,
        settle_wait_ms=0,
        timed_out=False,
    )


__all__: list[str] = [
    "ensure_domestic_state",
    "get_pending_domestic_blocking",
    "mock_choose_archaeology_action",
    "mock_choose_free_great_person",
    "mock_choose_ideology",
    "mock_found_or_enhance_religion",
    "mock_found_pantheon",
    "mock_get_ideology_and_special_choices",
    "mock_get_religion_overview",
    "mock_set_faith_purchase_preference",
]
