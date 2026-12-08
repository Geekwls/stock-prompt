#!/usr/bin/env python3
"""检查 Schema 资产、运行时必填字段与正式示例的一致性（递归深度比对）。"""

import ast
import importlib.util
import inspect
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT))
from eval_tracker import (
    ERROR_REASONS,
    LEDGER_SCHEMA_VERSION,
    MAINLINE_STATE_ALIASES,
    MAINLINE_STATES,
    opportunity_bucket,
)
from handoff_store import REQUIRED_FIELDS as HANDOFF_REQUIRED_FIELDS
from project_registry import load_registry, resolve_path
from report_card import validation as report_validation
from report_card.validation import validate_report_data
from tools.artifacts.store import _resolve_ref, validate_artifact
from tools.orchestration.event_router import DETERMINISTIC_EVENTS, VALID_EVENTS


DRAFT = "https://json-schema.org/draft/2020-12/schema"
TYPE_TO_SCHEMA = {
    "prediction": "report_card_prediction",
    "daily": "report_card_daily",
    "rotation": "report_card_rotation",
    "stock": "report_card_stock",
}

# 跨 schema 统一枚举：运行时来源 tools/artifacts/adapters.py 与 MCP response_envelope。
DATA_STATUS_VALUES = ("ok", "partial", "unavailable")
COVERAGE_BAND_VALUES = ("high", "medium", "low", "insufficient", "unknown", None)

# 递归遍历的 JSON Schema 关键字；$ref 在 _walk_node 中单独解析。
WALK_KEYWORDS = (
    "properties", "items", "prefixItems", "$defs", "definitions",
    "additionalProperties", "propertyNames", "contains",
    "oneOf", "anyOf", "allOf", "not", "if", "then", "else",
)
MAX_WALK_DEPTH = 12


def _load_document(relative, documents):
    """documents 允许测试以内存字典注入 schema，不写磁盘。"""
    if documents is not None and relative in documents:
        return documents[relative]
    return json.loads(resolve_path(relative).read_text(encoding="utf-8"))


def _format_values(values):
    if isinstance(values, (list, tuple, set)):
        return sorted(values, key=lambda item: (item is None, str(item)))
    return values


def _resolve_pointer(document, pointer):
    """解析本地 JSON Pointer，兼容对象键与数组下标。"""
    if pointer in ("", "/"):
        return document
    if not pointer.startswith("/"):
        return None
    node = document
    for raw_token in pointer.strip("/").split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            try:
                node = node[int(token)]
            except (ValueError, IndexError):
                return None
        elif isinstance(node, dict) and token in node:
            node = node[token]
        else:
            return None
    return node


def _strip_pattern_anchors(pattern):
    """JSON Schema pattern 常显式加 ^/$，运行时 re.fullmatch 已隐式锚定。"""
    if pattern.startswith("^"):
        pattern = pattern[1:]
    if pattern.endswith("$") and not pattern.endswith("\\$"):
        pattern = pattern[:-1]
    return pattern


def _walk_node(node, root, path, errors, seen_refs=(), depth=0):
    """递归遍历 schema 节点，校验本地 $ref 目标存在并防止引用环。"""
    if not isinstance(node, dict):
        return
    if depth > MAX_WALK_DEPTH:
        errors.append(f"{path}: schema 递归深度超过 {MAX_WALK_DEPTH}")
        return
    min_items, max_items = node.get("minItems"), node.get("maxItems")
    if isinstance(min_items, int) and isinstance(max_items, int) and min_items > max_items:
        errors.append(f"{path}: minItems 大于 maxItems")
    if "$ref" in node:
        ref = node["$ref"]
        target = _resolve_ref(ref, root)
        if target is None:
            errors.append(f"{path}: 无法解析本地 $ref {ref}")
        elif ref not in seen_refs:
            _walk_node(target, root, f"{path} -> {ref}", errors, seen_refs + (ref,), depth + 1)
    for keyword in WALK_KEYWORDS:
        child = node.get(keyword)
        if isinstance(child, dict):
            if keyword in ("properties", "$defs", "definitions"):
                for name, sub_node in child.items():
                    _walk_node(sub_node, root, f"{path}/{keyword}/{name}", errors, seen_refs, depth + 1)
            else:
                _walk_node(child, root, f"{path}/{keyword}", errors, seen_refs, depth + 1)
        elif isinstance(child, list):
            for index, sub_node in enumerate(child):
                _walk_node(sub_node, root, f"{path}/{keyword}[{index}]", errors, seen_refs, depth + 1)


def _validation_literals():
    """提取 validation.py 中未导出为常量的运行时约束（coverage 正则与 minItems）。"""
    try:
        source = inspect.getsource(report_validation.validate_report_data)
        tree = ast.parse(source)
    except (OSError, TypeError, SyntaxError):
        return {}
    facts = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "fullmatch":
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and "%" in arg.value:
                    facts["coverage_pattern"] = arg.value
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Call):
            call = node.left
            comparator = node.comparators[0] if node.comparators else None
            if (
                isinstance(call.func, ast.Name) and call.func.id == "len"
                and call.args and isinstance(call.args[0], ast.Name)
                and isinstance(comparator, ast.Constant) and isinstance(comparator.value, int)
            ):
                facts.setdefault("min_items", {})[call.args[0].id] = comparator.value
    return facts


def build_expectations(registry):
    """构造 (schema 相对路径, JSON Pointer, 运行时来源, 期望约束) 列表。"""
    literals = _validation_literals()
    min_items = literals.get("min_items", {})
    expectations = []

    def add(relative, pointer, source, **expected):
        expectations.append({
            "schema": relative, "path": pointer, "source": source, "expect": expected,
        })

    for report_type, schema_name in TYPE_TO_SCHEMA.items():
        add(
            registry["schemas"][schema_name], "",
            f"report_card.validation.REQUIRED_FIELDS[{report_type}]",
            required=sorted(report_validation.REQUIRED_FIELDS[report_type]),
        )
    add(
        registry["schemas"]["handoff"], "", "handoff_store.REQUIRED_FIELDS",
        required=sorted(HANDOFF_REQUIRED_FIELDS),
    )

    stock_path = registry["schemas"]["report_card_stock"]
    stock_enums = {
        "company_risk_status": ("低", "中", "高", "极高", "N/A"),
        "hard_gate_status": ("通过", "降级", "事件模式", "失败"),
        "archetype": ("sentiment_leader", "institutional_trend", "dividend_value", "event_special", "N/A"),
        "data_mode": ("full", "reduced", "event"),
        "position_state": ("watching", "holding_profit", "holding_loss", "unknown"),
        "wyckoff_applicability": ("applicable", "partial", "not_applicable"),
        "composite_score_status": ("calculated", "not_applicable"),
        "audit_status": ("标准无保留", "保留", "否定", "无法表示", "未经审计", "N/A"),
    }
    for field, values in stock_enums.items():
        add(stock_path, f"/properties/{field}", f"report_card.validation.{field}", enum=list(values))
    add(stock_path, "/properties/technical_layers_scored", "report_card.validation isinstance(bool)", type="boolean")
    add(stock_path, "/properties/coverage_breakdown", "report_card.validation len(breakdown)", minItems=min_items.get("breakdown", 7))
    add(stock_path, "/properties/pledge_details", "report_card.validation len(pledge_details)", minItems=min_items.get("pledge_details", 2))
    add(stock_path, "/properties/next_review_triggers", "report_card.validation len(next_review_triggers)", minItems=min_items.get("next_review_triggers", 2))
    coverage_pattern = literals.get("coverage_pattern")
    if coverage_pattern:
        add(stock_path, "/properties/coverage", "report_card.validation re.fullmatch", pattern=coverage_pattern)
        for index in (1, 2):
            add(
                stock_path, f"/properties/coverage_breakdown/items/prefixItems/{index}",
                "report_card.validation coverage percentage", pattern=coverage_pattern,
            )
        add(
            registry["schemas"]["report_card_daily"], "/properties/coverage",
            "report_card.validation DAILY_COVERAGE_RE", pattern=coverage_pattern,
        )
    add(
        registry["schemas"]["report_card_daily"], "/properties/next_day_watchlist/items",
        "report_card.validation.NEXT_DAY_WATCHLIST_ITEM_FIELDS",
        required=sorted(report_validation.NEXT_DAY_WATCHLIST_ITEM_FIELDS),
    )

    add(
        registry["schemas"]["prediction_ledger"], "/properties/error_reasons/items",
        "eval_tracker.ERROR_REASONS", enum=sorted(ERROR_REASONS),
    )
    add(
        registry["schemas"]["prediction_ledger"], "/properties/opportunity_bucket",
        "eval_tracker.opportunity_bucket",
        enum=sorted({opportunity_bucket(75), opportunity_bucket(45), opportunity_bucket(0)}),
    )
    for relative in (registry["schemas"]["handoff"], registry["artifacts"]["base"]):
        add(relative, "/properties/schema_version", "eval_tracker.LEDGER_SCHEMA_VERSION", const=LEDGER_SCHEMA_VERSION)

    add(registry["schemas"]["ui_event"], "/properties/event", "event_router.VALID_EVENTS", enum=sorted(VALID_EVENTS))

    # 运行时校验只检查已声明字段，不拒绝未知键；schema 必须保持开放对象。
    for schema_name in (TYPE_TO_SCHEMA["prediction"], TYPE_TO_SCHEMA["daily"],
                        TYPE_TO_SCHEMA["rotation"], TYPE_TO_SCHEMA["stock"]):
        add(registry["schemas"][schema_name], "", "report_card.validation 未知字段兼容", additionalProperties=True)
    for relative in (registry["schemas"]["handoff"], registry["schemas"]["prediction_ledger"],
                     registry["schemas"]["mcp_envelope"], registry["artifacts"]["base"]):
        add(relative, "", "运行时对象兼容未知字段", additionalProperties=True)

    # eval_tracker 的 --opportunity / metrics 校验要求 0 <= score <= 100。
    add(
        registry["schemas"][TYPE_TO_SCHEMA["prediction"]], "/properties/opportunity_score",
        "eval_tracker opportunity 0..100", minimum=0, maximum=100,
    )
    # 收盘复盘卡不再有 opportunity_score（收盘机会分走台账），改为约束情绪总分。
    add(
        registry["schemas"]["report_card_daily"], "/properties/sentiment_total",
        "report_card.validation sentiment_total 0..100", minimum=0, maximum=100,
    )
    return expectations


def _check_expectation(expectation, documents):
    label = f"{expectation['schema']}{expectation['path']}"
    source = expectation["source"]
    document = documents.get(expectation["schema"])
    if document is None:
        return []
    node = _resolve_pointer(document, expectation["path"])
    if node is None:
        return [f"{label}: 缺少运行时契约要求的节点（来源 {source}）"]
    seen_refs = set()
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if ref in seen_refs:
            return [f"{label}: $ref 循环 {ref}"]
        seen_refs.add(ref)
        target = _resolve_ref(ref, document)
        if target is None:
            return [f"{label}: 无法解析 $ref {ref}（来源 {source}）"]
        node = target
    if not isinstance(node, dict):
        return [f"{label}: 节点不是对象（来源 {source}）"]
    errors = []
    for key, expected in expectation["expect"].items():
        actual = node.get(key)
        if key in ("enum", "required"):
            ok = isinstance(actual, list) and set(actual) == set(expected)
        elif key == "type":
            actual_types = actual if isinstance(actual, list) else [actual]
            ok = expected in actual_types
        elif key == "pattern":
            ok = isinstance(actual, str) and _strip_pattern_anchors(actual) == expected
        else:
            ok = actual == expected
        if not ok:
            errors.append(
                f"{label}: {key} 漂移（来源 {source}） "
                f"expected={_format_values(expected)!r} actual={_format_values(actual)!r}"
            )
    return errors


def _check_shared_enums(loaded):
    errors = []
    for keyword, canonical in (("data_status", DATA_STATUS_VALUES), ("coverage_band", COVERAGE_BAND_VALUES)):
        for label, _relative, document in loaded:
            properties = document.get("properties") if isinstance(document, dict) else None
            node = properties.get(keyword) if isinstance(properties, dict) else None
            if not isinstance(node, dict) or "enum" not in node:
                continue
            if set(node["enum"]) != set(canonical):
                errors.append(
                    f"{label}: properties.{keyword} 跨 schema 枚举漂移 "
                    f"expected={_format_values(canonical)!r} actual={_format_values(node['enum'])!r}"
                )
    return errors


def _check_mainline_facts(loaded):
    """校验 eval_tracker 主线状态事实源自身一致性，以及 schema 枚举的覆盖度。"""
    errors = []
    canonical = set(MAINLINE_STATES)
    runtime_values = canonical | set(MAINLINE_STATE_ALIASES)
    for alias, target in MAINLINE_STATE_ALIASES.items():
        if target not in canonical or (alias in canonical and alias != target):
            errors.append(
                f"eval_tracker: 主线状态别名 {alias!r} -> {target!r} 未归一化到 MAINLINE_STATES"
            )
    for label, _relative, document in loaded:
        properties = document.get("properties") if isinstance(document, dict) else None
        node = properties.get("mainline_state") if isinstance(properties, dict) else None
        if not isinstance(node, dict) or "enum" not in node:
            continue
        missing = sorted(runtime_values - set(node["enum"]))
        if missing:
            errors.append(
                f"{label}: properties.mainline_state 枚举未覆盖 eval_tracker 运行时值: {missing}"
            )
    return errors


def _mcp_envelope_keys(registry):
    """MCP server 模块可安全导入时返回 response_envelope 的输出键集合。"""
    try:
        spec = importlib.util.spec_from_file_location(
            "stock_prompt_mcp_server", resolve_path(registry["mcp"]["entrypoint"])
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return set(module.response_envelope({}))
    except Exception:
        return None


def _check_mcp_envelope(documents, registry):
    output_keys = _mcp_envelope_keys(registry)
    if output_keys is None:
        return []
    relative = registry["schemas"]["mcp_envelope"]
    document = documents.get(relative)
    if document is None:
        return []
    required = set(document.get("required", []))
    properties = set((document.get("properties") or {}).keys())
    errors = []
    unexpected = sorted(required - output_keys)
    if unexpected:
        errors.append(f"mcp_envelope: required 字段不在 response_envelope 输出中: {unexpected}")
    undeclared = sorted(output_keys - properties)
    if undeclared:
        errors.append(f"mcp_envelope: response_envelope 输出键未在 schema properties 中声明: {undeclared}")
    return errors


def _artifact_type_const(schema):
    node = (schema.get("properties") or {}).get("artifact_type")
    seen_refs = set()
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if ref in seen_refs:
            return None
        seen_refs.add(ref)
        node = _resolve_ref(ref, schema)
    return node.get("const") if isinstance(node, dict) else None


def collect_errors(documents=None):
    """返回所有 Schema / 运行时 / 示例漂移；documents 仅供测试内存注入。"""
    registry = load_registry()
    errors = []
    loaded = []
    documents = documents or {}
    by_relative = {}

    for section, prefix in (("schemas", ""), ("artifacts", "artifact/")):
        for name, relative in registry.get(section, {}).items():
            try:
                document = _load_document(relative, documents)
            except (OSError, ValueError) as exc:
                errors.append(f"{prefix}{name}: Schema 无法读取: {exc}")
                continue
            label = f"{prefix}{name}"
            if document.get("$schema") != DRAFT:
                errors.append(f"{label}: 不是 Draft 2020-12 Schema")
            _walk_node(document, document, label, errors)
            loaded.append((label, relative, document))
            by_relative[relative] = document

    if DETERMINISTIC_EVENTS - VALID_EVENTS:
        errors.append(
            "event_router: DETERMINISTIC_EVENTS 不在 VALID_EVENTS 内: "
            f"{sorted(DETERMINISTIC_EVENTS - VALID_EVENTS)}"
        )
    for expectation in build_expectations(registry):
        errors.extend(_check_expectation(expectation, by_relative))
    errors.extend(_check_shared_enums(loaded))
    errors.extend(_check_mainline_facts(loaded))
    errors.extend(_check_mcp_envelope(by_relative, registry))

    skills = {item["id"]: item for item in registry["skills"]}
    for report_type, schema_name in TYPE_TO_SCHEMA.items():
        skill = skills["stock-analysis" if report_type == "stock" else (
            "market-prediction" if report_type == "prediction" else
            "daily-review" if report_type == "daily" else "sector-rotation"
        )]
        example = resolve_path(skill["source"]) / "references" / "report-card-example.json"
        try:
            data = json.loads(example.read_text(encoding="utf-8"))
            validate_report_data(report_type, data)
        except (OSError, ValueError) as exc:
            errors.append(f"{report_type}: 正式示例不合规: {exc}")

    fixture_root = ROOT / "tests" / "fixtures" / "artifacts"
    fixtures = sorted(fixture_root.glob("*.json"))
    expected_types = set()
    for name, relative in registry.get("artifacts", {}).items():
        if name == "base":
            continue  # 公共元数据约束，无 artifact_type const
        schema = by_relative.get(relative)
        if schema is None:
            continue
        artifact_type = _artifact_type_const(schema)
        if artifact_type is None:
            errors.append(f"artifact/{name}: artifact_type 缺少 const 约束")
        else:
            expected_types.add(artifact_type)
    fixture_types = set()
    for fixture in fixtures:
        try:
            payload = json.loads(fixture.read_text(encoding="utf-8"))
            fixture_types.add(payload.get("artifact_type"))
            fixture_errors = validate_artifact(payload)
        except (OSError, ValueError) as exc:
            errors.append(f"artifact fixture/{fixture.name}: 无法读取: {exc}")
            continue
        if fixture_errors:
            errors.append(f"artifact fixture/{fixture.name}: {'；'.join(fixture_errors)}")
    if fixture_types != expected_types:
        errors.append(
            "artifact fixtures: artifact_type 集合漂移 "
            f"expected={_format_values(expected_types)!r} actual={_format_values(fixture_types)!r}"
        )
    return errors


def main():
    errors = collect_errors()
    for error in errors:
        print(f"[FAIL] {error}")
    if errors:
        return 1
    print("[SUCCESS] Schema、运行时字段与正式示例一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
