#!/usr/bin/env python3
"""
M1-V2 WP-FIN 全量离线总验收与静态合规审计脚本。

职责：
  1. 顺序执行全部 11 套既有离线回归测试脚本（M1Sub1~M1Sub4、WP-0B、WP-A~WP-F），
     汇总退出码、耗时与用例通过统计（基线 184/184）；
  2. 对全量生产 Lua 文件执行零 `_G` 索引静态扫描（规避 Civ5 UI 沙箱 `_G == nil` 陷阱）；
  3. 校验 CAB_Dispatcher 的 57 项 RPC_HANDLERS、28 项 AI_TURN_READONLY_WHITELIST 与
     CAB_Executor_* 的 27 类 RegisterSettlementHandler 完整一致性；
  4. 校验 CAB_Config.ENABLE_ORACLE_EVAL_CHANNEL 默认为 false、Civ5AgentBridge.modinfo
     精确登记 26 个 import="1" 正斜杠 VFS 文件及双入口点（InGameUIAddin + DiplomacyUIAddin）；
  5. 校验 Civ5AgentBridge/mod/ 与 MODS/Civ5AgentBridge/ 全部 28/28 文件 SHA256 100% 一致。

用法：
  python Civ5AgentBridge/tests/run_m1v2_fin_acceptance.py
  python Civ5AgentBridge/tests/run_m1v2_fin_acceptance.py --json-report report.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET


TESTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = TESTS_DIR.parent
WORKSPACE_ROOT = PROJECT_ROOT.parent
MOD_SRC_DIR = PROJECT_ROOT / "mod"
MOD_LUA_DIR = MOD_SRC_DIR / "Lua"
MOD_DEPLOY_DIR = WORKSPACE_ROOT / "MODS" / "Civ5AgentBridge"

# 全部 12 套既有离线回归测试脚本（按自底向上演进顺序排列）
OFFLINE_SUITES: list[tuple[str, str]] = [
    ("M1Sub1", "run_m1sub1_tests.py"),
    ("M1Sub2", "run_m1sub2_tests.py"),
    ("M1Sub3", "run_m1sub3_tests.py"),
    ("M1Sub4", "run_m1sub4_tests.py"),
    ("WP-0B", "run_m1v2_wp0b_tests.py"),
    ("WP-A", "run_m1v2_wpa_tests.py"),
    ("WP-B", "run_m1v2_wpb_tests.py"),
    ("WP-C", "run_m1v2_wpc_tests.py"),
    ("WP-D", "run_m1v2_wpd_tests.py"),
    ("WP-E", "run_m1v2_wpe_tests.py"),
    ("WP-F", "run_m1v2_wpf_tests.py"),
    ("M4P1-M1", "run_m4p1_m1_tests.py"),
]

# M1-V2 + M4-P1 封板基线期望计数（第 58 项只读 IPC：preview_unit_path，默认限玩家活动回合）
EXPECTED_RPC_COUNT = 58
EXPECTED_WHITELIST_COUNT = 28
EXPECTED_SETTLEMENT_HANDLERS = 27
EXPECTED_VFS_FILES = 26
EXPECTED_CONFIG_KEYS = 13


def _configure_stdio() -> None:
    """将 Windows 控制台标准输出配置为 UTF-8，避免中文日志在 GBK 终端乱码。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _extract_summary_line(stdout_text: str) -> str:
    """
    从单套离线测试的标准输出中提取最具代表性的汇总行。

    输入：stdout_text（子进程 stdout 文本）
    输出：单行汇总摘要字符串
    """
    lines = [ln.strip() for ln in stdout_text.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if any(tok in ln for tok in ("PASS", "通过", "ALL", "总结", "SUMMARY", "==", "100%")):
            return ln
    return lines[-1] if lines else "(no output)"


def run_all_offline_suites(tests_dir: Path, python_exe: str) -> list[dict]:
    """
    顺序执行全部 11 套既有离线回归测试脚本并汇总结果。

    为什么：统一收集退出码与耗时，确保 M1-V2 全量改造对 V1 基线及各域零回归。
    输入：tests_dir（tests 目录路径）、python_exe（Python 解释器路径）
    输出：包含每套测试 name/script/returncode/duration_sec/summary 的字典列表
    """
    results: list[dict] = []
    for name, rel_script in OFFLINE_SUITES:
        script_path = tests_dir / rel_script
        t0 = time.perf_counter()
        if not script_path.is_file():
            results.append(
                {
                    "name": name,
                    "script": rel_script,
                    "returncode": -1,
                    "duration_sec": 0.0,
                    "summary": f"脚本不存在: {script_path}",
                }
            )
            continue

        proc = subprocess.run(
            [python_exe, str(script_path)],
            cwd=str(WORKSPACE_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        elapsed = time.perf_counter() - t0
        summary = _extract_summary_line(proc.stdout or proc.stderr)
        results.append(
            {
                "name": name,
                "script": rel_script,
                "returncode": proc.returncode,
                "duration_sec": round(elapsed, 2),
                "summary": summary,
                "stderr_tail": (proc.stderr or "").strip()[-400:] if proc.returncode != 0 else "",
            }
        )
    return results


def audit_no_global_table_indexing(mod_lua_dir: Path) -> list[str]:
    """
    扫描全部生产 Lua 脚本，检测是否存在禁止的 `_G` 访问。

    为什么：WP-0B 真机实测证实 Civ5 BNW UI Lua 沙箱屏蔽 `_G`（`_G == nil`），
            任何生产脚本索引 `_G` 均会导致真机运行时崩毁。
    输入：mod_lua_dir（Civ5AgentBridge/mod/Lua 目录路径）
    输出：违规记录列表（格式 `文件名:L行号: 代码片段`，空列表表示完全合规）
    """
    violations: list[str] = []
    pattern = re.compile(r"\b_G\b")
    for lua_file in sorted(mod_lua_dir.glob("*.lua")):
        lines = lua_file.read_text(encoding="utf-8").splitlines()
        in_long_comment = False
        for lineno, raw in enumerate(lines, 1):
            line = raw
            if in_long_comment:
                end_idx = line.find("]]")
                if end_idx == -1:
                    continue
                line = line[end_idx + 2 :]
                in_long_comment = False
            # 跳过长注释起始
            start_long = line.find("--[[")
            if start_long != -1:
                end_long = line.find("]]", start_long + 4)
                if end_long == -1:
                    line = line[:start_long]
                    in_long_comment = True
                else:
                    line = line[:start_long] + line[end_long + 2 :]
            # 剔除行尾单行注释
            comment_idx = line.find("--")
            if comment_idx != -1:
                line = line[:comment_idx]
            # 剔除双引号/单引号字符串字面量，防止误报日志文本
            code_only = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', line)
            if pattern.search(code_only):
                violations.append(f"{lua_file.name}:L{lineno}: {raw.strip()}")
    return violations


def audit_dispatcher_and_registry(mod_lua_dir: Path) -> dict:
    """
    校验调度层 RPC 路由、AI 回合白名单与执行层异步结算注册表的一致性。

    为什么：防止新增或重构 RPC 时出现白名单悬空、路由数量漂移或结算处理器漏注册。
    输入：mod_lua_dir（Civ5AgentBridge/mod/Lua 目录路径）
    输出：结构化审计结果字典（含各项计数与 errors 列表）
    """
    errors: list[str] = []
    disp_text = (mod_lua_dir / "CAB_Dispatcher.lua").read_text(encoding="utf-8")

    rpc_matches = re.findall(
        r'RPC_HANDLERS\["([^"]+)"\]\s*=|RPC_HANDLERS\.([a-z0-9_]+)\s*=',
        disp_text,
    )
    rpcs = [a or b for a, b in rpc_matches]
    rpc_set = set(rpcs)

    m_wl = re.search(r"local AI_TURN_READONLY_WHITELIST\s*=\s*\{(.*?)\n\}", disp_text, re.S)
    whitelist = re.findall(r"([a-z0-9_]+)\s*=\s*true", m_wl.group(1)) if m_wl else []
    wl_set = set(whitelist)

    missing_wl_in_rpc = sorted(wl_set - rpc_set)
    if len(rpcs) != len(rpc_set):
        errors.append(f"RPC_HANDLERS 存在重复定义: total={len(rpcs)}, unique={len(rpc_set)}")
    if len(rpc_set) != EXPECTED_RPC_COUNT:
        errors.append(f"RPC_HANDLERS 数量不匹配: 期望 {EXPECTED_RPC_COUNT}, 实际 {len(rpc_set)}")
    if len(wl_set) != EXPECTED_WHITELIST_COUNT:
        errors.append(
            f"AI_TURN_READONLY_WHITELIST 数量不匹配: 期望 {EXPECTED_WHITELIST_COUNT}, 实际 {len(wl_set)}"
        )
    if missing_wl_in_rpc:
        errors.append(f"AI 白名单存在未在 RPC_HANDLERS 注册的悬空方法: {missing_wl_in_rpc}")

    # 扫描全部 CAB_Executor_*.lua 中的 RegisterSettlementHandler 注册项
    handlers: list[str] = []
    for exec_file in sorted(mod_lua_dir.glob("CAB_Executor_*.lua")):
        txt = exec_file.read_text(encoding="utf-8")
        for m in re.finditer(r'RegisterSettlementHandler\(\s*"([^"]+)"', txt):
            handlers.append(m.group(1))
    handler_set = set(handlers)
    if len(handlers) != len(handler_set):
        errors.append(f"存在重复注册的 settlementKind: total={len(handlers)}, unique={len(handler_set)}")
    if len(handler_set) != EXPECTED_SETTLEMENT_HANDLERS:
        errors.append(
            f"RegisterSettlementHandler 数量不匹配: 期望 {EXPECTED_SETTLEMENT_HANDLERS}, 实际 {len(handler_set)}"
        )

    return {
        "rpc_count": len(rpc_set),
        "whitelist_count": len(wl_set),
        "settlement_handler_count": len(handler_set),
        "missing_whitelist_in_rpc": missing_wl_in_rpc,
        "errors": errors,
    }


def audit_config_and_modinfo(mod_src_dir: Path) -> list[str]:
    """
    校验 CAB_Config 默认安全态与 Civ5AgentBridge.modinfo 清单合规性。

    为什么：确保生产部署态默认关闭 Oracle 特权通道，且 .modinfo 满足 Civ5 VFS 全部硬约束。
    输入：mod_src_dir（Civ5AgentBridge/mod 目录路径）
    输出：错误列表（空列表表示完全通过）
    """
    errors: list[str] = []

    # 1. 校验 CAB_Config.lua
    cfg_text = (mod_src_dir / "Lua" / "CAB_Config.lua").read_text(encoding="utf-8")
    if not re.search(r"ENABLE_ORACLE_EVAL_CHANNEL\s*=\s*false\b", cfg_text):
        errors.append("CAB_Config.lua 中 ENABLE_ORACLE_EVAL_CHANNEL 未处于默认安全闭锁态 (false)")
    cfg_block = re.search(r"CAB_Config\s*=\s*\{(.*?)\n\}", cfg_text, re.S)
    cfg_keys = re.findall(r"^\s+([A-Z0-9_]+)\s*=", cfg_block.group(1), re.M) if cfg_block else []
    if len(cfg_keys) != EXPECTED_CONFIG_KEYS:
        errors.append(f"CAB_Config 键数不匹配: 期望 {EXPECTED_CONFIG_KEYS}, 实际 {len(cfg_keys)}")

    # 2. 校验 Civ5AgentBridge.modinfo
    modinfo_path = mod_src_dir / "Civ5AgentBridge.modinfo"
    try:
        tree = ET.parse(modinfo_path)
        root = tree.getroot()
    except ET.ParseError as exc:
        return errors + [f"Civ5AgentBridge.modinfo XML 解析失败: {exc}"]

    affects = root.findtext("./Properties/AffectsSavedGames")
    if affects != "0":
        errors.append(f"AffectsSavedGames 必须为 0，实际: {affects}")

    vfs_files = root.findall("./Files/File")
    if len(vfs_files) != EXPECTED_VFS_FILES:
        errors.append(f".modinfo VFS 文件数不匹配: 期望 {EXPECTED_VFS_FILES}, 实际 {len(vfs_files)}")
    for elem in vfs_files:
        rel = (elem.text or "").strip()
        if elem.attrib.get("import") != "1":
            errors.append(f".modinfo 文件未设 import='1': {rel}")
        if "\\" in rel:
            errors.append(f".modinfo 文件路径包含反斜杠: {rel}")
        if not (mod_src_dir / rel).is_file():
            errors.append(f".modinfo 登记的文件在磁盘不存在: {rel}")

    entry_points = {
        (ep.attrib.get("type"), ep.attrib.get("file"))
        for ep in root.findall("./EntryPoints/EntryPoint")
    }
    expected_eps = {
        ("InGameUIAddin", "Lua/Civ5AgentBridgeLoader.lua"),
        ("DiplomacyUIAddin", "Lua/Civ5AgentBridgeDiploLoader.lua"),
    }
    if entry_points != expected_eps:
        errors.append(f".modinfo EntryPoints 不匹配: 期望 {sorted(expected_eps)}, 实际 {sorted(entry_points)}")

    return errors


def audit_deployment_sync(mod_src_dir: Path, mod_deploy_dir: Path) -> dict:
    """
    比对 Civ5AgentBridge/mod/ 与游戏目录 MODS/Civ5AgentBridge/ 的文件集合与逐文件 SHA256。

    为什么：验证正式部署镜像与源码仓 100% 一致，无遗漏文件或脏副本。
    输入：mod_src_dir（源码目录）、mod_deploy_dir（游戏 MODS 部署目录）
    输出：含 src_count/dst_count/matched_count/mismatches 的比对字典
    """
    src_files = sorted(
        p.relative_to(mod_src_dir).as_posix() for p in mod_src_dir.rglob("*") if p.is_file()
    )
    dst_files = (
        sorted(p.relative_to(mod_deploy_dir).as_posix() for p in mod_deploy_dir.rglob("*") if p.is_file())
        if mod_deploy_dir.is_dir()
        else []
    )
    mismatches: list[str] = []
    matched = 0

    src_set = set(src_files)
    dst_set = set(dst_files)
    for extra in sorted(dst_set - src_set):
        mismatches.append(f"EXTRA_IN_DEPLOY: {extra}")

    for rel in src_files:
        p_dst = mod_deploy_dir / rel
        if not p_dst.is_file():
            mismatches.append(f"MISSING_IN_DEPLOY: {rel}")
            continue
        h_src = hashlib.sha256((mod_src_dir / rel).read_bytes()).hexdigest()
        h_dst = hashlib.sha256(p_dst.read_bytes()).hexdigest()
        if h_src != h_dst:
            mismatches.append(f"SHA256_DIFF: {rel}")
        else:
            matched += 1

    return {
        "src_count": len(src_files),
        "dst_count": len(dst_files),
        "matched_count": matched,
        "mismatches": mismatches,
    }


def main() -> int:
    """CLI 主入口：执行全量 11 套离线回归与 4 项静态合规审计并输出总验收结果。"""
    _configure_stdio()
    parser = argparse.ArgumentParser(description="M1-V2 WP-FIN 全量离线总验收与静态合规审计")
    parser.add_argument("--skip-deploy-check", action="store_true", help="跳过 MODS/ 部署目录 SHA256 比对")
    parser.add_argument("--json-report", type=Path, default=None, help="可选：将审计结果输出为 JSON 文件")
    args = parser.parse_args()

    print("=" * 76)
    print("M1-V2 WP-FIN 全量离线总验收与静态合规审计")
    print("=" * 76)

    # 1. 顺序执行 11 套离线回归脚本
    suite_results = run_all_offline_suites(TESTS_DIR, sys.executable)
    passed_suites = sum(1 for r in suite_results if r["returncode"] == 0)
    print(f"\n[1/5] 离线测试套件总回归 ({passed_suites}/{len(suite_results)}):")
    for r in suite_results:
        tag = "PASS" if r["returncode"] == 0 else "FAIL"
        print(f"  [{tag}] {r['name']:<7} ({r['duration_sec']:5.2f}s) | {r['summary']}")
        if r["returncode"] != 0 and r.get("stderr_tail"):
            print(f"         stderr: {r['stderr_tail']}")

    # 2. 零 _G 索引静态审计
    g_violations = audit_no_global_table_indexing(MOD_LUA_DIR)
    print(f"\n[2/5] 生产 Lua 零 _G 索引静态扫描: {'PASS (0 违规)' if not g_violations else f'FAIL ({len(g_violations)} 违规)'}")
    for v in g_violations:
        print(f"  [VIOLATION] {v}")

    # 3. 路由/白名单/结算注册表一致性审计
    reg_audit = audit_dispatcher_and_registry(MOD_LUA_DIR)
    reg_ok = not reg_audit["errors"]
    print(
        f"\n[3/5] 路由/白名单/结算注册表审计: {'PASS' if reg_ok else 'FAIL'} "
        f"(RPC={reg_audit['rpc_count']}/{EXPECTED_RPC_COUNT}, "
        f"Whitelist={reg_audit['whitelist_count']}/{EXPECTED_WHITELIST_COUNT}, "
        f"Settlements={reg_audit['settlement_handler_count']}/{EXPECTED_SETTLEMENT_HANDLERS})"
    )
    for err in reg_audit["errors"]:
        print(f"  [ERROR] {err}")

    # 4. CAB_Config 与 .modinfo 合规审计
    cfg_mod_errors = audit_config_and_modinfo(MOD_SRC_DIR)
    print(
        f"\n[4/5] CAB_Config 默认安全态与 .modinfo 清单审计: "
        f"{'PASS' if not cfg_mod_errors else f'FAIL ({len(cfg_mod_errors)} 异常)'}"
    )
    for err in cfg_mod_errors:
        print(f"  [ERROR] {err}")

    # 5. 部署镜像 SHA256 一致性审计
    if args.skip_deploy_check:
        deploy_audit = {"skipped": True, "mismatches": []}
        print("\n[5/5] MODS/Civ5AgentBridge 部署镜像校验: SKIPPED")
    else:
        deploy_audit = audit_deployment_sync(MOD_SRC_DIR, MOD_DEPLOY_DIR)
        dep_ok = not deploy_audit["mismatches"]
        print(
            f"\n[5/5] MODS/Civ5AgentBridge 部署镜像 SHA256 校验: {'PASS' if dep_ok else 'FAIL'} "
            f"({deploy_audit['matched_count']}/{deploy_audit['src_count']} 一致)"
        )
        for m in deploy_audit["mismatches"]:
            print(f"  [DIFF] {m}")

    overall_ok = (
        passed_suites == len(suite_results)
        and not g_violations
        and reg_ok
        and not cfg_mod_errors
        and not deploy_audit["mismatches"]
    )

    report = {
        "overall_ok": overall_ok,
        "suites_passed": passed_suites,
        "suites_total": len(suite_results),
        "suites": suite_results,
        "global_g_violations": g_violations,
        "registry_audit": reg_audit,
        "config_modinfo_errors": cfg_mod_errors,
        "deployment_audit": deploy_audit,
    }
    if args.json_report is not None:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[Report] 已输出 JSON 审计报告至: {args.json_report}")

    print("\n" + "=" * 76)
    print(f"WP-FIN 离线总验收结论: {'ALL PASS (100% 合规)' if overall_ok else 'FAILED'}")
    print("=" * 76)
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
