#!/usr/bin/env python3
"""Layered test runner for stock-prompt (stdlib only, no pytest required).

Tiers:
  l0    Static gates (version parity, schema parity, prompt contract, sync drift)
  unit  L1 pure functions, state machines, risk gates, validation
  core  L2 contracts, golden fixtures, stores, MCP context wiring
  fast  Default: L1 + L2 (target < 10s; physically excludes L3 slow/e2e/packaging)
  slow  L3 packaging, installer runtime, doctor, CLI subprocess, E2E suites
  all   All discovered tests in tests/

Examples:
  python scripts/run_tests.py                     # default: fast (L1 + L2)
  python scripts/run_tests.py --tier l0           # static gates only
  python scripts/run_tests.py --tier unit         # L1 only
  python scripts/run_tests.py --tier core         # L2 only
  python scripts/run_tests.py --tier slow         # L3 only (explicit)
  python scripts/run_tests.py -m test_calculations test_handoff_store
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = ROOT / "tests"

FAST_BUDGET_SECONDS = 10.0

L0_COMMANDS = [
    ("version_parity", [sys.executable, "scripts/check_version_parity.py"]),
    ("schema_parity", [sys.executable, "scripts/check_schema_parity.py"]),
    ("prompt_contract", [sys.executable, "scripts/check_prompt_contract.py"]),
    ("sync_skill_contracts", [sys.executable, "scripts/sync_skill_contracts.py", "--check"]),
    ("sync_prompts", [sys.executable, "scripts/sync_prompts.py", "--check"]),
    ("bundled_scripts", [sys.executable, "scripts/install_skills.py", "--check", "--target", "workspace"]),
]

UNIT_MODULES = {
    "test_calculations",
    "test_calculations_extended",
    "test_daily_review_tactics",
    "test_data_layer_gate",
    "test_market_prediction_tactics",
    "test_market_regime_auction_coupling",
    "test_mirror_status",
    "test_point_check_three_state",
    "test_sector_advanced",
    "test_sector_rotation_fixes",
    "test_sector_rotation_strictness",
    "test_sector_rotation_tactics",
    "test_stock_analysis_strictness",
    "test_stock_archetype_modes",
    "test_stock_prompt_home",
    "test_stock_report_validation",
    "test_tactical_position_and_risk",
    "test_trading_calendar",
    "test_ui_event_router",
    "test_update_manager",
}

CORE_MODULES = {
    "test_agent_output_contract",
    "test_artifact_pipeline",
    "test_artifact_store",
    "test_daily_review_contract_fixes",
    "test_daily_review_pipeline",
    "test_eval_tracker",
    "test_eval_tracker_versioning",
    "test_golden_contracts",
    "test_handoff_store",
    "test_mcp_context_tools",
    "test_mcp_registration",
    "test_mcp_server",
    "test_registry",
    "test_report_card_examples",
    "test_review_insights",
    "test_rotation_inputs_and_sources",
    "test_router_skill",
    "test_schema_parity",
    "test_sei_inputs",
    "test_sentiment_raw_inputs",
    "test_sync_prompts",
    "test_thesis_store",
}

SLOW_MODULES = {
    "test_agent_tool_events_e2e",
    "test_doctor",
    "test_install_skills",
    "test_prompt_contract",
    "test_release_assets",
    "test_stock_prompt_cli",
    "test_version_parity",
}


def discover_modules() -> list[str]:
    return sorted(
        path.stem
        for path in TESTS_DIR.glob("test_*.py")
        if path.is_file()
    )


def select_modules(tier: str, requested: list[str] | None = None) -> list[str]:
    available = set(discover_modules())
    if requested:
        normalized = [name.removesuffix(".py").removeprefix("tests.").removeprefix("tests/") for name in requested]
        missing = [name for name in normalized if name not in available]
        if missing:
            raise SystemExit(f"[ERR] 未找到测试模块: {', '.join(missing)}")
        return normalized

    classified = UNIT_MODULES | CORE_MODULES | SLOW_MODULES
    unclassified = sorted(available - classified)
    stale = sorted(classified - available)
    if stale:
        print(f"[WARN] 分层清单中存在已删除模块: {', '.join(stale)}", file=sys.stderr)

    if tier == "unit":
        return sorted(available & UNIT_MODULES)
    if tier == "core":
        return sorted(available & CORE_MODULES)
    if tier == "fast":
        return sorted(available & (UNIT_MODULES | CORE_MODULES))
    if tier == "slow":
        return sorted(available & SLOW_MODULES)
    if tier == "all":
        if unclassified:
            print(f"[INFO] 未显式分层模块（纳入 all）: {', '.join(unclassified)}", file=sys.stderr)
        return sorted(available)
    raise SystemExit(f"[ERR] 未知 tier: {tier}")


def run_l0() -> int:
    start = time.perf_counter()
    failures = 0
    for name, cmd in L0_COMMANDS:
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        status = "OK" if proc.returncode == 0 else "FAIL"
        print(f"[L0:{status}] {name}")
        if proc.returncode != 0:
            failures += 1
            if proc.stdout.strip():
                print(proc.stdout.strip())
            if proc.stderr.strip():
                print(proc.stderr.strip(), file=sys.stderr)
    elapsed = time.perf_counter() - start
    print(f"[L0] {len(L0_COMMANDS) - failures}/{len(L0_COMMANDS)} passed in {elapsed:.2f}s")
    return 1 if failures else 0


def run_unittest(modules: list[str], tier: str, verbose: bool) -> int:
    if not modules:
        print(f"[ERR] tier={tier} 未选中任何测试模块", file=sys.stderr)
        return 1

    # Ensure repo root is importable
    root_str = str(ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for name in modules:
        suite.addTests(loader.loadTestsFromName(f"tests.{name}"))

    selected = suite.countTestCases()
    if selected <= 0:
        print(f"[ERR] 选中用例数为 0（tier={tier}, modules={modules}）", file=sys.stderr)
        return 1

    start = time.perf_counter()
    runner = unittest.TextTestRunner(verbosity=2 if verbose else 1)
    result = runner.run(suite)
    elapsed = time.perf_counter() - start

    print(
        f"[{tier.upper()}] modules={len(modules)} selected={selected} "
        f"run={result.testsRun} fail={len(result.failures)} err={len(result.errors)} "
        f"skip={len(result.skipped)} time={elapsed:.2f}s"
    )
    if tier == "fast" and elapsed > FAST_BUDGET_SECONDS:
        print(
            f"[WARN] fast 层耗时 {elapsed:.2f}s 超过 {FAST_BUDGET_SECONDS:.0f}s 目标，请检查新增慢用例",
            file=sys.stderr,
        )
    return 0 if result.wasSuccessful() else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Layered test runner for stock-prompt")
    parser.add_argument(
        "--tier",
        choices=("l0", "unit", "core", "fast", "slow", "all"),
        default="fast",
        help="测试分层（默认 fast = L1 + L2，排除 L3）",
    )
    parser.add_argument(
        "-m", "--module",
        nargs="+",
        help="仅运行指定测试模块（如 test_calculations test_handoff_store）",
    )
    parser.add_argument("--list", action="store_true", help="列出该分层选中的模块并退出")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出详细用例状态")
    args = parser.parse_args(argv)

    if args.tier == "l0" and not args.module:
        return run_l0()

    modules = select_modules(args.tier, args.module)
    if args.list:
        for name in modules:
            print(name)
        print(f"Total: {len(modules)} modules")
        return 0

    return run_unittest(modules, args.tier if not args.module else "filtered", args.verbose)


if __name__ == "__main__":
    raise SystemExit(main())
