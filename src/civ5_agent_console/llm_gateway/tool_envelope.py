"""Civ5 多模型统一网关无状态工具调用信封编解码器（`civ5_agent_console.llm_gateway.tool_envelope`）。

模块职责：
    为不支持原生 Function Call 的后端（如 `AgyCliProvider`、部分仅支持 JSON 模式的
    OpenAI 兼容端点及未来外部 CLI 驱动）提供与原生轨道行为等价的单步决策信封编解码：
    1. `build_step_envelope_schema`：编译 `CALL_TOOLS` / `FINAL_ANSWER` 单步 JSON Schema；
    2. `build_envelope_instruction_block`：生成可直接拼入提示词的工具清单与信封协议说明块；
    3. `serialize_messages_for_envelope_prompt`：将多轮历史消息（含 `tool_call_id` 配对与
       图像工作区引用路径/折叠摘要）序列化为确定性分段文本；
    4. `unpack_envelope_to_response_parts`：强校验反解信封文本为标准 `StopReasonEnum`、
       `list[ToolCallDTO]` 或终稿 `parsed_model`，拦截任何截断、未知工具或非法混用。

依赖边界与关联红线（M3-R02 / M3-R04 / M3-R05 / M4-P2）：
    - 仅允许依赖 Python 标准库、`pydantic`、`civ5_agent_console.schemas.llm`、`.errors` 与 `.json_utils`；
    - 严禁导入 `civ5_agent_console.mcp_server.*`、`civ5_agent_console.orchestrator.*`、
      `tests.*`、`openai`、`httpx` 或任何具体 Provider 驱动模块；
    - 严禁调用 `print()`、直接访问 `sys.stdout` 或执行磁盘/网络 I/O；
    - 任何非法、截断或校验失败的信封必须快速失败抛出脱敏 `StructuredOutputError`。
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from civ5_agent_console.schemas.llm import (
    LLMMessageDTO,
    StopReasonEnum,
    ToolCallDTO,
    ToolSpecDTO,
)

from .errors import StructuredOutputError
from .json_utils import extract_first_json_object

TModel = TypeVar("TModel", bound=BaseModel)
"""终态结构化输出目标 Pydantic v2 模型泛型变量。"""

STEP_ACTION_CALL_TOOLS: str = "CALL_TOOLS"
"""单步决策信封动作：请求执行一个或多个工具。"""

STEP_ACTION_FINAL_ANSWER: str = "FINAL_ANSWER"
"""单步决策信封动作：产出本轮最终回答或结构化终稿。"""

ENVELOPE_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "step_action",
        "reasoning_brief",
        "tool_calls",
        "final_answer",
    }
)
"""单步决策信封顶层允许的键集合。"""

_TOOL_CALL_ITEM_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "tool_name",
        "arguments",
        "call_id",
    }
)


def _validate_unique_tools(tools: Sequence[ToolSpecDTO]) -> dict[str, ToolSpecDTO]:
    """校验工具清单无重复名称并建立按名称索引的字典。

    做什么：
        遍历 `tools`，检查是否存在同名工具声明，重复时立即抛出 `ValueError`。

    为什么这么做：
        工具名是双轨调度与信封反解白名单的唯一键，同名声明会导致参数 Schema 与
        调用路由产生歧义。
    """
    tool_map: dict[str, ToolSpecDTO] = {}
    for spec in tools:
        if spec.name in tool_map:
            raise ValueError(f"工具清单中存在重复的工具名称: {spec.name}")
        tool_map[spec.name] = spec
    return tool_map


def _serialize_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """将 Pydantic `ValidationError` 规范化为可 JSON 序列化的字典列表。"""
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


def _raise_envelope_error(
    message: str,
    *,
    raw_text: str,
    error_type: str,
    loc: Sequence[str | int] = (),
    provider_id: str | None = None,
    validation_errors: Sequence[Mapping[str, Any]] | None = None,
) -> StructuredOutputError:
    """统一构造带脱敏预览与结构化诊断信息的 `StructuredOutputError`。"""
    errors: Sequence[Mapping[str, Any]] = (
        validation_errors
        if validation_errors is not None
        else [
            {
                "type": error_type,
                "loc": list(loc),
                "msg": message,
            }
        ]
    )
    return StructuredOutputError(
        message,
        raw_preview=raw_text,
        validation_errors=errors,
        provider_id=provider_id,
    )


def build_step_envelope_schema(
    tools: Sequence[ToolSpecDTO],
    final_response_model: type[BaseModel] | None = None,
) -> dict[str, Any]:
    """编译单步工具调用与终稿决策信封的标准 JSON Schema。

    做什么：
        根据本步允许调用的 `tools` 列表与可选终态模型 `final_response_model`，
        生成顶层约束 `step_action`（`CALL_TOOLS` / `FINAL_ANSWER`）、`reasoning_brief`、
        `tool_calls` 与 `final_answer` 的 JSON Schema 字典，并将终态模型的嵌套 `$defs`
        自动提升至顶层 `$defs` 以保证 `$ref` 引用完整有效。

    为什么这么做（M4-P2）：
        让不支持原生 `tools` 的后端以统一、严格且无歧义的 JSON 协议完成“调用工具”或
        “交付终稿”二选一单步决策。

    参数：
        tools: 本步允许模型调用的工具规格序列（可为空，为空时仅允许 `FINAL_ANSWER`）。
        final_response_model: 可选终稿 Pydantic v2 `BaseModel` 子类。

    返回：
        可直接嵌入提示词或传给 `json_schema` 约束接口的 JSON Schema 字典。
    """
    tool_map = _validate_unique_tools(tools)
    if final_response_model is not None and not (
        isinstance(final_response_model, type) and issubclass(final_response_model, BaseModel)
    ):
        raise TypeError("final_response_model 必须是 pydantic.BaseModel 的子类或 None")

    tool_names = list(tool_map.keys())
    allowed_actions = (
        [STEP_ACTION_CALL_TOOLS, STEP_ACTION_FINAL_ANSWER]
        if tool_names
        else [STEP_ACTION_FINAL_ANSWER]
    )

    tool_name_schema: dict[str, Any] = {"type": "string"}
    if tool_names:
        tool_name_schema["enum"] = tool_names

    tool_call_item_schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["tool_name", "arguments"],
        "properties": {
            "call_id": {"type": "string", "minLength": 1},
            "tool_name": tool_name_schema,
            "arguments": {"type": "object"},
        },
    }

    top_defs: dict[str, Any] = {}
    if final_response_model is not None:
        raw_final_schema = copy.deepcopy(final_response_model.model_json_schema())
        nested_defs = raw_final_schema.pop("$defs", None)
        if isinstance(nested_defs, dict):
            top_defs.update(nested_defs)
        final_answer_schema: dict[str, Any] = raw_final_schema
    else:
        final_answer_schema = {
            "anyOf": [
                {"type": "object"},
                {"type": "string"},
            ]
        }

    envelope_schema: dict[str, Any] = {
        "title": "StepDecisionEnvelope",
        "type": "object",
        "additionalProperties": False,
        "required": ["step_action", "reasoning_brief"],
        "properties": {
            "step_action": {
                "type": "string",
                "enum": allowed_actions,
            },
            "reasoning_brief": {
                "type": "string",
            },
            "tool_calls": {
                "type": "array",
                "items": tool_call_item_schema,
            },
            "final_answer": final_answer_schema,
        },
    }
    if top_defs:
        envelope_schema["$defs"] = top_defs
    return envelope_schema


def build_envelope_instruction_block(
    tools: Sequence[ToolSpecDTO],
    final_response_model: type[BaseModel] | None = None,
) -> str:
    """构造可直接注入提示词的工具清单与 JSON 信封输出协议说明块。

    做什么：
        将每个可用工具的名称、描述与紧凑入参 Schema，连同 `build_step_envelope_schema`
        生成的紧凑信封 Schema 与硬性输出纪律组装为统一文本块。

    为什么这么做（M4-P2）：
        供阶段 2（OpenAI 兼容 API 信封回退轨道）与阶段 3（`agy` CLI 信封轨道）复用同一套
        协议说明，确保双后端提示词语义完全一致。

    参数：
        tools: 本步允许模型调用的工具规格序列。
        final_response_model: 可选终稿 Pydantic v2 模型。

    返回：
        可直接拼接到系统提示词或用户提示词的协议说明字符串。
    """
    envelope_schema = build_step_envelope_schema(tools, final_response_model)
    compact_envelope = json.dumps(envelope_schema, ensure_ascii=False, separators=(",", ":"))

    lines: list[str] = [
        "【单步工具与终稿 JSON 信封协议】",
        "你必须仅输出一个完整、语法闭合的 JSON 对象，禁止输出未闭合的半截 JSON 或额外冲突字段：",
        f"- 当需要调用工具获取信息时：设置 `step_action` 为 `\"{STEP_ACTION_CALL_TOOLS}\"`，"
        "并在 `tool_calls` 数组中给出一个或多个合法工具调用对象（含 `tool_name` 与对象形式的 `arguments`），不得填写 `final_answer`。",
        f"- 当信息已充分并交付终稿时：设置 `step_action` 为 `\"{STEP_ACTION_FINAL_ANSWER}\"`，"
        "并在 `final_answer` 中给出符合约束的最终结果，不得携带非空 `tool_calls`。",
    ]

    if tools:
        lines.append("【本步可用工具清单】")
        for spec in tools:
            compact_params = json.dumps(
                spec.parameters_json_schema,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            desc_part = f" - {spec.description}" if spec.description else ""
            lines.append(f"- `{spec.name}`{desc_part} | parameters: {compact_params}")
    else:
        lines.append("【本步可用工具清单】无可用工具，必须直接返回 FINAL_ANSWER。")

    lines.append(f"【信封 JSON Schema】\n{compact_envelope}")
    return "\n".join(lines)


def serialize_messages_for_envelope_prompt(
    messages: Sequence[LLMMessageDTO],
    image_ref_map: Mapping[str, str] | None = None,
) -> str:
    """将多轮历史消息序列化为信封轨道可用的结构化分段对话文本。

    做什么：
        遍历 `messages`，按顺序保留每条消息的角色标记、`assistant.tool_calls` 中的
        `call_id` / `tool_name` / 紧凑 `arguments`、`tool` 回执中的 `tool_call_id` 配对信息，
        以及仍在窗口内的图像附件引用路径（通过 `image_ref_map` 映射为工作区路径，如
        `@attachments/img_01.png`）；已折叠移除图片的消息继续保留其文本摘要与工具配对。

    为什么这么做（M4-P2）：
        `agy` CLI 与仅支持单段文本信封的后端无法直接消费多轮 `tool` role 数组，必须通过
        确定性文本序列化无损传递历史上下文、工具回执配对与当前图像窗口引用。

    参数：
        messages: 多轮历史消息序列。
        image_ref_map: 可选 `image_id -> 引用路径` 映射字典。

    返回：
        结构化分段对话文本；当 `messages` 为空时返回空字符串。
    """
    ref_map = image_ref_map or {}
    blocks: list[str] = []

    for msg in messages:
        role_header = f"[{msg.role.upper()}]"
        if msg.role == "tool":
            tool_meta_parts: list[str] = []
            if msg.tool_call_id:
                tool_meta_parts.append(f"tool_call_id={msg.tool_call_id}")
            if msg.tool_name:
                tool_meta_parts.append(f"tool_name={msg.tool_name}")
            if tool_meta_parts:
                role_header = f"[TOOL {' '.join(tool_meta_parts)}]"

        section_lines: list[str] = [role_header]

        if msg.content:
            section_lines.append(msg.content)

        if msg.tool_calls:
            section_lines.append("tool_calls:")
            for call in msg.tool_calls:
                compact_args = json.dumps(
                    call.arguments,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                section_lines.append(
                    f"  - call_id={call.call_id} tool_name={call.tool_name} arguments={compact_args}"
                )

        if msg.images:
            section_lines.append("images:")
            for att in msg.images:
                mapped_ref = ref_map.get(att.image_id)
                ref_display = mapped_ref if mapped_ref else "[folded_or_unmapped]"
                caption_part = f" caption={att.caption}" if att.caption else ""
                section_lines.append(
                    f"  - image_id={att.image_id} ref={ref_display}{caption_part}"
                )

        blocks.append("\n".join(section_lines))

    return "\n\n".join(blocks)


def unpack_envelope_to_response_parts(
    raw_text: str,
    tools: Sequence[ToolSpecDTO],
    final_response_model: type[TModel] | None = None,
    *,
    provider_id: str | None = None,
    call_id_prefix: str = "env_call",
) -> tuple[StopReasonEnum, list[ToolCallDTO], TModel | None, dict[str, Any] | None]:
    """反解并强校验单步决策信封文本，返回标准化响应四元组。

    做什么：
        1. 从 `raw_text` 中抽取首个语法闭合的 JSON 对象并解析为 `dict`；
        2. 校验顶层键合法性、`step_action` 枚举值及 `CALL_TOOLS` / `FINAL_ANSWER` 互斥约束；
        3. 若 `step_action == "CALL_TOOLS"`：校验工具清单非空、每条调用的 `tool_name`
           均在允许工具白名单内且 `arguments` 为完整 JSON 对象字典，分配或校验唯一
           `call_id` 构造 `list[ToolCallDTO]`，返回 `("TOOL_CALLS", tool_calls, None, None)`；
        4. 若 `step_action == "FINAL_ANSWER"`：对 `final_answer` 按 `final_response_model`
           执行 Pydantic v2 强校验（未提供模型时校验为非空字典或非空字符串），返回
           `("END_TURN", [], parsed_model, structured_data)`；
        5. 任意截断、语法破损、未知工具或校验失败均立即抛出脱敏 `StructuredOutputError`。

    为什么这么做（M4-P2）：
        严格守住“截断的工具调用不得作为可执行结果返回”红线，并让双轨协议在出口处汇合为
        完全同构的 `LLMResponse` 字段。

    参数：
        raw_text: 模型返回的原始文本（可包含 Markdown 代码块围栏或前后自然语言）。
        tools: 本步允许调用的工具规格序列。
        final_response_model: 可选终稿 Pydantic v2 模型。
        provider_id: 可选后端标识，用于异常脱敏归属定位。
        call_id_prefix: 模型未提供 `call_id` 时自动生成标识的前缀，默认 `"env_call"`。

    返回：
        `(stop_reason, tool_calls, parsed_model, structured_data)` 四元组。
    """
    tool_map = _validate_unique_tools(tools)
    if final_response_model is not None and not (
        isinstance(final_response_model, type) and issubclass(final_response_model, BaseModel)
    ):
        raise TypeError("final_response_model 必须是 pydantic.BaseModel 的子类或 None")

    safe_raw = raw_text if isinstance(raw_text, str) else repr(raw_text)

    try:
        json_str = extract_first_json_object(raw_text)
    except ValueError as exc:
        raise _raise_envelope_error(
            f"信封输出无法提取闭合 JSON 对象（可能发生截断或缺少 JSON）: {exc}",
            raw_text=safe_raw,
            error_type="envelope_json_extract_error",
            provider_id=provider_id,
        ) from exc

    try:
        payload = json.loads(json_str)
    except json.JSONDecodeError as exc:
        raise _raise_envelope_error(
            f"信封 JSON 语法解析失败（可能发生截断或转义损坏）: {exc.msg}",
            raw_text=safe_raw,
            error_type="envelope_json_decode_error",
            provider_id=provider_id,
        ) from exc

    if not isinstance(payload, dict):
        raise _raise_envelope_error(
            "信封顶层载荷必须为 JSON 对象",
            raw_text=safe_raw,
            error_type="envelope_not_object",
            provider_id=provider_id,
        )

    unknown_top_keys = sorted(set(payload.keys()) - ENVELOPE_ALLOWED_KEYS)
    if unknown_top_keys:
        raise _raise_envelope_error(
            f"信封顶层包含未允许的额外字段: {unknown_top_keys}",
            raw_text=safe_raw,
            error_type="envelope_extra_forbidden",
            loc=unknown_top_keys,
            provider_id=provider_id,
        )

    if "reasoning_brief" in payload and not isinstance(payload["reasoning_brief"], str):
        raise _raise_envelope_error(
            "信封字段 reasoning_brief 必须为字符串",
            raw_text=safe_raw,
            error_type="envelope_invalid_reasoning_brief",
            loc=["reasoning_brief"],
            provider_id=provider_id,
        )

    step_action = payload.get("step_action")
    if step_action == STEP_ACTION_CALL_TOOLS:
        return _unpack_call_tools_branch(
            payload=payload,
            raw_text=safe_raw,
            tool_map=tool_map,
            provider_id=provider_id,
            call_id_prefix=call_id_prefix,
        )
    if step_action == STEP_ACTION_FINAL_ANSWER:
        return _unpack_final_answer_branch(
            payload=payload,
            raw_text=safe_raw,
            final_response_model=final_response_model,
            provider_id=provider_id,
        )

    raise _raise_envelope_error(
        f"信封 step_action 非法，期望 '{STEP_ACTION_CALL_TOOLS}' 或 '{STEP_ACTION_FINAL_ANSWER}'，收到: {step_action!r}",
        raw_text=safe_raw,
        error_type="envelope_invalid_step_action",
        loc=["step_action"],
        provider_id=provider_id,
    )


def _unpack_call_tools_branch(
    *,
    payload: dict[str, Any],
    raw_text: str,
    tool_map: dict[str, ToolSpecDTO],
    provider_id: str | None,
    call_id_prefix: str,
) -> tuple[StopReasonEnum, list[ToolCallDTO], None, None]:
    """校验并解包 `CALL_TOOLS` 分支，生成标准化 `list[ToolCallDTO]`。"""
    if not tool_map:
        raise _raise_envelope_error(
            "当前步骤未声明可用工具，禁止返回 CALL_TOOLS",
            raw_text=raw_text,
            error_type="envelope_tools_not_allowed",
            loc=["step_action"],
            provider_id=provider_id,
        )

    if payload.get("final_answer") is not None:
        raise _raise_envelope_error(
            "step_action='CALL_TOOLS' 时不得同时提供非空 final_answer",
            raw_text=raw_text,
            error_type="envelope_conflicting_final_answer",
            loc=["final_answer"],
            provider_id=provider_id,
        )

    raw_calls = payload.get("tool_calls")
    if not isinstance(raw_calls, list) or not raw_calls:
        raise _raise_envelope_error(
            "step_action='CALL_TOOLS' 时 tool_calls 必须为非空数组",
            raw_text=raw_text,
            error_type="envelope_empty_tool_calls",
            loc=["tool_calls"],
            provider_id=provider_id,
        )

    parsed_calls: list[ToolCallDTO] = []
    used_call_ids: set[str] = set()

    for idx, item in enumerate(raw_calls):
        if not isinstance(item, dict):
            raise _raise_envelope_error(
                f"tool_calls[{idx}] 必须为 JSON 对象",
                raw_text=raw_text,
                error_type="envelope_tool_call_not_object",
                loc=["tool_calls", idx],
                provider_id=provider_id,
            )

        unknown_item_keys = sorted(set(item.keys()) - _TOOL_CALL_ITEM_ALLOWED_KEYS)
        if unknown_item_keys:
            raise _raise_envelope_error(
                f"tool_calls[{idx}] 包含未允许的额外字段: {unknown_item_keys}",
                raw_text=raw_text,
                error_type="envelope_tool_call_extra_forbidden",
                loc=["tool_calls", idx],
                provider_id=provider_id,
            )

        tool_name = item.get("tool_name")
        if not isinstance(tool_name, str) or tool_name not in tool_map:
            raise _raise_envelope_error(
                f"tool_calls[{idx}].tool_name 不在允许工具清单内: {tool_name!r}",
                raw_text=raw_text,
                error_type="envelope_unknown_tool_name",
                loc=["tool_calls", idx, "tool_name"],
                provider_id=provider_id,
            )

        arguments = item.get("arguments")
        if not isinstance(arguments, dict):
            raise _raise_envelope_error(
                f"tool_calls[{idx}].arguments 必须为完整 JSON 对象字典，收到 {type(arguments).__name__}",
                raw_text=raw_text,
                error_type="envelope_invalid_tool_arguments",
                loc=["tool_calls", idx, "arguments"],
                provider_id=provider_id,
            )

        raw_call_id = item.get("call_id")
        if raw_call_id is not None:
            if not isinstance(raw_call_id, str) or not raw_call_id.strip():
                raise _raise_envelope_error(
                    f"tool_calls[{idx}].call_id 若提供则必须为非空字符串",
                    raw_text=raw_text,
                    error_type="envelope_invalid_call_id",
                    loc=["tool_calls", idx, "call_id"],
                    provider_id=provider_id,
                )
            candidate_id = raw_call_id.strip()
        else:
            candidate_id = f"{call_id_prefix}_{idx + 1}"

        if candidate_id in used_call_ids:
            candidate_id = f"{call_id_prefix}_{idx + 1}"
            suffix = 1
            while candidate_id in used_call_ids:
                suffix += 1
                candidate_id = f"{call_id_prefix}_{idx + 1}_{suffix}"
        used_call_ids.add(candidate_id)

        raw_arguments_json = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))
        parsed_calls.append(
            ToolCallDTO(
                call_id=candidate_id,
                tool_name=tool_name,
                arguments=arguments,
                raw_arguments_json=raw_arguments_json,
            )
        )

    return "TOOL_CALLS", parsed_calls, None, None


def _unpack_final_answer_branch(
    *,
    payload: dict[str, Any],
    raw_text: str,
    final_response_model: type[TModel] | None,
    provider_id: str | None,
) -> tuple[StopReasonEnum, list[ToolCallDTO], TModel | None, dict[str, Any] | None]:
    """校验并解包 `FINAL_ANSWER` 分支，按需执行 `final_response_model` 强校验。"""
    raw_calls = payload.get("tool_calls")
    if raw_calls is not None:
        if not isinstance(raw_calls, list) or len(raw_calls) > 0:
            raise _raise_envelope_error(
                "step_action='FINAL_ANSWER' 时不得携带非空 tool_calls",
                raw_text=raw_text,
                error_type="envelope_conflicting_tool_calls",
                loc=["tool_calls"],
                provider_id=provider_id,
            )

    if "final_answer" not in payload or payload["final_answer"] is None:
        raise _raise_envelope_error(
            "step_action='FINAL_ANSWER' 时必须提供非空 final_answer",
            raw_text=raw_text,
            error_type="envelope_missing_final_answer",
            loc=["final_answer"],
            provider_id=provider_id,
        )

    final_answer = payload["final_answer"]
    if final_response_model is not None:
        try:
            parsed_instance = final_response_model.model_validate(final_answer)
        except ValidationError as exc:
            serialized_errors = _serialize_validation_errors(exc)
            raise _raise_envelope_error(
                f"信封 final_answer 未通过 {final_response_model.__name__} 校验（共 {len(serialized_errors)} 项错误）",
                raw_text=raw_text,
                error_type="envelope_final_answer_validation_error",
                provider_id=provider_id,
                validation_errors=serialized_errors,
            ) from exc
        return "END_TURN", [], parsed_instance, parsed_instance.model_dump(mode="json")

    if isinstance(final_answer, dict):
        return "END_TURN", [], None, final_answer
    if isinstance(final_answer, str) and final_answer.strip():
        return "END_TURN", [], None, {"text": final_answer}

    raise _raise_envelope_error(
        "无 response_model 时 final_answer 必须为 JSON 对象或非空字符串",
        raw_text=raw_text,
        error_type="envelope_invalid_final_answer_type",
        loc=["final_answer"],
        provider_id=provider_id,
    )


__all__: list[str] = [
    "ENVELOPE_ALLOWED_KEYS",
    "STEP_ACTION_CALL_TOOLS",
    "STEP_ACTION_FINAL_ANSWER",
    "build_envelope_instruction_block",
    "build_step_envelope_schema",
    "serialize_messages_for_envelope_prompt",
    "unpack_envelope_to_response_parts",
]
