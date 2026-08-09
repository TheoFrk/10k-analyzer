"""Expected-value and guardrail tests for the synthetic PD interface demo."""

import copy
import hashlib
import io
import json
import math
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tenk_analyzer import paths
from tenk_analyzer.demo import probability as demo


EXAMPLES = paths.EXAMPLES_ROOT / "probability_demo"
CATALOG_PATH = EXAMPLES / "fixture_catalog.json"
EXPECTED_PATH = EXAMPLES / "expected_values.json"
EXPECTED_VALUES_SHA256 = "e677e4b1d7e01566c65108f2418d38f0e0e9c257da874f4a12e814bdaf0cdaac"
RESPONSE_SHA256 = {
    "apple_current_status_request.json": "8c427569245349eebb1317999c426c367c1b4011653d0895d77d32bee5de28fc",
    "apple_demo_request.json": "0e85c2bccf142f7942f24545c50c68af50bd948bbd948c198e03562bffa45637",
    "fictional_healthy_request.json": "beb7cb2fb6705feef09b89c5f044ad66a7761e2e767d587c3045060a4b5851b3",
    "fictional_severe_request.json": "89f2510c1eb5d5018225be9b08bcbf4d5d12df2d6da4bb4f249e057128450f31",
    "fictional_watchlist_request.json": "3238c9046ea80cdb00ce8f49eef547319ccea612b546debcca25b9ad9be703ff",
}


class FixedCaseExpectedValueTests(unittest.TestCase):
    """Pin every visible probability example to an approved expected value."""

    @classmethod
    def setUpClass(cls) -> None:
        """Load immutable test fixtures once."""
        cls.catalog = demo.read_json(CATALOG_PATH)
        cls.expected = demo.read_json(EXPECTED_PATH)

    def response_for(self, filename: str) -> dict:
        """Build one response from a named request fixture."""
        request = demo.read_json(EXAMPLES / filename)
        return demo.build_response(request, self.catalog)

    def test_all_fixed_cases_match_expected_values(self) -> None:
        """Check Apple plus healthy, watchlist, severe, and unavailable cases."""
        for filename, expected in self.expected.items():
            with self.subTest(filename=filename):
                response = self.response_for(filename)
                pd = response["pd12m"]
                synthetic = response["synthetic_ui_example"]
                interval = None if synthetic is None else synthetic["illustrative_interval_percent"]
                lower = None if interval is None else interval["lower"]
                upper = None if interval is None else interval["upper"]
                actual = {
                    "entity_name": response["entity"]["name"],
                    "pd_status": pd["status"],
                    "pd_probability_percent": pd["probability_percent"],
                    "synthetic_status": None if synthetic is None else synthetic["status"],
                    "synthetic_probability_percent": (
                        None if synthetic is None else synthetic["illustrative_probability_percent"]
                    ),
                    "synthetic_probability_display_de": (
                        None if synthetic is None else synthetic["illustrative_probability_display_de"]
                    ),
                    "synthetic_interval_lower": lower,
                    "synthetic_interval_upper": upper,
                    "synthetic_risk_band": (
                        None if synthetic is None else synthetic["display_band"]["code"]
                    ),
                    "synthetic_driver_count": len(response["synthetic_drivers"]),
                }
                self.assertEqual(expected, actual)

    def test_apple_uses_real_2024_filing_metadata_but_synthetic_pd(self) -> None:
        """Keep real metadata and invented probability unmistakably separate."""
        response = self.response_for("apple_demo_request.json")
        self.assertEqual("0000320193", response["entity"]["cik"])
        self.assertEqual("2024-09-28", response["filing"]["reporting_date"])
        self.assertEqual("2024-11-01", response["filing"]["filing_date"])
        self.assertIsNone(response["pd12m"]["probability_percent"])
        self.assertEqual(
            0.8, response["synthetic_ui_example"]["illustrative_probability_percent"]
        )
        warnings = " ".join(response["warnings_de"])
        self.assertIn("nur Identität und Filing-Metadaten real", warnings)
        self.assertIn("erfundene Testwerte", warnings)

    def test_truthful_apple_status_has_no_probability(self) -> None:
        """Expose the current project/model status alongside the UI fixture."""
        response = self.response_for("apple_current_status_request.json")
        self.assertIsNone(response["pd12m"]["probability_percent"])
        self.assertIsNone(response["pd12m"]["interval_percent"])
        self.assertIsNone(response["synthetic_ui_example"])
        self.assertEqual([], response["synthetic_drivers"])

    def test_human_output_is_plain_and_warns_before_use(self) -> None:
        """Make the Apple example understandable without reading JSON."""
        response = self.response_for("apple_demo_request.json")
        text = demo.render_human(response)
        self.assertIn("ECHTE PD NICHT VERFÜGBAR", text)
        self.assertIn("SYNTHETISCHE UI-TEST-PD: 0,80 %", text)
        self.assertIn("keine Schätzung der tatsächlichen Apple-Kreditqualität", text)
        self.assertIn("Nicht für Kreditentscheidungen", text)
        self.assertLess(text.index("ECHTE PD NICHT VERFÜGBAR"), text.index("0,80 %"))

    def test_json_output_is_byte_deterministic(self) -> None:
        """Keep snapshots stable across repeated offline runs."""
        first = self.response_for("fictional_watchlist_request.json")
        second = self.response_for("fictional_watchlist_request.json")
        self.assertEqual(demo.canonical_json_bytes(first), demo.canonical_json_bytes(second))

    def test_catalog_expected_values_and_responses_have_pinned_hashes(self) -> None:
        """Prevent coordinated fixture and expected-value changes from passing silently."""
        self.assertEqual(demo.DEFAULT_CATALOG_SHA256, demo.file_sha256(CATALOG_PATH))
        self.assertEqual(EXPECTED_VALUES_SHA256, demo.file_sha256(EXPECTED_PATH))
        for filename, expected_digest in RESPONSE_SHA256.items():
            with self.subTest(filename=filename):
                response = self.response_for(filename)
                actual = hashlib.sha256(demo.canonical_json_bytes(response)).hexdigest()
                self.assertEqual(expected_digest, actual)

    def test_aaer_namespace_never_contains_a_probability(self) -> None:
        """Prevent the AAER screening target from becoming a default PD."""
        response = self.response_for("fictional_severe_request.json")
        aaer = response["aaer_screening"]
        self.assertIsNone(aaer["score"])
        self.assertNotIn("probability_percent", aaer)
        self.assertFalse(response["pd12m"]["eligible_for_credit_decision"])
        self.assertIsNone(response["pd12m"]["probability_percent"])


class StrictValidationTests(unittest.TestCase):
    """Reject inputs that could silently turn fixtures into real-looking estimates."""

    def setUp(self) -> None:
        """Load fresh mutable copies for every validation test."""
        self.catalog = demo.read_json(CATALOG_PATH)
        self.request = demo.read_json(EXAMPLES / "apple_demo_request.json")

    def test_unknown_request_field_is_rejected(self) -> None:
        """Catch spelling mistakes instead of ignoring them."""
        self.request["probabilty"] = 0.8
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_cik_must_remain_zero_padded_text(self) -> None:
        """Protect CIK values from Excel-style numeric conversion."""
        self.request["cik"] = 320193
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_only_twelve_month_horizon_is_accepted(self) -> None:
        """Do not reuse one fixture value for another forecast horizon."""
        self.request["horizon_months"] = 24
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_filing_after_as_of_date_is_rejected(self) -> None:
        """Prevent future filing metadata from entering an as-of request."""
        self.request["as_of_date"] = "2024-10-31"
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_later_as_of_date_cannot_reuse_fixed_fixture(self) -> None:
        """Prevent a 2024 Apple fixture from looking current in a later year."""
        self.request["as_of_date"] = "2099-12-31"
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_nonfinite_probability_is_rejected(self) -> None:
        """Reject NaN and infinity even when constructed in Python."""
        case = self.catalog["cases"]["apple_synthetic_display"]
        for value in (math.nan, math.inf, -math.inf):
            mutated = copy.deepcopy(self.catalog)
            block = mutated["cases"]["apple_synthetic_display"]["synthetic_display"]
            block["probability_percent"] = value
            with self.subTest(value=value), self.assertRaises(demo.DemoValidationError):
                demo.build_response(self.request, mutated)
        self.assertEqual(0.8, case["synthetic_display"]["probability_percent"])

    def test_missing_synthetic_display_cannot_have_test_drivers(self) -> None:
        """Keep unavailable output free of orphaned synthetic explanations."""
        self.request["case_id"] = "apple_current_status"
        case = self.catalog["cases"]["apple_current_status"]
        case["synthetic_drivers"] = [
            {"label_de": "X", "direction": "higher", "explanation_de": "Y"}
        ]
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_probability_interval_and_band_are_cross_checked(self) -> None:
        """Reject internally inconsistent display fixtures."""
        bad_interval = copy.deepcopy(self.catalog)
        block = bad_interval["cases"]["apple_synthetic_display"]["synthetic_display"]
        block["interval_percent"]["upper"] = 0.7
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, bad_interval)
        bad_band = copy.deepcopy(self.catalog)
        block = bad_band["cases"]["apple_synthetic_display"]["synthetic_display"]
        block["risk_band"] = "severe"
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, bad_band)

    def test_duplicate_json_key_is_rejected(self) -> None:
        """Prevent a later duplicate key from overwriting a validated value."""
        text = '{"schema_version":1,"schema_version":1}'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.json"
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(demo.DemoValidationError):
                demo.read_json(path)

    def test_invalid_utf8_is_rejected_without_replacement(self) -> None:
        """Do not silently alter malformed fixture bytes."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid-utf8.json"
            path.write_bytes(b'{"name":"\xff"}')
            with self.assertRaises(demo.DemoValidationError):
                demo.read_json(path)

    def test_boolean_schema_versions_are_rejected(self) -> None:
        """Prevent JSON true from comparing equal to integer schema version one."""
        self.request["schema_version"] = True
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)
        request = demo.read_json(EXAMPLES / "apple_demo_request.json")
        self.catalog["schema_version"] = True
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(request, self.catalog)

    def test_huge_integer_returns_controlled_validation_error(self) -> None:
        """Reject numeric overflow without leaking an OverflowError."""
        block = self.catalog["cases"]["apple_synthetic_display"]["synthetic_display"]
        block["probability_percent"] = 10 ** 10_000
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_control_characters_cannot_inject_human_status_lines(self) -> None:
        """Keep catalog text on one rendered line."""
        entity = self.catalog["cases"]["apple_synthetic_display"]["entity"]
        entity["name"] = "Apple Inc.\nStatus: KALIBRIERT"
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_negative_zero_and_excess_precision_are_rejected(self) -> None:
        """Keep displayed values and UI bands on the same two-decimal basis."""
        for value in (-0.0, 1.9999):
            mutated = copy.deepcopy(self.catalog)
            block = mutated["cases"]["apple_synthetic_display"]["synthetic_display"]
            block["probability_percent"] = value
            with self.subTest(value=value), self.assertRaises(demo.DemoValidationError):
                demo.build_response(self.request, mutated)

    def test_real_filing_url_must_match_sec_cik_path(self) -> None:
        """Reject a plausible-looking external URL for a real-company fixture."""
        filing = self.catalog["cases"]["apple_synthetic_display"]["filing"]
        filing["source_url"] = "https://example.com/Archives/edgar/data/320193/file.txt"
        with self.assertRaises(demo.DemoValidationError):
            demo.build_response(self.request, self.catalog)

    def test_mutated_output_is_rejected_before_render_or_serialization(self) -> None:
        """Revalidate stored responses at both output boundaries."""
        response = demo.build_response(self.request, self.catalog)
        decision = copy.deepcopy(response)
        decision["pd12m"]["eligible_for_credit_decision"] = True
        with self.assertRaises(demo.DemoValidationError):
            demo.render_human(decision)
        warning = copy.deepcopy(response)
        warning["warnings_de"] = []
        with self.assertRaises(demo.DemoValidationError):
            demo.canonical_json_bytes(warning)
        probability = copy.deepcopy(response)
        block = probability["synthetic_ui_example"]
        block["illustrative_probability_percent"] = 99.0
        with self.assertRaises(demo.DemoValidationError):
            demo.render_human(probability)

    def test_invalid_cli_returns_controlled_exit_two(self) -> None:
        """Return a stable error code instead of a traceback."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text("{}", encoding="utf-8")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                status = demo.main([str(path), "--catalog", str(CATALOG_PATH)])
        self.assertEqual(2, status)

    def test_custom_catalog_requires_explicit_unsafe_opt_in(self) -> None:
        """Do not silently replace approved fixtures with arbitrary percentages."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "custom-catalog.json"
            path.write_text(CATALOG_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            with self.assertRaises(demo.DemoValidationError):
                demo.load_catalog(path)
            catalog, is_custom = demo.load_catalog(path, allow_custom=True)
        self.assertTrue(is_custom)
        self.assertEqual("synthetic-pd-interface-fixtures-v1", catalog["catalog_version"])

    def test_risk_band_boundaries_are_fixed(self) -> None:
        """Pin the four display-only band boundaries."""
        expected = {
            0.0: "low", 1.994: "low", 1.9999: "elevated", 2.0: "elevated",
            9.994: "elevated", 9.9999: "high", 10.0: "high",
            29.994: "high", 29.9999: "severe", 30.0: "severe", 100.0: "severe",
        }
        for probability, band in expected.items():
            with self.subTest(probability=probability):
                self.assertEqual(band, demo.expected_risk_band(probability))


if __name__ == "__main__":
    unittest.main(verbosity=2)
