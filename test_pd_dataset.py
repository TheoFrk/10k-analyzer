"""Expected-value and leakage tests for :mod:`pd_dataset`."""

from __future__ import annotations

import csv
import math
import tempfile
import unittest
from pathlib import Path

import pd_dataset as dataset


PROJECT_DIR = Path(__file__).resolve().parent
REAL_DATASET = PROJECT_DIR / "data" / "american_bankruptcy_dataset.csv"

EXPECTED_REAL_EVENTS_BY_YEAR = {
    "2000": 3,
    "2001": 7,
    "2002": 10,
    "2003": 17,
    "2004": 29,
    "2005": 46,
    "2006": 40,
    "2007": 51,
    "2008": 59,
    "2009": 58,
    "2010": 23,
    "2011": 35,
    "2012": 25,
    "2013": 26,
    "2014": 28,
    "2015": 33,
    "2016": 33,
    "2017": 29,
    "2018": 21,
    "2019": 36,
}


def source_row(
    company: str,
    status: str,
    year: object,
    **overrides: object,
) -> dict[str, object]:
    """Build one complete, finite synthetic source row."""
    row: dict[str, object] = {
        "company_name": company,
        "status_label": status,
        "year": year,
    }
    row.update({field: float(index) for index, field in enumerate(dataset.RAW_FEATURE_FIELDS, 1)})
    row.update(overrides)
    return row


class TemporaryCSVCase(unittest.TestCase):
    """Provide isolated CSV files with the exact public source layout."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.counter = 0

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_csv(
        self,
        rows: list[dict[str, object]],
        *,
        header: tuple[str, ...] = dataset.EXPECTED_HEADER,
        encoding: str = "utf-8",
        extra_values: tuple[object, ...] = (),
    ) -> Path:
        """Write a deterministic fixture and return its path."""
        self.counter += 1
        path = self.root / f"fixture-{self.counter}.csv"
        with path.open("w", encoding=encoding, newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(header)
            for row in rows:
                writer.writerow([row.get(field, "") for field in header] + list(extra_values))
        return path


class LeakageSafeLabelTests(TemporaryCSVCase):
    """Pin the one-positive-per-failed-company label rule."""

    def test_failed_history_is_not_copied_into_every_year(self) -> None:
        path = self.write_csv(
            [
                source_row("FAILED_CO", "failed", "2001.0"),
                source_row("ALIVE_CO", "alive", "2000.0"),
                source_row("FAILED_CO", "failed", "1999.0"),
                source_row("FAILED_CO", "failed", "2000.0"),
                source_row("ALIVE_CO", "alive", "2001.0"),
            ]
        )
        observations = dataset.load_observations(path)
        failed = sorted(
            (row.fiscal_year, row.target_bankruptcy_12m, row.implied_event_year)
            for row in observations
            if row.company_name == "FAILED_CO"
        )
        alive = sorted(
            (row.fiscal_year, row.target_bankruptcy_12m, row.implied_event_year)
            for row in observations
            if row.company_name == "ALIVE_CO"
        )
        self.assertEqual(
            [(1999, 0, None), (2000, 0, None), (2001, 1, 2002)],
            failed,
        )
        self.assertEqual([(2000, 0, None), (2001, 0, None)], alive)
        self.assertEqual(1, sum(row.target_bankruptcy_12m for row in observations))

    def test_final_year_uses_maximum_not_csv_order(self) -> None:
        path = self.write_csv(
            [
                source_row("F", "failed", 2005),
                source_row("F", "failed", 2007),
                source_row("F", "failed", 2006),
            ]
        )
        observations = dataset.load_observations(path)
        by_year = {row.fiscal_year: row for row in observations}
        self.assertEqual(0, by_year[2005].target_bankruptcy_12m)
        self.assertEqual(0, by_year[2006].target_bankruptcy_12m)
        self.assertEqual(1, by_year[2007].target_bankruptcy_12m)
        self.assertEqual(2008, by_year[2007].implied_event_year)

    def test_single_failed_year_is_positive_but_single_alive_year_is_not(self) -> None:
        path = self.write_csv(
            [
                source_row("FAILED", "failed", 2010),
                source_row("ALIVE", "alive", 2010),
            ]
        )
        observations = {row.company_name: row for row in dataset.load_observations(path)}
        self.assertEqual((1, 2011), (
            observations["FAILED"].target_bankruptcy_12m,
            observations["FAILED"].implied_event_year,
        ))
        self.assertEqual((0, None), (
            observations["ALIVE"].target_bankruptcy_12m,
            observations["ALIVE"].implied_event_year,
        ))

    def test_observation_identity_and_raw_features_are_deterministic(self) -> None:
        path = self.write_csv([source_row(" C_17 ", "alive", "2003.0", X6="-12.5")])
        observation = dataset.load_observations(path)[0]
        self.assertEqual("C_17", observation.company_name)
        self.assertEqual("C_17:2003", observation.observation_id)
        self.assertEqual(dataset.RAW_FEATURE_FIELDS, tuple(observation.raw_features))
        self.assertEqual(-12.5, observation.raw_features["X6"])
        self.assertTrue(all(math.isfinite(value) for value in observation.raw_features.values()))


class SplitTests(TemporaryCSVCase):
    """Verify every fixed prospective boundary and failure outside it."""

    def test_all_six_split_boundaries_have_expected_membership(self) -> None:
        years = (1999, 2011, 2012, 2014, 2015, 2018)
        path = self.write_csv(
            [source_row(f"C_{year}", "alive", year) for year in years]
        )
        splits = dataset.split_observations(dataset.load_observations(path))
        self.assertEqual([1999, 2011], [row.fiscal_year for row in splits["train"]])
        self.assertEqual([2012, 2014], [row.fiscal_year for row in splits["calibration"]])
        self.assertEqual([2015, 2018], [row.fiscal_year for row in splits["test"]])
        ids = [row.observation_id for rows in splits.values() for row in rows]
        self.assertEqual(len(years), len(ids))
        self.assertEqual(len(ids), len(set(ids)))

    def test_split_accepts_generator_and_preserves_source_order(self) -> None:
        path = self.write_csv(
            [
                source_row("SECOND", "alive", 2002),
                source_row("FIRST", "alive", 1999),
            ]
        )
        observations = dataset.load_observations(path)
        splits = dataset.split_observations(row for row in observations)
        self.assertEqual(["SECOND", "FIRST"], [row.company_name for row in splits["train"]])

    def test_manually_constructed_out_of_range_observation_is_rejected(self) -> None:
        for year in (1998, 2019):
            observation = dataset.BankruptcyObservation(
                company_name="C",
                fiscal_year=year,
                target_bankruptcy_12m=0,
                implied_event_year=None,
                raw_features={field: 1.0 for field in dataset.RAW_FEATURE_FIELDS},
            )
            with self.subTest(year=year), self.assertRaises(dataset.PDDatasetError):
                dataset.split_observations([observation])


class HeaderAndShapeValidationTests(TemporaryCSVCase):
    """Reject accidental use of a reordered or structurally changed CSV."""

    def test_exact_header_is_required(self) -> None:
        row = source_row("C", "alive", 2000)
        variants = {
            "missing": dataset.EXPECTED_HEADER[:-1],
            "extra": dataset.EXPECTED_HEADER + ("unexpected",),
            "reordered": (
                dataset.EXPECTED_HEADER[1],
                dataset.EXPECTED_HEADER[0],
            ) + dataset.EXPECTED_HEADER[2:],
            "renamed_year": tuple(
                "fyear" if field == "year" else field for field in dataset.EXPECTED_HEADER
            ),
        }
        for name, header in variants.items():
            path = self.write_csv([row], header=header)
            with self.subTest(name=name), self.assertRaises(dataset.PDDatasetError):
                dataset.load_observations(path)

    def test_utf8_bom_is_accepted(self) -> None:
        path = self.write_csv(
            [source_row("C", "alive", 2000)],
            encoding="utf-8-sig",
        )
        self.assertEqual(1, len(dataset.load_observations(path)))

    def test_too_many_or_too_few_row_fields_are_rejected(self) -> None:
        complete = source_row("C", "alive", 2000)
        too_many = self.write_csv([complete], extra_values=("extra",))
        with self.assertRaises(dataset.PDDatasetError):
            dataset.load_observations(too_many)

        self.counter += 1
        too_few = self.root / f"fixture-{self.counter}.csv"
        with too_few.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(dataset.EXPECTED_HEADER)
            writer.writerow([complete[field] for field in dataset.EXPECTED_HEADER[:-1]])
        with self.assertRaises(dataset.PDDatasetError):
            dataset.load_observations(too_few)

    def test_header_only_and_missing_files_are_rejected(self) -> None:
        header_only = self.write_csv([])
        with self.assertRaises(dataset.PDDatasetError):
            dataset.load_observations(header_only)
        with self.assertRaises(dataset.PDDatasetError):
            dataset.load_observations(self.root / "does-not-exist.csv")


class FieldValidationTests(TemporaryCSVCase):
    """Pin strict status, year, feature and company validation."""

    def test_unknown_or_noncanonical_status_is_rejected(self) -> None:
        for status in ("", "Alive", "FAILED", "bankrupt", "unknown"):
            path = self.write_csv([source_row("C", status, 2000)])
            with self.subTest(status=status), self.assertRaises(dataset.PDDatasetError):
                dataset.load_observations(path)

    def test_harmless_status_whitespace_is_normalized(self) -> None:
        path = self.write_csv([source_row("C", " alive ", 2000)])
        observation = dataset.load_observations(path)[0]
        self.assertEqual(0, observation.target_bankruptcy_12m)

    def test_status_must_not_change_within_one_company(self) -> None:
        path = self.write_csv(
            [
                source_row("MIXED", "alive", 2000),
                source_row("OTHER", "alive", 2000),
                source_row("MIXED", "failed", 2001),
            ]
        )
        with self.assertRaisesRegex(dataset.PDDatasetError, "Status wechselt"):
            dataset.load_observations(path)

    def test_integral_year_spellings_are_accepted(self) -> None:
        path = self.write_csv(
            [
                source_row("A", "alive", "1999"),
                source_row("B", "alive", "2000.0"),
                source_row("C", "alive", "+2001.000"),
            ]
        )
        self.assertEqual([1999, 2000, 2001], [row.fiscal_year for row in dataset.load_observations(path)])

    def test_invalid_fractional_nonfinite_or_out_of_range_year_is_rejected(self) -> None:
        invalid = ("", "abc", "1999.5", "nan", "inf", "-inf", "1998", "2019", "1e9999")
        for year in invalid:
            path = self.write_csv([source_row("C", "alive", year)])
            with self.subTest(year=year), self.assertRaises(dataset.PDDatasetError):
                dataset.load_observations(path)

    def test_all_features_must_be_numeric_and_finite(self) -> None:
        invalid = ("", "abc", "nan", "inf", "-inf", "1e9999")
        for value in invalid:
            path = self.write_csv([source_row("C", "alive", 2000, X7=value)])
            with self.subTest(value=value), self.assertRaises(dataset.PDDatasetError):
                dataset.load_observations(path)

    def test_zero_negative_and_scientific_feature_values_are_valid(self) -> None:
        path = self.write_csv(
            [source_row("C", "alive", 2000, X1="0", X2="-3.5", X3="1e-4")]
        )
        features = dataset.load_observations(path)[0].raw_features
        self.assertEqual(0.0, features["X1"])
        self.assertEqual(-3.5, features["X2"])
        self.assertEqual(0.0001, features["X3"])

    def test_duplicate_company_year_is_rejected_but_same_year_across_companies_is_valid(self) -> None:
        duplicate = self.write_csv(
            [
                source_row("C", "alive", 2000),
                source_row("C", "alive", "2000.0", X1=999),
            ]
        )
        with self.assertRaisesRegex(dataset.PDDatasetError, "Doppeltes company-year"):
            dataset.load_observations(duplicate)
        valid = self.write_csv(
            [source_row("A", "alive", 2000), source_row("B", "alive", 2000)]
        )
        self.assertEqual(2, len(dataset.load_observations(valid)))

    def test_blank_control_character_or_multiline_company_is_rejected(self) -> None:
        for company in ("", "   ", "BAD\x00NAME", "BAD\nNAME", "BAD\rNAME"):
            path = self.write_csv([source_row(company, "alive", 2000)])
            with self.subTest(company=repr(company)), self.assertRaises(dataset.PDDatasetError):
                dataset.load_observations(path)


class ProvenanceGuardTests(TemporaryCSVCase):
    """Ensure release gates cannot be satisfied by a small plausible fixture."""

    def test_synthetic_file_fails_canonical_hash_gate(self) -> None:
        path = self.write_csv([source_row("C", "alive", 2000)])
        with self.assertRaisesRegex(dataset.PDDatasetError, "SHA-256"):
            dataset.load_observations(path, require_canonical_hash=True)

    def test_synthetic_file_fails_canonical_population_gate(self) -> None:
        path = self.write_csv([source_row("C", "alive", 2000)])
        with self.assertRaisesRegex(dataset.PDDatasetError, "Erwartet"):
            dataset.load_observations(path, require_canonical_counts=True)

    def test_sha256_is_deterministic_and_changes_with_bytes(self) -> None:
        first = self.write_csv([source_row("C", "alive", 2000)])
        second = self.write_csv([source_row("C", "alive", 2000, X18=19.0)])
        self.assertEqual(dataset.sha256_file(first), dataset.sha256_file(first))
        self.assertNotEqual(dataset.sha256_file(first), dataset.sha256_file(second))


@unittest.skipUnless(REAL_DATASET.is_file(), "kanonische Realdaten sind nicht lokal vorhanden")
class CanonicalRealDataTests(unittest.TestCase):
    """Pin the published file and material label/split expectations."""

    def test_canonical_file_population_labels_splits_and_audit(self) -> None:
        self.assertEqual(dataset.CANONICAL_BYTE_COUNT, REAL_DATASET.stat().st_size)
        self.assertEqual(dataset.CANONICAL_SHA256, dataset.sha256_file(REAL_DATASET))
        observations = dataset.load_observations(
            REAL_DATASET,
            require_canonical_hash=True,
            require_canonical_counts=True,
        )
        self.assertEqual(dataset.CANONICAL_ROW_COUNT, len(observations))
        self.assertEqual(
            dataset.CANONICAL_COMPANY_COUNT,
            len({row.company_name for row in observations}),
        )
        positives = [row for row in observations if row.target_bankruptcy_12m]
        self.assertEqual(dataset.CANONICAL_FAILED_COMPANY_COUNT, len(positives))
        self.assertEqual(len(positives), len({row.company_name for row in positives}))
        self.assertTrue(all(row.implied_event_year == row.fiscal_year + 1 for row in positives))
        self.assertTrue(
            all(
                tuple(row.raw_features) == dataset.RAW_FEATURE_FIELDS
                and all(math.isfinite(value) for value in row.raw_features.values())
                for row in observations
            )
        )

        splits = dataset.split_observations(observations)
        actual_split_counts = {
            name: {
                "rows": len(rows),
                "events": sum(row.target_bankruptcy_12m for row in rows),
            }
            for name, rows in splits.items()
        }
        self.assertEqual(dataset.EXPECTED_SPLIT_COUNTS, actual_split_counts)

        audit = dataset.build_audit(REAL_DATASET)
        self.assertEqual(dataset.CANONICAL_SHA256, audit["source_sha256"])
        self.assertEqual(dataset.CANONICAL_BYTE_COUNT, audit["source_bytes"])
        self.assertEqual(dataset.CANONICAL_ROW_COUNT, audit["rows"])
        self.assertEqual(dataset.CANONICAL_COMPANY_COUNT, audit["companies"])
        self.assertEqual(dataset.CANONICAL_FAILED_COMPANY_COUNT, audit["bankruptcy_events"])
        self.assertEqual(EXPECTED_REAL_EVENTS_BY_YEAR, audit["events_by_implied_year"])
        for name, expected in dataset.EXPECTED_SPLIT_COUNTS.items():
            with self.subTest(split=name):
                self.assertEqual(expected["rows"], audit["splits"][name]["rows"])
                self.assertEqual(expected["events"], audit["splits"][name]["events"])
                self.assertAlmostEqual(
                    expected["events"] / expected["rows"],
                    audit["splits"][name]["event_rate"],
                    places=15,
                )


if __name__ == "__main__":
    unittest.main()
