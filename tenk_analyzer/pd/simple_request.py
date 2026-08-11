"""Normalize the compact PD request into the strict, versioned request schema."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .request_fields import FINANCIAL_INPUT_FIELDS


SIMPLE_FORMAT = "simple_pd_v1"
REQUIRED_FIELDS = {
    "company",
    "case_type",
    "as_of_date",
    "fiscal_year",
    "statement_date",
    "financials",
}
OPTIONAL_FIELDS = {
    "request_id",
    "cik",
    "filing_date",
    "source_url",
    "source_type",
    "notes",
}


class SimpleRequestError(ValueError):
    """Report an invalid compact scoring request."""


def _canonical_id(request: Mapping[str, object]) -> str:
    try:
        payload = json.dumps(
            request,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SimpleRequestError(f"Einfache Anfrage enthält ungültige JSON-Werte: {exc}") from exc
    digest = hashlib.sha256(payload).hexdigest()[:12]
    return f"simple-{request.get('fiscal_year', 'unknown')}-{digest}"


def _normalize_cik(value: object) -> str:
    if isinstance(value, bool):
        raise SimpleRequestError("cik muss aus höchstens zehn Ziffern bestehen")
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise SimpleRequestError("Reale Fälle benötigen cik als Zahl oder Zifferntext")
    if not text.isdigit() or len(text) > 10:
        raise SimpleRequestError("cik muss aus höchstens zehn Ziffern bestehen")
    return text.zfill(10)


def normalize_request(
    request: Mapping[str, object],
) -> tuple[Mapping[str, object], dict[str, object] | None]:
    """Return a strict request and compact-input metadata.

    A request that contains ``schema_version`` is left untouched so the original
    strict interface and its byte-pinned responses remain fully compatible.
    """
    if not isinstance(request, Mapping):
        raise SimpleRequestError("Anfrage muss ein JSON-Objekt sein")
    if "schema_version" in request:
        return request, None

    fields = set(request)
    missing = sorted(REQUIRED_FIELDS - fields)
    unknown = sorted(fields - REQUIRED_FIELDS - OPTIONAL_FIELDS)
    if missing or unknown:
        raise SimpleRequestError(
            "Feldschema der einfachen Anfrage stimmt nicht "
            f"(fehlend={missing}, unbekannt={unknown})"
        )

    case_type = request["case_type"]
    if case_type not in {"real", "fictional"}:
        raise SimpleRequestError("case_type muss 'real' oder 'fictional' sein")
    financials = request["financials"]
    if not isinstance(financials, Mapping):
        raise SimpleRequestError("financials muss ein JSON-Objekt sein")
    unknown_financials = sorted(set(financials) - set(FINANCIAL_INPUT_FIELDS))
    if unknown_financials:
        raise SimpleRequestError(
            f"Unbekannte Finanzfelder in financials: {unknown_financials}"
        )
    if not financials:
        raise SimpleRequestError("financials darf nicht leer sein")

    missing_financials = [
        name for name in FINANCIAL_INPUT_FIELDS if name not in financials
    ]
    values = {
        name: financials[name] if name in financials else None
        for name in FINANCIAL_INPUT_FIELDS
    }
    defaults: list[str] = ["currency=USD", "unit=millions"]
    request_id = request.get("request_id")
    if request_id is None:
        request_id = _canonical_id(request)
        defaults.append("request_id=deterministic_generated")

    notes = request.get("notes")
    if notes is None:
        notes = ""
        defaults.append("notes=empty")

    if case_type == "fictional":
        if request.get("cik") is not None:
            raise SimpleRequestError("Fiktionale Fälle dürfen keine CIK tragen")
        if request.get("filing_date") is not None or request.get("source_url") is not None:
            raise SimpleRequestError(
                "Fiktionale Fälle dürfen kein Filing und keine reale Quelle vortäuschen"
            )
        cik = None
        filing_date = None
        source_url = None
        source_type = request.get("source_type")
        if source_type is None:
            source_type = "synthetic_test_case"
            defaults.append("source_type=synthetic_test_case")
    else:
        if "cik" not in request:
            raise SimpleRequestError("Reale Fälle benötigen cik")
        cik = _normalize_cik(request["cik"])
        source_url = request.get("source_url")
        if source_url is None:
            raise SimpleRequestError("Reale Fälle benötigen source_url zum SEC-Filing")
        filing_date = request.get("filing_date")
        if filing_date is None:
            filing_date = request["as_of_date"]
            defaults.append("filing_date=as_of_date")
        source_type = request.get("source_type")
        if source_type is None:
            source_type = "SEC 10-K"
            defaults.append("source_type=SEC 10-K")

    strict: dict[str, Any] = {
        "schema_version": 1,
        "request_id": request_id,
        "as_of_date": request["as_of_date"],
        "entity": {
            "name": request["company"],
            "cik": cik,
            "is_fictional": case_type == "fictional",
        },
        "financial_statement": {
            "fiscal_year": request["fiscal_year"],
            "statement_date": request["statement_date"],
            "currency": "USD",
            "unit": "millions",
            "values": values,
        },
        "provenance": {
            "source_type": source_type,
            "filing_date": filing_date,
            "source_url": source_url,
            "notes": notes,
        },
    }
    metadata: dict[str, object] = {
        "input_format": SIMPLE_FORMAT,
        "defaults_applied": defaults,
        "missing_financial_fields": missing_financials,
    }
    return strict, metadata
