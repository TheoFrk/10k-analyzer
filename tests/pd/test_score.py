"""Snapshot, interpretation and hostile-input tests for :mod:`pd_score`."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tenk_analyzer import paths
from tenk_analyzer.pd import features as pd_features
from tenk_analyzer.pd import model_math as pd_math
from tenk_analyzer.pd import score as pd_score
from tenk_analyzer.pd import simple_request


EXAMPLES_DIR = paths.EXAMPLES_ROOT / "pd_model"
EXPECTED_RESULTS = EXAMPLES_DIR / "expected_results.json"
SIMPLE_EXPECTED_RESULTS = EXAMPLES_DIR / "simple_expected_results.json"
MODEL_PATH = paths.PD_MODELS_DIR / "american_listed_bankruptcy_pd12m_v1.json"
MODEL_SIDECAR = MODEL_PATH.with_suffix(MODEL_PATH.suffix + ".sha256")

EXPECTED_RESULTS_SHA256 = "ba4d68e21643aad7da40b8658bd957f3c159a4704ac7f1999bb85499a8f3e301"
SIMPLE_EXPECTED_RESULTS_SHA256 = "b0911884faf96bb6b40ea7ff04ded7979355dcb3444247e18dd16cdacdcd53d7"
CASE_FILES = (
    "apple_2024_request.json",
    "fictional_resilient_request.json",
    "fictional_stressed_request.json",
    "fictional_severe_request.json",
)


def canonical_response_bytes(value: object) -> bytes:
    """Return the byte convention used by expected_results.json."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


class ScoredCases(unittest.TestCase):
    """Load the immutable model and all four examples once per test class."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.artifact = pd_score.load_model(MODEL_PATH)
        cls.expected = pd_score.read_json(EXPECTED_RESULTS)
        cls.requests = {
            filename: pd_score.read_json(EXAMPLES_DIR / filename) for filename in CASE_FILES
        }
        cls.responses = {
            filename: pd_score.score_request(request, cls.artifact)
            for filename, request in cls.requests.items()
        }


class ExpectedResultSnapshotTests(ScoredCases):
    """Pin every documented numerical and canonical response expectation."""

    def test_expected_results_file_and_default_model_hashes_are_pinned(self) -> None:
        self.assertEqual(EXPECTED_RESULTS_SHA256, pd_score.sha256_file(EXPECTED_RESULTS))
        self.assertEqual(pd_score.DEFAULT_MODEL_SHA256, pd_score.sha256_file(MODEL_PATH))
        self.assertEqual(pd_score.DEFAULT_MODEL_SHA256, self.expected["model_sha256"])
        sidecar_parts = MODEL_SIDECAR.read_text(encoding="utf-8").split()
        self.assertGreaterEqual(len(sidecar_parts), 1)
        self.assertEqual(pd_score.DEFAULT_MODEL_SHA256, sidecar_parts[0])

    def test_all_four_expected_results_and_response_hashes(self) -> None:
        self.assertEqual(set(CASE_FILES), set(self.expected["cases"]))
        for filename in CASE_FILES:
            expected = self.expected["cases"][filename]
            response = self.responses[filename]
            estimate = response["bankruptcy_pd12m"]
            quality = response["data_quality"]
            digest = hashlib.sha256(canonical_response_bytes(response)).hexdigest()
            with self.subTest(filename=filename):
                self.assertEqual(expected["probability"], estimate["probability"])
                self.assertEqual(expected["probability_percent"], estimate["probability_percent"])
                self.assertEqual(expected["relative_risk_band"], estimate["relative_risk_band"])
                self.assertIs(
                    expected["temporal_out_of_domain"],
                    quality["temporal_out_of_domain"],
                )
                self.assertEqual(
                    expected["clipped_feature_count"],
                    len(quality["features_clipped_to_training_range"]),
                )
                self.assertEqual(
                    expected["top_contribution"],
                    response["main_model_contributions"][0]["feature"],
                )
                self.assertEqual(expected["canonical_response_sha256"], digest)
                json.dumps(response, allow_nan=False)

    def test_apple_is_explicitly_temporal_ood_and_fictional_order_is_sensible(self) -> None:
        apple = self.responses["apple_2024_request.json"]
        resilient = self.responses["fictional_resilient_request.json"]
        stressed = self.responses["fictional_stressed_request.json"]
        severe = self.responses["fictional_severe_request.json"]
        self.assertFalse(apple["entity"]["is_fictional"])
        self.assertEqual("0000320193", apple["entity"]["cik"])
        self.assertTrue(apple["data_quality"]["temporal_out_of_domain"])
        self.assertTrue(any("außerhalb der validierten Jahre" in item for item in apple["warnings_de"]))
        self.assertTrue(
            all(
                not response["data_quality"]["temporal_out_of_domain"]
                for response in (resilient, stressed, severe)
            )
        )
        probabilities = [
            response["bankruptcy_pd12m"]["probability"]
            for response in (resilient, stressed, severe)
        ]
        self.assertEqual(sorted(probabilities), probabilities)
        self.assertLess(
            resilient["bankruptcy_pd12m"]["probability"],
            apple["bankruptcy_pd12m"]["probability"],
        )
        self.assertLess(
            apple["bankruptcy_pd12m"]["probability"],
            stressed["bankruptcy_pd12m"]["probability"],
        )
        self.assertEqual(["low", "high", "very_high"], [
            response["bankruptcy_pd12m"]["relative_risk_band"]
            for response in (resilient, stressed, severe)
        ])

    def test_payment_default_stays_null_and_output_is_not_decision_eligible(self) -> None:
        for filename, response in self.responses.items():
            payment = response["broader_payment_default_pd12m"]
            with self.subTest(filename=filename):
                self.assertEqual("not_available", payment["status"])
                self.assertIsNone(payment["probability"])
                self.assertIn("Zins-/Tilgungszahlungen", payment["reason_de"])
                self.assertFalse(response["model"]["eligible_for_credit_decision"])
                self.assertTrue(response["model"]["human_review_required"])
                self.assertEqual(
                    "available_research_estimate",
                    response["bankruptcy_pd12m"]["status"],
                )

    def test_contributions_reproduce_feature_coefficient_products_and_raw_score(self) -> None:
        transformer, classifier, _ = pd_score._build_models(self.artifact)
        for filename, request in self.requests.items():
            response = self.responses[filename]
            raw = pd_score._raw_values(request)
            vector = transformer.transform(raw)
            full_score = classifier.intercept + math.fsum(
                value * coefficient
                for value, coefficient in zip(vector, classifier.coefficients)
            )
            expected_top = pd_features.explain_contributions(
                vector,
                classifier.coefficients,
                top_n=8,
            )
            actual_top = response["main_model_contributions"]
            with self.subTest(filename=filename):
                self.assertEqual([item["feature"] for item in expected_top], [
                    item["feature"] for item in actual_top
                ])
                self.assertAlmostEqual(
                    pd_math.sigmoid(full_score),
                    response["model"]["raw_uncalibrated_probability"],
                    places=15,
                )
                for item in actual_top:
                    index = pd_features.FEATURE_NAMES.index(item["feature"])
                    self.assertEqual(vector[index], item["standardized_value"])
                    self.assertEqual(classifier.coefficients[index], item["coefficient"])
                    self.assertAlmostEqual(
                        vector[index] * classifier.coefficients[index],
                        item["log_odds_contribution"],
                        places=15,
                    )
                    expected_direction = (
                        "erhöht"
                        if item["log_odds_contribution"] > 0.0
                        else "senkt"
                        if item["log_odds_contribution"] < 0.0
                        else "neutral"
                    )
                    self.assertEqual(expected_direction, item["direction_de"])


class HumanAndCLITests(ScoredCases):
    """Keep both machine and non-technical offline interfaces usable."""

    def test_human_output_explains_apple_without_hiding_limitations(self) -> None:
        text = pd_score.render_human(self.responses["apple_2024_request.json"])
        self.assertIn("Unternehmen: Apple Inc.", text)
        self.assertIn("12M-Insolvenz-PD: 0,73 %", text)
        self.assertIn("Relative historische Risikoklasse: erhöht (relativ)", text)
        self.assertIn("Breitere Zahlungsausfall-PD: nicht verfügbar", text)
        self.assertIn("Unangetasteter Test 2015–2018", text)
        self.assertIn("Wichtigste Modellbeiträge (keine Kausalaussagen)", text)
        self.assertIn("Zeitlich außerhalb der Validierung: ja", text)
        self.assertIn("nicht für automatische Kreditentscheidungen freigegeben", text)
        self.assertTrue(text.endswith("\n"))

    def test_human_output_preserves_fictional_risk_order(self) -> None:
        expected_fragments = {
            "fictional_resilient_request.json": ("0,59 %", "niedrig (relativ)"),
            "fictional_stressed_request.json": ("0,97 %", "hoch (relativ)"),
            "fictional_severe_request.json": ("3,48 %", "sehr hoch (relativ)"),
        }
        for filename, fragments in expected_fragments.items():
            text = pd_score.render_human(self.responses[filename])
            with self.subTest(filename=filename):
                self.assertIn(fragments[0], text)
                self.assertIn(fragments[1], text)
                self.assertIn("Zeitlich außerhalb der Validierung: nein", text)

    def test_json_cli_matches_the_canonical_apple_response(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = pd_score.main([str(EXAMPLES_DIR / "apple_2024_request.json")])
        self.assertEqual(0, exit_code)
        self.assertEqual("", stderr.getvalue())
        parsed = json.loads(stdout.getvalue())
        digest = hashlib.sha256(canonical_response_bytes(parsed)).hexdigest()
        self.assertEqual(
            self.expected["cases"]["apple_2024_request.json"]["canonical_response_sha256"],
            digest,
        )

    def test_human_cli_and_invalid_cli_have_controlled_results(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = pd_score.main(
                [str(EXAMPLES_DIR / "fictional_severe_request.json"), "--human"]
            )
        self.assertEqual(0, exit_code)
        self.assertIn("Fictional Severe Distress Corp.", stdout.getvalue())
        self.assertEqual("", stderr.getvalue())

        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "bad.json"
            bad.write_text('{"schema_version": 1}', encoding="utf-8")
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exit_code = pd_score.main([str(bad)])
        self.assertEqual(2, exit_code)
        self.assertEqual("", stdout.getvalue())
        self.assertIn("Scoring fehlgeschlagen:", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())


class SimpleRequestTests(ScoredCases):
    """Keep the compact interface easy while disclosing every normalization."""

    def test_simple_apple_and_fictional_case_match_full_financial_scores(self) -> None:
        pairs = (
            ("apple_2024_simple_request.json", "apple_2024_request.json"),
            (
                "fictional_resilient_simple_request.json",
                "fictional_resilient_request.json",
            ),
        )
        for simple_name, full_name in pairs:
            simple = pd_score.read_json(EXAMPLES_DIR / simple_name)
            response = pd_score.score_request(simple, self.artifact)
            expected = self.responses[full_name]
            with self.subTest(simple=simple_name):
                self.assertEqual(
                    expected["bankruptcy_pd12m"]["probability"],
                    response["bankruptcy_pd12m"]["probability"],
                )
                self.assertEqual(
                    expected["main_model_contributions"],
                    response["main_model_contributions"],
                )
                self.assertEqual(0, response["data_quality"]["missing_financial_values"])
                self.assertEqual(
                    simple_request.SIMPLE_FORMAT,
                    response["request_normalization"]["input_format"],
                )
                self.assertEqual([], response["request_normalization"]["missing_financial_fields"])

    def test_simple_expected_results_pin_probabilities_and_full_responses(self) -> None:
        self.assertEqual(
            SIMPLE_EXPECTED_RESULTS_SHA256,
            pd_score.sha256_file(SIMPLE_EXPECTED_RESULTS),
        )
        expected = pd_score.read_json(SIMPLE_EXPECTED_RESULTS)
        self.assertEqual(pd_score.DEFAULT_MODEL_SHA256, expected["model_sha256"])
        for filename, values in expected["cases"].items():
            request = pd_score.read_json(EXAMPLES_DIR / filename)
            response = pd_score.score_request(request, self.artifact)
            digest = hashlib.sha256(canonical_response_bytes(response)).hexdigest()
            with self.subTest(filename=filename):
                self.assertEqual(values["probability"], response["bankruptcy_pd12m"]["probability"])
                self.assertEqual(
                    values["probability_percent"],
                    response["bankruptcy_pd12m"]["probability_percent"],
                )
                self.assertEqual(
                    values["relative_risk_band"],
                    response["bankruptcy_pd12m"]["relative_risk_band"],
                )
                self.assertEqual(
                    values["missing_financial_values"],
                    response["data_quality"]["missing_financial_values"],
                )
                self.assertEqual(values["canonical_response_sha256"], digest)

    def test_quick_partial_case_discloses_missing_fields_and_is_deterministic(self) -> None:
        request = pd_score.read_json(EXAMPLES_DIR / "fictional_quick_simple_request.json")
        first = pd_score.score_request(request, self.artifact)
        second = pd_score.score_request(request, self.artifact)
        missing = first["request_normalization"]["missing_financial_fields"]
        self.assertEqual(first, second)
        self.assertEqual(0.0087863509278874, first["bankruptcy_pd12m"]["probability"])
        self.assertEqual("elevated", first["bankruptcy_pd12m"]["relative_risk_band"])
        self.assertEqual(6, len(missing))
        self.assertEqual(6, first["data_quality"]["missing_financial_values"])
        self.assertIn("request_id=deterministic_generated", first["request_normalization"]["defaults_applied"])
        self.assertTrue(first["request_id"].startswith("simple-2018-"))
        self.assertIn("6 fehlende Finanzfelder", pd_score.render_human(first))

    def test_simple_real_case_pads_cik_and_defaults_filing_date(self) -> None:
        request = pd_score.read_json(EXAMPLES_DIR / "apple_2024_simple_request.json")
        response = pd_score.score_request(request, self.artifact)
        self.assertEqual("0000320193", response["entity"]["cik"])
        self.assertIn(
            "filing_date=as_of_date",
            response["request_normalization"]["defaults_applied"],
        )

    def test_simple_schema_rejects_unknown_fields_empty_financials_and_fake_sources(self) -> None:
        base = pd_score.read_json(EXAMPLES_DIR / "fictional_quick_simple_request.json")
        variants = []
        unknown = copy.deepcopy(base)
        unknown["approved"] = True
        variants.append(unknown)
        empty = copy.deepcopy(base)
        empty["financials"] = {}
        variants.append(empty)
        fake_source = copy.deepcopy(base)
        fake_source["source_url"] = "https://www.sec.gov/fake"
        variants.append(fake_source)
        bad_field = copy.deepcopy(base)
        bad_field["financials"]["cash"] = 1
        variants.append(bad_field)
        for request in variants:
            with self.subTest(request=request), self.assertRaises(pd_score.PDScoreError):
                pd_score.score_request(request, self.artifact)


class StrictJSONTests(unittest.TestCase):
    """Reject ambiguous or non-finite JSON before request validation."""

    def write_bytes(self, directory: str, name: str, value: bytes) -> Path:
        path = Path(directory) / name
        path.write_bytes(value)
        return path

    def test_duplicate_keys_are_rejected_at_root_and_nested_levels(self) -> None:
        variants = (
            b'{"schema_version":1,"schema_version":2}',
            b'{"entity":{"name":"A","name":"B"}}',
        )
        with tempfile.TemporaryDirectory() as directory:
            for index, payload in enumerate(variants):
                path = self.write_bytes(directory, f"duplicate-{index}.json", payload)
                with self.subTest(index=index), self.assertRaisesRegex(
                    pd_score.PDScoreError, "Doppelter JSON-Schlüssel"
                ):
                    pd_score.read_json(path)

    def test_nan_and_infinity_json_constants_are_rejected(self) -> None:
        for value in (b"NaN", b"Infinity", b"-Infinity"):
            with tempfile.TemporaryDirectory() as directory:
                path = self.write_bytes(directory, "nonfinite.json", b'{"value":' + value + b"}")
                with self.subTest(value=value), self.assertRaises(pd_score.PDScoreError):
                    pd_score.read_json(path)

    def test_invalid_utf8_malformed_json_and_nonobject_roots_are_rejected(self) -> None:
        variants = {
            "utf8": b'{"name":"\xff"}',
            "syntax": b'{"name":',
            "list": b"[]",
            "number": b"1",
        }
        with tempfile.TemporaryDirectory() as directory:
            for name, payload in variants.items():
                path = self.write_bytes(directory, f"{name}.json", payload)
                with self.subTest(name=name), self.assertRaises(pd_score.PDScoreError):
                    pd_score.read_json(path)


class RequestValidationTests(ScoredCases):
    """Exercise the exact request schema, identities, dates and accounting units."""

    def assert_invalid(self, request: object) -> None:
        with self.assertRaises(pd_score.PDScoreError):
            pd_score.validate_request(request)

    def test_root_schema_version_and_exact_fields(self) -> None:
        base = self.requests["apple_2024_request.json"]
        variants = []
        for version in (True, 0, 2, "1", None):
            request = copy.deepcopy(base)
            request["schema_version"] = version
            variants.append(request)
        missing = copy.deepcopy(base)
        missing.pop("as_of_date")
        variants.append(missing)
        extra = copy.deepcopy(base)
        extra["probability"] = 0.1
        variants.append(extra)
        for index, request in enumerate(variants):
            with self.subTest(index=index):
                self.assert_invalid(request)

    def test_unknown_or_missing_fields_at_every_nested_level(self) -> None:
        base = self.requests["apple_2024_request.json"]
        cases = []
        for path, missing_name, extra_name in (
            (("entity",), "name", "rating"),
            (("financial_statement",), "unit", "scale"),
            (("financial_statement", "values"), "ebit", "market_value"),
            (("provenance",), "source_url", "accession"),
        ):
            missing = copy.deepcopy(base)
            target = missing
            for item in path:
                target = target[item]
            target.pop(missing_name)
            cases.append(missing)
            extra = copy.deepcopy(base)
            target = extra
            for item in path:
                target = target[item]
            target[extra_name] = "unexpected"
            cases.append(extra)
        for index, request in enumerate(cases):
            with self.subTest(index=index):
                self.assert_invalid(request)

    def test_real_and_fictional_cik_rules(self) -> None:
        apple = self.requests["apple_2024_request.json"]
        fictional = self.requests["fictional_resilient_request.json"]
        cases = []
        for cik in (None, 320193, "320193", "000032019A", "00003201933"):
            request = copy.deepcopy(apple)
            request["entity"]["cik"] = cik
            cases.append(request)
        request = copy.deepcopy(fictional)
        request["entity"]["cik"] = "0000320193"
        cases.append(request)
        request = copy.deepcopy(apple)
        request["entity"]["is_fictional"] = "false"
        cases.append(request)
        for index, request in enumerate(cases):
            with self.subTest(index=index):
                self.assert_invalid(request)

    def test_sec_url_must_be_https_exact_host_and_match_cik_path(self) -> None:
        base = self.requests["apple_2024_request.json"]
        bad_urls = (
            "http://www.sec.gov/Archives/edgar/data/320193/file.htm",
            "https://sec.gov/Archives/edgar/data/320193/file.htm",
            "https://www.sec.gov.evil.example/Archives/edgar/data/320193/file.htm",
            "https://www.sec.gov/Archives/edgar/data/320194/file.htm",
            "https://www.sec.gov/Archives/edgar/data/320193evil/file.htm",
            "not-a-url",
            "",
        )
        for url in bad_urls:
            request = copy.deepcopy(base)
            request["provenance"]["source_url"] = url
            with self.subTest(url=url):
                self.assert_invalid(request)

    def test_date_order_canonical_format_and_fiscal_year_coherence(self) -> None:
        base = self.requests["apple_2024_request.json"]
        mutations = (
            ("as_of_date", None, "2024-10-31"),
            ("as_of_date", None, "2024-11-1"),
            ("financial_statement", "statement_date", "2024-11-02"),
            ("financial_statement", "statement_date", "09/28/2024"),
            ("financial_statement", "fiscal_year", 2020),
            ("financial_statement", "fiscal_year", True),
            ("financial_statement", "fiscal_year", 1800),
            ("provenance", "filing_date", "2024-09-27"),
            ("provenance", "filing_date", "2024-11-02"),
            ("provenance", "filing_date", None),
        )
        for parent, field, value in mutations:
            request = copy.deepcopy(base)
            if field is None:
                request[parent] = value
            else:
                request[parent][field] = value
            with self.subTest(parent=parent, field=field, value=value):
                self.assert_invalid(request)

    def test_fictional_case_cannot_claim_real_filing_provenance(self) -> None:
        base = self.requests["fictional_resilient_request.json"]
        request = copy.deepcopy(base)
        request["provenance"]["filing_date"] = "2019-02-28"
        self.assert_invalid(request)
        request = copy.deepcopy(base)
        request["provenance"]["source_url"] = (
            "https://www.sec.gov/Archives/edgar/data/320193/file.htm"
        )
        self.assert_invalid(request)

    def test_currency_unit_and_values_types_are_strict(self) -> None:
        base = self.requests["fictional_resilient_request.json"]
        cases = []
        for currency, unit in (("EUR", "millions"), ("usd", "millions"), ("USD", "dollars"), ("USD", "thousands")):
            request = copy.deepcopy(base)
            request["financial_statement"]["currency"] = currency
            request["financial_statement"]["unit"] = unit
            cases.append(request)
        for value in (True, "2500", math.nan, math.inf, -math.inf):
            request = copy.deepcopy(base)
            request["financial_statement"]["values"]["current_assets"] = value
            cases.append(request)
        request = copy.deepcopy(base)
        request["financial_statement"]["values"] = []
        cases.append(request)
        for index, request in enumerate(cases):
            with self.subTest(index=index):
                self.assert_invalid(request)

    def test_missing_financial_value_is_allowed_but_disclosed(self) -> None:
        request = copy.deepcopy(self.requests["fictional_resilient_request.json"])
        request["financial_statement"]["values"]["inventory"] = None
        pd_score.validate_request(request)
        response = pd_score.score_request(request, self.artifact)
        self.assertEqual(1, response["data_quality"]["missing_financial_values"])
        self.assertTrue(any("1 von 17 Finanzwerten fehlen" in item for item in response["warnings_de"]))
        self.assertIsNone(response["broader_payment_default_pd12m"]["probability"])

    def test_control_characters_in_text_fields_are_rejected(self) -> None:
        base = self.requests["fictional_resilient_request.json"]
        mutations = (
            ("request_id", None, "case\nStatus: approved"),
            ("entity", "name", "Name\x00Injected"),
            ("provenance", "source_type", "source\rtype"),
            ("provenance", "notes", "note\nwarning removed"),
        )
        for parent, field, value in mutations:
            request = copy.deepcopy(base)
            if field is None:
                request[parent] = value
            else:
                request[parent][field] = value
            with self.subTest(parent=parent, field=field):
                self.assert_invalid(request)


class ModelArtifactTamperTests(ScoredCases):
    """Reject changed default bytes and malformed executable model components."""

    def test_missing_default_model_explains_checkout_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / MODEL_PATH.name
            with mock.patch.object(pd_score, "DEFAULT_MODEL", missing):
                with self.assertRaisesRegex(
                    pd_score.PDScoreError,
                    "TENK_ANALYZER_HOME",
                ) as raised:
                    pd_score.load_model(missing)
        self.assertIn("pip install -e", str(raised.exception))
        self.assertIn("Code-Wheel", str(raised.exception))

    def test_default_model_hash_is_checked_before_loading_tampered_bytes(self) -> None:
        original = MODEL_PATH.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            tampered = Path(directory) / MODEL_PATH.name
            tampered.write_bytes(original + b"\n")
            with mock.patch.object(pd_score, "DEFAULT_MODEL", tampered):
                with self.assertRaisesRegex(pd_score.PDScoreError, "Default-Modell wurde verändert"):
                    pd_score.load_model(tampered)

    def test_custom_model_path_requires_explicit_cli_and_api_opt_in(self) -> None:
        request_path = EXAMPLES_DIR / "fictional_resilient_request.json"
        with tempfile.TemporaryDirectory() as directory:
            custom = Path(directory) / "custom-model.json"
            custom.write_bytes(MODEL_PATH.read_bytes())
            with self.assertRaisesRegex(pd_score.PDScoreError, "--allow-custom-model"):
                pd_score.load_model(custom)
            allowed = pd_score.load_model(custom, verify_default_hash=False)
            self.assertEqual(self.artifact, allowed)

            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                denied_code = pd_score.main([str(request_path), "--model", str(custom)])
            self.assertEqual(2, denied_code)
            self.assertEqual("", stdout.getvalue())
            self.assertIn("--allow-custom-model", stderr.getvalue())

            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                allowed_code = pd_score.main(
                    [
                        str(request_path),
                        "--model",
                        str(custom),
                        "--allow-custom-model",
                    ]
                )
            self.assertEqual(0, allowed_code)
            self.assertEqual("", stderr.getvalue())
            self.assertEqual(
                self.responses["fictional_resilient_request.json"],
                json.loads(stdout.getvalue()),
            )

    def test_core_model_artifact_mutations_are_rejected(self) -> None:
        mutations = []

        def add(name: str, operation: object) -> None:
            mutations.append((name, operation))

        add("schema", lambda artifact: artifact.__setitem__("schema_version", 2))
        add("boolean_schema", lambda artifact: artifact.__setitem__("schema_version", True))
        add("model_id", lambda artifact: artifact.__setitem__("model_id", "other"))
        add("model_version", lambda artifact: artifact.__setitem__("model_version", "9.9.9"))
        add("model_date", lambda artifact: artifact.__setitem__("model_date", "2099-01-01"))
        add("unknown_top_level", lambda artifact: artifact.__setitem__("future_field", True))
        add("missing_classifier", lambda artifact: artifact.pop("classifier"))
        add(
            "target_event",
            lambda artifact: artifact["target"].__setitem__("event", "generic payment default"),
        )
        add(
            "target_payment_coverage",
            lambda artifact: artifact["target"].__setitem__(
                "broader_payment_default_covered", True
            ),
        )
        add(
            "decision_eligibility",
            lambda artifact: artifact["intended_use"].__setitem__(
                "eligible_for_credit_decision", True
            ),
        )
        add(
            "test_reuse",
            lambda artifact: artifact["training_design"].__setitem__(
                "test_used_for_fitting_or_selection", True
            ),
        )
        add(
            "market_value_required",
            lambda artifact: artifact["features"].__setitem__(
                "market_value_required", True
            ),
        )
        add(
            "raw_unit",
            lambda artifact: artifact["features"].__setitem__("raw_unit", "USD dollars"),
        )
        add(
            "calibrator_type",
            lambda artifact: artifact["calibrator"].__setitem__("type", "isotonic"),
        )
        add(
            "coefficient_order",
            lambda artifact: artifact["classifier"]["coefficient_feature_order"].reverse(),
        )
        add("coefficient_count", lambda artifact: artifact["classifier"]["coefficients"].pop())
        add(
            "coefficient_nan",
            lambda artifact: artifact["classifier"]["coefficients"].__setitem__(0, math.nan),
        )
        add(
            "intercept_string",
            lambda artifact: artifact["classifier"].__setitem__("intercept", "-5.0"),
        )
        add(
            "negative_iterations",
            lambda artifact: artifact["classifier"].__setitem__("iterations", -1),
        )
        add(
            "negative_l2",
            lambda artifact: artifact["classifier"].__setitem__("l2_penalty", -0.1),
        )
        add(
            "calibration_count",
            lambda artifact: artifact["calibrator"].__setitem__("calibration_count", 1),
        )
        add(
            "calibration_event_rate",
            lambda artifact: artifact["calibrator"].__setitem__("calibration_event_rate", 1.0),
        )
        add(
            "transformer_order",
            lambda artifact: artifact["features"]["transformer"]["feature_names"].reverse(),
        )
        add(
            "transformer_nonfinite",
            lambda artifact: artifact["features"]["transformer"]["statistics"][0].__setitem__(
                "mean", math.inf
            ),
        )
        request = self.requests["fictional_resilient_request.json"]
        for name, operation in mutations:
            artifact = copy.deepcopy(self.artifact)
            operation(artifact)
            with self.subTest(name=name), self.assertRaises(
                (pd_score.PDScoreError, pd_features.FeatureDataError, pd_math.PDMathError)
            ):
                pd_score.score_request(request, artifact)

    def test_duplicate_and_nonfinite_model_json_is_rejected(self) -> None:
        variants = (
            b'{"schema_version":1,"schema_version":2}',
            b'{"classifier":{"intercept":NaN}}',
        )
        with tempfile.TemporaryDirectory() as directory:
            for index, payload in enumerate(variants):
                path = Path(directory) / f"model-{index}.json"
                path.write_bytes(payload)
                with self.subTest(index=index), self.assertRaises(pd_score.PDScoreError):
                    pd_score.load_model(path, verify_default_hash=False)


if __name__ == "__main__":
    unittest.main()
