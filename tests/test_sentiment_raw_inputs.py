"""情绪原始指标聚合链路：量能偏离、晋级率与收盘证据包的 sentiment_raw_inputs。

背景：情绪五项分里「昨涨停溢价 / 连板晋级率 / 量能偏离」没有直接接口，只拿到红盘率
与炸板率时权重仅 45% < 70% 门禁，情绪总分与下游仓位预算/机会分会整条 N/A。
本模块锁定其中可确定性推导的两项（volume_dev / promotion）及其在证据包中的接线。
"""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.calculations.market import calculate_promotion_rate, calculate_volume_deviation


SERVER_PATH = Path(__file__).resolve().parents[1] / "mcp" / "marketgraph-mcp" / "server.py"
SPEC = importlib.util.spec_from_file_location("marketgraph_server_raw_inputs", SERVER_PATH)
SERVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SERVER)

SESSIONS = ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]
TURNOVERS = {
    "2026-12-09": 13838.05, "2026-12-08": 13839.41, "2026-12-07": 13840.19,
    "2026-12-04": 13840.78, "2026-12-03": 13842.29,
}
TODAY_LADDER = [{"height": "4 连板", "count": 1}, {"height": "3 连板", "count": 3},
                {"height": "2 连板", "count": 8}, {"height": "1 连板", "count": 41}]
PREV_LADDER = [{"height": "4 连板", "count": 1}, {"height": "3 连板", "count": 4},
               {"height": "2 连板", "count": 8}, {"height": "1 连板", "count": 40}]


class VolumeDeviationTest(unittest.TestCase):
    def test_deviation_against_recent_average(self):
        res = calculate_volume_deviation(1200.0, [1000.0, 1000.0, 1000.0, 1000.0, 1000.0])
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"], 20.0)
        self.assertEqual(res["average"], 1000.0)
        self.assertEqual(res["samples"], 5)
        self.assertIn("formula_version", res)

    def test_requires_three_samples(self):
        res = calculate_volume_deviation(1200.0, [1000.0, 1000.0])
        self.assertEqual(res["status"], "unavailable")
        self.assertEqual(res["value"], "N/A")
        self.assertIn("previous_turnovers>=3", res["missing"])

    def test_missing_or_invalid_current_returns_na(self):
        self.assertEqual(calculate_volume_deviation()["status"], "unavailable")
        self.assertEqual(calculate_volume_deviation(0, [1, 2, 3])["status"], "unavailable")
        self.assertEqual(calculate_volume_deviation("abc", [1, 2, 3])["status"], "unavailable")

    def test_ignores_non_numeric_history_entries(self):
        res = calculate_volume_deviation(100.0, [None, "x", True, 50.0, 50.0, 50.0])
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["samples"], 3)

    def test_volume_deviation_over_100_percent_does_not_break_sentiment_mapping(self):
        """成交额超过 5 日均量两倍（偏离 > +100%）是合法事实，不得在分项映射处抛 ValueError。"""
        from tools.calculations.market import calculate_sentiment_subscores

        res = calculate_volume_deviation(2500.0, [1000.0, 1000.0, 1000.0, 1000.0, 1000.0])
        self.assertEqual(res["status"], "complete")
        self.assertEqual(res["value"], 150.0)
        scores = calculate_sentiment_subscores(volume_dev=res["value"])
        self.assertNotEqual(scores["status"], "unavailable")
        self.assertNotIn("volume_dev", scores["missing"])
        self.assertEqual(scores["value"]["amount_score"], 100.0)
        scores_decimal = calculate_sentiment_subscores(volume_dev=120.5)
        self.assertEqual(scores_decimal["value"]["amount_score"], 100.0)


class PromotionRateTest(unittest.TestCase):
    def test_count_proxy_promotion_rate(self):
        res = calculate_promotion_rate(TODAY_LADDER, PREV_LADDER)
        self.assertEqual(res["status"], "complete")
        # 今日 2 板及以上 = 8+3+1 = 12；昨日涨停 = 40+8+4+1 = 53
        self.assertEqual(res["promoted"], 12)
        self.assertEqual(res["base"], 53)
        self.assertAlmostEqual(res["value"], 12 / 53 * 100, places=4)
        self.assertEqual(res["basis"], "count_proxy")
        self.assertIn("非逐只跟踪", res["basis_note"])

    def test_accepts_dict_shape(self):
        today = {"4": 1, "3": 3, "2": 8, "1": 41}
        previous = {"4": 1, "3": 4, "2": 8, "1": 40}
        self.assertEqual(calculate_promotion_rate(today, previous)["value"],
                         calculate_promotion_rate(TODAY_LADDER, PREV_LADDER)["value"])

    def test_missing_inputs_return_na(self):
        self.assertEqual(calculate_promotion_rate(None, PREV_LADDER)["status"], "unavailable")
        self.assertEqual(calculate_promotion_rate(TODAY_LADDER, None)["status"], "unavailable")
        empty_previous = calculate_promotion_rate(TODAY_LADDER, {"1": 0})
        self.assertEqual(empty_previous["status"], "unavailable")
        self.assertIn("previous_ladder>0", empty_previous["missing"])

    def test_invalid_shape_returns_na(self):
        res = calculate_promotion_rate([{"count": 2}], PREV_LADDER)
        self.assertEqual(res["status"], "unavailable")
        self.assertIn("ladder_shape", res["missing"])


class CollectSentimentRawInputsTest(unittest.TestCase):
    def setUp(self):
        SERVER.CACHE_STORE.clear()
        sleep_patcher = patch.object(SERVER.time, "sleep")
        sleep_patcher.start()
        self.addCleanup(sleep_patcher.stop)

    def tearDown(self):
        SERVER.CACHE_STORE.clear()

    def _sentiment(self, date_str=None):
        if date_str in (None, "20261210"):
            return {"data_status": "ok", "date": "20261210", "total_turnover_billion": 13836.52}
        text = str(date_str)
        key = f"{text[:4]}-{text[4:6]}-{text[6:8]}" if len(text) == 8 and text.isdigit() else text
        return {"data_status": "ok", "date": text, "total_turnover_billion": TURNOVERS.get(key)}

    def _ladder(self, date_str=None):
        document = {"data_status": "ok", "max_height": 4,
                    "ladder_distribution": TODAY_LADDER if date_str in (None, "20261210") else PREV_LADDER}
        document["date"] = str(date_str or "20261210")
        return document

    def test_full_pipeline_reaches_scoring_gate(self):
        with patch.object(SERVER, "_historical_turnovers_from_index", return_value=None), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=self._sentiment), \
             patch.object(SERVER, "fetch_limit_up_ladder", side_effect=self._ladder):
            raw = SERVER.collect_sentiment_raw_inputs(
                "2026-12-10", SESSIONS,
                today_turnover=13836.52, up_ratio=81.56, break_rate=39.77,
                ladder_today={"ladder_distribution": TODAY_LADDER},
            )
        self.assertEqual(raw["anchor_date"], "2026-12-10")
        self.assertIsNotNone(raw["volume_dev"])
        self.assertAlmostEqual(raw["promotion"], 12 / 53 * 100, places=4)
        # 4 项可得 => 25+20+20+15 = 80% 权重，越过 70% 精确评分门禁
        self.assertEqual(raw["scored_weight"], 80.0)
        # premium 不可得 => 分项状态为 partial（缺失项进 missing），但权重已过 70% 门禁
        self.assertEqual(raw["subscores"]["status"], "partial")
        self.assertEqual(raw["subscores"]["missing"], ["premium"])
        self.assertEqual(raw["subscores"]["value"]["breadth_score"], 81.56)
        self.assertIsNone(raw["subscores"]["value"]["limit_score"])

    def test_premium_is_explicitly_unavailable_with_reason(self):
        with patch.object(SERVER, "_historical_turnovers_from_index", return_value=None), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=self._sentiment), \
             patch.object(SERVER, "fetch_limit_up_ladder", side_effect=self._ladder):
            raw = SERVER.collect_sentiment_raw_inputs(
                "2026-12-10", SESSIONS, today_turnover=13836.52, up_ratio=81.56,
                break_rate=39.77, ladder_today={"ladder_distribution": TODAY_LADDER},
            )
        self.assertIsNone(raw["premium"])
        self.assertIn("premium", raw["unavailable"])
        self.assertIn("批量行情", raw["unavailable_reasons"]["premium"])

    def test_missing_anchor_degrades_without_estimating(self):
        raw = SERVER.collect_sentiment_raw_inputs(None, [], today_turnover=100.0)
        self.assertEqual(raw["data_status"], "unavailable")
        self.assertIsNone(raw["volume_dev"])
        self.assertIn("anchor_session_dates", raw["missing"])

    def test_all_missing_inputs_report_real_subscores_not_attribute_error(self):
        """全部缺失时 value 为 "N/A" 字符串，不得因 .get 抛 AttributeError 掩盖真实结果。"""
        raw = SERVER.collect_sentiment_raw_inputs(None, [], today_turnover=100.0)
        self.assertEqual(raw["subscores"]["status"], "unavailable")
        self.assertNotIn("detail", raw["subscores"])
        self.assertIsNone(raw["scored_weight"])

    def test_history_shortage_keeps_volume_dev_missing(self):
        with patch.object(SERVER, "_historical_turnovers_from_index", return_value=None), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=self._sentiment):
            raw = SERVER.collect_sentiment_raw_inputs(
                "2026-12-10", SESSIONS[-3:], today_turnover=13836.52, up_ratio=81.56,
                break_rate=39.77, ladder_today={"ladder_distribution": TODAY_LADDER},
            )
        self.assertIsNone(raw["volume_dev"])
        self.assertIn("previous_sessions>=3", raw["missing"])


class HistoricalTurnoverSourceTest(unittest.TestCase):
    """主源（指数日K成交额）与备源（逐日情绪包）的切换契约。"""

    def setUp(self):
        SERVER.CACHE_STORE.clear()
        sleep_patcher = patch.object(SERVER.time, "sleep")
        sleep_patcher.start()
        self.addCleanup(sleep_patcher.stop)

    def tearDown(self):
        SERVER.CACHE_STORE.clear()

    @staticmethod
    def _rows(amounts):
        return [{"date": day, "close": 3600.0, "amount_yuan": amount}
                for day, amount in amounts.items()]

    def test_primary_source_uses_two_ths_index_calls(self):
        sh = {day: 1_0000_0000_0000.0 for day in SESSIONS}
        sz = {day: 600_000_000_000.0 for day in SESSIONS}
        with patch.object(SERVER, "fetch_ths_index_daily", side_effect=[self._rows(sh), self._rows(sz)]) as mocked, \
             patch.object(SERVER, "fetch_em_index_daily", side_effect=AssertionError("同花顺可用时不应回退东财")):
            mapping, source = SERVER._historical_turnovers_from_index(SESSIONS)
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(source, "fetch_ths_index_daily(同花顺沪深指数日K成交额)")
        self.assertEqual(len(mapping), len(SESSIONS))
        self.assertEqual(mapping["2026-12-03"], 16000.0)

    def test_falls_back_to_em_index_when_ths_unavailable(self):
        sh = {day: 1_0000_0000_0000.0 for day in SESSIONS}
        sz = {day: 600_000_000_000.0 for day in SESSIONS}
        with patch.object(SERVER, "fetch_ths_index_daily", side_effect=RuntimeError("ths down")), \
             patch.object(SERVER, "fetch_em_index_daily", side_effect=[self._rows(sh), self._rows(sz)]) as mocked:
            mapping, source = SERVER._historical_turnovers_from_index(SESSIONS)
        self.assertEqual(mocked.call_count, 2)
        self.assertEqual(source, "fetch_em_index_daily(沪深指数日K成交额)")
        self.assertEqual(len(mapping), len(SESSIONS))
        self.assertEqual(mapping["2026-12-03"], 16000.0)

    def test_primary_source_gives_up_when_index_unavailable(self):
        with patch.object(SERVER, "fetch_ths_index_daily", side_effect=RuntimeError("ths down")), \
             patch.object(SERVER, "fetch_em_index_daily", side_effect=RuntimeError("RemoteDisconnected")):
            self.assertIsNone(SERVER._historical_turnovers_from_index(SESSIONS))

    def test_primary_source_requires_three_samples(self):
        sh = self._rows({SESSIONS[0]: 1e12, SESSIONS[1]: 1e12})
        sz = self._rows({SESSIONS[0]: 6e11, SESSIONS[1]: 6e11})
        with patch.object(SERVER, "fetch_ths_index_daily", side_effect=[sh, sz]), \
             patch.object(SERVER, "fetch_em_index_daily", side_effect=[sh, sz]):
            self.assertIsNone(SERVER._historical_turnovers_from_index(SESSIONS))

    def test_collect_prefers_primary_and_records_provenance(self):
        mapping = {day: 13840.0 for day in SESSIONS[1:]}
        with patch.object(SERVER, "_historical_turnovers_from_index",
                          return_value=(mapping, "fetch_ths_index_daily(同花顺沪深指数日K成交额)")), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=AssertionError("不应回退到备源")), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={
                 "data_status": "ok", "ladder_distribution": PREV_LADDER}):
            raw = SERVER.collect_sentiment_raw_inputs(
                "2026-12-10", SESSIONS, today_turnover=13836.52, up_ratio=81.56,
                break_rate=39.77, ladder_today={"ladder_distribution": TODAY_LADDER},
            )
        self.assertIsNotNone(raw["volume_dev"])
        self.assertEqual(raw["provenance"]["volume_dev"]["source"],
                         "fetch_ths_index_daily(同花顺沪深指数日K成交额)")
        self.assertNotIn("volume_dev_failed_dates", raw["provenance"])


class CloseReviewWiringTest(unittest.TestCase):
    def setUp(self):
        SERVER.CACHE_STORE.clear()
        sleep_patcher = patch.object(SERVER.time, "sleep")
        sleep_patcher.start()
        self.addCleanup(sleep_patcher.stop)

    def tearDown(self):
        SERVER.CACHE_STORE.clear()

    def test_close_review_payload_carries_raw_inputs(self):
        index_payload = {"data_status": "ok", "indices": {"SHCI": {
            "days": [{"date": d, "open": 3600, "close": 3610, "high": 3620, "low": 3590,
                      "change_pct": "+0.3%"} for d in SESSIONS],
            "latest_close": 3610, "atr14": 30, "ma5": 3605, "ma20": 3590,
            "high_20d": 3660, "low_20d": 3530, "extreme_window_bars": 20, "extreme_window_is_20d": True,
        }}}

        def sentiment(date_str=None):
            if date_str in (None, "20261210"):
                return {"data_status": "ok", "date": "20261210", "zt_count": 53, "zb_count": 35,
                        "dt_count": 1, "exact_break_rate": "39.77%", "total_turnover_billion": 13836.52}
            text = str(date_str)
            key = f"{text[:4]}-{text[4:6]}-{text[6:8]}" if len(text) == 8 and text.isdigit() else text
            return {"data_status": "ok", "date": text, "total_turnover_billion": TURNOVERS.get(key)}

        breadth = {"data_status": "ok",
                   "latest_exact_snapshot": {"date": "2026-12-10", "red_rate": 81.56, "median_pct": 1.12},
                   "days_window": [{"date": "2026-12-10", "red_rate": "81.56%", "breadth_precision": "exact"}]}
        fund = {"data_status": "ok", "sector_taxonomy": "eastmoney_industry",
                "top_gainer_sectors": [{"name": "半导体"}], "top_inflow_sectors": [{"name": "半导体"}],
                "top_outflow_sectors": []}
        ladder = {"data_status": "ok", "date": "20261210", "max_height": 4, "ladder_distribution": TODAY_LADDER}
        prev_ladder = {"data_status": "ok", "date": "20261209", "max_height": 4,
                       "ladder_distribution": PREV_LADDER}

        with patch.object(SERVER, "fetch_index_kline", return_value=index_payload), \
             patch.object(SERVER, "_historical_turnovers_from_index", return_value=None), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=sentiment), \
             patch.object(SERVER, "fetch_market_breadth", return_value=breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=fund), \
             patch.object(SERVER, "fetch_limit_up_ladder",
                          side_effect=lambda date_str=None: ladder if date_str in (None, "20261210") else prev_ladder), \
             patch.object(SERVER, "fetch_longhubang_detail",
                          return_value={"data_status": "ok", "date": "2026-12-10"}):
            res = SERVER.fetch_close_review_context(date_str="20261210", top_sectors_count=3)

        raw = res["payload"]["sentiment_raw_inputs"]
        self.assertEqual(raw["anchor_date"], "2026-12-10")
        self.assertEqual(raw["up_ratio"], 81.56)
        self.assertIsNotNone(raw["volume_dev"])
        self.assertIsNotNone(raw["promotion"])
        self.assertGreaterEqual(raw["scored_weight"], 70.0)

    def test_index_kline_default_window_supports_atr(self):
        import inspect

        default = inspect.signature(SERVER.fetch_index_kline).parameters["count"].default
        self.assertGreaterEqual(default, 21, "默认窗口必须够算 ATR14 与 MA20")

    def test_batch_quotes_fill_premium_and_big_face_to_100_weight(self):
        prev_with_codes = {
            "data_status": "ok",
            "date": "20261209",
            "max_height": 2,
            "ladder_distribution": [
                {"height": "2 连板", "count": 2, "all_leaders": ["甲股(000001)", "乙股(000002)"]},
                {"height": "1 连板", "count": 3, "all_leaders": ["丙股(600001)", "丁股(600002)", "戊股(600003)"]},
            ],
        }
        # 构造批量返回：1 只冲高大面 (+6% -> -4%)，其余稳健溢价
        quotes = {
            "000001": {"code": "000001", "name": "甲股", "price": 10.5, "prev_close": 10.0, "high": 10.6, "change_pct": 5.0, "date": "2026-12-10"},
            "000002": {"code": "000002", "name": "乙股", "price": 10.3, "prev_close": 10.0, "high": 10.4, "change_pct": 3.0, "date": "2026-12-10"},
            "600001": {"code": "600001", "name": "丙股", "price": 9.6, "prev_close": 10.0, "high": 10.6, "change_pct": -4.0, "date": "2026-12-10"},
            "600002": {"code": "600002", "name": "丁股", "price": 10.2, "prev_close": 10.0, "high": 10.3, "change_pct": 2.0, "date": "2026-12-10"},
            "600003": {"code": "600003", "name": "戊股", "price": 10.4, "prev_close": 10.0, "high": 10.5, "change_pct": 4.0, "date": "2026-12-10"},
        }
        with patch.object(SERVER, "_historical_turnovers_from_index", return_value=None), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=lambda d=None: {"data_status": "ok", "date": d, "total_turnover_billion": TURNOVERS.get(f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(str(d)) == 8 else d)}), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=prev_with_codes), \
             patch.object(SERVER, "fetch_batch_quotes", return_value=quotes):
            raw = SERVER.collect_sentiment_raw_inputs(
                "2026-12-10", SESSIONS,
                today_turnover=13836.52, up_ratio=81.56, break_rate=39.77,
                ladder_today={"ladder_distribution": [{"height": "2 连板", "count": 2}, {"height": "1 连板", "count": 5}]},
                market_benchmark_pct=0.5,
            )
        # 平均涨幅 = (5+3-4+2+4)/5 = 2.0%，减基准 0.5% => 1.5%
        self.assertEqual(raw["premium"], 1.5)
        self.assertEqual(raw["scored_weight"], 100.0)
        self.assertEqual(raw["data_status"], "ok")
        self.assertEqual(raw["yesterday_zt_big_face_count"], 1)
        self.assertEqual(raw["yesterday_zt_big_face_stocks"][0]["code"], "600001")

    def test_batch_quotes_reject_date_mismatch_for_premium(self):
        prev_with_codes = {
            "data_status": "ok",
            "date": "20261209",
            "ladder_distribution": [{"height": "1 连板", "count": 2, "all_leaders": ["甲(000001)", "乙(000002)"]}],
        }
        # 报价日期是 2026-12-14，而复盘锚定日期是 2026-12-10 => 禁止混用
        stale_quotes = {
            "000001": {"code": "000001", "name": "甲", "price": 10.5, "prev_close": 10.0, "high": 10.6, "change_pct": 5.0, "date": "2026-12-14"},
            "000002": {"code": "000002", "name": "乙", "price": 10.3, "prev_close": 10.0, "high": 10.4, "change_pct": 3.0, "date": "2026-12-14"},
        }
        with patch.object(SERVER, "_historical_turnovers_from_index", return_value=None), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=lambda d=None: {"data_status": "ok", "date": d, "total_turnover_billion": TURNOVERS.get(f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(str(d)) == 8 else d)}), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=prev_with_codes), \
             patch.object(SERVER, "fetch_batch_quotes", return_value=stale_quotes):
            raw = SERVER.collect_sentiment_raw_inputs(
                "2026-12-10", SESSIONS,
                today_turnover=13836.52, up_ratio=81.56, break_rate=39.77,
                ladder_today={"ladder_distribution": TODAY_LADDER},
            )
        self.assertIsNone(raw["premium"])
        self.assertIn("premium", raw["unavailable"])


if __name__ == "__main__":
    unittest.main()
