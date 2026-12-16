import importlib.util
import json
import os
import shutil
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tools.calculations import classify_market_regime as exported_classify
from tools.calculations.market import (
    AUCTION_ABORT_DEADLINE,
    AUCTION_RETRY_TIMES,
    REGIME_PRIORS,
    calculate_auction_traffic_light,
    calculate_bayesian_posterior,
    calculate_opportunity_score,
    classify_market_regime,
    resolve_auction_capture,
)


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "auction_capture.py"
SPEC = importlib.util.spec_from_file_location("auction_capture_test", SCRIPT_PATH)
AUCTION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUCTION)


def make_workspace_tmp():
    """在 tests 目录内创建普通权限临时目录（避免 Windows 沙箱对 mkdtemp 的 ACL 限制）。"""
    path = Path(__file__).resolve().parent / f".tmp-coupling-{os.getpid()}-{uuid.uuid4().hex}"
    path.mkdir()
    return path


class BayesianCorrelationDiscountTest(unittest.TestCase):
    def test_e1_e2_same_direction_strong_discounts_weaker_cluster(self):
        res = calculate_bayesian_posterior(
            {"up": 40, "side": 40, "down": 20},
            [
                {"cluster": "E1", "up": 3.0, "side": 1.0, "down": 0.5},
                {"cluster": "E2", "up": 2.0, "side": 1.0, "down": 0.6},
            ],
        )
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["formula_version"], "bayesian-posterior-v3")
        discount = res["correlation_discount"]
        self.assertTrue(discount["applied"])
        self.assertEqual(discount["weaker_cluster"], "E2")
        self.assertAlmostEqual(discount["after"]["up"], round(2.0 ** 0.6, 6), places=6)
        self.assertEqual(res["cap"], 80.0)
        self.assertAlmostEqual(sum(res["value"].values()), 100.0, places=3)
        self.assertLessEqual(max(res["value"].values()), 80.0)

    def test_e1_e2_strong_same_direction_without_e4_caps_at_80(self):
        res = calculate_bayesian_posterior(
            {"up": 50, "side": 30, "down": 20},
            [
                {"cluster": "E1", "up": 8.0, "side": 1.0, "down": 0.4},
                {"cluster": "E2", "up": 7.0, "side": 1.0, "down": 0.4},
                {"cluster": "E3", "up": 6.0, "side": 1.0, "down": 0.5},
            ],
            strong_aligned_clusters=3,
        )
        self.assertEqual(res["cap"], 80.0)
        self.assertFalse(res["e4_aligned"])
        self.assertEqual(res["effective_aligned_clusters"], 2.5)
        self.assertLessEqual(res["value"]["up"], 80.0)

    def test_e4_included_unlocks_90_percent_cap(self):
        res = calculate_bayesian_posterior(
            {"up": 50, "side": 30, "down": 20},
            [
                {"cluster": "E1", "up": 8.0, "side": 1.0, "down": 0.4},
                {"cluster": "E2", "up": 7.0, "side": 1.0, "down": 0.4},
                {"cluster": "E3", "up": 6.0, "side": 1.0, "down": 0.5},
                {"cluster": "E4", "up": 9.0, "side": 1.0, "down": 0.3},
            ],
        )
        self.assertEqual(res["cap"], 90.0)
        self.assertTrue(res["e4_aligned"])
        self.assertAlmostEqual(res["effective_aligned_clusters"], 3.5, places=4)
        self.assertEqual(res["value"]["up"], 90.0)

    def test_unlabeled_legacy_cluster_count_cannot_unlock_90(self):
        res = calculate_bayesian_posterior(
            {"up": 50, "side": 30, "down": 20},
            [{"up": 8.0, "side": 1.0, "down": 0.4}],
            strong_aligned_clusters=3,
        )
        self.assertEqual(res["cap"], 80.0)
        self.assertEqual(res["aligned_clusters"], [])
        self.assertEqual(res["legacy_strong_aligned_clusters"], 3)

    def test_e1_e2_weak_or_opposite_is_not_discounted(self):
        weak = calculate_bayesian_posterior(
            {"up": 40, "side": 40, "down": 20},
            [
                {"cluster": "E1", "up": 1.4, "side": 1.0, "down": 0.8},
                {"cluster": "E2", "up": 1.3, "side": 1.0, "down": 0.8},
            ],
        )
        self.assertIsNone(weak["correlation_discount"])
        opposite = calculate_bayesian_posterior(
            {"up": 40, "side": 40, "down": 20},
            [
                {"cluster": "E1", "up": 2.0, "side": 1.0, "down": 0.5},
                {"cluster": "E2", "up": 0.5, "side": 1.0, "down": 2.0},
            ],
        )
        self.assertIsNone(opposite["correlation_discount"])


class RegimeClassificationTest(unittest.TestCase):
    def test_exported_factory_available(self):
        self.assertIs(exported_classify, classify_market_regime)

    def test_panic_and_continuation_scenarios(self):
        panic = classify_market_regime(
            close=3800, ma5=3900, ma20=3950, amount_ratio_5d=0.6,
            break_rate="50%", red_rate="15%", limit_down_count=40,
        )
        self.assertEqual(panic["status"], "complete")
        self.assertEqual(panic["value"]["raw_regime"], "S0")
        self.assertEqual(panic["value"]["regime"], "S0")

        continuation = classify_market_regime(
            close=4300, ma5=4200, ma20=4050, amount_ratio_5d=1.25,
            break_rate="12%", red_rate="72%", limit_down_count=0,
        )
        self.assertEqual(continuation["value"]["raw_regime"], "S4")
        self.assertEqual(continuation["value"]["prior_basis"], "single_regime")

    def test_close_top_two_uses_soft_prior_mix(self):
        res = classify_market_regime(
            close=4050, ma5=4000, ma20=3950, amount_ratio_5d=1.35,
            break_rate="18%", red_rate="65%", limit_down_count=1,
        )
        value = res["value"]
        self.assertEqual(value["raw_regime"], "S3")
        self.assertEqual(value["soft_mix_applied"], True)
        self.assertEqual(value["prior_basis"], "soft_mix")
        self.assertEqual(value["mix_weights"], {"S3": 0.7, "S4": 0.3})
        expected_up = round(REGIME_PRIORS["S3"]["up"] * 0.7 + REGIME_PRIORS["S4"]["up"] * 0.3, 4)
        self.assertEqual(value["prior"]["up"], expected_up)
        self.assertAlmostEqual(sum(value["prior"].values()), 100.0, places=3)

    def test_cross_group_hysteresis_holds_previous_regime(self):
        res = classify_market_regime(
            close=4000, ma5=3980, ma20=3920, amount_ratio_5d=1.6,
            break_rate="45%", red_rate="45%", limit_down_count=5,
            previous_regime="S2", hysteresis_margin=100,
        )
        value = res["value"]
        self.assertEqual(value["raw_regime"], "S5")
        self.assertEqual(value["regime"], "S2")
        self.assertTrue(value["hysteresis_applied"])
        self.assertIn("regime_transition_warning", value)
        self.assertTrue(value["regime_transition_warning"])
        self.assertEqual(value["prior_basis"], "hysteresis_hold")
        self.assertEqual(value["prior"], REGIME_PRIORS["S2"])

    def test_preopen_context_extraction_and_soft_mix(self):
        context = {
            "payload": {
                "indices": {"SHCI": {"latest_close": 3930, "ma5": 3940, "ma20": 3935}},
                "sentiment": {
                    "exact_break_rate": "28%",
                    "extreme_loss_inputs": {"limit_down_count": 2},
                },
                "breadth": {"latest_exact_snapshot": {"red_rate": "50%"}},
                "volume": {"ratio_5d": 1.0},
            }
        }
        res = classify_market_regime(preopen_context=context)
        self.assertEqual(res["status"], "complete")
        value = res["value"]
        self.assertEqual(value["raw_regime"], "S2")
        self.assertEqual(value["inputs"]["break_rate"], 28.0)
        self.assertEqual(value["inputs"]["red_rate"], 50.0)
        self.assertEqual(value["inputs"]["limit_down_count"], 2.0)
        self.assertEqual(value["prior_basis"], "soft_mix")

    def test_missing_core_inputs_return_na(self):
        res = classify_market_regime()
        self.assertEqual(res["status"], "unavailable")
        for name in ("close", "ma5", "ma20", "amount_ratio_5d",
                     "break_rate", "red_rate", "limit_down_count"):
            self.assertIn(name, res["missing"])


class ExhaustionCouplingTest(unittest.TestCase):
    def test_high_exhaustion_discounts_and_caps_opportunity_score(self):
        common = dict(
            probabilities={"up": 60, "side": 30, "down": 10},
            space_up=8, space_down=4, mainline_quality=80,
            capital_continuity=90, crowding=20, coverage=100,
        )
        base = calculate_opportunity_score(**common)
        high = calculate_opportunity_score(**common, exhaustion_level="high")
        self.assertEqual(high["status"], "complete")
        self.assertTrue(high["exhaustion_penalty_applied"])
        self.assertEqual(high["exhaustion_level"], "high")
        self.assertAlmostEqual(
            high["value"], round(min(base["value"] * 0.75, 60.0), 4), places=4
        )
        self.assertLessEqual(high["value"], 60.0)
        self.assertEqual(high["pre_exhaustion_score"], base["value"])

    def test_high_exhaustion_downgrades_scenario_a_action(self):
        common = dict(
            index_gap=0.2, leader_gap=4.5, leader_amount_ratio=1.5, nuclear_count=0,
        )
        normal = calculate_auction_traffic_light(**common)
        self.assertEqual(normal["value"]["matched_scenario"], "A")
        self.assertFalse(normal["value"]["scenario_downgraded"])

        downgraded = calculate_auction_traffic_light(**common, exhaustion_level="high")
        self.assertEqual(downgraded["status"], "complete")
        value = downgraded["value"]
        self.assertEqual(value["traffic_light"], "green")
        self.assertEqual(value["matched_scenario"], "A")
        self.assertTrue(value["scenario_downgraded"])
        self.assertIn("禁止竞价/开盘追高", value["action_guidance"])
        self.assertIn("Pivot", value["action_guidance"])
        self.assertIn("exhaustion_high", value["risk_flags"])


class AuctionCaptureResolverTest(unittest.TestCase):
    def test_retry_then_resolve_with_fallback_sources(self):
        attempts = [
            {"at": "09:25:05", "fields": {"index_gap": 0.2, "leader_gap": 4.0},
             "errors": ["API_TIMEOUT"], "error": "API_TIMEOUT"},
        ]
        pending = resolve_auction_capture(attempts, now="09:25:10")
        self.assertEqual(pending["value"]["next_action"], "retry")
        self.assertIsNone(pending["value"]["abort_reason"])
        self.assertEqual(set(pending["value"]["missing"]),
                         {"leader_amount_ratio", "nuclear_count"})

        attempts.append({
            "at": "09:25:15",
            "fields": {"leader_amount_ratio": 1.5},
            "fallback": {"nuclear_count": 0},
        })
        resolved = resolve_auction_capture(attempts, now="09:25:16")
        self.assertEqual(resolved["value"]["next_action"], "submit")
        self.assertTrue(resolved["value"]["resolved"])
        self.assertEqual(resolved["value"]["field_sources"]["nuclear_count"], "fallback")
        self.assertEqual(resolved["value"]["field_sources"]["index_gap"], "primary")
        self.assertIsNone(resolved["value"]["abort_reason"])

    def test_deadline_abort_classifies_timeout_vs_field_missing(self):
        field_missing = resolve_auction_capture(
            [{"at": "09:25:05", "fields": {"index_gap": 0.2}}],
            now=AUCTION_ABORT_DEADLINE,
        )
        self.assertEqual(field_missing["value"]["next_action"], "abort")
        self.assertEqual(field_missing["value"]["abort_reason"], "FIELD_MISSING")

        timeout = resolve_auction_capture(
            [{"at": "09:25:05", "fields": {}, "errors": ["API_TIMEOUT"], "error": "API_TIMEOUT"}],
            now="09:25:46",
        )
        self.assertEqual(timeout["value"]["next_action"], "abort")
        self.assertEqual(timeout["value"]["abort_reason"], "API_TIMEOUT")

    def test_resolved_market_extreme_marks_abort_reason(self):
        attempts = [{
            "at": "09:25:05",
            "fields": {
                "index_gap": 0.2, "leader_gap": -6.0,
                "leader_amount_ratio": 1.5, "nuclear_count": 2,
            },
        }]
        res = resolve_auction_capture(attempts, now="09:25:06", market_extreme=True)
        self.assertTrue(res["value"]["resolved"])
        self.assertEqual(res["value"]["next_action"], "submit")
        self.assertEqual(res["value"]["abort_reason"], "MARKET_EXTREME")


class FakeClock:
    def __init__(self, start):
        self.now = start

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now = self.now + timedelta(seconds=seconds)


class FakeProbeServer:
    CACHE_STORE = {}

    def __init__(self, timeline=None, quote=None):
        self.timeline = timeline
        self.quote = quote

    def fetch_index_realtime_quotes(self, indices):
        return {"indices": {"SHCI": {"change_pct": 0.3}}}

    def fetch_market_sentiment(self):
        return {"data_status": "unavailable", "market_not_open": True}

    def fetch_topic_pool(self, pool_path, compact_date, sort_field):
        return [{"fbt": "09:25:00"}, {"fbt": "10:00:00"}]

    def fetch_stock_timeline(self, symbol):
        return self.timeline

    def fetch_stock_quote(self, symbol):
        return self.quote


class AuctionCaptureScriptTest(unittest.TestCase):
    def test_capture_schedule_and_deadline(self):
        start = datetime(2026, 12, 16, 9, 25, 0, tzinfo=timezone(timedelta(hours=8)))
        clock = FakeClock(start)
        probes = iter([
            {"at": "09:25:05", "fields": {"index_gap": 0.2}},
            {"at": "09:25:15", "fields": {"leader_gap": 4.0}},
            {"at": "09:25:30", "fields": {"leader_amount_ratio": 1.5, "nuclear_count": 0}},
        ])
        attempts = AUCTION.capture_with_retries(
            lambda _now: next(probes), clock, clock.sleep
        )
        self.assertEqual([item["at"] for item in attempts],
                         ["09:25:05", "09:25:15", "09:25:30"])
        self.assertEqual(clock.now.strftime("%H:%M:%S"), "09:25:30")

        clock2 = FakeClock(start)
        attempts2 = AUCTION.capture_with_retries(
            lambda now: {"at": now.strftime("%H:%M:%S"), "fields": {"index_gap": 0.2}},
            clock2, clock2.sleep,
        )
        self.assertEqual([item["at"] for item in attempts2],
                         ["09:25:05", "09:25:15", "09:25:30", "09:25:45"])
        self.assertEqual(clock2.now.strftime("%H:%M:%S"), "09:25:45")

    def test_auction_amount_archive_roundtrip(self):
        temporary = make_workspace_tmp()
        try:
            ledger = temporary / "auction.jsonl"
            appended = AUCTION.append_auction_amounts(
                ledger, "2026-12-15",
                {"600000": {"amount_yuan": 123000000.0, "source": "timeline_09:25"}},
            )
            self.assertEqual(appended, 1)
            self.assertEqual(
                AUCTION.load_previous_auction_amounts(ledger, ["600000"], "2026-12-16"),
                {"600000": 123000000.0},
            )
            self.assertEqual(
                AUCTION.append_auction_amounts(
                    ledger, "2026-12-15", {"600000": {"amount_yuan": 1.0}}
                ),
                0,
            )
        finally:
            shutil.rmtree(temporary, ignore_errors=True)

    def test_auction_ledger_cli_records_abort_reason(self):
        temporary = make_workspace_tmp()
        try:
            ledger = temporary / "predictions.jsonl"
            env = dict(os.environ)
            env["STOCK_PROMPT_HOME"] = str(temporary)
            env["STOCK_PROMPT_ARTIFACT_DIR"] = str(temporary / "artifacts")
            env["STOCK_PROMPT_LEDGER"] = str(ledger)
            env.pop("STOCK_PROMPT_EVAL_DIR", None)
            import subprocess
            completed = subprocess.run(
                [
                    sys.executable, str(ROOT / "scripts" / "stock_prompt.py"),
                    "eval", "record", "--date", "2026-09-08",
                    "--market-phase", "auction", "--regime", "S2",
                    "--p-up", "40", "--p-side", "45", "--p-down", "15",
                    "--top-sector", "农业种植", "--coverage", "100%",
                    "--coverage-band", "high", "--data-status", "ok",
                    "--as-of", "2026-09-08 09:25 +08:00",
                    "--abort-reason", "API_TIMEOUT", "--backfill",
                ],
                cwd=str(ROOT), env=env, capture_output=True, text=True,
                encoding="utf-8",
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            records = [
                json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(records[0]["abort_reason"], "API_TIMEOUT")
        finally:
            shutil.rmtree(temporary, ignore_errors=True)

    def test_retry_schedule_constants_match_contract(self):
        self.assertEqual(AUCTION_RETRY_TIMES, ("09:25:05", "09:25:15", "09:25:30"))
        self.assertEqual(AUCTION_ABORT_DEADLINE, "09:25:45")

    def test_probe_primary_and_fallback_sources(self):
        now = datetime(2026, 12, 16, 9, 25, 5, tzinfo=timezone(timedelta(hours=8)))
        primary_server = FakeProbeServer(
            timeline={"morning_call_auction": {
                "auction_change_pct": "+4.00%", "amount_yuan": 150000000.0,
            }},
            quote={"change_pct": "+4.20%", "turnover_cny_wan": 15000.0},
        )
        attempt = AUCTION.build_probe(
            primary_server, ["600000"], {"600000": 100000000.0}
        )(now)
        self.assertEqual(attempt["fields"]["index_gap"], 0.3)
        self.assertEqual(attempt["fields"]["leader_gap"], 4.0)
        self.assertAlmostEqual(attempt["fields"]["leader_amount_ratio"], 1.5)
        self.assertEqual(attempt["fallback"]["nuclear_count"], 1)
        self.assertEqual(attempt["details"]["amounts"]["600000"]["source"], "timeline_09:25")

        fallback_server = FakeProbeServer(
            timeline={"morning_call_auction": "9:25 未录入"},
            quote={"change_pct": "+2.00%", "turnover_cny_wan": 12000.0},
        )
        attempt = AUCTION.build_probe(
            fallback_server, ["600000"], {"600000": 100000000.0}
        )(now)
        self.assertEqual(attempt["fallback"]["leader_gap"], 2.0)
        self.assertAlmostEqual(attempt["fallback"]["leader_amount_ratio"], 1.2)
        self.assertEqual(attempt["details"]["amounts"]["600000"]["source"], "quote")


if __name__ == "__main__":
    unittest.main()
