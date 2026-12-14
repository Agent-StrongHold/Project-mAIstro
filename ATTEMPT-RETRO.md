# ATTEMPT-RETRO — L2864, issue #2864 (commerce package: Order, FulfillmentProvider, Preflight, widgets)

## What I tried
- Froze scope to issue #2864; assigned head `407508145d`, develop base `0d811a2355`. Found the develop-sync merge of `0d811a2355` already in progress and unresolved (staged incoming files, conflict only in `ATTEMPT-RETRO.md`).
- Resolved the conflict in place preserving both lanes' retros (incoming #2886 + prior L2864) and committed the merge as `c98025332a`; merge-base with origin/develop now equals the assigned base. `git diff --numstat origin/develop -- quality/`: only branch-side additions, no row loss.
- Ran CI-exact gates at `c98025332a` (`vulture-ratchet.yml:76-85` argv, `RATCHET_BASE_REV=origin/develop`): vulture exit 0 (0 unclassified), ratchet-provenance exit 0 (56 consumers), shipped-surface exit 0; ruff check/format exit 0 (8049 files); 128 commerce tests passed; suite inventory exit 0 (128 unique, 0 duplicates).
- Re-ran `scripts/check-execution-lifecycles.py`: exit 1 — `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization` (base `0d811a2355`; incoming develop commit touches no `quality/*.json`).
- Independently re-verified production behavior: `preflight.py:186-198` remote-URL refusal; `commerce.py:118-121,146-171` SUBMITTING-only-via-preflight + is_configured gate; `provider.py:82-84` sandbox default true; `provider.py:54-75` SecretBackend resolution; no hardcoded secrets; entry point `pyproject.toml:18-19`/`cli.py:1304`; widgets `order_table.py:97-180`/`fulfillment_status.py` status-based actions only. Appended Round 3 evidence to `REPAIR-2864-VALIDATION.md`.

## What worked
- exact-debt-ledger (the named merge-queue failure) does not reproduce at the merged head: all 3 CI-exact steps exit 0 (1190 findings, 0 unclassified, 0 never-allowlist; provenance + shipped-surface OK). No ledger amendment justified.
- Develop sync completed: incoming #2886 work (governed-invocation identity guard, ADR-121426-1c9d, +4 maistro-core tests with inventory note) preserved unchanged; all deterministic checks green post-merge.
- Production-code spot-checks confirmed the prior round's evidence verbatim at file:line (preflight honesty, submission gating, sandbox default, secrets backend).

## What didn't
- The execution-lifecycle gate still fails identically before and after the sync: `commerce.types::OrderStatus` is banked in-branch (`quality/execution-lifecycles.json:47`) but absent from trusted base `0d811a2355` — in-branch banking is not authorization (two-merge rule). Cannot be repaired branch-side without self-authorizing or renaming the enum, both prohibited.
- Widget "governed actions reauthorized server-side" remains unimplemented: repo grep shows no principal/policy/approval wiring between widget actions and service mutations; workspace_id is isolation, not authorization.
- Live DoD (finalized BookMaker artifact -> real sandbox order) stays UNVERIFIED: `test_cli.py:3,61-75` uses generated blank PDFs and a stubbed Lulu client; no credentials/artifacts supplied. Hosted CI status for PR #2871 also UNVERIFIED (no GitHub mutations allowed).

## What might work next
- An authorized owner lands the `commerce.types::OrderStatus` lifecycle grant on the trusted base (develop) as its own commit; then re-run `uv run python scripts/check-execution-lifecycles.py` on a synced branch. Do not self-authorize or rename domain states.
- Wire widget actions through the existing canonical authorization boundary (governed invocation / principal policy) with allow/deny tests; verify backend-only service credential composition end-to-end instead of provider private methods.
- Obtain finalized BookMaker PDFs + secret-backed sandbox access for a privacy-safe live submission run; then re-run hosted/integration CI on PR #2871.

## Handoff
- Checked 1 issue; done 1 (validation + develop-sync repair); skipped 0; errors 0; next: owner-side lifecycle grant, widget authorization wiring, live-sandbox DoD evidence.
