"""主线衰竭指数 (SEI) 的输入供给：能推导的推导，缺来源的显式标注。

背景：SEI 客观推导需要 6 项输入，而轮动证据包原先一项都不提供，导致
`calculate_sector_exhaustion(auto_derive=True)` 恒为 `N/A`，报告只能凭主观打分。
本模块锁定可确定性推导的三项及其降级口径。
"""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.calculations.sector import calculate_sei_inputs, calculate_sector_exhaustion


SERVER_PATH = Path(__file__).resolve().parents[1] / "mcp" / "marketgraph-mcp" / "server.py"
SPEC = importlib.util.spec_from_file_location("marketgraph_server_sei", SERVER_PATH)
SERVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SERVER)

DOMINANT = [
    {"name": "半导体", "recent_5d_return": "+6.20%"},
    {"name": "通信设备", "recent_5d_return": "+2.10%"},
    {"name": "医药生物", "recent_5d_return": "-3.40%"},
]
FLOWS = [
    {"name": "半导体", "net_inflow_billion": "+12.00 亿"},
    {"name": "通信设备", "net_inflow_billion": "-3.00 亿"},
    {"name": "医药生物", "net_inflow_billion": "+2.00 亿"},
]


class SeiInputsTest(unittest.TestCase):
    def test_derives_divergence_relay_and_break_rate(self):
        res = calculate_sei_inputs(
            dominant_sectors=DOMINANT, sector_flows=FLOWS, promotion=22.64,
            sector_break_rates=["25.0%", "40.0%"], market_total_amount_yi=15000.0,
        )
        self.assertEqual(res["status"], "partial")
        values = res["value"]["values"]
        # 通信设备(涨/流出) 与 医药生物(跌/流入) 背离，共 3 个可比较样本
        self.assertAlmostEqual(values["divergence_ratio"], 2 / 3, places=4)
        self.assertAlmostEqual(values["relay_failed_ratio"], 1 - 22.64 / 100, places=4)
        self.assertAlmostEqual(values["break_rate"], 0.325, places=4)
        self.assertIsNone(values["sector_turnover_share"])

    def test_unavailable_inputs_are_declared_not_estimated(self):
        res = calculate_sei_inputs(dominant_sectors=DOMINANT, sector_flows=FLOWS, promotion=50.0)
        payload = res["value"]
        self.assertEqual(payload["unavailable"],
                         ["break_rate", "low_position_spillover", "new_high_shrink_days",
                          "sector_turnover_share"])
        for name in payload["unavailable"]:
            self.assertTrue(payload["unavailable_reasons"][name])
        self.assertIsNone(payload["values"]["new_high_shrink_days"])
        self.assertIsNone(payload["values"]["low_position_spillover"])
        # 本例只给 promotion：可推导 35/100（顶背离 20 + 断板率 15）
        self.assertEqual(payload["derivable_points"], 35)

    def test_turnover_share_uses_same_day_caliber(self):
        res = calculate_sei_inputs(
            dominant_sectors=DOMINANT, sector_flows=FLOWS, promotion=22.64,
            sector_break_rates=["25.0%"], leader_turnover_yi=480.0, market_total_amount_yi=15000.0,
        )
        values = res["value"]["values"]
        self.assertAlmostEqual(values["sector_turnover_share"], 480.0 / 15000.0 * 100, places=4)
        self.assertEqual(res["value"]["unavailable"],
                         ["low_position_spillover", "new_high_shrink_days"])
        self.assertEqual(res["value"]["derivable_points"], 70)
        self.assertIn("同为当日口径", res["value"]["provenance"]["sector_turnover_share"]["basis"])

    def test_turnover_share_requires_both_sides(self):
        only_market = calculate_sei_inputs(
            dominant_sectors=DOMINANT, sector_flows=FLOWS, promotion=50.0,
            market_total_amount_yi=15000.0,
        )
        self.assertIsNone(only_market["value"]["values"]["sector_turnover_share"])
        self.assertIn("sector_turnover_share", only_market["missing"])
        only_sector = calculate_sei_inputs(
            dominant_sectors=DOMINANT, sector_flows=FLOWS, promotion=50.0, leader_turnover_yi=480.0,
        )
        self.assertIsNone(only_sector["value"]["values"]["sector_turnover_share"])

    def test_exact_sei_is_never_claimed_while_two_inputs_missing(self):
        res = calculate_sei_inputs(
            dominant_sectors=DOMINANT, sector_flows=FLOWS, promotion=22.64,
            sector_break_rates=["25.0%"],
        )
        self.assertFalse(res["value"]["sei_computable"])
        self.assertIn("不得用可推导子项冒充完整 SEI", res["value"]["degradation"])

    def test_exact_sei_never_claimed_even_with_turnover_share(self):
        """成交额占比补齐后仍缺缩量创新高与低位扩散，SEI 依旧不可计算。"""
        res = calculate_sei_inputs(
            dominant_sectors=DOMINANT, sector_flows=FLOWS, promotion=22.64,
            sector_break_rates=["25.0%"], leader_turnover_yi=480.0, market_total_amount_yi=15000.0,
        )
        self.assertFalse(res["value"]["sei_computable"])
        self.assertEqual(res["value"]["derivable_points"], 70)

    def test_divergence_needs_two_comparable_sectors(self):
        res = calculate_sei_inputs(
            dominant_sectors=[{"name": "半导体", "recent_5d_return": "+6.2%"}],
            sector_flows=[{"name": "半导体", "net_inflow_billion": "-1.0 亿"}],
            promotion=50.0,
        )
        self.assertIsNone(res["value"]["values"]["divergence_ratio"])
        self.assertIn("divergence_ratio(samples<2)", res["missing"])

    def test_missing_inputs_return_na(self):
        self.assertEqual(calculate_sei_inputs()["status"], "unavailable")

    def test_handles_plain_numbers_and_missing_flow_fields(self):
        res = calculate_sei_inputs(
            dominant_sectors=[{"name": "A", "recent_5d_return": 5.0},
                              {"name": "B", "recent_5d_return": -2.0}],
            sector_flows=[{"name": "A", "net_inflow_billion": -3.0},
                          {"name": "B", "net_inflow_billion": "+1.0 亿"}],
            promotion="40%", sector_break_rates=[30],
        )
        values = res["value"]["values"]
        self.assertEqual(values["divergence_ratio"], 1.0)
        self.assertAlmostEqual(values["relay_failed_ratio"], 0.6, places=4)
        self.assertAlmostEqual(values["break_rate"], 0.3, places=4)

    def test_small_turnover_share_and_zero_promotion_feed_exact_sei(self):
        """上游产出的百分数（0.75%、1%）与 100% 接力失败率可直接回灌 SEI，不再放大 100 倍或抛异常。"""
        derived = calculate_sei_inputs(
            dominant_sectors=DOMINANT, sector_flows=FLOWS, promotion=0.0,
            sector_break_rates=["0.75%"], leader_turnover_yi=112.5,
            market_total_amount_yi=15000.0,
        )
        values = derived["value"]["values"]
        self.assertAlmostEqual(values["sector_turnover_share"], 0.75, places=4)
        self.assertEqual(values["relay_failed_ratio"], 1.0)
        self.assertAlmostEqual(values["break_rate"], 0.0075, places=4)

        exhaustion = calculate_sector_exhaustion(
            new_high_shrink_days=0, low_position_spillover=1.0,
            divergence_ratio=values["divergence_ratio"],
            relay_failed_ratio=values["relay_failed_ratio"],
            break_rate=values["break_rate"],
            sector_turnover_share=values["sector_turnover_share"],
        )
        self.assertEqual(exhaustion["status"], "complete")
        expected = (
            values["divergence_ratio"] * 20.0
            + values["relay_failed_ratio"] * 15.0
            + values["break_rate"] * 15.0
            + (0.75 / 100.0) / 0.12 * 20.0
        )
        self.assertAlmostEqual(exhaustion["value"], round(expected, 4), places=3)


class RotationContextSeiWiringTest(unittest.TestCase):
    def setUp(self):
        SERVER.CACHE_STORE.clear()

    def tearDown(self):
        SERVER.CACHE_STORE.clear()

    def test_rotation_payload_carries_sei_inputs(self):
        fund = {"data_status": "ok", "date": "2026-12-10", "sector_taxonomy": "eastmoney_industry",
                "top_inflow_sectors": [{"name": "半导体", "code": "BK1036", "net_inflow_billion": "+12.00 亿",
                                        "turnover_billion": 480.0},
                                       {"name": "通信设备", "code": "BK0448", "net_inflow_billion": "-3.00 亿",
                                        "turnover_billion": 210.0}],
                "top_outflow_sectors": [{"name": "医药生物", "code": "BK0465", "net_outflow_billion": "+2.00 亿"}]}
        index_payload = {"data_status": "ok", "indices": {"SHCI": {
            "days": [{"date": f"2026-12-{day:02d}", "close": 3600 + day, "change_pct": "+0.2%"}
                     for day in (3, 4, 7, 8, 9, 10)]}}}
        breadth = {"data_status": "ok",
                   "latest_exact_snapshot": {"date": "2026-12-10", "red_rate": "78.4%"},
                   "days_window": [{"date": f"2026-12-{day:02d}", "red_rate": "60%",
                                    "breadth_precision": "exact"} for day in (3, 4, 7, 8, 9, 10)]}

        def sector_kline(sector, count=130, **kwargs):
            returns = {"半导体": "+6.20%", "通信设备": "-2.10%", "医药生物": "-3.40%"}
            return {"data_status": "ok", "sector_taxonomy": "eastmoney_industry",
                    "source": "P3_Eastmoney_Sector_KLine",
                    "sector_name": sector, "sector_code": "BK0000",
                    "valid_bars": 120, "recent_5d_return": returns.get(sector, "+1.0%"),
                    "recent_20d_return": "+12.40%", "recent_60d_return": "+25.10%",
                    "ma5": 1010.0, "ma10": 990.0, "ma20": 960.0, "ma60": 900.0,
                    "latest_close": 1030.0, "avg_amount_5d_billion": 480.0}

        today = [{"height": "4 连板", "count": 1}, {"height": "2 连板", "count": 8},
                 {"height": "1 连板", "count": 41}]
        previous = [{"height": "4 连板", "count": 1}, {"height": "2 连板", "count": 8},
                    {"height": "1 连板", "count": 40}]

        with patch.object(SERVER, "fetch_sector_fund_flow", return_value=fund), \
             patch.object(SERVER, "fetch_index_kline", return_value=index_payload), \
             patch.object(SERVER, "fetch_market_breadth", return_value=breadth), \
             patch.object(SERVER, "fetch_sector_kline", side_effect=sector_kline), \
             patch.object(SERVER, "fetch_limit_up_ladder",
                          side_effect=lambda date_str=None: {"data_status": "ok", "date": "20261210",
                                                             "ladder_distribution": today}
                          if date_str in (None, "20261210") else {"data_status": "ok", "date": "20261209",
                                                                  "ladder_distribution": previous}), \
             patch.object(SERVER, "fetch_sector_limit_quality",
                          side_effect=lambda sector, date_str=None: {"data_status": "ok", "date": "20261210",
                                                                     "sector": sector,
                                                                     "sector_break_rate": "25.00%"}), \
             patch.object(SERVER, "fetch_market_sentiment",
                          return_value={"data_status": "ok", "total_turnover_billion": 15000.0}), \
             patch.object(SERVER, "fetch_full_market_snapshot",
                          return_value={"data_status": "unavailable"}):
            res = SERVER.fetch_rotation_context(days=5, sector_count=10)

        self.assertIn("sei_inputs", res["payload"])
        sei = res["payload"]["sei_inputs"]["value"]
        self.assertIsNotNone(sei["values"]["relay_failed_ratio"])
        self.assertIsNotNone(sei["values"]["break_rate"])
        self.assertFalse(sei["sei_computable"])
        # 证据包已带板块当日成交额与两市成交额，成交额占比可推导
        self.assertIsNotNone(sei["values"]["sector_turnover_share"])
        self.assertEqual(sei["derivable_points"], 70)
        self.assertNotIn("sector_turnover_share", sei["unavailable"])
        self.assertEqual(res["payload"]["sei_inputs_source"]["leader_turnover_billion"], 480.0)


if __name__ == "__main__":
    unittest.main()
