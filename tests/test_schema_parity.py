"""Schema 深度一致性检查：正向全绿、负向漂移、跨 schema 枚举与 MCP 信封。"""

import copy
import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "check_schema_parity", ROOT / "scripts" / "check_schema_parity.py"
)
CHECKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECKER)


def _read(relative):
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


class SchemaParityTest(unittest.TestCase):
    def _errors_for(self, relative, mutate):
        document = copy.deepcopy(_read(relative))
        mutate(document)
        return CHECKER.collect_errors(documents={relative: document})

    def _assert_drift(self, relative, mutate, marker):
        errors = self._errors_for(relative, mutate)
        self.assertTrue(any(marker in item for item in errors), f"未捕获漂移 {marker}: {errors}")

    def test_schema_runtime_and_examples_are_aligned(self):
        self.assertEqual(CHECKER.collect_errors(), [])

    def test_enum_drift_is_detected(self):
        relative = "schemas/report-card-stock-v1.schema.json"

        def mutate(document):
            document["properties"]["company_risk_status"]["enum"] = ["低", "中", "高"]

        self._assert_drift(relative, mutate, "company_risk_status")
        self._assert_drift(relative, mutate, "enum 漂移")

    def test_const_drift_is_detected(self):
        relative = "contracts/artifacts/base.schema.json"

        def mutate(document):
            document["properties"]["schema_version"]["const"] = "2.0"

        self._assert_drift(relative, mutate, "schema_version")
        self._assert_drift(relative, mutate, "const 漂移")

    def test_type_drift_is_detected(self):
        relative = "schemas/report-card-stock-v1.schema.json"

        def mutate(document):
            document["properties"]["technical_layers_scored"]["type"] = "string"

        self._assert_drift(relative, mutate, "technical_layers_scored")
        self._assert_drift(relative, mutate, "type 漂移")

    def test_minitems_and_pattern_drift_is_detected(self):
        stock = "schemas/report-card-stock-v1.schema.json"

        def mutate_items(document):
            document["properties"]["coverage_breakdown"]["minItems"] = 3

        self._assert_drift(stock, mutate_items, "minItems 漂移")

        def mutate_pattern(document):
            document["properties"]["coverage"]["pattern"] = "^[0-9]+$"

        self._assert_drift(stock, mutate_pattern, "pattern 漂移")

    def test_local_ref_drift_is_detected(self):
        relative = "contracts/artifacts/stock-diagnostic.schema.json"

        def mutate(document):
            document["properties"]["layers"]["properties"]["L1"]["$ref"] = "#/$defs/missing"

        self._assert_drift(relative, mutate, "无法解析本地 $ref")

    def test_nested_required_drift_is_detected(self):
        relative = "schemas/report-card-daily-v1.schema.json"

        def mutate(document):
            document["properties"]["next_day_watchlist"]["items"]["required"].remove("symbol")

        self._assert_drift(relative, mutate, "next_day_watchlist")
        self._assert_drift(relative, mutate, "required 漂移")

    def test_runtime_error_reasons_monkeypatch_is_detected(self):
        original = CHECKER.ERROR_REASONS
        CHECKER.ERROR_REASONS = original | {"bogus_reason"}
        try:
            errors = CHECKER.collect_errors()
            self.assertTrue(
                any("error_reasons" in item and "enum 漂移" in item for item in errors),
                f"{errors}",
            )
        finally:
            CHECKER.ERROR_REASONS = original

    def test_cross_schema_data_status_and_coverage_band_are_consistent(self):
        ledger = "schemas/prediction-ledger-v1.schema.json"
        self.assertEqual(
            set(_read(ledger)["properties"]["data_status"]["enum"]),
            {"ok", "partial", "unavailable"},
        )
        self.assertIn("unknown", _read(ledger)["properties"]["coverage_band"]["enum"])
        self.assertEqual(
            set(_read("contracts/artifacts/base.schema.json")["properties"]["coverage_band"]["enum"]),
            set(_read(ledger)["properties"]["coverage_band"]["enum"]),
        )

        def mutate_status(document):
            document["properties"]["data_status"]["enum"] = ["ok", "partial", "degraded"]

        self._assert_drift(ledger, mutate_status, "data_status 跨 schema 枚举漂移")

        def mutate_band(document):
            document["properties"]["coverage_band"]["enum"] = ["high", "medium", "low"]

        self._assert_drift(ledger, mutate_band, "coverage_band 跨 schema 枚举漂移")

    def test_mcp_envelope_required_fields_match_response_envelope(self):
        registry = CHECKER.load_registry()
        output_keys = CHECKER._mcp_envelope_keys(registry)
        self.assertIsNotNone(output_keys, "MCP response_envelope 应可安全导入")
        relative = registry["schemas"]["mcp_envelope"]
        document = _read(relative)
        self.assertTrue(set(document["required"]) <= output_keys)

        def mutate_required(doc):
            doc["required"].append("bogus_field")

        self._assert_drift(relative, mutate_required, "required 字段不在 response_envelope 输出中")

        def mutate_properties(doc):
            del doc["properties"]["warnings"]

        self._assert_drift(relative, mutate_properties, "输出键未在 schema properties 中声明")

    def test_in_memory_mutation_does_not_touch_disk(self):
        relative = "schemas/report-card-stock-v1.schema.json"
        before = (ROOT / relative).read_bytes()

        def mutate(document):
            document["properties"]["audit_status"]["enum"] = ["N/A"]

        errors = self._errors_for(relative, mutate)
        self.assertTrue(errors)
        self.assertEqual((ROOT / relative).read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
