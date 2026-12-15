# agent-bar

## Implementer summary
Slice agent-bar is done: 12 files, nothing committed. The patch includes the two new files.

The biggest caveat first: the Workspaces chat route (`/v1/chat/stream` in routes/chat.py) still runs with tools turned off. It returns one `done` frame and never produces a `tool_result`. So the backend now emits sources, but the dock won't show any until tools are enabled on that path. The context chips (part B) do show on every turn today.

**Pre-existing bug I fixed (it blocked part B).** `_admit` in routes/chat.py awaited `conversation_sessions.get_session_workspace`, which is not async. Any chat turn that sent `project_id`, `session_id` and `workspace_id` together crashed with a TypeError (a 500). Nothing in the UI sent `project_id` before, so it never showed up. Now that the dock sends it, every dock turn on `/w/:ws/p/:pid` would have failed. Removing the stray `await` fixed it, and a new test covers it.

**(A) Sources on tool results**
- New helper `_frame_citations(tool_name, result)` in `backend/services/chat_completion.py`. Only `web_search` (its citations list) and `browse_url` (the one page it fetched) produce sources.
- It returns nothing when the result was blocked by the gate or is an error. It keeps only http(s) links, drops links with a username or password in them, removes duplicates, and caps the list at 8 (title 200 characters, snippet 280).
- The streaming `tool_result` frame now carries `citations` when there are any. They are a subset of the result the gate already scanned, so nothing new reaches the client.

**(B) Typed context on each turn**
- New strict pydantic models `ChatClientContext` (`view`, `route`, `visible_panels` with at most 12 entries, optional `selection`) and `ChatSelectionRef` (`kind`, `id`, `label`) in `models/schemas.py`. Unknown keys, wrong types and oversized values are refused.
- `routes/chat.py` validates `client_context` before the gate. A bad one gets a 422 that names the bad fields without echoing their values.
- The context is saved on the Run as `provenance["client_context"]`. That needed a small new optional parameter in maistro-core: `ChatRunAdmitter.admit(client_context=...)`, passed through from `admit_turn`.
- It is not put into the model prompt. A test confirms none of it appears in the requests sent to the model.
- The stream now sends a `context` frame before `done`, listing what was received, with `in_prompt: false`. The frame includes `context.project_id` only when the session's Project scope was actually recorded, meaning the user is allowed to see that Project. `/complete` returns the same echo under `context`.
- No intent router was added (#2809).

**Frontend**
- `lib/chatSessions.ts`: typed parser `parseChatStreamFrame`, which checks each field's type and drops non-http(s) sources. It also adds the citation and context types and new optional `project_id` and `client_context` fields on `openChatStream`.
- New `lib/agentContext.ts` builds the context when a message is sent: the view comes from the route, and the route is trimmed to the server's limits. A panel counts as visible only if an element marked `data-agent-panel` is on screen at that moment.
- `CompositionRenderer.tsx`: each widget now carries `data-agent-panel={region.module}`. Those are the only panels marked so far.
- `WorkspaceAgentDock.tsx` sends `client_context` on every turn. It sends `project_id` when you're on `/w/:ws/p/:pid` and that Workspace is the active one. It shows source chips (title plus host; opens in a new tab with `rel="noopener noreferrer"`) and context chips such as "In view: Home", "Project: <id>", "Panel: <module>". The context chips are labelled "recorded, not yet used by the agent".
- New CSS in `index.css` uses only existing Workspace tokens and keeps the 12px minimum.

## Not done
- Sources will not show in the dock until tools are enabled on the Workspaces chat route. `/v1/chat/stream` there is still tools-off and sends one `done` frame, so the `tool_result` frame with `citations` only comes from the agent loop in `services/chat_completion.py`. Enabling tools is outside this slice.
- Context is recorded and echoed only for turns that reach the model. Turns refused by the gate and turns taken by the brief interview path get no `context` frame and no recorded context, though the 422 check still applies to them.
- Selection support exists end to end (model, type, chip), but no screen produces a selection yet, so the dock never sends one.
- Only composition widgets are marked as panels (`data-agent-panel`). Other page regions report no visible panels until someone marks them.
- Context chips only appear on live turns. A conversation reloaded from the saved session has no chips, because context lives on the Run, not in the transcript.
- Nothing new needed adding to permission_policy.py (no new permission-gated actions). types.gen.ts was not regenerated, because `client_context` is an untyped extra field; the client types are hand-written in lib/chatSessions.ts.
- No frontend unit or e2e tests were added (the repo has no frontend unit test runner). The dock's new rendering has only been checked by tsc and the build.
- `selection.label` and `selection.id` are strings the client controls. They are saved on the Run and echoed back without a gate scan. They never reach the model and React escapes them on render, but they will need a scan once context goes into the prompt.

## Review findings
- [high] packages/hive-conductor/backend/routes/chat.py:386 (_admit, set_project_scope call after admit_turn)
  PROBLEM: The dock now sends project_id on every /w/:ws/p/:pid turn, so the scope-recording block in _admit now runs on every dock turn there. It runs after admit_turn has returned a Run that is RUNNING and already marked dispatch-pending (services/chat_runs.py:254-259). set_project_scope -> authorize_composition -> workspace_authority.member_role / project_store.get / _write can raise for reasons other than ProjectCompositionDenied (store or DB errors). When that happens _admit raises before any StreamingResponse or execute_turn exists. cancel_unstarted never runs and the dispatch shield is never released. The result is a 500 and an orphaned RUNNING Run that the sweep is shielded from and that counts against the active-Run ceiling. This was latent before because the old stray `await` crashed and no client sent project_id. Removing the await makes the path reachable.
  FIX: Wrap the scope recording so it fails closed without losing the turn: `try: scoped = await set_project_scope(...) except HTTPException: raise except Exception: logger.warning(...); scoped = False`. Or, on any exception, call `await cancel_unstarted(turn)` before re-raising. Add a route test that monkeypatches authorize_composition to raise RuntimeError and asserts the Run is not left RUNNING.
- [medium] packages/hive-conductor/backend/services/chat_completion.py:3371 (run_chat_completion_streaming tool_result frame)
  PROBLEM: Part (A) cannot be reached in production. run_chat_completion_streaming has no non-test caller anywhere in packages/ (grep finds only its definition), and /v1/chat/stream goes through execute_turn and _model_call and emits only context/done frames. The summary says tools are 'turned off on that path', but in fact the generator isn't wired to any route at all. So the new source-chip UI in WorkspaceAgentDock (lines ~410-425) and the citation merge logic can never render. The only coverage is a unit test that drives the orphaned generator directly.
  FIX: Either state plainly in the slice notes and the PR that sources are dormant until the agent loop is wired into a route (and file a follow-up), or drop the dock rendering until a real path emits tool_result frames. Don't present (A) as delivered.
- [medium] packages/hive-conductor/frontend/src/components/WorkspaceAgentDock.tsx:483-484 (DockContextChips)
  PROBLEM: Presentation law: sighted users see chips like 'In view: Home' / 'Panel: Goals' under the assistant's answer, which suggests the agent used that context. The text 'recorded, not yet used by the agent' lives only in aria-label and a title tooltip. A tooltip is invisible on touch and can't be reached by keyboard, so the visible UI implies a status the backend says is false (in_prompt: false). The implementer's summary says the chips are 'labelled' this way, but they are not visibly labelled.
  FIX: Render a visible caption in the chip row, e.g. a leading muted 'Sent, not used yet:' item, or a prefix driven by the frame's in_prompt flag (carry in_prompt onto DockTurn and show the caveat when it is false). Keep the aria-label consistent with it.
- [low] packages/hive-conductor/backend/routes/chat.py:308-316 (_client_context 422 detail)
  PROBLEM: The docstring promises 'names the offending fields (never their values)', but for extra='forbid' errors the loc is the client-supplied key name itself, which is unbounded and arbitrary. Verified: a 5000-char key is echoed back verbatim in detail.fields. That reflects attacker-controlled content and adds unbounded response size, up to the 10 MB body limit.
  FIX: For errors of type 'extra_forbidden', report a fixed token (e.g. 'client_context.<unknown key>') or truncate each loc segment to the schema's own field names and drop the rest. Cap the number of reported fields.
- [low] packages/hive-conductor/frontend/src/components/WorkspaceAgentDock.tsx:476 and frontend/src/lib/agentContext.ts:31
  PROBLEM: Panel chips are labelled through viewLabel(), which looks panels up in the VIEW_LABELS route map. A composition module whose slug happens to match a route key (e.g. 'knowledge', 'dags', 'rsi') would show the route's label ('Inner Temple', 'DAG Builder') instead of the module's own name. That puts a label the server never received on screen.
  FIX: Use a separate humanizer for panels (slug to words) that does not consult VIEW_LABELS, or pass the module's registered display name through data-agent-panel-label.
- [low] packages/hive-conductor/frontend/src/components/WorkspaceAgentDock.tsx:414-423 (source chip anchor)
  PROBLEM: Accessibility: the source links open in a new tab (target=_blank) without telling screen-reader or keyboard users. The snippet lives only in the title attribute, which assistive tech often doesn't announce and touch users can't see.
  FIX: Add visually-hidden text such as '(opens in new tab)' inside the anchor, or an aria-label like `${title}, ${host}, opens in new tab`. Render the snippet as visible or sr-only text instead of relying on title.
