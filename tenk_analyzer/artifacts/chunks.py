"""Split, verify, and reassemble large files using a checksummed manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path


FORMAT = "tenk-analyzer-file-parts-v1"
SCHEMA_VERSION = 1
DEFAULT_CHUNK_SIZE_MIB = 90
MIB = 1024 * 1024
MAX_CHUNK_SIZE_BYTES = 2 * 1024 * MIB - 1
MAX_MANIFEST_BYTES = 16 * MIB
MAX_PARTS = 1000
MAX_SOURCE_NAME_LENGTH = 220
HASH_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
SAFE_NAME_PATTERN = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,238}[A-Za-z0-9])?\Z"
)
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}
ROOT_FIELDS = {
    "schema_version",
    "format",
    "source_file",
    "source_size_bytes",
    "source_sha256",
    "chunk_size_bytes",
    "parts",
}
PART_FIELDS = {"filename", "size_bytes", "sha256"}


class ChunkError(ValueError):
    """Report an unsafe path, malformed manifest, or checksum mismatch."""


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise ChunkError(f"Doppelter JSON-Schlüssel im Manifest: {key}")
        value[key] = item
    return value


def _exact_fields(value: Mapping[str, object], expected: set[str], location: str) -> None:
    missing = sorted(expected - set(value))
    unknown = sorted(set(value) - expected)
    if missing or unknown:
        raise ChunkError(
            f"Feldschema in {location} stimmt nicht "
            f"(fehlend={missing}, unbekannt={unknown})"
        )


def _integer(
    value: object,
    location: str,
    *,
    minimum: int = 0,
    maximum: int | None = None,
) -> int:
    invalid = isinstance(value, bool) or not isinstance(value, int) or value < minimum
    if invalid or (maximum is not None and value > maximum):
        range_text = f"zwischen {minimum} und {maximum}" if maximum else f">= {minimum}"
        raise ChunkError(f"{location} muss eine Ganzzahl {range_text} sein")
    return value


def _hash(value: object, location: str) -> str:
    if not isinstance(value, str) or not HASH_PATTERN.fullmatch(value):
        raise ChunkError(f"{location} muss ein kleingeschriebener SHA-256-Hash sein")
    return value


def _safe_filename(value: object, location: str) -> str:
    if not isinstance(value, str) or not value or value in {".", ".."}:
        raise ChunkError(f"{location} muss ein einfacher Dateiname sein")
    if Path(value).name != value or "/" in value or "\\" in value or "\x00" in value:
        raise ChunkError(f"{location} darf keinen Pfad enthalten")
    if not SAFE_NAME_PATTERN.fullmatch(value):
        raise ChunkError(
            f"{location} muss ein einfacher ASCII-Dateiname für GitHub und Windows sein"
        )
    if value.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
        raise ChunkError(f"{location} ist unter Windows reserviert")
    return value


def _safe_source_filename(value: object, location: str) -> str:
    filename = _safe_filename(value, location)
    if len(filename) > MAX_SOURCE_NAME_LENGTH:
        raise ChunkError(
            f"{location} darf höchstens {MAX_SOURCE_NAME_LENGTH} Zeichen lang sein"
        )
    return filename


def _read_manifest(path: Path | str) -> dict[str, object]:
    manifest_path = Path(path)
    try:
        if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
            raise ChunkError(
                f"Manifest ist größer als {MAX_MANIFEST_BYTES} Bytes: {manifest_path}"
            )
        with manifest_path.open("r", encoding="utf-8") as handle:
            value = json.load(handle, object_pairs_hook=_reject_duplicate_keys)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ChunkError(f"Manifest kann nicht gelesen werden: {manifest_path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ChunkError("Manifest-Wurzel muss ein JSON-Objekt sein")
    _exact_fields(value, ROOT_FIELDS, "manifest")
    if (
        isinstance(value["schema_version"], bool)
        or value["schema_version"] != SCHEMA_VERSION
        or value["format"] != FORMAT
    ):
        raise ChunkError("Nicht unterstütztes Manifestformat")
    source_file = _safe_source_filename(value["source_file"], "manifest.source_file")
    source_size = _integer(value["source_size_bytes"], "manifest.source_size_bytes")
    _hash(value["source_sha256"], "manifest.source_sha256")
    chunk_size = _integer(
        value["chunk_size_bytes"],
        "manifest.chunk_size_bytes",
        minimum=1,
        maximum=MAX_CHUNK_SIZE_BYTES,
    )
    parts = value["parts"]
    if not isinstance(parts, list):
        raise ChunkError("manifest.parts muss eine Liste sein")
    expected_count = (source_size + chunk_size - 1) // chunk_size
    if expected_count > MAX_PARTS:
        raise ChunkError(f"Manifest überschreitet die Grenze von {MAX_PARTS} Teilen")
    if len(parts) != expected_count:
        raise ChunkError("Teilezahl passt nicht zu Dateigröße und Teilgröße")
    total = 0
    for index, part in enumerate(parts, start=1):
        if not isinstance(part, dict):
            raise ChunkError(f"manifest.parts[{index - 1}] muss ein Objekt sein")
        _exact_fields(part, PART_FIELDS, f"manifest.parts[{index - 1}]")
        filename = _safe_filename(
            part["filename"],
            f"manifest.parts[{index - 1}].filename",
        )
        expected_name = f"{source_file}.part{index:04d}"
        if filename != expected_name:
            raise ChunkError(f"Teil {index} heißt nicht wie erwartet: {expected_name}")
        size = _integer(
            part["size_bytes"],
            f"manifest.parts[{index - 1}].size_bytes",
            minimum=1,
            maximum=chunk_size,
        )
        expected_size = chunk_size if index < expected_count else source_size - total
        if size != expected_size:
            raise ChunkError(f"Teil {index} hat im Manifest eine unplausible Größe")
        _hash(part["sha256"], f"manifest.parts[{index - 1}].sha256")
        total += size
    if total != source_size:
        raise ChunkError("Summe der Teilgrößen stimmt nicht mit der Quelldatei überein")
    return value


def _write_json_atomic(path: Path, value: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def split_file(
    source: Path | str,
    output_directory: Path | str,
    *,
    chunk_size_bytes: int = DEFAULT_CHUNK_SIZE_MIB * MIB,
    force: bool = False,
) -> Path:
    """Stream one file into deterministic parts and return the manifest path."""
    source_path = Path(source)
    output_dir = Path(output_directory)
    if not source_path.is_file():
        raise ChunkError(f"Quelldatei fehlt: {source_path}")
    _safe_source_filename(source_path.name, "Quelldateiname")
    _integer(
        chunk_size_bytes,
        "chunk_size_bytes",
        minimum=1,
        maximum=MAX_CHUNK_SIZE_BYTES,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / f"{source_path.name}.parts.json"
    source_size = source_path.stat().st_size
    part_count = (source_size + chunk_size_bytes - 1) // chunk_size_bytes
    if part_count > MAX_PARTS:
        raise ChunkError(
            f"Mehr als {MAX_PARTS} Teile wären nötig; --chunk-size-mib erhöhen"
        )
    target_parts = [
        output_dir / f"{source_path.name}.part{index:04d}"
        for index in range(1, part_count + 1)
    ]
    existing = [path for path in [manifest_path, *target_parts] if path.exists()]
    if existing and not force:
        raise ChunkError(
            f"Zieldatei existiert bereits: {existing[0]}; nutze --force bewusst"
        )

    source_digest = hashlib.sha256()
    part_records: list[dict[str, object]] = []
    temporary_parts: list[tuple[Path, Path]] = []
    try:
        with source_path.open("rb") as source_handle:
            for index, target in enumerate(target_parts, start=1):
                part_digest = hashlib.sha256()
                written = 0
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=output_dir,
                    prefix=f".{target.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as part_handle:
                    temporary = Path(part_handle.name)
                    while written < chunk_size_bytes:
                        block = source_handle.read(min(MIB, chunk_size_bytes - written))
                        if not block:
                            break
                        part_handle.write(block)
                        written += len(block)
                        part_digest.update(block)
                        source_digest.update(block)
                    part_handle.flush()
                    os.fsync(part_handle.fileno())
                temporary_parts.append((temporary, target))
                part_records.append(
                    {
                        "filename": target.name,
                        "size_bytes": written,
                        "sha256": part_digest.hexdigest(),
                    }
                )
            if source_handle.read(1):
                raise ChunkError("Quelldatei hat sich während des Teilens vergrößert")
        if sum(int(part["size_bytes"]) for part in part_records) != source_size:
            raise ChunkError("Quelldatei hat sich während des Teilens verändert")
        for temporary, target in temporary_parts:
            temporary.replace(target)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "format": FORMAT,
            "source_file": source_path.name,
            "source_size_bytes": source_size,
            "source_sha256": source_digest.hexdigest(),
            "chunk_size_bytes": chunk_size_bytes,
            "parts": part_records,
        }
        _write_json_atomic(manifest_path, manifest)
    finally:
        for temporary, _ in temporary_parts:
            temporary.unlink(missing_ok=True)
    return manifest_path


def verify_manifest(path: Path | str) -> dict[str, object]:
    """Verify every listed part and the reconstructed whole-file checksum."""
    manifest_path = Path(path)
    manifest = _read_manifest(manifest_path)
    whole_digest = hashlib.sha256()
    checked = 0
    for part in manifest["parts"]:
        part_path = manifest_path.parent / part["filename"]
        if part_path.is_symlink():
            raise ChunkError(f"Symbolische Links sind als Teile unzulässig: {part_path.name}")
        size = 0
        digest = hashlib.sha256()
        try:
            with part_path.open("rb") as handle:
                for block in iter(lambda: handle.read(MIB), b""):
                    size += len(block)
                    digest.update(block)
                    whole_digest.update(block)
        except OSError as exc:
            raise ChunkError(f"Teil kann nicht gelesen werden: {part_path}: {exc}") from exc
        if size != part["size_bytes"] or digest.hexdigest() != part["sha256"]:
            raise ChunkError(f"Prüfsumme oder Größe stimmt nicht: {part_path.name}")
        checked += 1
    if whole_digest.hexdigest() != manifest["source_sha256"]:
        raise ChunkError("Gesamtprüfsumme der Teile stimmt nicht")
    return {
        "status": "ok",
        "source_file": manifest["source_file"],
        "source_size_bytes": manifest["source_size_bytes"],
        "source_sha256": manifest["source_sha256"],
        "parts_verified": checked,
    }


def join_file(
    manifest_path: Path | str,
    output: Path | str,
    *,
    force: bool = False,
) -> dict[str, object]:
    """Reassemble parts atomically, verifying each part and the final bytes."""
    manifest_file = Path(manifest_path)
    manifest = _read_manifest(manifest_file)
    output_path = Path(output)
    protected = {manifest_file.resolve()}
    protected.update(
        (manifest_file.parent / part["filename"]).resolve()
        for part in manifest["parts"]
    )
    if output_path.resolve() in protected:
        raise ChunkError("Ausgabedatei darf weder Manifest noch Teil überschreiben")
    if output_path.exists() and not force:
        raise ChunkError(
            f"Ausgabedatei existiert bereits: {output_path}; nutze --force bewusst"
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    total_size = 0
    whole_digest = hashlib.sha256()
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as output_handle:
            temporary = Path(output_handle.name)
            for part in manifest["parts"]:
                part_path = manifest_file.parent / part["filename"]
                if part_path.is_symlink():
                    raise ChunkError(
                        f"Symbolische Links sind als Teile unzulässig: {part_path.name}"
                    )
                part_digest = hashlib.sha256()
                part_size = 0
                try:
                    with part_path.open("rb") as part_handle:
                        for block in iter(lambda: part_handle.read(MIB), b""):
                            output_handle.write(block)
                            part_size += len(block)
                            total_size += len(block)
                            part_digest.update(block)
                            whole_digest.update(block)
                except OSError as exc:
                    raise ChunkError(
                        f"Teil kann nicht gelesen werden: {part_path}: {exc}"
                    ) from exc
                if (
                    part_size != part["size_bytes"]
                    or part_digest.hexdigest() != part["sha256"]
                ):
                    raise ChunkError(f"Prüfsumme oder Größe stimmt nicht: {part_path.name}")
            output_handle.flush()
            os.fsync(output_handle.fileno())
        if total_size != manifest["source_size_bytes"]:
            raise ChunkError("Rekonstruierte Dateigröße stimmt nicht")
        if whole_digest.hexdigest() != manifest["source_sha256"]:
            raise ChunkError("Rekonstruierte Gesamtprüfsumme stimmt nicht")
        temporary.replace(output_path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {
        "status": "ok",
        "output": str(output_path),
        "source_size_bytes": total_size,
        "source_sha256": whole_digest.hexdigest(),
    }


def _print(value: Mapping[str, object]) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n")


def _split_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Große Datei in GitHub-taugliche Teile zerlegen."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--chunk-size-mib", type=int, default=DEFAULT_CHUNK_SIZE_MIB)
    parser.add_argument("--force", action="store_true")
    return parser


def split_main(argv: Sequence[str] | None = None) -> int:
    args = _split_parser().parse_args(argv)
    try:
        manifest_path = split_file(
            args.source,
            args.output_directory,
            chunk_size_bytes=args.chunk_size_mib * MIB,
            force=args.force,
        )
        manifest = _read_manifest(manifest_path)
    except (OSError, ChunkError) as exc:
        sys.stderr.write(f"Teilen fehlgeschlagen: {exc}\n")
        return 2
    _print({"status": "ok", "manifest": str(manifest_path), **manifest})
    return 0


def _verify_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Alle Dateiteile und Hashes prüfen.")
    parser.add_argument("manifest", type=Path)
    return parser


def verify_main(argv: Sequence[str] | None = None) -> int:
    args = _verify_parser().parse_args(argv)
    try:
        result = verify_manifest(args.manifest)
    except (OSError, ChunkError) as exc:
        sys.stderr.write(f"Prüfung fehlgeschlagen: {exc}\n")
        return 2
    _print(result)
    return 0


def _join_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Geprüfte Dateiteile wieder zusammensetzen.")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--force", action="store_true")
    return parser


def join_main(argv: Sequence[str] | None = None) -> int:
    args = _join_parser().parse_args(argv)
    try:
        result = join_file(args.manifest, args.output, force=args.force)
    except (OSError, ChunkError) as exc:
        sys.stderr.write(f"Zusammenfügen fehlgeschlagen: {exc}\n")
        return 2
    _print(result)
    return 0
