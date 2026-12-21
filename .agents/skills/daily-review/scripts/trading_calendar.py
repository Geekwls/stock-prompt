#!/usr/bin/env python3
"""A 股交易日历确定性工具：日期、星期与交易日推算的唯一事实源。

模型禁止心算日期与星期；所有涉及日期的字段（as_of、trading_date、目标交易日、
相对时间词）必须以本工具输出为准。复用 handoff_store 的日历数据
（data/a_share_trading_calendar.json：covered_years + closed_dates 节假日表）。

环境变量 STOCK_PROMPT_FAKE_TODAY 可覆盖系统时钟（YYYY-MM-DD），仅供测试与推演
回放使用；必须先设置 STOCK_PROMPT_ALLOW_FAKE_TODAY=1 才会生效，生产环境默认忽略。
"""

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from handoff_store import find_calendar, load_calendar

WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

# 阶段允许窗口（分钟数，右开区间）；close_review 不设上限，rotation 不做时段校验。
PHASE_WINDOWS = {
    "preopen": (8 * 60 + 30, 9 * 60 + 25, "08:30-09:25"),
    "auction": (9 * 60 + 25, 9 * 60 + 30, "09:25-09:30"),
    "intraday": (9 * 60 + 30, 15 * 60, "09:30-15:00"),
    "close_review": (15 * 60, 24 * 60, "15:00 及以后"),
}

ALLOW_FAKE_TODAY_ENV = "STOCK_PROMPT_ALLOW_FAKE_TODAY"
FAKE_TODAY_ENV = "STOCK_PROMPT_FAKE_TODAY"
MAX_SEARCH_DAYS = 400


def parse_day(value):
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip()[:10])


def fake_today():
    """系统时钟唯一入口；仅显式允许时 STOCK_PROMPT_FAKE_TODAY 才可覆盖。"""
    if os.environ.get(ALLOW_FAKE_TODAY_ENV) == "1":
        raw = os.environ.get(FAKE_TODAY_ENV)
        if raw:
            return parse_day(raw)
    return date.today()


def _calendar_meta(closed_days=None, covered_years=None):
    """读取日历元数据；显式传入的 closed_days/covered_years 优先。"""
    _, calendar_closed, calendar_years = load_calendar(find_calendar())
    return (
        calendar_closed if closed_days is None else closed_days,
        calendar_years if covered_years is None else covered_years,
    )


def _years_text(years):
    return "、".join(str(year) for year in sorted(years)) if years else "无"


def _uncovered_message(day, years):
    return (
        f"交易日历未覆盖 {day.year} 年（当前覆盖 {_years_text(years)}），"
        f"{day.isoformat()} 不得按交易日使用；如确需按工作日近似推算，请显式 allow_uncovered=True"
    )


def _calendar_precision(day, years):
    """日历完整覆盖年份为 holiday_calendar，越界近似为 weekday_fallback。"""
    return "holiday_calendar" if day.year in years else "weekday_fallback"


def _calendar_meta_output(day):
    _, years = _calendar_meta()
    return {
        "calendar_covered_years": sorted(years),
        "calendar_precision": _calendar_precision(day, years),
    }


def weekday_cn(day):
    return WEEKDAY_CN[day.weekday()]


def is_trading_day(day, closed_days=None, allow_uncovered=False):
    closed, years = _calendar_meta(closed_days)
    if not allow_uncovered and day.year not in years:
        return False
    return day.weekday() < 5 and day not in closed


def _search_trading_day(day, step, closed_days=None, allow_uncovered=False):
    closed, years = _calendar_meta(closed_days)
    if not allow_uncovered and day.year not in years:
        raise ValueError(_uncovered_message(day, years))
    cursor = day + timedelta(days=step)
    for _ in range(MAX_SEARCH_DAYS):
        if not allow_uncovered and cursor.year not in years:
            raise ValueError(_uncovered_message(cursor, years))
        if cursor.weekday() < 5 and cursor not in closed:
            return cursor
        cursor += timedelta(days=step)
    raise ValueError(f"连续 {MAX_SEARCH_DAYS} 天未推算出交易日，请检查日历覆盖范围或显式 allow_uncovered=True")


def next_trading_day(day, closed_days=None, allow_uncovered=False):
    return _search_trading_day(day, 1, closed_days, allow_uncovered)


def prev_trading_day(day, closed_days=None, allow_uncovered=False):
    return _search_trading_day(day, -1, closed_days, allow_uncovered)


def resolve_target_trading_day(as_of_day, closed_days=None, allow_uncovered=False):
    """as_of 当日为交易日则取当日；周末/节假日提前推演时顺延至下一交易日。"""
    _, years = _calendar_meta(closed_days)
    if not allow_uncovered and as_of_day.year not in years:
        raise ValueError(_uncovered_message(as_of_day, years))
    if is_trading_day(as_of_day, closed_days, allow_uncovered):
        return as_of_day
    return next_trading_day(as_of_day, closed_days, allow_uncovered)


def _clock_minutes(current_time):
    """把 time/datetime/str(HH:MM[:SS] 或 ISO) 解析为当天分钟数；无法解析返回 None。"""
    if current_time is None:
        now = datetime.now()
        return now.hour * 60 + now.minute
    if hasattr(current_time, "hour") and hasattr(current_time, "minute"):
        return current_time.hour * 60 + current_time.minute
    text = str(current_time).strip()
    if "T" in text:
        text = text.split("T", 1)[1]
    parts = text.split(":")
    try:
        hour, minute = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def validate_record_date(
    date_str, phase, closed_days=None, today=None, current_time=None,
    allow_backfill=False, allow_uncovered=False,
):
    """台账/落盘交易日与阶段窗口一致性门禁。返回 (ok, message)。

    规则：
    - 目标日期必须落在日历 covered_years 内（显式 allow_uncovered 除外）；
    - 目标日期必须是交易日；
    - preopen/auction 的"未来日期"必须等于系统时钟推算的下一交易日；
    - 当日写入还须落在阶段允许窗口内（preopen 08:30-09:25 / auction 09:25-09:30 /
      intraday 09:30-15:00 / close_review 15:00 后；rotation 不限时段）。
      窗口外写入属于补录，必须显式 allow_backfill=True；
    - 过去交易日的任何阶段记录同样是补录，无论当前钟点是否落在该阶段窗口内，
      都必须显式 allow_backfill=True，避免事后给历史交易日补写预测/结果。
    """
    try:
        day = parse_day(date_str)
    except (ValueError, TypeError):
        return False, f"日期无法解析: {date_str}（需 YYYY-MM-DD），请以 trading_calendar.py 输出为准"
    closed, years = _calendar_meta(closed_days)
    now = today or fake_today()
    phase_name = str(phase or "").strip().lower()

    if not allow_uncovered and day.year not in years:
        return False, _uncovered_message(day, years)

    if not is_trading_day(day, closed, allow_uncovered):
        next_text = "N/A"
        try:
            next_text = str(next_trading_day(now, closed, allow_uncovered))
        except ValueError:
            pass
        return False, (
            f"{day} 不是 A 股交易日（{weekday_cn(day)} 或休市日）。"
            f"目标交易日必须由交易日历推算（今日 {now} {weekday_cn(now)}，"
            f"下一交易日 {next_text}）"
        )

    if phase_name in ("preopen", "auction") and day > now:
        try:
            expected = next_trading_day(now, closed, allow_uncovered)
        except ValueError as exc:
            return False, str(exc)
        if day != expected:
            return False, (
                f"预测目标交易日 {day} 与日历推算不符：今日 {now} {weekday_cn(now)} "
                f"的下一交易日应为 {expected}。禁止心算日历，请以 scripts/trading_calendar.py 输出为准"
            )

    if phase_name in PHASE_WINDOWS:
        if day < now:
            # 历史交易日的记录本来就不可能在当时实时写出：不加标记放行会让
            # 事后补写的盘前预测进入 Brier/命中率，构成系统性事后偏差。
            if not allow_backfill:
                return False, (
                    f"{day} 是早于今日 {now} 的历史交易日，{phase_name} 记录属于事后补录；"
                    f"历史数据已定格，请显式 allow_backfill=True（CLI: --backfill）"
                )
        elif day == now:
            start, end, label = PHASE_WINDOWS[phase_name]
            minutes = _clock_minutes(current_time)
            if minutes is not None and not (start <= minutes < end):
                if not allow_backfill:
                    return False, (
                        f"当前时刻 {minutes // 60:02d}:{minutes % 60:02d} 不在 {phase_name} "
                        f"阶段允许窗口 {label} 内；窗口外写入视为补录，请显式 allow_backfill=True"
                    )
    return True, ""


def _emit(value):
    print(json.dumps(value, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="A 股交易日历确定性工具（日期/星期/交易日唯一事实源）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("today", help="系统时钟 today（需 ALLOW_FAKE_TODAY=1 才允许 FAKE_TODAY 覆盖）")
    p_next = sub.add_parser("next", help="指定日期的下一交易日")
    p_next.add_argument("--date", required=True)
    p_next.add_argument("--allow-uncovered", action="store_true")
    p_prev = sub.add_parser("prev", help="指定日期的上一交易日")
    p_prev.add_argument("--date", required=True)
    p_prev.add_argument("--allow-uncovered", action="store_true")
    p_is = sub.add_parser("is-trading", help="判断是否交易日")
    p_is.add_argument("--date", required=True)
    p_is.add_argument("--allow-uncovered", action="store_true")
    p_resolve = sub.add_parser("resolve-target", help="周末/节假日提前推演的目标交易日顺延")
    p_resolve.add_argument("--date", required=True, help="as_of 日期")
    p_resolve.add_argument("--allow-uncovered", action="store_true")
    p_check = sub.add_parser("validate-record", help="台账/落盘交易日与阶段窗口门禁预检")
    p_check.add_argument("--date", required=True)
    p_check.add_argument("--phase", default="preopen")
    p_check.add_argument("--current-time", help="当前时刻 HH:MM[:SS]，缺省取系统时钟")
    p_check.add_argument("--allow-backfill", action="store_true")
    p_check.add_argument("--allow-uncovered", action="store_true")

    args = parser.parse_args()
    if args.command == "today":
        now = fake_today()
        next_text, prev_text = "N/A", "N/A"
        try:
            next_text = next_trading_day(now).isoformat()
        except ValueError:
            pass
        try:
            prev_text = prev_trading_day(now).isoformat()
        except ValueError:
            pass
        value = {
            "date": now.isoformat(),
            "weekday": weekday_cn(now),
            "is_trading_day": is_trading_day(now),
            "next_trading_day": next_text,
            "prev_trading_day": prev_text,
            **_calendar_meta_output(now),
        }
    elif args.command in ("next", "prev"):
        day = parse_day(args.date)
        try:
            target = (next_trading_day if args.command == "next" else prev_trading_day)(
                day, allow_uncovered=args.allow_uncovered
            )
            value = {"date": day.isoformat(), "target_trading_date": target.isoformat(),
                     **_calendar_meta_output(day)}
        except ValueError as exc:
            value = {"date": day.isoformat(), "target_trading_date": "N/A", "error": str(exc),
                     **_calendar_meta_output(day)}
    elif args.command == "is-trading":
        day = parse_day(args.date)
        value = {
            "date": day.isoformat(),
            "is_trading_day": is_trading_day(day, allow_uncovered=args.allow_uncovered),
            **_calendar_meta_output(day),
        }
    elif args.command == "resolve-target":
        day = parse_day(args.date)
        try:
            target = resolve_target_trading_day(day, allow_uncovered=args.allow_uncovered)
            value = {
                "as_of_date": day.isoformat(),
                "as_of_weekday": weekday_cn(day),
                "target_trading_date": target.isoformat(),
                "derived": target != day,
                **_calendar_meta_output(day),
            }
        except ValueError as exc:
            value = {
                "as_of_date": day.isoformat(),
                "as_of_weekday": weekday_cn(day),
                "target_trading_date": "N/A",
                "derived": False,
                "error": str(exc),
                **_calendar_meta_output(day),
            }
    else:
        ok, message = validate_record_date(
            args.date, args.phase, current_time=args.current_time,
            allow_backfill=args.allow_backfill, allow_uncovered=args.allow_uncovered,
        )
        try:
            meta = _calendar_meta_output(parse_day(args.date))
        except (ValueError, TypeError):
            meta = _calendar_meta_output(fake_today())
        value = {"ok": ok, "message": message, "phase": args.phase, **meta}

    _emit(value)


if __name__ == "__main__":
    main()
