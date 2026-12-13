## What I tried
- Froze issue #2826 at HEAD 5301aee2b3f5; inspected supplied dispatch and all five check logs.
- Read canonical-store/recovery ADRs and ADR-093; inspected pack_lanes.py and adjacent tests.
- Ran exact requested vulture scan, factory pytest, ruff lint/format, lifecycle, convergence, reachability, dispositions and model-egress gates.
- Added REPAIR-2826-NOTES.md with current evidence and all six acceptance assessments.
- No production/test/quality-ledger changes: requested scanner findings did not reproduce.

## What worked
- Exact vulture scan: 1196 reviewed identities -> 1196 findings, exit 0.
- `uv run pytest packages/maistro-core/tests/factory -x -q`: 100 passed.
- `uv run ruff check .` and `uv run ruff format --check .`: pass.
- All five additional focused gates exit 0; supplied inventory matches 20889 core tests.
- Existing work and canonical execution architecture preserved; no grants or GitHub mutations.

## What didn't
- No failing vulture identity to repair; earlier authorization-only blockers are obsolete.
- Production acceptance is not established: no lane constructor call outside its own module.
- pack_lanes.py:588-605 does not give the runner its sandbox instance.
- pack_lanes.py:605-620 records usage only after runner returns; injected exception test is not mid-turn accounting evidence.
- pack_lanes.py:710-724 reclaims without canonical lifecycle reconciliation.
- Egress gate says exactly: "9 reachable escape(s) awaiting #56 migration"; exit 0 is not zero-HTTP end-to-end proof.
- No command failed; all six product acceptance criteria remain UNVERIFIED.

## What might work next
- Wire a production canonical Run/Attempt execution root to sandboxed execution, Invocation usage and permission enforcement.
- Add real first-party-pack repository execution plus Linux deny/credential/exec/SIGKILL checks with inventory notes.
- Prove mid-turn accounting and killed-worker recovery via persisted canonical lifecycle reconciliation.
- Identify install-split consumers and demonstrate UI/Agent/API parity plus owner walkthrough.
- Do not repeat ledger banking or infer acceptance from passing contract-unit tests.

## Historical appendix — retro from origin/develop 45850601b46e (lane L2828, #2828 verification round)
- What I tried: read the full issue (#2828), dispatch context, driver check logs (check-0..4: uv sync, ruff, fleet_comms 45-subset, inventory — all pass), and the inherited NEEDS-DEEP-REVIEW block from job 4be90db99e. Re-proved every named merge-queue failure at that head with CI's exact argv: `check-durable-table-inventory.py` -> "ok: 136 durable tables" + `tests/test_check_durable_table_inventory.py` 37 passed; `check-frontend-typed-client.py` exit 0 "none new" + mypy 10-package argv "Success: no issues found in 1215 source files"; bandit security.yml argv Medium+ 0 (SAST); suite inventory 21/21 ok / 41207 unique; ruff clean; provenance/shipped-surface/vulture 1196/1196 all exit 0, no ledger amendment. Ran the fleet_comms suite (90 passed) and independent cross-process acceptance probes (`python -m maistro.fleet_comms --decision-store`). Confirmed architecture facts: zero FleetComms references in packages/hive-conductor; production permission path is the HITL answer route settling the Container-selected ApprovalStore (routes/hitl.py:240).
- What worked: every named CI failure from that merge-queue evaluation fixed at that head; durable-table retention entries (136), bandit-clean SELECT literals, develop-merge cure for the typed-client ratchet; "Event loop is closed" errors documented pre-existing teardown noise (.github/workflows/quality.yml:114-116).
- What didn't: AC-5 and AC-6 remain unproven product work: no worksurface composes the stream, and hive-conductor has zero FleetComms references — routes/attention.py still projects services.attention and no route reads the durable decision store. Three consecutive retros agree; not closable by CI repair from that lane.
- What might work next: AC-6 — project the decision stream into the #1049 Workspace attention; AC-5 — add the worksurface with keyboard/screen-reader deciding paths, then obtain the owner walkthrough; re-run hosted CI on PR #2835.
