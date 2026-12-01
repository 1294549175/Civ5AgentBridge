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

import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from civ5_agent_console.llm_gateway.errors import LlmConfigError
from civ5_agent_console.schemas.llm import PromptInjectionMode, RoleTier

ANTI_TOOL_CALL_GUARD_TEXT: str = (
    "[执行边界约束] 本次调用仅限基于已提供的上下文进行纯文本或结构化 JSON 推理输出，"
    "严禁调用任何本地文件读写、终端命令执行或外部 MCP 工具。"
)
"""当 `allow_mcp_tools=False` 时自动附加到系统提示词尾部的防误调工具声明。"""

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

    def _derive_workspace_dir(self, role_tier: RoleTier, mode: PromptInjectionMode) -> Path:
        """按白名单映射生成隔离工作区子目录路径，并执行防路径穿越校验。

        参数：
            role_tier: 角色层级白名单值。
            mode: 提示词注入模式白名单值。

        返回：
            位于 `workspace_root` 下的安全子目录绝对路径。
        """
        role_slug = _ROLE_TIER_SLUGS.get(role_tier)
        if role_slug is None:
            raise LlmConfigError(f"不支持的 role_tier 值: {role_tier!r}")

        mode_slug = _MODE_SLUGS.get(mode)
        if mode_slug is None:
            raise LlmConfigError(f"不支持的 PromptInjectionMode 值: {mode!r}")

        dir_name = f"{role_slug}_{mode_slug}"
        return self._assert_within_root(self._workspace_root / dir_name)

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
    ) -> str:
        """规范化系统指令正文，并在禁用 MCP 工具时附加防误调约束声明。"""
        normalized = system_prompt.strip()
        if allow_mcp_tools:
            return normalized
        if normalized:
            return f"{normalized}\n\n{ANTI_TOOL_CALL_GUARD_TEXT}"
        return ANTI_TOOL_CALL_GUARD_TEXT

    def prepare(
        self,
        role_tier: RoleTier,
        system_prompt: str,
        mode: PromptInjectionMode,
        *,
        allow_mcp_tools: bool = False,
    ) -> PreparedWorkspace:
        """为指定角色与注入模式准备隔离工作区并按需物化提示词文件。

        做什么：
            1. 规范化 `system_prompt`，当 `allow_mcp_tools=False` 时附加 `ANTI_TOOL_CALL_GUARD_TEXT`；
            2. 按 `(role_tier, mode)` 白名单派生并创建隔离工作区 `cwd`；
            3. 依据 `mode` 执行对应注入策略并清理对立模式残留：
               - `SKILL_WORKSPACE`：清理 `GEMINI.md`，原子写入 `.agents/skills/civ5-<role_slug>/SKILL.md`；
               - `RULE_WORKSPACE`：清理 `.agents/skills`，原子写入 `GEMINI.md`；
               - `INLINE_PROMPT`：清理 `GEMINI.md` 与 `.agents`，保持空目录并将完整指令放入 `prompt_prefix`。

        参数：
            role_tier: 决策/执行角色层级。
            system_prompt: 系统提示词正文。
            mode: 提示词注入模式（`SKILL_WORKSPACE` / `RULE_WORKSPACE` / `INLINE_PROMPT`）。
            allow_mcp_tools: 是否允许模型调用外部 MCP 工具；默认 `False` 并附加防误调声明。

        返回：
            包含受控 `cwd`、注入模式、消息前缀、注入文件路径与本次写盘状态的 `PreparedWorkspace`。
        """
        effective_instructions = self._compose_system_instructions(
            system_prompt,
            allow_mcp_tools=allow_mcp_tools,
        )
        cwd = self._derive_workspace_dir(role_tier, mode)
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


__all__: list[str] = [
    "ANTI_TOOL_CALL_GUARD_TEXT",
    "PreparedWorkspace",
    "PromptWorkspaceBuilder",
]
