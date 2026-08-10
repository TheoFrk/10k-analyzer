"""Snapshot, separation, and CLI tests for single-filing MD&A analysis."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tenk_analyzer.mda import analysis, openai_responses


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "mda_analysis"
EXPECTED = json.loads((EXAMPLES / "expected_results.json").read_text(encoding="utf-8"))


def iter_keys(value: object):
    """Yield nested mapping keys for namespace guardrail assertions."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from iter_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from iter_keys(child)


def replay_payload(offline: dict[str, object]) -> dict[str, object]:
    """Build one valid raw evidence-only LLM fixture from a local passage."""
    passage = next(
        item
        for item in offline["candidate_passages"]
        if "temporary waiver" in item["text"]
    )
    return {
        "topics": [
            {
                "category": "debt_covenant",
                "direction": "risk",
                "time_horizon": "near_term",
                "passage_id": passage["passage_id"],
                "evidence_quote": "temporary waiver",
            }
        ]
    }


def mocked_live_result(request: object) -> dict[str, object]:
    """Build one network-free full result with genuine current live metadata."""
    offline = analysis.analyze_request(request)
    passages = offline["candidate_passages"]
    llm = openai_responses.validate_output(replay_payload(offline), passages)
    llm.update(
        {
            "status": "available_unreviewed",
            "provider": "openai",
            "requested_model": openai_responses.DEFAULT_MODEL,
            "returned_model": openai_responses.DEFAULT_MODEL,
            "response_id": "resp_test_fixture",
            "prompt_version": openai_responses.PROMPT_VERSION,
            "prompt_sha256": openai_responses.prompt_sha256(),
            "schema_version": openai_responses.SCHEMA_VERSION,
            "schema_sha256": openai_responses.schema_sha256(),
            "store_requested": False,
            "input_passage_count": len(passages),
            "input_character_count": sum(len(str(item["text"])) for item in passages),
            "usage": None,
        }
    )
    with (
        mock.patch.object(openai_responses, "resolve_api_key", return_value="sk-test"),
        mock.patch.object(openai_responses, "analyze_passages", return_value=llm),
    ):
        return analysis.analyze_request(request, send_to_openai=True)


class MDAAnalysisSnapshotTests(unittest.TestCase):
    """Pin the real Apple case, three synthetic profiles, and target separation."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.results = {}
        for filename in EXPECTED["cases"]:
            request = analysis.read_json(EXAMPLES / filename)
            cls.results[filename] = analysis.analyze_request(request)

    def test_expected_values(self) -> None:
        for filename, expected in EXPECTED["cases"].items():
            with self.subTest(filename=filename):
                result = self.results[filename]
                signals = result["mda_research_signals"]
                scope = signals["group_a_scope_specificity"]
                tone = signals["group_c_lm_tone"]["rates"]
                structure = signals["supplementary_sentence_structure"]
                themes = signals["risk_theme_mentions"]
                self.assertEqual(expected["cleaned_mda_sha256"], result["document"]["cleaned_mda_sha256"])
                self.assertEqual(expected["word_count"], scope["word_count"])
                self.assertEqual(expected["sentence_count"], scope["sentence_count"])
                self.assertEqual(expected["risk_theme_mentions"], themes["total_mentions"])
                self.assertEqual(expected["late_quartile_mention_share"], themes["late_quartile_mention_share"])
                self.assertEqual(expected["negative_per_1000_words"], tone["negative_per_1000_words"])
                self.assertEqual(expected["uncertainty_per_1000_words"], tone["uncertainty_per_1000_words"])
                self.assertEqual(
                    expected["very_long_sentence_share_60_words"],
                    structure["very_long_sentence_share_60_words"],
                )

    def test_ordered_synthetic_profiles_show_different_signal_types(self) -> None:
        clear = self.results["fictional_clear_request.json"]["mda_research_signals"]
        layered = self.results["fictional_layered_request.json"]["mda_research_signals"]
        distress = self.results["fictional_explicit_distress_request.json"]["mda_research_signals"]

        self.assertGreater(
            layered["supplementary_sentence_structure"]["very_long_sentence_share_60_words"],
            clear["supplementary_sentence_structure"]["very_long_sentence_share_60_words"],
        )
        self.assertGreater(
            layered["group_c_lm_tone"]["rates"]["uncertainty_per_1000_words"],
            clear["group_c_lm_tone"]["rates"]["uncertainty_per_1000_words"],
        )
        self.assertGreater(
            distress["group_c_lm_tone"]["rates"]["negative_per_1000_words"],
            layered["group_c_lm_tone"]["rates"]["negative_per_1000_words"],
        )

    def test_apple_case_is_real_and_bound_to_the_sec_source(self) -> None:
        result = self.results["apple_2024_request.json"]

        self.assertFalse(result["document"]["is_fictional"])
        self.assertEqual("0000320193", result["document"]["cik"])
        self.assertEqual(2024, result["document"]["fiscal_year"])
        self.assertEqual(
            "https://www.sec.gov/Archives/edgar/data/320193/"
            "000032019324000123/0000320193-24-000123.txt",
            result["document"]["source_url"],
        )

    def test_offline_default_has_no_llm_or_probability_namespace(self) -> None:
        result = self.results["fictional_layered_request.json"]
        self.assertEqual(
            {"status": "not_requested", "external_transmission": False},
            result["llm_evidence"],
        )
        forbidden = {"probability", "bankruptcy_pd12m", "fraud_probability"}
        self.assertTrue(forbidden.isdisjoint(set(iter_keys(result))))

    def test_short_amendment_is_visibly_ineligible(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_clear_request.json")
        request["filing"]["mda"] = "Short disclosure."
        request["filing"]["filing_type"] = "10-K/A"
        result = analysis.analyze_request(request)

        quality = result["data_quality"]
        self.assertFalse(quality["passes_formal_aaer_filing_filters"])
        self.assertEqual(2, len(quality["formal_filter_failures"]))

    def test_precomputed_llm_requires_exact_local_quote(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_layered_request.json")
        offline = analysis.analyze_request(request)
        passage = next(
            item
            for item in offline["candidate_passages"]
            if "temporary waiver" in item["text"]
        )
        quote = "temporary waiver"
        payload = replay_payload(offline)
        result = analysis.analyze_request(
            request,
            precomputed_llm=payload,
            precomputed_path=Path("fixture.json"),
        )
        topic = result["llm_evidence"]["topics"][0]

        self.assertEqual("precomputed_unreviewed", result["llm_evidence"]["status"])
        self.assertEqual(
            quote,
            next(
                item["text"] for item in result["candidate_passages"]
                if item["passage_id"] == topic["passage_id"]
            )[topic["char_start"] - passage["char_start"]:topic["char_end"] - passage["char_start"]],
        )

    def test_full_enriched_output_can_be_replayed_against_same_document(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_layered_request.json")
        offline = analysis.analyze_request(request)
        first = analysis.analyze_request(request, precomputed_llm=replay_payload(offline))
        second = analysis.analyze_request(request, precomputed_llm=first)

        self.assertEqual("precomputed_unreviewed", second["llm_evidence"]["status"])
        self.assertEqual(first["llm_evidence"]["summary_de"], second["llm_evidence"]["summary_de"])
        self.assertEqual(
            first["llm_evidence"]["topics"][0]["evidence_quote"],
            second["llm_evidence"]["topics"][0]["evidence_quote"],
        )

    def test_full_replay_rejects_tampered_analyzer_and_offline_provenance(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_layered_request.json")
        offline = analysis.analyze_request(request)
        full = analysis.analyze_request(request, precomputed_llm=replay_payload(offline))
        mutations = (
            ("top-level schema version", lambda value: value.__setitem__("schema_version", 2)),
            ("boolean top-level version", lambda value: value.__setitem__("schema_version", True)),
            ("analysis type", lambda value: value.__setitem__("analysis_type", "foreign")),
            (
                "provider",
                lambda value: value["llm_evidence"].__setitem__("provider", "openai"),
            ),
            (
                "status",
                lambda value: value["llm_evidence"].__setitem__(
                    "status", "available_unreviewed"
                ),
            ),
            (
                "live flag",
                lambda value: value["llm_evidence"].__setitem__("is_live", True),
            ),
            (
                "LLM schema version",
                lambda value: value["llm_evidence"].__setitem__("schema_version", 999),
            ),
            (
                "floating LLM schema version",
                lambda value: value["llm_evidence"].__setitem__("schema_version", 2.0),
            ),
            (
                "LLM schema hash",
                lambda value: value["llm_evidence"].__setitem__(
                    "schema_sha256", "0" * 64
                ),
            ),
            (
                "transmission flag",
                lambda value: value["llm_evidence"].__setitem__(
                    "external_transmission", True
                ),
            ),
        )

        for name, mutate in mutations:
            with self.subTest(name=name):
                tampered = json.loads(json.dumps(full))
                mutate(tampered)
                with self.assertRaises(analysis.MDAAnalysisError):
                    analysis.analyze_request(request, precomputed_llm=tampered)

    def test_full_live_replay_validates_current_prompt_schema_model_and_flags(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_layered_request.json")
        full = mocked_live_result(request)

        replayed = analysis.analyze_request(request, precomputed_llm=full)
        self.assertEqual("precomputed_unreviewed", replayed["llm_evidence"]["status"])

        mutations = (
            ("provider", "provider", "offline_fixture"),
            ("status", "status", "precomputed_unreviewed"),
            ("live flag", "is_live", False),
            ("LLM schema version", "schema_version", 1),
            ("LLM schema hash", "schema_sha256", "0" * 64),
            ("prompt version", "prompt_version", "old_prompt"),
            ("prompt hash", "prompt_sha256", "0" * 64),
            ("requested model", "requested_model", "gpt-4"),
            ("returned model", "returned_model", "gpt-4"),
            ("store flag", "store_requested", True),
            ("transmission flag", "external_transmission", False),
            ("passage count", "input_passage_count", 0),
            ("character count", "input_character_count", 0),
        )
        for name, field, replacement in mutations:
            with self.subTest(name=name):
                tampered = json.loads(json.dumps(full))
                tampered["llm_evidence"][field] = replacement
                with self.assertRaises(analysis.MDAAnalysisError):
                    analysis.analyze_request(request, precomputed_llm=tampered)

    def test_full_replay_from_another_document_is_rejected(self) -> None:
        layered_request = analysis.read_json(EXAMPLES / "fictional_layered_request.json")
        layered_offline = analysis.analyze_request(layered_request)
        enriched = analysis.analyze_request(
            layered_request,
            precomputed_llm=replay_payload(layered_offline),
        )
        clear_request = analysis.read_json(EXAMPLES / "fictional_clear_request.json")

        with self.assertRaisesRegex(analysis.MDAAnalysisError, "anderen MD&A"):
            analysis.analyze_request(clear_request, precomputed_llm=enriched)

    def test_standalone_enriched_or_hybrid_replay_is_rejected(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_layered_request.json")
        offline = analysis.analyze_request(request)
        raw = replay_payload(offline)
        hybrid = dict(raw)
        hybrid["status"] = "available_unreviewed"

        with self.assertRaisesRegex(analysis.MDAAnalysisError, "rohe Modell-JSON"):
            analysis.analyze_request(request, precomputed_llm=hybrid)

        enriched = analysis.analyze_request(request, precomputed_llm=raw)["llm_evidence"]
        with self.assertRaisesRegex(analysis.MDAAnalysisError, "rohe Modell-JSON"):
            analysis.analyze_request(request, precomputed_llm=enriched)


class MDAAnalysisCLITests(unittest.TestCase):
    """Keep online transmission explicit and human output understandable."""

    def test_offline_cli_never_calls_network(self) -> None:
        stdout = io.StringIO()
        with mock.patch(
            "tenk_analyzer.mda.openai_responses._default_open",
            side_effect=AssertionError("network"),
        ):
            with contextlib.redirect_stdout(stdout):
                status = analysis.main(
                    [str(EXAMPLES / "fictional_layered_request.json"), "--human"]
                )
        self.assertEqual(0, status)
        self.assertIn("keine Wahrscheinlichkeit", stdout.getvalue())
        self.assertIn("keine Daten extern übertragen", stdout.getvalue())
        self.assertIn("fiktiver Testfall", stdout.getvalue())
        self.assertIn("Absichernde Formulierungen", stdout.getvalue())
        self.assertIn("Kreditauflagen und Covenants", stdout.getvalue())

    def test_human_llm_output_uses_plain_german_labels_and_limits(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_layered_request.json")
        offline = analysis.analyze_request(request)
        result = analysis.analyze_request(
            request,
            precomputed_llm=replay_payload(offline),
        )
        rendered = analysis.render_human(result)

        self.assertIn("Kreditauflagen und Covenants", rendered)
        self.assertIn("belastender Hinweis", rendered)
        self.assertIn("kurzfristig", rendered)
        self.assertIn("Grenzen der LLM-Ausgabe", rendered)
        self.assertIn("Menschliche Prüfung erforderlich: ja", rendered)
        self.assertIn("automatisierte Kreditentscheidung freigegeben: nein", rendered)
        self.assertNotIn("precomputed_unreviewed", rendered)
        self.assertNotIn("refinancing_maturity", rendered)

    def test_unknown_request_field_is_controlled_error(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_clear_request.json")
        request["unexpected"] = True
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "request.json"
            path.write_text(json.dumps(request), encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                status = analysis.main([str(path)])
        self.assertEqual(2, status)
        self.assertIn("unbekannt", stderr.getvalue())

    def test_non_10k_form_is_controlled_error(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_clear_request.json")
        request["filing"]["filing_type"] = "8-K"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "request.json"
            path.write_text(json.dumps(request), encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                status = analysis.main([str(path)])
        self.assertEqual(2, status)
        self.assertIn("10-K-Familie", stderr.getvalue())

    def test_historical_10k_family_forms_are_accepted(self) -> None:
        for filing_type in (
            "10-K", "10-K/A", "10-K405", "10-K405/A", "10-KSB", "10-KSB/A",
            "10-KT", "10-KT/A", "10-KT405", "10-KT405/A", "10KSB", "10KSB/A",
            "10KSB40", "10KSB40/A", "10KT405", "10KT405/A",
        ):
            with self.subTest(filing_type=filing_type):
                request = analysis.read_json(EXAMPLES / "fictional_clear_request.json")
                request["filing"]["filing_type"] = filing_type
                _, record = analysis.validate_request(request)
                self.assertEqual(filing_type, record.filing_type)

    def test_direct_api_rejects_conflicting_llm_modes_and_offline_model(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_layered_request.json")
        offline = analysis.analyze_request(request)
        replay = replay_payload(offline)

        with self.assertRaisesRegex(analysis.MDAAnalysisError, "schließen einander aus"):
            analysis.analyze_request(
                request,
                send_to_openai=True,
                precomputed_llm=replay,
            )
        with self.assertRaisesRegex(analysis.MDAAnalysisError, "--llm-model"):
            analysis.analyze_request(request, llm_model=openai_responses.DEFAULT_MODEL)
        with self.assertRaisesRegex(analysis.MDAAnalysisError, "--llm-model"):
            analysis.analyze_request(
                request,
                precomputed_llm=replay,
                llm_model=openai_responses.DEFAULT_MODEL,
            )

    def test_cli_rejects_llm_model_without_online_send_flag(self) -> None:
        request_path = EXAMPLES / "fictional_layered_request.json"
        replay_path = EXAMPLES / "fictional_layered_llm_response.json"
        for extra_args in ((), ("--llm-response", str(replay_path))):
            with self.subTest(extra_args=extra_args):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    status = analysis.main(
                        [
                            str(request_path),
                            "--llm-model",
                            openai_responses.DEFAULT_MODEL,
                            *extra_args,
                        ]
                    )
                self.assertEqual(2, status)
                self.assertIn("--send-text-to-openai", stderr.getvalue())

    def test_schema_version_must_be_an_integer(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_clear_request.json")
        request["schema_version"] = 1.0

        with self.assertRaisesRegex(analysis.MDAAnalysisError, "schema_version"):
            analysis.validate_request(request)

    def test_metadata_terminal_injection_is_rejected(self) -> None:
        for injected in ("ACME\n12M-Insolvenz-PD: 99 %", "ACME\x1b[2J"):
            with self.subTest(injected=repr(injected)):
                request = analysis.read_json(EXAMPLES / "fictional_clear_request.json")
                request["filing"]["name"] = injected
                with self.assertRaisesRegex(analysis.MDAAnalysisError, "Steuerzeichen"):
                    analysis.validate_request(request)

    def test_lone_surrogate_mda_is_a_controlled_error(self) -> None:
        request = analysis.read_json(EXAMPLES / "fictional_clear_request.json")
        request["filing"]["mda"] = "invalid \ud800 text"

        with self.assertRaisesRegex(analysis.MDAAnalysisError, "Unicode"):
            analysis.validate_request(request)

    def test_pathological_json_numbers_and_depth_are_controlled(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            huge_number = Path(directory) / "huge-number.json"
            huge_number.write_text('{"n":' + "9" * 5_000 + "}", encoding="utf-8")
            with self.assertRaises(analysis.MDAAnalysisError):
                analysis.read_json(huge_number)

            deeply_nested = Path(directory) / "deep.json"
            deeply_nested.write_text("[" * 2_000 + "]" * 2_000, encoding="utf-8")
            with self.assertRaises(analysis.MDAAnalysisError):
                analysis.read_json(deeply_nested)

    def test_duplicate_key_error_does_not_echo_control_characters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.json"
            path.write_text('{"bad\\u001b":1,"bad\\u001b":2}', encoding="utf-8")
            with self.assertRaises(analysis.MDAAnalysisError) as caught:
                analysis.read_json(path)
        self.assertNotIn("\x1b", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
