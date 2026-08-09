"""Expected-value, corruption, and real-data tests for pd_training_file."""

from __future__ import annotations

import contextlib
import csv
import gzip
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tenk_analyzer import paths
from tenk_analyzer.pd import dataset as pd_dataset
from tenk_analyzer.pd import training_file


REAL_DATASET = paths.RAW_PD_DIR / "american_bankruptcy_dataset.csv"


def source_row(
    company: str,
    status: str,
    year: int,
    *,
    offset: float = 0.0,
) -> dict[str, object]:
    row: dict[str, object] = {
        "company_name": company,
        "status_label": status,
        "year": float(year),
    }
    row.update(
        {
            field: float(index) + offset
            for index, field in enumerate(pd_dataset.RAW_FEATURE_FIELDS, 1)
        }
    )
    return row


class TemporaryTrainingCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source.csv"
        rows = [
            source_row("FAILED", "failed", 1999, offset=0.25),
            source_row("FAILED", "failed", 2000, offset=0.5),
            source_row("CAL", "alive", 2012, offset=1.25),
            source_row("TEST", "alive", 2015, offset=2.25),
        ]
        with self.source.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=pd_dataset.EXPECTED_HEADER,
                lineterminator="\n",
            )
            writer.writeheader()
            writer.writerows(rows)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def build(self, name: str = "training.jsonl.gz") -> Path:
        path = self.root / name
        training_file.build_training_file(
            self.source,
            path,
            require_canonical=False,
        )
        return path

    def read_lines(self, path: Path) -> list[bytes]:
        with gzip.open(path, "rb") as handle:
            return handle.readlines()

    def write_lines(
        self,
        path: Path,
        lines: list[bytes],
        *,
        mtime: int = 0,
    ) -> None:
        with path.open("wb") as raw:
            with gzip.GzipFile(
                filename="",
                mode="wb",
                compresslevel=9,
                fileobj=raw,
                mtime=mtime,
            ) as compressed:
                for line in lines:
                    compressed.write(line)

    def rewrite_records(
        self,
        path: Path,
        records: list[dict[str, object]],
        *,
        manifest_change: object = None,
    ) -> None:
        lines = self.read_lines(path)
        manifest = json.loads(lines[0])
        record_lines = [training_file._json_line(record) for record in records]
        manifest["records_sha256"] = hashlib.sha256(b"".join(record_lines)).hexdigest()
        manifest["records_uncompressed_bytes"] = sum(map(len, record_lines))
        if manifest_change is not None:
            manifest_change(manifest)
        self.write_lines(path, [training_file._json_line(manifest), *record_lines])


class BuildAndRoundTripTests(TemporaryTrainingCase):
    def test_build_is_deterministic_and_manifest_is_first(self) -> None:
        first = self.build("first.jsonl.gz")
        second = self.build("second.jsonl.gz")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        raw = first.read_bytes()
        self.assertEqual(b"\x1f\x8b\x08\x00", raw[:4])
        self.assertEqual(b"\x00\x00\x00\x00", raw[4:8])

        lines = self.read_lines(first)
        self.assertEqual(5, len(lines))
        manifest = json.loads(lines[0])
        self.assertEqual("manifest", manifest["record_type"])
        self.assertEqual(4, manifest["record_count"])
        self.assertEqual(
            sum(len(line) for line in lines[1:]),
            manifest["records_uncompressed_bytes"],
        )
        self.assertEqual(
            hashlib.sha256(b"".join(lines[1:])).hexdigest(),
            manifest["records_sha256"],
        )
        self.assertEqual(training_file.PROVENANCE, manifest["provenance"])
        self.assertEqual(training_file.SERIALIZATION, manifest["serialization"])

    def test_loader_preserves_source_order_values_labels_and_horizon(self) -> None:
        path = self.build()
        source_observations = pd_dataset.load_observations(self.source)
        manifest, loaded = training_file.load_training_file(
            path, require_canonical=False
        )
        self.assertEqual(source_observations, loaded)
        self.assertEqual(
            ["FAILED:1999", "FAILED:2000", "CAL:2012", "TEST:2015"],
            [row.observation_id for row in loaded],
        )
        records = [json.loads(line) for line in self.read_lines(path)[1:]]
        self.assertEqual([2000, 2001, 2013, 2016], [row["prediction_year"] for row in records])
        self.assertEqual([None, 2001, None, None], [row["implied_event_year"] for row in records])
        self.assertEqual(["train", "train", "calibration", "test"], [row["split"] for row in records])
        self.assertEqual(
            pd_dataset.build_audit(
                self.source,
                verify_hash=False,
                require_canonical_counts=False,
            ),
            manifest["data_audit"],
        )

    def test_verify_summary_has_expected_counts(self) -> None:
        summary = training_file.verify_training_file(
            self.build(), require_canonical=False
        )
        self.assertTrue(summary["verified"])
        self.assertEqual(4, summary["record_count"])
        self.assertEqual(3, summary["companies"])
        self.assertEqual(1, summary["events"])
        self.assertEqual({"rows": 2, "events": 1}, {
            key: summary["splits"]["train"][key] for key in ("rows", "events")
        })

    def test_existing_target_is_not_silently_overwritten_and_force_is_exact(self) -> None:
        path = self.build()
        original = path.read_bytes()
        with self.assertRaisesRegex(training_file.PDTrainingFileError, "--force"):
            training_file.build_training_file(
                self.source, path, require_canonical=False
            )
        self.assertEqual(original, path.read_bytes())
        summary = training_file.build_training_file(
            self.source, path, force=True, require_canonical=False
        )
        self.assertEqual(original, path.read_bytes())
        self.assertTrue(summary["verified"])

    def test_invalid_source_does_not_change_existing_target(self) -> None:
        path = self.root / "keep.jsonl.gz"
        path.write_bytes(b"keep-me")
        broken = self.root / "broken.csv"
        broken.write_text("wrong,header\n", encoding="utf-8")
        with self.assertRaises(training_file.PDTrainingFileError):
            training_file.build_training_file(
                broken,
                path,
                force=True,
                require_canonical=False,
            )
        self.assertEqual(b"keep-me", path.read_bytes())

    def test_failed_temp_verification_does_not_replace_existing_target(self) -> None:
        path = self.root / "keep-after-verification.jsonl.gz"
        path.write_bytes(b"keep-me-too")
        with mock.patch.object(
            training_file,
            "verify_training_file",
            side_effect=training_file.PDTrainingFileError("forced verification failure"),
        ):
            with self.assertRaisesRegex(training_file.PDTrainingFileError, "forced"):
                training_file.build_training_file(
                    self.source,
                    path,
                    force=True,
                    require_canonical=False,
                )
        self.assertEqual(b"keep-me-too", path.read_bytes())

    def test_noncanonical_fixture_is_rejected_in_canonical_mode(self) -> None:
        path = self.build()
        with self.assertRaises(training_file.PDTrainingFileError):
            training_file.load_training_file(path, require_canonical=True)


class StrictVerifierTests(TemporaryTrainingCase):
    def records(self, path: Path) -> list[dict[str, object]]:
        return [json.loads(line) for line in self.read_lines(path)[1:]]

    def assert_rejected(self, path: Path, pattern: str) -> None:
        with self.assertRaisesRegex(training_file.PDTrainingFileError, pattern):
            training_file.load_training_file(path, require_canonical=False)

    def test_internal_record_checksum_and_byte_count_are_both_checked(self) -> None:
        checksum_path = self.build("checksum.gz")
        lines = self.read_lines(checksum_path)
        manifest = json.loads(lines[0])
        manifest["records_sha256"] = "0" * 64
        self.write_lines(checksum_path, [training_file._json_line(manifest), *lines[1:]])
        self.assert_rejected(checksum_path, "records_sha256")

        byte_path = self.build("bytes.gz")
        lines = self.read_lines(byte_path)
        manifest = json.loads(lines[0])
        manifest["records_uncompressed_bytes"] += 1
        self.write_lines(byte_path, [training_file._json_line(manifest), *lines[1:]])
        self.assert_rejected(byte_path, "records_uncompressed_bytes")

    def test_wrong_split_prediction_year_id_and_bool_target_are_rejected(self) -> None:
        cases = {
            "split": (lambda record: record.__setitem__("split", "test"), "Falscher Split"),
            "prediction": (
                lambda record: record.__setitem__("prediction_year", 2007),
                "prediction_year",
            ),
            "id": (
                lambda record: record.__setitem__("observation_id", "wrong"),
                "observation_id",
            ),
            "bool": (
                lambda record: record.__setitem__("target_bankruptcy_12m", False),
                "Ganzzahl",
            ),
        }
        for name, (change, pattern) in cases.items():
            path = self.build(f"{name}.gz")
            records = self.records(path)
            change(records[0])
            self.rewrite_records(path, records)
            with self.subTest(name=name):
                self.assert_rejected(path, pattern)

    def test_duplicate_id_noncontiguous_company_and_nonincreasing_year_are_rejected(self) -> None:
        duplicate = self.build("duplicate.gz")
        records = self.records(duplicate)
        records[1] = dict(records[0])
        self.rewrite_records(duplicate, records)
        self.assert_rejected(duplicate, "Doppelte Beobachtung")

        reappears = self.build("reappears.gz")
        records = self.records(reappears)
        records[1], records[2] = records[2], records[1]
        self.rewrite_records(reappears, records)
        self.assert_rejected(reappears, "mehreren Blöcken")

        descending = self.build("descending.gz")
        records = self.records(descending)
        records[0], records[1] = records[1], records[0]
        self.rewrite_records(descending, records)
        self.assert_rejected(descending, "nicht streng aufsteigend")

    def test_positive_target_must_be_last_company_year(self) -> None:
        path = self.build()
        records = self.records(path)
        records[0]["target_bankruptcy_12m"] = 1
        records[0]["implied_event_year"] = 2000
        records[1]["target_bankruptcy_12m"] = 0
        records[1]["implied_event_year"] = None
        self.rewrite_records(path, records)
        self.assert_rejected(path, "nicht das letzte Firmenjahr")

    def test_feature_must_be_finite_float_not_integer_or_bool(self) -> None:
        for value, name in ((1, "integer"), (True, "bool")):
            path = self.build(f"{name}.gz")
            records = self.records(path)
            records[0]["X1"] = value
            self.rewrite_records(path, records)
            with self.subTest(value=value):
                self.assert_rejected(path, "Fließkommazahl")

        nan_path = self.build("nan.gz")
        lines = self.read_lines(nan_path)
        manifest = json.loads(lines[0])
        nan_line = lines[1].replace(b'"X1":1.25', b'"X1":NaN')
        record_lines = [nan_line, *lines[2:]]
        manifest["records_sha256"] = hashlib.sha256(b"".join(record_lines)).hexdigest()
        manifest["records_uncompressed_bytes"] = sum(map(len, record_lines))
        self.write_lines(nan_path, [training_file._json_line(manifest), *record_lines])
        self.assert_rejected(nan_path, "Nicht-endliche")

    def test_duplicate_json_keys_noncanonical_json_and_extra_line_are_rejected(self) -> None:
        duplicate_key = self.build("duplicate-key.gz")
        lines = self.read_lines(duplicate_key)
        altered = lines[1].replace(b"{", b'{"X1":1.25,', 1)
        record_lines = [altered, *lines[2:]]
        manifest = json.loads(lines[0])
        manifest["records_sha256"] = hashlib.sha256(b"".join(record_lines)).hexdigest()
        manifest["records_uncompressed_bytes"] = sum(map(len, record_lines))
        self.write_lines(duplicate_key, [training_file._json_line(manifest), *record_lines])
        self.assert_rejected(duplicate_key, "Doppelter JSON-Schlüssel")

        spaced = self.build("spaced.gz")
        lines = self.read_lines(spaced)
        altered = lines[1].replace(b":", b": ", 1)
        record_lines = [altered, *lines[2:]]
        manifest = json.loads(lines[0])
        manifest["records_sha256"] = hashlib.sha256(b"".join(record_lines)).hexdigest()
        manifest["records_uncompressed_bytes"] = sum(map(len, record_lines))
        self.write_lines(spaced, [training_file._json_line(manifest), *record_lines])
        self.assert_rejected(spaced, "kanonischen Serialisierung")

        extra = self.build("extra.gz")
        lines = self.read_lines(extra)
        self.write_lines(extra, [*lines, lines[-1]])
        self.assert_rejected(extra, "zusätzliche")

    def test_manifest_schema_and_recomputed_audit_are_strict(self) -> None:
        schema = self.build("schema.gz")
        lines = self.read_lines(schema)
        manifest = json.loads(lines[0])
        manifest["unexpected"] = True
        self.write_lines(schema, [training_file._json_line(manifest), *lines[1:]])
        self.assert_rejected(schema, "falsches Schema")

        audit_path = self.build("audit.gz")
        lines = self.read_lines(audit_path)
        manifest = json.loads(lines[0])
        manifest["data_audit"]["bankruptcy_events"] = 2
        self.write_lines(audit_path, [training_file._json_line(manifest), *lines[1:]])
        self.assert_rejected(audit_path, "data_audit")

        bool_path = self.build("audit-bool.gz")
        lines = self.read_lines(bool_path)
        manifest = json.loads(lines[0])
        manifest["data_audit"]["bankruptcy_events"] = True
        self.write_lines(bool_path, [training_file._json_line(manifest), *lines[1:]])
        self.assert_rejected(bool_path, "Ganzzahl")

    def test_gzip_mtime_truncation_and_trailing_data_are_rejected(self) -> None:
        mtime_path = self.build("mtime.gz")
        self.write_lines(mtime_path, self.read_lines(mtime_path), mtime=1)
        self.assert_rejected(mtime_path, "mtime=0")

        truncated = self.build("truncated.gz")
        truncated.write_bytes(truncated.read_bytes()[:-4])
        self.assert_rejected(truncated, "gzip-Container")

        trailing = self.build("trailing.gz")
        with trailing.open("ab") as handle:
            handle.write(b"not-gzip")
        self.assert_rejected(trailing, "gzip-Container")

    def test_gzip_flags_and_bounded_compressed_and_uncompressed_sizes_are_rejected(self) -> None:
        flags_path = self.build("flags.gz")
        raw = bytearray(flags_path.read_bytes())
        raw[3] = 4
        flags_path.write_bytes(raw)
        self.assert_rejected(flags_path, "Flags müssen exakt 0")

        compressed = self.build("compressed-limit.gz")
        with mock.patch.object(
            training_file, "MAX_COMPRESSED_BYTES", compressed.stat().st_size - 1
        ):
            self.assert_rejected(compressed, "Komprimierte Datei")

        uncompressed = self.build("uncompressed-limit.gz")
        with mock.patch.object(training_file, "MAX_UNCOMPRESSED_BYTES", 100):
            self.assert_rejected(uncompressed, "Sicherheitslimit")


class CLITests(TemporaryTrainingCase):
    def run_cli(self, arguments: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            return_code = training_file.main(arguments)
        return return_code, stdout.getvalue(), stderr.getvalue()

    def test_build_verify_and_summary_commands(self) -> None:
        output = self.root / "cli.jsonl.gz"
        code, stdout, stderr = self.run_cli(
            ["build", str(self.source), str(output), "--allow-noncanonical"]
        )
        self.assertEqual((0, ""), (code, stderr))
        self.assertTrue(json.loads(stdout)["verified"])

        code, stdout, stderr = self.run_cli(
            ["verify", str(output), "--allow-noncanonical"]
        )
        self.assertEqual((0, ""), (code, stderr))
        self.assertEqual(4, json.loads(stdout)["record_count"])

        code, stdout, stderr = self.run_cli(
            ["summary", str(output), "--allow-noncanonical"]
        )
        self.assertEqual((0, ""), (code, stderr))
        summary = json.loads(stdout)
        self.assertEqual(
            {"verified", "format", "format_version", "record_count", "companies", "events", "splits", "file_bytes", "file_sha256"},
            set(summary),
        )

    def test_cli_reports_controlled_error(self) -> None:
        code, stdout, stderr = self.run_cli(["verify", str(self.root / "missing.gz")])
        self.assertEqual(2, code)
        self.assertEqual("", stdout)
        self.assertIn("Fehler:", stderr)


@unittest.skipUnless(REAL_DATASET.is_file(), "kanonische Realdaten sind nicht lokal vorhanden")
class CanonicalRealDataTests(unittest.TestCase):
    def test_exact_artifact_hash_bytes_and_lossless_transport(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "bankruptcy_pd_training_v1.jsonl.gz"
            summary = training_file.build_training_file(REAL_DATASET, output)
            self.assertEqual(
                training_file.CANONICAL_TRAINING_FILE_BYTES,
                output.stat().st_size,
            )
            self.assertEqual(
                training_file.CANONICAL_TRAINING_FILE_SHA256,
                pd_dataset.sha256_file(output),
            )
            self.assertEqual(
                training_file.CANONICAL_RECORDS_SHA256,
                summary["records_sha256"],
            )
            self.assertEqual(
                training_file.CANONICAL_RECORDS_UNCOMPRESSED_BYTES,
                summary["records_uncompressed_bytes"],
            )
            manifest, transported = training_file.load_training_file(output)
            source = pd_dataset.load_observations(
                REAL_DATASET,
                require_canonical_hash=True,
                require_canonical_counts=True,
            )
            self.assertEqual(source, transported)
            self.assertEqual(
                pd_dataset.build_audit(REAL_DATASET),
                manifest["data_audit"],
            )
            self.assertEqual(
                [row.observation_id for row in source],
                [row.observation_id for row in transported],
            )
            self.assertTrue(
                all(
                    left.raw_features == right.raw_features
                    and tuple(right.raw_features) == pd_dataset.RAW_FEATURE_FIELDS
                    for left, right in zip(source, transported)
                )
            )


if __name__ == "__main__":
    unittest.main()
