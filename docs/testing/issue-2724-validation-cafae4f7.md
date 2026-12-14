# Issue #2724 bounded repair validation

## Frozen scope

- Issue: #2724 only; branch `auto-2724-2724-certify-external-interaction-production`.
- Starting HEAD: `cafae4f723180ff0e070c858a0d958b74de485c9`; supplied develop base: `09ad85d61ee53730151f1b757bcb3cb027c3f643`.
- Inspect supplied dispatch evidence, certification checker/claims and relevant ADRs/tests; execute exact vulture repair gate and focused acceptance validation. No remote enumeration or mutations.
- Initial `git log --oneline -20`, `git diff --stat`, `git status --short`: existing implementation preserved, clean tree, no uncommitted salvage needed.
- Job directory `/home/dev/maistro/jobs/5aaea27ab73c49bfa6ea0634fa9903e8` has no `check-*.log`. Driver validation unavailable.
- Prior attempt diagnosis: local validation cannot supply hosted CI or deployed identity-provider UAT. Check current evidence before deciding whether any repair is justified.

## Results

- Exact CI vulture command `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1195 reviewed identities / 1195 findings, unclassified=0, never_allowlist=0. No unbanked identity exists; no ledger amendment justified.
- `uv run python scripts/check-external-interaction-certification.py --json`: exit 0; ADMISSIBLE, landed=9/9, missing=[], certified=false at starting HEAD.
- Same checker `--gate`: exit 1; output `#2724 ADMISSIBLE at cafae4f723180ff0e070c858a0d958b74de485c9: landed=9/9 missing=none`. Strict certification correctly refuses the empty claims ledger (`exit_ready=false`, `candidate_sha=null`).
- `uv run ruff check .` and `uv run ruff format --check .`: exit 0; 8141 files already formatted.
- Read all six newest supplied comments (716 total captured): progress markers and repeated retrospectives, no new CI/UAT artifact. This bounded comparison does not certify all historical comments.
- Read ADR-120826-b7f4 (Proposed): interaction settlement delegates to canonical durable store; governed approvals refuse plain-answer bypass. No architecture changes made.
- Attempted `docs/adr/ADR-082926-d0dc-canonical-execution-spine.md`: not found; skipped guessed filename, resolve actual filename before further inspection.
- Focused pytest pack (exact eight paths in `issue-2724-validation-5b13362d.md`, executed with `uv run pytest ... -x -q`): **305 passed, 1 xfailed**, 60.39s. This includes certification falsification tests, production adversarial vectors, OIDC crypto, canonical forwarding, gateway and internal HITL/fail-closed/refusal regressions. The xfail is the reference in-memory invite reconstruction limitation, not production restart proof.
- `uv run python scripts/check-suite-inventory.py`: exit 0, 21 suites match, 41845 unique identities, zero duplicates. No tests added; no inventory delta needed.
- Source inspection: `canonical_settlement.py:119` calls canonical `settle_interaction`; adapter contract tests explicitly scope themselves to reference-store forwarding, not real-PG/provider certification. No parallel execution authority introduced.
- ADR reference resolution found `ADR-082926-d0dc-save-as-template-records-its-source-object.md`, not an execution-spine ADR. No inference made from the mismatched reference.
- `uv run pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q`: **169 passed**, 5381 deselected (24.29s).
- `uv run python scripts/check-doc-links.py`: exit 0, 4133 Markdown files, zero broken relative links.
- Accepted ADR-090726-9a4e requires exact-effect human-presence signing and no second approval path. The plain external-answer adapter does not substitute for governed approval certification; no policy or authority changed.
- No certification claimed. Real-PG and deployed-provider evidence are not re-established by this focused round.

## Acceptance and handoff

| Criterion | This round's evidence and limit |
| --- | --- |
| AC1 no account, independent progress, restart/replay/race, revoked/forwarded links | Local production vectors and forwarding tests pass. Real-PG restart/race and full deployed email/provider lifecycle UNVERIFIED this round; prior results are not treated as fresh proof. |
| AC2 adversarial security | Local negative vectors, OIDC cryptographic verifier and gateway tests pass. Real-PG cancellation and deployed Entra/Google UI/signing behavior UNVERIFIED this round. |
| AC3 internal HITL | Core durable approval/fail-closed/refusal tests pass within 305-test pack; hive HITL/interaction 169 passed. |
| AC4 exact SHA and CI/UAT | Exact tested SHA above. Candidate-pinned hosted CI and deployed-provider positive/negative UAT UNVERIFIED; strict gate exits 1. |
| DoD merged production path | UNVERIFIED. Preflight availability is not full production certification. |

Disposition: **BLOCKED**, not a speculative source or ledger repair. Owner must provide candidate-pinned green hosted CI and deployed email → both Entra and Google → scoped UI → exact-effect signing UAT, including negative cases. Then re-execute real-PG legs and strict certification against truthful claims. The supplied prior result artifact was not needed to establish the current gate outcome and was not used as evidence.

Changed files this round: this validation record and `ATTEMPT-RETRO.md` only. No tests, source, quality ledgers or claims changed; previous implementation is preserved in git history. Checked 1 issue; certified 0; skipped 0 issues; no unexpected validation failures (strict gate refusal expected).
