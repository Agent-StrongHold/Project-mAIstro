"""Tests for error classification pipeline."""

from __future__ import annotations

import dataclasses
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from maistro.resilience import classifier as classifier_mod
from maistro.resilience.classifier import (
    _PERMANENT_HTTP_CODES,
    ClassifiedError,
    ErrorCategory,
    _classify_402,
    _classify_by_message_patterns,
    _classify_by_status,
    _classify_network,
    _extract_retry_after,
    _extract_status_code,
    _infer_context_overflow,
    _retry_after_from_headers,
    classify_error,
)


class _HttpError(Exception):
    def __init__(self, message: str, status_code: int, headers: dict | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response = type("Resp", (), {"status_code": status_code, "headers": headers or {}})


class _Timeout(Exception):
    pass


class _RemoteProtocol(Exception):
    pass


class _JsonDecode(Exception):
    pass


class _GenericWithCause(Exception):
    pass


class TestClassifyByHttpStatus:
    def test_429_rate_limit(self):
        err = _HttpError("Rate limit exceeded", 429)
        r = classify_error(err, provider="openai")
        assert r.category == ErrorCategory.RATE_LIMIT
        assert r.retryable is True
        assert r.should_fallback is True
        assert r.should_rotate_credential is True

    def test_429_with_retry_after_header(self):
        err = _HttpError("Slow down", 429, headers={"retry-after": "30"})
        r = classify_error(err)
        assert r.category == ErrorCategory.RATE_LIMIT
        assert r.retry_after_seconds == 30.0

    def test_402_billing_exhausted(self):
        err = _HttpError("Insufficient credits", 402)
        r = classify_error(err)
        assert r.category == ErrorCategory.BILLING
        assert r.retryable is False

    def test_402_usage_limit_transient(self):
        err = _HttpError("Usage limit, try again in 5 minutes", 402)
        r = classify_error(err)
        assert r.category == ErrorCategory.RATE_LIMIT
        assert r.retryable is True
        assert r.should_rotate_credential is True

    def test_401_auth(self):
        err = _HttpError("Invalid API key", 401)
        r = classify_error(err)
        assert r.category == ErrorCategory.AUTH
        assert r.should_rotate_credential is True
        assert r.retryable is False

    def test_403_auth(self):
        err = _HttpError("Forbidden", 403)
        r = classify_error(err)
        assert r.category == ErrorCategory.AUTH

    def test_404_model_not_found(self):
        err = _HttpError("Model gpt-99 not found", 404)
        r = classify_error(err)
        assert r.category == ErrorCategory.MODEL_NOT_FOUND
        assert r.should_fallback is True

    def test_500_transient(self):
        err = _HttpError("Internal server error", 500)
        r = classify_error(err)
        assert r.category == ErrorCategory.TRANSIENT
        assert r.retryable is True
        assert r.should_fallback is True

    def test_502_transient(self):
        err = _HttpError("Bad gateway", 502)
        r = classify_error(err)
        assert r.category == ErrorCategory.TRANSIENT
        assert r.retryable is True

    def test_503_transient(self):
        err = _HttpError("Service unavailable", 503)
        r = classify_error(err)
        assert r.category == ErrorCategory.TRANSIENT

    def test_400_context_overflow(self):
        err = _HttpError("Request too large: maximum context length exceeded", 400)
        r = classify_error(err, context_usage_pct=0.8)
        assert r.category == ErrorCategory.CONTEXT_OVERFLOW
        assert r.should_compress is True

    def test_400_generic(self):
        err = _HttpError("Bad request: invalid parameter", 400)
        r = classify_error(err)
        assert r.category == ErrorCategory.PROVIDER
        assert r.retryable is False


class TestClassifyByExceptionType:
    def test_connection_error(self):
        err = ConnectionError("Connection reset by peer")
        r = classify_error(err)
        assert r.category == ErrorCategory.NETWORK
        assert r.retryable is True
        assert r.should_fallback is True

    def test_timeout_error(self):
        err = TimeoutError("Read timed out")
        r = classify_error(err)
        assert r.category == ErrorCategory.TIMEOUT
        assert r.retryable is True

    def test_custom_timeout_class(self):
        err = _Timeout("Connection timed out after 30s")
        r = classify_error(err)
        assert r.category == ErrorCategory.TIMEOUT
        assert r.retryable is True

    def test_remote_protocol_high_context(self):
        err = _RemoteProtocol("Server disconnected")
        r = classify_error(err, context_usage_pct=0.8, request_messages=250)
        assert r.category == ErrorCategory.UNKNOWN

    def test_remote_protocol_normal_context(self):
        err = _RemoteProtocol("Server disconnected")
        r = classify_error(err, context_usage_pct=0.3, request_messages=10)
        assert r.category == ErrorCategory.UNKNOWN

    def test_json_decode_error(self):
        err = _JsonDecode("JSON decode error at position 42")
        r = classify_error(err)
        assert r.category == ErrorCategory.SCHEMA
        assert r.retryable is True

    def test_network_error_code_in_message(self):
        err = OSError("Connection error: ECONNRESET")
        r = classify_error(err)
        assert r.category == ErrorCategory.NETWORK
        assert r.retryable is True

    def test_ssl_transient(self):
        err = Exception("SSL: CERTIFICATE_VERIFY_FAILED")
        r = classify_error(err)
        assert r.category == ErrorCategory.NETWORK
        assert r.retryable is True


class TestClassifyByMessagePattern:
    def test_content_filter(self):
        err = Exception("Output blocked by content filter")
        r = classify_error(err)
        assert r.category == ErrorCategory.CONTENT_FILTER
        assert r.retryable is False

    def test_model_not_found_in_message(self):
        err = Exception("Model claude-99 does not exist")
        r = classify_error(err)
        assert r.category == ErrorCategory.MODEL_NOT_FOUND
        assert r.should_fallback is True

    def test_schema_error(self):
        err = Exception("Invalid schema for tool call")
        r = classify_error(err)
        assert r.category == ErrorCategory.SCHEMA


class TestClassifyByContextOverflow:
    def test_context_overflow_pattern_high_usage(self):
        err = Exception("This model's maximum context length is 128000 tokens")
        r = classify_error(err, context_usage_pct=0.85)
        assert r.category == ErrorCategory.CONTEXT_OVERFLOW
        assert r.should_compress is True
        assert r.retryable is True

    def test_context_overflow_low_usage(self):
        err = Exception("token limit exceeded")
        r = classify_error(err, context_usage_pct=0.3)
        assert r.category == ErrorCategory.CONTEXT_OVERFLOW
        assert r.should_compress is True


class TestCauseChainWalking:
    def test_cause_chain_resolution(self):
        inner = _HttpError("Rate limit exceeded", 429)
        outer = _GenericWithCause("Wrapper error")
        outer.__cause__ = inner
        r = classify_error(outer)
        assert r.category == ErrorCategory.RATE_LIMIT

    def test_unknown_cause_chain(self):
        inner = ValueError("Some non-API error")
        outer = _GenericWithCause("Wrapper")
        outer.__cause__ = inner
        r = classify_error(outer)
        assert r.category == ErrorCategory.UNKNOWN


class TestUnknownFallback:
    def test_unknown_error(self):
        err = RuntimeError("Something completely unexpected")
        r = classify_error(err, provider="test", model="m1")
        assert r.category == ErrorCategory.UNKNOWN
        assert r.retryable is False
        assert r.provider == "test"
        assert r.model == "m1"


class TestExtractRetryAfter:
    def test_seconds(self):
        assert _extract_retry_after("try again in 30 seconds") == 30.0

    def test_minutes(self):
        assert _extract_retry_after("try again in 2 min") == 120.0

    def test_hours(self):
        assert _extract_retry_after("try again in 1 hour") == 3600.0

    def test_no_match(self):
        assert _extract_retry_after("generic error") is None

    def test_bare_number_with_retry_keyword(self):
        # "retry after N" is an explicit retry hint, so honour it.
        assert _extract_retry_after("retry after 45") == 45.0

    def test_bare_number_in_prose_ignored(self):
        # A bare number with neither a unit nor a retry keyword must NOT
        # be parsed as a retry-after value. The status code leaking into
        # the error message is the canonical trap.
        assert _extract_retry_after("429 Too Many Requests for model gpt-4") is None

    def test_seconds_short_unit(self):
        assert _extract_retry_after("5s") == 5.0

    def test_milliseconds_unit(self):
        assert _extract_retry_after("retry after 500ms") == 0.5

    def test_status_code_429_prose_stays_retryable(self):
        # End-to-end: a 429 whose body merely repeats the status code must
        # remain retryable. A spurious retry_after=429 would exceed
        # max_delay (60) and make compute_backoff abort the retry.
        err = _HttpError("429 Too Many Requests for model gpt-4", 429)
        r = classify_error(err)
        assert r.category == ErrorCategory.RATE_LIMIT
        assert r.retryable is True
        assert r.retry_after_seconds is None


class TestClassify402:
    def test_billing_credits_exhausted(self):
        assert _classify_402("Credits exhausted") == ErrorCategory.BILLING

    def test_billing_insufficient(self):
        assert _classify_402("Insufficient credits") == ErrorCategory.BILLING

    def test_billing_plan_limit(self):
        assert _classify_402("Plan limit reached") == ErrorCategory.BILLING

    def test_usage_limit_transient(self):
        assert _classify_402("Usage limit exceeded") == ErrorCategory.RATE_LIMIT

    def test_usage_limit_with_retry(self):
        assert _classify_402("Try again in 5 minutes") == ErrorCategory.RATE_LIMIT

    def test_ambiguous_defaults_billing(self):
        assert _classify_402("Payment required") == ErrorCategory.BILLING


class TestProviderMetadata:
    def test_provider_and_model_propagated(self):
        err = _HttpError("Rate limit", 429)
        r = classify_error(err, provider="anthropic", model="claude-3")
        assert r.provider == "anthropic"
        assert r.model == "claude-3"

    def test_context_usage_propagated(self):
        err = _HttpError("Server error", 500)
        r = classify_error(err, context_usage_pct=0.75)
        assert r.context_usage_pct == 0.75


def test_classifier_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L34/L40/L41/L42/L46 ClassifiedError frozen + exact field defaults
    assert dataclasses.is_dataclass(ClassifiedError)
    assert ClassifiedError.__dataclass_params__.frozen is True  # type: ignore[attr-defined]
    ce0 = ClassifiedError(ErrorCategory.UNKNOWN, RuntimeError("x"))
    assert ce0.should_fallback is False
    assert ce0.should_rotate_credential is False
    assert ce0.should_compress is False
    assert ce0.context_usage_pct == 0.0

    # L50/L51 HTTP status code tables + boundary behavior
    assert {400, 401, 403, 404, 405, 422} == _PERMANENT_HTTP_CODES
    assert classify_error(_HttpError("err", 428)).category == ErrorCategory.PROVIDER
    assert classify_error(_HttpError("err", 430)).category == ErrorCategory.PROVIDER
    assert classify_error(_HttpError("err", 504)).category == ErrorCategory.TRANSIENT
    assert classify_error(_HttpError("err", 505)).category == ErrorCategory.PROVIDER

    # L143 _extract_retry_after branch 2 uses group(4) unit
    assert _extract_retry_after("wait 5 min") == 300.0

    # L175/L225/L324/L327/L328/L394 keyword-only signatures & exact defaults
    assert (
        inspect.signature(_classify_network).parameters["message"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(_classify_by_message_patterns).parameters["message"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(_classify_by_status).parameters["provider"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    sig_ce = inspect.signature(classify_error)
    assert sig_ce.parameters["provider"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_ce.parameters["context_usage_pct"].default == 0.0
    assert sig_ce.parameters["request_messages"].default == 0

    # L170/L184/L186/L187 _infer_context_overflow & _classify_network boundaries
    a_err_cls = type("AError", (Exception,), {})
    assert _infer_context_overflow(a_err_cls("disconnect"), "disconnect") is False
    rpe_cls = type("".join(["RemoteProtocol", "Error"]), (Exception,), {})
    assert _infer_context_overflow(rpe_cls("disconnect"), "disconnect") is True
    assert classify_error(a_err_cls("plain")).category == ErrorCategory.UNKNOWN

    read_to_cls = type("ReadTimeout", (Exception,), {})
    assert classify_error(read_to_cls("boom")).category == ErrorCategory.TIMEOUT
    assert (
        _classify_network(
            read_to_cls("boom"),
            message="boom",
            lower_msg="boom",
            error_name="ReadTimeout",
            provider="",
            model="",
            context_usage_pct=0.0,
        )
        is not None
    )

    r_net_eq = classify_error(ConnectionError("disconnect"), context_usage_pct=0.6)
    assert r_net_eq.category == ErrorCategory.NETWORK and r_net_eq.should_compress is False
    r_net_hi = classify_error(ConnectionError("protocol error"), context_usage_pct=0.61)
    assert r_net_hi.category == ErrorCategory.NETWORK and r_net_hi.should_compress is True
    r_net_plain = classify_error(ConnectionError("socket reset"), context_usage_pct=0.9)
    assert r_net_plain.category == ErrorCategory.NETWORK and r_net_plain.should_compress is False

    # L205/L266/L272/L300 message pattern branches
    r_code = classify_error(RuntimeError("econnreset by peer"))
    assert r_code.category == ErrorCategory.NETWORK and r_code.should_fallback is True
    r_to_msg = classify_error(RuntimeError("operation timeout"))
    assert r_to_msg.category == ErrorCategory.TIMEOUT and r_to_msg.should_fallback is True
    r_to_cls = classify_error(type("CustomTimeout", (Exception,), {})("slow"))
    assert r_to_cls.category == ErrorCategory.TIMEOUT and r_to_cls.should_fallback is True
    assert classify_error(RuntimeError("bad json")).category == ErrorCategory.UNKNOWN

    # L332/L376 logger.debug receives error_module and exact 200-char truncated message
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(classifier_mod.logger, "debug", lambda ev, **kw: logged.append(dict(kw)))
    classify_error(RuntimeError("X" * 250))
    assert logged[-1]["error_module"] == "builtins"
    assert logged[-1]["message"] == "X" * 200

    # L362 cause is not error (distinct instance with __eq__ returning True still recurses)
    class _EqErr(Exception):
        def __eq__(self, other: object) -> bool:
            return isinstance(other, _EqErr)

    outer_eq = _EqErr("opaque")
    inner_eq = _EqErr("rate limit")
    outer_eq.__cause__ = inner_eq
    inner_eq.status_code = 429  # type: ignore[attr-defined]
    assert classify_error(outer_eq).category == ErrorCategory.RATE_LIMIT

    # L369 inner.category == UNKNOWN falls through so original is outer (kills != -> <=)
    outer_u = RuntimeError("outer unknown")
    outer_u.__cause__ = RuntimeError("inner unknown")
    res_u = classify_error(outer_u)
    assert res_u.category == ErrorCategory.UNKNOWN and res_u.original is outer_u

    # L428/L429/L435 403 auth vs model-not-found
    r_403_model = classify_error(_HttpError("model access denied", 403))
    assert (
        r_403_model.category == ErrorCategory.MODEL_NOT_FOUND
        and r_403_model.should_fallback is True
    )
    assert classify_error(_HttpError("resource not found", 403)).category == ErrorCategory.AUTH
    assert classify_error(_HttpError("model key invalid", 403)).category == ErrorCategory.AUTH

    # L459 500 transient should_compress exact threshold > 0.6 and requires context overflow
    assert (
        classify_error(
            _HttpError("context length exceeded", 500), context_usage_pct=0.6
        ).should_compress
        is False
    )
    assert (
        classify_error(
            _HttpError("context length exceeded", 500), context_usage_pct=0.61
        ).should_compress
        is True
    )
    assert (
        classify_error(_HttpError("server busy", 500), context_usage_pct=0.9).should_compress
        is False
    )

    # L472/L478 status_code == 400 exact check + retryable=True on context overflow
    r_400_ov = classify_error(_HttpError("context length exceeded", 400))
    assert r_400_ov.category == ErrorCategory.CONTEXT_OVERFLOW and r_400_ov.retryable is True
    assert (
        classify_error(_HttpError("context length exceeded", 399)).category
        == ErrorCategory.PROVIDER
    )
    assert (
        classify_error(_HttpError("context length exceeded", 418)).category
        == ErrorCategory.PROVIDER
    )

    # L501/L506/L508 _extract_status_code direct attr without response + response.status_code int check
    direct_err = RuntimeError("rate limited")
    direct_err.status_code = 429  # type: ignore[attr-defined]
    assert _extract_status_code(direct_err) == 429

    resp_only = RuntimeError("upstream")
    resp_only.response = SimpleNamespace(status_code=503)  # type: ignore[attr-defined]
    assert _extract_status_code(resp_only) == 503

    resp_bad = RuntimeError("upstream")
    resp_bad.response = SimpleNamespace(status_code="503")  # type: ignore[attr-defined]
    assert _extract_status_code(resp_bad) is None

    # L529 _retry_after_from_headers handles BOTH ValueError and TypeError
    assert _retry_after_from_headers({"retry-after": "try again in 15s"}) == 15.0
    orig_ext = classifier_mod._extract_retry_after
    monkeypatch.setattr(classifier_mod, "_extract_retry_after", lambda _v: 9.0)
    assert _retry_after_from_headers({"retry-after": []}) == 9.0  # type: ignore[dict-item]
    monkeypatch.setattr(classifier_mod, "_extract_retry_after", orig_ext)

    # L187 & L459 context_usage_pct > 0.6 vs != 0.6 (test 0.5 < 0.6)
    assert (
        classify_error(ConnectionError("server disconnect"), context_usage_pct=0.5).should_compress
        is False
    )

    class RemoteProtocolError(Exception):
        def __init__(self, msg: str, status_code: int) -> None:
            super().__init__(msg)
            self.status_code = status_code

    assert (
        classify_error(
            RemoteProtocolError("server disconnect", 502), context_usage_pct=0.5
        ).should_compress
        is False
    )

    # L289/L294/L295 error_name.endswith("Timeout") without "timeout" in message
    class CustomTimeout(Exception):
        pass

    r_to = classify_error(CustomTimeout("upstream stalled"))
    assert (
        r_to.category == ErrorCategory.TIMEOUT
        and r_to.retryable is True
        and r_to.should_fallback is True
    )
