"""M4-Pkg1-S1 阶段 Layer 0 `config.py` 与 `protocol.py` 离线纯单元测试（`S1-AC-01/02/06/07`）。

做什么：
    1. 覆盖双传输配置的构造期强校验反例全集（非法 `transport`、缺失子配置、非法命令、
       禁令牌、互斥路径、非法布尔 / 数值 / URL / Header / `env`）与敏感配置脱敏出口；
    2. 覆盖 `unpack_mcp_tool_result` 的 `structured_content` 字典路径与 `content[0].text`
       JSON 文本双路径解包、四类受控业务态分层、标量字符串兼容与协议损坏 Fail-Closed；
    3. 覆盖 `is_error=True` 四级错误分类优先级、未知错误码 Fail-Closed、
       `confirmation_sent` 双值透传与全链路凭证脱敏；
    4. 以 `tmp_path` 构造虚拟 `game_adapter` 包目录，反向验证
       `run_m4pkg1_tests._audit_game_adapter_ast` 静态审计器的检出能力。

为什么这么做（`S1-AC-01` / `S1-AC-02` / `S1-AC-06` / `S1-AC-07`）：
    上述四条验收条款全部是"反例必须确定性失败、敏感明文必须零残留"的量化判据，
    只有逐条给出可复制的最小反例，才能在回归时定位是契约放宽还是实现漂移。

依赖边界：
    本文件位于 `tests/m4/game_adapter/`，仅导入标准库、`pytest`、`pydantic`、`mcp.types`
    与 `civ5_agent_console` 的公开契约；不启动子进程、不占用端口、不读写仓库内任何文件。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest
from mcp.types import CallToolResult, TextContent
from pydantic import BaseModel

from civ5_agent_console.orchestrator.game_adapter import (
    GameAdapterTransportConfig,
    McpOutcomeKind,
    StdioTransportConfig,
    StreamableHttpTransportConfig,
    build_adapter_fault_error,
    build_remediation_hint,
    unpack_mcp_tool_result,
)
from civ5_agent_console.orchestrator.ports import (
    REDACTED_PLACEHOLDER,
    GameAdapterFaultError,
    OrchestratorConfigError,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.actions import (
    ActionExecutionResultDTO,
    EndTurnResultDTO,
)
from civ5_agent_console.schemas.bridge import NextTurnSyncResultDTO
from civ5_agent_console.schemas.common import (
    ConfirmRequiredDTO,
    ReadOnlyBlockedDTO,
    ToolErrorDTO,
)

# -----------------------------------------------------------------------------
# 一、 公共常量与工厂助手
# -----------------------------------------------------------------------------

FAKE_PYTHON = "C:/fake-python/python.exe"
"""构造 `stdio` 配置时使用的占位解释器路径（纯字符串，不会真正启动进程）。"""

STDIO_ENDPOINT = "http://127.0.0.1:65530/mcp"
"""构造 `streamable-http` 配置时使用的回环占位端点（仅做 URL 结构校验，不发起连接）。"""

FORBIDDEN_TOKEN_HYPHEN: str = "-".join(("oracle", "snapshot"))
"""禁令字面量（连字符形态）；刻意用拼接构造，避免本文件自身出现完整字面量。"""

FORBIDDEN_TOKEN_UNDERSCORE: str = "_".join(("oracle", "snapshot"))
"""禁令字面量（下划线形态），用于覆盖 `FORBIDDEN_STDIO_TOKENS` 的第二种写法。"""


def make_stdio_config(**overrides: Any) -> StdioTransportConfig:
    """构造一份最小的合法 `stdio` 传输配置，可按键覆盖任意字段。

    参数：
        overrides: 透传给 `StdioTransportConfig` 的字段覆盖值。

    返回：
        构造完成的 `StdioTransportConfig` 实例。
    """
    payload: dict[str, Any] = {"command": FAKE_PYTHON, "args": ("-m", "civ5_agent_console.mcp_server")}
    payload.update(overrides)
    return StdioTransportConfig(**payload)


def make_http_config(**overrides: Any) -> StreamableHttpTransportConfig:
    """构造一份最小的合法 `streamable-http` 传输配置，可按键覆盖任意字段。

    参数：
        overrides: 透传给 `StreamableHttpTransportConfig` 的字段覆盖值。

    返回：
        构造完成的 `StreamableHttpTransportConfig` 实例。
    """
    payload: dict[str, Any] = {"url": STDIO_ENDPOINT}
    payload.update(overrides)
    return StreamableHttpTransportConfig(**payload)


def make_aggregate_config(**overrides: Any) -> GameAdapterTransportConfig:
    """构造一份最小的合法双传输聚合配置（默认 `stdio` 传输），可按键覆盖任意字段。

    参数：
        overrides: 透传给 `GameAdapterTransportConfig` 的字段覆盖值。

    返回：
        构造完成的 `GameAdapterTransportConfig` 实例。
    """
    payload: dict[str, Any] = {"transport": "stdio", "stdio": make_stdio_config()}
    payload.update(overrides)
    return GameAdapterTransportConfig(**payload)


def make_call_result(
    *,
    payload: Any = None,
    text: str | None = None,
    is_error: bool = False,
) -> CallToolResult:
    """构造同时携带 `structured_content` 与文本块的 `CallToolResult`。

    参数：
        payload: 写入 `structured_content` 的结构化载荷（`None` 表示不提供）。
        text: 写入首个文本块的原始文本（`None` 表示不提供文本块）。
        is_error: 是否标记为错误结果。

    返回：
        具备 `is_error` / `content` / `structured_content` 三属性的真实 `CallToolResult`。
    """
    content = [] if text is None else [TextContent(type="text", text=text)]
    return CallToolResult(content=content, structured_content=payload, is_error=is_error)


def make_tool_error_result(code: str, *, message: str = "业务拒绝", details: Any = None) -> CallToolResult:
    """构造 `is_error=True` 且文本块内含标准 `ToolErrorDTO` JSON 的工具结果。

    参数：
        code: `ToolErrorDTO.code` 取值。
        message: `ToolErrorDTO.message` 文本。
        details: `ToolErrorDTO.details` 结构化上下文。

    返回：
        文本块为 `ToolErrorDTO` JSON 的 `CallToolResult`。
    """
    body = {"ok": False, "code": code, "message": message, "details": details or {}}
    return make_call_result(is_error=True, text=json.dumps(body, ensure_ascii=False))


def assert_no_plaintext(text: str, secrets: tuple[str, ...]) -> None:
    """断言给定文本中不残留任何一条明文凭据。

    参数：
        text: 待检查的文本（异常消息、`repr()`、序列化快照等）。
        secrets: 必须零残留的明文凭据集合。
    """
    leaked = [secret for secret in secrets if secret and secret in text]
    assert leaked == [], f"检测到明文凭据残留: {leaked}"


# -----------------------------------------------------------------------------
# 二、 `S1-AC-02` 双传输配置构造期强校验（反例全集）
# -----------------------------------------------------------------------------


def _invalid_transport_mode() -> None:
    """`transport` 取值不在 `stdio` / `streamable-http` 白名单内。"""
    GameAdapterTransportConfig(transport="websocket", stdio=make_stdio_config())


def _missing_stdio_subconfig() -> None:
    """声明 `stdio` 传输却未提供 `StdioTransportConfig`。"""
    GameAdapterTransportConfig(transport="stdio")


def _missing_http_subconfig() -> None:
    """声明 `streamable-http` 传输却未提供 `StreamableHttpTransportConfig`。"""
    GameAdapterTransportConfig(transport="streamable-http")


def _empty_command() -> None:
    """`command` 为空字符串。"""
    StdioTransportConfig(command="")


def _blank_command() -> None:
    """`command` 为纯空白字符串。"""
    StdioTransportConfig(command="   \t ")


def _nul_command() -> None:
    """`command` 含 NUL 字符。"""
    StdioTransportConfig(command="py\x00thon")


def _args_as_single_string() -> None:
    """`args` 被误传为单个字符串而非字符串序列。"""
    StdioTransportConfig(command=FAKE_PYTHON, args="--debug")  # type: ignore[arg-type]


def _args_nul_byte() -> None:
    """`args` 中某一项含 NUL 字符。"""
    StdioTransportConfig(command=FAKE_PYTHON, args=("--token", "abc\x00def"))


def _args_forbidden_token_hyphen() -> None:
    """`args` 中出现连字符形态的后台评判快照 CLI 令牌。"""
    StdioTransportConfig(command=FAKE_PYTHON, args=(f"--mode={FORBIDDEN_TOKEN_HYPHEN}",))


def _args_forbidden_token_underscore() -> None:
    """`args` 中出现下划线形态的后台评判快照 CLI 令牌。"""
    StdioTransportConfig(command=FAKE_PYTHON, args=(f"--mode={FORBIDDEN_TOKEN_UNDERSCORE}",))


def _factory_mock_and_live_conflict() -> None:
    """`for_civ5_mcp` 同时提供 `mock_snapshot_path` 与 `live_db_path`。"""
    StdioTransportConfig.for_civ5_mcp(
        python_executable=FAKE_PYTHON,
        mock_snapshot_path="snapshots/mock.json",
        live_db_path="data/live.db",
    )


def _factory_read_only_int() -> None:
    """`for_civ5_mcp.read_only` 被误传为整数 `1`（非纯 bool）。"""
    StdioTransportConfig.for_civ5_mcp(python_executable=FAKE_PYTHON, read_only=1)  # type: ignore[arg-type]


def _factory_read_only_string() -> None:
    """`for_civ5_mcp.read_only` 被误传为字符串 `"true"`（非纯 bool）。"""
    StdioTransportConfig.for_civ5_mcp(python_executable=FAKE_PYTHON, read_only="true")  # type: ignore[arg-type]


def _factory_extra_args_single_string() -> None:
    """`for_civ5_mcp.extra_args` 被误传为单个字符串。"""
    StdioTransportConfig.for_civ5_mcp(
        python_executable=FAKE_PYTHON,
        extra_args="--verbose",  # type: ignore[arg-type]
    )


def _http_terminate_on_close_int() -> None:
    """`StreamableHttpTransportConfig.terminate_on_close` 被误传为整数 `1`。"""
    StreamableHttpTransportConfig(url=STDIO_ENDPOINT, terminate_on_close=1)  # type: ignore[arg-type]


def _http_scheme_forbidden() -> None:
    """`url` 使用非 `http` / `https` 协议。"""
    StreamableHttpTransportConfig(url="ftp://example.com/mcp")


def _http_missing_hostname() -> None:
    """`url` 缺少非空 hostname。"""
    StreamableHttpTransportConfig(url="http:///mcp")


def _http_url_not_string() -> None:
    """`url` 不是字符串。"""
    StreamableHttpTransportConfig(url=12345)  # type: ignore[arg-type]


def _http_headers_non_str_key() -> None:
    """`headers` 存在非 `str` 键。"""
    StreamableHttpTransportConfig(url=STDIO_ENDPOINT, headers={1: "value"})  # type: ignore[dict-item]


def _http_headers_non_str_value() -> None:
    """`headers` 存在非 `str` 值。"""
    StreamableHttpTransportConfig(
        url=STDIO_ENDPOINT,
        headers={"Authorization": 12345},  # type: ignore[dict-item]
    )


def _http_headers_not_mapping() -> None:
    """`headers` 不是 `Mapping`。"""
    StreamableHttpTransportConfig(url=STDIO_ENDPOINT, headers=["Authorization"])  # type: ignore[arg-type]


def _stdio_env_non_str_value() -> None:
    """`env` 存在非 `str` 值。"""
    StdioTransportConfig(command=FAKE_PYTHON, env={"PLAYER_ID": 7})  # type: ignore[dict-item]


def _stdio_env_non_str_key() -> None:
    """`env` 存在非 `str` 键。"""
    StdioTransportConfig(command=FAKE_PYTHON, env={7: "seven"})  # type: ignore[dict-item]


def _http_max_sse_event_size_bool() -> None:
    """`max_sse_event_size` 被误传为 `True`。"""
    StreamableHttpTransportConfig(url=STDIO_ENDPOINT, max_sse_event_size=True)


def _http_max_sse_event_size_too_small() -> None:
    """`max_sse_event_size` 小于 1024 字节下界。"""
    StreamableHttpTransportConfig(url=STDIO_ENDPOINT, max_sse_event_size=1023)


def _aggregate_max_pending_requests_bool() -> None:
    """`max_pending_requests` 被误传为 `True`。"""
    make_aggregate_config(max_pending_requests=True)


def _aggregate_max_pending_requests_zero() -> None:
    """`max_pending_requests` 小于 1 下界。"""
    make_aggregate_config(max_pending_requests=0)


def _aggregate_extra_secret_values_single_string() -> None:
    """`extra_secret_values` 被误传为单个字符串。"""
    make_aggregate_config(extra_secret_values="sk-single-secret")


def _aggregate_extra_secret_values_non_str_item() -> None:
    """`extra_secret_values` 序列内出现非字符串项。"""
    make_aggregate_config(extra_secret_values=("ok", 42))


CONFIG_REJECTION_CASES: tuple[tuple[str, Callable[[], Any]], ...] = (
    ("非法 transport 值", _invalid_transport_mode),
    ("缺失 stdio 子配置", _missing_stdio_subconfig),
    ("缺失 streamable-http 子配置", _missing_http_subconfig),
    ("空 command", _empty_command),
    ("纯空白 command", _blank_command),
    ("含 NUL 的 command", _nul_command),
    ("args 误传单个字符串", _args_as_single_string),
    ("args 单项含 NUL", _args_nul_byte),
    ("args 命中连字符禁令牌", _args_forbidden_token_hyphen),
    ("args 命中下划线禁令牌", _args_forbidden_token_underscore),
    ("mock 快照与 live 库路径互斥", _factory_mock_and_live_conflict),
    ("read_only 误传整数 1", _factory_read_only_int),
    ("read_only 误传字符串 true", _factory_read_only_string),
    ("extra_args 误传单个字符串", _factory_extra_args_single_string),
    ("terminate_on_close 误传整数 1", _http_terminate_on_close_int),
    ("非法 HTTP scheme", _http_scheme_forbidden),
    ("空 hostname", _http_missing_hostname),
    ("url 非字符串", _http_url_not_string),
    ("headers 含非 str 键", _http_headers_non_str_key),
    ("headers 含非 str 值", _http_headers_non_str_value),
    ("headers 非 Mapping", _http_headers_not_mapping),
    ("env 含非 str 值", _stdio_env_non_str_value),
    ("env 含非 str 键", _stdio_env_non_str_key),
    ("max_sse_event_size 误传 bool", _http_max_sse_event_size_bool),
    ("max_sse_event_size 小于 1024", _http_max_sse_event_size_too_small),
    ("max_pending_requests 误传 bool", _aggregate_max_pending_requests_bool),
    ("max_pending_requests 小于 1", _aggregate_max_pending_requests_zero),
    ("extra_secret_values 误传单个字符串", _aggregate_extra_secret_values_single_string),
    ("extra_secret_values 含非 str 项", _aggregate_extra_secret_values_non_str_item),
)
"""`S1-AC-02` 配置构造期反例全集（每项均为"给定工厂必然抛 `OrchestratorConfigError`"）。"""


@pytest.mark.parametrize(
    ("case_name", "factory"),
    CONFIG_REJECTION_CASES,
    ids=[name for name, _ in CONFIG_REJECTION_CASES],
)
def test_config_rejects_invalid_payload(case_name: str, factory: Callable[[], Any]) -> None:
    """逐条验证非法配置在构造期确定性抛出 `OrchestratorConfigError`。

    参数：
        case_name: 反例的中文可读名称（用于失败定位）。
        factory: 触发该反例的零参工厂函数。
    """
    with pytest.raises(OrchestratorConfigError) as exc_info:
        factory()
    assert str(exc_info.value).strip(), f"反例 {case_name} 的异常消息不得为空"
    assert exc_info.value.code == "ORCHESTRATOR_CONFIG_INVALID"


BAD_TIMEOUT_VALUES: tuple[tuple[str, Any], ...] = (
    ("bool-True", True),
    ("bool-False", False),
    ("zero", 0),
    ("negative", -1.0),
    ("nan", float("nan")),
    ("inf", float("inf")),
    ("neg-inf", float("-inf")),
    ("string", "15.0"),
)
"""超时类字段必须拒绝的非法取值（`bool`、零、负数、`NaN`、`Inf`、字符串）。"""

TIMEOUT_FIELD_BUILDERS: tuple[tuple[str, Callable[[Any], Any]], ...] = (
    ("GameAdapterTransportConfig.connect_timeout_sec", lambda bad: make_aggregate_config(connect_timeout_sec=bad)),
    (
        "GameAdapterTransportConfig.default_call_timeout_sec",
        lambda bad: make_aggregate_config(default_call_timeout_sec=bad),
    ),
    ("GameAdapterTransportConfig.close_timeout_sec", lambda bad: make_aggregate_config(close_timeout_sec=bad)),
    ("StreamableHttpTransportConfig.http_timeout_sec", lambda bad: make_http_config(http_timeout_sec=bad)),
    ("StreamableHttpTransportConfig.sse_read_timeout_sec", lambda bad: make_http_config(sse_read_timeout_sec=bad)),
)
"""五个超时字段各自的构造器（用于组合出 5 × 8 的非法取值矩阵）。"""


@pytest.mark.parametrize(
    ("field_name", "builder"),
    TIMEOUT_FIELD_BUILDERS,
    ids=[name.rsplit(".", 1)[-1] for name, _ in TIMEOUT_FIELD_BUILDERS],
)
@pytest.mark.parametrize(("value_name", "bad_value"), BAD_TIMEOUT_VALUES, ids=[n for n, _ in BAD_TIMEOUT_VALUES])
def test_config_rejects_invalid_timeout_seconds(
    field_name: str,
    builder: Callable[[Any], Any],
    value_name: str,
    bad_value: Any,
) -> None:
    """验证五个超时字段全部拒绝 `bool` / 非正 / 非有限 / 非数值输入。

    参数：
        field_name: 被校验字段的完整名称（用于失败定位）。
        builder: 接收非法值并构造配置的工厂。
        value_name: 非法取值的中文可读标签。
        bad_value: 实际注入的非法取值。
    """
    with pytest.raises(OrchestratorConfigError) as exc_info:
        builder(bad_value)
    assert field_name.rsplit(".", 1)[-1] in str(exc_info.value), (
        f"{field_name} 拒绝 {value_name} 时应在异常消息中指明字段名"
    )


@pytest.mark.parametrize(
    ("bad_size", "label"),
    ((True, "bool-True"), (1023, "1023"), (0, "0"), (-4096, "negative")),
    ids=["bool", "below-1024", "zero", "negative"],
)
def test_http_rejects_invalid_max_sse_event_size(bad_size: Any, label: str) -> None:
    """验证 `max_sse_event_size` 拒绝布尔混入与小于 1024 的取值。

    参数：
        bad_size: 注入的非法体积上限。
        label: 该取值的可读标签。
    """
    with pytest.raises(OrchestratorConfigError):
        make_http_config(max_sse_event_size=bad_size)


@pytest.mark.parametrize("control", [chr(code) for code in (*range(32), 127)])
@pytest.mark.parametrize(
    "factory",
    [
        pytest.param(lambda ch: make_http_config(headers={f"X{ch}Test": "ok"}), id="header-name"),
        pytest.param(lambda ch: make_http_config(url=f"http://localhost/a{ch}b"), id="url"),
        pytest.param(lambda ch: make_stdio_config(env={f"BAD{ch}NAME": "ok"}), id="env-name"),
    ],
)
def test_config_rejects_ascii_controls(control: str, factory: Callable[[str], Any]) -> None:
    """验证请求头名称、URL 和环境变量名拒绝全部 33 个 ASCII 控制字符。"""
    with pytest.raises(OrchestratorConfigError):
        factory(control)


@pytest.mark.parametrize("control", [chr(code) for code in (*range(32), 127) if code != 0x09])
def test_http_rejects_forbidden_header_value_controls(control: str) -> None:
    """逐一验证请求头值拒绝除水平制表符外的 32 个 ASCII 控制字符。"""
    with pytest.raises(OrchestratorConfigError):
        make_http_config(headers={"X-Test": f"a{control}b"})


def test_http_preserves_header_value_htab() -> None:
    """验证普通请求头值中的水平制表符不会被删除或替换。"""
    assert make_http_config(headers={"X-Test": "a\tb"}).headers["X-Test"] == "a\tb"


@pytest.mark.parametrize("name", ["", " ", "X Test", "X:Test", "X/Test", "X(Test)", "X=Test", "X-中文"])
def test_http_rejects_invalid_header_name(name: str) -> None:
    """验证请求头名称只能由非空的 HTTP token 字符组成。"""
    with pytest.raises(OrchestratorConfigError):
        make_http_config(headers={name: "ok"})


@pytest.mark.parametrize("name", ["", " ", "BAD=NAME", "=NAME"])
def test_stdio_rejects_invalid_env_name(name: str) -> None:
    """拒绝空白或带等号的环境变量名，避免把错误推迟到进程启动时。"""
    with pytest.raises(OrchestratorConfigError):
        make_stdio_config(env={name: "ok"})


@pytest.mark.parametrize("url", ["\thttp://localhost", "http://localhost\r\n"])
def test_http_rejects_controls_before_url_normalization(url: str) -> None:
    """确保首尾控制字符不会随 URL 规范化被静默移除。"""
    with pytest.raises(OrchestratorConfigError):
        make_http_config(url=url)


def test_config_preserves_valid_header_and_env_characters() -> None:
    """覆盖合法请求头标点、空值和多行环境变量值，防止两种传输误用同一限制。"""
    headers = {"X-Az09!#$%&'*+-.^_`|~": "a: b=c", "X-Empty": ""}
    assert make_http_config(headers=headers).headers == headers
    env = {"PLAYER_INFO": "a=b\nc=d"}
    assert make_stdio_config(env=env).env == env


def test_valid_configs_are_accepted_and_normalized() -> None:
    """验证合法配置可正常构造，且命令、参数与映射被规范化冻结。"""
    stdio = StdioTransportConfig(
        command="  python.exe  ",
        args=["-m", "civ5_agent_console.mcp_server"],
        env={"PLAYER_ID": "1"},
        cwd="  work  ",
    )
    assert stdio.command == "python.exe"
    assert stdio.args == ("-m", "civ5_agent_console.mcp_server")
    assert isinstance(stdio.args, tuple)
    assert stdio.cwd == Path("work")

    http_config = make_http_config(headers={"Accept": "application/json"}, http_timeout_sec=12)
    assert http_config.http_timeout_sec == 12.0
    assert isinstance(http_config.http_timeout_sec, float)
    assert http_config.headers["Accept"] == "application/json"

    aggregate = GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=http_config,
        max_pending_requests=4,
    )
    assert aggregate.transport == "streamable-http"
    assert aggregate.max_pending_requests == 4


def test_factory_assembles_expected_stdio_arguments() -> None:
    """验证 `for_civ5_mcp` 按 M2 `serve --transport stdio` 契约拼装参数序列与只读开关。"""
    config = StdioTransportConfig.for_civ5_mcp(
        python_executable=FAKE_PYTHON,
        mock_snapshot_path="snapshots/mock.json",
        snapshots_dir="snapshots",
        read_only=True,
        extra_args=("--log-level", "INFO"),
    )
    assert config.command == FAKE_PYTHON
    assert config.args[:5] == (
        "-m",
        "civ5_agent_console.mcp_server",
        "serve",
        "--transport",
        "stdio",
    )
    assert config.args[-3:] == ("--read-only", "--log-level", "INFO")
    assert "--mock-snapshot" in config.args
    assert "--live-db" not in config.args


# -----------------------------------------------------------------------------
# 三、 `S1-AC-02` / `S1-AC-07` 敏感配置脱敏与明文提取
# -----------------------------------------------------------------------------

STDIO_CLI_BARE_TOKEN = "tok-abcdef123456"
"""双参数形态 `--token <value>` 中的凭据明文。"""

STDIO_CLI_ASSIGNED_KEY = "sk-live1234567890abcdef"
"""`--api-key=<value>` 形态中被识别的 API Key 明文。"""

STDIO_CLI_URL_PASSWORD = "pw-secret-9999"
"""`args` 内嵌 URL userinfo 中的口令明文。"""

STDIO_CLI_BEARER_TOKEN = "bare-token-abcdef"
"""`args` 内嵌 `Bearer <token>` 中剥离前缀后的裸令牌明文。"""

STDIO_ENV_SECRET = "env-secret-abc123"
"""`env` 中凭据类环境变量的值明文。"""

HTTP_URL_PASSWORD = "urlpass-123"
"""`url` userinfo 中的口令明文。"""

HTTP_QUERY_SECRET = "qkey-9999"
"""`url` query 中凭据类参数值明文。"""

HTTP_BEARER_HEADER = "bearer-token-777"
"""`Authorization: Bearer <token>` 中的裸令牌明文。"""

HTTP_CUSTOM_HEADER_SECRET = "bridge-auth-555"
"""自定义鉴权 Header `X-Bridge-Auth` 的值明文。"""

ALL_CONFIG_SECRETS: tuple[str, ...] = (
    STDIO_CLI_BARE_TOKEN,
    STDIO_CLI_ASSIGNED_KEY,
    STDIO_CLI_URL_PASSWORD,
    STDIO_CLI_BEARER_TOKEN,
    STDIO_ENV_SECRET,
    HTTP_URL_PASSWORD,
    HTTP_QUERY_SECRET,
    HTTP_BEARER_HEADER,
    HTTP_CUSTOM_HEADER_SECRET,
)
"""全部必须"零明文残留"的配置凭据集合。"""


def build_secret_laden_stdio() -> StdioTransportConfig:
    """构造携带四类 `args` 凭据与一类 `env` 凭据的 `stdio` 配置。

    返回：
        含 `--token` 双参数、`--api-key=` 赋值、URL userinfo 口令、`Bearer` 裸令牌与
        敏感环境变量的 `StdioTransportConfig`。
    """
    return StdioTransportConfig(
        command=FAKE_PYTHON,
        args=(
            "--token",
            STDIO_CLI_BARE_TOKEN,
            f"--api-key={STDIO_CLI_ASSIGNED_KEY}",
            f"--endpoint=http://bridge:{STDIO_CLI_URL_PASSWORD}@127.0.0.1:65530/mcp",
            f"Bearer {STDIO_CLI_BEARER_TOKEN}",
        ),
        env={"OPENAI_API_KEY": STDIO_ENV_SECRET, "PLAYER_ID": "1"},
    )


def build_secret_laden_http() -> StreamableHttpTransportConfig:
    """构造携带 URL 口令、query 敏感参数与两类鉴权 Header 的 `streamable-http` 配置。

    返回：
        含 userinfo 口令、`api_key` query、`Authorization` 与 `X-Bridge-Auth` Header 的配置。
    """
    return StreamableHttpTransportConfig(
        url=(
            f"https://bridge:{HTTP_URL_PASSWORD}@example.com:8443/mcp"
            f"?api_key={HTTP_QUERY_SECRET}&mode=live"
        ),
        headers={
            "Authorization": f"Bearer {HTTP_BEARER_HEADER}",
            "X-Bridge-Auth": HTTP_CUSTOM_HEADER_SECRET,
            "Accept": "application/json",
        },
    )


def test_stdio_collect_secret_values_extracts_all_credentials() -> None:
    """验证 `StdioTransportConfig.collect_secret_values()` 完整提取 `args` 与 `env` 凭据。"""
    collected = build_secret_laden_stdio().collect_secret_values()
    expected = (
        STDIO_CLI_BARE_TOKEN,
        STDIO_CLI_ASSIGNED_KEY,
        STDIO_CLI_URL_PASSWORD,
        STDIO_CLI_BEARER_TOKEN,
        STDIO_ENV_SECRET,
    )
    missing = [secret for secret in expected if secret not in collected]
    assert missing == [], f"collect_secret_values 遗漏凭据: {missing}"
    assert "1" not in collected, "非敏感环境变量值不得进入脱敏清单"


def test_http_collect_secret_values_extracts_all_credentials() -> None:
    """验证 `StreamableHttpTransportConfig.collect_secret_values()` 覆盖 URL 与 Header 凭据。"""
    collected = build_secret_laden_http().collect_secret_values()
    expected = (
        HTTP_URL_PASSWORD,
        HTTP_QUERY_SECRET,
        f"Bearer {HTTP_BEARER_HEADER}",
        HTTP_BEARER_HEADER,
        HTTP_CUSTOM_HEADER_SECRET,
    )
    missing = [secret for secret in expected if secret not in collected]
    assert missing == [], f"collect_secret_values 遗漏凭据: {missing}"


def test_http_redacts_sensitive_headers_with_htab() -> None:
    """验证含水平制表符的鉴权头在配置表示中被遮蔽，且下游能脱敏完整值和裸凭证。"""
    headers = {"Authorization": "Bearer\tsecretvalue", "X-Api-Key": "foo\tbar"}
    config = make_http_config(headers=headers)
    assert config.headers == headers
    collected = config.collect_secret_values()
    assert {*headers.values(), "secretvalue"} <= set(collected)
    rendered = repr(config)
    assert REDACTED_PLACEHOLDER in rendered
    assert_no_plaintext(rendered, ("secretvalue", "foo", "bar"))
    sanitized = redact_orchestrator_secrets("Bearer\tsecretvalue | foo\tbar | secretvalue", collected)
    assert sanitized == " | ".join([REDACTED_PLACEHOLDER] * 3)


def test_aggregate_collect_secret_values_merges_subconfigs_and_extra() -> None:
    """验证聚合配置合并两路子配置与 `extra_secret_values` 并对齐顺序去重。"""
    aggregate = GameAdapterTransportConfig(
        transport="stdio",
        stdio=build_secret_laden_stdio(),
        streamable_http=build_secret_laden_http(),
        extra_secret_values=("extra-secret-xyz", STDIO_ENV_SECRET),
    )
    collected = aggregate.collect_secret_values()
    assert "extra-secret-xyz" in collected
    assert collected.count(STDIO_ENV_SECRET) == 1, "重复凭据必须去重"
    for secret in ALL_CONFIG_SECRETS:
        assert secret in collected, f"聚合清单遗漏凭据: {secret}"


@pytest.mark.parametrize(
    "render",
    (
        lambda: repr(build_secret_laden_stdio()),
        lambda: repr(build_secret_laden_http()),
        lambda: repr(
            GameAdapterTransportConfig(
                transport="stdio",
                stdio=build_secret_laden_stdio(),
                streamable_http=build_secret_laden_http(),
                extra_secret_values=("extra-secret-xyz",),
            )
        ),
    ),
    ids=["stdio-repr", "http-repr", "aggregate-repr"],
)
def test_config_repr_has_zero_plaintext_credentials(render: Callable[[], str]) -> None:
    """验证三种配置的 `repr()` 对全部凭据明文残留数为 0。

    参数：
        render: 产出目标 `repr()` 文本的零参工厂。
    """
    text = render()
    assert_no_plaintext(text, (*ALL_CONFIG_SECRETS, "extra-secret-xyz"))
    assert REDACTED_PLACEHOLDER in text, "敏感字段应被替换为统一脱敏占位符"


SECRET_ECHOING_BAD_CONFIGS: tuple[tuple[str, Callable[[], Any], str], ...] = (
    (
        "请求头值通过换行注入鉴权凭据",
        lambda: make_http_config(headers={"X-Test": "ok\r\nAuthorization: Bearer secretvalue"}),
        "secretvalue",
    ),
    (
        "非法请求头名内嵌凭据",
        lambda: make_http_config(headers={"X-Test\nAuthorization: Bearer secretvalue": "ok"}),
        "secretvalue",
    ),
    (
        "含 NUL 的 URL 内嵌口令",
        lambda: make_http_config(url="http://user:urlpass@localhost/a\x00b"),
        "urlpass",
    ),
    (
        "含控制字符的 URL 携带敏感查询参数",
        lambda: make_http_config(url=f"http://localhost/mcp?api_key={HTTP_QUERY_SECRET}\x7f"),
        HTTP_QUERY_SECRET,
    ),
    (
        "非法环境变量名对应敏感值",
        lambda: make_stdio_config(env={"BAD=NAME": "secretvalue"}),
        "secretvalue",
    ),
    (
        "transport 取值内嵌 API Key",
        lambda: GameAdapterTransportConfig(transport=STDIO_CLI_ASSIGNED_KEY, stdio=make_stdio_config()),
        STDIO_CLI_ASSIGNED_KEY,
    ),
    (
        "encoding_error_handler 内嵌 Bearer 令牌",
        lambda: make_stdio_config(encoding_error_handler=f"Bearer {HTTP_BEARER_HEADER}"),
        HTTP_BEARER_HEADER,
    ),
    (
        "https 端口非法且 url 内嵌口令",
        lambda: StreamableHttpTransportConfig(url=f"https://user:{HTTP_URL_PASSWORD}@host:99999/mcp"),
        HTTP_URL_PASSWORD,
    ),
)
"""会回显非法取值的配置反例（用于验证异常消息同样经过脱敏）。"""


@pytest.mark.parametrize(
    ("case_name", "factory", "secret"),
    SECRET_ECHOING_BAD_CONFIGS,
    ids=[name for name, _, _ in SECRET_ECHOING_BAD_CONFIGS],
)
def test_config_error_message_has_zero_plaintext(
    case_name: str,
    factory: Callable[[], Any],
    secret: str,
) -> None:
    """验证配置校验异常消息对回显的非法取值执行脱敏（残留数 = 0）。

    参数：
        case_name: 反例中文名称（用于失败定位）。
        factory: 触发该反例的工厂。
        secret: 必须零残留的凭据明文。
    """
    with pytest.raises(OrchestratorConfigError) as exc_info:
        factory()
    error = exc_info.value
    assert_no_plaintext(str(error), (secret,))
    assert_no_plaintext(error.message, (secret,))
    assert_no_plaintext(json.dumps(error.details, ensure_ascii=False), (secret,))
    assert_no_plaintext(json.dumps(error.to_dict(), ensure_ascii=False), (secret,))


# -----------------------------------------------------------------------------
# 四、 `S1-AC-06` M2 双路径解包、四类受控态与标量兼容
# -----------------------------------------------------------------------------


class _EndTurnLikeModel(BaseModel):
    """测试用最小强类型模型：仅校验回合结束三字段，用于验证 `expected_model` 注入。"""

    turn_ended: bool
    ended_turn_number: int
    status: str


DUAL_PATH_PAYLOAD: dict[str, Any] = {
    "turn_ended": True,
    "ended_turn_number": 42,
    "status": "WAITING_NEXT_TURN",
}
"""同一份业务载荷，分别以结构化字典与 JSON 文本两种载体传入。"""


@pytest.mark.parametrize(
    "result",
    (
        make_call_result(payload=dict(DUAL_PATH_PAYLOAD)),
        make_call_result(text=json.dumps(DUAL_PATH_PAYLOAD)),
    ),
    ids=["structured-content-path", "text-json-path"],
)
def test_dual_path_unpacking_is_lossless(result: CallToolResult) -> None:
    """验证 `structured_content` 字典路径与文本 JSON 路径解包结果完全一致且无损。

    参数：
        result: 分别走结构化路径与文本路径的 `CallToolResult`。
    """
    outcome = unpack_mcp_tool_result("end_turn", result)
    assert outcome.kind is McpOutcomeKind.OK
    assert outcome.tool_name == "end_turn"
    assert outcome.raw_payload == DUAL_PATH_PAYLOAD
    assert outcome.model is None


@pytest.mark.parametrize(
    "result",
    (
        make_call_result(payload=dict(DUAL_PATH_PAYLOAD)),
        make_call_result(text=json.dumps(DUAL_PATH_PAYLOAD)),
    ),
    ids=["structured-content-path", "text-json-path"],
)
def test_dual_path_unpacking_can_validate_expected_model(result: CallToolResult) -> None:
    """验证双路径在传入 `expected_model` 时都能自动完成 Pydantic 反序列化。

    参数：
        result: 分别走结构化路径与文本路径的 `CallToolResult`。
    """
    outcome = unpack_mcp_tool_result("end_turn", result, expected_model=_EndTurnLikeModel)
    assert outcome.kind is McpOutcomeKind.OK
    assert isinstance(outcome.model, _EndTurnLikeModel)
    assert outcome.model.ended_turn_number == 42


def test_structured_content_takes_priority_over_text() -> None:
    """验证两路同时存在且内容冲突时，结构化字典优先且文本不会被误读。"""
    result = make_call_result(payload={"value": 1}, text=json.dumps({"value": 2}))
    outcome = unpack_mcp_tool_result("get_state", result)
    assert outcome.raw_payload == {"value": 1}


CONFIRM_REQUIRED_PAYLOAD: dict[str, Any] = {
    "requires_confirmation": True,
    "status": "CONFIRMATION_REQUIRED",
    "tool_name": "execute_unit_action",
    "risk_category": "UNIT_MISSION_HIGH_RISK",
    "confirm_token": "token-abc-123",
    "expires_at_epoch": 1_900_000_000.0,
    "ttl_sec": 60.0,
    "action_summary": "向 (12, 34) 发起近战攻击",
    "preview_details": {"attacker": 7, "defender": 9},
}
"""高危写操作首次调用返回的二次确认令牌载荷。"""

READ_ONLY_BLOCKED_PAYLOAD: dict[str, Any] = {
    "executed": False,
    "blocked_by": "READ_ONLY_MODE",
    "tool_name": "execute_unit_action",
    "error_reason": "只读模式下禁止执行写工具",
}
"""只读模式拦截写工具调用时返回的标准拒绝载荷。"""


def test_confirm_required_payload_maps_to_controlled_state() -> None:
    """验证 `ConfirmRequiredDTO` 指纹被识别为 `CONFIRM_REQUIRED` 且载荷完整。"""
    outcome = unpack_mcp_tool_result("execute_unit_action", make_call_result(payload=dict(CONFIRM_REQUIRED_PAYLOAD)))
    assert outcome.kind is McpOutcomeKind.CONFIRM_REQUIRED
    assert isinstance(outcome.confirm_required, ConfirmRequiredDTO)
    assert outcome.confirm_required.confirm_token == "token-abc-123"
    assert outcome.read_only_blocked is None
    assert outcome.tool_error is None


def test_confirm_required_takes_priority_over_expected_model() -> None:
    """验证即使传入 `expected_model`，二次确认令牌仍优先识别为 `CONFIRM_REQUIRED`。"""
    outcome = unpack_mcp_tool_result(
        "execute_unit_action",
        make_call_result(payload=dict(CONFIRM_REQUIRED_PAYLOAD)),
        expected_model=_EndTurnLikeModel,
    )
    assert outcome.kind is McpOutcomeKind.CONFIRM_REQUIRED
    assert outcome.model is None


def test_read_only_blocked_payload_maps_to_controlled_state() -> None:
    """验证 `ReadOnlyBlockedDTO` 载荷映射为 `READ_ONLY_BLOCKED` 且中文纠偏提示非空。"""
    outcome = unpack_mcp_tool_result("execute_unit_action", make_call_result(payload=dict(READ_ONLY_BLOCKED_PAYLOAD)))
    assert outcome.kind is McpOutcomeKind.READ_ONLY_BLOCKED
    assert isinstance(outcome.read_only_blocked, ReadOnlyBlockedDTO)
    assert outcome.read_only_blocked.blocked_by == "READ_ONLY_MODE"
    assert outcome.remediation_hint.strip()
    assert "只读" in outcome.remediation_hint


@pytest.mark.parametrize(
    ("tool_name", "payload", "label"),
    (
        (
            "end_turn",
            {"turn_ended": False, "ended_turn_number": 12, "status": "BLOCKED"},
            "EndTurnResultDTO(status=BLOCKED)",
        ),
        (
            "wait_for_next_turn",
            {"synced": False, "interrupted_by_diplo_prompt": True, "runtime_mode": "MOCK"},
            "NextTurnSyncResultDTO(synced=False, interrupted=True)",
        ),
        (
            "execute_unit_action",
            {"executed": False, "timed_out": True, "error_reason": None},
            "ActionExecutionResultDTO(timed_out=True)",
        ),
    ),
    ids=["end-turn-blocked", "next-turn-diplo-interrupt", "unit-action-timed-out"],
)
def test_legal_business_dtos_stay_ok_under_is_error_false(
    tool_name: str,
    payload: dict[str, Any],
    label: str,
) -> None:
    """验证 `is_error=False` 下的受控业务结果 DTO（含阻塞 / 超时 / 外交打断）100% 判为 `OK`。

    参数：
        tool_name: 工具名。
        payload: 合法业务结果载荷。
        label: 载荷语义的中文说明（用于失败定位）。
    """
    outcome = unpack_mcp_tool_result(tool_name, make_call_result(payload=payload))
    assert outcome.kind is McpOutcomeKind.OK, f"{label} 被误判为 {outcome.kind}"
    assert outcome.raw_payload == payload


def test_blocked_end_turn_result_validates_against_real_dto() -> None:
    """验证阻塞态结束回合载荷可通过真实 `EndTurnResultDTO` 强类型校验且仍为 `OK`。"""
    payload = {"turn_ended": False, "ended_turn_number": 12, "status": "BLOCKED"}
    outcome = unpack_mcp_tool_result("end_turn", make_call_result(payload=payload), expected_model=EndTurnResultDTO)
    assert outcome.kind is McpOutcomeKind.OK
    assert isinstance(outcome.model, EndTurnResultDTO)
    assert outcome.model.status == "BLOCKED"


def test_diplo_interrupt_result_validates_against_real_dto() -> None:
    """验证外交弹窗打断载荷可通过真实 `NextTurnSyncResultDTO` 校验且仍为 `OK`。"""
    payload = {"synced": False, "interrupted_by_diplo_prompt": True, "runtime_mode": "MOCK"}
    outcome = unpack_mcp_tool_result(
        "wait_for_next_turn",
        make_call_result(payload=payload),
        expected_model=NextTurnSyncResultDTO,
    )
    assert outcome.kind is McpOutcomeKind.OK
    assert isinstance(outcome.model, NextTurnSyncResultDTO)
    assert outcome.model.synced is False
    assert outcome.model.interrupted_by_diplo_prompt is True


def test_timed_out_unit_action_validates_against_real_dto() -> None:
    """验证含 `timed_out=True` 的单位动作结算载荷可通过真实 DTO 校验且仍为 `OK`。"""
    payload = {"executed": False, "timed_out": True}
    outcome = unpack_mcp_tool_result(
        "execute_unit_action",
        make_call_result(payload=payload),
        expected_model=ActionExecutionResultDTO,
    )
    assert outcome.kind is McpOutcomeKind.OK
    assert isinstance(outcome.model, ActionExecutionResultDTO)
    assert outcome.model.timed_out is True


SCALAR_SNAPSHOT_PATH = "/srv/snapshots/turn-0042.json"


def test_registered_scalar_tool_returns_ok_string() -> None:
    """验证 `save_turn_snapshot` 的裸字符串返回被解包为 `OK` 且 `raw_payload` 为 `str`。"""
    outcome = unpack_mcp_tool_result("save_turn_snapshot", make_call_result(text=SCALAR_SNAPSHOT_PATH))
    assert outcome.kind is McpOutcomeKind.OK
    assert isinstance(outcome.raw_payload, str)
    assert outcome.raw_payload == SCALAR_SNAPSHOT_PATH


def test_allow_scalar_str_flag_permits_scalar_for_other_tools() -> None:
    """验证显式 `allow_scalar_str=True` 时非登记工具同样可接受标量字符串。"""
    outcome = unpack_mcp_tool_result("get_state", make_call_result(text="plain text"), allow_scalar_str=True)
    assert outcome.kind is McpOutcomeKind.OK
    assert outcome.raw_payload == "plain text"


def test_scalar_json_string_payload_is_accepted_for_registered_tool() -> None:
    """验证可解析为 JSON 字符串的标量载荷同样按标量放行规则处理。"""
    outcome = unpack_mcp_tool_result("save_turn_snapshot", make_call_result(text=json.dumps(SCALAR_SNAPSHOT_PATH)))
    assert outcome.kind is McpOutcomeKind.OK
    assert outcome.raw_payload == SCALAR_SNAPSHOT_PATH


def test_scalar_tool_with_expected_model_raises_schema_invalid() -> None:
    """验证标量工具误传 `expected_model` 时确定性抛出 `MCP_RESPONSE_SCHEMA_INVALID`。"""
    with pytest.raises(GameAdapterFaultError) as exc_info:
        unpack_mcp_tool_result(
            "save_turn_snapshot",
            make_call_result(text=SCALAR_SNAPSHOT_PATH),
            expected_model=_EndTurnLikeModel,
            confirmation_sent=True,
        )
    error = exc_info.value
    assert error.code == "MCP_RESPONSE_SCHEMA_INVALID"
    assert error.retryable is False
    assert error.confirmation_sent is True
    assert error.fault.tool_name == "save_turn_snapshot"


@pytest.mark.parametrize(
    ("case_name", "result"),
    (
        ("非标量工具返回裸字符串", make_call_result(text="hello world")),
        ("非标量工具返回截断 JSON", make_call_result(text='{"turn": 3, "cities": [')),
        ("空内容块且无结构化载荷", make_call_result()),
        ("文本块为空白字符", make_call_result(text="   ")),
        ("JSON 标量为数字", make_call_result(text="1024")),
        ("JSON 标量为布尔", make_call_result(text="true")),
    ),
    ids=[
        "bare-string",
        "truncated-json",
        "empty-content",
        "blank-text",
        "json-number",
        "json-bool",
    ],
)
def test_corrupted_or_unexpected_payloads_fail_closed(case_name: str, result: CallToolResult) -> None:
    """验证未登记标量的工具遇到标量 / 畸形 / 空载荷时抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`。

    参数：
        case_name: 反例中文名称（用于失败定位）。
        result: 触发该反例的工具结果。
    """
    with pytest.raises(GameAdapterFaultError) as exc_info:
        unpack_mcp_tool_result("get_state", result)
    assert exc_info.value.code == "MCP_PROTOCOL_PAYLOAD_CORRUPTED", case_name
    assert exc_info.value.retryable is False


MISSING_ATTRIBUTE_CONTAINERS: tuple[tuple[str, Any], ...] = (
    ("缺少 structured_content", SimpleNamespace(is_error=False, content=[TextContent(type="text", text="{}")])),
    ("缺少 content", SimpleNamespace(is_error=False, structured_content={"a": 1})),
    ("缺少 is_error", SimpleNamespace(content=[], structured_content={"a": 1})),
    ("完全不是结果对象", "not-a-result-object"),
    (
        "InputRequiredResult 风格对象",
        SimpleNamespace(is_error=False, content=[], structured_content=None, input_requests=[{"method": "elicitation"}]),
    ),
)
"""容器契约被破坏的结果对象（缺失必备属性或属于交互挂起结果）。"""


@pytest.mark.parametrize(
    ("case_name", "container"),
    MISSING_ATTRIBUTE_CONTAINERS,
    ids=[name for name, _ in MISSING_ATTRIBUTE_CONTAINERS],
)
def test_malformed_result_containers_fail_closed(case_name: str, container: Any) -> None:
    """验证缺少容器属性或交互挂起结果一律抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`。

    参数：
        case_name: 反例中文名称（用于失败定位）。
        container: 畸形结果对象。
    """
    with pytest.raises(GameAdapterFaultError) as exc_info:
        unpack_mcp_tool_result("get_state", container)
    assert exc_info.value.code == "MCP_PROTOCOL_PAYLOAD_CORRUPTED", case_name


# -----------------------------------------------------------------------------
# 五、 `S1-AC-07` 错误二分、未知码 Fail-Closed 与 `confirmation_sent` 透传
# -----------------------------------------------------------------------------

RECOVERABLE_CODES: tuple[str, ...] = (
    "INVALID_PARAMS",
    "LUA_RPC_ERROR",
    "UNIT_NOT_FOUND",
    "UNKNOWN_TOOL",
)
"""抽样覆盖的可自愈业务拒绝错误码（须映射为 `BUSINESS_REJECTED`）。"""

INFRA_CODES: tuple[str, ...] = (
    "BRIDGE_UNAVAILABLE",
    "RPC_TIMEOUT",
    "INVALID_LUA_PAYLOAD",
    "INTERNAL_ERROR",
    "CONFIG_INVALID",
    "SNAPSHOT_INVALID",
)
"""全部 6 个不可自愈基础设施故障错误码（须抛出 `GameAdapterFaultError`）。"""


def test_read_only_mode_error_maps_to_read_only_blocked() -> None:
    """验证 `is_error=True` 且错误码为 `READ_ONLY_MODE` 时映射为 `READ_ONLY_BLOCKED`。"""
    outcome = unpack_mcp_tool_result(
        "execute_unit_action",
        make_tool_error_result("READ_ONLY_MODE", message="只读模式已拦截该写操作"),
    )
    assert outcome.kind is McpOutcomeKind.READ_ONLY_BLOCKED
    assert outcome.read_only_blocked is not None
    assert outcome.read_only_blocked.error_reason == "只读模式已拦截该写操作"
    assert "只读" in outcome.remediation_hint


@pytest.mark.parametrize("code", RECOVERABLE_CODES, ids=list(RECOVERABLE_CODES))
@pytest.mark.parametrize("confirmation_sent", (False, True), ids=["confirm-false", "confirm-true"])
def test_recoverable_codes_map_to_business_rejected(code: str, confirmation_sent: bool) -> None:
    """验证可自愈业务错误码映射为 `BUSINESS_REJECTED` 且携带错误载荷与中文纠偏提示。

    参数：
        code: 可自愈业务错误码。
        confirmation_sent: 二次确认是否已发出（不得影响受控态归类）。
    """
    outcome = unpack_mcp_tool_result(
        "execute_unit_action",
        make_tool_error_result(code, message="底层业务拒绝", details={"field": "unit_id"}),
        confirmation_sent=confirmation_sent,
    )
    assert outcome.kind is McpOutcomeKind.BUSINESS_REJECTED
    assert isinstance(outcome.tool_error, ToolErrorDTO)
    assert outcome.tool_error.code == code
    assert outcome.remediation_hint.strip()
    assert any("\u4e00" <= ch <= "\u9fff" for ch in outcome.remediation_hint), "纠偏提示必须为中文"


@pytest.mark.parametrize("code", INFRA_CODES, ids=list(INFRA_CODES))
@pytest.mark.parametrize("confirmation_sent", (False, True), ids=["confirm-false", "confirm-true"])
def test_infra_fault_codes_raise_fault_error(code: str, confirmation_sent: bool) -> None:
    """验证 6 个基础设施故障错误码全部抛出 `GameAdapterFaultError` 且精确透传确认标记。

    参数：
        code: 基础设施故障错误码。
        confirmation_sent: 期望被原样透传的二次确认标记。
    """
    with pytest.raises(GameAdapterFaultError) as exc_info:
        unpack_mcp_tool_result(
            "get_state",
            make_tool_error_result(code, message="底层设施故障"),
            confirmation_sent=confirmation_sent,
        )
    error = exc_info.value
    assert error.code == code
    assert error.retryable is True
    assert error.confirmation_sent is confirmation_sent
    assert error.fault.confirmation_sent is confirmation_sent
    assert error.fault.tool_name == "get_state"


@pytest.mark.parametrize("confirmation_sent", (False, True), ids=["confirm-false", "confirm-true"])
def test_unknown_error_code_fails_closed(confirmation_sent: bool) -> None:
    """验证未登记错误码 Fail-Closed 抛故障，错误码原样保留且 `retryable=True`。

    参数：
        confirmation_sent: 期望被原样透传的二次确认标记。
    """
    with pytest.raises(GameAdapterFaultError) as exc_info:
        unpack_mcp_tool_result(
            "get_state",
            make_tool_error_result("UNKNOWN_VENDOR_BOOM", message="厂商私有错误"),
            confirmation_sent=confirmation_sent,
        )
    error = exc_info.value
    assert error.code == "UNKNOWN_VENDOR_BOOM"
    assert error.retryable is True
    assert error.confirmation_sent is confirmation_sent
    classification = error.fault.details.get("classification")
    assert classification == "UNKNOWN_CODE_FAIL_CLOSED"


@pytest.mark.parametrize(
    ("raw_text", "expected_code"),
    (
        ("Unknown tool: ghost_tool", "UNKNOWN_TOOL"),
        ("validation error for CallToolRequestParams.arguments: field required", "INVALID_PARAMS"),
    ),
    ids=["framework-unknown-tool", "framework-validation-error"],
)
def test_framework_precheck_text_is_synthesized_as_business_rejection(raw_text: str, expected_code: str) -> None:
    """验证 MCP 框架层前置拦截纯文本被合成为可自愈业务拒绝。

    参数：
        raw_text: 框架层拦截文本。
        expected_code: 期望合成的业务错误码。
    """
    outcome = unpack_mcp_tool_result("get_state", make_call_result(is_error=True, text=raw_text))
    assert outcome.kind is McpOutcomeKind.BUSINESS_REJECTED
    assert outcome.tool_error is not None
    assert outcome.tool_error.code == expected_code
    assert outcome.tool_error.details.get("framework_precheck") is True


@pytest.mark.parametrize(
    ("case_name", "raw_text"),
    (
        ("管道损坏纯文本", "connection reset by peer"),
        ("子进程崩溃栈", "Traceback (most recent call last): boom"),
        ("空白错误文本", "   "),
    ),
    ids=["pipe-broken", "crash-trace", "blank-text"],
)
def test_non_json_error_text_fails_closed(case_name: str, raw_text: str) -> None:
    """验证不命中框架拦截特征的非 JSON 错误文本抛 `MCP_PROTOCOL_PAYLOAD_CORRUPTED`。

    参数：
        case_name: 反例中文名称（用于失败定位）。
        raw_text: 非标准错误文本。
    """
    with pytest.raises(GameAdapterFaultError) as exc_info:
        unpack_mcp_tool_result("get_state", make_call_result(is_error=True, text=raw_text))
    assert exc_info.value.code == "MCP_PROTOCOL_PAYLOAD_CORRUPTED", case_name


LEAK_TOKEN_SK = "sk-leak1234567890abcdef"
"""注入用的 OpenAI 风格 API Key 明文。"""

LEAK_TOKEN_BEARER = "bearer-leak-token-9876"
"""注入用的裸 Bearer 令牌明文。"""

LEAK_TOKEN_HEADER = "x-bridge-secret-4321"
"""注入用的自定义鉴权 Header 明文。"""

LEAK_TOKEN_URL_PASSWORD = "url-leak-pass-2468"
"""注入用的 URL 口令明文。"""

ALL_LEAK_TOKENS: tuple[str, ...] = (
    LEAK_TOKEN_SK,
    LEAK_TOKEN_BEARER,
    LEAK_TOKEN_HEADER,
    LEAK_TOKEN_URL_PASSWORD,
)
"""必须在全部异常出口与受控态载荷中零残留的凭据集合。"""

LEAKY_MESSAGE = (
    f"上游拒绝：api_key={LEAK_TOKEN_SK}；Authorization: Bearer {LEAK_TOKEN_BEARER}；"
    f"X-Bridge-Auth: {LEAK_TOKEN_HEADER}；endpoint=https://user:{LEAK_TOKEN_URL_PASSWORD}@bridge.local/mcp"
)
"""同时内嵌四类凭据格式的错误消息。"""


def test_infra_fault_is_fully_redacted_across_all_surfaces() -> None:
    """验证 `GameAdapterFaultError` 的全部对外出口对四类凭据明文残留数为 0。"""
    with pytest.raises(GameAdapterFaultError) as exc_info:
        unpack_mcp_tool_result(
            "execute_unit_action",
            make_tool_error_result(
                "RPC_TIMEOUT",
                message=LEAKY_MESSAGE,
                details={
                    "endpoint": f"https://user:{LEAK_TOKEN_URL_PASSWORD}@bridge.local/mcp",
                    "nested": {"authorization": f"Bearer {LEAK_TOKEN_BEARER}"},
                    "api_key": LEAK_TOKEN_SK,
                },
            ),
            secret_values=ALL_LEAK_TOKENS,
            confirmation_sent=True,
        )
    error = exc_info.value
    for surface_name, text in (
        ("str(err)", str(error)),
        ("err.message", error.message),
        ("err.details", json.dumps(error.details, ensure_ascii=False, default=str)),
        ("err.fault", repr(error.fault)),
        ("err.to_dict()", json.dumps(error.to_dict(), ensure_ascii=False, default=str)),
    ):
        assert_no_plaintext(text, ALL_LEAK_TOKENS)

    assert error.confirmation_sent is True
    assert error.code == "RPC_TIMEOUT"


def test_business_rejection_is_fully_redacted() -> None:
    """验证可自愈业务拒绝的 `raw_payload` 与 `remediation_hint` 对凭据明文零残留。"""
    outcome = unpack_mcp_tool_result(
        "execute_unit_action",
        make_tool_error_result("INVALID_PARAMS", message=LEAKY_MESSAGE, details={"api_key": LEAK_TOKEN_SK}),
        secret_values=ALL_LEAK_TOKENS,
    )
    assert outcome.kind is McpOutcomeKind.BUSINESS_REJECTED
    assert_no_plaintext(outcome.remediation_hint, ALL_LEAK_TOKENS)
    assert_no_plaintext(json.dumps(outcome.raw_payload, ensure_ascii=False, default=str), ALL_LEAK_TOKENS)
    assert outcome.tool_error is not None
    assert_no_plaintext(outcome.tool_error.message, ALL_LEAK_TOKENS)


def test_controlled_states_redact_raw_payload() -> None:
    """验证二次确认与只读拦截受控态的 `raw_payload` 同样完成递归脱敏。"""
    confirm_payload = dict(CONFIRM_REQUIRED_PAYLOAD)
    confirm_payload["preview_details"] = {"endpoint": f"https://user:{LEAK_TOKEN_URL_PASSWORD}@bridge.local"}

    confirm_outcome = unpack_mcp_tool_result(
        "execute_unit_action",
        make_call_result(payload=confirm_payload),
        secret_values=ALL_LEAK_TOKENS,
    )
    assert confirm_outcome.kind is McpOutcomeKind.CONFIRM_REQUIRED
    assert_no_plaintext(json.dumps(confirm_outcome.raw_payload, ensure_ascii=False), ALL_LEAK_TOKENS)

    blocked_payload = dict(READ_ONLY_BLOCKED_PAYLOAD)
    blocked_payload["error_reason"] = f"拦截：api_key={LEAK_TOKEN_SK}"
    blocked_outcome = unpack_mcp_tool_result(
        "execute_unit_action",
        make_call_result(payload=blocked_payload),
        secret_values=ALL_LEAK_TOKENS,
    )
    assert blocked_outcome.kind is McpOutcomeKind.READ_ONLY_BLOCKED
    assert_no_plaintext(json.dumps(blocked_outcome.raw_payload, ensure_ascii=False), ALL_LEAK_TOKENS)
    assert blocked_outcome.read_only_blocked is not None
    assert_no_plaintext(blocked_outcome.read_only_blocked.error_reason, ALL_LEAK_TOKENS)


def test_defensive_tool_error_payload_on_success_branch_is_classified() -> None:
    """验证 `is_error=False` 却透传 `ok=False` 错误载荷时仍按四级分类处理。"""
    payload = {"ok": False, "code": "UNIT_NOT_FOUND", "message": "单位不存在", "details": {}}
    outcome = unpack_mcp_tool_result("get_tactical", make_call_result(payload=payload))
    assert outcome.kind is McpOutcomeKind.BUSINESS_REJECTED
    assert outcome.tool_error is not None
    assert outcome.tool_error.code == "UNIT_NOT_FOUND"


def test_defensive_infra_payload_on_success_branch_raises_fault() -> None:
    """验证成功分支透传的基础设施故障码同样抛出脱敏故障（不得静默吞成成功）。"""
    payload = {"ok": False, "code": "SNAPSHOT_INVALID", "message": "快照损坏", "details": {}}
    with pytest.raises(GameAdapterFaultError) as exc_info:
        unpack_mcp_tool_result("get_state", make_call_result(payload=payload), confirmation_sent=True)
    assert exc_info.value.code == "SNAPSHOT_INVALID"
    assert exc_info.value.confirmation_sent is True


def test_builders_produce_redacted_artifacts() -> None:
    """验证 `build_adapter_fault_error` 与 `build_remediation_hint` 默认即完成脱敏。"""
    error = build_adapter_fault_error(
        code=" RPC TIMEOUT ",
        message=LEAKY_MESSAGE,
        tool_name="execute_unit_action",
        retryable=True,
        confirmation_sent=True,
        details={"api_key": LEAK_TOKEN_SK},
        secret_values=ALL_LEAK_TOKENS,
    )
    assert error.code == "RPC_TIMEOUT", "错误码内部空白必须折叠为下划线"
    assert error.confirmation_sent is True
    assert_no_plaintext(str(error), ALL_LEAK_TOKENS)

    hint = build_remediation_hint(
        "execute_unit_action",
        "VENDOR_NEW_CODE",
        LEAKY_MESSAGE,
        {"field": "unit_id"},
        secret_values=ALL_LEAK_TOKENS,
    )
    assert hint.strip()
    assert_no_plaintext(hint, ALL_LEAK_TOKENS)


# -----------------------------------------------------------------------------
# 六、 `S1-AC-01` 静态审计器反例（调用 `run_m4pkg1_tests._audit_game_adapter_ast`）
# -----------------------------------------------------------------------------

COMPLIANT_INIT_SOURCE = '''"""合规最小包（中文 docstring 覆盖）。"""

from __future__ import annotations

MODULE_LABEL = "compliant"
'''
"""合规最小包入口：仅含中文模块 docstring 与一个常量。"""


def _load_audit_runner() -> Any:
    """导入仓库根 `tests/run_m4pkg1_tests.py` 运行器模块。

    做什么：
        把 `tests/` 目录临时并入 `sys.path`（该目录不是包），随后按模块名导入运行器，
        以便直接调用其 `_audit_game_adapter_ast` 静态审计入口。

    返回：
        已导入的 `run_m4pkg1_tests` 模块对象。

    为什么这么做（`S1-AC-01`）：
        本用例的目标是"用反例验证审计器本身有效"，必须复用生产审计实现本体，
        重新实现一遍等价逻辑将无法证明真实审计器具备检出能力。
    """
    tests_dir = Path(__file__).resolve().parents[2]
    if str(tests_dir) not in sys.path:
        sys.path.insert(0, str(tests_dir))
    import run_m4pkg1_tests  # noqa: PLC0415 - 按需延迟导入，避免污染其他用例的导入顺序

    return run_m4pkg1_tests


@pytest.fixture(scope="module")
def audit_runner() -> Any:
    """提供已导入的静态审计运行器模块（模块级复用，避免重复改写 `sys.path`）。"""
    return _load_audit_runner()


def write_virtual_package(tmp_path: Path, files: dict[str, str]) -> Path:
    """在临时目录内写出虚拟 `game_adapter` 包的源码文件集合。

    参数：
        tmp_path: pytest 提供的临时目录。
        files: 相对文件键到源码文本的映射。

    返回：
        作为虚拟包根目录的路径。
    """
    package_dir = tmp_path / "game_adapter"
    package_dir.mkdir(parents=True, exist_ok=True)
    for rel_name, source in files.items():
        target = package_dir / rel_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    return package_dir


def run_audit(audit_runner: Any, package_dir: Path) -> tuple[int, int, list[str]]:
    """调用真实审计器审计给定虚拟包目录（跳过运行器自身 docstring 检查）。

    参数：
        audit_runner: 已导入的审计运行器模块。
        package_dir: 待审计的虚拟包目录。

    返回：
        `(通过检查项数, 失败检查项数, 违规消息列表)`。
    """
    return audit_runner._audit_game_adapter_ast(package_dir, check_runner_docstring=False)


def test_audit_accepts_compliant_minimal_package(audit_runner: Any, tmp_path: Path) -> None:
    """验证合规最小包在静态审计下零违规（说明反例检出不是靠无条件报错）。

    参数：
        audit_runner: 审计运行器模块。
        tmp_path: 临时目录。
    """
    package_dir = write_virtual_package(tmp_path, {"__init__.py": COMPLIANT_INIT_SOURCE})
    passed, failed, violations = run_audit(audit_runner, package_dir)
    assert violations == []
    assert failed == 0
    assert passed == len(audit_runner.AUDIT_CHECKS)


AUDIT_COUNTEREXAMPLES: tuple[tuple[str, dict[str, str], str], ...] = (
    (
        "直接导入禁导模块",
        {"__init__.py": '"""包入口。"""\n\nimport langgraph\n'},
        "禁止导入",
    ),
    (
        "相对导入兄弟编排子包",
        {
            "__init__.py": '"""包入口。"""\n',
            "config.py": '"""配置模块。"""\n\nfrom ..foundation import paths\n',
        },
        "禁止导入",
    ),
    (
        "别名导入禁导模块",
        {"__init__.py": '"""包入口。"""\n\nimport textual as ui\n'},
        "禁止导入",
    ),
    (
        "动态导入 __import__",
        {"__init__.py": '"""包入口。"""\n\nmod = __import__("os")\n'},
        "动态导入",
    ),
    (
        "动态导入别名 load = __import__",
        {"__init__.py": '"""包入口。"""\n\nload = __import__\nmod = load("os")\n'},
        "动态导入",
    ),
    (
        "动态导入 importlib",
        {"__init__.py": '"""包入口。"""\n\nimport importlib\n\nmod = importlib.import_module("os")\n'},
        "动态导入",
    ),
    (
        "调用 print()",
        {"__init__.py": '"""包入口。"""\n\nprint("hello")\n'},
        "print",
    ),
    (
        "别名 emit = print",
        {"__init__.py": '"""包入口。"""\n\nemit = print\nemit("hello")\n'},
        "print",
    ),
    (
        "访问 sys.stdout",
        {"__init__.py": '"""包入口。"""\n\nimport sys\n\nsys.stdout.write("hello")\n'},
        "sys.stdout",
    ),
    (
        "禁令字面量（直接常量）",
        {"__init__.py": f'"""包入口。"""\n\nMODE = "{FORBIDDEN_TOKEN_HYPHEN}"\n'},
        "禁令字面量",
    ),
    (
        "禁令字面量（常量拼接）",
        {"__init__.py": f'"""包入口。"""\n\nMODE = "{FORBIDDEN_TOKEN_UNDERSCORE[:7]}" + "{FORBIDDEN_TOKEN_UNDERSCORE[7:]}"\n'},
        "禁令字面量",
    ),
    (
        "禁令字面量（f-string）",
        {
            "__init__.py": (
                '"""包入口。"""\n\n'
                'MODE = f"{\'oracle\'}-{\'snapshot\'}"\n'
            )
        },
        "禁令字面量",
    ),
    (
        "Layer 0 导入 PIL",
        {
            "__init__.py": '"""包入口。"""\n',
            "config.py": '"""配置模块。"""\n\nimport PIL\n',
        },
        "图像处理依赖",
    ),
    (
        "包内循环导入",
        {
            "__init__.py": '"""包入口。"""\n',
            "config.py": '"""配置模块。"""\n\nfrom . import protocol\n',
            "protocol.py": '"""协议模块。"""\n\nfrom . import config\n',
        },
        "环路",
    ),
    (
        "未登记的新模块",
        {
            "__init__.py": '"""包入口。"""\n',
            "extra_helpers.py": '"""未登记模块。"""\n',
        },
        "未在 LAYER_0/1/2",
    ),
    (
        "缺失模块级中文 docstring",
        {"__init__.py": '"""Package entry."""\n\nVALUE = 1\n'},
        "缺少模块级中文 docstring",
    ),
    (
        "缺失公开类中文 docstring",
        {"__init__.py": '"""包入口。"""\n\n\nclass Adapter:\n    """Adapter docs."""\n\n    value = 1\n'},
        "缺少中文 docstring",
    ),
    (
        "缺失公开方法中文 docstring",
        {
            "__init__.py": (
                '"""包入口。"""\n\n\nclass Adapter:\n'
                '    """适配器。"""\n\n    def run(self) -> None:\n        return None\n'
            )
        },
        "缺少中文 docstring",
    ),
    (
        "缺失 async 函数中文 docstring",
        {"__init__.py": '"""包入口。"""\n\n\nasync def run_async() -> None:\n    return None\n'},
        "缺少中文 docstring",
    ),
    (
        "缺失 __init__ 中文 docstring",
        {
            "__init__.py": (
                '"""包入口。"""\n\n\nclass Adapter:\n'
                '    """适配器。"""\n\n    def __init__(self) -> None:\n        self.value = 1\n'
            )
        },
        "缺少中文 docstring",
    ),
)
"""静态审计反例全集：每项均为"给定虚拟包必然检出违规且命中指定关键词"。"""


@pytest.mark.parametrize(
    ("case_name", "files", "expected_keyword"),
    AUDIT_COUNTEREXAMPLES,
    ids=[name for name, _, _ in AUDIT_COUNTEREXAMPLES],
)
def test_audit_detects_counterexample(
    audit_runner: Any,
    tmp_path: Path,
    case_name: str,
    files: dict[str, str],
    expected_keyword: str,
) -> None:
    """验证审计器对每一类反例确定性检出违规且命中预期检查项。

    参数：
        audit_runner: 审计运行器模块。
        tmp_path: 临时目录。
        case_name: 反例中文名称（用于失败定位）。
        files: 虚拟包源码文件集合。
        expected_keyword: 期望出现在违规消息中的关键词。
    """
    package_dir = write_virtual_package(tmp_path, files)
    _passed, failed, violations = run_audit(audit_runner, package_dir)
    assert failed > 0, f"反例 {case_name} 未被审计器检出"
    assert violations, f"反例 {case_name} 应产出至少一条违规消息"
    joined = "\n".join(violations)
    assert expected_keyword in joined, f"反例 {case_name} 的违规消息未命中关键词 {expected_keyword}: {joined}"


def test_audit_detects_layer0_reverse_dependency(
    audit_runner: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 Layer 0 逆向依赖上层模块时被 `layer0_purity` 检查项检出。

    做什么：
        临时把运行器的 `LAYER_1_MODULES` 登记表替换为含 `agent_layer.py` 的集合
        （该表在 S1 阶段为空集，逆向依赖在纯静态形态下不可构造），再让 `config.py`
        导入该模块，从而驱动真实的 `layer0_purity` 判定分支。

    为什么这么做（`S1-AC-01.3`）：
        只改运行期登记表、不改任何文件，既能在 S1 阶段验证"层间单向依赖"判据仍然有效，
        又不会给仓库引入 Layer 1 模块。

    参数：
        audit_runner: 审计运行器模块。
        tmp_path: 临时目录。
        monkeypatch: pytest 提供的属性临时替换夹具（用例结束自动还原）。
    """
    monkeypatch.setattr(audit_runner, "LAYER_1_MODULES", frozenset({"agent_layer.py"}))
    package_dir = write_virtual_package(
        tmp_path,
        {
            "__init__.py": '"""包入口。"""\n',
            "config.py": '"""配置模块。"""\n\nfrom . import agent_layer\n',
            "agent_layer.py": '"""Layer 1 占位模块。"""\n',
        },
    )
    _passed, failed, violations = run_audit(audit_runner, package_dir)
    assert failed > 0
    assert "禁止依赖上层模块" in "\n".join(violations)


def test_audit_reports_missing_package_directory(audit_runner: Any, tmp_path: Path) -> None:
    """验证审计器对不存在的包目录返回全项失败而不是静默通过。

    参数：
        audit_runner: 审计运行器模块。
        tmp_path: 临时目录。
    """
    passed, failed, violations = run_audit(audit_runner, tmp_path / "absent")
    assert passed == 0
    assert failed == len(audit_runner.AUDIT_CHECKS)
    assert violations and "缺少 game_adapter 子包目录" in violations[0]


def test_unsynced_without_diplo_interrupt_validates_against_real_dto() -> None:
    """验证无外交中断的合法未推进样本按 `OK` 无损解包，满足 `S4A-D2` 补证需要。

    该样本显式区分 `synced=False` 与外交弹窗中断，并经真实 DTO 序列化后送入 Layer 0，
    以确认合法的未推进业务结果不会被误归为业务错误或基础设施故障。
    """
    sample = NextTurnSyncResultDTO(
        synced=False,
        interrupted_by_diplo_prompt=False,
        pending_diplo_prompt=None,
        runtime_mode="MOCK",
    )
    payload = sample.model_dump(mode="json")

    outcome = unpack_mcp_tool_result(
        "wait_for_next_turn",
        make_call_result(payload=payload),
        expected_model=NextTurnSyncResultDTO,
    )

    assert outcome.kind is McpOutcomeKind.OK
    assert outcome.raw_payload == payload
    assert outcome.tool_error is None
    assert isinstance(outcome.model, NextTurnSyncResultDTO)
    assert outcome.model.synced is False
    assert outcome.model.interrupted_by_diplo_prompt is False
    assert outcome.model.pending_diplo_prompt is None
    assert outcome.model.runtime_mode == "MOCK"



@pytest.mark.parametrize(
    "args",
    [
        pytest.param(None, id="none"),
        pytest.param(1, id="integer"),
        pytest.param({}, id="empty-mapping"),
        pytest.param({"secret-token-sentinel": "value"}, id="mapping-with-secret"),
        pytest.param(bytearray(b"secret-token-sentinel"), id="bytearray"),
    ],
)
def test_stdio_rejects_invalid_args_container_without_leaking_values(args: Any) -> None:
    """验证无效参数容器在迭代前统一报错，并且异常出口不回显输入凭据。"""
    with pytest.raises(OrchestratorConfigError) as exc:
        make_stdio_config(args=args)

    assert exc.value.details["field"] == "args"
    secrets = ("secret-token-sentinel",)
    assert_no_plaintext(str(exc.value), secrets)
    assert_no_plaintext(repr(exc.value.details), secrets)


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["-m", "civ5_agent_console.mcp_server"], id="list"),
        pytest.param(("-m", "civ5_agent_console.mcp_server"), id="tuple"),
    ],
)
def test_stdio_freezes_string_sequences_as_args_tuple(args: list[str] | tuple[str, ...]) -> None:
    """验证合法字符串序列保持参数顺序，并统一冻结为元组。"""
    config = make_stdio_config(args=args)

    assert isinstance(config.args, tuple)
    assert config.args == tuple(args)
