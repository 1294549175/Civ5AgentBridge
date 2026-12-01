"""Civ5 多模型统一网关无状态 JSON 抽取、Schema 压缩与校验工具（`civ5_agent_console.llm_gateway.json_utils`）。

模块职责：
    为所有上层驱动（AGY CLI、OpenAI 兼容 API、Mock 测试桩及未来第三方驱动）提供
    无状态的结构化输出处理工具，包括：
    1. `extract_first_json_object`：在自然语言前后缀、Markdown 代码块围栏、嵌套花括号与
       字符串转义场景下稳健抽取首个语法闭合的 JSON 对象文本；
    2. `compact_json_schema`：将 Pydantic v2 模型转换为无冗余空白的紧凑 JSON Schema 字符串；
    3. `parse_and_validate_model`：组合抽取与 Pydantic v2 强校验，失败时统一抛出
       经密钥脱敏与截断保护的 `StructuredOutputError`。

依赖边界与关联红线（M3-R02 / M3-R04 / M3-R05）：
    - 仅允许依赖 Python 标准库、`pydantic` 与同包 `errors.py`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`tests.*`、`openai`、`httpx` 或具体驱动；
    - 严禁调用 `print()` 或直接访问 `sys.stdout`；
    - 校验失败必须快速失败抛出 `StructuredOutputError`，并确保 `raw_preview` 经过密钥脱敏。
"""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from civ5_agent_console.llm_gateway.errors import (
    StructuredOutputError,
    redact_secrets,
)

TModel = TypeVar("TModel", bound=BaseModel)
"""结构化输出目标 Pydantic v2 模型泛型变量。"""

# 匹配标准 Markdown 代码块围栏（支持 ```json 与无语言标签的 ```），非贪婪捕获内部正文
_FENCED_CODE_BLOCK_RE: re.Pattern[str] = re.compile(
    r"```(?:json)?\s*(.*?)\s*```",
    re.DOTALL | re.IGNORECASE,
)

# `ValueError` 错误消息中使用的脱敏预览上限
_VALUE_ERROR_PREVIEW_MAX_LEN: int = 120


def _build_safe_preview(raw_text: str, max_len: int = _VALUE_ERROR_PREVIEW_MAX_LEN) -> str:
    """生成经密钥脱敏、单行化并安全截断的文本预览，用于异常诊断信息。"""
    sanitized = redact_secrets(raw_text)
    single_line = sanitized.replace("\r", "\\r").replace("\n", "\\n")
    if len(single_line) > max_len:
        return single_line[:max_len] + "..."
    return single_line


def _scan_first_json_object(text: str) -> str | None:
    """从文本首个 `{` 起执行字符串与转义感知的括号深度扫描，返回首个闭合 JSON 对象子串。

    做什么：
        跳过双引号字符串内部的 `{`、`}` 与转义字符（`\"`、`\\`），追踪顶层花括号嵌套深度，
        当深度首次归零时切出完整对象文本。

    为什么这么做：
        正则匹配无法正确处理任意深度的嵌套对象或字符串值内的花括号与转义引号；
        使用确定性线性状态机可一次扫描准确界定 JSON 对象边界。
    """
    start = text.find("{")
    if start == -1:
        return None

    depth = 0
    in_string = False
    escaped = False

    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue

        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]

    return None


def extract_first_json_object(raw_text: str) -> str:
    """从模型原始文本输出中稳健抽取首个语法边界闭合的 JSON 对象文本。

    做什么：
        1. 校验输入为非空且非纯空白字符串；
        2. 优先扫描包含 `{` 的 Markdown 代码块围栏（```json ... ``` 或 ``` ... ```）；
        3. 若代码块中未找到完整闭合 JSON 对象，则回落扫描原始全文；
        4. 未找到 `{` 或花括号未闭合时抛出带脱敏截断预览的 `ValueError`。

    为什么这么做（M3-R04）：
        不同后端（如 CLI 流式输出或自由对话 API）常在 JSON 前后附加解释性自然语言或
        Markdown 围栏，统一在无状态工具层剥离噪音可避免各驱动重复实现脆弱解析逻辑。

    参数：
        raw_text: 模型返回的原始文本。

    返回：
        首个花括号边界闭合的 JSON 对象字符串。
    """
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("待抽取的原始文本不能为空或纯空白字符串")

    # 优先尝试含 `{` 的 Markdown 代码块围栏，避免被围栏外的说明性花括号干扰
    for match in _FENCED_CODE_BLOCK_RE.finditer(raw_text):
        block_content = match.group(1)
        if "{" in block_content:
            candidate = _scan_first_json_object(block_content)
            if candidate is not None:
                return candidate

    candidate = _scan_first_json_object(raw_text)
    if candidate is not None:
        return candidate

    preview = _build_safe_preview(raw_text)
    if "{" not in raw_text:
        raise ValueError(f"原始文本中未找到 JSON 对象起始符号 '{{'，预览: {preview}")
    raise ValueError(f"原始文本中的 JSON 对象花括号未闭合，预览: {preview}")


def compact_json_schema(response_model: type[BaseModel]) -> str:
    """将 Pydantic v2 模型导出为无多余空白的紧凑 UTF-8 JSON Schema 字符串。

    做什么：
        调用 `response_model.model_json_schema()`，使用 `separators=(",", ":")` 与
        `ensure_ascii=False` 序列化为单行紧凑 JSON 字符串。

    为什么这么做：
        将 Schema 嵌入提示词或传给支持 JSON 约束的后端时，去除缩进与冗余空格可显著
        降低 Prompt Token 消耗，同时保留中文描述可读性。

    参数：
        response_model: 目标 Pydantic v2 `BaseModel` 子类。

    返回：
        紧凑格式化的 JSON Schema 字符串。
    """
    if not (isinstance(response_model, type) and issubclass(response_model, BaseModel)):
        raise TypeError("response_model 必须是 pydantic.BaseModel 的子类")

    schema = response_model.model_json_schema()
    return json.dumps(schema, ensure_ascii=False, separators=(",", ":"))


def _serialize_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """将 Pydantic `ValidationError` 错误列表规范化为可安全 JSON 序列化的纯字典列表。"""
    serialized: list[dict[str, Any]] = []
    for err in exc.errors(include_url=False):
        item: dict[str, Any] = {
            "type": str(err.get("type", "")),
            "loc": list(err.get("loc", ())),
            "msg": str(err.get("msg", "")),
        }
        if "input" in err:
            raw_input = err["input"]
            if isinstance(raw_input, (str, int, float, bool)) or raw_input is None:
                item["input"] = raw_input
            else:
                item["input"] = repr(raw_input)
        if "ctx" in err and isinstance(err["ctx"], dict):
            item["ctx"] = {
                str(k): (v if isinstance(v, (str, int, float, bool)) or v is None else str(v))
                for k, v in err["ctx"].items()
            }
        serialized.append(item)
    return serialized


def parse_and_validate_model(
    raw_text: str,
    response_model: type[TModel],
    *,
    provider_id: str | None = None,
) -> tuple[TModel, dict[str, Any]]:
    """从原始文本抽取 JSON 对象并执行 Pydantic v2 强类型校验。

    做什么：
        1. 调用 `extract_first_json_object(raw_text)` 获取候选 JSON 文本；
        2. 调用 `response_model.model_validate_json(json_str)` 构造强类型模型实例；
        3. 任意阶段失败均统一抛出 `StructuredOutputError`，自动携带经密钥脱敏与截断的
           `raw_preview`、`validation_errors` 与 `provider_id`；
        4. 成功时返回 `(parsed_instance, parsed_instance.model_dump(mode="json"))`。

    为什么这么做（M3-R04 / M3-R05）：
        集中收口抽取与校验异常，确保网关与上层调用方只需捕获 `StructuredOutputError`
        即可获得结构化诊断信息，同时借助异常构造期强制脱敏防止日志泄露敏感凭证。

    参数：
        raw_text: 模型原始输出文本。
        response_model: 目标 Pydantic v2 `BaseModel` 子类。
        provider_id: 可选触发调用的 Profile 标识，用于异常归属定位。

    返回：
        `(TModel 实例, JSON 兼容字典)` 二元组。
    """
    if not (isinstance(response_model, type) and issubclass(response_model, BaseModel)):
        raise TypeError("response_model 必须是 pydantic.BaseModel 的子类")

    safe_raw_for_preview = raw_text if isinstance(raw_text, str) else repr(raw_text)

    try:
        json_str = extract_first_json_object(raw_text)
    except ValueError as exc:
        raise StructuredOutputError(
            f"无法从模型输出中提取合法 JSON 对象: {exc}",
            raw_preview=safe_raw_for_preview,
            validation_errors=[
                {
                    "type": "json_extract_error",
                    "loc": [],
                    "msg": str(exc),
                }
            ],
            provider_id=provider_id,
        ) from exc

    try:
        parsed_instance = response_model.model_validate_json(json_str)
    except ValidationError as exc:
        serialized_errors = _serialize_validation_errors(exc)
        raise StructuredOutputError(
            f"模型输出未通过 {response_model.__name__} 校验（共 {len(serialized_errors)} 项错误）",
            raw_preview=safe_raw_for_preview,
            validation_errors=serialized_errors,
            provider_id=provider_id,
        ) from exc

    return parsed_instance, parsed_instance.model_dump(mode="json")


__all__: list[str] = [
    "TModel",
    "compact_json_schema",
    "extract_first_json_object",
    "parse_and_validate_model",
]
