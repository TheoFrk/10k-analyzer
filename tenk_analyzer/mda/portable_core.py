"""Shared types, constants, identities, and metadata I/O for portable bundles."""

import argparse
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional

from . import config
from . import reader as data_reader


LOGGER = logging.getLogger("tenk_analyzer.mda.portable")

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


def file_sha256(path: Path) -> str:
    """Calculate a file SHA-256 with bounded memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        chunk = handle.read(config.CHECKSUM_CHUNK_SIZE)
        while chunk:
            digest.update(chunk)
            chunk = handle.read(config.CHECKSUM_CHUNK_SIZE)
    return digest.hexdigest()


def canonical_json_bytes(payload: dict) -> bytes:
    """Serialize JSON deterministically with one trailing LF."""
    text = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def atomic_write_bytes(path: Path, content: bytes) -> None:
    """Publish one small metadata file through an atomic replacement."""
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
    """Publish one deterministic JSON metadata file atomically."""
    atomic_write_bytes(path, canonical_json_bytes(payload))


def checkpoint_integrity_hash(checkpoint: dict) -> str:
    """Hash checkpoint content while excluding its embedded integrity field."""
    payload = dict(checkpoint)
    payload.pop(CHECKPOINT_HASH_FIELD, None)
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def write_checkpoint(path: Path, checkpoint: dict) -> None:
    """Embed an integrity digest and atomically publish one checkpoint."""
    checkpoint[CHECKPOINT_HASH_FIELD] = checkpoint_integrity_hash(checkpoint)
    atomic_write_json(path, checkpoint)


def reject_json_constant(value: str) -> None:
    """Reject non-standard JSON constants such as NaN and Infinity."""
    raise ValueError(f"Nicht standardkonstantes JSON: {value}")


def load_json_file(path: Path) -> dict:
    """Read one small UTF-8 JSON metadata file."""
    try:
        with path.open("r", encoding="utf-8", errors="strict") as handle:
            payload = json.load(handle, parse_constant=reject_json_constant)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ConversionError(f"Metadatei ist nicht lesbar: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ConversionError(f"Metadatei enthält kein JSON-Objekt: {path}")
    return payload


def safe_bundle_path(root: Path, relative_value: str) -> Path:
    """Resolve one manifest path while preventing path traversal."""
    relative = PurePosixPath(relative_value)
    if relative.is_absolute() or ".." in relative.parts:
        raise ConversionError(f"Unsicherer relativer Manifestpfad: {relative_value}")
    candidate = (root / Path(*relative.parts)).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise ConversionError(f"Manifestpfad verlässt das Bundle: {relative_value}") from exc
    return candidate


def expected_source_values(source_id: str) -> tuple[int, str]:
    """Return the published size and MD5 for one known source."""
    key = SOURCE_KEYS[source_id]
    _, size, expected_md5 = config.ZENODO_FILES[key]
    return size, expected_md5


def build_source_spec(
    source_id: str, path: Path, skip_md5: bool, allow_custom: bool
) -> SourceSpec:
    """Validate one source and build its conversion identity."""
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
    """Build validated source specifications in fixed provenance order."""
    paths = {"A": args.firm_years, "B": args.firm_years_labels}
    specs = []
    for source_id in sources:
        specs.append(
            build_source_spec(
                source_id,
                paths[source_id],
                args.skip_source_md5,
                args.allow_custom_sources,
            )
        )
    result = tuple(specs)
    validate_distinct_sources(result)
    return result


def validate_distinct_sources(specs: tuple[SourceSpec, ...]) -> None:
    """Reject an A+B bundle that points both provenances at identical input."""
    paths = [spec.path for spec in specs]
    if len(set(paths)) != len(paths):
        raise ConversionError("Quelle A und B müssen verschiedene Dateien sein")
    digests = [spec.md5 for spec in specs if spec.md5 is not None]
    if len(digests) > 1 and len(set(digests)) != len(digests):
        raise ConversionError("Quelle A und B dürfen nicht dieselben Bytes enthalten")


def validate_source_unchanged(spec: SourceSpec) -> None:
    """Bind converted bytes to the source identity captured before streaming."""
    current = data_reader.inspect_source(spec.path)
    if current.size != spec.size or current.mtime_ns != spec.mtime_ns:
        raise ConversionError(f"Quelle {spec.source_id} wurde während des Laufs verändert")
    if spec.md5 is not None and config.file_md5(spec.path) != spec.md5:
        raise ConversionError(f"Quelle {spec.source_id} hat nach dem Lauf eine andere MD5")


def conversion_options(args: argparse.Namespace, sources: tuple[str, ...]) -> dict:
    """Return deterministic options that define bundle bytes."""
    return {
        "sources": list(sources),
        "target_bytes": args.target_mib * 1024 * 1024,
        "maximum_records": args.max_records,
        "compression_level": args.compression_level,
        "limit_per_source": args.limit,
        "serializer_rule": SERIALIZER_RULE,
    }


def source_public_identity(spec: SourceSpec) -> dict:
    """Return deterministic source identity fields safe for the final manifest."""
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
    """Return local fields needed to reject unsafe resume attempts."""
    identity = source_public_identity(spec)
    identity["path"] = str(spec.path)
    identity["mtime_ns"] = spec.mtime_ns
    return identity


def conversion_fingerprint(specs: tuple[SourceSpec, ...], options: dict) -> str:
    """Hash all source and format choices that constrain resume safety."""
    payload = {
        "format": config.PORTABLE_FORMAT_NAME,
        "format_version": config.PORTABLE_FORMAT_VERSION,
        "converter_version": config.CONVERTER_VERSION,
        "options": options,
        "sources": [source_resume_identity(spec) for spec in specs],
    }
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def new_source_state(spec: SourceSpec) -> dict:
    """Create an empty checkpoint state for one source."""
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


def new_checkpoint(
    specs: tuple[SourceSpec, ...], options: dict, fingerprint: str
) -> dict:
    """Create the initial durable conversion checkpoint."""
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


__all__ = (
    "CHECKPOINT_HASH_FIELD",
    "CHECKPOINT_NAME",
    "ConversionError",
    "LOCK_NAME",
    "LOGGER",
    "MANIFEST_HASH_NAME",
    "MANIFEST_NAME",
    "RawObject",
    "SERIALIZER_RULE",
    "SHARD_DIR_NAME",
    "SOURCE_KEYS",
    "SourceSpec",
    "ZENODO_OBJECT_COUNTS",
    "atomic_write_bytes",
    "atomic_write_json",
    "build_source_spec",
    "build_source_specs",
    "canonical_json_bytes",
    "checkpoint_integrity_hash",
    "conversion_fingerprint",
    "conversion_options",
    "expected_source_values",
    "file_sha256",
    "load_json_file",
    "new_checkpoint",
    "new_source_state",
    "reject_json_constant",
    "safe_bundle_path",
    "source_public_identity",
    "source_resume_identity",
    "validate_distinct_sources",
    "validate_source_unchanged",
    "write_checkpoint",
)
