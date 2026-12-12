# Epic #552 — RSI activation contract and child reconciliation (slice `rsi-activation-contract`)

Status: **owner-reviewable disposition record — no GitHub hierarchy was mutated
in this lane.** Companion to [the slice plan](epic-552-slices.md) (slice 1 of 7,
P0). Captured evidence: epic #552 snapshot completed 2026-12-11 (bodies for all
20 children, captured states below); implementation branch `auto-552-552-rsi-activation-contract-1`
at the head recorded in the lane's attempt retrospective.

## What this slice adds to production code

The activation contract (`packages/hive-conductor/backend/services/rsi_activation.py`,
setting `rsi_activation_contract_file`) is the operator-recorded decision that
turns RSI on for a deployment. It pins the four pre-re-enable decisions the
slice plan names, each as an exact token the build validates:

| Decision | Required token | What it records |
|---|---|---|
| `backend` | `container` (= `rsi_execution_policy.REQUIRED_ISOLATION`) | the isolation backend runs dispatch to; a policy tightening invalidates standing contracts |
| `topology` | `conductor-dispatches-ephemeral-runner` | candidate code never runs as the Conductor process |
| `cancellation` | `bounded-docker-stop` | stop is a bounded container stop whose exit code a monitor reaps |
| `restart` | `run-state-not-durable` | run records are in-memory; survivors are visible only to Docker |
| `report_trust` | `reports-untrusted-until-validated` | reports are bounded, untrusted inputs until validated |

plus `version` (unknown versions refuse), `activated_by`, `activated_at` and a
required `expires_at` (bounded activation; stale contracts refuse). Missing,
malformed, incomplete, unsupported-version and expired contracts all refuse —
and the refusal is observable *before execution* on every entry path that can
start RSI work or land RSI output (below). A green Docker/runner-image probe is
necessary but no longer sufficient.

The same slice binds quarantine evidence to the diff it judged
(`maistro_rsi.quarantine.QuarantineVerdict.diff_sha256`, stamped by every
`quarantine_scan`) and makes the selfbranch shipping gate refuse missing,
stale, candidate-mismatched or malformed verdicts — the #347 fail-closed
conjunction extended with a digest binding, pinned in `SPEC.md` selfbranch-5
and by semantic conformance tests that fail when absent-as-pass behavior is
substituted. The generated PR body states the quarantine evidence it shipped
under (or claims nothing), so guidance cannot assert a pass the evidence does
not carry.

## Shipped entry paths, pinned (slice-1 scope)

| Entry path | Surface | State | Gate |
|---|---|---|---|
| `POST /v1/rsi/runs` (cleanup, greenfield) | Conductor HTTP | **activation-gated** (this slice) + containment-attested (`require_isolation`) | activation contract → policy resolution → dispatch |
| `POST /v1/rsi/runs/{id}/reviews/{sha}` — `approve` | Conductor HTTP | **activation-gated** (this slice): it is the one verb that lands RSI output on a real checkout (`git am` + PR) | refusal before any decision is recorded |
| `POST /v1/rsi/runs/{id}/reviews/{sha}` — reject/revise/resume | Conductor HTTP | operator-invoked, kept operable | settles review state only; never touches the checkout |
| `POST /v1/rsi/runs/{id}/stop` | Conductor HTTP | always available | stops work; safe by definition |
| `GET /v1/rsi/status`, `/test-profiles`, `/runs…`, `/runs/{id}/rlphd` | Conductor HTTP | reporting only | `status` now reports truthful `activation` state (path-free reason) |
| `GET /v1/rsi/models` | Conductor HTTP | refuses `501` (#389) | — |
| `maistro-rsi` CLI / `campaign-cli` / `__main__` / `runner.RsiCycle` | operator tooling | **explicitly operator-invoked**, outside the Conductor | static confinement pin (`test_non_production_reachability.py`) |
| `tools/run_rsi_isolated.sh` | operator tooling | explicitly operator-invoked | the supported isolated loop outside the Conductor process |
| scheduled/background launchers | — | **none shipped** | the Conductor scheduler defines no RSI action; `autorun` is reachable only from operator-invoked modules (confinement pin) |
| baseline mutation (local loop fast-forward) | `maistro_rsi.local_loop` | gated | promotion gate: quarantine + signed approval (#302), promotion contract (M4) |
| export / harvest / PR-summary renderers | `export_policy`, `harvest_boundary`, gate evidence | gated | slices 4–6 extend these; #304/#356/#820 |

The confinement pin (`packages/maistro-rsi/tests/test_non_production_reachability.py`)
remains the structural guarantee: no engine product package imports
`maistro_rsi`, and the Conductor reaches it only through the two
policy-gated files.

## The 20 captured children — slice mapping and parent disposition

Captured states at snapshot time (2026-12-11): **#50 open; the other 19
closed.** Every captured child body carries milestone *M5 — Deferred RSI and
optional Turing autonomy*, and the epic body lists each under "Child work".
Disposition proposed for owner review: **all 20 remain parented under epic
#552 / milestone M5**; none is retained under an earlier milestone by
historical accident; no shared M3/M4 primitive moves under RSI.

| Child | Title (abridged) | State | Slice | Disposition |
|---|---|---|---|---|
| #50 | Converge RSI onto canonical Runs + authorized work source | **open** | 3 `rsi-canonical-work-consumer` | stays under #552/M5; the epic's one open child, acceptance in slice 3 |
| #108 | Weighted proven scenarios as fitness objective | closed | 4 `rsi-trusted-evaluation` | stays under #552/M5 |
| #109 | Protect evaluator/scenario/ratchet artifacts | closed | 4 `rsi-trusted-evaluation` | stays under #552/M5 |
| #111 | Stall detection, lineage review, reseeding | closed | 7 `rsi-governed-reenable` | stays under #552/M5 |
| #114 | Bounded frontier-model campaigns via gateway | closed | 7 `rsi-governed-reenable` | stays under #552/M5 |
| #302 | Quarantine + signed approval before promotion | closed | 5 `rsi-governed-promotion` | stays under #552/M5 |
| #303 | Protect merge/promotion/code-fix decision files | closed | 5 `rsi-governed-promotion` | stays under #552/M5 |
| #304 | Mandatory Bandit gate; report only gates that ran | closed | 6 `rsi-evidence-backed-export` | stays under #552/M5 |
| #305 | Remove live host-shell execution; reject API config | closed | 2 `rsi-canonical-containment` | stays under #552/M5 |
| #306 | Veto candidates that delete/disable tests | closed | 4 `rsi-trusted-evaluation` | stays under #552/M5 |
| #307 | Fail closed when regression judge unavailable | closed | 4 `rsi-trusted-evaluation` | stays under #552/M5 |
| #308 | Exclude `.env`/host secrets from runner build context | closed | 2 `rsi-canonical-containment` | stays under #552/M5 |
| #309 | Eliminate `GENOME_MODELS` command injection | closed | 2 `rsi-canonical-containment` | stays under #552/M5 |
| #342 | Replace audit-trail conformance test asserting the hole | closed | 5 `rsi-governed-promotion` | stays under #552/M5 |
| #347 | Reconcile spec with fail-closed quarantine | closed | **1 (this slice)** | stays under #552/M5; extended with the digest binding this lane |
| #356 | Harvest targets canonical dev tier; validate patches | closed | 6 `rsi-evidence-backed-export` | stays under #552/M5 |
| #359 | Polling error handling, visibility gating, backoff | closed | 7 `rsi-governed-reenable` | stays under #552/M5 |
| #392 | Fail-first evidence in every improvement objective | closed | 4 `rsi-trusted-evaluation` | stays under #552/M5 |
| #509 | Dispatch Conductor RSI runs into the isolated wrapper | closed | 2 `rsi-canonical-containment` | stays under #552/M5 |
| #820 | PR bodies state only gates that actually ran | closed | 6 `rsi-evidence-backed-export` | stays under #552/M5 |

Epic parent itself: #552 is parented to initiative #451 with milestone tracker
#9 (M5) — unchanged. The epic's own hierarchy mutation (registering these as
GitHub sub-issues, if the owner wants the formal relation) is an owner/supervisor
act, deliberately not performed in this lane.

## What this slice does NOT claim

- No ADR-093 conformance change: the Tier 3 dispatch reconciliation belongs to
  slice 2; the activation contract records the topology as it is, it does not
  weaken the isolation floor.
- No re-enable: RSI remains disabled on every deployment that has not recorded
  a contract; recording one remains an explicit, bounded, expiring operator act
  whose acceptance evidence (slices 2–7) is still owed before governed re-enable.
- No epic closure: child states above are capture-time facts, not acceptance
  proofs.
