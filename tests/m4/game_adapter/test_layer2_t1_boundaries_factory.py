"""M4-Pkg1-S3 T1-2 边界回归：真实登记表对齐、AST 输出红线、公开工厂签名与配置反例矩阵。

做什么：
    1. 核对 `run_m4pkg1_tests.py` 的真实三层登记表、测试顺序表与磁盘文件精确一致，
       并核验违禁共享目录 `tests/m4/fakes/` 不存在（S3-AC-01）；
    2. 在仓外临时目录构造最小合法虚拟 `game_adapter` 包，分别注入三种输出红线反例，
       验证 `_audit_game_adapter_ast` 命中 `output_redline` 分桶并返回准确行号，
       同时核对合规对照组零违规（S3-AC-01）；
    3. 独立反射核对包入口 `create_game_adapter` 的名称、仅关键字参数、默认值、注解、
       返回注解与非协程属性，并复核三端口 `isinstance`、十方法及两快照扩展签名（S3-AC-02）；
    4. 覆盖缺失/显式 None 依赖、资产存储非法方法、被篡改的传输结构/超时/队列上限/感知配置，
       确认全部在 `AdapterState` 构造前以 `OrchestratorConfigError` 拒绝；
    5. 验证带 userinfo 口令的合法 `https` URL 可通过公开工厂装配，凭据明文进入
       `collect_secret_values()`，且配置摘要、异常、脱敏输出与 DEBUG 日志均零明文泄露
       （S3-AC-02 + S3-AC-04）；
    6. 在离线脚本会话与真实落盘资产存储下，经公开 `bundle.game_port.sync_turn_context()`
       完成一次真实同步，验证非默认 `PerceptionServiceConfig` 透传、注入 `asset_store.put_png`
       被实际调用、落盘元数据与返回引用一致，以及最后幂等 `aclose()`。

边界说明：
    本文件仅读取仓库既有源码与测试登记表，不修改任何生产文件；全部临时虚拟包与资产均写入
    仓外 `--basetemp` 下的 `tmp_path`，不启动真实 MCP 子进程、不发起网络连接。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
from pathlib import Path
import runpy
from types import SimpleNamespace
from typing import Any, get_type_hints

import pytest

from civ5_agent_console.orchestrator import game_adapter as game_adapter_pkg
from civ5_agent_console.orchestrator.game_adapter import layer2_adapter, layer2_state, mcp_session
from civ5_agent_console.orchestrator.game_adapter.config import (
    GameAdapterTransportConfig,
    StdioTransportConfig,
    StreamableHttpTransportConfig,
)
from civ5_agent_console.orchestrator.game_adapter.digest import DigestLimits
from civ5_agent_console.orchestrator.game_adapter.layer2_adapter import (
    AgentReadOnlyToolsAdapter,
    DeterministicGameAdapter,
    GameAdapterBundle,
    create_game_adapter,
)
from civ5_agent_console.orchestrator.game_adapter.mcp_session import McpSessionStateEnum
from civ5_agent_console.orchestrator.game_adapter.perception import (
    PerceptionService,
    PerceptionServiceConfig,
)
from civ5_agent_console.orchestrator.ports import (
    REDACTED_PLACEHOLDER,
    AgentReadOnlyToolsPort,
    DeterministicGamePort,
    MediaAssetStorePort,
    OrchestratorConfigError,
    ShortCodeResolverPort,
    redact_orchestrator_secrets,
)
from civ5_agent_console.schemas.bridge import LoadSnapshotResultDTO
from civ5_agent_console.schemas.orchestrator import TurnSyncContextDTO

from .test_layer1_perception_unit import DiskStore, ScriptSession

_REPO_ROOT = Path(__file__).resolve().parents[3]
_USERINFO_SECRET = "url-secret-pass-9981"
_USERINFO_URL = f"https://user:{_USERINFO_SECRET}@example.test/mcp"


# =============================================================================
# 一、 公共助手、离线桩与插件夹具
# =============================================================================


@pytest.fixture(scope="module")
def m4pkg1_runner() -> dict[str, Any]:
    """以只读方式加载仓内 `tests/run_m4pkg1_tests.py`，复用真实登记表与 AST 审计入口。"""
    runner_path = _REPO_ROOT / "tests" / "run_m4pkg1_tests.py"
    return runpy.run_path(str(runner_path))


@pytest.fixture
def adapter_state_guard(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """将 `layer2_adapter.AdapterState` 替换为计数哨兵，证明非法入参在状态装配前被拒绝。"""
    created: list[Any] = []

    def _forbidden_state_factory(*args: Any, **kwargs: Any) -> Any:
        """记录并拒绝任何非法配置触发的 `AdapterState` 构造尝试。"""
        created.append((args, kwargs))
        raise AssertionError("非法依赖或配置不应构造 AdapterState")

    monkeypatch.setattr(layer2_adapter, "AdapterState", _forbidden_state_factory)
    return created


class _OfflineAssetStore:
    """满足 `MediaAssetStorePort` 的离线资产存储桩，工厂校验阶段不会触发任何 I/O。"""

    async def put_png(self, *args: Any, **kwargs: Any) -> Any:
        """满足异步 PNG 写入端口，校验类用例绝不会实际调用。"""
        raise AssertionError("工厂校验阶段不应写入资产")

    def resolve_local_path(self, image_ref_id: str) -> Path:
        """满足同步路径解析端口，校验类用例绝不会访问本地文件。"""
        raise AssertionError("工厂校验阶段不应解析资产路径")

    async def get_asset_meta(self, image_ref_id: str) -> Any:
        """满足异步元数据读取端口，校验类用例绝不会读取资产。"""
        raise AssertionError("工厂校验阶段不应读取资产元数据")

    async def list_turn_assets(self, game_id: str, turn_number: int) -> Any:
        """满足异步回合资产列表端口，校验类用例绝不会列举资产。"""
        raise AssertionError("工厂校验阶段不应列举回合资产")


class _RecordingDiskStore(DiskStore):
    """在 `DiskStore` 真实落盘基础上旁录 `put_png` 入参，验证注入存储被实际调用。"""

    def __init__(self, root: Path) -> None:
        """复用临时目录独占落盘能力，并初始化调用记录列表。"""
        super().__init__(root)
        self.put_calls: list[tuple[Any, ...]] = []

    async def put_png(self, game_id, turn_number, png_bytes, viewport, short_codes):
        """记录每次 `put_png` 的完整入参后委托真实落盘实现返回不可变引用。"""
        self.put_calls.append((game_id, turn_number, png_bytes, viewport, list(short_codes)))
        return await super().put_png(game_id, turn_number, png_bytes, viewport, short_codes)


class _OfflineScriptSession(ScriptSession):
    """为离线脚本会话补齐真实会话状态机属性与幂等关闭计数，供工厂 SharedState 驱动。"""

    def __init__(self) -> None:
        """构造含最小非空回合的脚本响应，并设置初始会话状态与关闭计数。"""
        super().__init__()
        self.state = McpSessionStateEnum.IDLE
        self.close_calls = 0

    @property
    def is_ready(self) -> bool:
        """指示脚本会话是否处于可接收调用的就绪态。"""
        return self.state is McpSessionStateEnum.READY

    @property
    def is_closed(self) -> bool:
        """指示脚本会话是否已进入终态关闭。"""
        return self.state is McpSessionStateEnum.CLOSED

    async def aclose(self) -> None:
        """模拟真实会话关闭：累计关闭次数并切换到终态关闭。"""
        self.close_calls += 1
        self.state = McpSessionStateEnum.CLOSED


def _stdio_config() -> GameAdapterTransportConfig:
    """构造完整合法的 stdio 聚合配置，仅供离线惰性工厂校验使用。"""
    return GameAdapterTransportConfig(
        transport="stdio",
        stdio=StdioTransportConfig(command="unused-civ5-mcp"),
    )


def _http_config() -> GameAdapterTransportConfig:
    """构造完整合法的 streamable-http 聚合配置，仅供离线惰性工厂校验使用。"""
    return GameAdapterTransportConfig(
        transport="streamable-http",
        streamable_http=StreamableHttpTransportConfig(url="https://example.test/mcp"),
    )


def _close_bundle(bundle: GameAdapterBundle) -> None:
    """在独立事件循环中幂等关闭惰性工厂产物，避免遗留未回收状态任务。"""
    asyncio.run(bundle.game_port.aclose())


async def _async_asset_stub(*args: Any, **kwargs: Any) -> Any:
    """供资产存储反例使用的占位异步方法，校验阶段不应被调用。"""
    raise AssertionError("工厂校验阶段不应调用资产端口方法")


def _sync_asset_stub(*args: Any, **kwargs: Any) -> Any:
    """供资产存储反例使用的占位同步方法，用于模拟非异步错误实现。"""
    raise AssertionError("工厂校验阶段不应调用资产端口方法")


def _build_asset_store_case(method_name: str, defect: str) -> Any:
    """按缺陷类型构造资产存储反例：missing / sync / non-callable / async-resolve。"""
    attributes: dict[str, Any] = {
        "put_png": _async_asset_stub,
        "resolve_local_path": _sync_asset_stub,
        "get_asset_meta": _async_asset_stub,
        "list_turn_assets": _async_asset_stub,
    }
    if defect == "missing":
        attributes.pop(method_name)
    elif defect in {"sync", "async-resolve"}:
        attributes[method_name] = (
            _async_asset_stub if defect == "async-resolve" else _sync_asset_stub
        )
    elif defect == "non-callable":
        attributes[method_name] = "not-callable"
    else:
        raise AssertionError(f"未知资产存储缺陷类型: {defect}")
    return SimpleNamespace(**attributes)


_ASSET_STORE_REJECTION_CASES = (
    pytest.param("resolve_local_path", "async-resolve", id="resolve-local-path-async"),
    pytest.param("resolve_local_path", "non-callable", id="resolve-local-path-non-callable"),
    pytest.param("resolve_local_path", "missing", id="resolve-local-path-missing"),
    *(
        pytest.param(method_name, defect, id=f"{method_name.replace('_', '-')}-{defect}")
        for method_name in ("put_png", "get_asset_meta", "list_turn_assets")
        for defect in ("missing", "sync", "non-callable")
    ),
)
"""资产存储反例全集：覆盖同步路径解析与三个异步资产方法的缺失/非异步/不可调用缺陷。"""


def _tampered_transport_case(case_name: str) -> tuple[GameAdapterTransportConfig, str]:
    """先构造完整合法配置再篡改单一字段，返回（非法配置，预期 details.field 标签）。"""
    stdio = StdioTransportConfig(command="unused-civ5-mcp")
    http = StreamableHttpTransportConfig(url="https://example.test/mcp")
    if case_name == "empty-transport":
        config = GameAdapterTransportConfig(transport="stdio", stdio=stdio)
        object.__setattr__(config, "transport", "")
        return config, "transport"
    if case_name == "unknown-transport":
        config = GameAdapterTransportConfig(transport="stdio", stdio=stdio)
        object.__setattr__(config, "transport", "unknown-transport")
        return config, "transport"
    if case_name == "non-string-transport":
        config = GameAdapterTransportConfig(transport="stdio", stdio=stdio)
        object.__setattr__(config, "transport", 1)
        return config, "transport"
    if case_name == "stdio-none-subconfig":
        config = GameAdapterTransportConfig(
            transport="stdio", stdio=stdio, streamable_http=http,
        )
        object.__setattr__(config, "stdio", None)
        return config, "stdio"
    if case_name == "http-none-subconfig":
        config = GameAdapterTransportConfig(
            transport="streamable-http", stdio=stdio, streamable_http=http,
        )
        object.__setattr__(config, "streamable_http", None)
        return config, "streamable_http"
    if case_name == "both-subconfigs-none":
        config = GameAdapterTransportConfig(transport="stdio", stdio=stdio)
        object.__setattr__(config, "stdio", None)
        object.__setattr__(config, "streamable_http", None)
        return config, "stdio"
    if case_name == "stdio-slot-wrong-type":
        config = GameAdapterTransportConfig(transport="stdio", stdio=stdio)
        object.__setattr__(config, "stdio", http)
        return config, "stdio"
    if case_name == "http-slot-wrong-type":
        config = GameAdapterTransportConfig(transport="streamable-http", streamable_http=http)
        object.__setattr__(config, "streamable_http", stdio)
        return config, "streamable_http"
    raise AssertionError(f"未知传输结构反例: {case_name}")


_TRANSPORT_SHAPE_CASES = (
    pytest.param("empty-transport", id="empty-transport"),
    pytest.param("unknown-transport", id="unknown-transport"),
    pytest.param("non-string-transport", id="non-string-transport"),
    pytest.param("stdio-none-subconfig", id="stdio-none-subconfig"),
    pytest.param("http-none-subconfig", id="http-none-subconfig"),
    pytest.param("both-subconfigs-none", id="both-subconfigs-none"),
    pytest.param("stdio-slot-wrong-type", id="stdio-slot-wrong-type"),
    pytest.param("http-slot-wrong-type", id="http-slot-wrong-type"),
)
"""传输结构篡改反例全集：空/未知/非字符串传输与四种父子配置错配。"""

_TIMEOUT_FIELD_CASES = (
    pytest.param(
        "connect_timeout_sec",
        "GameAdapterTransportConfig.connect_timeout_sec",
        "stdio",
        id="connect-timeout-sec",
    ),
    pytest.param(
        "default_call_timeout_sec",
        "GameAdapterTransportConfig.default_call_timeout_sec",
        "stdio",
        id="default-call-timeout-sec",
    ),
    pytest.param(
        "close_timeout_sec",
        "GameAdapterTransportConfig.close_timeout_sec",
        "stdio",
        id="close-timeout-sec",
    ),
    pytest.param(
        "http_timeout_sec",
        "StreamableHttpTransportConfig.http_timeout_sec",
        "streamable-http",
        id="http-timeout-sec",
    ),
    pytest.param(
        "sse_read_timeout_sec",
        "StreamableHttpTransportConfig.sse_read_timeout_sec",
        "streamable-http",
        id="sse-read-timeout-sec",
    ),
)
"""五个超时字段的篡改定位：注明字段名、预期 details.field 标签与所在配置层。"""

_BAD_TIMEOUT_SAMPLES = (
    pytest.param(0, id="zero"),
    pytest.param(-1, id="negative"),
    pytest.param(math.nan, id="nan"),
    pytest.param(math.inf, id="inf"),
    pytest.param(-math.inf, id="neg-inf"),
    pytest.param(True, id="bool-true"),
)
"""超时字段非法样本：零、负数、NaN、正负无穷与布尔混入。"""


def _tampered_perception_case(case_name: str) -> Any:
    """先构造合法感知配置再篡改单个字段，或返回非法类型对象作为类型反例。"""
    if case_name == "wrong-type":
        return object()
    perception_config = PerceptionServiceConfig()
    if case_name == "page-size-zero":
        object.__setattr__(perception_config, "page_size", 0)
    elif case_name == "page-size-401":
        object.__setattr__(perception_config, "page_size", 401)
    elif case_name == "page-size-bool-true":
        object.__setattr__(perception_config, "page_size", True)
    elif case_name == "overview-viewport-none":
        object.__setattr__(perception_config, "overview_viewport", None)
    elif case_name == "overview-viewport-object":
        object.__setattr__(perception_config, "overview_viewport", object())
    elif case_name == "digest-limits-wrong-type":
        object.__setattr__(perception_config, "digest_limits", object())
    elif case_name == "digest-limits-negative-tampered":
        digest_limits = DigestLimits()
        object.__setattr__(digest_limits, "max_cities", -1)
        object.__setattr__(perception_config, "digest_limits", digest_limits)
    else:
        raise AssertionError(f"未知感知配置反例: {case_name}")
    return perception_config


_PERCEPTION_TAMPER_CASES = (
    pytest.param("wrong-type", "感知配置类型不合法", id="perception-wrong-type"),
    pytest.param("page-size-zero", "page_size", id="page-size-zero"),
    pytest.param("page-size-401", "page_size", id="page-size-401"),
    pytest.param("page-size-bool-true", "page_size", id="page-size-bool-true"),
    pytest.param("overview-viewport-none", "视口", id="overview-viewport-none"),
    pytest.param("overview-viewport-object", "视口", id="overview-viewport-object"),
    pytest.param(
        "digest-limits-wrong-type", "digest_limits", id="digest-limits-wrong-type",
    ),
    pytest.param(
        "digest-limits-negative-tampered", "max_cities", id="digest-limits-negative-tampered",
    ),
)
"""感知配置反例全集：类型错误、分页越界、视口缺失/错型与摘要预算篡改。"""


# =============================================================================
# 二、 真实仓库登记表精确对齐（S3-AC-01）
# =============================================================================


def test_layer2_t1_boundaries_registry_layer_sets_are_pairwise_disjoint(
    m4pkg1_runner: dict[str, Any],
) -> None:
    """断言三层登记表两两无交集且均不包含包入口 `__init__.py`。"""
    layer_0 = m4pkg1_runner["LAYER_0_MODULES"]
    layer_1 = m4pkg1_runner["LAYER_1_MODULES"]
    layer_2 = m4pkg1_runner["LAYER_2_MODULES"]
    assert layer_0.isdisjoint(layer_1), f"Layer 0/1 交集异常: {sorted(layer_0 & layer_1)}"
    assert layer_0.isdisjoint(layer_2), f"Layer 0/2 交集异常: {sorted(layer_0 & layer_2)}"
    assert layer_1.isdisjoint(layer_2), f"Layer 1/2 交集异常: {sorted(layer_1 & layer_2)}"
    for layer_name, modules in (
        ("LAYER_0_MODULES", layer_0),
        ("LAYER_1_MODULES", layer_1),
        ("LAYER_2_MODULES", layer_2),
    ):
        assert "__init__.py" not in modules, f"{layer_name} 不应包含包入口 __init__.py"


def test_layer2_t1_boundaries_registry_modules_match_disk_exactly(
    m4pkg1_runner: dict[str, Any],
) -> None:
    """断言三层并集加包入口与磁盘 `game_adapter/*.py` 文件集合精确相等。"""
    adapter_dir = (
        _REPO_ROOT / "src" / "civ5_agent_console" / "orchestrator" / "game_adapter"
    )
    assert adapter_dir.is_dir(), f"缺少源码目录: {adapter_dir}"
    disk_modules = {
        path.name for path in adapter_dir.iterdir() if path.is_file() and path.suffix == ".py"
    }
    registered = (
        set(m4pkg1_runner["LAYER_0_MODULES"])
        | set(m4pkg1_runner["LAYER_1_MODULES"])
        | set(m4pkg1_runner["LAYER_2_MODULES"])
        | {"__init__.py"}
    )
    assert registered == disk_modules, (
        f"登记表与磁盘模块不一致，仅登记: {sorted(registered - disk_modules)}；"
        f"仅磁盘: {sorted(disk_modules - registered)}"
    )


def test_layer2_t1_boundaries_registry_test_order_matches_disk_exactly(
    m4pkg1_runner: dict[str, Any],
) -> None:
    """断言测试顺序表无重复且与磁盘 `tests/m4/game_adapter/test_*.py` 精确相等。"""
    ordered_names = tuple(m4pkg1_runner["ORDERED_GAME_ADAPTER_TEST_NAMES"])
    assert len(ordered_names) == len(set(ordered_names)), "ORDERED_GAME_ADAPTER_TEST_NAMES 存在重复项"
    tests_dir = _REPO_ROOT / "tests" / "m4" / "game_adapter"
    assert tests_dir.is_dir(), f"缺少测试目录: {tests_dir}"
    disk_test_names = {
        path.name for path in tests_dir.glob("test_*.py") if path.is_file()
    }
    assert set(ordered_names) == disk_test_names, (
        f"测试登记表与磁盘不一致，仅登记: {sorted(set(ordered_names) - disk_test_names)}；"
        f"仅磁盘: {sorted(disk_test_names - set(ordered_names))}"
    )
    assert "test_layer2_t1_boundaries_factory.py" in ordered_names


def test_layer2_t1_boundaries_registry_no_shared_fakes_directory() -> None:
    """断言违禁共享替身目录 `tests/m4/fakes` 不存在于仓库中。"""
    assert (_REPO_ROOT / "tests" / "m4").is_dir()
    assert not (_REPO_ROOT / "tests" / "m4" / "fakes").exists()


# =============================================================================
# 三、 静态输出红线反例补齐（S3-AC-01）
# =============================================================================

_COMPLIANT_INIT_SOURCE = (
    '"""虚拟包入口（合规对照）。"""\n'
    "\n"
    "from __future__ import annotations\n"
    "\n"
    'MODULE_LABEL = "compliant"\n'
)
_COMPLIANT_CONFIG_SOURCE = (
    '"""虚拟配置模块（合规对照）。"""\n'
    "\n"
    "from __future__ import annotations\n"
    "\n"
    'LABEL = "compatible"\n'
)

_OUTPUT_REDLINE_COUNTEREXAMPLES = (
    pytest.param(
        "直接访问 sys.__stdout__",
        '"""输出红线反例：直接访问 sys.__stdout__。"""\n'
        "\n"
        "import sys\n"
        "\n"
        'sys.__stdout__.write("x")\n',
        ((5, "sys.__stdout__"),),
        id="sys-dunder-stdout-write",
    ),
    pytest.param(
        "from sys import stdout 后调用 write",
        '"""输出红线反例：from sys import stdout 后调用 write。"""\n'
        "\n"
        "from sys import stdout\n"
        "\n"
        'stdout.write("x")\n',
        ((3, "sys.stdout"), (5, "sys.stdout")),
        id="from-sys-import-stdout",
    ),
    pytest.param(
        "from builtins import print 后调用",
        '"""输出红线反例：from builtins import print 后调用。"""\n'
        "\n"
        "from builtins import print\n"
        "\n"
        'print("x")\n',
        ((3, "builtins.print"), (5, "builtins.print")),
        id="from-builtins-import-print",
    ),
)
"""三类输出红线反例样本：每项给出源码、预期违规行号与关键词。"""


def _write_virtual_package(tmp_path: Path, files: dict[str, str]) -> Path:
    """在 pytest 仓外临时目录写出虚拟 `game_adapter` 包源码文件集合并返回包目录。"""
    package_dir = tmp_path / "game_adapter"
    package_dir.mkdir(parents=True, exist_ok=True)
    for relative_name, source in files.items():
        target = package_dir / relative_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    return package_dir


def _violation_line_number(violation: str) -> int:
    """从审计违规消息前缀 `game_adapter/config.py:<行号>` 中解析准确行号。"""
    prefix = "game_adapter/config.py:"
    assert violation.startswith(prefix), f"违规消息缺少预期文件前缀: {violation}"
    return int(violation[len(prefix):].split(" ", 1)[0])


def test_layer2_t1_boundaries_audit_accepts_compliant_control_package(
    m4pkg1_runner: dict[str, Any], tmp_path: Path,
) -> None:
    """合规最小虚拟包应通过全部静态检查项，证明细红线反例检出并非无条件报错。"""
    package_dir = _write_virtual_package(
        tmp_path,
        {"__init__.py": _COMPLIANT_INIT_SOURCE, "config.py": _COMPLIANT_CONFIG_SOURCE},
    )
    passed, failed, violations = m4pkg1_runner["_audit_game_adapter_ast"](
        package_dir, check_runner_docstring=False,
    )
    assert violations == []
    assert failed == 0
    assert passed == len(m4pkg1_runner["AUDIT_CHECKS"])


@pytest.mark.parametrize(
    ("case_name", "source", "expected_hits"),
    _OUTPUT_REDLINE_COUNTEREXAMPLES,
)
def test_layer2_t1_boundaries_audit_detects_output_redline_counterexamples(
    m4pkg1_runner: dict[str, Any],
    tmp_path: Path,
    case_name: str,
    source: str,
    expected_hits: tuple[tuple[int, str], ...],
) -> None:
    """逐项断言输出红线反例恰好命中 `output_redline` 分桶且行号与关键词准确。"""
    package_dir = _write_virtual_package(
        tmp_path,
        {"__init__.py": _COMPLIANT_INIT_SOURCE, "config.py": source},
    )
    passed, failed, violations = m4pkg1_runner["_audit_game_adapter_ast"](
        package_dir, check_runner_docstring=False,
    )
    assert failed == 1, f"反例 {case_name} 应恰好失败一个检查分桶: {violations}"
    assert passed == len(m4pkg1_runner["AUDIT_CHECKS"]) - 1
    assert len(violations) == len(expected_hits), f"反例 {case_name} 违规数量异常: {violations}"
    assert sorted(_violation_line_number(item) for item in violations) == sorted(
        line_number for line_number, _ in expected_hits
    ), f"反例 {case_name} 违规行号异常: {violations}"
    for line_number, keyword in expected_hits:
        matching = [
            violation
            for violation in violations
            if _violation_line_number(violation) == line_number and keyword in violation
        ]
        assert matching, (
            f"反例 {case_name} 第 {line_number} 行未命中关键词 {keyword}: {violations}"
        )


# =============================================================================
# 四、 工厂自身签名与三端口反射（S3-AC-02）
# =============================================================================


def test_layer2_t1_boundaries_factory_package_entry_signature() -> None:
    """独立核对包入口工厂的名称、仅关键字参数顺序、默认值、注解、返回注解与同步属性。"""
    entry = getattr(game_adapter_pkg, "create_game_adapter")
    assert entry is create_game_adapter
    assert entry is layer2_adapter.create_game_adapter
    assert entry.__name__ == "create_game_adapter"
    assert inspect.iscoroutinefunction(entry) is False
    signature = inspect.signature(entry)
    assert tuple(signature.parameters) == ("config", "asset_store", "perception_config")
    expected_annotations = {
        "config": "GameAdapterTransportConfig | None",
        "asset_store": "MediaAssetStorePort | None",
        "perception_config": "PerceptionServiceConfig | None",
    }
    for parameter_name, expected_annotation in expected_annotations.items():
        parameter = signature.parameters[parameter_name]
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, parameter_name
        assert parameter.default is None, parameter_name
        assert parameter.annotation == expected_annotation, parameter_name
    assert signature.return_annotation == "GameAdapterBundle"
    assert get_type_hints(entry) == {
        "config": GameAdapterTransportConfig | None,
        "asset_store": MediaAssetStorePort | None,
        "perception_config": PerceptionServiceConfig | None,
        "return": GameAdapterBundle,
    }


def test_layer2_t1_boundaries_factory_bundle_reflects_three_ports_and_extensions() -> None:
    """复核包入口产出三端口的 isinstance、十方法签名与同步/异步属性及两快照扩展。"""
    bundle = create_game_adapter(config=_stdio_config(), asset_store=_OfflineAssetStore())
    try:
        assert isinstance(bundle, GameAdapterBundle)
        game = bundle.game_port
        readonly = bundle.readonly_tools_port
        shortcode = bundle.shortcode_port
        assert isinstance(game, DeterministicGamePort)
        assert isinstance(game, DeterministicGameAdapter)
        assert isinstance(readonly, AgentReadOnlyToolsPort)
        assert isinstance(readonly, AgentReadOnlyToolsAdapter)
        assert isinstance(shortcode, ShortCodeResolverPort)
        sync_names: set[str] = set()
        async_names: set[str] = set()
        for instance, port in (
            (game, DeterministicGamePort),
            (readonly, AgentReadOnlyToolsPort),
            (shortcode, ShortCodeResolverPort),
        ):
            for name, contract in inspect.getmembers(port, inspect.isfunction):
                if name.startswith("_"):
                    continue
                implementation = getattr(type(instance), name)
                assert inspect.signature(implementation) == inspect.signature(contract), name
                assert (
                    inspect.iscoroutinefunction(implementation)
                    is inspect.iscoroutinefunction(contract)
                ), name
                (async_names if inspect.iscoroutinefunction(implementation) else sync_names).add(name)
        assert sync_names == {"resolve_entity", "format_index_markdown", "list_tool_specs"}
        assert async_names == {
            "sync_turn_context",
            "get_tactical_candidates",
            "execute_command",
            "scan_turn_blockers",
            "end_turn_and_wait_sync",
            "aclose",
            "invoke_tool",
        }
        assert len(sync_names) == 3 and len(async_names) == 7
        for method, argument_name, return_annotation in (
            (type(game).save_turn_snapshot, "tag", "str"),
            (type(game).load_turn_snapshot, "snapshot_path", "LoadSnapshotResultDTO"),
        ):
            method_signature = inspect.signature(method)
            assert tuple(method_signature.parameters) == ("self", argument_name)
            for parameter in method_signature.parameters.values():
                assert parameter.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
            assert method_signature.parameters["self"].default is inspect.Parameter.empty
            assert method_signature.parameters[argument_name].default is inspect.Parameter.empty
            assert method_signature.parameters[argument_name].annotation == "str"
            assert method_signature.return_annotation == return_annotation
            assert inspect.iscoroutinefunction(method) is True
        assert get_type_hints(type(game).save_turn_snapshot) == {
            "tag": str, "return": str,
        }
        assert get_type_hints(type(game).load_turn_snapshot) == {
            "snapshot_path": str, "return": LoadSnapshotResultDTO,
        }
    finally:
        _close_bundle(bundle)


# =============================================================================
# 五、 完整配置反例矩阵（AdapterState 构造前全部拒绝）
# =============================================================================


def test_layer2_t1_boundaries_factory_rejects_missing_or_none_dependencies_before_state(
    adapter_state_guard: list[Any],
) -> None:
    """省略必需依赖、显式 None 与类型错误均须在 AdapterState 构造前拒绝。"""
    store = _OfflineAssetStore()
    config = _stdio_config()
    cases = (
        ("omit-all", lambda: create_game_adapter()),
        ("omit-config", lambda: create_game_adapter(asset_store=store)),
        ("omit-asset-store", lambda: create_game_adapter(config=config)),
        (
            "explicit-none-config",
            lambda: create_game_adapter(config=None, asset_store=store),
        ),
        (
            "explicit-none-store",
            lambda: create_game_adapter(config=config, asset_store=None),
        ),
        (
            "explicit-none-both",
            lambda: create_game_adapter(config=None, asset_store=None),
        ),
        (
            "explicit-none-all",
            lambda: create_game_adapter(
                config=None, asset_store=None, perception_config=None,
            ),
        ),
        (
            "wrong-config-type",
            lambda: create_game_adapter(config="wrong-config", asset_store=store),
        ),
        (
            "wrong-store-type",
            lambda: create_game_adapter(config=config, asset_store=object()),
        ),
    )
    for case_name, invoke in cases:
        with pytest.raises(OrchestratorConfigError) as exc_info:
            invoke()
        assert exc_info.value.code == "ORCHESTRATOR_CONFIG_INVALID", case_name
        assert exc_info.value.message.strip(), case_name
    assert adapter_state_guard == []


@pytest.mark.parametrize(("method_name", "defect"), _ASSET_STORE_REJECTION_CASES)
def test_layer2_t1_boundaries_factory_rejects_invalid_asset_store_before_state(
    adapter_state_guard: list[Any], method_name: str, defect: str,
) -> None:
    """资产存储缺失、非异步或不可调用方法均须在创建 AdapterState 前统一拒绝。"""
    store = _build_asset_store_case(method_name, defect)
    with pytest.raises(OrchestratorConfigError) as exc_info:
        create_game_adapter(config=_stdio_config(), asset_store=store)
    assert exc_info.value.code == "ORCHESTRATOR_CONFIG_INVALID"
    assert exc_info.value.message.strip()
    assert adapter_state_guard == []


@pytest.mark.parametrize("case_name", _TRANSPORT_SHAPE_CASES)
def test_layer2_t1_boundaries_factory_rejects_tampered_transport_shape_before_state(
    adapter_state_guard: list[Any], case_name: str,
) -> None:
    """被篡改的空/未知传输与互斥子配置错配须在创建 AdapterState 前拒绝。"""
    config, expected_field = _tampered_transport_case(case_name)
    with pytest.raises(OrchestratorConfigError) as exc_info:
        create_game_adapter(config=config, asset_store=_OfflineAssetStore())
    exc = exc_info.value
    assert exc.code == "ORCHESTRATOR_CONFIG_INVALID"
    assert exc.details.get("field") == expected_field
    assert adapter_state_guard == []


@pytest.mark.parametrize(
    ("field_name", "expected_field_label", "transport_kind"),
    _TIMEOUT_FIELD_CASES,
)
@pytest.mark.parametrize("bad_value", _BAD_TIMEOUT_SAMPLES)
def test_layer2_t1_boundaries_factory_rejects_tampered_timeouts_before_state(
    adapter_state_guard: list[Any],
    field_name: str,
    expected_field_label: str,
    transport_kind: str,
    bad_value: Any,
) -> None:
    """逐一篡改五个超时字段为 0/-1/NaN/±Inf/True，均须在状态装配前拒绝。"""
    config = _stdio_config() if transport_kind == "stdio" else _http_config()
    target = config if transport_kind == "stdio" else config.streamable_http
    object.__setattr__(target, field_name, bad_value)
    with pytest.raises(OrchestratorConfigError) as exc_info:
        create_game_adapter(config=config, asset_store=_OfflineAssetStore())
    exc = exc_info.value
    assert exc.code == "ORCHESTRATOR_CONFIG_INVALID"
    assert exc.details.get("field") == expected_field_label
    assert adapter_state_guard == []


@pytest.mark.parametrize(
    "bad_queue_limit",
    (
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
        pytest.param(True, id="bool-true"),
    ),
)
def test_layer2_t1_boundaries_factory_rejects_tampered_max_pending_before_state(
    adapter_state_guard: list[Any], bad_queue_limit: Any,
) -> None:
    """被篡改的 `max_pending_requests`（0/-1/True）须在创建 AdapterState 前拒绝。"""
    config = _stdio_config()
    object.__setattr__(config, "max_pending_requests", bad_queue_limit)
    with pytest.raises(OrchestratorConfigError) as exc_info:
        create_game_adapter(config=config, asset_store=_OfflineAssetStore())
    exc = exc_info.value
    assert exc.code == "ORCHESTRATOR_CONFIG_INVALID"
    assert exc.details.get("field") == "GameAdapterTransportConfig.max_pending_requests"
    assert adapter_state_guard == []


@pytest.mark.parametrize(
    ("case_name", "expected_keyword"),
    _PERCEPTION_TAMPER_CASES,
)
def test_layer2_t1_boundaries_factory_rejects_tampered_perception_before_state(
    adapter_state_guard: list[Any],
    case_name: str,
    expected_keyword: str,
) -> None:
    """被篡改或错型的感知配置须在创建 AdapterState 前以配置错误拒绝。"""
    perception_config = _tampered_perception_case(case_name)
    with pytest.raises(OrchestratorConfigError) as exc_info:
        create_game_adapter(
            config=_stdio_config(),
            asset_store=_OfflineAssetStore(),
            perception_config=perception_config,
        )
    exc = exc_info.value
    assert exc.code == "ORCHESTRATOR_CONFIG_INVALID"
    assert expected_keyword in exc.message
    assert adapter_state_guard == []


def test_layer2_t1_boundaries_factory_accepts_both_nonempty_subconfigs_following_config_rule() -> None:
    """按 `config.py` 规则：同时提供两个合法子配置不被拒绝，按 `transport` 选中对应子配置。"""
    for transport in ("stdio", "streamable-http"):
        stdio = StdioTransportConfig(command="unused-civ5-mcp")
        http = StreamableHttpTransportConfig(url="https://example.test/mcp")
        config = GameAdapterTransportConfig(
            transport=transport,
            stdio=stdio,
            streamable_http=http,
        )
        assert config.transport == transport
        assert config.stdio is stdio
        assert config.streamable_http is http
        bundle = create_game_adapter(config=config, asset_store=_OfflineAssetStore())
        try:
            assert isinstance(bundle, GameAdapterBundle)
        finally:
            _close_bundle(bundle)


# =============================================================================
# 六、 URL userinfo 正例脱敏（S3-AC-02 + S3-AC-04）
# =============================================================================


def _offline_streamable_http_client_factory(seen_urls: list[str]) -> Any:
    """构造离线 `create_mcp_http_client` 替身，仅经 `httpx2.MockTransport` 响应 MCP 握手且绝不发起外网连接。"""
    import httpx2

    def _handler(request: httpx2.Request) -> httpx2.Response:
        """仅内存处理握手请求并记录请求 URL，供测试核对真实 URL 携带 userinfo 口令。"""
        seen_urls.append(str(request.url))
        if request.method == "POST":
            payload = json.loads(request.content.decode("utf-8"))
            method = payload.get("method")
            if method == "initialize":
                return httpx2.Response(
                    200,
                    headers={
                        "content-type": "application/json",
                        "mcp-session-id": "offline-redaction-session",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": payload["id"],
                        "result": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {},
                            "serverInfo": {"name": "offline-redaction-mock", "version": "0.0.0"},
                        },
                    },
                )
            if method == "notifications/initialized":
                return httpx2.Response(202)
            if method == "tools/list":
                return httpx2.Response(
                    200,
                    headers={"content-type": "application/json"},
                    json={"jsonrpc": "2.0", "id": payload["id"], "result": {"tools": []}},
                )
            if method == "tools/call":
                params = payload.get("params") or {}
                if params.get("name") == "save_turn_snapshot":
                    return httpx2.Response(
                        200,
                        headers={"content-type": "application/json"},
                        json={
                            "jsonrpc": "2.0",
                            "id": payload["id"],
                            "result": {
                                "content": [{"type": "text", "text": json.dumps("userinfo-check.json")}],
                                "isError": False,
                            },
                        },
                    )
            return httpx2.Response(404)
        if request.method in {"GET", "DELETE"}:
            return httpx2.Response(405)
        return httpx2.Response(500)

    def _factory(headers: Any = None, timeout: Any = None, auth: Any = None) -> Any:
        """返回仅绑定离线 `MockTransport` 的真实 `httpx2.AsyncClient`，保留超时与请求头参数。"""
        kwargs: dict[str, Any] = {"transport": httpx2.MockTransport(_handler)}
        if headers is not None:
            kwargs["headers"] = headers
        if timeout is not None:
            kwargs["timeout"] = timeout
        if auth is not None:
            kwargs["auth"] = auth
        return httpx2.AsyncClient(**kwargs)

    return _factory


@pytest.mark.asyncio
async def test_layer2_t1_boundaries_factory_userinfo_url_positive_and_redacted(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """带 userinfo 口令的合法 https URL 应通过装配，且摘要/异常/脱敏输出/真实生产日志均零明文。"""
    caplog.set_level(logging.DEBUG, logger="civ5_agent_console.orchestrator.game_adapter")
    seen_request_urls: list[str] = []
    monkeypatch.setattr(
        mcp_session,
        "create_mcp_http_client",
        _offline_streamable_http_client_factory(seen_request_urls),
    )
    http = StreamableHttpTransportConfig(
        url=_USERINFO_URL,
        headers={"Accept": "application/json"},
    )
    config = GameAdapterTransportConfig(transport="streamable-http", streamable_http=http)
    assert _USERINFO_SECRET in http.collect_secret_values()
    assert _USERINFO_SECRET in config.collect_secret_values()

    bundle = create_game_adapter(config=config, asset_store=_OfflineAssetStore())
    try:
        assert isinstance(bundle, GameAdapterBundle)
        session = bundle.game_port._state._session
        assert _USERINFO_SECRET in session._secret_values
        for surface in (repr(http), str(http), repr(config), str(config)):
            assert _USERINFO_SECRET not in surface
        assert REDACTED_PLACEHOLDER in repr(http)
        assert REDACTED_PLACEHOLDER in repr(config)
        redacted_summary = redact_orchestrator_secrets(
            f"配置摘要: {config!r}", config.collect_secret_values(),
        )
        assert _USERINFO_SECRET not in redacted_summary

        # 驱动真实生产脱敏日志路径：真实 McpSessionManager + streamable_http 传输栈执行离线握手，
        # 输入 URL 携带 userinfo 口令，验证生产日志器发出的 DEBUG/INFO 记录真实经过脱敏过滤器。
        caplog.clear()
        with (
            caplog.at_level(
                logging.DEBUG, logger="civ5_agent_console.orchestrator.game_adapter",
            ),
            caplog.at_level(logging.DEBUG, logger="mcp.client.streamable_http"),
            caplog.at_level(logging.DEBUG, logger="httpx2"),
        ):
            saved_path = await asyncio.wait_for(
                bundle.game_port.save_turn_snapshot("userinfo-check"),
                10,
            )
            assert saved_path == "userinfo-check.json"
            assert session.state is McpSessionStateEnum.READY
            await asyncio.wait_for(bundle.game_port.aclose(), 10)
        assert session.state is McpSessionStateEnum.CLOSED
    finally:
        await bundle.game_port.aclose()

    assert seen_request_urls, "离线传输未实际发出握手请求"
    assert any(_USERINFO_SECRET in url for url in seen_request_urls)

    # 异常出口：保留同一口令但篡改为非法协议 URL，异常各序列化出口均不得含明文。
    bad_http = StreamableHttpTransportConfig(url=_USERINFO_URL)
    object.__setattr__(bad_http, "url", f"ftp://user:{_USERINFO_SECRET}@example.test/mcp")
    bad_config = GameAdapterTransportConfig(transport="streamable-http", streamable_http=bad_http)
    with pytest.raises(OrchestratorConfigError) as exc_info:
        create_game_adapter(config=bad_config, asset_store=_OfflineAssetStore())
    exc = exc_info.value
    assert exc.code == "ORCHESTRATOR_CONFIG_INVALID"
    for surface in (
        str(exc),
        exc.message,
        repr(exc),
        json.dumps(exc.to_dict(), ensure_ascii=False, default=str),
    ):
        assert _USERINFO_SECRET not in surface
    redacted_error = OrchestratorConfigError(
        f"配置装配失败: {config!r}", secret_values=config.collect_secret_values(),
    )
    for surface in (
        str(redacted_error),
        redacted_error.message,
        json.dumps(redacted_error.to_dict(), ensure_ascii=False, default=str),
    ):
        assert _USERINFO_SECRET not in surface

    # 真实生产日志断言：至少一条非测试文件产生的生产 DEBUG 记录，脱敏占位符真实出现且全程零明文。
    records = list(caplog.records)
    assert len(records) > 0, "未捕获到任何生产日志记录"
    assert any(record.levelno == logging.DEBUG for record in records), "未捕获到生产 DEBUG 日志"
    test_module_path = Path(__file__).resolve()
    for record in records:
        assert record.module != test_module_path.stem, "日志不得由测试文件自身伪造"
        assert Path(record.pathname).resolve() != test_module_path, "日志必须来自生产代码路径"
    endpoint_records = [
        record
        for record in records
        if record.name == "mcp.client.streamable_http"
        and record.levelno == logging.DEBUG
        and "Connecting to StreamableHTTP endpoint:" in record.getMessage()
    ]
    assert endpoint_records, "未捕获到生产传输层发出的端点连接 DEBUG 日志"
    assert any("***REDACTED***" in record.getMessage() for record in endpoint_records)
    assert "***REDACTED***" in caplog.text
    assert _USERINFO_SECRET not in caplog.text
    for record in records:
        assert _USERINFO_SECRET not in record.getMessage()


# =============================================================================
# 七、 非默认感知配置透传与注入资产存储实调验证
# =============================================================================


@pytest.mark.asyncio
async def test_layer2_t1_boundaries_factory_propagates_perception_config_and_invokes_asset_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """离线脚本会话下经公开端口完成真实同步，验证感知配置透传、资产落盘一致与幂等关闭。"""
    script = _OfflineScriptSession()
    seen_configs: list[GameAdapterTransportConfig] = []

    def session_factory(checked_config: GameAdapterTransportConfig) -> _OfflineScriptSession:
        """记录工厂传入的受检配置并返回离线脚本会话，不启动真实 MCP 传输。"""
        seen_configs.append(checked_config)
        return script

    monkeypatch.setattr(layer2_state, "McpSessionManager", session_factory)
    assets_root = tmp_path / "assets"
    assets_root.mkdir()
    store = _RecordingDiskStore(assets_root)
    assert isinstance(store, MediaAssetStorePort)
    perception_config = PerceptionServiceConfig(
        page_size=50,
        digest_limits=DigestLimits(max_total_chars=1200),
    )
    assert perception_config != PerceptionServiceConfig()

    bundle = create_game_adapter(
        config=_stdio_config(),
        asset_store=store,
        perception_config=perception_config,
    )
    try:
        state = bundle.game_port._state
        assert isinstance(state.perception, PerceptionService)
        assert state.perception._config == perception_config
        assert state.perception._config.page_size == 50
        assert state.perception._config.digest_limits.max_total_chars == 1200
        assert state.perception._config != PerceptionServiceConfig()
        assert state._session is script
        assert seen_configs and seen_configs[0].transport == "stdio"

        context = await asyncio.wait_for(bundle.game_port.sync_turn_context(), 15)
        assert isinstance(context, TurnSyncContextDTO)
        assert (context.game_id, context.turn_number, context.turn_seq) == ("game-A", 12, 9)
        map_requests = [args for name, args, _ in script.calls if name == "get_explored_map"]
        assert map_requests and map_requests[0]["page_size"] == 50

        assert len(store.put_calls) == 1
        game_id, turn_number, png_bytes, viewport, short_codes = store.put_calls[0]
        assert (game_id, turn_number) == (context.game_id, context.turn_number)
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        ref = context.overview_image_ref
        assert viewport == ref.viewport
        assert list(short_codes) == context.short_codes

        persisted_ref, persisted_codes = await store.get_asset_meta(ref.image_ref_id)
        assert persisted_ref == ref
        assert persisted_codes == context.short_codes
        assert await store.list_turn_assets(context.game_id, context.turn_number) == [ref]
        local_path = store.resolve_local_path(ref.image_ref_id)
        assert local_path.is_file() and local_path.stat().st_size == ref.byte_size
    finally:
        await asyncio.wait_for(bundle.game_port.aclose(), 10)
    # 幂等 aclose：再次关闭不抛错，底层会话保持单次关闭且旧索引立即失效。
    await asyncio.wait_for(bundle.game_port.aclose(), 10)
    assert script.state is McpSessionStateEnum.CLOSED
    assert script.close_calls == 1
    assert bundle.shortcode_port.resolve_entity("U1") is None
    assert bundle.shortcode_port.format_index_markdown() == ""
