"""Expected-value tests for offline SEC event and transfer artifacts."""

import argparse
import csv
import gzip
import io
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from tenk_analyzer import paths
from tenk_analyzer.sec import default_events as events


EVENT_BUNDLE = paths.SEC_EVENT_DIR
DOCUMENT_BUNDLE = paths.SEC_DOCUMENT_DIR
PORTABLE_BUNDLE = paths.PROCESSED_10K_DIR / "portable_full"

EXPECTED_EVENT_MANIFEST_SHA256 = (
    "f231d178a0c1e261295eae8e2b9c3cbdcee2d0315cbc1dfe6c8a58ef43ce2630"
)
EXPECTED_DOCUMENT_MANIFEST_SHA256 = (
    "a1785b3253f170fd3266b062bf4717feff25555ba6fc4b04da2359bbe0fd88a2"
)
EXPECTED_PORTABLE_MANIFEST_SHA256 = (
    "1ad618d28ac7913173df405a008a4e75c2c409c196b20f496d966f069e6168ff"
)


def sample_filing(**changes: str) -> events.FilingRow:
    """Return a valid modern 8-K row with optional field replacements."""
    values = {
        "accession_number": "0000001000-24-000001",
        "filing_date": "2024-01-04",
        "report_date": "2024-01-03",
        "acceptance_datetime": "2024-01-04T12:00:00.000Z",
        "form": "8-K",
        "items": "1.03, 2.04",
        "primary_document": "alpha.htm",
        "source_member": "fixture.json",
    }
    values.update(changes)
    return events.FilingRow(**values)


def csv_string_row(row: dict, fields: tuple[str, ...]) -> dict:
    """Round-trip a generated row through CSV to obtain string field values."""
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerow(row)
    buffer.seek(0)
    return next(csv.DictReader(buffer))


def columnar(rows: list[events.FilingRow]) -> dict:
    """Convert fixture filing rows to the SEC column-oriented structure."""
    mapping = {
        "accessionNumber": "accession_number",
        "filingDate": "filing_date",
        "reportDate": "report_date",
        "acceptanceDateTime": "acceptance_datetime",
        "form": "form",
        "items": "items",
        "primaryDocument": "primary_document",
    }
    return {key: [getattr(row, attribute) for row in rows] for key, attribute in mapping.items()}


def base_submission(cik: int, name: str, rows: list, files: list[dict]) -> dict:
    """Return one minimal SEC base submissions object."""
    return {
        "cik": f"{cik:010d}",
        "name": name,
        "filings": {"recent": columnar(rows), "files": files},
    }


def write_json_member(archive: ZipFile, name: str, value: dict) -> None:
    """Write one compact UTF-8 JSON fixture member."""
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    archive.writestr(name, payload)


def write_portable_fixture(root: Path) -> Path:
    """Write two source-A CIKs as a tiny portable gzip shard."""
    portable = root / "portable"
    shard_dir = portable / "shards"
    shard_dir.mkdir(parents=True)
    path = shard_dir / "A-000001.jsonl.gz"
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle:
            handle.write(b'{"cik":1000}\n{"cik":2000}\n')
    return portable


def issuer_one_rows() -> tuple[list[events.FilingRow], events.FilingRow]:
    """Return modern, irrelevant, amendment, and duplicate fixture rows."""
    modern = sample_filing()
    irrelevant = sample_filing(
        accession_number="0000001000-24-000002", form="ABS-15G", items="1.03"
    )
    amendment = sample_filing(
        accession_number="0000001000-24-000003", filing_date="2024-02-01",
        report_date="2024-01-31", form="8-K/A", items="1.03",
        primary_document="alpha-amendment.htm",
    )
    return [modern, irrelevant, amendment], modern


def issuer_two_rows() -> list[events.FilingRow]:
    """Return legacy, cutoff, and periodic coverage fixture rows."""
    legacy = sample_filing(
        accession_number="0000002000-04-000001", filing_date="2004-08-22",
        report_date="", items="3", primary_document="",
    )
    cutoff = sample_filing(
        accession_number="0000002000-04-000002", filing_date="2004-08-23",
        report_date="2004-08-22", items="3", primary_document="beta.txt",
    )
    periodic = sample_filing(
        accession_number="0000002000-25-000001", filing_date="2025-03-01",
        report_date="2024-12-31", form="10-K", items="", primary_document="beta.htm",
    )
    return [legacy, cutoff, periodic]


def write_sec_fixture(root: Path) -> Path:
    """Write a deterministic logical SEC fixture with one historical overlap."""
    path = root / "sec_submissions_2026-08-07.zip"
    rows_one, duplicate = issuer_one_rows()
    aux_name = "CIK0000001000-submissions-001.json"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        write_json_member(
            archive, "CIK0000001000.json",
            base_submission(1000, "ALPHA INC", rows_one, [{"name": aux_name}]),
        )
        write_json_member(archive, aux_name, columnar([duplicate]))
        write_json_member(
            archive, "CIK0000002000.json",
            base_submission(2000, "BETA INC", issuer_two_rows(), []),
        )
    return path


def extraction_args(root: Path, output_name: str) -> argparse.Namespace:
    """Return CLI-equivalent arguments for one synthetic extraction."""
    return argparse.Namespace(
        archive=root / "sec_submissions_2026-08-07.zip",
        portable_dir=root / "portable",
        cik_list=None,
        source_scope="A",
        output_dir=root / output_name,
        snapshot_date="2026-08-07",
        source_last_modified="fixture",
    )


def rewrite_csv(path: Path, fields: tuple[str, ...], rows: list[dict]) -> None:
    """Rewrite one isolated fixture CSV with stable formatting."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def reseal_event_bundle(bundle: Path, section: str) -> None:
    """Recompute hashes after a deliberate fixture mutation."""
    manifest_path = bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    target = bundle / manifest[section]["filename"]
    manifest[section].update(events.output_file_metadata(target))
    manifest_path.write_bytes(events.canonical_json_bytes(manifest))
    digest = events.file_sha256(manifest_path)
    (bundle / "manifest.sha256").write_text(
        f"{digest}  manifest.json\n", encoding="ascii"
    )


class EventRuleTests(unittest.TestCase):
    """Test exact item, date, and interpretation boundaries."""

    def test_exact_item_matching_and_2004_cutover(self) -> None:
        modern = sample_filing(items="1.03, 2.04, 11.03")
        self.assertEqual(("1.03", "2.04"), events.relevant_item_codes(modern, date(2024, 1, 4)))
        non_8k = sample_filing(form="ABS-15G", items="1.03")
        self.assertEqual((), events.relevant_item_codes(non_8k, date(2024, 1, 4)))
        legacy = sample_filing(form="8-K", items="3")
        self.assertEqual(("3",), events.relevant_item_codes(legacy, date(2004, 8, 22)))
        self.assertEqual((), events.relevant_item_codes(legacy, date(2004, 8, 23)))

    def test_item_splitting_never_uses_substrings(self) -> None:
        self.assertEqual(("1.03", "2.04", "11.03"), events.split_item_codes("1.03,2.04, 11.03"))
        row = sample_filing(items="11.03,12.04")
        self.assertEqual((), events.relevant_item_codes(row, date(2024, 1, 4)))

    def test_candidate_date_and_quality_expected_values(self) -> None:
        normal = sample_filing(filing_date="2024-01-04", report_date="2024-01-03")
        self.assertEqual((date(2024, 1, 3), "report_date"), events.candidate_date(normal, date(2024, 1, 4)))
        self.assertEqual(("1", "plausible_metadata_proxy"), events.report_date_diagnostics(normal, date(2024, 1, 4)))
        future = sample_filing(report_date="2024-01-05")
        self.assertEqual((date(2024, 1, 4), "filing_date_future_report_date"), events.candidate_date(future, date(2024, 1, 4)))
        self.assertEqual(("-1", "after_filing"), events.report_date_diagnostics(future, date(2024, 1, 4)))
        stale = sample_filing(filing_date="2024-01-03", report_date="2023-01-01")
        self.assertEqual(("367", "stale_over_366_days"), events.report_date_diagnostics(stale, date(2024, 1, 3)))

    def test_archive_urls_have_fixed_expected_shape(self) -> None:
        document, index = events.archive_urls(1800, "0001104659-09-013879", "a.htm")
        self.assertEqual(
            "https://www.sec.gov/Archives/edgar/data/1800/000110465909013879/a.htm",
            document,
        )
        self.assertEqual(
            "https://www.sec.gov/Archives/edgar/data/1800/000110465909013879/0001104659-09-013879-index.htm",
            index,
        )

    def test_unreviewed_candidate_cannot_silently_become_positive(self) -> None:
        source = sample_filing()
        row = events.make_candidate(1000, "ALPHA INC", source, date(2024, 1, 4), "1.03")
        csv_row = csv_string_row(row, events.CANDIDATE_FIELDS)
        self.assertEqual(("0000001000", source.accession_number, "1.03"), events.validate_candidate_row(csv_row, 2))
        csv_row["event_qualifies"] = "1"
        with self.assertRaises(events.ExtractionError):
            events.validate_candidate_row(csv_row, 2)

    def test_zip_path_traversal_is_rejected(self) -> None:
        for member in ("../escape.txt", "/absolute.txt", "documents/../escape.txt"):
            with self.subTest(member=member):
                with self.assertRaises(events.ExtractionError):
                    events.validate_zip_member(member)

    def test_nonfinite_cli_values_and_noncanonical_counts_are_rejected(self) -> None:
        for value in ("nan", "inf", "-inf", "0", "10"):
            with self.subTest(rate=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    events.request_rate(value)
        for value in ("nan", "inf", "0", "-1"):
            with self.subTest(timeout=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    events.positive_number(value)
        with self.assertRaises(events.ExtractionError):
            events.parse_nonnegative_integer("01", "fixture")

    def test_inconsistent_derived_candidate_date_is_rejected(self) -> None:
        source = sample_filing()
        row = events.make_candidate(1000, "ALPHA INC", source, date(2024, 1, 4), "1.03")
        csv_row = csv_string_row(row, events.CANDIDATE_FIELDS)
        csv_row["report_to_filing_days"] = "999"
        with self.assertRaises(events.ExtractionError):
            events.validate_candidate_row(csv_row, 2)


class SyntheticExtractionTests(unittest.TestCase):
    """Run a complete extraction and verification against a tiny SEC fixture."""

    def setUp(self) -> None:
        """Create isolated portable and SEC fixture inputs."""
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        write_portable_fixture(self.root)
        write_sec_fixture(self.root)

    def tearDown(self) -> None:
        """Remove all isolated fixture artifacts."""
        self.temporary.cleanup()

    def run_extraction(self, name: str) -> tuple[Path, dict]:
        """Extract one fixture bundle and return its parsed manifest."""
        args = extraction_args(self.root, name)
        self.assertEqual(0, events.extract_bundle(args))
        manifest_path = args.output_dir / "manifest.json"
        return args.output_dir, json.loads(manifest_path.read_text(encoding="utf-8"))

    def test_complete_fixture_counts_have_fixed_expectations(self) -> None:
        bundle, manifest = self.run_extraction("bundle-one")
        self.assertEqual(2, manifest["target_population"]["target_ciks"])
        self.assertEqual(2, manifest["target_population"]["portable_rows_scanned"])
        self.assertEqual(1, manifest["processing"]["auxiliary_members_processed"])
        self.assertEqual(6, manifest["processing"]["filings_processed"])
        self.assertEqual(1, manifest["processing"]["duplicate_filings_ignored"])
        self.assertEqual(4, manifest["candidates"]["rows"])
        self.assertEqual({"1.03": 2, "2.04": 1, "3": 1}, manifest["candidates"]["item_counts"])
        self.assertEqual(2, manifest["coverage"]["rows"])
        verify = argparse.Namespace(bundle=bundle, archive=self.root / "sec_submissions_2026-08-07.zip")
        self.assertEqual(0, events.verify_bundle(verify))

    def test_fixture_rows_preserve_separate_items_and_review_status(self) -> None:
        bundle, _ = self.run_extraction("bundle-rows")
        path = bundle / "sec_credit_event_candidates.csv"
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        keys = [(row["cik"], row["accession_number"], row["item_code"]) for row in rows]
        self.assertIn(("0000001000", "0000001000-24-000001", "1.03"), keys)
        self.assertIn(("0000001000", "0000001000-24-000001", "2.04"), keys)
        self.assertTrue(all(row["review_status"] == "unreviewed" for row in rows))
        self.assertTrue(all(row["event_qualifies"] == "" for row in rows))
        amendment = next(row for row in rows if row["form"] == "8-K/A")
        self.assertEqual("1", amendment["is_amendment"])

    def test_fixture_outputs_are_deterministic(self) -> None:
        first, first_manifest = self.run_extraction("bundle-first")
        second, second_manifest = self.run_extraction("bundle-second")
        self.assertEqual(first_manifest, second_manifest)
        for filename in ("sec_credit_event_candidates.csv", "sec_issuer_coverage.csv"):
            self.assertEqual(events.file_sha256(first / filename), events.file_sha256(second / filename))

    def test_verify_rejects_resealed_per_cik_coverage_mismatch(self) -> None:
        bundle, _ = self.run_extraction("bundle-coverage-mutation")
        path = bundle / "sec_issuer_coverage.csv"
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        rows[0]["credit_event_candidate_count"] = "2"
        rewrite_csv(path, events.COVERAGE_FIELDS, rows)
        reseal_event_bundle(bundle, "coverage")
        args = argparse.Namespace(bundle=bundle, archive=None)
        with self.assertRaises(events.ExtractionError):
            events.verify_bundle(args)

    def test_verify_rejects_resealed_candidate_date_mismatch(self) -> None:
        bundle, _ = self.run_extraction("bundle-date-mutation")
        path = bundle / "sec_credit_event_candidates.csv"
        with path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        rows[0]["event_date_basis"] = "filing_date_missing_report_date"
        rewrite_csv(path, events.CANDIDATE_FIELDS, rows)
        reseal_event_bundle(bundle, "candidates")
        args = argparse.Namespace(bundle=bundle, archive=None)
        with self.assertRaises(events.ExtractionError):
            events.verify_bundle(args)

    def test_malformed_resealed_manifest_returns_controlled_exit_two(self) -> None:
        bundle, _ = self.run_extraction("bundle-manifest-mutation")
        manifest_path = bundle / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        del manifest["candidates"]
        manifest_path.write_bytes(events.canonical_json_bytes(manifest))
        digest = events.file_sha256(manifest_path)
        (bundle / "manifest.sha256").write_text(f"{digest}  manifest.json\n", encoding="ascii")
        status = events.main(["verify", "--bundle", str(bundle), "--log-level", "ERROR"])
        self.assertEqual(2, status)


@unittest.skipUnless(EVENT_BUNDLE.is_dir(), "Projekt-Ereignisbundle nicht vorhanden")
class ProjectEventBundleExpectedValueTests(unittest.TestCase):
    """Pin the checked project event bundle to its approved expected values."""

    def test_event_bundle_manifest_and_counts(self) -> None:
        path = EVENT_BUNDLE / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(EXPECTED_EVENT_MANIFEST_SHA256, events.file_sha256(path))
        self.assertEqual(5_169, manifest["target_population"]["target_ciks"])
        self.assertEqual(1_779, manifest["candidates"]["rows"])
        self.assertEqual(810, manifest["candidates"]["unique_ciks"])
        self.assertEqual({"1.03": 336, "2.04": 1_280, "3": 163}, manifest["candidates"]["item_counts"])
        self.assertEqual(5_169, manifest["coverage"]["rows"])
        self.assertEqual(0, manifest["processing"]["base_members_missing"])

    def test_event_bundle_file_hashes_and_sizes(self) -> None:
        manifest = json.loads((EVENT_BUNDLE / "manifest.json").read_text(encoding="utf-8"))
        candidates = EVENT_BUNDLE / manifest["candidates"]["filename"]
        coverage = EVENT_BUNDLE / manifest["coverage"]["filename"]
        self.assertEqual((966_937, "4dcf36af5e688ab426530fb172b618579f9743d026b170813d4df610a2a3dfbf"), (candidates.stat().st_size, events.file_sha256(candidates)))
        self.assertEqual((1_168_765, "01c54623c2a19c44ff2a694e4b576e08aff84d8c024d33aba572bb77ae4fa7a8"), (coverage.stat().st_size, events.file_sha256(coverage)))
        args = argparse.Namespace(bundle=EVENT_BUNDLE, archive=None)
        self.assertEqual(0, events.verify_bundle(args))


@unittest.skipUnless(DOCUMENT_BUNDLE.is_dir(), "Projekt-Dokumentbundle nicht vorhanden")
class ProjectDocumentBundleExpectedValueTests(unittest.TestCase):
    """Pin every mirrored source document to the approved transfer bundle."""

    def test_document_bundle_manifest_and_counts(self) -> None:
        path = DOCUMENT_BUNDLE / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        documents = manifest["documents"]
        self.assertEqual(EXPECTED_DOCUMENT_MANIFEST_SHA256, events.file_sha256(path))
        self.assertEqual(1_673, documents["rows"])
        self.assertEqual(1_553, documents["primary_documents"])
        self.assertEqual(120, documents["full_submission_fallbacks"])
        self.assertEqual(68_901_503, documents["uncompressed_bytes"])
        self.assertEqual(12_028_221, documents["archive"]["bytes"])
        self.assertEqual("23ccf0aac5ec5069627647fd103033e80495adc5d1e165721a197f4c120f13a9", documents["archive"]["sha256"])

    def test_every_document_content_hash_matches(self) -> None:
        args = argparse.Namespace(bundle=DOCUMENT_BUNDLE, skip_content_hash=False)
        self.assertEqual(0, events.verify_document_bundle(args))


@unittest.skipUnless(PORTABLE_BUNDLE.is_dir(), "Portable MD&A-Daten nicht vorhanden")
class PortableBundleExpectedValueTests(unittest.TestCase):
    """Pin the portable A+B bundle without rehashing 1.3 GB by default."""

    def test_portable_manifest_expected_values(self) -> None:
        path = PORTABLE_BUNDLE / "manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(EXPECTED_PORTABLE_MANIFEST_SHA256, events.file_sha256(path))
        self.assertEqual(
            {"compressed_bytes": 1_326_852_706, "records": 94_967, "shards": 98, "uncompressed_bytes": 5_623_562_322},
            manifest["totals"],
        )
        sources = {item["id"]: (item["records"], item["shards"]) for item in manifest["sources"]}
        self.assertEqual({"A": (84_203, 86), "B": (10_764, 12)}, sources)

    @unittest.skipUnless(os.environ.get("FULL_DATA_TESTS") == "1", "FULL_DATA_TESTS=1 aktiviert den 1,3-GB-Volltest")
    def test_every_portable_shard_content_hash_matches(self) -> None:
        from tenk_analyzer.mda import portable as convert_data

        errors = convert_data.verify_bundle(PORTABLE_BUNDLE / "manifest.json")
        self.assertEqual([], errors)


class ReferenceFileExpectedValueTests(unittest.TestCase):
    """Check small authoritative reference files when they are present."""

    def test_reference_file_sizes_and_hashes(self) -> None:
        expected = {
            paths.AAER_REFERENCE_DIR / "aaer_mark5.csv": (
                178_477,
                "5d20d3b5a17436ce6f76010e7c00f4309e145917883e4a49da67f61de4420e49",
            ),
            paths.LM_REFERENCE_DIR / "Loughran-McDonald_MasterDictionary_1993-2025.csv": (
                6_408_841,
                "147cb24a1687ccde60363a0fa29c62be4097debcc698c01a83e51bb8a176dbb3",
            ),
        }
        for path, values in expected.items():
            filename = path.name
            if not path.exists():
                self.skipTest(f"Referenzdatei fehlt: {filename}")
            with self.subTest(filename=filename):
                self.assertEqual(values, (path.stat().st_size, events.file_sha256(path)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
