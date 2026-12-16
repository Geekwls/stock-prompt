import importlib.util
import unittest
from pathlib import Path


# 报告卡渲染依赖 Pillow（requirements.txt 已声明）。缺失时跳过整个模块，
# 避免 unittest discover 把导入失败记为 ERROR 并漏收集其余用例。
if importlib.util.find_spec("PIL") is None:
    raise unittest.SkipTest(
        "未安装 Pillow，跳过报告卡测试；执行 pip install -r requirements.txt 后恢复"
    )

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "generate_report_card.py"
SPEC = importlib.util.spec_from_file_location("generate_report_card", MODULE_PATH)
REPORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REPORT)


def valid_stock_data():
    data = {field: "x" for field in REPORT.REQUIRED_FIELDS["stock"]}
    planned = [25, 12, 10, 13, 20, 10, 10]
    obtained = [20, 10, 8, 12, 15, 5, 5]
    data.update({
        "time_basis": "2026-09-03 星期四 ｜ 目标交易日 2026-09-04 星期五",
        "data_status": "ok",
        "coverage": "75%",
        "company_risk_status": "高",
        "archetype": "event_special",
        "model_selected": "event-special-v1",
        "data_mode": "event",
        "position_state": "unknown",
        "wyckoff_applicability": "not_applicable",
        "wyckoff_phase": "N/A",
        "hard_gate_status": "事件模式",
        "technical_layers_scored": False,
        "composite_score_status": "not_applicable",
        "logic_health": "稳定",
        "structure_timing": "暂不评级",
        "confidence_level": "数据不足",
        "coverage_breakdown": [
            [group, f"{plan}%", f"{got}%", "F01", "无"]
            for group, (plan, got) in zip(
                ("复权行情与成交", "市场与行业基准", "板块归属与横截面", "公告与催化",
                 "财务质量与估值", "治理与重大风险", "目标位与流动性"),
                zip(planned, obtained),
            )
        ],
        "audit_status": "未经审计",
        "company_details": [["财务", "已核验"]],
        "next_review_triggers": ["突破结构位", "发布定期报告"],
    })
    return data


class StockReportValidationTest(unittest.TestCase):
    def test_event_mode_blocks_composite_scoring(self):
        data = valid_stock_data()
        data["technical_layers_scored"] = True
        data["composite_score_status"] = "calculated"
        with self.assertRaisesRegex(ValueError, "reduced/event"):
            REPORT.validate_report_data("stock", data)

    def test_event_mode_accepts_not_applicable_score(self):
        REPORT.validate_report_data("stock", valid_stock_data())

    def test_data_mode_and_gate_label_must_match(self):
        data = valid_stock_data()
        data["hard_gate_status"] = "降级"
        with self.assertRaisesRegex(ValueError, "hard_gate_status"):
            REPORT.validate_report_data("stock", data)

    def test_approximate_coverage_is_rejected(self):
        data = valid_stock_data()
        data["coverage"] = "约75%"
        with self.assertRaisesRegex(ValueError, "coverage"):
            REPORT.validate_report_data("stock", data)

    def test_unaudited_status_must_be_explicit(self):
        data = valid_stock_data()
        data["audit_status"] = "未发现非标"
        with self.assertRaisesRegex(ValueError, "audit_status"):
            REPORT.validate_report_data("stock", data)

    def test_archetype_and_model_must_match(self):
        data = valid_stock_data()
        data["model_selected"] = "sentiment-v1"
        with self.assertRaisesRegex(ValueError, "model_selected"):
            REPORT.validate_report_data("stock", data)

    def test_high_company_risk_cannot_claim_strong_logic(self):
        data = valid_stock_data()
        data["logic_health"] = "强化"
        with self.assertRaisesRegex(ValueError, "逻辑健康度"):
            REPORT.validate_report_data("stock", data)

    def test_low_coverage_cannot_claim_high_confidence(self):
        data = valid_stock_data()
        data["coverage"] = "60%"
        data["confidence_level"] = "高"
        with self.assertRaisesRegex(ValueError, "confidence_level"):
            REPORT.validate_report_data("stock", data)

    def test_event_mode_cannot_claim_applicable_wyckoff(self):
        data = valid_stock_data()
        data["wyckoff_applicability"] = "applicable"
        with self.assertRaisesRegex(ValueError, "event 模式"):
            REPORT.validate_report_data("stock", data)


def valid_daily_data():
    """与现行 daily-review 八段结构一致的最小合规输入。"""
    return {
        "title": "A股每日复盘",
        "date": "2026-09-03",
        "time_basis": "2026-09-03 星期四 ｜ 目标交易日 2026-09-04 星期五",
        "summary": "指数收红但红盘率仅 33%，极端二八撕裂。",
        "regime": "S5",
        "structure_position": "分歧期",
        "confidence": "中",
        "coverage": "85%",
        "data_status": "ok",
        "risk_flags": ["极端二八撕裂"],
        "sentiment_raw_total": 53.55,
        "shrinking_cap_applied": False,
        "sentiment_total": 33.55,
        "sentiment_breakdown": [
            ["涨跌比得分 (25%)", "红盘率 33.19%", 8.3],
            ["昨涨停溢价 (20%)", "超额 +2.4%", 14.8],
            ["连板晋级率 (20%)", "晋级率 55%", 13.75],
            ["炸板率得分 (20%)", "炸板率 19.5%", 12.2],
            ["两市成交量能 (15%)", "量能偏离 -8%", 4.5],
        ],
        "divergence": {"type": "extreme_polarization", "penalty": 20.0, "cap_applied": True, "note": "扣 20 并封顶 60"},
        "extreme_loss": {"level": "medium", "short_term_veto": False, "note": "未达阈值"},
        "position_budget": {
            "max_position_cap": 30.0, "cash_buffer_min": 70.0,
            "single_leader_cap": 12.0, "single_core_cap": 18.0, "guidance": "轻仓防守试错",
        },
        "mainline": [["半导体", "+4.22%", "14 家", "+12.0 亿", "78", "分歧期"]],
        "next_day_watchlist": [{
            "symbol": "中际旭创 (300308)", "entry_trigger": "回踩 5 日线企稳",
            "defense_line": "跌破 10 日线", "invalidation_condition": "放巨量跌停",
        }],
        "preopen_matrix": [["TRG-01", "中军平开", "高开确认", "持股观望", "低开防守", "巨量跌停"]],
        "data_audit": [["指数与 ATR", "P3 MarketGraph", "2026-09-03 15:00", "100% 可用"]],
    }


class AllTypesValidationTest(unittest.TestCase):
    NON_STOCK_TYPES = ("prediction", "daily", "rotation")

    def test_minimal_complete_data_passes_for_non_stock_types(self):
        for report_type in self.NON_STOCK_TYPES:
            if report_type == "daily":
                REPORT.validate_report_data("daily", valid_daily_data())
                continue
            data = {field: "x" for field in REPORT.REQUIRED_FIELDS[report_type]}
            if report_type == "prediction":
                data.update({
                    "time_basis": "2026-09-04 星期五 ｜ 目标交易日 2026-09-04 星期五",
                    "sentiment_score": 50,
                    "opportunity_score": 50,
                    "coverage": "80%",
                    "data_status": "ok",
                    "confidence": "高",
                    "position": "中性观察",
                    "probabilities": {"up": 34, "side": 33, "down": 33},
                })
            if report_type == "rotation":
                dates = [f"9月{day}日" for day in range(1, 6)]
                data.update({
                    "date_range": "9月1日(T-4) ~ 9月5日(T日)",
                    "time_basis": "2026-09-05 星期六 ｜ 目标交易日 2026-09-04 星期五",
                    "coverage": "80%",
                    "data_status": "ok",
                    "confidence": "高",
                    "sei_score": 60,
                    "summary": [["a", "b"] for _ in range(5)],
                    "volume_5d": [["T", dates[i], "x", "x", "x"] for i in range(5)],
                    "sentiment_5d": [["T", dates[i], "x", "x", "x", "x", "x"] for i in range(5)],
                    "sei_breakdown": [["a", "20"], ["b", "20"], ["c", "20"]],
                    "watchlist": [["x"]],
                })
            REPORT.validate_report_data(report_type, data)

    def test_daily_rejects_invalid_mainline_rows(self):
        data = valid_daily_data()
        data["mainline"][0][4] = "很好"
        with self.assertRaisesRegex(ValueError, "封板质量"):
            REPORT.validate_report_data("daily", data)

        data = valid_daily_data()
        data["mainline"][0][5] = "主升期"
        with self.assertRaisesRegex(ValueError, "生命周期"):
            REPORT.validate_report_data("daily", data)

    def test_rotation_rejects_inconsistent_dates_or_sei(self):
        base = {field: "x" for field in REPORT.REQUIRED_FIELDS["rotation"]}
        dates = [f"9月{day}日" for day in range(1, 6)]
        base.update({
            "date_range": "9月1日(T-4) ~ 9月5日(T日)",
            "time_basis": "2026-09-05 星期六 ｜ 目标交易日 2026-09-04 星期五",
            "coverage": "80%",
            "data_status": "ok",
            "confidence": "高",
            "sei_score": 60,
            "summary": [["a", "b"] for _ in range(5)],
            "volume_5d": [["T", dates[i], "x", "x", "x"] for i in range(5)],
            "sentiment_5d": [["T", dates[i], "x", "x", "x", "x", "x"] for i in range(5)],
            "sei_breakdown": [["a", "20"], ["b", "20"], ["c", "20"]],
            "watchlist": [["x"]],
        })
        bad_dates = {**base, "sentiment_5d": [["T", dates[(i + 1) % 5], "x", "x", "x", "x", "x"] for i in range(5)]}
        with self.assertRaisesRegex(ValueError, "日期序列不一致"):
            REPORT.validate_report_data("rotation", bad_dates)
        bad_sei = {**base, "sei_score": 80}
        with self.assertRaisesRegex(ValueError, "sei_score"):
            REPORT.validate_report_data("rotation", bad_sei)

    def test_prediction_rejects_invalid_probability_distribution(self):
        data = {field: "x" for field in REPORT.REQUIRED_FIELDS["prediction"]}
        data.update({
            "time_basis": "2026-09-04 星期五 ｜ 目标交易日 2026-09-04 星期五",
            "sentiment_score": 50,
            "opportunity_score": 50,
            "coverage": "80%",
            "data_status": "ok",
            "confidence": "高",
            "position": "中性观察",
            "probabilities": {"up": 60, "side": 50, "down": 10},
        })
        with self.assertRaisesRegex(ValueError, "三态概率合计"):
            REPORT.validate_report_data("prediction", data)

    def test_prediction_low_coverage_cannot_claim_complete_data(self):
        data = {field: "x" for field in REPORT.REQUIRED_FIELDS["prediction"]}
        data.update({
            "time_basis": "2026-09-04 星期五 ｜ 目标交易日 2026-09-04 星期五",
            "sentiment_score": 50,
            "opportunity_score": 50,
            "coverage": "65%",
            "data_status": "ok",
            "confidence": "高",
            "position": "中性观察",
            "probabilities": {"up": 34, "side": 33, "down": 33},
        })
        with self.assertRaisesRegex(ValueError, "data_status"):
            REPORT.validate_report_data("prediction", data)

    def test_daily_rejects_unwired_sentiment_total(self):
        """只展示撕裂提示而总分仍用未扣分原始分，必须被拒绝。"""
        data = valid_daily_data()
        data["sentiment_total"] = 53.55
        with self.assertRaisesRegex(ValueError, "回灌"):
            REPORT.validate_report_data("daily", data)

    def test_daily_rejects_breakdown_sum_mismatch(self):
        data = valid_daily_data()
        data["sentiment_breakdown"][0][2] = 9.9
        with self.assertRaisesRegex(ValueError, "分项合计"):
            REPORT.validate_report_data("daily", data)

    def test_daily_veto_requires_zero_leader_cap(self):
        data = valid_daily_data()
        data["extreme_loss"]["short_term_veto"] = True
        with self.assertRaisesRegex(ValueError, "single_leader_cap"):
            REPORT.validate_report_data("daily", data)

    def test_daily_unified_cap_after_penalty(self):
        """缩量+撕裂双触发：90 - 20 = 70 -> 统一封顶 60；不得先封顶再扣成 40。"""
        data = valid_daily_data()
        delta = 90.0 - sum(float(row[2]) for row in data["sentiment_breakdown"])
        data["sentiment_breakdown"][0][2] = round(float(data["sentiment_breakdown"][0][2]) + delta, 2)
        data["sentiment_raw_total"] = 90.0
        data["shrinking_cap_applied"] = True
        data["divergence"]["penalty"] = 20.0
        data["divergence"]["cap_applied"] = True
        data["sentiment_total"] = 60.0
        REPORT.validate_report_data("daily", data)

        data["sentiment_total"] = 40.0
        with self.assertRaisesRegex(ValueError, "回灌"):
            REPORT.validate_report_data("daily", data)

    def test_daily_low_coverage_cannot_claim_complete_data(self):
        data = valid_daily_data()
        data["coverage"] = "65%"
        with self.assertRaisesRegex(ValueError, "data_status"):
            REPORT.validate_report_data("daily", data)

    def test_missing_required_field_rejected_for_every_type(self):
        for report_type, fields in REPORT.REQUIRED_FIELDS.items():
            with self.subTest(report_type=report_type):
                if report_type == "stock":
                    data = valid_stock_data()
                elif report_type == "daily":
                    data = valid_daily_data()
                else:
                    data = {field: "x" for field in fields}
                data.pop(sorted(fields)[0])
                with self.assertRaisesRegex(ValueError, "缺少必要字段"):
                    REPORT.validate_report_data(report_type, data)

    def test_empty_list_counts_as_missing(self):
        data = {field: "x" for field in REPORT.REQUIRED_FIELDS["prediction"]}
        data["evidence"] = []
        with self.assertRaisesRegex(ValueError, "evidence"):
            REPORT.validate_report_data("prediction", data)

    def test_none_value_counts_as_missing(self):
        data = valid_daily_data()
        data["sentiment_breakdown"] = None
        with self.assertRaisesRegex(ValueError, "缺少必要字段"):
            REPORT.validate_report_data("daily", data)


if __name__ == "__main__":
    unittest.main()
