"""验证 E7 三端口工厂契约、共享状态、配置前拒绝与惰性生命周期。"""

from __future__ import annotations

import asyncio
import inspect
import math
import pytest

from civ5_agent_console.orchestrator.game_adapter import layer2_adapter, layer2_state
from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_adapter import (
    GameAdapterBundle,
    create_game_adapter,
)
from civ5_agent_console.orchestrator.game_adapter.layer2_state import AdapterState
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionManager
from civ5_agent_console.orchestrator.game_adapter.perception import PerceptionServiceConfig
from civ5_agent_console.schemas.llm import ToolCallDTO
from civ5_agent_console.orchestrator.ports import (
    AgentReadOnlyToolsPort,
    DeterministicGamePort,
    OrchestratorConfigError,
    ShortCodeResolverPort,
)


class _OfflineAssetStore:
    """提供协议所需方法，测试工厂校验时不创建磁盘或网络资源。"""

    async def put_png(self, *args, **kwargs):
        """满足异步 PNG 写入端口，工厂测试不会调用此方法。"""
        raise AssertionError("工厂不应写入资产")

    def resolve_local_path(self, image_ref_id):
        """满足同步路径解析端口，工厂测试不会访问本地文件。"""
        raise AssertionError("工厂不应访问资产路径")

    async def get_asset_meta(self, image_ref_id):
        """满足异步元数据读取端口，工厂测试不会读取资产。"""
        raise AssertionError("工厂不应读取资产")

    async def list_turn_assets(self, game_id, turn_number):
        """满足异步回合资产列表端口，工厂测试不会读取资产。"""
        raise AssertionError("工厂不应列举资产")


class _SyncAssetStore(_OfflineAssetStore):
    """模拟异步资产方法被同步函数冒充的错误实现。"""

    def put_png(self, *args, **kwargs):
        """模拟不合法的同步 PNG 方法。"""
        return None


def _config() -> GameAdapterTransportConfig:
    """构造合法但不会实际启动的 stdio 配置，供工厂离线测试复用。"""
    return GameAdapterTransportConfig(stdio=StdioTransportConfig(command="unused-civ5-mcp"))


def _signature_shape(method):
    """提取反射比较所需的参数名、种类、默认值和类型注解。"""
    return tuple(
        (parameter.name, parameter.kind, parameter.default, parameter.annotation)
        for parameter in inspect.signature(method).parameters.values()
    ), inspect.signature(method).return_annotation


def test_layer2_e7_factory_reflection_matches_all_port_methods():
    """逐符号核对十个端口方法及两个快照扩展的签名和协程属性。"""
    bundle = create_game_adapter(config=_config(), asset_store=_OfflineAssetStore())
    game = bundle.game_port
    readonly = bundle.readonly_tools_port
    shortcode = bundle.shortcode_port
    method_pairs = (
        (type(game).sync_turn_context, DeterministicGamePort.sync_turn_context, True),
        (type(game).get_tactical_candidates, DeterministicGamePort.get_tactical_candidates, True),
        (type(game).execute_command, DeterministicGamePort.execute_command, True),
        (type(game).scan_turn_blockers, DeterministicGamePort.scan_turn_blockers, True),
        (type(game).end_turn_and_wait_sync, DeterministicGamePort.end_turn_and_wait_sync, True),
        (type(game).aclose, DeterministicGamePort.aclose, True),
        (type(readonly).list_tool_specs, AgentReadOnlyToolsPort.list_tool_specs, False),
        (type(readonly).invoke_tool, AgentReadOnlyToolsPort.invoke_tool, True),
        (type(shortcode).resolve_entity, ShortCodeResolverPort.resolve_entity, False),
        (type(shortcode).format_index_markdown, ShortCodeResolverPort.format_index_markdown, False),
    )
    for implementation, contract, is_async in method_pairs:
        assert _signature_shape(implementation) == _signature_shape(contract)
        assert inspect.iscoroutinefunction(implementation) is is_async
    save_signature = inspect.signature(type(game).save_turn_snapshot)
    assert tuple(save_signature.parameters) == ("self", "tag")
    assert save_signature.parameters["self"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert save_signature.parameters["tag"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert save_signature.parameters["tag"].default is inspect.Parameter.empty
    assert save_signature.parameters["tag"].annotation == "str"
    assert save_signature.return_annotation == "str"
    assert inspect.iscoroutinefunction(type(game).save_turn_snapshot)
    load_signature = inspect.signature(type(game).load_turn_snapshot)
    assert tuple(load_signature.parameters) == ("self", "snapshot_path")
    assert load_signature.parameters["self"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert load_signature.parameters["snapshot_path"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert load_signature.parameters["snapshot_path"].default is inspect.Parameter.empty
    assert load_signature.parameters["snapshot_path"].annotation == "str"
    assert load_signature.return_annotation == "LoadSnapshotResultDTO"
    assert inspect.iscoroutinefunction(type(game).load_turn_snapshot)
    assert isinstance(game, DeterministicGamePort)
    assert isinstance(readonly, AgentReadOnlyToolsPort)
    assert isinstance(shortcode, ShortCodeResolverPort)
    assert isinstance(bundle, GameAdapterBundle)


def test_layer2_e7_factory_shares_state_and_single_write_kernel():
    """验证 A、B 与短码端口共享唯一状态和内核依赖。"""
    store = _OfflineAssetStore()
    bundle = create_game_adapter(config=_config(), asset_store=store)
    game = bundle.game_port
    readonly = bundle.readonly_tools_port
    state = game._state

    assert isinstance(state, AdapterState)
    assert readonly._operations._state is state
    assert bundle.shortcode_port._state is state
    assert state.perception._session is state
    assert isinstance(state._session, McpSessionManager)
    assert state.resolver is state.perception.resolver
    assert state.perception._asset_store is store
    assert game._commands._kernel is game._tail_sync._kernel
    assert game._commands._kernel._state is state
    assert bundle.shortcode_port is not state.resolver


def test_layer2_e7_factory_lists_isolated_27_tool_catalogs():
    """验证两个角色均获得 27 项目录，修改返回规格不会污染后续查询。"""
    bundle = create_game_adapter(config=_config(), asset_store=_OfflineAssetStore())
    for role in ("TIER1_ADVISOR", "TIER2_CHIEF"):
        first = bundle.readonly_tools_port.list_tool_specs(role)
        second = bundle.readonly_tools_port.list_tool_specs(role)
        assert len(first) == len(second) == 27
        assert first == second
        assert len({spec.name for spec in first}) == 27
        assert {spec.name for spec in first} >= {"inspect_local_map", "evaluate_diplomatic_deal"}
        assert first is not second
        first[0].parameters_json_schema["properties"]["test_mutation"] = {"type": "string"}
        assert "test_mutation" not in second[0].parameters_json_schema.get("properties", {})


@pytest.mark.parametrize(
    ("config", "store", "perception"),
    (
        (None, _OfflineAssetStore(), None),
        ("wrong", _OfflineAssetStore(), None),
        (_config(), None, None),
        (_config(), object(), None),
        (_config(), _SyncAssetStore(), None),
        (_config(), _OfflineAssetStore(), object()),
    ),
)
def test_layer2_e7_factory_rejects_invalid_dependencies_before_state_creation(
    monkeypatch, config, store, perception,
):
    """非法依赖必须在构造 AdapterState 和 MCP 管理器之前统一拒绝。"""
    created = []

    def state_must_not_be_created(*args, **kwargs):
        """留下资源创建哨兵，确保校验失败发生在装配之前。"""
        created.append(True)
        raise AssertionError("非法依赖不应创建 AdapterState")

    monkeypatch.setattr(layer2_state, "McpSessionManager", state_must_not_be_created)
    with pytest.raises(OrchestratorConfigError):
        create_game_adapter(config=config, asset_store=store, perception_config=perception)
    assert created == []


def test_layer2_e7_factory_rejects_omitted_required_dependencies(monkeypatch):
    """验证省略必需关键字参数时与显式 None 一样在资源创建前失败。"""
    created = []
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda *_: created.append(True))
    with pytest.raises(OrchestratorConfigError):
        create_game_adapter()
    with pytest.raises(OrchestratorConfigError):
        create_game_adapter(config=_config())
    assert created == []


@pytest.mark.parametrize("method_name", ("put_png", "get_asset_meta", "list_turn_assets"))
def test_layer2_e7_factory_requires_each_asset_operation_to_be_async(monkeypatch, method_name):
    """逐一拒绝由同步函数冒充的三个异步资产方法。"""
    store = _OfflineAssetStore()
    setattr(store, method_name, lambda *args, **kwargs: None)
    created = []
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda *_: created.append(True))
    with pytest.raises(OrchestratorConfigError):
        create_game_adapter(config=_config(), asset_store=store)
    assert created == []


def test_layer2_e7_factory_rejects_unknown_transport_before_state(monkeypatch):
    """拒绝绕过数据类构造校验而篡改的未知传输模式。"""
    config = _config()
    object.__setattr__(config, "transport", "unknown")
    created = []
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda *_: created.append(True))
    with pytest.raises(OrchestratorConfigError):
        create_game_adapter(config=config, asset_store=_OfflineAssetStore())
    assert created == []


@pytest.mark.parametrize("bad_timeout", (0, -1, math.inf, -math.inf, math.nan))
def test_layer2_e7_factory_rejects_mutated_transport_timeout_before_state(monkeypatch, bad_timeout):
    """复验被篡改冻结配置中的非正或非有限超时在资源创建前失败。"""
    config = _config()
    object.__setattr__(config, "connect_timeout_sec", bad_timeout)
    created = []
    monkeypatch.setattr(layer2_state, "McpSessionManager", lambda *_: created.append(True))
    with pytest.raises(OrchestratorConfigError):
        create_game_adapter(config=config, asset_store=_OfflineAssetStore())
    assert created == []


@pytest.mark.parametrize(
    "bad_url",
    (
        pytest.param("", id="empty-url"),
        pytest.param("   ", id="blank-url"),
        pytest.param("file:///tmp/invalid", id="file-scheme"),
        pytest.param("ftp://example.test/mcp", id="ftp-scheme"),
        pytest.param("http://", id="missing-hostname"),
        pytest.param("http://example.test:99999/mcp", id="port-out-of-range"),
    ),
)
def test_layer2_e7_factory_rejects_invalid_url_before_state(monkeypatch, bad_url):
    """拒绝完整合法配置上仅被篡改出的非法 URL，且失败原因必须定位到 URL 校验。"""
    http = StreamableHttpTransportConfig(
        url="https://example.test/mcp",
        headers={"Accept": "application/json"},
    )
    config = GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=http,
    )
    object.__setattr__(http, "url", bad_url)
    created = []

    def state_must_not_be_created(*args, **kwargs):
        """留下 AdapterState 构造哨兵，确保非法 URL 在装配状态之前被拒绝。"""
        created.append(True)
        raise AssertionError("非法 URL 不应创建 AdapterState")

    monkeypatch.setattr(layer2_adapter, "AdapterState", state_must_not_be_created)
    with pytest.raises(OrchestratorConfigError) as exc_info:
        create_game_adapter(config=config, asset_store=_OfflineAssetStore())
    exc = exc_info.value
    assert created == []
    assert exc.code == "ORCHESTRATOR_CONFIG_INVALID"
    assert exc.details.get("field") == "url"
    assert "StreamableHttpTransportConfig.url" in exc.message
    # 异常链中不得混入缺 headers 导致的 AttributeError 或任何 headers 相关诊断。
    chain = []
    current = exc
    while current is not None:
        chain.append(current)
        current = current.__cause__ or current.__context__
    assert not any(isinstance(item, AttributeError) for item in chain)
    assert not any("headers" in str(item) for item in chain)
    assert exc.__cause__ is None or isinstance(exc.__cause__, ValueError)


@pytest.mark.parametrize(
    "good_url",
    (
        pytest.param("https://example.test/mcp", id="https-basic"),
        pytest.param("https://user:pass@example.test/mcp", id="https-userinfo"),
        pytest.param("http://127.0.0.1:65530/mcp", id="http-loopback-port"),
    ),
)
def test_layer2_e7_factory_accepts_valid_url_with_complete_config(good_url):
    """同构造方式下合法 URL 正例对照：完整合法配置经相同篡改方式仍可通过工厂校验。"""
    http = StreamableHttpTransportConfig(
        url="https://example.test/mcp",
        headers={"Accept": "application/json"},
    )
    config = GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=http,
    )
    object.__setattr__(http, "url", good_url)
    bundle = create_game_adapter(config=config, asset_store=_OfflineAssetStore())
    assert isinstance(bundle, GameAdapterBundle)


def test_layer2_e7_factory_construction_local_queries_and_close_are_lazy_and_idempotent():
    """验证装配、目录和索引查询不启动进程，重复关闭会使共享索引失效。"""
    bundle = create_game_adapter(config=_config(), asset_store=_OfflineAssetStore())
    session = bundle.game_port._state._session
    assert session.is_ready is False
    assert bundle.readonly_tools_port.list_tool_specs("TIER1_ADVISOR")
    assert bundle.readonly_tools_port.list_tool_specs("TIER2_CHIEF")
    assert bundle.shortcode_port.resolve_entity("U1") is None
    assert bundle.shortcode_port.format_index_markdown() == ""
    assert session.is_ready is False
    async def close_twice():
        """在同一事件循环内验证重复关闭及 B 端快速故障返回。"""
        await bundle.game_port.aclose()
        await bundle.game_port.aclose()
        result = await bundle.readonly_tools_port.invoke_tool(
            "TIER1_ADVISOR",
            ToolCallDTO(call_id="after-close", tool_name="get_bridge_status"),
            game_id="game",
            turn_number=1,
        )
        assert result.ok is False and result.is_infra_fault is True
        assert result.call_id == "after-close" and result.fault is not None

    asyncio.run(close_twice())
    assert session.is_closed is True
    assert bundle.shortcode_port.resolve_entity("U1") is None
    assert bundle.shortcode_port.format_index_markdown() == ""
