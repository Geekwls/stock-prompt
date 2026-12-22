"""轻量内存 TTL 缓存，具备容量上限控制、主动过期淘汰与线程安全防护。"""

import re
import threading
import time
from datetime import date, datetime
from typing import Any, Dict, Optional

CACHE_TTL_SECONDS = 180
HISTORICAL_CACHE_TTL_SECONDS = 86400
MAX_CACHE_ENTRIES = 1000
CLEANUP_INTERVAL_WRITES = 50

CACHE_STORE: Dict[str, Dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()
_WRITE_COUNTER = 0
_DATE_SEGMENT_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _key_date(as_of: Any = None) -> str:
    """把 as_of 归一为 YYYY-MM-DD；缺省或无法解析时取当天。"""
    if as_of is None:
        return date.today().isoformat()
    if isinstance(as_of, datetime):
        return as_of.date().isoformat()
    if isinstance(as_of, date):
        return as_of.isoformat()
    digits = "".join(ch for ch in str(as_of).strip() if ch.isdigit())
    if len(digits) >= 8 and 1990 <= int(digits[:4]) <= 2100:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return date.today().isoformat()


def make_cache_key(prefix: str, as_of: Any = None, **parts: Any) -> str:
    """构造带日期段的确定性缓存 key：日期段 + 按名称排序的 parts。

    日期缺省取当天；显式传入 as_of 时优先使用真实数据日期。parts 排序后拼接，
    保证同一组参数无论传参顺序如何都得到相同 key。
    """
    key = f"{prefix}|{_key_date(as_of)}"
    if parts:
        key += "|" + "|".join(f"{name}={parts[name]}" for name in sorted(parts))
    return key


def cleanup_expired_cache(now: Optional[float] = None) -> int:
    """主动清理所有已过期的缓存条目，返回清理条目数。"""
    if now is None:
        now = time.time()
    with _CACHE_LOCK:
        expired_keys = [
            k for k, v in CACHE_STORE.items()
            if (now - v.get("time", 0.0)) >= v.get("ttl", CACHE_TTL_SECONDS)
        ]
        for k in expired_keys:
            CACHE_STORE.pop(k, None)
        return len(expired_keys)


def _evict_lru_entries_locked(target_size: int):
    """当缓存超出上限时淘汰最久未访问的条目（必须在持有 _CACHE_LOCK 时调用）。"""
    if len(CACHE_STORE) <= target_size:
        return
    # 按照 last_accessed 排序，若未记录则回退到 time
    sorted_items = sorted(
        CACHE_STORE.items(),
        key=lambda item: item[1].get("last_accessed", item[1].get("time", 0.0))
    )
    excess = len(CACHE_STORE) - target_size
    for k, _ in sorted_items[:excess]:
        CACHE_STORE.pop(k, None)


def get_cached(key: str) -> Optional[Any]:
    """读取缓存；若过期或不存在返回 None。"""
    now = time.time()
    with _CACHE_LOCK:
        record = CACHE_STORE.get(key)
        if not record:
            return None
        if now - record.get("time", 0.0) < record.get("ttl", CACHE_TTL_SECONDS):
            record["last_accessed"] = now
            return record.get("data")
        CACHE_STORE.pop(key, None)
        return None


def set_cached(key: str, data: Any, ttl: int = CACHE_TTL_SECONDS):
    """写入缓存；周期性主动清理过期条目，并执行最大容量 LRU 驱逐。

    集中防护：key 不含 YYYY-MM-DD 日期段时禁止长 TTL，降级为 CACHE_TTL_SECONDS，
    避免跨日命中上一交易日的旧 payload。
    """
    global _WRITE_COUNTER
    if ttl > CACHE_TTL_SECONDS and not _DATE_SEGMENT_RE.search(str(key)):
        ttl = CACHE_TTL_SECONDS
    now = time.time()
    with _CACHE_LOCK:
        _WRITE_COUNTER += 1
        # 达到写入周期或容量即将超标时，执行主动清扫
        if _WRITE_COUNTER >= CLEANUP_INTERVAL_WRITES or len(CACHE_STORE) >= MAX_CACHE_ENTRIES:
            _WRITE_COUNTER = 0
            expired_keys = [
                k for k, v in CACHE_STORE.items()
                if (now - v.get("time", 0.0)) >= v.get("ttl", CACHE_TTL_SECONDS)
            ]
            for k in expired_keys:
                CACHE_STORE.pop(k, None)

            # 清扫后若容量依然触碰或超过上限，则淘汰最老条目以腾出安全余量
            if len(CACHE_STORE) >= MAX_CACHE_ENTRIES:
                _evict_lru_entries_locked(MAX_CACHE_ENTRIES - 1)

        CACHE_STORE[key] = {
            "data": data,
            "time": now,
            "ttl": ttl,
            "last_accessed": now,
        }


def ttl_for_history(latest_date_str: Optional[str], live: bool = False) -> int:
    """根据数据日期与序列性质确定 TTL。

    - 固定历史日期且 `live=False`：数据已定格，采用长缓存；
    - 当前动态最新序列（`live=True`，如盘前抓到的最新日K/成交额）：即使 last date
      还是昨日，也可能在开盘、盘中、收盘后滚动更新，必须用短 TTL 让今天晚些时候
      的同一调用重新取数，不能缓存 24 小时。`latest_date_str` 缺省同样短缓存。
    """
    if not live and latest_date_str:
        try:
            date_prefix = str(latest_date_str)[:10]
        except (TypeError, ValueError):
            return CACHE_TTL_SECONDS
        if date_prefix < datetime.now().strftime("%Y-%m-%d"):
            return HISTORICAL_CACHE_TTL_SECONDS
    return CACHE_TTL_SECONDS
