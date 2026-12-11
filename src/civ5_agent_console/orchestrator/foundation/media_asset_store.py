"""不可变态势图资产存储实现（`MediaAssetStore`，实现 `MediaAssetStorePort`）。

模块职责：
    负责将离屏渲染生成的 PNG 态势图及其视口/短码元数据持久化至本地磁盘，
    以全局 `_index.json` 作为资产发布权威，对外提供轻量 `ImageRefDTO` 签发、
    冷启动本地路径延迟解析、元数据与短码无损还原及按对局回合升序列举能力。

依赖边界与关联红线（M4-R01 / M4-R02 / M4-R04 / M4-R08 / P4-D1 / AC-03）：
    - 仅依赖 Python 标准库、`pydantic`、`civ5_agent_console.schemas.orchestrator`、
      `civ5_agent_console.orchestrator.ports` 与同包 `._storage`；
    - 严禁导入 `llm_gateway`、`mcp`、`langgraph`、`PIL`、`textual` 或兄弟编排子包；
    - 严禁调用 `print()`、直接访问 `sys.stdout` 或使用动态导入；
    - 返回的 `ImageRefDTO` 仅含轻量引用元数据，严禁混入 PNG 二进制字节或 Base64 载荷。
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
import hashlib
import json
from pathlib import Path
import threading
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from civ5_agent_console.orchestrator.ports import (
    MediaAssetNotFoundError,
    OrchestratorConfigError,
)
from civ5_agent_console.schemas.orchestrator import (
    ImageRefDTO,
    MapViewportSpecDTO,
    ShortCodeEntryDTO,
)

from ._storage import (
    ManagedLockedIoExecutor,
    atomic_write_bytes,
    atomic_write_json,
    encode_game_dir_name,
    ensure_contained_path,
    resolve_foundation_root,
    utc_now_iso,
    validate_safe_game_id,
    validate_safe_turn_number,
)

# 标准 PNG 8 字节文件头魔数
_PNG_MAGIC_HEADER: bytes = b"\x89PNG\r\n\x1a\n"

# 非法 image_ref_id 的安全占位符（确保构造 MediaAssetNotFoundError 时不触发底层 ValueError）
_INVALID_IMAGE_REF_PLACEHOLDER: str = "<invalid_image_ref_id>"

# 全局媒体索引互斥锁键
_MEDIA_INDEX_LOCK_KEY: str = "__media_index__"

# 索引文件模式版本
_INDEX_SCHEMA_VERSION: int = 1

# 非法 image_ref_id 禁止字符集合（覆盖路径分隔符、空字节及 Windows 非法路径/通配符字符）
_FORBIDDEN_IMAGE_REF_CHARS: frozenset[str] = frozenset(
    {"/", "\\", ":", "\x00", "<", ">", '"', "|", "?", "*"}
)


def _is_valid_lookup_image_ref_id(image_ref_id: Any) -> bool:
    """校验查询入参 `image_ref_id` 是否满足基础安全标识符格式。

    原因：
        `resolve_local_path` 与 `get_asset_meta` 需拦截非字符串、空/空白、路径分隔符、
        控制字符、`".."` 以及 Windows 非法路径/通配符字符，并统一转换为带安全非空占位符的
        `MediaAssetNotFoundError`。
    """
    if not isinstance(image_ref_id, str):
        return False
    if not image_ref_id or image_ref_id != image_ref_id.strip():
        return False
    if len(image_ref_id) > 128:
        return False
    if ".." in image_ref_id:
        return False
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in image_ref_id):
        return False
    if any(ch in _FORBIDDEN_IMAGE_REF_CHARS for ch in image_ref_id):
        return False
    return True


def _is_safe_index_rel_path(rel_path: Any) -> bool:
    """校验 `_index.json` 中记录的相对路径字段为无锚点纯相对路径。

    做什么：
        确认路径为非空字符串、无首尾空白、无控制字符、非绝对路径、无盘符/根锚点、
        非 Windows 盘符相对形式（如 `D:foo`），且路径段非空且不含 `".."`。

    原因：
        防止损坏或被篡改的索引记录携带绝对路径或半锚定路径，在拼接 `self._root_dir / rel_path`
        时静默重置目录根。
    """
    if not isinstance(rel_path, str):
        return False
    if not rel_path or rel_path != rel_path.strip():
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in rel_path):
        return False
    if len(rel_path) >= 2 and rel_path[1] == ":" and rel_path[0].isascii() and rel_path[0].isalpha():
        return False

    candidate = Path(rel_path)
    if candidate.is_absolute() or bool(candidate.drive) or bool(candidate.anchor):
        return False
    if not candidate.parts or ".." in candidate.parts:
        return False
    return True


def _is_intact_png_file(png_path: Path, expected_ref: ImageRefDTO) -> bool:
    """核验磁盘 PNG 实体文件字节完好性（非空、PNG 魔数、字节长度与 SHA-256 摘要）。

    做什么：
        读取 `png_path` 全部字节，依次核验文件存在且为常规文件、字节非空、以标准 8 字节 PNG
        魔数开头、实际字节数等于 `expected_ref.byte_size`，且 SHA-256 十六进制摘要等于
        `expected_ref.sha256`；读盘出现 `OSError` 时返回 `False`。

    原因（AC-03.4）：
        防止被截断为空、魔数损坏或同长度内容被篡改的损坏 PNG 资产被 `list_turn_assets` 误报为完好资产。
    """
    if not png_path.is_file():
        return False
    try:
        raw_bytes = png_path.read_bytes()
    except OSError:
        return False
    if not raw_bytes or not raw_bytes.startswith(_PNG_MAGIC_HEADER):
        return False
    if len(raw_bytes) != expected_ref.byte_size:
        return False
    return hashlib.sha256(raw_bytes).hexdigest() == expected_ref.sha256


class MediaAssetStore:
    """不可变态势图资产本地存储实现（对齐 `MediaAssetStorePort` 全部 4 个方法）。

    做什么：
        1. 将 PNG 文件、同级 `.meta.json` 与全局发布索引 `_index.json` 组织于
           `<media_root>/<game_dir>/turn_{turn_number:04d}/` 目录树下；
        2. `put_png` 严格按「写 PNG → 写 `.meta.json` → 原子更新 `_index.json`」三步发布，
           中途失败尽力清理未提交孤儿文件；
        3. `resolve_local_path` 同步解析本地 PNG 绝对路径，缓存未命中时自动重读 `_index.json`
           支撑进程重启冷启动；
        4. `get_asset_meta` 与 `list_turn_assets` 均以权威索引与磁盘实存为准，自动防御孤儿或损坏项。

    为什么这么做（P4-D1 / M4-R04 / AC-03）：
        将态势图实体外置在受控本地目录中，使 LangGraph Checkpoint 与对话消息轨仅携带轻量 `ImageRefDTO`，
        同时通过 Base32 对局目录隔离与重解析点审计保障 Windows/POSIX 跨平台并发与安全可靠。
    """

    def __init__(self, root_dir: Path | str | None = None) -> None:
        """初始化 `MediaAssetStore` 并立即校验存储根目录的路径与重解析点安全性。

        参数：
            root_dir: 可选显式媒体存储根目录；未提供时默认使用 `<repo_root>/data/m4_foundation/media`。
        """
        if root_dir is None:
            resolved_root = resolve_foundation_root(subdir="media")
        else:
            resolved_root = resolve_foundation_root(root_dir)
        ensure_contained_path(resolved_root, resolved_root)
        self._root_dir: Path = resolved_root
        self._index_path: Path = self._root_dir / "_index.json"
        self._index_lock: threading.RLock = threading.RLock()
        self._index_cache: dict[str, dict[str, Any]] = {}
        self._io: ManagedLockedIoExecutor = ManagedLockedIoExecutor()

    def _load_index_from_disk_sync(self) -> dict[str, dict[str, Any]]:
        """在索引锁与安全路径校验保护下从磁盘读取 `_index.json` 并返回索引映射副本。"""
        with self._index_lock:
            index_path = ensure_contained_path(self._root_dir, self._index_path)
            if not index_path.is_file():
                return {}
            try:
                raw = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise OrchestratorConfigError(
                    f"读取媒体资产索引失败: {index_path}",
                    details={"index_path": str(index_path), "error": str(exc)},
                ) from exc

            if not isinstance(raw, dict):
                raise OrchestratorConfigError(
                    "媒体资产索引根结构必须为 JSON 对象",
                    details={"index_path": str(index_path)},
                )
            assets = raw.get("assets", {})
            if not isinstance(assets, dict):
                raise OrchestratorConfigError(
                    "媒体资产索引 assets 字段必须为 JSON 对象",
                    details={"index_path": str(index_path)},
                )
            parsed: dict[str, dict[str, Any]] = {}
            for ref_id, entry in assets.items():
                if isinstance(ref_id, str) and isinstance(entry, dict):
                    parsed[ref_id] = dict(entry)
            return parsed

    def _refresh_index_cache_sync(self) -> dict[str, dict[str, Any]]:
        """在索引锁保护下从磁盘刷新内存热索引缓存并返回最新索引快照副本。"""
        with self._index_lock:
            loaded = self._load_index_from_disk_sync()
            self._index_cache = {ref_id: dict(entry) for ref_id, entry in loaded.items()}
            return {ref_id: dict(entry) for ref_id, entry in loaded.items()}

    def _resolve_entry_and_png_sync(self, image_ref_id: str) -> tuple[dict[str, Any], Path]:
        """在索引锁保护下解析索引条目副本并核验对应本地 PNG 路径真实存在。

        原因：
            供 `resolve_local_path` 与 `get_asset_meta` 共用，避免先解析路径再二次查缓存的
            TOCTOU 窗口，同时统一拦截非法 ID、不安全索引相对路径、重解析点与缺失 PNG。
        """
        if not _is_valid_lookup_image_ref_id(image_ref_id):
            raise MediaAssetNotFoundError(
                _INVALID_IMAGE_REF_PLACEHOLDER,
                message="态势图引用 ID 格式非法",
                details={"reason": "invalid_image_ref_id"},
            )

        with self._index_lock:
            cached = self._index_cache.get(image_ref_id)
            if cached is None:
                loaded = self._refresh_index_cache_sync()
                cached = loaded.get(image_ref_id)
            if cached is None:
                raise MediaAssetNotFoundError(image_ref_id)
            entry = dict(cached)

        png_rel_path = entry.get("png_rel_path")
        if not _is_safe_index_rel_path(png_rel_path):
            raise MediaAssetNotFoundError(image_ref_id)

        png_path = ensure_contained_path(self._root_dir, self._root_dir / png_rel_path)
        if not png_path.is_file():
            raise MediaAssetNotFoundError(
                image_ref_id,
                message=f"态势图实体 PNG 文件缺失: {image_ref_id}",
                details={"reason": "png_file_missing"},
            )
        return entry, png_path

    def _parse_meta_file_sync(
        self,
        meta_path: Path,
    ) -> tuple[ImageRefDTO, list[ShortCodeEntryDTO]]:
        """读取并校验 `.meta.json` 文件，还原 `(ImageRefDTO, list[ShortCodeEntryDTO])`。"""
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("meta.json 根节点必须为 JSON 对象")
        image_ref = ImageRefDTO.model_validate(raw.get("image_ref"))
        if "short_codes" not in raw or not isinstance(raw["short_codes"], list):
            raise ValueError("meta.json 缺少合法的 short_codes 列表字段")
        raw_short_codes = raw["short_codes"]
        short_codes = [ShortCodeEntryDTO.model_validate(item) for item in raw_short_codes]
        return image_ref, short_codes

    async def put_png(
        self,
        game_id: str,
        turn_number: int,
        png_bytes: bytes,
        viewport: MapViewportSpecDTO,
        short_codes: Sequence[ShortCodeEntryDTO],
    ) -> ImageRefDTO:
        """异步落盘渲染 PNG 与视口/短码元数据，返回全局唯一不可变 `ImageRefDTO`。

        做什么：
            1. 校验 `game_id`、`turn_number`、非空且带标准 PNG 魔数的 `png_bytes`、`viewport` 与 `short_codes`；
            2. 计算 64 位小写 SHA-256、字节大小、UTC 创建时间与唯一 `image_ref_id`；
            3. 在受管互斥锁下依次原子写入 PNG、`.meta.json` 并原子发布 `_index.json`，
               若中途失败则尽力清理未提交的孤儿文件。

        为什么这么做（AC-03.2）：
            以 `_index.json` 作为最终发布提交点，可杜绝半成品引用暴露给 `list_turn_assets` 或冷启动实例。
        """
        validated_game_id = validate_safe_game_id(game_id)
        validated_turn = validate_safe_turn_number(turn_number)

        if not isinstance(png_bytes, bytes) or not png_bytes:
            raise OrchestratorConfigError("png_bytes 必须为非空 bytes")
        if not png_bytes.startswith(_PNG_MAGIC_HEADER):
            raise OrchestratorConfigError("png_bytes 缺少标准 PNG 文件头魔数")
        if not isinstance(viewport, MapViewportSpecDTO):
            raise OrchestratorConfigError(
                f"viewport 必须为 MapViewportSpecDTO，实际收到: {type(viewport).__name__}"
            )
        if isinstance(short_codes, (str, bytes)) or not isinstance(short_codes, Sequence):
            raise OrchestratorConfigError("short_codes 必须为 ShortCodeEntryDTO 序列")

        validated_short_codes: list[ShortCodeEntryDTO] = []
        for idx, item in enumerate(short_codes):
            if not isinstance(item, ShortCodeEntryDTO):
                raise OrchestratorConfigError(
                    f"short_codes[{idx}] 必须为 ShortCodeEntryDTO，实际收到: {type(item).__name__}"
                )
            validated_short_codes.append(item.model_copy(deep=True))

        sha256_hex = hashlib.sha256(png_bytes).hexdigest()
        byte_size = len(png_bytes)
        created_at_iso = utc_now_iso()
        image_ref_id = f"img_t{validated_turn:04d}_{uuid4().hex[:12]}"

        try:
            image_ref = ImageRefDTO(
                image_ref_id=image_ref_id,
                game_id=validated_game_id,
                turn_number=validated_turn,
                viewport=viewport.model_copy(deep=True),
                sha256=sha256_hex,
                byte_size=byte_size,
                created_at_iso=created_at_iso,
            )
        except ValidationError as exc:
            raise OrchestratorConfigError(
                f"构造态势图引用 DTO 失败: {exc}",
                details={
                    "game_id": validated_game_id,
                    "turn_number": validated_turn,
                },
            ) from exc

        game_dir = encode_game_dir_name(validated_game_id)
        turn_dir = f"turn_{validated_turn:04d}"
        png_rel_path = f"{game_dir}/{turn_dir}/{image_ref_id}.png"
        meta_rel_path = f"{game_dir}/{turn_dir}/{image_ref_id}.meta.json"
        meta_payload = {
            "image_ref": image_ref.model_dump(mode="json"),
            "short_codes": [sc.model_dump(mode="json") for sc in validated_short_codes],
        }

        def _commit_sync() -> ImageRefDTO:
            png_path = ensure_contained_path(self._root_dir, self._root_dir / png_rel_path)
            meta_path = ensure_contained_path(self._root_dir, self._root_dir / meta_rel_path)
            index_path = ensure_contained_path(self._root_dir, self._index_path)

            wrote_png = False
            wrote_meta = False
            try:
                atomic_write_bytes(png_path, png_bytes)
                wrote_png = True

                atomic_write_json(meta_path, meta_payload)
                wrote_meta = True

                with self._index_lock:
                    index_assets = self._load_index_from_disk_sync()
                    index_assets[image_ref_id] = {
                        "image_ref_id": image_ref_id,
                        "game_id": validated_game_id,
                        "turn_number": validated_turn,
                        "created_at_iso": created_at_iso,
                        "png_rel_path": png_rel_path,
                        "meta_rel_path": meta_rel_path,
                    }
                    atomic_write_json(
                        index_path,
                        {
                            "version": _INDEX_SCHEMA_VERSION,
                            "assets": index_assets,
                        },
                    )
                    self._index_cache = {
                        ref_id: dict(item) for ref_id, item in index_assets.items()
                    }
                return image_ref
            except BaseException:
                if wrote_meta:
                    try:
                        meta_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                if wrote_png:
                    try:
                        png_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                raise

        return await self._io.run_locked(_MEDIA_INDEX_LOCK_KEY, _commit_sync)

    def resolve_local_path(self, image_ref_id: str) -> Path:
        """校验并解析 `image_ref_id` 对应的本地磁盘 PNG 绝对路径，缺失时抛 `MediaAssetNotFoundError`。

        做什么：
            1. 拦截非法格式 `image_ref_id`，以安全非空占位符 `'<invalid_image_ref_id>'` 构造并抛出
               `MediaAssetNotFoundError`（绝不泄露底层 `ValueError`）；
            2. 优先查询内存热缓存，未命中时从磁盘重读 `_index.json` 以支撑全新实例冷启动；
            3. 经 `ensure_contained_path` 核验重解析点与目录边界，并确认磁盘 PNG 实体文件存在。

        为什么这么做（AC-03.3）：
            `ModelFactory` 出站读图与 `M6-Lite` 看图窗均依赖本同步方法获取安全、真实存在的 PNG 绝对路径。
        """
        _, png_path = self._resolve_entry_and_png_sync(image_ref_id)
        return png_path

    async def get_asset_meta(
        self,
        image_ref_id: str,
    ) -> tuple[ImageRefDTO, list[ShortCodeEntryDTO]]:
        """按资产 ID 异步读取 `ImageRefDTO` 与其锚定的短码索引快照。

        做什么：
            复用 `_resolve_entry_and_png_sync` 在单次索引查找中确认条目有效且底层 PNG 文件完好存在，
            再校验 `.meta.json` 相对路径安全性、文件实存及反序列化后的 `image_ref_id` 一致性。

        为什么这么做（AC-03.4）：
            消除“解析路径后再二次查缓存”的并发 TOCTOU 窗口，同时防止“`.meta.json` 残存但 PNG 已丢失”
            或元数据内 `image_ref_id` 被篡改不匹配的损坏项被误判为可用资产。
        """

        def _read_meta_sync() -> tuple[ImageRefDTO, list[ShortCodeEntryDTO]]:
            entry, _ = self._resolve_entry_and_png_sync(image_ref_id)

            meta_rel_path = entry.get("meta_rel_path")
            if not _is_safe_index_rel_path(meta_rel_path):
                raise MediaAssetNotFoundError(image_ref_id)

            meta_path = ensure_contained_path(self._root_dir, self._root_dir / meta_rel_path)
            if not meta_path.is_file():
                raise MediaAssetNotFoundError(
                    image_ref_id,
                    message=f"态势图元数据文件缺失: {image_ref_id}",
                    details={"reason": "meta_file_missing"},
                )
            try:
                image_ref, short_codes = self._parse_meta_file_sync(meta_path)
            except (OSError, ValueError, ValidationError) as exc:
                raise MediaAssetNotFoundError(
                    image_ref_id,
                    message=f"态势图元数据文件损坏: {image_ref_id}",
                    details={"reason": "meta_file_corrupted", "error": str(exc)},
                ) from exc

            if image_ref.image_ref_id != image_ref_id:
                raise MediaAssetNotFoundError(
                    image_ref_id,
                    message=f"态势图元数据引用 ID 与请求不匹配: {image_ref_id}",
                    details={
                        "reason": "meta_image_ref_id_mismatch",
                        "actual_image_ref_id": image_ref.image_ref_id,
                    },
                )
            return image_ref, short_codes

        return await asyncio.to_thread(_read_meta_sync)

    async def list_turn_assets(self, game_id: str, turn_number: int) -> list[ImageRefDTO]:
        """异步列出指定对局与回合已生成的全部完好态势图引用列表。

        做什么：
            校验 `game_id` 与 `turn_number`，在索引锁保护下基于权威 `_index.json` 筛选匹配条目，
            核验相对路径安全性、PNG 与 `.meta.json` 均完好存在且反序列化 `image_ref_id` 与索引键一致
            （自动跳过孤儿或损坏项），最终按 `(created_at_iso, image_ref_id)` 升序返回。

        为什么这么做（AC-03.4）：
            确保对外暴露的每一条 `ImageRefDTO` 均可被 `resolve_local_path` 与 `get_asset_meta` 正常消费，
            并在跨对局（含 Windows 大小写变体）与冷启动重启场景下保持严格隔离与确定性排序。
        """
        validated_game_id = validate_safe_game_id(game_id)
        validated_turn = validate_safe_turn_number(turn_number)

        def _list_sync() -> list[ImageRefDTO]:
            ensure_contained_path(self._root_dir, self._root_dir)
            game_dir_path = self._root_dir / encode_game_dir_name(validated_game_id)
            turn_dir_path = game_dir_path / f"turn_{validated_turn:04d}"
            ensure_contained_path(self._root_dir, turn_dir_path)

            with self._index_lock:
                index_assets = self._refresh_index_cache_sync()
            if not index_assets:
                return []

            results: list[ImageRefDTO] = []
            for ref_id, entry in index_assets.items():
                if entry.get("game_id") != validated_game_id:
                    continue
                entry_turn = entry.get("turn_number")
                if isinstance(entry_turn, bool) or entry_turn != validated_turn:
                    continue

                png_rel_path = entry.get("png_rel_path")
                meta_rel_path = entry.get("meta_rel_path")
                if not _is_safe_index_rel_path(png_rel_path) or not _is_safe_index_rel_path(
                    meta_rel_path
                ):
                    continue

                png_path = ensure_contained_path(self._root_dir, self._root_dir / png_rel_path)
                meta_path = ensure_contained_path(self._root_dir, self._root_dir / meta_rel_path)
                if not png_path.is_file() or not meta_path.is_file():
                    continue

                try:
                    image_ref, _ = self._parse_meta_file_sync(meta_path)
                except (OSError, ValueError, ValidationError):
                    continue

                if (
                    image_ref.image_ref_id != ref_id
                    or image_ref.game_id != validated_game_id
                    or image_ref.turn_number != validated_turn
                ):
                    continue
                if not _is_intact_png_file(png_path, image_ref):
                    continue
                results.append(image_ref)

            results.sort(key=lambda ref: (ref.created_at_iso, ref.image_ref_id))
            return results

        return await asyncio.to_thread(_list_sync)


__all__: list[str] = ["MediaAssetStore"]
