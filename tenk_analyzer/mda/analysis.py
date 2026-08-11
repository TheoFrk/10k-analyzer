"""Single-filing MD&A analysis with an optional qualitative LLM second reader."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Mapping, Optional

from . import config, reader, text_features


REQUEST_SCHEMA_VERSION = 1
OUTPUT_SCHEMA_VERSION = 1
ANALYSIS_VERSION = "descriptive_mda_text_analysis_v1"
MAX_MDA_CHARACTERS = 240_000
MAX_MDA_BYTES = 2 * 1024 * 1024
MAX_REQUEST_JSON_BYTES = MAX_MDA_BYTES + 256 * 1024
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
REQUEST_FIELDS = {"schema_version", "request_id", "is_fictional", "filing"}
FILING_FIELDS = {
    "cik", "name", "city", "state", "incorp_state", "sic", "filing_type",
    "fye", "filing_date", "reporting_date", "url", "mda",
}
ALLOWED_FILING_TYPES = frozenset(
    {
        "10-K",
        "10-K/A",
        "10-K405",
        "10-K405/A",
        "10-KSB",
        "10-KSB/A",
        "10-KT",
        "10-KT/A",
        "10-KT405",
        "10-KT405/A",
        "10KSB",
        "10KSB/A",
        "10KSB40",
        "10KSB40/A",
        "10KT405",
        "10KT405/A",
    }
)
RAW_LLM_FIELDS = {"topics"}
RAW_LLM_TOPIC_FIELDS = {
    "category", "direction", "time_horizon", "passage_id", "evidence_quote",
}
LOCAL_LLM_FIELDS = {
    "summary_de", "topics", "limitations_de",
    "human_review_required", "eligible_for_credit_decision",
}
LIVE_LLM_FIELDS = LOCAL_LLM_FIELDS | {
    "status", "provider", "is_live",
    "requested_model", "returned_model", "response_id", "prompt_version",
    "prompt_sha256", "schema_version", "schema_sha256", "store_requested",
    "input_passage_count", "input_character_count", "usage",
    "external_transmission",
}
PRECOMPUTED_LLM_FIELDS = LOCAL_LLM_FIELDS | {
    "status", "provider", "is_live", "source_file", "source_sha256",
    "schema_version", "schema_sha256", "external_transmission",
}
ENRICHED_LLM_TOPIC_FIELDS = RAW_LLM_TOPIC_FIELDS | {
    "explanation_de", "char_start", "char_end", "review_status",
}
FULL_OUTPUT_FIELDS = {
    "schema_version", "analysis_type", "document", "methodology", "data_quality",
    "mda_research_signals", "candidate_passages", "llm_evidence", "warnings_de",
}
THEME_LABELS_DE = {
    "liquidity": "Liquidität",
    "debt_covenant": "Kreditauflagen und Covenants",
    "refinancing_maturity": "Refinanzierung und Fälligkeiten",
    "going_concern": "Fortführungsfähigkeit",
    "operating_pressure": "Operativer Druck",
    "concentration": "Abhängigkeiten und Konzentration",
    "legal_regulatory": "Recht und Regulierung",
    "accounting_estimates": "Bilanzielle Schätzungen",
}
LLM_CATEGORY_LABELS_DE = {
    **THEME_LABELS_DE,
    "communication_clarity": "Verständlichkeit der Kommunikation",
    "other": "Sonstiger Texthinweis",
}
LLM_DIRECTION_LABELS_DE = {
    "risk": "belastender Hinweis",
    "mitigant": "entlastender Hinweis",
    "neutral": "neutraler Kontext",
}
LLM_HORIZON_LABELS_DE = {
    "current": "aktuell",
    "near_term": "kurzfristig",
    "long_term": "langfristig",
    "unspecified": "Zeitraum nicht genannt",
}
LLM_STATUS_LABELS_DE = {
    "available_unreviewed": "online erzeugt, noch nicht geprüft",
    "precomputed_unreviewed": "offline eingelesen, noch nicht geprüft",
}
DEFAULT_LM_DICTIONARY = config.default_lm_dictionary_path(config.DEFAULT_LM_DIR)


class MDAAnalysisError(ValueError):
    """Report one controlled request or analysis error."""


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate input keys instead of silently accepting the last value."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise MDAAnalysisError("JSON enthält einen doppelten Schlüssel")
        result[key] = value
    return result


def _reject_nonfinite(value: str) -> None:
    """Reject non-standard JSON numbers."""
    del value
    raise MDAAnalysisError("Nicht-endliche JSON-Konstante ist unzulässig")


def _strict_json_int(value: str) -> int:
    """Parse a bounded JSON integer without accepting digit-exhaustion inputs."""
    if len(value.lstrip("-")) > 100:
        raise MDAAnalysisError("JSON-Ganzzahl ist zu lang")
    return int(value)


def _strict_json_float(value: str) -> float:
    """Parse one bounded finite JSON float."""
    if len(value) > 100:
        raise MDAAnalysisError("JSON-Fließkommazahl ist zu lang")
    number = float(value)
    if not math.isfinite(number):
        raise MDAAnalysisError("Nicht-endliche JSON-Zahl ist unzulässig")
    return number


def _reject_excessive_json_depth(text: str, maximum: int = 128) -> None:
    """Bound structural nesting before the standard decoder allocates deep trees."""
    depth = 0
    in_string = False
    escaped = False
    for character in text:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character in "[{":
            depth += 1
            if depth > maximum:
                raise MDAAnalysisError("JSON ist zu tief verschachtelt")
        elif character in "]}":
            depth = max(0, depth - 1)


def read_json(path: Path | str) -> object:
    """Read strict UTF-8 JSON from one local file."""
    source = Path(path)
    try:
        raw = source.read_bytes()
        if len(raw) > MAX_REQUEST_JSON_BYTES:
            raise MDAAnalysisError("JSON-Datei überschreitet das Größenlimit")
        text = raw.decode("utf-8")
        _reject_excessive_json_depth(text)
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nonfinite,
            parse_int=_strict_json_int,
            parse_float=_strict_json_float,
        )
    except MDAAnalysisError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise MDAAnalysisError("JSON-Datei kann nicht sicher gelesen werden") from exc


def _exact_fields(value: Mapping[str, object], expected: set[str], location: str) -> None:
    """Require an explicit closed request schema."""
    if set(value) != expected:
        raise MDAAnalysisError(
            f"Feldschema in {location} stimmt nicht; Felder fehlen oder sind unbekannt"
        )


def _request_text(value: object, location: str) -> str:
    """Validate one short request metadata string."""
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise MDAAnalysisError(f"{location} muss kurzer, nichtleerer Text sein")
    if CONTROL_RE.search(value) or any(
        unicodedata.category(character) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
        for character in value
    ):
        raise MDAAnalysisError(f"{location} enthält unzulässige Steuerzeichen")
    return value


def _metadata_text(value: str, location: str) -> None:
    """Reject terminal-control Unicode in optional filing metadata."""
    if len(value) > 2_048 or CONTROL_RE.search(value) or any(
        unicodedata.category(character) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
        for character in value
    ):
        raise MDAAnalysisError(f"{location} enthält unzulässige Steuerzeichen")


def validate_request(value: object) -> tuple[dict[str, object], reader.FilingRecord]:
    """Validate the wrapper and reuse the canonical filing parser."""
    if not isinstance(value, Mapping):
        raise MDAAnalysisError("Analyseanfrage muss ein JSON-Objekt sein")
    _exact_fields(value, REQUEST_FIELDS, "request")
    version = value["schema_version"]
    if not isinstance(version, int) or isinstance(version, bool) or version != REQUEST_SCHEMA_VERSION:
        raise MDAAnalysisError("Nicht unterstützte request.schema_version")
    _request_text(value["request_id"], "request.request_id")
    if not isinstance(value["is_fictional"], bool):
        raise MDAAnalysisError("request.is_fictional muss true oder false sein")
    filing = value["filing"]
    if not isinstance(filing, Mapping):
        raise MDAAnalysisError("request.filing muss ein Objekt sein")
    _exact_fields(filing, FILING_FIELDS, "request.filing")
    for field_name, field_value in filing.items():
        if field_name != "mda" and isinstance(field_value, str):
            _metadata_text(field_value, f"request.filing.{field_name}")
    raw_text = filing["mda"]
    if not isinstance(raw_text, str):
        raise MDAAnalysisError("request.filing.mda muss Text sein")
    if any(unicodedata.category(character) == "Cs" for character in raw_text):
        raise MDAAnalysisError("request.filing.mda enthält ungültiges Unicode")
    try:
        raw_bytes = raw_text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise MDAAnalysisError("request.filing.mda enthält ungültiges Unicode") from exc
    if len(raw_text) > MAX_MDA_CHARACTERS or len(raw_bytes) > MAX_MDA_BYTES:
        raise MDAAnalysisError("MD&A überschreitet das Einzelfiling-Größenlimit")
    try:
        record = reader.parse_filing_record(dict(filing))
    except reader.RecordDataError as exc:
        raise MDAAnalysisError(str(exc)) from exc
    if record.filing_type not in ALLOWED_FILING_TYPES:
        raise MDAAnalysisError("request.filing.filing_type muss zur 10-K-Familie gehören")
    return dict(value), record


def _sha256_text(value: str) -> str:
    """Hash one Unicode string through its canonical UTF-8 bytes."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_sha256(value: object) -> str:
    """Hash a JSON value independently of whitespace and object order."""
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _document_identity(
    request: Mapping[str, object], record: reader.FilingRecord, context: text_features.TextContext
) -> dict[str, object]:
    """Build non-secret provenance shared by deterministic and LLM results."""
    return {
        "request_id": request["request_id"],
        "is_fictional": request["is_fictional"],
        "entity_name": record.name,
        "cik": f"{record.cik:010d}",
        "filing_type": record.filing_type,
        "filing_date": record.filing_date.isoformat(),
        "reporting_date": record.reporting_date.isoformat(),
        "fiscal_year": record.reporting_date.year,
        "source_url": record.url or None,
        "raw_mda_sha256": _sha256_text(record.mda),
        "cleaned_mda_sha256": _sha256_text(context.cleaned.text),
    }


def _quality(
    record: reader.FilingRecord, context: text_features.TextContext
) -> dict[str, object]:
    """State eligibility and cleaning facts without turning them into a score."""
    word_count = len(context.tokens)
    amended = record.filing_type.endswith(config.AMENDMENT_SUFFIX)
    reasons = []
    if word_count < config.MIN_MDA_WORDS:
        reasons.append(f"weniger als {config.MIN_MDA_WORDS} Wörter")
    if amended:
        reasons.append("Filing-Typ endet auf /A")
    return {
        "passes_formal_aaer_filing_filters": not reasons,
        "formal_filter_failures": reasons,
        "formal_filter_scope": "nur Mindestlänge und Ausschluss von Amendments",
        "word_count": word_count,
        "unbalanced_table_markers": context.cleaned.unbalanced_table_markers,
        "cleaned_character_count": len(context.cleaned.text),
    }


def _warnings(quality: Mapping[str, object], llm_used: bool) -> list[str]:
    """Return mandatory interpretation boundaries for one result."""
    warnings = [
        "Textmerkmale sind deskriptive Forschungssignale, keine Betrugs- oder Ausfallwahrscheinlichkeit.",
        "Verschachtelte Sprache kann legitime fachliche Komplexität widerspiegeln und beweist kein Verbergen.",
        "A–D sind absolute Einzelfiling-Merkmale; relative Merkmale E und Metadaten F fehlen in diesem Befehl.",
        "Das Ergebnis wird nicht in die separat kalibrierte 12M-Insolvenz-PD eingerechnet.",
    ]
    if not quality["passes_formal_aaer_filing_filters"]:
        warnings.append("Das Filing besteht die formalen Text-/Formfilter der späteren AAER-Forschung nicht.")
    if llm_used:
        warnings.append(
            "LLM-Evidenz ist nichtdeterministisch, unkalibriert und vor jeder Nutzung menschlich zu prüfen."
        )
    return warnings


def _raw_replay_payload(
    raw: object,
    document: Mapping[str, object],
    passages: list[dict[str, object]],
) -> dict[str, object]:
    """Normalize exact raw model JSON or one complete analyzer result."""
    candidate = raw
    wrapped = False
    if isinstance(raw, Mapping) and "llm_evidence" in raw:
        from . import openai_responses

        wrapped = True
        if set(raw) != FULL_OUTPUT_FIELDS:
            raise MDAAnalysisError("Replay-Gesamtausgabe hat kein exaktes Top-Level-Schema")
        outer_version = raw.get("schema_version")
        if (
            not isinstance(outer_version, int)
            or isinstance(outer_version, bool)
            or outer_version != OUTPUT_SCHEMA_VERSION
            or raw.get("analysis_type") != ANALYSIS_VERSION
        ):
            raise MDAAnalysisError("Replay-Gesamtausgabe hat eine inkompatible Analyseversion")
        source_document = raw.get("document")
        if not isinstance(source_document, Mapping):
            raise MDAAnalysisError("Replay-Gesamtausgabe enthält keine Dokumentprovenienz")
        if source_document.get("cleaned_mda_sha256") != document["cleaned_mda_sha256"]:
            raise MDAAnalysisError("Replay-Gesamtausgabe gehört zu einem anderen MD&A-Text")
        candidate = raw["llm_evidence"]
    if not isinstance(candidate, Mapping):
        raise MDAAnalysisError("Replay-LLM-Ergebnis muss ein Objekt sein")
    fields = set(candidate)
    if wrapped:
        status = candidate.get("status")
        if status == "available_unreviewed":
            expected_fields = LIVE_LLM_FIELDS
        elif status == "precomputed_unreviewed":
            expected_fields = PRECOMPUTED_LLM_FIELDS
        else:
            raise MDAAnalysisError(
                "Replay-Gesamtausgabe enthält keinen replaybaren LLM-Status"
            )
        if fields != expected_fields:
            raise MDAAnalysisError("Replay-Gesamtausgabe enthält kein exaktes LLM-Schema")
        llm_schema_version = candidate.get("schema_version")
        if (
            not isinstance(llm_schema_version, int)
            or isinstance(llm_schema_version, bool)
            or llm_schema_version != openai_responses.SCHEMA_VERSION
            or candidate.get("schema_sha256") != openai_responses.schema_sha256()
        ):
            raise MDAAnalysisError("Replay-Gesamtausgabe hat ein inkompatibles LLM-Schema")
        if status == "available_unreviewed":
            if (
                candidate.get("provider") != "openai"
                or candidate.get("is_live") is not True
                or candidate.get("external_transmission") is not True
                or candidate.get("store_requested") is not False
                or candidate.get("prompt_version") != openai_responses.PROMPT_VERSION
                or candidate.get("prompt_sha256") != openai_responses.prompt_sha256()
                or candidate.get("requested_model") != openai_responses.DEFAULT_MODEL
                or candidate.get("input_passage_count") != len(passages)
                or candidate.get("input_character_count")
                != sum(len(str(item["text"])) for item in passages)
            ):
                raise MDAAnalysisError("Replay-Gesamtausgabe hat inkonsistente Live-Provenienz")
            try:
                openai_responses._returned_luna_model(candidate.get("returned_model"))
                openai_responses._required_provider_identifier(
                    candidate.get("response_id"), "replay.response_id"
                )
                normalized_usage = openai_responses._usage_summary(candidate.get("usage"))
            except openai_responses.OpenAIResponsesError as exc:
                raise MDAAnalysisError("Replay-Gesamtausgabe hat ungültige Providerprovenienz") from exc
            if normalized_usage != candidate.get("usage"):
                raise MDAAnalysisError("Replay-Gesamtausgabe hat ungültige Nutzungsmetadaten")
        elif (
            candidate.get("provider") != "offline_fixture"
            or candidate.get("is_live") is not False
            or candidate.get("external_transmission") is not False
            or not isinstance(candidate.get("source_file"), str)
            or not candidate.get("source_file")
            or re.fullmatch(r"[0-9a-f]{64}", str(candidate.get("source_sha256"))) is None
        ):
            raise MDAAnalysisError("Replay-Gesamtausgabe hat inkonsistente Offline-Provenienz")
        expected_topic_fields = ENRICHED_LLM_TOPIC_FIELDS
    else:
        if fields != RAW_LLM_FIELDS:
            raise MDAAnalysisError(
                "Replay erwartet rohe Modell-JSON oder eine vollständige Analyzer-Ausgabe"
            )
        expected_topic_fields = RAW_LLM_TOPIC_FIELDS
    topics = candidate["topics"]
    if not isinstance(topics, list):
        raise MDAAnalysisError("Replay-LLM-Themen müssen eine Liste sein")
    normalized_topics = []
    for index, topic in enumerate(topics):
        if not isinstance(topic, Mapping):
            raise MDAAnalysisError(f"Replay-LLM-Thema {index} muss ein Objekt sein")
        if set(topic) != expected_topic_fields:
            raise MDAAnalysisError(f"Replay-Themenschema {index} stimmt nicht exakt")
        normalized_topics.append({name: topic[name] for name in RAW_LLM_TOPIC_FIELDS})
    return {"topics": normalized_topics}


def _precomputed_llm(
    raw: object,
    passages: list[dict[str, object]],
    source_path: Path,
    document: Mapping[str, object],
) -> dict[str, object]:
    """Validate an offline replay with the same evidence rules as a live response."""
    from . import openai_responses

    normalized = _raw_replay_payload(raw, document, passages)
    validated = openai_responses.validate_output(normalized, passages)
    validated.update(
        {
            "status": "precomputed_unreviewed",
            "provider": "offline_fixture",
            "is_live": False,
            "source_file": source_path.name,
            "source_sha256": _canonical_sha256(raw),
            "schema_version": openai_responses.SCHEMA_VERSION,
            "schema_sha256": openai_responses.schema_sha256(),
        }
    )
    return validated


def analyze_request(
    value: object,
    lm_dictionary_path: Path = DEFAULT_LM_DICTIONARY,
    *,
    send_to_openai: bool = False,
    precomputed_llm: object = None,
    precomputed_path: Optional[Path] = None,
    llm_model: Optional[str] = None,
    opener: object = None,
) -> dict[str, object]:
    """Analyze one filing offline and optionally attach bounded qualitative evidence."""
    if send_to_openai and precomputed_llm is not None:
        raise MDAAnalysisError("Online-Aufruf und Offline-Replay schließen einander aus")
    if llm_model is not None and not send_to_openai:
        raise MDAAnalysisError("--llm-model ist nur mit --send-text-to-openai zulässig")
    request, record = validate_request(value)
    context = text_features.build_context(record.mda)
    dictionary_path = Path(lm_dictionary_path).expanduser().resolve()
    dictionary = text_features.load_lm_dictionary(str(dictionary_path))
    features = text_features.extract_features(context, dictionary)
    passages = text_features.candidate_passages(context)
    document = _document_identity(request, record, context)
    quality = _quality(record, context)
    llm = {"status": "not_requested", "external_transmission": False}
    if send_to_openai:
        from . import openai_responses

        try:
            key = openai_responses.resolve_api_key()
            model = openai_responses.resolve_model(llm_model)
            llm = openai_responses.analyze_passages(document, passages, key, model, opener)
        except openai_responses.OpenAIResponsesError as exc:
            raise MDAAnalysisError(str(exc)) from None
        llm["is_live"] = True
        llm["external_transmission"] = True
    elif precomputed_llm is not None:
        from . import openai_responses

        try:
            llm = _precomputed_llm(
                precomputed_llm,
                passages,
                precomputed_path or Path("precomputed.json"),
                document,
            )
        except openai_responses.OpenAIResponsesError as exc:
            raise MDAAnalysisError(str(exc)) from None
        llm["external_transmission"] = False
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "analysis_type": ANALYSIS_VERSION,
        "document": document,
        "methodology": {
            "text_cleaning_version": config.TEXT_CLEANING_VERSION,
            "feature_version": config.FEATURE_VERSION,
            "lm_release": config.LM_RELEASE,
            "lm_dictionary_sha256": dictionary.sha256,
            "lm_dictionary_rows": dictionary.row_count,
        },
        "data_quality": quality,
        "mda_research_signals": features,
        "candidate_passages": passages,
        "llm_evidence": llm,
        "warnings_de": _warnings(quality, send_to_openai or precomputed_llm is not None),
    }


def _decimal_de(value: float, digits: int = 2) -> str:
    """Render one finite number with a German decimal comma."""
    if not math.isfinite(value):
        return "nicht verfügbar"
    return f"{value:.{digits}f}".replace(".", ",")


def render_human(result: Mapping[str, object]) -> str:
    """Render the separated deterministic and optional LLM findings plainly."""
    document = result["document"]
    quality = result["data_quality"]
    signals = result["mda_research_signals"]
    scope = signals["group_a_scope_specificity"]
    structure = signals["supplementary_sentence_structure"]
    tone = signals["group_c_lm_tone"]
    rhetoric = signals["group_d_rhetorical_proxies"]
    risk_terms = signals["risk_theme_mentions"]
    present_themes = [
        f"{THEME_LABELS_DE[name]}: {details['mentions']}"
        for name, details in risk_terms["themes"].items()
        if details["mentions"]
    ]
    fictional_label = "fiktiver Testfall" if document["is_fictional"] else "reales SEC-Filing"
    formal_pass = quality["passes_formal_aaer_filing_filters"]
    formal_detail = (
        "Mindestlänge erreicht und kein Amendment."
        if formal_pass
        else "Nicht bestanden: " + "; ".join(quality["formal_filter_failures"])
    )
    lines = [
        f"Unternehmen: {document['entity_name']} ({document['fiscal_year']})",
        f"Fallart: {fictional_label}",
        "Ergebnisart: deskriptive MD&A-Textsignale – keine Wahrscheinlichkeit.",
        (
            "Formale Text-/Formfilter für spätere AAER-Forschung bestanden: "
            f"{'ja' if formal_pass else 'nein'}"
        ),
        f"  {formal_detail}",
        "  Das ist nur ein Datenfilter, keine Aussage über Modellgüte oder Auffälligkeit.",
        "",
        "Deterministische Merkmale:",
        (
            f"  Textumfang: {scope['word_count']} Tokens in "
            f"{scope['sentence_count']} heuristisch erkannten Satzspannen."
        ),
        f"  Durchschnittliche Satzlänge: {_decimal_de(scope['words_per_sentence'])} Tokens.",
        (
            "  Anteil sehr langer Satzspannen (mindestens 60 Tokens): "
            f"{_decimal_de(100 * structure['very_long_sentence_share_60_words'])} %."
        ),
        f"  Tiefste Klammerung: {structure['maximum_parenthesis_depth']} Ebene(n).",
        (
            "  Wörter aus dem LM-Wörterbuch, negativ / unsicher je 1.000 Wörter: "
            f"{_decimal_de(tone['rates']['negative_per_1000_words'])} / "
            f"{_decimal_de(tone['rates']['uncertainty_per_1000_words'])}."
        ),
        (
            "  Absichernde Formulierungen wie may/could je 1.000 Wörter: "
            f"{_decimal_de(rhetoric['hedge_per_1000_words'])}."
        ),
        (
            "  Explizite Suchbegriffe aus acht Themenlisten: "
            f"{risk_terms['total_mentions']} Nennung(en)."
        ),
        (
            "  Davon im letzten Textviertel: "
            f"{_decimal_de(100 * risk_terms['late_quartile_mention_share'])} %."
        ),
        "  Themen mit Treffern: " + ("; ".join(present_themes) if present_themes else "keine"),
        "  Diese Häufigkeiten sind Suchhinweise; auch entlastende oder verneinte Aussagen zählen.",
        "",
        "Optionale LLM-Evidenz:",
    ]
    llm = result["llm_evidence"]
    if llm["status"] == "not_requested":
        lines.append("  Nicht angefordert; es wurden keine Daten extern übertragen.")
    else:
        lines.append(
            f"  Status: {LLM_STATUS_LABELS_DE.get(llm['status'], 'unbekannter Prüfstatus')}"
        )
        if llm.get("provider") == "openai":
            lines.append(
                f"  Anbieter/Modell: OpenAI / {llm.get('returned_model') or llm.get('requested_model')}"
            )
        lines.append(f"  Zusammenfassung: {llm['summary_de']}")
        if not llm["topics"]:
            lines.append("  Keine hinreichend klaren Einzelhinweise ausgegeben.")
        for number, topic in enumerate(llm["topics"], 1):
            category = LLM_CATEGORY_LABELS_DE.get(topic["category"], "Sonstiger Hinweis")
            direction = LLM_DIRECTION_LABELS_DE.get(topic["direction"], "unklare Richtung")
            horizon = LLM_HORIZON_LABELS_DE.get(topic["time_horizon"], "Zeitraum unklar")
            lines.append(
                f"  {number}. {category}; {direction}; {horizon}; "
                f"Quelle {topic['passage_id']}."
            )
            lines.append(f"     Originalzitat: \"{topic['evidence_quote']}\"")
            lines.append(f"     Bedeutung: {topic['explanation_de']}")
        lines.append("  Grenzen der LLM-Ausgabe:")
        for limitation in llm["limitations_de"]:
            lines.append(f"    - {limitation}")
        lines.append(
            "  Menschliche Prüfung erforderlich: "
            f"{'ja' if llm['human_review_required'] else 'nein'}"
        )
        lines.append(
            "  Für eine automatisierte Kreditentscheidung freigegeben: "
            f"{'ja' if llm['eligible_for_credit_decision'] else 'nein'}"
        )
    lines.extend(["", "Einordnung:"])
    for warning in result["warnings_de"]:
        lines.append(f"  - {warning}")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    """Build the explicit single-filing analysis CLI."""
    parser = argparse.ArgumentParser(
        description="Ein 10-K-MD&A deterministisch analysieren; LLM nur mit Opt-in."
    )
    parser.add_argument("request", type=Path)
    parser.add_argument("--lm-dictionary", type=Path, default=DEFAULT_LM_DICTIONARY)
    parser.add_argument("--human", action="store_true")
    external = parser.add_mutually_exclusive_group()
    external.add_argument(
        "--send-text-to-openai",
        action="store_true",
        help="Ausgewählte öffentliche MD&A-Passagen explizit an OpenAI senden.",
    )
    external.add_argument(
        "--llm-response",
        type=Path,
        help="Vorberechnete strukturierte LLM-Antwort offline prüfen und anzeigen.",
    )
    parser.add_argument(
        "--llm-model",
        help="Für diesen Testpfad ist ausschließlich gpt-5.6-luna erlaubt.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """Run the CLI and return a controlled process status."""
    args = build_parser().parse_args(argv)
    try:
        request = read_json(args.request)
        precomputed = read_json(args.llm_response) if args.llm_response else None
        result = analyze_request(
            request,
            args.lm_dictionary,
            send_to_openai=args.send_text_to_openai,
            precomputed_llm=precomputed,
            precomputed_path=args.llm_response,
            llm_model=args.llm_model,
        )
    except (MDAAnalysisError, reader.RecordDataError, text_features.TextFeatureError) as exc:
        sys.stderr.write(f"MD&A-Analyse fehlgeschlagen: {exc}\n")
        return 2
    if args.human:
        sys.stdout.write(render_human(result))
    else:
        sys.stdout.write(
            json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            + "\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
