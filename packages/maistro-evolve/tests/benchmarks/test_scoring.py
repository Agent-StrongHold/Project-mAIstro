from __future__ import annotations

import pytest

from maistro_evolve.benchmarks.scoring import (
    _extract_balanced_json,
    _judge_word_verdict,
    _normalize_judge_value,
    _param_value_score,
    _try_parse_json,
    contains_all,
    contains_any,
    count_section,
    ends_with,
    exact_match,
    extract_json_from_response,
    function_call_match,
    is_valid_json,
    json_field_match,
    judge_score,
    not_contains,
    sentence_count,
    starts_with,
    word_count,
)


class TestExtractJsonFromResponseRegressions:
    """Phase 16.5 item 1: extract_json_from_response pattern-order bugs.

    The old implementation tried a non-nesting flat-dict regex before the
    flat-list regex, and used [^{}]* character classes that can't span
    nested braces. Both silently dropped data; see scoring.py history.
    """

    def test_unfenced_multi_call_array_captures_all_elements(self):
        response = 'Sure, here are the calls: [{"name": "first"}, {"name": "second"}]'
        result = extract_json_from_response(response)
        assert result == [{"name": "first"}, {"name": "second"}]

    def test_unfenced_nested_parameters_keeps_outer_name_key(self):
        response = 'Calling it now: {"name": "get_weather", "parameters": {"location": "nyc"}}'
        result = extract_json_from_response(response)
        assert result == {
            "name": "get_weather",
            "parameters": {"location": "nyc"},
        }

    def test_single_unfenced_object_still_works(self):
        response = 'Result: {"status": "ok"}'
        assert extract_json_from_response(response) == {"status": "ok"}

    def test_single_unfenced_list_still_works(self):
        response = "Items: [1, 2, 3]"
        assert extract_json_from_response(response) == [1, 2, 3]

    def test_fenced_json_block_still_preferred_over_balanced_scan(self):
        response = '```json\n{"name": "fenced"}\n```\nAlso mentions {"name": "decoy"} in passing.'
        assert extract_json_from_response(response) == {"name": "fenced"}

    def test_bare_json_with_no_surrounding_text(self):
        response = '{"name": "bare"}'
        assert extract_json_from_response(response) == {"name": "bare"}

    def test_no_json_present_returns_none(self):
        assert extract_json_from_response("just plain text, no json here") is None

    def test_unparseable_braces_returns_none(self):
        assert extract_json_from_response("{not valid json at all") is None


class TestFunctionCallMatchWithNestedParameters:
    """End-to-end: function_call_match relies on extract_json_from_response,
    so the nested-parameter bug previously broke name matching here too."""

    def test_nested_parameters_name_still_matches(self):
        response = 'Calling it now: {"name": "get_weather", "parameters": {"location": "nyc"}}'
        score = function_call_match(response, "get_weather", {"location": "nyc"})
        assert score == 1.0

    def test_multi_call_array_matches_against_first_call(self):
        response = '[{"name": "get_weather"}, {"name": "get_time"}]'
        score = function_call_match(response, "get_weather")
        assert score == 1.0


class TestScoringCompleteContracts:
    def test_text_match_helpers_and_json_predicates(self) -> None:
        assert exact_match("  Hello ", "hello") == 1.0
        assert exact_match("hello", "world") == 0.0
        assert exact_match("world", "hello") == 0.0

        assert contains_any("Alpha Beta", ["gamma", "BETA"]) == 1.0
        assert contains_any("Alpha Beta", ["gamma", "delta"]) == 0.0
        assert contains_any("Alpha", []) == 0.0

        assert contains_all("Alpha Beta", ["alpha", "BETA"]) == 1.0
        assert contains_all("Alpha Beta", ["alpha", "gamma"]) == 0.0

        assert not_contains("Alpha Beta", ["gamma", "delta"]) == 1.0
        assert not_contains("Alpha Beta", ["gamma", "BETA"]) == 0.0

        assert starts_with("  Hello World", "hello") == 1.0
        assert starts_with("Hello World", "world") == 0.0

        assert ends_with("Hello World  ", "WORLD") == 1.0
        assert ends_with("Hello World", "hello") == 0.0

        assert is_valid_json('  {"a": 1}  ') == 1.0
        assert is_valid_json("not json") == 0.0

    def test_json_field_match_bidirectional_contract(self) -> None:
        assert json_field_match('{"status": "ok"}', "status") == 1.0
        assert json_field_match('{"status": null}', "status") == 0.0
        assert json_field_match("{}", "status") == 0.0
        assert json_field_match('{"status": null}', "status", None) == 1.0
        assert json_field_match('{"count": 42}', "count", 42) == 1.0
        assert json_field_match('{"count": 100000}', "count", 100000) == 1.0
        assert json_field_match('{"count": 41}', "count", 42) == 0.0
        assert json_field_match("[1, 2, 3]", "status") == 0.0
        assert json_field_match("{bad", "status") == 0.0

    def test_extract_json_and_balanced_scanner_edge_cases(self) -> None:
        assert _try_parse_json("42") is None
        assert _try_parse_json('"scalar"') is None
        assert _try_parse_json("{bad") is None
        assert _try_parse_json("[1, 2]") == [1, 2]

        assert _extract_balanced_json("no brackets") is None
        assert _extract_balanced_json('x{"a": 1}') == '{"a": 1}'
        assert _extract_balanced_json("x[1, 2]") == "[1, 2]"
        assert _extract_balanced_json("[1, 2]") == "[1, 2]"
        assert _extract_balanced_json('prefix {"a": [1, 2]} suffix') == '{"a": [1, 2]}'
        assert _extract_balanced_json('prefix [{"a": 1}] suffix') == '[{"a": 1}]'
        assert _extract_balanced_json('{"outer": {"inner": 1}} extra') == '{"outer": {"inner": 1}}'
        assert _extract_balanced_json('{"unclosed": 1') is None

        # Fenced block takes precedence even when an unfenced JSON decoy appears BEFORE it.
        assert extract_json_from_response(
            'Decoy {"name": "decoy"} then:\n```json\n{"name": "fenced"}\n```'
        ) == {"name": "fenced"}
        # Generic ``` fence without `json` label, and fallback past invalid fenced block.
        assert extract_json_from_response('```\n{"k": 1}\n```') == {"k": 1}
        assert extract_json_from_response('```json\nnot json\n```\n{"ok": true}') == {"ok": True}
        # Scalar JSON returns None.
        assert extract_json_from_response("123") is None

    def test_function_call_match_all_branches_and_param_scoring(self) -> None:
        assert function_call_match("no json", "fn") == 0.0
        assert function_call_match("[]", "fn") == 0.0
        assert function_call_match("[1, 2]", "fn") == 0.0
        assert function_call_match('[{"name": "only_one"}]', "only_one") == 1.0
        assert function_call_match('{"function": "RunTool"}', "runtool") == 1.0
        assert function_call_match('{"action": "search"}', "search") == 1.0
        assert function_call_match('{"other": "search"}', "search") == 0.0
        assert function_call_match('{"name": "wrong"}', "right") == 0.0
        assert (
            function_call_match('{"name": "fn", "arguments": "not-a-dict"}', "fn", {"a": 1}) == 0.5
        )
        assert function_call_match('{"name": "fn", "args": {}}', "fn", {}) == 1.0
        assert function_call_match('{"name": "fn", "args": {"a": 1}}', "fn", {"a": 1}) == 1.0

        # Mix exact str (1.0), substring str (0.5), missing (0.0), exact int (1.0), wrong int (0.0).
        payload = '{"name": "fn", "arguments": {"a": "NYC", "b": "in nyc today", "d": 7, "e": 8}}'
        expected = {"a": "nyc", "b": "nyc", "c": "missing", "d": 7, "e": 9, "f": "other"}
        # Scores: 1.0 + 0.5 + 0.0 + 1.0 + 0.0 + 0.0 = 2.5 / 6
        assert function_call_match(payload, "fn", expected) == pytest.approx(2.5 / 6.0)
        assert _param_value_score("completely different", "nyc") == 0.0
        assert _param_value_score("bbb", "aaa") == 0.0
        assert _param_value_score(42, "42") == 0.0
        assert _param_value_score(100000, 100000) == 1.0
        assert _param_value_score(100001, 100000) == 0.0
        assert _param_value_score(99999, 100000) == 0.0
        assert _param_value_score(None, "nyc") == 0.0

    def test_sentence_word_and_section_counts(self) -> None:
        assert sentence_count("Hello! World? Done...") == 3
        assert sentence_count("   ") == 0
        assert word_count("one two  three\nfour") == 4
        assert word_count("") == 0

        assert count_section("plain prose") == 0.0
        assert count_section("# One\nbody") == pytest.approx(1.0 / 3.0)
        assert count_section("# One\n## Two") == pytest.approx(2.0 / 3.0)
        assert count_section("# One\n## Two\n### Three") == 1.0
        assert count_section("# 1\n## 2\n### 3\n# 4\n## 5") == 1.0

    def test_judge_score_normalization_labels_words_and_votes(self) -> None:
        assert _normalize_judge_value(-5.0) == 0.0
        assert _normalize_judge_value(-0.01) == 0.0
        assert _normalize_judge_value(0.0) == 0.0
        assert _normalize_judge_value(0.45) == 0.45
        assert _normalize_judge_value(1.0) == 1.0
        assert _normalize_judge_value(1.5) == pytest.approx(0.15)
        assert _normalize_judge_value(7.0) == pytest.approx(0.7)
        assert _normalize_judge_value(10.0) == 1.0
        assert _normalize_judge_value(15.0) == 1.0

        assert _judge_word_verdict("not correct") == 0.0
        assert _judge_word_verdict("incorrect but correct") == 0.0
        assert _judge_word_verdict("partially correct") == 0.5
        assert _judge_word_verdict("correct") == 1.0
        assert _judge_word_verdict("neutral statement") is None

        assert judge_score("   ") == 0.0
        # JSON priority and schema-or-failure contract.
        assert judge_score('{"score": 8}') == pytest.approx(0.8)
        assert judge_score('{"score": 0.6}') == pytest.approx(0.6)
        assert judge_score('{"score": "high"}') == 0.0
        assert judge_score('{"verdict": "correct"}') == 0.0
        assert judge_score("{broken json") == 0.0
        # Labeled score/rating: last mention wins.
        assert judge_score("Score: 2\nRating: 7") == pytest.approx(0.7)
        assert judge_score("score: -3") == 0.0
        # Bare number.
        assert judge_score("8") == pytest.approx(0.8)
        assert judge_score("0.75") == pytest.approx(0.75)
        assert judge_score("-2") == 0.0
        # Word verdicts.
        assert judge_score("This answer is INCORRECT.") == 0.0
        assert judge_score("It is NOT CORRECT.") == 0.0
        assert judge_score("Partially right.") == 0.5
        assert judge_score("The answer is correct!") == 1.0
        # Whole-word yes/no voting (majority required; ties fail; substrings ignored).
        assert judge_score("yes, yes, no") == 1.0
        assert judge_score("yes no") == 0.0
        assert judge_score("no, yes, no") == 0.0
        assert judge_score("eyes have knowledge") == 0.0
        # Kills L168 (actual_val == expected_val -> is) with distinct equal list instances.
        assert _param_value_score([1, 2], [1, 2]) == 1.0
