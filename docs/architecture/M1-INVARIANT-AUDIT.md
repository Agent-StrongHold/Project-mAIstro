# M1 invariant audit — first pass

Status: first **Now** pass for [#3111](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3111),
read against `origin/develop` at `a922bd6be`. This note maps required invariants
to assigned work, records leftover `maistro-server` entry points, and names
closed issues whose guarantee is not yet on the shipped server. It is not
closeout evidence. Sampling and source inspection do not prove a production
path. Closeout still needs executed evidence, a negative test, and an
independent review.

Governing records: the current exit conditions on
[#5](https://github.com/Agent-StrongHold/Project-mAIstro/issues/5),
[ADR-122926-3062](../adr/ADR-122926-3062-m1-closeout-proof.md), and
[OWNER-DECISIONS.md](OWNER-DECISIONS.md). Where an older criterion disagrees,
the later decision governs.

## Required invariants

| ID | Invariant | Assigned work | On develop `a922bd6be` |
|---|---|---|---|
| I1 | Model access comes from the M1 setup API. A fresh install says a provider needs connecting. | #3332, #3333 | Open. #3430 is another branch's restart proof. |
| I2 | Product operations are defined once and served over the transport that fits them. | #3378 | Open. No shared operation contract is on develop. |
| I3 | Conversation turns go through the persistent Agent. In M1 the Agent answers or starts a graph only when the user asked. | #3379, #3380, #3375 | Open. Identity stores ride on unmerged #3406. Starting autonomy is #3443. |
| I4 | A Subagent runs as a graph node under the Agent. | #3382 | Open. Waits on identity. |
| I5 | Agent IDs, server-held signing keys, permission limits, and always-ask actions are enforced from the stored record. | #3372, #3373, #3374 | Open. Code rides on #3406 and #3427. |
| I6 | Run inspection and control read canonical Run truth. | #1036 | Open. #3439 is the inspection slice. Cross-instance cancel stays #3348. |
| I7 | Canvas generation uses hooks and Runs on durable scoped assets. | #2311, #857, #3127 | Open. #2311 is assigned. #3437 covers the current generation-route slice. |
| I8 | System workers run recovery, events, dispatch, cleanup, and budgets with Hive Conductor absent. | #3381 | Open. Develop ticks abandoned Attempts and durable events. Graph recovery, schedule firing, and queued Graph start are not on the server cadence. |
| I9 | Competing execution lifecycles are removed. | #3383, #3384, #93 | Open. #3384 is #3441. #3383 waits on task-admission work. #93 depends on assigned #2311. |
| I10 | Builders is outside M1. Its direct model calls are disabled. | #3385 | Open. #3449 disables the Builders product path. |
| I11 | One governed model and effect door. No reachable unowned bypass. | #56, #2926, #2928, #2929, #2930 | Open. Hive callers are recorded as retired at cutover and are not patched. |
| I12 | Interrupted Runs retry a limited number of times when safe, and an unclear outside effect is reconciled or asked. | #3336, #3341 | Open. #3336 stays open for explicit chat retry. #3434 is the reconciliation slice. |
| I13 | Product state survives restart. | Owner decision 20 | Open for M1 product stores. External interaction invites stay in process memory; durable settlement is deferred to #2721. |
| I14 | The seven proof scenarios and this audit pass. | #459, #3111 | Open. This note is the first Now pass only. |
| I15 | Every M1 child is completed, obsolete with evidence, or reclassified, and has one canonical parent. | #5, #446 | Open. |

Earned autonomy after the starting level, randomized reviews, Workshop screens,
and Hive data migration are outside this M1 list. Decisions 11, 15, and 23, and
#3375's after-M1 criteria, keep them later.

## Historical criteria

| Historical criterion | Disposition |
|---|---|
| Builders product composition is an M1 exit | Superseded. Builders leaves M1 (#3385). |
| Hive ordinary chat is the M1 conversation path | Superseded. The path is the persistent Agent on `maistro-server` (#3379, #3380). Hive stays the capability checklist. |
| Evolve scenarios gate M1 parity | Superseded. Evolve moved to v1.2. |
| Full historical census of every old AC | Superseded by this invariant audit (ADR-122926-3062). |
| One Workspace/Project ownership model | Maps to I7 and the closed M1-A stores. Live recheck still belongs at closeout. |
| Every producer creates canonical Run/NodeRun/Attempt state | Maps to I8 and I9. The task queue still executes admitted Runs on develop. |
| Capability to Invocation is the production effect door | Maps to I11. |
| One event and recovery plane with production consumers | Maps to I8. |
| Strict parity with zero abstention | Maps to I14 and #459. |
| Truthful shipped surfaces | Maps to I14 and closed #465. The leftovers below are the current sweep. |

## Leftover `maistro-server` entry points

Observed on develop `a922bd6be`:

- `GET /v1/models` returns the static ids `maistro-tier-1` through `maistro-tier-4` from `packages/maistro-server/src/maistro_server/api/models.py`. Workspace discovery already lives at `GET /v1/workspaces/{workspace_id}/model-access/models`. No open issue owns replacing the static list.
- `main.py` mounts `tasks`, `runs`, `workspaces`, `webhooks`, `ws`, and `user_model` again at the root. The comment says those mounts will be removed in v2. They call the same handlers as `/v1`.
- Lifespan starts `TaskRunner` over the task queue. `#3383` owns retiring that queue in favor of Run admission.
- Lifespan starts abandoned-Attempt recovery and the durable-event tick. It does not start queued Graph recovery, due Graph resume, or schedule firing.
- `packages/maistro-server` has no HITL route. Hive Conductor still serves `/v1/hitl/...`.
- External interaction invites use `InMemoryInteractionInviteStore` in `main.py`. The lifespan comment assigns durable invite state to #2721, which is deferred to v1.2.
- `POST /v1/chat/completions` remains the OpenAI-shaped chat door. Chat tests send `maistro-tier-3`. That door is separate from the Agent conversation path in I3.

Provider probe and model discovery use the approved gateway `/models` seam. They are setup calls, not chat completions.

## Closed issues that still need a live server check

The closed `milestone:M1` list on 2026-12-31 contained 251 issues. Titles were read. The rows below are the guarantees whose absence is visible on this develop head. A closed issue is not reopened here.

| Closed issue | Guarantee in the title | What develop shows |
|---|---|---|
| #244 | Pending human work can be seen and answered | No HITL route under `packages/maistro-server`. Hive still has the door. #3447 adds a server door and is unmerged. |
| #251 | A canonical Run that the task queue did not create is executed | Server lifespan still starts `TaskRunner`. Graph recovery with Hive absent is #3381. |
| #3334 | Durable event processing is ticked | Server lifespan starts `start_durable_event_tick`. This row is a positive check, not a gap. |
| #3360 | Duplicated `/v1/v1` routes are gone | `chat_completions` and `models` mount once. Root mounts of other routers remain, without a second `/v1`. |
| #1088 | Evaluator, provider-activation, and model-probe egress is governed | #2928 stays open for the evaluator slice. Probe and discovery use the gateway `/models` seam. |

Other closed titles describe library repairs, CI ratchets, or Hive surfaces. Those need executed closeout evidence later. This pass does not treat a closed title as proof.

## Unassigned gaps from this pass

- Replace or retire the static `GET /v1/models` list. No open issue owns it.
- The rest of I1 through I14 already has an open issue, or a recorded deferral. Those issues stay open until their full contracts and required CI evidence land. External invite durability stays with deferred #2721.

## What this pass does not do

- It does not close #3111, #5, or any child.
- It does not mark an invariant proven.
- It does not replace the closeout run on PostgreSQL.
