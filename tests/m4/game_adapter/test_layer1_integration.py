"""S2-T2：通过真实 civ5-mcp MOCK stdio 子进程验证 Layer 1 感知闭环。"""

from __future__ import annotations

import asyncio
from base64 import b64encode
from collections.abc import Mapping, Sequence, Set
import ctypes
from ctypes import wintypes
from dataclasses import fields, is_dataclass
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import time
import uuid

import mcp.client.stdio as stdio_client
from PIL import Image, ImageChops
from pydantic import BaseModel
import pytest

from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig, StdioTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.digest import (
    build_unit_survival_snapshot,
)
from civ5_agent_console.orchestrator.game_adapter.hex_geometry import (
    build_viewport, hex_center,
)
from civ5_agent_console.orchestrator.game_adapter.map_legend import (
    build_static_legend_prompt, get_visual_spec,
)
from civ5_agent_console.orchestrator.game_adapter.map_renderer import TacticalOverlayInput
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionManager
from civ5_agent_console.orchestrator.game_adapter.perception import (
    LocalMapResult, PerceptionService, PerceptionServiceConfig,
)
from civ5_agent_console.orchestrator.game_adapter.protocol import McpOutcomeKind
from civ5_agent_console.orchestrator.ports import (
    GameAdapterFaultError, MediaAssetStorePort,
)
from civ5_agent_console.schemas import (
    BridgeStatusDTO, CityStatesOverviewDTO, EmpireIntelDTO, ExploredMapDTO,
    GameMetadataDTO, NotificationsDTO, TurnOverviewDTO,
)
from civ5_agent_console.schemas.orchestrator import (
    ImageRefDTO, MapViewportSpecDTO, ShortCodeEntryDTO, TacticalOverlayEnum as Layer,
)


ROOT = Path(__file__).resolve().parents[3]
SNAPSHOTS = ROOT / "data" / "snapshots"
TURN45 = SNAPSHOTS / "default_turn45_ambush.json"
TURN2 = SNAPSHOTS / "turn2_live_smoke_mcp_20261203_132147.json"
EXPECTED_TOOLS = {
    "get_bridge_status": BridgeStatusDTO,
    "get_turn_overview": TurnOverviewDTO,
    "get_empire_intel": EmpireIntelDTO,
    "get_game_metadata": GameMetadataDTO,
    "get_explored_map": ExploredMapDTO,
    "get_city_states_overview": CityStatesOverviewDTO,
    "get_notifications": NotificationsDTO,
}
HIDDEN_TOKENS = (
    "2:901", "2:902", "2:903", "HUN_HORSE_ARCHER", "HUN_BATTERING_RAM",
    "(17, 17)", "17,17", "(18, 18)", "18,18", "(17, 19)", "17,19",
)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
ERROR_NO_MORE_FILES = 18


class _ProcessEntry32W(ctypes.Structure):
    """定义 Toolhelp 进程快照条目，用于检查真实 MCP 进程的后代退出状态。"""

    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
    ]


class _DiskAssetStore:
    """把测试图像与 JSON 元数据隔离写入临时目录，并通过读盘模拟资产端口。"""

    def __init__(self, root: Path) -> None:
        """创建临时资产目录；每次写入使用全新 UUID 以保留历史引用。"""
        self.root = root / "assets"
        self.root.mkdir(parents=True, exist_ok=True)

    async def put_png(
        self, game_id: str, turn_number: int, png_bytes: bytes,
        viewport: MapViewportSpecDTO, short_codes: list[ShortCodeEntryDTO],
    ) -> ImageRefDTO:
        """写入 PNG 和完整关联元数据，并返回与磁盘对象相互独立的轻量引用。"""
        image_id = uuid.uuid4().hex
        digest = hashlib.sha256(png_bytes).hexdigest()
        (self.root / f"{image_id}.png").write_bytes(png_bytes)
        data = {
            "image_ref_id": image_id, "game_id": game_id, "turn_number": turn_number,
            "viewport": viewport.model_dump(mode="json"), "sha256": digest,
            "byte_size": len(png_bytes), "created_at_iso": "2026-12-14T00:00:00+00:00",
            "short_codes": [item.model_dump(mode="json") for item in short_codes],
        }
        self._meta_path(image_id).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return ImageRefDTO.model_validate({key: value for key, value in data.items() if key != "short_codes"})

    def resolve_local_path(self, image_ref_id: str) -> Path:
        """同步解析引用对应的 PNG 路径，缺失引用时由文件系统明确报错。"""
        return self.root / f"{image_ref_id}.png"

    async def get_asset_meta(
        self, image_ref_id: str,
    ) -> tuple[ImageRefDTO, list[ShortCodeEntryDTO]]:
        """每次从 JSON 重建全新 DTO，验证调用方改动不会污染落盘快照。"""
        data = json.loads(self._meta_path(image_ref_id).read_text(encoding="utf-8"))
        entries = [ShortCodeEntryDTO.model_validate(item) for item in data.pop("short_codes")]
        return ImageRefDTO.model_validate(data), entries

    async def list_turn_assets(self, game_id: str, turn_number: int) -> list[ImageRefDTO]:
        """扫描临时元数据并按对局及回合精确筛选引用。"""
        refs = []
        for path in sorted(self.root.glob("*.meta.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["game_id"] == game_id and data["turn_number"] == turn_number:
                refs.append(ImageRefDTO.model_validate({key: value for key, value in data.items()
                                                        if key != "short_codes"}))
        return refs

    def _meta_path(self, image_ref_id: str) -> Path:
        """集中构造引用元数据路径，避免各读写操作的后缀不一致。"""
        return self.root / f"{image_ref_id}.meta.json"


class _RecordingMcpSession:
    """透明代理真实 MCP 会话，仅记录调用参数、真实结果类别和模型摘要。"""

    def __init__(self, inner: McpSessionManager) -> None:
        """保留真实会话对象，不在代理中构造或替换任何工具响应。"""
        self.inner = inner
        self.calls: list[tuple[str, dict, McpOutcomeKind, object]] = []

    @property
    def state(self):
        """暴露真实会话状态，便于断言 MOCK stdio 已完成握手。"""
        return self.inner.state

    async def call_tool(self, tool_name: str, arguments: dict | None = None, **kwargs):
        """原样转发真实工具调用，并在得到真实结果后追加可审计轨迹。"""
        args = dict(arguments or {})
        outcome = await self.inner.call_tool(tool_name, args, **kwargs)
        model = outcome.model
        summary = (model.model_dump(mode="json", exclude_unset=True)
                   if isinstance(model, BaseModel) else model)
        self.calls.append((tool_name, args, outcome.kind, summary))
        return outcome

    async def aclose(self) -> None:
        """透明转发关闭操作，保证真实 MCP 进程由原会话管理器回收。"""
        await self.inner.aclose()


def _process_tree_pids(root_pid: int) -> set[int]:
    """通过 Windows Toolhelp 快照收集真实 MCP 根 PID 及其所有当前后代。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry, parents = _ProcessEntry32W(), {}
        entry.dwSize = ctypes.sizeof(entry)
        found = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            found = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        error = ctypes.get_last_error()
        if error != ERROR_NO_MORE_FILES:
            raise ctypes.WinError(error)
        assert root_pid in parents, f"关闭前的进程快照中缺少 MCP 根 PID：{root_pid}"
        result = {root_pid}
        while True:
            expanded = result | {pid for pid, parent in parents.items() if parent in result}
            if expanded == result:
                return result
            result = expanded
    finally:
        kernel.CloseHandle(snapshot)


def _process_is_alive(pid: int) -> bool:
    """用 Windows 同步句柄确认指定进程仍在运行，拒绝访问错误不视作退出。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
    if not handle:
        code = ctypes.get_last_error()
        if code == 87:
            return False
        raise ctypes.WinError(code)
    try:
        result = kernel.WaitForSingleObject(handle, 0)
        if result == 0:
            return False
        if result == 0x102:
            return True
        raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


async def _assert_process_tree_exited(pids: set[int]) -> None:
    """以单调时钟最多等待 15 秒，每 30 毫秒确认采集 PID 均已自然退出。"""
    deadline = time.monotonic() + 15.0
    alive = sorted(pid for pid in pids if _process_is_alive(pid))
    while alive and time.monotonic() < deadline:
        await asyncio.sleep(0.03)
        alive = sorted(pid for pid in pids if _process_is_alive(pid))
    assert not alive, f"进程树中仍有存活 PID：{alive}"


def _snapshot_inventory() -> tuple[set[str], set[str], set[str]]:
    """完整记录可访问文件、目录和遍历错误，检测新增残留及权限变化。"""
    root = ROOT / "data"
    files, directories, errors = set(), {"."}, set()

    def record_error(error: OSError) -> None:
        """保留无法访问路径，避免权限错误被误判为目录不存在。"""
        errors.add(os.path.normcase(os.path.abspath(error.filename or str(root))))

    for current, names, filenames in os.walk(root, onerror=record_error):
        base = Path(current)
        directories.update(str((base / name).relative_to(root)) for name in names)
        files.update(str((base / name).relative_to(root)) for name in filenames)
    return files, directories, errors


def _tile_snapshot(cache) -> dict:
    """复制已提交地块的完整字段，防止后续原地变更污染对照。"""
    return {coord: tile.model_dump(mode="json") for coord, tile in cache.tiles.items()}


STALE_IMPROVEMENT = "STALE_IMPROVEMENT_SENTINEL"


def _prepare_refresh(service, rects) -> tuple[dict, list]:
    """保留独立快照，并在每个刷新分段内污染一格，防止空操作通过对账。"""
    before = _tile_snapshot(service.cache)
    stale_coords = []
    for x1, y1, x2, y2 in rects:
        coord = next((x, y) for x, y in before if x1 <= x <= x2 and y1 <= y <= y2)
        assert before[coord]["improvement"] != STALE_IMPROVEMENT
        # 公开缓存是深拷贝，必须在服务持有的地块上模拟过期状态。
        service._cache.tiles[coord].improvement = STALE_IMPROVEMENT
        assert service.cache.tiles[coord].improvement == STALE_IMPROVEMENT
        stale_coords.append(coord)
    return before, stale_coords


def _assert_refresh(prepared, cache, pages, rects) -> None:
    """以真实响应逐格核对刷新窗口，并验证窗口外缓存完全不变。"""
    before, stale_coords = prepared

    def inside(coord):
        """判断坐标是否落在本次任一闭区间内。"""
        return any(x1 <= coord[0] <= x2 and y1 <= coord[1] <= y2
                   for x1, y1, x2, y2 in rects)

    after = _tile_snapshot(cache)
    assert {k: v for k, v in before.items() if not inside(k)} == {
        k: v for k, v in after.items() if not inside(k)}
    expected = {}
    for _, page in pages:
        for tile in page.tiles:
            coord = (tile.x, tile.y)
            assert coord not in expected and inside(coord)
            payload = tile.model_dump(mode="json")
            if tile.visibility == "REVEALED_FOG":
                payload.update(friendly_unit_id=None, friendly_units=None,
                               enemy_unit=None, enemy_units=None)
            else:
                # 可见格仍须剔除阵亡敌军，并隐藏敌军的归属名称。
                primary = payload["enemy_unit"]
                if primary is not None:
                    if primary["enemy_killed"]:
                        payload["enemy_unit"] = None
                    else:
                        primary["owner_name"] = ""
                stack = payload["enemy_units"]
                if stack is not None:
                    payload["enemy_units"] = [
                        {**unit, "owner_name": ""} for unit in stack if not unit["enemy_killed"]
                    ]
            expected[coord] = payload
    for coord in stale_coords:
        assert expected[coord]["improvement"] != STALE_IMPROVEMENT
        assert after[coord] == expected[coord]
    assert {k: v for k, v in after.items() if inside(k)} == expected


def _assert_safe_codes(entries, cache, hidden_coords=()) -> None:
    """按实体类型、标识、坐标和短码核查迷雾及隐藏敌军。"""
    for entry in entries:
        item = entry if isinstance(entry, ShortCodeEntryDTO) else ShortCodeEntryDTO.model_validate(entry)
        assert (item.x, item.y) not in hidden_coords
        assert not any(token in item.entity_id or token in item.display_name for token in HIDDEN_TOKENS)
        tile = cache.tiles.get((item.x, item.y))
        if tile is not None and tile.visibility == "REVEALED_FOG":
            assert item.entity_kind.value not in ("OUR_UNIT", "ENEMY_UNIT")
            assert not item.short_code.startswith(("U", "E"))
    for tile in cache.tiles.values():
        if tile.visibility == "REVEALED_FOG":
            assert tile.friendly_unit_id is None and not tile.friendly_units
            assert tile.enemy_unit is None and not tile.enemy_units


async def _assert_asset(assets, ref, entries) -> tuple[str, dict]:
    """逐项核对图像、尺寸、元数据以及精确的短码列表。"""
    data = assets.resolve_local_path(ref.image_ref_id).read_bytes()
    meta = json.loads(assets._meta_path(ref.image_ref_id).read_text(encoding="utf-8"))
    disk_ref, disk_entries = await assets.get_asset_meta(ref.image_ref_id)
    assert disk_ref == ref and disk_entries == entries
    assert meta["short_codes"] == [entry.model_dump(mode="json") for entry in entries]
    assert meta["viewport"] == ref.viewport.model_dump(mode="json")
    assert meta["sha256"] == ref.sha256 == hashlib.sha256(data).hexdigest()
    assert meta["byte_size"] == len(data)
    with Image.open(assets.resolve_local_path(ref.image_ref_id)) as image:
        image.load()
        assert image.size == (ref.viewport.width_px, ref.viewport.height_px)
    return hashlib.sha256(data).hexdigest(), meta


def _contains_forbidden_payload(value: object) -> bool:
    """递归判断公开 DTO/JSON 是否意外携带二进制、data URL 或 PNG Base64。"""
    visited: set[int] = set()

    def scan(item: object) -> bool:
        """检查当前节点及全部子节点，并跳过已扫描的循环引用。"""
        if isinstance(item, (bytes, bytearray, memoryview)):
            return True
        if isinstance(item, str):
            return "data:image/" in item.casefold() or "iVBORw0KGgo" in item
        if id(item) in visited:
            return False
        visited.add(id(item))
        # 直接遍历模型，避免序列化器先于循环检测递归展开对象。
        if isinstance(item, BaseModel):
            if any(scan(getattr(item, name, None)) for name in type(item).model_fields) or scan(item.model_extra):
                return True
        if is_dataclass(item) and not isinstance(item, type):
            if any(scan(getattr(item, field.name)) for field in fields(item)):
                return True
        if isinstance(item, Mapping) and any(scan(key) or scan(child) for key, child in item.items()):
            return True
        if isinstance(item, (Sequence, Set)) and any(scan(child) for child in item):
            return True
        if hasattr(item, "__dict__") and not isinstance(item, type):
            return scan(vars(item))
        return False

    return scan(value)


def test_forbidden_payload_scan() -> None:
    """用真实的一像素 PNG 验证内嵌字符串、映射键和二进制载荷均可检出。"""
    buffer = BytesIO()
    with Image.new("RGB", (1, 1)) as image:
        image.save(buffer, format="PNG")
    png = buffer.getvalue()
    encoded = b64encode(png).decode("ascii")
    assert _contains_forbidden_payload(f"前缀 {encoded} 后缀")
    assert _contains_forbidden_payload(f"![](DaTa:ImAgE/png;base64,{encoded})")
    assert _contains_forbidden_payload(f"![](DaTa:ImAgE/png;base64,{encoded[11:]})")
    assert _contains_forbidden_payload({encoded: "普通值"})
    for binary in (png, bytearray(png), memoryview(png)):
        assert _contains_forbidden_payload(({"载荷": [binary]},))
    assert not _contains_forbidden_payload({"本地图片引用": {"一像素.png"}})

    class PreviewResult(LocalMapResult):
        """模拟在声明字段之外附带预览图的局部结果。"""

    result = PreviewResult(ImageRefDTO(image_ref_id="png", game_id="mock", turn_number=1,
                                       viewport=MapViewportSpecDTO()), [], "局部地图")
    result.parent = result
    assert not _contains_forbidden_payload(result)
    for preview in (f"data:image/png;base64,{encoded}", encoded, f"data:image/png;base64,{encoded[11:]}"):
        result.preview = preview
        assert _contains_forbidden_payload(result)


def _page_trace(calls: list[tuple[str, dict, McpOutcomeKind, object]]) -> list[tuple[dict, ExploredMapDTO]]:
    """提取真实地图分页轨迹并重新校验代理记录的 JSON 摘要模型。"""
    return [(args, ExploredMapDTO.model_validate(summary))
            for name, args, kind, summary in calls if name == "get_explored_map" and kind is McpOutcomeKind.OK]


def _assert_pagination(pages, expected_total: int, page_size: int, rect=None) -> None:
    """逐页核对真实请求参数、连续页码、has_more 与唯一坐标数总量。"""
    assert pages
    all_coords = []
    for index, (args, data) in enumerate(pages, 1):
        assert args["page"] == index and args["page_size"] == page_size
        assert args["only_visible"] is False
        if rect is not None:
            assert tuple(args[key] for key in ("x1", "y1", "x2", "y2")) == rect
        assert data.page == index and data.page_size == page_size
        assert data.has_more is (index < len(pages))
        all_coords.extend((tile.x, tile.y) for tile in data.tiles)
    assert len(all_coords) == len(set(all_coords)) == expected_total
    assert pages[-1][1].matched_total == expected_total


def _assert_hidden_clear(texts: list[str]) -> None:
    """检查所有公开文本与资产 JSON 不含指定隐藏敌军身份及坐标。"""
    for token in HIDDEN_TOKENS:
        assert all(token not in text for text in texts), token


def _response_model(calls, tool_name: str):
    """从透明代理取得唯一成功响应，保留字段是否披露的区别。"""
    responses = [payload for name, _, kind, payload in calls
                 if name == tool_name and kind is McpOutcomeKind.OK]
    assert len(responses) == 1, tool_name
    return EXPECTED_TOOLS[tool_name].model_validate(responses[0])


def _assert_scalar_digest(context, calls, enemy_count: int) -> TurnOverviewDTO:
    """逐项用真实 MCP 响应对账摘要，并核对公开短码表里的可见敌军。"""
    overview = _response_model(calls, "get_turn_overview")
    intel = _response_model(calls, "get_empire_intel")
    metadata = _response_model(calls, "get_game_metadata")
    city_states = _response_model(calls, "get_city_states_overview")
    notifications = _response_model(calls, "get_notifications")
    scalar, separator, description = context.scalar_digest.partition("\n\n")
    assert separator and description
    expected = [
        f"回合 {overview.turn_number}｜玩家 {overview.active_player_id}｜文明 {overview.player_civ}",
        f"速度 {metadata.game_speed}｜难度 {metadata.handicap}｜时代 {metadata.current_era}",
        f"地图 {metadata.map_width}×{metadata.map_height}",
        f"卷绕 X={metadata.is_wrap_x} Y={metadata.is_wrap_y}",
    ]
    status = overview.end_turn_status
    if status is not None:
        state = "可结束" if status.can_end_turn_now else "受阻"
        expected.append(f"回合结束：{state}（{status.blocking_type_name}）")

    economy = intel.economy.model_dump(exclude_unset=True) if intel.economy is not None else {}
    for key in ("gold", "gold_per_turn", "science_per_turn", "culture_per_turn",
                "faith_per_turn", "faith_total", "happiness"):
        value = economy.get(key, overview.yields.get(key))
        expected.append(f"{key}：{value if type(value) in (int, float) else '未知'}")
    for key in ("strategic_resources", "luxury_resources"):
        resources = economy.get(key)
        value = ", ".join(f"{name}={amount}" for name, amount in sorted(resources.items())) if resources else "无"
        expected.append(f"{key}：{value if key in economy else '未知'}")

    expected.append("我方城市：")
    expected.extend(f"城市 {city.city_id} {city.name} 人口{city.pop} "
                    f"生产{city.current_production} ({city.x},{city.y})"
                    for city in overview.our_cities)
    expected.append("我方单位：")
    expected.extend(f"单位 {unit.unit_id} {unit.unit_type} HP{unit.hp}/{unit.max_hp} "
                    f"({unit.x},{unit.y}) 可行动{unit.can_act}"
                    for unit in overview.our_units)

    assert len(city_states.city_states) == city_states.met_city_state_count == 2
    assert notifications.count == len(notifications.notifications) == 1
    expected.append("城邦：")
    for city_state in city_states.city_states:
        ally_name = city_state.ally_name or ""
        if city_state.ally_is_unmet or ally_name.strip().upper() == "UNMET":
            ally = "未遇文明"
        elif city_state.ally_player_id < 0:
            ally = "无盟友"
        else:
            ally = ally_name or "盟友"
        expected.append(f"城邦 {city_state.player_id} {city_state.name} 影响力{city_state.influence} 盟友{ally}")
    expected.append("通知：")
    expected.extend(f"通知 {' '.join(note.type_name.split())} {' '.join(note.summary.split())} "
                    f"{' '.join(note.message.split())}" for note in notifications.notifications)

    enemies = {f"{unit.enemy_id}:{unit.unit_type.removeprefix('UNIT_')}": (unit.owner_id, unit.x, unit.y)
               for unit in overview.visible_enemies
               if not unit.enemy_killed}
    assert len(enemies) == enemy_count
    expected.append(f"可见敌军数量 {enemy_count}，已探索非己方城市数量 {len(overview.visible_enemy_cities)}")
    assert sorted(scalar.splitlines()) == sorted(expected)

    enemy_codes = [entry for entry in context.short_codes if entry.entity_kind.value == "ENEMY_UNIT"]
    assert len(enemy_codes) == len({entry.short_code for entry in enemy_codes}) == enemy_count
    assert {entry.entity_id: (entry.owner_player_id, entry.x, entry.y) for entry in enemy_codes} == enemies
    assert all(entry.short_code.startswith("E") and entry.short_code[1:].isdigit() for entry in enemy_codes)
    enemy_rows = [line.split("|")[1:-1] for line in context.short_code_table_md.splitlines()
                  if line.startswith("| ") and " | ENEMY_UNIT | " in line]
    assert sorted((row[0].strip(), row[2].strip(), row[-1].strip()) for row in enemy_rows) == sorted(
        (entry.short_code, entry.entity_id, f"{entry.x},{entry.y}") for entry in enemy_codes
    )
    return overview


def _assert_overview_description(context, view, layers, codes) -> None:
    """按全景几何、请求图层和实际落盘短码独立核对摘要的动态说明段。"""
    lines = context.scalar_digest.partition("\n\n")[2].splitlines()
    drawn = [layer.value for layer in Layer if layer in layers and layer != Layer.FOCUS_TARGETS]
    absent = [layer.value for layer in Layer if layer not in layers]
    assert lines[:9] == [
        f"单图动态说明 全景，中心 {view.center}，半径 {view.radius}，缩放 {view.zoom_scale:g}，"
        f"画布 {view.width_px}x{view.height_px} 像素，规范 {get_visual_spec().version}",
        f"展开坐标区间 {view.unwrapped_bounds}",
        f"归一化合法区间 {list(view.canonical_rects)}",
        f"卷绕状态 X={'开启' if view.geometry.is_wrap_x else '关闭'}，"
        f"Y={'开启' if view.geometry.is_wrap_y else '关闭'}；未跨接缝拆段",
        "已绘制 " + "、".join(drawn),
        f"已请求但空层 {Layer.FOCUS_TARGETS.value}（未提供对应战术叠加输入数据）",
        "未请求 " + "、".join(absent),
        "迷雾安全注记 本图仅含经视野白名单过滤后的公开实体，即使 BORDER_AND_FOG 未启用亦不披露 REVEALED_FOG 迷雾隐藏单位或旧短码。",
        "本图局部短码清单",
    ]
    assert sorted(lines[9:-3]) == sorted(
        f"{entry.short_code} | {entry.entity_kind.value} | {entry.entity_id} | "
        f"{entry.display_name or '无名称'} | ({entry.x}, {entry.y})" for entry in codes
    )
    assert lines[-3:] == [
        "高亮焦点坐标 无", "高亮焦点短码 无",
        "缺失数据与降级说明 地块单位摘要未披露生命上限，未绘制单位比例血条",
    ]


@pytest.fixture
async def stdio_processes(monkeypatch):
    """捕获 SDK 创建的真实 stdio 子进程，并在失败时仅作有界兜底回收。"""
    processes = []
    kills = []
    original_kill = stdio_client._terminate_process_tree

    async def count_kill(process):
        """透明记录 SDK 强杀分支，并保持原有行为。"""
        kills.append(process.pid)
        return await original_kill(process)

    monkeypatch.setattr(stdio_client, "_terminate_process_tree", count_kill)
    original = stdio_client._create_platform_compatible_process

    async def capture(*args, **kwargs):
        """保留 SDK 原始启动逻辑并记录返回的进程对象。"""
        process = await original(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(stdio_client, "_create_platform_compatible_process", capture)
    yield processes, kills
    for process in processes:
        if process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), 2)
            except TimeoutError:
                # 仅异常路径兜底，正常路径必须先通过自然退出断言。
                process.kill()
                await asyncio.wait_for(process.wait(), 5)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("snapshot", "border", "turn", "revealed", "friendly", "enemy", "center", "radius", "focus"),
    [
        (TURN45, True, 45, 17, 3, 1, (15, 18), 4, (14, 17)),
        (TURN45, False, 45, 17, 3, 1, (15, 18), 4, (14, 17)),
        (TURN2, True, 2, 68, 12, 2, (28, 13), 4, (27, 12)),
    ],
    ids=("turn45-border", "turn45-no-border", "turn2-border"),
)
async def test_real_mock_perception_end_to_end(
    tmp_path, stdio_processes, snapshot, border, turn, revealed, friendly, enemy, center, radius, focus,
):
    """真实 MOCK stdio 上验证分页、渲染资产、局部缓存、刷新、安全过滤及进程自然退出。"""
    snapshot_hash = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    data_before = _snapshot_inventory()
    manager = McpSessionManager(GameAdapterTransportConfig(
        stdio=StdioTransportConfig.for_civ5_mcp(
            mock_snapshot_path=snapshot, snapshots_dir=tmp_path / "snapshots",
            read_only=True, cwd=ROOT,
        )
    ))
    session = _RecordingMcpSession(manager)
    assets = _DiskAssetStore(tmp_path)
    assert isinstance(assets, MediaAssetStorePort)
    service = PerceptionService(
        session, assets,
        config=PerceptionServiceConfig(page_size=10),
    )
    processes, kills = stdio_processes
    process_pids: set[int] = set()
    close_completed = False
    try:
        status_outcome = await manager.call_tool("get_bridge_status", {"include_end_turn_status": True},
                                                  expected_model=BridgeStatusDTO)
        assert status_outcome.kind is McpOutcomeKind.OK
        runtime_mode = status_outcome.model.runtime_mode
        assert getattr(runtime_mode, "value", runtime_mode) == "MOCK"
        assert status_outcome.model.active_session_id == ""

        # 无显式局 ID 的此路径必须失败且不提交感知缓存。
        if turn == 45 and border:
            with pytest.raises(GameAdapterFaultError) as exc_info:
                await service.sync_turn_context()
            assert exc_info.value.fault.tool_name == "get_bridge_status"
            assert exc_info.value.fault.message == "缺少有效局标识"
            assert [name for name, _, _, _ in session.calls] == ["get_bridge_status"]
            assert service.cache is None
            session.calls.clear()

        layers = [Layer.SHORT_CODE_BADGES, Layer.BORDER_AND_FOG, Layer.FOCUS_TARGETS]
        if not border:
            layers.remove(Layer.BORDER_AND_FOG)
        service._config = PerceptionServiceConfig(
            page_size=10,
            overview_viewport=MapViewportSpecDTO(
                is_full_overview=True, overlays=layers, width_px=1920, height_px=1200,
            ),
        )
        context = await service.sync_turn_context(game_id_override=f"mock-turn-{turn}")
        hidden_coords = ((17, 17), (18, 18), (17, 19)) if turn == 45 else ()
        _assert_safe_codes(context.short_codes, service.cache, hidden_coords)
        overview_disk_codes = (await assets.get_asset_meta(context.overview_image_ref.image_ref_id))[1]
        _assert_safe_codes(overview_disk_codes, service.cache, hidden_coords)
        assert context.turn_number == turn
        assert len(context.survival_snapshot) == friendly
        assert all(isinstance(item, type(context.survival_snapshot[0])) for item in context.survival_snapshot)
        assert not _contains_forbidden_payload(context)

        calls = list(session.calls)
        assert {name for name, _, kind, _ in calls if kind is McpOutcomeKind.OK} >= set(EXPECTED_TOOLS)
        full_pages = _page_trace(calls)
        _assert_pagination(full_pages, revealed, 10)
        assert len(full_pages) == (2 if turn == 45 else 7)
        for name, _, kind, _ in calls:
            assert kind is McpOutcomeKind.OK, name

        raw_overview = _assert_scalar_digest(context, calls, enemy)
        expected_units = {unit.unit_id: unit for unit in raw_overview.our_units}
        assert {item.unit_id for item in context.survival_snapshot} == set(expected_units)
        assert len(context.survival_snapshot) == len(expected_units)
        for item in context.survival_snapshot:
            unit = expected_units[item.unit_id]
            entry = service.resolver.resolve_entity(f"{raw_overview.active_player_id}:{unit.unit_id}", expected_kind="UNIT")
            assert (item.short_code, item.unit_type, item.hp, item.max_hp, item.x, item.y, item.alive) == (
                entry.short_code if entry else "", unit.unit_type, unit.hp, unit.max_hp,
                unit.x, unit.y, unit.hp > 0)
        cache = service.cache
        assert cache is not None and len(cache.tiles) == revealed
        assert len(cache.overview.our_units) == friendly
        assert len(cache.overview.visible_enemies) == enemy
        assert len(build_unit_survival_snapshot(cache.overview, service.resolver)) == friendly
        if turn == 2:
            # Turn 2 故意让两方共享原生编号，并在一格叠放两支我军。
            assert any(unit.unit_id == 16385 for unit in cache.overview.our_units)
            assert any(str(unit.enemy_id) == "63:16385" for unit in cache.overview.visible_enemies)
            assert len([unit for unit in cache.overview.our_units if (unit.x, unit.y) == (28, 13)]) == 2
        if turn == 45:
            _assert_hidden_clear([
                context.scalar_digest, context.model_dump_json(),
                cache.overview.model_dump_json(), cache.intel.model_dump_json(),
                cache.city_states.model_dump_json(), cache.notifications.model_dump_json(),
                *(item.model_dump_json() for item in context.short_codes),
                *(item.model_dump_json() for item in context.survival_snapshot),
            ])
        assert service.get_static_legend_prompt() == build_static_legend_prompt()

        full_ref = context.overview_image_ref
        full_path = assets.resolve_local_path(full_ref.image_ref_id)
        assert full_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(full_path) as image:
            image.verify()
        with Image.open(full_path) as image:
            image.load()
            assert image.size == (1920, 1200)
        assert hashlib.sha256(full_path.read_bytes()).hexdigest() == full_ref.sha256
        disk_ref, disk_codes = await assets.get_asset_meta(full_ref.image_ref_id)
        assert disk_ref == full_ref
        expected_overview_codes = [
            entry for entry in context.short_codes
            if (entry.x, entry.y) in cache.tiles
            and cache.tiles[(entry.x, entry.y)].visibility == "VISIBLE"
        ]
        assert len(expected_overview_codes) == (5 if turn == 45 else 15)
        assert disk_codes == expected_overview_codes
        full_saved = await _assert_asset(assets, full_ref, disk_codes)
        assert [item.image_ref_id for item in await assets.list_turn_assets(context.game_id, turn)] == [full_ref.image_ref_id]
        disk_snapshot = json.loads(assets._meta_path(full_ref.image_ref_id).read_text(encoding="utf-8"))
        if disk_codes:
            disk_codes[0].display_name = "篡改测试副本"
            reread_ref, reread_codes = await assets.get_asset_meta(full_ref.image_ref_id)
            assert reread_ref == full_ref and reread_codes[0].display_name != "篡改测试副本"
        assert json.loads(assets._meta_path(full_ref.image_ref_id).read_text(encoding="utf-8")) == disk_snapshot

        overview_view = build_viewport(
            cache.geometry, center=(0, 0), radius=6, is_full_overview=True,
            zoom_scale=1, width_px=1920, height_px=1200,
        )
        _assert_overview_description(context, overview_view, layers, expected_overview_codes)
        image_texts = [context.short_code_table_md, context.scalar_digest,
                       *(entry.model_dump_json() for entry in context.short_codes)]
        if turn == 45:
            _assert_hidden_clear(image_texts)
            with Image.open(full_path) as image:
                for coord in hidden_coords:
                    point = tuple(round(value) for value in hex_center(coord, overview_view))
                    assert image.getpixel(point)[:3] == get_visual_spec().fog_styles["UNEXPLORED"]["rgb"]
            for coord in ((16, 17), (16, 19)):
                assert coord in cache.tiles and cache.tiles[coord].visibility == "REVEALED_FOG"
                assert cache.tiles[coord].enemy_unit is None and not cache.tiles[coord].enemy_units
        else:
            for coord in ((27, 9), (28, 9), (29, 9)):
                assert cache.tiles[coord].visibility == "REVEALED_FOG"
                assert cache.tiles[coord].enemy_unit is None and not cache.tiles[coord].enemy_units

        local_layers = [Layer.SHORT_CODE_BADGES, Layer.FOCUS_TARGETS]
        if border:
            local_layers.append(Layer.BORDER_AND_FOG)
        local = MapViewportSpecDTO(
            center_x=center[0], center_y=center[1], radius=radius, zoom_scale=1.15,
            width_px=960, height_px=720, overlays=local_layers,
        )
        calls_before = len(session.calls)
        plain = await service.inspect_local_map(local, refresh_tiles=False)
        _assert_safe_codes(plain.short_codes, service.cache, hidden_coords)
        _assert_safe_codes((await assets.get_asset_meta(plain.image_ref.image_ref_id))[1], service.cache, hidden_coords)
        focused = await service.inspect_local_map(
            local, refresh_tiles=False,
            overlay_input=TacticalOverlayInput(focus_coords=(focus,)),
        )
        _assert_safe_codes(focused.short_codes, service.cache, hidden_coords)
        _assert_safe_codes((await assets.get_asset_meta(focused.image_ref.image_ref_id))[1], service.cache, hidden_coords)
        assert len(session.calls) == calls_before
        plain_path, focus_path = (assets.resolve_local_path(item.image_ref.image_ref_id)
                                  for item in (plain, focused))
        plain_saved = await _assert_asset(assets, plain.image_ref, plain.short_codes)
        await _assert_asset(assets, focused.image_ref, focused.short_codes)
        local_view = build_viewport(cache.geometry, center=center, radius=radius, is_full_overview=False,
                                    zoom_scale=1.15, width_px=960, height_px=720)
        with Image.open(plain_path) as first, Image.open(focus_path) as second:
            first.load()
            second.load()
            assert first.size == second.size == (960, 720)
            diff = ImageChops.difference(first.convert("RGB"), second.convert("RGB"))
            assert diff.getbbox()
            fx, fy = (round(value) for value in hex_center(focus, local_view))
            assert diff.crop((fx - round(local_view.hex_radius_px), fy - round(local_view.hex_radius_px), fx + round(local_view.hex_radius_px) + 1, fy + round(local_view.hex_radius_px) + 1)).getbbox()
        description_lines = focused.view_description.splitlines()
        drawn = next(line for line in description_lines if line.startswith("已绘制 "))
        empty = next(line for line in description_lines if line.startswith("已请求但空层 "))
        for layer in local_layers:
            assert layer.value in drawn and layer.value not in empty
            assert layer.value in service.get_static_legend_prompt()
        assert f"展开坐标区间 {local_view.unwrapped_bounds}" in focused.view_description
        assert f"归一化合法区间 {list(local_view.canonical_rects)}" in focused.view_description
        assert "缩放 1.15" in focused.view_description
        assert str(center) in focused.view_description
        assert Layer.FOCUS_TARGETS.value in focused.view_description
        assert str(focus) in focused.view_description
        assert full_path.exists() and plain_path.exists()
        focus_codes = [item.short_code for item in cache.short_codes if (item.x, item.y) == focus]
        assert focus_codes and any(code in focused.view_description for code in focus_codes)
        if turn == 45:
            local_view = build_viewport(
                cache.geometry, center=center, radius=radius, is_full_overview=False,
                zoom_scale=1.15, width_px=960, height_px=720,
            )
            fog_rgb = get_visual_spec().fog_styles["UNEXPLORED"]["rgb"]
            for target_path in (plain_path, focus_path):
                with Image.open(target_path) as image:
                    for coord in hidden_coords:
                        point = tuple(round(value) for value in hex_center(coord, local_view))
                        assert image.getpixel(point)[:3] == fog_rgb

        # 只在受影响回合核对精确矩形刷新与请求逐页轨迹。
        session.calls.clear()
        refresh_start = len(_page_trace(session.calls))
        refresh_view = local.model_copy(update={"radius": 3})
        rect = (12, 15, 18, 21) if turn == 45 else (25, 10, 31, 16)
        before_refresh = _prepare_refresh(service, [rect])
        refreshed = await service.inspect_local_map(refresh_view, refresh_tiles=True)
        _assert_safe_codes(refreshed.short_codes, service.cache, hidden_coords)
        _assert_safe_codes((await assets.get_asset_meta(refreshed.image_ref.image_ref_id))[1], service.cache, hidden_coords)
        assert {name for name, _, _, _ in session.calls} == {"get_explored_map"}
        refresh_pages = _page_trace(session.calls)[refresh_start:]
        _assert_pagination(refresh_pages, 16 if turn == 45 else 42, 10, rect)
        _assert_refresh(before_refresh, service.cache, refresh_pages, [rect])
        if turn == 2:
            session.calls.clear()
            seam = MapViewportSpecDTO(
                center_x=0, center_y=13, radius=11, zoom_scale=1.15,
                width_px=960, height_px=720, overlays=local_layers,
            )
            seam_rects = [(29, 2, 39, 24), (0, 2, 11, 24)]
            before_seam = _prepare_refresh(service, seam_rects)
            seam_result = await service.inspect_local_map(seam, refresh_tiles=True)
            _assert_safe_codes(seam_result.short_codes, service.cache, hidden_coords)
            _assert_safe_codes((await assets.get_asset_meta(seam_result.image_ref.image_ref_id))[1], service.cache, hidden_coords)
            seam_pages = _page_trace(session.calls)
            first_segment = [item for item in seam_pages if tuple(item[0][key] for key in ("x1", "y1", "x2", "y2")) == (29, 2, 39, 24)]
            second_segment = [item for item in seam_pages if tuple(item[0][key] for key in ("x1", "y1", "x2", "y2")) == (0, 2, 11, 24)]
            assert len(seam_pages) == len(first_segment) + len(second_segment) == len(session.calls)
            assert seam_pages == first_segment + second_segment
            _assert_pagination(first_segment, 19, 10, (29, 2, 39, 24))
            _assert_pagination(second_segment, 6, 10, (0, 2, 11, 24))
            _assert_refresh(before_seam, service.cache, seam_pages, seam_rects)
            assert "跨接缝" in seam_result.view_description

        # 检查全部公开 DTO 与临时元数据，确认图片始终以本地文件引用传递。
        results = [plain, focused, refreshed] + ([seam_result] if turn == 2 else [])
        for result in results:
            await _assert_asset(assets, result.image_ref, result.short_codes)
        assert not _contains_forbidden_payload([context, *results])
        meta_text = [path.read_text(encoding="utf-8") for path in assets.root.glob("*.meta.json")]
        assert not _contains_forbidden_payload([json.loads(text) for text in meta_text])
        expected_ids = {full_ref.image_ref_id, *(result.image_ref.image_ref_id for result in results)}
        refs = await assets.list_turn_assets(context.game_id, turn)
        assert len(refs) == len(expected_ids) == (5 if turn == 2 else 4)
        assert {item.image_ref_id for item in refs} == expected_ids
        assert {path.stem for path in assets.root.glob("*.png")} == expected_ids
        assert {path.name.removesuffix(".meta.json") for path in assets.root.glob("*.meta.json")} == expected_ids
        assert {path.name for path in assets.root.iterdir()} == (
            {f"{item}.png" for item in expected_ids} | {f"{item}.meta.json" for item in expected_ids}
        )
        assert await _assert_asset(assets, full_ref, (await assets.get_asset_meta(full_ref.image_ref_id))[1]) == full_saved
        assert await _assert_asset(assets, plain.image_ref, plain.short_codes) == plain_saved
        for entries in [context.short_codes, service.resolver.list_active_entries(),
                        *[result.short_codes for result in results],
                        *[json.loads(text)["short_codes"] for text in meta_text]]:
            _assert_safe_codes(entries, service.cache, hidden_coords)
        if turn == 45:
            _assert_hidden_clear([*image_texts, *meta_text, service.resolver.format_index_markdown(),
                                  *[result.view_description for result in results]])
            refresh_transform = build_viewport(cache.geometry, center=center, radius=3,
                is_full_overview=False, zoom_scale=1.15, width_px=960, height_px=720)
            with Image.open(assets.resolve_local_path(refreshed.image_ref.image_ref_id)) as image:
                for coord in hidden_coords:
                    point = tuple(round(value) for value in hex_center(coord, refresh_transform))
                    assert image.getpixel(point)[:3] == get_visual_spec().fog_styles["UNEXPLORED"]["rgb"]

        assert processes
        for process in processes:
            process_pids.update(_process_tree_pids(process.pid))
        await asyncio.wait_for(manager.aclose(), 15.0)
        close_completed = True
        for process in processes:
            await asyncio.wait_for(process.wait(), 10.0)
            assert process.returncode == 0
        assert kills == []
        await _assert_process_tree_exited(process_pids)
        assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == snapshot_hash
        assert _snapshot_inventory() == data_before
    finally:
        if not close_completed:
            await asyncio.wait_for(manager.aclose(), 15.0)
        assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == snapshot_hash
        assert _snapshot_inventory() == data_before


