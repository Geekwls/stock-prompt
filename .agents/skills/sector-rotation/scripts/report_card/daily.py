import os
from datetime import datetime

from PIL import Image, ImageDraw

from report_card.common import (
    draw_metric_cards, draw_pill, draw_score_bar, get_font, save_cropped_card,
)


def _truncate(draw, text, font, max_width):
    """按像素宽度截断并补省略号，避免长文本溢出卡片。"""
    text = str(text)
    if font.getbbox(text)[2] <= max_width:
        return text
    trimmed = text
    while trimmed and font.getbbox(trimmed + "…")[2] > max_width:
        trimmed = trimmed[:-1]
    return (trimmed + "…") if trimmed else "…"


def _wrap(draw, text, font, max_width, max_lines=3):
    """按像素宽度折行（中文按字符切分），最多 max_lines 行。"""
    text = str(text)
    lines, current = [], ""
    for char in text:
        if font.getbbox(current + char)[2] > max_width and current:
            lines.append(current)
            current = char
            if len(lines) >= max_lines:
                break
        else:
            current += char
    if current and len(lines) < max_lines:
        lines.append(current)
    if len(lines) == max_lines and font.getbbox(text)[2] > max_width * max_lines:
        lines[-1] = _truncate(draw, lines[-1], font, max_width)
    return lines


def render_daily_review_card(data=None, output_path="daily_review_card.png", theme="light"):
    """渲染与现行 daily-review SKILL.md 八段结构一致的收盘复盘长图。

    历史版本按已废弃的「产业链共振」模型渲染（resonance_cards / chain_lines /
    stocks_pool 等），与现行 Skill 报告模板完全脱节，Agent 无法产出合规 JSON。
    """
    is_light = (theme == "light")
    if is_light:
        BG_PAGE = "#ffffff"
        BG_SECTION = "#fafbfc"
        BORDER_LIGHT = "#eef2f6"
        BORDER_DIVIDER = "#e2e8f0"
        TEXT_MAIN = "#0f172a"
        TEXT_MUTED = "#64748b"
        TEXT_SUB = "#475569"
        PRIMARY = "#059669"
        COLOR_UP = "#dc2626"
        COLOR_DOWN = "#16a34a"
        COLOR_WARN = "#d97706"
    else:
        BG_PAGE = "#090d16"
        BG_SECTION = "#0f172a"
        BORDER_LIGHT = "#1e2933"
        BORDER_DIVIDER = "#1e2933"
        TEXT_MAIN = "#f8fafc"
        TEXT_MUTED = "#94a3b8"
        TEXT_SUB = "#cbd5e1"
        PRIMARY = "#34d399"
        COLOR_UP = "#f43f5e"
        COLOR_DOWN = "#4ade80"
        COLOR_WARN = "#fbbf24"

    W = 1200
    H = 5200
    img = Image.new("RGBA", (W, H), BG_PAGE)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, W, 4], fill=PRIMARY)

    font_title = get_font(30, bold=True)
    font_h2 = get_font(20, bold=True)
    font_h3 = get_font(17, bold=True)
    font_body = get_font(16)
    font_small = get_font(15)
    font_micro = get_font(13)

    data = data or {}
    date_str = data.get("date", datetime.now().strftime("%Y-%m-%d"))
    content_width = W - 120
    status_label = {"ok": "完整数据", "partial": "部分数据", "unavailable": "数据不足"}.get(
        data.get("data_status"), data.get("data_status", "N/A")
    )

    # 1. 标题与数据状态
    draw.text((60, 34), _truncate(draw, data.get("title", "A股每日复盘与次日实战作战池"), font_title, content_width - 320), fill=TEXT_MAIN, font=font_title)
    draw_pill(draw, f"复盘日: {date_str}", (W - 300, 38), bg_color="#f8fafc" if is_light else "#1e293b", text_color=TEXT_MUTED, font=font_micro)
    draw_pill(draw, f"数据状态: {status_label}", (W - 440, 38), bg_color="#ecfdf5" if is_light else "#064e3b", text_color=PRIMARY, font=font_micro)
    draw.line([(60, 84), (W - 60, 84)], fill=BORDER_DIVIDER, width=1)

    def section(title_text, y):
        draw.rounded_rectangle([60, y - 5, W - 60, y + 31], radius=6, fill=BG_SECTION)
        draw.rectangle([60, y - 5, 65, y + 31], fill=PRIMARY)
        draw.text((78, y), title_text, fill=TEXT_MAIN, font=font_h2)
        draw.line([(60, y + 36), (W - 60, y + 36)], fill=BORDER_DIVIDER, width=1)
        return y + 50

    def table(headers, rows, y, col_x, colorizer=None):
        for header, x in zip(headers, col_x):
            draw.text((x, y), header, fill=TEXT_MUTED, font=font_micro)
        y += 24
        draw.line([(60, y), (W - 60, y)], fill=BORDER_LIGHT, width=1)
        y += 10
        for index, row in enumerate(rows):
            for col_index, (value, x) in enumerate(zip(row, col_x)):
                width = (col_x[col_index + 1] - x - 12) if col_index + 1 < len(col_x) else (W - 60 - x - 12)
                color = colorizer(col_index, value, row) if colorizer else TEXT_MAIN
                draw.text((x, y), _truncate(draw, value, font_micro, width), fill=color, font=font_micro)
            y += 26
            draw.line([(60, y), (W - 60, y)], fill=BORDER_LIGHT, width=1)
            y += 8
        return y + 10

    # 2. 首屏摘要卡（公共 Agent 输出协议）
    curr_y = section("01  首屏摘要卡：结论 / 时间基准 / 状态 / 置信度 / 覆盖率 / 最大风险", 105)
    for line in _wrap(draw, f"结论：{data.get('summary', 'N/A')}", font_body, content_width, max_lines=3):
        draw.text((60, curr_y), line, fill=TEXT_MAIN, font=font_body)
        curr_y += 24
    curr_y += 4
    summary_pairs = [
        ("时间基准", data.get("time_basis", "N/A")),
        ("逻辑状态 / 当前位置", f"{data.get('regime', 'N/A')} ｜ {data.get('structure_position', 'N/A')}"),
        ("置信度 / 覆盖率", f"{data.get('confidence', 'N/A')} ｜ {data.get('coverage', 'N/A')}"),
        ("数据状态", status_label),
    ]
    for label, value in summary_pairs:
        draw.text((60, curr_y), f"{label}：", fill=TEXT_MUTED, font=font_small)
        draw.text((230, curr_y), _truncate(draw, value, font_small, content_width - 170), fill=TEXT_SUB, font=font_small)
        curr_y += 24
    curr_y += 4
    draw.text((60, curr_y), "最大风险：", fill=COLOR_UP, font=font_small)
    curr_y += 24
    for flag in data.get("risk_flags", []):
        draw.text((78, curr_y), f"• {_truncate(draw, flag, font_small, content_width - 40)}", fill=TEXT_SUB, font=font_small)
        curr_y += 22
    curr_y += 12

    # 3. 情绪总分、二八撕裂与极端大面
    curr_y = section("02  全市场情绪温度、二八割裂与极端大面防爆雷", curr_y)
    divergence = data.get("divergence", {}) or {}
    extreme = data.get("extreme_loss", {}) or {}
    top_metrics = [
        ("情绪总分(回灌后)", f"{data.get('sentiment_total', 'N/A')}/100", COLOR_UP),
        ("分项加权合计", f"{data.get('sentiment_raw_total', 'N/A')}/100", TEXT_MAIN),
        ("二八撕裂判定", divergence.get("type", "N/A"), COLOR_WARN),
        ("撕裂扣分/统一封顶", f"-{divergence.get('penalty', 0)} / {'封顶60' if divergence.get('cap_applied') else '不封顶'}", COLOR_WARN),
        ("大面等级", extreme.get("level", "N/A"), COLOR_UP if extreme.get("short_term_veto") else TEXT_MAIN),
    ]
    draw_metric_cards(draw, top_metrics, W, curr_y, BG_SECTION, BORDER_LIGHT, TEXT_MUTED, font_micro)
    curr_y += 105
    draw.text((60, curr_y), "[情绪五项分拆解（第 3 列 = 分项得分 × 权重，合计必须等于分项加权合计）]", fill=PRIMARY, font=font_h3)
    curr_y += 26
    for row in data.get("sentiment_breakdown", []):
        label, detail, score = (list(row) + ["", "", ""])[:3]
        draw.text((60, curr_y), f"• {label}", fill=TEXT_MAIN, font=font_small)
        draw.text((260, curr_y), _truncate(draw, detail, font_micro, content_width - 380), fill=TEXT_SUB, font=font_micro)
        draw.text((W - 150, curr_y), f"{score}", fill=PRIMARY, font=font_small)
        curr_y += 22
    curr_y += 6
    wire_line = (
        f"回灌链路：分项合计 {data.get('sentiment_raw_total', 'N/A')} -> "
        f"扣撕裂 {divergence.get('penalty', 0)} -> "
        f"统一封顶 {'是' if (data.get('shrinking_cap_applied') or divergence.get('cap_applied')) else '否'} "
        f"（缩量规则 {'是' if data.get('shrinking_cap_applied') else '否'} / "
        f"撕裂规则 {'是' if divergence.get('cap_applied') else '否'}）=> "
        f"最终 {data.get('sentiment_total', 'N/A')}"
    )
    draw.text((60, curr_y), _truncate(draw, wire_line, font_micro, content_width), fill=TEXT_MAIN, font=font_micro)
    curr_y += 22
    draw.text((60, curr_y), f"撕裂说明：{_truncate(draw, divergence.get('note', 'N/A'), font_micro, content_width - 110)}", fill=TEXT_SUB, font=font_micro)
    curr_y += 22
    draw.text((60, curr_y), f"大面说明：{_truncate(draw, extreme.get('note', 'N/A'), font_micro, content_width - 110)}", fill=TEXT_SUB, font=font_micro)
    curr_y += 34

    # 4. 次日实战全局仓位总控预算
    curr_y = section("03  次日实战全局仓位总控预算（现金安全垫与单票配额）", curr_y)
    budget = data.get("position_budget", {}) or {}
    budget_metrics = [
        ("最大总仓位", f"{budget.get('max_position_cap', 'N/A')}%", COLOR_WARN),
        ("现金安全垫", f"{budget.get('cash_buffer_min', 'N/A')}%", PRIMARY),
        ("单票先锋上限", f"{budget.get('single_leader_cap', 'N/A')}%", COLOR_UP),
        ("单票中军上限", f"{budget.get('single_core_cap', 'N/A')}%", COLOR_UP),
        ("战术定调", budget.get("guidance", "N/A"), TEXT_MAIN),
    ]
    draw_metric_cards(draw, budget_metrics, W, curr_y, BG_SECTION, BORDER_LIGHT, TEXT_MUTED, font_micro)
    curr_y += 115

    # 5. 领涨主线与中军龙头状态机
    curr_y = section("04  领涨主线与中军龙头状态机", curr_y)
    curr_y = table(
        ["板块", "涨幅", "涨停家数", "主力净流入", "封板质量 Q", "生命周期"],
        data.get("mainline", []),
        curr_y,
        [60, 300, 420, 560, 740, 900],
        colorizer=lambda col, value, row: (COLOR_UP if str(value).startswith("+") else COLOR_DOWN) if col == 1 else TEXT_MAIN,
    )

    # 6. 次日实战候选作战池
    curr_y = section("05  次日实战候选作战池（If-Then 触发与防守底线）", curr_y)
    watchlist_rows = [
        [
            item.get("symbol", "N/A"),
            item.get("role", item.get("sector", "N/A")),
            item.get("entry_trigger", "N/A"),
            item.get("action", "N/A"),
            item.get("defense_line", "N/A"),
            item.get("invalidation_condition", "N/A"),
        ]
        for item in data.get("next_day_watchlist", [])
    ]
    curr_y = table(
        ["标的", "角色/板块", "次日触发买点 (If)", "战术动作 (Then)", "防守底线", "失效条件"],
        watchlist_rows,
        curr_y,
        [60, 190, 330, 540, 730, 930],
    )

    # 7. 次日盘前推演衔接矩阵
    curr_y = section("06  次日盘前推演衔接矩阵（9:25 确认与证伪观测点）", curr_y)
    curr_y = table(
        ["触发器", "主条件", "超预期", "符合预期", "低于预期", "失效条件"],
        data.get("preopen_matrix", []),
        curr_y,
        [60, 190, 420, 610, 800, 990],
    )

    # 8. 数据来源与覆盖率审计
    curr_y = section("07  数据来源与覆盖率审计", curr_y)
    curr_y = table(
        ["数据组", "来源", "时点", "覆盖率 / 状态"],
        data.get("data_audit", []),
        curr_y,
        [60, 330, 700, 900],
    )

    curr_y += 16
    draw.line([(60, curr_y), (W - 60, curr_y)], fill=BORDER_DIVIDER, width=1)
    draw.text((60, curr_y + 12), "stock-prompt 每日复盘引擎 | GitHub: Geekwls/stock-prompt", fill=TEXT_MUTED, font=font_micro)
    draw.text((W - 360, curr_y + 12), "免责声明：仅供量化研究参考，不构成任何投资建议", fill=COLOR_UP, font=font_micro)

    final_height = save_cropped_card(img, output_path, curr_y + 58)
    print(f"Clean daily review report card generated: {os.path.abspath(output_path)} ({W}x{final_height})")
    return output_path
