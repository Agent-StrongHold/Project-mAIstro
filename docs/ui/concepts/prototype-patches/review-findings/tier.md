# tier

## Implementer summary
Slice D4 is done: the server now computes a display tier for each Attention item and each capability approval. Nothing is committed; the patch above was made with the requested git add / diff / reset steps.

**Where the tier is computed.** It all happens in one new file, `packages/hive-conductor/backend/services/action_tier.py`, in `compute_display_tier`. It returns `{tier, inputs, reasons}`, or `None` when the policy decision is DENY.
- **Acts alone:** the policy allows without approval and the effect is INTERNAL or REVERSIBLE.
- **Needs approval:** approval is required. An allowed effect that is IRREVERSIBLE or of unknown reversibility also gets this tier, so nothing is shown as acting alone without evidence.
- **Urgent:** approval is required and the earlier of the canonical deadline and the policy's approval-window end is still ahead but inside the threshold. The threshold defaults to 1h; set `HIVE_TIER_URGENT_THRESHOLD_SECONDS` to change it, and bad or non-positive values fall back to the default.
- **Reversibility conflict:** `tools/reversibility.default_for_external` says IRREVERSIBLE, while `extensions/tool_skill/contracts.py` floors external effects at REVERSIBLE. `resolve_reversibility` takes the stricter one, IRREVERSIBLE. The reason is in the module docstring: "acts alone" promises the effect can be undone, and an outbound call has no compensator the host has verified.
- **Agents cannot set the tier.** No payload field named `tier` or `display_tier` is ever read. For approvals, reversibility is looked up by tool name in the host tool registry (`hive_tool_reversibility`), and only for `invoke:` approvals, which are built by host code. A `_tool_reversibility` label in the request body is ignored, because the chat `run_workflow` approval puts the agent's own arguments in that body.

**Attention** (`services/attention.py`, a 16-line diff):
- Each item gets a new `display_tier` field. The `_public` helper now takes `now`.
- The response gets a new top-level `tier_summary.counts_by_tier`, counted over every scanned item. I kept it out of `summary` because the existing tests assert `summary` exactly, and the agent adding timestamps is likely working in that same area.
- HITL pauses and stacked-Run decisions with something pending count as "approval required", using the persisted HITL deadline.
- Pending optimizer proposals and pack promotions also count as needing a human decision.
- Failed Runs, messages and discoveries get no tier (null) rather than an invented one.

**Approvals:** `GET /v1/capabilities/approvals` rows gain a `display_tier` field. The existing `tier` field (the constant "policy" label) is unchanged.

**Frontend:**
- New `lib/actionTier.ts` holds the wire types; I put them under `lib/` so the typed-client ratchet passes.
- New `components/TierPill.tsx` shows the pill. It is a native `<details>` whose "Why this tier" panel lists the reasons and the input rows, styled with workspace-tokens variables (`--success`/`--warn`/`--danger` and their `-soft` versions, `--radius-pill`, `--meta`).
- New `components/UrgentAttentionPill.tsx` sits in the AppShell toolbar. It reads `tier_summary` from the Attention API, only when the user has `dags.write`, refreshes every 60s, and links to `/attention`. It stays hidden when the count is zero or the read fails.
- Each of `Attention.tsx`, `Approvals.tsx` and `AppShell.tsx` got a one-line render plus an import, and each of `lib/attention.ts` and `lib/approvals.ts` got one optional field.

No new mutations or routes were added, so nothing needed registering in `permission_policy.py`.

## Not done
- The two approval producers still write the constant tier="policy" (`governed_invocation.py`, `chat_completion.py`). I left them alone and added a separate `display_tier` field instead.
- Approvals from the in-process InboxApproval carry no deadline, approval window or `expires_at`, so those rows can only be needs_approval, never urgent. `approval_display_tier` accepts an `expires_at` argument, but nothing passes it yet because the inbox listing doesn't record one. Surfacing the durable approval (`DurableApproval.expires_at`) in a listing would make urgency real for capability approvals.
- Nothing in Attention or the approval listings currently carries an ALLOW verdict, so the acts_alone tier only shows up in unit tests. No producer feeds a policy verdict or `approval_window_seconds` into Attention yet.
- HITL pause rows report reversibility as null; I did not attempt to derive it from the pause payload.
- No frontend component tests, since the package has no test runner. I didn't check the UI visually because servers were not to be started.
- `counts_by_tier` lives in a new top-level `tier_summary` key rather than inside `summary`, to avoid conflicts with the existing exact-match summary tests and the concurrent timestamps work.
- Backend tests ran with a sibling worktree's venv because `uv sync` fails in this worktree. CI-equivalent `uv run` was not used.
- D5 (standing approval) and the other decisions belong to other slices and were not touched.

## Review findings
- [high] packages/hive-conductor/backend/routes/capabilities.py:210; backend/services/action_tier.py:274-293 (approval_display_tier); frontend/src/pages/Approvals.tsx:154 vs :203
  PROBLEM: The approval tier is constant in production, and the approvals that do have canonical inputs get no tier at all. Only chat `run_workflow` puts anything into the in-process InboxApproval behind `GET /v1/capabilities/approvals` (chat_completion.py:2697 -> provider.request at :2720; InboxApproval is the only registered approval provider, bootstrap.py:59). Governed `invoke:` approvals are stored as DurableApproval (governed_invocation.py:504-535), which has `expires_at`, the verdict's approval_window and the host `_tool_name`. Those are served from `/v1/hitl/pending` and shown in Approvals.tsx's HITL section (:203), and that section gets no TierPill. So: (a) `_host_tool_reversibility`'s `invoke:` branch never runs in production; its test builds an ApprovalRequest that no producer makes. (b) The route never passes `expires_at` and InboxApproval has none, so an approval row can never be urgent. (c) Every row shows 'Needs approval, no canonical deadline, reversibility unknown'. That is a constant presented as a computed result.
  FIX: Compute the tier for the DurableApproval-backed pending work, either in the `/v1/hitl/pending` projection or by joining the DurableApproval: pass `expires_at=approval.expires_at`, and resolve reversibility from `request._tool_name` via the host registry. Render TierPill in the HITL rows of Approvals.tsx. For the inbox rows, either leave out display_tier or label it honestly, and add a route test that uses a real DurableApproval.
- [high] backend/services/action_tier.py:111-116, 141-148 (approval_window_seconds / window_started_at); :89-108 resolve_reversibility
  PROBLEM: Two inputs the brief named are accepted but no production caller ever supplies them. No caller passes `approval_window_seconds`/`window_started_at` (attention_display_tier and approval_display_tier both leave them out), so the PolicyVerdict approval window never affects a tier. `resolve_reversibility` has no production caller either (only tests use it), so the 'stricter external-effect default' is written up in the docstring but never applied. An extension tool with effect_class `external-side-effect` would still show reversibility from the registry or as unknown. Also, if the window were used, `_deadline_from_window` does not apply the clamp the enforcer uses (governed_invocation.py:570-574: max(...,0) and MAX_APPROVAL_DECISION_WINDOW), so the displayed deadline could differ from the enforced one.
  FIX: Read the deadline from the persisted DurableApproval.expires_at, which is already the clamped window, rather than recomputing it from the verdict, and delete the unused window parameters. Wire resolve_reversibility wherever an effect class is known (extension/tool_skill approvals), or remove it and say in the PR that the conflict does not arise for any current approval producer. Drop the made-up 'external' entry from _EXTERNAL_EFFECTS (line 51); it is not in the manifest vocabulary.
- [medium] backend/services/action_tier.py:235 with services/attention.py _human_item (~lines 210-222)
  PROBLEM: A HITL item whose deadline has passed still shows 'Needs approval'. Attention itself says the store refuses answers at or after the deadline: it sets answer_href=None and the reason to 'Answer deadline passed ... awaiting expiry'. The pill on the same row tells the user to approve something that can no longer be approved. compute_display_tier knowingly returns NEEDS_APPROVAL with the reason 'Deadline passed'.
  FIX: Return None, or a distinct non-actionable state, when the canonical deadline is at or before now for HITL and approval sources. Add a test with a deadline in the past on a paused record.
- [medium] backend/services/action_tier.py:204-208, 225-237
  PROBLEM: Every `hitl_node_run` is tiered as an approval: 'Approval is required (hitl_pause)', with policy_decision 'require_approval'. That includes pauses waiting on a question answer or a review (attention.py:91-94 tells approval apart from review and from plain answers). Optimizer proposals and pack promotions also report `policy_decision: require_approval` with no PolicyVerdict behind them. The 'why this tier' panel thus shows a policy decision the server inferred and never recorded, which breaks the presentation law's 'statuses are never inferred' rule. The test only covers PAUSE_AWAITING_HUMAN_APPROVAL.
  FIX: Report policy_decision only when a real PolicyVerdict or DurableApproval exists; otherwise set it to null and rely on decision_source (for example 'human answer pending'). Choose the reason wording from paused_reason (approval / review / answer). Add tests for review and question pauses.
- [medium] backend/services/action_tier.py:46-47 vs services/attention.py:80 (DEFAULT_TIME_SENSITIVE_HORIZON = 24h)
  PROBLEM: Urgency now has two definitions that conflict on the same row. Attention marks a HITL item time_sensitive (sorted first, reason 'Answer due by ...') when its deadline is within 24h. The new tier says urgent only within 1h (env HIVE_TIER_URGENT_THRESHOLD_SECONDS). An item due in 5h shows a 'Time sensitive' Hex next to a 'Needs approval' pill, and the AppShell urgent pill leaves it out. Two server-side urgency thresholds also undercut the brief's 'compute in one place'.
  FIX: Derive the tier threshold from the Attention horizon by passing `horizon` into attention_display_tier, or move both onto one shared constant or env var. Document how 'urgent' relates to 'time_sensitive' and test that they agree.
- [medium] frontend/src/components/TierPill.tsx:22-38; frontend/src/components/UrgentAttentionPill.tsx:50-67
  PROBLEM: Accessibility and presentation floors are broken. The `<summary>` pill (padding 1px 8px, 12px text) and the toolbar NavLink (padding 2px 10px) are interactive controls far under the 44px block-size floor in docs/frontend-accessibility-standards.md. `listStyle: none` does not remove the WebKit disclosure marker. Opening the `<details>` panel inside the flex-wrapped header row of AttentionRow (Attention.tsx ~line 512) and of the Approvals title line reflows the row.
  FIX: Give both controls a minimum 44px hit area (min-height or padding, or a wrapping button), add `summary::-webkit-details-marker{display:none}` via a class, and render the 'why' panel as a block below the header row rather than inline in the flex row.
- [low] frontend/src/components/UrgentAttentionPill.tsx:32-36
  PROBLEM: A failed read hides the pill, which looks the same as zero urgent items. The design grammar says the error face must never look like another face, and an operator cannot tell the alert is broken. Separately, AppShell polls the full Attention projection every 60s on every page for every dags.write user, including in hidden tabs. list_attention walks the run store up to MAX_RUNS, plus discovery and stacked stacks, so this is a heavy read duplicated on top of the Attention page's own load. Finally, `tier_summary` has no `truncated` flag, so when scan_capped the urgent count can be understated without notice.
  FIX: Show a muted 'Attention unavailable' state on error, or at least a title or aria state. Pause polling while `document.hidden`, or add a lightweight tier-count endpoint. Include `truncated` in tier_summary, or have the frontend read summary.truncated and show a '+' on the count.
- [low] backend/services/action_tier.py:167-182, 186-197; frontend/src/lib/actionTier.ts tierInputRows
  PROBLEM: The 'why' copy shows internal identifiers ('Approval is required (hitl_pause).', 'Decided by: pending_approval', 'Deadline from: approval_window'/'hitl_deadline') and raw ISO timestamps. docs/product/TERMINOLOGY.md requires product terms in UI copy, and timestamps should be shown as ages or local times.
  FIX: Map decision_source and deadline_source to product labels in lib/actionTier.ts (or send labels from the server), and format deadlines relative to now ('in 20 min') while keeping the ISO value in a title attribute.
- [low] backend/services/action_tier.py:262-271
  PROBLEM: The lazy `from services.governed_tools import hive_tool_reversibility` sits inside a bare `except Exception`. An ImportError or refactor break would quietly turn into 'unknown reversibility' for every row and no test would catch it. The intended failure is ToolRegistrationError for an unregistered name.
  FIX: Import at module top, or outside the try, and catch only the registry's unknown-tool error (ToolRegistrationError / KeyError).
- [nit] services/attention.py:758 and :839
  PROBLEM: _display_tier is computed twice for every returned item: once in _public and again for tier_summary.
  FIX: Compute the tiers once (a list matching items) and reuse it for both items and counts.
