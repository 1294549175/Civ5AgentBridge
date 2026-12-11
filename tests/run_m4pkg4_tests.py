# -*- coding: utf-8 -*-
"""M4-Pkg4（基础支撑子包 `orchestrator/foundation`）多阶段一键验收测试运行器。

做什么：
    自动定位并切入仓库独立虚拟环境 `Civ5AgentBridge/.venv`，默认 100% 离线依次执行：
    1. 阶段 1（静态 AST 红线审计、100% 中文 docstring 覆盖与干净子进程零急切加载验证）：
       - 核验仓库不存在违禁共享替身目录 `tests/m4/fakes/`；
       - 静态 AST 扫描 `src/civ5_agent_console/orchestrator/foundation/*.py`（含 `__init__.py`），
         核验禁止导入（含直接导入、相对导入与 `__import__`/`importlib` 动态导入）、
         禁止 `print()`/`sys.stdout`、零《文明 5》硬编码游戏规则耦合；
       - 核验 `foundation/*.py` 模块级与全部公开类/函数/方法 100% 具备有效中文 docstring，
         且本验收运行器 `tests/run_m4pkg4_tests.py` 具备模块级中文 docstring；
       - 干净子进程执行零急切加载探针，核验导入顶层包、`orchestrator`、`orchestrator.ports`
         及 `orchestrator.foundation` 时不急切加载违禁重依赖；
    2. 阶段 2（`tests/m4/foundation/` 全量 pytest 单元测试套件）：
       按固定顺序执行已就绪的 `tests/m4/foundation/test_*.py`（支持 `-k / --filter` 与 `--strict-all`
       的 `-W error` 严格告警转错模式，无匹配用例返回非零退出码）；
    3. 可选阶段 3（仅显式传入 `--with-regression` 时启用）：
       依次以独立子进程执行 `run_m2_tests.py`、`run_m3_tests.py`、`run_m4p1_tests.py`、
       `run_m4p2_tests.py`、`run_m4c0_tests.py --strict-all` 验证上游零回归。

运行方式（在任意目录均可，支持自动切入 `.venv`）：
    python Civ5AgentBridge/tests/run_m4pkg4_tests.py
    python Civ5AgentBridge/tests/run_m4pkg4_tests.py --strict-all
    python Civ5AgentBridge/tests/run_m4pkg4_tests.py -k "MediaAssetStore"
    python Civ5AgentBridge/tests/run_m4pkg4_tests.py --with-regression

退出码：
    0 = 所选全部检查与测试通过
    1 = 存在静态审计失败、测试用例失败或 `-k` 无匹配用例
    2 = `.venv` 缺失、必需测试文件缺失或运行器自身异常
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
import re
import subprocess
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = PROJECT_ROOT / ".venv"
TESTS_DIR = PROJECT_ROOT / "tests"
M4_TESTS_DIR = TESTS_DIR / "m4"
FOUNDATION_TESTS_DIR = M4_TESTS_DIR / "foundation"
SRC_ROOT = PROJECT_ROOT / "src" / "civ5_agent_console"
FOUNDATION_DIR = SRC_ROOT / "orchestrator" / "foundation"
RUNNER_PATH = Path(__file__).resolve()

# 固定有序的 M4-Pkg4 核心测试文件清单（按 S1 ~ S4 渐进落地）
ORDERED_FOUNDATION_TEST_NAMES: tuple[str, ...] = (
    "test_media_asset_store.py",
    "test_handoff_store.py",
    "test_trajectory_logger.py",
    "test_model_factory.py",
)

# 已落地 foundation 业务实现模块与配对单元测试文件映射
FOUNDATION_MODULE_TO_TEST_FILE: tuple[tuple[str, str], ...] = (
    ("media_asset_store.py", "test_media_asset_store.py"),
    ("handoff_store.py", "test_handoff_store.py"),
    ("trajectory_logger.py", "test_trajectory_logger.py"),
    ("model_factory.py", "test_model_factory.py"),
)

# foundation 包路径段（用于精确解析相对导入目标）
FOUNDATION_PACKAGE_PARTS: tuple[str, ...] = (
    "civ5_agent_console",
    "orchestrator",
    "foundation",
)

# foundation 允许导入的外部根模块白名单（Python 标准库不含 importlib，外加 pydantic）
FOUNDATION_ALLOWED_EXTERNAL_ROOTS: frozenset[str] = frozenset(
    (sys.stdlib_module_names - {"importlib"}) | {"pydantic"}
)

# foundation 默认允许导入的内部模块前缀白名单（不含 llm_gateway，后者仅 model_factory.py 例外放行）
FOUNDATION_BASE_ALLOWED_INTERNAL_PREFIXES: tuple[str, ...] = (
    "civ5_agent_console.schemas",
    "civ5_agent_console.orchestrator.ports",
    "civ5_agent_console.orchestrator.foundation",
)

# 可选上游零回归联动运行器清单
REGRESSION_RUNNERS: tuple[tuple[str, Path, tuple[str, ...]], ...] = (
    ("M2 (Schemas + MCP Server)", TESTS_DIR / "run_m2_tests.py", ()),
    ("M3 (LLM Gateway)", TESTS_DIR / "run_m3_tests.py", ()),
    ("M4-P1 (Path Preview)", TESTS_DIR / "run_m4p1_tests.py", ()),
    ("M4-P2 (Multimodal & Dual-Track Tools)", TESTS_DIR / "run_m4p2_tests.py", ()),
    ("M4-C0 (Contracts & Env Baseline)", TESTS_DIR / "run_m4c0_tests.py", ("--strict-all",)),
)

# 全包严格禁止导入的第三方/外部根模块
FOUNDATION_FORBIDDEN_ROOTS: frozenset[str] = frozenset(
    {
        "mcp",
        "langgraph",
        "PIL",
        "textual",
        "fastapi",
        "flask",
        "django",
        "streamlit",
        "gradio",
        "tests",
        "openai",
        "httpx",
        "aiosqlite",
        "anyio",
        "importlib",
    }
)

# 全包严格禁止导入的内部模块前缀（不含 llm_gateway，后者按文件区分）
FOUNDATION_ALWAYS_FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.cli_console",
    "civ5_agent_console.orchestrator.game_adapter",
    "civ5_agent_console.orchestrator.agent_graph",
    "civ5_agent_console.orchestrator.control_plane",
)

# 除 model_factory.py 外禁止导入的 llm_gateway 前缀
LLM_GATEWAY_PREFIX: tuple[str, ...] = ("civ5_agent_console.llm_gateway",)

# 零《文明 5》硬编码规则耦合关键词检查集合（M4-R08）
CIV5_RULE_COUPLING_TOKENS: tuple[str, ...] = (
    "UNIT_WARRIOR",
    "UNIT_ARCHER",
    "UNIT_SETTLER",
    "UNIT_WORKER",
    "TERRAIN_HILL",
    "FEATURE_FOREST",
    "FEATURE_JUNGLE",
    "COMBAT_STRENGTH",
    "FLANKING_BONUS",
    "PROMOTION_SHOCK",
)

# 干净子进程零急切加载禁用模块集合（核心包）
CORE_EAGER_BANNED_MODULES: tuple[str, ...] = (
    "langgraph",
    "aiosqlite",
    "mcp",
    "openai",
    "httpx",
    "PIL",
    "textual",
    "civ5_agent_console.mcp_server",
    "civ5_agent_console.llm_gateway",
)

# 中文字符匹配正则
_CJK_CHAR_PATTERN: re.Pattern[str] = re.compile(r"[\u4e00-\u9fff]")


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


def _utf8_env() -> dict[str, str]:
    """返回确保子进程使用 UTF-8 I/O 的环境变量副本。"""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _has_chinese_docstring(node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """判断 AST 节点是否具备包含有效中文字符的 docstring。"""
    doc = ast.get_docstring(node)
    return bool(doc and _CJK_CHAR_PATTERN.search(doc))


def _matches_prefix(mod_name: str, prefixes: tuple[str, ...]) -> bool:
    """判断模块名是否精确匹配或属于任一前缀子包。"""
    return any(mod_name == prefix or mod_name.startswith(f"{prefix}.") for prefix in prefixes)


def _collect_import_aliases(tree: ast.AST) -> dict[str, str]:
    """收集模块与符号的导入别名映射表（本地绑定名 -> 规范化全限定路径）。

    做什么：
        遍历 `ast.Import` 与 `ast.ImportFrom`（含相对导入），记录模块别名与符号别名，
        覆盖 `import builtins as b`、`from builtins import print as p, __import__ as imp`、
        `import sys as s`、`from sys import stdout as out, __stdout__ as raw_out`、
        `import importlib as il`、`from importlib import import_module as im` 等全部变体。

    原因（AC-02.1）：
        防止通过模块/符号别名绕过对 `print`、`__import__`、`importlib.*` 与 `sys.stdout`
        的静态 AST 红线拦截。
    """
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    root = alias.name.split(".")[0]
                    aliases[root] = root
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                up_steps = node.level - 1
                if up_steps >= len(FOUNDATION_PACKAGE_PARTS):
                    continue
                base_parts = FOUNDATION_PACKAGE_PARTS[: len(FOUNDATION_PACKAGE_PARTS) - up_steps]
                full_module = (
                    ".".join((*base_parts, node.module)) if node.module else ".".join(base_parts)
                )
            else:
                full_module = node.module or ""
                if not full_module:
                    continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                local_name = alias.asname or alias.name
                aliases[local_name] = f"{full_module}.{alias.name}"
    return aliases


def _resolve_dotted_expr(expr: ast.expr, import_aliases: dict[str, str]) -> str | None:
    """将 `ast.Name` 或嵌套 `ast.Attribute` 按导入别名映射展开为规范化点分路径。"""
    parts: list[str] = []
    current: ast.expr = expr
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    root_resolved = import_aliases.get(current.id, current.id)
    parts.append(root_resolved)
    parts.reverse()
    return ".".join(parts)


def _find_civ5_rule_tokens(text: str, *, case_insensitive: bool = False) -> list[str]:
    """检查字符串常量或标识符名称是否命中《文明 5》硬编码规则耦合禁用词（M4-R08）。"""
    haystack = text.upper() if case_insensitive else text
    return [token for token in CIV5_RULE_COUPLING_TOKENS if token in haystack]


def _resolve_import_targets(
    rel_name: str,
    node: ast.Import | ast.ImportFrom,
) -> tuple[list[str], list[str]]:
    """将绝对导入与相对导入 AST 节点统一展开为规范化导入目标列表并检查层级越界。

    做什么：
        1. 对 `ast.Import` 提取全部 `alias.name`；
        2. 对 `ast.ImportFrom` 按 `FOUNDATION_PACKAGE_PARTS` 与 `node.level` 解析父包基准路径
           （层级超界时直接记录违规），并将 `node.names` 逐项展开为完整候选路径
           （例如 `from civ5_agent_console import llm_gateway` -> `'civ5_agent_console.llm_gateway'`，
           `from .. import game_adapter` -> `'civ5_agent_console.orchestrator.game_adapter'`）。

    原因（AC-02.1）：
        仅检查 `node.module` 会被通过父包导入子包或相对导入绕过；展开 `node.names` 后配合白名单与黑名单
        双重审计可彻底封堵全部导入绕过路径。
    """
    targets: list[str] = []
    violations: list[str] = []

    if isinstance(node, ast.Import):
        for alias in node.names:
            targets.append(alias.name)
        return targets, violations

    if node.level > 0:
        up_steps = node.level - 1
        if up_steps >= len(FOUNDATION_PACKAGE_PARTS):
            violations.append(
                f"foundation/{rel_name}:{node.lineno} 相对导入层级越界（level={node.level}）"
            )
            return targets, violations
        base_parts = FOUNDATION_PACKAGE_PARTS[: len(FOUNDATION_PACKAGE_PARTS) - up_steps]
        full_module = ".".join((*base_parts, node.module)) if node.module else ".".join(base_parts)
    else:
        full_module = node.module or ""
        if not full_module:
            violations.append(f"foundation/{rel_name}:{node.lineno} 检测到空模块路径的 from 导入")
            return targets, violations

    for alias in node.names:
        if alias.name == "*":
            targets.append(full_module)
        else:
            targets.append(f"{full_module}.{alias.name}")
    return targets, violations


def _is_allowed_foundation_import(
    target: str,
    *,
    allow_llm_gateway: bool,
    is_init_file: bool,
) -> bool:
    """对归一化导入目标执行白名单与黑名单双重依赖红线校验（AC-02.1）。

    做什么：
        1. 黑名单拦截：拒绝 `FOUNDATION_FORBIDDEN_ROOTS`、`builtins.print`/`builtins.__import__`、
           `FOUNDATION_ALWAYS_FORBIDDEN_PREFIXES` 及非 `model_factory.py` 的 `llm_gateway`；
        2. 白名单校验：
           - `__init__.py` 仅允许 `__future__`、`typing` 及同包 `civ5_agent_console.orchestrator.foundation.*`；
           - 其余模块内部仅允许 `FOUNDATION_BASE_ALLOWED_INTERNAL_PREFIXES`（`model_factory.py` 额外允许
             `civ5_agent_console.llm_gateway`），外部仅允许 `FOUNDATION_ALLOWED_EXTERNAL_ROOTS`。
    """
    root = target.split(".")[0]
    if root in FOUNDATION_FORBIDDEN_ROOTS:
        return False
    if target in {"builtins.print", "builtins.__import__", "sys.stdout", "sys.__stdout__"}:
        return False

    forbidden_prefixes = (
        FOUNDATION_ALWAYS_FORBIDDEN_PREFIXES
        if allow_llm_gateway
        else (*FOUNDATION_ALWAYS_FORBIDDEN_PREFIXES, *LLM_GATEWAY_PREFIX)
    )
    if _matches_prefix(target, forbidden_prefixes):
        return False

    if is_init_file:
        if root in {"__future__", "typing"}:
            return True
        return _matches_prefix(target, ("civ5_agent_console.orchestrator.foundation",))

    if root == "civ5_agent_console":
        allowed_internal = (
            (*FOUNDATION_BASE_ALLOWED_INTERNAL_PREFIXES, *LLM_GATEWAY_PREFIX)
            if allow_llm_gateway
            else FOUNDATION_BASE_ALLOWED_INTERNAL_PREFIXES
        )
        return _matches_prefix(target, allowed_internal)

    return root in FOUNDATION_ALLOWED_EXTERNAL_ROOTS


def _audit_foundation_file_ast(
    file_path: Path,
    *,
    rel_name: str | None = None,
    allow_llm_gateway: bool | None = None,
    is_init_file: bool | None = None,
) -> tuple[int, list[str]]:
    """对单个 `orchestrator/foundation/*.py` 源码文件执行静态 AST 红线与中文 docstring 审计。

    做什么：
        1. 校验模块级及全部公开类/方法/函数的中文 docstring 覆盖率；
        2. 收集全文件模块与符号导入别名映射表，拦截直接或经由别名触发的 `print`、`__import__`、
           `importlib.*`、`sys.stdout`/`sys.__stdout__` 调用或属性访问；
        3. 校验绝对与相对导入的白名单/黑名单边界；
        4. 同时扫描字符串常量与全部标识符（变量、函数/异步函数、类、属性与参数名），
           确保零《文明 5》硬编码游戏规则耦合。

    返回：
        `(checked_public_symbols, violation_messages)`。
    """
    violations: list[str] = []
    public_symbols = 0

    resolved_rel_name = rel_name if rel_name is not None else file_path.name
    resolved_allow_llm_gateway = (
        allow_llm_gateway if allow_llm_gateway is not None else resolved_rel_name == "model_factory.py"
    )
    resolved_is_init_file = (
        is_init_file if is_init_file is not None else resolved_rel_name == "__init__.py"
    )

    source_text = file_path.read_text(encoding="utf-8")
    tree = ast.parse(source_text, filename=str(file_path))

    # 模块级中文 docstring 检查
    if not _has_chinese_docstring(tree):
        violations.append(f"foundation/{resolved_rel_name}:1 缺少模块级中文 docstring")

    # 公开类、公开方法、公开函数 100% 中文 docstring 检查（AC-09.2）
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef) and not stmt.name.startswith("_"):
            public_symbols += 1
            if not _has_chinese_docstring(stmt):
                violations.append(
                    f"foundation/{resolved_rel_name}:{stmt.lineno} 公开类 {stmt.name} 缺少中文 docstring"
                )
            for member in stmt.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not member.name.startswith("_") or member.name == "__init__":
                        public_symbols += 1
                        if not _has_chinese_docstring(member):
                            violations.append(
                                f"foundation/{resolved_rel_name}:{member.lineno} 公开方法 {stmt.name}.{member.name} 缺少中文 docstring"
                            )
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and not stmt.name.startswith("_"):
            public_symbols += 1
            if not _has_chinese_docstring(stmt):
                violations.append(
                    f"foundation/{resolved_rel_name}:{stmt.lineno} 公开函数 {stmt.name} 缺少中文 docstring"
                )

    import_aliases = _collect_import_aliases(tree)
    call_func_ids: set[int] = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}

    # 遍历全树检查导入红线、动态导入、print/stdout（含别名）与游戏规则耦合（常量+标识符）
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            callee = _resolve_dotted_expr(node.func, import_aliases)
            if callee in {"print", "builtins.print"}:
                violations.append(
                    f"foundation/{resolved_rel_name}:{node.lineno} 禁止调用 {callee}()"
                )
            elif callee in {"__import__", "builtins.__import__"}:
                violations.append(
                    f"foundation/{resolved_rel_name}:{node.lineno} 禁止使用动态导入 {callee}()"
                )
            elif callee is not None and _matches_prefix(callee, ("importlib",)):
                violations.append(
                    f"foundation/{resolved_rel_name}:{node.lineno} 禁止使用动态导入 {callee}()"
                )
        elif isinstance(node, ast.Attribute):
            attr_target = _resolve_dotted_expr(node, import_aliases)
            if attr_target in {"sys.stdout", "sys.__stdout__"}:
                violations.append(
                    f"foundation/{resolved_rel_name}:{node.lineno} 禁止访问 {attr_target}"
                )
            elif id(node) not in call_func_ids:
                if attr_target in {"builtins.print", "builtins.__import__"}:
                    violations.append(
                        f"foundation/{resolved_rel_name}:{node.lineno} 禁止引用 {attr_target}"
                    )
                elif attr_target is not None and _matches_prefix(attr_target, ("importlib",)):
                    violations.append(
                        f"foundation/{resolved_rel_name}:{node.lineno} 禁止引用动态导入符号 {attr_target}"
                    )
        elif isinstance(node, ast.Name):
            resolved_name = import_aliases.get(node.id)
            if resolved_name in {"sys.stdout", "sys.__stdout__"}:
                violations.append(
                    f"foundation/{resolved_rel_name}:{node.lineno} 禁止访问 {resolved_name}（通过别名 {node.id}）"
                )
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            resolved_targets, parse_violations = _resolve_import_targets(resolved_rel_name, node)
            violations.extend(parse_violations)
            for target in resolved_targets:
                if not _is_allowed_foundation_import(
                    target,
                    allow_llm_gateway=resolved_allow_llm_gateway,
                    is_init_file=resolved_is_init_file,
                ):
                    violations.append(
                        f"foundation/{resolved_rel_name}:{node.lineno} 禁止导入 {target}"
                    )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            for token in _find_civ5_rule_tokens(node.value):
                violations.append(
                    f"foundation/{resolved_rel_name}:{node.lineno} 检测到疑似文明5规则硬编码常量 {token}"
                )

        # 独立扫描标识符名称（变量、函数/异步函数、类、属性、参数名）防止数值常量或标识符耦合规则
        ident_name: str | None = None
        if isinstance(node, ast.Name):
            ident_name = node.id
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            ident_name = node.name
        elif isinstance(node, ast.Attribute):
            ident_name = node.attr
        elif isinstance(node, ast.arg):
            ident_name = node.arg

        if ident_name:
            for token in _find_civ5_rule_tokens(ident_name, case_insensitive=True):
                lineno = getattr(node, "lineno", 1)
                violations.append(
                    f"foundation/{resolved_rel_name}:{lineno} 检测到疑似文明5规则耦合标识符 {ident_name}（命中 {token}）"
                )

    return public_symbols, violations


def _audit_foundation_ast(
    foundation_dir: Path | None = None,
    *,
    check_runner_docstring: bool = True,
) -> tuple[int, int, list[str]]:
    """静态 AST 审计 `orchestrator/foundation/*.py` 与本运行器脚本。

    参数：
        foundation_dir: 待审计的源码目录；默认审计仓库 `FOUNDATION_DIR`，也支持传入临时目录供反例单测使用。
        check_runner_docstring: 是否同时核验本运行器脚本的模块级中文 docstring。

    返回：
        `(scanned_file_count, checked_public_symbols, violation_messages)`。
    """
    violations: list[str] = []
    scanned = 0
    public_symbols = 0

    # 1. 审计本运行器自身模块级中文 docstring（AC-09.1）
    if check_runner_docstring:
        runner_tree = ast.parse(RUNNER_PATH.read_text(encoding="utf-8"), filename=str(RUNNER_PATH))
        if not _has_chinese_docstring(runner_tree):
            violations.append(f"{RUNNER_PATH.name}:1 缺少模块级中文 docstring")

    target_dir = foundation_dir if foundation_dir is not None else FOUNDATION_DIR
    if not target_dir.is_dir():
        violations.append(f"缺少 foundation 子包目录: {target_dir}")
        return scanned, public_symbols, violations

    foundation_files = sorted(target_dir.glob("*.py"))
    if not foundation_files:
        violations.append(f"foundation 子包目录为空: {target_dir}")
        return scanned, public_symbols, violations

    for file_path in foundation_files:
        scanned += 1
        file_symbols, file_violations = _audit_foundation_file_ast(file_path)
        public_symbols += file_symbols
        violations.extend(file_violations)

    return scanned, public_symbols, violations


def _discover_foundation_tests() -> list[Path]:
    """按固定优先顺序发现已就绪的 `tests/m4/foundation/test_*.py` 测试文件。"""
    if not FOUNDATION_TESTS_DIR.is_dir():
        return []

    ordered: list[Path] = []
    seen: set[Path] = set()
    for name in ORDERED_FOUNDATION_TEST_NAMES:
        candidate = FOUNDATION_TESTS_DIR / name
        if candidate.is_file():
            ordered.append(candidate)
            seen.add(candidate.resolve())

    for extra in sorted(FOUNDATION_TESTS_DIR.glob("test_*.py")):
        if extra.resolve() not in seen:
            ordered.append(extra)
            seen.add(extra.resolve())
    return ordered


def _run_stage1_static_and_subprocess_audit() -> tuple[int, int]:
    """阶段 1：执行零 `fakes/` 核验、静态 AST 红线/中文注释审计与干净子进程零急切加载验证。"""
    print("—— 阶段 1：M4-Pkg4 静态 AST 红线、中文 docstring 与零急切加载审计 ——")
    passed = 0
    failed = 0

    def _record(label: str, ok: bool, detail: str = "") -> None:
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
        "零共享 tests/m4/fakes/ 目录禁令（AC-02）",
        not fakes_dir.exists(),
        "未发现违禁目录" if not fakes_dir.exists() else f"存在违禁目录: {fakes_dir}",
    )

    # 2. 静态 AST 红线、禁止动态导入、零规则耦合与 100% 中文 docstring 审计
    scanned, public_symbols, violations = _audit_foundation_ast()
    _record(
        "foundation 静态 AST 红线与 100% 中文 docstring 审计（AC-02 / AC-09）",
        not violations,
        f"扫描 {scanned} 个源码文件、核验 {public_symbols} 个公开符号，零违规"
        if not violations
        else "; ".join(violations),
    )

    # 2.5 已落地 foundation 业务实现模块必须存在配对单元测试文件
    missing_pairs: list[str] = []
    matched_pairs: list[str] = []
    for module_name, test_name in FOUNDATION_MODULE_TO_TEST_FILE:
        if (FOUNDATION_DIR / module_name).is_file():
            if (FOUNDATION_TESTS_DIR / test_name).is_file():
                matched_pairs.append(f"{module_name} -> {test_name}")
            else:
                missing_pairs.append(f"{module_name} 缺少配对测试 {test_name}")
    _record(
        "已落地 foundation 模块与配对单元测试完整性核验",
        not missing_pairs and bool(matched_pairs),
        f"已就绪配对 {len(matched_pairs)} 组（{', '.join(matched_pairs)}）"
        if (not missing_pairs and matched_pairs)
        else (
            "; ".join(missing_pairs)
            if missing_pairs
            else "尚未发现任何已落地的 foundation 业务实现模块"
        ),
    )

    # 3. 干净子进程零急切加载探针（核心包）
    core_probe = (
        "import importlib, sys\n"
        "for m in ('civ5_agent_console', 'civ5_agent_console.orchestrator', 'civ5_agent_console.orchestrator.ports'):\n"
        "    importlib.import_module(m)\n"
        f"banned = {CORE_EAGER_BANNED_MODULES!r}\n"
        "leaked = [m for m in sys.modules if any(m == b or m.startswith(b + '.') for b in banned)]\n"
        "assert not leaked, f'leaked={sorted(leaked)}'\n"
        "print('OK')\n"
    )
    proc_core = subprocess.run(
        [sys.executable, "-c", core_probe],
        cwd=str(PROJECT_ROOT),
        env=_utf8_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    _record(
        "干净子进程核心包零急切加载核验（AC-02）",
        proc_core.returncode == 0 and "OK" in proc_core.stdout,
        "导入顶层/orchestrator/ports，sys.modules 零重依赖泄露"
        if proc_core.returncode == 0
        else (proc_core.stderr.strip() or proc_core.stdout.strip()),
    )

    # 4. 干净子进程 foundation 包导入探针
    has_model_factory = (FOUNDATION_DIR / "model_factory.py").is_file()
    foundation_banned: tuple[str, ...] = (
        ("langgraph", "aiosqlite", "mcp", "PIL", "textual", "civ5_agent_console.mcp_server")
        if has_model_factory
        else CORE_EAGER_BANNED_MODULES
    )
    foundation_probe = (
        "import importlib, sys\n"
        "importlib.import_module('civ5_agent_console.orchestrator.foundation')\n"
        f"banned = {foundation_banned!r}\n"
        "leaked = [m for m in sys.modules if any(m == b or m.startswith(b + '.') for b in banned)]\n"
        "assert not leaked, f'leaked={sorted(leaked)}'\n"
        "print('OK')\n"
    )
    proc_foundation = subprocess.run(
        [sys.executable, "-c", foundation_probe],
        cwd=str(PROJECT_ROOT),
        env=_utf8_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    _record(
        "干净子进程 foundation 导入隔离核验（AC-02）",
        proc_foundation.returncode == 0 and "OK" in proc_foundation.stdout,
        "导入 orchestrator.foundation，无违禁重依赖加载"
        if proc_foundation.returncode == 0
        else (proc_foundation.stderr.strip() or proc_foundation.stdout.strip()),
    )

    return passed, failed


def _run_stage2_pytest(
    filter_expr: str | None,
    extra_args: list[str],
    strict_all: bool,
) -> tuple[int, float]:
    """阶段 2：在 `.venv` 中运行 `tests/m4/foundation/` 单元测试套件。"""
    print("\n—— 阶段 2：M4-Pkg4 foundation pytest 单元测试套件 ——")
    present_files = _discover_foundation_tests()
    if not present_files:
        print(
            f"  [错误] 未在 {FOUNDATION_TESTS_DIR} 发现任何测试文件",
            file=sys.stderr,
        )
        return 2, 0.0

    cmd = [sys.executable, "-m", "pytest", *(str(p) for p in present_files), "-v"]
    if strict_all:
        cmd.extend(["-W", "error"])
    if filter_expr:
        cmd.extend(["-k", filter_expr])
    if extra_args:
        cmd.extend(extra_args)

    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=_utf8_env())
    return proc.returncode, time.perf_counter() - t0


def _run_stage3_regression() -> tuple[int, float]:
    """可选阶段 3：依次以独立子进程执行上游全量历史回归脚本。"""
    print("\n—— 阶段 3（可选）：上游全量历史回归（M2 / M3 / M4-P1 / M4-P2 / M4-C0） ——")
    t0 = time.perf_counter()
    worst_code = 0

    for label, script_path, extra_flags in REGRESSION_RUNNERS:
        print(f"\n>>> 启动上游回归：{label} ({script_path.name})")
        if not script_path.is_file():
            print(f"  [错误] 回归脚本不存在: {script_path}", file=sys.stderr)
            worst_code = max(worst_code, 2)
            continue

        proc = subprocess.run(
            [sys.executable, str(script_path), *extra_flags],
            cwd=str(PROJECT_ROOT),
            env=_utf8_env(),
        )
        tag = "通过" if proc.returncode == 0 else "失败"
        print(f"<<< 上游回归 {label} [{tag}]（exit={proc.returncode}）")
        if proc.returncode >= 2:
            worst_code = 2
        elif proc.returncode != 0 and worst_code == 0:
            worst_code = 1

    return worst_code, time.perf_counter() - t0


def main(argv: list[str] | None = None) -> int:
    """主入口：自动切入 `.venv` 并按阶段编排 `M4-Pkg4` 验收流程。"""
    _configure_stdio()

    if not _in_target_venv():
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
        return subprocess.run(reexec_cmd, env=_utf8_env()).returncode

    parser = argparse.ArgumentParser(
        description="M4-Pkg4（基础支撑子包 orchestrator/foundation）多阶段一键验收测试运行器",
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
        help="启用严格模式（pytest -W error 告警转错 + 全量已就绪 foundation 测试）",
    )
    parser.add_argument(
        "--with-regression",
        action="store_true",
        default=False,
        help="可选连跑 M2 / M3 / M4-P1 / M4-P2 / M4-C0 上游全量历史回归脚本",
    )
    args, extra_args = parser.parse_known_args(argv)

    print(f"M4-Pkg4 基础支撑子包一键验收入口（Python: {sys.executable}）")

    s1_passed, s1_failed = _run_stage1_static_and_subprocess_audit()
    s2_code, s2_elapsed = _run_stage2_pytest(args.filter_expr, extra_args, args.strict_all)

    s3_code = 0
    s3_elapsed = 0.0
    if args.with_regression:
        s3_code, s3_elapsed = _run_stage3_regression()

    print("\n================ M4-Pkg4 验收汇总 ================")
    print(f"  阶段 1（静态 AST 红线、中文注释与零急切加载）：通过 {s1_passed} 项，失败 {s1_failed} 项")
    print(f"  阶段 2（foundation pytest 套件）：exit={s2_code} ({s2_elapsed:.2f}s)")
    if args.with_regression:
        print(f"  阶段 3（上游全量历史回归）：exit={s3_code} ({s3_elapsed:.2f}s)")
    else:
        print("  阶段 3（上游全量历史回归）：默认跳过（可加 --with-regression 启用）")

    # pytest exit code 5 表示 -k 未匹配到任何用例，按非零失败退出码 1 返回
    if s2_code == 5:
        return 1
    if s2_code in (2, 3, 4) or s3_code >= 2:
        return 2
    if s1_failed > 0 or s2_code != 0 or s3_code != 0:
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[异常] M4-Pkg4 测试运行器内部错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
