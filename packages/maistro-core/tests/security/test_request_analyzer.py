"""Tests for maistro.security.request_analyzer.analyze_request_sufficiency.

Ported from Stronghold's tests/agents/{test_request_analyzer,
test_request_sufficiency, test_sufficiency_layers}.py — validates per-task-type
WHAT/WHERE/HOW/CONTEXT signal scoring and the length-floor/heuristic layers,
independent of Gate wiring (see test_gate_sufficiency.py for that).
"""

from __future__ import annotations

from maistro.security.request_analyzer import (
    _confidence_from_signals,
    analyze_request_sufficiency,
)

# ─── Short requests are insufficient ────────────────────────────────────────


class TestShortRequestsInsufficient:
    def test_under_6_words_code_insufficient(self) -> None:
        result = analyze_request_sufficiency("fix login", task_type="code")
        assert not result.sufficient

    def test_3_words_code_insufficient(self) -> None:
        result = analyze_request_sufficiency("fix the bug", task_type="code")
        assert not result.sufficient

    def test_single_word_insufficient(self) -> None:
        result = analyze_request_sufficiency("help", task_type="code")
        assert not result.sufficient

    def test_5_words_code_insufficient(self) -> None:
        result = analyze_request_sufficiency("fix the auth bug please", task_type="code")
        assert not result.sufficient

    def test_low_confidence_for_short(self) -> None:
        result = analyze_request_sufficiency("fix it", task_type="code")
        assert result.confidence < 0.3


# ─── Detailed requests are sufficient ───────────────────────────────────────


class TestDetailedRequestsSufficient:
    def test_file_path_and_action_sufficient(self) -> None:
        result = analyze_request_sufficiency(
            "Write a Python function in auth.py that validates JWT tokens "
            "and returns True for valid tokens, include pytest tests",
            task_type="code",
        )
        assert result.sufficient
        assert result.confidence >= 0.7

    def test_endpoint_with_behavior_sufficient(self) -> None:
        result = analyze_request_sufficiency(
            "Add an endpoint to the FastAPI router that returns 200 with "
            "a JSON body containing user profile data from the database",
            task_type="code",
        )
        assert result.sufficient

    def test_bug_with_location_and_expected(self) -> None:
        result = analyze_request_sufficiency(
            "Fix the bug in middleware/auth.py where the JWT validation "
            "returns 401 even for valid tokens. It should return 200 for valid tokens.",
            task_type="code",
        )
        assert result.sufficient

    def test_high_confidence_for_detailed(self) -> None:
        result = analyze_request_sufficiency(
            "Create a Python class called UserRepository in models/user.py "
            "with CRUD methods that return typed results, add mypy strict checks",
            task_type="code",
        )
        assert result.confidence >= 0.7


# ─── Vague requests surface missing-detail questions ────────────────────────


class TestQuestionsWithoutSpecifics:
    def test_vague_code_request_has_missing(self) -> None:
        result = analyze_request_sufficiency("make it work better", task_type="code")
        assert not result.sufficient
        assert len(result.missing) > 0

    def test_missing_what_category(self) -> None:
        result = analyze_request_sufficiency("the login page needs changes", task_type="code")
        missing_cats = [m.category for m in result.missing]
        assert "what" in missing_cats

    def test_missing_where_category(self) -> None:
        result = analyze_request_sufficiency(
            "fix the 401 error that happens on login",
            task_type="code",
        )
        missing_cats = [m.category for m in result.missing]
        assert "where" in missing_cats

    def test_missing_how_category(self) -> None:
        result = analyze_request_sufficiency(
            "the auth module in auth.py is broken",
            task_type="code",
        )
        missing_cats = [m.category for m in result.missing]
        assert "how" in missing_cats

    def test_missing_questions_are_helpful(self) -> None:
        result = analyze_request_sufficiency("something is wrong with login", task_type="code")
        for detail in result.missing:
            assert len(detail.question) > 10  # Non-trivial question


# ─── Edge cases ──────────────────────────────────────────────────────────────


class TestEdgeCases:
    def test_empty_string(self) -> None:
        result = analyze_request_sufficiency("", task_type="code")
        assert not result.sufficient
        assert result.confidence <= 0.2

    def test_very_long_request(self) -> None:
        long_text = (
            "Write a Python function called merge_sorted_lists in utils/sorting.py "
            "that takes two sorted lists of integers and returns a single merged sorted list. "
            "The function should use type hints and be O(n+m) complexity. "
            "Add pytest tests that verify edge cases like empty lists, single elements, "
            "and lists with duplicate values. Use mypy strict mode. "
            "The function should return a new list, not modify the input lists."
        )
        result = analyze_request_sufficiency(long_text, task_type="code")
        assert result.sufficient
        assert result.confidence >= 0.7

    def test_unicode_content(self) -> None:
        """Unicode/emoji in request text MUST NOT crash the analyzer and MUST
        still produce a well-formed result with in-range confidence and
        a truthy/falsy sufficiency verdict."""
        result = analyze_request_sufficiency(
            "Create a function to validate UTF-8 strings with unicode chars like emoji",
            task_type="code",
        )
        assert result.sufficient is True or result.sufficient is False
        assert 0.0 <= result.confidence <= 1.0
        for detail in result.missing:
            assert detail.category
            assert detail.question

    def test_automation_short_sufficient(self) -> None:
        result = analyze_request_sufficiency("turn on the bedroom fan", task_type="automation")
        assert result.sufficient
        assert result.confidence >= 0.5

    def test_automation_too_short_insufficient(self) -> None:
        result = analyze_request_sufficiency("turn on", task_type="automation")
        assert not result.sufficient

    def test_automation_single_word_insufficient(self) -> None:
        result = analyze_request_sufficiency("lights", task_type="automation")
        assert not result.sufficient


# ─── Signal detection ────────────────────────────────────────────────────────


class TestSignalDetection:
    def test_what_signal_from_action_verb(self) -> None:
        result = analyze_request_sufficiency(
            "implement a new feature for the dashboard to display user stats",
            task_type="code",
        )
        has_what = "what" not in [m.category for m in result.missing]
        assert has_what

    def test_where_signal_from_file_extension(self) -> None:
        result = analyze_request_sufficiency(
            "update the config in settings.py to increase timeout",
            task_type="code",
        )
        missing_cats = [m.category for m in result.missing]
        assert "where" not in missing_cats

    def test_how_signal_from_expected_output(self) -> None:
        result = analyze_request_sufficiency(
            "the function should return True for valid input",
            task_type="code",
        )
        missing_cats = [m.category for m in result.missing]
        assert "how" not in missing_cats

    def test_context_signal_from_framework(self) -> None:
        result = analyze_request_sufficiency(
            "add a FastAPI endpoint that creates new users in PostgreSQL",
            task_type="code",
        )
        assert result.confidence >= 0.5

    def test_combined_signals_high_confidence(self) -> None:
        result = analyze_request_sufficiency(
            "Create a Python endpoint in auth.py that validates JWT tokens "
            "and returns 200 for valid input",
            task_type="code",
        )
        assert result.confidence >= 0.7


# ─── Sufficiency (stronghold's test_request_sufficiency.py subset) ──────────


class TestSufficiency:
    def test_detailed_code_request_is_sufficient(self) -> None:
        result = analyze_request_sufficiency(
            "Write a Python function called is_palindrome that takes a string "
            "and returns True if it reads the same forwards and backwards. "
            "Use type hints. Include pytest tests.",
            task_type="code",
        )
        assert result.sufficient
        assert result.confidence > 0.8

    def test_medium_request_has_some_missing(self) -> None:
        result = analyze_request_sufficiency(
            "the auth middleware returns 401 on valid JWT tokens",
            task_type="code",
        )
        assert len(result.missing) > 0

    def test_automation_request(self) -> None:
        result = analyze_request_sufficiency("turn on the bedroom fan", task_type="automation")
        assert result.sufficient


# ─── Layered sufficiency: length floor -> heuristic (sufficiency_layers) ────


class TestLengthFloor:
    def test_three_words_always_insufficient(self) -> None:
        result = analyze_request_sufficiency("fix the auth", task_type="code")
        assert not result.sufficient

    def test_five_words_still_insufficient(self) -> None:
        result = analyze_request_sufficiency("fix the login page bug", task_type="code")
        assert not result.sufficient

    def test_ten_words_maybe_sufficient(self) -> None:
        result = analyze_request_sufficiency(
            "fix the 401 error in auth.py JWT validation function",
            task_type="code",
        )
        assert result.confidence >= 0.5


class TestHeuristicLayer:
    def test_no_action_verb_insufficient(self) -> None:
        result = analyze_request_sufficiency(
            "the auth middleware in auth.py using JWT tokens",
            task_type="code",
        )
        assert "what" in [m.category for m in result.missing]

    def test_no_location_insufficient(self) -> None:
        result = analyze_request_sufficiency(
            "fix the bug where valid JWT tokens return 401",
            task_type="code",
        )
        assert "where" in [m.category for m in result.missing]

    def test_all_signals_sufficient(self) -> None:
        result = analyze_request_sufficiency(
            "write a function in utils/validators.py that validates email "
            "addresses using regex and returns True for valid emails",
            task_type="code",
        )
        assert result.sufficient
        assert result.confidence >= 0.8


# ─── Conversation-aware confirmation-hijack guard ───────────────────────────


class TestConfirmationHijackGuard:
    def test_confirmation_after_proposal_is_sufficient(self) -> None:
        context = [
            {"role": "user", "content": "Fix the auth bug in auth.py"},
            {
                "role": "assistant",
                "content": (
                    "I'll fix the JWT validation in auth.py. The issue is that expired "
                    "tokens are not being rejected properly. I'll add a check for the "
                    "exp claim and return 401 when it's past the current time. "
                    "Shall I proceed with this approach?"
                ),
            },
        ]
        result = analyze_request_sufficiency(
            "yes do it", task_type="code", conversation_context=context
        )
        assert result.sufficient

    def test_confirmation_after_non_proposal_is_not_hijacked(self) -> None:
        """'yes' after a long NON-proposal response should NOT be treated as
        sufficient confirmation — this is the confirmation-hijack guard."""
        context = [
            {"role": "user", "content": "Tell me about JWT security"},
            {
                "role": "assistant",
                "content": (
                    "JWT tokens use RSA or HMAC signatures to verify identity. "
                    "The payload contains claims like sub, exp, iat. "
                    "Always validate the signature, issuer, and expiration. "
                    "Never store JWTs in localStorage due to XSS risks."
                ),
            },
        ]
        result = analyze_request_sufficiency("yes", task_type="code", conversation_context=context)
        assert not result.sufficient

    def test_confirmation_without_context_is_insufficient(self) -> None:
        result = analyze_request_sufficiency("yes do it", task_type="code")
        assert not result.sufficient


class TestProfilesConfidenceAndConfirmationBoundaries:
    def test_chat_is_always_sufficient_with_exact_confidence(self) -> None:
        res = analyze_request_sufficiency("hi", task_type="chat")
        assert res.sufficient is True
        assert res.confidence == 1.0

    def test_min_words_boundaries_across_profiles(self) -> None:
        # code: min_words=6 (5 fails with exact 0.1, 6 succeeds with all 4 signals)
        res_code_5 = analyze_request_sufficiency("fix auth.py return 200 jwt", task_type="code")
        assert res_code_5.sufficient is False
        assert res_code_5.confidence == 0.1
        res_code_6 = analyze_request_sufficiency("fix auth.py return 200 jwt now", task_type="code")
        assert res_code_6.sufficient is True
        assert res_code_6.confidence == 0.7

        # automation: min_words=3
        res_auto_2 = analyze_request_sufficiency("turn light", task_type="automation")
        assert res_auto_2.sufficient is False
        res_auto_3 = analyze_request_sufficiency("turn on light", task_type="automation")
        assert res_auto_3.sufficient is True
        assert res_auto_3.confidence == 0.7

        # search: min_words=2
        res_search_1 = analyze_request_sufficiency("search", task_type="search")
        assert res_search_1.sufficient is False
        assert res_search_1.confidence == 0.1
        res_search_2 = analyze_request_sufficiency("search docs", task_type="search")
        assert res_search_2.sufficient is True
        assert res_search_2.confidence == 0.7

        # creative: min_words=8, max_missing=0
        res_cre_7 = analyze_request_sufficiency(
            "write story for client formal theme now", task_type="creative"
        )
        assert res_cre_7.sufficient is False
        assert res_cre_7.confidence == 0.1
        res_cre_8_all = analyze_request_sufficiency(
            "write story for client formal theme about dogs", task_type="creative"
        )
        assert res_cre_8_all.sufficient is True
        assert res_cre_8_all.confidence == 0.7
        # 8 words, missing context (1 missing > max_missing=0) -> insufficient despite confidence 0.7
        res_cre_8_miss1 = analyze_request_sufficiency(
            "write story for client formal style right now", task_type="creative"
        )
        assert len(res_cre_8_miss1.missing) == 1
        assert res_cre_8_miss1.confidence == 0.7
        assert res_cre_8_miss1.sufficient is False

        # reasoning: min_words=5 and continues past empty "where" to check "how"
        res_reas_4 = analyze_request_sufficiency("analyze this step brief", task_type="reasoning")
        assert res_reas_4.sufficient is False
        assert res_reas_4.confidence == 0.1
        res_reas_5 = analyze_request_sufficiency(
            "analyze this problem very brief", task_type="reasoning"
        )
        assert res_reas_5.sufficient is True
        assert res_reas_5.confidence == 0.7
        res_reas_miss_how = analyze_request_sufficiency(
            "analyze why the sky looks blue today", task_type="reasoning"
        )
        assert [m.category for m in res_reas_miss_how.missing] == ["how"]

    def test_signal_ratios_confidence_table_and_max_missing_default(self) -> None:
        # 0/4 signals (8 words) -> ratio 0.0 -> confidence 0.1
        r0 = analyze_request_sufficiency(
            "alpha beta gamma delta epsilon zeta eta theta", task_type="code"
        )
        assert len(r0.missing) == 4
        assert r0.confidence == 0.1
        assert r0.sufficient is False

        # 1/4 signals (only "what", 8 words) -> ratio 0.25 -> confidence 0.4
        r1 = analyze_request_sufficiency(
            "fix alpha beta gamma delta epsilon zeta eta", task_type="code"
        )
        assert len(r1.missing) == 3
        assert r1.confidence == 0.4
        assert r1.sufficient is False

        # 2/4 signals ("what"+"where") at 7, 8, 9 words -> confidence 0.5, 0.7, 0.7
        # and still insufficient because default max_missing=1 < 2
        r2_7 = analyze_request_sufficiency(
            "fix auth.py alpha beta gamma delta epsilon", task_type="code"
        )
        assert len(r2_7.missing) == 2
        assert r2_7.confidence == 0.5
        assert r2_7.sufficient is False

        r2_8 = analyze_request_sufficiency(
            "fix auth.py alpha beta gamma delta epsilon zeta", task_type="code"
        )
        assert len(r2_8.missing) == 2
        assert r2_8.confidence == 0.7
        assert r2_8.sufficient is False

        r2_9 = analyze_request_sufficiency(
            "fix auth.py alpha beta gamma delta epsilon zeta eta", task_type="code"
        )
        assert len(r2_9.missing) == 2
        assert r2_9.confidence == 0.7
        assert r2_9.sufficient is False

        # 3/4 signals ("what"+"where"+"how") at 9, 10, 11 words -> confidence 0.7, 0.9, 0.9
        r3_9 = analyze_request_sufficiency(
            "fix auth.py return 200 alpha beta gamma delta epsilon", task_type="code"
        )
        assert len(r3_9.missing) == 1
        assert r3_9.confidence == 0.7
        assert r3_9.sufficient is True

        r3_10 = analyze_request_sufficiency(
            "fix auth.py return 200 alpha beta gamma delta epsilon zeta", task_type="code"
        )
        assert len(r3_10.missing) == 1
        assert r3_10.confidence == 0.9
        assert r3_10.sufficient is True

        r3_11 = analyze_request_sufficiency(
            "fix auth.py return 200 alpha beta gamma delta epsilon zeta eta", task_type="code"
        )
        assert len(r3_11.missing) == 1
        assert r3_11.confidence == 0.9
        assert r3_11.sufficient is True

        # Direct continuous-threshold checks on _confidence_from_signals
        assert _confidence_from_signals(0.6, 8) == 0.7
        assert _confidence_from_signals(0.6, 7) == 0.5
        assert _confidence_from_signals(0.3, 12) == 0.4
        assert _confidence_from_signals(0.25, 12) == 0.4
        assert _confidence_from_signals(0.24, 12) == 0.1

    def test_confirmation_word_limit_role_filtering_proposal_length_and_recency(self) -> None:
        proposal_15 = (
            "I'll update the auth handler now so that it validates expired tokens properly shall I"
        )
        assert len(proposal_15.split()) == 15
        proposal_14 = (
            "I'll update the auth handler now so it validates expired tokens properly shall I"
        )
        assert len(proposal_14.split()) == 14
        proposal_16 = "I'll update the auth handler right now so that it validates expired tokens properly shall I"
        assert len(proposal_16.split()) == 16

        # Non-interned "assistant" role kills == -> is
        role_assistant = "".join(["assis", "tant"])
        ctx_15 = [{"role": role_assistant, "content": proposal_15}]

        # Exact 10-word confirmation -> sufficient with exact confidence 0.85
        confirm_10 = "yes please go ahead and do that exact thing now"
        assert len(confirm_10.split()) == 10
        res_10 = analyze_request_sufficiency(
            confirm_10, task_type="code", conversation_context=ctx_15
        )
        assert res_10.sufficient is True
        assert res_10.confidence == 0.85

        # 11-word confirmation -> rejected as confirmation
        confirm_11 = "yes please go ahead and do that exact same thing now"
        assert len(confirm_11.split()) == 11
        res_11 = analyze_request_sufficiency(
            confirm_11, task_type="code", conversation_context=ctx_15
        )
        assert res_11.sufficient is False
        assert res_11.confidence != 0.85

        # Short non-confirmation text after proposal -> rejected
        res_non_confirm = analyze_request_sufficiency(
            "maybe later", task_type="code", conversation_context=ctx_15
        )
        assert res_non_confirm.sufficient is False

        # Proposal length boundaries: 14 rejected, 16 accepted
        res_p14 = analyze_request_sufficiency(
            "yes",
            task_type="code",
            conversation_context=[{"role": "assistant", "content": proposal_14}],
        )
        assert res_p14.sufficient is False
        res_p16 = analyze_request_sufficiency(
            "yes",
            task_type="code",
            conversation_context=[{"role": "assistant", "content": proposal_16}],
        )
        assert res_p16.sufficient is True
        assert res_p16.confidence == 0.85

        # Non-assistant roles lexicographically above ("user") and below ("admin") must not match
        for bad_role in ("user", "admin"):
            res_bad_role = analyze_request_sufficiency(
                "yes",
                task_type="code",
                conversation_context=[{"role": bad_role, "content": proposal_15}],
            )
            assert res_bad_role.sufficient is False

        # Only the MOST RECENT assistant message is checked (break, not continue)
        stale_proposal_ctx = [
            {"role": "assistant", "content": proposal_15},
            {"role": "user", "content": "Tell me about something unrelated instead"},
            {
                "role": "assistant",
                "content": (
                    "JWT tokens use RSA or HMAC signatures to verify identity and never "
                    "store secrets in browser localStorage because of XSS exposure risks."
                ),
            },
        ]
        res_stale = analyze_request_sufficiency(
            "yes", task_type="code", conversation_context=stale_proposal_ctx
        )
        assert res_stale.sufficient is False
