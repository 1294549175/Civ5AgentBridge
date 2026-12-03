"""Civ5 MCP Server 写安全守卫（`civ5_agent_console.mcp_server.safety_guard`）。

模块职责：
    实现写安全双层护栏 `WriteSafetyGuard`（覆盖 V1 3 类与 M2-V2 5 类共 8 类高危风险分类）：
    1. 一级只读守卫（`--read-only`）：同步拦截全部写工具并返回 `ReadOnlyBlockedDTO`；
    2. 二级高危二次确认守卫（`DECLARE_WAR`、`CITY_PURCHASE`、`END_TURN`、
       `UNIT_MISSION_HIGH_RISK`、`CITY_DESTRUCTIVE`、`IDEOLOGY_REVOLUTION`、
       `DIPLOMACY_HIGH_RISK`、`ESPIONAGE_COUP`）：
       基于 `asyncio.Lock` 提供 `confirm_token` 签发、参数 SHA-256 指纹绑定
       （含 `runtime_mode` 防跨模式重放）、TTL 过期淘汰、池上限淘汰与单次原子核销，
       天然兼容人在环（Human-in-the-Loop）审批干涉与无人值守（Unattended）AI 自主两步确认。

依赖边界与关联红线（M2-R01 / M2-R05 / M2-R06）：
    - 仅允许依赖 Python 标准库、`civ5_agent_console.schemas` 及同包 `.config`、`.errors`；
    - 严禁导入 `mcp`、`sqlite3`、`httpx`、`anyio` 或同包 `sqlite_ipc` / `mock_sandbox` /
      `snapshot_store` / `normalizer` / `runtime` / `server` / `cli`；
    - 严禁包含任何 `print()` 调用或访问 `sys.stdout`。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from civ5_agent_console.schemas import (
    ConfirmRequiredDTO,
    ReadOnlyBlockedDTO,
    RiskCategoryLiteral,
)

from .config import McpServerConfig
from .errors import ReadOnlyViolationError


@dataclass(slots=True)
class _ConfirmRecord:
    """内部待消费二次确认令牌记录。"""

    token: str
    tool_name: str
    risk_category: RiskCategoryLiteral
    params_hash: str
    issued_at_epoch: float
    expires_at_epoch: float


class WriteSafetyGuard:
    """Civ5 MCP Server 写安全守卫（`--read-only` 总闸 + 高危 `confirm_token` 管理器）。

    为什么要这样做：
        将只读模式拦截与高危写动作（宣战、城市购买、结束回合）的两步确认收敛至单一
        有锁守卫，确保 `MOCK` 与 `LIVE` 双模式共用完全一致的防误触、防重放与参数篡改校验。

    参数：
        read_only: 是否启用只读模式拦截全部写工具。
        confirm_ttl_sec: 二次确认令牌有效时长（秒），必须为大于 `0.0` 的有限浮点数。
        max_pending_tokens: 待消费令牌池最大容量，必须为 `>= 1` 的整数。
        clock: 可选单调/虚拟时钟函数（返回 epoch 秒数），默认 `time.time`。

    异常：
        ValueError: 当 `confirm_ttl_sec` 或 `max_pending_tokens` 非法时抛出。
    """

    def __init__(
        self,
        *,
        read_only: bool = False,
        confirm_ttl_sec: float = 60.0,
        max_pending_tokens: int = 128,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if (
            isinstance(confirm_ttl_sec, bool)
            or not isinstance(confirm_ttl_sec, (int, float))
            or math.isnan(float(confirm_ttl_sec))
            or math.isinf(float(confirm_ttl_sec))
            or float(confirm_ttl_sec) <= 0.0
        ):
            raise ValueError(
                f"confirm_ttl_sec 必须为大于 0.0 的有限浮点数，收到：{confirm_ttl_sec!r}"
            )
        if isinstance(max_pending_tokens, bool) or not isinstance(max_pending_tokens, int) or max_pending_tokens < 1:
            raise ValueError(
                f"max_pending_tokens 必须为大于等于 1 的整数，收到：{max_pending_tokens!r}"
            )

        self._read_only: bool = bool(read_only)
        self._confirm_ttl_sec: float = float(confirm_ttl_sec)
        self._max_pending_tokens: int = max_pending_tokens
        self._clock: Callable[[], float] = time.time if clock is None else clock
        self._guard_lock: asyncio.Lock = asyncio.Lock()
        self._pending_tokens: dict[str, _ConfirmRecord] = {}

    @classmethod
    def from_config(
        cls,
        config: McpServerConfig,
        *,
        clock: Callable[[], float] | None = None,
    ) -> WriteSafetyGuard:
        """从集中配置 `McpServerConfig` 构造 `WriteSafetyGuard` 实例。"""
        return cls(
            read_only=config.read_only,
            confirm_ttl_sec=config.confirm_token_ttl_sec,
            clock=clock,
        )

    @property
    def read_only(self) -> bool:
        """是否处于只读模式（`--read-only`）。"""
        return self._read_only

    @property
    def confirm_ttl_sec(self) -> float:
        """二次确认令牌有效期（秒）。"""
        return self._confirm_ttl_sec

    @property
    def max_pending_tokens(self) -> int:
        """待消费令牌池最大容量上限。"""
        return self._max_pending_tokens

    @property
    def pending_count(self) -> int:
        """当前池中待消费令牌数量。"""
        return len(self._pending_tokens)

    def assert_writable(self, tool_name: str) -> ReadOnlyBlockedDTO | None:
        """一级只读守卫：若处于 `--read-only` 模式则返回 `ReadOnlyBlockedDTO`，否则返回 `None`。"""
        if self._read_only:
            return ReadOnlyViolationError(
                f"当前 MCP Server 处于只读模式（--read-only），已拦截写工具 `{tool_name}`。"
            ).to_read_only_blocked_dto(tool_name)
        return None

    @staticmethod
    def compute_params_hash(tool_name: str, canonical_params: Mapping[str, Any]) -> str:
        """计算工具名与规范化业务参数（自动排除 `confirm_token`）的 SHA-256 指纹。"""
        sanitized = {k: v for k, v in canonical_params.items() if k != "confirm_token"}
        payload = {"tool": tool_name, "params": sanitized}
        serialized = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def purge_expired_tokens(self, now_epoch: float | None = None) -> int:
        """清理所有 `expires_at_epoch <= now` 的过期令牌，返回被清理的条数。"""
        now = float(self._clock()) if now_epoch is None else float(now_epoch)
        expired_keys = [
            token
            for token, record in self._pending_tokens.items()
            if record.expires_at_epoch <= now
        ]
        for token in expired_keys:
            del self._pending_tokens[token]
        return len(expired_keys)

    async def clear_pending_tokens(self) -> int:
        """在模式热切换时原子清空全部待消费令牌，彻底阻断跨模式重放。"""
        async with self._guard_lock:
            cleared = len(self._pending_tokens)
            self._pending_tokens.clear()
            return cleared

    async def verify_or_issue_confirmation(
        self,
        tool_name: str,
        risk_category: RiskCategoryLiteral,
        canonical_params: Mapping[str, Any],
        confirm_token: str | None,
        action_summary: str,
        preview_details: Mapping[str, Any] | None = None,
    ) -> ConfirmRequiredDTO | None:
        """二级高危写守卫：核销有效 `confirm_token` 放行，或签发新令牌清单。

        为什么要这样做：
            在 `self._guard_lock` 临界区内完成校验、单次核销、过期清理与容量淘汰，
            保证高并发 `asyncio.gather` 下同一令牌最多只能放行一次，且无关参数错误请求
            不会误删池中原合法令牌。
        """
        async with self._guard_lock:
            now = float(self._clock())
            params_hash = self.compute_params_hash(tool_name, canonical_params)
            rejected_reason: str | None = None

            if confirm_token:
                record = self._pending_tokens.get(confirm_token)
                if record is None:
                    rejected_reason = "TOKEN_NOT_FOUND_OR_ALREADY_USED"
                elif record.expires_at_epoch <= now:
                    del self._pending_tokens[confirm_token]
                    rejected_reason = "TOKEN_EXPIRED"
                elif record.tool_name == tool_name and record.params_hash == params_hash:
                    self._pending_tokens.pop(confirm_token, None)
                    self.purge_expired_tokens(now)
                    return None
                else:
                    # 保留原合法令牌不被误删，仅拒绝当前不匹配请求并签发新令牌
                    rejected_reason = "TOKEN_PARAMS_MISMATCH"

            self.purge_expired_tokens(now)

            while len(self._pending_tokens) >= self._max_pending_tokens:
                oldest_token = min(
                    self._pending_tokens.items(),
                    key=lambda kv: kv[1].issued_at_epoch,
                )[0]
                del self._pending_tokens[oldest_token]

            token = f"tok_{secrets.token_hex(8)}"
            while token in self._pending_tokens:
                token = f"tok_{secrets.token_hex(8)}"

            expires_at = now + self._confirm_ttl_sec
            self._pending_tokens[token] = _ConfirmRecord(
                token=token,
                tool_name=tool_name,
                risk_category=risk_category,
                params_hash=params_hash,
                issued_at_epoch=now,
                expires_at_epoch=expires_at,
            )

            details: dict[str, Any] = dict(preview_details) if preview_details is not None else {}
            if rejected_reason is not None:
                details["previous_token_rejected_reason"] = rejected_reason

            return ConfirmRequiredDTO(
                tool_name=tool_name,
                risk_category=risk_category,
                confirm_token=token,
                expires_at_epoch=expires_at,
                ttl_sec=self._confirm_ttl_sec,
                action_summary=action_summary,
                preview_details=details,
            )


__all__: list[str] = ["WriteSafetyGuard"]
