"""SPEC-248 RLPHD applied to RSI promotions: cold-start caution, weight-only
learning from decisions (theta stays fixed — see promotion_review.py's
record_decision docstring for why), glass-box persistence, and the
flag/resolve file lifecycle (nothing is discarded, only queued)."""

from __future__ import annotations

import inspect
import json
import os
from dataclasses import FrozenInstanceError, asdict
from pathlib import Path

import pytest

import maistro_rsi.promotion_review as promotion_review_mod
from maistro.security.sentinel.rlphd import update_theta
from maistro_evolve.improvement import ImprovementKind
from maistro_rsi.promotion_review import (
    COLD_START_THETA,
    MECHANICAL_COMPOSITE_FLOOR,
    PendingReview,
    PromotionClassification,
    PromotionRecord,
    RlphdStateStore,
    _authorized_export_roots,
    _export_patch,
    _require_inside_export,
    _resolve_resume,
    _resolve_revise,
    _resolve_verdict,
    _under_authorized_export_root,
    action_class_for,
    classify_promotion,
    explain_prediction,
    extract_features,
    flag_for_review,
    link_review_decision,
    load_kept_reviews,
    load_pending_reviews,
    load_promotion_record,
    promotions_dir,
    resolve_review,
    save_kept_review,
    write_promotion_record,
)


def test_action_class_is_shared_across_kinds() -> None:
    # Not one class per ImprovementKind (9 members would mean 9 independent
    # cold starts) — a single shared class, kind lives in the features instead.
    assert action_class_for(ImprovementKind.SPEC) == action_class_for(ImprovementKind.FEATURE)
    assert action_class_for(ImprovementKind.DOC) == "rsi_promotion"


def test_extract_features_shape_and_defaults() -> None:
    f = extract_features(regression_judge_score=0.3, composite=0.8, kind=ImprovementKind.SPEC)
    assert f == {
        "bias": 1.0,
        "judge_score": 0.3,
        "composite": 0.8,
        "is_spec_completion": 1.0,
        "is_feature": 0.0,
    }
    # judge never ran / was unavailable (None) -> recorded as None, never
    # coerced to a passing number (#307). The old 0.7 default laundered an
    # unavailable judge into a "good" feature.
    assert (
        extract_features(regression_judge_score=None, composite=0.5, kind=ImprovementKind.DOC)[
            "judge_score"
        ]
        is None
    )


def test_none_feature_contributes_nothing_and_learns_nothing(tmp_path: Path) -> None:
    # A None-valued feature is *no evidence*: it contributes nothing to the
    # weighted sum (same p as the feature being absent) and its weight is
    # untouched by a decision built on that feature set (#307).
    store = RlphdStateStore(tmp_path / "state.json")
    features = {"bias": 1.0, "judge_score": 0.9}
    p_known, theta = store.predict("rsi_promotion", features)
    store.record_decision("rsi_promotion", features, p_known, theta, "approve")
    weight_after_first = store.model_for("rsi_promotion").feature_weights["judge_score"]

    p_unknown, _ = store.predict("rsi_promotion", {"bias": 1.0, "judge_score": None})
    p_absent, _ = store.predict("rsi_promotion", {"bias": 1.0})
    assert p_unknown == p_absent  # None == absent for the weighted sum

    store.record_decision(
        "rsi_promotion", {"bias": 1.0, "judge_score": None}, p_unknown, theta, "deny"
    )
    # The deny had no judge evidence, so the judge_score weight must not move.
    assert store.model_for("rsi_promotion").feature_weights["judge_score"] == weight_after_first


def test_explain_prediction_handles_none_valued_feature() -> None:
    items = explain_prediction({"bias": 1.0, "judge_score": None}, {"judge_score": 0.5})
    by_name = {i["feature"]: i for i in items}
    assert by_name["judge_score"]["value"] is None
    assert by_name["judge_score"]["contribution"] == 0.0


def test_cold_start_predicts_neutral_below_default_theta(tmp_path: Path) -> None:
    store = RlphdStateStore(tmp_path / "state.json")
    p, theta = store.predict("rsi_promotion", {"bias": 1.0, "judge_score": 0.9})
    # Empty feature_weights -> predict sums over ITS OWN (empty) weight dict,
    # not over the features given -> sigmoid(0) = 0.5, regardless of how good
    # the features look. Below the cold-start theta -> a first encounter of
    # any action class defaults to caution until it's been calibrated.
    assert p == 0.5
    assert theta == COLD_START_THETA
    assert p < theta


def test_approve_raises_weights_on_the_features_that_were_present(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "state.json"
    store = RlphdStateStore(state_path)
    features = {"bias": 1.0, "judge_score": 0.9, "composite": 0.85}
    p, theta = store.predict("rsi_promotion", features)
    store.record_decision("rsi_promotion", features, p, theta, "approve")

    reloaded = RlphdStateStore(state_path)
    new_weights = reloaded.model_for("rsi_promotion").feature_weights
    assert new_weights["judge_score"] > 0  # the feature that looked good gets credit


def test_approve_at_low_p_nudges_theta_down_a_little(tmp_path: Path) -> None:
    # A denial/approval is mostly a verdict on the CODE a competitor wrote,
    # not on the reviewer's own risk tolerance — theta should drift, not
    # swing, so it moves at a small fraction of the weight-learning rate.
    store = RlphdStateStore(tmp_path / "state.json")
    features = {"bias": 1.0, "judge_score": 0.9}
    p, theta_before = store.predict("rsi_promotion", features)
    store.record_decision("rsi_promotion", features, p, theta_before, "approve")
    theta_after = store.theta_for("rsi_promotion")
    assert theta_after < theta_before, "a surprise approval should still nudge theta down"
    assert theta_before - theta_after < 0.05, "the nudge must be small, not a swing"


def test_deny_lowers_weights_on_the_features_that_were_present(tmp_path: Path) -> None:
    store = RlphdStateStore(tmp_path / "state.json")
    features = {"bias": 1.0, "judge_score": 0.9}
    p, theta = store.predict("rsi_promotion", features)
    store.record_decision("rsi_promotion", features, p, theta, "deny")
    weights = store.model_for("rsi_promotion").feature_weights
    # Denied despite a good-looking judge_score -> that feature's apparent
    # predictive value gets pushed down, not up.
    assert weights["judge_score"] < 0


def test_state_persists_as_plain_human_readable_json(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = RlphdStateStore(path)
    features = {"bias": 1.0, "judge_score": 0.5}
    p, theta = store.predict("rsi_promotion", features)
    store.record_decision("rsi_promotion", features, p, theta, "deny")

    raw = json.loads(path.read_text(encoding="utf-8"))
    # Glass-box: every weight and theta is a plain float under a readable
    # key, not an opaque blob — a human could open this file and hand-edit it.
    assert "rsi_promotion" in raw["models"]
    assert isinstance(raw["models"]["rsi_promotion"]["feature_weights"]["judge_score"], float)
    assert isinstance(raw["thetas"]["rsi_promotion"], float)


def test_flag_and_load_pending_review(tmp_path: Path) -> None:
    flagged_dir = tmp_path / "flagged"
    review = PendingReview(
        sha="abc123def456",
        index=2,
        target="audit.py",
        kind="spec",
        action_class="rsi_promotion",
        features={"bias": 1.0},
        predicted_p=0.5,
        theta=0.7,
        flagged_at="2026-07-04T00:00:00+00:00",
    )
    flag_for_review(flagged_dir, review, "diff --git a/audit.py b/audit.py\n")

    assert (flagged_dir / "abc123def456.patch").is_file()
    pending = load_pending_reviews(flagged_dir)
    assert len(pending) == 1
    assert pending[0].sha == "abc123def456"


def test_resolved_review_no_longer_pending(tmp_path: Path) -> None:
    flagged_dir = tmp_path / "flagged"
    review = PendingReview(
        sha="abc123def456",
        index=2,
        target="audit.py",
        kind="spec",
        action_class="rsi_promotion",
        features={"bias": 1.0},
        predicted_p=0.5,
        theta=0.7,
        flagged_at="2026-07-04T00:00:00+00:00",
    )
    flag_for_review(flagged_dir, review, "diff text\n")
    resolve_review(
        flagged_dir, tmp_path / "export", tmp_path / "state.json", "abc123def456", "deny"
    )
    assert load_pending_reviews(flagged_dir) == []
    # Denied — the patch stays in flagged/ (audit trail), never moves to export.
    assert (flagged_dir / "abc123def456.patch").is_file()
    assert not (tmp_path / "export").exists()


def test_approve_moves_patch_into_export_dir(tmp_path: Path) -> None:
    flagged_dir = tmp_path / "flagged"
    review = PendingReview(
        sha="abc123def456",
        index=2,
        target="audit.py",
        kind="spec",
        action_class="rsi_promotion",
        features={"bias": 1.0},
        predicted_p=0.5,
        theta=0.7,
        flagged_at="2026-07-04T00:00:00+00:00",
    )
    flag_for_review(flagged_dir, review, "the original diff\n")
    export_dir = tmp_path / "export"
    resolve_review(flagged_dir, export_dir, tmp_path / "state.json", "abc123def456", "approve")
    exported = list(export_dir.glob("*.patch"))
    assert len(exported) == 1
    assert exported[0].read_text(encoding="utf-8") == "the original diff\n"


def test_resolve_review_unknown_sha_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        resolve_review(
            tmp_path / "flagged", tmp_path / "export", tmp_path / "state.json", "nosuchsha", "deny"
        )


def test_authorized_export_roots_env_parsing_and_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root_a = tmp_path / "work_root"
    root_b = tmp_path / "export_b"
    root_c = tmp_path / "export_c"
    root_a.mkdir()
    root_b.mkdir()
    root_c.mkdir()

    # Empty RSI_WORK_ROOT + populated RSI_EXPORT_ROOTS kills L66 continue->break
    # and L69 if piece->if not piece (whitespace-only part must NOT add cwd).
    monkeypatch.setenv("RSI_WORK_ROOT", "   ")
    monkeypatch.setenv(
        "RSI_EXPORT_ROOTS",
        f" {root_b}{os.pathsep}   {os.pathsep}{root_c}{os.pathsep}{root_b} ",
    )
    roots = _authorized_export_roots()
    assert os.path.realpath(str(root_b)) in roots
    assert os.path.realpath(str(root_c)) in roots
    assert os.path.realpath("") not in roots
    assert roots.count(os.path.realpath(str(root_b))) == 1

    # Populated RSI_WORK_ROOT + empty RSI_EXPORT_ROOTS kills L63/L65/L67.
    monkeypatch.setenv("RSI_WORK_ROOT", str(root_a))
    monkeypatch.delenv("RSI_EXPORT_ROOTS", raising=False)
    roots2 = _authorized_export_roots()
    assert os.path.realpath(str(root_a)) in roots2


def test_classify_promotion_all_branches_and_boundaries() -> None:
    # Dataclass frozen & default governance_override=False (L138, L146, L154)
    pc = PromotionClassification(review_path="mechanical", reason="ok")
    assert pc.sensitive_paths == ()
    assert pc.governance_override is False
    with pytest.raises(FrozenInstanceError):
        pc.reason = "mutated"  # type: ignore[misc]

    # Sensitive path takes judgment path, preserves governance_override (L171)
    sens = classify_promotion(
        touched_paths=["packages/maistro-rsi/src/maistro_rsi/promotion_review.py"],
        judge_score=0.95,
        composite=0.95,
        governance_override=True,
    )
    assert sens.review_path == "judgment"
    assert sens.reason.startswith("sensitive_surface:")
    assert sens.sensitive_paths == ("packages/maistro-rsi/src/maistro_rsi/promotion_review.py",)
    assert sens.governance_override is True

    # Empty touched_paths fails closed to judgment (L178)
    empty = classify_promotion(
        touched_paths=[],
        judge_score=0.95,
        composite=0.95,
        governance_override=False,
    )
    assert empty.review_path == "judgment"
    assert empty.reason == "no_file_evidence:touch_surface_undeterminable"
    assert empty.governance_override is False

    # Governance override forces judgment even with clean paths & high composite (L186, L190)
    gov = classify_promotion(
        touched_paths=["packages/maistro-core/src/maistro/utils.py"],
        judge_score=0.95,
        composite=0.95,
        governance_override=True,
    )
    assert gov.review_path == "judgment"
    assert gov.reason == "test_inventory_shrink_override"
    assert gov.governance_override is True

    # Composite boundary checks (L192: <, ==, >, >=, <=, !=, is, is not, AddNot)
    below = classify_promotion(
        touched_paths=["packages/maistro-core/src/maistro/utils.py"],
        judge_score=0.5,
        composite=MECHANICAL_COMPOSITE_FLOOR - 0.01,
    )
    assert below.review_path == "judgment"
    assert "weak_mechanical_evidence" in below.reason

    at_floor_same_obj = classify_promotion(
        touched_paths=["packages/maistro-core/src/maistro/utils.py"],
        judge_score=0.8,
        composite=MECHANICAL_COMPOSITE_FLOOR,
    )
    assert at_floor_same_obj.review_path == "mechanical"

    at_floor_fresh = classify_promotion(
        touched_paths=["packages/maistro-core/src/maistro/utils.py"],
        judge_score=0.8,
        composite=float(str(MECHANICAL_COMPOSITE_FLOOR)),
    )
    assert at_floor_fresh.review_path == "mechanical"

    above = classify_promotion(
        touched_paths=["packages/maistro-core/src/maistro/utils.py"],
        judge_score=0.9,
        composite=MECHANICAL_COMPOSITE_FLOOR + 0.1,
    )
    assert above.review_path == "mechanical"
    assert above.reason == "quarantine_clean_gates_green_ratchets_green"
    assert above.governance_override is False


def test_extract_features_all_kind_comparisons() -> None:
    # Lexicographic coverage around FEATURE ("feature") and SPEC ("spec"):
    # "bug_fix" < "doc" < "feature" < "perf" < "refactor" < "spec" < "new_test"? ("new_test" < "spec").
    # Use DOC (< FEATURE), FEATURE, REFACTOR (between FEATURE and SPEC), SPEC.
    f_doc = extract_features(regression_judge_score=0.4, composite=0.6, kind=ImprovementKind.DOC)
    assert f_doc["is_spec_completion"] == 0.0
    assert f_doc["is_feature"] == 0.0

    f_feat = extract_features(
        regression_judge_score=0.4, composite=0.6, kind=ImprovementKind.FEATURE
    )
    assert f_feat["is_spec_completion"] == 0.0
    assert f_feat["is_feature"] == 1.0

    f_ref = extract_features(
        regression_judge_score=0.4, composite=0.6, kind=ImprovementKind.REFACTOR
    )
    assert f_ref["is_spec_completion"] == 0.0
    assert f_ref["is_feature"] == 0.0

    f_spec = extract_features(regression_judge_score=0.4, composite=0.6, kind=ImprovementKind.SPEC)
    assert f_spec["is_spec_completion"] == 1.0
    assert f_spec["is_feature"] == 0.0


def test_explain_prediction_arithmetic_default_weight_and_sort_order() -> None:
    items = explain_prediction(
        {"small": 2.0, "big_neg": 3.0, "missing_w": 5.0},
        {"small": 0.25, "big_neg": -2.5},
    )
    assert [i["feature"] for i in items] == ["big_neg", "small", "missing_w"]
    by_name = {i["feature"]: i for i in items}
    assert by_name["big_neg"]["contribution"] == -7.5
    assert by_name["small"]["contribution"] == 0.5
    assert by_name["missing_w"]["weight"] == 0.0
    assert by_name["missing_w"]["contribution"] == 0.0


def test_pending_review_defaults_and_json_indent() -> None:
    review = PendingReview(
        sha="abcdef0123456789",
        index=1,
        target="mod.py",
        kind="spec",
        action_class="rsi_promotion",
        features={"bias": 1.0},
        predicted_p=0.5,
        theta=0.7,
        flagged_at="2026-07-04T00:00:00+00:00",
    )
    assert review.governance_override is False
    assert review.revision == 0
    assert review.resumed is False
    assert review.to_json() == json.dumps(asdict(review), indent=2)


def test_rlphd_state_store_oserror_nested_save_indent_and_confirm_gain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nested directory save + indent=2 check (L312, L319)
    nested_path = tmp_path / "deep" / "dir" / "state.json"
    store = RlphdStateStore(nested_path)
    features = {"bias": 1.0, "judge_score": 0.9}
    # Confirming decision: predicted_p=0.9 >= theta=0.7 and decision="approve"
    # exercises _THETA_CONFIRM_GAIN (L343).
    store.record_decision("rsi_promotion", features, 0.9, 0.7, "approve")
    expected_theta = update_theta(
        0.7,
        0.9,
        "approve",
        surprise_gain=RlphdStateStore._THETA_SURPRISE_GAIN,
        confirm_gain=RlphdStateStore._THETA_CONFIRM_GAIN,
    )
    assert store.theta_for("rsi_promotion") == pytest.approx(expected_theta)
    saved_text = nested_path.read_text(encoding="utf-8")
    assert saved_text == json.dumps(json.loads(saved_text), indent=2)

    # OSError during _load (L303) is swallowed cleanly
    orig_read_text = Path.read_text

    def _boom_read(self: Path, *args: object, **kwargs: object) -> str:
        if self == nested_path:
            raise OSError("disk read failed")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _boom_read)
    errored = RlphdStateStore(nested_path)
    assert errored.theta_for("rsi_promotion") == COLD_START_THETA


def test_flag_kept_and_load_pending_reviews_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha16 = "abcdef0123456789"
    review = PendingReview(
        sha=sha16,
        index=1,
        target="a.py",
        kind="spec",
        action_class="rsi_promotion",
        features={"bias": 1.0},
        predicted_p=0.5,
        theta=0.7,
        flagged_at="2026-07-04T00:00:00+00:00",
    )
    # Nested creation + second call on existing dir + 12-char stem (L392, L393)
    flagged_dir = tmp_path / "nested" / "flagged"
    flag_for_review(flagged_dir, review, "patch1\n")
    flag_for_review(flagged_dir, review, "patch2\n")
    assert (flagged_dir / f"{sha16[:12]}.patch").read_text(encoding="utf-8") == "patch2\n"
    assert not (flagged_dir / f"{sha16[:13]}.patch").exists()

    # Kept dir nested creation + second call + load_kept_reviews (L410-413, L439)
    kept_dir = tmp_path / "nested" / "kept"
    save_kept_review(kept_dir, review, "kept_patch1\n")
    save_kept_review(kept_dir, review, "kept_patch2\n")
    assert (kept_dir / f"{sha16[:12]}.patch").read_text(encoding="utf-8") == "kept_patch2\n"
    assert not (kept_dir / f"{sha16[:13]}.patch").exists()
    assert not (kept_dir / f"{sha16[:11]}.patch").exists()
    loaded_kept = load_kept_reviews(kept_dir)
    assert len(loaded_kept) == 1
    assert loaded_kept[0].sha == sha16

    # load_pending_reviews skips sidecars, decided items, invalid JSON, TypeError, OSError
    # BEFORE a valid zzzzzzzzzzzz.json (kills L425, L428, L431, L432 continue->break & ExceptionReplacer).
    scan_dir = tmp_path / "scan"
    scan_dir.mkdir()
    (scan_dir / "000000000001.decision.json").write_text("{}", encoding="utf-8")
    (scan_dir / "000000000001.revise.json").write_text("{}", encoding="utf-8")
    (scan_dir / "000000000001.resume.json").write_text("{}", encoding="utf-8")
    (scan_dir / "000000000002.json").write_text(review.to_json(), encoding="utf-8")
    (scan_dir / "000000000002.decision.json").write_text("{}", encoding="utf-8")
    (scan_dir / "000000000003.json").write_text("{not-json", encoding="utf-8")
    (scan_dir / "000000000004.json").write_text('{"unexpected_key": 1}', encoding="utf-8")
    oserr_file = scan_dir / "000000000005.json"
    oserr_file.write_text(review.to_json(), encoding="utf-8")
    valid_review = PendingReview(
        sha="zzzzzzzzzzzz9999",
        index=9,
        target="z.py",
        kind="spec",
        action_class="rsi_promotion",
        features={"bias": 1.0},
        predicted_p=0.5,
        theta=0.7,
        flagged_at="2026-07-04T00:00:00+00:00",
    )
    (scan_dir / "zzzzzzzzzzzz.json").write_text(valid_review.to_json(), encoding="utf-8")

    orig_read_text = Path.read_text

    def _oserr_on_05(self: Path, *args: object, **kwargs: object) -> str:
        if self == oserr_file:
            raise OSError("unreadable")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _oserr_on_05)
    pending = load_pending_reviews(scan_dir)
    assert [r.sha for r in pending] == ["zzzzzzzzzzzz9999"]


def test_export_root_boundaries_and_patch_numbering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root_a = tmp_path / "a_root"
    root_m = tmp_path / "m_root"
    root_z = tmp_path / "z_root"
    root_a.mkdir()
    root_m.mkdir()
    root_z.mkdir()
    root_m_real = os.path.realpath(str(root_m))

    monkeypatch.setattr(
        promotion_review_mod,
        "_authorized_export_roots",
        lambda: (root_m_real,),
    )
    # Exact match with non-interned string copy (L462 == vs is, >, <, >=, <=, !=)
    assert _under_authorized_export_root(str(root_m_real) + "") is True
    assert _under_authorized_export_root(os.path.realpath(str(root_a))) is False
    assert _under_authorized_export_root(os.path.realpath(str(root_z))) is False
    assert _under_authorized_export_root(root_m_real + "_escape") is False

    # _require_inside_export boundaries (L469 != vs ==, >, >=, <, <=, is, is not, AddNot)
    exp_copy = "".join(list(root_m_real))
    assert _require_inside_export(exp_copy, root_m_real) == root_m_real
    child = root_m_real + os.sep + "0001.patch"
    assert _require_inside_export(child, root_m_real) == child
    with pytest.raises(ValueError, match="inside the export directory"):
        _require_inside_export(root_m_real + "_escape", root_m_real)
    with pytest.raises(ValueError, match="inside the export directory"):
        _require_inside_export(os.path.realpath(str(root_a)), root_m_real)

    # Multi-root loop: target under second root (both > and < first root) kills L481, L482 continue->break
    root_a_real = os.path.realpath(str(root_a))
    root_z_real = os.path.realpath(str(root_z))
    monkeypatch.setattr(
        promotion_review_mod,
        "_authorized_export_roots",
        lambda: (root_m_real, root_a_real, root_z_real),
    )
    # Pre-existing export dir kills L483 exist_ok=False; exact root match kills L481
    p1 = _export_patch(root_a, "abcdef012345", "diff1\n")
    assert p1.name == "0001-approved-abcdef01.patch"
    p2 = _export_patch(root_a, "111122223333", "diff2\n")
    assert p2.name == "0002-approved-11112222.patch"
    p3 = _export_patch(root_a, "444455556666", "diff3\n")
    assert p3.name == "0003-approved-44445555.patch"

    # Existing duplicate stem patches: returns existing[0] (L491)
    (root_a / "0099-approved-abcdef01.patch").write_text("dup\n", encoding="utf-8")
    p1_again = _export_patch(root_a, "abcdef012345", "ignored\n")
    assert p1_again.name == "0001-approved-abcdef01.patch"

    # Export under root_z (> root_m) kills L481 > / >= / <= / <
    pz = _export_patch(root_z / "sub", "999988887777", "diffz\n")
    assert pz.name == "0001-approved-99998888.patch"


def test_resolve_revise_resume_and_verdict_full_lifecycle(tmp_path: Path) -> None:
    # Keyword-only separators (L544, L617, L668, L720, L829)
    for fn, kw_name in (
        (resolve_review, "reason"),
        (_resolve_revise, "reason"),
        (_resolve_resume, "reason"),
        (_resolve_verdict, "reason"),
        (link_review_decision, "decision"),
    ):
        assert inspect.signature(fn).parameters[kw_name].kind is inspect.Parameter.KEYWORD_ONLY

    def _make_review(sha: str) -> PendingReview:
        return PendingReview(
            sha=sha,
            index=1,
            target="x.py",
            kind="spec",
            action_class="rsi_promotion",
            features={"bias": 1.0, "judge_score": 0.9},
            predicted_p=0.5,
            theta=0.7,
            flagged_at="2026-07-04T00:00:00+00:00",
        )

    def _seed_record(records_dir: Path, sha: str) -> PromotionRecord:
        rec = PromotionRecord(
            candidate={"sha": sha},
            evaluation={"score": 0.9},
            classification={"path": "judgment"},
            decision={"initial": "flagged"},
            version={"base": "v0"},
        )
        write_promotion_record(records_dir, rec)
        return rec

    records_dir = promotions_dir(tmp_path / "report")
    assert records_dir == tmp_path / "report" / "promotions"

    # 1. REVISE with reason="" and records_dir (kills L572, L579, L627-657)
    sha_rev = "aaaa111122223333"
    flagged = tmp_path / "flagged"
    export_dir = tmp_path / "export"
    state_path = tmp_path / "state.json"
    flag_for_review(flagged, _make_review(sha_rev), "rev diff\n")
    _seed_record(records_dir, sha_rev)
    res_rev = resolve_review(
        flagged,
        export_dir,
        state_path,
        sha_rev,
        "".join(list("revise")),
        reason="",
        records_dir=records_dir,
    )
    assert res_rev.revision == 1
    assert res_rev.note == "revision requested: no reason given"
    rev_sidecar = flagged / f"{sha_rev[:12]}.revise.json"
    rev_raw = rev_sidecar.read_text(encoding="utf-8")
    assert rev_raw == json.dumps(json.loads(rev_raw), indent=2)
    rec_after_rev = load_promotion_record(records_dir, sha_rev)
    assert rec_after_rev is not None
    assert rec_after_rev.decision["outcome"] == "revise_requested"
    assert rec_after_rev.decision["rlphd_trained"] is False

    # Idempotent second revise (L630)
    res_rev_2 = resolve_review(
        flagged,
        export_dir,
        state_path,
        sha_rev,
        "".join(list("revise")),
        reason="second attempt",
        records_dir=records_dir,
    )
    assert res_rev_2.revision == 1
    assert res_rev_2.note == "revision requested: no reason given"

    # Stale .revise.json with revision==0 MUST still bump (kills L630 and->or, >=0, ==0)
    sha_stale = "bbbb111122223333"
    flag_for_review(flagged, _make_review(sha_stale), "stale diff\n")
    (flagged / f"{sha_stale[:12]}.revise.json").write_text("{}", encoding="utf-8")
    res_stale = resolve_review(
        flagged,
        export_dir,
        state_path,
        sha_stale,
        "".join(list("revise")),
        reason="fix edge",
        records_dir=None,
    )
    assert res_stale.revision == 1
    assert res_stale.note == "revision requested: fix edge"

    # revision==1 with missing .revise.json MUST bump to 2 (kills L630 and->or)
    (flagged / f"{sha_stale[:12]}.revise.json").unlink()
    res_stale_2 = resolve_review(
        flagged,
        export_dir,
        state_path,
        sha_stale,
        "".join(list("revise")),
        reason="again",
        records_dir=None,
    )
    assert res_stale_2.revision == 2

    # 2. RESUME with patch + records_dir, idempotent repeat, and metadata-only resume (L589, L677-710)
    sha_res = "cccc111122223333"
    flag_for_review(flagged, _make_review(sha_res), "resume diff\n")
    _seed_record(records_dir, sha_res)
    res_res = resolve_review(
        flagged,
        export_dir,
        state_path,
        sha_res,
        "".join(list("resume")),
        reason="try forward",
        records_dir=records_dir,
    )
    assert res_res.resumed is True
    res_sidecar = flagged / f"{sha_res[:12]}.resume.json"
    res_raw = res_sidecar.read_text(encoding="utf-8")
    assert res_raw == json.dumps(json.loads(res_raw), indent=2)
    res_payload = json.loads(res_raw)
    assert res_payload["export_patch"] == "0001-approved-cccc1111.patch"
    rec_after_res = load_promotion_record(records_dir, sha_res)
    assert rec_after_res is not None
    assert rec_after_res.decision["rlphd_trained"] is False
    assert rec_after_res.version["export_patch"] == "0001-approved-cccc1111.patch"

    # Idempotent repeat resume (L679)
    res_sidecar.write_text('{"sentinel": true}', encoding="utf-8")
    res_res_2 = resolve_review(
        flagged,
        export_dir,
        state_path,
        sha_res,
        "".join(list("resume")),
        reason="repeat",
        records_dir=records_dir,
    )
    assert res_res_2.resumed is True
    assert json.loads(res_sidecar.read_text(encoding="utf-8")) == {"sentinel": True}

    # Metadata-only resume (no .patch file) with records_dir=None & records_dir set (L682, L691, L698, L708)
    sha_nopatch = "dddd111122223333"
    (flagged / f"{sha_nopatch[:12]}.json").write_text(
        _make_review(sha_nopatch).to_json(), encoding="utf-8"
    )
    _seed_record(records_dir, sha_nopatch)
    resolve_review(
        flagged,
        export_dir,
        state_path,
        sha_nopatch,
        "".join(list("resume")),
        reason="meta only",
        records_dir=records_dir,
    )
    assert (
        json.loads((flagged / f"{sha_nopatch[:12]}.resume.json").read_text(encoding="utf-8"))[
            "export_patch"
        ]
        is None
    )
    rec_nopatch = load_promotion_record(records_dir, sha_nopatch)
    assert rec_nopatch is not None
    assert "export_patch" not in rec_nopatch.version

    sha_res_norec = "eeee111122223333"
    (flagged / f"{sha_res_norec[:12]}.json").write_text(
        _make_review(sha_res_norec).to_json(), encoding="utf-8"
    )
    resolve_review(
        flagged,
        export_dir,
        state_path,
        sha_res_norec,
        "".join(list("resume")),
        records_dir=None,
    )

    # 3. APPROVE & REJECT with non-interned verbs, 16-char sha, records_dir, indent=2 (L727-770)
    sha_app = "ffff111122223333"
    state_app = tmp_path / "state_app.json"
    flag_for_review(flagged, _make_review(sha_app), "approve diff\n")
    _seed_record(records_dir, sha_app)
    resolve_review(
        flagged,
        export_dir,
        state_app,
        sha_app,
        "".join(list("approve")),
        reason="lgtm",
        records_dir=records_dir,
    )
    assert RlphdStateStore(state_app).model_for("rsi_promotion").feature_weights["judge_score"] > 0
    dec_raw = (flagged / f"{sha_app[:12]}.decision.json").read_text(encoding="utf-8")
    assert dec_raw == json.dumps(json.loads(dec_raw), indent=2)
    dec_data = json.loads(dec_raw)
    assert dec_data["rlphd_trained"] is True
    assert dec_data["export_patch"] == "0002-approved-ffff1111.patch"
    rec_app = load_promotion_record(records_dir, sha_app)
    assert rec_app is not None
    assert rec_app.decision["outcome"] == "approve"
    assert rec_app.decision["rlphd_trained"] is True
    assert rec_app.version["export_patch"] == "0002-approved-ffff1111.patch"

    sha_rej = "9999111122223333"
    state_rej = tmp_path / "state_rej.json"
    flag_for_review(flagged, _make_review(sha_rej), "reject diff\n")
    _seed_record(records_dir, sha_rej)
    resolve_review(
        flagged,
        export_dir,
        state_rej,
        sha_rej,
        "".join(list("reject")),
        reason="nope",
        records_dir=records_dir,
    )
    assert RlphdStateStore(state_rej).model_for("rsi_promotion").feature_weights["judge_score"] < 0
    rec_rej = load_promotion_record(records_dir, sha_rej)
    assert rec_rej is not None
    assert rec_rej.decision["outcome"] == "reject"
    assert "export_patch" not in rec_rej.version


def test_promotion_record_roundtrip_errors_and_link_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha16 = "1234567890abcdef"
    rec = PromotionRecord(
        candidate={"sha": sha16},
        evaluation={"z": 1, "a": 2},
        classification={"path": "mechanical"},
        decision={"outcome": "kept"},
        version={"v": 1},
    )
    assert rec.to_json() == json.dumps(asdict(rec), indent=2, sort_keys=True)
    assert PromotionRecord.from_json(rec.to_json()) == rec

    rec_dir = tmp_path / "deep" / "records"
    written = write_promotion_record(rec_dir, rec)
    assert written == rec_dir / f"{sha16[:12]}.json"
    # Second write kills L810 exist_ok=False
    write_promotion_record(rec_dir, rec)

    # Missing file -> None (L818); link on missing file is a no-op (L838)
    assert load_promotion_record(rec_dir, "0000000000009999") is None
    link_review_decision(rec_dir, "0000000000009999", decision={"outcome": "approve"})
    assert not (rec_dir / "000000000000.json").exists()

    # Corrupt JSON, TypeError, and OSError -> None (L822)
    (rec_dir / "badjson00000.json").write_text("{bad", encoding="utf-8")
    assert load_promotion_record(rec_dir, "badjson000001234") is None
    (rec_dir / "badtype00000.json").write_text('{"only": 1}', encoding="utf-8")
    assert load_promotion_record(rec_dir, "badtype000001234") is None

    orig_read_text = Path.read_text

    def _boom_rec(self: Path, *args: object, **kwargs: object) -> str:
        if self == written:
            raise OSError("boom")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _boom_rec)
    assert load_promotion_record(rec_dir, sha16) is None
    monkeypatch.setattr(Path, "read_text", orig_read_text)

    # link_review_decision with version=None vs version dict (L841)
    link_review_decision(rec_dir, sha16, decision={"extra": 1}, version=None)
    after_no_ver = load_promotion_record(rec_dir, sha16)
    assert after_no_ver is not None
    assert after_no_ver.decision["extra"] == 1
    assert after_no_ver.version == {"v": 1}

    link_review_decision(rec_dir, sha16, decision={"extra": 2}, version={"v2": 2})
    after_ver = load_promotion_record(rec_dir, sha16)
    assert after_ver is not None
    assert after_ver.version == {"v": 1, "v2": 2}
