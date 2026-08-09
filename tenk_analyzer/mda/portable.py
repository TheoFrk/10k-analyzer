"""Convert raw 10-K JSON arrays into portable deterministic gzip shards."""

import argparse
import gzip
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterator, Optional

from . import config
from . import reader as data_reader


LOGGER = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
MANIFEST_HASH_NAME = "manifest.sha256"
CHECKPOINT_NAME = "checkpoint.json"
LOCK_NAME = ".convert.lock"
SHARD_DIR_NAME = "shards"
CHECKPOINT_HASH_FIELD = "checkpoint_sha256"
SERIALIZER_RULE = "strip_array_remove_one_comma_append_lf_v1"
SOURCE_KEYS = {"A": "firm_years", "B": "firm_years_labels"}
ZENODO_OBJECT_COUNTS = {"A": 84_203, "B": 10_764}


class ConversionError(ValueError):
    """Represent a safe conversion or verification failure."""


@dataclass(frozen=True)
class SourceSpec:
    """Describe one immutable source used by a conversion run."""

    source_id: str
    path: Path
    size: int
    mtime_ns: int
    md5: Optional[str]
    zenodo_verified: bool


@dataclass(frozen=True)
class RawObject:
    """Hold one validated JSON object's unchanged transport bytes."""

    payload: bytes
    line_number: int
    start_offset: int
    end_offset: int


class ShardWriter:
    """Write one independent deterministic gzip JSONL shard."""

    def __init__(
        self, output_dir: Path, source_id: str, index: int, compression_level: int
    ) -> None:
        """Open an atomic shard target.

        Args:
            output_dir: Portable bundle root directory.
            source_id: Stable source identifier A or B.
            index: One-based shard index within the source.
            compression_level: gzip compression level from zero to nine.
        Returns:
            None.
        """
        filename = f"{source_id}-{index:06d}.jsonl.gz"
        self.relative_path = Path(SHARD_DIR_NAME) / filename
        self.final_path = output_dir / self.relative_path
        self.part_path = self.final_path.with_suffix(self.final_path.suffix + ".part")
        prepare_shard_target(self.final_path, self.part_path)
        self.raw_handle = self.part_path.open("xb")
        self.gzip_handle = gzip.GzipFile(
            filename="", mode="wb", compresslevel=compression_level,
            fileobj=self.raw_handle, mtime=0,
        )
        self.uncompressed_hash = hashlib.sha256()
        self.records = 0
        self.uncompressed_bytes = 0
        self.start_offset = 0
        self.end_offset = 0
        self.start_line = 0
        self.end_line = 0

    def write(self, item: RawObject) -> None:
        """Append one unchanged JSON object and one LF separator.

        Args:
            item: Validated source object with physical offsets.
        Returns:
            None.
        """
        output_line = item.payload + b"\n"
        if self.records == 0:
            self.start_offset = item.start_offset
            self.start_line = item.line_number
        self.gzip_handle.write(output_line)
        self.uncompressed_hash.update(output_line)
        self.records += 1
        self.uncompressed_bytes += len(output_line)
        self.end_offset = item.end_offset
        self.end_line = item.line_number

    def should_close(self, target_bytes: int, maximum_records: int) -> bool:
        """Return whether the current shard reached either configured boundary.

        Args:
            target_bytes: Preferred uncompressed shard size.
            maximum_records: Hard record cap per shard.
        Returns:
            True when the shard should be committed.
        """
        return self.uncompressed_bytes >= target_bytes or self.records >= maximum_records

    def close(self, source_id: str, index: int) -> dict:
        """Publish the completed shard and return deterministic metadata.

        Args:
            source_id: Stable source identifier.
            index: One-based shard index within the source.
        Returns:
            JSON-serializable shard metadata.
        """
        self.gzip_handle.close()
        self.raw_handle.flush()
        os.fsync(self.raw_handle.fileno())
        self.raw_handle.close()
        os.replace(self.part_path, self.final_path)
        return {
            "path": self.relative_path.as_posix(),
            "source": source_id,
            "index": index,
            "records": self.records,
            "uncompressed_bytes": self.uncompressed_bytes,
            "compressed_bytes": self.final_path.stat().st_size,
            "uncompressed_sha256": self.uncompressed_hash.hexdigest(),
            "compressed_sha256": file_sha256(self.final_path),
            "input_start_offset": self.start_offset,
            "input_end_offset": self.end_offset,
            "input_start_line": self.start_line,
            "input_end_line": self.end_line,
        }

    def abort(self) -> None:
        """Close and remove an unpublished partial shard after a handled failure.

        Args:
            None.
        Returns:
            None.
        """
        try:
            self.gzip_handle.close()
        except OSError:
            pass
        try:
            self.raw_handle.close()
        except OSError:
            pass
        if self.part_path.exists():
            self.part_path.unlink()


def prepare_shard_target(final_path: Path, part_path: Path) -> None:
    """Remove only the expected orphan or partial file before rebuilding a shard.

    Args:
        final_path: Expected final path not yet committed in the checkpoint.
        part_path: Expected temporary path for the same shard.
    Returns:
        None.
    """
    for path in (final_path, part_path):
        if path.is_symlink():
            raise ConversionError(f"Unsicherer symbolischer Shard-Pfad: {path}")
        if path.exists():
            LOGGER.warning("Entferne unbestätigten Konverterrest: %s", path)
            path.unlink()


def file_sha256(path: Path) -> str:
    """Calculate a file SHA-256 with bounded memory.

    Args:
        path: File whose digest should be calculated.
    Returns:
        Lower-case hexadecimal SHA-256 digest.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        chunk = handle.read(config.CHECKSUM_CHUNK_SIZE)
        while chunk:
            digest.update(chunk)
            chunk = handle.read(config.CHECKSUM_CHUNK_SIZE)
    return digest.hexdigest()


def canonical_json_bytes(payload: dict) -> bytes:
    """Serialize JSON deterministically with one trailing LF.

    Args:
        payload: JSON-serializable mapping.
    Returns:
        Canonical UTF-8 JSON bytes.
    """
    text = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return (text + "\n").encode("utf-8")


def atomic_write_bytes(path: Path, content: bytes) -> None:
    """Publish one small metadata file through an atomic replacement.

    Args:
        path: Final metadata path.
        content: Complete file bytes.
    Returns:
        None.
    """
    temporary = path.with_suffix(path.suffix + ".tmp")
    if temporary.is_symlink():
        raise ConversionError(f"Unsicherer temporärer Metadatenpfad: {temporary}")
    if temporary.exists():
        if not temporary.is_file():
            raise ConversionError(f"Temporärer Metadatenpfad ist keine Datei: {temporary}")
        temporary.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(temporary, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        if temporary.exists() and not temporary.is_symlink():
            temporary.unlink()
        raise


def atomic_write_json(path: Path, payload: dict) -> None:
    """Publish one deterministic JSON metadata file atomically.

    Args:
        path: Final JSON path.
        payload: JSON-serializable mapping.
    Returns:
        None.
    """
    atomic_write_bytes(path, canonical_json_bytes(payload))


def checkpoint_integrity_hash(checkpoint: dict) -> str:
    """Hash checkpoint content while excluding its embedded integrity field.

    Args:
        checkpoint: Mutable resume metadata mapping.
    Returns:
        Lower-case hexadecimal SHA-256 digest.
    """
    payload = dict(checkpoint)
    payload.pop(CHECKPOINT_HASH_FIELD, None)
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def write_checkpoint(path: Path, checkpoint: dict) -> None:
    """Embed an integrity digest and atomically publish one checkpoint.

    Args:
        path: Final checkpoint path.
        checkpoint: Mutable resume metadata mapping.
    Returns:
        None.
    """
    checkpoint[CHECKPOINT_HASH_FIELD] = checkpoint_integrity_hash(checkpoint)
    atomic_write_json(path, checkpoint)


def positive_int(value: str) -> int:
    """Parse a strictly positive command-line integer.

    Args:
        value: Argument text supplied by argparse.
    Returns:
        Positive integer.
    """
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("Wert muss größer als 0 sein")
    return parsed


def compression_level(value: str) -> int:
    """Parse a gzip compression level from zero through nine.

    Args:
        value: Argument text supplied by argparse.
    Returns:
        Valid gzip compression level.
    """
    parsed = int(value)
    if parsed < 0 or parsed > 9:
        raise argparse.ArgumentTypeError("gzip-Level muss zwischen 0 und 9 liegen")
    return parsed


def add_conversion_arguments(parser: argparse.ArgumentParser) -> None:
    """Add portable conversion options to one subcommand parser.

    Args:
        parser: Parser receiving conversion options.
    Returns:
        None.
    """
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--sources", nargs="+", choices=config.SOURCE_ORDER)
    source_group.add_argument(
        "--json-only", action="store_true", help="Nur die Hauptdatei A konvertieren"
    )
    parser.add_argument(
        "--firm-years", type=Path, default=config.DEFAULT_RAW_10K_DIR / config.SOURCE_A_NAME
    )
    parser.add_argument(
        "--firm-years-labels", type=Path,
        default=config.DEFAULT_RAW_10K_DIR / config.SOURCE_B_NAME,
    )
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--target-mib", type=positive_int, default=config.PORTABLE_TARGET_MIB)
    parser.add_argument(
        "--max-records", type=positive_int, default=config.PORTABLE_MAX_RECORDS
    )
    parser.add_argument(
        "--compression-level", type=compression_level, default=config.PORTABLE_GZIP_LEVEL
    )
    parser.add_argument("--limit", type=positive_int, help="Datensätze je Quelle")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--verify-after", action="store_true")
    parser.add_argument("--skip-source-md5", action="store_true")
    parser.add_argument("--allow-custom-sources", action="store_true")
    parser.add_argument("--clear-stale-lock", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    """Build the converter and verifier command-line parser.

    Args:
        None.
    Returns:
        Configured top-level parser.
    """
    parser = argparse.ArgumentParser(
        description="10-K-JSON verlustfrei in portable gzip-JSONL-Shards konvertieren."
    )
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING"), default="INFO")
    commands = parser.add_subparsers(dest="command", required=True)
    convert_parser = commands.add_parser("convert", help="Portables Bundle erzeugen")
    add_conversion_arguments(convert_parser)
    verify_parser = commands.add_parser("verify", help="Portables Bundle vollständig prüfen")
    verify_parser.add_argument("manifest", type=Path)
    verify_parser.add_argument("--allow-sample", action="store_true")
    return parser


def normalize_sources(values: list[str]) -> tuple[str, ...]:
    """Normalize the explicit source selection to the fixed provenance order.

    Args:
        values: Source identifiers supplied on the command line.
    Returns:
        Tuple containing A alone or A followed by B.
    """
    selected = set(values)
    if len(selected) != len(values):
        raise ConversionError("Quellen dürfen nicht doppelt angegeben werden")
    if selected == {"A"}:
        return ("A",)
    if selected == {"A", "B"}:
        return config.SOURCE_ORDER
    raise ConversionError("Erlaubt sind nur --sources A oder --sources A B")


def default_output_dir(sources: tuple[str, ...], limit: Optional[int]) -> Path:
    """Choose a non-overlapping default bundle directory.

    Args:
        sources: Normalized source selection.
        limit: Optional per-source sample limit.
    Returns:
        Default portable bundle path.
    """
    if sources == ("A",):
        name = config.PORTABLE_A_ONLY_DIR_NAME
    else:
        name = config.PORTABLE_FULL_DIR_NAME
    if limit is not None:
        name += "_sample"
    return config.DEFAULT_PROCESSED_10K_DIR / name


def expected_source_values(source_id: str) -> tuple[int, str]:
    """Return the published size and MD5 for one known source.

    Args:
        source_id: Stable source identifier A or B.
    Returns:
        Expected byte size and hexadecimal MD5.
    """
    key = SOURCE_KEYS[source_id]
    _, size, expected_md5 = config.ZENODO_FILES[key]
    return size, expected_md5


def build_source_spec(
    source_id: str, path: Path, skip_md5: bool, allow_custom: bool
) -> SourceSpec:
    """Validate one source and build its conversion identity.

    Args:
        source_id: Stable source identifier A or B.
        path: Raw JSON-array path.
        skip_md5: Whether a sample run may omit the full source hash.
        allow_custom: Whether non-Zenodo source bytes are explicitly allowed.
    Returns:
        Immutable source specification.
    """
    info = data_reader.inspect_source(path)
    data_reader.validate_array_boundaries(info)
    expected_size, expected_md5 = expected_source_values(source_id)
    actual_md5 = None if skip_md5 else config.file_md5(info.path)
    size_matches = info.size == expected_size
    hash_matches = actual_md5 == expected_md5 if actual_md5 else False
    verified = size_matches and hash_matches
    if not allow_custom and not size_matches:
        raise ConversionError(f"Unerwartete Größe für Quelle {source_id}: {info.size}")
    if not allow_custom and actual_md5 is not None and not hash_matches:
        raise ConversionError(f"MD5 stimmt für Quelle {source_id} nicht")
    return SourceSpec(
        source_id, info.path, info.size, info.mtime_ns, actual_md5, verified
    )


def build_source_specs(
    args: argparse.Namespace, sources: tuple[str, ...]
) -> tuple[SourceSpec, ...]:
    """Build validated source specifications in fixed provenance order.

    Args:
        args: Parsed conversion arguments.
        sources: Normalized source identifiers.
    Returns:
        Ordered immutable source specifications.
    """
    paths = {"A": args.firm_years, "B": args.firm_years_labels}
    specs = []
    for source_id in sources:
        spec = build_source_spec(
            source_id, paths[source_id], args.skip_source_md5, args.allow_custom_sources
        )
        specs.append(spec)
    result = tuple(specs)
    validate_distinct_sources(result)
    return result


def validate_distinct_sources(specs: tuple[SourceSpec, ...]) -> None:
    """Reject an A+B bundle that points both provenances at identical input.

    Args:
        specs: Ordered source specifications.
    Returns:
        None.
    """
    paths = [spec.path for spec in specs]
    if len(set(paths)) != len(paths):
        raise ConversionError("Quelle A und B müssen verschiedene Dateien sein")
    digests = [spec.md5 for spec in specs if spec.md5 is not None]
    if len(digests) > 1 and len(set(digests)) != len(digests):
        raise ConversionError("Quelle A und B dürfen nicht dieselben Bytes enthalten")


def validate_source_unchanged(spec: SourceSpec) -> None:
    """Bind the converted bytes to the source identity captured before streaming.

    Args:
        spec: Source identity captured before conversion.
    Returns:
        None.
    """
    current = data_reader.inspect_source(spec.path)
    if current.size != spec.size or current.mtime_ns != spec.mtime_ns:
        raise ConversionError(f"Quelle {spec.source_id} wurde während des Laufs verändert")
    if spec.md5 is not None and config.file_md5(spec.path) != spec.md5:
        raise ConversionError(f"Quelle {spec.source_id} hat nach dem Lauf eine andere MD5")


def conversion_options(args: argparse.Namespace, sources: tuple[str, ...]) -> dict:
    """Return the deterministic options that define bundle bytes.

    Args:
        args: Parsed conversion arguments.
        sources: Normalized source identifiers.
    Returns:
        JSON-serializable conversion options.
    """
    return {
        "sources": list(sources),
        "target_bytes": args.target_mib * 1024 * 1024,
        "maximum_records": args.max_records,
        "compression_level": args.compression_level,
        "limit_per_source": args.limit,
        "serializer_rule": SERIALIZER_RULE,
    }


def source_public_identity(spec: SourceSpec) -> dict:
    """Return deterministic source identity fields safe for the final manifest.

    Args:
        spec: Validated source specification.
    Returns:
        JSON-serializable public identity.
    """
    source_key = SOURCE_KEYS[spec.source_id]
    expected_name, expected_size, expected_md5 = config.ZENODO_FILES[source_key]
    expected = {
        "record_id": config.ZENODO_RECORD_ID,
        "doi": config.ZENODO_DOI,
        "version": config.ZENODO_VERSION,
        "name": expected_name,
        "size": expected_size,
        "md5": expected_md5,
    }
    return {
        "id": spec.source_id,
        "name": spec.path.name,
        "size": spec.size,
        "md5": spec.md5 or "unverified",
        "checksum_algorithm": "md5",
        "zenodo_verified": spec.zenodo_verified,
        "expected_zenodo": expected,
    }


def source_resume_identity(spec: SourceSpec) -> dict:
    """Return local fields needed to reject unsafe resume attempts.

    Args:
        spec: Validated source specification.
    Returns:
        JSON-serializable local identity.
    """
    identity = source_public_identity(spec)
    identity["path"] = str(spec.path)
    identity["mtime_ns"] = spec.mtime_ns
    return identity


def conversion_fingerprint(specs: tuple[SourceSpec, ...], options: dict) -> str:
    """Hash all source and format choices that constrain resume safety.

    Args:
        specs: Ordered source specifications.
        options: Deterministic conversion options.
    Returns:
        Hexadecimal SHA-256 fingerprint.
    """
    payload = {
        "format": config.PORTABLE_FORMAT_NAME,
        "format_version": config.PORTABLE_FORMAT_VERSION,
        "converter_version": config.CONVERTER_VERSION,
        "options": options,
        "sources": [source_resume_identity(spec) for spec in specs],
    }
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def new_source_state(spec: SourceSpec) -> dict:
    """Create an empty checkpoint state for one source.

    Args:
        spec: Source being initialized.
    Returns:
        JSON-serializable mutable source state.
    """
    return {
        "id": spec.source_id,
        "next_offset": 0,
        "next_line_number": 0,
        "next_shard_index": 1,
        "records": 0,
        "uncompressed_bytes": 0,
        "compressed_bytes": 0,
        "shards": 0,
        "complete": False,
    }


def new_checkpoint(specs: tuple[SourceSpec, ...], options: dict, fingerprint: str) -> dict:
    """Create the initial durable conversion checkpoint.

    Args:
        specs: Ordered source specifications.
        options: Deterministic conversion options.
        fingerprint: Resume-safety fingerprint.
    Returns:
        JSON-serializable checkpoint mapping.
    """
    return {
        "format": config.PORTABLE_FORMAT_NAME,
        "format_version": config.PORTABLE_FORMAT_VERSION,
        "converter_version": config.CONVERTER_VERSION,
        "fingerprint": fingerprint,
        "options": options,
        "source_position": 0,
        "source_identities": [source_resume_identity(spec) for spec in specs],
        "source_states": [new_source_state(spec) for spec in specs],
        "shards": [],
    }


def load_json_file(path: Path) -> dict:
    """Read one small UTF-8 JSON metadata file.

    Args:
        path: Metadata path to load.
    Returns:
        Parsed JSON mapping.
    """
    try:
        with path.open("r", encoding="utf-8", errors="strict") as handle:
            payload = json.load(handle, parse_constant=reject_json_constant)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ConversionError(f"Metadatei ist nicht lesbar: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ConversionError(f"Metadatei enthält kein JSON-Objekt: {path}")
    return payload


def safe_bundle_path(root: Path, relative_value: str) -> Path:
    """Resolve one manifest path while preventing path traversal.

    Args:
        root: Portable bundle root.
        relative_value: POSIX path stored in metadata.
    Returns:
        Resolved path confined to the bundle root.
    """
    relative = PurePosixPath(relative_value)
    if relative.is_absolute() or ".." in relative.parts:
        raise ConversionError(f"Unsicherer relativer Manifestpfad: {relative_value}")
    candidate = (root / Path(*relative.parts)).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise ConversionError(f"Manifestpfad verlässt das Bundle: {relative_value}") from exc
    return candidate


def validate_checkpoint_shards(
    output_dir: Path, checkpoint: dict, specs: tuple[SourceSpec, ...], options: dict
) -> None:
    """Verify checkpoint structure and every already committed shard.

    Args:
        output_dir: Portable bundle root.
        checkpoint: Loaded checkpoint mapping.
        specs: Ordered source specifications for this run.
        options: Expected deterministic conversion options.
    Returns:
        None.
    """
    issues = verify_checkpoint_metadata(checkpoint, specs, options)
    if issues:
        raise ConversionError("Ungültiger Checkpoint: " + "; ".join(issues))
    shard_dir = output_dir / SHARD_DIR_NAME
    if shard_dir.is_symlink():
        raise ConversionError(f"Checkpoint-Shardordner ist ein Symlink: {shard_dir}")
    for shard in checkpoint["shards"]:
        logical_path = output_dir / Path(*PurePosixPath(shard["path"]).parts)
        if logical_path.is_symlink():
            raise ConversionError(f"Checkpoint-Shard ist ein Symlink: {logical_path}")
        path = safe_bundle_path(output_dir, shard["path"])
        if not path.is_file():
            raise ConversionError(f"Checkpoint-Shard fehlt: {path}")
        if path.stat().st_size != shard["compressed_bytes"]:
            raise ConversionError(f"Checkpoint-Shardgröße stimmt nicht: {path}")
        if file_sha256(path) != shard["compressed_sha256"]:
            raise ConversionError(f"Checkpoint-Shardhash stimmt nicht: {path}")
    source_issues = verify_checkpoint_source_slices(checkpoint, specs)
    if source_issues:
        raise ConversionError("Checkpoint passt nicht zu Quelldaten: " + "; ".join(source_issues))


def load_or_create_checkpoint(
    output_dir: Path, specs: tuple[SourceSpec, ...], options: dict,
    fingerprint: str, resume: bool,
) -> dict:
    """Load a matching checkpoint or initialize a fresh conversion.

    Args:
        output_dir: Portable bundle root.
        specs: Ordered source specifications.
        options: Deterministic conversion options.
        fingerprint: Expected resume-safety fingerprint.
        resume: Whether an existing checkpoint must be used.
    Returns:
        Mutable checkpoint mapping.
    """
    checkpoint_path = output_dir / CHECKPOINT_NAME
    if checkpoint_path.is_symlink():
        raise ConversionError(f"Checkpoint darf kein symbolischer Link sein: {checkpoint_path}")
    if not resume:
        checkpoint = new_checkpoint(specs, options, fingerprint)
        write_checkpoint(checkpoint_path, checkpoint)
        return checkpoint
    if not checkpoint_path.is_file():
        raise ConversionError("--resume verlangt eine vorhandene checkpoint.json")
    checkpoint = load_json_file(checkpoint_path)
    if checkpoint.get("fingerprint") != fingerprint:
        raise ConversionError("Checkpoint passt nicht zu Quellen oder Konverterparametern")
    validate_checkpoint_shards(output_dir, checkpoint, specs, options)
    return checkpoint


def remove_stale_file(path: Path, description: str) -> None:
    """Remove one explicitly authorized regular file or symbolic link.

    Args:
        path: Exact stale artifact path.
        description: German label used in diagnostics.
    Returns:
        None.
    """
    if not path.is_file() and not path.is_symlink():
        raise ConversionError(f"{description} ist keine entfernbare Datei: {path}")
    LOGGER.warning("Entferne ausdrücklich freigegebene %s: %s", description, path)
    path.unlink()


def clean_bootstrap_artifacts(output_dir: Path, resume: bool, clear_stale: bool) -> None:
    """Remove only authorized crash remnants before acquiring the run lock.

    Args:
        output_dir: Portable bundle root.
        resume: Whether a durable checkpoint should be retained.
        clear_stale: Whether the user authorized stale-artifact removal.
    Returns:
        None.
    """
    if not clear_stale:
        return
    lock_path = output_dir / LOCK_NAME
    if lock_path.exists() or lock_path.is_symlink():
        remove_stale_file(lock_path, "alte Sperre")
    temporary = (output_dir / CHECKPOINT_NAME).with_suffix(".json.tmp")
    checkpoint = output_dir / CHECKPOINT_NAME
    if not resume and not checkpoint.exists() and (
        temporary.exists() or temporary.is_symlink()
    ):
        remove_stale_file(temporary, "unvollständige Startmetadatei")


def prepare_output_directory(output_dir: Path, resume: bool, clear_stale: bool) -> None:
    """Create a fresh bundle root or validate a resumable existing one.

    Args:
        output_dir: Requested portable bundle root.
        resume: Whether existing checkpoint artifacts are expected.
        clear_stale: Whether a stale lock may be removed before validation.
    Returns:
        None.
    """
    if output_dir.exists() and not output_dir.is_dir():
        raise ConversionError(f"Ausgabeziel ist kein Ordner: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    clean_bootstrap_artifacts(output_dir, resume, clear_stale)
    existing = list(output_dir.iterdir())
    harmless = is_harmless_bootstrap(existing)
    if existing and not resume and not harmless:
        raise ConversionError(f"Ausgabeordner ist nicht leer: {output_dir}")


def is_harmless_bootstrap(entries: list[Path]) -> bool:
    """Recognize an empty shard directory left before the first checkpoint.

    Args:
        entries: Existing direct children of a bundle root.
    Returns:
        True when a fresh run may safely reuse the directory.
    """
    if not entries:
        return True
    if len(entries) != 1 or entries[0].name != SHARD_DIR_NAME:
        return False
    shard_dir = entries[0]
    return shard_dir.is_dir() and not shard_dir.is_symlink() and not any(shard_dir.iterdir())


def prepare_shard_directory(output_dir: Path) -> None:
    """Create or validate the bundle's confined physical shard directory.

    Args:
        output_dir: Portable bundle root.
    Returns:
        None.
    """
    shard_dir = output_dir / SHARD_DIR_NAME
    if shard_dir.is_symlink():
        raise ConversionError(f"Shardordner darf kein symbolischer Link sein: {shard_dir}")
    if shard_dir.exists() and not shard_dir.is_dir():
        raise ConversionError(f"Shardpfad ist kein Ordner: {shard_dir}")
    shard_dir.mkdir(parents=True, exist_ok=True)


def acquire_lock(output_dir: Path) -> Path:
    """Acquire an exclusive conversion lock file.

    Args:
        output_dir: Portable bundle root.
    Returns:
        Created lock path.
    """
    lock_path = output_dir / LOCK_NAME
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise ConversionError(f"Konverter-Sperre existiert bereits: {lock_path}") from exc
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(str(os.getpid()) + "\n")
    return lock_path


def release_lock(lock_path: Path) -> None:
    """Remove the lock created by the current process.

    Args:
        lock_path: Exact lock path returned by acquire_lock.
    Returns:
        None.
    """
    if lock_path.exists():
        lock_path.unlink()


def parse_transport_object(
    content: bytes, source_id: str, line_number: int, start: int, end: int
) -> RawObject:
    """Validate one raw object line without changing its JSON bytes.

    Args:
        content: Stripped physical line excluding array wrappers.
        source_id: Stable source identifier.
        line_number: Physical source line number.
        start: Inclusive source byte offset.
        end: First unread source byte offset.
    Returns:
        Validated raw object payload and offsets.
    """
    if content.endswith(b","):
        payload = content[:-1].rstrip(data_reader.BYTE_WHITESPACE)
    else:
        payload = content
    try:
        decoded = json.loads(payload, parse_constant=reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        detail = type(exc).__name__
        raise ConversionError(
            f"Ungültiges JSON source={source_id} line={line_number} bytes={start}:{end} ({detail})"
        ) from exc
    if not isinstance(decoded, dict):
        raise ConversionError(
            f"JSON ist kein Objekt source={source_id} line={line_number} bytes={start}:{end}"
        )
    return RawObject(payload, line_number, start, end)


def reject_json_constant(value: str) -> None:
    """Reject non-standard JSON constants such as NaN and Infinity.

    Args:
        value: Non-standard constant name supplied by the JSON decoder.
    Returns:
        None; this function always raises.
    """
    raise ValueError(f"Nicht standardkonstantes JSON: {value}")


def normalize_physical_content(raw_line: bytes, allow_bom: bool) -> bytes:
    """Strip physical whitespace and one optional leading UTF-8 BOM.

    Args:
        raw_line: Bytes returned by binary readline.
        allow_bom: Whether this position may contain the file BOM.
    Returns:
        Stripped physical content bytes.
    """
    content = raw_line.strip(data_reader.BYTE_WHITESPACE)
    if allow_bom and content.startswith(data_reader.UTF8_BOM):
        content = content[len(data_reader.UTF8_BOM):].strip(data_reader.BYTE_WHITESPACE)
    return content


def iter_transport_objects(
    spec: SourceSpec, start_offset: int = 0, start_line_number: int = 0
) -> Iterator[RawObject]:
    """Yield unchanged JSON object bytes from one validated array source.

    Args:
        spec: Source specification to stream.
        start_offset: First unread byte at a committed shard boundary.
        start_line_number: Number of physical lines already consumed.
    Returns:
        Iterator of validated raw objects.
    """
    info = data_reader.SourceInfo(spec.path, spec.size, spec.mtime_ns)
    data_reader.validate_resume_offset(info, start_offset)
    inside_array = start_offset > 0
    array_closed = False
    line_number = start_line_number
    with spec.path.open("rb") as handle:
        handle.seek(start_offset)
        raw_line = handle.readline()
        while raw_line:
            start = handle.tell() - len(raw_line)
            end = handle.tell()
            line_number += 1
            content = normalize_physical_content(raw_line, start == 0)
            if content:
                inside_array, array_closed, item = interpret_transport_line(
                    content, spec.source_id, line_number, start, end,
                    inside_array, array_closed,
                )
                if item is not None:
                    yield item
            raw_line = handle.readline()
    if not array_closed:
        raise ConversionError(f"Quelle {spec.source_id} endete ohne abschließendes ']'")


def interpret_transport_line(
    content: bytes, source_id: str, line_number: int, start: int, end: int,
    inside_array: bool, array_closed: bool,
) -> tuple[bool, bool, Optional[RawObject]]:
    """Apply JSON-array structure rules to one non-empty physical line.

    Args:
        content: Stripped non-empty physical line.
        source_id: Stable source identifier.
        line_number: Physical source line number.
        start: Inclusive byte offset.
        end: First unread byte offset.
        inside_array: Whether the opening wrapper was consumed.
        array_closed: Whether the closing wrapper was consumed.
    Returns:
        Updated structure flags and an optional object.
    """
    if content == b"[":
        if inside_array or array_closed:
            raise ConversionError(f"Unerwartetes '[' in {source_id}, Zeile {line_number}")
        return True, False, None
    if content == b"]":
        if not inside_array or array_closed:
            raise ConversionError(f"Unerwartetes ']' in {source_id}, Zeile {line_number}")
        return False, True, None
    if not inside_array:
        raise ConversionError(f"Inhalt außerhalb des Arrays in {source_id}, Zeile {line_number}")
    item = parse_transport_object(content, source_id, line_number, start, end)
    return inside_array, array_closed, item


def update_state_with_shard(source_state: dict, checkpoint: dict, shard: dict) -> None:
    """Apply one committed shard's metadata to in-memory checkpoint state.

    Args:
        source_state: Mutable counters for the active source.
        checkpoint: Mutable global checkpoint mapping.
        shard: Newly committed shard metadata.
    Returns:
        None.
    """
    checkpoint["shards"].append(shard)
    source_state["next_offset"] = shard["input_end_offset"]
    source_state["next_line_number"] = shard["input_end_line"]
    source_state["next_shard_index"] += 1
    source_state["records"] += shard["records"]
    source_state["uncompressed_bytes"] += shard["uncompressed_bytes"]
    source_state["compressed_bytes"] += shard["compressed_bytes"]
    source_state["shards"] += 1


def commit_shard(
    writer: ShardWriter, spec: SourceSpec, source_state: dict,
    checkpoint: dict, checkpoint_path: Path,
) -> None:
    """Publish one shard and durably advance the conversion checkpoint.

    Args:
        writer: Populated shard writer.
        spec: Active source specification.
        source_state: Mutable active-source counters.
        checkpoint: Mutable global checkpoint mapping.
        checkpoint_path: Durable checkpoint path.
    Returns:
        None.
    """
    index = source_state["next_shard_index"]
    shard = writer.close(spec.source_id, index)
    update_state_with_shard(source_state, checkpoint, shard)
    write_checkpoint(checkpoint_path, checkpoint)
    LOGGER.info(
        "Quelle %s: Shard %d, Records gesamt=%d, Input-Offset=%d",
        spec.source_id, index, source_state["records"], source_state["next_offset"],
    )


def new_shard_writer(
    output_dir: Path, spec: SourceSpec, source_state: dict, options: dict
) -> ShardWriter:
    """Open the next deterministic shard for one source.

    Args:
        output_dir: Portable bundle root.
        spec: Active source specification.
        source_state: Mutable active-source counters.
        options: Deterministic conversion options.
    Returns:
        Empty shard writer.
    """
    return ShardWriter(
        output_dir, spec.source_id, source_state["next_shard_index"],
        options["compression_level"],
    )


def resumed_source_objects(spec: SourceSpec, source_state: dict) -> Iterator[RawObject]:
    """Open a source iterator at its durable checkpoint boundary.

    Args:
        spec: Active source specification.
        source_state: Mutable active-source counters.
    Returns:
        Iterator beginning at the first uncommitted object.
    """
    return iter_transport_objects(
        spec, source_state["next_offset"], source_state["next_line_number"]
    )


def finish_source_state(source_state: dict, checkpoint: dict, path: Path, limited: bool) -> None:
    """Persist whether one source was fully consumed or deliberately limited.

    Args:
        source_state: Mutable active-source counters.
        checkpoint: Mutable global checkpoint mapping.
        path: Durable checkpoint path.
        limited: Whether the configured sample limit stopped the source.
    Returns:
        None.
    """
    source_state["complete"] = not limited
    write_checkpoint(path, checkpoint)


def convert_source(
    spec: SourceSpec, source_state: dict, checkpoint: dict, output_dir: Path,
    options: dict,
) -> None:
    """Convert one source from its last committed shard boundary.
    Args:
        spec: Active source specification.
        source_state: Mutable active-source checkpoint state.
        checkpoint: Mutable global checkpoint mapping.
        output_dir: Portable bundle root.
        options: Deterministic conversion options.
    Returns:
        None.
    """
    checkpoint_path = output_dir / CHECKPOINT_NAME
    limit = options["limit_per_source"]
    writer = None
    hit_limit = limit is not None and source_state["records"] >= limit
    if hit_limit:
        finish_source_state(source_state, checkpoint, checkpoint_path, True)
        return
    try:
        for item in resumed_source_objects(spec, source_state):
            writer = writer or new_shard_writer(output_dir, spec, source_state, options)
            writer.write(item)
            boundary = writer.should_close(options["target_bytes"], options["maximum_records"])
            hit_limit = limit is not None and source_state["records"] + writer.records >= limit
            if boundary or hit_limit:
                commit_shard(writer, spec, source_state, checkpoint, checkpoint_path)
                writer = None
            if hit_limit:
                break
        if writer is not None:
            commit_shard(writer, spec, source_state, checkpoint, checkpoint_path)
            writer = None
    except Exception:
        if writer is not None:
            writer.abort()
        raise
    finish_source_state(source_state, checkpoint, checkpoint_path, hit_limit)


def convert_all_sources(
    specs: tuple[SourceSpec, ...], checkpoint: dict, output_dir: Path, options: dict
) -> None:
    """Convert all selected sources in fixed provenance order.

    Args:
        specs: Ordered source specifications.
        checkpoint: Mutable durable conversion state.
        output_dir: Portable bundle root.
        options: Deterministic conversion options.
    Returns:
        None.
    """
    checkpoint_path = output_dir / CHECKPOINT_NAME
    position = checkpoint["source_position"]
    while position < len(specs):
        state = checkpoint["source_states"][position]
        convert_source(specs[position], state, checkpoint, output_dir, options)
        validate_source_unchanged(specs[position])
        position += 1
        checkpoint["source_position"] = position
        write_checkpoint(checkpoint_path, checkpoint)


def manifest_source(spec: SourceSpec, state: dict) -> dict:
    """Combine public source identity and final conversion counters.

    Args:
        spec: Source specification.
        state: Completed source checkpoint state.
    Returns:
        JSON-serializable manifest source mapping.
    """
    payload = source_public_identity(spec)
    payload.update(
        {
            "records": state["records"],
            "uncompressed_bytes": state["uncompressed_bytes"],
            "compressed_bytes": state["compressed_bytes"],
            "shards": state["shards"],
            "complete": state["complete"],
        }
    )
    return payload


def manifest_provenance(source_items: list[dict]) -> tuple[str, Optional[dict]]:
    """Describe whether every selected input matches the published Zenodo bytes.

    Args:
        source_items: Completed public source metadata.
    Returns:
        Dataset-origin label and optional Zenodo identity.
    """
    if not all(item["zenodo_verified"] for item in source_items):
        return "custom_or_unverified", None
    identity = {
        "record_id": config.ZENODO_RECORD_ID,
        "doi": config.ZENODO_DOI,
        "version": config.ZENODO_VERSION,
    }
    return "zenodo_17121948", identity


def manifest_totals(source_items: list[dict]) -> dict:
    """Sum all source counters for the top-level manifest totals.

    Args:
        source_items: Completed public source metadata.
    Returns:
        Aggregate record, shard, and byte counters.
    """
    fields = ("records", "shards", "uncompressed_bytes", "compressed_bytes")
    return {field: sum(item[field] for item in source_items) for field in fields}


def build_manifest(
    specs: tuple[SourceSpec, ...], checkpoint: dict, options: dict
) -> dict:
    """Build the deterministic final portable-bundle manifest.

    Args:
        specs: Ordered source specifications.
        checkpoint: Final conversion state.
        options: Deterministic conversion options.
    Returns:
        JSON-serializable final manifest.
    """
    source_items = []
    for spec, state in zip(specs, checkpoint["source_states"]):
        source_items.append(manifest_source(spec, state))
    complete = all(item["complete"] for item in source_items)
    origin, zenodo = manifest_provenance(source_items)
    return {
        "format": config.PORTABLE_FORMAT_NAME,
        "format_version": config.PORTABLE_FORMAT_VERSION,
        "converter_version": config.CONVERTER_VERSION,
        "status": "complete" if complete else "sample",
        "dataset_scope": "A_only" if len(specs) == 1 else "A_and_B",
        "bundle_contents": "converted_json_sources_only",
        "dataset_origin": origin,
        "zenodo": zenodo,
        "sample_limit_per_source": options["limit_per_source"],
        "serializer_rule": SERIALIZER_RULE,
        "gzip": {"level": options["compression_level"], "mtime": 0},
        "sharding": {
            "target_bytes": options["target_bytes"],
            "maximum_records": options["maximum_records"],
        },
        "sources": source_items,
        "shards": checkpoint["shards"],
        "totals": manifest_totals(source_items),
    }


def finalize_bundle(output_dir: Path, manifest: dict) -> Path:
    """Publish the final manifest and its detached hash atomically.

    Args:
        output_dir: Portable bundle root.
        manifest: Deterministic final manifest.
    Returns:
        Final manifest path.
    """
    manifest_path = output_dir / MANIFEST_NAME
    atomic_write_json(manifest_path, manifest)
    digest = file_sha256(manifest_path)
    hash_line = f"{digest}  {MANIFEST_NAME}\n".encode("ascii")
    atomic_write_bytes(output_dir / MANIFEST_HASH_NAME, hash_line)
    return manifest_path


def remove_completed_checkpoint(output_dir: Path) -> None:
    """Remove durable resume state only after all requested checks succeeded.

    Args:
        output_dir: Completed portable bundle root.
    Returns:
        None.
    """
    checkpoint_path = output_dir / CHECKPOINT_NAME
    if checkpoint_path.is_symlink():
        raise ConversionError(f"Checkpoint darf kein symbolischer Link sein: {checkpoint_path}")
    if checkpoint_path.exists():
        if not checkpoint_path.is_file():
            raise ConversionError(f"Checkpoint ist keine Datei: {checkpoint_path}")
        checkpoint_path.unlink()


def expected_manifest_hash(root: Path) -> str:
    """Read and validate the detached manifest SHA-256 line.

    Args:
        root: Portable bundle root.
    Returns:
        Expected hexadecimal manifest digest.
    """
    path = root / MANIFEST_HASH_NAME
    if path.is_symlink():
        raise ConversionError(f"Manifest-Hash darf kein symbolischer Link sein: {path}")
    try:
        text = path.read_text(encoding="ascii", errors="strict").strip()
    except (OSError, UnicodeError) as exc:
        raise ConversionError(f"Manifest-Hash fehlt oder ist unlesbar: {path}") from exc
    parts = text.split()
    if len(parts) != 2 or parts[1] != MANIFEST_NAME:
        raise ConversionError(f"Ungültiges Format in {path}")
    if not is_hex_digest(parts[0], 64):
        raise ConversionError(f"Ungültiges Format in {path}")
    return parts[0].lower()


def scan_gzip_shard(path: Path) -> dict:
    """Fully decompress and validate one JSONL shard with bounded memory.

    Args:
        path: gzip JSONL shard path.
    Returns:
        Observed uncompressed counts and SHA-256.
    """
    digest = hashlib.sha256()
    records = 0
    byte_count = 0
    try:
        with gzip.open(path, "rb") as handle:
            line = handle.readline()
            while line:
                if not line.endswith(b"\n"):
                    raise ConversionError(f"JSONL-Zeile ohne LF in {path}")
                payload = json.loads(line, parse_constant=reject_json_constant)
                if not isinstance(payload, dict):
                    raise ConversionError(f"JSONL-Zeile ist kein Objekt in {path}")
                digest.update(line)
                byte_count += len(line)
                records += 1
                line = handle.readline()
    except (
        OSError, EOFError, UnicodeError, json.JSONDecodeError, ValueError, RecursionError
    ) as exc:
        raise ConversionError(f"Shard ist nicht vollständig lesbar: {path}: {exc}") from exc
    return {"records": records, "bytes": byte_count, "sha256": digest.hexdigest()}


def is_integer_at_least(value: object, minimum: int) -> bool:
    """Return whether a JSON value is a non-boolean integer above a bound.

    Args:
        value: Parsed JSON value.
        minimum: Inclusive lower bound.
    Returns:
        True for a matching integer.
    """
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def is_hex_digest(value: object, length: int) -> bool:
    """Return whether a value is a hexadecimal digest of an exact length.

    Args:
        value: Parsed JSON value.
        length: Required number of hexadecimal characters.
    Returns:
        True for a syntactically valid digest.
    """
    digits = "0123456789abcdefABCDEF"
    return isinstance(value, str) and len(value) == length and all(
        character in digits for character in value
    )


def verify_integer_fields(item: dict, minima: dict[str, int], label: str) -> list[str]:
    """Validate multiple integer fields with individual lower bounds.

    Args:
        item: Parsed metadata mapping.
        minima: Field names and inclusive lower bounds.
        label: Human-readable entry label.
    Returns:
        List of malformed-field problems.
    """
    issues = []
    for field, minimum in minima.items():
        if not is_integer_at_least(item.get(field), minimum):
            issues.append(f"Ungültiges Integerfeld {label}.{field}")
    return issues


def expected_zenodo_identity(source_id: str) -> dict:
    """Build the canonical published identity for one JSON source.

    Args:
        source_id: Stable source identifier A or B.
    Returns:
        Canonical Zenodo metadata mapping.
    """
    name, size, md5 = config.ZENODO_FILES[SOURCE_KEYS[source_id]]
    return {
        "record_id": config.ZENODO_RECORD_ID,
        "doi": config.ZENODO_DOI,
        "version": config.ZENODO_VERSION,
        "name": name,
        "size": size,
        "md5": md5,
    }


def verify_source_entry(source: object, index: int) -> list[str]:
    """Validate one manifest source entry without trusting its types.

    Args:
        source: Parsed source entry.
        index: Zero-based manifest position.
    Returns:
        List of source-schema problems.
    """
    label = f"sources[{index}]"
    if not isinstance(source, dict):
        return [f"{label} ist kein JSON-Objekt"]
    issues = verify_integer_fields(source, {
        "size": 1, "records": 0, "uncompressed_bytes": 0,
        "compressed_bytes": 0, "shards": 0,
    }, label)
    source_id = source.get("id")
    if source_id not in SOURCE_KEYS:
        issues.append(f"Ungültige Quell-ID in {label}: {source_id}")
    if not isinstance(source.get("name"), str) or not source["name"]:
        issues.append(f"Ungültiger Quelldateiname in {label}")
    digest = source.get("md5")
    if digest != "unverified" and not is_hex_digest(digest, 32):
        issues.append(f"Ungültige MD5 in {label}")
    if source.get("checksum_algorithm") != "md5":
        issues.append(f"Ungültiger Prüfsummenalgorithmus in {label}")
    for field in ("zenodo_verified", "complete"):
        if not isinstance(source.get(field), bool):
            issues.append(f"Ungültiges Boolfeld {label}.{field}")
    if source_id in SOURCE_KEYS:
        expected = expected_zenodo_identity(source_id)
        if source.get("expected_zenodo") != expected:
            issues.append(f"Zenodo-Erwartungswerte stimmen nicht in {label}")
    return issues


def verify_shard_entry(shard: object, index: int) -> list[str]:
    """Validate one manifest shard entry without trusting its types.

    Args:
        shard: Parsed shard entry.
        index: Zero-based manifest position.
    Returns:
        List of shard-schema problems.
    """
    label = f"shards[{index}]"
    if not isinstance(shard, dict):
        return [f"{label} ist kein JSON-Objekt"]
    minima = {
        "index": 1, "records": 1, "uncompressed_bytes": 1,
        "compressed_bytes": 1, "input_start_offset": 0,
        "input_end_offset": 1, "input_start_line": 1, "input_end_line": 1,
    }
    issues = verify_integer_fields(shard, minima, label)
    if shard.get("source") not in SOURCE_KEYS:
        issues.append(f"Ungültige Shardquelle in {label}")
    if not isinstance(shard.get("path"), str) or not shard["path"]:
        issues.append(f"Ungültiger Shardpfad in {label}")
    for field in ("uncompressed_sha256", "compressed_sha256"):
        if not is_hex_digest(shard.get(field), 64):
            issues.append(f"Ungültiger SHA-256 in {label}.{field}")
    start = shard.get("input_start_offset")
    end = shard.get("input_end_offset")
    if is_integer_at_least(start, 0) and is_integer_at_least(end, 1) and end <= start:
        issues.append(f"Ungültiger Input-Offsetbereich in {label}")
    first_line = shard.get("input_start_line")
    last_line = shard.get("input_end_line")
    if is_integer_at_least(first_line, 1) and is_integer_at_least(last_line, 1):
        if last_line < first_line:
            issues.append(f"Ungültiger Input-Zeilenbereich in {label}")
    return issues


def verify_manifest_entries(manifest: dict) -> list[str]:
    """Validate source, shard, and total entry schemas.

    Args:
        manifest: Loaded portable manifest.
    Returns:
        List of entry-level schema problems.
    """
    issues = []
    sources = manifest.get("sources")
    shards = manifest.get("shards")
    totals = manifest.get("totals")
    if isinstance(sources, list):
        for index, source in enumerate(sources):
            issues.extend(verify_source_entry(source, index))
    if isinstance(shards, list):
        for index, shard in enumerate(shards):
            issues.extend(verify_shard_entry(shard, index))
    if isinstance(totals, dict):
        fields = {field: 0 for field in (
            "records", "shards", "uncompressed_bytes", "compressed_bytes"
        )}
        issues.extend(verify_integer_fields(totals, fields, "totals"))
    return issues


def verify_manifest_parameters(manifest: dict) -> list[str]:
    """Validate deterministic serializer, gzip, and sharding declarations.

    Args:
        manifest: Loaded portable manifest.
    Returns:
        List of parameter-level problems.
    """
    issues = []
    if manifest.get("serializer_rule") != SERIALIZER_RULE:
        issues.append("Unbekannte Serialisierungsregel")
    if manifest.get("bundle_contents") != "converted_json_sources_only":
        issues.append("Unbekannter Bundle-Inhalt")
    version = manifest.get("converter_version")
    if not isinstance(version, str) or not version:
        issues.append("Ungültige Konverterversion")
    gzip_options = manifest.get("gzip")
    if not isinstance(gzip_options, dict):
        issues.append("gzip-Parameter fehlen")
    elif not is_integer_at_least(gzip_options.get("level"), 0):
        issues.append("Ungültiges gzip-Level")
    elif gzip_options["level"] > 9:
        issues.append("Ungültige gzip-Parameter")
    elif not is_integer_at_least(gzip_options.get("mtime"), 0):
        issues.append("Ungültige gzip-Parameter")
    elif gzip_options["mtime"] != 0:
        issues.append("Ungültige gzip-Parameter")
    sharding = manifest.get("sharding")
    if not isinstance(sharding, dict):
        issues.append("Sharding-Parameter fehlen")
    else:
        minima = {"target_bytes": 1, "maximum_records": 1}
        issues.extend(verify_integer_fields(sharding, minima, "sharding"))
    limit = manifest.get("sample_limit_per_source")
    if limit is not None and not is_integer_at_least(limit, 1):
        issues.append("Ungültiges Sample-Limit")
    return issues


def verify_manifest_header(manifest: dict, allow_sample: bool) -> list[str]:
    """Validate required portable format and top-level container types.

    Args:
        manifest: Loaded portable manifest.
        allow_sample: Whether a deliberately limited sample is acceptable.
    Returns:
        List of header-level problems.
    """
    issues = []
    if manifest.get("format") != config.PORTABLE_FORMAT_NAME:
        issues.append("Unbekanntes portables Format")
    format_version = manifest.get("format_version")
    if not is_integer_at_least(format_version, 1) or (
        format_version != config.PORTABLE_FORMAT_VERSION
    ):
        issues.append("Nicht unterstützte portable Formatversion")
    status = manifest.get("status")
    if status != "complete" and not (allow_sample and status == "sample"):
        issues.append(f"Manifeststatus ist nicht freigegeben: {status}")
    if manifest.get("dataset_scope") not in ("A_only", "A_and_B"):
        issues.append(f"Unbekannter Datensatzumfang: {manifest.get('dataset_scope')}")
    for field in ("sources", "shards"):
        if not isinstance(manifest.get(field), list):
            issues.append(f"Manifestfeld ist keine Liste: {field}")
    if not isinstance(manifest.get("totals"), dict):
        issues.append("Manifestgesamtsummen fehlen")
    issues.extend(verify_manifest_parameters(manifest))
    return issues


def verify_manifest_provenance(manifest: dict) -> list[str]:
    """Bind the top-level origin claim to every source verification flag.

    Args:
        manifest: Schema-valid portable manifest.
    Returns:
        List of provenance inconsistencies.
    """
    issues = []
    origin = manifest.get("dataset_origin")
    all_verified = all(source["zenodo_verified"] for source in manifest["sources"])
    expected = {
        "record_id": config.ZENODO_RECORD_ID,
        "doi": config.ZENODO_DOI,
        "version": config.ZENODO_VERSION,
    }
    if origin == "zenodo_17121948":
        if not all_verified:
            issues.append("Zenodo-Ursprung verlangt vollständig verifizierte Quellen")
        if manifest.get("zenodo") != expected:
            issues.append("Top-Level-Zenodo-Metadaten stimmen nicht")
    elif origin == "custom_or_unverified":
        if all_verified:
            issues.append("Verifizierte Quellen sind fälschlich als custom markiert")
        if manifest.get("zenodo") is not None:
            issues.append("Custom-Bundle darf keinen verifizierten Zenodo-Claim tragen")
    else:
        issues.append(f"Unbekannter Datensatzursprung: {origin}")
    for source in manifest["sources"]:
        if source["zenodo_verified"]:
            expected_source = source["expected_zenodo"]
            if source["size"] != expected_source["size"]:
                issues.append(f"Verifizierte Quellgröße stimmt nicht: {source['id']}")
            if source["md5"] != expected_source["md5"]:
                issues.append(f"Verifizierte Quell-MD5 stimmt nicht: {source['id']}")
    return issues


def verify_source_scope(manifest: dict) -> list[str]:
    """Bind scope, source order, shard membership, and completion status.

    Args:
        manifest: Schema-valid portable manifest.
    Returns:
        List of scope inconsistencies.
    """
    issues = []
    expected_ids = ["A"] if manifest["dataset_scope"] == "A_only" else ["A", "B"]
    source_ids = [source["id"] for source in manifest["sources"]]
    if source_ids != expected_ids:
        issues.append(f"Quellen passen nicht zum Scope: {source_ids}")
    unexpected = [
        shard["source"] for shard in manifest["shards"]
        if shard["source"] not in expected_ids
    ]
    if unexpected:
        issues.append(f"Shards außerhalb des Scopes: {sorted(set(unexpected))}")
    complete_flags = [source["complete"] for source in manifest["sources"]]
    if manifest["status"] == "complete" and not all(complete_flags):
        issues.append("Komplettes Manifest enthält unvollständige Quellen")
    if manifest["status"] == "sample":
        if all(complete_flags):
            issues.append("Sample-Manifest erklärt alle Quellen als vollständig")
        if not is_integer_at_least(manifest.get("sample_limit_per_source"), 1):
            issues.append("Sample-Manifest enthält kein gültiges Limit")
    for source in manifest["sources"]:
        if source["complete"] and source["zenodo_verified"]:
            expected_records = ZENODO_OBJECT_COUNTS[source["id"]]
            if source["records"] != expected_records:
                issues.append(f"Unerwartete vollständige Recordzahl: {source['id']}")
    return issues


def verify_shard_sequence(manifest: dict) -> list[str]:
    """Check fixed source order, exact paths, and contiguous shard indices.

    Args:
        manifest: Schema-valid portable manifest.
    Returns:
        List of sequence and uniqueness problems.
    """
    issues = []
    source_ids = [source["id"] for source in manifest["sources"]]
    expected_indices = {source_id: 1 for source_id in source_ids}
    seen_paths = set()
    last_rank = -1
    for shard in manifest["shards"]:
        source = shard["source"]
        if source not in expected_indices:
            continue
        rank = source_ids.index(source)
        if rank < last_rank:
            issues.append(f"Shardquelle steht außerhalb der Reihenfolge: {source}")
        last_rank = max(last_rank, rank)
        index = shard["index"]
        if index != expected_indices[source]:
            issues.append(f"Nicht lückenloser Shardindex für {source}: {index}")
        expected_indices[source] += 1
        expected_path = f"{SHARD_DIR_NAME}/{source}-{index:06d}.jsonl.gz"
        if shard["path"] != expected_path:
            issues.append(f"Nichtkanonischer Shardpfad: {shard['path']}")
        if shard["path"] in seen_paths:
            issues.append(f"Doppelter Shardpfad: {shard['path']}")
        seen_paths.add(shard["path"])
    return issues


def sum_shard_fields(shards: list[dict]) -> dict:
    """Aggregate the four reconciled counters across selected shards.

    Args:
        shards: Schema-valid shard metadata.
    Returns:
        Aggregate counter mapping.
    """
    return {
        "records": sum(item["records"] for item in shards),
        "shards": len(shards),
        "uncompressed_bytes": sum(item["uncompressed_bytes"] for item in shards),
        "compressed_bytes": sum(item["compressed_bytes"] for item in shards),
    }


def verify_checkpoint_state_schema(state: object, index: int, source_id: str) -> list[str]:
    """Validate one resume state before its counters are reconciled.

    Args:
        state: Parsed checkpoint source state.
        index: Zero-based source position.
        source_id: Expected stable source identifier.
    Returns:
        List of state-schema problems.
    """
    label = f"source_states[{index}]"
    if not isinstance(state, dict):
        return [f"{label} ist kein JSON-Objekt"]
    minima = {
        "next_offset": 0, "next_line_number": 0, "next_shard_index": 1,
        "records": 0, "uncompressed_bytes": 0, "compressed_bytes": 0,
        "shards": 0,
    }
    issues = verify_integer_fields(state, minima, label)
    if state.get("id") != source_id:
        issues.append(f"Falsche Quell-ID in {label}")
    if not isinstance(state.get("complete"), bool):
        issues.append(f"Ungültiges Boolfeld {label}.complete")
    return issues


def reconcile_checkpoint_state(state: dict, shards: list[dict]) -> list[str]:
    """Reconcile one checkpoint state with its committed shard metadata.

    Args:
        state: Schema-valid checkpoint source state.
        shards: Schema-valid committed shards for that source.
    Returns:
        List of state-counter inconsistencies.
    """
    issues = []
    observed = sum_shard_fields(shards)
    for field, value in observed.items():
        if state[field] != value:
            issues.append(f"Checkpoint-Quellsumme stimmt nicht: {state['id']}.{field}")
    if state["next_shard_index"] != len(shards) + 1:
        issues.append(f"Falscher nächster Shardindex: {state['id']}")
    expected_offset = shards[-1]["input_end_offset"] if shards else 0
    expected_line = shards[-1]["input_end_line"] if shards else 0
    if state["next_offset"] != expected_offset:
        issues.append(f"Falscher Resume-Offset: {state['id']}")
    if state["next_line_number"] != expected_line:
        issues.append(f"Falsche Resume-Zeilennummer: {state['id']}")
    return issues


def verify_checkpoint_progress(
    states: list[dict], specs: tuple[SourceSpec, ...], position: int, options: dict
) -> list[str]:
    """Check that completed, active, and future checkpoint states are coherent.

    Args:
        states: Schema-valid source states.
        specs: Ordered source specifications.
        position: Index of the active source or source count when finished.
        options: Expected deterministic conversion options.
    Returns:
        List of progress inconsistencies.
    """
    issues = []
    limit = options["limit_per_source"]
    for index, (state, spec) in enumerate(zip(states, specs)):
        if limit is not None and state["records"] > limit:
            issues.append(f"Checkpoint überschreitet das Sample-Limit: {state['id']}")
        if limit is not None and state["complete"] and state["records"] >= limit:
            issues.append(f"Vollständige Quelle erreicht das Sample-Limit: {state['id']}")
        if index > position and state != new_source_state(spec):
            issues.append(f"Zukünftige Quelle ist bereits verändert: {state['id']}")
        if index < position and not state["complete"]:
            if limit is None or state["records"] != limit:
                issues.append(f"Verarbeitete Quelle ist unvollständig: {state['id']}")
    return issues


def verify_source_shard_slice(spec: SourceSpec, shard: dict) -> list[str]:
    """Bind one committed shard hash and endpoint back to source bytes.

    Args:
        spec: Immutable source specification.
        shard: Schema-valid committed shard metadata.
    Returns:
        List of source-slice inconsistencies.
    """
    digest = hashlib.sha256()
    byte_count = 0
    iterator = iter_transport_objects(
        spec, shard["input_start_offset"], shard["input_start_line"] - 1
    )
    last_item = None
    try:
        for _ in range(shard["records"]):
            last_item = next(iterator)
            output_line = last_item.payload + b"\n"
            digest.update(output_line)
            byte_count += len(output_line)
    except (StopIteration, ConversionError) as exc:
        return [f"Quellbereich ist nicht reproduzierbar: {spec.source_id}: {exc}"]
    finally:
        iterator.close()
    issues = []
    if digest.hexdigest() != shard["uncompressed_sha256"]:
        issues.append(f"Quellbereich-Hash stimmt nicht: {spec.source_id}")
    if byte_count != shard["uncompressed_bytes"]:
        issues.append(f"Quellbereich-Größe stimmt nicht: {spec.source_id}")
    if last_item is None or last_item.end_offset != shard["input_end_offset"]:
        issues.append(f"Quellbereich-Endoffset stimmt nicht: {spec.source_id}")
    if last_item is None or last_item.line_number != shard["input_end_line"]:
        issues.append(f"Quellbereich-Endzeile stimmt nicht: {spec.source_id}")
    return issues


def verify_completed_source_tail(spec: SourceSpec, state: dict) -> list[str]:
    """Ensure a source marked complete has no unconverted object after resume state.

    Args:
        spec: Immutable source specification.
        state: Schema-valid checkpoint source state.
    Returns:
        List containing a completion inconsistency when found.
    """
    if not state["complete"]:
        return []
    iterator = resumed_source_objects(spec, state)
    try:
        next(iterator)
    except StopIteration:
        return []
    except ConversionError as exc:
        return [f"Quellende ist nicht reproduzierbar: {spec.source_id}: {exc}"]
    finally:
        iterator.close()
    return [f"Quelle ist trotz Complete-Flag nicht vollständig: {spec.source_id}"]


def verify_checkpoint_source_slices(
    checkpoint: dict, specs: tuple[SourceSpec, ...]
) -> list[str]:
    """Validate each source's last shard and any asserted source completion.

    Args:
        checkpoint: Schema-valid checkpoint mapping.
        specs: Ordered source specifications.
    Returns:
        List of source-to-checkpoint binding problems.
    """
    issues = []
    for spec, state in zip(specs, checkpoint["source_states"]):
        shards = [
            shard for shard in checkpoint["shards"]
            if shard["source"] == spec.source_id
        ]
        if shards:
            issues.extend(verify_source_shard_slice(spec, shards[-1]))
        issues.extend(verify_completed_source_tail(spec, state))
    return issues


def verify_checkpoint_header(
    checkpoint: dict, specs: tuple[SourceSpec, ...], options: dict
) -> list[str]:
    """Validate checkpoint containers and immutable run choices.

    Args:
        checkpoint: Loaded checkpoint mapping.
        specs: Ordered source specifications.
        options: Expected deterministic conversion options.
    Returns:
        List of header and container inconsistencies.
    """
    issues = []
    stored_hash = checkpoint.get(CHECKPOINT_HASH_FIELD)
    if not is_hex_digest(stored_hash, 64):
        issues.append("Checkpoint-Integritätswert fehlt")
    elif stored_hash != checkpoint_integrity_hash(checkpoint):
        issues.append("Checkpoint-Integritätswert stimmt nicht")
    if checkpoint.get("format") != config.PORTABLE_FORMAT_NAME:
        issues.append("Falsches Checkpoint-Format")
    if checkpoint.get("format_version") != config.PORTABLE_FORMAT_VERSION:
        issues.append("Falsche Checkpoint-Formatversion")
    if checkpoint.get("converter_version") != config.CONVERTER_VERSION:
        issues.append("Falsche Checkpoint-Konverterversion")
    if checkpoint.get("options") != options:
        issues.append("Checkpoint-Optionen stimmen nicht")
    identities = [source_resume_identity(spec) for spec in specs]
    if checkpoint.get("source_identities") != identities:
        issues.append("Checkpoint-Quellidentitäten stimmen nicht")
    states = checkpoint.get("source_states")
    shards = checkpoint.get("shards")
    position = checkpoint.get("source_position")
    if not isinstance(states, list) or len(states) != len(specs):
        issues.append("Checkpoint-Quellzustände fehlen")
    if not isinstance(shards, list):
        issues.append("Checkpoint-Shardliste fehlt")
    if not is_integer_at_least(position, 0) or position > len(specs):
        issues.append("Ungültige Checkpoint-Quellposition")
    return issues


def verify_checkpoint_metadata(
    checkpoint: dict, specs: tuple[SourceSpec, ...], options: dict
) -> list[str]:
    """Validate all mutable resume metadata against immutable run choices.

    Args:
        checkpoint: Loaded checkpoint mapping.
        specs: Ordered source specifications.
        options: Expected deterministic conversion options.
    Returns:
        List of unsafe checkpoint inconsistencies.
    """
    issues = verify_checkpoint_header(checkpoint, specs, options)
    if issues:
        return issues
    states = checkpoint["source_states"]
    shards = checkpoint["shards"]
    position = checkpoint["source_position"]
    for index, (state, spec) in enumerate(zip(states, specs)):
        issues.extend(verify_checkpoint_state_schema(state, index, spec.source_id))
    for index, shard in enumerate(shards):
        issues.extend(verify_shard_entry(shard, index))
    if issues:
        return issues
    fake_manifest = {"sources": [{"id": spec.source_id} for spec in specs], "shards": shards}
    issues.extend(verify_shard_sequence(fake_manifest))
    for state in states:
        selected = [shard for shard in shards if shard["source"] == state["id"]]
        issues.extend(reconcile_checkpoint_state(state, selected))
    issues.extend(verify_checkpoint_progress(states, specs, position, options))
    return issues


def verify_manifest_totals(manifest: dict) -> list[str]:
    """Reconcile shard sums with every source and top-level total.

    Args:
        manifest: Schema-valid portable manifest.
    Returns:
        List of aggregate-count mismatches.
    """
    issues = []
    observed = sum_shard_fields(manifest["shards"])
    for field, value in observed.items():
        if manifest["totals"][field] != value:
            issues.append(f"Manifest-Gesamtsumme stimmt nicht: {field}")
    for source in manifest["sources"]:
        selected = [
            shard for shard in manifest["shards"] if shard["source"] == source["id"]
        ]
        source_observed = sum_shard_fields(selected)
        for field, value in source_observed.items():
            if source[field] != value:
                issues.append(f"Quellsumme stimmt nicht: {source['id']}.{field}")
    return issues


def verify_one_shard(root: Path, shard: dict) -> list[str]:
    """Compare one shard against all manifest integrity fields.

    Args:
        root: Portable bundle root.
        shard: Schema-valid manifest shard metadata.
    Returns:
        List of detected integrity problems.
    """
    logical_path = root / Path(*PurePosixPath(shard["path"]).parts)
    if logical_path.is_symlink():
        return [f"Shard darf kein symbolischer Link sein: {logical_path}"]
    try:
        path = safe_bundle_path(root, shard["path"])
        if not path.is_file():
            return [f"Shard fehlt: {path}"]
        issues = []
        if path.stat().st_size != shard["compressed_bytes"]:
            issues.append(f"Komprimierte Größe stimmt nicht: {path}")
        if file_sha256(path) != shard["compressed_sha256"]:
            issues.append(f"Komprimierter SHA-256 stimmt nicht: {path}")
        observed = scan_gzip_shard(path)
        comparisons = {
            "records": "records", "bytes": "uncompressed_bytes",
            "sha256": "uncompressed_sha256",
        }
        for observed_field, manifest_field in comparisons.items():
            if observed[observed_field] != shard[manifest_field]:
                issues.append(f"Shardinhalt stimmt nicht ({manifest_field}): {path}")
        return issues
    except (OSError, ConversionError) as exc:
        return [f"Ungültiger Shard {shard['path']}: {exc}"]


def find_extra_shards(root: Path, manifest: dict) -> list[str]:
    """Find final or partial shard files not authorized by the manifest.

    Args:
        root: Portable bundle root.
        manifest: Schema-valid portable manifest.
    Returns:
        List of unexpected-file problems.
    """
    shard_dir = root / SHARD_DIR_NAME
    if shard_dir.is_symlink():
        return [f"Shardordner darf kein symbolischer Link sein: {shard_dir}"]
    if not shard_dir.is_dir():
        return [f"Shardordner fehlt: {shard_dir}"]
    listed = {item["path"] for item in manifest["shards"]}
    issues = []
    for path in shard_dir.glob("*"):
        relative = path.relative_to(root).as_posix()
        if relative not in listed:
            issues.append(f"Nicht gelistete Sharddatei: {relative}")
    return issues


def verify_manifest_hash(manifest_path: Path) -> list[str]:
    """Compare a manifest with its detached SHA-256 sidecar.

    Args:
        manifest_path: Resolved final manifest path.
    Returns:
        Empty list on success, otherwise one integrity problem.
    """
    try:
        if file_sha256(manifest_path) != expected_manifest_hash(manifest_path.parent):
            return ["Manifest-SHA-256 stimmt nicht"]
    except (OSError, ConversionError) as exc:
        return [str(exc)]
    return []


def verify_bundle(manifest_path: Path, allow_sample: bool = False) -> list[str]:
    """Verify a portable bundle without changing any file.

    Args:
        manifest_path: Path to the portable manifest.
        allow_sample: Whether status sample is acceptable.
    Returns:
        List of integrity problems; empty means success.
    """
    resolved = config.normalize_path(manifest_path)
    root = resolved.parent
    manifest = load_json_file(resolved)
    issues = verify_manifest_header(manifest, allow_sample)
    issues.extend(verify_manifest_entries(manifest))
    issues.extend(verify_manifest_hash(resolved))
    if issues:
        return issues
    issues.extend(verify_source_scope(manifest))
    issues.extend(verify_manifest_provenance(manifest))
    issues.extend(verify_shard_sequence(manifest))
    if issues:
        return issues
    issues.extend(find_extra_shards(root, manifest))
    for shard in manifest["shards"]:
        issues.extend(verify_one_shard(root, shard))
    issues.extend(verify_manifest_totals(manifest))
    return issues


def validate_conversion_arguments(args: argparse.Namespace) -> tuple[str, ...]:
    """Validate cross-option constraints before any output mutation.

    Args:
        args: Parsed conversion arguments.
    Returns:
        Normalized source selection.
    """
    sources = ("A",) if args.json_only else normalize_sources(args.sources)
    if args.skip_source_md5 and args.limit is None:
        raise ConversionError("--skip-source-md5 ist nur für einen --limit-Test erlaubt")
    return sources


def run_conversion(args: argparse.Namespace) -> int:
    """Create, finalize, and optionally verify one portable bundle.

    Args:
        args: Parsed conversion command arguments.
    Returns:
        Process exit code; zero means conversion and requested checks passed.
    """
    sources = validate_conversion_arguments(args)
    requested_output = args.output_dir or default_output_dir(sources, args.limit)
    if requested_output.is_symlink():
        raise ConversionError(f"Ausgabeordner darf kein symbolischer Link sein: {requested_output}")
    output_dir = config.normalize_path(requested_output)
    specs = build_source_specs(args, sources)
    options = conversion_options(args, sources)
    fingerprint = conversion_fingerprint(specs, options)
    prepare_output_directory(output_dir, args.resume, args.clear_stale_lock)
    lock_path = acquire_lock(output_dir)
    started = time.perf_counter()
    issues = []
    try:
        checkpoint = load_or_create_checkpoint(
            output_dir, specs, options, fingerprint, args.resume
        )
        prepare_shard_directory(output_dir)
        convert_all_sources(specs, checkpoint, output_dir, options)
        manifest = build_manifest(specs, checkpoint, options)
        manifest_path = finalize_bundle(output_dir, manifest)
        if args.verify_after:
            issues = verify_bundle(manifest_path, allow_sample=args.limit is not None)
        if not issues:
            remove_completed_checkpoint(output_dir)
    finally:
        release_lock(lock_path)
    elapsed = time.perf_counter() - started
    LOGGER.info("Konvertierung abgeschlossen in %.1f Sekunden: %s", elapsed, manifest_path)
    for issue in issues:
        LOGGER.error("Bundle-Prüfung: %s", issue)
    return 1 if issues else 0


def run_verification(args: argparse.Namespace) -> int:
    """Run the standalone read-only bundle verification command.

    Args:
        args: Parsed verification command arguments.
    Returns:
        Zero when every manifest and shard check passes.
    """
    issues = verify_bundle(args.manifest, args.allow_sample)
    for issue in issues:
        LOGGER.error("Bundle-Prüfung: %s", issue)
    if issues:
        return 1
    LOGGER.info("Bundle vollständig verifiziert: %s", args.manifest)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    """Run the selected converter subcommand with safe fatal-error handling.

    Args:
        argv: Optional command-line arguments for tests or embedding.
    Returns:
        Process exit code: zero success, one integrity failure, two fatal setup failure.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level), format="%(levelname)s %(message)s"
    )
    try:
        if args.command == "convert":
            return run_conversion(args)
        return run_verification(args)
    except (OSError, ConversionError, KeyError, TypeError, ValueError) as exc:
        LOGGER.error("Konverter abgebrochen: %s", exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
