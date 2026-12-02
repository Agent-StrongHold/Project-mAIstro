---
inventory-delta:
  tests/: +5
---
# Issue 376 frontend accessibility gate

Two focused checks cover the new source gate: a mutation-style fixture proves
font declarations below the 12px secondary-text floor are rejected, and the
checked-in frontend trees are executed through the real gate. Browser axe and
keyboard journeys remain in `packages/hive-conductor/tests/e2e/`, which CI runs
against the compose app.

Follow-up: these two cases now live in
`tests/test_check_frontend_accessibility.py`, so the root CI test job actually
collects them. The original `scripts/tests/...` inventory key was not a
registered suite and made the inventory gate fail; this note now names the
existing `tests/` suite rather than adding a new collection authority.

Coverage-repair addendum (CI-repair round at 5ddc43b10): the diff-coverage gate
failed the change because `check_frontend`/`main` in
`scripts/check-frontend-accessibility.py` were only exercised through a
subprocess, which the in-process coverage producer cannot see (38.2% of changed
lines). Three in-process cases now drive every floor's failure message, the
single reviewed HTML-sink allowlist, and `main()`'s both exit codes against a
synthetic frontend tree; `scripts/check-diff-coverage.py --base` reports the
file above the 90% line / 80% branch floors. Delta moves +2 -> +5 for `tests/`.

Develop-sync reconciliation (merge of origin/develop a231d3c08): the Conductor
frontend was redesigned upstream and the one reviewed HTML boundary moved to
`src/lib/visualArtifactRenderer.tsx` (#768 one-sink contract, enforced by
`visual-artifact-boundary.spec.ts`). The retired `SanitizedDeckMarkup.tsx`
wrapper is dropped in favor of that boundary and the source gate's allowlist
names it; both workspaces' `accessibility-baseline.json` are regenerated against
the merged tree (`--write-baseline`), so every warning group carried across the
merge matches a real current finding. The floors land on the redesign in
`src/index.css` (declared `--a11y-*` tokens, 44px control floor, visible focus)
and sub-12px text the redesign itself had re-introduced (0.63rem/11px/0.6rem)
was raised back to the 12px floor. No test counts change in this note: the
gate/ratchet suites above are untouched (+2/+8 stand).

Browser evidence (post-merge): the CI-equivalent harness
(`docker compose -f docker-compose.test.yml --profile test up --build
--exit-code-from e2e-tests e2e-tests`) was run against the merged tree. With
the modal journey's `color-contrast` exclusion removed, the first run failed
exactly one of 248 journeys: the New Mission dialog's selected P3 priority
pill measured 3.48:1 (white on `#5b8fb3`, axe `color-contrast`, serious).
The PRIORITY_PILLS tints are now the darkest step of each hue that clears
4.5:1 (P1 5.35, P2 5.04, P3 5.38, P4 7.50, P5 5.02; P0 already passed at
4.96), so any selected pill passes in either scheme. The full re-run passes
248/248 journeys, including the credential, modal, sanitizer, and keyboard
suites with contrast enabled.
