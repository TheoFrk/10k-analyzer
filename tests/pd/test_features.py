"""Expected-value and leakage guard tests for :mod:`pd_features`."""

import copy
import json
import math
import unittest

from tenk_analyzer.pd import features


def healthy_fixture(scale: float = 1.0) -> dict[str, object]:
    """Return an easy-to-check accounting row; X8 is intentionally absent."""
    return {
        "X1": 200.0 * scale,
        "X2": 600.0 * scale,
        "X3": 20.0 * scale,
        "X4": 120.0 * scale,
        "X5": 50.0 * scale,
        "X6": 40.0 * scale,
        "X7": 80.0 * scale,
        "X9": 1000.0 * scale,
        "X10": 800.0 * scale,
        "X11": 300.0 * scale,
        "X12": 100.0 * scale,
        "X13": 400.0 * scale,
        "X14": 100.0 * scale,
        "X15": 200.0 * scale,
        "X16": 1000.0 * scale,
        "X17": 500.0 * scale,
        "X18": 900.0 * scale,
    }


def row_with_current_ratio(value: float) -> dict[str, object]:
    """Vary one ratio while keeping every denominator valid."""
    row = healthy_fixture()
    row["X1"] = value * float(row["X14"])
    return row


class RawFeatureTests(unittest.TestCase):
    """Pin formulas, order, X8 independence and numerical safety."""

    def test_feature_order_and_expected_values_are_constant(self) -> None:
        raw = features.transform_raw(healthy_fixture())
        expected = {
            "log_total_assets": math.log1p(800.0),
            "log_total_revenue": math.log1p(1000.0),
            "current_ratio": 2.0,
            "working_capital_to_assets": 0.125,
            "current_assets_to_assets": 0.25,
            "current_liabilities_to_assets": 0.125,
            "liabilities_to_assets": 0.625,
            "long_term_debt_to_assets": 0.375,
            "retained_earnings_to_assets": 0.25,
            "ebit_to_assets": 0.125,
            "ebitda_to_assets": 0.15,
            "net_income_to_assets": 0.05,
            "revenue_to_assets": 1.25,
            "net_sales_to_assets": 1.25,
            "gross_margin": 0.4,
            "ebit_margin": 0.1,
            "ebitda_margin": 0.12,
            "net_margin": 0.04,
            "cogs_to_revenue": 0.6,
            "operating_expenses_to_revenue": 0.9,
            "depreciation_to_revenue": 0.02,
            "inventory_to_revenue": 0.05,
            "receivables_to_revenue": 0.08,
            "net_sales_to_revenue": 1.0,
            "inventory_to_cogs": 1.0 / 12.0,
            "receivables_to_net_sales": 0.08,
            "missing_input_fraction": 0.0,
            "invalid_denominator_fraction": 0.0,
        }
        self.assertEqual(tuple(expected), features.FEATURE_NAMES)
        self.assertEqual(len(features.FEATURE_NAMES), len(set(features.FEATURE_NAMES)))
        for name, actual in zip(features.FEATURE_NAMES, raw):
            with self.subTest(name=name):
                self.assertAlmostEqual(expected[name], actual, places=12)

    def test_x8_is_neither_required_nor_used(self) -> None:
        without_market_value = healthy_fixture()
        with_market_value = dict(without_market_value, X8="999999999999")
        self.assertNotIn("X8", features.REQUIRED_RAW_FIELDS)
        self.assertEqual(
            features.transform_raw(without_market_value),
            features.transform_raw(with_market_value),
        )

    def test_every_nonmarket_source_field_affects_at_least_one_feature(self) -> None:
        baseline_row = healthy_fixture()
        baseline = features.transform_raw(baseline_row)
        self.assertEqual(set(baseline_row), set(features.REQUIRED_RAW_FIELDS))
        for field in features.REQUIRED_RAW_FIELDS:
            changed = dict(baseline_row)
            changed[field] = float(changed[field]) * 1.1
            with self.subTest(field=field):
                self.assertNotEqual(baseline, features.transform_raw(changed))

    def test_csv_strings_are_supported(self) -> None:
        row = {name: f" {value} " for name, value in healthy_fixture().items()}
        self.assertEqual(features.transform_raw(healthy_fixture()), features.transform_raw(row))

    def test_zero_denominators_never_produce_nan_or_infinity(self) -> None:
        row = {field: 0.0 for field in features.REQUIRED_RAW_FIELDS}
        raw = features.transform_raw(row)
        self.assertTrue(all(math.isfinite(value) for value in raw))
        named = dict(zip(features.FEATURE_NAMES, raw))
        self.assertEqual(0.0, named["current_ratio"])
        self.assertEqual(0.0, named["liabilities_to_assets"])
        self.assertEqual(0.0, named["net_margin"])
        self.assertEqual(1.0, named["invalid_denominator_fraction"])
        self.assertEqual(0.0, named["missing_input_fraction"])

    def test_missing_malformed_and_nonfinite_inputs_are_neutral_and_disclosed(self) -> None:
        row = healthy_fixture()
        row["X1"] = "NaN"
        row["X4"] = float("inf")
        row["X6"] = "not-a-number"
        row.pop("X7")
        raw = features.transform_raw(row)
        self.assertTrue(all(math.isfinite(value) for value in raw))
        named = dict(zip(features.FEATURE_NAMES, raw))
        self.assertEqual(0.0, named["current_ratio"])
        self.assertEqual(0.0, named["ebitda_margin"])
        self.assertEqual(0.0, named["net_margin"])
        self.assertAlmostEqual(4.0 / 17.0, named["missing_input_fraction"])

    def test_extreme_finite_inputs_remain_finite(self) -> None:
        row = healthy_fixture()
        row["X1"] = 1.0e308
        row["X14"] = 1.0e-300
        row["X10"] = 1.0e308
        raw = features.transform_raw(row)
        self.assertTrue(all(math.isfinite(value) for value in raw))

    def test_named_output_and_descriptions_follow_vector_order(self) -> None:
        named = features.transform_raw_named(healthy_fixture())
        descriptions = features.describe_features()
        self.assertEqual(features.FEATURE_NAMES, tuple(named))
        self.assertEqual(features.FEATURE_NAMES, tuple(item["name"] for item in descriptions))
        self.assertTrue(all(item["label_de"] and item["description_de"] for item in descriptions))


class TrainOnlyPreprocessingTests(unittest.TestCase):
    """Ensure test observations cannot influence preprocessing artifacts."""

    def setUp(self) -> None:
        self.training = [
            row_with_current_ratio(1.0),
            row_with_current_ratio(2.0),
            row_with_current_ratio(3.0),
            row_with_current_ratio(100.0),
        ]

    def test_transform_before_fit_and_empty_fit_are_rejected(self) -> None:
        transformer = features.PDFeatureTransformer()
        with self.assertRaises(features.FeatureDataError):
            transformer.transform(healthy_fixture())
        with self.assertRaises(features.FeatureDataError):
            transformer.to_artifact()
        with self.assertRaises(features.FeatureDataError):
            transformer.fit([])

    def test_quantiles_and_standardization_have_expected_train_values(self) -> None:
        transformer = features.PDFeatureTransformer(0.25, 0.75).fit(self.training)
        stats = transformer.statistics[features.FEATURE_NAMES.index("current_ratio")]
        self.assertAlmostEqual(1.75, stats.winsor_lower)
        self.assertAlmostEqual(27.25, stats.winsor_upper)
        self.assertAlmostEqual(8.5, stats.mean)
        expected_scale = math.sqrt(
            ((1.75 - 8.5) ** 2 + (2.0 - 8.5) ** 2 + (3.0 - 8.5) ** 2 + (27.25 - 8.5) ** 2)
            / 4.0
        )
        self.assertAlmostEqual(expected_scale, stats.scale)

    def test_outlier_is_clipped_without_mutating_train_artifact(self) -> None:
        transformer = features.PDFeatureTransformer(0.25, 0.75).fit(self.training)
        artifact_before = copy.deepcopy(transformer.to_artifact())
        transformed = transformer.transform(row_with_current_ratio(1.0e50))
        stats = transformer.statistics[features.FEATURE_NAMES.index("current_ratio")]
        expected = (stats.winsor_upper - stats.mean) / stats.scale
        self.assertAlmostEqual(
            expected,
            transformed[features.FEATURE_NAMES.index("current_ratio")],
        )
        self.assertEqual(artifact_before, transformer.to_artifact())

    def test_refit_is_rejected_to_protect_split_provenance(self) -> None:
        transformer = features.PDFeatureTransformer().fit(self.training)
        with self.assertRaises(features.FeatureDataError):
            transformer.fit([row_with_current_ratio(999.0)])

    def test_constant_features_use_unit_scale_and_stay_finite(self) -> None:
        transformer = features.PDFeatureTransformer().fit([healthy_fixture()] * 3)
        vector = transformer.transform(healthy_fixture())
        self.assertTrue(all(math.isfinite(value) for value in vector))
        self.assertTrue(all(value == 0.0 for value in vector))
        self.assertTrue(all(item.scale == 1.0 for item in transformer.statistics))

    def test_transform_many_is_lazy_and_ordered(self) -> None:
        transformer = features.PDFeatureTransformer().fit(self.training)
        rows = [row_with_current_ratio(2.0), row_with_current_ratio(3.0)]
        transformed = transformer.transform_many(iter(rows))
        self.assertFalse(isinstance(transformed, list))
        self.assertEqual([transformer.transform(row) for row in rows], list(transformed))


class ArtifactTests(unittest.TestCase):
    """Pin a strict finite JSON interchange format."""

    def setUp(self) -> None:
        self.transformer = features.PDFeatureTransformer().fit(
            [healthy_fixture(1.0), healthy_fixture(2.0), healthy_fixture(3.0)]
        )

    def test_artifact_is_json_finite_and_round_trips_exactly(self) -> None:
        artifact = self.transformer.to_artifact()
        self.assertFalse(artifact["market_value_x8_required"])
        text = self.transformer.to_json()
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)
        restored = features.PDFeatureTransformer.from_json(text)
        self.assertEqual(artifact, restored.to_artifact())
        self.assertEqual(
            self.transformer.transform(healthy_fixture(4.0)),
            restored.transform(healthy_fixture(4.0)),
        )
        json.dumps(artifact, allow_nan=False)

    def test_changed_feature_order_is_rejected(self) -> None:
        artifact = self.transformer.to_artifact()
        artifact["feature_names"][0], artifact["feature_names"][1] = (
            artifact["feature_names"][1],
            artifact["feature_names"][0],
        )
        with self.assertRaises(features.FeatureDataError):
            features.PDFeatureTransformer.from_artifact(artifact)

    def test_nonfinite_or_invalid_statistics_are_rejected(self) -> None:
        for field, value in (("mean", math.nan), ("scale", 0.0), ("winsor_lower", math.inf)):
            artifact = self.transformer.to_artifact()
            artifact["statistics"][0][field] = value
            with self.subTest(field=field), self.assertRaises(features.FeatureDataError):
                features.PDFeatureTransformer.from_artifact(artifact)

    def test_unknown_artifact_fields_are_rejected(self) -> None:
        artifact = self.transformer.to_artifact()
        artifact["future_option"] = True
        with self.assertRaises(features.FeatureDataError):
            features.PDFeatureTransformer.from_artifact(artifact)

    def test_boolean_schema_version_and_duplicate_json_fields_are_rejected(self) -> None:
        artifact = self.transformer.to_artifact()
        artifact["schema_version"] = True
        with self.assertRaises(features.FeatureDataError):
            features.PDFeatureTransformer.from_artifact(artifact)
        text = self.transformer.to_json().replace(
            '"schema_version":1,',
            '"schema_version":1,"schema_version":1,',
        )
        with self.assertRaises(features.FeatureDataError):
            features.PDFeatureTransformer.from_json(text)


class ContributionTests(unittest.TestCase):
    """Verify understandable and deterministic linear-model explanations."""

    def test_contributions_are_ranked_and_described(self) -> None:
        vector = [0.0] * len(features.FEATURE_NAMES)
        coefficients = [0.0] * len(features.FEATURE_NAMES)
        vector[0] = 2.0
        coefficients[0] = -0.5
        vector[1] = 1.0
        coefficients[1] = 0.25
        rows = features.explain_contributions(vector, coefficients, top_n=2)
        self.assertEqual("log_total_assets", rows[0]["feature"])
        self.assertEqual(-1.0, rows[0]["log_odds_contribution"])
        self.assertEqual("senkt", rows[0]["direction_de"])
        self.assertEqual("log_total_revenue", rows[1]["feature"])
        self.assertEqual(0.25, rows[1]["log_odds_contribution"])
        self.assertEqual("erhöht", rows[1]["direction_de"])
        self.assertTrue(all("keine Kausalaussage" in row["explanation_de"] for row in rows))

    def test_mapping_coefficients_follow_feature_names_not_mapping_order(self) -> None:
        vector = [1.0] * len(features.FEATURE_NAMES)
        coefficients = {name: float(index) for index, name in reversed(list(enumerate(features.FEATURE_NAMES)))}
        rows = features.explain_contributions(vector, coefficients, top_n=1)
        self.assertEqual(features.FEATURE_NAMES[-1], rows[0]["feature"])

    def test_invalid_contribution_inputs_are_rejected(self) -> None:
        good_vector = [0.0] * len(features.FEATURE_NAMES)
        good_coefficients = [0.0] * len(features.FEATURE_NAMES)
        with self.assertRaises(features.FeatureDataError):
            features.explain_contributions(good_vector[:-1], good_coefficients)
        bad = list(good_coefficients)
        bad[0] = math.inf
        with self.assertRaises(features.FeatureDataError):
            features.explain_contributions(good_vector, bad)
        with self.assertRaises(features.FeatureDataError):
            features.explain_contributions(good_vector, good_coefficients, top_n=0)


if __name__ == "__main__":
    unittest.main()
