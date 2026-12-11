## What I tried
- Verifier+writer round for issue #2724 only, branch `auto-2724-2724-certify-external-interaction-production`, exact head `02d719976b96731377f274a6b8f278f7633a1990`, base `f53fbc96120bac2d48bd7fb911d827c3279106ee`; no GitHub mutation.
- Proved `git diff cf1cf20b03..02d719976b` is docs-only (validation record + retro), so product code is byte-identical to validated candidate `93d4985fad` — then re-ran the battery at this head anyway instead of trusting ancestry.
- Third consecutive round: job directory contains **no `check-*.log` files** (only dispatch-context/receipt, events.jsonl, manifest.json, prompt.txt, state.json) — the driver claim "deterministic checks were executed" is false; all checks below were executed firsthand.
- Ran: ruff check/format (clean, 8031 files), CI-exact vulture (exit 0, 1196=1196, no amendment needed), certification preflight (exit 0, ADMISSIBLE 9/9 at 02d719976b) and strict `--gate` (exit 1, fail-closed refusal), fresh pgvector:pg18 container on loopback 55561 with `alembic upgrade head` empty→077, real-PG/OIDC/HTTP pack **136 passed 0 skipped**, certification+vectors **188 passed 1 xfailed**, internal HITL regression **137 passed**, suite inventory ok (21 suites, no delta — no tests changed).
- Appended the round record to `docs/testing/issue-2724-validation-a359246bab.md`; certification ledger left fail-closed (`exit_ready: false`, `candidate_sha: null`, `claims: {}`); committed locally.

## What worked
- Every locally executable check is green at the exact assigned head, reproducing the a359246bab/cf1cf20b03 rounds exactly: 136/0 real-PG-OIDC-HTTP lifecycle (shipped OIDC consumer over loopback JWKS, durable PG invite store, canonical continuation across pool reconstruction, cross-replica races, revocation/cancellation refusals), 188+1x vectors, 137 HITL, clean ruff/vulture/inventory.
- The strict gate's exit 1 is the designed fail-closed refusal (ADMISSIBLE, certified=False), not a defect; `docs/testing/issue-2724-certification-evidence.json` honestly records the unmet AC4.
- Prior-attempt salvage preserved: implementation commits (93d4985fad, e5d20deeaf) and all docs untouched except the appended round record.

## What didn't
- AC4 (hosted CI at a pinned candidate SHA; deployed Entra/Google whole-path UAT: email delivery, both providers, scoped browser UI, policy-required exact-payload signing, real process restart) cannot be produced from this lane — no push permitted, no deployed provider test bed exists here. Whole-lifecycle AC1/AC2 deployment evidence and DOD merged-production certification remain UNVERIFIED for the same reason.
- Driver check logs absent again; nothing to inspect from the driver.

## What might work next
- Owner: run hosted CI and the whole-path deployed/provider-test-environment certification at an exact pinned candidate SHA, then flip `exit_ready`, pin `candidate_sha`, and record claims the gate verifies (it resolves candidate_sha in git as the tree or an ancestor).
- Keep the ledger fail-closed until then; no speculative code or ledger repair without a reproduced defect (vulture 1196=1196 confirms none exists).
- checked=1, done=1 verification round, skipped=0, errors=0; next=owner-supplied certification evidence.
