# -*- coding: utf-8 -*-
"""MarketGraph MCP 四个上下文型工具的单元测试集。"""

import importlib.util
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "mcp" / "marketgraph-mcp" / "server.py"
SPEC = importlib.util.spec_from_file_location("marketgraph_server", MODULE_PATH)
SERVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SERVER)


class MCPContextToolsTest(unittest.TestCase):
    def setUp(self):
        SERVER.CACHE_STORE.clear()
        SERVER._HOST_FAILURE_STATE.clear()
        SERVER._HOST_LAST_REQUEST.clear()
        self._sleep_patch = patch.object(SERVER.time, "sleep")
        self.sleep_mock = self._sleep_patch.start()

    def tearDown(self):
        self._sleep_patch.stop()
        SERVER.CACHE_STORE.clear()
        SERVER._HOST_FAILURE_STATE.clear()
        SERVER._HOST_LAST_REQUEST.clear()

    def test_context_tools_in_available_tools(self):
        """验证上下文和研究闭环工具已声明，且工具总数为 21。"""
        tools = SERVER.AVAILABLE_TOOLS
        self.assertEqual(len(tools), 21)
        tool_names = {t["name"] for t in tools}
        for expected in (
            "get_preopen_context",
            "get_close_review_context",
            "get_rotation_context",
            "get_stock_diagnostic_context",
            "save_artifact",
            "load_artifact",
            "evaluate_prediction",
            "render_report",
        ):
            self.assertIn(expected, tool_names)

    def test_preopen_context_aggregation_and_envelope(self):
        """测试 get_preopen_context 正常聚合核心指数、情绪、天梯、广度及板块。"""
        mock_idx = {
            "source": "P3_Tencent_Index_KLine", "data_status": "ok",
            "latest_date": "2026-09-10",
            "indices": {
                "SHCI": {
                    "name": "上证指数", "ts_code": "sh000001", "latest_close": 3950.0, "atr14": 35.0,
                    "days": [
                        {"date": "2026-09-09", "open": 3920.0, "close": 3930.0, "high": 3940.0, "low": 3915.0, "change_pct": "+0.26%"},
                        {"date": "2026-09-10", "open": 3940.0, "close": 3950.0, "high": 3960.0, "low": 3930.0, "change_pct": "+0.51%"},
                    ],
                },
            },
        }
        mock_sent = {
            "source": "P3_Eastmoney_Market_Sentiment", "data_status": "ok",
            "date": "2026-09-10", "total_turnover_billion": 1950.0,
            "limit_up_count": 70, "blown_ratio": "32.0%", "max_limit_ladder": 4,
        }
        mock_ladder = {
            "source": "P3_Eastmoney_Limit_Up_Ladder", "data_status": "ok",
            "date": "2026-09-10",
            "max_height": 4, "total_limit_up": 70,
            "ladder_distribution": {"4连板": 2, "3连板": 3},
            "highest_tier_stocks": [{"code": "600108", "name": "亚盛集团", "lbc": 4}],
        }
        # 与生产 fetch_market_breadth 的真实返回结构对齐：红盘率位于 latest_exact_snapshot.red_rate
        mock_breadth = {
            "source": "P3_Public_Financial_Gateways", "data_status": "ok",
            "latest_exact_snapshot": {
                "date": "2026-09-10", "up_count": 3200, "down_count": 1800,
                "flat_count": 120, "total_stocks": 5120, "red_rate": "62.50%",
            },
            "days_window": [{"date": "2026-09-10", "red_rate": "62.50%"}],
        }
        mock_quality = {"source": "P3_Eastmoney_Sector_Limit_Quality", "data_status": "ok", "seal_quality_score": 85.0}

        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=mock_ladder), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "_preopen_volume_block", return_value={
                 "date": "2026-09-10", "turnover_billion": 1950.0,
                 "avg_turnover_5d_billion": 1800.0, "ratio_5d": 1.0833,
                 "samples": 5, "basis": "test fixture", "source": "test",
             }), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=mock_quality):

            res = SERVER.fetch_preopen_context(indices=["SHCI"], sectors=["农业种植"])

            self.assertEqual(res["data_status"], "ok")
            self.assertEqual(res["source"], "P3_MarketGraph_Preopen")
            self.assertEqual(res["source_family"], "MarketGraph_Aggregator")
            self.assertEqual(res["data_date"], "2026-09-10")
            self.assertIn("indices", res["payload"])
            self.assertIn("sentiment", res["payload"])
            self.assertIn("ladder_summary", res["payload"])
            self.assertIn("breadth", res["payload"])
            self.assertIn("volume", res["payload"])
            self.assertEqual(res["payload"]["volume"]["ratio_5d"], 1.0833)
            self.assertIn("sectors_preview", res["payload"])
            self.assertEqual(res["missing"], [])

    def _close_review_mocks(self, index_date="2026-09-10", sent_date="20260910",
                            ladder_date="20260910", lhb_date="2026-09-10", quality_date="20260910"):
        """与生产形状一致的收盘复盘子源 mock（指数日期在 days[-1].date，无顶层 date/change_pct）。"""
        index_days = [
            {"date": "2026-09-09", "open": 3905.0, "close": 3900.0, "high": 3912.0, "low": 3890.0, "change_pct": "-0.10%"},
            {"date": index_date, "open": 3940.0, "close": 3933.0, "high": 3950.0, "low": 3915.0, "change_pct": "+0.85%"},
        ]
        mock_idx = {
            "source": "P3_Tencent_Index_Kline", "data_status": "ok",
            "indices": {"SHCI": {
                "name": "上证指数", "days": index_days, "latest_close": 3933.0,
                "atr14": 35.0, "atr14_pct": "0.89%", "ma5": 3920.0, "ma20": 3905.0, "ma60": None,
                "high_20d": 3950.0, "low_20d": 3890.0, "extreme_window_bars": 20, "extreme_window_is_20d": True,
            }},
        }
        mock_sent = {
            "source": "P3_Public_Financial_Gateways", "data_status": "ok", "date": sent_date,
            "zt_count": 70, "zb_count": 17, "dt_count": 12, "exact_break_rate": "19.54%",
            "total_turnover_billion": 1950.0, "sh_index_change": "+0.85%",
            "extreme_loss_inputs": {
                "limit_down_count": 12, "limit_down_sealed_amount_yi": 12.0,
                "nuclear_sealed_max_yi": 3.2, "nuclear_count_approx": 1, "big_face_count": None,
            },
        }
        mock_breadth = {
            "source": "P3_Public_Financial_Gateways", "data_status": "ok",
            "latest_exact_snapshot": {
                "date": index_date, "up_count": 1394, "down_count": 2706,
                "flat_count": 100, "total_stocks": 4200, "red_rate": "33.19%",
                "median_pct": -1.4, "median_precision": "1% 分桶内线性插值，误差约 ±0.5%",
            },
            "days_window": [{"date": index_date, "red_rate": "33.19%", "median_pct": -1.4,
                             "breadth_precision": "exact"}],
        }
        mock_fund = {
            "source": "P3_Eastmoney_Sector_Fund_Flow", "data_status": "ok",
            "sector_taxonomy": "eastmoney_industry",
            "top_inflow_sectors": [{"rank": 1, "name": "半导体", "code": "BK1036"}],
            "top_gainer_sectors": [{"rank": 1, "name": "农业种植", "code": "BK0425"}],
            "top_outflow_sectors": [{"rank": 1, "name": "医药生物", "code": "BK0465"}],
        }
        mock_ladder = {
            "source": "P3_Eastmoney_LimitUp_Ladder", "data_status": "ok", "date": ladder_date,
            "max_height": 4, "total_limit_up": 70,
            "ladder_distribution": [{"height": "4 连板", "count": 1}, {"height": "1 连板", "count": 15}],
        }
        mock_lhb = {"source": "P3_Eastmoney_Longhubang", "data_status": "ok", "date": lhb_date}
        mock_quality = {
            "source": "P3_Eastmoney_Sector_Limit_Quality", "data_status": "ok",
            "date": quality_date, "seal_quality_q": 78.0, "touched_count": 9,
            "sector_break_rate": "9.09%",
        }
        mock_sector_kline = {
            "source": "P3_Eastmoney_Sector_KLine", "data_status": "ok",
            "sector_name": "农业种植", "sector_code": "BK0425",
            "latest_date": quality_date, "latest_close": 1030.0,
            "amount_ratio_1d": 1.08, "avg_amount_5d_billion": 480.0,
            "ma5": 1010.0, "ma20": 960.0, "ma60": 900.0, "recent_5d_return": "+6.20%",
        }
        return (mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb,
                mock_quality, mock_sector_kline)

    def test_close_review_context_aggregation_and_conflict(self):
        """收盘证据包聚合、派生确定性块与同口径二八撕裂冲突判定。"""
        mocks = self._close_review_mocks()
        mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb, mock_quality, mock_sector_kline = mocks
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx) as idx_call, \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=mock_ladder), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=mock_lhb), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=mock_quality), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector_kline):

            res = SERVER.fetch_close_review_context(date_str="2026-09-10", top_sectors_count=3)

            self.assertEqual(res["data_status"], "ok")
            self.assertEqual(res["source"], "P3_MarketGraph_Close_Review")
            self.assertEqual(res["data_date"], "2026-09-10")
            self.assertEqual(res["requested_date"], "2026-09-10")
            self.assertEqual(res["date_consistency"]["blocks"]["indices"], "2026-09-10")
            # 冲突判定与 calculate_market_divergence_index 同口径（指数 >=0.2 且红盘率 <=35 或中位数 <=-1）
            self.assertTrue(any("extreme_polarization" in c for c in res["conflicts"]))
            # 指数窗口必须足以算出 ATR14 / MA20
            self.assertGreaterEqual(idx_call.call_args.kwargs.get("count", 0), 20)
            # 派生确定性块：假阳线审计与撕裂入参
            candle = res["payload"]["index_candle_audit"]["SHCI"]["value"]
            self.assertTrue(candle["is_fake_positive"])
            self.assertIn("intraday_pullback_pct", candle)
            inputs = res["payload"]["divergence_inputs"]
            self.assertEqual(inputs["index_pct"], 0.85)
            self.assertEqual(inputs["breadth_ratio"], 33.19)
            self.assertEqual(inputs["median_pct"], -1.4)
            # 封板质量取样口径为领涨榜
            self.assertEqual(res["payload"]["mainline_limit_quality_basis"], "top_gainer_sectors")
            self.assertIn("农业种植", res["payload"]["mainline_limit_quality"])
            self.assertIn("top_outflow_sectors", res["payload"])
            self.assertIn("extreme_loss_inputs", res["payload"]["sentiment"])
            # 主线板块量价与资金延续输入必须由证据包直接给出
            self.assertIn("mainline_sector_kline", res["payload"])
            continuity = res["payload"]["capital_continuity_inputs"]["农业种植"]
            self.assertEqual(continuity["amount_ratio"], 1.08)
            self.assertEqual(continuity["break_rate"], "9.09%")
            self.assertEqual(continuity["trigger_count"], 9)
            self.assertEqual(continuity["quality_status"], "ok")
            self.assertEqual(continuity["core_trend_hint"], "above_ma20")

    def test_close_review_partial_fund_flow_is_retained(self):
        """东财抖动走同花顺兜底时，强势板块榜单保留但显式 partial。"""
        mocks = self._close_review_mocks()
        mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb, mock_quality, mock_sector_kline = mocks
        partial_fund = dict(
            mock_fund, data_status="partial", sector_taxonomy="ths_industry",
            unavailable_sources=["eastmoney_main_net_flow(RemoteDisconnected)"],
        )
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=partial_fund), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=mock_ladder), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=mock_lhb), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=mock_quality), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector_kline):
            res = SERVER.fetch_close_review_context(date_str="2026-09-10", top_sectors_count=3)

        self.assertEqual(res["data_status"], "partial")
        self.assertIn("top_gainer_sectors", res["payload"])
        self.assertEqual(res["payload"]["sector_fund_flow_status"], "partial")
        self.assertTrue(any(item.startswith("sector_fund_flow(partial)") for item in res["missing"]))
        self.assertTrue(any("口径差异" in item for item in res["conflicts"]))

    def test_close_review_ladder_completeness_reads_lbc_height(self):
        """封板质量明细的连板高度字段是 lbc；只读 height 会让最高板恒为 1、梯队结构恒缺失。"""
        mocks = self._close_review_mocks()
        mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb, mock_quality, mock_sector_kline = mocks
        quality_with_stocks = dict(mock_quality, limit_up_stocks=[
            {"code": "000001", "name": "甲", "lbc": 1},
            {"code": "000002", "name": "乙", "lbc": 1},
            {"code": "000003", "name": "丙", "lbc": 2},
            {"code": "000004", "name": "丁", "lbc": 4},
        ])
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=mock_ladder), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=mock_lhb), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=quality_with_stocks), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector_kline):
            res = SERVER.fetch_close_review_context(date_str="2026-09-10", top_sectors_count=3)

        dimensions = res["payload"]["sector_quality_dimensions"]["农业种植"]
        completeness = dimensions["ladder_completeness"]
        self.assertEqual(completeness["max_height"], 4)
        self.assertEqual(completeness["consecutive_count"], 2)
        self.assertEqual(completeness["first_board_count"], 2)
        self.assertTrue(completeness["has_tier_structure"])

    def test_close_review_partial_quality_not_used_for_scoring(self):
        """封板质量 partial 只保留审计，不得进入可评分 Q。"""
        mocks = self._close_review_mocks()
        mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb, mock_quality, mock_sector_kline = mocks
        partial_quality = dict(mock_quality, data_status="partial", seal_quality_q=0.0)
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=mock_ladder), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=mock_lhb), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=partial_quality), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector_kline):
            res = SERVER.fetch_close_review_context(date_str="2026-09-10", top_sectors_count=3)

        self.assertNotIn("mainline_limit_quality", res["payload"])
        self.assertIn("mainline_limit_quality_partial", res["payload"])
        self.assertEqual(res["payload"]["mainline_limit_quality_status"], "unavailable")
        self.assertIn("mainline_limit_quality", res["missing"])
        self.assertIn("mainline_limit_quality(partial)", res["missing"])

    def test_close_review_quality_falls_back_to_inflow(self):
        """涨幅榜前 2 的 Q 全部失败时，回退主力净流入榜。"""
        mocks = self._close_review_mocks()
        mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb, mock_quality, mock_sector_kline = mocks
        def fake_quality(sector, date_str=None):
            if sector == "农业种植":
                raise RuntimeError("eastmoney blocked")
            return dict(mock_quality, sector=sector)
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=mock_ladder), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=mock_lhb), \
             patch.object(SERVER, "fetch_sector_limit_quality", side_effect=fake_quality), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector_kline):
            res = SERVER.fetch_close_review_context(date_str="2026-09-10", top_sectors_count=3)

        self.assertEqual(res["payload"]["mainline_limit_quality_basis"], "top_fund_flow_sectors")
        self.assertIn("半导体", res["payload"]["mainline_limit_quality"])
        coverage = res["payload"]["mainline_limit_quality_coverage"]
        self.assertEqual(coverage["usable_sectors"], ["半导体"])
        self.assertEqual(coverage["failed_sectors"][0]["sector"], "农业种植")

    def test_close_review_candidate_snapshots_include_gainers_and_lhb(self):
        """候选快照必须覆盖涨幅榜 leader 字段与龙虎榜净买前 3，不能被高标截断。"""
        mocks = self._close_review_mocks()
        mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb, mock_quality, mock_sector_kline = mocks
        fund = dict(mock_fund)
        fund["top_gainer_sectors"] = [{"rank": 1, "name": "农业种植", "leader": "凯撒旅业(000796)"}]
        fund["top_inflow_sectors"] = [{"rank": 1, "name": "半导体", "leading_stock": "交通银行(601328)"}]
        ladder = dict(mock_ladder, ladder_distribution=[
            {"height": "4 连板", "count": 1, "leaders": ["国光电器(002045)"]},
            {"height": "1 连板", "count": 15, "leaders": ["海汽集团(603069)"]},
        ])
        lhb = dict(mock_lhb, top_net_buy_stocks=[
            {"code": "002119", "name": "康强电子"},
            {"code": "002642", "name": "荣联科技"},
            {"code": "002017", "name": "东信和平"},
        ])

        def fake_quotes(symbols):
            return {
                c: {
                    "code": c, "name": f"股{c}", "price": 10.0, "change_pct": 5.0,
                    "turnover_billion": 1.0, "turnover_rate": "2%",
                    "float_market_cap_billion": 50.0, "is_capacity_core": False,
                    "core_role_tag": "常规标的", "date": "2026-09-10",
                }
                for c in symbols
            }

        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=fund), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=ladder), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=lhb), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=mock_quality), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector_kline), \
             patch.object(SERVER, "fetch_batch_quotes", side_effect=fake_quotes), \
             patch.object(SERVER, "fetch_stock_kline", return_value={
                 "moving_averages": {"ma5": 9.0, "ma10": 8.5, "ma20": 8.0},
                 "recent_5d_return": "+3.0%",
             }):
            res = SERVER.fetch_close_review_context(date_str="2026-09-10", top_sectors_count=3)

        snapshots = res["payload"].get("candidate_snapshots") or []
        codes = [item["code"] for item in snapshots]
        self.assertIn("000796", codes)
        self.assertIn("601328", codes)
        self.assertIn("002045", codes)
        self.assertIn("002119", codes)
        self.assertIn("002642", codes)
        self.assertIn("002017", codes)

    def test_close_review_no_date_rejects_stale_longhubang(self):
        """省略 date_str 时也必须按最新数据锚点剔除过期龙虎榜。"""
        mocks = self._close_review_mocks()
        mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb, mock_quality, mock_sector_kline = mocks
        stale_lhb = dict(mock_lhb, date="2015-07-07")
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=mock_ladder), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=stale_lhb), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=mock_quality), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector_kline):
            res = SERVER.fetch_close_review_context(top_sectors_count=3)

        self.assertNotIn("longhubang", res["payload"])
        self.assertIn("longhubang(date_mismatch:2015-07-07)", res["missing"])
        self.assertTrue(any("最新数据锚点" in item for item in res["conflicts"]))
        self.assertEqual(res["date_consistency"]["blocks"]["longhubang"], "2015-07-07")

    def test_close_review_context_blocks_cross_date_stitching(self):
        """请求历史日期时，日期不一致或无法核验的子块必须按缺失处理。"""
        mocks = self._close_review_mocks()
        mock_idx, mock_sent, mock_breadth, mock_fund, mock_ladder, mock_lhb, mock_quality, mock_sector_kline = mocks
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=dict(mock_sent, date="20260909")), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=dict(mock_ladder, date="20260909")), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=dict(mock_lhb, date="2026-09-09")), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=dict(mock_quality, date="20260909")), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector_kline):

            res = SERVER.fetch_close_review_context(date_str="2026-09-09", top_sectors_count=3)

            self.assertEqual(res["data_status"], "partial")
            for block in ("indices", "breadth", "top_fund_flow_sectors"):
                self.assertNotIn(block, res["payload"])
            self.assertIn("sentiment", res["payload"])
            self.assertIn("limit_up_ladder", res["payload"])
            self.assertTrue(any("date_mismatch" in item for item in res["missing"]))
            self.assertTrue(any("date_unverifiable" in item for item in res["missing"]))
            self.assertTrue(any("禁止跨日拼接" in c for c in res["conflicts"]))
            self.assertEqual(res["date_consistency"]["requested_date"], "2026-09-09")
            self.assertNotIn("divergence_inputs", res["payload"])

    def test_close_review_context_rejects_invalid_date(self):
        res = SERVER.fetch_close_review_context(date_str="2026-09-1")
        self.assertEqual(res["data_status"], "unavailable")
        self.assertIn("date_str", res["error"])

    def test_index_helpers_read_production_shape(self):
        """生产 payload 没有顶层 date / change_pct，真实值在 days[-1]。"""
        payload = {"indices": {"SHCI": {
            "days": [{"date": "2026-09-09", "change_pct": "-0.10%"},
                     {"date": "2026-09-10", "change_pct": "+0.85%"}],
        }}}
        self.assertEqual(SERVER.index_latest_date(payload), "2026-09-10")
        self.assertEqual(SERVER._index_latest_change_pct(payload["indices"]["SHCI"]), 0.85)

    def test_rotation_context_aggregation(self):
        """测试 get_rotation_context 聚合资金、指数、广度趋势与主线板块量价（5 区块契约）。"""
        mock_fund = {
            "source": "P3_Eastmoney_Sector_Fund_Flow", "data_status": "ok", "date": "2026-09-10",
            "timestamp": "2026-09-10 15:00:00", "history_days": 5,
            "top_inflow_sectors": [
                {"rank": 1, "name": "半导体", "code": "BK1036", "change_pct": "+2.1%"},
                {"rank": 2, "name": "通信设备", "code": "BK0448", "change_pct": "+1.6%"},
            ],
        }
        mock_idx = {
            "source": "P3_Tencent_Index_KLine", "data_status": "ok", "latest_date": "2026-09-10",
            "indices": {"SHCI": {
                "name": "上证指数", "change_pct": "+0.5%",
                "days": [
                    {"date": f"2026-09-{day:02d}", "open": 3900.0 + day, "close": 3905.0 + day,
                     "high": 3910.0 + day, "low": 3895.0 + day, "change_pct": "+0.50%"}
                    for day in range(6, 11)
                ],
            }},
        }
        mock_breadth = {
            "source": "P3_Public_Financial_Gateways", "data_status": "ok",
            "latest_exact_snapshot": {
                "date": "2026-09-10", "up_count": 2980, "down_count": 2040,
                "flat_count": 80, "total_stocks": 5100, "red_rate": "58.43%",
            },
            "days_window": [
                {"date": f"2026-09-{day:02d}", "red_rate": "58.43%"} for day in range(6, 11)
            ],
        }
        mock_sector_kline = {
            "source": "P3_Eastmoney_Sector_KLine", "data_status": "ok", "sector_name": "半导体",
            "sector_taxonomy": "eastmoney_industry",
            "sector_code": "BK1036", "valid_bars": 120, "recent_5d_return": "+6.20%",
            "recent_20d_return": "+12.40%", "recent_60d_return": "+25.10%",
            "ma5": 1010.0, "ma10": 990.0, "ma20": 960.0, "ma60": 900.0, "latest_close": 1030.0,
            "avg_amount_5d_billion": 480.0,
        }

        with patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_kline",
                          side_effect=lambda sector, count=130, **kwargs: {**mock_sector_kline, "sector_name": sector}), \
             patch.object(SERVER, "fetch_full_market_snapshot", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_market_sentiment", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value={"data_status": "unavailable"}):

            res = SERVER.fetch_rotation_context(days=5, sector_count=10)
            self.assertEqual(res["data_status"], "ok")
            self.assertEqual(res["source"], "P3_MarketGraph_Rotation")
            for section in ("sector_fund_flows", "index_trend", "breadth_trend",
                            "dominant_sectors_kline", "coverage_audit"):
                self.assertIn(section, res["payload"])
            self.assertEqual(res["missing"], [])
            dominant = res["payload"]["dominant_sectors_kline"]
            self.assertEqual(len(dominant["sectors"]), 2)
            self.assertEqual(dominant["sectors"][0]["ma_alignment"].split(":")[0], "bullish_alignment")
            audit = res["payload"]["coverage_audit"]
            self.assertEqual(audit["section_coverage_pct"], 100.0)
            self.assertEqual(audit["score_gate"], "enabled")
            self.assertAlmostEqual(sum(audit["planned_weights"]), 1.0, places=5)

    def test_rotation_context_weight_monotonic_and_gate(self):
        """测试轮动权重按近期不低于远期生成，且分块覆盖率不足时关闭量化分。"""
        weights = SERVER._rotation_weights(5)
        self.assertEqual(len(weights), 5)
        self.assertTrue(all(weights[i] <= weights[i + 1] for i in range(4)))
        self.assertAlmostEqual(sum(weights), 1.0, places=5)

        # days>5（调用方允许 2..10）走线性内插分支，须同样满足单调递增与归一化
        for days in range(2, 11):
            ramp = SERVER._rotation_weights(days)
            self.assertEqual(len(ramp), days)
            self.assertTrue(all(ramp[i] <= ramp[i + 1] for i in range(days - 1)),
                            f"days={days} 权重非单调递增: {ramp}")
            self.assertAlmostEqual(sum(ramp), 1.0, places=5, msg=f"days={days} 未归一化")

        mock_fund = {
            "source": "P3_Eastmoney_Sector_Fund_Flow", "data_status": "ok", "date": "2026-09-10",
            "top_inflow_sectors": [{"rank": 1, "name": "半导体", "code": "BK1036"}],
        }
        mock_idx = {"source": "P3_Tencent_Index_KLine", "data_status": "ok", "latest_date": "2026-09-10"}
        mock_breadth = {
            "source": "P3_Public_Financial_Gateways", "data_status": "ok",
            "latest_exact_snapshot": {"date": "2026-09-10", "up_count": 2500,
                                      "down_count": 2500, "flat_count": 100,
                                      "total_stocks": 5100, "red_rate": "49.02%"},
            "days_window": [{"date": "2026-09-10", "red_rate": "49.02%"}],
        }

        with patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_kline", side_effect=RuntimeError("blocked")), \
             patch.object(SERVER, "fetch_full_market_snapshot", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_market_sentiment", return_value={"data_status": "unavailable"}):

            res = SERVER.fetch_rotation_context(days=5, sector_count=10)
            audit = res["payload"]["coverage_audit"]
            self.assertEqual(audit["section_coverage_pct"], 75.0)
            self.assertFalse(audit["mainline_block_present"])
            self.assertEqual(audit["score_gate"], "disabled_qualitative_only")
            self.assertIn("dominant_sectors_kline", res["missing"])

    def test_rotation_context_intraday_excludes_unfinished_day(self):
        """盘中调用必须剔除当日未完成 bar、锚定上一交易日并强制 partial。"""
        dates = ["2026-09-03", "2026-09-04", "2026-09-07", "2026-09-08",
                 "2026-09-09", "2026-09-10", "2026-09-11"]
        mock_idx = {
            "source": "P3_Tencent_Index_KLine", "data_status": "ok",
            "indices": {"SHCI": {
                "name": "上证指数",
                "days": [
                    {"date": day, "open": 3900.0 + i, "close": 3905.0 + i, "high": 3910.0 + i,
                     "low": 3895.0 + i, "change_pct": "+0.50%"}
                    for i, day in enumerate(dates)
                ],
            }},
        }
        mock_breadth = {
            "data_status": "ok",
            "latest_exact_snapshot": {"date": "2026-09-11", "red_rate": "50.00%"},
            "days_window": [{"date": day, "red_rate": "50.00%"} for day in dates],
        }
        mock_fund = {
            "data_status": "ok", "timestamp": "2026-09-11 12:00:00", "history_days": 5,
            "top_inflow_sectors": [{"name": "半导体", "code": "BK1036"}],
        }
        mock_sector = {
            "data_status": "ok", "sector_name": "半导体", "sector_code": "BK1036",
            "valid_bars": 120, "latest_close": 1030.0, "ma5": 1010.0, "ma20": 960.0, "ma60": 900.0,
        }
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector), \
             patch.object(SERVER, "fetch_full_market_snapshot", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_market_sentiment", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "_now_cn", return_value=datetime(2026, 9, 11, 12, 0)):
            res = SERVER.fetch_rotation_context(days=5, sector_count=10)

        self.assertEqual(res["data_date"], "2026-09-10")
        self.assertEqual(res["requested_date"], "2026-09-10")
        self.assertEqual(res["data_status"], "partial")
        audit = res["payload"]["coverage_audit"]
        self.assertTrue(audit["intraday_incomplete"])
        self.assertEqual(audit["score_gate"], "disabled_qualitative_only")
        self.assertEqual(audit["component_days"]["index_trend"], 5)
        self.assertIn("completed_trading_day", res["missing"])
        self.assertFalse(res["date_consistency"]["consistent"])

    def test_rotation_context_two_day_history_blocks_gate(self):
        """只有 2 天历史时，即使板块齐全也不得开量化分闸。"""
        mock_idx = {
            "data_status": "ok",
            "indices": {"SHCI": {
                "name": "上证指数",
                "days": [
                    {"date": day, "open": 3900.0, "close": 3905.0, "high": 3910.0, "low": 3895.0,
                     "change_pct": "+0.50%"}
                    for day in ("2026-09-09", "2026-09-10")
                ],
            }},
        }
        mock_breadth = {
            "data_status": "ok",
            "latest_exact_snapshot": {"date": "2026-09-10", "red_rate": "50.00%"},
            "days_window": [{"date": "2026-09-09"}, {"date": "2026-09-10"}],
        }
        mock_fund = {
            "data_status": "ok", "timestamp": "2026-09-10 15:00:00", "history_days": 2,
            "top_inflow_sectors": [{"name": "半导体", "code": "BK1036"}],
        }
        mock_sector = {
            "data_status": "ok", "sector_name": "半导体", "sector_code": "BK1036",
            "valid_bars": 120, "latest_close": 1030.0, "ma5": 1010.0, "ma20": 960.0, "ma60": 900.0,
        }
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=mock_fund), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector), \
             patch.object(SERVER, "fetch_full_market_snapshot", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_market_sentiment", return_value={"data_status": "unavailable"}):
            res = SERVER.fetch_rotation_context(days=5, sector_count=10)

        audit = res["payload"]["coverage_audit"]
        self.assertEqual(audit["days_observed"], 2)
        self.assertEqual(audit["weighted_coverage_pct"], 70.0)
        self.assertEqual(audit["score_gate"], "disabled_qualitative_only")

    def test_rotation_context_gate_blocks_partial_or_date_mismatch_fund(self):
        """score_gate 必须遵守资金数据隔离：partial 或日期冲突时不得开启量化分。"""
        dates = [f"2026-09-{day:02d}" for day in range(6, 11)]
        base_fund = {
            "source": "P3_Eastmoney_Sector_Fund_Flow", "data_status": "ok", "date": "2026-09-10",
            "sector_taxonomy": "eastmoney_industry", "history_days": 5,
            "observed_dates": dates,
            "top_inflow_sectors": [
                {"rank": 1, "name": "半导体", "code": "BK1036", "change_pct": "+2.1%"},
                {"rank": 2, "name": "通信设备", "code": "BK0448", "change_pct": "+1.6%"},
            ],
        }
        mock_idx = {
            "source": "P3_Tencent_Index_KLine", "data_status": "ok", "latest_date": "2026-09-10",
            "indices": {"SHCI": {"name": "上证指数", "days": [
                {"date": d, "open": 3900.0, "close": 3905.0, "high": 3910.0, "low": 3895.0,
                 "change_pct": "+0.50%"} for d in dates
            ]}},
        }
        mock_breadth = {
            "source": "P3_Public_Financial_Gateways", "data_status": "ok",
            "latest_exact_snapshot": {"date": "2026-09-10", "up_count": 2500, "down_count": 2500,
                                      "flat_count": 100, "total_stocks": 5100, "red_rate": "49.02%"},
            "days_window": [{"date": d, "red_rate": "49.02%"} for d in dates],
        }
        mock_sector_kline = {
            "source": "P3_Eastmoney_Sector_KLine", "data_status": "ok",
            "sector_taxonomy": "eastmoney_industry", "valid_bars": 120,
            "recent_5d_return": "+6.20%", "recent_20d_return": "+12.40%",
            "recent_60d_return": "+25.10%", "ma5": 1010.0, "ma10": 990.0,
            "ma20": 960.0, "ma60": 900.0, "latest_close": 1030.0, "avg_amount_5d_billion": 480.0,
        }

        cases = [
            ("partial", dict(base_fund, data_status="partial"), "data_status"),
            ("date_mismatch", dict(base_fund, date="2026-09-09",
                                   observed_dates=["2026-09-03", "2026-09-04", "2026-09-07",
                                                   "2026-09-08", "2026-09-09"]), "日期"),
        ]
        for label, fund, note_keyword in cases:
            with self.subTest(case=label):
                with patch.object(SERVER, "fetch_sector_fund_flow", return_value=fund), \
                     patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
                     patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
                     patch.object(SERVER, "fetch_sector_kline",
                                  side_effect=lambda sector, count=130, **kwargs: {
                                      **mock_sector_kline, "sector_name": sector,
                                  }), \
                     patch.object(SERVER, "fetch_full_market_snapshot",
                                  return_value={"data_status": "unavailable"}), \
                     patch.object(SERVER, "fetch_limit_up_ladder",
                                  return_value={"data_status": "unavailable"}), \
                     patch.object(SERVER, "fetch_market_sentiment",
                                  return_value={"data_status": "unavailable"}), \
                     patch.object(SERVER, "fetch_sector_limit_quality",
                                  return_value={"data_status": "unavailable"}):
                    res = SERVER.fetch_rotation_context(days=5, sector_count=10)
                audit = res["payload"]["coverage_audit"]
                self.assertEqual(audit["score_gate"], "disabled_qualitative_only")
                self.assertIn(note_keyword, audit["gate_note"])
                if label == "date_mismatch":
                    self.assertFalse(res["date_consistency"]["consistent"])

    def test_stock_diagnostic_context_aggregation(self):
        """测试 get_stock_diagnostic_context 聚合个股八层诊断所需数据。"""
        mock_quote = {"source": "P3_Tencent_Public_Gateway", "data_status": "ok", "date": "2026-09-10", "current_price": 50.0, "turnover_rate": "4.2%"}
        mock_kline = {"source": "P3_Tencent_Qfq_Kline", "data_status": "ok", "latest_kline_date": "2026-09-10", "valid_bars": 750, "adjustment": "qfq", "weekly_timeframe": {"weekly_alignment": "bullish"}}
        mock_quality = {"source": "P3_Eastmoney_Financial_Quality", "data_status": "ok", "roe": 18.5, "financial_summary": {"net_profit_yoy": "18.0%"}}
        mock_timeline = {"source": "P3_Eastmoney_Intraday_Timeline", "data_status": "ok"}
        mock_lhb = {"source": "P3_Eastmoney_Longhubang", "data_status": "ok"}
        mock_idx = {"source": "P3_Tencent_Index_KLine", "data_status": "ok", "indices": {"CSIALL": {"close": 5200.0}}}
        mock_sector = {"source": "P3_Eastmoney_Sector_KLine", "data_status": "ok", "sector": "通信设备"}

        with patch.object(SERVER, "fetch_stock_quote", return_value=mock_quote), \
             patch.object(SERVER, "fetch_stock_kline", return_value=mock_kline), \
             patch.object(SERVER, "fetch_company_quality", return_value=mock_quality), \
             patch.object(SERVER, "fetch_stock_timeline", return_value=mock_timeline), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=mock_lhb), \
             patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "ok", "ladder_distribution": []}):

            res = SERVER.fetch_stock_diagnostic_context(
                "300308", benchmark="CSIALL", sector="通信设备",
                archetype_hints={"sector_role": "capacity_anchor", "range_days": 60},
                position_context={
                    "position_state": "watching", "holding_horizon": "trend",
                    "risk_tolerance": "medium", "ignored_extension": "safe",
                },
            )
            self.assertEqual(res["data_status"], "ok")
            self.assertEqual(res["source"], "P3_MarketGraph_Stock_Diagnostic")
            self.assertIn("quote", res["payload"])
            self.assertIn("kline_structure", res["payload"])
            self.assertIn("company_quality", res["payload"])
            self.assertIn("timeline", res["payload"])
            self.assertIn("longhubang", res["payload"])
            self.assertIn("benchmark_kline", res["payload"])
            self.assertEqual(res["payload"]["data_mode"]["value"]["mode"], "full")
            self.assertEqual(res["payload"]["archetype"]["value"]["archetype"], "institutional_trend")
            self.assertEqual(res["payload"]["selected_model"]["value"]["model_selected"], "institutional-trend-v1")
            self.assertEqual(res["payload"]["position_context"]["value"]["scenario"], "entry_observation_plan")
            self.assertEqual(res["payload"]["wyckoff_applicability"]["value"]["applicability"], "applicable")

    def test_stock_diagnostic_all_core_failure_returns_unavailable(self):
        """核心真实数据块全部失败时，信封须判 unavailable 而非被合成块掩盖成 partial。"""
        with patch.object(SERVER, "fetch_stock_quote", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_stock_kline", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_company_quality", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_stock_timeline", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value={"error": "down"}), \
             patch.object(SERVER, "fetch_index_kline", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_sector_kline", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_sector_fund_flow", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_limit_up_ladder", side_effect=RuntimeError("down")):

            res = SERVER.fetch_stock_diagnostic_context("300308", sector="通信设备")

            self.assertEqual(res["data_status"], "unavailable")
            self.assertIs(res["core_data_available"], False)
            self.assertIn("core_data_unavailable", res["missing"])
            # 合成/派生块仍保留，供消费方直接读取，但不得因此抬高数据状态
            for derived in ("data_mode", "archetype", "wyckoff_applicability",
                            "position_context", "seat_evidence", "chip_structure"):
                self.assertIn(derived, res["payload"])
            for core in ("quote", "kline_structure", "company_quality",
                         "timeline", "benchmark_kline", "sector_kline"):
                self.assertNotIn(core, res["payload"])

    def test_stock_diagnostic_reads_real_lhb_seat_fields(self):
        """机构净买入与席位证据必须解析生产龙虎榜的 net_wan/top5_* 字段。"""
        mock_quote = {"data_status": "ok", "date": "2026-09-10", "current_price": 50.0, "turnover_rate": "4.2%"}
        mock_kline = {"data_status": "ok", "valid_bars": 750, "adjustment": "qfq"}
        mock_quality = {"data_status": "ok", "financial_summary": {"net_profit_yoy": "18.0%"}}
        mock_timeline = {"data_status": "ok"}
        mock_lhb = {
            "data_status": "ok",
            "org_seat_net_wan": "+2000.00 万元",
            "org_seat_net_details": [
                {"seat_name": "机构专用", "net_wan": "+2000.00 万"},
            ],
            "top5_buyers": [
                {"seat_name": "机构专用", "net_wan": "+5000.00 万"},
                {"seat_name": "某机构营业部", "net_wan": "+100.00 万"},
            ],
            "top5_sellers": [
                {"seat_name": "机构专用", "net_wan": "-3000.00 万"},
            ],
        }
        mock_idx = {"data_status": "ok", "indices": {"CSIALL": {"close": 5200.0}}}
        mock_sector = {"data_status": "ok", "sector": "通信设备"}
        with patch.object(SERVER, "fetch_stock_quote", return_value=mock_quote), \
             patch.object(SERVER, "fetch_stock_kline", return_value=mock_kline), \
             patch.object(SERVER, "fetch_company_quality", return_value=mock_quality), \
             patch.object(SERVER, "fetch_stock_timeline", return_value=mock_timeline), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=mock_lhb), \
             patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_sector_kline", return_value=mock_sector), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "unavailable"}):
            res = SERVER.fetch_stock_diagnostic_context(
                "300308", benchmark="CSIALL", sector="通信设备",
            )

        payload = res["payload"]
        hints = payload["archetype_hints"]
        self.assertEqual(hints["values"]["institutional_net_buy"], 2000.0)
        self.assertEqual(hints["sources"]["institutional_net_buy"], "derived_longhubang_org_seats")
        seat_evidence = payload["seat_evidence"]
        self.assertEqual(seat_evidence["status"], "complete")
        institutional = seat_evidence["value"]["institutional"]
        self.assertEqual(len(institutional), 2)
        self.assertEqual([item["net_buy"] for item in institutional], [5000.0, -3000.0])
        unclassified = seat_evidence["value"]["unclassified"]
        self.assertEqual(unclassified[0]["seat_name"], "某机构营业部")
        self.assertEqual(unclassified[0]["net_buy"], 100.0)

    def test_core_result_ready_strict_gate(self):
        """_core_result_ready 只接受归一为 ok 且无 error 的子源结果。"""
        self.assertTrue(SERVER._core_result_ready({"data_status": "ok"}))
        self.assertFalse(SERVER._core_result_ready({"data_status": "partial"}))
        self.assertFalse(SERVER._core_result_ready({"data_status": None}))
        self.assertFalse(SERVER._core_result_ready({"data_status": "ok", "error": "上游超时"}))
        self.assertFalse(SERVER._core_result_ready(None))

    def test_preopen_partial_sentiment_is_retained_but_flagged(self):
        """partial 情绪保留用于定性（E4），但必须显式标 partial；天梯/广度仍按缺失处理。"""
        mock_idx = {
            "data_status": "ok", "indices": {"SHCI": {"close": 3950.0, "date": "2026-09-10"}},
        }
        partial = {"data_status": "partial", "derived": "看似有数据", "date": "2026-09-10"}
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=partial), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=partial), \
             patch.object(SERVER, "fetch_market_breadth", return_value=partial):
            res = SERVER.fetch_preopen_context()

        self.assertEqual(res["data_status"], "partial")
        self.assertIs(res["core_data_available"], True)
        self.assertIn("indices", res["payload"])
        self.assertIn("sentiment", res["payload"])
        self.assertEqual(res["payload"]["sentiment"]["data_status"], "partial")
        for derived_key in ("ladder_summary", "breadth"):
            self.assertNotIn(derived_key, res["payload"])
        self.assertIn("sentiment(partial)", res["missing"])

    def test_close_review_all_partial_keeps_partial_blocks(self):
        """所有子源 partial 时：情绪与资金流保留用于定性，其余核心块仍按缺失处理。"""
        partial = {"data_status": "partial", "derived": "派生字段恒存在"}
        with patch.object(SERVER, "fetch_index_kline", return_value=partial), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=partial), \
             patch.object(SERVER, "fetch_market_breadth", return_value=partial), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value=partial), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value=partial), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value=partial), \
             patch.object(SERVER, "fetch_sector_limit_quality", return_value=partial):
            res = SERVER.fetch_close_review_context()

        self.assertEqual(res["data_status"], "partial")
        self.assertIs(res["core_data_available"], True)
        self.assertIn("top_fund_flow_sectors", res["payload"])
        self.assertIn("sentiment", res["payload"])
        self.assertTrue(any(item.startswith("sector_fund_flow(partial)") for item in res["missing"]))
        self.assertIn("sentiment(partial)", res["missing"])
        for key in ("indices", "breadth", "limit_up_ladder"):
            self.assertNotIn(key, res["payload"])

    def test_rotation_partial_subsource_not_in_precise_payload(self):
        """partial 资金流保留用于定性分析，但必须显式降级且不得触发量化分。"""
        mock_idx = {
            "data_status": "ok",
            "indices": {"SHCI": {"date": "2026-09-10", "close": 3950.0}},
        }
        mock_breadth = {"data_status": "ok", "days_window": [{"date": "2026-09-10"}]}
        partial_fund = {"data_status": "partial", "top_inflow_sectors": [{"name": "半导体"}]}
        with patch.object(SERVER, "fetch_sector_fund_flow", return_value=partial_fund), \
             patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_breadth", return_value=mock_breadth), \
             patch.object(SERVER, "fetch_sector_kline", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_full_market_snapshot", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "unavailable"}), \
             patch.object(SERVER, "fetch_market_sentiment", return_value={"data_status": "unavailable"}):
            res = SERVER.fetch_rotation_context()

        self.assertIs(res["core_data_available"], True)
        self.assertIn("sector_fund_flows", res["payload"])
        self.assertEqual(res["payload"]["sector_fund_flows"]["data_status"], "partial")
        self.assertTrue(any(m.startswith("sector_fund_flows(partial)") for m in res["missing"]))
        self.assertEqual(res["payload"]["coverage_audit"]["score_gate"], "disabled_qualitative_only")

    def test_envelope_core_data_available_forces_unavailable(self):
        """_make_context_envelope 在 core_data_available=False 时强制 unavailable。"""
        env = SERVER._make_context_envelope(
            "Stock_Diagnostic", {"synthetic": 1}, ["quote"],
            core_data_available=False,
        )
        self.assertEqual(env["data_status"], "unavailable")
        self.assertIs(env["core_data_available"], False)

        # 未显式传入时不引入该字段，保持其它上下文行为不变
        env2 = SERVER._make_context_envelope("Preopen", {"a": 1}, ["b"])
        self.assertEqual(env2["data_status"], "partial")
        self.assertNotIn("core_data_available", env2)

    def test_breadth_red_ratio_reads_production_shape(self):
        """breadth_red_ratio 须能解析生产真实结构，缺失 red_rate 时由涨跌家数现算。"""
        # 1. 精确快照 red_rate 优先
        self.assertAlmostEqual(
            SERVER.breadth_red_ratio({"latest_exact_snapshot": {"red_rate": "33.19%"}}),
            33.19, places=2,
        )
        # 2. red_rate 缺失时由 up/down 现算
        self.assertAlmostEqual(
            SERVER.breadth_red_ratio({"latest_exact_snapshot": {"up_count": 1400, "down_count": 2600}}),
            35.0, places=4,
        )
        # 3. 只有历史窗口时取最后一日的 red_rate
        self.assertAlmostEqual(
            SERVER.breadth_red_ratio({"days_window": [{"red_rate": "55.00%"}]}),
            55.0, places=2,
        )
        # 4. 无法解析返回 None（而非乐观默认 50%）
        self.assertIsNone(SERVER.breadth_red_ratio({"data_status": "ok"}))
        self.assertIsNone(SERVER.breadth_red_ratio(None))

    def test_preopen_volume_block_uses_five_day_average(self):
        dates = [f"2026-09-0{day}" for day in range(4, 10)]
        mapping = {date: 100.0 for date in dates[:5]}
        mapping[dates[-1]] = 110.0
        with patch.object(SERVER, "_session_dates_ending_at", return_value=dates), \
             patch.object(SERVER, "_historical_turnovers_from_index",
                          return_value=(mapping, "test_source")):
            block = SERVER._preopen_volume_block({"indices": {}}, dates[-1])
        self.assertIsNotNone(block)
        self.assertEqual(block["date"], "2026-09-09")
        self.assertAlmostEqual(block["avg_turnover_5d_billion"], 100.0)
        self.assertAlmostEqual(block["ratio_5d"], 1.1)
        self.assertEqual(block["samples"], 5)

    def test_wyckoff_macro_phase_requires_long_term_evidence(self):
        """无年线证据（有效K线不足 200 根）时不得默认断言牛市主升。"""
        bars = []
        price = 10.0
        for _ in range(30):
            price += 0.1
            bars.append({"open": price - 0.05, "high": price + 0.1,
                         "low": price - 0.1, "close": price, "volume": 10000.0})
        sig = SERVER.compute_wyckoff_signals(
            bars, ma20=11.0, ma50=10.0, ma120=None, ma250=None, ma500=None,
            atr14=0.3, latest_close=price, bias_ma20=2.0,
            high_year=price, low_year=8.0, high_3y=price, low_3y=8.0,
        )
        self.assertEqual(sig["macro_wyckoff_phase"], "STAGE_UNKNOWN_INSUFFICIENT_LONG_TERM")
        self.assertIsNotNone(sig["macro_phase_note"])
        self.assertNotIn("MARKUP_BULLISH", sig["macro_wyckoff_phase"])

    def test_wyckoff_macro_phase_uses_year_line_when_available(self):
        """有年线/两年线证据时正常判定，macro_phase_note 保持为空。"""
        bars = []
        price = 10.0
        for _ in range(30):
            price += 0.1
            bars.append({"open": price - 0.05, "high": price + 0.1,
                         "low": price - 0.1, "close": price, "volume": 10000.0})
        sig = SERVER.compute_wyckoff_signals(
            bars, ma20=11.0, ma50=10.0, ma120=9.5, ma250=9.0, ma500=8.5,
            atr14=0.3, latest_close=price, bias_ma20=2.0,
            high_year=price, low_year=8.0, high_3y=price, low_3y=8.0,
        )
        self.assertIsNone(sig["macro_phase_note"])
        self.assertNotEqual(sig["macro_wyckoff_phase"], "STAGE_UNKNOWN_INSUFFICIENT_LONG_TERM")

    def test_partial_failure_graceful_degradation(self):
        """测试子数据源部分故障时标记 partial 且记录 missing 列表。"""
        mock_idx = {
            "source": "P3_Tencent_Index_KLine", "data_status": "ok",
            "indices": {
                "SHCI": {
                    "name": "上证指数", "ts_code": "sh000001",
                    "days": [
                        {"date": "2026-09-09", "open": 3920.0, "close": 3930.0, "high": 3940.0, "low": 3915.0, "change_pct": "+0.26%"},
                        {"date": "2026-09-10", "open": 3940.0, "close": 3950.0, "high": 3960.0, "low": 3930.0, "change_pct": "+0.51%"},
                    ],
                },
            },
        }
        mock_sent = {"error": "网络超时", "data_status": "unavailable"}

        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", return_value=mock_sent), \
             patch.object(SERVER, "fetch_limit_up_ladder", side_effect=RuntimeError("connection broken")), \
             patch.object(SERVER, "fetch_market_breadth", return_value={"data_status": "ok"}):

            res = SERVER.fetch_preopen_context()
            self.assertEqual(res["data_status"], "partial")
            self.assertIn("indices", res["payload"])
            self.assertIn("sentiment", res["missing"])
            self.assertTrue(any("ladder" in m for m in res["missing"]))

    def test_all_failure_returns_unavailable(self):
        """测试全部子源失败时标记 unavailable。"""
        with patch.object(SERVER, "fetch_index_kline", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_limit_up_ladder", side_effect=RuntimeError("down")), \
             patch.object(SERVER, "fetch_market_breadth", side_effect=RuntimeError("down")):

            res = SERVER.fetch_preopen_context()
            self.assertEqual(res["data_status"], "unavailable")
            self.assertEqual(res["payload"], {})
            self.assertIs(res["core_data_available"], False)
            self.assertTrue(any(str(m).startswith("indices") for m in res["missing"]))
            self.assertTrue(any(str(m).startswith("breadth") for m in res["missing"]))
            self.assertIn("date_anchor", res["missing"])
            self.assertIn("core_data_unavailable", res["missing"])

    def test_dispatch_parameter_validations(self):
        """测试通过 _dispatch_tool_call 入参校验被正确触发。"""
        # 1. stock_diagnostic_context 必须传非空 symbol
        err = SERVER._dispatch_tool_call("get_stock_diagnostic_context", {"symbol": ""})
        self.assertIn("symbol", err.get("error", ""))

        # 2. rotation_context days 越界
        err2 = SERVER._dispatch_tool_call("get_rotation_context", {"days": 15})
        self.assertIn("days", err2.get("error", ""))

        # 3. close_review_context top_sectors_count 越界
        err3 = SERVER._dispatch_tool_call("get_close_review_context", {"top_sectors_count": 0})
        self.assertIn("top_sectors_count", err3.get("error", ""))

        # 4. preopen_context indices 非数组
        err4 = SERVER._dispatch_tool_call("get_preopen_context", {"indices": "SHCI"})
        self.assertIn("indices", err4.get("error", ""))

        err5 = SERVER._dispatch_tool_call(
            "get_stock_diagnostic_context", {"symbol": "300308", "position_context": "watching"}
        )
        self.assertIn("position_context", err5.get("error", ""))

    def test_handle_tool_call_envelope_integration(self):
        """测试 handle_tool_call 返回规范的 v2 信封结构。"""
        with patch.object(SERVER, "fetch_rotation_context", return_value={
            "source": "P3_MarketGraph_Rotation",
            "data_status": "ok",
            "data_date": "2026-09-10",
            "payload": {"test": 123},
            "missing": [],
            "conflicts": [],
        }):
            res = SERVER.handle_tool_call("get_rotation_context", {"days": 5})
            self.assertEqual(res["api_version"], "2.0")
            self.assertEqual(res["data_status"], "ok")
            self.assertEqual(res["source"], "P3_MarketGraph_Rotation")
            self.assertIn("payload", res["data"])

    def test_run_parallel_tasks_success_and_fault_isolation(self):
        """测试 _run_parallel_tasks 并发收集结果及故障隔离能力。"""
        def task_ok():
            return {"val": 100}

        def task_fail():
            raise TimeoutError("upstream timeout")

        tasks = {
            "ok_item": task_ok,
            "fail_item": task_fail,
        }
        results = SERVER._run_parallel_tasks(tasks, max_workers=2)
        self.assertIn("ok_item", results)
        self.assertIn("fail_item", results)
        res_ok, exc_ok = results["ok_item"]
        self.assertEqual(res_ok, {"val": 100})
        self.assertIsNone(exc_ok)

        res_fail, exc_fail = results["fail_item"]
        self.assertIsNone(res_fail)
        self.assertIsInstance(exc_fail, TimeoutError)

    def test_close_review_context_concurrency_fault_tolerance(self):
        """测试收盘复盘在部分数据源网络超时时，其余并发任务不受影响并正确记录 missing。"""
        mock_idx = {
            "source": "P3_Eastmoney_Index_Kline", "data_status": "ok",
            "indices": {"SHCI": {"latest_close": 3000.0, "change_pct": "+0.5%"}},
        }
        with patch.object(SERVER, "fetch_index_kline", return_value=mock_idx), \
             patch.object(SERVER, "fetch_market_sentiment", side_effect=TimeoutError("sentiment net timeout")), \
             patch.object(SERVER, "fetch_market_breadth", return_value={
                 "data_status": "ok",
                 "latest_exact_snapshot": {"date": "2026-09-10", "red_rate": "55.00%", "median_pct": 0.2},
                 "days_window": [{"date": "2026-09-10", "red_rate": "55.00%", "breadth_precision": "exact"}],
             }), \
             patch.object(SERVER, "fetch_sector_fund_flow", return_value={
                 "data_status": "ok", "top_inflow_sectors": [], "top_gainer_sectors": [], "top_outflow_sectors": [],
             }), \
             patch.object(SERVER, "fetch_limit_up_ladder", return_value={"data_status": "ok"}), \
             patch.object(SERVER, "fetch_longhubang_detail", return_value={"data_status": "ok"}):

            res = SERVER.fetch_close_review_context(top_sectors_count=3)
            self.assertEqual(res["data_status"], "partial")
            self.assertIn("indices", res["payload"])
            self.assertTrue(any("sentiment" in m for m in res["missing"]))


if __name__ == "__main__":
    unittest.main()
