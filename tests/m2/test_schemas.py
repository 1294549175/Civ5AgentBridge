"""M2S1A 工程底座与共享 DTO 契约层（`schemas/`）自动化测试套件。

模块职责：
    - WP1：校验独立 `.venv` Python >= 3.14 环境、核心/开发依赖就绪、顶层包隔离、
      `.gitignore` 覆盖规则，以及 `A-02` 静态 AST 零耦合与零 `print()` 红线守卫；
    - WP2/WP3（后续扩充）：覆盖全量 Pydantic v2 DTO 契约、《03》/EXP-05 向后兼容、
      `DEV-05` 省略键补齐与 `SnapshotV2Document` 往返序列化。

依赖边界与关联红线：
    - 严格遵守 `M2-R01`（`schemas/` 仅依赖标准库与 `pydantic` v2）与 `A-02` 静态审计。
"""

from __future__ import annotations

import ast
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
SCHEMAS_DIR = SRC_ROOT / "schemas"
TOP_INIT_FILE = SRC_ROOT / "__init__.py"
GITIGNORE_FILE = PROJECT_ROOT / ".gitignore"

FORBIDDEN_IMPORT_ROOTS = frozenset({"mcp", "sqlite3", "asyncio", "httpx", "anyio"})


def _check_ast_no_print(tree: ast.AST, filepath: Path) -> list[str]:
    """检查 AST 中是否存在 `print(...)` 调用。"""
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            violations.append(f"{filepath.name}:{node.lineno} 禁止调用 print()")
    return violations


def _is_allowed_schemas_import(module_name: str, imported_names: list[str] | None = None) -> bool:
    """判断 `schemas/*.py` 中的绝对导入是否符合 `M2-R01` / `A-02` 白名单。"""
    root = module_name.split(".")[0]
    if root in FORBIDDEN_IMPORT_ROOTS:
        return False
    if module_name == "civ5_agent_console.mcp_server" or module_name.startswith("civ5_agent_console.mcp_server."):
        return False
    if module_name == "civ5_agent_console.schemas" or module_name.startswith("civ5_agent_console.schemas."):
        return True
    if module_name == "civ5_agent_console" and imported_names is not None:
        return all(name == "schemas" for name in imported_names)
    if root == "pydantic" or root in sys.stdlib_module_names:
        return True
    return False


def test_python_version_and_core_dependencies() -> None:
    """校验 Python >= 3.14 及核心/开发依赖（pydantic v2、mcp 2.x、anyio、pytest）就绪。"""
    assert sys.version_info >= (3, 14), f"要求 Python >= 3.14，当前为 {sys.version}"

    pydantic = importlib.import_module("pydantic")
    major_ver = int(pydantic.__version__.split(".")[0])
    assert major_ver == 2, f"要求 pydantic v2，当前版本为 {pydantic.__version__}"

    mcp_server_mod = importlib.import_module("mcp.server.mcpserver")
    assert hasattr(mcp_server_mod, "MCPServer"), "mcp.server.mcpserver 缺少 MCPServer 类"

    importlib.import_module("anyio")
    importlib.import_module("pytest")


def test_top_level_package_metadata_and_isolation() -> None:
    """校验顶层包 `civ5_agent_console` 元数据及零运行时泄露隔离。"""
    pkg = importlib.import_module("civ5_agent_console")
    assert pkg.__version__ == "0.1.0"
    assert pkg.__all__ == ["__version__"]
    # 使用独立干净子进程验证顶层包隔离，避免同进程收集其他测试文件时预先导入 mcp_server 造成误报；
    # 显式隔离 PYTHONPATH / safe-path(-P) 并以 SystemExit 替代裸 assert，确保 PYTHONOPTIMIZE=1 下仍严格生效
    expected_init = str(TOP_INIT_FILE.resolve())
    probe_env = os.environ.copy()
    probe_env["PYTHONPATH"] = str((PROJECT_ROOT / "src").resolve())
    probe_code = (
        "import sys; "
        "from pathlib import Path; "
        "import civ5_agent_console; "
        f"expected = Path({expected_init!r}).resolve(); "
        "actual = Path(getattr(civ5_agent_console, '__file__', '') or '').resolve(); "
        "actual == expected or sys.exit(f'导入来源不匹配: actual={actual}, expected={expected}'); "
        "civ5_agent_console.__all__ == ['__version__'] or sys.exit(f'__all__ 异常: {civ5_agent_console.__all__!r}'); "
        "'civ5_agent_console.mcp_server' not in sys.modules or sys.exit('隐式加载了 civ5_agent_console.mcp_server'); "
        "not hasattr(civ5_agent_console, 'mcp_server') or sys.exit('顶层包意外暴露 mcp_server 属性')"
    )
    probe = subprocess.run(
        [sys.executable, "-P", "-c", probe_code],
        cwd=str(PROJECT_ROOT),
        env=probe_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        pytest.fail(f"顶层包隔离检查失败: {probe.stderr or probe.stdout}")


def test_schemas_package_importable() -> None:
    """校验 `civ5_agent_console.schemas` 命名空间可正常导入。"""
    schemas_pkg = importlib.import_module("civ5_agent_console.schemas")
    assert isinstance(schemas_pkg.__all__, list)


def test_schemas_static_ast_zero_coupling_and_no_print() -> None:
    """A-02 静态 AST 审计：`schemas/*.py` 仅允许标准库与 pydantic，禁止非法依赖与 print()。"""
    py_files = sorted(SCHEMAS_DIR.glob("*.py"))
    assert py_files, f"未找到任何 schemas Python 文件: {SCHEMAS_DIR}"

    violations: list[str] = []
    for py_file in py_files:
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))

        violations.extend(_check_ast_no_print(tree, py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if not _is_allowed_schemas_import(alias.name):
                        violations.append(f"{py_file.name}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    continue
                mod_name = node.module or ""
                names = [alias.name for alias in node.names]
                if not _is_allowed_schemas_import(mod_name, imported_names=names):
                    violations.append(f"{py_file.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}")

    assert not violations, "检测到违反 A-02 零耦合红线:\n" + "\n".join(violations)


def test_top_level_init_static_ast_no_runtime_leak() -> None:
    """静态 AST 审计：顶层 `__init__.py` 严禁导入 mcp/运行时模块或调用 print()。"""
    source = TOP_INIT_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(TOP_INIT_FILE))

    violations = _check_ast_no_print(tree, TOP_INIT_FILE)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_IMPORT_ROOTS or "mcp_server" in alias.name:
                    violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            mod_name = node.module or ""
            root = mod_name.split(".")[0]
            if root in FORBIDDEN_IMPORT_ROOTS or "mcp_server" in mod_name:
                violations.append(f"{TOP_INIT_FILE.name}:{node.lineno} 禁止从 {mod_name} 导入")

    assert not violations, "顶层 __init__.py 存在运行时泄露:\n" + "\n".join(violations)


def test_gitignore_covers_venv_and_runtime() -> None:
    """校验 `.gitignore` 已覆盖 `.venv/` 与 `data/runtime/`。"""
    lines = [
        line.split("#", 1)[0].strip()
        for line in GITIGNORE_FILE.read_text(encoding="utf-8").splitlines()
    ]
    non_empty = {line for line in lines if line}
    assert ".venv/" in non_empty, ".gitignore 缺少 .venv/ 忽略规则"
    assert "data/runtime/" in non_empty, ".gitignore 缺少 data/runtime/ 忽略规则"


# =============================================================================
# WP2：common.py 与 game_state.py 全量 DTO 契约、兼容性与负向边界单测
# =============================================================================


def test_schemas_wp2_public_exports_completeness() -> None:
    """校验 `civ5_agent_console.schemas` 已完整导出 `common` 与 `game_state` 全部符号。"""
    import civ5_agent_console.schemas as schemas_pkg
    from civ5_agent_console.schemas import common, game_state

    expected = set(common.__all__) | set(game_state.__all__)
    assert expected.issubset(set(schemas_pkg.__all__))
    for symbol in expected:
        assert hasattr(schemas_pkg, symbol), f"schemas.__init__ 缺少导出符号: {symbol}"


def test_safety_and_error_dtos_a06_contract() -> None:
    """A-06：校验 ConfirmRequiredDTO、ReadOnlyBlockedDTO 与 ToolErrorDTO 契约及负向拦截。"""
    from civ5_agent_console.schemas import (
        ConfirmRequiredDTO,
        ReadOnlyBlockedDTO,
        ToolErrorDTO,
    )

    confirm = ConfirmRequiredDTO(
        tool_name="purchase_city_asset",
        risk_category="CITY_PURCHASE",
        confirm_token="tok_deadbeef1234",
        expires_at_epoch=1760000060.0,
        ttl_sec=60.0,
        action_summary="花费 120 金币购买地块 (12, 16)",
        preview_details={"gold_before": 265, "gold_cost": 120},
    )
    assert confirm.requires_confirmation is True
    assert confirm.status == "CONFIRMATION_REQUIRED"
    assert ConfirmRequiredDTO.model_validate_json(confirm.model_dump_json()) == confirm

    blocked = ReadOnlyBlockedDTO(
        tool_name="end_turn",
        error_reason="Server is running in --read-only mode.",
    )
    assert blocked.executed is False
    assert blocked.blocked_by == "READ_ONLY_MODE"
    assert ReadOnlyBlockedDTO.model_validate_json(blocked.model_dump_json()) == blocked

    err = ToolErrorDTO(
        code="RPC_TIMEOUT",
        message="Timed out waiting for rpc_response_req_id=42",
        tool_name="get_city_detail",
        details={"req_id": 42},
    )
    assert err.ok is False
    assert ToolErrorDTO.model_validate_json(err.model_dump_json()) == err

    with pytest.raises(ValidationError):
        ConfirmRequiredDTO(
            tool_name="end_turn",
            risk_category="END_TURN",
            confirm_token="tok_bad_ttl",
            expires_at_epoch=1760000000.0,
            ttl_sec=0.0,
            action_summary="invalid ttl",
        )

    with pytest.raises(ValidationError):
        ConfirmRequiredDTO(
            tool_name="end_turn",
            risk_category="UNKNOWN_RISK",  # type: ignore[arg-type]
            confirm_token="tok_bad_risk",
            expires_at_epoch=1760000000.0,
            ttl_sec=30.0,
            action_summary="invalid risk",
        )


def test_baseline_03_turn_overview_and_unit_context_compatibility() -> None:
    """A-03：仅含《03》§2.1~§2.2 原始最小键集的 JSON 可直接通过 DTO 校验并补齐默认值。"""
    from civ5_agent_console.schemas import TurnOverviewDTO, UnitTacticalContextDTO

    minimal_overview = {
        "turn_number": 45,
        "player_civ": "中国",
        "yields": {"gold": 265, "gold_per_turn": 15},
        "our_units": [
            {
                "unit_id": 101,
                "name": "第1侦察队",
                "unit_type": "UNIT_SCOUT",
                "x": 14,
                "y": 18,
                "hp": 100,
                "moves_left": 2.0,
                "max_moves": 2.0,
                "combat_str": 5,
                "ranged_str": 0,
                "range": 0,
                "can_act": True,
            }
        ],
        "visible_enemies": [
            {
                "enemy_id": "63:501",
                "owner_name": "蛮族",
                "is_barbarian": True,
                "unit_type": "UNIT_BARBARIAN_ARCHER",
                "x": 14,
                "y": 17,
                "hp": 35,
                "combat_str": 4,
                "ranged_str": 7,
            }
        ],
        "our_cities": [
            {
                "city_id": 1,
                "name": "北京",
                "x": 11,
                "y": 15,
                "pop": 7,
                "hp": 100,
            }
        ],
    }

    overview = TurnOverviewDTO.model_validate(minimal_overview)
    assert overview.active_player_id == 0
    assert overview.end_turn_status is None
    assert overview.visible_enemy_cities == []
    assert overview.our_cities[0].max_hp == 200
    assert overview.our_cities[0].can_range_strike is False
    assert overview.our_cities[0].yields is None

    minimal_context = {
        "unit": minimal_overview["our_units"][0],
        "surrounding_tiles": [
            {
                "x": 15,
                "y": 18,
                "distance": 1,
                "visibility": "VISIBLE",
                "terrain": "TERRAIN_PLAINS",
            }
        ],
        "candidate_actions": [
            {
                "action_id": "ACT_01",
                "action_type": "SETUP_FOR_RANGED",
                "target_x": 14,
                "target_y": 18,
            },
            {
                "action_id": "ACT_02",
                "action_type": "AIR_STRIKE",
                "target_x": 16,
                "target_y": 18,
            },
        ],
    }

    ctx = UnitTacticalContextDTO.model_validate(minimal_context)
    assert ctx.surrounding_tiles[0].feature is None
    assert ctx.surrounding_tiles[0].is_hills is False
    assert ctx.candidate_actions[0].estimated_cost_moves == 0.0
    assert ctx.candidate_actions[1].note == ""


def test_exp05_snapshot_initial_overview_roundtrip() -> None:
    """A-03：EXP-05 真实伏击快照 `initial_overview` 与 `hidden_fog_enemies` 无损反序列化。"""
    from civ5_agent_console.schemas import EnemyUnitDTO, TurnOverviewDTO

    snap_path = PROJECT_ROOT / "tests" / "exp05" / "snapshots" / "turn45_ambush_snapshot.json"
    assert snap_path.is_file(), f"缺少 EXP-05 快照文件: {snap_path}"
    raw_snap = json.loads(snap_path.read_text(encoding="utf-8"))

    overview = TurnOverviewDTO.model_validate(raw_snap["initial_overview"])
    assert overview.turn_number == 45
    assert overview.player_civ == "中国"
    assert len(overview.our_units) == 3
    assert len(overview.visible_enemies) == 1
    assert len(overview.our_cities) == 1
    assert TurnOverviewDTO.model_validate_json(overview.model_dump_json()) == overview

    fog_enemies = [EnemyUnitDTO.model_validate(item) for item in raw_snap["hidden_fog_enemies"]]
    assert len(fog_enemies) == 3
    assert fog_enemies[0].owner_name == "匈奴"


def test_m1_readonly_f1_to_f10_contracts_and_roundtrip() -> None:
    """A-04：覆盖 M1 `CAB_Collector` 全部只读查询（F1~F10）与 MCP 聚合 DTO 往返。"""
    from civ5_agent_console.schemas import (
        CityDetailDTO,
        CityYieldsDTO,
        EconomyDTO,
        EmpireIntelDTO,
        EndTurnStatusDTO,
        PolicyOptionsDTO,
        ProgressionOptionsDTO,
        ResearchOptionsDTO,
        UnitPromotionsDTO,
        VisibilitySummaryDTO,
    )

    city_yields = CityYieldsDTO(food=6, food_net=2, production=8, gold=4, science=5, culture=3, faith=2)
    assert city_yields.turns_to_growth is None

    economy = EconomyDTO(
        gold=320,
        gold_per_turn=18,
        science_per_turn=45,
        culture_per_turn=14,
        faith_per_turn=6,
        faith_total=110,
        happiness=9,
        is_golden_age=True,
        strategic_resources={"RESOURCE_IRON": 4},
        luxury_resources={"RESOURCE_SILK": 2},
    )
    visibility = VisibilitySummaryDTO(
        visible_enemies=[],
        visible_enemy_cities=[
            {
                "city_id": "2:10",
                "owner_id": 2,
                "owner_name": "匈奴",
                "name": "阿提拉宫廷",
                "is_minor_civ": False,
                "is_at_war": True,
                "x": 20,
                "y": 22,
                "hp": 200,
                "pop": 6,
                "in_fog": True,
            }
        ],
    )
    intel = EmpireIntelDTO(scope="ALL", economy=economy, visibility=visibility)
    assert EmpireIntelDTO.model_validate_json(intel.model_dump_json()) == intel

    end_turn_status = EndTurnStatusDTO(
        is_turn_active=True,
        can_end_turn_now=False,
        blocking_type_id=6,
        blocking_type_name="ENDTURN_BLOCKING_PRODUCTION",
        blocking_city_id=8192,
        notification_summary="选择生产项目",
    )
    assert EndTurnStatusDTO.model_validate_json(end_turn_status.model_dump_json()) == end_turn_status

    city_detail = CityDetailDTO.model_validate(
        {
            "__is_object": True,
            "city": {
                "city_id": 8192,
                "name": "北京",
                "x": 11,
                "y": 15,
                "pop": 7,
                "hp": 200,
                "max_hp": 200,
                "combat_str": 18,
                "is_capital": True,
            },
            "yields": {
                "food": 14,
                "food_net": 4,
                "turns_to_growth": 5,
                "production": 12,
                "gold": 8,
                "science": 11,
                "culture": 4,
                "faith": 2,
            },
            "production_state": {
                "current_item": "粮仓",
                "order_queue_length": 1,
                "turns_left": 3,
            },
            "garrison_unit_id": 103,
            "built_buildings": [
                {"building_id": 1, "building_type": "BUILDING_MONUMENT", "name": "纪念碑", "count": 1}
            ],
            "ranged_attack_targets": [
                {
                    "x": 12,
                    "y": 15,
                    "distance": 1,
                    "enemy_id": "63:501",
                    "unit_type": "UNIT_BARBARIAN_ARCHER",
                    "hp": 35,
                    "owner_id": 63,
                    "owner_name": "蛮族",
                    "is_barbarian": True,
                }
            ],
            "purchasable_buildings": [
                {
                    "building_id": 2,
                    "building_type": "BUILDING_GRANARY",
                    "name": "粮仓",
                    "gold_cost": 340,
                    "faith_cost": 0,
                    "can_afford_gold_now": False,
                    "can_afford_faith_now": False,
                }
            ],
            "purchasable_units": [
                {
                    "unit_type_id": 10,
                    "unit_type": "UNIT_WARRIOR",
                    "name": "勇士",
                    "gold_cost": 200,
                    "faith_cost": 0,
                    "can_afford_gold_now": True,
                    "can_afford_faith_now": False,
                }
            ],
            "purchasable_plots": [
                {
                    "x": 12,
                    "y": 16,
                    "gold_cost": 55,
                    "can_afford_now": True,
                    "terrain": "TERRAIN_PLAINS",
                    "is_hills": True,
                }
            ],
        }
    )
    assert city_detail.city.combat_str == 18
    assert city_detail.purchasable_plots[0].resource_type is None
    assert CityDetailDTO.model_validate_json(city_detail.model_dump_json()) == city_detail

    research = ResearchOptionsDTO.model_validate(
        {
            "science_disabled": False,
            "science_per_turn": 45,
            "overflow_research": 3,
            "free_techs_available": 1,
            "is_free_tech_pending": True,
            "current_research": {
                "tech_id": 12,
                "tech_type": "TECH_BRONZE_WORKING",
                "name": "青铜器",
                "era": "ERA_ANCIENT",
                "cost": 55,
                "progress": 20,
                "turns_left": 2,
            },
            "available_techs": [
                {
                    "tech_id": 12,
                    "tech_type": "TECH_BRONZE_WORKING",
                    "name": "青铜器",
                    "era": "ERA_ANCIENT",
                    "cost": 55,
                    "progress": 20,
                    "turns_left": 2,
                    "is_current": True,
                    "grid_x": 2,
                    "grid_y": 3,
                }
            ],
            "researched_techs": ["TECH_AGRICULTURE", "TECH_MINING"],
        }
    )
    assert research.current_research is not None
    assert research.current_research.grid_x == 0
    assert ResearchOptionsDTO.model_validate_json(research.model_dump_json()) == research

    policy = PolicyOptionsDTO.model_validate(
        {
            "policies_disabled": False,
            "culture": 60,
            "culture_per_turn": 14,
            "next_policy_cost": 45,
            "free_policies": 0,
            "free_tenets": 1,
            "num_cities": 2,
            "can_adopt_now": True,
            "ideology_branch_id": 9,
            "ideology_branch_type": "POLICY_BRANCH_ORDER",
            "policy_branches": [
                {
                    "branch_id": 0,
                    "branch_type": "POLICY_BRANCH_TRADITION",
                    "name": "传统",
                    "unlocked": True,
                }
            ],
            "unlockable_branches": [
                {
                    "branch_id": 1,
                    "branch_type": "POLICY_BRANCH_LIBERTY",
                    "name": "自主",
                    "help": "加快扩张与新建城市发展",
                }
            ],
            "adoptable_policies": [
                {
                    "policy_id": 101,
                    "policy_type": "POLICY_HERO_OF_THE_PEOPLE",
                    "name": "人民英雄",
                    "branch_type": "POLICY_BRANCH_ORDER",
                    "is_tenet": True,
                    "level": 1,
                    "help": "+25% 伟人诞生速度",
                }
            ],
            "adopted_policies": ["POLICY_TRADITION"],
        }
    )
    assert policy.unlockable_branches[0].branch_type == "POLICY_BRANCH_LIBERTY"
    assert policy.adoptable_policies[0].is_tenet is True
    assert PolicyOptionsDTO.model_validate_json(policy.model_dump_json()) == policy

    promotions = UnitPromotionsDTO.model_validate(
        {
            "unit_id": 103,
            "unit_type": "UNIT_SPEARMAN",
            "name": "北河长矛营",
            "hp": 70,
            "max_hp": 100,
            "level": 2,
            "experience": 15,
            "experience_needed": 10,
            "is_promotion_ready": True,
            "can_promote": True,
            "earned_promotions": [
                {
                    "promotion_id": 1,
                    "promotion_type": "PROMOTION_SHOCK_1",
                    "name": "冲击 I",
                    "help": "开阔地形战斗力 +15%",
                }
            ],
            "available_promotions": [
                {
                    "promotion_id": 2,
                    "promotion_type": "PROMOTION_INSTA_HEAL",
                    "name": "立即治疗",
                    "help": "恢复 50 点生命值",
                    "is_insta_heal": True,
                }
            ],
        }
    )
    assert promotions.earned_promotions[0].promotion_type == "PROMOTION_SHOCK_1"
    assert promotions.available_promotions[0].is_insta_heal is True

    progression = ProgressionOptionsDTO(
        scope="ALL",
        research=research,
        policy=policy,
        unit_promotions=promotions,
    )
    assert ProgressionOptionsDTO.model_validate_json(progression.model_dump_json()) == progression


def test_dev05_omitted_nullable_keys_and_extra_ignore() -> None:
    """A-05：Lua `nil` 省略全部可空键可正常构造，未知键（含 `__is_object`）自动忽略。"""
    from civ5_agent_console.schemas import (
        CityDetailDTO,
        EndTurnStatusDTO,
        EnemyCityDTO,
        PolicyOptionsDTO,
        ResearchOptionsDTO,
        TileDTO,
    )

    tile = TileDTO.model_validate(
        {
            "__is_object": True,
            "unknown_lua_diag": 999,
            "x": 14,
            "y": 18,
            "distance": 1,
            "visibility": "REVEALED_FOG",
            "terrain": "TERRAIN_PLAINS",
        }
    )
    assert tile.feature is None
    assert tile.river_edges == []
    assert tile.improvement is None
    assert tile.route_type is None
    assert tile.friendly_unit_id is None
    assert tile.enemy_unit is None
    assert tile.city is None
    dumped = tile.model_dump()
    assert "__is_object" not in dumped
    assert "unknown_lua_diag" not in dumped

    status = EndTurnStatusDTO.model_validate(
        {"__is_object": True, "is_turn_active": False, "can_end_turn_now": False}
    )
    assert status.blocking_unit_id is None
    assert status.blocking_city_id is None
    assert status.notification_summary is None

    enemy_city = EnemyCityDTO.model_validate(
        {
            "city_id": "2:1",
            "owner_name": "匈奴",
            "name": "分城",
            "x": 19,
            "y": 20,
            "hp": 200,
        }
    )
    assert enemy_city.owner_id is None
    assert enemy_city.pop is None

    city_detail = CityDetailDTO.model_validate(
        {
            "city": {"city_id": 1, "name": "北京", "x": 11, "y": 15, "pop": 5, "hp": 200},
            "yields": {},
            "production_state": {},
        }
    )
    assert city_detail.garrison_unit_id is None
    assert city_detail.yields.turns_to_growth == -1

    research = ResearchOptionsDTO.model_validate({"__is_object": True})
    assert research.current_research is None

    policy = PolicyOptionsDTO.model_validate(
        {
            "policy_branches": [
                {"branch_id": 0, "branch_type": "POLICY_BRANCH_TRADITION", "name": "传统"}
            ]
        }
    )
    assert policy.ideology_branch_id is None
    assert policy.ideology_branch_type is None
    assert policy.policy_branches[0].era_prereq is None


def test_negative_validation_type_mismatch_and_numeric_bounds() -> None:
    """A-05 / D-03：拒绝 Lua `{}`/`[]` 类型错配、非法数值边界与非法枚举值。"""
    from civ5_agent_console.schemas import (
        BuiltBuildingDTO,
        CandidateActionDTO,
        CityRangedTargetDTO,
        EconomyDTO,
        EmpireIntelDTO,
        TileDTO,
        TurnOverviewDTO,
        UnitPromotionsDTO,
        UnitSummaryDTO,
    )

    # 1. `{}` vs `[]` 类型错配不得被 schemas/ 吞掉（留给 normalizer.py）
    with pytest.raises(ValidationError):
        EconomyDTO(strategic_resources=[])  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        TurnOverviewDTO(turn_number=1, player_civ="中国", our_units={})  # type: ignore[arg-type]

    # 2. 数值边界拦截
    with pytest.raises(ValidationError):
        UnitSummaryDTO(
            unit_id=1,
            name="勇士",
            unit_type="UNIT_WARRIOR",
            x=0,
            y=0,
            hp=-1,
            moves_left=1.0,
            max_moves=2.0,
        )

    with pytest.raises(ValidationError):
        UnitSummaryDTO(
            unit_id=1,
            name="勇士",
            unit_type="UNIT_WARRIOR",
            x=0,
            y=0,
            hp=100,
            max_hp=0,
            moves_left=1.0,
            max_moves=2.0,
        )

    with pytest.raises(ValidationError):
        UnitSummaryDTO(
            unit_id=1,
            name="勇士",
            unit_type="UNIT_WARRIOR",
            x=0,
            y=0,
            hp=100,
            moves_left=-0.1,
            max_moves=2.0,
        )

    with pytest.raises(ValidationError):
        TileDTO(x=0, y=0, distance=-1, visibility="VISIBLE", terrain="TERRAIN_GRASS")

    with pytest.raises(ValidationError):
        BuiltBuildingDTO(building_id=1, building_type="BUILDING_MONUMENT", name="纪念碑", count=0)

    with pytest.raises(ValidationError):
        CityRangedTargetDTO(
            x=1,
            y=1,
            distance=0,
            enemy_id="63:1",
            unit_type="UNIT_WARRIOR",
            hp=50,
            owner_id=63,
            owner_name="蛮族",
        )

    with pytest.raises(ValidationError):
        UnitPromotionsDTO(unit_id=1, unit_type="UNIT_WARRIOR", name="勇士", hp=100, level=0)

    # 3. 非法枚举值拦截
    with pytest.raises(ValidationError):
        UnitSummaryDTO(
            unit_id=1,
            name="勇士",
            unit_type="UNIT_WARRIOR",
            domain="SPACE",  # type: ignore[arg-type]
            x=0,
            y=0,
            hp=100,
            moves_left=1.0,
            max_moves=2.0,
        )

    with pytest.raises(ValidationError):
        TileDTO(
            x=0,
            y=0,
            distance=1,
            visibility="UNREVEALED",  # type: ignore[arg-type]
            terrain="TERRAIN_GRASS",
        )

    with pytest.raises(ValidationError):
        CandidateActionDTO(
            action_id="ACT_99",
            action_type="INVALID_ACTION",  # type: ignore[arg-type]
            target_x=1,
            target_y=1,
        )

    with pytest.raises(ValidationError):
        EmpireIntelDTO(scope="INVALID")  # type: ignore[arg-type]


# =============================================================================
# WP3：actions.py、bridge.py 与完整统一重导出契约单测
# =============================================================================


def test_schemas_wp3_full_public_exports_completeness() -> None:
    """校验 `civ5_agent_console.schemas` 已完整导出四大子模块全部公开符号。"""
    import civ5_agent_console.schemas as schemas_pkg
    from civ5_agent_console.schemas import actions, bridge, common, game_state

    expected = (
        set(common.__all__)
        | set(game_state.__all__)
        | set(actions.__all__)
        | set(bridge.__all__)
    )
    # 校验原 M2 四大子模块 66 个符号完整保留，同时允许 M2-V2 / M3+ 增量追加导出
    assert len(expected) >= 66
    assert expected.issubset(set(schemas_pkg.__all__))
    for symbol in expected:
        assert hasattr(schemas_pkg, symbol), f"schemas.__init__ 缺少导出符号: {symbol}"


def test_baseline_03_action_execution_result_compatibility() -> None:
    """A-03：仅含《03》§2.3 / EXP-05 原始最小键集的动作结算 JSON 可直接通过 DTO 校验。"""
    from civ5_agent_console.schemas import ActionExecutionResultDTO

    minimal_result = {
        "executed": True,
        "unit_died": False,
        "unit_after": {
            "unit_id": 101,
            "name": "第1侦察队",
            "unit_type": "UNIT_SCOUT",
            "x": 15,
            "y": 18,
            "hp": 100,
            "moves_left": 1.0,
            "max_moves": 2.0,
            "combat_str": 5,
            "ranged_str": 0,
            "range": 0,
            "can_act": True,
        },
        "delta_observation": {
            "newly_revealed_tiles_count": 3,
            "newly_spotted_enemies": [
                {
                    "enemy_id": "2:301",
                    "owner_name": "匈奴",
                    "is_barbarian": False,
                    "unit_type": "UNIT_HORSEMAN",
                    "x": 16,
                    "y": 18,
                    "hp": 100,
                    "combat_str": 12,
                    "ranged_str": 0,
                }
            ],
            "target_enemy_after": None,
        },
    }

    parsed = ActionExecutionResultDTO.model_validate(minimal_result)
    assert parsed.executed is True
    assert parsed.settle_wait_ms == 0
    assert parsed.timed_out is False
    assert parsed.war_declared is False
    assert parsed.delta_observation.newly_spotted_count == 0
    assert parsed.delta_observation.target_city_after is None
    assert ActionExecutionResultDTO.model_validate_json(parsed.model_dump_json()) == parsed


def test_all_8_async_settlement_and_end_turn_dtos_roundtrip() -> None:
    """A-04 / A-05：覆盖全部 8 类异步结算结果与 `end_turn`（含超时/宣战/攻城/别名）往返。"""
    from civ5_agent_console.schemas import (
        ActionExecutionResultDTO,
        AdoptPolicyResultDTO,
        CityAttackResultDTO,
        EndTurnResultDTO,
        PromoteUnitResultDTO,
        PurchaseItemResultDTO,
        PurchasePlotResultDTO,
        SetProductionResultDTO,
        SetResearchResultDTO,
    )

    # 1. UNIT_ACTION：含 __is_object、显式宣战、击杀敌军与占领敌城、timed_out=True
    unit_action = ActionExecutionResultDTO.model_validate(
        {
            "__is_object": True,
            "executed": True,
            "action_type": "MELEE_ATTACK",
            "target_x": 20,
            "target_y": 22,
            "settle_wait_ms": 1500,
            "timed_out": True,
            "unit_died": False,
            "unit_after": {
                "unit_id": 102,
                "name": "第1长矛营",
                "unit_type": "UNIT_SPEARMAN",
                "x": 20,
                "y": 22,
                "hp": 72,
                "moves_left": 0.0,
                "max_moves": 2.0,
                "can_act": False,
            },
            "war_declared": True,
            "war_declared_target_player_id": 2,
            "war_declared_target_team_id": 2,
            "delta_observation": {
                "__is_object": True,
                "newly_revealed_tiles_count": 2,
                "newly_spotted_enemies": [],
                "newly_spotted_count": 0,
                "target_enemy_after": {
                    "__is_object": True,
                    "enemy_id": "2:401",
                    "owner_id": 2,
                    "owner_name": "匈奴",
                    "is_barbarian": False,
                    "unit_type": "UNIT_WARRIOR",
                    "x": 20,
                    "y": 22,
                    "hp": 0,
                    "enemy_killed": True,
                },
                "target_city_after": {
                    "__is_object": True,
                    "city_id": "0:4096",
                    "owner_id": 0,
                    "name": "阿提拉宫廷",
                    "x": 20,
                    "y": 22,
                    "hp": 100,
                    "max_hp": 200,
                    "captured": True,
                    "destroyed": False,
                },
            },
        }
    )
    assert unit_action.timed_out is True
    assert unit_action.war_declared is True
    assert unit_action.war_declared_target_player_id == 2
    assert unit_action.delta_observation.target_enemy_after is not None
    assert unit_action.delta_observation.target_enemy_after.enemy_killed is True
    assert unit_action.delta_observation.target_city_after is not None
    assert unit_action.delta_observation.target_city_after.captured is True
    assert ActionExecutionResultDTO.model_validate_json(unit_action.model_dump_json()) == unit_action

    # 2. CITY_ATTACK
    city_attack = CityAttackResultDTO.model_validate(
        {
            "__is_object": True,
            "executed": True,
            "action_type": "CITY_RANGE_ATTACK",
            "city_id": 8192,
            "city_after": {
                "city_id": 8192,
                "name": "北京",
                "x": 11,
                "y": 15,
                "pop": 7,
                "hp": 200,
                "can_range_strike": False,
            },
            "target_x": 12,
            "target_y": 15,
            "settle_wait_ms": 420,
            "timed_out": False,
            "delta_observation": {
                "newly_revealed_tiles_count": 0,
                "newly_spotted_enemies": [],
                "newly_spotted_count": 0,
                "target_city_after": {
                    "city_id": "2:10",
                    "owner_id": 2,
                    "name": "已被夷平城",
                    "x": 12,
                    "y": 15,
                    "hp": 0,
                    "max_hp": 200,
                    "captured": False,
                    "destroyed": True,
                },
            },
        }
    )
    assert city_attack.city_after is not None
    assert city_attack.city_after.can_range_strike is False
    assert city_attack.delta_observation.target_city_after is not None
    assert city_attack.delta_observation.target_city_after.destroyed is True
    assert CityAttackResultDTO.model_validate_json(city_attack.model_dump_json()) == city_attack

    # 3. PURCHASE_ITEM（金币买建筑省略 faith/spawned_unit_id + 信仰买单位）
    buy_building = PurchaseItemResultDTO.model_validate(
        {
            "__is_object": True,
            "purchased": True,
            "city_id": 8192,
            "item_category": "BUILDING",
            "item_type": "BUILDING_GRANARY",
            "yield_type": "GOLD",
            "expected_cost": 340,
            "cost_paid": 340,
            "gold_before": 500,
            "gold_after": 160,
            "settle_wait_ms": 120,
            "timed_out": False,
        }
    )
    assert buy_building.faith_before is None
    assert buy_building.spawned_unit_id is None
    assert PurchaseItemResultDTO.model_validate_json(buy_building.model_dump_json()) == buy_building

    buy_unit_faith = PurchaseItemResultDTO.model_validate(
        {
            "purchased": True,
            "city_id": 8192,
            "item_category": "UNIT",
            "item_type": "UNIT_MISSIONARY",
            "yield_type": "FAITH",
            "expected_cost": 200,
            "cost_paid": 200,
            "faith_before": 260,
            "faith_after": 60,
            "spawned_unit_id": 205,
            "settle_wait_ms": 150,
        }
    )
    assert buy_unit_faith.spawned_unit_id == 205
    assert PurchaseItemResultDTO.model_validate_json(buy_unit_faith.model_dump_json()) == buy_unit_faith

    # 4. BUY_PLOT（同时验证 M1 实装 x/y 键与 target_x/target_y 别名及超时失败态）
    buy_plot_lua = PurchasePlotResultDTO.model_validate(
        {
            "__is_object": True,
            "purchased": True,
            "city_id": 8192,
            "x": 12,
            "y": 16,
            "expected_cost": 55,
            "cost_paid": 55,
            "gold_before": 265,
            "gold_after": 210,
            "new_owner_id": 0,
            "settle_wait_ms": 110,
            "timed_out": False,
        }
    )
    assert buy_plot_lua.x == 12
    assert buy_plot_lua.y == 16
    assert PurchasePlotResultDTO.model_validate_json(buy_plot_lua.model_dump_json()) == buy_plot_lua

    buy_plot_alias = PurchasePlotResultDTO.model_validate(
        {
            "purchased": False,
            "error_reason": "Plot ownership did not transfer to active player before settlement timeout",
            "city_id": 8192,
            "target_x": 13,
            "target_y": 16,
            "expected_cost": 80,
            "cost_paid": 0,
            "gold_before": 210,
            "gold_after": 210,
            "new_owner_id": -1,
            "settle_wait_ms": 1500,
            "timed_out": True,
        }
    )
    assert buy_plot_alias.x == 13
    assert buy_plot_alias.y == 16
    assert buy_plot_alias.timed_out is True

    # 5. SET_PRODUCTION
    set_prod = SetProductionResultDTO.model_validate(
        {
            "__is_object": True,
            "executed": True,
            "city_id": 8192,
            "order_category": "BUILDING",
            "item_type": "BUILDING_LIBRARY",
            "clear_queue": True,
            "current_production": "图书馆",
            "turns_left": 6,
            "order_queue_length": 1,
            "settle_wait_ms": 100,
        }
    )
    assert SetProductionResultDTO.model_validate_json(set_prod.model_dump_json()) == set_prod

    # 6. SET_RESEARCH（含免费科技）
    set_res = SetResearchResultDTO.model_validate(
        {
            "__is_object": True,
            "executed": True,
            "tech_id": 12,
            "tech_type": "TECH_BRONZE_WORKING",
            "is_free_tech": True,
            "current_research_id": None,
            "current_research_type": None,
            "free_techs_before": 1,
            "free_techs_after": 0,
            "turns_left": 0,
            "settle_wait_ms": 105,
        }
    )
    assert set_res.current_research_id is None
    assert SetResearchResultDTO.model_validate_json(set_res.model_dump_json()) == set_res

    # 7. ADOPT_POLICY
    adopt_pol = AdoptPolicyResultDTO.model_validate(
        {
            "__is_object": True,
            "adopted": True,
            "target_category": "BRANCH",
            "target_id": 0,
            "target_type": "POLICY_BRANCH_TRADITION",
            "culture_before": 30,
            "culture_after": 5,
            "free_policies_before": 0,
            "free_policies_after": 0,
            "next_policy_cost_after": 45,
            "settle_wait_ms": 100,
        }
    )
    assert AdoptPolicyResultDTO.model_validate_json(adopt_pol.model_dump_json()) == adopt_pol

    # 8. PROMOTE_UNIT
    promote = PromoteUnitResultDTO.model_validate(
        {
            "__is_object": True,
            "promoted": True,
            "unit_id": 103,
            "promotion_id": 2,
            "promotion_type": "PROMOTION_INSTA_HEAL",
            "is_insta_heal": True,
            "level_before": 2,
            "level_after": 3,
            "is_promotion_ready_after": False,
            "unit_after": {
                "unit_id": 103,
                "name": "北河长矛营",
                "unit_type": "UNIT_SPEARMAN",
                "x": 15,
                "y": 17,
                "hp": 100,
                "moves_left": 2.0,
                "max_moves": 2.0,
            },
            "settle_wait_ms": 115,
        }
    )
    assert promote.is_insta_heal is True
    assert PromoteUnitResultDTO.model_validate_json(promote.model_dump_json()) == promote

    # 9. end_turn（BLOCKED 与 WAITING_NEXT_TURN）
    end_blocked = EndTurnResultDTO.model_validate(
        {
            "__is_object": True,
            "turn_ended": False,
            "ended_turn_number": 45,
            "auto_skipped_unit_ids": [101],
            "status": "BLOCKED",
            "blocking_info": {
                "is_turn_active": True,
                "can_end_turn_now": False,
                "blocking_type_id": 6,
                "blocking_type_name": "ENDTURN_BLOCKING_PRODUCTION",
                "blocking_city_id": 8192,
            },
        }
    )
    assert end_blocked.blocking_info is not None
    assert EndTurnResultDTO.model_validate_json(end_blocked.model_dump_json()) == end_blocked

    end_ok = EndTurnResultDTO.model_validate(
        {
            "__is_object": True,
            "turn_ended": True,
            "ended_turn_number": 45,
            "auto_skipped_unit_ids": [101, 102],
            "status": "WAITING_NEXT_TURN",
        }
    )
    assert end_ok.blocking_info is None
    assert EndTurnResultDTO.model_validate_json(end_ok.model_dump_json()) == end_ok


def test_bridge_dtos_and_snapshot_v2_roundtrip() -> None:
    """A-04 / A-07：校验 7 字段心跳、模式切换、跨回合同步与 `SnapshotV2Document` JSON 无损往返。"""
    from civ5_agent_console.schemas import (
        BridgeStatusDTO,
        HeartbeatDTO,
        LoadSnapshotResultDTO,
        NextTurnSyncResultDTO,
        PingResultDTO,
        SnapshotV2Document,
        SwitchModeResultDTO,
    )

    hb = HeartbeatDTO.model_validate(
        {
            "__is_object": True,
            "turn": 45,
            "active_player": -1,
            "is_turn_active": False,
            "status": "AI_TURN_PROCESSING",
            "turn_seq": 12,
            "last_req_id": 88,
            "clock_ms": 123456,
        }
    )
    assert hb.active_player == -1
    assert HeartbeatDTO.model_validate_json(hb.model_dump_json()) == hb

    ping = PingResultDTO.model_validate(
        {
            "__is_object": True,
            "pong": "ok",
            "turn": 45,
            "active_player": 0,
            "is_turn_active": True,
            "status": "IDLE",
            "turn_seq": 12,
        }
    )
    assert PingResultDTO.model_validate_json(ping.model_dump_json()) == ping

    bridge_status = BridgeStatusDTO(
        runtime_mode="LIVE",
        read_only=True,
        connected=True,
        active_session_id="m2-deadbeef",
        turn_overview_auto_seq=12,
        db_path="C:/ModUserData/Civ5AgentBridge-1.db",
        heartbeat=hb,
        ping=ping,
    )
    assert BridgeStatusDTO.model_validate_json(bridge_status.model_dump_json()) == bridge_status

    snap_path = PROJECT_ROOT / "tests" / "exp05" / "snapshots" / "turn45_ambush_snapshot.json"
    raw_snap = json.loads(snap_path.read_text(encoding="utf-8"))

    load_res = LoadSnapshotResultDTO(
        snapshot_path=str(snap_path),
        overview=raw_snap["initial_overview"],
    )
    assert load_res.runtime_mode == "MOCK"
    assert LoadSnapshotResultDTO.model_validate_json(load_res.model_dump_json()) == load_res

    switch_res = SwitchModeResultDTO(
        db_path="C:/ModUserData/Civ5AgentBridge-1.db",
        ping=ping,
    )
    assert SwitchModeResultDTO.model_validate_json(switch_res.model_dump_json()) == switch_res

    next_turn = NextTurnSyncResultDTO(
        runtime_mode="LIVE",
        turn_seq=13,
        waited_ms=2450,
        overview=raw_snap["initial_overview"],
    )
    assert NextTurnSyncResultDTO.model_validate_json(next_turn.model_dump_json()) == next_turn

    # SnapshotV2Document：融合 EXP-05 真值与深度内政段，验证 prev_handoff 为 dict 与 None
    doc_with_handoff = SnapshotV2Document.model_validate(
        {
            "schema_version": "civ5_snapshot_v2",
            "scenario_id": "turn45_ambush_v2",
            "description": "EXP-05 伏击深度快照",
            "recorded_from_mode": "MOCK",
            "recorded_at": "2026-11-29T16:00:00+08:00",
            "sight_radius": 2,
            "prev_handoff": {"from_turn": 44, "long_term_strategy": "稳固防线"},
            "initial_overview": raw_snap["initial_overview"],
            "map_tiles": raw_snap["map_tiles"],
            "hidden_fog_enemies": raw_snap["hidden_fog_enemies"],
            "economy": {
                "gold": 265,
                "gold_per_turn": 15,
                "science_per_turn": 30,
                "culture_per_turn": 12,
                "faith_per_turn": 4,
                "faith_total": 40,
                "happiness": 7,
                "is_golden_age": False,
                "strategic_resources": {"RESOURCE_IRON": 2},
                "luxury_resources": {"RESOURCE_SILK": 1},
            },
            "city_details": {
                1: {
                    "city": {"city_id": 1, "name": "北京", "x": 11, "y": 15, "pop": 7, "hp": 200},
                    "yields": {"food": 12, "food_net": 3, "turns_to_growth": 6},
                    "production_state": {"current_item": "复合弓手", "order_queue_length": 1, "turns_left": 2},
                }
            },
            "research_options": {"science_per_turn": 30},
            "policy_options": {"culture": 50, "culture_per_turn": 12},
            "unit_promotions": {
                101: {
                    "unit_id": 101,
                    "unit_type": "UNIT_SCOUT",
                    "name": "第1侦察队",
                    "hp": 100,
                    "level": 1,
                    "experience": 5,
                    "experience_needed": 10,
                }
            },
            "end_turn_status": {"is_turn_active": True, "can_end_turn_now": False},
            "unit_contexts": {
                101: {
                    "unit": raw_snap["initial_overview"]["our_units"][0],
                    "surrounding_tiles": [],
                    "candidate_actions": [],
                }
            },
            "war_teams": [2, 63],
        }
    )
    assert doc_with_handoff.prev_handoff is not None
    assert 1 in doc_with_handoff.city_details
    roundtrip_doc = SnapshotV2Document.model_validate_json(doc_with_handoff.model_dump_json())
    assert roundtrip_doc == doc_with_handoff
    assert 1 in roundtrip_doc.city_details

    doc_no_handoff = SnapshotV2Document(initial_overview=raw_snap["initial_overview"])
    assert doc_no_handoff.prev_handoff is None
    assert doc_no_handoff.schema_version == "civ5_snapshot_v2"


def test_wp3_negative_validation_bounds_enums_and_container_types() -> None:
    """A-05 / D-03：拒绝 WP3 非法数值边界、非法枚举与 `{}`/`[]` 类型错配。"""
    from civ5_agent_console.schemas import (
        ActionExecutionResultDTO,
        DeltaObservationDTO,
        EndTurnResultDTO,
        LoadSnapshotResultDTO,
        NextTurnSyncResultDTO,
        PromoteUnitResultDTO,
        SnapshotV2Document,
    )

    # 1. 数值边界拦截
    with pytest.raises(ValidationError):
        ActionExecutionResultDTO(executed=True, settle_wait_ms=-1)

    with pytest.raises(ValidationError):
        EndTurnResultDTO(turn_ended=False, ended_turn_number=-1, status="BLOCKED")

    with pytest.raises(ValidationError):
        PromoteUnitResultDTO(promoted=True, unit_id=101, promotion_type="PROMOTION_SHOCK_1", level_after=0)

    with pytest.raises(ValidationError):
        NextTurnSyncResultDTO(
            runtime_mode="MOCK",
            waited_ms=-5,
            overview={"turn_number": 1, "player_civ": "中国"},  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        SnapshotV2Document(
            sight_radius=0,
            initial_overview={"turn_number": 1, "player_civ": "中国"},  # type: ignore[arg-type]
        )

    # 2. 非法枚举拦截
    with pytest.raises(ValidationError):
        EndTurnResultDTO(turn_ended=True, ended_turn_number=1, status="DONE")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        LoadSnapshotResultDTO(
            runtime_mode="LIVE",  # type: ignore[arg-type]
            snapshot_path="x.json",
            overview={"turn_number": 1, "player_civ": "中国"},  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        SnapshotV2Document(
            schema_version="civ5_snapshot_v1",  # type: ignore[arg-type]
            initial_overview={"turn_number": 1, "player_civ": "中国"},  # type: ignore[arg-type]
        )

    # 3. Lua `{}` vs `[]` 类型错配拦截
    with pytest.raises(ValidationError):
        DeltaObservationDTO(newly_spotted_enemies={})  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        EndTurnResultDTO(
            turn_ended=True,
            ended_turn_number=1,
            auto_skipped_unit_ids={},  # type: ignore[arg-type]
            status="WAITING_NEXT_TURN",
        )

    with pytest.raises(ValidationError):
        SnapshotV2Document(
            initial_overview={"turn_number": 1, "player_civ": "中国"},  # type: ignore[arg-type]
            city_details=[],  # type: ignore[arg-type]
        )

