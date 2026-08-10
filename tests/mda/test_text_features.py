"""Exact-value tests for deterministic one-document MD&A features."""

from __future__ import annotations

import csv
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tenk_analyzer.mda import config, text_features


class TextFeatureTests(unittest.TestCase):
    """Pin formulas, cleaning order, and evidence passage offsets."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.dictionary_path = Path(self.temporary.name) / "lm.csv"
        self._write_dictionary()
        self.dictionary = text_features.load_lm_dictionary(str(self.dictionary_path))

    def tearDown(self) -> None:
        text_features.load_lm_dictionary.cache_clear()
        self.temporary.cleanup()

    def _write_dictionary(
        self, rows: list[tuple[str, set[str]]] | None = None
    ) -> None:
        rows = rows or [
            ("MAY", {"Uncertainty", "Weak_Modal"}),
            ("DECLINE", {"Negative"}),
            ("LOSS", {"Negative"}),
            ("CONSTRAINED", {"Constraining"}),
        ]
        with self.dictionary_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=config.LM_EXPECTED_HEADERS)
            writer.writeheader()
            for number, (word, memberships) in enumerate(rows, 1):
                row = {name: "0" for name in config.LM_EXPECTED_HEADERS}
                row.update({"Word": word, "Seq_num": str(number), "Syllables": "1"})
                for membership in memberships:
                    row[membership] = "1"
                writer.writerow(row)

    def test_cleaning_and_a_to_d_exact_counts(self) -> None:
        raw = (
            "We may decline. The Company was constrained by loss. "
            "##TABLE_START $100 20% ##TABLE_END"
        )
        context = text_features.build_context(raw)
        features = text_features.extract_features(context, self.dictionary)
        group_a = features["group_a_scope_specificity"]
        group_c = features["group_c_lm_tone"]
        group_d = features["group_d_rhetorical_proxies"]

        self.assertEqual(11, group_a["word_count"])
        self.assertEqual(2, group_a["sentence_count"])
        self.assertEqual(2, group_a["table_marker_count"])
        self.assertAlmostEqual(1 / 11, group_a["money_token_share"])
        self.assertAlmostEqual(1 / 11, group_a["percent_token_share"])
        self.assertEqual(2, group_c["counts"]["negative"])
        self.assertEqual(1, group_c["counts"]["uncertainty"])
        self.assertEqual(1, group_c["counts"]["weak_modal"])
        self.assertEqual(-1.0, group_c["tone_positive_minus_negative"])
        self.assertGreater(group_d["institutional_reference_per_1000_words"], 0.0)
        self.assertGreater(group_d["passive_proxy_per_1000_words"], 0.0)

    def test_nested_long_sentence_is_visible_but_not_a_probability(self) -> None:
        words = ["operation"] * 61
        raw = "(" + " ".join(words[:30]) + " (" + " ".join(words[30:]) + "))."
        context = text_features.build_context(raw)
        features = text_features.extract_features(context, self.dictionary)
        structure = features["supplementary_sentence_structure"]

        self.assertEqual(1.0, structure["very_long_sentence_share_60_words"])
        self.assertEqual(2, structure["maximum_parenthesis_depth"])
        self.assertNotIn("probability", features)

    def test_candidate_quotes_match_cleaned_text_and_offsets(self) -> None:
        raw = "Routine operations continued. However, liquidity declined late in the year."
        context = text_features.build_context(raw)
        passages = text_features.candidate_passages(context)

        self.assertTrue(passages)
        for passage in passages:
            start = passage["char_start"]
            end = passage["char_end"]
            self.assertEqual(passage["text"], context.cleaned.text[start:end])
        selected = next(item for item in passages if "liquidity" in item["text"])
        self.assertIn("explicit_risk_term", selected["selection_reasons"])
        self.assertIn("contrastive_language", selected["selection_reasons"])

    def test_sentence_boundaries_cover_common_sec_punctuation(self) -> None:
        cases = {
            "U.S. GAAP results improved. Management agreed.": [
                "U.S. GAAP results improved.",
                "Management agreed.",
            ],
            "Acme Inc. reported revenue of 1.25 million. Results improved.": [
                "Acme Inc. reported revenue of 1.25 million.",
                "Results improved.",
            ],
            'Risk remained. "management expected improvement."': [
                "Risk remained.",
                '"management expected improvement."',
            ],
            "Risk remained. (management expected improvement.)": [
                "Risk remained.",
                "(management expected improvement.)",
            ],
            "Risk remained. however, management expected improvement.": [
                "Risk remained.",
                "however, management expected improvement.",
            ],
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                context = text_features.build_context(raw)
                self.assertEqual(expected, [sentence.text for sentence in context.sentences])

    def test_context_and_passage_selection_tokenize_document_once(self) -> None:
        raw = "U.S. operations continued. However, liquidity declined."
        with mock.patch.object(
            text_features, "tokenize", wraps=text_features.tokenize
        ) as tokenize:
            context = text_features.build_context(raw)
            text_features.candidate_passages(context)
        self.assertEqual(1, tokenize.call_count)

    def test_dictionary_replacement_at_same_path_invalidates_cache_and_hash(self) -> None:
        before = self.dictionary
        before_size = self.dictionary_path.stat().st_size
        self._write_dictionary(
            [
                ("MAY", {"Uncertainty", "Weak_Modal"}),
                ("DECLINE", {"Positive"}),
                ("LOSS", {"Negative"}),
                ("CONSTRAINED", {"Constraining"}),
            ]
        )

        after = text_features.load_lm_dictionary(str(self.dictionary_path))

        self.assertEqual(before_size, self.dictionary_path.stat().st_size)
        self.assertNotEqual(before.sha256, after.sha256)
        self.assertNotIn("decline", after.categories["negative"])
        self.assertIn("decline", after.categories["positive"])
        self.assertEqual(
            hashlib.sha256(self.dictionary_path.read_bytes()).hexdigest(),
            after.sha256,
        )

    def test_long_passage_window_keeps_trigger_and_exact_offsets(self) -> None:
        raw = ("ordinary discussion " * 80) + "liquidity default."
        context = text_features.build_context(raw)
        passage = next(
            item
            for item in text_features.candidate_passages(context)
            if "explicit_risk_term" in item["selection_reasons"]
        )

        self.assertTrue(passage["truncated"])
        self.assertLessEqual(len(passage["text"]), text_features.MAX_PASSAGE_CHARACTERS)
        self.assertIn("liquidity", passage["text"])
        self.assertIn("default", passage["text"])
        self.assertEqual(
            passage["text"],
            context.cleaned.text[passage["char_start"]:passage["char_end"]],
        )

    def test_empty_document_has_only_finite_zero_denominators(self) -> None:
        context = text_features.build_context("")
        features = text_features.extract_features(context, self.dictionary)

        self.assertEqual(0, features["group_a_scope_specificity"]["word_count"])
        self.assertTrue(features["group_c_lm_tone"]["tone_denominator_empty"])
        self.assertEqual(0.0, features["group_c_lm_tone"]["tone_positive_minus_negative"])

    def test_missing_dictionary_headers_are_rejected(self) -> None:
        bad_path = Path(self.temporary.name) / "bad.csv"
        bad_path.write_text("Word,Negative\nLOSS,1\n", encoding="utf-8")

        with self.assertRaisesRegex(text_features.TextFeatureError, "Wörterbuchfelder fehlen"):
            text_features.load_lm_dictionary(str(bad_path))


if __name__ == "__main__":
    unittest.main()
