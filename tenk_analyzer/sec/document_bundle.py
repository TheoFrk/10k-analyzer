"""Download and package the SEC source documents behind event candidates."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import time
from dataclasses import replace
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .event_extraction import output_file_metadata, write_csv
from .event_schema import (
    DOCUMENT_ARCHIVE_NAME,
    DOCUMENT_CHECKPOINT_NAME,
    DOCUMENT_FORMAT_NAME,
    DOCUMENT_INDEX_FIELDS,
    DOCUMENT_INDEX_NAME,
    DOCUMENT_PROGRESS_INTERVAL,
    DOCUMENT_RUN_STATE_NAME,
    DOWNLOAD_CHUNK_SIZE,
    EXTRACTOR_VERSION,
    LOGGER,
    MAX_DOCUMENT_BYTES,
    RETRYABLE_HTTP_STATUS,
    SCHEMA_VERSION,
    DocumentDownloadError,
    DocumentRequest,
    ExtractionError,
    RateLimiter,
    canonical_json_bytes,
    file_sha256,
    normalize_cik,
)
from .event_validation import (
    read_manifest,
    required_mapping,
    validate_candidates,
    validate_manifest_hash,
    validate_output_metadata,
)


def candidate_rows_for_documents(bundle_dir: Path) -> tuple[list[dict], dict]:
    """Return fully verified candidate rows and their source manifest."""
    validate_manifest_hash(bundle_dir)
    manifest = read_manifest(bundle_dir)
    candidate_meta = required_mapping(manifest, "candidates", "manifest")
    path = validate_output_metadata(bundle_dir, candidate_meta)
    validate_candidates(path, candidate_meta)
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return rows, manifest


def full_submission_url(cik: int, accession: str) -> str:
    """Return the SEC full-submission text URL for a metadata fallback."""
    compact = accession.replace("-", "")
    return (
        f"https://www.sec.gov/Archives/edgar/data/{cik}/{compact}/"
        f"{accession}.txt"
    )


def document_member(cik: str, accession: str, filename: str) -> str:
    """Build and validate one deterministic archive member path."""
    safe_name = PurePosixPath(filename).name
    if not safe_name or safe_name != filename:
        raise ExtractionError(f"Unsicherer Dokumentname: {filename!r}")
    member = f"documents/{cik}/{accession.replace('-', '')}/{safe_name}"
    validate_zip_member(member)
    return member


def validate_zip_member(member: str) -> None:
    """Reject absolute or traversing document archive paths."""
    path = PurePosixPath(member)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise ExtractionError(f"Unsicherer ZIP-Pfad: {member!r}")
    if path.as_posix() != member:
        raise ExtractionError(f"Nicht-kanonischer ZIP-Pfad: {member!r}")


def request_from_group(group: list[dict]) -> DocumentRequest:
    """Collapse multiple item rows from one accession into one source request."""
    first = group[0]
    cik_int = normalize_cik(first["cik"], "Dokumentanforderung")
    primary_name = first["primary_document"]
    primary_url = first["primary_document_url"]
    fallback_url = full_submission_url(cik_int, first["accession_number"])
    fallback_name = first["accession_number"] + ".txt"
    if primary_url:
        source_url = primary_url
        kind = "primary_document"
        filename = primary_name
    else:
        source_url = fallback_url
        kind = "full_submission_fallback"
        filename = fallback_name
    item_order = {"1.03": 0, "2.04": 1, "3": 2}
    items = tuple(sorted({row["item_code"] for row in group}, key=item_order.__getitem__))
    return DocumentRequest(
        cik=f"{cik_int:010d}", entity_name=first["entity_name"],
        accession_number=first["accession_number"], filing_date=first["filing_date"],
        item_codes=items, document_kind=kind, source_url=source_url,
        zip_member=document_member(f"{cik_int:010d}", first["accession_number"], filename),
        fallback_url=fallback_url if primary_url else "",
        fallback_zip_member=(
            document_member(f"{cik_int:010d}", first["accession_number"], fallback_name)
            if primary_url else ""
        ),
    )


def build_document_requests(rows: list[dict]) -> list[DocumentRequest]:
    """Create one deterministic download request per unique filing accession."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        key = (row["cik"], row["accession_number"])
        groups.setdefault(key, []).append(row)
    requests = []
    for key, group in groups.items():
        stable = ("entity_name", "filing_date", "primary_document", "primary_document_url")
        if any(any(row[field] != group[0][field] for field in stable) for row in group[1:]):
            raise ExtractionError(f"Widersprüchliche Dokumentmetadaten für {key}")
        requests.append(request_from_group(group))
    requests.sort(key=lambda item: (item.cik, item.filing_date, item.accession_number))
    if len({item.zip_member for item in requests}) != len(requests):
        raise ExtractionError("Doppelte ZIP-Member in Dokumentanforderungen")
    return requests


def document_key(request: DocumentRequest) -> str:
    """Return the stable checkpoint identity for one request."""
    return f"{request.cik}/{request.accession_number}"


def document_source_identity(bundle_dir: Path, manifest: dict) -> dict:
    """Bind a resumable download run to one immutable candidate bundle."""
    manifest_path = bundle_dir / "manifest.json"
    candidate_meta = required_mapping(manifest, "candidates", "manifest")
    source_meta = required_mapping(manifest, "source", "manifest")
    return {
        "candidate_bundle": bundle_dir.name,
        "candidate_manifest_sha256": file_sha256(manifest_path),
        "candidate_csv_sha256": candidate_meta.get("sha256"),
        "source_snapshot_date": source_meta.get("snapshot_date"),
    }


def prepare_document_work(output_dir: Path, resume: bool, identity: dict) -> Path:
    """Create or validate a resumable document staging directory."""
    if output_dir.exists() or output_dir.is_symlink():
        raise ExtractionError(f"Dokument-Bundle existiert bereits: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    work_dir = output_dir.with_name(output_dir.name + ".part")
    state_path = work_dir / DOCUMENT_RUN_STATE_NAME
    if work_dir.exists():
        if not resume or work_dir.is_symlink():
            raise ExtractionError(f"Unvollständiger Dokumentlauf existiert: {work_dir}; --resume nutzen")
        try:
            existing = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ExtractionError("Download-Status für Resume ist ungültig") from exc
        if existing != identity:
            raise ExtractionError("Resume-Quelle stimmt nicht mit dem Kandidaten-Bundle überein")
        return work_dir
    work_dir.mkdir()
    (work_dir / "staging").mkdir()
    state_path.write_bytes(canonical_json_bytes(identity))
    return work_dir


def staging_path(work_dir: Path, member: str) -> Path:
    """Map one validated ZIP member to its private staging path."""
    validate_zip_member(member)
    root = work_dir / "staging"
    path = root.joinpath(*PurePosixPath(member).parts)
    if root.resolve() not in path.resolve().parents:
        raise ExtractionError(f"Staging-Pfad verlässt das Arbeitsverzeichnis: {member}")
    return path


def fallback_request(request: DocumentRequest) -> Optional[DocumentRequest]:
    """Return the full-submission fallback for a primary-document request."""
    if not request.fallback_url or not request.fallback_zip_member:
        return None
    return replace(
        request,
        document_kind="full_submission_after_primary_404",
        source_url=request.fallback_url,
        zip_member=request.fallback_zip_member,
        fallback_url="",
        fallback_zip_member="",
    )


def allowed_request_variants(request: DocumentRequest) -> list[DocumentRequest]:
    """Return primary and permitted full-submission checkpoint variants."""
    fallback = fallback_request(request)
    return [request] + ([fallback] if fallback else [])


def validate_checkpoint_record(record: dict, request: DocumentRequest, work_dir: Path) -> None:
    """Validate one completed checkpoint and its staged file."""
    if record.get("download_status") != "downloaded":
        raise ExtractionError(f"Ungültiger Checkpoint-Status für {document_key(request)}")
    variants = allowed_request_variants(request)
    matches = any(
        record.get("zip_member") == item.zip_member
        and record.get("source_url") == item.source_url
        and record.get("document_kind") == item.document_kind
        for item in variants
    )
    if not matches:
        raise ExtractionError(f"Checkpoint passt nicht zu {document_key(request)}")
    path = staging_path(work_dir, str(record["zip_member"]))
    if not path.is_file() or path.is_symlink():
        raise ExtractionError(f"Checkpoint-Datei fehlt: {path}")
    if path.stat().st_size != record.get("bytes") or file_sha256(path) != record.get("sha256"):
        raise ExtractionError(f"Checkpoint-Datei ist verändert: {path}")


def load_download_checkpoint(
    work_dir: Path, requests: list[DocumentRequest]
) -> dict[str, dict]:
    """Load and fully validate completed document downloads for resume."""
    path = work_dir / DOCUMENT_CHECKPOINT_NAME
    if not path.exists():
        return {}
    request_map = {document_key(item): item for item in requests}
    records = {}
    with path.open("r", encoding="utf-8", errors="strict") as handle:
        for line_number, line in enumerate(handle, 1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ExtractionError(f"Ungültiger Download-Checkpoint in Zeile {line_number}") from exc
            key = str(record.get("key") or "")
            if key not in request_map or key in records:
                raise ExtractionError(f"Unbekannter oder doppelter Checkpoint-Schlüssel: {key!r}")
            validate_checkpoint_record(record, request_map[key], work_dir)
            records[key] = record
    return records


def stream_response_body(response: object, part_path: Path) -> tuple[int, str]:
    """Stream one bounded HTTP response to disk and return size and SHA-256."""
    digest = hashlib.sha256()
    size = 0
    with part_path.open("xb") as handle:
        while True:
            chunk = response.read(DOWNLOAD_CHUNK_SIZE)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_DOCUMENT_BYTES:
                raise ExtractionError(f"SEC-Dokument überschreitet {MAX_DOCUMENT_BYTES} Bytes")
            handle.write(chunk)
            digest.update(chunk)
        handle.flush()
        os.fsync(handle.fileno())
    if size == 0:
        raise ExtractionError("SEC-Dokument ist leer")
    return size, digest.hexdigest()


def checkpoint_record(
    request: DocumentRequest, status: int, content_type: str, size: int, digest: str
) -> dict:
    """Build one successful resumable download record."""
    return {
        "key": document_key(request),
        "schema_version": SCHEMA_VERSION,
        "cik": request.cik,
        "entity_name": request.entity_name,
        "accession_number": request.accession_number,
        "filing_date": request.filing_date,
        "item_codes": "|".join(request.item_codes),
        "document_kind": request.document_kind,
        "source_url": request.source_url,
        "zip_member": request.zip_member,
        "http_status": status,
        "content_type": content_type,
        "bytes": size,
        "sha256": digest,
        "download_status": "downloaded",
    }


def download_once(
    request: DocumentRequest, target: Path, user_agent: str, timeout: float
) -> dict:
    """Download one SEC source document atomically."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = target.with_name(target.name + ".download")
    if part_path.exists() and not part_path.is_symlink():
        part_path.unlink()
    headers = {"User-Agent": user_agent, "Accept-Encoding": "identity"}
    http_request = Request(request.source_url, headers=headers)
    try:
        with urlopen(http_request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            if status != 200:
                raise ExtractionError(f"Unerwarteter HTTP-Status {status}")
            declared = response.headers.get("Content-Length")
            if declared and int(declared) > MAX_DOCUMENT_BYTES:
                raise ExtractionError(f"SEC-Dokument laut Header zu groß: {declared} Bytes")
            size, digest = stream_response_body(response, part_path)
            content_type = str(response.headers.get("Content-Type") or "").split(";", 1)[0]
        os.replace(part_path, target)
        return checkpoint_record(request, status, content_type, size, digest)
    except BaseException:
        if part_path.exists() and not part_path.is_symlink():
            part_path.unlink()
        raise


def retry_wait_seconds(attempt: int, error: BaseException) -> float:
    """Return a bounded retry delay, honoring a short Retry-After header."""
    if isinstance(error, HTTPError):
        value = error.headers.get("Retry-After")
        if value and str(value).isdigit():
            return min(float(value), 60.0)
    return min(float(2 ** attempt), 30.0)


def download_source_with_retries(
    request: DocumentRequest, work_dir: Path, args: argparse.Namespace, limiter: RateLimiter
) -> dict:
    """Download one source with bounded retries for transient network failures."""
    target = staging_path(work_dir, request.zip_member)
    last_error: Optional[BaseException] = None
    for attempt in range(1, args.retries + 1):
        limiter.wait()
        try:
            return download_once(request, target, args.user_agent, args.timeout)
        except HTTPError as exc:
            last_error = exc
            if exc.code not in RETRYABLE_HTTP_STATUS or attempt == args.retries:
                break
        except (URLError, TimeoutError) as exc:
            last_error = exc
            if attempt == args.retries:
                break
        delay = retry_wait_seconds(attempt, last_error)
        LOGGER.warning("Temporärer SEC-Fehler für %s; neuer Versuch in %.1fs", document_key(request), delay)
        time.sleep(delay)
    status = last_error.code if isinstance(last_error, HTTPError) else None
    raise DocumentDownloadError(
        f"Download fehlgeschlagen für {document_key(request)}: {last_error}", status=status
    )


def download_with_retries(
    request: DocumentRequest, work_dir: Path, args: argparse.Namespace, limiter: RateLimiter
) -> dict:
    """Use a full-submission fallback only when a primary document is absent."""
    try:
        return download_source_with_retries(request, work_dir, args, limiter)
    except DocumentDownloadError as exc:
        fallback = fallback_request(request)
        if exc.status != 404 or fallback is None:
            raise
        LOGGER.warning("Primärdokument fehlt; vollständige Submission wird genutzt: %s", document_key(request))
        return download_source_with_retries(fallback, work_dir, args, limiter)


def append_checkpoint(handle: object, record: dict, force_sync: bool) -> None:
    """Append one canonical checkpoint record and optionally force it to disk."""
    handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    handle.flush()
    if force_sync:
        os.fsync(handle.fileno())


def run_document_downloads(
    work_dir: Path, requests: list[DocumentRequest], records: dict, args: argparse.Namespace
) -> dict:
    """Download every missing source and durably checkpoint progress."""
    checkpoint_path = work_dir / DOCUMENT_CHECKPOINT_NAME
    limiter = RateLimiter(1.0 / args.requests_per_second)
    with checkpoint_path.open("a", encoding="utf-8", newline="") as handle:
        for index, request in enumerate(requests, 1):
            key = document_key(request)
            if key in records:
                continue
            record = download_with_retries(request, work_dir, args, limiter)
            records[key] = record
            append_checkpoint(handle, record, index % 10 == 0)
            if len(records) % DOCUMENT_PROGRESS_INTERVAL == 0:
                size = sum(item["bytes"] for item in records.values())
                LOGGER.info("SEC-Dokumente: %s/%s, %.1f MiB", len(records), len(requests), size / 2**20)
        handle.flush()
        os.fsync(handle.fileno())
    if len(records) != len(requests):
        raise ExtractionError("Nicht alle Dokumentanforderungen wurden abgeschlossen")
    return records


def deterministic_zip_info(member: str) -> ZipInfo:
    """Return stable ZIP metadata independent of download time and platform."""
    validate_zip_member(member)
    info = ZipInfo(member, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    info.flag_bits |= 0x800
    return info


def package_documents(work_dir: Path, records: list[dict]) -> Path:
    """Compress staged sources into one deterministic portable ZIP."""
    final_path = work_dir / DOCUMENT_ARCHIVE_NAME
    part_path = final_path.with_name(final_path.name + ".part")
    for path in (final_path, part_path):
        if path.exists() and not path.is_symlink():
            path.unlink()
    with ZipFile(part_path, "x", compression=ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
        for record in sorted(records, key=lambda item: item["zip_member"]):
            source = staging_path(work_dir, record["zip_member"])
            info = deterministic_zip_info(record["zip_member"])
            with source.open("rb") as input_handle, archive.open(info, "w", force_zip64=True) as output_handle:
                shutil.copyfileobj(input_handle, output_handle, DOWNLOAD_CHUNK_SIZE)
    os.replace(part_path, final_path)
    with ZipFile(final_path) as archive:
        failure = archive.testzip()
    if failure:
        raise ExtractionError(f"CRC-Fehler im Dokument-ZIP: {failure}")
    return final_path


def document_index_row(record: dict) -> dict:
    """Remove checkpoint-only fields for the portable CSV index."""
    return {field: record[field] for field in DOCUMENT_INDEX_FIELDS}


def document_tree_sha256(records: Iterable[dict]) -> str:
    """Hash the ordered mapping from ZIP paths to uncompressed source bytes."""
    digest = hashlib.sha256()
    for record in sorted(records, key=lambda item: item["zip_member"]):
        line = f"{record['sha256']}  {record['zip_member']}\n".encode("utf-8")
        digest.update(line)
    return digest.hexdigest()


def document_manifest(
    identity: dict, args: argparse.Namespace, records: list[dict], work_dir: Path
) -> dict:
    """Build the portable document bundle manifest."""
    index_path = work_dir / DOCUMENT_INDEX_NAME
    archive_path = work_dir / DOCUMENT_ARCHIVE_NAME
    return {
        "format": DOCUMENT_FORMAT_NAME,
        "schema_version": SCHEMA_VERSION,
        "extractor_version": EXTRACTOR_VERSION,
        "source_candidate_bundle": identity,
        "retrieval": {
            "source_host": "www.sec.gov",
            "completed_date": date.today().isoformat(),
            "requests_per_second": args.requests_per_second,
            "user_agent": args.user_agent,
        },
        "documents": {
            "rows": len(records),
            "primary_documents": sum(item["document_kind"] == "primary_document" for item in records),
            "full_submission_fallbacks": sum(
                item["document_kind"].startswith("full_submission") for item in records
            ),
            "metadata_missing_fallbacks": sum(
                item["document_kind"] == "full_submission_fallback" for item in records
            ),
            "primary_404_fallbacks": sum(
                item["document_kind"] == "full_submission_after_primary_404" for item in records
            ),
            "uncompressed_bytes": sum(item["bytes"] for item in records),
            "tree_sha256": document_tree_sha256(records),
            "index": output_file_metadata(index_path),
            "archive": output_file_metadata(archive_path),
        },
        "warning_de": (
            "Die Dokumente belegen SEC-Meldungen, sind aber bis zur inhaltlichen Prüfung "
            "keine fertigen Insolvenz- oder Zahlungsausfall-Labels."
        ),
    }


def write_document_manifest(work_dir: Path, manifest: dict) -> None:
    """Write the document manifest and its SHA-256 sidecar."""
    path = work_dir / "manifest.json"
    path.write_bytes(canonical_json_bytes(manifest))
    with path.open("rb") as handle:
        os.fsync(handle.fileno())
    digest = file_sha256(path)
    sidecar = work_dir / "manifest.sha256"
    sidecar.write_text(f"{digest}  manifest.json\n", encoding="ascii")
    with sidecar.open("rb") as handle:
        os.fsync(handle.fileno())


def cleanup_document_staging(work_dir: Path) -> None:
    """Remove only resumable internals after all final artifacts verify."""
    staging = work_dir / "staging"
    if staging.is_dir() and not staging.is_symlink():
        shutil.rmtree(staging)
    for name in (DOCUMENT_CHECKPOINT_NAME, DOCUMENT_RUN_STATE_NAME):
        path = work_dir / name
        if path.is_file() and not path.is_symlink():
            path.unlink()


def clear_partial_final_artifacts(work_dir: Path) -> None:
    """Remove only known derived artifacts before a resumed finalization."""
    names = (DOCUMENT_INDEX_NAME, "manifest.json", "manifest.sha256")
    for name in names:
        path = work_dir / name
        if path.is_file() and not path.is_symlink():
            path.unlink()


def finalize_document_bundle(
    work_dir: Path, output_dir: Path, identity: dict, records: dict, args: argparse.Namespace
) -> dict:
    """Package, index, verify, and atomically publish all mirrored sources."""
    # Imported lazily to keep packaging and verification modules acyclic.
    from .document_validation import validate_document_artifacts

    ordered = sorted(records.values(), key=lambda item: (item["cik"], item["filing_date"], item["accession_number"]))
    clear_partial_final_artifacts(work_dir)
    package_documents(work_dir, ordered)
    write_csv(work_dir / DOCUMENT_INDEX_NAME, DOCUMENT_INDEX_FIELDS, map(document_index_row, ordered))
    manifest = document_manifest(identity, args, ordered, work_dir)
    write_document_manifest(work_dir, manifest)
    validate_document_artifacts(work_dir, manifest, verify_content=True)
    cleanup_document_staging(work_dir)
    os.replace(work_dir, output_dir)
    return manifest


def validate_user_agent(value: str) -> str:
    """Require an identifiable SEC user agent with a contact address."""
    text = " ".join(value.strip().split())
    if len(text) < 10 or "@" not in text:
        raise ExtractionError("--user-agent muss Anwendung und Kontakt-E-Mail enthalten")
    return text


def download_documents(args: argparse.Namespace) -> int:
    """Mirror every unique candidate filing for completely offline review."""
    args.user_agent = validate_user_agent(args.user_agent)
    bundle_dir = args.candidate_bundle.resolve()
    output_dir = args.output_dir.resolve()
    rows, source_manifest_value = candidate_rows_for_documents(bundle_dir)
    requests = build_document_requests(rows)
    identity = document_source_identity(bundle_dir, source_manifest_value)
    work_dir = prepare_document_work(output_dir, args.resume, identity)
    records = load_download_checkpoint(work_dir, requests)
    LOGGER.info("Dokumentanforderungen: %s; bereits vorhanden: %s", len(requests), len(records))
    records = run_document_downloads(work_dir, requests, records, args)
    manifest = finalize_document_bundle(work_dir, output_dir, identity, records, args)
    LOGGER.info(
        "Offline-Dokumente erstellt: %s Dateien, %.1f MiB roh, %.1f MiB komprimiert",
        manifest["documents"]["rows"], manifest["documents"]["uncompressed_bytes"] / 2**20,
        manifest["documents"]["archive"]["bytes"] / 2**20,
    )
    return 0
