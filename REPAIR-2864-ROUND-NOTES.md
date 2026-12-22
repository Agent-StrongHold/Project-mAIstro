# Issue #2864 repair evidence (2026-12-14)

Scope frozen: issue #2864 only; assigned worktree and starting head a2ff4f1073686e89d2aaa2f99bef1dcc782e4870; trusted develop base 09ad85d61ee53730151f1b757bcb3cb027c3f643. No GitHub mutations or ledger/grant changes without reproduced evidence.

Initial state: clean; starting head matches. Read existing retrospective and supplied dispatch snapshot. Driver check-0..4 logs show dependency sync, ruff, format, 128 commerce tests, and commerce inventory passing. These are driver evidence, not independent reproduction.

Independent reproduction: with RATCHET_BASE_REV=09ad85d61ee53730151f1b757bcb3cb027c3f643, CI-exact provenance, shipped-surface, and vulture commands pass (1190 findings, 0 unclassified, 0 commerce-unused-function). No ledger amendment warranted. Execution-lifecycle command fails: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`. This requires trusted-base owner action, not branch-side self-authorization.

Assumption: writer CI-repair role applies. Reproduce exact-debt-ledger first; do not broaden into unrelated implementation or self-authorize domain lifecycle grants. Existing retrospective is preserved in git history; this round replaces the root retro with the required four-section report.

## Completed validation

- `uv run ruff check .`: pass; `uv run ruff format --check .`: pass (8051 files).
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; dependency deprecation warnings only.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: pass; 128 collected / unique identities. No tests added or removed, so existing +128 inventory delta is unchanged.
- CI-exact provenance, shipped-surface, and Vulture commands: pass; named merge-queue failure not reproduced. No genuine dead identities or unbanked identities to repair.
- `uv run python scripts/check-execution-lifecycles.py`: exit 1; exact failure quoted above. `scripts/check-execution-lifecycles.py:787` explicitly loads authorizations from the trusted base. Cannot repair through a candidate ledger/grant edit.

## Acceptance audit

- Order lifecycle, variables, artifact references, price/cost: `types.py:413-494` and passing type/service/CLI tests; no settlement added.
- Provider cost/preflight/submission and sandbox default: passing provider/CLI tests; `providers/lulu/provider.py:79-84` defaults sandbox. Secret backend adapter exists (`:96-119`), but secure production shell composition remains UNVERIFIED; tests do not establish that acceptance end to end.
- Preflight validates actual local PDF structure and refuses remote/unreadable artifacts: `services/preflight.py:179-220`; passing service tests and CLI `test_preflight_real_pdfs_pass` / `test_preflight_refuses_remote_urls`. Service submission requires SUBMITTING (`services/commerce.py:146`), and normal preflight sets it only on passed result (`:118`). This is not evidence against malicious direct state mutation.
- Widgets present table/status and action metadata: passing widget tests. Governed server-side reauthorization NOT implemented: registry permissions are annotations (`widgets/registry.py:54,62`), action selection is status-only (`widgets/order_table.py:97-175`), service mutation signatures carry workspace IDs but no principal/policy (`services/commerce.py:84,130`). Workspace scoping tests do not prove authorization. ADR-081226-6b46 requires authorized Binding/Invocation, not a competing authorization path.
- Shell DoD: passing CLI tests exercise real command/service composition with generated PDFs and a stub Lulu client (`tests/test_cli.py:150-216`). Actual finalized BookMaker export -> live sandbox order remains UNVERIFIED; no artifact or secret-backed live run was supplied/executed.
- Non-book pattern without Canvas: passing `TestNonBookPattern.test_custom_format_order_lifecycle` (`tests/test_cli.py:344` onward) exercises custom-format order path. Live provider acceptance remains outside that evidence.

Disposition: BLOCKED. Checked 1; done 1 (bounded CI-repair validation); skipped 0; errors 1 (lifecycle gate). Next: trusted-base owner authorization, canonical governed widget integration, actual BookMaker/sandbox evidence. No hosted CI claim or GitHub mutation.

