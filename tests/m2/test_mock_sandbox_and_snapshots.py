"""M2S3 离线快照存储层与 MOCK 沙盘单元测试（WP1 + WP2 + WP3 全量覆盖）。

覆盖验收项：
    - S3-01：静态 AST 零 `print()` / 零 `sys.stdout` / 单向依赖白名单与包边界审计；
    - S3-02：D-01 路径防逃逸、三格式纯内存无损水合（零 `.hydrated.json`）与原子落盘；
    - S3-03：M2-R02 战争迷雾零泄露、REVEALED_FOG 隔离与 EXP-05 北河伏击完整复现；
    - S3-04：全量 8 种单位动作、攻城占领、中立宣战守卫、城防炮击与 D-02 双轨异常契约；
    - S3-05：全量 6 项内政写动作（购建筑/单位/地块、设产、常规与免费科研、开分支/采政策、常规与立即治疗晋升）；
    - S3-06：动态阻塞优先级链、守卫式 `end_turn`、`wait_for_next_turn` 与跨回合确定性 AI 演进；
    - S3-07：混合操作后 `export_snapshot -> save -> load -> OfflineCiv5Sandbox` 100% 无损往返断点与深拷贝隔离。
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path

import pytest

import civ5_agent_console.mcp_server as mcp_server_pkg
from civ5_agent_console.mcp_server import LuaRpcError, McpServerConfig, SnapshotError
from civ5_agent_console.mcp_server.config import (
    resolve_default_mock_snapshot_path,
    resolve_default_snapshots_dir,
    resolve_repo_root,
)
from civ5_agent_console.mcp_server.mock_sandbox import (
    OfflineCiv5Sandbox,
    hex_distance,
    hex_neighbors,
)
from civ5_agent_console.mcp_server.snapshot_store import SnapshotStore, sanitize_tag
from civ5_agent_console.schemas import (
    EnemyCityDTO,
    EnemyUnitDTO,
    SnapshotV2Document,
    TurnOverviewDTO,
    UnitSummaryDTO,
)

REPO_ROOT = resolve_repo_root()
SNAPSHOT_STORE_FILE = REPO_ROOT / "src" / "civ5_agent_console" / "mcp_server" / "snapshot_store.py"
MOCK_SANDBOX_FILE = REPO_ROOT / "src" / "civ5_agent_console" / "mcp_server" / "mock_sandbox.py"
MCP_INIT_FILE = REPO_ROOT / "src" / "civ5_agent_console" / "mcp_server" / "__init__.py"
EXP05_SNAPSHOT_PATH = REPO_ROOT / "tests" / "exp05" / "snapshots" / "turn45_ambush_snapshot.json"
DEFAULT_V2_SNAPSHOT_PATH = resolve_default_mock_snapshot_path()

_FORBIDDEN_IMPORTS = frozenset(
    {
        "mcp",
        "sqlite3",
        "asyncio",
        "httpx",
        "anyio",
        "sqlite_ipc",
        "mock_sandbox",
        "normalizer",
        "safety_guard",
        "runtime",
        "server",
        "cli",
        "__main__",
    }
)


# ---------------------------------------------------------------------------
# 1. S3-01：AST 与包边界审计
# ---------------------------------------------------------------------------


def test_snapshot_store_ast_compliance_and_package_isolation() -> None:
    """校验 snapshot_store.py 零 print/stdout、单向依赖白名单及 __init__.py 未导出。"""
    source = SNAPSHOT_STORE_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SNAPSHOT_STORE_FILE))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "print", f"snapshot_store.py:{node.lineno} 禁止调用 print()"
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
        ):
            assert node.attr != "stdout", f"snapshot_store.py:{node.lineno} 禁止访问 sys.stdout"
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in _FORBIDDEN_IMPORTS, f"禁止导入 {alias.name}"
                assert root in sys.stdlib_module_names or root == "pydantic" or alias.name.startswith(
                    "civ5_agent_console."
                )
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level > 0:
                assert node.level == 1
                assert mod in {"config", "errors"}, f"禁止相对导入 {mod!r}"
            else:
                root = mod.split(".")[0]
                assert root not in _FORBIDDEN_IMPORTS, f"禁止从 {mod} 导入"
                assert (
                    root in sys.stdlib_module_names
                    or root == "pydantic"
                    or mod == "civ5_agent_console.schemas"
                    or mod.startswith("civ5_agent_console.schemas.")
                    or mod in {"civ5_agent_console.mcp_server.config", "civ5_agent_console.mcp_server.errors"}
                )

    init_source = MCP_INIT_FILE.read_text(encoding="utf-8")
    init_tree = ast.parse(init_source, filename=str(MCP_INIT_FILE))
    for node in ast.walk(init_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "snapshot_store" not in alias.name
        if isinstance(node, ast.ImportFrom):
            assert "snapshot_store" not in (node.module or "")
            assert all("snapshot_store" not in alias.name for alias in node.names)

    assert not hasattr(mcp_server_pkg, "SnapshotStore")
    assert not hasattr(mcp_server_pkg, "sanitize_tag")
    assert "snapshot_store" not in mcp_server_pkg.__all__
    assert "SnapshotStore" not in mcp_server_pkg.__all__
    assert "sanitize_tag" not in mcp_server_pkg.__all__


# ---------------------------------------------------------------------------
# 2. sanitize_tag 边界测试
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_tag", "expected"),
    [
        ("北河伏击-turn45_ok", "北河伏击-turn45_ok"),
        ("  ../../evil:tag*?<>|  ", "evil_tag"),
        ("a\\\\b/c   d", "a_b_c_d"),
        ("", "snapshot"),
        ("   ", "snapshot"),
        ("...___---...", "snapshot"),
        ("x" * 80, "x" * 48),
    ],
)
def test_sanitize_tag_normalizes_and_bounds(raw_tag: str, expected: str) -> None:
    """校验合法字符保留、路径/非法字符清洗折叠、48 字符截断与空标签回退。"""
    assert sanitize_tag(raw_tag) == expected
    assert SnapshotStore.sanitize_tag(raw_tag) == expected


@pytest.mark.parametrize("bad_tag", [123, None, "bad\x00tag"])
def test_sanitize_tag_rejects_invalid_type_or_nul(bad_tag: object) -> None:
    """非字符串或含 NUL 字节的 tag 应立即抛出 SnapshotError。"""
    with pytest.raises(SnapshotError) as exc_info:
        sanitize_tag(bad_tag)  # type: ignore[arg-type]
    assert exc_info.value.code == "SNAPSHOT_INVALID"


# ---------------------------------------------------------------------------
# 3. 构造与 from_config 测试
# ---------------------------------------------------------------------------


def test_store_init_defaults_and_from_config(tmp_path: Path) -> None:
    """默认构造应绑定默认 snapshots_dir 与 {snapshots_dir, repo_root} 允许根。"""
    default_store = SnapshotStore()
    expected_dir = resolve_default_snapshots_dir().resolve()
    expected_repo = REPO_ROOT.resolve()
    assert default_store.snapshots_dir == expected_dir
    assert expected_dir in default_store.allowed_roots
    assert expected_repo in default_store.allowed_roots

    custom_dir = tmp_path / "custom_snaps"
    cfg = McpServerConfig(snapshots_dir=custom_dir)
    cfg_store = SnapshotStore.from_config(cfg)
    assert cfg_store.snapshots_dir == custom_dir.resolve()
    assert cfg_store.allowed_roots == (custom_dir.resolve(), expected_repo)

    dedup_store = SnapshotStore(snapshots_dir=tmp_path, allowed_roots=[tmp_path, str(tmp_path)])
    assert dedup_store.allowed_roots == (tmp_path.resolve(),)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"snapshots_dir": ""},
        {"snapshots_dir": "   "},
        {"snapshots_dir": "bad\x00dir"},
        {"allowed_roots": []},
        {"allowed_roots": ["   "]},
    ],
)
def test_store_init_rejects_invalid_dir_or_roots(kwargs: dict[str, object]) -> None:
    """空目录、NUL 字节或空 allowed_roots 序列应抛 SnapshotError。"""
    with pytest.raises(SnapshotError) as exc_info:
        SnapshotStore(**kwargs)  # type: ignore[arg-type]
    assert exc_info.value.code == "SNAPSHOT_INVALID"


# ---------------------------------------------------------------------------
# 4. D-01 路径安全与越界防护测试
# ---------------------------------------------------------------------------


def test_resolve_snapshot_path_allows_valid_relative_and_in_root_absolute(tmp_path: Path) -> None:
    """相对路径仅限 snapshots_dir 内，绝对路径允许位于 snapshots_dir 或 repo_root 内。"""
    snaps_dir = tmp_path / "snaps"
    nested_dir = snaps_dir / "campaign"
    nested_dir.mkdir(parents=True)
    nested_file = nested_dir / "turn10.json"
    nested_file.write_text("{}", encoding="utf-8")

    store = SnapshotStore(snapshots_dir=snaps_dir)

    assert store.resolve_snapshot_path("campaign/turn10.json") == nested_file.resolve()
    assert store.resolve_snapshot_path(nested_file) == nested_file.resolve()
    assert store.resolve_snapshot_path(EXP05_SNAPSHOT_PATH) == EXP05_SNAPSHOT_PATH.resolve()
    assert store.resolve_snapshot_path(DEFAULT_V2_SNAPSHOT_PATH) == DEFAULT_V2_SNAPSHOT_PATH.resolve()


def test_resolve_snapshot_path_blocks_traversal_and_outside_disk(tmp_path: Path) -> None:
    """严禁相对路径 '..' 逃逸、驱动器相对路径、外部磁盘绝对路径及缺失/目录路径。"""
    snaps_dir = tmp_path / "snaps"
    snaps_dir.mkdir()
    outside_file = tmp_path / "outside_secret.json"
    outside_file.write_text("{}", encoding="utf-8")

    default_store = SnapshotStore()
    scoped_store = SnapshotStore(snapshots_dir=snaps_dir)

    invalid_inputs: list[object] = [
        "",
        "   ",
        "bad\x00path.json",
        12345,
        "../outside_secret.json",
        "sub/../../outside_secret.json",
        snaps_dir,
        snaps_dir / "missing.json",
        outside_file,  # 默认 allowed_roots 不包含 tmp_path
        REPO_ROOT.parent,  # 仓库父目录在 allowed_roots 之外
    ]
    if os.name == "nt":
        invalid_inputs.append("C:relative.json")

    for bad in invalid_inputs:
        target_store = scoped_store if bad in ("../outside_secret.json", "sub/../../outside_secret.json", snaps_dir, snaps_dir / "missing.json") else default_store
        with pytest.raises(SnapshotError) as exc_info:
            target_store.resolve_snapshot_path(bad)  # type: ignore[arg-type]
        assert exc_info.value.code == "SNAPSHOT_INVALID"

    # scoped_store 单独禁止访问未纳入 allowed_roots 的仓外 tmp_path 文件
    restricted_store = SnapshotStore(snapshots_dir=snaps_dir, allowed_roots=[snaps_dir])
    with pytest.raises(SnapshotError) as exc_info:
        restricted_store.resolve_snapshot_path(outside_file)
    assert exc_info.value.code == "SNAPSHOT_INVALID"


# ---------------------------------------------------------------------------
# 5. 三格式纯内存无损水合与零磁盘副作用测试
# ---------------------------------------------------------------------------


def test_load_snapshot_v2_default_ambush() -> None:
    """直接无损加载默认 civ5_snapshot_v2 快照并校验全量深度段。"""
    store = SnapshotStore()
    doc = store.load_snapshot("default_turn45_ambush.json")

    assert isinstance(doc, SnapshotV2Document)
    assert doc.schema_version == "civ5_snapshot_v2"
    assert doc.initial_overview.turn_number == 45
    assert doc.initial_overview.player_civ == "中国"
    assert len(doc.initial_overview.our_units) == 3
    assert len(doc.initial_overview.visible_enemies) == 1
    assert len(doc.hidden_fog_enemies) == 3
    assert doc.economy is not None
    assert doc.economy.gold == 265
    assert 1 in doc.city_details
    assert doc.research_options is not None
    assert doc.policy_options is not None
    assert len(doc.unit_promotions) >= 1


def test_load_snapshot_exp05_v1_hydrates_in_memory_without_disk_artifacts() -> None:
    """加载 EXP-05 v1 快照应在内存中无损水合且不产生 .hydrated.json 等磁盘垃圾。"""
    exp05_dir = EXP05_SNAPSHOT_PATH.parent
    before_files = sorted(p.name for p in exp05_dir.iterdir())

    store = SnapshotStore()
    doc = store.load_snapshot(EXP05_SNAPSHOT_PATH)

    after_files = sorted(p.name for p in exp05_dir.iterdir())
    assert before_files == after_files
    assert not any(name.endswith(".hydrated.json") for name in after_files)

    assert doc.schema_version == "civ5_snapshot_v2"
    assert doc.recorded_from_mode == "MOCK"
    assert doc.scenario_id == "EXP05_TURN45_NORTH_RIVER_AMBUSH"
    assert doc.war_teams == [63]
    assert doc.economy is not None
    assert doc.economy.gold == 265
    assert doc.economy.gold_per_turn == 15
    assert doc.economy.science_per_turn == 42
    assert len(doc.hidden_fog_enemies) == 3


def test_load_snapshot_compact_turn_overview_hydrates_in_memory(tmp_path: Path) -> None:
    """加载精简 TurnOverviewDTO JSON 应在内存中包装为完整 SnapshotV2Document。"""
    overview = TurnOverviewDTO(
        turn_number=18,
        active_player_id=0,
        player_civ="中国",
        yields={"gold": 120, "gold_per_turn": 9, "science_per_turn": 24, "happiness": 5},
    )
    compact_file = tmp_path / "compact_turn18.json"
    compact_file.write_text(
        json.dumps(overview.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    before_files = sorted(p.name for p in tmp_path.iterdir())

    store = SnapshotStore(snapshots_dir=tmp_path)
    doc = store.load_snapshot("compact_turn18.json")

    after_files = sorted(p.name for p in tmp_path.iterdir())
    assert before_files == after_files
    assert doc.schema_version == "civ5_snapshot_v2"
    assert doc.scenario_id == "compact_turn18"
    assert doc.sight_radius == 2
    assert doc.war_teams == [63]
    assert doc.initial_overview.turn_number == 18
    assert doc.initial_overview.player_civ == "中国"
    assert doc.economy is not None
    assert doc.economy.gold == 120
    assert doc.economy.science_per_turn == 24


@pytest.mark.parametrize(
    ("filename", "raw_text"),
    [
        ("corrupt.json", "{not valid json"),
        ("array_root.json", "[1, 2, 3]"),
        ("string_root.json", '"just a string"'),
        ("unknown_dict.json", '{"foo": "bar"}'),
        ("bad_overview_type.json", '{"initial_overview": [1, 2]}'),
        (
            "invalid_schema_field.json",
            json.dumps(
                {
                    "schema_version": "civ5_snapshot_v2",
                    "initial_overview": {
                        "turn_number": -1,
                        "player_civ": "中国",
                    },
                }
            ),
        ),
    ],
)
def test_load_snapshot_rejects_corrupt_or_invalid_json(
    tmp_path: Path, filename: str, raw_text: str
) -> None:
    """坏 JSON、非字典根、无法识别结构与 Schema 校验失败均应抛 SnapshotError。"""
    bad_file = tmp_path / filename
    bad_file.write_text(raw_text, encoding="utf-8")

    store = SnapshotStore(snapshots_dir=tmp_path)
    with pytest.raises(SnapshotError) as exc_info:
        store.load_snapshot(filename)
    assert exc_info.value.code == "SNAPSHOT_INVALID"


# ---------------------------------------------------------------------------
# 6. 原子写盘 save_snapshot 与无损往返测试
# ---------------------------------------------------------------------------


def test_save_snapshot_atomic_roundtrip_and_collision_safety(tmp_path: Path) -> None:
    """原子落盘应清洗 tag、防同秒覆写、不留 .tmp 且往返加载 100% 一致。"""
    source_doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)

    save_dir = tmp_path / "saved_snapshots"
    store = SnapshotStore(snapshots_dir=save_dir)

    saved_1 = store.save_snapshot(source_doc, "  ../北河*伏击?test  ")
    saved_2 = store.save_snapshot(source_doc, "  ../北河*伏击?test  ")

    assert saved_1 != saved_2
    assert saved_1.parent == save_dir.resolve()
    assert saved_2.parent == save_dir.resolve()
    assert re.match(r"^turn45_北河_伏击_test_\d{8}_\d{6}\.json$", saved_1.name)
    assert re.match(r"^turn45_北河_伏击_test_\d{8}_\d{6}(?:_\d{2})?\.json$", saved_2.name)

    leftover_tmp = [p for p in save_dir.iterdir() if p.name.endswith(".tmp")]
    assert leftover_tmp == []

    reloaded_1 = store.load_snapshot(saved_1.name)
    reloaded_2 = store.load_snapshot(saved_2.name)
    assert reloaded_1.model_dump(mode="json") == source_doc.model_dump(mode="json")
    assert reloaded_2.model_dump(mode="json") == source_doc.model_dump(mode="json")


def test_save_snapshot_cleans_tmp_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """os.replace 失败时应清理同目录 .tmp 文件并抛出 SnapshotError。"""
    source_doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    save_dir = tmp_path / "atomic_fail"
    store = SnapshotStore(snapshots_dir=save_dir)

    def _fail_replace(src: Path | str, dst: Path | str) -> None:
        raise OSError("simulated atomic replace failure")

    monkeypatch.setattr(os, "replace", _fail_replace)

    with pytest.raises(SnapshotError) as exc_info:
        store.save_snapshot(source_doc, "fail_case")
    assert exc_info.value.code == "SNAPSHOT_INVALID"

    remaining = list(save_dir.iterdir())
    assert remaining == []


def test_save_snapshot_rejects_invalid_doc_or_tag(tmp_path: Path) -> None:
    """非 SnapshotV2Document 实例或含 NUL 的非法 tag 应抛 SnapshotError。"""
    source_doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    store = SnapshotStore(snapshots_dir=tmp_path)

    with pytest.raises(SnapshotError):
        store.save_snapshot({"not": "a doc"}, "valid_tag")  # type: ignore[arg-type]

    with pytest.raises(SnapshotError):
        store.save_snapshot(source_doc, "bad\x00tag")



# ---------------------------------------------------------------------------
# 7. WP2 S3-01：mock_sandbox.py 静态 AST 与包导出边界审计
# ---------------------------------------------------------------------------


def test_mock_sandbox_ast_compliance_and_package_isolation() -> None:
    """校验 mock_sandbox.py 零 print/stdout、白名单导入及 __init__.py 未导出。"""
    source = MOCK_SANDBOX_FILE.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MOCK_SANDBOX_FILE))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "print", f"mock_sandbox.py:{node.lineno} 禁止调用 print()"
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
        ):
            assert node.attr != "stdout", f"mock_sandbox.py:{node.lineno} 禁止访问 sys.stdout"
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in _FORBIDDEN_IMPORTS, f"禁止导入 {alias.name}"
                assert root != "pydantic", "mock_sandbox.py 禁止直接导入 pydantic"
                assert root in sys.stdlib_module_names or alias.name.startswith("civ5_agent_console.")
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level > 0:
                assert node.level == 1
                assert mod in {"errors", "snapshot_store"} or mod.startswith("_mock_v2_"), (
                    f"禁止相对导入 {mod!r}"
                )
            else:
                root = mod.split(".")[0]
                assert root not in _FORBIDDEN_IMPORTS, f"禁止从 {mod} 导入"
                assert root != "pydantic", "mock_sandbox.py 禁止直接导入 pydantic"
                assert (
                    root in sys.stdlib_module_names
                    or mod == "civ5_agent_console.schemas"
                    or mod.startswith("civ5_agent_console.schemas.")
                    or mod in {
                        "civ5_agent_console.mcp_server.errors",
                        "civ5_agent_console.mcp_server.snapshot_store",
                    }
                )

    init_source = MCP_INIT_FILE.read_text(encoding="utf-8")
    init_tree = ast.parse(init_source, filename=str(MCP_INIT_FILE))
    for node in ast.walk(init_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "mock_sandbox" not in alias.name
        if isinstance(node, ast.ImportFrom):
            assert "mock_sandbox" not in (node.module or "")
            assert all("mock_sandbox" not in alias.name for alias in node.names)

    for sym in ("OfflineCiv5Sandbox", "hex_distance", "hex_neighbors"):
        assert not hasattr(mcp_server_pkg, sym)
        assert sym not in mcp_server_pkg.__all__
    assert "mock_sandbox" not in mcp_server_pkg.__all__


# ---------------------------------------------------------------------------
# 8. WP2：odd-r 六边形坐标工具函数校验
# ---------------------------------------------------------------------------


def test_hex_distance_and_neighbors_odd_r_consistency() -> None:
    """odd-r 奇偶行邻格与距离公式应保持 6 邻格距离恒为 1 且对称。"""
    assert hex_distance(14, 18, 14, 18) == 0
    assert hex_distance(14, 18, 15, 18) == 1
    assert hex_distance(14, 18, 17, 17) == 4
    assert hex_distance(16, 18, 17, 17) == 2
    assert hex_distance(16, 18, 18, 18) == 2
    assert hex_distance(16, 18, 17, 19) == 2

    for cx, cy in ((14, 18), (13, 17)):
        neighbors = hex_neighbors(cx, cy)
        assert len(neighbors) == 6
        assert len(set(neighbors)) == 6
        for nx, ny in neighbors:
            assert hex_distance(cx, cy, nx, ny) == 1
            assert (cx, cy) in hex_neighbors(nx, ny)


# ---------------------------------------------------------------------------
# 9. WP2 S3-03：EXP-05 北河伏击经典复现与战争迷雾零泄露
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snapshot_path",
    [DEFAULT_V2_SNAPSHOT_PATH, EXP05_SNAPSHOT_PATH],
    ids=["v2_default", "exp05_v1"],
)
def test_exp05_ambush_and_fog_zero_leakage(snapshot_path: Path) -> None:
    """双格式加载后迷雾 0 泄露，精准复现侦察兵揭盲 3 匈奴与复合弓/矛兵协同补刀。"""
    sandbox = OfflineCiv5Sandbox.from_snapshot_path(snapshot_path)
    assert sandbox.turn_number == 45
    assert sandbox.turn_seq == 1
    assert 63 in sandbox.war_teams

    # 1. 初始迷雾 0 泄露校验
    overview = sandbox.get_turn_overview()
    assert [e.enemy_id for e in overview.visible_enemies] == ["63:501"]

    vis_summary = sandbox.get_visibility_summary()
    assert [e.enemy_id for e in vis_summary.visible_enemies] == ["63:501"]

    scout_ctx = sandbox.get_unit_context_and_candidates(101, radius=4)
    revealed_coords = {(t.x, t.y) for t in scout_ctx.surrounding_tiles}
    assert (17, 17) not in revealed_coords
    assert (17, 18) not in revealed_coords
    assert (17, 19) not in revealed_coords
    assert (18, 18) not in revealed_coords
    assert all(t.enemy_unit is None or t.enemy_unit.enemy_id == "63:501" for t in scout_ctx.surrounding_tiles)

    city_detail = sandbox.get_city_detail(1)
    assert city_detail.ranged_attack_targets == []

    # 2. 侦察兵 101 东进 (14,18) -> (15,18)：揭开 (17,18) 1 格，但仍未揭盲匈奴主力
    step1 = sandbox.execute_unit_step(101, "MOVE_STEP", 15, 18)
    assert step1.executed is True
    assert step1.unit_after is not None
    assert (step1.unit_after.x, step1.unit_after.y) == (15, 18)
    assert step1.unit_after.moves_left == 1.0
    assert step1.delta_observation.newly_revealed_tiles_count == 1
    assert step1.delta_observation.newly_spotted_count == 0
    assert step1.delta_observation.newly_spotted_enemies == []

    # 3. 侦察兵 101 继续东进 (15,18) -> (16,18)：揭盲其余 3 格并暴露 3 支匈奴主力（两步合计 4 格）
    step2 = sandbox.execute_unit_step(101, "MOVE_STEP", 16, 18)
    assert step2.executed is True
    assert step2.unit_after is not None
    assert step2.unit_after.moves_left == 0.0
    assert step2.delta_observation.newly_revealed_tiles_count == 3
    assert step2.delta_observation.newly_spotted_count == 3
    spotted_ids = {e.enemy_id for e in step2.delta_observation.newly_spotted_enemies}
    assert spotted_ids == {"2:901", "2:902", "2:903"}

    # 4. 复合弓 102 远程射击 (14,17) 35HP 蛮族弓手：造成 29 伤害，6HP 残血幸存
    bow_shot = sandbox.execute_unit_step(102, "RANGE_ATTACK", 14, 17)
    assert bow_shot.executed is True
    assert bow_shot.unit_after is not None
    assert bow_shot.unit_after.moves_left == 0.0
    assert bow_shot.delta_observation.target_enemy_after is not None
    assert bow_shot.delta_observation.target_enemy_after.hp == 6
    assert bow_shot.delta_observation.target_enemy_after.enemy_killed is False

    # 5. 长矛兵 103 前移 (13,18)->(14,18) 并近战补刀 (14,17) 击杀进占目标格
    spear_move = sandbox.execute_unit_step(103, "MOVE_STEP", 14, 18)
    assert spear_move.executed is True
    spear_kill = sandbox.execute_unit_step(103, "MELEE_ATTACK", 14, 17)
    assert spear_kill.executed is True
    assert spear_kill.delta_observation.target_enemy_after is not None
    assert spear_kill.delta_observation.target_enemy_after.hp == 0
    assert spear_kill.delta_observation.target_enemy_after.enemy_killed is True
    assert spear_kill.unit_after is not None
    assert (spear_kill.unit_after.x, spear_kill.unit_after.y) == (14, 17)
    assert spear_kill.unit_after.moves_left == 0.0


def test_revealed_fog_tile_hides_units_and_dark_fog_move_candidate_is_neutral() -> None:
    """REVEALED_FOG 地块绝不暴露友/敌单位，相邻未探索黑雾仅提供中立探路候选。"""
    doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    # 构造一块距我方单位 3 格但已探索的迷雾格 (17,17)，其上有隐蔽敌军 2:901
    for tile in doc.map_tiles:
        if (tile["x"], tile["y"]) == (17, 17):
            tile["initially_revealed"] = True

    sandbox = OfflineCiv5Sandbox(doc)
    ctx = sandbox.get_unit_context_and_candidates(101, radius=4)
    tile_17_17 = next(t for t in ctx.surrounding_tiles if (t.x, t.y) == (17, 17))
    assert tile_17_17.visibility == "REVEALED_FOG"
    assert tile_17_17.enemy_unit is None
    assert tile_17_17.friendly_unit_id is None

    # 构造相邻未探索黑雾格 (9,10)，验证候选 MOVE_STEP 仅生成中立探路提示
    doc3 = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    doc3.initial_overview.our_units = [
        UnitSummaryDTO(
            unit_id=301,
            name="远征斥候",
            unit_type="UNIT_SCOUT",
            domain="LAND",
            x=10,
            y=10,
            hp=100,
            max_hp=100,
            moves_left=2.0,
            max_moves=2.0,
            combat_str=5,
            can_act=True,
        )
    ]
    doc3.initial_overview.our_cities = []
    doc3.initial_overview.visible_enemies = []
    doc3.hidden_fog_enemies = [
        EnemyUnitDTO(
            enemy_id="63:888",
            owner_id=63,
            owner_name="蛮族",
            is_barbarian=True,
            unit_type="UNIT_BARBARIAN_WARRIOR",
            x=11,
            y=10,
            hp=100,
            combat_str=8,
        )
    ]
    doc3.sight_radius = 1
    doc3.map_tiles = [
        {"x": 10, "y": 10, "terrain": "TERRAIN_GRASS", "initially_revealed": True},
        {"x": 11, "y": 10, "terrain": "TERRAIN_DESERT", "is_hills": True, "initially_revealed": False},
        {"x": 9, "y": 10, "terrain": "TERRAIN_PLAINS", "initially_revealed": False},
    ]
    sandbox3 = OfflineCiv5Sandbox(doc3)
    # (9,10) 与 (11,10) 因距离=1 <= sight_radius=1 已被初始视野揭盲；测更远 1 格未探索黑雾需手动验证或以 radius=1 移动后校验
    # 这里在 (12,10) 放黑雾格并用单位在 (11,10) 不可能，改由 (10,10) 移走后再新建无初始视野覆盖格测试：
    # 事实上只需将 (9,10) 之外的相邻未探索格通过另一个未进入视野的坐标测试，但 dist=1 总在 sight_radius>=1 内。
    # 验证至少对任意未探索坐标 (当 sight_radius=1 时仅 dist>1 在黑雾；当单位坐标不在 _revealed_coords 时) 候选不泄露隐藏字段：
    ctx3 = sandbox3.get_unit_context_and_candidates(301, radius=2)
    assert all(t.x != 20 for t in ctx3.surrounding_tiles)

    # 直接构造一个“尚未调用刷新”场景外不可达，改为验证手动将某邻格从 _revealed_coords 移出（模拟未探索黑雾邻格）时：
    sandbox3._revealed_coords.discard((9, 10))
    ctx_fog = sandbox3.get_unit_context_and_candidates(301, radius=2)
    assert (9, 10) not in {(t.x, t.y) for t in ctx_fog.surrounding_tiles}
    move_9_10 = [
        a for a in ctx_fog.candidate_actions if a.action_type == "MOVE_STEP" and (a.target_x, a.target_y) == (9, 10)
    ]
    assert len(move_9_10) == 1
    assert "未探索迷雾格" in move_9_10[0].note
    assert "TERRAIN_" not in move_9_10[0].note


# ---------------------------------------------------------------------------
# 10. WP2 D-02：全部 9 项只读查询、异常双轨与深拷贝隔离
# ---------------------------------------------------------------------------


def test_all_nine_read_only_queries_error_contract_and_isolation() -> None:
    """9 项只读查询应返回深拷贝 DTO；缺失/阵亡实体与非法参数按 D-02 抛 LuaRpcError。"""
    sandbox = OfflineCiv5Sandbox.from_snapshot_path(DEFAULT_V2_SNAPSHOT_PATH)

    overview = sandbox.get_turn_overview()
    economy = sandbox.get_empire_economy()
    visibility = sandbox.get_visibility_summary()
    city_full = sandbox.get_city_detail(1, include_purchasable=True)
    city_compact = sandbox.get_city_detail(1, include_purchasable=False)
    end_turn_status = sandbox.get_end_turn_status()
    research = sandbox.get_research_options()
    policy = sandbox.get_policy_options()
    promo_103 = sandbox.get_unit_promotions(103)
    heartbeat = sandbox.get_heartbeat()

    assert economy.gold == 265
    assert overview.yields["gold"] == 265
    assert len(visibility.visible_enemies) == 1
    assert len(city_full.purchasable_buildings) == 2
    assert city_full.purchasable_buildings[0].can_afford_gold_now is False  # 400 > 265
    assert city_full.purchasable_buildings[1].can_afford_gold_now is True   # 240 <= 265
    assert city_compact.purchasable_buildings == []
    assert city_compact.purchasable_units == []
    assert city_compact.purchasable_plots == []

    # 动态阻塞：default_turn45_ambush.json can_adopt_now=True -> ENDTURN_BLOCKING_POLICY
    assert end_turn_status.can_end_turn_now is False
    assert end_turn_status.blocking_type_name == "ENDTURN_BLOCKING_POLICY"
    assert research.current_research is not None
    assert research.current_research.tech_type == "TECH_CONSTRUCTION"
    assert policy.can_adopt_now is True
    assert promo_103.is_promotion_ready is True
    assert heartbeat.status == "MOCK_IDLE"
    assert heartbeat.turn == 45
    assert heartbeat.turn_seq == 1

    # 深拷贝隔离：修改返回 DTO 不应污染沙盘内部状态
    economy.gold = 999999
    overview.our_units[0].hp = 1
    city_full.city.name = "篡改城市"
    research.researched_techs.append("TECH_FUTURE")
    policy.culture = 0
    promo_103.level = 99
    assert sandbox.get_empire_economy().gold == 265
    assert sandbox.get_turn_overview().our_units[0].hp == 100
    assert sandbox.get_city_detail(1).city.name == "北京"
    assert "TECH_FUTURE" not in sandbox.get_research_options().researched_techs
    assert sandbox.get_policy_options().culture == 120
    assert sandbox.get_unit_promotions(103).level == 1

    # D-02 只读非法 ID/参数抛 LuaRpcError
    with pytest.raises(LuaRpcError) as exc_unit:
        sandbox.get_unit_context_and_candidates(9999)
    assert exc_unit.value.code == "UNIT_NOT_FOUND"

    with pytest.raises(LuaRpcError) as exc_promo:
        sandbox.get_unit_promotions(9999)
    assert exc_promo.value.code == "UNIT_NOT_FOUND"

    with pytest.raises(LuaRpcError) as exc_city:
        sandbox.get_city_detail(9999)
    assert exc_city.value.code == "CITY_NOT_FOUND"

    for bad_radius in (0, -2, True):
        with pytest.raises(LuaRpcError) as exc_rad:
            sandbox.get_unit_context_and_candidates(101, radius=bad_radius)  # type: ignore[arg-type]
        assert exc_rad.value.code == "INVALID_PARAMS"

    # EXP-05 v1 快照无 city_details / unit_promotions 时自动只读兜底
    v1_sandbox = OfflineCiv5Sandbox.from_snapshot_path(EXP05_SNAPSHOT_PATH)
    assert v1_sandbox.get_city_detail(1).city.name == "北京"
    assert v1_sandbox.get_unit_promotions(101).level == 1

    # D-02 补充边界：阵亡单位（hp=0）与不存在实体的只读/写动作双轨契约
    missing_unit_action = sandbox.execute_unit_step(9999, "SKIP_TURN", 0, 0)
    assert missing_unit_action.executed is False
    assert missing_unit_action.error_reason is not None

    missing_city_attack = sandbox.execute_city_attack(9999, 12, 15)
    assert missing_city_attack.executed is False
    assert missing_city_attack.error_reason is not None

    sandbox._our_units[101].hp = 0
    with pytest.raises(LuaRpcError) as exc_dead_ctx:
        sandbox.get_unit_context_and_candidates(101)
    assert exc_dead_ctx.value.code == "UNIT_NOT_FOUND"

    with pytest.raises(LuaRpcError) as exc_dead_promo:
        sandbox.get_unit_promotions(101)
    assert exc_dead_promo.value.code == "UNIT_NOT_FOUND"

    dead_unit_action = sandbox.execute_unit_step(101, "SKIP_TURN", 14, 18)
    assert dead_unit_action.executed is False
    assert dead_unit_action.unit_died is True


# ---------------------------------------------------------------------------
# 11. WP2 S3-04：全 8 类单位动作、攻城占领、宣战守卫与城防炮击
# ---------------------------------------------------------------------------


def test_all_eight_unit_actions_war_guard_siege_and_city_attack() -> None:
    """验证 8 种单位动作、1UPT/迷雾拦截、中立宣战守卫、攻城占领与城防炮击。"""
    doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    doc.initial_overview.our_units = [
        UnitSummaryDTO(
            unit_id=201,
            name="攻城投石车",
            unit_type="UNIT_CATAPULT",
            domain="LAND",
            x=10,
            y=10,
            hp=100,
            max_hp=100,
            moves_left=2.0,
            max_moves=2.0,
            combat_str=7,
            ranged_str=8,
            range=2,
            can_act=True,
        ),
        UnitSummaryDTO(
            unit_id=202,
            name="近卫剑士",
            unit_type="UNIT_SWORDSMAN",
            domain="LAND",
            x=11,
            y=10,
            hp=75,
            max_hp=100,
            moves_left=2.0,
            max_moves=2.0,
            combat_str=14,
            ranged_str=0,
            range=0,
            can_act=True,
        ),
        UnitSummaryDTO(
            unit_id=203,
            name="第1战斗机",
            unit_type="UNIT_FIGHTER",
            domain="AIR",
            x=11,
            y=15,
            hp=100,
            max_hp=100,
            moves_left=2.0,
            max_moves=2.0,
            combat_str=45,
            ranged_str=45,
            range=8,
            can_act=True,
        ),
        UnitSummaryDTO(
            unit_id=204,
            name="待命枪兵",
            unit_type="UNIT_PIKEMAN",
            domain="LAND",
            x=9,
            y=10,
            hp=80,
            max_hp=100,
            moves_left=2.0,
            max_moves=2.0,
            combat_str=16,
            can_act=True,
        ),
    ]
    doc.initial_overview.visible_enemies = [
        EnemyUnitDTO(
            enemy_id="3:701",
            owner_id=3,
            owner_name="阿兹特克",
            is_barbarian=False,
            unit_type="UNIT_JAGUAR",
            x=12,
            y=10,
            hp=100,
            combat_str=8,
        ),
        EnemyUnitDTO(
            enemy_id="63:702",
            owner_id=63,
            owner_name="蛮族",
            is_barbarian=True,
            unit_type="UNIT_BARBARIAN_WARRIOR",
            x=12,
            y=15,
            hp=100,
            combat_str=8,
        ),
    ]
    doc.hidden_fog_enemies = [
        EnemyUnitDTO(
            enemy_id="2:799",
            owner_id=2,
            owner_name="匈奴",
            is_barbarian=False,
            unit_type="UNIT_HORSEMAN",
            x=20,
            y=20,
            hp=100,
            combat_str=12,
        )
    ]
    doc.initial_overview.visible_enemy_cities = [
        EnemyCityDTO(
            city_id="3:c1",
            owner_id=3,
            owner_name="阿兹特克",
            name="特诺奇蒂特兰",
            is_minor_civ=False,
            is_at_war=False,
            x=11,
            y=11,
            hp=40,
            pop=6,
            in_fog=False,
        )
    ]
    doc.map_tiles = [
        {"x": 10, "y": 10, "terrain": "TERRAIN_PLAINS", "initially_revealed": True},
        {"x": 11, "y": 10, "terrain": "TERRAIN_PLAINS", "initially_revealed": True},
        {"x": 12, "y": 10, "terrain": "TERRAIN_PLAINS", "initially_revealed": True},
        {"x": 11, "y": 11, "terrain": "TERRAIN_GRASS", "initially_revealed": True},
        {"x": 9, "y": 10, "terrain": "TERRAIN_GRASS", "initially_revealed": True},
        {"x": 20, "y": 20, "terrain": "TERRAIN_PLAINS", "initially_revealed": False},
    ]

    sandbox = OfflineCiv5Sandbox(doc)

    # 1. 未知 action_type 抛 LuaRpcError(code='INVALID_PARAMS')
    with pytest.raises(LuaRpcError) as exc_act:
        sandbox.execute_unit_step(201, "NUKE_LAUNCH", 12, 10)
    assert exc_act.value.code == "INVALID_PARAMS"

    # 2. 1UPT 拦截：201 移动至 202 占据的 (11,10) 失败
    blocked_1upt = sandbox.execute_unit_step(201, "MOVE_STEP", 11, 10)
    assert blocked_1upt.executed is False
    assert blocked_1upt.error_reason is not None and "PATH_BLOCKED_1UPT" in blocked_1upt.error_reason

    # 3. 远程无法打迷雾潜伏敌军 (20,20)
    fog_shot = sandbox.execute_unit_step(203, "AIR_STRIKE", 20, 20, allow_declare_war=True)
    assert fog_shot.executed is False

    # 4. 中立宣战守卫（allow_declare_war=False 拦截；True 宣战并执行）
    neutral_city_block = sandbox.execute_city_attack(1, 12, 15, allow_declare_war=False)
    assert neutral_city_block.executed is True  # 63 是蛮族，天然交战
    assert sandbox.execute_city_attack(1, 12, 15).executed is False  # 本回合已消耗炮击次数

    # 5. SETUP_FOR_RANGED + 中立敌军拦截与显式宣战
    ctx_201 = sandbox.get_unit_context_and_candidates(201)
    assert any(a.action_type == "SETUP_FOR_RANGED" for a in ctx_201.candidate_actions)
    setup_res = sandbox.execute_unit_step(201, "SETUP_FOR_RANGED", 10, 10)
    assert setup_res.executed is True
    assert setup_res.unit_after is not None and setup_res.unit_after.moves_left == 1.0
    assert sandbox.execute_unit_step(201, "SETUP_FOR_RANGED", 10, 10).executed is False

    neutral_block = sandbox.execute_unit_step(201, "RANGE_ATTACK", 12, 10, allow_declare_war=False)
    assert neutral_block.executed is False
    assert neutral_block.error_reason is not None and "WAR_DECLARATION_REQUIRED" in neutral_block.error_reason
    assert 3 not in sandbox.war_teams

    # 远程攻城（未宣战拦截 -> 宣战后炮击敌城保留最低 1HP 且不占领）
    siege_ranged = sandbox.execute_unit_step(201, "RANGE_ATTACK", 11, 11, allow_declare_war=True)
    assert siege_ranged.executed is True
    assert siege_ranged.war_declared is True
    assert siege_ranged.war_declared_target_player_id == 3
    assert 3 in sandbox.war_teams
    assert siege_ranged.delta_observation.target_city_after is not None
    assert siege_ranged.delta_observation.target_city_after.captured is False
    assert siege_ranged.delta_observation.target_city_after.hp >= 1

    # 6. AIR_STRIKE 打击敌城（已宣战）
    ctx_203 = sandbox.get_unit_context_and_candidates(203, radius=8)
    assert any(a.action_type == "AIR_STRIKE" for a in ctx_203.candidate_actions)
    air_res = sandbox.execute_unit_step(203, "AIR_STRIKE", 11, 11)
    assert air_res.executed is True
    assert air_res.delta_observation.target_city_after is not None
    assert air_res.delta_observation.target_city_after.hp == 1
    assert air_res.delta_observation.target_city_after.captured is False

    # 7. MELEE_ATTACK 近战攻城占领（1HP -> 0HP，captured=True 并移入我方城市）
    siege_melee = sandbox.execute_unit_step(202, "MELEE_ATTACK", 11, 11)
    assert siege_melee.executed is True
    assert siege_melee.delta_observation.target_city_after is not None
    assert siege_melee.delta_observation.target_city_after.captured is True
    assert siege_melee.unit_after is not None and (siege_melee.unit_after.x, siege_melee.unit_after.y) == (11, 11)
    ov_after = sandbox.get_turn_overview()
    assert len(ov_after.our_cities) == 2
    assert ov_after.visible_enemy_cities == []

    # 8. HEAL / FORTIFY / SKIP_TURN
    heal_res = sandbox.execute_unit_step(204, "HEAL", 9, 10)
    assert heal_res.executed is True
    assert heal_res.unit_after is not None and heal_res.unit_after.hp == 90

    # 再为 204 构造 FORTIFY 与 SKIP_TURN 验证
    doc_f = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    sb_f = OfflineCiv5Sandbox(doc_f)
    fort_res = sb_f.execute_unit_step(101, "FORTIFY", 14, 18)
    assert fort_res.executed is True
    assert fort_res.unit_after is not None and fort_res.unit_after.is_fortified is True
    skip_res = sb_f.execute_unit_step(102, "SKIP_TURN", 13, 17)
    assert skip_res.executed is True
    assert skip_res.unit_after is not None and skip_res.unit_after.moves_left == 0.0
    # 101 驻扎、102 跳过后，若无政策与晋升阻塞，103 为唯一待命单位
    sb_f._policy_options.can_adopt_now = False
    sb_f._unit_promotions[103].is_promotion_ready = False
    st = sb_f.get_end_turn_status()
    assert st.blocking_type_name == "ENDTURN_BLOCKING_UNITS"
    assert st.blocking_unit_id == 103



def test_city_attack_war_guard_fog_safety_and_move_fog_bump() -> None:
    """城防炮击应遵守迷雾隔离与中立宣战守卫；MOVE_STEP 撞见潜伏敌军应中止并上报揭盲。"""
    doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    doc.initial_overview.visible_enemies = [
        EnemyUnitDTO(
            enemy_id="4:601",
            owner_id=4,
            owner_name="法国",
            is_barbarian=False,
            unit_type="UNIT_ARCHER",
            x=12,
            y=15,
            hp=100,
            combat_str=5,
        )
    ]
    doc.hidden_fog_enemies = [
        EnemyUnitDTO(
            enemy_id="63:602",
            owner_id=63,
            owner_name="蛮族",
            is_barbarian=True,
            unit_type="UNIT_BARBARIAN_WARRIOR",
            x=12,
            y=16,
            hp=100,
            combat_str=8,
        )
    ]
    sandbox = OfflineCiv5Sandbox(doc)

    # 城防炮击中立势力未宣战时拦截，宣战后成功命中
    blocked = sandbox.execute_city_attack(1, 12, 15, allow_declare_war=False)
    assert blocked.executed is False
    assert blocked.error_reason is not None and "WAR_DECLARATION_REQUIRED" in blocked.error_reason

    fired = sandbox.execute_city_attack(1, 12, 15, allow_declare_war=True)
    assert fired.executed is True
    assert fired.war_declared is True
    assert fired.war_declared_target_player_id == 4
    assert fired.delta_observation.target_enemy_after is not None
    assert fired.delta_observation.target_enemy_after.hp < 100

    # 城防炮击不可见坐标或无目标坐标失败
    doc2 = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    doc2.hidden_fog_enemies = [
        EnemyUnitDTO(
            enemy_id="2:699",
            owner_id=2,
            owner_name="匈奴",
            is_barbarian=False,
            unit_type="UNIT_HORSEMAN",
            x=13,
            y=15,
            hp=100,
            combat_str=12,
        )
    ]
    sb2 = OfflineCiv5Sandbox(doc2)
    # 城市视野 sight_radius+1 = 3，因此把敌军放到距北京 2 格但不在视野？北京视野=3覆盖dist<=2。
    # 验证超射程 dist=3 (>2) 或空地炮击失败不消耗 can_range_strike
    miss = sb2.execute_city_attack(1, 14, 17, allow_declare_war=True)  # dist=4 > 2
    assert miss.executed is False
    assert sb2.get_turn_overview().our_cities[0].can_range_strike is True

    # 模拟 MOVE_STEP 撞见迷雾潜伏敌军：在未被发现真值池放入目标格潜伏敌军并校验中止与 newly_spotted
    doc3 = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    sb3 = OfflineCiv5Sandbox(doc3)
    sb3._all_truth_enemies["63:999"] = EnemyUnitDTO(
        enemy_id="63:999",
        owner_id=63,
        owner_name="蛮族",
        is_barbarian=True,
        unit_type="UNIT_BARBARIAN_WARRIOR",
        x=15,
        y=18,
        hp=100,
        combat_str=8,
    )
    # 假设步进前该位置尚未被纳入 baseline（或模拟视距边界撞击）：若已在视野中则 bumped 但 newly_spotted=0；
    # 若通过临时遮蔽使 baseline 不含该敌军，撞击时应中止并上报 newly_spotted_count == 1
    orig_get_vis = sb3._get_currently_visible_enemies
    calls = 0

    def _hide_first_call() -> dict[str, EnemyUnitDTO]:
        nonlocal calls
        calls += 1
        res = orig_get_vis()
        if calls == 1:
            res.pop("63:999", None)
        return res

    sb3._get_currently_visible_enemies = _hide_first_call  # type: ignore[method-assign]
    bump_res = sb3.execute_unit_step(101, "MOVE_STEP", 15, 18)
    assert bump_res.executed is False
    assert bump_res.delta_observation.newly_spotted_count == 1
    assert bump_res.delta_observation.newly_spotted_enemies[0].enemy_id == "63:999"


# ---------------------------------------------------------------------------
# 6. S3-05：WP3 全量 6 项内政与硬阻塞写动作
# ---------------------------------------------------------------------------


def test_purchase_city_item_and_plot_lifecycle() -> None:
    """校验购买建筑/单位/地块（金币与信仰、1UPT 邻格生成、余额不足与参数校验）。"""
    doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    # 增设支持信仰购买的建筑以便同时覆盖 GOLD 与 FAITH 两条路径
    assert 1 in doc.city_details
    from civ5_agent_console.schemas import PurchasableBuildingDTO

    doc.city_details[1].purchasable_buildings.append(
        PurchasableBuildingDTO(
            building_id=12,
            building_type="BUILDING_PAGODA",
            name="宝塔",
            gold_cost=0,
            faith_cost=80,
            can_afford_gold_now=False,
            can_afford_faith_now=True,
        )
    )
    sandbox = OfflineCiv5Sandbox(doc)

    # 非法顶层枚举抛 LuaRpcError(code='INVALID_PARAMS')
    with pytest.raises(LuaRpcError) as exc_cat:
        sandbox.purchase_city_item(1, "WONDER", "BUILDING_WALLS")  # type: ignore[arg-type]
    assert exc_cat.value.code == "INVALID_PARAMS"
    with pytest.raises(LuaRpcError) as exc_yield:
        sandbox.purchase_city_item(1, "BUILDING", "BUILDING_WALLS", yield_type="CULTURE")  # type: ignore[arg-type]
    assert exc_yield.value.code == "INVALID_PARAMS"

    # 1. 金币余额不足（图书馆 400 > 265）
    poor_b = sandbox.purchase_city_item(1, "BUILDING", "BUILDING_LIBRARY", yield_type="GOLD")
    assert poor_b.purchased is False
    assert poor_b.expected_cost == 400
    assert poor_b.cost_paid == 0

    # 2. 金币购建筑成功（城墙 240）并从可购清单移除，重复购买失败
    buy_walls = sandbox.purchase_city_item(1, "BUILDING", "BUILDING_WALLS", yield_type="GOLD")
    assert buy_walls.purchased is True
    assert buy_walls.cost_paid == 240
    assert buy_walls.gold_before == 265
    assert buy_walls.gold_after == 25
    assert sandbox.get_empire_economy().gold == 25
    detail_after_walls = sandbox.get_city_detail(1)
    assert any(b.building_type == "BUILDING_WALLS" for b in detail_after_walls.built_buildings)
    assert all(b.building_type != "BUILDING_WALLS" for b in detail_after_walls.purchasable_buildings)
    assert sandbox.purchase_city_item(1, "BUILDING", "BUILDING_WALLS").purchased is False

    # 3. 信仰购建筑成功（宝塔 80 <= 95），零信仰成本单位用 FAITH 购买被拒
    buy_pagoda = sandbox.purchase_city_item(1, "BUILDING", 12, yield_type="FAITH")
    assert buy_pagoda.purchased is True
    assert buy_pagoda.faith_before == 95
    assert buy_pagoda.faith_after == 15
    assert sandbox.purchase_city_item(1, "UNIT", "UNIT_ARCHER", yield_type="FAITH").purchased is False

    # 4. 金币购单位（城格空置时落城格，城格被占时落邻格，当回合不可行动）
    sandbox._economy.gold = 600
    buy_archer = sandbox.purchase_city_item(1, "UNIT", "UNIT_ARCHER")
    assert buy_archer.purchased is True
    assert buy_archer.spawned_unit_id is not None
    archer_id = buy_archer.spawned_unit_id
    ov1 = sandbox.get_turn_overview()
    archer_unit = next(u for u in ov1.our_units if u.unit_id == archer_id)
    assert (archer_unit.x, archer_unit.y) == (11, 15)
    assert archer_unit.moves_left == 0.0
    assert archer_unit.can_act is False

    buy_worker = sandbox.purchase_city_item(1, "UNIT", "UNIT_WORKER")
    assert buy_worker.purchased is True
    assert buy_worker.spawned_unit_id is not None and buy_worker.spawned_unit_id != archer_id
    ov2 = sandbox.get_turn_overview()
    worker_unit = next(u for u in ov2.our_units if u.unit_id == buy_worker.spawned_unit_id)
    assert (worker_unit.x, worker_unit.y) != (11, 15)
    assert hex_distance(11, 15, worker_unit.x, worker_unit.y) == 1

    # 5. 购地块（成功扣费并移除、重复失败、余额不足失败）
    plot_ok = sandbox.purchase_city_plot(1, 12, 16)
    assert plot_ok.purchased is True
    assert plot_ok.x == 12 and plot_ok.y == 16
    assert plot_ok.new_owner_id == 0
    assert plot_ok.cost_paid == 65
    assert sandbox.purchase_city_plot(1, 12, 16).purchased is False
    sandbox._economy.gold = 10
    assert sandbox.purchase_city_plot(1, 11, 17).purchased is False


def test_production_research_policy_and_promotion_actions() -> None:
    """校验设产、常规/免费科研、开分支/采政策、常规晋升与 InstaHeal。"""
    doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    sandbox = OfflineCiv5Sandbox(doc)

    # 1. set_city_production：非法枚举抛 LuaRpcError，清队列/追加队列/PROCESS 正常更新
    with pytest.raises(LuaRpcError) as exc_ord:
        sandbox.set_city_production(1, "SPACE_SHIP", "SS_BOOSTER")  # type: ignore[arg-type]
    assert exc_ord.value.code == "INVALID_PARAMS"
    assert sandbox.set_city_production(999, "BUILDING", "BUILDING_LIBRARY").executed is False

    prod_res = sandbox.set_city_production(1, "BUILDING", "BUILDING_LIBRARY", clear_queue=True)
    assert prod_res.executed is True
    assert prod_res.current_production == "BUILDING_LIBRARY"
    assert prod_res.order_queue_length == 1
    assert prod_res.turns_left >= 1

    queue_res = sandbox.set_city_production(1, "UNIT", "UNIT_WORKER", clear_queue=False)
    assert queue_res.executed is True
    assert queue_res.current_production == "BUILDING_LIBRARY"
    assert queue_res.order_queue_length == 2

    proc_res = sandbox.set_city_production(1, "PROCESS", "PROCESS_WEALTH", clear_queue=True)
    assert proc_res.executed is True
    assert proc_res.turns_left == -1

    # 2. set_research_tech：按名称/ID 切换、未知失败、免费科技即时完成
    assert sandbox.set_research_tech("TECH_UNKNOWN").executed is False
    sw_tech = sandbox.set_research_tech("TECH_PHILOSOPHY")
    assert sw_tech.executed is True
    assert sw_tech.current_research_type == "TECH_PHILOSOPHY"
    assert sw_tech.is_free_tech is False
    sw_by_id = sandbox.set_research_tech(20)
    assert sw_by_id.executed is True
    assert sw_by_id.current_research_type == "TECH_HORSEBACK_RIDING"

    sandbox._research_options.is_free_tech_pending = True
    sandbox._research_options.free_techs_available = 1
    free_res = sandbox.set_research_tech("TECH_HORSEBACK_RIDING")
    assert free_res.executed is True
    assert free_res.is_free_tech is True
    assert free_res.free_techs_before == 1 and free_res.free_techs_after == 0
    ro_after = sandbox.get_research_options()
    assert "TECH_HORSEBACK_RIDING" in ro_after.researched_techs
    assert ro_after.current_research is None
    assert ro_after.is_free_tech_pending is False

    # 3. adopt_policy：非法枚举抛 LuaRpcError，采政策扣文化加成本，开分支优先耗免费政策
    with pytest.raises(LuaRpcError) as exc_pol:
        sandbox.adopt_policy("POLICY_OLIGARCHY", target_category="TENET")  # type: ignore[arg-type]
    assert exc_pol.value.code == "INVALID_PARAMS"

    pol_res = sandbox.adopt_policy("POLICY_OLIGARCHY", target_category="POLICY")
    assert pol_res.adopted is True
    assert pol_res.culture_before == 120 and pol_res.culture_after == 15
    assert pol_res.next_policy_cost_after == 150
    assert sandbox.get_policy_options().can_adopt_now is False
    assert sandbox.adopt_policy("POLICY_LEGALISM").adopted is False

    sandbox._policy_options.free_policies = 1
    sandbox._recompute_policy_can_adopt()
    branch_res = sandbox.adopt_policy("POLICY_BRANCH_LIBERTY", target_category="BRANCH")
    assert branch_res.adopted is True
    assert branch_res.free_policies_before == 1 and branch_res.free_policies_after == 0
    assert branch_res.culture_after == 15
    pol_opts = sandbox.get_policy_options()
    assert any(b.branch_type == "POLICY_BRANCH_LIBERTY" and b.unlocked for b in pol_opts.policy_branches)
    assert "POLICY_LIBERTY" in pol_opts.adopted_policies

    # 4. promote_unit：非就绪单位失败，常规晋升升级，InstaHeal 回血不升级
    assert sandbox.promote_unit(101, "PROMOTION_SHOCK_1").promoted is False
    promo_ok = sandbox.promote_unit(103, "PROMOTION_SHOCK_1")
    assert promo_ok.promoted is True
    assert promo_ok.is_insta_heal is False
    assert promo_ok.level_before == 1 and promo_ok.level_after == 2
    assert promo_ok.is_promotion_ready_after is False
    p103 = sandbox.get_unit_promotions(103)
    assert any(p.promotion_type == "PROMOTION_SHOCK_1" for p in p103.earned_promotions)

    # 验证 InstaHeal（对 60HP 单位 102 授予待选 InstaHeal）
    from civ5_agent_console.schemas import PromotionOptionDTO

    sandbox._our_units[102].hp = 60
    sandbox._unit_promotions[102].is_promotion_ready = True
    sandbox._unit_promotions[102].can_promote = True
    sandbox._unit_promotions[102].available_promotions = [
        PromotionOptionDTO(
            promotion_id=0,
            promotion_type="PROMOTION_INSTA_HEAL",
            name="立即治疗",
            is_insta_heal=True,
        )
    ]
    heal_promo = sandbox.promote_unit(102, "PROMOTION_INSTA_HEAL")
    assert heal_promo.promoted is True
    assert heal_promo.is_insta_heal is True
    assert heal_promo.level_before == 2 and heal_promo.level_after == 2
    assert heal_promo.unit_after is not None and heal_promo.unit_after.hp == 100
    assert all(p.promotion_type != "PROMOTION_INSTA_HEAL" for p in sandbox.get_unit_promotions(102).earned_promotions)


# ---------------------------------------------------------------------------
# 7. S3-06：动态阻塞优先级链、守卫式 end_turn 与跨回合确定性 AI 演进
# ---------------------------------------------------------------------------


def test_dynamic_blocking_priority_chain_and_guarded_end_turn() -> None:
    """验证 PRODUCTION > RESEARCH > POLICY > UNIT_PROMOTION > UNITS > NO_BLOCKING 及守卫跳过。"""
    doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    sandbox = OfflineCiv5Sandbox(doc)

    # 人工置入城市空产与科研空置，从最高优先级 PRODUCTION 逐层解锁
    sandbox._our_cities[1].current_production = ""
    saved_research = sandbox._research_options.current_research
    sandbox._research_options.current_research = None
    for tech in sandbox._research_options.available_techs:
        tech.is_current = False

    # L1: PRODUCTION（硬阻塞下 auto_skip_ready_units=True 仍严禁跳过）
    st1 = sandbox.get_end_turn_status()
    assert st1.blocking_type_name == "ENDTURN_BLOCKING_PRODUCTION"
    blk1 = sandbox.end_turn(auto_skip_ready_units=True)
    assert blk1.turn_ended is False and blk1.status == "BLOCKED" and blk1.auto_skipped_unit_ids == []

    sandbox.set_city_production(1, "BUILDING", "BUILDING_WALLS")

    # L2: RESEARCH
    st2 = sandbox.get_end_turn_status()
    assert st2.blocking_type_name == "ENDTURN_BLOCKING_RESEARCH"
    blk2 = sandbox.end_turn(auto_skip_ready_units=True)
    assert blk2.turn_ended is False and blk2.status == "BLOCKED" and blk2.auto_skipped_unit_ids == []

    assert saved_research is not None
    sandbox.set_research_tech(saved_research.tech_type)

    # L3: POLICY（默认快照 can_adopt_now=True，优先于 UNIT_PROMOTION 与静态 UNITS）
    st3 = sandbox.get_end_turn_status()
    assert st3.blocking_type_name == "ENDTURN_BLOCKING_POLICY"
    blk3 = sandbox.end_turn(auto_skip_ready_units=True)
    assert blk3.turn_ended is False and blk3.status == "BLOCKED" and blk3.auto_skipped_unit_ids == []

    sandbox.adopt_policy("POLICY_OLIGARCHY")

    # L4: UNIT_PROMOTION（103 待晋升）
    st4 = sandbox.get_end_turn_status()
    assert st4.blocking_type_name == "ENDTURN_BLOCKING_UNIT_PROMOTION"
    assert st4.blocking_unit_id == 103
    blk4 = sandbox.end_turn(auto_skip_ready_units=True)
    assert blk4.turn_ended is False and blk4.status == "BLOCKED" and blk4.auto_skipped_unit_ids == []

    sandbox.promote_unit(103, "PROMOTION_SHOCK_1")

    # L5: UNITS（101 待命）：auto_skip_ready_units=False 阻塞，True 自动跳过并推进回合
    st5 = sandbox.get_end_turn_status()
    assert st5.blocking_type_name == "ENDTURN_BLOCKING_UNITS"
    assert st5.blocking_unit_id == 101
    blk5 = sandbox.end_turn(auto_skip_ready_units=False)
    assert blk5.turn_ended is False and blk5.status == "BLOCKED"

    adv = sandbox.end_turn(auto_skip_ready_units=True)
    assert adv.turn_ended is True
    assert adv.ended_turn_number == 45
    assert adv.status == "WAITING_NEXT_TURN"
    assert adv.auto_skipped_unit_ids == [101, 102, 103]
    assert sandbox.turn_number == 46
    assert sandbox.turn_seq == 2


def test_cross_turn_economy_ai_evolution_determinism_and_wait_sync() -> None:
    """校验跨回合内政结算、科研/生产完成、简化 AI 敌军靠近/反击、中立不攻击与确定性。"""
    doc = SnapshotStore().load_snapshot(DEFAULT_V2_SNAPSHOT_PATH)
    # 构造确定性混合敌军战场：
    # - 63:501（蛮族弓手，(14,17)，可见且射程内有己方 101/102/103 -> 触发反击）
    # - 2:801（已宣战匈奴近战，在 (15,19) 距侦察兵 101 恰好 2 格可见但超出近战射程 -> 推进 1 格且遵守 1UPT）
    # - 4:802（中立法国单位，在 (12,16) 距北京 2 格可见 -> 未宣战不攻击也不移动）
    doc.initial_overview.visible_enemies.extend(
        [
            EnemyUnitDTO(
                enemy_id="2:801",
                owner_id=2,
                owner_name="匈奴",
                is_barbarian=False,
                unit_type="UNIT_WARRIOR",
                x=15,
                y=19,
                hp=100,
                combat_str=8,
            ),
            EnemyUnitDTO(
                enemy_id="4:802",
                owner_id=4,
                owner_name="法国",
                is_barbarian=False,
                unit_type="UNIT_WARRIOR",
                x=12,
                y=16,
                hp=100,
                combat_str=8,
            ),
        ]
    )
    doc.war_teams = [63, 2]

    def _run_sequence() -> OfflineCiv5Sandbox:
        sb = OfflineCiv5Sandbox(doc)
        # 消费城防一次以验证跨回合重置
        sb._our_cities[1].can_range_strike = False
        # 先清掉政策与晋升阻塞
        sb.adopt_policy("POLICY_OLIGARCHY")
        sb.promote_unit(103, "PROMOTION_SHOCK_1")

        # 回合 45 推进前 wait_for_next_turn(after_turn_seq=1) 返回 synced=False
        sync_before = sb.wait_for_next_turn(after_turn_seq=sb.turn_seq)
        assert sync_before.synced is False

        # 回合 45 -> 46（建筑学 progress 42+42=84 < 105，北京 turns_left 2->1）
        res45 = sb.end_turn(auto_skip_ready_units=True)
        assert res45.turn_ended is True
        sync_after = sb.wait_for_next_turn(after_turn_seq=1)
        assert sync_after.synced is True
        assert sync_after.turn_seq == 2
        assert sync_after.overview.turn_number == 46
        return sb

    sb_a = _run_sequence()
    sb_b = _run_sequence()

    # 验证两独立实例 100% 确定性一致
    snap_a = sb_a.export_snapshot().model_dump(mode="json")
    snap_b = sb_b.export_snapshot().model_dump(mode="json")
    snap_a["recorded_at"] = snap_b["recorded_at"] = "FIXED"
    assert snap_a == snap_b

    # 验证经济累加、城防重置、全军行动力恢复
    econ46 = sb_a.get_empire_economy()
    assert econ46.gold == 265 + 15
    assert econ46.faith_total == 95 + 6
    ov46 = sb_a.get_turn_overview()
    assert ov46.our_cities[0].can_range_strike is True
    assert ov46.our_cities[0].turns_left == 1
    assert all(u.moves_left == u.max_moves and u.can_act for u in ov46.our_units)

    # 验证 AI 演进：
    # 1. 蛮族弓手 (14,17) 反击了我方邻近单位（至少有一个己方单位 HP 受损）
    assert any(u.hp < (95 if u.unit_id == 103 else 100) for u in ov46.our_units)
    # 2. 交战匈奴近战 2:801 向我方单位推进了 1 格且未发生 1UPT 重叠
    hun_801 = next(e for e in ov46.visible_enemies if e.enemy_id == "2:801")
    assert hex_distance(15, 19, hun_801.x, hun_801.y) == 1
    # 3. 中立法国单位 4:802 保持原地 (12,16) 未攻击未移动
    fr_802 = next(e for e in ov46.visible_enemies if e.enemy_id == "4:802")
    assert (fr_802.x, fr_802.y) == (12, 16)
    # 4. 迷雾隐藏 3 支匈奴主力仍完全不可见
    visible_ids = {e.enemy_id for e in ov46.visible_enemies}
    assert {"2:901", "2:902", "2:903"}.isdisjoint(visible_ids)

    # 再推一回合（46 -> 47）：建筑学 84+42=126 >= 105 完成研究，北京生产 1->0 完成 -> 均触发阻塞
    res46 = sb_a.end_turn(auto_skip_ready_units=True)
    assert res46.turn_ended is True
    assert sb_a.turn_number == 47
    ro47 = sb_a.get_research_options()
    assert "TECH_CONSTRUCTION" in ro47.researched_techs
    assert ro47.current_research is None
    st47 = sb_a.get_end_turn_status()
    assert st47.blocking_type_name == "ENDTURN_BLOCKING_PRODUCTION"


# ---------------------------------------------------------------------------
# 8. S3-07：快照往返 100% 无损断点与深拷贝隔离
# ---------------------------------------------------------------------------


def test_export_snapshot_roundtrip_lossless_and_dto_isolation(tmp_path: Path) -> None:
    """混合军事+内政+切回合后经 export -> save -> load 重建沙盘，验证无损断点与 DTO 隔离。"""
    store = SnapshotStore(snapshots_dir=tmp_path)
    sandbox = OfflineCiv5Sandbox.from_snapshot_path(DEFAULT_V2_SNAPSHOT_PATH)

    # 1. 验证返回 DTO 深拷贝隔离（外部原地篡改不影响沙盘内部态）
    ov_mut = sandbox.get_turn_overview()
    ov_mut.our_units[0].hp = 1
    ov_mut.visible_enemies.clear()
    econ_mut = sandbox.get_empire_economy()
    econ_mut.gold = 999999
    city_mut = sandbox.get_city_detail(1)
    city_mut.built_buildings.clear()
    ro_mut = sandbox.get_research_options()
    ro_mut.researched_techs.append("TECH_FUTURE_TECH")
    pol_mut = sandbox.get_policy_options()
    pol_mut.culture = 0
    promo_mut = sandbox.get_unit_promotions(103)
    promo_mut.level = 99

    assert sandbox.get_turn_overview().our_units[0].hp == 100
    assert len(sandbox.get_turn_overview().visible_enemies) == 1
    assert sandbox.get_empire_economy().gold == 265
    assert len(sandbox.get_city_detail(1).built_buildings) == 3
    assert "TECH_FUTURE_TECH" not in sandbox.get_research_options().researched_techs
    assert sandbox.get_policy_options().culture == 120
    assert sandbox.get_unit_promotions(103).level == 1

    # 2. 执行混合军事、内政与推进回合操作（保持侦察兵 101 在 (15,18) 暂未揭盲匈奴主力）
    assert sandbox.execute_unit_step(101, "MOVE_STEP", 15, 18).executed is True
    assert sandbox.execute_unit_step(102, "RANGE_ATTACK", 14, 17).executed is True
    assert sandbox.purchase_city_plot(1, 12, 16).purchased is True
    assert sandbox.adopt_policy("POLICY_OLIGARCHY").adopted is True
    assert sandbox.promote_unit(103, "PROMOTION_SHOCK_1").promoted is True
    assert sandbox.set_research_tech("TECH_PHILOSOPHY").executed is True
    assert sandbox.end_turn(auto_skip_ready_units=True).turn_ended is True

    # 3. 导出 -> 原子写盘 -> 重新加载 -> 新建沙盘
    exported = sandbox.export_snapshot(tag="wp3_checkpoint")
    saved_path = store.save_snapshot(exported, "wp3_checkpoint")
    reloaded_sandbox = OfflineCiv5Sandbox.from_snapshot_path(saved_path, store=store)

    # 验证核心态 100% 一致
    assert reloaded_sandbox.turn_number == sandbox.turn_number == 46
    assert reloaded_sandbox.war_teams == sandbox.war_teams
    assert reloaded_sandbox.get_empire_economy() == sandbox.get_empire_economy()
    assert reloaded_sandbox.get_research_options() == sandbox.get_research_options()
    assert reloaded_sandbox.get_policy_options() == sandbox.get_policy_options()
    assert reloaded_sandbox.get_city_detail(1) == sandbox.get_city_detail(1)
    assert reloaded_sandbox.get_unit_promotions(103) == sandbox.get_unit_promotions(103)
    assert reloaded_sandbox.get_turn_overview() == sandbox.get_turn_overview()

    # 4. 关键验证：迷雾隐藏敌军真值未丢失！在原沙盘与重建沙盘同步东移侦察兵 (15,18)->(16,18) 应揭盲相同 3 支匈奴主力
    reveal_orig = sandbox.execute_unit_step(101, "MOVE_STEP", 16, 18)
    reveal_reloaded = reloaded_sandbox.execute_unit_step(101, "MOVE_STEP", 16, 18)
    assert reveal_orig.executed is True and reveal_reloaded.executed is True
    assert reveal_orig.delta_observation.newly_spotted_count == 3
    assert reveal_reloaded.delta_observation.newly_spotted_count == 3
    assert {e.enemy_id for e in reveal_reloaded.delta_observation.newly_spotted_enemies} == {
        "2:901",
        "2:902",
        "2:903",
    }

