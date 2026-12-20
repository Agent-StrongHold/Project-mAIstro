"""Tests tied to SPEC.md §7 (Hypothesis-Tree Refinement) acceptance criteria
htr-1..7."""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError

import pytest

from maistro_rsi.htr import (
    HypothesisEvidence,
    HypothesisTree,
    NodeStatus,
    _distill,
)


def _evidence(*, tests_passed=True, won=0, battles=0, improved=False) -> HypothesisEvidence:
    return HypothesisEvidence(
        tests_passed=tests_passed,
        benchmarks_won=won,
        battles=battles,
        improved=improved,
    )


class TestEvidence:
    def test_rejects_impossible_tallies_and_computes_net_gain(self):
        """htr-1: impossible tallies raise; net_gain is +1/-1/0 for sweep/loss/split."""
        with pytest.raises(ValueError):
            HypothesisEvidence(tests_passed=True, benchmarks_won=3, battles=2, improved=True)
        with pytest.raises(ValueError):
            HypothesisEvidence(tests_passed=True, benchmarks_won=-1, battles=2, improved=False)
        with pytest.raises(ValueError):
            HypothesisEvidence(tests_passed=True, benchmarks_won=0, battles=-1, improved=False)

        assert _evidence(won=4, battles=4).net_gain == pytest.approx(1.0)
        assert _evidence(won=0, battles=4).net_gain == pytest.approx(-1.0)
        assert _evidence(won=2, battles=4).net_gain == pytest.approx(0.0)
        assert _evidence(won=0, battles=0).net_gain == 0.0


class TestNodeScore:
    def test_unscored_until_recorded_then_evidence_grounded(self):
        """htr-2: score is None pre-execution, 0.0 on failed tests, else net gain in [0,1]."""
        tree = HypothesisTree("root direction")
        root = tree.nodes[tree.root_id]
        assert root.score is None  # never a silent 0.0 for "unknown"

        # tests fail -> worthless regardless of a benchmark sweep
        a = tree.expand(root.id, "a")
        tree.record(a.id, _evidence(tests_passed=False, won=4, battles=4, improved=False))
        assert a.score == 0.0

        # clean sweep with tests passing -> 1.0
        b = tree.expand(root.id, "b")
        tree.record(b.id, _evidence(won=4, battles=4, improved=True))
        assert b.score == pytest.approx(1.0)

        # even split with tests passing -> 0.5
        c = tree.expand(root.id, "c")
        tree.record(c.id, _evidence(won=2, battles=4, improved=False))
        assert c.score == pytest.approx(0.5)


class TestExpand:
    def test_child_depth_parentage_and_guards(self):
        """htr-3: expand adds an OPEN child at depth+1, errors on unknown/abandoned parents."""
        tree = HypothesisTree("root")
        root = tree.nodes[tree.root_id]

        child = tree.expand(root.id, "try X")
        assert child.status is NodeStatus.OPEN
        assert child.depth == root.depth + 1
        assert child.id in root.children

        with pytest.raises(KeyError):
            tree.expand("does-not-exist", "y")

        # abandon the child, then refuse to grow it
        tree.record(child.id, _evidence(tests_passed=False, won=0, battles=2, improved=False))
        assert child.status is NodeStatus.ABANDONED
        with pytest.raises(ValueError):
            tree.expand(child.id, "z")


class TestRecord:
    def test_status_artifacts_and_auto_distill(self):
        """htr-4: record sets ABANDONED on no-progress, EXPLORED otherwise, stores artifacts, distills."""
        tree = HypothesisTree("root")
        root = tree.nodes[tree.root_id]

        # net gain <= 0 (even split) but tests pass -> still a dead end for the frontier
        flat = tree.expand(root.id, "flat change")
        tree.record(flat.id, _evidence(won=1, battles=2, improved=False))
        assert flat.status is NodeStatus.ABANDONED

        win = tree.expand(root.id, "real win")
        tree.record(
            win.id,
            _evidence(won=3, battles=4, improved=True),
            diff="diff-body",
            pr_url="http://pr/1",
            run_id="run123",
        )
        assert win.status is NodeStatus.EXPLORED
        assert win.artifacts == {"diff": "diff-body", "pr_url": "http://pr/1", "run_id": "run123"}
        assert win.insight is not None and "real win" in win.insight

    def test_explicit_insight_overrides_auto_distill(self):
        """htr-4: a supplied insight is kept verbatim instead of the distilled one."""
        tree = HypothesisTree("root")
        node = tree.expand(tree.root_id, "h")
        tree.record(node.id, _evidence(won=2, battles=2, improved=True), insight="custom lesson")
        assert node.insight == "custom lesson"


class TestBestNode:
    def test_returns_highest_score_with_deterministic_tiebreak(self):
        """htr-5: best_node is the top score, None until any run, shallower depth breaks ties."""
        tree = HypothesisTree("root")
        assert tree.best_node() is None

        root = tree.nodes[tree.root_id]
        shallow = tree.expand(root.id, "shallow")
        tree.record(shallow.id, _evidence(won=3, battles=4, improved=True))

        deep_parent = tree.expand(root.id, "deep parent")
        tree.record(deep_parent.id, _evidence(won=3, battles=4, improved=True))
        deep = tree.expand(deep_parent.id, "deep")
        tree.record(deep.id, _evidence(won=3, battles=4, improved=True))  # same score, deeper

        # all three share the same score; the shallowest (depth 1, earliest) wins
        assert tree.best_node().id == shallow.id

        # a strictly better node takes over
        winner = tree.expand(root.id, "winner")
        tree.record(winner.id, _evidence(won=4, battles=4, improved=True))
        assert tree.best_node().id == winner.id


class TestFrontier:
    def test_pending_prefers_stronger_parent_seeds_are_explored_only(self):
        """htr-6: pending is OPEN-only ordered by parent score; expandable_seeds is EXPLORED-only."""
        tree = HypothesisTree("root")
        root = tree.nodes[tree.root_id]

        strong = tree.expand(root.id, "strong parent")
        tree.record(strong.id, _evidence(won=4, battles=4, improved=True))  # score 1.0
        weak = tree.expand(root.id, "weak parent")
        tree.record(weak.id, _evidence(won=3, battles=4, improved=True))  # score 0.875

        child_of_strong = tree.expand(strong.id, "from strong")
        child_of_weak = tree.expand(weak.id, "from weak")

        pending_ids = [n.id for n in tree.pending()]
        # both OPEN children present; the one off the higher-scoring parent first
        assert pending_ids[0] == child_of_strong.id
        assert child_of_weak.id in pending_ids
        # explored/abandoned nodes are not pending
        assert strong.id not in pending_ids

        seed_ids = {n.id for n in tree.expandable_seeds()}
        assert seed_ids == {strong.id, weak.id}  # EXPLORED only, root (OPEN) excluded

    def test_pending_excludes_descendants_of_abandoned_ancestors(self):
        """htr-6: pending excludes OPEN children of abandoned parents — pruned branches do not re-grow."""
        tree = HypothesisTree("root")
        root = tree.nodes[tree.root_id]

        # Create a branch, queue a child while parent is OPEN, then abandon the parent
        dead_branch = tree.expand(root.id, "dead branch")
        orphan = tree.expand(dead_branch.id, "orphan")  # queue child before abandoning parent
        tree.record(dead_branch.id, _evidence(tests_passed=False, won=0, battles=2, improved=False))

        # Create a good branch with a queued child
        good_branch = tree.expand(root.id, "good branch")
        tree.record(good_branch.id, _evidence(won=3, battles=4, improved=True))
        child_of_good = tree.expand(good_branch.id, "child of good")

        pending_ids = [n.id for n in tree.pending()]
        # only the child of the good branch should be pending
        assert child_of_good.id in pending_ids
        # the orphan (child of abandoned parent) must not be queued
        assert orphan.id not in pending_ids

    def test_select_seed_raises_when_root_abandoned_and_no_seeds(self):
        """htr-6: select_seed raises ValueError if root is abandoned and no explored branches exist."""
        tree = HypothesisTree("root")
        root = tree.nodes[tree.root_id]

        # Abandon the root on first attempt, leaving no EXPLORED branches
        tree.record(root.id, _evidence(tests_passed=False, won=0, battles=2, improved=False))

        # Now select_seed should raise because root is abandoned and nothing is explored
        with pytest.raises(ValueError, match="root is abandoned and no explored branches exist"):
            tree.select_seed()


class TestDistilledInsights:
    def test_lineage_insights_oldest_first_deduped(self):
        """htr-7: distilled_insights walks root->node lineage, oldest first, de-duplicated."""
        tree = HypothesisTree("root")
        root = tree.nodes[tree.root_id]

        a = tree.expand(root.id, "a")
        tree.record(a.id, _evidence(won=3, battles=4, improved=True), insight="lesson-A")
        b = tree.expand(a.id, "b")
        tree.record(b.id, _evidence(won=4, battles=4, improved=True), insight="lesson-B")
        # a sibling lesson that must NOT leak into b's lineage
        other = tree.expand(root.id, "other")
        tree.record(other.id, _evidence(won=4, battles=4, improved=True), insight="lesson-OTHER")

        assert tree.distilled_insights(b.id) == ["lesson-A", "lesson-B"]

        # no-arg follows the best node's lineage (best == a full sweep at depth 1, 'other')
        assert tree.distilled_insights() == ["lesson-OTHER"]

    def test_duplicate_insights_collapse(self):
        """htr-7: a repeated insight along a lineage appears once."""
        tree = HypothesisTree("root")
        a = tree.expand(tree.root_id, "a")
        tree.record(a.id, _evidence(won=3, battles=4, improved=True), insight="same")
        b = tree.expand(a.id, "b")
        tree.record(b.id, _evidence(won=3, battles=4, improved=True), insight="same")
        assert tree.distilled_insights(b.id) == ["same"]


class TestTreePersistence:
    """Tests tied to SPEC.md §7 acceptance criteria htr-8..9."""

    def _grown_tree(self) -> HypothesisTree:
        tree = HypothesisTree("root direction")
        child = tree.expand(tree.root_id, "child idea")
        tree.expand(tree.root_id, "second idea")
        tree.record(
            tree.root_id,
            HypothesisEvidence(tests_passed=True, benchmarks_won=2, battles=2, improved=True),
            diff="the-diff",
            pr_url="http://pr/1",
            run_id="r1",
        )
        tree.record(
            child.id,
            HypothesisEvidence(tests_passed=False, benchmarks_won=0, battles=2, improved=False),
            insight="child broke the build",
        )
        return tree

    def test_round_trip_is_lossless(self):
        """htr-8: to_dict/from_dict preserves statuses, scores, evidence,
        insights, artifacts, children, and priority order — pending(),
        best_node(), distilled_insights(), summary() identical after reload."""
        tree = self._grown_tree()
        restored = HypothesisTree.from_dict(tree.to_dict())

        assert restored.to_dict() == tree.to_dict()
        assert [n.id for n in restored.pending()] == [n.id for n in tree.pending()]
        assert restored.best_node().id == tree.best_node().id
        assert restored.distilled_insights() == tree.distilled_insights()
        assert restored.summary() == tree.summary()
        for node_id, node in tree.nodes.items():
            twin = restored.nodes[node_id]
            assert twin.status is node.status
            assert twin.score == node.score
            assert twin.insight == node.insight
            assert twin.artifacts == node.artifacts
            assert twin.children == node.children

    def test_order_counter_restored_for_post_resume_expansion(self):
        """htr-9: expand() after from_dict produces globally unique,
        correctly prioritized orderings — as if the process never restarted."""
        tree = self._grown_tree()
        max_order = max(n.order for n in tree.nodes.values())

        restored = HypothesisTree.from_dict(tree.to_dict())
        fresh = restored.expand(restored.root_id, "post-resume idea")

        assert fresh.order == max_order + 1
        orders = [n.order for n in restored.nodes.values()]
        assert len(orders) == len(set(orders))  # no collisions
        # recency tie-break: the just-added node outranks the older pending one
        assert restored.pending()[0].id == fresh.id

    def test_from_dict_rejects_empty_and_dangling_root(self):
        """htr-9: restoring an empty tree or a root_id not among the nodes
        raises ValueError instead of building a corrupt tree."""
        with pytest.raises(ValueError, match="empty"):
            HypothesisTree.from_dict({"root_id": "x", "nodes": []})

        tree = HypothesisTree("root")
        data = tree.to_dict()
        data["root_id"] = "not-a-node"
        with pytest.raises(ValueError, match="root_id"):
            HypothesisTree.from_dict(data)


def test_htr_mutation_contracts() -> None:
    # L56 HypothesisEvidence frozen=True & L71 battles < 0 (not -1) raises "cannot be negative"
    ev = _evidence(tests_passed=True, won=1, battles=2, improved=False)
    with pytest.raises(FrozenInstanceError):
        ev.battles = 5  # type: ignore[misc]
    with pytest.raises(ValueError, match="cannot be negative"):
        HypothesisEvidence(tests_passed=True, benchmarks_won=0, battles=-1, improved=False)

    # L187/L188/L192/L194/L200/L228/L310/L347-L349 fresh tree order=0, depth=0, id len=12, kw-only, select_seed on OPEN root, exact summary
    assert (
        inspect.signature(HypothesisTree._new_node).parameters["parent_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(HypothesisTree.record).parameters["diff"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    tree = HypothesisTree("root")
    root = tree.nodes[tree.root_id]
    assert root.order == 0
    assert root.depth == 0
    assert len(root.id) == 12
    assert tree.select_seed().id == root.id
    assert tree.summary() == {"open": 1, "explored": 0, "abandoned": 0, "total": 1}

    # L249 negative net_gain (< 0, != 0) marks node ABANDONED
    c_neg = tree.expand(root.id, "neg-gain")
    assert c_neg.order == 1
    tree.record(c_neg.id, _evidence(tests_passed=True, won=1, battles=4, improved=False))
    assert tree.nodes[c_neg.id].status is NodeStatus.ABANDONED

    # L381 from_dict with odd max(order)==1 restores _order = 2 (kills | 1 == 1 and ^ 1 == 0)
    restored = HypothesisTree.from_dict(tree.to_dict())
    after_odd = restored.expand(restored.root_id, "after-odd")
    assert after_odd.order == 2

    # L270/L272 pending() priority:
    # - root (parent_id=None, parent_score=0.0) with order=10 beats ch_zero (parent.score=0.0, order=1) ONLY if parent_score==0.0 (kills -1.0),
    #   and loses to ch_pos (parent.score=0.5, order=2) ONLY if parent_score==0.0 (kills 1.0).
    # - ch_none (parent.score=None -> 0.0, order=12) beats root (order=10) ONLY if or 0.0 (kills or -1.0),
    #   and loses to ch_pos (parent.score=0.5, order=2) ONLY if or 0.0 (kills or 1.0).
    t_pri = HypothesisTree("root-open")
    p_pos = t_pri.expand(t_pri.root_id, "p-pos")
    p_zero = t_pri.expand(t_pri.root_id, "p-zero")
    p_none = t_pri.expand(t_pri.root_id, "p-none")
    t_pri.nodes[p_pos.id].status = NodeStatus.EXPLORED
    t_pri.nodes[p_pos.id].evidence = _evidence(
        tests_passed=True, won=2, battles=4, improved=True
    )  # score=0.5
    t_pri.nodes[p_zero.id].status = NodeStatus.EXPLORED
    t_pri.nodes[p_zero.id].evidence = _evidence(
        tests_passed=False, won=0, battles=4, improved=False
    )  # score=0.0
    t_pri.nodes[p_none.id].status = NodeStatus.EXPLORED
    t_pri.nodes[p_none.id].evidence = None
    ch_zero = t_pri.expand(p_zero.id, "ch-zero")
    ch_pos = t_pri.expand(p_pos.id, "ch-pos")
    ch_none = t_pri.expand(p_none.id, "ch-none")
    # Set explicit orders so root (10) sits between ch_none (12) and ch_zero (1)
    ch_zero.order = 1
    ch_pos.order = 2
    t_pri.nodes[t_pri.root_id].order = 10
    ch_none.order = 12
    pend_ids = [n.id for n in t_pri.pending()]
    assert pend_ids == [ch_pos.id, ch_none.id, t_pri.root_id, ch_zero.id]

    # L289/L308 expandable_seeds & select_seed: descending score (1.0 > 0.5 > 0.0/None) & select_seed returns [0]
    t_seed = HypothesisTree("root-seed")
    t_seed.nodes[t_seed.root_id].status = NodeStatus.EXPLORED
    t_seed.nodes[t_seed.root_id].evidence = None  # score=None -> 0.0
    s_mid = t_seed.expand(t_seed.root_id, "s-mid")
    s_hi = t_seed.expand(t_seed.root_id, "s-hi")
    t_seed.nodes[s_mid.id].status = NodeStatus.EXPLORED
    t_seed.nodes[s_mid.id].evidence = _evidence(
        tests_passed=True, won=2, battles=4, improved=True
    )  # score=0.5
    t_seed.nodes[s_hi.id].status = NodeStatus.EXPLORED
    t_seed.nodes[s_hi.id].evidence = _evidence(
        tests_passed=True, won=4, battles=4, improved=True
    )  # score=1.0
    assert [n.id for n in t_seed.expandable_seeds()] == [s_hi.id, s_mid.id, t_seed.root_id]
    assert t_seed.select_seed().id == s_hi.id

    # L298 best_node(): 0.5 beats 0.0 (kills or 1.0), and tie on same score & depth picks lower order
    # Put higher order (2) BEFORE lower order (1) in dict iteration order to kill `-n.order -> not n.order`
    t_best = HypothesisTree("root-best")
    b1 = t_best.expand(t_best.root_id, "b1")
    b2 = t_best.expand(t_best.root_id, "b2")
    b1.order = 2
    b2.order = 1
    t_best.record(b1.id, _evidence(tests_passed=True, won=3, battles=4, improved=True))
    t_best.record(b2.id, _evidence(tests_passed=True, won=3, battles=4, improved=True))
    assert t_best.best_node() is not None and t_best.best_node().id == b2.id

    t_best2 = HypothesisTree("root-best2")
    bn_zero = t_best2.expand(t_best2.root_id, "bn-zero")
    bn_mid = t_best2.expand(t_best2.root_id, "bn-mid")
    bn_zero.evidence = _evidence(tests_passed=False, won=0, battles=4, improved=False)  # score=0.0
    bn_mid.evidence = _evidence(tests_passed=True, won=2, battles=4, improved=True)  # score=0.5
    assert t_best2.best_node() is not None and t_best2.best_node().id == bn_mid.id

    # L390/L394 _distill branches
    assert "improved the agent" in _distill(
        "h", _evidence(tests_passed=True, won=2, battles=2, improved=True)
    )
    assert "broke the test suite" in _distill(
        "h", _evidence(tests_passed=False, won=0, battles=2, improved=False)
    )
    assert "kept tests green" in _distill(
        "h", _evidence(tests_passed=True, won=1, battles=2, improved=False)
    )
