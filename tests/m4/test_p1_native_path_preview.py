"""M4-P1 会话 4 专项集成测试：DEV-05 归一化、MOCK/模拟 LIVE/只读模式与真实 MCP 协议闭环。

测试覆盖范围（对齐《M4-P1工作计划》会话 4 交接条件）：
    1. `LivePayloadNormalizer` 对 `preview_unit_path` 的 DEV-05 归一化（空表 `{}`/`[]`、
       缺失可空字段、内部 `unit_movement_profile` 提取、无副作用保护与非法载荷抛错）；
    2. 真实 MCP `stdio` 协议入口 · MOCK 模式：55 工具发现与零 Oracle 暴露、批量 1~16 目标顺序
       与标签回显、原地/本回合/跨回合/道路/丘陵/跨河/X 轴卷绕/友军占位切换/黑雾/不可达、
       `PYTHON_ESTIMATE` 来源标注与内部辅助字段彻底裁剪；
    3. 真实 MCP `stdio` 协议入口 · `--read-only` 模式：`preview_unit_path` 正常可用且写工具被拦截；
    4. 真实 MCP `stdio` 协议入口 · 模拟 LIVE 模式（`SimulatedLuaWorkerProcess` 真实 SQLite IPC）：
       原生 `NATIVE` 字段保留（原地、越界、黑雾、零移动力 `turn1_end`）、多页 `get_explored_map`
       分页拉取拼接与 Python 规划合并、AI 回合锁定门控（返回 `LUA_RPC_ERROR`）；
    5. 真实 MCP `stdio` 协议入口 · 参数边界与非法入参校验（空列表、17 目标超限、布尔坐标、
       非布尔开关、缺失坐标与未知单位）。
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
M2_TESTS_DIR = REPO_ROOT / "tests" / "m2"
DEFAULT_SNAPSHOT = REPO_ROOT / "data" / "snapshots" / "default_turn45_ambush.json"

for _p in (str(SRC_ROOT), str(M2_TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from civ5_agent_console.mcp_server.config import McpServerConfig  # noqa: E402
from civ5_agent_console.mcp_server.errors import BridgeConnectionError  # noqa: E402
from civ5_agent_console.mcp_server.normalizer import LivePayloadNormalizer  # noqa: E402
from civ5_agent_console.mcp_server.runtime import Civ5BridgeRuntime  # noqa: E402
from civ5_agent_console.schemas import (  # noqa: E402
    ConfirmRequiredDTO,
    PreviewUnitPathResultDTO,
    ReadOnlyBlockedDTO,
    ToolErrorDTO,
)
from simulated_lua_worker import SimulatedLuaWorkerProcess  # noqa: E402


def _subprocess_env() -> dict[str, str]:
    """构造带 `PYTHONPATH` 与 UTF-8 IO 编码的子进程环境变量。"""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    src_str = str(SRC_ROOT)
    env["PYTHONPATH"] = f"{src_str}{os.pathsep}{existing}" if existing else src_str
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _extract_json_text(result: Any) -> dict[str, Any]:
    """解析 MCP `CallToolResult` 中的 JSON 文本正文。"""
    assert result.content, f"期望非空 content，实际收到 {result!r}"
    first = result.content[0]
    text = getattr(first, "text", None)
    assert isinstance(text, str) and text.strip(), f"期望非空文本响应，收到 {first!r}"
    data = json.loads(text)
    assert isinstance(data, dict), f"期望 JSON 对象，收到 {type(data).__name__}"
    return data


async def _call_tool_ok(
    session: ClientSession,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """调用 MCP 工具并断言成功（`is_error` 为假），返回解析后的 JSON 字典。"""
    res = await session.call_tool(name, arguments)
    assert not res.is_error, f"工具 {name} 意外报错: {res.content!r}"
    return _extract_json_text(res)


async def _call_tool_error(
    session: ClientSession,
    name: str,
    arguments: dict[str, Any],
) -> ToolErrorDTO:
    """调用 MCP 工具并断言协议层报错（`is_error` 为真），返回 `ToolErrorDTO`。"""
    res = await session.call_tool(name, arguments)
    assert res.is_error, f"期望工具 {name} 返回 isError=True，实际成功: {res.content!r}"
    return ToolErrorDTO.model_validate(_extract_json_text(res))


def _build_custom_path_snapshot(tmp_path: Path) -> Path:
    """基于默认快照派生确定性路径规划测试沙盘快照。

    地图布局（宽 10 x 高 6，启用 X 轴卷绕 `is_wrap_x=True`）：
        - y=2 走廊：x=0..9 全部已探索平地，(0,2)-(1,2)-(2,2)-(3,2) 铺设道路；
        - (4,2) 设为丘陵 + 森林，且 (3,2)->(4,2) 间有东向河流（`river_edges=["E"]`）；
        - (5,2) 放置己方战斗单位 202（用于测试 `ignore_friendly_blocking=True/False`）；
        - (6,2) 设为山脉（硬不可达）；
        - (7,2) 设为未探索黑雾（不加入 revealed 列表）；
        - 起点主单位 201 位于 (0,2)，`moves_left=2.0`, `max_moves=2.0`。
    """
    base_doc = json.loads(DEFAULT_SNAPSHOT.read_text(encoding="utf-8"))
    doc = copy.deepcopy(base_doc)

    # 覆盖单位列表为受控的 2 个己方战斗单位
    doc["initial_overview"]["our_units"] = [
        {
            "unit_id": 201,
            "name": "测试勇士",
            "unit_type": "UNIT_WARRIOR",
            "domain": "LAND",
            "x": 0,
            "y": 2,
            "hp": 100,
            "moves_left": 2.0,
            "max_moves": 2.0,
            "combat_str": 8,
            "ranged_str": 0,
            "can_act": True,
            "is_promotion_ready": False,
        },
        {
            "unit_id": 202,
            "name": "占位友军",
            "unit_type": "UNIT_WARRIOR",
            "domain": "LAND",
            "x": 5,
            "y": 2,
            "hp": 100,
            "moves_left": 2.0,
            "max_moves": 2.0,
            "combat_str": 8,
            "ranged_str": 0,
            "can_act": True,
            "is_promotion_ready": False,
        },
    ]
    doc["initial_overview"]["our_cities"] = []
    doc["initial_overview"]["visible_enemies"] = []
    doc["initial_overview"]["visible_enemy_cities"] = []
    doc["unit_contexts"] = {}
    doc["hidden_fog_enemies"] = []
    doc["war_teams"] = []

    tiles: list[dict[str, Any]] = []
    for y in range(1, 4):
        for x in range(10):
            if (x, y) == (7, 2):
                # (7,2) 留作未探索黑雾格
                continue
            is_road = (y == 2 and x in (0, 1, 2, 3))
            is_hills = (x, y) == (4, 2)
            is_mountain = (x, y) == (6, 2)
            river_edges = ["E"] if (x, y) == (3, 2) else []
            tiles.append(
                {
                    "x": x,
                    "y": y,
                    "terrain": "TERRAIN_MOUNTAIN" if is_mountain else "TERRAIN_GRASS",
                    "feature": "FEATURE_FOREST" if (x, y) == (4, 2) else None,
                    "is_hills": is_hills,
                    "is_mountain": is_mountain,
                    "is_water": False,
                    "is_lake": False,
                    "has_river": bool(river_edges),
                    "river_edges": river_edges,
                    "route_type": "ROUTE_ROAD" if is_road else None,
                    "is_route_pillaged": False,
                    "initially_revealed": True,
                }
            )

    doc["map_tiles"] = tiles
    doc["sight_radius"] = 2
    doc.setdefault("v2_extensions", {})["game_metadata"] = {
        "game_speed": "GAMESPEED_STANDARD",
        "handicap": "HANDICAP_PRINCE",
        "current_era": "ERA_ANCIENT",
        "current_era_id": 0,
        "current_turn": 45,
        "max_turns": 500,
        "map_width": 10,
        "map_height": 6,
        "is_wrap_x": True,
        "is_wrap_y": False,
        "enabled_victories": ["VICTORY_DOMINATION"],
        "civ_type": "CIVILIZATION_CHINA",
        "civ_name": "中国",
        "leader_type": "LEADER_WU_ZETIAN",
        "leader_name": "武则天",
        "civ_traits": [],
        "is_golden_age": False,
        "golden_age_progress": 0,
        "golden_age_threshold": 500,
        "golden_age_turns_left": 0,
    }

    snap_path = tmp_path / "m4p1_path_test_snapshot.json"
    snap_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return snap_path


# =============================================================================
# 1. LivePayloadNormalizer DEV-05 归一化测试
# =============================================================================


def test_normalizer_preview_unit_path_dev05_and_profile_extraction() -> None:
    """验证 `LivePayloadNormalizer` 对空表 `{}`/`[]`、可空字段、内部画像提取及无副作用保护。"""
    normalizer = LivePayloadNormalizer()
    raw_payload: dict[str, Any] = {
        "__is_object": True,
        "unit_id": 101,
        "origin_x": 14,
        "origin_y": 18,
        "moves_left": 2.0,
        "max_moves": 2.0,
        "ignore_friendly_blocking": True,
        "unit_movement_profile": {
            "__is_object": True,
            "unit_type": "UNIT_WARRIOR",
            "domain": "LAND",
            "move_denominator": 60,
            "raw_moves_left": 120,
            "raw_max_moves": 120,
            "active_promotions": {},
            "adjacent_step_legality": {},
        },
        "results": [
            {
                "__is_object": True,
                "target_x": 14,
                "target_y": 18,
                "destination_visibility": "VISIBLE",
                "reachability": "REACHABLE",
                "next_step": {},
                "turn1_end": {"x": 14, "y": 18},
                "estimated_turns": 0,
                "waypoints": {},
                "target_known": {"is_hills": True},
                "sources": {
                    "reachability": "NATIVE",
                    "next_step": "NATIVE",
                    "turn1_end": "NATIVE",
                    "estimated_turns": "NATIVE",
                    "waypoints": "NATIVE",
                },
            },
            {
                "target_x": 99,
                "target_y": 99,
                "destination_visibility": "UNEXPLORED",
                "reachability": "UNREACHABLE",
                "next_step": [],
                "turn1_end": [],
                "waypoints": {},
                "blocked_reason": "TARGET_OUT_OF_BOUNDS",
                "sources": [],
            },
        ],
    }
    raw_snapshot = copy.deepcopy(raw_payload)

    dto, profile = normalizer.normalize_preview_unit_path_native_payload(raw_payload)
    # 严禁原地修改调用方原始载荷
    assert raw_payload == raw_snapshot

    assert isinstance(dto, PreviewUnitPathResultDTO)
    assert dto.unit_id == 101
    assert len(dto.results) == 2
    assert dto.results[0].next_step is None
    assert dto.results[0].waypoints == []
    assert dto.results[0].turn1_end is not None and (dto.results[0].turn1_end.x, dto.results[0].turn1_end.y) == (14, 18)
    assert dto.results[1].next_step is None
    assert dto.results[1].turn1_end is None
    assert dto.results[1].waypoints == []
    assert dto.results[1].sources.reachability == "UNKNOWN"

    # 对外序列化结果绝不包含内部辅助字段
    dumped = dto.model_dump(mode="json")
    assert "unit_movement_profile" not in dumped
    assert all("target_known" not in item for item in dumped["results"])

    # 内部画像中的 Lua 空表 `{}` 已定向清洗为 `[]`
    assert profile is not None
    assert profile["active_promotions"] == []
    assert profile["adjacent_step_legality"] == []

    # 非法根载荷与缺少必填字段应统一抛 BridgeConnectionError(INVALID_LUA_PAYLOAD)
    with pytest.raises(BridgeConnectionError) as exc_info:
        normalizer.normalize_preview_unit_path_result("not_a_dict")
    assert exc_info.value.code == "INVALID_LUA_PAYLOAD"

    with pytest.raises(BridgeConnectionError) as exc_info2:
        normalizer.normalize_preview_unit_path_result({"origin_x": 1, "origin_y": 2})
    assert exc_info2.value.code == "INVALID_LUA_PAYLOAD"


# =============================================================================
# 2. 真实 MCP 协议入口：MOCK 模式全规则与 16 目标批量
# =============================================================================


@pytest.mark.asyncio
async def test_mcp_stdio_mock_preview_unit_path_rules_and_batch(tmp_path: Path) -> None:
    """经真实 MCP `stdio` 在 MOCK 模式下验证工具发现、规则精度、卷绕、占位开关与 16 目标批量。"""
    snap_path = _build_custom_path_snapshot(tmp_path)
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "civ5_agent_console.mcp_server",
            "serve",
            "--mock-snapshot",
            str(snap_path),
            "--snapshots-dir",
            str(tmp_path),
            "--transport",
            "stdio",
            "--log-level",
            "WARNING",
        ],
        env=_subprocess_env(),
        cwd=str(REPO_ROOT),
    )

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            # 1. 工具发现：精确 55 项且零 Oracle 暴露
            listed = await session.list_tools()
            tool_names = {t.name for t in listed.tools}
            assert len(listed.tools) == 55
            assert "preview_unit_path" in tool_names
            assert "get_oracle_eval_snapshot" not in tool_names

            # 2. 多目标批量查询（原地、道路本回合、X 轴卷绕、丘陵跨河、友军格、山脉不可达、黑雾）
            targets = [
                {"target_x": 0, "target_y": 2, "label": "origin"},
                {"target_x": 3, "target_y": 2, "label": "road_3_steps"},
                {"target_x": 9, "target_y": 2, "label": "wrap_west_1"},
                {"target_x": 4, "target_y": 2, "label": "river_hill_forest"},
                {"target_x": 5, "target_y": 2, "label": "friendly_occupied"},
                {"target_x": 6, "target_y": 2, "label": "mountain_blocked"},
                {"target_x": 7, "target_y": 2, "label": "fog_unexplored"},
            ]
            raw_res = await _call_tool_ok(
                session,
                "preview_unit_path",
                {"unit_id": 201, "targets": targets, "ignore_friendly_blocking": True},
            )
            assert "unit_movement_profile" not in raw_res
            assert all("target_known" not in item for item in raw_res["results"])

            dto = PreviewUnitPathResultDTO.model_validate(raw_res)
            assert dto.unit_id == 201
            assert (dto.origin_x, dto.origin_y) == (0, 2)
            assert [r.label for r in dto.results] == [t["label"] for t in targets]

            by_label = {r.label: r for r in dto.results}

            # 原地：ETA=0, next_step=None, turn1_end=(0,2), waypoints=[]
            r_origin = by_label["origin"]
            assert r_origin.reachability == "REACHABLE"
            assert r_origin.estimated_turns == 0
            assert r_origin.next_step is None
            assert r_origin.turn1_end is not None and (r_origin.turn1_end.x, r_origin.turn1_end.y) == (0, 2)
            assert r_origin.waypoints == []
            assert r_origin.sources.reachability == "PYTHON_ESTIMATE"

            # 道路 3 步（0.5*3 = 1.5 <= 2.0）：本回合到达 ETA=1
            r_road = by_label["road_3_steps"]
            assert r_road.reachability == "REACHABLE"
            assert r_road.estimated_turns == 1
            assert r_road.next_step is not None and (r_road.next_step.x, r_road.next_step.y) == (1, 2)
            assert len(r_road.waypoints) == 3
            assert r_road.sources.waypoints == "PYTHON_ESTIMATE"

            # X 轴卷绕：(0,2) 向西 1 步直达 (9,2)，ETA=1
            r_wrap = by_label["wrap_west_1"]
            assert r_wrap.reachability == "REACHABLE"
            assert r_wrap.estimated_turns == 1
            assert r_wrap.next_step is not None and (r_wrap.next_step.x, r_wrap.next_step.y) == (9, 2)
            assert len(r_wrap.waypoints) == 1

            # 友军占位格 (5,2)：ignore_friendly_blocking=True 时可达
            r_friendly = by_label["friendly_occupied"]
            assert r_friendly.reachability == "REACHABLE"
            assert r_friendly.estimated_turns is not None and r_friendly.estimated_turns >= 1

            # 山脉不可达
            r_mtn = by_label["mountain_blocked"]
            assert r_mtn.reachability == "UNREACHABLE"
            assert r_mtn.waypoints == []

            # 黑雾目标必须返回 UNEXPLORED + UNKNOWN
            r_fog = by_label["fog_unexplored"]
            assert r_fog.destination_visibility == "UNEXPLORED"
            assert r_fog.reachability == "UNKNOWN"
            assert r_fog.waypoints == []

            # 3. 切换 ignore_friendly_blocking=False：同格友军战斗单位阻止终点停靠
            raw_no_ignore = await _call_tool_ok(
                session,
                "preview_unit_path",
                {
                    "unit_id": 201,
                    "targets": [{"target_x": 5, "target_y": 2, "label": "friendly_occupied"}],
                    "ignore_friendly_blocking": False,
                },
            )
            dto_no_ignore = PreviewUnitPathResultDTO.model_validate(raw_no_ignore)
            assert dto_no_ignore.ignore_friendly_blocking is False
            assert dto_no_ignore.results[0].reachability == "UNREACHABLE"

            # 4. 16 目标上限合法边界
            targets_16 = [{"target_x": i % 10, "target_y": 2, "label": f"t{i}"} for i in range(16)]
            res_16 = PreviewUnitPathResultDTO.model_validate(
                await _call_tool_ok(session, "preview_unit_path", {"unit_id": 201, "targets": targets_16})
            )
            assert len(res_16.results) == 16
            assert [r.label for r in res_16.results] == [f"t{i}" for i in range(16)]


# =============================================================================
# 3. 真实 MCP 协议入口：`--read-only` 模式与参数非法校验
# =============================================================================


@pytest.mark.asyncio
async def test_mcp_stdio_read_only_allows_preview_and_validates_params(tmp_path: Path) -> None:
    """验证 `--read-only` 下 `preview_unit_path` 正常可用、写工具被拦截及各类非法入参报错。"""
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "civ5_agent_console.mcp_server",
            "serve",
            "--mock-snapshot",
            str(DEFAULT_SNAPSHOT),
            "--snapshots-dir",
            str(tmp_path),
            "--read-only",
            "--transport",
            "stdio",
            "--log-level",
            "WARNING",
        ],
        env=_subprocess_env(),
        cwd=str(REPO_ROOT),
    )

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            # 获取任意我方存活单位
            overview = await _call_tool_ok(session, "get_turn_overview", {})
            unit = overview["our_units"][0]
            uid = unit["unit_id"]
            tool = next(t for t in (await session.list_tools()).tools if t.name == "preview_unit_path")
            assert tool.input_schema["properties"]["unit_id"]["type"] == "integer"
            assert tool.input_schema["properties"]["ignore_friendly_blocking"]["type"] == "boolean"

            # 1. --read-only 下 preview_unit_path 正常返回 DTO
            preview = PreviewUnitPathResultDTO.model_validate(
                await _call_tool_ok(
                    session,
                    "preview_unit_path",
                    {
                        "unit_id": uid,
                        "targets": [{"target_x": unit["x"], "target_y": unit["y"], "label": "ro_origin"}],
                    },
                )
            )
            assert preview.unit_id == uid
            assert preview.results[0].estimated_turns == 0

            origin_args = {
                "unit_id": uid,
                "targets": [{"target_x": unit["x"], "target_y": unit["y"]}],
            }
            for invalid in (
                {"unit_id": str(uid)},
                {"unit_id": float(uid)},
                {"unit_id": True},
                {"ignore_friendly_blocking": "false"},
                {"ignore_friendly_blocking": 0},
            ):
                err = await _call_tool_error(session, "preview_unit_path", {**origin_args, **invalid})
                assert err.code == "INVALID_PARAMS"
            strict_result = await _call_tool_ok(
                session, "preview_unit_path", {**origin_args, "ignore_friendly_blocking": False}
            )
            assert strict_result["ignore_friendly_blocking"] is False

            # 2. 对照验证写工具仍被 --read-only 拦截
            blocked = ReadOnlyBlockedDTO.model_validate(
                await _call_tool_ok(
                    session,
                    "execute_unit_step",
                    {
                        "unit_id": uid,
                        "action_type": "FORTIFY",
                        "target_x": unit["x"],
                        "target_y": unit["y"],
                    },
                )
            )
            assert blocked.executed is False
            assert blocked.blocked_by == "READ_ONLY_MODE"

            # 3. 参数边界校验：空列表、17 目标超限、缺键、布尔坐标、未知单位
            err_empty = await _call_tool_error(
                session, "preview_unit_path", {"unit_id": uid, "targets": []}
            )
            assert err_empty.code == "INVALID_PARAMS"

            err_17 = await _call_tool_error(
                session,
                "preview_unit_path",
                {
                    "unit_id": uid,
                    "targets": [{"target_x": 0, "target_y": 0} for _ in range(17)],
                },
            )
            assert err_17.code == "INVALID_PARAMS"

            err_bool_coord = await _call_tool_error(
                session,
                "preview_unit_path",
                {"unit_id": uid, "targets": [{"target_x": True, "target_y": 1}]},
            )
            assert err_bool_coord.code == "INVALID_PARAMS"

            err_missing_y = await _call_tool_error(
                session,
                "preview_unit_path",
                {"unit_id": uid, "targets": [{"target_x": 1}]},
            )
            assert err_missing_y.code == "INVALID_PARAMS"

            err_missing_unit = await _call_tool_error(
                session,
                "preview_unit_path",
                {"unit_id": 999999, "targets": [{"target_x": 1, "target_y": 1}]},
            )
            assert err_missing_unit.code == "UNIT_NOT_FOUND"


# =============================================================================
# 4. 真实 MCP 协议入口：模拟 LIVE（SQLite IPC）与 AI 回合门控
# =============================================================================


@pytest.mark.asyncio
async def test_mcp_stdio_simulated_live_preview_unit_path_and_ai_turn_gate(tmp_path: Path) -> None:
    """验证模拟 LIVE 下原生 NATIVE 保留、Python 估算合并及 AI 回合锁定门控。"""
    db_path = tmp_path / "m4p1_live_bridge.db"
    async with SimulatedLuaWorkerProcess(
        db_path=db_path,
        poll_interval=0.01,
        heartbeat_interval=0.05,
        auto_advance_delay=2.0,
    ):
        server_params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "civ5_agent_console.mcp_server",
                "serve",
                "--live-db",
                str(db_path),
                "--snapshots-dir",
                str(tmp_path),
                "--rpc-timeout",
                "5.0",
                "--transport",
                "stdio",
                "--log-level",
                "WARNING",
            ],
            env=_subprocess_env(),
            cwd=str(REPO_ROOT),
        )

        async with stdio_client(server_params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                # 1. 常规有移动力单位 101（origin=(14,18)）：
                #    原地(NATIVE)、黑雾(NATIVE)、越界(NATIVE)、已探明非原地(PYTHON_ESTIMATE)
                raw_live = await _call_tool_ok(
                    session,
                    "preview_unit_path",
                    {
                        "unit_id": 101,
                        "targets": [
                            {"target_x": 14, "target_y": 18, "label": "origin"},
                            {"target_x": 16, "target_y": 20, "label": "fog_tile"},
                            {"target_x": 5, "target_y": 5, "label": "unexplored"},
                            {"target_x": -1, "target_y": 0, "label": "oob"},
                        ],
                    },
                )
                assert "unit_movement_profile" not in raw_live
                assert all("target_known" not in item for item in raw_live["results"])

                dto_live = PreviewUnitPathResultDTO.model_validate(raw_live)
                by_label = {r.label: r for r in dto_live.results}

                assert by_label["origin"].reachability == "REACHABLE"
                assert by_label["origin"].estimated_turns == 0
                assert by_label["origin"].sources.reachability == "NATIVE"
                assert by_label["origin"].sources.estimated_turns == "NATIVE"

                assert by_label["unexplored"].destination_visibility == "UNEXPLORED"
                assert by_label["unexplored"].reachability == "UNKNOWN"
                assert by_label["unexplored"].sources.reachability == "NATIVE"

                assert by_label["oob"].destination_visibility == "UNEXPLORED"
                assert by_label["oob"].reachability == "UNREACHABLE"
                assert by_label["oob"].sources.reachability == "NATIVE"

                # 已探明迷雾目标 (16,20) 因中间未探索边界应由 Python 估算为 UNKNOWN 或 UNREACHABLE
                assert by_label["fog_tile"].destination_visibility == "REVEALED_FOG"
                assert by_label["fog_tile"].sources.reachability == "PYTHON_ESTIMATE"

                # 2. 零移动力单位 102：保留原生 turn1_end=(14,18) 且 sources.turn1_end == "NATIVE"
                dto_zero = PreviewUnitPathResultDTO.model_validate(
                    await _call_tool_ok(
                        session,
                        "preview_unit_path",
                        {
                            "unit_id": 102,
                            "targets": [{"target_x": 16, "target_y": 20, "label": "zero_moves"}],
                        },
                    )
                )
                assert dto_zero.moves_left == 0.0
                r_zero = dto_zero.results[0]
                assert r_zero.turn1_end is not None and (r_zero.turn1_end.x, r_zero.turn1_end.y) == (14, 18)
                assert r_zero.sources.turn1_end == "NATIVE"

                # 3. 触发 end_turn 进入 AI 回合，验证 LIVE 下 preview_unit_path 遭 AI_TURN_LOCKED 拒绝
                confirm_et = ConfirmRequiredDTO.model_validate(
                    await _call_tool_ok(session, "end_turn", {"auto_skip_ready_units": True})
                )
                et_res = await _call_tool_ok(
                    session,
                    "end_turn",
                    {"auto_skip_ready_units": True, "confirm_token": confirm_et.confirm_token},
                )
                assert et_res["status"] == "WAITING_NEXT_TURN"

                ai_err = await _call_tool_error(
                    session,
                    "preview_unit_path",
                    {
                        "unit_id": 101,
                        "targets": [{"target_x": 14, "target_y": 18, "label": "during_ai"}],
                    },
                )
                assert ai_err.code == "AI_TURN_LOCKED"


# =============================================================================
# 5. LIVE 分页拉取全量 `get_explored_map` 合并测试
# =============================================================================


@pytest.mark.asyncio
async def test_live_runtime_paginated_explored_map_merge(tmp_path: Path) -> None:
    """验证 LIVE 运行时在 `explored_map_max_page_size=1` 下能正确翻页拼齐全部已探索格并规划路径。"""
    db_path = tmp_path / "m4p1_paginated.db"
    # 使用假 IPC 桩精确构造多页地图与相邻路径，验证分页循环与合并器
    class _PaginatedFakeIpc:
        def __init__(self) -> None:
            self.db_path = db_path
            self.explored_pages_requested: list[int] = []
            self._tiles = [
                {
                    "x": 2,
                    "y": 2,
                    "visibility": "VISIBLE",
                    "terrain": "TERRAIN_GRASS",
                    "is_hills": False,
                    "is_mountain": False,
                    "is_water": False,
                    "is_lake": False,
                    "has_river": False,
                    "river_edges": [],
                    "owner_id": 0,
                },
                {
                    "x": 3,
                    "y": 2,
                    "visibility": "VISIBLE",
                    "terrain": "TERRAIN_GRASS",
                    "is_hills": False,
                    "is_mountain": False,
                    "is_water": False,
                    "is_lake": False,
                    "has_river": False,
                    "river_edges": [],
                    "owner_id": 0,
                },
                {
                    "x": 4,
                    "y": 2,
                    "visibility": "REVEALED_FOG",
                    "terrain": "TERRAIN_GRASS",
                    "is_hills": False,
                    "is_mountain": False,
                    "is_water": False,
                    "is_lake": False,
                    "has_river": False,
                    "river_edges": [],
                    "owner_id": 0,
                },
            ]

        async def send_request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            params = params or {}
            if method == "preview_unit_path":
                return {
                    "unit_id": 501,
                    "origin_x": 2,
                    "origin_y": 2,
                    "moves_left": 2.0,
                    "max_moves": 2.0,
                    "ignore_friendly_blocking": True,
                    "unit_movement_profile": {
                        "unit_type": "UNIT_WARRIOR",
                        "domain": "LAND",
                        "is_combat_unit": True,
                        "move_denominator": 60,
                        "raw_moves_left": 120,
                        "raw_max_moves": 120,
                        "active_promotions": {},
                        "adjacent_step_legality": {},
                    },
                    "results": [
                        {
                            "target_x": 4,
                            "target_y": 2,
                            "label": "two_steps_east",
                            "destination_visibility": "REVEALED_FOG",
                            "reachability": "UNKNOWN",
                            "waypoints": {},
                            "blocked_reason": "NATIVE_PATHFINDER_UNAVAILABLE",
                            "sources": {
                                "reachability": "UNKNOWN",
                                "next_step": "UNKNOWN",
                                "turn1_end": "UNKNOWN",
                                "estimated_turns": "UNKNOWN",
                                "waypoints": "UNKNOWN",
                            },
                        }
                    ],
                }
            if method == "get_game_metadata":
                return {
                    "game_speed": "GAMESPEED_STANDARD",
                    "handicap": "HANDICAP_PRINCE",
                    "current_era": "ERA_ANCIENT",
                    "current_era_id": 0,
                    "current_turn": 10,
                    "max_turns": 500,
                    "map_width": 10,
                    "map_height": 6,
                    "is_wrap_x": False,
                    "is_wrap_y": False,
                    "enabled_victories": [],
                    "civ_type": "CIVILIZATION_CHINA",
                    "civ_name": "中国",
                    "leader_type": "LEADER_WU_ZETIAN",
                    "leader_name": "武则天",
                    "civ_traits": [],
                }
            if method == "get_explored_map":
                page = int(params["page"])
                page_size = int(params["page_size"])
                self.explored_pages_requested.append(page)
                start = (page - 1) * page_size
                end = start + page_size
                total = len(self._tiles)
                total_pages = (total + page_size - 1) // page_size
                return {
                    "map_width": 10,
                    "map_height": 6,
                    "total_plots": 60,
                    "revealed_total": total,
                    "matched_total": total,
                    "page": page,
                    "page_size": page_size,
                    "total_pages": total_pages,
                    "has_more": end < total,
                    "tiles": self._tiles[start:end],
                }
            if method == "get_research_options":
                return {
                    "current_research": None,
                    "science_per_turn": 5,
                    "researched_techs": ["TECH_AGRICULTURE"],
                    "available_techs": [],
                }
            raise AssertionError(f"未预期 RPC 方法: {method}")

    cfg = McpServerConfig.from_env_and_args(
        cli_overrides={
            "live_db_path": str(db_path),
            "explored_map_max_page_size": 1,
        },
        env={},
    )
    fake_ipc = _PaginatedFakeIpc()
    runtime = Civ5BridgeRuntime(cfg, ipc_client=fake_ipc)  # type: ignore[arg-type]

    res = await runtime.preview_unit_path(
        unit_id=501,
        targets=[{"target_x": 4, "target_y": 2, "label": "two_steps_east"}],
    )
    assert fake_ipc.explored_pages_requested == [1, 2, 3]
    assert len(res.results) == 1
    item = res.results[0]
    assert item.reachability == "REACHABLE"
    assert item.estimated_turns == 1
    assert item.next_step is not None and (item.next_step.x, item.next_step.y) == (3, 2)
    assert item.turn1_end is not None and (item.turn1_end.x, item.turn1_end.y) == (4, 2)
    assert [(wp.x, wp.y, wp.turn) for wp in item.waypoints] == [(3, 2, 1), (4, 2, 1)]
    assert item.sources.reachability == "PYTHON_ESTIMATE"
    assert item.sources.waypoints == "PYTHON_ESTIMATE"

    # 页数超过 100 仍读到路线所需的最后一格。可见地图内容相同，旧 Mod 误传的迷雾实时字段改变。
    fake_ipc._tiles[1:1] = [
        {"x": x, "y": y, "visibility": "VISIBLE", "terrain": "TERRAIN_GRASS"}
        for y in range(6) for x in range(20) if (x, y) not in {(2, 2), (3, 2), (4, 2)}
    ][:98]
    fake_ipc._tiles[-1].update(
        feature="FEATURE_ICE",
        city={"city_id": "1:3", "owner_id": 1, "is_hostile": True, "in_fog": True},
        is_route_pillaged=True,
    )
    fake_ipc.explored_pages_requested.clear()
    original_request = fake_ipc.send_request
    truncated = False
    researched_techs = ["TECH_AGRICULTURE"]

    async def more_pages(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """用 20×6 地图复现长分页、迷雾污染及中途停止。"""
        result = await original_request(method, params)
        if method == "preview_unit_path":
            # 引擎邻格查询受隐藏状态变化影响时，仍只能依据可见字段规划。
            result["unit_movement_profile"]["adjacent_step_legality"] = [
                {"x": 3, "y": 2, "can_move_through": False, "has_visible_enemy": False}
            ]
        if method in ("get_game_metadata", "get_explored_map"):
            result["map_width"] = 20
        if method == "get_explored_map":
            assert params is not None and params["for_path_preview"] is True
            result["total_plots"] = 120
            if truncated and result["page"] == 2:
                result["has_more"] = False
        if method == "get_research_options":
            result["researched_techs"] = researched_techs
        return result

    fake_ipc.send_request = more_pages
    repeated = await runtime.preview_unit_path(
        unit_id=501, targets=[{"target_x": 4, "target_y": 2, "label": "two_steps_east"}]
    )
    assert repeated.model_dump() == res.model_dump()
    assert fake_ipc.explored_pages_requested == list(range(1, 102))

    truncated = True
    incomplete = await runtime.preview_unit_path(
        unit_id=501, targets=[{"target_x": 4, "target_y": 2, "label": "two_steps_east"}]
    )
    assert incomplete.results[0].reachability == "UNKNOWN"
    assert incomplete.results[0].destination_visibility == "REVEALED_FOG"
    assert incomplete.results[0].waypoints == []
    assert incomplete.results[0].blocked_reason == "INCOMPLETE_EXPLORED_MAP"

    # 原版 BNW 实机中通用接口回报 false，但光学允许陆军登船，天文学允许进入远洋。
    truncated = False
    fake_ipc._tiles[-1].update(terrain="TERRAIN_COAST", is_water=True)
    queries = {"unit_id": 501, "targets": [{"target_x": 4, "target_y": 2, "label": "two_steps_east"}]}
    assert (await runtime.preview_unit_path(**queries)).results[0].blocked_reason == "CANNOT_EMBARK"
    researched_techs.append("TECH_OPTICS")
    assert (await runtime.preview_unit_path(**queries)).results[0].reachability == "REACHABLE"
    fake_ipc._tiles[-1]["terrain"] = "TERRAIN_OCEAN"
    assert (await runtime.preview_unit_path(**queries)).results[0].blocked_reason == "CANNOT_ENTER_OCEAN"
    researched_techs.append("TECH_ASTRONOMY")
    assert (await runtime.preview_unit_path(**queries)).results[0].reachability == "REACHABLE"
