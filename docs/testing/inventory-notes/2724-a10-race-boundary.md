---
inventory-delta:
  tests/: +3
---
# #2724: put the `race` vector behind executed concurrent delivery

Adds three nodes in `tests/test_external_interaction_production_vectors_2724.py`,
all driving the shipped `maistro_server.main.app` through the external door:

* `TestAC1RaceBoundary::test_concurrent_settles_race_a_one_use_token_to_a_single_winner`
  — eight simultaneous settle offers against a one-use invite. Exactly one answers
  201, the other seven answer the same uniform 404 a forgery gets, exactly one
  settlement is recorded, and it is one whole offer rather than a mixture.
* `TestAC1RaceBoundary::test_concurrent_settles_race_never_extends_an_invite_past_its_max_uses`
  — ten simultaneous offers against a three-use invite grant exactly three
  settlements, three distinct ids, and no fourth use afterwards.
* `TestAC1DurableStoreRaceRequirement::test_concurrent_settles_race_stays_single_winner_on_a_suspending_store`
  — one **strict expected failure**, and the round's actual finding.

The reason `race` moves from `BLOCKED_VECTORS` to `COVERED_VECTORS` is that the
vector was over-blocked, not that an upstream slice landed. Its recorded blocker
read "a single process cannot exhibit the interleaving this vector names"; it can,
and the door answers it correctly: one winner, forgery words for the rest. The
two passing nodes now say so as executed evidence instead of as an unlisted gap.

The strict xfail records the half that genuinely is still blocked, and why it is
A8's (#2721) rather than this door's. `external_settle` resolves the token and
only then calls `gateway.settle`, and `ExternalInteractionGateway.settle` checks
`uses_remaining()` before `record_use` writes the new count — the store contract
says so out loud ("The gateway is responsible for checking ``uses < max_uses``
before calling", `packages/maistro-core/src/maistro/interactions/store.py`). No
await in that chain suspends today, because the reference store is a dict, which is
why the two passing nodes hold. Wrap the same store so each call yields once — the
minimum any store that talks to a database does — and the shipped door settles one
one-use invite eight times:

```bash
uv run pytest tests/test_external_interaction_production_vectors_2724.py::TestAC1DurableStoreRaceRequirement --runxfail -q
```

Expected on this tree: one failure, `8 settlements for one one-use invite`.
Normal execution records one xfail. The probe is deliberately uncitable: it
exercises the `InteractionInviteStore` seam through a double, so it is neither
shipped composition nor production evidence, and `_covers_problems` refuses it as
an expected failure anyway. It exists to hand A8 an executable requirement — the
durable store must settle a one-use invite once under concurrent delivery, because
the routes will not do it for it.

Also corrects two stale docstrings in `tests/test_external_interaction_certification.py`
that still listed `race` among the unmet prerequisites, and the `AC1` row of
`docs/testing/issue-2724-certification-evidence.json`. `exit_ready` stays false,
`claims` stay empty, `weak_factor`, `restart`, `cancellation`,
`independent_branch_progress` stay blocked, no `scripts/`, `packages/*/src/` or
`quality/` file changes, and the canonical
`Goal -> Graph -> Run -> NodeRun -> Attempt` model is untouched.
