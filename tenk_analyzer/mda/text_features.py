"""Deterministic, standard-library-only features for one cleaned MD&A document."""

from __future__ import annotations

import csv
import hashlib
import io
import math
import re
from bisect import bisect_left
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import config, reader


TOKEN_RE = re.compile(config.TOKEN_PATTERN)
ALPHABETIC_RE = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?\Z")
NUMBER_RE = re.compile(r"\$?\d+(?:[.,]\d+)*%?\Z")
VOWEL_GROUP_RE = re.compile(r"[aeiouy]+")
PASSIVE_RE = re.compile(config.PASSIVE_PROXY_PATTERN, re.IGNORECASE)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

LONG_SENTENCE_WORDS = 40
VERY_LONG_SENTENCE_WORDS = 60
MAX_CANDIDATE_PASSAGES = 24
MAX_PASSAGE_CHARACTERS = 1_200
SENTENCE_CLOSERS = frozenset("\"')]}\u00bb\u2019\u201d")

# ANNAHME: Diese kurze, explizite Liste deckt in englischen 10-K-Texten
# besonders häufige nichtterminale Abkürzungen ab. Sie verhindert, dass ein
# Punkt innerhalb der Abkürzung als eigener Satz gezählt wird, ohne dafür ein
# zweites NLP- oder Tokenisierungsverfahren einzuführen.
NONTERMINAL_ABBREVIATIONS = frozenset(
    {
        "a.m",
        "apr",
        "approx",
        "aug",
        "co",
        "corp",
        "dec",
        "dept",
        "dr",
        "e.g",
        "feb",
        "fig",
        "i.e",
        "inc",
        "jan",
        "jr",
        "jul",
        "jun",
        "llc",
        "ltd",
        "mar",
        "mr",
        "mrs",
        "ms",
        "no",
        "nov",
        "oct",
        "p.m",
        "plc",
        "prof",
        "sep",
        "sept",
        "sr",
        "u.k",
        "u.s",
        "vs",
    }
)
INITIALISM_RE = re.compile(r"(?:[A-Za-z]\.)+[A-Za-z]\Z")

CONTRAST_TERMS = (
    "although",
    "despite",
    "however",
    "nevertheless",
    "notwithstanding",
    "while",
)

# ANNAHME: Die Themenlisten dienen nur der Passageauswahl und zählen explizite
# Begriffe. Sie sind weder Klassifikator noch Beleg für ein Kreditereignis.
RISK_THEMES = {
    "liquidity": (
        "liquidity",
        "cash resources",
        "working capital deficit",
        "negative cash flow",
    ),
    "debt_covenant": (
        "covenant",
        "waiver",
        "default",
        "credit facility",
        "borrowing base",
    ),
    "refinancing_maturity": (
        "refinanc",
        "maturity",
        "maturities",
        "access to capital",
    ),
    "going_concern": (
        "going concern",
        "substantial doubt",
        "ability to continue",
    ),
    "operating_pressure": (
        "adverse trend",
        "decline",
        "impairment",
        "lower demand",
        "material weakness",
        "restructuring",
    ),
    "concentration": (
        "concentration",
        "major customer",
        "single customer",
        "single supplier",
        "dependent on",
    ),
    "legal_regulatory": (
        "enforcement",
        "investigation",
        "litigation",
        "regulatory",
        "subpoena",
    ),
    "accounting_estimates": (
        "critical accounting",
        "estimate",
        "judgment",
        "uncertain tax",
    ),
}


class TextFeatureError(ValueError):
    """Report a controlled dictionary or document feature error."""


@dataclass(frozen=True)
class Token:
    """Represent one token and its position in the cleaned document."""

    value: str
    normalized: str
    start: int
    end: int
    alphabetic: bool


@dataclass(frozen=True)
class Sentence:
    """Represent one sentence-like span in the cleaned document."""

    text: str
    start: int
    end: int
    word_count: int


@dataclass(frozen=True)
class LMDictionary:
    """Hold the locally loaded Loughran-McDonald categories."""

    categories: dict[str, frozenset[str]]
    row_count: int
    sha256: str = ""


@dataclass(frozen=True)
class TextContext:
    """Hold the single tokenization shared by all feature groups."""

    cleaned: reader.CleanedText
    tokens: tuple[Token, ...]
    alphabetic_tokens: tuple[str, ...]
    sentences: tuple[Sentence, ...]


def _dictionary_flag(value: str) -> bool:
    """Return whether one LM category cell marks membership."""
    try:
        return int(value or "0") > 0
    except ValueError as exc:
        raise TextFeatureError("LM-Wörterbuch enthält ungültige Kategoriecodes") from exc


@lru_cache(maxsize=4)
def _parse_lm_dictionary(raw: bytes) -> LMDictionary:
    """Parse and cache immutable dictionary bytes rather than a mutable path."""
    try:
        text = raw.decode("utf-8-sig")
        handle = io.StringIO(text, newline="")
        rows = csv.DictReader(handle)
        headers = set(rows.fieldnames or ())
        missing = set(config.LM_EXPECTED_HEADERS) - headers
        if missing:
            raise TextFeatureError(f"LM-Wörterbuchfelder fehlen: {sorted(missing)}")
        categories = {name: set() for name in config.LM_CATEGORIES}
        count = 0
        for row in rows:
            word = (row.get("Word") or "").strip().casefold()
            if not word or CONTROL_RE.search(word):
                continue
            count += 1
            for name in config.LM_CATEGORIES:
                column = name.replace("_", " ").title().replace(" ", "_")
                if _dictionary_flag(row.get(column, "0")):
                    categories[name].add(word)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise TextFeatureError("LM-Wörterbuch ist keine gültige UTF-8-CSV-Datei") from exc
    if count == 0:
        raise TextFeatureError("LM-Wörterbuch enthält keine Wörter")
    frozen = {name: frozenset(words) for name, words in categories.items()}
    return LMDictionary(
        categories=frozen,
        row_count=count,
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def load_lm_dictionary(path_text: str) -> LMDictionary:
    """Read one dictionary snapshot and parse exactly the bytes recorded in its hash."""
    path = Path(path_text)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise TextFeatureError(f"LM-Wörterbuch kann nicht gelesen werden: {path}") from exc
    return _parse_lm_dictionary(raw)


# Preserve the small public cache-control surface used by tests and long-lived
# callers while ensuring that the cache key is file content, never just a path.
load_lm_dictionary.cache_clear = _parse_lm_dictionary.cache_clear  # type: ignore[attr-defined]
load_lm_dictionary.cache_info = _parse_lm_dictionary.cache_info  # type: ignore[attr-defined]


def tokenize(text: str) -> tuple[Token, ...]:
    """Tokenize one document exactly once and retain character offsets."""
    result = []
    for match in TOKEN_RE.finditer(text):
        value = match.group(0)
        result.append(
            Token(
                value=value,
                normalized=value.casefold(),
                start=match.start(),
                end=match.end(),
                alphabetic=ALPHABETIC_RE.fullmatch(value) is not None,
            )
        )
    return tuple(result)


def _period_prefix(text: str, index: int) -> str:
    """Return the bounded alphabetic/dotted token immediately before a period."""
    start = index
    while start > 0 and index - start < 20:
        character = text[start - 1]
        if not (character.isascii() and (character.isalpha() or character == ".")):
            break
        start -= 1
    return text[start:index]


def _period_is_nonterminal(text: str, index: int) -> bool:
    """Protect decimal points and common English filing abbreviations."""
    if 0 < index < len(text) - 1:
        if text[index - 1].isdigit() and text[index + 1].isdigit():
            return True
    prefix = _period_prefix(text, index)
    normalized = prefix.casefold()
    return normalized in NONTERMINAL_ABBREVIATIONS or INITIALISM_RE.fullmatch(prefix) is not None


def _sentence_boundaries(text: str) -> list[tuple[int, int]]:
    """Find deterministic SEC-style sentence boundaries without another tokenization."""
    boundaries = []
    start = 0
    for index, character in enumerate(text):
        if character not in ".!?":
            continue
        if character == "." and _period_is_nonterminal(text, index):
            continue
        end = index + 1
        while end < len(text) and text[end] in SENTENCE_CLOSERS:
            end += 1
        if end < len(text) and not text[end].isspace():
            continue
        next_index = end
        while next_index < len(text) and text[next_index].isspace():
            next_index += 1
        boundaries.append((start, end))
        start = next_index
    if start < len(text):
        boundaries.append((start, len(text)))
    return boundaries or ([(0, len(text))] if text else [])


def build_sentences(text: str, tokens: tuple[Token, ...]) -> tuple[Sentence, ...]:
    """Attach token counts to sentence spans using the shared tokenization."""
    result = []
    token_index = 0
    for start, end in _sentence_boundaries(text):
        while token_index < len(tokens) and tokens[token_index].end <= start:
            token_index += 1
        cursor = token_index
        count = 0
        alphabetic_count = 0
        while cursor < len(tokens) and tokens[cursor].start < end:
            count += 1
            alphabetic_count += int(tokens[cursor].alphabetic)
            cursor += 1
        sentence_text = text[start:end].strip()
        if sentence_text and alphabetic_count:
            real_start = text.find(sentence_text, start, end)
            result.append(Sentence(sentence_text, real_start, real_start + len(sentence_text), count))
        token_index = cursor
    return tuple(result)


def build_context(raw_text: str) -> TextContext:
    """Clean and tokenize one MD&A document for all later feature groups."""
    if not isinstance(raw_text, str):
        raise TextFeatureError("MD&A-Text muss Text sein")
    cleaned = reader.clean_mda_text(raw_text)
    tokens = tokenize(cleaned.text)
    alphabetic = tuple(token.normalized for token in tokens if token.alphabetic)
    sentences = build_sentences(cleaned.text, tokens)
    return TextContext(cleaned, tokens, alphabetic, sentences)


def _safe_ratio(numerator: float, denominator: float) -> float:
    """Divide without emitting NaN or infinity for empty documents."""
    return numerator / denominator if denominator else 0.0


def _per_thousand(count: int, word_count: int) -> float:
    """Express one count per one thousand alphabetic words."""
    return 1_000.0 * _safe_ratio(count, word_count)


@lru_cache(maxsize=config.SYLLABLE_CACHE_SIZE)
def syllable_count(word: str) -> int:
    """Estimate English syllables through a reproducible vowel-group rule."""
    cleaned = re.sub(r"[^a-z]", "", word.casefold())
    if not cleaned:
        return 0
    count = len(VOWEL_GROUP_RE.findall(cleaned))
    if cleaned.endswith("e") and not cleaned.endswith(("le", "ye")) and count > 1:
        count -= 1
    return max(count, 1)


def group_a_features(context: TextContext) -> dict[str, float | int]:
    """Calculate scope and numerical-specificity features (group A)."""
    word_count = len(context.tokens)
    alpha_count = len(context.alphabetic_tokens)
    sentence_count = len(context.sentences)
    numeric = sum(1 for token in context.tokens if NUMBER_RE.fullmatch(token.value))
    money = sum(1 for token in context.tokens if token.value.startswith("$"))
    percent = sum(1 for token in context.tokens if token.value.endswith("%"))
    visible_characters = sum(1 for character in context.cleaned.text if not character.isspace())
    return {
        "word_count": word_count,
        "alphabetic_word_count": alpha_count,
        "character_count": len(context.cleaned.text),
        "sentence_count": sentence_count,
        "words_per_sentence": _safe_ratio(word_count, sentence_count),
        "visible_characters_per_word": _safe_ratio(visible_characters, word_count),
        "numeric_token_share": _safe_ratio(numeric, word_count),
        "money_token_share": _safe_ratio(money, word_count),
        "percent_token_share": _safe_ratio(percent, word_count),
        "table_marker_count": context.cleaned.table_marker_count,
        "table_density_per_1000_words": _per_thousand(
            context.cleaned.table_marker_count, word_count
        ),
    }


def group_b_features(context: TextContext) -> dict[str, float | int | str]:
    """Calculate transparent readability comparison features (group B)."""
    words = context.alphabetic_tokens
    sentences = max(len(context.sentences), 1)
    complex_count = sum(1 for word in words if syllable_count(word) >= 3)
    long_count = sum(1 for word in words if len(word.replace("'", "")) > 6)
    window = words[: config.TTR_WINDOW_WORDS]
    fog = 0.4 * (
        _safe_ratio(len(words), sentences)
        + 100.0 * _safe_ratio(complex_count, len(words))
    )
    return {
        "fog_index_comparison_only": fog,
        "complex_word_share": _safe_ratio(complex_count, len(words)),
        "long_word_share_over_6_characters": _safe_ratio(long_count, len(words)),
        "type_token_ratio_first_1000_words": _safe_ratio(len(set(window)), len(window)),
        "type_token_window_words": len(window),
        "interpretation": "Fog ist bei Finanztexten nur ein Vergleichsmaß.",
    }


def group_c_features(context: TextContext, dictionary: LMDictionary) -> dict[str, object]:
    """Calculate Loughran-McDonald tone frequencies (group C)."""
    counts = {}
    rates = {}
    for name in config.LM_CATEGORIES:
        words = dictionary.categories[name]
        count = sum(1 for token in context.alphabetic_tokens if token in words)
        counts[name] = count
        rates[f"{name}_per_1000_words"] = _per_thousand(
            count, len(context.alphabetic_tokens)
        )
    positive = counts["positive"]
    negative = counts["negative"]
    denominator = positive + negative
    return {
        "counts": counts,
        "rates": rates,
        "tone_positive_minus_negative": _safe_ratio(positive - negative, denominator),
        "tone_denominator_empty": denominator == 0,
    }


def _count_token_terms(tokens: tuple[str, ...], terms: tuple[str, ...]) -> int:
    """Count single-token terms without re-tokenizing the document."""
    allowed = set(terms)
    return sum(1 for token in tokens if token in allowed)


def _count_phrase(text: str, phrase: str) -> int:
    """Count one casefolded phrase with word boundaries where possible."""
    escaped = re.escape(phrase.casefold())
    return len(re.findall(rf"(?<![a-z]){escaped}(?![a-z])", text.casefold()))


def group_d_features(context: TextContext) -> dict[str, float | int]:
    """Calculate rhetorical and distancing proxies (group D)."""
    words = context.alphabetic_tokens
    text = context.cleaned.text
    personal = _count_token_terms(words, config.PERSONAL_REFERENCES)
    institutional = sum(_count_phrase(text, phrase) for phrase in config.INSTITUTIONAL_REFERENCES)
    hedge = _count_token_terms(words, config.HEDGE_TERMS)
    future = _count_token_terms(words, config.FUTURE_TERMS)
    past = _count_token_terms(words, config.PAST_TERMS)
    passive = len(PASSIVE_RE.findall(text))
    causal = sum(_count_phrase(text, phrase) for phrase in config.CAUSAL_PHRASES)
    count = len(words)
    return {
        "personal_reference_per_1000_words": _per_thousand(personal, count),
        "institutional_reference_per_1000_words": _per_thousand(institutional, count),
        "personal_minus_institutional_per_1000_words": _per_thousand(
            personal - institutional, count
        ),
        "hedge_per_1000_words": _per_thousand(hedge, count),
        "passive_proxy_per_1000_words": _per_thousand(passive, count),
        "future_reference_per_1000_words": _per_thousand(future, count),
        "past_reference_per_1000_words": _per_thousand(past, count),
        "future_minus_past_per_1000_words": _per_thousand(future - past, count),
        "causal_attribution_per_1000_words": _per_thousand(causal, count),
    }


def _parenthesis_statistics(text: str) -> tuple[int, int]:
    """Count opening parentheses and maximum balanced nesting depth."""
    openings = 0
    depth = 0
    maximum = 0
    for character in text:
        if character == "(":
            openings += 1
            depth += 1
            maximum = max(maximum, depth)
        elif character == ")" and depth:
            depth -= 1
    return openings, maximum


def supplementary_structure_features(context: TextContext) -> dict[str, float | int]:
    """Measure sentence nesting and late placement as descriptive extensions."""
    counts = [sentence.word_count for sentence in context.sentences]
    word_count = len(context.alphabetic_tokens)
    parentheses, maximum_depth = _parenthesis_statistics(context.cleaned.text)
    long_count = sum(1 for count in counts if count >= LONG_SENTENCE_WORDS)
    very_long_count = sum(1 for count in counts if count >= VERY_LONG_SENTENCE_WORDS)
    return {
        "long_sentence_share_40_words": _safe_ratio(long_count, len(counts)),
        "very_long_sentence_share_60_words": _safe_ratio(very_long_count, len(counts)),
        "maximum_sentence_words": max(counts, default=0),
        "parentheses_per_1000_words": _per_thousand(parentheses, word_count),
        "maximum_parenthesis_depth": maximum_depth,
        "semicolons_per_1000_words": _per_thousand(
            context.cleaned.text.count(";"), word_count
        ),
        "contrast_terms_per_1000_words": _per_thousand(
            _count_token_terms(context.alphabetic_tokens, CONTRAST_TERMS), word_count
        ),
    }


def risk_theme_features(context: TextContext) -> dict[str, object]:
    """Count explicit risk-theme phrases and their document positions."""
    text = context.cleaned.text.casefold()
    threshold = int(len(text) * 0.75)
    themes = {}
    total_mentions = 0
    late_mentions = 0
    for name, phrases in RISK_THEMES.items():
        positions = []
        for phrase in phrases:
            positions.extend(match.start() for match in re.finditer(re.escape(phrase), text))
        positions.sort()
        themes[name] = {
            "mentions": len(positions),
            "first_position_percent": (
                100.0 * _safe_ratio(positions[0], len(text)) if positions else None
            ),
        }
        total_mentions += len(positions)
        late_mentions += sum(1 for position in positions if position >= threshold)
    return {
        "themes": themes,
        "total_mentions": total_mentions,
        "late_quartile_mention_share": _safe_ratio(late_mentions, total_mentions),
        "interpretation": "Explizite Begriffe sind Suchhinweise, keine Ereignislabels.",
    }


def extract_features(context: TextContext, dictionary: LMDictionary) -> dict[str, object]:
    """Calculate all one-document feature groups without probability semantics."""
    return {
        "group_a_scope_specificity": group_a_features(context),
        "group_b_readability": group_b_features(context),
        "group_c_lm_tone": group_c_features(context, dictionary),
        "group_d_rhetorical_proxies": group_d_features(context),
        "supplementary_sentence_structure": supplementary_structure_features(context),
        "risk_theme_mentions": risk_theme_features(context),
    }


def _passage_reasons(sentence: Sentence, text_length: int) -> tuple[int, list[str]]:
    """Score only evidence that is visible inside one bounded passage."""
    lowered = sentence.text.casefold()
    reasons = []
    theme_hits = sum(1 for phrases in RISK_THEMES.values() for phrase in phrases if phrase in lowered)
    if theme_hits:
        reasons.append("explicit_risk_term")
    if sentence.word_count >= LONG_SENTENCE_WORDS:
        reasons.append("long_sentence")
    if sentence.word_count >= VERY_LONG_SENTENCE_WORDS:
        reasons.append("very_long_sentence")
    if any(_count_phrase(sentence.text, term) for term in CONTRAST_TERMS):
        reasons.append("contrastive_language")
    if ";" in sentence.text or "(" in sentence.text:
        reasons.append("nested_structure")
    if text_length and sentence.start / text_length >= 0.75:
        reasons.append("late_document_position")
    score = min(theme_hits, 3) * 4 + len(reasons)
    return score, reasons


def _passage_signal_spans(text: str) -> list[tuple[int, int, int]]:
    """Locate weighted selector signals used to center an oversized passage."""
    lowered = text.casefold()
    spans = []
    for phrases in RISK_THEMES.values():
        for phrase in phrases:
            spans.extend(
                (match.start(), match.end(), 4)
                for match in re.finditer(re.escape(phrase), lowered)
            )
    for term in CONTRAST_TERMS:
        pattern = rf"(?<![a-z]){re.escape(term)}(?![a-z])"
        spans.extend(
            (match.start(), match.end(), 1)
            for match in re.finditer(pattern, lowered)
        )
    spans.extend((index, index + 1, 1) for index, char in enumerate(text) if char in ";(")
    return spans


def _aligned_window(text: str, start: int, end: int) -> tuple[int, int]:
    """Keep a bounded slice on whitespace boundaries whenever possible."""
    original = (start, end)
    if start > 0 and not text[start - 1].isspace():
        while start < end and not text[start].isspace():
            start += 1
    while start < end and text[start].isspace():
        start += 1
    if end < len(text) and not text[end].isspace():
        while end > start and not text[end - 1].isspace():
            end -= 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if start < end else original


def _bounded_sentence(
    sentence: Sentence, token_starts: tuple[int, ...]
) -> tuple[Sentence, bool]:
    """Create an exact trigger-centred window while reusing document token offsets."""
    if len(sentence.text) <= MAX_PASSAGE_CHARACTERS:
        return sentence, False
    maximum_start = len(sentence.text) - MAX_PASSAGE_CHARACTERS
    spans = _passage_signal_spans(sentence.text)
    starts = {0, maximum_start}
    for signal_start, signal_end, _ in spans:
        center = (signal_start + signal_end) // 2
        starts.add(min(max(center - MAX_PASSAGE_CHARACTERS // 2, 0), maximum_start))

    def visible_signal_weight(window_start: int) -> int:
        window_end = window_start + MAX_PASSAGE_CHARACTERS
        return sum(
            weight
            for signal_start, signal_end, weight in spans
            if window_start <= signal_start and signal_end <= window_end
        )

    local_start = min(starts, key=lambda value: (-visible_signal_weight(value), value))
    local_end = local_start + MAX_PASSAGE_CHARACTERS
    local_start, local_end = _aligned_window(sentence.text, local_start, local_end)
    absolute_start = sentence.start + local_start
    absolute_end = sentence.start + local_end
    first_token = bisect_left(token_starts, absolute_start)
    after_last_token = bisect_left(token_starts, absolute_end)
    window = Sentence(
        text=sentence.text[local_start:local_end],
        start=absolute_start,
        end=absolute_end,
        word_count=after_last_token - first_token,
    )
    return window, True


def candidate_passages(context: TextContext) -> list[dict[str, object]]:
    """Select bounded, auditable passages for an optional external LLM."""
    candidates = []
    token_starts = tuple(token.start for token in context.tokens)
    for index, sentence in enumerate(context.sentences):
        bounded, truncated = _bounded_sentence(sentence, token_starts)
        score, reasons = _passage_reasons(bounded, len(context.cleaned.text))
        candidates.append((score, index, bounded, reasons, truncated))
    ranked = sorted(candidates, key=lambda item: (-item[0], item[1]))
    selected = [item for item in ranked if item[0] > 0][:MAX_CANDIDATE_PASSAGES]
    if candidates:
        anchors = {0, len(candidates) // 4, len(candidates) // 2, 3 * len(candidates) // 4, len(candidates) - 1}
        selected_indexes = {item[1] for item in selected}
        for index in sorted(anchors):
            if index not in selected_indexes and len(selected) < MAX_CANDIDATE_PASSAGES:
                candidate = candidates[index]
                selected.append((0, index, candidate[2], ["position_anchor"], candidate[4]))
    selected.sort(key=lambda item: item[2].start)
    return [_passage_payload(number, item, len(context.cleaned.text)) for number, item in enumerate(selected, 1)]


def _passage_payload(number: int, item: tuple, text_length: int) -> dict[str, object]:
    """Convert one selected sentence into a bounded exact-text passage."""
    score, _, sentence, reasons, truncated = item
    return {
        "passage_id": f"P{number:03d}",
        "char_start": sentence.start,
        "char_end": sentence.end,
        "position_percent": 100.0 * _safe_ratio(sentence.start, text_length),
        "selection_score": score,
        "selection_reasons": reasons,
        "text": sentence.text,
        "truncated": truncated,
    }


__all__ = [
    "LMDictionary",
    "TextContext",
    "TextFeatureError",
    "build_context",
    "candidate_passages",
    "extract_features",
    "load_lm_dictionary",
    "syllable_count",
]
