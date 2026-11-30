"""Artifact 双写状态的可审计记录（追加式 JSONL）。

公共契约要求写入失败时标记 artifact_status / evaluation_status /
handoff_status。此前实现只打印一行 [WARN] 并返回 0，上层按退出码判定
「闭环完成」时无法区分「证据已落地」与「证据静默缺失」。
本模块把双写结果追加到状态文件，供 report 汇总与严格模式读取。
"""

import json
from datetime import datetime
from pathlib import Path

STATUS_FILENAME = "artifact_mirror_status.jsonl"
VALID_STATUSES = ("saved", "skipped", "failed")


def status_file(base_dir):
    return Path(base_dir).expanduser() / STATUS_FILENAME


def append_mirror_status(base_dir, entry):
    """追加一条状态；任何 IO 失败返回 False，绝不阻断主流程。"""
    path = status_file(base_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(entry)
        payload.setdefault(
            "recorded_at", datetime.now().astimezone().isoformat(timespec="seconds")
        )
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        return True
    except OSError:
        return False


def read_mirror_status(base_dir):
    path = status_file(base_dir)
    if not path.is_file():
        return []
    entries = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            if isinstance(payload, dict):
                entries.append(payload)
    except (OSError, ValueError, TypeError):
        return entries
    return entries


def summarize(entries, date_from=None):
    selected = [
        entry for entry in entries
        if date_from is None or str(entry.get("date", "")) >= date_from
    ]
    counts = {
        status: sum(entry.get("artifact_status") == status for entry in selected)
        for status in VALID_STATUSES
    }
    counts["total"] = len(selected)
    counts["last_failure"] = next(
        (
            {"date": entry.get("date"), "kind": entry.get("kind"), "detail": entry.get("detail")}
            for entry in reversed(selected)
            if entry.get("artifact_status") == "failed"
        ),
        None,
    )
    return counts
