"""M4-C0（前置契约与环境基线）环境依赖、AST 零耦合与零急切加载自动化测试套件。

模块职责：
    覆盖 `M4-C0验收要求.md` 中与工程基线、静态架构隔离及运行态零急切加载相关的核心条款：
    - `AC-01`：`pyproject.toml` 依赖声明（保留既有依赖 + 增补 `langgraph`/`langgraph-checkpoint-sqlite`/`pillow>=11.0`）、
      `pytest.testpaths` 扩展与 `.venv` 核心第三方库可导入性；
    - `AC-02`：静态 AST 审计 `schemas/{orchestrator,jev,events}.py` 与 `orchestrator/{__init__,ports}.py`
      的零循环依赖、封版隔离、`TYPE_CHECKING` 隔离、零 `print()`、零 `sys.stdout` 与零 I/O/环境变量读取；
    - `AC-03`：零共享 `tests/m4/fakes/` 禁令、顶层包 `civ5_agent_console.__all__` 零泄露与干净子进程零急切加载；
    - `AC-10`：已存在 `M4-C0` 源码文件的模块级中文 docstring 基线核验。

设计说明：
    本测试文件按 `M4-C0` 完整交付白名单编写，兼容 `S1` ~ `S4` 增量推进：
    对当前已存在的目标文件强制执行全量红线审计，后续阶段新增文件落盘后将自动纳入检查。
"""

from __future__ import annotations

import ast
import importlib
import os
import subprocess
import sys
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_FILE = PROJECT_ROOT / "pyproject.toml"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
SCHEMAS_DIR = SRC_ROOT / "schemas"
ORCHESTRATOR_DIR = SRC_ROOT / "orchestrator"
M4_TESTS_DIR = PROJECT_ROOT / "tests" / "m4"

M4C0_SCHEMA_FILES: tuple[str, ...] = ("orchestrator.py", "jev.py", "events.py")
M4C0_ORCHESTRATOR_FILES: tuple[str, ...] = ("__init__.py", "ports.py")

REQUIRED_BASE_DEPENDENCIES: tuple[str, ...] = (
    "mcp>=2.0",
    "pydantic>=2.10",
    "anyio>=4.0",
    "openai>=1.60",
    "httpx>=0.27",
)
REQUIRED_M4_DEPENDENCIES: tuple[str, ...] = (
    "langgraph",
    "langgraph-checkpoint-sqlite",
    "pillow>=11.0",
)

SCHEMA_FORBIDDEN_ROOTS: frozenset[str] = frozenset(
    {
        "mcp",
        "sqlite3",
        "asyncio",
        "httpx",
        "anyio",
        "openai",
        "langgraph",
        "PIL",
        "textual",
        "tests",
    }
)
SCHEMA_FORBIDDEN_INTERNAL_PREFIXES: tuple[str, ...] = (
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.llm_gateway",
    "civ5_agent_console.orchestrator",
    "civ5_agent_console.cli_console",
)

PORT_FORBIDDEN_SUBPACKAGE_PREFIXES: tuple[str, ...] = (
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.llm_gateway",
    "civ5_agent_console.orchestrator.foundation",
    "civ5_agent_console.orchestrator.game_adapter",
    "civ5_agent_console.orchestrator.agent_graph",
    "civ5_agent_console.orchestrator.control_plane",
    "civ5_agent_console.cli_console",
)
PORT_FORBIDDEN_UI_OR_RUNTIME_ROOTS: frozenset[str] = frozenset(
    {
        "textual",
        "fastapi",
        "flask",
        "django",
        "streamlit",
        "gradio",
        "tests",
        "mcp",
        "openai",
        "httpx",
        "PIL",
        "aiosqlite",
    }
)

EAGER_IMPORT_BANNED_MODULES: tuple[str, ...] = (
    "langgraph",
    "aiosqlite",
    "mcp",
    "openai",
    "httpx",
    "PIL",
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.llm_gateway",
)

FORBIDDEN_PATH_IO_ATTRS: frozenset[str] = frozenset(
    {"read_text", "read_bytes", "write_text", "write_bytes", "open"}
)


def _is_type_checking_guard(test_node: ast.AST) -> bool:
    """判断 `if` 条件是否为 `TYPE_CHECKING` 或 `typing.TYPE_CHECKING`。

    原因：
        `orchestrator/ports.py` 允许在 `if TYPE_CHECKING:` 块内引用 `langgraph` 类型，
        必须精确识别该守卫以区分静态类型导入与运行期急切导入。
    """
    if isinstance(test_node, ast.Name) and test_node.id == "TYPE_CHECKING":
        return True
    if (
        isinstance(test_node, ast.Attribute)
        and isinstance(test_node.value, ast.Name)
        and test_node.value.id == "typing"
        and test_node.attr == "TYPE_CHECKING"
    ):
        return True
    return False


def _collect_type_checking_import_node_ids(tree: ast.AST) -> set[int]:
    """收集位于 `if TYPE_CHECKING:` 分支体内的所有导入节点 ID。

    原因：
        确保只有真正在类型检查分支内的 `langgraph` 导入才能被放行，
        `else:` 分支或顶层运行期导入一律禁止。
    """
    node_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and _is_type_checking_guard(node.test):
            for stmt in node.body:
                for sub in ast.walk(stmt):
                    if isinstance(sub, (ast.Import, ast.ImportFrom)):
                        node_ids.add(id(sub))
    return node_ids


def _is_sys_stdout_access(node: ast.AST) -> bool:
    """判断 AST 节点是否为 `sys.stdout` 属性访问。

    原因：
        防止在共享契约或端口层直接写标准输出，避免污染 MCP stdio 通道或终端日志流。
    """
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
        and node.attr == "stdout"
    )


def _matches_prefix(module_name: str, prefixes: tuple[str, ...]) -> bool:
    """判断模块全名是否精确匹配或属于给定前缀列表中的任一子包。"""
    return any(
        module_name == prefix or module_name.startswith(f"{prefix}.")
        for prefix in prefixes
    )


def _is_allowed_schema_import(module_name: str, imported_names: list[str] | None = None) -> bool:
    """判断 `schemas/{orchestrator,jev,events}.py` 中的绝对导入是否符合 `AC-02` 白名单。

    原因：
        共享 DTO 层只能依赖 Python 标准库、`pydantic` 及同包 `schemas.*`，
        防止任何运行态实现、框架或跨层子包反向耦合进契约层。
    """
    root = module_name.split(".")[0]
    if root in SCHEMA_FORBIDDEN_ROOTS:
        return False
    if _matches_prefix(module_name, SCHEMA_FORBIDDEN_INTERNAL_PREFIXES):
        return False
    if module_name == "civ5_agent_console.schemas" or module_name.startswith(
        "civ5_agent_console.schemas."
    ):
        return True
    if module_name == "civ5_agent_console" and imported_names is not None:
        return all(name == "schemas" for name in imported_names)
    return root == "pydantic" or root in sys.stdlib_module_names


def _audit_schema_module_ast(file_path: Path) -> list[str]:
    """静态 AST 审计单个 M4 共享 DTO 模块（`schemas/{orchestrator,jev,events}.py`）。

    做什么：
        检查模块级 docstring、零 `print()`、零 `sys.stdout`、零环境变量/磁盘 I/O 调用，
        并校验全部导入严格落入标准库、`pydantic` 与同包 `schemas.*` 白名单。
    """
    violations: list[str] = []
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))

    if not ast.get_docstring(tree):
        violations.append(f"{file_path.name}:1 缺少模块级中文 docstring")

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in {"print", "open"}:
                violations.append(f"{file_path.name}:{node.lineno} 禁止调用 {node.func.id}()")
            elif isinstance(node.func, ast.Attribute):
                if (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "os"
                    and node.func.attr == "getenv"
                ):
                    violations.append(f"{file_path.name}:{node.lineno} 禁止读取环境变量 os.getenv()")
                elif node.func.attr in FORBIDDEN_PATH_IO_ATTRS:
                    violations.append(
                        f"{file_path.name}:{node.lineno} 禁止在 DTO 层执行文件 I/O ({node.func.attr})"
                    )
        elif _is_sys_stdout_access(node):
            violations.append(f"{file_path.name}:{node.lineno} 禁止访问 sys.stdout")
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
            and node.attr == "environ"
        ):
            violations.append(f"{file_path.name}:{node.lineno} 禁止读取环境变量 os.environ")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if not _is_allowed_schema_import(alias.name):
                    violations.append(f"{file_path.name}:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                if node.level > 1:
                    violations.append(
                        f"{file_path.name}:{node.lineno} 禁止跨父包相对导入 (level={node.level})"
                    )
                continue
            mod_name = node.module or ""
            names = [alias.name for alias in node.names]
            if not _is_allowed_schema_import(mod_name, imported_names=names):
                violations.append(
                    f"{file_path.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}"
                )

    return violations


def _is_allowed_port_runtime_import(
    file_name: str,
    module_name: str,
    imported_names: list[str] | None = None,
) -> bool:
    """判断 `orchestrator/{__init__,ports}.py` 中的运行期绝对导入是否合规。

    原因：
        端口层与包入口只允许依赖标准库与 `civ5_agent_console.schemas.*`
        （以及 `__init__.py` 导入 `civ5_agent_console.orchestrator.ports`），
        严禁在运行期加载 `langgraph` 或任何下游实现包。
    """
    root = module_name.split(".")[0]
    if root == "langgraph" or root in PORT_FORBIDDEN_UI_OR_RUNTIME_ROOTS:
        return False
    if _matches_prefix(module_name, PORT_FORBIDDEN_SUBPACKAGE_PREFIXES):
        return False
    if module_name == "civ5_agent_console.schemas" or module_name.startswith(
        "civ5_agent_console.schemas."
    ):
        return True
    if file_name == "__init__.py" and module_name == "civ5_agent_console.orchestrator.ports":
        return True
    if module_name == "civ5_agent_console" and imported_names is not None:
        return all(name == "schemas" for name in imported_names)
    return root in sys.stdlib_module_names


def _audit_orchestrator_port_module_ast(file_path: Path) -> list[str]:
    """静态 AST 审计 `orchestrator/__init__.py` 与 `orchestrator/ports.py`。

    做什么：
        校验模块级 docstring、零 `print()`、零 `sys.stdout`，
        强制 `langgraph.*` 仅出现在 `if TYPE_CHECKING:` 块内，
        且严禁导入封版子包、编排器运行态子包或任何 UI/Web 框架。
    """
    violations: list[str] = []
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    type_checking_ids = _collect_type_checking_import_node_ids(tree)

    if not ast.get_docstring(tree):
        violations.append(f"{file_path.name}:1 缺少模块级中文 docstring")

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "print"
        ):
            violations.append(f"{file_path.name}:{node.lineno} 禁止调用 print()")
        elif _is_sys_stdout_access(node):
            violations.append(f"{file_path.name}:{node.lineno} 禁止访问 sys.stdout")
        elif isinstance(node, ast.Import):
            in_tc = id(node) in type_checking_ids
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root == "langgraph":
                    if not in_tc:
                        violations.append(
                            f"{file_path.name}:{node.lineno} langgraph 导入必须位于 if TYPE_CHECKING: 块内 ({alias.name})"
                        )
                    continue
                if not _is_allowed_port_runtime_import(file_path.name, alias.name):
                    violations.append(f"{file_path.name}:{node.lineno} 禁止导入 {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            in_tc = id(node) in type_checking_ids
            if node.level > 0:
                if file_path.name == "__init__.py" and node.level == 1 and node.module == "ports":
                    continue
                violations.append(
                    f"{file_path.name}:{node.lineno} 禁止非白名单相对导入 (level={node.level}, module={node.module})"
                )
                continue
            mod_name = node.module or ""
            names = [alias.name for alias in node.names]
            root = mod_name.split(".")[0] if mod_name else ""
            if root == "langgraph":
                if not in_tc:
                    violations.append(
                        f"{file_path.name}:{node.lineno} langgraph 导入必须位于 if TYPE_CHECKING: 块内 ({mod_name})"
                    )
                continue
            if not _is_allowed_port_runtime_import(file_path.name, mod_name, imported_names=names):
                violations.append(
                    f"{file_path.name}:{node.lineno} 禁止从 {mod_name} 导入 {names}"
                )

    return violations


def test_pyproject_declares_m4_dependencies_and_testpaths() -> None:
    """AC-01：核验 `pyproject.toml` 保留既有依赖、增补 M4 核心依赖并扩展 `pytest.testpaths`。"""
    assert PYPROJECT_FILE.is_file(), f"缺少工程配置文件: {PYPROJECT_FILE}"
    data = tomllib.loads(PYPROJECT_FILE.read_text(encoding="utf-8"))

    dependencies = data.get("project", {}).get("dependencies", [])
    for dep in REQUIRED_BASE_DEPENDENCIES:
        assert dep in dependencies, f"既有核心依赖被删减或变更: 缺少 {dep} ({dependencies})"
    for dep in REQUIRED_M4_DEPENDENCIES:
        assert dep in dependencies, f"缺少 M4-C0 核心依赖声明: {dep} ({dependencies})"

    pytest_opts = data.get("tool", {}).get("pytest", {}).get("ini_options", {})
    assert pytest_opts.get("testpaths") == ["tests/m2", "tests/m3", "tests/m4"]
    assert pytest_opts.get("asyncio_mode") == "auto"
    assert pytest_opts.get("asyncio_default_fixture_loop_scope") == "function"


def test_m4c0_core_dependencies_importable() -> None:
    """AC-01：核验 `.venv` 中 Python >= 3.14 及 `langgraph` / `AsyncSqliteSaver` / `PIL.Image` 均可导入。"""
    assert sys.version_info >= (3, 14), f"要求 Python >= 3.14，当前为 {sys.version}"

    graph_mod = importlib.import_module("langgraph.graph")
    assert hasattr(graph_mod, "StateGraph"), "langgraph.graph 缺少 StateGraph"

    types_mod = importlib.import_module("langgraph.types")
    assert hasattr(types_mod, "interrupt"), "langgraph.types 缺少 interrupt"
    assert hasattr(types_mod, "Command"), "langgraph.types 缺少 Command"

    sqlite_aio_mod = importlib.import_module("langgraph.checkpoint.sqlite.aio")
    assert hasattr(sqlite_aio_mod, "AsyncSqliteSaver"), (
        "langgraph.checkpoint.sqlite.aio 缺少 AsyncSqliteSaver"
    )

    pil_image_mod = importlib.import_module("PIL.Image")
    assert hasattr(pil_image_mod, "open"), "PIL.Image 缺少 open"


def test_no_shared_m4_fakes_directory() -> None:
    """AC-03：核验仓库不存在 `tests/m4/fakes/` 跨子包共享测试替身库。"""
    fakes_dir = M4_TESTS_DIR / "fakes"
    assert not fakes_dir.exists(), f"违反决策 2 禁令：不允许存在跨子包共享目录 {fakes_dir}"


def test_top_level_package_all_and_no_orchestrator_leak() -> None:
    """AC-03：核验顶层包 `civ5_agent_console.__all__` 严格为 `['__version__']` 且不泄露 `orchestrator`。"""
    top_pkg = importlib.import_module("civ5_agent_console")
    assert top_pkg.__all__ == ["__version__"]
    assert "orchestrator" not in top_pkg.__all__


def test_clean_subprocess_zero_eager_import() -> None:
    """AC-03：核验干净子进程导入顶层包、`schemas`、`orchestrator`（及已存在的 `ports`）零急切加载重依赖。"""
    import_targets = [
        "civ5_agent_console",
        "civ5_agent_console.schemas",
        "civ5_agent_console.orchestrator",
    ]
    if (ORCHESTRATOR_DIR / "ports.py").is_file():
        import_targets.append("civ5_agent_console.orchestrator.ports")

    probe_code = (
        "import importlib, sys\n"
        f"targets = {import_targets!r}\n"
        f"banned = {EAGER_IMPORT_BANNED_MODULES!r}\n"
        "for mod_name in targets:\n"
        "    importlib.import_module(mod_name)\n"
        "top_pkg = sys.modules['civ5_agent_console']\n"
        "assert top_pkg.__all__ == ['__version__'], f'top_all={top_pkg.__all__}'\n"
        "leaked = [\n"
        "    loaded for loaded in sys.modules\n"
        "    if any(loaded == b or loaded.startswith(b + '.') for b in banned)\n"
        "]\n"
        "assert not leaked, f'leaked={sorted(leaked)}'\n"
        "print('OK')\n"
    )

    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0 and "OK" in proc.stdout, (
        f"干净子进程零急切加载检查失败:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_m4c0_schemas_and_orchestrator_static_ast_isolation() -> None:
    """AC-02 / AC-10：静态 AST 审计已存在的 M4-C0 契约与端口源码文件。"""
    orchestrator_init = ORCHESTRATOR_DIR / "__init__.py"
    assert orchestrator_init.is_file(), f"缺少编排器包骨架文件: {orchestrator_init}"

    violations: list[str] = []

    for rel_name in M4C0_SCHEMA_FILES:
        file_path = SCHEMAS_DIR / rel_name
        if file_path.is_file():
            violations.extend(_audit_schema_module_ast(file_path))

    for rel_name in M4C0_ORCHESTRATOR_FILES:
        file_path = ORCHESTRATOR_DIR / rel_name
        if file_path.is_file():
            violations.extend(_audit_orchestrator_port_module_ast(file_path))

    assert not violations, "检测到违反 M4-C0 静态 AST 隔离红线:\n" + "\n".join(violations)
