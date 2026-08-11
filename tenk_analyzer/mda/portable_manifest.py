"""Portable bundle manifest construction and schema-level validation."""

from pathlib import Path
from typing import Optional

from . import config
from .portable_core import (
    CHECKPOINT_NAME,
    MANIFEST_HASH_NAME,
    MANIFEST_NAME,
    SERIALIZER_RULE,
    SHARD_DIR_NAME,
    SOURCE_KEYS,
    ZENODO_OBJECT_COUNTS,
    ConversionError,
    SourceSpec,
    atomic_write_bytes,
    atomic_write_json,
    file_sha256,
    source_public_identity,
)


def manifest_source(spec: SourceSpec, state: dict) -> dict:
    """Combine public source identity and final conversion counters."""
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
    """Describe whether every selected input matches the published Zenodo bytes."""
    if not all(item["zenodo_verified"] for item in source_items):
        return "custom_or_unverified", None
    identity = {
        "record_id": config.ZENODO_RECORD_ID,
        "doi": config.ZENODO_DOI,
        "version": config.ZENODO_VERSION,
    }
    return "zenodo_17121948", identity


def manifest_totals(source_items: list[dict]) -> dict:
    """Sum all source counters for top-level manifest totals."""
    fields = ("records", "shards", "uncompressed_bytes", "compressed_bytes")
    return {field: sum(item[field] for item in source_items) for field in fields}


def build_manifest(
    specs: tuple[SourceSpec, ...], checkpoint: dict, options: dict
) -> dict:
    """Build the deterministic final portable-bundle manifest."""
    source_items = [
        manifest_source(spec, state)
        for spec, state in zip(specs, checkpoint["source_states"])
    ]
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
    """Publish the final manifest and its detached hash atomically."""
    manifest_path = output_dir / MANIFEST_NAME
    atomic_write_json(manifest_path, manifest)
    digest = file_sha256(manifest_path)
    hash_line = f"{digest}  {MANIFEST_NAME}\n".encode("ascii")
    atomic_write_bytes(output_dir / MANIFEST_HASH_NAME, hash_line)
    return manifest_path


def remove_completed_checkpoint(output_dir: Path) -> None:
    """Remove durable resume state only after requested checks succeeded."""
    checkpoint_path = output_dir / CHECKPOINT_NAME
    if checkpoint_path.is_symlink():
        raise ConversionError(f"Checkpoint darf kein symbolischer Link sein: {checkpoint_path}")
    if checkpoint_path.exists():
        if not checkpoint_path.is_file():
            raise ConversionError(f"Checkpoint ist keine Datei: {checkpoint_path}")
        checkpoint_path.unlink()


def is_integer_at_least(value: object, minimum: int) -> bool:
    """Return whether a JSON value is a non-boolean integer above a bound."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def is_hex_digest(value: object, length: int) -> bool:
    """Return whether a value is a hexadecimal digest of an exact length."""
    digits = "0123456789abcdefABCDEF"
    return isinstance(value, str) and len(value) == length and all(
        character in digits for character in value
    )


def verify_integer_fields(item: dict, minima: dict[str, int], label: str) -> list[str]:
    """Validate multiple integer fields with individual lower bounds."""
    issues = []
    for field, minimum in minima.items():
        if not is_integer_at_least(item.get(field), minimum):
            issues.append(f"Ungültiges Integerfeld {label}.{field}")
    return issues


def expected_zenodo_identity(source_id: str) -> dict:
    """Build the canonical published identity for one JSON source."""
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
    """Validate one manifest source entry without trusting its types."""
    label = f"sources[{index}]"
    if not isinstance(source, dict):
        return [f"{label} ist kein JSON-Objekt"]
    issues = verify_integer_fields(
        source,
        {
            "size": 1,
            "records": 0,
            "uncompressed_bytes": 0,
            "compressed_bytes": 0,
            "shards": 0,
        },
        label,
    )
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
    """Validate one manifest shard entry without trusting its types."""
    label = f"shards[{index}]"
    if not isinstance(shard, dict):
        return [f"{label} ist kein JSON-Objekt"]
    minima = {
        "index": 1,
        "records": 1,
        "uncompressed_bytes": 1,
        "compressed_bytes": 1,
        "input_start_offset": 0,
        "input_end_offset": 1,
        "input_start_line": 1,
        "input_end_line": 1,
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
    """Validate source, shard, and total entry schemas."""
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
        fields = {
            field: 0
            for field in ("records", "shards", "uncompressed_bytes", "compressed_bytes")
        }
        issues.extend(verify_integer_fields(totals, fields, "totals"))
    return issues


def verify_manifest_parameters(manifest: dict) -> list[str]:
    """Validate deterministic serializer, gzip, and sharding declarations."""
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
        issues.extend(
            verify_integer_fields(
                sharding, {"target_bytes": 1, "maximum_records": 1}, "sharding"
            )
        )
    limit = manifest.get("sample_limit_per_source")
    if limit is not None and not is_integer_at_least(limit, 1):
        issues.append("Ungültiges Sample-Limit")
    return issues


def verify_manifest_header(manifest: dict, allow_sample: bool) -> list[str]:
    """Validate required portable format and top-level container types."""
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
    """Bind the top-level origin claim to every source verification flag."""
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
    """Bind scope, source order, shard membership, and completion status."""
    issues = []
    expected_ids = ["A"] if manifest["dataset_scope"] == "A_only" else ["A", "B"]
    source_ids = [source["id"] for source in manifest["sources"]]
    if source_ids != expected_ids:
        issues.append(f"Quellen passen nicht zum Scope: {source_ids}")
    unexpected = [
        shard["source"]
        for shard in manifest["shards"]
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
    """Check fixed source order, exact paths, and contiguous shard indices."""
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
    """Aggregate reconciled counters across selected shards."""
    return {
        "records": sum(item["records"] for item in shards),
        "shards": len(shards),
        "uncompressed_bytes": sum(item["uncompressed_bytes"] for item in shards),
        "compressed_bytes": sum(item["compressed_bytes"] for item in shards),
    }


__all__ = (
    "build_manifest",
    "expected_zenodo_identity",
    "finalize_bundle",
    "is_hex_digest",
    "is_integer_at_least",
    "manifest_provenance",
    "manifest_source",
    "manifest_totals",
    "remove_completed_checkpoint",
    "sum_shard_fields",
    "verify_integer_fields",
    "verify_manifest_entries",
    "verify_manifest_header",
    "verify_manifest_parameters",
    "verify_manifest_provenance",
    "verify_shard_entry",
    "verify_shard_sequence",
    "verify_source_entry",
    "verify_source_scope",
)
