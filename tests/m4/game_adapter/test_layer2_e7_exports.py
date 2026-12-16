"""验证 E7-5 `game_adapter` 包入口对 4 个 Layer 2 公开符号的惰性导出与兼容契约。

做什么：
    在独立干净 Python 子进程（`sys.executable -I -B -X utf8 -c ...`）中核验：
    1. 仅 `import civ5_agent_console.orchestrator.game_adapter` 时，不加载
       `layer2_adapter`、其他 `layer2_*` 模块、`PIL`、`mcp_server` 以及渲染/感知模块；
    2. 显式 `from ... import ...` 与 `getattr(game_adapter, ...)` 两种访问方式，
       均解析到与 `layer2_adapter` 严格同一对象（`is`）并写入包模块缓存；
    3. 显式导入四个 Layer 2 公开符号后，禁导包 `mcp_server`、`langgraph`、`textual`、
       `cli_console`、`llm_gateway` 与 `orchestrator.foundation` 均零加载；
    4. `__all__`、`LAYER_1_PUBLIC_EXPORTS` 与 `dir(game_adapter)` 精确返回值保持不变，
       未知属性仍抛 `AttributeError`。

为什么这样做：
    封版 `test_public_export_contract` 与 S1 导出测试锁死了星号导入名单与目录返回值，
    E7 新增的 4 个符号只能通过 PEP 562 `__getattr__` 惰性暴露，不能在包入口急切加载
    或改动既有常量；只有独立干净子进程才能证明导入隔离而不受 pytest 进程已有导入污染。

边界说明（`PIL` 传递依赖）：
    封版 `layer2_adapter.py` 在模块顶层导入 `perception` 与 `layer2_local_map`，二者再
    导入 `map_renderer`（包内唯一允许导入 `PIL` 的模块），因此显式访问 Layer 2 公开符号
    时 `PIL` 会经封版感知/渲染链被传递加载；包入口 `__init__.py` 自身仍保持零 `PIL`
    直接导入，纯包导入子进程用例对此做严格零命中断言。
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

_SRC_DIR = Path(__file__).resolve().parents[3] / "src"
_PACKAGE = "civ5_agent_console.orchestrator.game_adapter"
_LAYER_2_EXPORTS = (
    "create_game_adapter",
    "GameAdapterBundle",
    "DeterministicGameAdapter",
    "AgentReadOnlyToolsAdapter",
)

# 独立于生产代码的封版导出名单字面量，避免生产常量被同步篡改时测试同源失明。
_FROZEN_LAYER_ZERO = (
    "GameAdapterTransportConfig",
    "McpTransportModeLiteral",
    "StdioTransportConfig",
    "StreamableHttpTransportConfig",
    "McpOutcomeKind",
    "McpToolCallOutcome",
    "build_adapter_fault_error",
    "build_remediation_hint",
    "unpack_mcp_tool_result",
    "McpSessionManager",
    "McpSessionStateEnum",
)
_FROZEN_LAYER_ONE = (
    "EntityKey",
    "EntityObservation",
    "UpgradeBinding",
    "StickyShortCodeResolver",
    "parse_entity_raw_id",
    "DigestLimits",
    "build_scalar_digest",
    "build_unit_survival_snapshot",
    "MapGeometry",
    "ViewportTransform",
    "normalize_coord",
    "hex_distance",
    "build_viewport",
    "hex_center",
    "hex_vertices",
    "river_edge_segment",
    "split_wrap_rect",
    "VISUAL_SPEC_VERSION",
    "VisualSpec",
    "BadgeStyle",
    "BadgeShapeEnum",
    "RenderedViewMetadata",
    "get_visual_spec",
    "build_static_legend_prompt",
    "build_dynamic_view_description",
    "TacticalOverlayInput",
    "RenderedMap",
    "render_map",
    "TurnPerceptionCache",
    "LocalMapResult",
    "PerceptionServiceConfig",
    "PerceptionService",
)

# 探针公共前缀：隔离解释器以 `-I` 启动时不含脚本目录与 `PYTHONPATH`，
# 必须显式把仓库 `src/` 插入搜索路径；所有结果只经唯一 `RESULT=` 行输出。
_PROBE_PREAMBLE = """\
import json
import sys

sys.path.insert(0, sys.argv[1])
PACKAGE = "civ5_agent_console.orchestrator.game_adapter"


def _hits(roots):
    found = []
    for name in sys.modules:
        for root in roots:
            if name == root or name.startswith(root + "."):
                found.append(name)
                break
    return sorted(found)


def _submodules():
    prefix = PACKAGE + "."
    return sorted(name[len(prefix):] for name in sys.modules if name.startswith(prefix))


def _emit(payload):
    print("RESULT=" + json.dumps(payload, sort_keys=True))
"""

_PLAIN_IMPORT_PROBE = _PROBE_PREAMBLE + """\
import civ5_agent_console.orchestrator.game_adapter as package

loaded_submodules = _submodules()
_emit({
    "layer2_modules": [name for name in loaded_submodules if name.startswith("layer2")],
    "pil_hits": _hits(["PIL"]),
    "mcp_server_hits": _hits(["mcp_server", "civ5_agent_console.mcp_server"]),
    "langgraph_hits": _hits(["langgraph"]),
    "textual_hits": _hits(["textual"]),
    "loaded_submodules": loaded_submodules,
    "all_len": len(package.__all__),
    "layer1_len": len(package.LAYER_1_PUBLIC_EXPORTS),
    "dir_len": len(dir(package)),
})
"""

_FROM_IMPORT_PROBE = _PROBE_PREAMBLE + """\
import civ5_agent_console.orchestrator.game_adapter as package

SYMBOLS = ("create_game_adapter", "GameAdapterBundle", "DeterministicGameAdapter", "AgentReadOnlyToolsAdapter")
before = {
    "cached": sorted(name for name in SYMBOLS if name in vars(package)),
    "layer2_modules": [name for name in _submodules() if name.startswith("layer2")],
    "pil_hits": _hits(["PIL"]),
}

from civ5_agent_console.orchestrator.game_adapter import (
    AgentReadOnlyToolsAdapter,
    DeterministicGameAdapter,
    GameAdapterBundle,
    create_game_adapter,
)

import civ5_agent_console.orchestrator.game_adapter.layer2_adapter as source

VALUES = {
    "create_game_adapter": create_game_adapter,
    "GameAdapterBundle": GameAdapterBundle,
    "DeterministicGameAdapter": DeterministicGameAdapter,
    "AgentReadOnlyToolsAdapter": AgentReadOnlyToolsAdapter,
}
resolved = {
    name: VALUES[name] is getattr(source, name) and vars(package)[name] is VALUES[name]
    for name in SYMBOLS
}
_emit({
    "before": before,
    "resolved": resolved,
    "layer2_adapter_loaded": PACKAGE + ".layer2_adapter" in sys.modules,
})
"""

_GETATTR_PROBE = _PROBE_PREAMBLE + """\
import civ5_agent_console.orchestrator.game_adapter as package

SYMBOLS = ("create_game_adapter", "GameAdapterBundle", "DeterministicGameAdapter", "AgentReadOnlyToolsAdapter")
before = {
    "cached": sorted(name for name in SYMBOLS if name in vars(package)),
    "layer2_modules": [name for name in _submodules() if name.startswith("layer2")],
    "pil_hits": _hits(["PIL"]),
}

values = {name: getattr(package, name) for name in SYMBOLS}

import civ5_agent_console.orchestrator.game_adapter.layer2_adapter as source

resolved = {
    name: values[name] is getattr(source, name) and vars(package)[name] is values[name]
    for name in SYMBOLS
}
_emit({
    "before": before,
    "resolved": resolved,
    "layer2_adapter_loaded": PACKAGE + ".layer2_adapter" in sys.modules,
})
"""

_EXPLICIT_HEAVY_DEPS_PROBE = _PROBE_PREAMBLE + """\
from civ5_agent_console.orchestrator.game_adapter import (
    AgentReadOnlyToolsAdapter,
    DeterministicGameAdapter,
    GameAdapterBundle,
    create_game_adapter,
)

_emit({
    "mcp_server_hits": _hits(["mcp_server", "civ5_agent_console.mcp_server"]),
    "langgraph_hits": _hits(["langgraph"]),
    "textual_hits": _hits(["textual"]),
    "cli_console_hits": _hits(["cli_console", "civ5_agent_console.cli_console"]),
    "llm_gateway_hits": _hits(["llm_gateway", "civ5_agent_console.llm_gateway"]),
    "foundation_hits": _hits(["civ5_agent_console.orchestrator.foundation"]),
    "pil_hits": _hits(["PIL"]),
    "loaded_submodules": _submodules(),
})
"""


def _run_probe(probe: str) -> dict[str, Any]:
    """在独立干净子进程中执行探针源码并解析唯一 `RESULT=` JSON 结果行。"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", "-c", probe, str(_SRC_DIR)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    lines = [line for line in result.stdout.splitlines() if line.startswith("RESULT=")]
    assert len(lines) == 1, result.stdout
    return json.loads(lines[0][len("RESULT="):])


def test_layer2_e7_exports_plain_import_stays_lazy() -> None:
    """仅导入包入口时，不得加载 layer2 模块、PIL、mcp_server 或渲染感知子模块。"""
    result = _run_probe(_PLAIN_IMPORT_PROBE)
    assert result["layer2_modules"] == []
    assert result["pil_hits"] == []
    assert result["mcp_server_hits"] == []
    assert result["langgraph_hits"] == []
    assert result["textual_hits"] == []
    assert "perception" not in result["loaded_submodules"]
    assert "map_renderer" not in result["loaded_submodules"]
    assert result["all_len"] == 11
    assert result["layer1_len"] == 32
    assert result["dir_len"] == 43


@pytest.mark.parametrize(
    ("probe", "mode"),
    [
        pytest.param(_FROM_IMPORT_PROBE, "from_import", id="from-import"),
        pytest.param(_GETATTR_PROBE, "getattr", id="getattr"),
    ],
)
def test_layer2_e7_exports_explicit_access_is_lazy_and_cached(probe: str, mode: str) -> None:
    """显式 from 导入与属性访问均在首次解析时加载 layer2_adapter 并复用严格同一对象。"""
    result = _run_probe(probe)
    assert result["before"] == {"cached": [], "layer2_modules": [], "pil_hits": []}, mode
    assert result["resolved"] == {name: True for name in _LAYER_2_EXPORTS}, mode
    assert result["layer2_adapter_loaded"] is True, mode


def test_layer2_e7_exports_explicit_import_keeps_forbidden_packages_unloaded() -> None:
    """显式导入四个 Layer 2 符号后，禁导包 mcp_server、langgraph、textual 等均零加载。"""
    result = _run_probe(_EXPLICIT_HEAVY_DEPS_PROBE)
    assert result["mcp_server_hits"] == []
    assert result["langgraph_hits"] == []
    assert result["textual_hits"] == []
    assert result["cli_console_hits"] == []
    assert result["llm_gateway_hits"] == []
    assert result["foundation_hits"] == []
    # 封版 `layer2_adapter` 顶层导入 `perception` 与 `layer2_local_map`，二者再导入
    # `map_renderer`（包内唯一允许导入 `PIL` 的模块），故 `PIL` 若出现只能源自该渲染链；
    # 包入口自身零直接导入 `PIL` 已由纯包导入子进程用例严格断言。
    loaded = set(result["loaded_submodules"])
    if result["pil_hits"]:
        assert "map_renderer" in loaded and "perception" in loaded
    else:
        assert "map_renderer" not in loaded


def test_layer2_e7_exports_keep_frozen_export_surfaces_unchanged() -> None:
    """既有 `__all__`、`LAYER_1_PUBLIC_EXPORTS` 与 `__dir__()` 精确不变，未知属性仍抛错。"""
    from civ5_agent_console.orchestrator import game_adapter

    assert game_adapter.__all__ == list(_FROZEN_LAYER_ZERO)
    assert game_adapter.LAYER_1_PUBLIC_EXPORTS == _FROZEN_LAYER_ONE
    assert len(_FROZEN_LAYER_ZERO) == 11 and len(_FROZEN_LAYER_ONE) == 32
    assert set(_FROZEN_LAYER_ZERO).isdisjoint(_FROZEN_LAYER_ONE)
    assert dir(game_adapter) == sorted([*_FROZEN_LAYER_ZERO, *_FROZEN_LAYER_ONE])
    for name in _LAYER_2_EXPORTS:
        assert name not in game_adapter.__all__
        assert name not in game_adapter.LAYER_1_PUBLIC_EXPORTS
        assert name not in dir(game_adapter)
    with pytest.raises(AttributeError, match="MissingLayer2Export"):
        getattr(game_adapter, "MissingLayer2Export")
    assert "MissingLayer2Export" not in vars(game_adapter)
