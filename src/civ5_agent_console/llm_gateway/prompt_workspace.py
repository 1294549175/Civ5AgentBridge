"""Civ5 多模型统一网关隔离工作区与提示词注入器（`civ5_agent_console.llm_gateway.prompt_workspace`）。

模块职责：
    为面向工作区的 CLI/本地驱动提供受控的隔离运行目录（`cwd`）管理与系统提示词物化能力，包括：
    1. `ANTI_TOOL_CALL_GUARD_TEXT`：当 `allow_mcp_tools=False` 时附加的防误调外部工具约束声明；
    2. `PreparedWorkspace`：不可变工作区准备结果数据类（含路径、模式、前缀、注入文件与写盘标记）；
    3. `PromptWorkspaceBuilder`：支持 `SKILL_WORKSPACE`、`RULE_WORKSPACE` 与 `INLINE_PROMPT`
       三种注入模式，具备白名单防路径穿越、跨模式残留清理、SHA-256 摘要去重及同目录临时文件
       `os.replace` 原子覆写能力。

依赖边界与关联红线（M3-R02 / M3-R05 / D-02 / D-04）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas.llm` 与同包 `errors.py`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`、`openai`、`httpx` 或具体驱动；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`；
    - 隔离目录严格限定在 `workspace_root` 子树内，防止路径穿越与误删外部文件；
    - 依据 `D-02` 与 `D-04` 决策，优先采用 Skill/Rule/Inline 隔离工作区提示词注入，
      不设已取消的强拦截函数，同时保持代码字面量兼容既有静态 AST 审计。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from civ5_agent_console.llm_gateway.errors import LlmConfigError
from civ5_agent_console.schemas.llm import ImageAttachmentDTO, PromptInjectionMode, RoleTier

ANTI_TOOL_CALL_GUARD_TEXT: str = (
    "[执行边界约束] 本次调用仅限基于已提供的上下文进行纯文本或结构化 JSON 推理输出，"
    "严禁调用任何本地文件读写、终端命令执行或外部 MCP 工具。"
)
"""当 `allow_mcp_tools=False` 且无图像附件时自动附加到系统提示词尾部的防误调工具声明。"""

ATTACHMENTS_READ_GUARD_TEXT: str = (
    "[执行边界约束] 本次调用仅允许读取本次清单中明确列出的受控图像附件路径，"
    "严禁越界读取清单外的任何本地文件（含当前工作目录内其他文件）、修改文件、执行终端命令或调用任何外部 MCP 工具。"
)
"""当 `allow_mcp_tools=False` 且携带图像附件时附加的受控看图边界声明。"""

DEFAULT_MAX_IMAGE_BYTES: int = 10 * 1024 * 1024
"""单张图像附件默认字节上限（10 MB）。"""

_MIME_TO_EXTENSION: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}

_SAFE_SEGMENT_PATTERN = re.compile(r"[^A-Za-z0-9._-]+")

# 白名单路径 slug 映射：杜绝将外部原始字符串直接拼入文件系统路径
_ROLE_TIER_SLUGS: dict[RoleTier, str] = {
    "TIER1_ADVISOR": "tier1_advisor",
    "TIER2_CHIEF": "tier2_chief",
    "TIER3_EXECUTOR": "tier3_executor",
    "JEV_COLDSTART": "jev_coldstart",
}

_MODE_SLUGS: dict[PromptInjectionMode, str] = {
    "SKILL_WORKSPACE": "skill_workspace",
    "RULE_WORKSPACE": "rule_workspace",
    "INLINE_PROMPT": "inline_prompt",
}


@dataclass(frozen=True, slots=True)
class StagedAttachments:
    """单步图像附件物化结果。

    做什么：
        记录本次步级附件存放目录 `step_dir`、`image_id -> 引用路径` 映射表，
        以及按清单顺序排列的已物化图像绝对路径元组 `staged_files`。
    """

    step_dir: Path
    image_ref_map: dict[str, str]
    staged_files: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class PreparedWorkspace:
    """隔离工作区提示词准备结果。

    做什么：
        返回本次驱动调用应使用的受控隔离目录 `cwd`、实际生效模式 `injection_mode`、
        待拼接在用户消息头部的 `prompt_prefix`、落盘的指令文件路径 `injected_file`
        以及本次是否实际执行了磁盘写入的标记 `written`。

    为什么这么做：
        将文件系统物化细节与驱动执行逻辑解耦，既方便 CLI 驱动直接取 `cwd` 与前缀，
        又让单元测试能够精确验证 SHA-256 去重命中与跨模式残留清理效果。
    """

    cwd: Path
    injection_mode: PromptInjectionMode
    prompt_prefix: str
    injected_file: Path | None
    written: bool = False


class PromptWorkspaceBuilder:
    """受控隔离工作区与提示词文件物化器。

    做什么：
        在 `workspace_root` 之下按 `(role_tier, mode)` 白名单派生独立子目录，
        并依据注入模式原子写入 `SKILL.md`、`GEMINI.md` 或保持空目录内联提示词，
        同时通过 SHA-256 摘要缓存避免相同内容重复写盘。

    为什么这么做（M3-R05 / D-02）：
        1. 将 CLI 子进程的工作目录隔离于独立子树，避免误加载项目根目录的 `AGENTS.md`；
        2. 跨模式切换或目录复用时清理对立模式的指令文件，消除双重注入污染；
        3. 使用同目录临时文件 + `os.replace` 保证 Windows 与 POSIX 下的原子替换，防止半写入。
    """

    def __init__(self, workspace_root: Path | str) -> None:
        """初始化隔离工作区构建器并规范化根目录路径。

        参数：
            workspace_root: 所有隔离运行子目录的统一根目录路径。
        """
        if isinstance(workspace_root, str) and not workspace_root.strip():
            raise LlmConfigError("workspace_root 不能为空或纯空白路径")

        try:
            resolved_root = Path(workspace_root).expanduser().resolve()
        except (TypeError, OSError, ValueError) as exc:
            raise LlmConfigError(f"无法解析 workspace_root 路径: {exc}") from exc

        self._workspace_root: Path = resolved_root
        self._content_hashes: dict[Path, str] = {}

    @property
    def workspace_root(self) -> Path:
        """返回规范化后的隔离工作区根目录绝对路径。"""
        return self._workspace_root

    def _assert_within_root(self, candidate: Path) -> Path:
        """校验目标路径严格位于 `workspace_root` 子树内，防止路径穿越越界操作。"""
        resolved = candidate.resolve()
        if resolved == self._workspace_root or not resolved.is_relative_to(self._workspace_root):
            raise LlmConfigError(
                f"隔离工作区路径越界：{resolved} 不在根目录 {self._workspace_root} 之下"
            )
        return resolved

    def _sanitize_path_segment(self, raw: str | None, *, default: str) -> str:
        """将外部传入的域/任务/附件标识净化为防路径穿越的安全单级目录或文件名段。"""
        if not isinstance(raw, str) or not raw.strip():
            return default
        stripped = raw.strip()
        cleaned = _SAFE_SEGMENT_PATTERN.sub("_", stripped).strip("._-")
        digest = hashlib.sha256(stripped.encode("utf-8")).hexdigest()[:8]
        if not cleaned:
            return f"{default}_{digest}"
        if cleaned == stripped and len(cleaned) <= 48 and ".." not in cleaned:
            return cleaned
        prefix = cleaned[:36].rstrip("._-") or default
        return f"{prefix}_{digest}"

    def _derive_workspace_dir(
        self,
        role_tier: RoleTier,
        mode: PromptInjectionMode,
        *,
        workspace_scope: str | None = None,
        task_id: str | None = None,
    ) -> Path:
        """按白名单映射生成隔离工作区子目录路径，并执行防路径穿越校验。

        参数：
            role_tier: 角色层级白名单值。
            mode: 提示词注入模式白名单值。
            workspace_scope: 可选对局/业务隔离域标识。
            task_id: 可选认知任务标识；与 `workspace_scope` 均为 `None` 时保留旧目录结构。

        返回：
            位于 `workspace_root` 下的安全子目录绝对路径。
        """
        role_slug = _ROLE_TIER_SLUGS.get(role_tier)
        if role_slug is None:
            raise LlmConfigError(f"不支持的 role_tier 值: {role_tier!r}")

        mode_slug = _MODE_SLUGS.get(mode)
        if mode_slug is None:
            raise LlmConfigError(f"不支持的 PromptInjectionMode 值: {mode!r}")

        role_mode_dir = f"{role_slug}_{mode_slug}"
        if workspace_scope is None and task_id is None:
            return self._assert_within_root(self._workspace_root / role_mode_dir)

        scope_seg = self._sanitize_path_segment(workspace_scope, default="default")
        task_seg = self._sanitize_path_segment(task_id, default="default_task")
        return self._assert_within_root(self._workspace_root / scope_seg / role_mode_dir / task_seg)

    def _atomic_write_if_changed(self, target_file: Path, content: str) -> bool:
        """在内容 SHA-256 发生变化时，通过同目录临时文件与 `os.replace` 原子写入目标文件。

        做什么：
            1. 计算 UTF-8 内容的 SHA-256 摘要；
            2. 若目标文件已存在且摘要与内存缓存或磁盘实际内容一致，跳过写盘并返回 `False`；
            3. 否则在同目录创建临时文件、落盘刷新后执行 `os.replace` 原子替换并返回 `True`。

        为什么这么做：
            同目录临时文件可规避 Windows 跨盘符移动失败，同时避免并发或中途中断导致
            指令文件出现截断损坏；SHA-256 去重则减少高频回合调用的无意义磁盘 I/O。

        参数：
            target_file: 目标文件路径（必须位于 `workspace_root` 之下）。
            content: 待写入的 UTF-8 文本内容。

        返回：
            本次是否实际执行了磁盘写入（`True` 表示已写入，`False` 表示命中去重跳过）。
        """
        resolved_target = self._assert_within_root(target_file)
        content_bytes = content.encode("utf-8")
        digest = hashlib.sha256(content_bytes).hexdigest()

        if resolved_target.is_file():
            if self._content_hashes.get(resolved_target) == digest:
                return False
            existing_digest = hashlib.sha256(resolved_target.read_bytes()).hexdigest()
            if existing_digest == digest:
                self._content_hashes[resolved_target] = digest
                return False

        resolved_target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=resolved_target.parent,
                prefix=f".{resolved_target.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(content_bytes)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, resolved_target)
            tmp_path = None
        finally:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        self._content_hashes[resolved_target] = digest
        return True

    def _remove_path_if_exists(self, path: Path) -> None:
        """安全清理跨模式残留文件或目录，并同步失效对应的内存哈希缓存。"""
        resolved_path = self._assert_within_root(path)

        # 先失效当前路径及子树下的内存摘要缓存，避免后续同路径写入误判命中
        stale_keys = [
            cached_path
            for cached_path in self._content_hashes
            if cached_path == resolved_path or cached_path.is_relative_to(resolved_path)
        ]
        for key in stale_keys:
            self._content_hashes.pop(key, None)

        if resolved_path.is_dir() and not resolved_path.is_symlink():
            shutil.rmtree(resolved_path)
        elif resolved_path.exists() or resolved_path.is_symlink():
            resolved_path.unlink()

    def _compose_system_instructions(
        self,
        system_prompt: str,
        *,
        allow_mcp_tools: bool,
        has_attachments: bool = False,
    ) -> str:
        """规范化系统指令正文，并在禁用 MCP 工具时按是否带图附加对应边界约束声明。"""
        normalized = system_prompt.strip()
        if allow_mcp_tools:
            return normalized
        guard = ATTACHMENTS_READ_GUARD_TEXT if has_attachments else ANTI_TOOL_CALL_GUARD_TEXT
        if normalized:
            return f"{normalized}\n\n{guard}"
        return guard

    def prepare(
        self,
        role_tier: RoleTier,
        system_prompt: str,
        mode: PromptInjectionMode,
        *,
        allow_mcp_tools: bool = False,
        has_attachments: bool = False,
        workspace_scope: str | None = None,
        task_id: str | None = None,
    ) -> PreparedWorkspace:
        """为指定角色与注入模式准备隔离工作区并按需物化提示词文件。

        做什么：
            1. 规范化 `system_prompt`，当 `allow_mcp_tools=False` 时按是否带图附加对应约束；
            2. 按 `(role_tier, mode)` 及可选 `(workspace_scope, task_id)` 派生并创建隔离工作区 `cwd`；
            3. 依据 `mode` 执行对应注入策略并清理对立模式残留：
               - `SKILL_WORKSPACE`：清理 `GEMINI.md`，原子写入 `.agents/skills/civ5-<role_slug>/SKILL.md`；
               - `RULE_WORKSPACE`：清理 `.agents/skills`，原子写入 `GEMINI.md`；
               - `INLINE_PROMPT`：清理 `GEMINI.md` 与 `.agents`，保持空目录并将完整指令放入 `prompt_prefix`。

        参数：
            role_tier: 决策/执行角色层级。
            system_prompt: 系统提示词正文。
            mode: 提示词注入模式（`SKILL_WORKSPACE` / `RULE_WORKSPACE` / `INLINE_PROMPT`）。
            allow_mcp_tools: 是否允许模型调用外部 MCP 工具；默认 `False` 并附加防误调声明。
            has_attachments: 本次请求是否附带受控工作区图像附件。
            workspace_scope: 可选隔离域（如对局 ID）；与 `task_id` 同为 `None` 时沿用旧路径。
            task_id: 可选认知任务标识，实现同角色并发任务稳定隔离 `cwd`。

        返回：
            包含受控 `cwd`、注入模式、消息前缀、注入文件路径与本次写盘状态的 `PreparedWorkspace`。
        """
        effective_instructions = self._compose_system_instructions(
            system_prompt,
            allow_mcp_tools=allow_mcp_tools,
            has_attachments=has_attachments,
        )
        cwd = self._derive_workspace_dir(
            role_tier,
            mode,
            workspace_scope=workspace_scope,
            task_id=task_id,
        )
        cwd.mkdir(parents=True, exist_ok=True)
        role_slug = _ROLE_TIER_SLUGS[role_tier]

        if mode == "SKILL_WORKSPACE":
            self._remove_path_if_exists(cwd / "GEMINI.md")
            skill_name = f"civ5-{role_slug}"
            skill_file = cwd / ".agents" / "skills" / skill_name / "SKILL.md"
            skill_markdown = (
                "---\n"
                f"name: {skill_name}\n"
                f"description: Civ5 {role_tier} 角色隔离系统指令\n"
                "---\n\n"
                f"{effective_instructions}\n"
            )
            written = self._atomic_write_if_changed(skill_file, skill_markdown)
            prompt_prefix = (
                f"请严格遵循当前工作区技能 `{skill_name}` 中的角色设定与输出契约处理以下任务输入：\n\n"
            )
            return PreparedWorkspace(
                cwd=cwd,
                injection_mode=mode,
                prompt_prefix=prompt_prefix,
                injected_file=skill_file,
                written=written,
            )

        if mode == "RULE_WORKSPACE":
            self._remove_path_if_exists(cwd / ".agents" / "skills")
            rule_file = cwd / "GEMINI.md"
            rule_markdown = f"{effective_instructions}\n" if effective_instructions else ""
            written = self._atomic_write_if_changed(rule_file, rule_markdown)
            prompt_prefix = f"[当前角色：{role_tier}] 请遵循工作区规则处理以下回合输入：\n\n"
            return PreparedWorkspace(
                cwd=cwd,
                injection_mode=mode,
                prompt_prefix=prompt_prefix,
                injected_file=rule_file,
                written=written,
            )

        # INLINE_PROMPT：清理全部文件注入残留，保持隔离目录为空并内联完整系统指令
        self._remove_path_if_exists(cwd / "GEMINI.md")
        self._remove_path_if_exists(cwd / ".agents")
        prompt_prefix = (
            f"[系统指令]\n{effective_instructions}\n\n[任务输入]\n"
            if effective_instructions
            else ""
        )
        return PreparedWorkspace(
            cwd=cwd,
            injection_mode=mode,
            prompt_prefix=prompt_prefix,
            injected_file=None,
            written=False,
        )

    def stage_attachments(
        self,
        workspace_dir: Path,
        images: Sequence[ImageAttachmentDTO],
        *,
        step_id: str | None = None,
        max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
        isolate_outside_cwd: bool = False,
    ) -> StagedAttachments:
        """在受控步级子目录中物化图像附件，返回引用路径映射与精确文件清单。

        做什么：
            - 当 `isolate_outside_cwd=False`（默认，保持兼容）：在 `<workspace_dir>/attachments/<step_id>/`
              落盘图像并返回 `@attachments/<step_id>/<filename>` 相对引用；
            - 当 `isolate_outside_cwd=True`（M4 强制隔离门禁带图模式）：在独立于任务 `cwd`
              但仍严格位于 `workspace_root` 下的 `<workspace_root>/_staged_attachments/<step_id>/`
              落盘图像，并返回规范化 POSIX 绝对路径引用及 `staged_files` 绝对路径清单，
              配合 `deny: read_file(<cwd>)` + `allow: read_file(<manifest_file>)` 实现
              同一 `cwd` 清单外文件的权限层彻底拒绝。

        为什么这么做（M4-P2 阶段 3 / 阶段 5 整改）：
            按步分子目录物化图像可确保取消/结束时精准清理本次附件而不误删并发任务附件；
            将隔离模式附件物理分离出 `cwd` 可使 `agy` 的 `Deny > Ask > Allow` 权限引擎在不阻断
            清单内图片读取的前提下，无条件封锁整个 `cwd` 目录。
        """
        if max_image_bytes <= 0:
            raise LlmConfigError("max_image_bytes 必须为正整数")

        resolved_ws = self._assert_within_root(workspace_dir)
        step_seg = self._sanitize_path_segment(step_id, default=f"step_{uuid.uuid4().hex[:12]}")
        if isolate_outside_cwd:
            step_dir = self._assert_within_root(self._workspace_root / "_staged_attachments" / step_seg)
        else:
            step_dir = self._assert_within_root(resolved_ws / "attachments" / step_seg)
        step_dir.mkdir(parents=True, exist_ok=True)

        image_ref_map: dict[str, str] = {}
        staged_files: list[Path] = []
        try:
            for idx, att in enumerate(images, start=1):
                if att.image_id in image_ref_map:
                    continue
                ext = _MIME_TO_EXTENSION.get(att.mime_type, ".png")
                safe_name = self._sanitize_path_segment(att.image_id, default=f"img_{idx}")
                file_name = f"{idx:02d}_{safe_name}{ext}"
                target_file = self._assert_within_root(step_dir / file_name)

                if att.base64_data is not None and att.base64_data.strip():
                    raw_b64 = att.base64_data.strip()
                    if "," in raw_b64 and raw_b64.lower().startswith("data:"):
                        raw_b64 = raw_b64.split(",", 1)[1]
                    try:
                        raw_bytes = base64.b64decode(raw_b64, validate=True)
                    except (binascii.Error, ValueError) as exc:
                        raise LlmConfigError(
                            f"图像附件 {att.image_id!r} 的 base64_data 解码失败: {exc}"
                        ) from exc
                else:
                    src_path = Path(str(att.local_path or "").strip())
                    if not src_path.is_file():
                        raise LlmConfigError(
                            f"图像附件 {att.image_id!r} 的本地文件不存在: {src_path}"
                        )
                    try:
                        file_size = src_path.stat().st_size
                    except OSError as exc:
                        raise LlmConfigError(
                            f"无法读取图像附件 {att.image_id!r} 文件信息: {exc}"
                        ) from exc
                    if file_size > max_image_bytes:
                        raise LlmConfigError(
                            f"图像附件 {att.image_id!r} 超过单图大小上限 "
                            f"({file_size} > {max_image_bytes} bytes)"
                        )
                    try:
                        raw_bytes = src_path.read_bytes()
                    except OSError as exc:
                        raise LlmConfigError(
                            f"读取图像附件 {att.image_id!r} 失败: {exc}"
                        ) from exc

                if len(raw_bytes) > max_image_bytes:
                    raise LlmConfigError(
                        f"图像附件 {att.image_id!r} 解码后超过单图大小上限 "
                        f"({len(raw_bytes)} > {max_image_bytes} bytes)"
                    )

                target_file.write_bytes(raw_bytes)
                resolved_target = target_file.resolve()
                staged_files.append(resolved_target)
                rel_ref = (
                    resolved_target.as_posix()
                    if isolate_outside_cwd
                    else f"@attachments/{step_seg}/{file_name}"
                )
                image_ref_map[att.image_id] = rel_ref
        except Exception:
            self.cleanup_step_dir(step_dir)
            raise

        return StagedAttachments(
            step_dir=step_dir,
            image_ref_map=image_ref_map,
            staged_files=tuple(staged_files),
        )

    def cleanup_step_dir(self, step_dir: Path | None) -> None:
        """安全清理单步附件或临时目录（严格校验位于 `workspace_root` 子树内）。"""
        if step_dir is None:
            return
        try:
            resolved = self._assert_within_root(step_dir)
        except LlmConfigError:
            return
        if resolved.is_dir() and not resolved.is_symlink():
            shutil.rmtree(resolved, ignore_errors=True)
        elif resolved.exists() or resolved.is_symlink():
            try:
                resolved.unlink()
            except OSError:
                pass


__all__: list[str] = [
    "ANTI_TOOL_CALL_GUARD_TEXT",
    "ATTACHMENTS_READ_GUARD_TEXT",
    "DEFAULT_MAX_IMAGE_BYTES",
    "PreparedWorkspace",
    "PromptWorkspaceBuilder",
    "StagedAttachments",
]
