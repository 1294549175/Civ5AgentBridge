"""M4-Pkg4 S1 阶段共享存储底座（`_storage.py`）与 `MediaAssetStore` 单元测试套件。

模块职责：
    完整覆盖冻结版 `M4-Pkg4验收要求.md` 中的：
    - `AC-01`：默认根目录解析、显式 `root_dir` 安全拦截（`..`、Windows 盘符相对路径如 `D:store`）、
      祖先/根/根内/根外/扫描目录 Junction 与符号链接检测、严格整数校验、`game_id` 与 Windows 保留设备名拦截、
      纯小写 Base32 可逆无碰撞目录名编码、目标占用原子替换保护、受管持锁异步 I/O 取消与关闭排空异常隔离；
    - `AC-03`：`MediaAssetStore` 与 `MediaAssetStorePort` 逐符号契约对齐、PNG 魔数校验、
      三步发布权威与失败孤儿清理、冷启动本地路径解析、非法 `image_ref_id` 安全占位异常、
      元数据与短码无损还原、缺 PNG/孤儿自动跳过、大小写变体并发及重启隔离与并发写入稳定性。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading
import time
from typing import Any

import pytest
from pydantic import ValidationError

from civ5_agent_console.orchestrator.foundation import MediaAssetStore
from civ5_agent_console.orchestrator.foundation._storage import (
    DEFAULT_FOUNDATION_DATA_SUBDIR,
    ManagedLockedIoExecutor,
    assert_not_reparse_point,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    encode_game_dir_name,
    ensure_contained_path,
    resolve_foundation_root,
    utc_now_iso,
    validate_safe_game_id,
    validate_safe_turn_number,
    validate_strict_int,
)
from civ5_agent_console.orchestrator.ports import (
    MediaAssetNotFoundError,
    MediaAssetStorePort,
    OrchestratorConfigError,
)
from civ5_agent_console.schemas.orchestrator import (
    MapViewportSpecDTO,
    ShortCodeEntityKindEnum,
    ShortCodeEntryDTO,
    TacticalOverlayEnum,
)

# 最小合法 PNG 字节流（含标准 8 字节魔数）
SAMPLE_PNG_A: bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRsample_payload_A"
SAMPLE_PNG_B: bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRsample_payload_B"


def _make_viewport(**overrides: Any) -> MapViewportSpecDTO:
    """构造测试用合法视口元数据 DTO。"""
    data: dict[str, Any] = {
        "center_x": 12,
        "center_y": 8,
        "radius": 6,
        "is_full_overview": False,
        "zoom_scale": 1.25,
        "overlays": [TacticalOverlayEnum.SHORT_CODE_BADGES, TacticalOverlayEnum.THREAT_AND_RANGE],
        "width_px": 1280,
        "height_px": 720,
    }
    data.update(overrides)
    return MapViewportSpecDTO(**data)


def _make_short_codes() -> list[ShortCodeEntryDTO]:
    """构造测试用合法短码映射列表。"""
    return [
        ShortCodeEntryDTO(
            short_code="U1",
            entity_id="0:1001:SCOUT",
            entity_kind=ShortCodeEntityKindEnum.OUR_UNIT,
            display_name="Unit-Alpha",
            x=12,
            y=8,
            owner_player_id=0,
        ),
        ShortCodeEntryDTO(
            short_code="C1",
            entity_id="0:2001(7)",
            entity_kind=ShortCodeEntityKindEnum.OUR_CITY,
            display_name="City-One",
            x=10,
            y=7,
            owner_player_id=0,
        ),
    ]


def _create_directory_junction_or_symlink(link_path: Path, target_dir: Path) -> None:
    """创建跨平台测试用目录重解析点（Windows 使用免提权 Junction，POSIX 使用符号链接）。"""
    if sys.platform == "win32":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            pytest.skip(f"当前环境不支持 mklink /J 创建目录 Junction: {proc.stderr.strip()}")
    else:
        os.symlink(target_dir, link_path, target_is_directory=True)


# =============================================================================
# 一、 共享存储底座 `_storage.py` 测试（AC-01）
# =============================================================================


class TestStoragePathAndValidation:
    """覆盖默认根目录解析、严格整数、安全对局 ID、Base32 编码与重解析点拦截。"""

    def test_resolve_foundation_root_default_and_relative(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        default_root = resolve_foundation_root()
        assert default_root.is_absolute()
        assert default_root.parts[-2:] == DEFAULT_FOUNDATION_DATA_SUBDIR.parts

        media_root = resolve_foundation_root(subdir="media")
        assert media_root == default_root / "media"
        assert resolve_foundation_root(subdir="handoffs") == default_root / "handoffs"
        assert resolve_foundation_root(subdir="trajectories") == default_root / "trajectories"

        monkeypatch.chdir(tmp_path)
        rel_root = resolve_foundation_root(Path("custom_store/sub"))
        assert rel_root.is_absolute()
        assert rel_root == tmp_path / "custom_store" / "sub"

    @pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows 存在无盘符根相对路径")
    @pytest.mark.parametrize("bad_root_rel", ["\\store", "/store", Path("\\store"), Path("/store")])
    def test_windows_root_relative_paths_rejected(self, tmp_path: Path, bad_root_rel: Any) -> None:
        with pytest.raises(OrchestratorConfigError):
            resolve_foundation_root(bad_root_rel)
        with pytest.raises(OrchestratorConfigError):
            ensure_contained_path(tmp_path, Path(bad_root_rel))
        with pytest.raises(OrchestratorConfigError):
            ensure_contained_path(Path(bad_root_rel), tmp_path / "asset.png")

    @pytest.mark.parametrize(
        "bad_root",
        [
            "",
            "   ",
            "../escape",
            "a/../b",
            Path("safe/../../escape"),
            "D:store",
            "C:relative\\media",
            "d:sub/dir",
            "bad\x00path",
            12345,
        ],
    )
    def test_resolve_foundation_root_rejects_traversal_and_drive_relative(self, bad_root: Any) -> None:
        with pytest.raises(OrchestratorConfigError):
            resolve_foundation_root(bad_root)

    @pytest.mark.parametrize(
        "bad_int",
        [True, False, 1.0, 1.5, -1.0, -1, "0", None],
    )
    def test_validate_strict_int_and_turn_number(self, bad_int: Any) -> None:
        with pytest.raises(OrchestratorConfigError):
            validate_strict_int(bad_int, "sample_int", min_value=0)
        with pytest.raises(OrchestratorConfigError):
            validate_safe_turn_number(bad_int)

    def test_validate_strict_int_accepts_valid_boundaries(self) -> None:
        assert validate_strict_int(0, "turn", min_value=0) == 0
        assert validate_strict_int(42, "limit", min_value=1) == 42
        assert validate_safe_turn_number(0) == 0
        with pytest.raises(OrchestratorConfigError):
            validate_strict_int(0, "limit", min_value=1)

    @pytest.mark.parametrize(
        "bad_game_id",
        [
            123,
            None,
            "",
            "   ",
            "a" * 97,
            "game/1",
            "game\\1",
            "game:1",
            "game*1",
            "game?1",
            'game"1',
            "game<1>",
            "game|1",
            "game\n1",
            "game\x001",
            "game.",
            "game ",
            " game",
            "..",
            "a..b",
            ".hidden",
            "-dash",
            "CON",
            "con",
            "CON.txt",
            "PRN",
            "AUX.log",
            "NUL",
            "nul.json",
            "COM1",
            "com9.dat",
            "LPT1",
            "lpt9.meta",
        ],
    )
    def test_validate_safe_game_id_rejects_invalid_and_reserved_names(self, bad_game_id: Any) -> None:
        with pytest.raises(OrchestratorConfigError):
            validate_safe_game_id(bad_game_id)

    def test_encode_game_dir_name_bijective_and_case_isolated(self) -> None:
        dir_upper = encode_game_dir_name("GameA")
        dir_lower = encode_game_dir_name("gamea")
        assert dir_upper != dir_lower
        assert re.fullmatch(r"g_[a-z2-7]+", dir_upper)
        assert re.fullmatch(r"g_[a-z2-7]+", dir_lower)

        pair_a = encode_game_dir_name("AbcdefghIJklMnOpQrStuvWX")
        pair_b = encode_game_dir_name("AbCDEFGHiJkLMNopqRStUvwx")
        assert pair_a != pair_b

        max_len_dir = encode_game_dir_name("G" * 96)
        assert len(max_len_dir) == 156
        assert len(max_len_dir) <= 255

    def test_utc_now_iso_format(self) -> None:
        stamp = utc_now_iso()
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", stamp)

    def test_reparse_point_detection_covers_ancestor_root_inside_outside_and_scan_dir(
        self,
        tmp_path: Path,
    ) -> None:
        real_target = tmp_path / "real_target"
        real_target.mkdir()
        outside_dir = tmp_path / "outside_secret"
        outside_dir.mkdir()

        # 1. 显式 root_dir 的祖先目录为 Junction/符号链接
        ancestor_link = tmp_path / "ancestor_link"
        _create_directory_junction_or_symlink(ancestor_link, real_target)
        root_under_link = ancestor_link / "media_root"
        with pytest.raises(OrchestratorConfigError):
            MediaAssetStore(root_dir=root_under_link)

        # 2. 显式 root_dir 本身为 Junction/符号链接
        root_link = tmp_path / "root_link"
        _create_directory_junction_or_symlink(root_link, real_target)
        with pytest.raises(OrchestratorConfigError):
            MediaAssetStore(root_dir=root_link)

        # 3. 根内指向根内其他目录的 Junction/符号链接
        safe_root = tmp_path / "safe_root"
        safe_root.mkdir()
        inner_real = safe_root / "inner_real"
        inner_real.mkdir()
        inner_link = safe_root / "inner_link"
        _create_directory_junction_or_symlink(inner_link, inner_real)
        with pytest.raises(OrchestratorConfigError):
            ensure_contained_path(safe_root, inner_link / "asset.png")

        # 4. 根内指向根外的 Junction/符号链接
        escape_link = safe_root / "escape_link"
        _create_directory_junction_or_symlink(escape_link, outside_dir)
        with pytest.raises(OrchestratorConfigError):
            ensure_contained_path(safe_root, escape_link / "secret.png")

        # 5. 待扫描目录自身为重解析点
        with pytest.raises(OrchestratorConfigError):
            assert_not_reparse_point(escape_link)

    def test_assert_not_reparse_point_catches_reparse_attribute_flag(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        probe = tmp_path / "fake_reparse"
        probe.mkdir()

        class _FakeStat:
            st_mode = stat.S_IFDIR
            st_file_attributes = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

        monkeypatch.setattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400, raising=False)
        monkeypatch.setattr(os, "lstat", lambda _p: _FakeStat())
        with pytest.raises(OrchestratorConfigError):
            assert_not_reparse_point(probe)

    def test_relative_root_dir_preserving_reparse_point_segment(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        real_target = tmp_path / "real_target"
        real_target.mkdir()
        rel_link = tmp_path / "rel_link"
        _create_directory_junction_or_symlink(rel_link, real_target)

        monkeypatch.chdir(tmp_path)
        resolved = resolve_foundation_root(Path("rel_link/media"))
        assert resolved.is_absolute()
        assert resolved == tmp_path / "rel_link" / "media"

        with pytest.raises(OrchestratorConfigError):
            MediaAssetStore(root_dir=Path("rel_link/media"))

    def test_ensure_contained_path_rejects_outside_target_before_external_lstat(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        base_dir = tmp_path / "safe_base"
        base_dir.mkdir()
        outside_dir = tmp_path / "outside_area"
        outside_dir.mkdir()
        outside_target = outside_dir / "secret.png"

        real_lstat = os.lstat
        lstat_calls: list[Path] = []

        def _tracking_lstat(path: Any) -> os.stat_result:
            lstat_calls.append(Path(path))
            return real_lstat(path)

        monkeypatch.setattr(os, "lstat", _tracking_lstat)
        with pytest.raises(OrchestratorConfigError):
            ensure_contained_path(base_dir, outside_target)

        assert all(not called.is_relative_to(outside_dir) for called in lstat_calls)


class TestAtomicWriteAndManagedExecutor:
    """覆盖原子写盘目标被占用保护、受管持锁异步 I/O 取消保护与关闭排空异常隔离。"""

    def test_atomic_write_preserves_target_and_cleans_tmp_on_replace_oserror(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        target = tmp_path / "nested" / "index.json"
        atomic_write_json(target, {"version": 1, "value": "original"})
        original_text = target.read_text(encoding="utf-8")

        def _failing_replace(_src: Any, _dst: Any) -> None:
            raise PermissionError("模拟目标文件被其他进程独占打开")

        monkeypatch.setattr(os, "replace", _failing_replace)
        with pytest.raises(PermissionError):
            atomic_write_text(target, '{"version": 1, "value": "corrupted"}\n')

        assert target.read_text(encoding="utf-8") == original_text
        leftover_tmps = list(target.parent.glob("*.tmp"))
        assert leftover_tmps == []

    async def test_managed_executor_cancel_outer_waiter_preserves_lock_order(
        self,
        tmp_path: Path,
    ) -> None:
        executor = ManagedLockedIoExecutor()
        target = tmp_path / "state.txt"
        started = threading.Event()
        release_first = threading.Event()
        events: list[str] = []
        events_lock = threading.Lock()

        def _first_write() -> None:
            with events_lock:
                events.append("first_enter")
            started.set()
            release_first.wait(timeout=5.0)
            atomic_write_text(target, "first-stale")
            with events_lock:
                events.append("first_exit")

        def _second_write() -> None:
            with events_lock:
                events.append("second_enter")
            atomic_write_text(target, "second-latest")
            with events_lock:
                events.append("second_exit")

        task1 = asyncio.create_task(executor.run_locked("game-1", _first_write))
        while not started.is_set():
            await asyncio.sleep(0.01)

        # 取消外层等待协程；内部受管任务仍应持锁完成第一次写盘后再释放锁
        task1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task1

        task2 = asyncio.create_task(executor.run_locked("game-1", _second_write))
        await asyncio.sleep(0.03)
        assert not task2.done()

        release_first.set()
        await task2
        assert target.read_text(encoding="utf-8") == "second-latest"
        assert events == ["first_enter", "first_exit", "second_enter", "second_exit"]

    async def test_managed_executor_aclose_isolates_failure_and_shields_waiter_cancel(
        self,
        tmp_path: Path,
    ) -> None:
        executor = ManagedLockedIoExecutor()
        closed = False

        def _check_open() -> None:
            if closed:
                raise OrchestratorConfigError("executor 已关闭")

        def _mark_closed() -> None:
            nonlocal closed
            closed = True

        first_started = threading.Event()
        release_first = threading.Event()
        second_done_file = tmp_path / "queued_ok.txt"

        def _failing_first() -> None:
            first_started.set()
            release_first.wait(timeout=5.0)
            raise OSError("模拟首条磁盘写入失败")

        def _succeeding_second() -> None:
            atomic_write_text(second_done_file, "written-after-failure")

        t1 = asyncio.create_task(executor.run_locked("g1", _failing_first, check_open=_check_open))
        while not first_started.is_set():
            await asyncio.sleep(0.01)

        t2 = asyncio.create_task(
            executor.run_locked("g1", _succeeding_second, check_open=_check_open)
        )
        await asyncio.sleep(0.02)

        # 启动关闭排空，并测试关闭后同步阻断新写入
        close_waiter_1 = asyncio.create_task(executor.aclose_and_drain(_mark_closed))
        await asyncio.sleep(0.01)
        with pytest.raises(OrchestratorConfigError):
            await executor.run_locked("g1", lambda: None, check_open=_check_open)

        # 取消第一个关闭等待者不应中断后台排空
        close_waiter_1.cancel()
        with pytest.raises(asyncio.CancelledError):
            await close_waiter_1

        # 放行首条失败写入，重新调用 aclose_and_drain 汇合排空
        release_first.set()
        await executor.aclose_and_drain(_mark_closed)

        with pytest.raises(OSError):
            await t1
        await t2
        assert second_done_file.read_text(encoding="utf-8") == "written-after-failure"

        # 再次调用 aclose_and_drain 保持幂等
        await executor.aclose_and_drain(_mark_closed)


# =============================================================================
# 二、 `MediaAssetStore` 契约与行为测试（AC-03）
# =============================================================================


class TestMediaAssetStore:
    """覆盖 `MediaAssetStore` 端口签名、三步发布权威、冷启动解析与跨对局隔离。"""

    def test_port_protocol_and_exact_signature_alignment(self, tmp_path: Path) -> None:
        store = MediaAssetStore(root_dir=tmp_path / "media")
        assert isinstance(store, MediaAssetStorePort)

        expected_methods = (
            "put_png",
            "resolve_local_path",
            "get_asset_meta",
            "list_turn_assets",
        )
        for name in expected_methods:
            port_fn = getattr(MediaAssetStorePort, name)
            impl_fn = getattr(MediaAssetStore, name)
            assert inspect.iscoroutinefunction(impl_fn) is inspect.iscoroutinefunction(port_fn)
            assert inspect.signature(impl_fn) == inspect.signature(port_fn)

    async def test_put_resolve_meta_list_and_cold_start(self, tmp_path: Path) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)
        viewport = _make_viewport()
        short_codes = _make_short_codes()

        ref = await store.put_png(
            game_id="Game_Alpha-1",
            turn_number=3,
            png_bytes=SAMPLE_PNG_A,
            viewport=viewport,
            short_codes=short_codes,
        )

        assert ref.game_id == "Game_Alpha-1"
        assert ref.turn_number == 3
        assert ref.sha256 == hashlib.sha256(SAMPLE_PNG_A).hexdigest()
        assert len(ref.sha256) == 64
        assert ref.byte_size == len(SAMPLE_PNG_A)
        assert re.fullmatch(r"img_t0003_[0-9a-f]{12}", ref.image_ref_id)
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", ref.created_at_iso)

        # M4-R04 / AC-03.2：序列化引用仅含轻量元数据，不含原始 PNG 载荷或 Base64 图像头
        ref_json = ref.model_dump_json()
        assert "sample_payload_A" not in ref_json
        assert "iVBORw0KGgo" not in ref_json
        assert base64.b64encode(SAMPLE_PNG_A).decode("ascii") not in ref_json
        assert "data:image/png" not in ref_json.lower()

        local_path = store.resolve_local_path(ref.image_ref_id)
        assert local_path.is_absolute()
        assert local_path.is_file()
        assert local_path.read_bytes() == SAMPLE_PNG_A

        expected_ids = ["0:1001:SCOUT", "0:2001(7)"]
        raw_meta = json.loads(local_path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        disk_ids = [entry["entity_id"] for entry in raw_meta["short_codes"]]
        assert all(type(entity_id) is str for entity_id in disk_ids)
        assert disk_ids == expected_ids

        # 模拟进程重启后的全新实例冷启动解析与元数据无损还原
        cold_store = MediaAssetStore(root_dir=media_root)
        assert cold_store.resolve_local_path(ref.image_ref_id) == local_path

        loaded_ref, loaded_codes = await cold_store.get_asset_meta(ref.image_ref_id)
        assert loaded_ref == ref
        assert loaded_codes == short_codes
        assert all(type(entry.entity_id) is str for entry in loaded_codes)
        assert [entry.entity_id for entry in loaded_codes] == expected_ids

        turn_assets = await cold_store.list_turn_assets("Game_Alpha-1", 3)
        assert turn_assets == [ref]
        assert await cold_store.list_turn_assets("Game_Alpha-1", 4) == []
        assert await cold_store.list_turn_assets("UnknownGame", 0) == []

    async def test_put_png_validation_rejects_bad_inputs(self, tmp_path: Path) -> None:
        store = MediaAssetStore(root_dir=tmp_path / "media")
        viewport = _make_viewport()
        codes = _make_short_codes()

        # 空字节、非 PNG 魔数、非 bytes
        for bad_bytes in (b"", b"NOT_A_PNG_HEADER", "png_str"):
            with pytest.raises(OrchestratorConfigError):
                await store.put_png("g1", 0, bad_bytes, viewport, codes)  # type: ignore[arg-type]

        # 非法 turn_number（bool / float / 负数）
        for bad_turn in (True, 1.0, -1):
            with pytest.raises(OrchestratorConfigError):
                await store.put_png("g1", bad_turn, SAMPLE_PNG_A, viewport, codes)  # type: ignore[arg-type]

        # 非法 viewport 与 short_codes
        with pytest.raises(OrchestratorConfigError):
            await store.put_png("g1", 0, SAMPLE_PNG_A, {"center_x": 0}, codes)  # type: ignore[arg-type]
        with pytest.raises(OrchestratorConfigError):
            await store.put_png("g1", 0, SAMPLE_PNG_A, viewport, ["bad_entry"])  # type: ignore[list-item]

    async def test_put_png_index_commit_failure_cleans_orphan_files(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)

        import civ5_agent_console.orchestrator.foundation.media_asset_store as mas_mod

        real_atomic_write_json = mas_mod.atomic_write_json

        def _fail_on_index(target_path: Path, payload: Any) -> None:
            if target_path.name == "_index.json":
                raise OSError("模拟 _index.json 原子发布失败")
            real_atomic_write_json(target_path, payload)

        monkeypatch.setattr(mas_mod, "atomic_write_json", _fail_on_index)

        with pytest.raises(OSError):
            await store.put_png("game_fail", 1, SAMPLE_PNG_A, _make_viewport(), _make_short_codes())

        # 验证未提交的 PNG 与 .meta.json 孤儿文件均已清理
        turn_dir = media_root / encode_game_dir_name("game_fail") / "turn_0001"
        if turn_dir.exists():
            assert list(turn_dir.iterdir()) == []
        assert await store.list_turn_assets("game_fail", 1) == []

    async def test_put_png_meta_write_failure_cleans_png_orphan(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)

        import civ5_agent_console.orchestrator.foundation.media_asset_store as mas_mod

        real_atomic_write_json = mas_mod.atomic_write_json

        def _fail_on_meta(target_path: Path, payload: Any) -> None:
            if target_path.name.endswith(".meta.json"):
                raise OSError("模拟 .meta.json 写入失败")
            real_atomic_write_json(target_path, payload)

        monkeypatch.setattr(mas_mod, "atomic_write_json", _fail_on_meta)

        with pytest.raises(OSError):
            await store.put_png("game_meta_fail", 2, SAMPLE_PNG_A, _make_viewport(), _make_short_codes())

        turn_dir = media_root / encode_game_dir_name("game_meta_fail") / "turn_0002"
        if turn_dir.exists():
            assert list(turn_dir.iterdir()) == []
        assert await store.list_turn_assets("game_meta_fail", 2) == []

    @pytest.mark.parametrize(
        "bad_ref_id",
        [
            "",
            "   ",
            None,
            12345,
            "../escape",
            "a/b",
            "a\\b",
            "img:bad",
            "img\nline",
            "img\x00null",
            " img_leading",
            "img*bad",
            "img?bad",
            'img"bad',
            "img<bad>",
            "img|bad",
        ],
    )
    async def test_invalid_image_ref_id_raises_not_found_with_safe_placeholder(
        self,
        tmp_path: Path,
        bad_ref_id: Any,
    ) -> None:
        store = MediaAssetStore(root_dir=tmp_path / "media")

        with pytest.raises(MediaAssetNotFoundError) as sync_exc:
            store.resolve_local_path(bad_ref_id)
        assert sync_exc.value.image_ref_id == "<invalid_image_ref_id>"

        with pytest.raises(MediaAssetNotFoundError) as meta_exc:
            await store.get_asset_meta(bad_ref_id)
        assert meta_exc.value.image_ref_id == "<invalid_image_ref_id>"

    async def test_missing_png_and_orphan_files_handling(self, tmp_path: Path) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)

        ref_ok = await store.put_png("g_clean", 2, SAMPLE_PNG_A, _make_viewport(), _make_short_codes())
        ref_broken = await store.put_png("g_clean", 2, SAMPLE_PNG_B, _make_viewport(), _make_short_codes())

        # 删除 ref_broken 的底层 PNG（保留 .meta.json）
        broken_png = store.resolve_local_path(ref_broken.image_ref_id)
        broken_png.unlink()

        # 额外写入未在 _index.json 注册的孤儿 PNG 与 meta
        orphan_dir = broken_png.parent
        atomic_write_bytes(orphan_dir / "img_t0002_orphan000001.png", SAMPLE_PNG_A)
        atomic_write_text(orphan_dir / "img_t0002_orphan000001.meta.json", "{}")

        with pytest.raises(MediaAssetNotFoundError):
            store.resolve_local_path(ref_broken.image_ref_id)
        with pytest.raises(MediaAssetNotFoundError):
            await store.get_asset_meta(ref_broken.image_ref_id)
        with pytest.raises(MediaAssetNotFoundError):
            store.resolve_local_path("img_t0002_notexisting1")

        # list_turn_assets 自动跳过缺失 PNG 的损坏项与未注册孤儿文件
        listed = await store.list_turn_assets("g_clean", 2)
        assert listed == [ref_ok]

    async def test_corrupted_or_mismatched_meta_and_invalid_list_args(
        self,
        tmp_path: Path,
    ) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)
        viewport = _make_viewport()
        codes = _make_short_codes()

        ref_good = await store.put_png("g_meta_check", 4, SAMPLE_PNG_A, viewport, codes)
        ref_missing_meta = await store.put_png("g_meta_check", 4, SAMPLE_PNG_B, viewport, codes)
        ref_bad_json = await store.put_png("g_meta_check", 4, SAMPLE_PNG_A + b"1", viewport, codes)
        ref_mismatch = await store.put_png("g_meta_check", 4, SAMPLE_PNG_A + b"2", viewport, codes)

        # 1. 删除 .meta.json
        missing_meta_path = store.resolve_local_path(ref_missing_meta.image_ref_id).with_suffix(".meta.json")
        missing_meta_path.unlink()

        # 2. 破坏 .meta.json 为非法 JSON
        bad_json_path = store.resolve_local_path(ref_bad_json.image_ref_id).with_suffix(".meta.json")
        atomic_write_text(bad_json_path, "{broken json")

        # 3. 篡改 .meta.json 内的 image_ref_id 使其与请求 ID 不匹配
        mismatch_meta_path = store.resolve_local_path(ref_mismatch.image_ref_id).with_suffix(".meta.json")
        raw_meta = json.loads(mismatch_meta_path.read_text(encoding="utf-8"))
        raw_meta["image_ref"]["image_ref_id"] = "img_t0004_tampered0001"
        atomic_write_json(mismatch_meta_path, raw_meta)

        for broken_ref in (ref_missing_meta, ref_bad_json, ref_mismatch):
            with pytest.raises(MediaAssetNotFoundError):
                await store.get_asset_meta(broken_ref.image_ref_id)

        # list_turn_assets 仅返回完好资产
        assert await store.list_turn_assets("g_meta_check", 4) == [ref_good]

        # list_turn_assets 非法 game_id / turn_number 均抛 OrchestratorConfigError
        for bad_game_id in ("", "CON", "bad/id", 123):
            with pytest.raises(OrchestratorConfigError):
                await store.list_turn_assets(bad_game_id, 0)  # type: ignore[arg-type]
        for bad_turn in (True, False, 1.5, 1.0, -1, "0"):
            with pytest.raises(OrchestratorConfigError):
                await store.list_turn_assets("g_meta_check", bad_turn)  # type: ignore[arg-type]

    async def test_case_variant_game_ids_concurrent_and_restart_isolation(
        self,
        tmp_path: Path,
    ) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)
        viewport = _make_viewport()
        codes = _make_short_codes()

        case_games = (
            "GameA",
            "gamea",
            "AbcdefghIJklMnOpQrStuvWX",
            "AbCDEFGHiJkLMNopqRStUvwx",
        )

        # 并发向 4 个大小写变体对局写入资产
        refs = await asyncio.gather(
            *(
                store.put_png(gid, 5, SAMPLE_PNG_A + gid.encode("ascii"), viewport, codes)
                for gid in case_games
            )
        )
        assert len({r.image_ref_id for r in refs}) == 4
        assert len({store.resolve_local_path(r.image_ref_id).parent for r in refs}) == 4

        # 全新冷启动实例核验严格隔离与内容无串扰
        restarted = MediaAssetStore(root_dir=media_root)
        for gid, expected_ref in zip(case_games, refs, strict=True):
            listed = await restarted.list_turn_assets(gid, 5)
            assert listed == [expected_ref]
            png_path = restarted.resolve_local_path(expected_ref.image_ref_id)
            assert png_path.read_bytes() == SAMPLE_PNG_A + gid.encode("ascii")

    async def test_concurrent_put_png_zero_index_loss_and_deterministic_sort(
        self,
        tmp_path: Path,
    ) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)
        viewport = _make_viewport()
        codes = _make_short_codes()

        total = 12
        refs = await asyncio.gather(
            *(
                store.put_png(
                    "concurrent_game",
                    7,
                    SAMPLE_PNG_A + f"_{i}".encode("ascii"),
                    viewport,
                    codes,
                )
                for i in range(total)
            )
        )
        assert len({r.image_ref_id for r in refs}) == total

        cold_store = MediaAssetStore(root_dir=media_root)
        listed = await cold_store.list_turn_assets("concurrent_game", 7)
        expected_sorted = sorted(refs, key=lambda r: (r.created_at_iso, r.image_ref_id))
        assert listed == expected_sorted

        # 确认 _index.json 完整落盘且无残留临时文件
        index_raw = json.loads((media_root / "_index.json").read_text(encoding="utf-8"))
        assert len(index_raw["assets"]) == total
        assert list(media_root.rglob("*.tmp")) == []

    async def test_list_turn_assets_blocks_reparse_point_scan_dir(self, tmp_path: Path) -> None:
        media_root = tmp_path / "media"
        media_root.mkdir()
        outside = tmp_path / "outside_scan"
        outside.mkdir()

        game_dir = media_root / encode_game_dir_name("scan_target")
        _create_directory_junction_or_symlink(game_dir, outside)

        store = MediaAssetStore(root_dir=media_root)
        with pytest.raises(OrchestratorConfigError):
            await store.list_turn_assets("scan_target", 0)

    async def test_concurrent_put_and_readers_no_windows_replace_conflict(
        self,
        tmp_path: Path,
    ) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)
        viewport = _make_viewport()
        codes = _make_short_codes()

        # 先写入种子资产，确保读协程在并发写入期间始终有合法引用可查
        seed_ref = await store.put_png("rw_game", 9, SAMPLE_PNG_A, viewport, codes)
        published_refs: list[Any] = [seed_ref]
        writers_done = asyncio.Event()

        async def _writer(worker_id: int) -> None:
            for step in range(4):
                ref = await store.put_png(
                    "rw_game",
                    9,
                    SAMPLE_PNG_B + f"_{worker_id}_{step}".encode("ascii"),
                    viewport,
                    codes,
                )
                published_refs.append(ref)

        async def _reader() -> None:
            while not writers_done.is_set():
                snapshot = list(published_refs)
                for ref in snapshot[-3:]:
                    resolved = store.resolve_local_path(ref.image_ref_id)
                    assert resolved.is_file()
                    loaded_ref, loaded_codes = await store.get_asset_meta(ref.image_ref_id)
                    assert loaded_ref == ref
                    assert loaded_codes == codes
                listed = await store.list_turn_assets("rw_game", 9)
                assert seed_ref in listed
                await asyncio.sleep(0)

        writer_tasks = [asyncio.create_task(_writer(i)) for i in range(4)]
        reader_tasks = [asyncio.create_task(_reader()) for _ in range(3)]

        await asyncio.gather(*writer_tasks)
        writers_done.set()
        await asyncio.gather(*reader_tasks)

        final_listed = await store.list_turn_assets("rw_game", 9)
        assert len(final_listed) == len(published_refs) == 17
        assert {r.image_ref_id for r in final_listed} == {r.image_ref_id for r in published_refs}
        assert list(media_root.rglob("*.tmp")) == []

    async def test_list_turn_assets_skips_truncated_and_tampered_png(
        self,
        tmp_path: Path,
    ) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)
        viewport = _make_viewport()
        codes = _make_short_codes()

        ref_good = await store.put_png("g_corrupt_png", 6, SAMPLE_PNG_A, viewport, codes)
        ref_truncated = await store.put_png("g_corrupt_png", 6, SAMPLE_PNG_B, viewport, codes)
        ref_tampered = await store.put_png("g_corrupt_png", 6, SAMPLE_PNG_A + b"XYZ", viewport, codes)

        # 1. 将 PNG 截断为空字节
        truncated_path = store.resolve_local_path(ref_truncated.image_ref_id)
        atomic_write_bytes(truncated_path, b"")

        # 2. 同长度内容篡改（保留 PNG 魔数与字节长度，但破坏 SHA-256 摘要）
        tampered_path = store.resolve_local_path(ref_tampered.image_ref_id)
        original_bytes = tampered_path.read_bytes()
        tampered_bytes = original_bytes[:-1] + bytes([original_bytes[-1] ^ 0xFF])
        assert len(tampered_bytes) == len(original_bytes)
        atomic_write_bytes(tampered_path, tampered_bytes)

        listed = await store.list_turn_assets("g_corrupt_png", 6)
        assert listed == [ref_good]

    async def test_cold_start_rejects_legacy_integer_entity_id_without_rewriting(
        self,
        tmp_path: Path,
    ) -> None:
        """验证冷启动拒绝旧整数实体 ID 并在列举时跳过该资产，防止静默迁移历史元数据。"""
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)
        ref = await store.put_png(
            "g_legacy", 8, SAMPLE_PNG_A, _make_viewport(), _make_short_codes()
        )
        meta_path = store.resolve_local_path(ref.image_ref_id).with_suffix(".meta.json")
        raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        raw_meta["short_codes"][0]["entity_id"] = 1001
        atomic_write_json(meta_path, raw_meta)
        legacy_bytes = meta_path.read_bytes()

        restarted_store = MediaAssetStore(root_dir=media_root)
        with pytest.raises(MediaAssetNotFoundError) as exc_info:
            await restarted_store.get_asset_meta(ref.image_ref_id)
        assert exc_info.value.image_ref_id == ref.image_ref_id
        assert exc_info.value.details["reason"] == "meta_file_corrupted"
        assert isinstance(exc_info.value.__cause__, ValidationError)
        assert await restarted_store.list_turn_assets(ref.game_id, ref.turn_number) == []
        assert meta_path.read_bytes() == legacy_bytes

    async def test_meta_missing_short_codes_rejected_and_explicit_empty_allowed(
        self,
        tmp_path: Path,
    ) -> None:
        media_root = tmp_path / "media"
        store = MediaAssetStore(root_dir=media_root)
        viewport = _make_viewport()

        # 1. 显式 short_codes=[] 为合法语义，应正常读写与列举
        ref_empty = await store.put_png("g_short_codes", 8, SAMPLE_PNG_A, viewport, [])
        loaded_ref, loaded_codes = await store.get_asset_meta(ref_empty.image_ref_id)
        assert loaded_ref == ref_empty
        assert loaded_codes == []

        # 2. 构造缺失 short_codes 字段的损坏 .meta.json
        ref_missing = await store.put_png(
            "g_short_codes", 8, SAMPLE_PNG_B, viewport, _make_short_codes()
        )
        missing_meta_path = store.resolve_local_path(ref_missing.image_ref_id).with_suffix(".meta.json")
        raw_meta = json.loads(missing_meta_path.read_text(encoding="utf-8"))
        del raw_meta["short_codes"]
        atomic_write_json(missing_meta_path, raw_meta)

        with pytest.raises(MediaAssetNotFoundError):
            await store.get_asset_meta(ref_missing.image_ref_id)

        listed = await store.list_turn_assets("g_short_codes", 8)
        assert listed == [ref_empty]


# =============================================================================
# 三、 `run_m4pkg4_tests.py` 静态 AST 门禁反例测试（AC-02 / M4-R08）
# =============================================================================


def _load_m4pkg4_runner_module() -> Any:
    """动态加载 `tests/run_m4pkg4_tests.py` 以供静态 AST 门禁反例单测调用。"""
    runner_path = Path(__file__).resolve().parents[2] / "run_m4pkg4_tests.py"
    spec = importlib.util.spec_from_file_location("run_m4pkg4_tests_audit_under_test", runner_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestFoundationAstAuditGate:
    """覆盖 `run_m4pkg4_tests.py` AST 门禁对导入别名绕过、违禁内部导入与规则标识符的拦截。"""

    @pytest.mark.parametrize(
        ("case_name", "source_body", "expected_fragments"),
        [
            (
                "builtins_alias_print",
                '"""临时反例模块。"""\nimport builtins as b\nb.print("leak")\n',
                ("builtins.print",),
            ),
            (
                "builtins_from_import_alias",
                '"""临时反例模块。"""\nfrom builtins import __import__ as imp\nimp("os")\n',
                ("builtins.__import__",),
            ),
            (
                "sys_alias_stdout",
                '"""临时反例模块。"""\nimport sys as s\n_STREAM = s.stdout\n',
                ("sys.stdout",),
            ),
            (
                "sys_from_stdout_alias",
                '"""临时反例模块。"""\nfrom sys import stdout as out\n_REF = out\n',
                ("sys.stdout",),
            ),
            (
                "importlib_alias_call",
                '"""临时反例模块。"""\nimport importlib as il\nil.import_module("os")\n',
                ("importlib",),
            ),
            (
                "from_civ5_import_llm_gateway",
                '"""临时反例模块。"""\nfrom civ5_agent_console import llm_gateway\n',
                ("civ5_agent_console.llm_gateway",),
            ),
            (
                "civ5_rule_numeric_constant_identifier",
                '"""临时反例模块。"""\nCOMBAT_STRENGTH = 12\n',
                ("COMBAT_STRENGTH",),
            ),
            (
                "civ5_rule_func_class_attr_arg_identifiers",
                (
                    '"""临时反例模块。"""\n'
                    "class TERRAIN_HILL_MODEL:\n"
                    '    """示例类。"""\n'
                    "    def calc_flanking_bonus(self, feature_forest: int) -> int:\n"
                    '        """示例方法。"""\n'
                    "        return self.UNIT_WARRIOR + feature_forest\n"
                ),
                ("TERRAIN_HILL", "FLANKING_BONUS", "FEATURE_FOREST", "UNIT_WARRIOR"),
            ),
        ],
    )
    def test_ast_gate_rejects_alias_bypasses_and_rule_identifiers(
        self,
        tmp_path: Path,
        case_name: str,
        source_body: str,
        expected_fragments: tuple[str, ...],
    ) -> None:
        runner_mod = _load_m4pkg4_runner_module()
        fake_foundation_dir = tmp_path / case_name
        fake_foundation_dir.mkdir()
        target_file = fake_foundation_dir / "sample_module.py"
        target_file.write_text(source_body, encoding="utf-8")

        scanned, _, violations = runner_mod._audit_foundation_ast(
            foundation_dir=fake_foundation_dir,
            check_runner_docstring=False,
        )
        assert scanned == 1
        assert violations, f"反例 {case_name} 预期触发 AST 违规，但实际为空"
        joined = "\n".join(violations)
        for fragment in expected_fragments:
            assert fragment in joined, f"反例 {case_name} 未命中预期片段 {fragment!r}，实际: {joined}"

    def test_ast_gate_accepts_clean_foundation_module(self, tmp_path: Path) -> None:
        runner_mod = _load_m4pkg4_runner_module()
        clean_dir = tmp_path / "clean_foundation"
        clean_dir.mkdir()
        (clean_dir / "clean_helper.py").write_text(
            '"""合法基础工具模块。"""\n'
            "from pathlib import Path\n\n"
            "def resolve_path(base: Path) -> Path:\n"
            '    """返回规范化路径。"""\n'
            "    return base.resolve()\n",
            encoding="utf-8",
        )

        scanned, public_symbols, violations = runner_mod._audit_foundation_ast(
            foundation_dir=clean_dir,
            check_runner_docstring=False,
        )
        assert scanned == 1
        assert public_symbols == 1
        assert violations == []
