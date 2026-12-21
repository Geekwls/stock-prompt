import importlib.util
import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "mcp" / "marketgraph-mcp" / "server.py"
SPEC = importlib.util.spec_from_file_location("marketgraph_server", MODULE_PATH)
SERVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SERVER)

import marketgraph_mcp.symbols as SYMBOLS
import marketgraph_mcp.cache as CACHE_MODULE


class MarketGraphMCPServerTest(unittest.TestCase):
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

    def test_normalize_symbol(self):
        self.assertEqual(SERVER.normalize_symbol("600519"), "sh600519")
        self.assertEqual(SERVER.normalize_symbol("300308"), "sz300308")
        self.assertEqual(SERVER.normalize_symbol("000938"), "sz000938")
        self.assertEqual(SERVER.normalize_symbol("sh600519"), "sh600519")
        self.assertEqual(SERVER.normalize_symbol("300308.sz"), "sz300308")
        self.assertEqual(SERVER.normalize_symbol("600519.SH"), "sh600519")
        self.assertEqual(SERVER.normalize_symbol("830000"), "bj830000")

    @patch.object(SYMBOLS, "http_get")
    def test_resolve_symbol_by_name(self, mock_get):
        mock_get.return_value = 'v_hint="sh~600519~贵州茅台~gzmt~GP-A";\n'
        res = SERVER.normalize_symbol("贵州茅台")
        self.assertEqual(res, "sh600519")

    def test_tools_schema_validity(self):
        tools = SERVER.AVAILABLE_TOOLS
        self.assertGreaterEqual(len(tools), 12)
        tool_names = {t["name"] for t in tools}
        self.assertIn("get_stock_quote", tool_names)
        self.assertIn("get_stock_kline", tool_names)
        self.assertIn("get_stock_timeline", tool_names)
        self.assertIn("get_market_sentiment", tool_names)
        self.assertIn("get_limit_up_ladder", tool_names)
        self.assertIn("get_sector_limit_quality", tool_names)
        self.assertIn("get_index_kline", tool_names)
        self.assertIn("get_market_breadth", tool_names)
        self.assertIn("get_sector_fund_flow", tool_names)
        self.assertIn("get_sector_kline", tool_names)
        self.assertIn("get_basket_index", tool_names)
        self.assertIn("get_longhubang_detail", tool_names)
        self.assertIn("get_company_quality", tool_names)
        for t in tools:
            self.assertIn("description", t)
            self.assertIn("inputSchema", t)
            self.assertEqual(t["inputSchema"]["type"], "object")

    def test_cache_mechanism(self):
        SERVER.set_cached("test_key", {"val": 123}, ttl=2)
        self.assertEqual(SERVER.get_cached("test_key"), {"val": 123})
        SERVER.set_cached("test_expired", {"val": 456}, ttl=-1)
        self.assertIsNone(SERVER.get_cached("test_expired"))

    def test_cache_lru_eviction(self):
        """测试缓存达到最大容量时自动按 LRU 淘汰最久未访问条目"""
        with patch.object(CACHE_MODULE, "MAX_CACHE_ENTRIES", 5):
            for i in range(5):
                SERVER.set_cached(f"k{i}", f"v{i}", ttl=60)
            
            # 访问 k0，使其变为最近访问
            self.assertEqual(SERVER.get_cached("k0"), "v0")
            
            # 再写入一个新条目 k5，此时应淘汰最久未访问的条目（k1）
            SERVER.set_cached("k5", "v5", ttl=60)
            
            self.assertIsNotNone(SERVER.get_cached("k0"))
            self.assertIsNotNone(SERVER.get_cached("k5"))
            self.assertIsNone(SERVER.get_cached("k1"))

    def test_cache_key_includes_date_and_sorted_parts(self):
        """带日期段的 key 对 parts 顺序不敏感，但跨日必然不同。"""
        key = SERVER.make_cache_key("fflow", sector="BK1036", days=5)
        reordered = SERVER.make_cache_key("fflow", days=5, sector="BK1036")
        self.assertEqual(key, reordered)
        self.assertIn(date.today().isoformat(), key)

        historical = SERVER.make_cache_key("fflow", as_of="2026-09-10", sector="BK1036", days=5)
        self.assertIn("2026-09-10", historical)
        self.assertNotEqual(key, historical)

    def test_cache_key_cross_day_not_hit(self):
        """不同日期的 key 不共享 payload，跨日不会命中旧数据。"""
        old_key = SERVER.make_cache_key("fflow", as_of="2026-09-10", sector="BK1036", days=5)
        SERVER.set_cached(old_key, "old-payload", ttl=CACHE_MODULE.HISTORICAL_CACHE_TTL_SECONDS)
        today_key = SERVER.make_cache_key("fflow", as_of=date.today().isoformat(), sector="BK1036", days=5)
        self.assertIsNone(SERVER.get_cached(today_key))
        self.assertEqual(SERVER.get_cached(old_key), "old-payload")

    def test_set_cached_downgrades_long_ttl_without_date(self):
        """无日期 key 的长 TTL 被集中降级，带日期 key 保留长 TTL。"""
        SERVER.set_cached("no_date_key", "x", ttl=CACHE_MODULE.HISTORICAL_CACHE_TTL_SECONDS)
        self.assertEqual(SERVER.CACHE_STORE["no_date_key"]["ttl"], SERVER.CACHE_TTL_SECONDS)

        dated_key = SERVER.make_cache_key("quality", code="600519")
        SERVER.set_cached(dated_key, "y", ttl=CACHE_MODULE.HISTORICAL_CACHE_TTL_SECONDS)
        self.assertEqual(SERVER.CACHE_STORE[dated_key]["ttl"], CACHE_MODULE.HISTORICAL_CACHE_TTL_SECONDS)

    def test_live_latest_series_never_gets_long_history_ttl(self):
        """盘前抓到昨日最新数据仍是动态序列，必须短缓存，收盘后才会重新取数。"""
        old = "2026-09-04"
        self.assertEqual(SERVER.ttl_for_history(old), CACHE_MODULE.HISTORICAL_CACHE_TTL_SECONDS)
        self.assertEqual(SERVER.ttl_for_history(old, live=True), SERVER.CACHE_TTL_SECONDS)
        self.assertEqual(SERVER.ttl_for_history(None, live=True), SERVER.CACHE_TTL_SECONDS)

    def test_cache_active_expiry_cleanup(self):
        """测试主动过期扫描机制与写入时的主动清扫"""
        SERVER.set_cached("k_valid", "ok", ttl=100)
        SERVER.set_cached("k_expired1", "dead", ttl=-1)
        SERVER.set_cached("k_expired2", "dead", ttl=-1)
        self.assertEqual(len(SERVER.CACHE_STORE), 3)
        cleaned = SERVER.cleanup_expired_cache()
        self.assertEqual(cleaned, 2)
        self.assertEqual(len(SERVER.CACHE_STORE), 1)
        self.assertIn("k_valid", SERVER.CACHE_STORE)

    @patch.object(SERVER, "http_get")
    def test_fetch_stock_quote_parsing(self, mock_get):
        # 构造标准的腾讯行情返回模拟数组 (50项)
        mock_parts = ["0"] * 50
        mock_parts[0] = "51"
        mock_parts[1] = "中际旭创"
        mock_parts[2] = "300308"
        mock_parts[3] = "859.30"
        mock_parts[4] = "854.00"
        mock_parts[5] = "852.00"
        mock_parts[6] = "123456"
        mock_parts[30] = "20260903150000"
        mock_parts[32] = "+0.62"
        mock_parts[33] = "865.00"
        mock_parts[34] = "845.00"
        mock_parts[37] = "1050000.00"
        mock_parts[38] = "1.85"
        mock_parts[39] = "49.20"
        mock_parts[43] = "2.34"
        mock_parts[44] = "9500.00"
        mock_parts[45] = "10040.00"
        mock_parts[46] = "24.10"
        mock_raw = f'v_sz300308="{"~".join(mock_parts)}";\n'
        mock_get.return_value = mock_raw

        quote = SERVER.fetch_stock_quote("300308")
        self.assertEqual(quote["name"], "中际旭创")
        self.assertEqual(quote["price"], 859.30)
        self.assertEqual(quote["pe_ttm"], 49.20)
        self.assertEqual(quote["pb"], 24.10)
        self.assertEqual(quote["total_market_cap_billion"], 10040.00)
        self.assertEqual(quote["change_pct"], "+0.62%")

    @patch.object(SERVER, "http_get")
    def test_fetch_stock_kline_and_indicators(self, mock_get):
        # 构造连续 760 根日 K 线序列 (包含3年完整大周期)
        mock_bars = []
        base_price = 100.0
        for i in range(760):
            year = 2023 + (i // 250)
            day_in_year = i % 250
            month = (day_in_year // 22) + 1
            day = (day_in_year % 22) + 1
            date_str = f"{year}-{month:02d}-{day:02d}"
            p = base_price + i * 0.2
            mock_bars.append([date_str, f"{p:.2f}", f"{p+1:.2f}", f"{p+2:.2f}", f"{p-1:.2f}", "10000"])
        mock_resp = {
            "data": {
                "sz300308": {
                    "qfqday": mock_bars
                }
            }
        }
        mock_get.return_value = json.dumps(mock_resp)

        kline = SERVER.fetch_stock_kline("300308", count=750)
        self.assertEqual(kline["valid_bars"], 750)
        self.assertTrue(kline["hard_gate_passed"])
        self.assertTrue(kline["compact_mode"])
        self.assertEqual(len(kline["recent_30_bars"]), 30)
        self.assertNotIn("bars", kline)
        self.assertIn("ma20", kline)
        self.assertIn("ma50", kline)
        self.assertIsNotNone(kline["ma120_half_year"])
        self.assertIsNotNone(kline["ma250_year_line"])
        self.assertIsNotNone(kline["ma500_2year_line"])
        self.assertIn("atr14", kline)
        self.assertIn("bias_ma20", kline)
        self.assertIn("bias_ma250_year", kline)
        self.assertIn("bias_ma500_2year", kline)
        self.assertIn("high_3y", kline)
        self.assertIn("low_3y", kline)
        self.assertIn("percentile_3y", kline)
        self.assertIn("weekly_timeframe", kline)
        self.assertGreaterEqual(kline["weekly_timeframe"]["total_weeks"], 100)
        self.assertIn("weekly_alignment", kline["weekly_timeframe"])
        self.assertIsNotNone(kline["weekly_timeframe"]["weekly_ma10"])
        self.assertIsNotNone(kline["weekly_timeframe"]["weekly_ma30"])
        self.assertGreater(kline["atr14"], 0)
        self.assertEqual(kline["adjustment"], "qfq")
        self.assertIn("wyckoff_multi_timeframe", kline)
        self.assertIn("macro_wyckoff_phase", kline["wyckoff_multi_timeframe"])
        self.assertIn("trading_range_60d", kline["wyckoff_multi_timeframe"])
        self.assertIn("summary", kline["wyckoff_multi_timeframe"])
        # 量能结构: 固定成交量 10000 => 量比 1.0, 量能分位 100
        self.assertEqual(kline["volume_ratio_20d"], 1.0)
        self.assertEqual(kline["volume_percentile_120d"], 100.0)

        # 测试 full 模式 (compact=False)
        SERVER.CACHE_STORE.clear()
        kline_full = SERVER.fetch_stock_kline("300308", count=750, compact=False)
        self.assertFalse(kline_full["compact_mode"])
        self.assertIn("bars", kline_full)
        self.assertEqual(len(kline_full["bars"]), 750)

    @patch.object(SERVER, "http_get")
    def test_kline_rejects_unadjusted_fallback(self, mock_get):
        SERVER.CACHE_STORE.clear()
        mock_get.return_value = json.dumps({"data": {"sz300308": {"day": [["2026-09-01", "1", "1", "1", "1", "1"]]}}})
        res = SERVER.fetch_stock_kline("300308")
        self.assertEqual(res["data_status"], "unavailable")

    @patch.object(SERVER, "http_get")
    def test_fetch_stock_timeline_parsing(self, mock_get):
        mock_trends = [
            "2026-09-03 09:25,100.00,102.00,102.00,100.00,500,5100000.00,102.000",
            "2026-09-03 09:30,102.00,103.00,103.50,101.50,1000,10300000.00,102.500",
            "2026-09-03 15:00,103.00,105.00,105.00,103.00,2000,21000000.00,103.500",
        ]
        mock_resp = {
            "data": {
                "name": "测试股",
                "preClose": 100.0,
                "trends": mock_trends,
            }
        }
        mock_get.return_value = json.dumps(mock_resp)

        res = SERVER.fetch_stock_timeline("300308")
        self.assertEqual(res["name"], "测试股")
        self.assertEqual(res["latest_price"], 105.0)
        self.assertEqual(res["change_pct"], "+5.00%")
        self.assertEqual(res["morning_call_auction"]["auction_change_pct"], "+2.00%")
        self.assertEqual(res["morning_call_auction"]["volume_hand"], 500.0)
        self.assertEqual(res["morning_call_auction"]["amount_yuan"], 5100000.0)
        self.assertEqual(res["intraday_strength_label"], "强势放量：全天站上分时均线上方运行")

    @patch.object(SERVER, "http_get")
    def test_fetch_index_realtime_quotes_parses_short_format(self, mock_get):
        mock_get.return_value = (
            'v_s_sh000001="1~上证指数~000001~3850.20~+12.30~+0.32~120000~45000000~0~650000.00";'
        )
        res = SERVER.fetch_index_realtime_quotes(["SHCI"])
        self.assertEqual(res["data_status"], "ok")
        self.assertAlmostEqual(res["indices"]["SHCI"]["change_pct"], 0.32, places=2)
        self.assertEqual(res["indices"]["SHCI"]["price"], 3850.20)

    @patch.object(SERVER, "http_get")
    def test_fetch_market_sentiment_parsing(self, mock_get):
        def fake_get(url, timeout=4, encoding="utf-8"):
            if "qt.gtimg.cn" in url:
                return 'v_s_sh000001="1~上证指数~000001~3850.20~+12.30~+0.32~120000~45000000~0~650000.00";v_s_sz399001="1~深证成指~399001~11500.50~+25.10~+0.22~150000~55000000~0~520000.00";'
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": [{"c": "000001", "lbc": 3}, {"c": "000002", "lbc": 1}]}})
            if "getTopicZBPool" in url:
                return json.dumps({"data": {"pool": [{"c": "000003"}]}})
            if "getTopicDTPool" in url:
                return json.dumps({"data": {"pool": []}})
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_get
        res = SERVER.fetch_market_sentiment()  # 当日路径走实时指数快照
        self.assertEqual(res.get("data_status"), "ok", res)
        self.assertEqual(res["total_turnover_billion"], 10000.0)
        self.assertEqual(res["zt_count"], 2)
        self.assertEqual(res["zb_count"], 1)
        self.assertEqual(res["exact_break_rate"], "33.33%")
        self.assertEqual(res["max_ladder_height"], "3 连板")

    @patch.object(SERVER, "http_get")
    def test_market_sentiment_historical_uses_index_kline(self, mock_get):
        """历史日期: 涨跌幅主源为腾讯指数日K, 两市成交额来自东财指数日K"""
        def fake_get(url, timeout=4, encoding="utf-8"):
            if "fqkline" in url:
                days = [
                    ["2026-09-02", "3920.00", "3950.00", "3960.00", "3910.00", "123000000"],
                    ["2026-09-03", "3955.00", "3986.00", "3990.00", "3950.00", "124000000"],
                ]
                return json.dumps({"data": {"sh000001": {"day": days}}})
            if "secid=1.000001" in url:
                klines = [
                    "2026-09-02,3920.00,3950.00,3960.00,3910.00,123000000,65000000000",
                    "2026-09-03,3955.00,3986.00,3990.00,3950.00,124000000,66000000000",
                ]
                return json.dumps({"data": {"klines": klines}})
            if "secid=0.399106" in url:
                klines = ["2026-09-03,2300.00,2310.00,2320.00,2290.00,99000000,70000000000"]
                return json.dumps({"data": {"klines": klines}})
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": [{"c": "000001", "lbc": 2}]}})
            if "getTopicZBPool" in url:
                return json.dumps({"data": {"pool": []}})
            if "getTopicDTPool" in url:
                return json.dumps({"data": {"pool": []}})
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_get
        res = SERVER.fetch_market_sentiment("2026-09-03")
        self.assertEqual(res.get("data_status"), "ok", res)
        self.assertEqual(res["sh_index_change"], "+0.91%")
        self.assertEqual(res["total_turnover_billion"], 1360.0)

    @patch.object(SERVER, "http_get")
    def test_market_sentiment_historical_falls_back_to_em_kline(self, mock_get):
        """腾讯指数日K不可用时, 历史涨跌幅自动回退东财日K"""
        def fake_get(url, timeout=4, encoding="utf-8"):
            if "fqkline" in url:
                raise OSError("tencent down")
            if "secid=1.000001" in url:
                klines = [
                    "2026-09-02,3920.00,3950.00,3960.00,3910.00,123000000,65000000000",
                    "2026-09-03,3955.00,3986.00,3990.00,3950.00,124000000,66000000000",
                ]
                return json.dumps({"data": {"klines": klines}})
            if "secid=0.399106" in url:
                return json.dumps({"data": {"klines": ["2026-09-03,2300.00,2310.00,2320.00,2290.00,99000000,70000000000"]}})
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": []}})
            if "getTopicZBPool" in url:
                return json.dumps({"data": {"pool": []}})
            if "getTopicDTPool" in url:
                return json.dumps({"data": {"pool": []}})
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_get
        res = SERVER.fetch_market_sentiment("2026-09-03")
        self.assertEqual(res.get("data_status"), "ok", res)
        self.assertEqual(res["sh_index_change"], "+0.91%")
        self.assertEqual(res["total_turnover_billion"], 1360.0)

    @patch.object(SERVER, "http_get")
    def test_market_sentiment_historical_partial_without_em(self, mock_get):
        """东财日K不可用时成交额缺失 => partial 且不输出情绪结论, 但涨跌幅仍可由腾讯提供"""
        def fake_get(url, timeout=4, encoding="utf-8"):
            if "fqkline" in url:
                days = [
                    ["2026-09-02", "3920.00", "3950.00", "3960.00", "3910.00", "123000000"],
                    ["2026-09-03", "3955.00", "3986.00", "3990.00", "3950.00", "124000000"],
                ]
                return json.dumps({"data": {"sh000001": {"day": days}}})
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": []}})
            if "getTopicZBPool" in url:
                return json.dumps({"data": {"pool": []}})
            if "getTopicDTPool" in url:
                return json.dumps({"data": {"pool": []}})
            raise OSError("em down")

        mock_get.side_effect = fake_get
        res = SERVER.fetch_market_sentiment("2026-09-03")
        self.assertEqual(res["data_status"], "partial")
        # partial 保留已成功字段，但缺失项必须显式列出且不得参与精确计算
        self.assertIn("market_broad_status", res)
        self.assertEqual(res["data_status"], "partial")
        self.assertIn("total_turnover_billion", res["missing_fields"])
        self.assertTrue(any("成交额" in s for s in res["unavailable_sources"]))

    @patch.object(SERVER, "http_get")
    def test_market_sentiment_rejects_non_trading_date(self, mock_get):
        """非交易日的历史查询应显式 unavailable, 不得以零值伪装 ok"""
        def fake_get(url, timeout=4, encoding="utf-8"):
            if "fqkline" in url:
                return json.dumps({"data": {"sh000001": {"day": [["2026-09-03", "3955.00", "3986.00", "3990.00", "3950.00", "124000000"]]}}})
            if "secid=1.000001" in url:
                return json.dumps({"data": {"klines": ["2026-09-03,3955.00,3986.00,3990.00,3950.00,124000000,66000000000"]}})
            raise OSError("no data")

        mock_get.side_effect = fake_get
        res = SERVER.fetch_market_sentiment("2026-01-01")  # 元旦休市, 永远非交易日且必为历史日期
        self.assertEqual(res["data_status"], "unavailable")
        self.assertIn("非交易日", res["error"])

    @patch.object(SERVER, "http_get", side_effect=OSError("upstream unavailable"))
    def test_market_sentiment_marks_partial_data(self, mock_get):
        res = SERVER.fetch_market_sentiment()  # 当日: 各上游失败 => partial, 不伪造情绪结论
        self.assertEqual(res["data_status"], "partial")
        # partial 保留已成功字段，缺失项显式列出且不得参与精确计算
        self.assertEqual(res["data_status"], "partial")
        self.assertIsNone(res["zt_count"])
        self.assertIsNone(res["zb_count"])
        self.assertIsNone(res["dt_count"])
        self.assertIsNone(res["exact_break_rate"])
        self.assertIsNone(res["max_ladder_height"])
        self.assertIsNone(res["total_turnover_billion"])
        extreme = res["extreme_loss_inputs"]
        for key in ("limit_down_count", "limit_down_sealed_amount_yi",
                    "nuclear_count_approx", "nuclear_sealed_max_yi"):
            self.assertIsNone(extreme[key])
        self.assertIn("zt_count", res["missing_fields"])
        self.assertIn("dt_count", res["missing_fields"])

    @patch.object(SERVER, "_now_cn", return_value=datetime(2026, 9, 4, 16, 0))
    @patch.object(SERVER, "http_get")
    def test_market_sentiment_single_pool_failure_stays_missing_not_zero(self, mock_get, _mock_now):
        """跌停池抓取失败时，跌停家数与封单金额必须保持 None；成功的涨停/炸板仍需保留。"""
        def fake_get(url, timeout=4, encoding="utf-8"):
            if "qt.gtimg.cn" in url:
                return ('v_s_sh000001="1~上证指数~000001~3850.20~+12.30~+0.32~120000~45000000~0~650000.00";'
                        'v_s_sz399001="1~深证成指~399001~11500.50~+25.10~+0.22~150000~55000000~0~520000.00";')
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": [{"c": "000001", "lbc": 3}]}})
            if "getTopicZBPool" in url:
                return json.dumps({"data": {"pool": [{"c": "000002"}]}})
            if "getTopicDTPool" in url:
                raise OSError("dt pool down")
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_get
        res = SERVER.fetch_market_sentiment("2026-09-04")
        self.assertEqual(res["data_status"], "partial")
        self.assertEqual(res["zt_count"], 1)
        self.assertEqual(res["zb_count"], 1)
        self.assertEqual(res["exact_break_rate"], "50.00%")
        self.assertEqual(res["max_ladder_height"], "3 连板")
        self.assertIsNone(res["dt_count"])
        self.assertIsNone(res["extreme_loss_inputs"]["limit_down_count"])
        self.assertIsNone(res["extreme_loss_inputs"]["limit_down_sealed_amount_yi"])
        self.assertIsNone(res["extreme_loss_inputs"]["nuclear_count_approx"])
        self.assertIsNone(res["extreme_loss_inputs"]["nuclear_sealed_max_yi"])
        for key in ("dt_count", "limit_down_sealed_amount_yi", "nuclear_count_approx",
                    "nuclear_sealed_max_yi"):
            self.assertIn(key, res["missing_fields"])

    @patch.object(SERVER, "_now_cn", return_value=datetime(2026, 12, 19, 10, 0))
    @patch.object(SERVER, "http_get", side_effect=AssertionError("非交易日不应请求上游"))
    def test_market_sentiment_weekend_is_unavailable_not_zero(self, _mock_get, _mock_now):
        res = SERVER.fetch_market_sentiment()
        self.assertEqual(res["data_status"], "unavailable")
        self.assertEqual(res["reason"], "non_trading_day")
        self.assertIn("非交易日", res["error"])
        self.assertNotIn("zt_count", res)

    @patch.object(SERVER, "_now_cn", return_value=datetime(2026, 12, 19, 10, 0))
    @patch.object(SERVER, "http_get", side_effect=AssertionError("非交易日不应请求上游"))
    def test_ladder_weekend_is_unavailable_not_zero(self, _mock_get, _mock_now):
        res = SERVER.fetch_limit_up_ladder()
        self.assertEqual(res["data_status"], "unavailable")
        self.assertEqual(res["reason"], "non_trading_day")
        self.assertIn("非交易日", res["error"])
        self.assertNotIn("ladder_distribution", res)

    @patch.object(SERVER, "_now_cn", return_value=datetime(2026, 10, 1, 10, 0))
    @patch.object(SERVER, "http_get", side_effect=AssertionError("节假日不应请求上游"))
    def test_market_sentiment_holiday_is_unavailable_not_zero(self, _mock_get, _mock_now):
        res = SERVER.fetch_market_sentiment()
        self.assertEqual(res["data_status"], "unavailable")
        self.assertEqual(res["reason"], "non_trading_day")

    @patch.object(SERVER, "http_get")
    def test_fetch_sector_fund_flow(self, mock_get):
        mock_sectors = [
            {"f12": "BK001", "f14": "半导体", "f3": 3.5, "f62": 2500000000.0, "f184": 5.2, "f204": "寒武纪", "f205": "688256"},
            {"f12": "BK002", "f14": "医药生物", "f3": -1.2, "f62": -1500000000.0, "f184": -3.1, "f204": "药明康德", "f205": "603259"},
        ]
        mock_get.return_value = json.dumps({"data": {"diff": mock_sectors}})
        res = SERVER.fetch_sector_fund_flow(count=5)
        self.assertEqual(res["total_sectors_tracked"], 2)
        self.assertEqual(res["top_inflow_sectors"][0]["name"], "半导体")
        self.assertEqual(res["top_inflow_sectors"][0]["net_inflow_billion"], "+25.00 亿")
        self.assertEqual(res["top_outflow_sectors"][0]["name"], "医药生物")

    @patch.object(SERVER, "http_get")
    def test_fetch_longhubang_detail_parsing(self, mock_get):
        mock_buy = {"result": {"data": [{"OPERATEDEPT_NAME": "机构专用", "BUY": 50000000, "SELL": 1000000, "NET": 49000000}]}}
        mock_sell = {"result": {"data": [{"OPERATEDEPT_NAME": "东方证券拉萨营业部", "BUY": 1000000, "SELL": 20000000, "NET": -19000000}]}}
        mock_sum = {"result": {"data": [{"SECURITY_NAME_ABBR": "思泉新材", "TRADE_DATE": "2026-09-03 00:00:00", "TOTAL_BUY": 100000000, "TOTAL_SELL": 50000000, "TOTAL_NET": 50000000}]}}
        mock_get.side_effect = [json.dumps(mock_buy), json.dumps(mock_sell), json.dumps(mock_sum)]

        res = SERVER.fetch_longhubang_detail(symbol="301489")
        self.assertEqual(res["name"], "思泉新材")
        self.assertEqual(res["top5_buyers"][0]["seat_type"], "机构专用")
        self.assertEqual(res["seat_quality_judgment"], "机构席位净买入")

    @patch.object(SERVER, "http_get")
    def test_fetch_company_quality_parsing(self, mock_get):
        mock_fina = {"result": {"data": [{
            "SECURITY_NAME_ABBR": "思泉新材", "REPORT_DATE_NAME": "2026中报",
            "TOTALOPERATEREVE": 521000000, "TOTALOPERATEREVETZ": 34.95,
            "PARENTNETPROFIT": 33610000, "PARENTNETPROFITTZ": 10.17,
            "ROEJQ": 3.0, "XSMLL": 30.28, "ZCFZL": 34.5, "MGJYXJJE": 0.94
        }]}}
        mock_lift = {"result": {"data": [{"FREE_DATE": "2026-10-24", "CURRENT_FREE_SHARES": 2969.61, "TOTAL_RATIO": 0.2554, "FREE_SHARES_TYPE": "首发限售"}]}}
        mock_balance = {"result": {"data": [{"GOODWILL": 0, "TOTAL_EQUITY": 1123000000, "INVENTORY": 271280000}]}}

        mock_get.side_effect = [json.dumps(mock_fina), json.dumps(mock_lift), json.dumps(mock_balance)]
        res = SERVER.fetch_company_quality(symbol="301489")
        self.assertEqual(res["report_period"], "2026中报")
        self.assertEqual(res["financial_summary"]["revenue_billion"], "5.21 亿元")
        self.assertEqual(res["company_risk_level"], "待补充核验")
        self.assertTrue(res["audit_opinion_status"].startswith("N/A"))

    @patch.object(SERVER, "http_get")
    def test_fetch_company_quality_lift_null_result_degrades(self, mock_get):
        # 东财 datacenter 对无解禁记录标的返回 {"result": null} (600519 实测)，不应抛 NoneType
        mock_fina = {"result": {"data": [{
            "SECURITY_NAME_ABBR": "贵州茅台", "REPORT_DATE_NAME": "2026中报",
            "TOTALOPERATEREVE": 49000000000, "TOTALOPERATEREVETZ": 15.0,
            "PARENTNETPROFIT": 25000000000, "PARENTNETPROFITTZ": 16.0,
            "ROEJQ": 17.0, "XSMLL": 91.0, "ZCFZL": 20.0, "MGJYXJJE": 30.0
        }]}}
        mock_lift = {"success": False, "result": None, "message": "返回数据为空"}
        mock_balance = {"result": {"data": [{"GOODWILL": 0, "TOTAL_EQUITY": 300000000000, "INVENTORY": 1000000}]}}

        mock_get.side_effect = [json.dumps(mock_fina), json.dumps(mock_lift), json.dumps(mock_balance)]
        res = SERVER.fetch_company_quality(symbol="600519")
        self.assertNotIn("error", res)
        self.assertEqual(res["data_status"], "partial")
        self.assertEqual(res["restricted_shares_lifting"], [])
        self.assertIn("无解禁记录", res["restricted_shares_lifting_note"])
        self.assertEqual(res["balance_and_goodwill"]["goodwill_million"], "0.0 万元")
        lift_url = mock_get.call_args_list[1][0][0]
        self.assertIn("RPT_LIFT_STAGE", lift_url)
        self.assertIn("sortTypes=-1", lift_url)

    @patch.object(SERVER, "http_get")
    def test_fetch_company_quality_all_segments_null_unavailable(self, mock_get):
        empty = json.dumps({"success": False, "result": None, "message": "返回数据为空"})
        mock_get.side_effect = [empty, empty, empty]
        res = SERVER.fetch_company_quality(symbol="980001")
        self.assertEqual(res["data_status"], "unavailable")
        self.assertIn("无财务指标", res["error"])
        self.assertEqual(res["restricted_shares_lifting"], [])

    @patch.object(SERVER, "http_get")
    def test_fetch_company_quality_segment_failure_stays_partial(self, mock_get):
        # 单段上游异常只降级该段并写入 warnings，其余段照常解析
        mock_fina = {"result": {"data": [{
            "SECURITY_NAME_ABBR": "迈瑞医疗", "REPORT_DATE_NAME": "2026中报",
            "TOTALOPERATEREVE": 20000000000, "TOTALOPERATEREVETZ": 10.0,
            "PARENTNETPROFIT": 7000000000, "PARENTNETPROFITTZ": 20.0,
            "ROEJQ": 8.0, "XSMLL": 60.0, "ZCFZL": 30.0, "MGJYXJJE": 2.0
        }]}}
        mock_balance = {"result": {"data": [{"GOODWILL": 11000000000, "TOTAL_EQUITY": 40000000000, "INVENTORY": 2000000000}]}}

        mock_get.side_effect = [json.dumps(mock_fina), Exception("连接超时"), json.dumps(mock_balance)]
        res = SERVER.fetch_company_quality(symbol="300760")
        self.assertNotIn("error", res)
        self.assertEqual(res["data_status"], "partial")
        self.assertTrue(any("解禁查询失败" in w for w in res["warnings"]))
        self.assertEqual(res["restricted_shares_lifting"], [])
        self.assertEqual(res["financial_summary"]["revenue_billion"], "200.0 亿元")

    @patch.object(SERVER, "http_get")
    def test_fetch_company_quality_financial_missing_marks_na(self, mock_get):
        # 财务段为空时财务指标显式 N/A，风险结论注明筛查未执行，解禁/商誉段不受影响
        empty = json.dumps({"success": False, "result": None, "message": "返回数据为空"})
        mock_lift = {"result": {"data": [{"FREE_DATE": "2027-06-23", "CURRENT_FREE_SHARES": 48900.0, "TOTAL_RATIO": 0.0639, "FREE_SHARES_TYPE": "首发限售"}]}}
        mock_balance = {"result": {"data": [{"GOODWILL": 0, "TOTAL_EQUITY": 50000000000, "INVENTORY": 3000000000}]}}

        mock_get.side_effect = [empty, json.dumps(mock_lift), json.dumps(mock_balance)]
        res = SERVER.fetch_company_quality(symbol="688981")
        self.assertNotIn("error", res)
        self.assertEqual(res["data_status"], "partial")
        self.assertEqual(res["financial_summary"]["revenue_billion"], "N/A")
        self.assertIn("负债率筛查未执行", res["company_risk_assessment"])
        self.assertEqual(res["restricted_shares_lifting"][0]["lift_date"], "2027-06-23")

    def test_normalize_date_str(self):
        self.assertEqual(SERVER.normalize_date_str("20260904"), "2026-09-04")
        self.assertEqual(SERVER.normalize_date_str("2026-09-04"), "2026-09-04")
        self.assertEqual(SERVER.normalize_date_str("2026/09/04"), "2026-09-04")
        self.assertIsNone(SERVER.normalize_date_str("2026-9-4"))
        self.assertIsNone(SERVER.normalize_date_str("abc"))
        self.assertIsNone(SERVER.normalize_date_str(""))

    def test_resolve_index_keys(self):
        self.assertEqual(SERVER.resolve_index_keys(None), ["SHCI", "SZCI", "CYB", "CSIALL"])
        self.assertEqual(SERVER.resolve_index_keys(["shci", "SHCI"]), ["SHCI"])
        self.assertEqual(SERVER.resolve_index_keys(["沪指", "深成指"]), ["SHCI", "SZCI"])
        self.assertEqual(SERVER.resolve_index_keys(["沪深300"]), ["HS300"])
        self.assertEqual(SERVER.resolve_index_keys(["不存在的指数"]), [])

    @patch.object(SERVER, "http_get")
    def test_fetch_index_kline_parsing(self, mock_get):
        SERVER.CACHE_STORE.clear()
        kline_days = [
            ["2026-08-28", "3900.00", "3910.00", "3920.00", "3890.00", "1000"],
            ["2026-08-31", "3910.00", "3986.30", "3990.00", "3905.00", "1100"],
            ["2026-09-01", "3986.30", "3979.89", "3995.00", "3970.00", "1200"],
        ]
        mock_get.return_value = json.dumps({"data": {"sh000001": {"day": kline_days}}})
        res = SERVER.fetch_index_kline(indices=["SHCI"], count=2)
        self.assertEqual(res["data_status"], "ok", res)
        days = res["indices"]["SHCI"]["days"]
        self.assertEqual(len(days), 2)
        self.assertEqual(days[0]["date"], "2026-08-31")
        self.assertEqual(days[0]["change_pct"], "+1.95%")  # (3986.30-3910)/3910
        self.assertEqual(days[1]["change_pct"], "-0.16%")
        # 技术指标字段: 短窗口无 ATR/MA, 但有 20 日高低
        self.assertIsNone(res["indices"]["SHCI"]["atr14"])
        self.assertIsNone(res["indices"]["SHCI"]["ma5"])
        self.assertEqual(res["indices"]["SHCI"]["high_20d"], 3995.0)
        self.assertEqual(res["indices"]["SHCI"]["low_20d"], 3890.0)

    @patch.object(SERVER, "http_get")
    def test_fetch_index_kline_atr_and_ma(self, mock_get):
        """count>=15 时指数 payload 输出 ATR14 与均线 (盘前 Z_ATR 判档与空间引擎输入)"""
        SERVER.CACHE_STORE.clear()
        mock_bars = []
        for i in range(17):  # fetch count+1 根; TR 恒为 3 (high-low=3 主导)
            p = 100.0 + i * 0.2
            mock_bars.append([f"2026-01-{i + 1:02d}", f"{p:.2f}", f"{p + 1:.2f}", f"{p + 2:.2f}", f"{p - 1:.2f}", "1000"])
        mock_get.return_value = json.dumps({"data": {"sh000001": {"day": mock_bars}}})

        res = SERVER.fetch_index_kline(indices=["SHCI"], count=16)
        self.assertEqual(res["data_status"], "ok", res)
        idx = res["indices"]["SHCI"]
        self.assertEqual(idx["atr14"], 3.0)
        self.assertEqual(idx["ma5"], 103.8)  # i=12..16 收盘 (p+1) 均值
        self.assertEqual(idx["high_20d"], 105.2)
        self.assertEqual(idx["low_20d"], 99.0)
        self.assertEqual(idx["atr14_pct"], "2.88%")  # 3.0/104.2

    @patch.object(SERVER, "http_get")
    def test_fetch_market_breadth(self, mock_get):
        SERVER.CACHE_STORE.clear()
        kline_days = [
            ["2026-09-02", "3950.00", "3941.39", "3960.00", "3930.00", "1000"],
            ["2026-09-03", "3941.39", "3942.09", "3965.00", "3935.00", "1100"],
            ["2026-09-04", "3942.09", "3930.12", "3966.00", "3925.00", "1200"],
        ]

        def fake_http_get(url, timeout=4, encoding="utf-8"):
            if "fqkline" in url:
                return json.dumps({"data": {"sh000001": {"day": kline_days}}})
            if "getTopicZDFenBu" in url:
                return json.dumps({"data": {"qdate": 20260904, "fenbu": [{"1": 100}, {"2": 50}, {"-1": 60}, {"0": 10}]}})
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": [{"c": "000001", "lbc": 3}, {"c": "000002", "lbc": 1}]}})
            if "getTopicZBPool" in url:
                return json.dumps({"data": {"pool": [{"c": "000003"}]}})
            if "getTopicDTPool" in url:
                return json.dumps({"data": {"pool": []}})
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_http_get
        res = SERVER.fetch_market_breadth(days=2)
        self.assertEqual(res["data_status"], "ok", res)
        rows = res["days_window"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["date"], "2026-09-03")
        self.assertEqual(rows[0]["breadth_precision"], "limit_pools_only")
        self.assertEqual(rows[0]["zt_count"], 2)
        self.assertEqual(rows[0]["sh_index_change"], "+0.02%")
        self.assertEqual(rows[1]["breadth_precision"], "exact")
        self.assertEqual(rows[1]["up_count"], 150)
        self.assertEqual(rows[1]["down_count"], 60)
        self.assertEqual(rows[1]["red_rate"], "68.18%")
        self.assertEqual(res["latest_exact_snapshot"]["date"], "2026-09-04")

    @patch.object(SERVER, "http_get")
    def test_fetch_basket_index_parsing(self, mock_get):
        """等权篮子指数: 日度再平衡口径, 基期 100, 成分覆盖度披露"""
        SERVER.CACHE_STORE.clear()
        stock_a = [["2026-09-03", "100.00", "100.00", "101.00", "99.00", "1000"],
                   ["2026-09-04", "101.00", "110.00", "111.00", "100.00", "2000"]]
        stock_b = [["2026-09-03", "200.00", "200.00", "202.00", "198.00", "3000"],
                   ["2026-09-04", "201.00", "210.00", "212.00", "200.00", "4000"]]

        def fake_get(url, timeout=4, encoding="utf-8"):
            if "fqkline" in url and "sh600519" in url:
                return json.dumps({"data": {"sh600519": {"qfqday": stock_a}}})
            if "fqkline" in url and "sh601318" in url:
                return json.dumps({"data": {"sh601318": {"qfqday": stock_b}}})
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_get
        res = SERVER.fetch_basket_index(["600519", "601318"], count=5)
        self.assertEqual(res["data_status"], "ok", res)
        self.assertEqual(res["series_type"], "equal_weight_constructed")
        self.assertEqual(res["basket_size"], 2)
        self.assertEqual(res["valid_bars"], 1)
        self.assertEqual(res["latest_level"], 107.5)  # (10% + 5%) 等权均值 +7.5%
        self.assertEqual(res["recent_5d_return"], "+7.50%")
        self.assertEqual(res["series"][-1]["stocks_counted"], 2)
        self.assertIn("代理序列", res["note"])

    @patch.object(SERVER, "http_get")
    def test_fetch_basket_index_partial_coverage(self, mock_get):
        """个别成分拉取失败 => partial 且披露失败清单; 剩余成分照常构造"""
        SERVER.CACHE_STORE.clear()
        stock_a = [["2026-09-03", "100.00", "100.00", "101.00", "99.00", "1000"],
                   ["2026-09-04", "101.00", "110.00", "111.00", "100.00", "2000"]]
        stock_b = [["2026-09-03", "200.00", "200.00", "202.00", "198.00", "3000"],
                   ["2026-09-04", "201.00", "210.00", "212.00", "200.00", "4000"]]

        def fake_get(url, timeout=4, encoding="utf-8"):
            if "sh600519" in url:
                return json.dumps({"data": {"sh600519": {"qfqday": stock_a}}})
            if "sh601318" in url:
                return json.dumps({"data": {"sh601318": {"qfqday": stock_b}}})
            raise OSError("gateway flake")

        mock_get.side_effect = fake_get
        res = SERVER.fetch_basket_index(["600519", "601318", "601601"], count=5)
        self.assertEqual(res["data_status"], "partial", res)
        self.assertEqual(res["basket_size"], 2)
        self.assertEqual(res["stocks_failed"], ["601601"])
        self.assertEqual(res["latest_level"], 107.5)

    def test_basket_index_validation(self):
        res = SERVER.fetch_basket_index(["601318"], count=20)  # 少于 2 只
        self.assertEqual(res["data_status"], "unavailable")
        res2 = SERVER.fetch_basket_index(["601318", "600519"], count=70)  # count 超上限
        self.assertEqual(res2["data_status"], "unavailable")

    @patch.object(SERVER, "http_get")
    def test_fetch_sector_kline_full_ohlc(self, mock_get):
        """主源 kline/get 可用时输出完整 OHLCV+成交额口径, amount_ratio_1d 直供资金延续 V 项"""
        SERVER.CACHE_STORE.clear()
        kline_rows = [
            "2026-09-01,2700.00,2710.00,2720.00,2690.00,123456789,45000000000",
            "2026-09-02,2710.00,2705.00,2718.00,2695.00,120000000,42000000000",
            "2026-09-03,2700.00,2690.50,2710.00,2680.00,130000000,46000000000",
            "2026-09-04,2690.00,2635.14,2695.00,2620.00,210000000,62000000000",
        ]

        def fake_get(url, timeout=4, encoding="utf-8"):
            if "stock/kline/get" in url and "fflow" not in url and "secid=90.BK1036" in url:
                return json.dumps({"data": {"name": "半导体", "klines": kline_rows}})
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_get
        res = SERVER.fetch_sector_kline("BK1036", count=20)
        self.assertEqual(res["data_status"], "partial", res)  # 4 根 < 20 根 => partial
        self.assertTrue(res["ohlc_source"])
        self.assertEqual(res["sector_name"], "半导体")
        self.assertEqual(res["latest_close"], 2635.14)
        self.assertEqual(res["latest_high"], 2695.00)
        self.assertEqual(res["latest_low"], 2620.00)
        self.assertEqual(res["high_20d"], 2720.00)  # 真实 OHLC 高点
        self.assertEqual(res["low_20d"], 2620.00)
        self.assertEqual(res["latest_amount_billion"], 620.0)
        self.assertEqual(res["prev_amount_billion"], 460.0)
        self.assertEqual(res["amount_ratio_1d"], 1.35)
        self.assertEqual(res["latest_change_pct"], "-2.06%")  # (2635.14-2690.50)/2690.50 = -2.0576%

    def test_fetch_index_kline_rejects_oversized_count(self):
        res = SERVER.fetch_index_kline(indices=["SHCI"], count=200)
        self.assertEqual(res["data_status"], "unavailable")
        self.assertIn("130", res["error"])

    @patch.object(SERVER, "http_get")
    def test_fetch_sector_kline_parsing(self, mock_get):
        """BK 代码直查不触发名称解析; 收盘序列来自 fflow daykline"""
        SERVER.CACHE_STORE.clear()
        fflow_lines = [
            "2026-09-02,-10061659648.0,6260276224.0,3761343488.0,-2568673792.0,-7492985856.0,-2.96,1.84,1.11,-0.76,-2.21,2713.20,-0.30,2713.20,-0.30",
            "2026-09-03,-10061659648.0,6260276224.0,3761343488.0,-2568673792.0,-7492985856.0,-2.96,1.84,1.11,-0.76,-2.21,2690.50,-0.84,2690.50,-0.84",
            "2026-09-04,-32075334144.0,20167107584.0,11774541824.0,-10996860416.0,-21078473728.0,-7.48,4.70,2.75,-2.57,-4.92,2635.14,-2.88,2635.14,-2.88",
        ]

        def fake_get(url, timeout=4, encoding="utf-8"):
            if "fflow/daykline" in url and "secid=90.BK1036" in url:
                return json.dumps({"data": {"name": "半导体", "klines": fflow_lines}})
            raise OSError("primary kline/get unavailable")  # 主源不可用 => fflow 兜底

        mock_get.side_effect = fake_get
        res = SERVER.fetch_sector_kline("BK1036", count=20)
        self.assertEqual(res["data_status"], "partial", res)  # mock 仅 3 根 < 20 根 => partial 降级
        self.assertFalse(res["ohlc_source"])
        self.assertEqual(res["sector_name"], "半导体")
        self.assertEqual(res["valid_bars"], 3)
        self.assertEqual(res["latest_close"], 2635.14)
        self.assertEqual(res["latest_change_pct"], "-2.88%")
        self.assertEqual(res["recent_5d_return"], "-2.88%")  # 尾根对首根 (2635.14/2713.20)
        self.assertEqual(res["cum_main_net_inflow_5d_billion"], -521.99)  # 三日累计 (-100.62×2 + -320.75)
        self.assertIn("note", res)

    @patch.object(SERVER, "http_get")
    def test_sector_name_resolution_via_clist(self, mock_get):
        """中文板块名经 clist 全量表精确匹配为 BK 代码"""
        SERVER.CACHE_STORE.clear()

        def fake_get(url, timeout=4, encoding="utf-8"):
            if "clist/get" in url:
                return json.dumps({"data": {"diff": [
                    {"f12": "BK1036", "f14": "半导体"},
                    {"f12": "BK0475", "f14": "银行Ⅱ"},
                ]}})
            if "fflow/daykline" in url:
                return json.dumps({"data": {"name": "半导体", "klines": [
                    "2026-09-03,-1.0,0,0,0,0,0,0,0,0,0,2690.50,-0.84,2690.50,-0.84",
                    "2026-09-04,-2.0,0,0,0,0,0,0,0,0,0,2635.14,-2.88,2635.14,-2.88",
                ]}})
            raise OSError("primary kline/get unavailable")  # 主源不可用 => fflow 兜底

        mock_get.side_effect = fake_get
        res = SERVER.fetch_sector_kline("半导体", count=20)
        self.assertEqual(res["sector_code"], "BK1036")
        self.assertEqual(res["latest_close"], 2635.14)

    def test_sector_kline_rejects_unknown_name(self):
        with patch.object(SERVER, "http_get", side_effect=OSError("down")):
            res = SERVER.fetch_sector_kline("不存在的板块XYZ")
        self.assertEqual(res["data_status"], "unavailable")
        self.assertIn("无法解析板块", res["error"])

    @patch.object(SERVER, "http_get")
    def test_sector_fund_flow_with_history(self, mock_get):
        SERVER.CACHE_STORE.clear()
        mock_sectors = [
            {"f12": "BK1036", "f14": "半导体", "f3": 3.5, "f62": 2500000000.0, "f184": 5.2, "f204": "寒武纪", "f205": "688256"},
            {"f12": "BK0475", "f14": "银行", "f3": -1.2, "f62": -1500000000.0, "f184": -3.1, "f204": "工商银行", "f205": "601398"},
        ]
        fflow_kline = ",".join([
            "2026-09-04", "-32075334144.0", "20167107584.0", "11774541824.0",
            "-10996860416.0", "-21078473728.0", "-7.48", "4.70", "2.75", "-2.57", "-4.92",
            "2635.14", "-2.88", "2635.14", "-2.88",
        ])

        def fake_http_get(url, timeout=4, encoding="utf-8"):
            if "clist/get" in url:
                return json.dumps({"data": {"diff": mock_sectors}})
            if "fflow/daykline" in url:
                return json.dumps({"data": {"klines": [fflow_kline]}})
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_http_get
        res = SERVER.fetch_sector_fund_flow(count=2, days=2)
        self.assertEqual(res["source"], "P3_Eastmoney_Sector_Fund_Flow", res)
        self.assertEqual(res["data_status"], "partial", res)
        self.assertIn("ths_sector_fund_flow", res["unavailable_sources"][0])
        self.assertEqual(res["sector_taxonomy"], "eastmoney_industry")
        entry = res["top_inflow_sectors"][0] if res["top_inflow_sectors"][0]["code"] == "BK1036" else res["top_inflow_sectors"][1]
        self.assertEqual(len(entry["history"]), 1)
        self.assertEqual(entry["history"][0]["main_net_inflow_billion"], -320.75)
        self.assertEqual(entry["history"][0]["change_pct"], "-2.88%")
        self.assertEqual(entry["cum_net_inflow_billion"], -320.75)
        self.assertEqual(entry["fund_flow_trend"], "连续净流出")
        # days>1 时 count 上限收紧
        res2 = SERVER.fetch_sector_fund_flow(count=20, days=5)
        self.assertIn("error", res2)

    def _mock_sector_quality_gateways(self, boards, zt_items, zb_items):
        """行业板块表 + 涨停池/炸板池 的统一 mock (按 URL 分流)"""
        def fake_get(url, timeout=4, encoding="utf-8"):
            if "clist/get" in url:
                return json.dumps({"data": {"diff": boards}})
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": zt_items}})
            if "getTopicZBPool" in url:
                return json.dumps({"data": {"pool": zb_items}})
            raise AssertionError("unexpected url: " + url)
        return fake_get

    @patch.object(SERVER, "http_get")
    def test_sector_limit_quality_hybk_prefix_matching(self, mock_get):
        """hybk 为 <=4 字缩写: "农产品加工"板块必须匹配 hybk="农产品加" 的涨停, 全称精确匹配会漏 4 家"""
        boards = [
            {"f12": "BK1054", "f14": "农产品加工"},
            {"f12": "BK0475", "f14": "银行"},
        ]
        zt_items = [
            {"c": "000001", "n": "粮农甲", "hybk": "农产品加", "lbc": 1, "fbt": 92500},
            {"c": "000002", "n": "粮农乙", "hybk": "农产品加", "lbc": 2, "fbt": 93112},
            {"c": "000003", "n": "粮农丙", "hybk": "农产品加", "lbc": 1, "fbt": 100223},
            {"c": "000004", "n": "粮农丁", "hybk": "农产品加", "lbc": 1, "fbt": 142301},
            {"c": "000005", "n": "银行戊", "hybk": "银行", "lbc": 1, "fbt": 92501},
        ]
        zb_items = [{"c": "000009", "n": "粮农己", "hybk": "农产品加", "zbc": 1}]
        mock_get.side_effect = self._mock_sector_quality_gateways(boards, zt_items, zb_items)

        res = SERVER.fetch_sector_limit_quality("农产品加工", "20260904")
        self.assertEqual(res.get("data_status"), "ok", res)
        self.assertEqual(res["sector"], "农产品加工")
        self.assertEqual(res["sector_code"], "BK1054")
        self.assertEqual(res["sealed_count"], 4)   # 缩写前缀匹配不漏票
        self.assertEqual(res["broken_count"], 1)
        self.assertEqual(res["touched_count"], 5)
        self.assertEqual(res["sector_break_rate"], "20.00%")  # 1/5, 而非漏票后的 1/1
        self.assertEqual(res["seal_quality_q"], 80.0)
        self.assertEqual(len(res["limit_up_stocks"]), 4)
        self.assertEqual(res["limit_up_stocks"][0]["industry_raw"], "农产品加")

    @patch.object(SERVER, "http_get")
    def test_sector_limit_quality_exact_short_name_and_bk_code(self, mock_get):
        """hybk 恰为全称(<=4字板块)精确命中; BK 代码直查等价中文名"""
        boards = [{"f12": "BK0475", "f14": "银行"}]
        zt_items = [
            {"c": "601398", "n": "工商银行", "hybk": "银行", "lbc": 1, "fbt": 92500},
            {"c": "601939", "n": "建设银行", "hybk": "银行", "lbc": 1, "fbt": 93000},
            {"c": "601288", "n": "农业银行", "hybk": "银行", "lbc": 1, "fbt": 94000},
        ]
        mock_get.side_effect = self._mock_sector_quality_gateways(boards, zt_items, [])

        res = SERVER.fetch_sector_limit_quality("BK0475", "2026-09-04")  # 紧凑日期也要归一
        self.assertEqual(res.get("data_status"), "ok", res)
        self.assertEqual(res["date"], "20260904")
        self.assertEqual(res["sealed_count"], 3)
        self.assertEqual(res["broken_count"], 0)
        self.assertEqual(res["sector_break_rate"], "0.00%")
        self.assertEqual(res["seal_quality_q"], 100.0)

    @patch.object(SERVER, "http_get")
    def test_industry_board_list_paginates_total(self, mock_get):
        """行业板块 total (~496) 超单页 100 上限时必须翻页聚合, 否则成员表按当日涨跌幅截断漂移"""
        def fake_get(url, timeout=4, encoding="utf-8"):
            self.assertIn("clist/get", url)
            pn = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["pn"][0])
            total, start = 250, (pn - 1) * 100
            count = min(100, total - start)
            rows = [{"f12": f"BK{start + i + 1:04d}", "f14": f"板块{start + i + 1}"} for i in range(count)]
            return json.dumps({"data": {"total": total, "diff": rows}})

        mock_get.side_effect = fake_get
        boards = SERVER.fetch_industry_board_list()
        self.assertEqual(len(boards), 250)
        requested_pns = [int(urllib.parse.parse_qs(urllib.parse.urlparse(c[0][0]).query)["pn"][0])
                         for c in mock_get.call_args_list]
        self.assertEqual(requested_pns, [1, 2, 3])

    @patch.object(SERVER, "http_get")
    def test_industry_board_list_single_page_without_total(self, mock_get):
        """响应无 total 视为单页数据源, 不翻页 (兼容旧网关与测试桩)"""
        mock_get.return_value = json.dumps({"data": {"diff": [{"f12": "BK0428", "f14": "电力"}]}})
        boards = SERVER.fetch_industry_board_list()
        self.assertEqual(len(boards), 1)
        self.assertEqual(mock_get.call_count, 1)

    @patch.object(SERVER, "http_get")
    def test_industry_board_list_falls_back_to_mirror_host(self, mock_get):
        """主域被限流/断连时自动切换镜像域名拉取同一张板块表"""
        hosts = []

        def fake_get(url, timeout=4, encoding="utf-8"):
            host = urllib.parse.urlparse(url).hostname
            hosts.append(host)
            if host == "push2.eastmoney.com":
                raise OSError("RemoteDisconnected")
            return json.dumps({"data": {"total": 2, "diff": [
                {"f12": "BK0475", "f14": "银行Ⅱ"}, {"f12": "BK1036", "f14": "半导体"}]}})

        mock_get.side_effect = fake_get
        boards = SERVER.fetch_industry_board_list()
        self.assertEqual(len(boards), 2)
        self.assertTrue(any(h and h != "push2.eastmoney.com" and h.endswith("push2.eastmoney.com") for h in hosts))

    @patch.object(SERVER, "http_get")
    def test_sector_limit_quality_accepts_semiconductor_bk1036(self, mock_get):
        """BK1036/半导体 是行业板块 (曾被单页截断的行业板块表误拒), 成员校验必须通过"""
        boards = [{"f12": "BK1036", "f14": "半导体"}, {"f12": "BK0475", "f14": "银行Ⅱ"}]
        mock_get.side_effect = self._mock_sector_quality_gateways(boards, [], [])
        res = SERVER.fetch_sector_limit_quality("半导体", "20260904")
        self.assertNotIn("不在东财行业板块表内", res.get("error", ""))
        self.assertIn("涨停池与炸板池均为空", res.get("error", ""))

    @patch.object(SERVER, "http_get", side_effect=OSError("offline"))
    @patch.object(SERVER, "fetch_industry_board_list")
    def test_sector_limit_quality_rejection_lists_available_boards(self, mock_boards, mock_get):
        """板块无效时错误里回传全量可用行业板块清单, 调用方一次改对传参"""
        mock_boards.return_value = [
            {"code": "BK1036", "name": "半导体"},
            {"code": "BK0475", "name": "银行Ⅱ"},
        ]
        res = SERVER.fetch_sector_limit_quality("BK9999", "20260904")
        self.assertEqual(res["data_status"], "unavailable")
        self.assertIn("不在东财行业板块表内", res["error"])
        self.assertEqual(res["available_industry_boards"], mock_boards.return_value)
        self.assertIn("hybk", res["hint"])

        res2 = SERVER.fetch_sector_limit_quality("某某概念板块XYZ", "20260904")
        self.assertIn("无法解析板块", res2["error"])
        self.assertEqual(res2["available_industry_boards"], mock_boards.return_value)

    @patch.object(SERVER, "http_get", side_effect=OSError("offline"))
    @patch.object(SERVER, "fetch_industry_board_list")
    def test_resolve_sector_code_uses_full_board_table(self, mock_boards, mock_get):
        """全量板块表兜底解析: 精确名 (含Ⅱ后缀) 与唯一子串模糊名均可命中"""
        mock_boards.return_value = [
            {"code": "BK0473", "name": "证券Ⅱ"},
            {"code": "BK0433", "name": "农林牧渔"},
        ]
        self.assertEqual(SERVER.resolve_sector_code("证券Ⅱ"), "BK0473")
        self.assertEqual(SERVER.resolve_sector_code("农林"), "BK0433")
        self.assertIsNone(SERVER.resolve_sector_code("不存在的板块XYZ"))

    def test_static_sector_map_no_cross_wiring(self):
        """静态板块映射回归钉: 关键行业各归其位且互不共享代码 (曾出现通信设备→银行/电子元件→证券串号)"""
        sm = SERVER.STATIC_SECTOR_MAP
        for code in sm.values():
            self.assertRegex(code, r"^BK\d{4}$")
        self.assertEqual(sm["通信设备"], "BK0448")
        self.assertEqual(sm["电子元件"], "BK0459")
        self.assertEqual(sm["光伏设备"], "BK1031")
        # 电池历史映射 BK1033 实为东财「燃气」板块，已移除并改走全量板块表动态解析
        self.assertNotIn("电池", sm)
        self.assertNotIn("锂电池", sm)
        self.assertNotIn("BK1033", sm.values())
        self.assertEqual(sm["汽车整车"], "BK1029")
        self.assertEqual(sm["白酒"], "BK0896")
        self.assertEqual(sm["钢铁"], "BK0479")
        self.assertEqual(sm["电网设备"], "BK0457")
        self.assertEqual(sm["煤炭"], "BK0437")
        canonical = ["半导体", "通信设备", "电子元件", "证券", "银行", "保险",
                     "汽车整车", "光伏设备", "白酒", "钢铁", "电网设备"]
        codes = [sm[n] for n in canonical]
        self.assertEqual(len(set(codes)), len(codes))

    @patch.object(SERVER, "http_get")
    def test_sector_fund_flow_covers_all_pages(self, mock_get):
        """资金流榜必须覆盖翻页后的全量板块 (曾只取单页 100 行, 流出榜尾部被截断)"""
        rows = [{"f12": f"BK{1000 + i}", "f14": f"板块{i}", "f3": 0.0,
                 "f62": (500.0 - i) * 1e8, "f184": 1.0, "f204": "龙头", "f205": "600000"}
                for i in range(250)]

        def fake_get(url, timeout=4, encoding="utf-8"):
            pn = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["pn"][0])
            start = (pn - 1) * 100
            return json.dumps({"data": {"total": len(rows), "diff": rows[start:start + 100]}})

        mock_get.side_effect = fake_get
        res = SERVER.fetch_sector_fund_flow(count=3, days=1)
        self.assertEqual(res.get("source"), "P3_Eastmoney_Sector_Fund_Flow", res)
        self.assertEqual(res.get("data_status"), "partial", res)
        self.assertIn("ths_sector_fund_flow", res["unavailable_sources"][0])
        self.assertEqual(res["total_sectors_tracked"], 250)
        self.assertEqual(res["top_outflow_sectors"][0]["name"], "板块249")
        self.assertEqual(res["top_inflow_sectors"][0]["name"], "板块0")

    @patch.object(SERVER, "http_get", side_effect=OSError("blocked"))
    def test_industry_board_rows_negative_cache(self, mock_get):
        """clist 主机族整体失败进入 60s 负缓存: 重复调用直接快速失败, 不再打满 4 台镜像"""
        with self.assertRaises(OSError):
            SERVER.fetch_industry_board_rows("f12,f14")
        calls_after_first = mock_get.call_count
        self.assertGreater(calls_after_first, 0)
        with self.assertRaises(ConnectionError):
            SERVER.fetch_industry_board_rows("f12,f14")
        self.assertEqual(mock_get.call_count, calls_after_first)

    @patch.object(SERVER, "http_get")
    def test_sector_fund_flow_ths_primary_and_history_status(self, mock_get):
        """同花顺为主源时: days=1 返回 data_status=ok 且不打东财;
        days>1 但本地尚无历史快照时标记 partial + history_unavailable"""
        ths_html = (
            "<table><tr><th>序号</th><th>行业</th></tr>"
            "<tr><td>1</td>"
            "<td><a href='http://data.10jqka.com.cn/funds/detail/code/881121/'>半导体</a></td>"
            "<td>x</td><td>2.35%</td><td>120.5</td><td>80.2</td><td>40.3</td><td>200.7</td>"
            "<td><a href='http://stockpage.10jqka.com.cn/688256/'>寒武纪</a></td><td>+10.00%</td></tr>"
            "<tr><td>2</td>"
            "<td><a href='http://data.10jqka.com.cn/funds/detail/code/881164/'>文化传媒</a></td>"
            "<td>x</td><td>-1.20%</td><td>10.0</td><td>30.0</td><td>-20.0</td><td>40.0</td>"
            "<td><a href='http://stockpage.10jqka.com.cn/300058/'>蓝色光标</a></td><td>-3.00%</td></tr>"
            "</table>"
        )

        def fake_get(url, timeout=4, encoding="utf-8"):
            if "hyzjl" in url:
                return ths_html
            raise AssertionError("同花顺主源可用时不应请求东财: " + url)

        mock_get.side_effect = fake_get
        with tempfile.TemporaryDirectory() as tmpdir, \
             patch.dict(os.environ, {"STOCK_PROMPT_SECTOR_CACHE_DIR": tmpdir}):
            res1 = SERVER.fetch_sector_fund_flow(count=3, days=1)
            self.assertEqual(res1["source"], "P3_THS_Sector_Fund_Flow")
            self.assertEqual(res1["data_status"], "ok", res1)
            self.assertEqual(res1["sector_taxonomy"], "ths_industry")
            self.assertNotIn("unavailable_sources", res1)

            SERVER.CACHE_STORE.clear()
            res = SERVER.fetch_sector_fund_flow(count=3, days=2)
            self.assertEqual(res["source"], "P3_THS_Sector_Fund_Flow")
            self.assertEqual(res["data_status"], "partial", res)
            self.assertEqual(res["sector_taxonomy"], "ths_industry")
            self.assertTrue(res["history_unavailable"])
            self.assertEqual(res["history_days_requested"], 2)
            self.assertEqual(res["history_days_observed"], 1)
            self.assertEqual(res["history_days"], 1)
            self.assertEqual(res["observed_dates"], [res["date"]])
            self.assertNotIn("unavailable_sources", res)
            self.assertEqual(res["top_inflow_sectors"][0]["name"], "半导体")
            self.assertIn("寒武纪", res["top_inflow_sectors"][0]["leading_stock"])
            self.assertTrue(all("searchapi" not in c[0][0] for c in mock_get.call_args_list))
            self.assertLessEqual(mock_get.call_count, 2)
            self.assertEqual(res["top_inflow_sectors"][0]["code"], "THS_881121")
            self.assertEqual(res["top_inflow_sectors"][0]["ths_code"], "881121")

    @patch.object(SERVER, "http_get")
    @patch.object(SERVER, "fetch_industry_board_list")
    def test_resolve_sector_code_prefers_exact_table_then_industry_suggest(self, mock_boards, mock_get):
        """全表精确同名先于联想网关 (联想首个命中可能是概念/子行业); 联想命中时行业(MktNum=90)优先于概念"""
        mock_boards.return_value = [{"code": "BK2001", "name": "算力服务器Ⅱ"}]

        def fake_suggest(url, timeout=3, encoding="utf-8"):
            return json.dumps({"QuotationCodeTable": {"Data": [
                {"Code": "BK1134", "Name": "算力概念", "Classify": "BK", "MktNum": "90"}]}})

        mock_get.side_effect = fake_suggest
        self.assertEqual(SERVER.resolve_sector_code("算力服务器Ⅱ"), "BK2001")

        mock_boards.side_effect = OSError("table down")
        self.assertEqual(SERVER.resolve_sector_code("智算"), "BK1134")

    @patch.object(SERVER, "http_get", side_effect=OSError("offline"))
    @patch.object(SERVER, "fetch_industry_board_list")
    def test_sector_kline_unresolvable_lists_candidates(self, mock_boards, mock_get):
        """名称歧义 (子串命中多个板块) 时返回候选清单, 不静默二选一"""
        mock_boards.return_value = [
            {"code": "BK0457", "name": "电网设备"},
            {"code": "BK1309", "name": "电网自动化设备"},
        ]
        res = SERVER.fetch_sector_kline("电网", count=20)
        self.assertEqual(res["data_status"], "unavailable")
        self.assertEqual(res["sector_candidates"],
                         ["电网设备(BK0457)", "电网自动化设备(BK1309)"])

    @patch.object(SERVER, "http_get", side_effect=OSError("down"))
    def test_sector_kline_explicit_source_unavailable(self, mock_get):
        """/全链路失败时显式标注 source_unavailable 与失败源清单, 而非返回全 None 空壳"""
        res = SERVER.fetch_sector_kline("BK9999", count=20)
        self.assertEqual(res["data_status"], "unavailable")
        self.assertTrue(res["source_unavailable"])
        self.assertTrue(any("eastmoney_standard_kline" in s for s in res["unavailable_sources"]))
        self.assertTrue(any("eastmoney_fflow_daykline" in s for s in res["unavailable_sources"]))

    @patch.object(SERVER, "http_get")
    def test_em_index_daily_mirror_fallback(self, mock_get):
        """push2his 主域被限流时自动切换镜像域名, 历史成交额不再单点依赖主域"""
        klines = [
            "2026-09-02,3920.00,3950.00,3960.00,3910.00,1,65000000000",
            "2026-09-03,3955.00,3986.00,3990.00,3950.00,1,66000000000",
        ]

        def fake_get(url, timeout=5, encoding="utf-8"):
            if url.startswith("https://push2his.eastmoney.com/"):
                raise OSError("RemoteDisconnected")
            if "secid=1.000001" in url:
                return json.dumps({"data": {"klines": klines}})
            raise AssertionError("unexpected url: " + url)

        mock_get.side_effect = fake_get
        bars = SERVER.fetch_em_index_daily("1.000001", 5)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[-1]["date"], "2026-09-03")
        self.assertEqual(bars[-1]["amount_yuan"], 66000000000.0)

    @patch.object(SERVER, "http_get")
    def test_sector_limit_quality_ambiguous_prefix_excluded(self, mock_get):
        """缩写同时是多个板块前缀时无法归属: 剔除计数并披露, 不硬塞给目标板块"""
        boards = [
            {"f12": "BK1054", "f14": "农产品加工"},
            {"f12": "BK1099", "f14": "农产品加工服务"},
        ]
        zt_items = [
            {"c": "000001", "n": "歧义甲", "hybk": "农产品加", "lbc": 1, "fbt": 92500},
            {"c": "000002", "n": "明确乙", "hybk": "农产品加工", "lbc": 1, "fbt": 92600},
        ]
        mock_get.side_effect = self._mock_sector_quality_gateways(boards, zt_items, [])

        res = SERVER.fetch_sector_limit_quality("农产品加工", "20260904")
        self.assertEqual(res.get("data_status"), "ok", res)
        self.assertEqual(res["sealed_count"], 1)  # 仅全称精确命中的 1 家
        self.assertEqual(len(res["ambiguous_industry_stocks"]), 1)
        self.assertEqual(res["ambiguous_industry_stocks"][0]["ambiguous_with"], ["农产品加工服务"])

    @patch.object(SERVER, "http_get")
    def test_sector_limit_quality_small_sample_q_null(self, mock_get):
        """触板 <3 家: Q 记 null 并说明, 不得借用全市场炸板率"""
        boards = [{"f12": "BK0475", "f14": "银行"}]
        zt_items = [
            {"c": "601398", "n": "工商银行", "hybk": "银行", "lbc": 1, "fbt": 92500},
            {"c": "601939", "n": "建设银行", "hybk": "银行", "lbc": 1, "fbt": 93000},
        ]
        zb_items = [{"c": "601288", "n": "农业银行", "hybk": "银行", "zbc": 2}]
        mock_get.side_effect = self._mock_sector_quality_gateways(boards, zt_items, zb_items)

        res = SERVER.fetch_sector_limit_quality("银行", "20260904")
        self.assertEqual(res.get("data_status"), "ok", res)
        self.assertEqual(res["touched_count"], 3)  # 恰好 3 家 => 有 Q
        self.assertEqual(res["seal_quality_q"], 66.7)

        SERVER.CACHE_STORE.clear()
        zb_items.append({"c": "601658", "n": "邮储银行", "hybk": "银行", "zbc": 1})
        # touched 4 仍然 >=3; 构造 <3: 只留 1 涨停 1 炸板
        zt_items_small = zt_items[:1]
        zb_items_small = zb_items[:1]
        mock_get.side_effect = self._mock_sector_quality_gateways(boards, zt_items_small, zb_items_small)
        res2 = SERVER.fetch_sector_limit_quality("银行", "20260904")
        self.assertEqual(res2["touched_count"], 2)
        self.assertIsNone(res2["seal_quality_q"])
        self.assertIn("触板不足", res2["q_note"])

    @patch.object(SERVER, "http_get")
    def test_sector_limit_quality_rejects_unknown_and_concept(self, mock_get):
        boards = [{"f12": "BK0475", "f14": "银行"}]
        mock_get.side_effect = self._mock_sector_quality_gateways(boards, [], [])

        res = SERVER.fetch_sector_limit_quality("不存在的板块XYZ", "20260904")
        self.assertEqual(res["data_status"], "unavailable")
        self.assertIn("无法解析板块", res["error"])

        res2 = SERVER.fetch_sector_limit_quality("BK9999", "20260904")  # 概念/未知代码
        self.assertEqual(res2["data_status"], "unavailable")
        self.assertIn("行业板块表内", res2["error"])

        res3 = SERVER.fetch_sector_limit_quality("农产品加工", "2026-9-4")  # 非法日期
        self.assertEqual(res3["data_status"], "unavailable")

    @patch.object(SERVER, "http_get")
    def test_sector_limit_quality_marks_partial_on_pool_failure(self, mock_get):
        """单侧池失败 => partial 且披露; 双侧皆空(疑似非交易日) => unavailable"""
        boards = [{"f12": "BK0475", "f14": "银行"}]

        def fake_get(url, timeout=4, encoding="utf-8"):
            if "clist/get" in url:
                return json.dumps({"data": {"diff": boards}})
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": [{"c": "601398", "n": "工商银行", "hybk": "银行", "lbc": 1}]}})
            raise OSError("zb pool down")
        mock_get.side_effect = fake_get
        res = SERVER.fetch_sector_limit_quality("银行", "20260904")
        self.assertEqual(res["data_status"], "partial")
        self.assertEqual(res["sealed_count"], 1)
        self.assertTrue(any("炸板池" in s for s in res["unavailable_sources"]))

        SERVER.CACHE_STORE.clear()
        def fake_get_empty(url, timeout=4, encoding="utf-8"):
            if "clist/get" in url:
                return json.dumps({"data": {"diff": boards}})
            return json.dumps({"data": {"pool": []}})
        mock_get.side_effect = fake_get_empty
        res2 = SERVER.fetch_sector_limit_quality("银行", "20260101")
        self.assertEqual(res2["data_status"], "unavailable")
        self.assertIn("非交易日", res2["error"])

    def test_lhb_market_summary_normalizes_compact_date(self):
        """全市场概览传 YYYYMMDD 紧凑日期必须归一化为横杠格式, 否则上游必然查空"""
        captured = []

        def fake_get(url, timeout=4, encoding="utf-8"):
            captured.append(url)
            return json.dumps({"result": {"data": [{
                "SECURITY_CODE": "000017", "SECURITY_NAME_ABBR": "深中华A",
                "TRADE_DATE": "2026-09-04 00:00:00", "CHANGE_RATE": -7.5,
                "CLOSE_PRICE": 5.2, "TOTAL_NET": -45587543.84, "TURNRATE": 12.3,
                "EXPLANATION": "日跌幅偏离值达到7%",
            }]}})

        with patch.object(SERVER, "http_get", side_effect=fake_get):
            res = SERVER.fetch_longhubang_detail(symbol=None, date_str="20260904")
        self.assertEqual(res["data_status"], "ok")
        self.assertEqual(res["date"], "2026-09-04")
        self.assertEqual(res["top_net_buy_stocks"][0]["code"], "000017")
        self.assertTrue(any("2026-09-04" in urllib.parse.unquote(u) for u in captured))
        self.assertFalse(any("20260904" in urllib.parse.unquote(u).split("filter")[-1] for u in captured))

    def test_lhb_org_seat_net_merges_buy_and_sell_sides(self):
        """机构专用净额必须按席位合并买卖两榜的 NET, 单边相减会丢席位自身对冲"""
        mock_buy = {"result": {"data": [{"OPERATEDEPT_NAME": "机构专用", "BUY": 50000000, "SELL": 0, "NET": 50000000}]}}
        mock_sell = {"result": {"data": [{"OPERATEDEPT_NAME": "机构专用", "BUY": 0, "SELL": 30000000, "NET": -30000000}]}}
        mock_sum = {"result": {"data": [{"SECURITY_NAME_ABBR": "思泉新材", "TRADE_DATE": "2026-09-04 00:00:00",
                                          "TOTAL_BUY": 100000000, "TOTAL_SELL": 50000000, "TOTAL_NET": 50000000}]}}

        with patch.object(SERVER, "http_get", side_effect=[json.dumps(mock_buy), json.dumps(mock_sell), json.dumps(mock_sum)]):
            res = SERVER.fetch_longhubang_detail(symbol="301489")
        self.assertEqual(res["org_seat_count"], 1)
        self.assertEqual(res["org_seat_net_wan"], "+2000.00 万元")  # 5000万 - 3000万
        self.assertEqual(res["seat_quality_judgment"], "机构席位净买入")
        self.assertEqual(res["org_seat_net_details"][0]["net_wan"], "+2000.00 万")

    def test_lhb_only_explicit_institution_seat_is_classified_institutional(self):
        """营业部名称里含「机构」两字不等于交易所机构专用席位。"""
        mock_buy = {"result": {"data": [
            {"OPERATEDEPT_NAME": "机构专用", "BUY": 50000000, "SELL": 0, "NET": 50000000},
            {"OPERATEDEPT_NAME": "某证券股份有限公司机构营业部", "BUY": 10000000, "SELL": 0, "NET": 10000000},
            {"OPERATEDEPT_NAME": "沪股通专用", "BUY": 8000000, "SELL": 0, "NET": 8000000},
        ]}}
        mock_sell = {"result": {"data": [
            {"OPERATEDEPT_NAME": "机构专用", "BUY": 0, "SELL": 30000000, "NET": -30000000},
        ]}}
        mock_sum = {"result": {"data": [{"SECURITY_NAME_ABBR": "测试股", "TRADE_DATE": "2026-09-04 00:00:00"}]}}
        with patch.object(SERVER, "http_get", side_effect=[json.dumps(mock_buy), json.dumps(mock_sell), json.dumps(mock_sum)]):
            res = SERVER.fetch_longhubang_detail(symbol="301489")
        seat_types = {item["seat_name"]: item["seat_type"] for item in res["top5_buyers"]}
        self.assertEqual(seat_types["机构专用"], "机构专用")
        self.assertEqual(seat_types["某证券股份有限公司机构营业部"], "游资营业部")
        self.assertEqual(seat_types["沪股通专用"], "北向专用")
        self.assertEqual(res["org_seat_count"], 1)
        self.assertEqual(res["org_seat_net_wan"], "+2000.00 万元")

    @patch.object(SERVER, "normalize_symbol", return_value="sz300308")
    @patch.object(SERVER, "http_get")
    def test_lhb_resolves_chinese_name_to_six_digit_code(self, mock_get, mock_normalize):
        mock_get.side_effect = [
            json.dumps({"result": {"data": []}}),
            json.dumps({"result": {"data": []}}),
            json.dumps({"result": {"data": [{
                "SECURITY_NAME_ABBR": "中际旭创", "TRADE_DATE": "2026-09-04 00:00:00",
                "TOTAL_BUY": 100000000, "TOTAL_SELL": 50000000, "TOTAL_NET": 50000000,
            }]}}),
        ]
        res = SERVER.fetch_longhubang_detail(symbol="中际旭创")
        self.assertEqual(res["name"], "中际旭创")
        mock_normalize.assert_called_once_with("中际旭创")
        for call in mock_get.call_args_list:
            self.assertIn('SECURITY_CODE="300308"', urllib.parse.unquote(call.args[0]))
            self.assertNotIn("中际旭创", call.args[0])

    def test_live_fund_flow_date_uses_data_session_not_collection_day(self):
        self.assertEqual(SERVER._live_fund_flow_date(datetime(2026, 12, 20, 16, 0)), "2026-12-18")
        self.assertEqual(SERVER._live_fund_flow_date(datetime(2026, 12, 21, 8, 30)), "2026-12-18")
        self.assertEqual(SERVER._live_fund_flow_date(datetime(2026, 12, 21, 10, 0)), "2026-12-21")
        self.assertEqual(SERVER._live_fund_flow_date(datetime(2026, 10, 1, 16, 0)), "2026-09-30")

    def test_host_throttle_enforces_min_interval(self):
        """同一主机第二次请求必须先经过最小间隔限速; 不同主机不受影响"""
        class MockResp:
            def read(self, n=-1):
                return b"{}"
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        with patch("urllib.request.urlopen", return_value=MockResp()):
            SERVER.http_get("https://push2.eastmoney.com/a?req=1")   # 首次不限速
            SERVER.http_get("https://push2.eastmoney.com/a?req=2")   # 同主机 => 限速
            SERVER.http_get("https://web.ifzq.gtimg.cn/b?req=1")     # 不同主机 => 不限速
        self.assertEqual(self.sleep_mock.call_count, 1)
        args, _ = self.sleep_mock.call_args
        self.assertGreaterEqual(args[0], 0.3)
        self.assertLessEqual(args[0], SERVER.HOST_MIN_INTERVAL_SECONDS + 0.01)

    def test_circuit_breaker_ignores_http_4xx(self):
        """单端点 HTTP 4xx 不计入熔断: 主机对其余工具保持可用"""
        url = "https://push2.eastmoney.com/api/qt/clist/get?x=1"
        err = urllib.error.HTTPError(url, 404, "Not Found", None, io.BytesIO(b""))
        with patch("urllib.request.urlopen", side_effect=err):
            for _ in range(SERVER.BREAKER_FAILURE_THRESHOLD + 2):
                with self.assertRaises(urllib.error.HTTPError):
                    SERVER.http_get(url)
        self.assertNotIn("push2.eastmoney.com", SERVER._HOST_FAILURE_STATE)

    def test_circuit_breaker_ignores_local_url_encoding_errors(self):
        """无效代码拼出的非 ASCII URL 在发请求前就应失败，不得累计主机失败熔断正常代码。"""
        bad_url = "https://qt.gtimg.cn/q=不是股票代码"
        for _ in range(SERVER.BREAKER_FAILURE_THRESHOLD + 1):
            with self.assertRaisesRegex(ValueError, "未发出请求"):
                SERVER.http_get(bad_url)
        self.assertNotIn("qt.gtimg.cn", SERVER._HOST_FAILURE_STATE)

        class MockResp:
            def read(self, n=-1):
                return b"ok"
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        with patch("urllib.request.urlopen", return_value=MockResp()):
            self.assertEqual(SERVER.http_get("https://qt.gtimg.cn/q=sh600519"), "ok")

    def test_circuit_breaker_records_http_5xx(self):
        """HTTP 5xx 视为主机故障计入熔断: 连续 3 次后快速失败"""
        url = "https://push2.eastmoney.com/api/qt/stock/kline/get?x=1"
        err = urllib.error.HTTPError(url, 503, "Service Unavailable", None, io.BytesIO(b""))
        with patch("urllib.request.urlopen", side_effect=err):
            for _ in range(SERVER.BREAKER_FAILURE_THRESHOLD):
                with self.assertRaises(urllib.error.HTTPError):
                    SERVER.http_get(url)
            with self.assertRaises(ConnectionError):
                SERVER.http_get(url)

    def test_circuit_breaker_opens_after_consecutive_failures(self):
        """同主机连续 3 次连接失败后熔断: 第 4 次快速抛 ConnectionError 且不再发起真实请求"""
        url = "https://push2.eastmoney.com/api/qt/clist/get?x=1"
        with patch("urllib.request.urlopen", side_effect=OSError("down")):
            for _ in range(SERVER.BREAKER_FAILURE_THRESHOLD):
                with self.assertRaises(OSError):
                    SERVER.http_get(url)
            # 若仍发起真实请求, urlopen mock 会抛 OSError 而非 ConnectionError, 断言即失败
            with self.assertRaises(ConnectionError):
                SERVER.http_get("https://push2.eastmoney.com/api/qt/clist/get?x=2")

    def test_circuit_breaker_resets_on_success(self):
        """任一请求成功即清空该主机失败计数, 不影响后续正常调用"""
        host = "push2.eastmoney.com"
        SERVER._breaker_record_failure(host)
        SERVER._breaker_record_failure(host)
        self.assertIsNone(SERVER._HOST_FAILURE_STATE[host]["opened_at"])  # 2次未达阈值, 未熔断

        class MockResp:
            def read(self, n=-1):
                return b"{}"
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        with patch("urllib.request.urlopen", return_value=MockResp()):
            SERVER.http_get("https://push2.eastmoney.com/x?ok=1")
        self.assertNotIn(host, SERVER._HOST_FAILURE_STATE)

    def test_circuit_breaker_half_open_probe_success(self):
        """熔断冷却期满后转为半开，单次试探成功后彻底恢复"""
        host = "push2.eastmoney.com"
        for _ in range(SERVER.BREAKER_FAILURE_THRESHOLD):
            SERVER._breaker_record_failure(host)
        self.assertIsNotNone(SERVER._HOST_FAILURE_STATE[host]["opened_at"])

        # 模拟冷却期已过 (快进时间)
        SERVER._HOST_FAILURE_STATE[host]["opened_at"] -= (SERVER.BREAKER_COOLDOWN_SECONDS + 10)

        class MockResp:
            def read(self, n=-1):
                return b'{"probe": "ok"}'
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        with patch("urllib.request.urlopen", return_value=MockResp()):
            res = SERVER.http_get(f"https://{host}/api/test")
            self.assertEqual(res, '{"probe": "ok"}')

        self.assertNotIn(host, SERVER._HOST_FAILURE_STATE)

    def test_circuit_breaker_half_open_failure_reopens_with_backoff(self):
        """半开试探失败后重新熔断，且冷却时间翻倍退避"""
        host = "push2.eastmoney.com"
        for _ in range(SERVER.BREAKER_FAILURE_THRESHOLD):
            SERVER._breaker_record_failure(host)

        SERVER._HOST_FAILURE_STATE[host]["opened_at"] -= (SERVER.BREAKER_COOLDOWN_SECONDS + 10)

        err = urllib.error.HTTPError(f"https://{host}/api/test", 503, "Unavailable", None, io.BytesIO(b""))
        with patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(urllib.error.HTTPError):
                SERVER.http_get(f"https://{host}/api/test")

        rec = SERVER._HOST_FAILURE_STATE[host]
        self.assertIsNotNone(rec["opened_at"])
        self.assertEqual(rec["state"], "open")
        self.assertGreater(rec["cooldown"], SERVER.BREAKER_COOLDOWN_SECONDS)

    def test_circuit_breaker_half_open_blocks_concurrency(self):
        """处于半开状态且探测进行中时，拦截并发请求"""
        host = "push2.eastmoney.com"
        for _ in range(SERVER.BREAKER_FAILURE_THRESHOLD):
            SERVER._breaker_record_failure(host)

        SERVER._HOST_FAILURE_STATE[host]["opened_at"] -= (SERVER.BREAKER_COOLDOWN_SECONDS + 10)

        SERVER._breaker_check(host)
        self.assertEqual(SERVER._HOST_FAILURE_STATE[host]["state"], "half_open")
        self.assertTrue(SERVER._HOST_FAILURE_STATE[host]["half_open_in_flight"])

        with self.assertRaises(ConnectionError) as cm:
            SERVER._breaker_check(host)
        self.assertIn("半开试探状态", str(cm.exception))

    def test_http_retry_jittered_backoff(self):
        """网络异常重试时触发带抖动的退避等待"""
        url = "https://push2.eastmoney.com/retry/test"
        class MockResp:
            def read(self, n=-1):
                return b'{"retry": "success"}'
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass

        with patch("urllib.request.urlopen", side_effect=[OSError("transient net error"), MockResp()]):
            res = SERVER.http_get(url)
            self.assertEqual(res, '{"retry": "success"}')

        self.assertTrue(self.sleep_mock.called)
        backoff_calls = [arg[0][0] for arg in self.sleep_mock.call_args_list if arg[0][0] >= 0.4]
        self.assertGreaterEqual(len(backoff_calls), 1)

    def test_ttl_for_history_long_caches_completed_days(self):
        """收盘定格的历史日期用长缓存, 当日或无日期用短缓存"""
        self.assertEqual(SERVER.ttl_for_history("2026-09-04 00:00:00"), SERVER.HISTORICAL_CACHE_TTL_SECONDS)
        self.assertEqual(SERVER.ttl_for_history("2026-09-04"), SERVER.HISTORICAL_CACHE_TTL_SECONDS)
        self.assertEqual(SERVER.ttl_for_history(datetime.now().strftime("%Y-%m-%d")), SERVER.CACHE_TTL_SECONDS)
        self.assertEqual(SERVER.ttl_for_history(None), SERVER.CACHE_TTL_SECONDS)

    def test_market_breadth_median_pct(self):
        """测试全市场涨跌幅中位数插值计算"""
        with patch.object(SERVER, "http_get") as mock_get:
            def fake_get(url, **kwargs):
                if "getTopicZDFenBu" in url:
                    return json.dumps({
                        "data": {
                            "qdate": "20260916",
                            "fenbu": [{"-1": 1000}, {"0": 500}, {"1": 1500}]
                        }
                    })
                if "fqkline" in url:
                    return json.dumps({"data": {"sh000001": {"day": [["2026-09-15", "1", "2", "3", "4", "100"], ["2026-09-16", "1", "2", "3", "4", "100"]]}}})
                return json.dumps({"data": {"pool": []}})
            mock_get.side_effect = fake_get
            SERVER.CACHE_STORE.clear()
            res = SERVER.fetch_market_breadth(days=2)
            snap = res.get("latest_exact_snapshot")
            self.assertIsNotNone(snap)
            self.assertIn("median_change_pct", snap)
            self.assertIn("median_pct", snap)

    def test_limit_up_ladder_all_leaders(self):
        """测试首板及各板输出全量标的 all_leaders 与行业分布 industry_distribution"""
        with patch.object(SERVER, "http_get") as mock_get:
            stocks = [{"c": f"00000{i:02d}", "n": f"股{i}", "hybk": "半导体" if i % 2 == 0 else "通信设备", "lbc": 1} for i in range(25)]
            mock_get.return_value = json.dumps({"data": {"pool": stocks}})
            SERVER.CACHE_STORE.clear()
            res = SERVER.fetch_limit_up_ladder("20260915")
            self.assertEqual(res["total_limit_up"], 25)
            board1 = next(b for b in res["ladder_distribution"] if "1" in b["height"])
            self.assertEqual(board1["count"], 25)
            self.assertEqual(len(board1["all_leaders"]), 25)
            self.assertTrue(len(board1["industry_distribution"]) > 0)

    def test_stock_quote_capacity_core_tag(self):
        """测试个股成交额与容量中军标签识别"""
        with patch.object(SERVER, "http_get") as mock_get:
            p = [""] * 50
            p[1] = "中兴通讯"
            p[2] = "000063"
            p[3] = "35.00"
            p[4] = "34.00"
            p[37] = "350000.00"  # 35亿成交额
            p[45] = "1675.00"    # 1675亿总市值
            mock_get.return_value = f'v_sz000063="{"~".join(p)}";'
            SERVER.CACHE_STORE.clear()
            quote = SERVER.fetch_stock_quote("000063")
            self.assertEqual(quote["turnover_billion"], 35.0)
            self.assertTrue(quote["is_capacity_core"])
            self.assertEqual(quote["core_role_tag"], "容量中军")

    def test_ths_sector_kline_fallback(self):
        """测试东财K线不可用时自动无缝降级同花顺原生日K网关"""
        with patch.object(SERVER, "http_get") as mock_get:
            def fake_get(url, **kwargs):
                if "push2his" in url:
                    raise ConnectionResetError("EastMoney closed")
                if "10jqka" in url and "bk_881121" in url:
                    mock_data = 'quotebridge_v6_line_bk_881121_01_last({"num":3,"name":"半导体","data":"20260915,100,105,95,102,1000,5000000000;20260916,102,108,100,107,1200,6000000000"})'
                    return mock_data
                raise AssertionError(f"unexpected url: {url}")
            mock_get.side_effect = fake_get
            SERVER.CACHE_STORE.clear()
            res = SERVER.fetch_sector_kline("半导体", count=20)
            self.assertEqual(res["source"], "P3_THS_Sector_Kline")
            self.assertEqual(res["sector_name"], "半导体")
            self.assertEqual(res["latest_close"], 107.0)
            self.assertEqual(res["latest_amount_billion"], 60.0)
            self.assertEqual(res["prev_amount_billion"], 50.0)
            self.assertEqual(res["amount_ratio_1d"], 1.2)

    def test_ths_sector_fund_flow_fallback(self):
        """测试东财资金流不可用时自动无缝降级同花顺全行业资金流网关"""
        with patch.object(SERVER, "http_get") as mock_get:
            def fake_get(url, **kwargs):
                if "push2.eastmoney.com" in url:
                    raise TimeoutError("EastMoney timeout")
                if "10jqka" in url:
                    mock_html = """
                    <table>
                    <tr><th>序号</th><th>行业</th><th>指数</th><th>涨跌幅</th><th>流入</th><th>流出</th><th>净额</th><th>公司家数</th><th>领涨股</th><th>涨跌幅</th></tr>
                    <tr><td>1</td><td><a href="http://q.10jqka.com.cn/thshy/detail/code/881121/">半导体</a></td><td>16000</td><td>+3.5%</td><td>100.0</td><td>80.0</td><td>20.0</td><td>150</td><td><a href="http://stockpage.10jqka.com.cn/688981/">中芯国际</a></td><td>+5.0%</td><td>50.0</td></tr>
                    <tr><td>2</td><td><a href="http://q.10jqka.com.cn/thshy/detail/code/881155/">银行</a></td><td>4000</td><td>-0.5%</td><td>40.0</td><td>55.0</td><td>-15.0</td><td>42</td><td><a href="http://stockpage.10jqka.com.cn/601398/">工商银行</a></td><td>+0.2%</td><td>5.5</td></tr>
                    </table>
                    """
                    return mock_html
                raise AssertionError(f"unexpected url: {url}")
            mock_get.side_effect = fake_get
            SERVER.CACHE_STORE.clear()
            res = SERVER.fetch_sector_fund_flow(count=2)
            self.assertEqual(res["source"], "P3_THS_Sector_Fund_Flow")
            self.assertEqual(len(res["top_inflow_sectors"]), 2)
            top1 = res["top_inflow_sectors"][0]
            self.assertEqual(top1["name"], "半导体")
            self.assertEqual(top1["net_inflow_billion"], "+20.00 亿")
            self.assertIn("中芯国际", top1["leading_stock"])

    def test_ths_sector_map_corrected_codes_and_kline_primary(self):
        """核实修正后的同花顺行业代码映射无串号, 且中文板块名优先走同花顺零东财请求"""
        m = SERVER.THS_SECTOR_MAP
        self.assertEqual(m["电池"], "881281")
        self.assertEqual(m["燃气"], "881146")
        self.assertEqual(m["光伏设备"], "881279")
        self.assertEqual(m["电力"], "881145")
        self.assertEqual(m["钢铁"], "881112")
        self.assertEqual(m["工业金属"], "881168")
        self.assertEqual(m["贵金属"], "881169")
        self.assertEqual(m["计算机设备"], "881130")
        self.assertEqual(m["白酒"], "881273")
        self.assertEqual(m["多元金融"], "881283")
        self.assertEqual(m["电网设备"], "881278")

        with patch.object(SERVER, "http_get") as mock_get:
            def fake_get(url, **kwargs):
                if "10jqka" in url and "bk_881281" in url:
                    # 首尾包含盘前空成交额占位行，应被过滤，不污染 latest_amount_billion
                    return (
                        'quotebridge_v6_line_bk_881281_01_last({"name":"电池","data":'
                        '"20261211,100,105,95,102,1000,5000000000;'
                        '20261214,102,108,100,107,1200,6000000000;'
                        '20261215,,,,107.0,0,,0.000,,,0"})'
                    )
                raise AssertionError("中文板块优先同花顺，不应请求东财: " + url)

            mock_get.side_effect = fake_get
            SERVER.CACHE_STORE.clear()
            res = SERVER.fetch_sector_kline("电池", count=20)
            self.assertEqual(res["source"], "P3_THS_Sector_Kline")
            self.assertEqual(res["sector_taxonomy"], "ths_industry")
            self.assertEqual(res["ths_code"], "bk_881281")
            self.assertEqual(res["latest_date"], "2026-12-14")
            self.assertEqual(res["latest_amount_billion"], 60.0)
            self.assertEqual(res["amount_ratio_1d"], 1.2)

    @patch.object(SERVER, "http_get")
    def test_market_sentiment_historical_prefers_ths_turnover(self, mock_get):
        """历史两市成交额默认走同花顺 zs_1A0001 + zs_399106，不触发东财 push2his"""
        def fake_get(url, timeout=4, encoding="utf-8"):
            if "fqkline" in url:
                return json.dumps({"data": {"sh000001": {"day": [
                    ["2026-12-11", "3620.00", "3629.00", "3630.00", "3610.00", "1"],
                    ["2026-12-14", "3630.00", "3632.59", "3648.41", "3622.70", "1"],
                ]}}})
            if "d.10jqka.com.cn/v6/line/zs_1A0001" in url:
                return 'quotebridge({"name":"上证指数","data":"20261211,3620,3630,3610,3629,1,680000000000;20261214,3630.06,3648.41,3622.70,3632.59,1,714433500000.00;20261215,,,,3632.55,0,,0,,,0"})'
            if "d.10jqka.com.cn/v6/line/zs_399106" in url:
                return 'quotebridge({"name":"深证综指","data":"20261214,2050.63,2070.44,2036.62,2050.81,1,775112690000.00"})'
            if "getTopicZTPool" in url:
                return json.dumps({"data": {"pool": [{"c": "000001", "lbc": 2}]}})
            if "getTopicZBPool" in url or "getTopicDTPool" in url:
                return json.dumps({"data": {"pool": []}})
            raise AssertionError("unexpected eastmoney kline call: " + url)

        mock_get.side_effect = fake_get
        SERVER.CACHE_STORE.clear()
        res = SERVER.fetch_market_sentiment("2026-12-14")
        self.assertEqual(res.get("data_status"), "ok", res)
        self.assertAlmostEqual(res["total_turnover_billion"], 14895.46, places=2)
        self.assertNotIn("unavailable_sources", res)



class IndexWindowHonestyTest(unittest.TestCase):
    def test_index_payload_exposes_ohlc_and_window(self):
        import importlib.util
        from pathlib import Path

        spec = importlib.util.spec_from_file_location(
            "marketgraph_server", Path(__file__).resolve().parents[1] / "mcp" / "marketgraph-mcp" / "server.py"
        )
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
        server.CACHE_STORE.clear()

        def fake_bars(ts_code, count):
            base = 3900.0
            return [
                {"date": f"2026-09-{index + 1:02d}", "open": base + index + 1, "close": base + index,
                 "high": base + index + 5, "low": base + index - 5, "volume": 1e8}
                for index in range(count + 1)
            ]

        with patch.object(server, "fetch_index_daily_bars", side_effect=fake_bars):
            short = server.fetch_index_kline(["SHCI"], count=2)["indices"]["SHCI"]
            long = server.fetch_index_kline(["SHCI"], count=25)["indices"]["SHCI"]

        self.assertIsNone(short["atr14"])
        self.assertFalse(short["extreme_window_is_20d"])
        self.assertEqual(short["extreme_window_bars"], 3)
        self.assertIn("不是 20 日高低", short["extreme_window_note"])
        self.assertIsNotNone(long["atr14"])
        self.assertTrue(long["extreme_window_is_20d"])
        self.assertEqual(long["extreme_window_bars"], 20)
        self.assertNotIn("extreme_window_note", long)
        for key in ("open", "high", "low"):
            self.assertIn(key, long["days"][-1])
if __name__ == "__main__":
    unittest.main()
