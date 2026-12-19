# -*- coding: utf-8 -*-
"""M4-Pkg1（游戏适配器子包 `orchestrator/game_adapter`）两阶段一键验收测试运行器。

做什么：
    自动定位并切入仓库独立虚拟环境 `Civ5AgentBridge/.venv`，默认 100% 离线依次执行：
    1. 阶段 1（静态 AST 红线审计 + 干净子进程零急切加载探针）：
       - 核验仓库不存在违禁共享替身目录 `tests/m4/fakes/`；
       - 静态 AST 扫描 `src/civ5_agent_console/orchestrator/game_adapter/` 下全部 `*.py`
         （含子目录与 `__init__.py`），核验全包禁导红线（覆盖直接导入、`from ... import ...`、
         逐文件精确解构的相对导入与别名导入）、`__import__` / `importlib` 动态导入禁令、
         `print()` 与 `sys.stdout` 输出红线（含 `emit = print` 这类简单绑定绕过）、
         后台评判快照令牌的禁令字面量（含可静态求值的 f-string 与字符串常量拼接）、
         `Layer 0/1/2` 严格单向依赖与包内导入图 `DFS` 零环路；
       - 核验 `game_adapter` 全部源码模块级与全部公开类/函数/方法（含公开嵌套类、`async def`、
         条件块内公开定义）100% 具备有效中文 docstring，并同步核验本验收运行器
         `tests/run_m4pkg1_tests.py` 自身的中文 docstring 覆盖率；
       - 对 `civ5_agent_console`、`civ5_agent_console.orchestrator`、
         `civ5_agent_console.orchestrator.ports` 三个目标分别在普通和优化模式下启动独立干净子进程，
         逐次核验 `sys.modules` 零命中 `mcp` / `PIL` / `httpx2` / `langgraph` / `llm_gateway`
         等禁用模块；再以独立子进程导入 `orchestrator.game_adapter`，核验零急切加载禁导包与
         `PIL`。探针脚本禁用 `assert`，在 `PYTHONOPTIMIZE=1` 下同样严格生效。
    2. 阶段 2（`tests/m4/game_adapter/` 全量 pytest 单元测试套件）：
       按固定优先顺序收集 `tests/m4/game_adapter/test_*.py` 并执行；支持 `-k / --filter`
       用例筛选与 `--strict-all` 的 `-W error` 严格告警转错模式；无匹配用例（pytest 退出码 5）
       或无测试文件一律归一化返回退出码 1，严禁静默返回 0。
    3. 可选阶段 3（仅显式传入 `--with-regression` 时启用）：
       依次以独立子进程执行 `run_m2_tests.py`、`run_m3_tests.py`、`run_m4p1_tests.py`、
       `run_m4p2_tests.py`、`run_m4c0_tests.py --strict-all`、`run_m4pkg4_tests.py --strict-all`
       六套上游回归验收脚本，任一套失败即记录并整体返回非零。

阶段编排的失败短路约定：
    - 阶段 1 一旦存在失败项，立即打印汇总并返回退出码 `1`，绝不再执行阶段 2 或阶段 3；
    - 阶段 2 返回 `4`（pytest CLI 用法错误）时，无论是否传入 `--with-regression`，
      一律跳过阶段 3 并返回退出码 `2`；
    - 阶段 2 为普通测试失败（`1`，或 `5` 归一化后的 `1`）时，若开启 `--with-regression`
      则继续汇总回归结果并最终返回退出码 `1`。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m4pkg1_tests.py
    python Civ5AgentBridge/tests/run_m4pkg1_tests.py --strict-all
    python Civ5AgentBridge/tests/run_m4pkg1_tests.py -k "Layer0Config"
    python Civ5AgentBridge/tests/run_m4pkg1_tests.py --with-regression

退出码：
    0 = 所选全部检查与测试通过
    1 = 存在静态审计违规、测试用例失败、`-k` 无匹配用例或上游回归失败
    2 = `CLI` 参数错误、`.venv` 缺失或自举重入失败、`pytest` 使用错误（exit=4）或解释器级异常
"""

from __future__ import annotations

import argparse
import ast
from collections.abc import Iterator
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_ROOT / ".venv"
TESTS_DIR = PROJECT_ROOT / "tests"
M4_TESTS_DIR = TESTS_DIR / "m4"
GAME_ADAPTER_TESTS_DIR = M4_TESTS_DIR / "game_adapter"
SRC_DIR = PROJECT_ROOT / "src"
GAME_ADAPTER_DIR = SRC_DIR / "civ5_agent_console" / "orchestrator" / "game_adapter"
RUNNER_PATH = Path(__file__).resolve()

# `orchestrator/game_adapter` 包在导入系统中的完整路径段与点分形态（用于解构相对导入）
GAME_ADAPTER_PACKAGE_PARTS: tuple[str, ...] = (
    "civ5_agent_console",
    "orchestrator",
    "game_adapter",
)
GAME_ADAPTER_PACKAGE_DOTTED: str = ".".join(GAME_ADAPTER_PACKAGE_PARTS)

# 包聚合导出入口与配置模块的文件名常量
INIT_MODULE_NAME = "__init__.py"
CONFIG_MODULE_NAME = "config.py"

# 只登记已落地的层级模块，新增文件必须显式归层才能通过审计。
LAYER_0_MODULES = frozenset({"config.py", "protocol.py", "mcp_session.py"})
LAYER_1_MODULES = frozenset({
    "short_codes.py", "digest.py", "hex_geometry.py",
    "map_legend.py", "map_renderer.py", "perception.py",
})
LAYER_2_MODULES: frozenset[str] = frozenset({
    "layer2_state.py", "layer2_snapshots.py", "layer2_entities.py", "layer2_tactical.py", "layer2_blockers.py",
    "layer2_write_faults.py", "layer2_write_confirm.py",
    "layer2_write_params_core.py",
    "layer2_write_params_domains.py",
    "layer2_deal_eval_params.py",
    "layer2_write_exec.py",
    "layer2_tail_payloads.py",
    "layer2_tail_reads.py",
    "layer2_tail_sync.py",
    "layer2_read_catalog.py",
    "layer2_read_params.py",
    "layer2_read_results.py",
    "layer2_read_payloads.py",
    "layer2_read_tools.py",
    "layer2_local_map.py",
    "layer2_deal_eval.py",
    "layer2_adapter.py",
})

# 全包严格禁止导入的模块前缀（内部禁导包、兄弟子包与禁用在案的重依赖）
FORBIDDEN_IMPORT_PREFIXES: tuple[str, ...] = (
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.llm_gateway",
    "civ5_agent_console.cli_console",
    "civ5_agent_console.orchestrator.foundation",
    "civ5_agent_console.orchestrator.agent_graph",
    "civ5_agent_console.orchestrator.control_plane",
    "mcp_server",
    "llm_gateway",
    "cli_console",
    "langgraph",
    "textual",
)

# `config.py` 额外禁止导入的低层传输依赖根模块（仅会话层 `mcp_session.py` 允许使用）
CONFIG_FORBIDDEN_IMPORT_ROOTS: frozenset[str] = frozenset({"mcp", "httpx2", "anyio"})

# 图像依赖只允许渲染模块直接导入，包入口必须保持惰性。
PIL_ROOT_MODULE = "PIL"
PIL_ALLOWED_MODULES = frozenset({"map_renderer.py"})

# 输出红线的属性访问前缀（`sys.stdout.write(...)` 与别名 `out = sys.stdout` 同样命中）
OUTPUT_STDOUT_PREFIXES: tuple[str, ...] = ("sys.stdout", "sys.__stdout__")

# 后台评判快照 `CLI` 令牌的禁令字面量。
# 构造方式刻意避免完整字面量，使本运行器自身保持零命中，与 `config.py` 的安全拼接写法一致。
FORBIDDEN_LITERAL_TOKENS: tuple[str, ...] = (
    "-".join(("oracle", "snapshot")),
    "_".join(("oracle", "snapshot")),
)

# 未在本作用域内被遮蔽时，直接读取即判定违规的内建红线名字
BUILTIN_REDLINE_TARGETS: dict[str, str] = {
    "print": "builtins.print",
    "__import__": "builtins.__import__",
}

# 干净子进程零急切加载禁用模块集合（顶层包 / `orchestrator` / `orchestrator.ports` 探针）
CORE_EAGER_BANNED_MODULES: tuple[str, ...] = (
    "mcp",
    "PIL",
    "httpx2",
    "langgraph",
    "llm_gateway",
    "civ5_agent_console.llm_gateway",
    "civ5_agent_console.mcp_server",
)

# 每个核心包分别在普通模式与优化模式下独立探测。
CORE_EAGER_PROBE_MODULES: tuple[str, ...] = (
    "civ5_agent_console",
    "civ5_agent_console.orchestrator",
    "civ5_agent_console.orchestrator.ports",
)

# `.venv` 自举子进程的一次性重入保护环境变量标记
REEXEC_ENV_FLAG = "M4PKG1_RUNNER_REEXEC"

# 按阶段登记测试文件，实际收集时跳过尚未落地的文件。
ORDERED_GAME_ADAPTER_TEST_NAMES: tuple[str, ...] = (
    "test_layer0_config_protocol.py",
    "test_layer0_session_unit.py",
    "test_layer0_integration.py",
    "test_layer1_short_codes_digest.py",
    "test_layer1_renderer_legend.py",
    "test_layer1_perception_unit.py",
    "test_layer1_integration.py",
    "test_layer2_shared.py",
    "test_layer2_tactical.py",
    "test_layer2_blockers.py",
    "test_layer2_e2_integration.py",
    "test_layer2_write_faults.py",
    "test_layer2_write_confirm.py",
    "test_layer2_e3_integration.py",
    "test_layer2_write_params_core.py",
    "test_layer2_write_params_domains.py",
    "test_layer2_write_exec.py",
    "test_layer2_e4_integration.py",
    "test_layer2_tail_payloads.py",
    "test_layer2_tail_reads.py",
    "test_layer2_tail_sync.py",
    "test_layer2_e5_integration.py",
    "test_layer2_read_catalog.py",
    "test_layer2_read_params.py",
    "test_layer2_read_payloads.py",
    "test_layer2_read_tools.py",
    "test_layer2_e6_integration.py",
    "test_layer2_e7_map.py",
    "test_layer2_e7_deal_params.py",
    "test_layer2_e7_deal_invoke.py",
    "test_layer2_e7_factory.py",
    "test_layer2_e7_exports.py",
    "test_layer2_e7_integration.py",
    "test_layer2_t1_e2_redaction.py",
    "test_layer2_process_guard.py",
    "test_layer2_t1_boundaries_factory.py",
    "test_layer2_t1_bundle_lifecycle.py",
    "test_layer2_t1_bundle_snapshots.py",
    "test_layer2_t1_bundle_entities.py",
    "test_layer2_t1_bundle_visual.py",
    "test_layer2_t1_public_queries.py",
    "test_layer2_t1_public_tail.py",
    "test_layer2_t1_public_write_routes.py",
    "test_layer2_t1_public_write_confirmation.py",
    "test_layer2_t1_public_read_catalog.py",
    "test_layer2_t1_public_read_invoke.py",
    "test_layer2_t2_dual_factory.py",
    "test_layer2_t2_fault_rebuild.py",
    "test_layer2_t2_snapshot_switch.py",
    "test_layer2_t2_write_tail.py",
    "test_layer2_t2_read_isolation.py",
)

# 可选上游零回归联动运行器清单（按 `AC-11.2` 要求的 6 套顺序固定）
REGRESSION_RUNNERS: tuple[tuple[str, Path, tuple[str, ...]], ...] = (
    ("M2 (Schemas + MCP Server)", TESTS_DIR / "run_m2_tests.py", ()),
    ("M3 (LLM Gateway)", TESTS_DIR / "run_m3_tests.py", ()),
    ("M4-P1 (Path Preview)", TESTS_DIR / "run_m4p1_tests.py", ()),
    ("M4-P2 (Multimodal & Dual-Track Tools)", TESTS_DIR / "run_m4p2_tests.py", ()),
    ("M4-C0 (Contracts & Env Baseline)", TESTS_DIR / "run_m4c0_tests.py", ("--strict-all",)),
    ("M4-Pkg4 (Foundation Support)", TESTS_DIR / "run_m4pkg4_tests.py", ("--strict-all",)),
)

# 静态审计的检查项清单（键 -> 人类可读标签），顺序即报告顺序
AUDIT_CHECKS: tuple[tuple[str, str], ...] = (
    ("forbidden_import", "全包禁导红线（直接 / 相对 / 别名导入）"),
    ("dynamic_import", "动态导入禁令（`__import__` / `importlib`）"),
    ("output_redline", "输出红线（`print()` / `sys.stdout` / `sys.__stdout__`）"),
    ("forbidden_literal", "后台评判快照令牌禁令字面量"),
    ("layer_registration", "层间登记完整性（未登记模块防漏审）"),
    ("layer0_purity", "Layer 0 零 `PIL` 与零 Layer 1/2 依赖"),
    ("config_low_level", "`config.py` 零 `mcp` / `httpx2` / `anyio`"),
    ("layer1_isolation", "Layer 1 零 Layer 2 依赖且仅 `map_renderer.py` 允许 `PIL`"),
    ("cycle_free", "包内导入图 `DFS` 零环路"),
    ("init_no_pil", "`__init__.py` 零直接导入 `PIL`"),
    ("docstring_coverage", "`game_adapter` 100% 中文 docstring 覆盖"),
)

# 本次运行器自身的中文 docstring 检查项（可与源码审计解耦）
RUNNER_DOCSTRING_CHECK: tuple[str, str] = (
    "runner_docstring",
    "本运行器 100% 中文 docstring 覆盖",
)

# 中文字符匹配正则
_CJK_CHAR_PATTERN: re.Pattern[str] = re.compile(r"[\u4e00-\u9fff]")

# 需要递归深入其语句体的控制流节点（`TryStar` 仅在 Python 3.11+ 存在）
_TRY_NODE_TYPES: tuple[type[ast.AST], ...] = (
    (ast.Try, ast.TryStar) if hasattr(ast, "TryStar") else (ast.Try,)
)
_CONTROL_FLOW_NODE_TYPES: tuple[type[ast.AST], ...] = (
    ast.If,
    *_TRY_NODE_TYPES,
    ast.With,
    ast.AsyncWith,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Match,
)


# =============================================================================
# 一、 进程与虚拟环境自举辅助
# =============================================================================


def _configure_stdio() -> None:
    """在非 TTY 管道环境下将标准输出/错误流切至 UTF-8，避免 Windows GBK 编码异常。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            is_utf8 = (stream.encoding or "").lower().replace("-", "") == "utf8"
            if not stream.isatty() and not is_utf8:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _find_venv_python() -> Path | None:
    """定位 `Civ5AgentBridge/.venv` 内的 Python 解释器路径。"""
    for candidate in (VENV_DIR / "Scripts" / "python.exe", VENV_DIR / "bin" / "python"):
        if candidate.is_file():
            return candidate
    return None


def _in_target_venv() -> bool:
    """判断当前进程是否已运行在目标 `Civ5AgentBridge/.venv` 虚拟环境中。"""
    try:
        return Path(sys.prefix).resolve() == VENV_DIR.resolve()
    except OSError:
        return False


def _utf8_env(extra_python_path: Path | None = None) -> dict[str, str]:
    """返回确保子进程使用 UTF-8 I/O 的环境变量副本，可选追加 `PYTHONPATH` 源码目录。"""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if extra_python_path is not None:
        existing = env.get("PYTHONPATH", "")
        prefix = str(extra_python_path)
        env["PYTHONPATH"] = f"{prefix}{os.pathsep}{existing}" if existing else prefix
    return env


# =============================================================================
# 二、 AST 通用辅助（docstring、模块身份与导入目标归一化）
# =============================================================================


def _has_chinese_docstring(
    node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    """判断 AST 节点是否具备包含有效中文字符的 docstring。"""
    doc = ast.get_docstring(node)
    return bool(doc and _CJK_CHAR_PATTERN.search(doc))


def _matches_prefix(mod_name: str, prefixes: tuple[str, ...]) -> bool:
    """判断模块名是否精确匹配或属于任一前缀子包。"""
    return any(mod_name == prefix or mod_name.startswith(f"{prefix}.") for prefix in prefixes)


def _target_root(target: str) -> str:
    """取归一化导入目标的根模块名（点分路径首段）。"""
    return target.split(".", 1)[0]


def _iter_statement_bodies(stmt: ast.stmt) -> Iterator[list[ast.stmt]]:
    """产出控制流语句内部的各个语句体列表（供 docstring 递归检查深入条件块）。"""
    if isinstance(stmt, ast.If):
        yield stmt.body
        yield stmt.orelse
    elif isinstance(stmt, _TRY_NODE_TYPES):
        yield stmt.body
        for handler in stmt.handlers:
            yield handler.body
        yield stmt.orelse
        yield stmt.finalbody
    elif isinstance(stmt, (ast.With, ast.AsyncWith)):
        yield stmt.body
    elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
        yield stmt.body
        yield stmt.orelse
    elif isinstance(stmt, ast.Match):
        for case in stmt.cases:
            yield case.body


def _walk_public_symbols(body: list[ast.stmt], prefix: str) -> Iterator[tuple[ast.AST, str]]:
    """递归产出公开定义 `(AST 节点, 显示名)`，深入控制流语句体但不深入函数体。

    做什么：
        1. 公开类 `ClassDef` 与公开函数 `FunctionDef` / `AsyncFunctionDef`（名称不以 `_` 开头，
           `__init__` 视为公开构造入口）一律产出；
        2. 公开类的类体继续递归，从而覆盖公开嵌套类、`async def` 方法与条件块内的公开定义；
        3. 控制流语句（`if` / `try` / `with` / `match` / 循环）的语句体继续递归；
        4. 函数体内部不递归，局部辅助类/函数不属于对外契约。

    原因（`S1-AC-08.1`）：
        仅检查模块与公开类直接成员会漏掉公开嵌套类、`async` 方法与条件块内定义，
        使“100% 中文 docstring”判据出现静默缺口。
    """
    for stmt in body:
        if isinstance(stmt, ast.ClassDef):
            display = f"{prefix}{stmt.name}"
            is_public = not stmt.name.startswith("_")
            if is_public:
                yield stmt, display
                yield from _walk_public_symbols(stmt.body, f"{display}.")
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not stmt.name.startswith("_") or stmt.name == "__init__":
                yield stmt, f"{prefix}{stmt.name}"
            continue
        if isinstance(stmt, _CONTROL_FLOW_NODE_TYPES):
            for sub_body in _iter_statement_bodies(stmt):
                yield from _walk_public_symbols(sub_body, prefix)


def _iter_public_symbols(tree: ast.Module) -> Iterator[tuple[ast.AST, str]]:
    """产出模块内全部公开类/函数/方法（含嵌套与条件块定义）的 `(AST 节点, 显示名)` 序列。"""
    yield from _walk_public_symbols(tree.body, "")


def _collect_public_docstring_violations(
    tree: ast.Module,
    *,
    display_prefix: str,
) -> list[str]:
    """按 100% 中文 docstring 口径检查模块级与全部公开符号，返回违规消息列表。"""
    violations: list[str] = []
    if not _has_chinese_docstring(tree):
        violations.append(f"{display_prefix}:1 缺少模块级中文 docstring")
    for node, display in _iter_public_symbols(tree):
        if not _has_chinese_docstring(node):
            lineno = getattr(node, "lineno", 1)
            violations.append(f"{display_prefix}:{lineno} 公开符号 {display} 缺少中文 docstring")
    return violations


def _module_identity(rel_name: str) -> tuple[str, tuple[str, ...]]:
    """由包内相对文件键推导完整模块名与所属包路径段。

    做什么：
        `game_adapter/__init__.py` -> (`civ5_agent_console.orchestrator.game_adapter`,
        (`civ5_agent_console`, `orchestrator`, `game_adapter`))；
        `game_adapter/config.py` -> (`...game_adapter.config`, 同一所属包)；
        `game_adapter/sub/a.py` -> (`...game_adapter.sub.a`,
        (`civ5_agent_console`, `orchestrator`, `game_adapter`, `sub`))；
        `game_adapter/sub/__init__.py` -> (`...game_adapter.sub`, 同一所属包)。

    原因（`S1-AC-01.1`）：
        相对导入的基址取决于源文件自身所在包，用固定根包推算会把子目录内
        `from ...foundation import x` 误解析为包内模块，漏掉禁导红线。
    """
    rel_path = PurePosixPath(rel_name)
    dir_parts = rel_path.parent.parts if rel_path.parent != PurePosixPath(".") else ()
    package_parts = (*GAME_ADAPTER_PACKAGE_PARTS, *dir_parts)
    if rel_path.stem == "__init__":
        return ".".join(package_parts), package_parts
    return ".".join((*package_parts, rel_path.stem)), package_parts


def _resolve_relative_module(
    node: ast.ImportFrom,
    package_parts: tuple[str, ...],
) -> str | None:
    """将 `ImportFrom` 的模块部分归一化为绝对点分路径（相对导入按源文件所属包展开）。

    做什么：
        `level == 0` 直接返回 `node.module`；`level >= 1` 时以
        `package_parts[: len(package_parts) - (level - 1)]` 为基址，
        `level=1` 留在当前包、`level=2` 上移一级、`level=3` 上移两级；
        上移层级超过所属包深度时返回 `None`（由调用方登记层级越界违规）。

    原因（`S1-AC-01.1`）：
        `sub/a.py` 中 `from ...foundation import x` 必须以 `...game_adapter.sub` 为起点上移两级，
        才能准确命中 `civ5_agent_console.orchestrator.foundation` 禁导红线。
    """
    if node.level <= 0:
        return node.module or None
    up_steps = node.level - 1
    if up_steps >= len(package_parts):
        return None
    base_parts = package_parts[: len(package_parts) - up_steps] if up_steps else package_parts
    if node.module:
        return ".".join((*base_parts, node.module))
    return ".".join(base_parts)


def _resolve_import_targets(
    rel_name: str,
    node: ast.Import | ast.ImportFrom,
    package_parts: tuple[str, ...],
) -> tuple[list[str], list[str]]:
    """将绝对导入与相对导入节点统一展开为规范化目标列表，并检查相对层级越界。

    做什么：
        1. 对 `ast.Import` 直接提取全部 `alias.name`；
        2. 对 `ast.ImportFrom` 按源文件所属包与 `node.level` 解析父包基准路径
           （层级越界即记录违规），并把 `node.names` 逐项展开为完整候选路径；
        3. `from . import config` 这类无模块名的相对导入只展开别名子模块，
           不把当前包自身登记为依赖目标，避免 `__init__.py` 被误判为自环。

    原因（`S1-AC-01.1` / `S1-AC-01.2`）：
        仅检查 `node.module` 会被“导入父包再取子包”或相对导入绕过；展开 `node.names`
        后配合前缀黑名单审计可封堵全部导入绕过路径，同时避免包自身成为图节点回边。
    """
    targets: list[str] = []
    violations: list[str] = []

    if isinstance(node, ast.Import):
        for alias in node.names:
            targets.append(alias.name)
        return targets, violations

    if node.level > 0 and node.level - 1 >= len(package_parts):
        violations.append(
            f"game_adapter/{rel_name}:{node.lineno} 相对导入层级越界（level={node.level}）"
        )
        return targets, violations

    full_module = _resolve_relative_module(node, package_parts)
    if not full_module:
        violations.append(f"game_adapter/{rel_name}:{node.lineno} 检测到空模块路径的 from 导入")
        return targets, violations

    if node.module is not None:
        targets.append(full_module)
    for alias in node.names:
        if alias.name != "*":
            targets.append(f"{full_module}.{alias.name}")
    return targets, violations


def _resolve_intra_package_module(target: str, module_index: dict[str, str]) -> str | None:
    """把包内导入目标按最长已知模块前缀还原为本包相对文件键（跨包目标返回 `None`）。

    做什么：
        `...game_adapter.config` 与 `...game_adapter.config.GameAdapterTransportConfig`
        均归一化为 `config.py`；`...game_adapter.sub.a` 归一化为 `sub/a.py`；
        `...game_adapter.sub` 归一化为 `sub/__init__.py`；包自身归一化为 `__init__.py`。

    原因（`S1-AC-01.2`）：
        只取点分路径首段会把子目录模块错误映射到同名顶层文件，导致依赖图节点与环路误判。
    """
    best_module: str | None = None
    for module_name in module_index:
        if target == module_name or target.startswith(f"{module_name}."):
            if best_module is None or len(module_name) > len(best_module):
                best_module = module_name
    if best_module is None:
        return None
    return module_index[best_module]


def _scope_nodes(body: list[ast.stmt]) -> Iterator[ast.AST]:
    """按源码顺序遍历当前作用域，避免把嵌套函数的返回值当成当前分支的导出。"""
    stack: list[ast.AST] = list(reversed(body))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _lazy_condition_names(test: ast.expr, param: str) -> set[str]:
    """合并或条件中的公开名，等值比较允许交换两端，成员判断仅接受形参在左侧。"""
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return {name for part in test.values for name in _lazy_condition_names(part, param)}
    if not isinstance(test, ast.Compare) or len(test.ops) != 1:
        return set()
    left, op, right = test.left, test.ops[0], test.comparators[0]
    if isinstance(op, (ast.Eq, ast.Is)) and isinstance(right, ast.Name) and right.id == param:
        left, right = right, left
    if not isinstance(left, ast.Name) or left.id != param:
        return set()
    if isinstance(op, (ast.Eq, ast.Is)):
        values = [right]
    elif isinstance(op, ast.In) and isinstance(right, (ast.Set, ast.Tuple, ast.List)):
        values = right.elts
    else:
        return set()
    return {name for value in values if (name := _static_str_value(value)) is not None}


def _lazy_pattern_names(pattern: ast.pattern) -> set[str]:
    """递归展开别名与或模式，仅收集字符串值，避免把捕获变量当作公开名。"""
    if isinstance(pattern, ast.MatchAs) and pattern.pattern is not None:
        return _lazy_pattern_names(pattern.pattern)
    if isinstance(pattern, ast.MatchOr):
        return {name for part in pattern.patterns for name in _lazy_pattern_names(part)}
    if isinstance(pattern, ast.MatchValue):
        name = _static_str_value(pattern.value)
        if name is not None:
            return {name}
    return set()


def _lazy_branches(
    function: ast.FunctionDef, param: str,
) -> Iterator[tuple[set[str], list[ast.stmt]]]:
    """仅提取形参参与匹配的公开名，保留带守卫的潜在导出路径。"""
    for node in _scope_nodes(function.body):
        if isinstance(node, ast.Match) and isinstance(node.subject, ast.Name) and node.subject.id == param:
            for case in node.cases:
                names = _lazy_pattern_names(case.pattern)
                if names:
                    yield names, case.body
        elif isinstance(node, ast.If):
            names = _lazy_condition_names(node.test, param)
            if names:
                yield names, node.body


def _is_globals_call(expr: ast.expr) -> bool:
    """识别内置全局命名空间调用，排除普通字典的缓存写入。"""
    return isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "globals"


def _lazy_bindings(
    names: set[str], body: list[ast.stmt], param: str,
    imports: dict[ast.ImportFrom, dict[str, str]],
) -> Iterator[tuple[str, str]]:
    """分支独立追踪局部绑定，返回来源文件名或待闭合的包级符号名。"""
    local: dict[str, set[str]] = {}
    imported: set[str] = set()
    outputs: list[tuple[set[str], set[str]]] = []
    for node in _scope_nodes(body):
        if isinstance(node, ast.ImportFrom):
            for symbol, source in imports.get(node, {}).items():
                local.setdefault(symbol, set()).add(source)
                imported.add(source)
            continue
        if not isinstance(node, (ast.Return, ast.Assign, ast.AnnAssign)):
            continue
        value = node.value
        if value is None:
            continue
        keys: list[ast.expr] = []
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                and value.func.attr == "setdefault" and _is_globals_call(value.func.value)
                and len(value.args) == 2):
            keys.append(value.args[0])
            value = value.args[1]
        sources = local.get(value.id, set()) if isinstance(value, ast.Name) else set()
        if isinstance(node, ast.Return):
            outputs.append((names, sources))
        else:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    local.setdefault(target.id, set()).update(sources)
                elif isinstance(target, ast.Subscript) and _is_globals_call(target.value):
                    keys.append(target.slice)
        for key in keys:
            if isinstance(key, ast.Name) and key.id == param:
                outputs.append((names, sources))
            elif (literal := _static_str_value(key)) is not None:
                outputs.append(({literal}, sources))
    # 分支外统一返回或复杂表达式无法静态还原时，仅回退到本分支的导入。
    if not any(names <= public for public, _ in outputs):
        outputs.append((names, imported))
    for public, sources in outputs:
        for symbol in public:
            for source in sources or imported:
                yield symbol, source


def _collect_init_reexports(
    tree: ast.Module, module_index: dict[str, str],
) -> dict[str, set[str]]:
    """收集包入口各作用域的静态重导出，展开别名链以免漏审上层依赖。"""
    exports: dict[str, set[str]] = {}
    aliases: list[tuple[str, str]] = []
    imports: dict[ast.ImportFrom, dict[str, str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        base = _resolve_relative_module(node, GAME_ADAPTER_PACKAGE_PARTS)
        if not base:
            continue
        for alias in node.names:
            if alias.name == "*":
                continue
            symbol = alias.asname or alias.name
            target = _resolve_intra_package_module(f"{base}.{alias.name}", module_index)
            if target is not None and target != INIT_MODULE_NAME:
                exports.setdefault(symbol, set()).add(target)
                imports.setdefault(node, {})[symbol] = target
            elif base == GAME_ADAPTER_PACKAGE_DOTTED:
                imports.setdefault(node, {})[symbol] = alias.name
                if symbol != alias.name:
                    aliases.append((symbol, alias.name))

    for node in _scope_nodes(tree.body):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Name):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            aliases.extend((t.id, node.value.id) for t in targets if isinstance(t, ast.Name))
        if not isinstance(node, ast.FunctionDef) or node.name != "__getattr__":
            continue
        param = next(_iter_argument_names(node.args), None)
        if param is None:
            continue
        for names, body in _lazy_branches(node, param):
            for symbol, source in _lazy_bindings(names, body, param, imports):
                if source.endswith(".py"):
                    exports.setdefault(symbol, set()).add(source)
                else:
                    aliases.append((symbol, source))

    # 只传播新增的模块，允许逆序声明、条件分支和循环别名。
    changed = True
    while changed:
        changed = False
        for symbol, source in aliases:
            if source in exports and not exports[source].issubset(exports.get(symbol, set())):
                exports.setdefault(symbol, set()).update(exports[source])
                changed = True
    return exports


def _detect_import_cycles(graph: dict[str, set[str]]) -> list[str]:
    """在包内模块导入依赖图上执行 `DFS` 三色标记，返回全部回边形成的环路描述。

    做什么：
        对每个未访问节点启动深度优先遍历，遇到灰色节点即判定一条回边，并截取当前递归栈
        从该节点到尾部的路径作为显式环描述。

    原因（`S1-AC-01.2`）：
        层间单向依赖必须传递闭包成立，仅逐条边检查无法发现 `A -> B -> C -> A` 的间接环，
        故以确定性 `DFS` 回边计数替代手写路径猜测。
    """
    color: dict[str, int] = {name: 0 for name in graph}
    cycles: list[str] = []

    def _visit(node: str, stack: list[str]) -> None:
        """从给定节点深度优先遍历，记录经灰色节点回边形成的显式环路。"""
        color[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, ())):
            if nxt not in color:
                continue
            if color[nxt] == 1:
                index = stack.index(nxt)
                cycles.append(" -> ".join((*stack[index:], nxt)))
            elif color[nxt] == 0:
                _visit(nxt, stack)
        stack.pop()
        color[node] = 2

    for name in sorted(graph):
        if color[name] == 0:
            _visit(name, [])
    return cycles


def _static_str_value(expr: ast.expr) -> str | None:
    """尝试把 AST 表达式静态求值为字符串常量，无法确定时返回 `None`。

    做什么：
        支持字符串 `ast.Constant`、`ast.BinOp(op=Add)` 常量拼接、`ast.JoinedStr`（f-string）
        以及其中可静态求值为字符串的 `ast.FormattedValue` 子表达式（含嵌套 `JoinedStr`）。

    原因（`S1-AC-01.5`）：
        `f"oracle-{'snapshot'}"` 这类结果静态可确定的字符串会被逐片段 `Constant` 检查漏掉，
        必须在整体求值后再做禁令令牌匹配。
    """
    if isinstance(expr, ast.Constant):
        return expr.value if isinstance(expr.value, str) else None
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        left = _static_str_value(expr.left)
        right = _static_str_value(expr.right)
        if left is None or right is None:
            return None
        return left + right
    if isinstance(expr, ast.JoinedStr):
        pieces: list[str] = []
        for value in expr.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                pieces.append(value.value)
                continue
            if not isinstance(value, ast.FormattedValue):
                return None
            if value.conversion != -1:
                return None
            if value.format_spec is not None:
                spec = _static_str_value(value.format_spec)
                if spec:
                    return None
            inner = _static_str_value(value.value)
            if inner is None:
                return None
            pieces.append(inner)
        return "".join(pieces)
    return None


def _iter_argument_names(arguments: ast.arguments) -> Iterator[str]:
    """产出函数签名中全部形参名（含仅位置、仅关键字、`*args` 与 `**kwargs`）。"""
    for arg in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
        yield arg.arg
    if arguments.vararg is not None:
        yield arguments.vararg.arg
    if arguments.kwarg is not None:
        yield arguments.kwarg.arg


# =============================================================================
# 三、 基于作用域栈的红线 AST 访问器
# =============================================================================


class _RedlineVisitor(ast.NodeVisitor):
    """维护作用域栈的红线访问器：禁导、动态导入、输出红线与禁令字面量。

    做什么：
        1. 以 `scopes` 栈逐层追踪 `import ... as ...`、`from ... import ... as ...` 与
           `别名 = print` / `别名 = sys.stdout` / `别名 = builtins` 这类简单赋值绑定；
        2. 不同函数/类作用域内的同名绑定互不覆盖，遮蔽后不再误判为内建红线；
        3. 读取内建 `print` / `__import__`（直接调用、赋值给变量、作为参数传递）一律判违规；
        4. 对可静态求值的 f-string 与字符串常量拼接整体检查禁令字面量。

    原因（`S1-AC-01.1` / `S1-AC-01.5`）：
        全文件扁平别名表会被后出现的同名导入覆盖，`emit = print` / `load = __import__`
        这类简单绑定也会漏检，只有作用域级绑定追踪才能同时消除漏报与误报。
    """

    def __init__(
        self,
        display_prefix: str,
        findings: dict[str, list[str]],
        *,
        rel_name: str,
        package_parts: tuple[str, ...],
    ) -> None:
        """初始化访问器，压入模块级作用域并记录导入目标供上层建图。"""
        self.display_prefix = display_prefix
        self.findings = findings
        self.rel_name = rel_name
        self.package_parts = package_parts
        self.scopes: list[dict[str, str | None]] = [{}]
        self.import_targets: list[tuple[int, str]] = []

    # -- 违规登记 -----------------------------------------------------------
    def _add(self, bucket: str, lineno: int, message: str) -> None:
        """向指定检查项分桶追加一条带文件与行号的违规消息。"""
        self.findings[bucket].append(f"{self.display_prefix}:{lineno} {message}")

    def _check_literal(self, lineno: int, text: str) -> None:
        """检查给定字符串是否命中后台评判快照令牌禁令字面量。"""
        for token in FORBIDDEN_LITERAL_TOKENS:
            if token in text:
                self._add(
                    "forbidden_literal",
                    lineno,
                    "检测到禁令字面量令牌，严禁出现后台评判快照 CLI 令牌",
                )
                return

    def _check_import_target(self, lineno: int, target: str) -> None:
        """检查单个归一化导入目标是否命中禁导、输出红线或动态导入禁令。"""
        if _matches_prefix(target, FORBIDDEN_IMPORT_PREFIXES):
            self._add("forbidden_import", lineno, f"禁止导入 {target}")
        elif target in {"sys.stdout", "sys.__stdout__"}:
            self._add("output_redline", lineno, f"禁止导入 {target}")
        elif target == "builtins.print":
            self._add("output_redline", lineno, f"禁止导入 {target}")
        elif target == "builtins.__import__":
            self._add("dynamic_import", lineno, f"禁止导入 {target}")
        elif _matches_prefix(target, ("importlib",)):
            self._add("dynamic_import", lineno, f"禁止导入动态导入模块 {target}")

    # -- 作用域与绑定 -------------------------------------------------------
    def _push_scope(self, initial: dict[str, str | None] | None = None) -> None:
        """压入新的作用域帧，可带入形参等初始遮蔽绑定。"""
        self.scopes.append(dict(initial or {}))

    def _pop_scope(self) -> None:
        """弹出当前作用域帧。"""
        self.scopes.pop()

    def _bind(self, name: str, target: str | None) -> None:
        """在当前作用域登记本地名到规范化目标的绑定（`None` 表示非受控遮蔽）。"""
        self.scopes[-1][name] = target

    def _lookup(self, name: str) -> str | None:
        """由内向外解析名字绑定，未绑定时回落到内建红线名字判定。"""
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return BUILTIN_REDLINE_TARGETS.get(name)

    def _resolve_expr(self, expr: ast.expr) -> str | None:
        """把 `Name` 或嵌套 `Attribute` 展开为规范化点分目标（无法解析返回 `None`）。"""
        if isinstance(expr, ast.Name):
            return self._lookup(expr.id)
        if isinstance(expr, ast.Attribute):
            base = self._resolve_expr(expr.value)
            return f"{base}.{expr.attr}" if base else None
        return None

    def _bind_target(self, target: ast.expr, resolved: str | None) -> None:
        """把赋值目标中的简单名字绑定到给定规范化目标，复合目标按遮蔽处理。"""
        if isinstance(target, ast.Name):
            self._bind(target.id, resolved)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._bind_target(element, None)
        elif isinstance(target, ast.Starred):
            self._bind_target(target.value, None)
        else:
            self.visit(target)

    def _visit_branch_bodies(self, *bodies: list[ast.stmt]) -> None:
        """在各分支的作用域快照副本上访问语句体，并把受控绑定（非遮蔽）并回外层。

        做什么：
            每个分支都从进入控制流前的作用域副本开始访问，分支结束后把该分支内新增的
            非 `None` 绑定合并回外层，遮蔽型绑定（`None`）不合并。

        原因（`S1-AC-01.1`）：
            分支内的 `import sys as s` 需对后续代码可见（避免漏报），
            而分支内的 `print = ...` 不能反过来遮蔽外层内建红线（避免漏检）。
        """
        saved = dict(self.scopes[-1])
        merged = dict(saved)
        for body in bodies:
            self.scopes[-1] = dict(saved)
            for stmt in body:
                self.visit(stmt)
            for name, value in self.scopes[-1].items():
                if value is not None:
                    merged[name] = value
        self.scopes[-1] = merged

    # -- 作用域节点 ---------------------------------------------------------
    def visit_Module(self, node: ast.Module) -> None:
        """访问模块体（模块级作用域即初始栈帧）。"""
        for stmt in node.body:
            self.visit(stmt)

    def _visit_function_like(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> None:
        """访问函数定义：装饰器与默认值在外层求值，函数体进入独立作用域。"""
        self._bind(node.name, None)
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in (*node.args.defaults, *node.args.kw_defaults):
            if default is not None:
                self.visit(default)
        self._push_scope({name: None for name in _iter_argument_names(node.args)})
        for stmt in node.body:
            self.visit(stmt)
        self._pop_scope()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """访问同步函数定义。"""
        self._visit_function_like(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """访问异步函数定义（`async def` 方法与函数同样纳入作用域追踪）。"""
        self._visit_function_like(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        """访问 lambda：形参与函数体进入独立作用域。"""
        self._push_scope({name: None for name in _iter_argument_names(node.args)})
        self.visit(node.body)
        self._pop_scope()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """访问类定义：装饰器与基类在外层求值，类体进入独立作用域。"""
        self._bind(node.name, None)
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        for keyword in node.keywords:
            self.visit(keyword.value)
        self._push_scope()
        for stmt in node.body:
            self.visit(stmt)
        self._pop_scope()

    # -- 控制流节点（分支隔离） ---------------------------------------------
    def visit_If(self, node: ast.If) -> None:
        """访问条件语句：测试表达式在外层求值，各分支体在作用域快照上访问。"""
        self.visit(node.test)
        self._visit_branch_bodies(node.body, node.orelse)

    def visit_Try(self, node: ast.Try) -> None:
        """访问 try 语句：各分支体在作用域快照上访问，覆盖条件导入等常见形态。"""
        self._visit_branch_bodies(
            node.body,
            node.orelse,
            node.finalbody,
            *[handler.body for handler in node.handlers],
        )

    def visit_With(self, node: ast.With) -> None:
        """访问 with 语句：上下文表达式在外层求值，`as` 目标按遮蔽绑定。"""
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self._bind_target(item.optional_vars, None)
        self._visit_branch_bodies(node.body)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        """访问 async with 语句：与 `with` 同构处理。"""
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self._bind_target(item.optional_vars, None)
        self._visit_branch_bodies(node.body)

    def visit_For(self, node: ast.For) -> None:
        """访问 for 循环：迭代表达式在外层求值，循环变量按遮蔽绑定。"""
        self.visit(node.iter)
        self._bind_target(node.target, None)
        self._visit_branch_bodies(node.body, node.orelse)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        """访问 async for 循环：与 `for` 同构处理。"""
        self.visit(node.iter)
        self._bind_target(node.target, None)
        self._visit_branch_bodies(node.body, node.orelse)

    def visit_While(self, node: ast.While) -> None:
        """访问 while 循环：测试表达式在外层求值，循环体在作用域快照上访问。"""
        self.visit(node.test)
        self._visit_branch_bodies(node.body, node.orelse)

    def visit_Match(self, node: ast.Match) -> None:
        """访问 match 语句：主体在外层求值，各 case 体在作用域快照上访问。"""
        self.visit(node.subject)
        self._visit_branch_bodies(*[case.body for case in node.cases])

    # -- 赋值与表达式 -------------------------------------------------------
    def visit_Assign(self, node: ast.Assign) -> None:
        """访问赋值：右值先求值（可能命中内建红线读取），再登记目标名绑定。"""
        self.visit(node.value)
        resolved = self._resolve_expr(node.value)
        for target in node.targets:
            self._bind_target(target, resolved)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        """访问带注解赋值（含仅注解无值的形态）。"""
        if node.value is None:
            self._bind_target(node.target, None)
            return
        self.visit(node.value)
        self._bind_target(node.target, self._resolve_expr(node.value))

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        """访问增量赋值：右值求值后目标按遮蔽处理（原绑定结果不可静态确定）。"""
        self.visit(node.value)
        self._bind_target(node.target, None)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        """访问海象运算符：右值求值后目标按遮蔽处理。"""
        self.visit(node.value)
        self._bind_target(node.target, None)

    def visit_Import(self, node: ast.Import) -> None:
        """访问模块导入：登记别名绑定并检查导入目标红线。"""
        for alias in node.names:
            root = alias.name.split(".", 1)[0]
            local_name = alias.asname or root
            self._bind(local_name, alias.name if alias.asname else root)
            self.import_targets.append((node.lineno, alias.name))
            self._check_import_target(node.lineno, alias.name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """访问 from 导入：按源文件所属包解构相对导入并登记别名绑定。"""
        targets, violations = _resolve_import_targets(
            self.rel_name,
            node,
            self.package_parts,
        )
        self.findings["forbidden_import"].extend(violations)
        for target in targets:
            self.import_targets.append((node.lineno, target))
            self._check_import_target(node.lineno, target)

        base = _resolve_relative_module(node, self.package_parts)
        if base is None:
            return
        for alias in node.names:
            if alias.name == "*":
                continue
            self._bind(alias.asname or alias.name, f"{base}.{alias.name}")

    def visit_Name(self, node: ast.Name) -> None:
        """检查名字读取是否命中内建红线（`print` / `__import__` / `importlib.*` 别名）。"""
        if not isinstance(node.ctx, ast.Load):
            return
        resolved = self._lookup(node.id)
        if resolved == "builtins.print":
            self._add("output_redline", node.lineno, f"禁止引用 builtins.print（绑定名 {node.id}）")
        elif resolved == "builtins.__import__":
            self._add(
                "dynamic_import",
                node.lineno,
                f"禁止引用 builtins.__import__（绑定名 {node.id}）",
            )
        elif resolved is not None and _matches_prefix(resolved, ("importlib",)):
            self._add(
                "dynamic_import",
                node.lineno,
                f"禁止引用动态导入符号 {resolved}（绑定名 {node.id}）",
            )

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """检查属性访问是否命中 `sys.stdout` / `builtins.print` / `importlib.*` 红线。"""
        resolved = self._resolve_expr(node)
        flagged = True
        if resolved is not None and _matches_prefix(resolved, OUTPUT_STDOUT_PREFIXES):
            self._add("output_redline", node.lineno, f"禁止访问 {resolved}")
        elif resolved == "builtins.print":
            self._add("output_redline", node.lineno, "禁止引用 builtins.print")
        elif resolved == "builtins.__import__":
            self._add("dynamic_import", node.lineno, "禁止引用 builtins.__import__")
        elif resolved is not None and _matches_prefix(resolved, ("importlib",)):
            self._add("dynamic_import", node.lineno, f"禁止引用动态导入符号 {resolved}")
        else:
            flagged = False
        if not flagged:
            self.visit(node.value)

    def visit_Call(self, node: ast.Call) -> None:
        """检查调用目标是否命中 `print` / `__import__` / `importlib.*` 动态导入红线。"""
        callee = self._resolve_expr(node.func)
        flagged = False
        if callee == "builtins.print":
            self._add("output_redline", node.lineno, f"禁止调用 {callee}()")
            flagged = True
        elif callee == "builtins.__import__":
            self._add("dynamic_import", node.lineno, f"禁止使用动态导入 {callee}()")
            flagged = True
        elif callee is not None and _matches_prefix(callee, ("importlib",)):
            self._add("dynamic_import", node.lineno, f"禁止使用动态导入 {callee}()")
            flagged = True
        if not flagged:
            self.visit(node.func)
        for argument in node.args:
            self.visit(argument)
        for keyword in node.keywords:
            self.visit(keyword.value)

    def visit_Constant(self, node: ast.Constant) -> None:
        """检查字符串常量片段是否命中禁令字面量令牌。"""
        if isinstance(node.value, str):
            self._check_literal(node.lineno, node.value)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        """对可静态求值的 f-string 整体求值后检查禁令字面量，并继续检查常量片段。"""
        evaluated = _static_str_value(node)
        if evaluated is not None:
            self._check_literal(node.lineno, evaluated)
        for value in node.values:
            self.visit(value)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        """对字符串常量加法拼接整体求值后检查禁令字面量，并继续遍历子表达式。"""
        if isinstance(node.op, ast.Add):
            evaluated = _static_str_value(node)
            if evaluated is not None:
                self._check_literal(node.lineno, evaluated)
        self.visit(node.left)
        self.visit(node.right)


# =============================================================================
# 四、 单文件静态审计
# =============================================================================


def _collect_file_findings(
    file_path: Path,
    rel_name: str,
    tree: ast.Module | None = None,
) -> tuple[int, dict[str, list[str]], list[tuple[int, str]]]:
    """对单个 `game_adapter` 源码文件执行禁导、动态导入、输出红线与字面量审计。

    做什么：
        1. 校验模块级与全部公开符号（含嵌套类、`async def`、条件块内定义）的中文 docstring；
        2. 由相对文件键推导完整模块名与所属包，交给作用域栈访问器逐层追踪绑定并拦截
           直接/别名形式的 `print`、`__import__`、`importlib.*`、`sys.stdout` 与 `sys.__stdout__`；
        3. 归一化全部导入目标，命中禁导前缀记入 `forbidden_import`；
        4. 扫描全部字符串常量、可静态求值的 f-string 与字符串拼接，命中禁令令牌记入
           `forbidden_literal`。

    返回：
        `(公开符号计数, 按检查项分桶的违规消息, [(行号, 归一化导入目标)])`；
        第三条返回值供上层统一执行层间依赖与环路审计。
    """
    findings: dict[str, list[str]] = {key: [] for key, _ in AUDIT_CHECKS}
    display_prefix = f"game_adapter/{rel_name}"

    if tree is None:
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    findings["docstring_coverage"].extend(
        _collect_public_docstring_violations(tree, display_prefix=display_prefix)
    )
    public_symbols = sum(1 for _ in _iter_public_symbols(tree))

    _, package_parts = _module_identity(rel_name)
    visitor = _RedlineVisitor(
        display_prefix,
        findings,
        rel_name=rel_name,
        package_parts=package_parts,
    )
    visitor.visit(tree)

    for key, messages in findings.items():
        findings[key] = list(dict.fromkeys(messages))

    return public_symbols, findings, visitor.import_targets


# =============================================================================
# 五、 包级静态审计入口
# =============================================================================


def _layer_of(rel_name: str) -> int | None:
    """返回源文件所属层级编号（`0/1/2`），`__init__.py` 或未登记文件返回 `None`。"""
    if rel_name in LAYER_0_MODULES:
        return 0
    if rel_name in LAYER_1_MODULES:
        return 1
    if rel_name in LAYER_2_MODULES:
        return 2
    return None


def _audit_game_adapter_ast(
    adapter_dir: Path | None = None,
    *,
    check_runner_docstring: bool = True,
) -> tuple[int, int, list[str]]:
    """静态 AST 审计 `orchestrator/game_adapter/` 全部源码与本运行器脚本。

    做什么：
        1. 逐文件执行禁导红线、动态导入、输出红线、禁令字面量与中文 docstring 审计；
        2. 执行层间登记完整性、Layer 0 零 `PIL`/零上层依赖、`config.py` 零低层传输依赖、
           Layer 1 零 Layer 2 依赖与仅渲染模块可直接导入 `PIL` 校验；
        3. 以包内模块导入图执行 `DFS` 环路检测，环数必须为 `0`；
        4. 可选核验本运行器自身模块级与全部公开符号的中文 docstring 覆盖率。

    参数：
        adapter_dir: 待审计的源码目录；默认审计仓库 `GAME_ADAPTER_DIR`，
            也支持传入任意临时目录供反例验证复用。
        check_runner_docstring: 是否同时核验本运行器脚本的中文 docstring。

    返回：
        `(passed_checks, failed_checks, violation_messages)`，其中检查项计数以
        `AUDIT_CHECKS` 各分桶为单位（另含可选的运行器 docstring 分桶）。
    """
    enabled_checks: tuple[tuple[str, str], ...] = (
        (RUNNER_DOCSTRING_CHECK, *AUDIT_CHECKS) if check_runner_docstring else AUDIT_CHECKS
    )
    findings: dict[str, list[str]] = {key: [] for key, _ in enabled_checks}

    if check_runner_docstring:
        runner_tree = ast.parse(
            RUNNER_PATH.read_text(encoding="utf-8"),
            filename=str(RUNNER_PATH),
        )
        findings["runner_docstring"].extend(
            _collect_public_docstring_violations(
                runner_tree,
                display_prefix=f"tests/{RUNNER_PATH.name}",
            )
        )

    target_dir = adapter_dir if adapter_dir is not None else GAME_ADAPTER_DIR
    if not target_dir.is_dir():
        return 0, len(enabled_checks), [f"缺少 game_adapter 子包目录: {target_dir}"]

    source_files = sorted(target_dir.rglob("*.py"))
    if not source_files:
        return 0, len(enabled_checks), [f"game_adapter 子包目录内无任何 .py 源码: {target_dir}"]

    module_index: dict[str, str] = {}
    for file_path in source_files:
        rel_name = file_path.relative_to(target_dir).as_posix()
        module_name, _ = _module_identity(rel_name)
        module_index[module_name] = rel_name

    graph: dict[str, set[str]] = {rel_name: set() for rel_name in module_index.values()}
    init_reexports: dict[str, set[str]] = {}
    init_tree = None
    if INIT_MODULE_NAME in graph:
        init_path = target_dir / INIT_MODULE_NAME
        init_tree = ast.parse(init_path.read_text(encoding="utf-8"), filename=str(init_path))
        init_reexports = _collect_init_reexports(init_tree, module_index)

    for file_path in source_files:
        rel_name = file_path.relative_to(target_dir).as_posix()
        _, file_findings, import_targets = _collect_file_findings(
            file_path, rel_name, init_tree if rel_name == INIT_MODULE_NAME else None,
        )
        for key, messages in file_findings.items():
            findings[key].extend(messages)

        layer = _layer_of(rel_name)
        if layer is None and rel_name != INIT_MODULE_NAME:
            findings["layer_registration"].append(
                f"game_adapter/{rel_name}:1 未在 LAYER_0/1/2 任一登记表中声明，禁止漏审"
            )

        for lineno, target in import_targets:
            root = _target_root(target)
            displayed = f"game_adapter/{rel_name}:{lineno}"

            if rel_name == CONFIG_MODULE_NAME and root in CONFIG_FORBIDDEN_IMPORT_ROOTS:
                findings["config_low_level"].append(
                    f"{displayed} config.py 禁止导入低层传输依赖 {target}"
                )

            if layer == 0:
                if root == PIL_ROOT_MODULE:
                    findings["layer0_purity"].append(
                        f"{displayed} Layer 0 禁止导入图像处理依赖 {target}"
                    )
            elif layer == 1:
                if root == PIL_ROOT_MODULE and rel_name not in PIL_ALLOWED_MODULES:
                    findings["layer1_isolation"].append(
                        f"{displayed} Layer 1 禁止导入图像处理依赖 {target}（仅 map_renderer.py 允许）"
                    )
            direct = _resolve_intra_package_module(target, module_index)
            dependencies = {direct} if direct is not None else set()
            if direct == INIT_MODULE_NAME and rel_name != INIT_MODULE_NAME:
                # 精确子模块优先，仅展开包入口直接暴露的符号。
                package, _, symbol = target.rpartition(".")
                if package == GAME_ADAPTER_PACKAGE_DOTTED and symbol in init_reexports:
                    dependencies = init_reexports[symbol]
            for dependency in sorted(dependencies):
                if dependency != rel_name:
                    graph[rel_name].add(dependency)
                if layer == 0 and (
                    dependency in LAYER_1_MODULES or dependency in LAYER_2_MODULES
                ):
                    findings["layer0_purity"].append(
                        f"{displayed} Layer 0 禁止依赖上层模块 {dependency}"
                    )
                elif layer == 1 and dependency in LAYER_2_MODULES:
                    findings["layer1_isolation"].append(
                        f"{displayed} Layer 1 禁止依赖 Layer 2 模块 {dependency}"
                    )

            if rel_name == INIT_MODULE_NAME and root == PIL_ROOT_MODULE:
                findings["init_no_pil"].append(
                    f"{displayed} __init__.py 禁止导入 {target}"
                )

    for dependency in sorted(graph):
        graph.setdefault(dependency, set())

    for cycle in _detect_import_cycles(graph):
        findings["cycle_free"].append(f"game_adapter 包内导入图检测到环路: {cycle}")

    violations: list[str] = []
    passed = 0
    failed = 0
    for key, _label in enabled_checks:
        messages = findings.get(key, [])
        if messages:
            failed += 1
            violations.extend(messages)
        else:
            passed += 1

    return passed, failed, violations


# =============================================================================
# 六、 阶段 1：静态审计与干净子进程探针
# =============================================================================


def _build_probe_source(module: str, banned: tuple[str, ...]) -> str:
    """拼装单个模块的干净子进程导入探针源码。

    做什么：
        在全新解释器中仅导入 `module`，随后扫描 `sys.modules`，一旦命中任一禁用模块
        （精确匹配或子模块）即打印命中清单并以退出码 `1` 结束，否则打印 `OK`。

    原因（`S1-AC-01.4`）：
        探针内严禁使用 `assert`，否则 `PYTHONOPTIMIZE=1`（`python -O`）会移除断言而静默失效；
        显式 `if leaked: ... sys.exit(1)` 在优化模式下同样严格生效。
    """
    return (
        "import importlib, sys\n"
        f"importlib.import_module({module!r})\n"
        f"banned = {banned!r}\n"
        "leaked = sorted(\n"
        "    name\n"
        "    for name in sys.modules\n"
        "    if any(name == b or name.startswith(b + '.') for b in banned)\n"
        ")\n"
        "if leaked:\n"
        "    print('LEAKED=' + ','.join(leaked))\n"
        "    sys.exit(1)\n"
        "print('OK')\n"
    )


def _run_clean_subprocess_probe(
    module: str, banned_modules: tuple[str, ...], *, optimize: bool = False,
) -> tuple[bool, str]:
    """在独立干净子进程中导入单个目标模块并核验 `sys.modules` 零命中禁用模块。

    做什么：
        以 `sys.executable` 启动全新解释器，`PYTHONPATH` 指向仓库 `src/`，仅导入 `module`
        后检查 `sys.modules` 中不存在任何禁用模块或其子模块。显式设置优化级别，
        避免父进程的 `PYTHONOPTIMIZE` 让普通模式也在优化状态下运行。

    原因（`S1-AC-01.4`）：
        同进程 `sys.modules` 会受既有导入污染，且多个目标共用同一解释器会互相污染；
        只有每个目标各自一个全新子进程才能证明“导入即零急切加载”。
    """
    env = _utf8_env()
    env["PYTHONPATH"] = str(SRC_DIR)
    if optimize:
        env["PYTHONOPTIMIZE"] = "1"
    else:
        env.pop("PYTHONOPTIMIZE", None)
    proc = subprocess.run(
        [sys.executable, "-c", _build_probe_source(module, banned_modules)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    ok = proc.returncode == 0 and "OK" in proc.stdout
    detail = (
        f"{module} 禁导包命中数 0（{len(banned_modules)} 项禁用清单）"
        if ok
        else f"{module}: {proc.stderr.strip() or proc.stdout.strip() or f'exit={proc.returncode}'}"
    )
    return ok, detail


def _run_stage1_static_and_subprocess_audit() -> tuple[int, int]:
    """阶段 1：执行零 `fakes/` 核验、静态 AST 红线审计与干净子进程零急切加载验证。

    返回：
        `(passed_count, failed_count)`。
    """
    print("—— 阶段 1：M4-Pkg1 静态 AST 红线、中文 docstring 与零急切加载审计 ——")
    passed = 0
    failed = 0

    def _record(label: str, ok: bool, detail: str = "") -> None:
        """登记并打印阶段 1 单个检查项的结果，同步累计通过/失败计数。"""
        nonlocal passed, failed
        if ok:
            passed += 1
            suffix = f"（{detail}）" if detail else ""
            print(f"  [通过] {label}{suffix}")
        else:
            failed += 1
            suffix = f"：{detail}" if detail else ""
            print(f"  [失败] {label}{suffix}")

    # 1. 零共享 fakes/ 禁令核验
    fakes_dir = M4_TESTS_DIR / "fakes"
    _record(
        "零共享 tests/m4/fakes/ 目录禁令（AC-01）",
        not fakes_dir.exists(),
        "未发现违禁目录" if not fakes_dir.exists() else f"存在违禁目录: {fakes_dir}",
    )

    # 2. 静态 AST 红线、层间单向依赖、环路与 100% 中文 docstring 审计
    audit_passed, audit_failed, violations = _audit_game_adapter_ast()
    print(
        f"  · AST 审计分项：通过 {audit_passed} 项，失败 {audit_failed} 项"
        f"（审计目录 {GAME_ADAPTER_DIR}）"
    )
    _record(
        "game_adapter 静态 AST 红线 / 层间单向依赖 / 100% 中文 docstring 审计"
        "（S2-AC-01 / S2-AC-09）",
        audit_failed == 0 and not violations,
        f"审计 {len(list(GAME_ADAPTER_DIR.rglob('*.py')))} 个源码文件，零违规"
        if audit_failed == 0 and not violations
        else "; ".join(violations),
    )

    # 3. 每个目标和优化级别单独启动解释器，逐项保留失败诊断。
    for module in CORE_EAGER_PROBE_MODULES:
        for optimize in (False, True):
            mode = "PYTHONOPTIMIZE=1" if optimize else "普通模式"
            ok, detail = _run_clean_subprocess_probe(
                module, CORE_EAGER_BANNED_MODULES, optimize=optimize,
            )
            _record(f"核心包零急切加载核验（S2-AC-01.3，{mode}）", ok, detail)

    # 4. 只导入包入口，不访问会主动加载 PIL 的渲染符号。
    adapter_ok, adapter_detail = _run_clean_subprocess_probe(
        GAME_ADAPTER_PACKAGE_DOTTED,
        (*FORBIDDEN_IMPORT_PREFIXES, PIL_ROOT_MODULE),
    )
    _record(
        "干净子进程 game_adapter 导入隔离核验（S1-AC-01.4）",
        adapter_ok,
        adapter_detail,
    )

    return passed, failed


# =============================================================================
# 七、 阶段 2：pytest 单元测试套件
# =============================================================================


def _discover_game_adapter_tests() -> list[Path]:
    """按固定优先顺序发现已就绪的 `tests/m4/game_adapter/test_*.py` 测试文件。"""
    if not GAME_ADAPTER_TESTS_DIR.is_dir():
        return []

    ordered: list[Path] = []
    seen: set[Path] = set()
    for name in ORDERED_GAME_ADAPTER_TEST_NAMES:
        candidate = GAME_ADAPTER_TESTS_DIR / name
        if candidate.is_file():
            ordered.append(candidate)
            seen.add(candidate.resolve())

    for extra in sorted(GAME_ADAPTER_TESTS_DIR.glob("test_*.py")):
        if extra.is_file() and extra.resolve() not in seen:
            ordered.append(extra)
            seen.add(extra.resolve())
    return ordered


def _run_stage2_pytest(
    filter_expr: str | None,
    extra_args: list[str],
    strict_all: bool,
) -> tuple[int, float]:
    """阶段 2：在 `.venv` 中运行 `tests/m4/game_adapter/` 单元测试套件。

    做什么：
        按 `ORDERED_GAME_ADAPTER_TEST_NAMES` 优先顺序收集测试文件并调用 `pytest -v`；
        `--strict-all` 追加 `-W error` 将告警升级为错误；`filter_expr` 透传为 `-k`。

    返回：
        `(exit_code, elapsed_sec)`；无测试文件或 pytest 退出码 `5`（零匹配用例）
        一律归一化为退出码 `1`，严禁静默返回 `0`；退出码 `4`（CLI 用法错误）原样返回，
        由主入口映射为退出码 `2` 并跳过阶段 3 回归（`S1-AC-01` / `S1-AC-08.2`）。
    """
    print("\n—— 阶段 2：M4-Pkg1 game_adapter pytest 单元测试套件 ——")
    present_files = _discover_game_adapter_tests()
    collected = {path.name for path in present_files}
    pending = [name for name in ORDERED_GAME_ADAPTER_TEST_NAMES if name not in collected]
    print(f"  · 已收集文件数：{len(present_files)}（{', '.join(p.name for p in present_files)}）")
    if pending:
        print(f"  · 待后续阶段落地（未计入测试）：{', '.join(pending)}")
    if not present_files:
        print(
            f"  [错误] 未在 {GAME_ADAPTER_TESTS_DIR} 发现任何 test_*.py 测试文件，"
            "按零匹配用例归一化返回退出码 1",
            file=sys.stderr,
        )
        return 1, 0.0

    cmd = [sys.executable, "-m", "pytest", *(str(p) for p in present_files), "-v"]
    if strict_all:
        cmd.extend(["-W", "error"])
    if filter_expr:
        cmd.extend(["-k", filter_expr])
    if extra_args:
        cmd.extend(extra_args)

    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=_utf8_env())
    elapsed = time.perf_counter() - t0

    code = proc.returncode
    if code == 5:
        print(
            "  [错误] pytest 退出码 5（未匹配任何用例），归一化返回退出码 1",
            file=sys.stderr,
        )
        code = 1
    elif code == 4:
        print(
            "  [错误] pytest 退出码 4（CLI 用法错误），将由主入口映射为退出码 2 "
            "并跳过阶段 3 回归",
            file=sys.stderr,
        )
    return code, elapsed


# =============================================================================
# 八、 阶段 3：上游全量回归联动
# =============================================================================


def _run_stage3_regression() -> tuple[int, float]:
    """可选阶段 3：依次以独立子进程执行六套上游回归验收脚本。

    返回：
        `(worst_exit_code, elapsed_sec)`；任一脚本非零即记录并向上返回非零退出码。
    """
    print("\n—— 阶段 3（可选）：上游全量历史回归（M2 / M3 / M4-P1 / M4-P2 / M4-C0 / M4-Pkg4） ——")
    t0 = time.perf_counter()
    worst_code = 0

    for label, script_path, extra_flags in REGRESSION_RUNNERS:
        print(f"\n>>> 启动上游回归：{label} ({script_path.name})")
        if not script_path.is_file():
            print(f"  [错误] 回归脚本不存在: {script_path}", file=sys.stderr)
            worst_code = worst_code or 2
            continue

        proc = subprocess.run(
            [sys.executable, str(script_path), *extra_flags],
            cwd=str(PROJECT_ROOT),
            env=_utf8_env(),
        )
        tag = "通过" if proc.returncode == 0 else "失败"
        print(f"<<< 上游回归 {label} [{tag}]（exit={proc.returncode}）")
        if proc.returncode != 0:
            worst_code = worst_code or 1

    return worst_code, time.perf_counter() - t0


# =============================================================================
# 九、 CLI 编排主入口
# =============================================================================


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并按阶段编排 `M4-Pkg1` 验收流程。

    做什么：
        1. 若当前解释器不属于 `Civ5AgentBridge/.venv`，以子进程重新拉起 `.venv` Python
           执行本脚本并透传参数与退出码；重入时设置一次性标记 `M4PKG1_RUNNER_REEXEC=1`，
           若已带标记却仍不在目标虚拟环境，打印清晰错误并直接返回 `2`，杜绝无限递归；
        2. 解析 `--filter/-k`、`--strict-all`、`--with-regression`，其余参数原样透传 pytest；
        3. 依次执行阶段 1、阶段 2；阶段 1 失败立即短路返回 `1`，阶段 2 退出码 `4` 直接
           跳过阶段 3 并返回 `2`，其余情况在 `--with-regression` 时追加阶段 3；
        4. 输出统一汇总报告并返回标准退出码 `0 / 1 / 2`。
    """
    _configure_stdio()

    if not _in_target_venv():
        if os.environ.get(REEXEC_ENV_FLAG) == "1":
            print(
                f"[错误] 已通过 {REEXEC_ENV_FLAG}=1 重新拉起，但仍未运行在目标虚拟环境 "
                f"{VENV_DIR}（当前 sys.prefix={sys.prefix}），已中止以避免无限递归",
                file=sys.stderr,
            )
            return 2
        venv_python = _find_venv_python()
        if venv_python is None:
            print(
                f"[错误] 未找到独立虚拟环境 {VENV_DIR}，请先创建并安装依赖：\n"
                f'  python -m venv "{VENV_DIR}"\n'
                f'  "{VENV_DIR / "Scripts" / "python.exe"}" -m pip install -e ".[dev]"',
                file=sys.stderr,
            )
            return 2
        reexec_cmd = [
            str(venv_python),
            str(RUNNER_PATH),
            *(argv if argv is not None else sys.argv[1:]),
        ]
        reexec_env = _utf8_env()
        reexec_env[REEXEC_ENV_FLAG] = "1"
        return subprocess.run(reexec_cmd, env=reexec_env).returncode

    parser = argparse.ArgumentParser(
        description="M4-Pkg1（游戏适配器子包 orchestrator/game_adapter）两阶段一键验收测试运行器",
    )
    parser.add_argument(
        "--filter",
        "-k",
        dest="filter_expr",
        default=None,
        help="透传给阶段 2 pytest -k 的用例过滤表达式（无匹配返回非零退出码）",
    )
    parser.add_argument(
        "--strict-all",
        action="store_true",
        default=False,
        help="启用严格模式（pytest -W error 告警转错）",
    )
    parser.add_argument(
        "--with-regression",
        action="store_true",
        default=False,
        help="可选连跑 M2 / M3 / M4-P1 / M4-P2 / M4-C0 / M4-Pkg4 上游全量回归脚本",
    )

    try:
        args, extra_args = parser.parse_known_args(argv)
    except SystemExit as exc:
        # `--help` 携带 0、参数错误携带 2，统一按 argparse 语义返回
        return exc.code if isinstance(exc.code, int) else 2

    print(f"M4-Pkg1 游戏适配器一键验收入口（Python: {sys.executable}）")

    s1_passed, s1_failed = _run_stage1_static_and_subprocess_audit()
    if s1_failed > 0:
        print("\n================ M4-Pkg1 验收汇总 ================")
        print(
            "  阶段 1（静态 AST 红线、中文 docstring 与零急切加载）："
            f"通过 {s1_passed} 项，失败 {s1_failed} 项"
        )
        print("  阶段 2（game_adapter pytest 套件）：已跳过（阶段 1 失败即短路）")
        print("  阶段 3（上游全量历史回归）：已跳过（阶段 1 失败即短路）")
        return 1

    s2_code, s2_elapsed = _run_stage2_pytest(args.filter_expr, extra_args, args.strict_all)

    s3_code: int | None = None
    s3_elapsed = 0.0
    if s2_code == 4:
        s3_note = "已跳过（阶段 2 pytest 用法错误 exit=4）"
    elif args.with_regression:
        s3_code, s3_elapsed = _run_stage3_regression()
        s3_note = f"exit={s3_code} ({s3_elapsed:.2f}s)"
    else:
        s3_note = "默认跳过（可加 --with-regression 启用）"

    print("\n================ M4-Pkg1 验收汇总 ================")
    print(
        "  阶段 1（静态 AST 红线、中文 docstring 与零急切加载）："
        f"通过 {s1_passed} 项，失败 {s1_failed} 项"
    )
    print(f"  阶段 2（game_adapter pytest 套件）：exit={s2_code} ({s2_elapsed:.2f}s)")
    print(f"  阶段 3（上游全量历史回归）：{s3_note}")

    if s2_code == 4:
        print("  [提示] pytest 退出码 4 属于 CLI 用法错误，优先映射为退出码 2")
        return 2
    if s1_failed > 0 or s2_code == 1 or (s3_code is not None and s3_code != 0):
        return 1
    if s2_code != 0:
        # pytest 中断（2/3）或解释器级异常归入 CLI/环境错误
        return 2
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[异常] M4-Pkg1 测试运行器内部错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
