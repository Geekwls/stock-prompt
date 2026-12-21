# -*- coding: utf-8 -*-
"""轮动证据包四层框架输入、SEI 补充推导与口径一致性回归测试。"""

import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.calculations.sector import calculate_sei_inputs


SERVER_PATH = Path(__file__).resolve().parents[1] / "mcp" / "marketgraph-mcp" / "server.py"
SPEC = importlib.util.spec_from_file_location("marketgraph_server_rotation_inputs", SERVER_PATH)
SERVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SERVER)


class SeiSupplementTest(unittest.TestCase):
    def test_six_inputs_make_sei_computable(self):
        res = calculate_sei_inputs(
            dominant_sectors=[
                {"name": "半导体", "recent_5d_return": "+6.20%", "new_high_shrink_days": 2},
                {"name": "通信设备", "recent_5d_return": "+2.10%"},
                {"name": "医药生物", "recent_5d_return": "-3.40%"},
            ],
            sector_flows=[
                {"name": "半导体", "net_inflow_billion": "+12.00 亿"},
                {"name": "通信设备", "net_inflow_billion": "-3.00 亿"},
                {"name": "医药生物", "net_inflow_billion": "+2.00 亿"},
            ],
            promotion=22.64,
            sector_break_rates=["25.0%"],
            leader_turnover_yi=480.0,
            market_total_amount_yi=15000.0,
            low_position_spillover=0.4,
        )
        payload = res["value"]
        self.assertTrue(payload["sei_computable"])
        self.assertEqual(res["status"], "complete")
        self.assertEqual(payload["unavailable"], [])
        self.assertEqual(payload["derivable_points"], 100)
        values = payload["values"]
        self.assertEqual(values["new_high_shrink_days"], 2)
        self.assertAlmostEqual(values["low_position_spillover"], 0.4, places=4)
        self.assertEqual(payload["provenance"]["new_high_shrink_days"]["sector"], "半导体")

    def test_direct_shrink_days_and_unavailable_reasons_are_dynamic(self):
        res = calculate_sei_inputs(
            dominant_sectors=[{"name": "A", "recent_5d_return": "+5%"},
                              {"name": "B", "recent_5d_return": "-1%"}],
            sector_flows=[{"name": "A", "net_inflow_billion": "-1 亿"},
                          {"name": "B", "net_inflow_billion": "+1 亿"}],
            promotion=50.0,
            new_high_shrink_days=3,
            low_position_spillover=0.6,
        )
        payload = res["value"]
        self.assertEqual(payload["values"]["new_high_shrink_days"], 3)
        self.assertEqual(payload["unavailable"], ["break_rate", "sector_turnover_share"])
        self.assertEqual(set(payload["unavailable_reasons"].keys()),
                         {"break_rate", "sector_turnover_share"})
        self.assertNotIn("new_high_shrink_days", payload["unavailable_reasons"])
        # 顶背离 20 + 缩量 20 + 断板率 15 + 低位扩散 10 = 65
        self.assertEqual(payload["derivable_points"], 65)


class DerivedMetricsTest(unittest.TestCase):
    def test_sector_derived_metrics_from_ohlcv(self):
        rows = []
        for i in range(25):
            rows.append({
                "date": f"2026-11-{i + 1:02d}",
                "open": 100.0 + i,
                "high": 100.0 + i,
                "low": 99.0 + i,
                "close": 100.0 + i,
                "amount_billion": 10.0 if i == 24 else 20.0,
            })
        metrics = SERVER._sector_derived_metrics(rows)
        self.assertEqual(metrics["new_high_shrink_days"], 1)
        self.assertEqual(metrics["consecutive_up_days"], 24)
        self.assertEqual(metrics["above_ma20_days"], 6)
        self.assertEqual(metrics["days_since_20d_low"], 20)
        self.assertGreater(metrics["ma20_change_pct_5d"], 0.2)
        self.assertEqual(metrics["ma20_slope"], "up")

    def test_sector_derived_metrics_requires_ohlcv_for_shrink_days(self):
        rows = [{"date": f"2026-11-{i + 1:02d}", "close": 100.0 + i,
                 "change_pct": "+1.00%", "main_net_inflow_billion": 1.0}
                for i in range(30)]
        metrics = SERVER._sector_derived_metrics(rows)
        self.assertIsNone(metrics["new_high_shrink_days"])
        self.assertEqual(metrics["consecutive_up_days"], 29)

    def test_index_payload_ma20_slope(self):
        bars = [
            {"date": f"2026-11-{i + 1:02d}", "open": 100.0 + i, "close": 100.0 + i,
             "high": 101.0 + i, "low": 99.0 + i}
            for i in range(30)
        ]
        payload = SERVER._build_index_payload(bars, "上证指数", "sh000001", 30)
        self.assertEqual(payload["ma20_slope"], "up")
        self.assertIsNotNone(payload["ma20_change_pct_5d"])
        short = SERVER._build_index_payload(bars[-10:], "上证指数", "sh000001", 10)
        self.assertIsNone(short["ma20_slope"])
        self.assertIsNone(short["ma20_change_pct_5d"])

    def test_core_trend_label_mapping(self):
        self.assertEqual(SERVER._core_trend_label(
            {"latest_close": 100, "ma5": 98, "ma20": 90}), "above_ma5")
        self.assertEqual(SERVER._core_trend_label(
            {"latest_close": 96, "ma5": 98, "ma20": 90}), "break_ma5")
        self.assertEqual(SERVER._core_trend_label(
            {"latest_close": 85, "ma5": 88, "ma20": 90}), "break_ma20")
        self.assertEqual(SERVER._core_trend_label(
            {"latest_close": 100, "ma5": 98, "ma20": 99}), "mixed")
        self.assertIsNone(SERVER._core_trend_label({"latest_close": 100}))


class FullMarketSnapshotTest(unittest.TestCase):
    def setUp(self):
        SERVER.CACHE_STORE.clear()

    def tearDown(self):
        SERVER.CACHE_STORE.clear()

    @patch.object(SERVER, "http_get")
    def test_computes_low_position_spillover_and_big_face(self, mock_get):
        rows = []
        # 60 只低位上涨 + 40 只低位下跌 => 低位扩散 0.6
        for i in range(60):
            rows.append({"f12": f"60{i:04d}", "f14": "低位涨", "f2": 10.5, "f3": 1.2,
                         "f15": 10.6, "f18": 10.0, "f24": -12.0})
        for i in range(40):
            rows.append({"f12": f"61{i:04d}", "f14": "低位跌", "f2": 9.8, "f3": -0.8,
                         "f15": 10.0, "f18": 10.0, "f24": -5.0})
        # 50 只高位股；其中 1 只日内冲高 >=5% 后收跌 <=-3%（大面）
        for i in range(49):
            rows.append({"f12": f"62{i:04d}", "f14": "高位", "f2": 20.2, "f3": 1.0,
                         "f15": 20.3, "f18": 20.0, "f24": 30.0})
        rows.append({"f12": "629999", "f14": "大面", "f2": 19.3, "f3": -3.5,
                     "f15": 21.2, "f18": 20.0, "f24": 25.0})
        mock_get.return_value = json.dumps({"data": {"total": len(rows), "diff": rows}})

        res = SERVER.fetch_full_market_snapshot()
        self.assertEqual(res["data_status"], "ok")
        self.assertEqual(res["sample_count"], 150)
        self.assertEqual(res["low_position_sample"], 100)
        self.assertAlmostEqual(res["low_position_spillover"], 0.6, places=4)
        self.assertEqual(res["big_face_count"], 1)

    @patch.object(SERVER, "http_get", side_effect=OSError("down"))
    def test_unavailable_returns_error_not_estimated(self, mock_get):
        res = SERVER.fetch_full_market_snapshot()
        self.assertEqual(res["data_status"], "unavailable")
        self.assertIn("error", res)
        self.assertNotIn("low_position_spillover", res)


class LocalSectorSnapshotCacheTest(unittest.TestCase):
    def setUp(self):
        SERVER.CACHE_STORE.clear()
        self.tmpdir = tempfile.mkdtemp(prefix="sp-sector-cache-")
        self.env = patch.dict(os.environ, {"STOCK_PROMPT_SECTOR_CACHE_DIR": self.tmpdir})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        SERVER.CACHE_STORE.clear()

    def _persist(self, date_str, taxonomy, sectors, now):
        with patch.object(SERVER, "_now_cn", return_value=now):
            SERVER._persist_sector_flow_snapshot(
                {"source": "mock", "date": date_str, "sector_taxonomy": taxonomy}, sectors)

    def test_merges_same_taxonomy_snapshots_and_reports_observed_days(self):
        from datetime import datetime
        sectors_by_day = {
            "2026-12-08": [{"name": "半导体", "code": "BK1036", "net_inflow_billion": 5.0},
                           {"name": "通信设备", "code": "BK0448", "net_inflow_billion": 1.0}],
            "2026-12-09": [{"name": "半导体", "code": "BK1036", "net_inflow_billion": 8.0},
                           {"name": "通信设备", "code": "BK0448", "net_inflow_billion": 2.0}],
            "2026-12-10": [{"name": "半导体", "code": "BK1036", "net_inflow_billion": 6.0}],
        }
        for date_str, sectors in sectors_by_day.items():
            self._persist(date_str, "eastmoney_industry", sectors,
                          datetime.strptime(date_str, "%Y-%m-%d").replace(hour=15, minute=30))
        # 跨 taxonomy 快照不得被东财口径合并
        self._persist("2026-12-07", "ths_industry",
                      [{"name": "半导体", "code": "THS_881121", "net_inflow_billion": 99.0}],
                      datetime(2026, 12, 7, 15, 30))

        res = {
            "date": "2026-12-10",
            "sector_taxonomy": "eastmoney_industry",
            "top_inflow_sectors": [{"name": "半导体", "code": "BK1036"}],
            "top_outflow_sectors": [],
        }
        SERVER._merge_local_sector_history(
            res, sectors_by_day["2026-12-10"], "eastmoney_industry", 5, "2026-12-10")
        self.assertEqual(res["history_days_requested"], 5)
        self.assertEqual(res["history_days_observed"], 3)
        self.assertEqual(res["history_days"], 3)
        self.assertFalse(res["history_unavailable"])
        self.assertEqual(res["history_status"], "partial")
        self.assertEqual(res["observed_dates"], ["2026-12-08", "2026-12-09", "2026-12-10"])
        entry = res["top_inflow_sectors"][0]
        self.assertEqual(len(entry["history"]), 3)
        self.assertEqual(entry["history_source"], "local_snapshot_cache")
        self.assertEqual(entry["cum_net_inflow_billion"], 19.0)
        self.assertIn("2026-12-10", res["local_snapshot_rankings"])
        self.assertEqual(res["local_snapshot_rankings"]["2026-12-09"][0], "半导体")

    def test_cross_taxonomy_only_keeps_single_day(self):
        from datetime import datetime
        self._persist("2026-12-09", "ths_industry",
                      [{"name": "半导体", "code": "THS_881121", "net_inflow_billion": 99.0}],
                      datetime(2026, 12, 9, 15, 30))
        res = {
            "date": "2026-12-10",
            "sector_taxonomy": "eastmoney_industry",
            "top_inflow_sectors": [{"name": "半导体", "code": "BK1036"}],
            "top_outflow_sectors": [],
        }
        SERVER._merge_local_sector_history(
            res, [{"name": "半导体", "code": "BK1036", "net_inflow_billion": 6.0}],
            "eastmoney_industry", 5, "2026-12-10")
        entry = res["top_inflow_sectors"][0]
        self.assertNotIn("history", entry)
        self.assertEqual(res["history_days_observed"], 1)
        self.assertTrue(res["history_unavailable"])


class RotationFourLayerInputsTest(unittest.TestCase):
    def setUp(self):
        SERVER.CACHE_STORE.clear()

    def tearDown(self):
        SERVER.CACHE_STORE.clear()

    def _build_mocks(self):
        fund = {
            "source": "P3_THS_Sector_Fund_Flow",
            "data_status": "partial",
            "date": "2026-12-10",
            "sector_taxonomy": "ths_industry",
            "active_sectors_count": 9,
            "active_sectors_definition": "涨跌幅绝对值 >= 2.0% 的行业板块数",
            "defensive_flow": True,
            "defensive_net_inflow_billion": 12.5,
            "observed_dates": ["2026-12-10"],
            "history_days": 1,
            "history_unavailable": True,
            "top_inflow_sectors": [
                {"rank": 1, "name": "消费电子", "code": "THS_881124", "ths_code": "881124",
                 "change_pct": "+3.20%", "turnover_billion": "100.00 亿",
                 "net_inflow_billion": "+5.00 亿", "leading_stock": "立讯精密(002475)"},
                {"rank": 2, "name": "半导体", "code": "THS_881121", "ths_code": "881121",
                 "change_pct": "+2.10%", "turnover_billion": "80.00 亿",
                 "net_inflow_billion": "+3.00 亿", "leading_stock": "寒武纪(688256)"},
            ],
            "top_outflow_sectors": [
                {"rank": 1, "name": "银行", "code": "THS_881155", "ths_code": "881155",
                 "change_pct": "-1.10%", "turnover_billion": "60.00 亿",
                 "net_outflow_billion": "-2.00 亿", "leading_stock": "招商银行(600036)"},
            ],
        }
        idx_days = [{"date": d, "close": 3600.0 + i, "change_pct": "+0.20%"}
                    for i, d in enumerate(("2026-12-03", "2026-12-04", "2026-12-07",
                                           "2026-12-08", "2026-12-09", "2026-12-10"))]
        idx = {
            "data_status": "ok",
            "indices": {"SHCI": {
                "ma20_slope": "up", "ma20_change_pct_5d": 0.85,
                "days": idx_days,
            }},
        }
        breadth = {
            "data_status": "ok",
            "latest_exact_snapshot": {"date": "2026-12-10", "red_rate": "61.00%"},
            "days_window": [{"date": d, "red_rate": "60%"} for d in
                            ("2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08",
                             "2026-12-09", "2026-12-10")],
        }
        kline_by_name = {
            "消费电子": {
                "source": "P3_THS_Sector_Kline", "data_status": "ok",
                "sector_taxonomy": "ths_industry",
                "sector_name": "消费电子", "requested_name": "消费电子",
                "ths_code": "bk_881124", "valid_bars": 60,
                "latest_date": "2026-12-10", "latest_close": 100.0,
                "ma5": 98.0, "ma10": 95.0, "ma20": 90.0, "ma60": 80.0,
                "ma20_slope": "up", "ma20_change_pct_5d": 1.1,
                "recent_5d_return": "+5.20%", "recent_20d_return": "+12.00%",
                "recent_60d_return": "+25.00%", "avg_amount_5d_billion": 90.0,
                "new_high_shrink_days": 2, "consecutive_up_days": 4,
                "above_ma20_days": 7, "days_since_20d_low": 12,
            },
            "半导体": {
                "source": "P3_THS_Sector_Kline", "data_status": "ok",
                "sector_taxonomy": "ths_industry",
                "sector_name": "半导体", "requested_name": "半导体",
                "ths_code": "bk_881121", "valid_bars": 60,
                "latest_date": "2026-12-10", "latest_close": 95.0,
                "ma5": 96.0, "ma10": 94.0, "ma20": 92.0, "ma60": 85.0,
                "ma20_slope": "flat", "ma20_change_pct_5d": 0.05,
                "recent_5d_return": "+1.20%", "recent_20d_return": "+4.00%",
                "recent_60d_return": "+10.00%", "avg_amount_5d_billion": 70.0,
                "new_high_shrink_days": 0, "consecutive_up_days": 1,
                "above_ma20_days": 3, "days_since_20d_low": 4,
            },
        }
        ladder_today = {
            "data_status": "ok", "date": "20261210", "total_limit_up": 55, "max_height": 4,
            "ladder_distribution": [
                {"height": "4 连板", "count": 1, "all_leaders": ["某龙头(002475)"],
                 "industry_distribution": ["消费电子(3家)"]},
                {"height": "2 连板", "count": 8, "all_leaders": ["某二板(688256)"],
                 "industry_distribution": ["半导体(2家)"]},
            ],
        }
        ladder_prev = {
            "data_status": "ok", "date": "20261209", "total_limit_up": 50, "max_height": 3,
            "ladder_distribution": [
                {"height": "3 连板", "count": 1, "all_leaders": ["某龙头(002475)"]},
            ],
        }
        snapshot = {
            "data_status": "ok", "total_rows": 5100, "sample_count": 5100,
            "low_position_sample": 2000, "low_position_spillover": 0.62,
            "big_face_count": 7,
        }

        def sentiment(date_str=None):
            if date_str == "2026-12-09":
                return {"data_status": "ok", "total_turnover_billion": 12000.0,
                        "zt_count": 48, "dt_count": 4}
            return {"data_status": "ok", "total_turnover_billion": 15000.0,
                    "zt_count": 55, "dt_count": 3, "extreme_loss_inputs": {}}

        return fund, idx, breadth, kline_by_name, ladder_today, ladder_prev, snapshot, sentiment

    def test_four_layer_blocks_and_ths_taxonomy_isolation(self):
        fund, idx, breadth, kl, ladder_today, ladder_prev, snapshot, sentiment = self._build_mocks()

        with patch.object(SERVER, "fetch_sector_fund_flow", return_value=fund), \
             patch.object(SERVER, "fetch_index_kline", return_value=idx), \
             patch.object(SERVER, "fetch_market_breadth", return_value=breadth), \
             patch.object(SERVER, "_fetch_ths_native_sector_kline",
                          side_effect=lambda code, name, sector_code=None, count=60: kl.get(name)), \
             patch.object(SERVER, "fetch_limit_up_ladder",
                          side_effect=lambda date_str=None: ladder_today if date_str in (None, "2026-12-10")
                          else ladder_prev), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=sentiment), \
             patch.object(SERVER, "fetch_full_market_snapshot", return_value=snapshot), \
             patch.object(SERVER, "fetch_sector_limit_quality",
                          side_effect=AssertionError("同花顺口径不得调用东财封板质量")):

            res = SERVER.fetch_rotation_context(days=5, sector_count=10)

        payload = res["payload"]
        for key in ("timeframe_inputs", "rotation_effectiveness_inputs", "leader_core_inputs",
                    "migration_rankings", "rotation_state_inputs", "sei_inputs", "sei_inputs_source"):
            self.assertIn(key, payload)

        # 口径校验：同花顺原生 K 线，不再混用东财封板质量
        val = payload["dominant_sectors_kline"]["taxonomy_validation"]
        self.assertEqual(val["fund_taxonomy"], "ths_industry")
        self.assertEqual(val["kline_taxonomy"], "ths_industry")
        self.assertTrue(val["consistent"])
        self.assertEqual(val["mode"], "native_same_taxonomy")
        self.assertEqual(payload["dominant_sectors_kline"]["sectors"][0]["taxonomy"], "ths_industry")
        self.assertEqual(
            payload["sei_inputs_source"]["limit_quality_taxonomy_status"],
            "skipped_taxonomy_mismatch(ths_industry)")

        tf = payload["timeframe_inputs"]
        self.assertEqual(tf["duration_days"], 12)
        self.assertEqual(tf["trend_ma20_slope"], "up")
        self.assertEqual(tf["trend_ma20_slope_source"],
                         "dominant_sectors_kline[消费电子].ma20_slope")
        self.assertIsNone(tf["catalyst_scope"])
        self.assertIn("catalyst_scope", tf["unavailable"])
        self.assertTrue(tf["derivable_inputs_ready"])

        l2 = payload["rotation_effectiveness_inputs"]
        self.assertEqual(l2["active_sectors_count"], 9)
        self.assertAlmostEqual(l2["leader_turnover_share"], 100.0 / 15000.0 * 100, places=3)
        self.assertIsNone(l2["limit_up_clusters"])
        self.assertIn("limit_up_clusters", l2["unavailable"])
        self.assertAlmostEqual(l2["market_amount_ratio"], 1.25, places=4)

        l3 = payload["leader_core_inputs"]
        # Layer 3 的 core_* 必须是中军个股证据；板块指数趋势/板块净流入不得冒充
        self.assertIsNone(l3["core_trend"])
        self.assertIsNone(l3["core_net_flow"])
        self.assertIn("core_trend", l3["unavailable"])
        self.assertIn("core_net_flow", l3["unavailable"])
        self.assertIn("中军", l3["unavailable_reasons"]["core_trend"])
        self.assertEqual(l3["leader_state"], "limit_up")
        self.assertEqual(l3["leader_height"], 4)
        self.assertIsNone(l3["inner_up_ratio"])
        self.assertIn("inner_up_ratio", l3["unavailable"])
        self.assertFalse(l3["ready"])

        l4a = payload["migration_rankings"]
        self.assertEqual(l4a["dates"], ["2026-12-03", "2026-12-04", "2026-12-07",
                                        "2026-12-08", "2026-12-09", "2026-12-10"][-5:])
        self.assertEqual(len(l4a["daily_rankings"]), 5)
        self.assertEqual(l4a["days_observed"], 0)

        l4b = payload["rotation_state_inputs"]
        self.assertAlmostEqual(l4b["core_share"], 100.0 / 15000.0 * 100, places=3)
        self.assertEqual(l4b["positive_days"], 4)
        self.assertEqual(l4b["limit_up_count"], 55)
        self.assertTrue(l4b["defensive_flow"])
        self.assertIsNone(l4b["high_level_selloff"])
        self.assertTrue(l4b["low_position_inflow"])
        self.assertTrue(l4b["low_position_inflow_is_proxy"])
        self.assertEqual(l4b["proxy_evidence"]["big_face_count"], 7)

        sei = payload["sei_inputs"]["value"]
        self.assertEqual(sei["values"]["new_high_shrink_days"], 2)
        self.assertAlmostEqual(sei["values"]["low_position_spillover"], 0.62, places=4)
        self.assertIsNone(sei["values"]["break_rate"])
        self.assertIn("break_rate", sei["unavailable"])
        # 顶背离 20 + 缩量 20 + 断板 15 + 成交占比 20 + 低位扩散 10 = 85（缺炸板率 15）
        self.assertEqual(sei["derivable_points"], 85)

        self.assertEqual(res["date_consistency"]["blocks"]["sector_fund_flows"], "2026-12-10")
        self.assertTrue(res["date_consistency"]["consistent"])

    def test_eastmoney_name_mismatch_is_rejected(self):
        fund = {
            "source": "P3_Eastmoney_Sector_Fund_Flow", "data_status": "ok",
            "date": "2026-12-10", "sector_taxonomy": "eastmoney_industry",
            "active_sectors_count": 4,
            "top_inflow_sectors": [
                {"name": "半导体", "code": "BK1036", "turnover_billion": 480.0,
                 "net_inflow_billion": "+12.00 亿"},
                {"name": "电池", "code": "BK1033", "turnover_billion": 200.0,
                 "net_inflow_billion": "+3.00 亿"},
            ],
            "top_outflow_sectors": [],
        }
        idx = {"data_status": "ok", "indices": {"SHCI": {
            "days": [{"date": "2026-12-09", "close": 3600.0},
                     {"date": "2026-12-10", "close": 3610.0}]}}}
        breadth = {"data_status": "ok", "days_window": [{"date": "2026-12-10"}],
                   "latest_exact_snapshot": {"date": "2026-12-10", "red_rate": "50%"}}

        def sector_kline(sector, count=130, **kwargs):
            return {
                "data_status": "ok",
                "sector_taxonomy": "eastmoney_industry",
                "source": "P3_Eastmoney_Sector_KLine",
                "sector_name": "燃气" if sector == "电池" else sector,
                "sector_code": "BK1033" if sector == "电池" else "BK1036",
                "valid_bars": 60, "latest_close": 100.0, "ma5": 98.0, "ma20": 90.0,
                "recent_5d_return": "+2.00%",
            }

        with patch.object(SERVER, "fetch_sector_fund_flow", return_value=fund), \
             patch.object(SERVER, "fetch_index_kline", return_value=idx), \
             patch.object(SERVER, "fetch_market_breadth", return_value=breadth), \
             patch.object(SERVER, "fetch_sector_kline", side_effect=sector_kline), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_market_sentiment", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_full_market_snapshot", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value={"data_status": "unavailable"}):
            res = SERVER.fetch_rotation_context(days=5, sector_count=10)

        dominant = res["payload"]["dominant_sectors_kline"]
        self.assertEqual([item["name"] for item in dominant["sectors"]], ["半导体"])
        self.assertEqual(dominant["failed_sectors"], ["电池"])
        self.assertIn("taxonomy_mismatch", dominant["failed_reasons"]["电池"])
        self.assertFalse(dominant["taxonomy_validation"]["consistent"])
        self.assertEqual(len(dominant["taxonomy_validation"]["mismatched"]), 1)

    def test_eastmoney_fund_disables_ths_kline_primary_and_rejects_ths_payload(self):
        """东财资金流不得以同花顺 K 线冒充：请求时禁用 THS 主源，返回 THS 口径必须拒绝。"""
        fund = {
            "source": "P3_Eastmoney_Sector_Fund_Flow", "data_status": "ok",
            "date": "2026-12-10", "sector_taxonomy": "eastmoney_industry",
            "top_inflow_sectors": [
                {"name": "半导体", "code": "BK1036", "turnover_billion": 480.0,
                 "net_inflow_billion": "+12.00 亿"},
            ],
            "top_outflow_sectors": [],
        }
        idx = {"data_status": "ok", "indices": {"SHCI": {"days": [
            {"date": "2026-12-09", "close": 3600.0},
            {"date": "2026-12-10", "close": 3610.0},
        ]}}}
        breadth = {"data_status": "ok", "days_window": [{"date": "2026-12-10"}],
                   "latest_exact_snapshot": {"date": "2026-12-10", "red_rate": "50%"}}
        seen_kwargs = []

        def mislabeled_ths_kline(sector, count=130, **kwargs):
            seen_kwargs.append(kwargs)
            return {
                "source": "P3_THS_Sector_Kline", "data_status": "ok",
                "sector_taxonomy": "ths_industry", "sector_name": sector,
                "sector_code": "bk_881121", "valid_bars": 60,
                "latest_close": 100.0, "ma5": 98.0, "ma20": 90.0,
            }

        with patch.object(SERVER, "fetch_sector_fund_flow", return_value=fund), \
             patch.object(SERVER, "fetch_index_kline", return_value=idx), \
             patch.object(SERVER, "fetch_market_breadth", return_value=breadth), \
             patch.object(SERVER, "fetch_sector_kline", side_effect=mislabeled_ths_kline), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_market_sentiment", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_full_market_snapshot", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value={"data_status": "unavailable"}):
            res = SERVER.fetch_rotation_context(days=5, sector_count=10)

        self.assertEqual(seen_kwargs, [{"prefer_ths": False}])
        self.assertNotIn("dominant_sectors_kline", res["payload"])
        self.assertIn("dominant_sectors_kline", res["missing"])


if __name__ == "__main__":
    unittest.main()
