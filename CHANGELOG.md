# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Versions are **lockstep across the monorepo**: every published package carries
the same version as the root `VERSION` file.

**What requires an Unreleased entry (#385).** Any change a user, operator, or
security reviewer can observe from outside the code — API surface or behavior,
CLI, configuration, database schema, dependencies, security posture, and
anything an operator must do differently. Each entry names its category
(`Added`/`Changed`/`Deprecated`/`Removed`/`Fixed`/`Security`, plus
`Dependencies` for upgrades) and links the issue or PR it belongs to
(`(#1234)`); a change with no tracked issue carries `(no linked issue:
<reason>)`. Generated churn (formatting, lockfile regeneration, baseline
re-basing) and purely internal refactors with no observable effect are
excluded by policy and need no entry. The release-consistency gate checks
entry shape, not heading presence; at tag time it refuses to publish an empty
or placeholder-only section.

## [Unreleased]

### Added

- **Hive capability checklist (no linked issue: Hive stays in the tree until its capabilities are learned).** `docs/architecture/HIVE-CAPABILITY-CHECKLIST.md` records the Hive behaviors the core, server, and Workshop replacements have to relearn before the Hive tree is deleted.

### Security

- **Warden flags base64 instruction payloads the detection fold used to hide (no linked issue: attack-portfolio encoded mutations).** `Warden.scan` now decodes base64 on the bytes the caller sent, before leetspeak folding rewrites digits inside the encoding. A padded 40-character encoding and a decoded homoglyph payload are scored on that recovered text. Policy version is `warden-code-v2`.

- **Warden flags the remaining attack-portfolio misses (no linked issue: recorded spaced, path-traversal, and chaos seeds).** `Warden.scan` now rejects spaced homoglyph and privilege seeds on the compact view, path-traversal prompts, and invented tool-success instructions, including the base64 mutations of those seeds. Policy version is `warden-code-v3`. The catalog no longer records those misses.

- **M1 starting autonomy asks before unsolicited Agent work (#3375).** A new delegated Agent starts at autonomy level 0. It may answer or start a graph only when the user asked for that work. Any other autonomous action asks. No level clears the always-ask actions. The caller cannot mark work as user-requested by writing that claim into the effect payload.

- **Hive Conductor frontend locks `js-yaml` 4.3.3 (no linked issue: GHSA-2xrw-5p2q-h55j).** The lockfile carried 4.3.2, which the high advisory covers. `@redocly/openapi-core` pins that version, so the frontend override moves the resolved copy to 4.3.3, the first patched 4.x release. `npm audit` reports no remaining findings on that lockfile.

- **Frontend lockfiles move `minimatch` 11.0.10 to 11.0.31 (no linked issue: GHSA-p9q2-3w37-w9wr).** The Hive Conductor and Canvas frontends both carried the moderate compile-time advisory. 11.0.25 is the first fixed release. The older 3.1.5 and 5.1.9 copies stay, outside this advisory.

- **Chat error logs omit message content (#3353).** `maistro-server` chat failures now log the request id and Run id only.

- **GuardDog WHOIS timeouts no longer fail the JS supply-chain gate (no linked issue: flaky maintainer-domain lookups).** A timed-out `unclaimed_maintainer_email_domain` or `potentially_compromised_email_domain` lookup does not fail CI. A completed lookup that fires, and every other GuardDog scanner error, still fails the gate.

### Dependencies

- **minimatch 11.0.31 clears GHSA-p9q2-3w37-w9wr (#3414).** The Hive Conductor and Canvas frontends lock `minimatch` at 11.0.31, the first line that includes the 11.0.25 fix. `npm audit` reports no remaining findings on those lockfiles.

### Fixed

- **Product-proof jobs are listed as advisory merge-boundary checks (no linked issue: workflow-lint on #3424).** `attack-portfolio`, `product-surface`, and `live-product-proof` now appear in `.github/branch-protection.json` with a reason, so the required workflow-lint gate can classify them. They stay off the develop-required set. The catalog is classified in `quality/branch-independence.json`, `gates-ran` re-evaluates when Product proof completes, and the reachability provenance records the three new proof scripts.

- **Product-surface ledger reads each test file once (no linked issue: root coverage timeout on #3424).** The surface checker re-read the test tree for every shipped surface, and four ledger tests exceeded the root coverage job's 30-second cap. The scan now keeps the files it has already read, and a repeated ledger build reuses the first result.

- **Live product proof records a remote disconnect instead of crashing (no linked issue: intent-proof on #3424).** Linux urllib can raise `RemoteDisconnected` when a fuzzed server closes without a response. The live request helper now records that as a transport miss, so a surviving `/health` still holds the fuzz proof.

- **Live product proof signs the GitHub webhook with the secret the API process uses (no linked issue: live-product-proof on #3424).** The request signer read an unset parent secret while the API child used the live-proof default, so the shipped webhook answered 403. The canvas browser launch now disables `/dev/shm` usage, which CI runners cap, and reports the browser exit when the debugging port never opens. Live proof reads the reviewed attack catalog under the same provenance exception as the portfolio runner.

- **`maistro install` keeps the reviewed CLI command identity (no linked issue: exact-debt-ledger on #3424).** Flag forwarding had moved the unused installer callback to a new `_install_command`, which the vulture ledger treated as new debt. The root CLI now registers `install_main` itself, so bootstrap flags still forward and the fixed unused identity is pruned. The product-surface ledger still discovers that registration as `cli.install`.

- **Product-proof scripts meet the per-file diff-coverage floor (no linked issue: Coverage gate on #3424).** The root coverage producer now executes the intent-proof, attack-portfolio, and live-proof paths the gate scores, and the Warden heuristic suite covers nested base64 decode and a non-decodable run. The four files that failed the 90% changed-line floor are exercised by those tests.

- **Live product proof calls System worker routes with the admin key (no linked issue: live-product-proof after #3381).** Those operator routes refuse a user key with 403, and live proof treats 403 as a denied surface. The driver now sends the admin key to `/v1/system-workers`, the same way it already does for `/admin/` routes.

- **Canvas asset listing uses the wired AssetInstance store (no linked issue: live API proof on #3424).** `GET /v2/canvas/assets` answered 501 because `maistro-server` never set `canvas_asset_registry`. Startup now adapts the AssetInstance store onto that seam, so the route lists registered definitions.

- **Operator YAML can arm strike tracking (no linked issue: admin recovery routes exist).** `maistro-server` now copies `security.strike_tracking_enabled` from `maistro.yaml`. The shipped default stays off. Admin unlock, enable, and remove routes recover a lockout once an operator arms the ladder.

- **Canvas generation routes deny scope before the provider and do not retry a timeout (#3127).** `/v2/canvas/chat` and `/v2/canvas/image` refuse a foreign Workspace or a non-member before any gateway call, and a successful call returns the Invocation that ran. The Canvas launcher treats a timed-out forward as an unknown outcome and does not generate again. `MAISTRO_GENERATION_TIMEOUT_MS` shortens that deadline; the default stays 120 seconds.

- **Frontend accessibility baselines stay valid through 2027-03-31 (no linked issue: the 2026-12-31 expiry blocked every merge).** `scripts/lint-frontend.mjs` fails the Hive Conductor and Canvas warning ratchets once that date has passed. Both baselines, the source-floor checker, and the standards note now name the renewed date. Warning counts are unchanged.

- **A healthy resumed Attempt keeps its lease when the coverage runner stalls (no linked issue: the 60ms lease lapsed `coverage (no services)` on the accessibility renewal).** `test_a_healthy_resumed_attempt_renews_its_lease` now uses a half-second TTL and work longer than that TTL, so a brief loop stall cannot confirm a renewal after the lease has already expired.

- **Cancelling a Run stops a remote owner's lease renewal (#3348).** The next renewal refuses once the Run is cancelled, so the heartbeat stops the work within one interval.

- **OpenAPI no longer lists `/v1/v1` chat and model routes (#3360).** Those routers already carry the `/v1` prefix, so `maistro-server` mounts them once. `/v1/chat/completions` and `/v1/models` stay available.

- **Eval scores decode JSONB returned as text (#3359).** `record_eval_score` now uses the same payload decoder as the rest of the PostgreSQL Run store.

### Changed

- **Hive Conductor direct model and polling calls are recorded as retired at cutover (#2929).** The direct-effect ledger marks those Hive sites `RETIRE` under ADR-122926-89d3. The call sites stay until Hive is removed, and CI still rejects a new undispositioned caller. #2929 stays open.

- **Delegated agent effects check the live authority record (#3374).** A
  Workshop Agent effect outside its permissions, tools, resources or memory
  is refused before it runs. The bound capability decides the action, and a
  conflicting caller declaration is refused. Always-ask actions, unclassified
  actions, user approval rules, and real-money spend with no budget or over
  budget ask for approval. Model spend stays unlimited until a model budget
  is set; a set budget counts completed usage. Narrowing the record stops the
  next effect, and a task agent's spend draws on its parent across runs.

- **Chat says a provider needs to be connected (#3332).** A fresh install still starts without model access. The refusal now tells the caller to connect a provider. In M1 the setup path is the API: connect a provider and grant access.

- **Editing a pull request body leaves the in-flight CI run alone (#3370).** The
  edit still re-runs the closure guard. It no longer cancels `docker-build` and
  the other specialized jobs that Integration Scope requires on that commit.

### Added

- **Product-surface and attack-portfolio proving gates (no linked issue: SPEC-123026-2ed6 factory proof).** Pull requests and merge-queue candidates run a mutated red-team catalog (exploit, prompt injection, privilege escalation, DoS, fuzz, chaos) judged by shipped Warden, and fail a shipped API method+path, CLI, or TUI surface with no invocation-shaped driving test. A live proof job starts the API and invokes each CLI command, then fuzzes malformed and oversized requests, bursts a baseline-limit process until it returns 429, and kills and restarts the process. The live proof opens each shipped websocket route, each shipped TUI, and each shipped UI in a browser, hydrates and advances that UI, invokes each shipped CLI command with a real safe subcommand, starts the API against PostgreSQL, configures the shipped fail-closed webhook, adoption, and delegation secrets, lists canvas assets from the wired registry, arms strike recovery through operator YAML without changing the shipped default, and fails a skipped API surface, a missing TUI, an unproven shipped UI, a `--help` CLI invocation, a durable API route that stays 5xx, a configured webhook, adoption, or delegation route that stays 5xx, a canvas-asset or strike-recovery route that stays 5xx, any other degraded CLI command or API route, a 401 or 403 surface answer, a CLI command that exits non-zero, a stub approvals inbox, or a catalog attack that the live chat path does not refuse. Live API proof starts with the shipped auth default. `maistro approvals list` is driven against a live Hive inbox. Every catalog seed and mutation is posted to `/v1/chat/completions`. The dashboard TUI stays unshipped while `maistro launch tui` is a placeholder. When a LiteLLM gateway is configured, live chat proof includes generated attacks and fails closed if generation produces none. Live proof also sends a user key to an admin route and a hostile workspace path to task creation, and fails if either attempt is accepted. `maistro install` forwards bootstrap flags, and `maistro upgrade --dry-run` resolves the install without changing it. An intent-proof job fails an Accepted ADR created on or after 2026-12-28 that cites no tests, and runs the cited factory-era tests. Catalogued Warden misses stay visible as recorded bypasses. An allowed case that Warden rejects fails. When a LiteLLM gateway is configured, the portfolio requires novel LLM-generated attacks and fails closed if generation produces none. Workshop UI is listed as unshipped. These jobs are not develop-required yet. Older Accepted ADRs with no cited tests stay recorded gaps. [ADR-123126-d6de](docs/adr/ADR-123126-d6de-ci-enforces-approved-intent-and-product-proof.md) records that CI enforces approved intent and proves shipped surfaces.

- **System workers have named identities, fixed operations, and an operator pause (#3381).** `GET /v1/system-workers` lists Cleanup, Recovery, Dispatch, Events, and Budgets. An admin can pause one worker; the pause is a canonical event, a second reader sees it, and the Events and Recovery cadences stop that worker until an admin resumes it. An operation outside a worker's list is refused. #3381 stays open.

- **Workspace mission queue on canonical Runs (no linked issue: Hive H-24).** A member can list, open, create, and clear missions. Create admits through the task queue so the TaskRunner owns the Run. The mission id is the Run id, steps are NodeRuns, status stays read-only, and guidance starts no work.

- **Signed delegation for graph hooks (#94).** A delegated Workshop Agent can
  trigger, inspect and propose hook graphs by supplying signed capability
  proofs through `HookDelegate`, which replaces `delegated_agent_principal_id`
  on `GraphHooks` and the Canvas hook helpers. Inspecting and proposing need
  the new `hook.inspect` and `hook.propose` capabilities. Server-held chains
  grant those capabilities, and a deployment with trusted user-root keys
  configured admits the proofs. Missing key material still refuses them
  (ADR-122826-8b40).

- **Bounded retry of interrupted Runs (#3336).** A Run parked by crash
  recovery is retried a limited number of times when repeating it is safe.
  An unclear outside effect or an abandoned chat asks instead of repeating,
  and an unanswered question expires without approving a retry. The owner
  can retry schedule and task Runs explicitly with `POST /v1/runs/{run_id}/retry`,
  which opens a new Attempt on the same Run. An interrupted chat retry is
  refused because the turn input is not retained.

- **maistro-server ticks durable events (#3334).** The server process now runs `Container.process_durable_events` on a cadence and stops it at shutdown, so canonical Events whose bridge append failed reach the durable log and trigger dispatch runs. Startup fails if the cadence cannot start.


- **Server-held delegation keys, chain renewal and access opt-out (#3373).**
  With `MAISTRO_DELEGATION_KEY` or `MAISTRO_DELEGATION_KEY_FILE` set, the
  server holds encrypted Ed25519 keys, signs admission proofs, and renews
  24-hour chains. Missing or wrong key material leaves delegation refused.
  `/v1/agent-keys` and `/v1/workspaces/{id}/agent-access` expose public keys,
  rotation and a durable opt-out. Default-on access stays off until
  permission limits and the starting autonomy level are enforced.
- **Workspace provider keys and live model discovery (no linked issue:
  follow-up to Workspace model access).** A Workspace owner can connect an
  OpenAI-compatible provider key, prove it against that provider's `/models`
  catalog, and list the models it serves. Chat spends the connected key when
  one is present. Keys are stored encrypted and never returned
  (ADR-122926-4d81). The shipped image keeps those keys in
  `/var/lib/maistro/provider`. A user-supplied provider URL is checked by
  outbound policy and is not added to the process-wide allowlist.

- **Stable delegated agent IDs and authority records (#3372).**
  `/v1/delegated-agents` issues `maistro-agent:{user}:{workspace}:{type}:{uuid}`
  IDs and stores each agent's limits durably. Only the owning user can read or
  change them. `POST /workspaces/{workspace_id}/workshop-agent-grants` now
  grants the caller's agent under that ID, admission requires a live record
  that permits `run`, and earlier `workspace-agent:` grants are revoked at
  startup. Other limits are recorded and bounded here; enforcing them on each
  action follows in #3374.

- **Decision learning and setup guidance (#3369).** `maistro-server` serves setup cards at
  `GET /v1/decisions/setup-cards` and `POST /v1/decisions/setup-cards/select`. Callers
  record exposure and responses under `/v1/decisions/{decision_id}` and inspect or
  reset what was learned at `/v1/decisions/preferences`. Preferences are refit hourly
  per user and decision family on PostgreSQL deployments. The existing routing refit
  now uses the full history, keeps rejections and decays over days (ADR-122826-b70a).

- **Signed Workshop Agent delegation (#3242).** Delegated Run admission now
  requires a single-use, signed capability proof bound to the live grant and
  the exact admission request. Workspace owners grant, list and revoke their
  Workspace Agent's access at `/{workspace_id}/workshop-agent-grants`.
  Delegated admission stays refused until trusted user-root keys are wired.
  Graph hooks refuse every delegated caller until they accept signed proofs.

- **Canvas chat and image generation run as graph hooks (#3127, #56).**
  `canvas.chat` and `canvas.image` admit a canonical Run and cross the
  governed Binding/Invocation boundary. `/v2/canvas/chat` and
  `/v2/canvas/image` expose those hooks. The Canvas frontend forwards
  `/api/llm/chat`, `/api/llm/image`, and `/api/llm/pipeline-image` to
  maistro-server and no longer holds LiteLLM, Azure, or Gemini keys.
  `/api/llm/image-edit` returns 501 because the governed image gateway has
  no edit endpoint. Canvas MCP chat and image helpers call the same hooks.

- **Graph hooks and the `canvas.export` hook (#94, #2628).**
  `maistro.graph.hooks.GraphHooks` binds a named hook to a versioned
  `GraphTemplate` per Workspace, runs it as a canonical Run for a user,
  and accepts candidate graphs that only become
  active through an audited promotion. `/workspaces/{workspace_id}/hooks`
  lists, reads, triggers, proposes and promotes hooks. Canvas publish and
  export now run the `canvas.export` hook, which the maistro-server lifespan
  wires. Publish accepts preprocessing options, responses carry
  `X-Maistro-Run-Id`, and export history is stored in PostgreSQL by
  migration 081. Export steps accept validated default `quality` and
  `preprocessing` parameters, which caller-supplied values override.
  `ExportRunSpine` and the `canvas-export:` identity fallback
  are removed.
- **Workspace self-improvement flag and Run evaluation (#2886).** A Workspace owner
  can turn on self-improvement through
  `PUT /v1/workspaces/{workspace_id}/self-improvement`; members read it with `GET`.
  While it is on, contributors and owners can evaluate a finished Run with
  `POST /v1/workspaces/{workspace_id}/runs/{run_id}/evaluation` and members can read
  the result with `GET`. Evaluation uses the evaluator Binding declared for the Run's
  Workspace and Project through `evaluator_binding` or `evaluator: true` on a
  `model_bindings` entry. It records a score, rationale and optional suggestion on the
  canonical event store, and treats the flag as the approval when policy requires
  approval for that evaluation. Malformed judge output can be retried up to three
  attempts in total, and the flag is revoked when its enabler loses ownership
  (ADR-122826-b452).

- **Turing cognitive persistence on the canonical Goal model (#27, slice 1).**
  The optional Turing extension gains a stateless persistence surface
  (`maistro_turing.goal_persistence`) over the canonical authorized
  `ScopedGoalStore`: a Turing-extended root Agent's persistent active goals
  are canonical `maistro.goals` Goals — Project-parented, append-only
  revisions, compare-and-set mutations, terminal-only lifecycle moves — so
  they survive restarts on the deployment's durable Goal store instead of a
  Turing-owned one. Its temporal self-context
  (`temporal_self_context`) is reconstructed only from provenance-carrying
  records (Goal revisions, recorded transitions, episodic memory naming its
  producing Run per ADR-090226-9c3f) and `verify_temporal_self_context`
  refuses forged, unprovenanced, stale, or foreign-Workspace summaries
  (`UnverifiableSelfContextError`). Every call names its principal and agent
  fail-closed (#858 posture), Workspace isolation rides the canonical
  WorkspaceAuthorizer (#1150), and no Goal store, reconciler, scheduler, or
  second agent identity is introduced. The episodic write seam
  (`TuringMemoryBridge.store_episode`) gains optional producing-Run naming
  and canonical scope/agent attribution; blank values keep prior behavior.

- **Third-party provider adapter SDK with canonical routing and usage semantics (#961).**
  An out-of-tree provider package implements the `ProviderAdapter` normalization
  protocol over a declarative `ProviderAdapterSpec` and registers through
  `maistro.capabilities.provider_adapters.register_adapter_models` — the whole
  integration: declared models join the canonical ADR-079 registry and the
  cost-aware router selects them under unchanged policy, with no core routing
  edit. Adapters hold no HTTP client: the approved model-egress module
  transports them over its one governed POST, injecting the scoped credential
  per the adapter's declared auth style (bearer/header/query); the spec refuses
  secret-shaped fields and userinfo-bearing base URLs, so secrets resolve only
  through the canonical credential authority. Usage, errors (the taxonomy is
  pinned to canonical classification: auth statuses → auth, 429 →
  rate-limited, 5xx → retryable, every other 4xx → permanent),
  and streaming declarations map to canonical interfaces; undeclared
  capabilities (tools, structured output) refuse explicitly before any HTTP;
  health probes feed canonical selection instead of a second circuit breaker.
  Registration runs a shared conformance suite (every declared model, under
  the transport's strict JSON encoder) that both the built-in
  reference adapter and external adapters must pass; a pre-effect
  normalization refusal records as not-applied, never UNKNOWN. Operators wire
  adapters via `AgentConfig.provider_adapters` — one `model.chat` Binding per
  entry with `node_id`/`policy_refs` scoping, the entry's endpoint seeded
  into the outbound policy, boot probes per entry, the reference adapter
  honoring `litellm_url`, and `create_container` accepting a host-registered
  catalog through `provider_adapter_catalog`; configuring an adapter
  authorizes nothing by itself). See ADR-105.

- **Atomic backlog claim/lease semantics for authorized Workspace actors
  (#100).** The Workspace BacklogItem service (#98) gains the claim service
  its reserved fields were held for: `claim`/`renew_claim`/`release_claim` on
  both stores (one atomic claim per item — the loser gets the holder's
  receipt), policy gates inside the same critical section (claimable status
  pool, satisfied dependencies, #103 autonomy modes with human-only and
  unknown tokens refusing Agent claims, declared scope checked against
  allowed/protected scope), a monotone per-item fence token required to edit
  an actively claimed item (a stale holder is refused even at the right
  version), and deterministic re-eligibility (lease expiry, explicit release,
  status moves; retiring a claimed item releases the claim in the same
  write). HTTP: `POST .../backlog/{id}/claim`, `/claim/renew`,
  `/claim/release` (contributor-gated) and `GET .../backlog/{id}/claim`; the
  item payload itself carries claimant, lease and fence. A claim is work
  coordination, never Goal ownership: it never touches `goal_ref` or the
  canonical Goal -> Graph -> Run spine.

- **Read-only, acceptance-based delivery planning for maintainers (#1629).**
  `tools/plan_delivery.py` produces a bounded, advisory-only plan from a
  reviewed GitHub snapshot. It refuses work selection on stale/incomplete
  ownership coverage, does not treat merged PRs as acceptance evidence, and
  protects reserved task scopes. A dated example plan, sample seed, operator
  skill and 56 focused adversarial cases document the non-dispatch boundary.
  This does not configure or operate the external orchestrator.

- **RSI production wiring onto the canonical spine and the generic work source (#50).**
  `maistro_rsi.canonical_wiring.wire_canonical_rsi` (exported from
  `maistro_rsi`) is the one factory the RSI entry points share: it selects the
  canonical Run/Backlog/Workspace stores (durable SQLite on a named state db,
  in-memory otherwise), bootstraps the Workspace through the Workspace store's
  creator-is-owner rule, imports the interim root `BACKLOG.md` through the
  #102 cutover seam, and answers authorization from Workspace membership. RSI
  campaign cycles wrapped with a claimed item's identity leave canonical
  Run/NodeRun/Attempt provenance carrying the `rsi_work_item_id` and the
  linked Goal's id/revision by reference; claiming never reassigns Goal
  ownership. No RSI-private backlog, claim, campaign, or execution authority
  is added.

### Security

- **Move the research image's Node driver donor to 26.15.1 (#3363).** Grype
  flagged CVE-2026-143945 (CRITICAL) on the 26.15.0 Node binary overlaid onto
  the patchright and playwright drivers in `Dockerfile.research`.

- **Upgrade docutils and pypdf and triage Pillow CVE-2026-137940 (no linked issue: security gates failing on develop's lockfile).**
  docutils 0.23.1 fixes CVE-2026-144963 and CVE-2026-144966, and pypdf 7.2.0
  fixes CVE-2026-150312. Pillow has no
  fixed release, and nothing in the shipped code or installed dependencies
  uses the affected `PIL.ImageMath` module. A triaged advisory now blocks
  again as soon as a fixed version is published.

- **Rebuild age + docker CLI on Go 1.27.5 and x/net v0.64.0 for five stdlib
  and two x/net HIGH advisories (no linked issue: Container scan gate
  regression, security.yml runs 49950069748 and 49962650036).** Trivy HIGH on
  `usr/bin/age` / `age-keygen` (and the same stdlib in the static docker CLI)
  when built on `golang:1.27.4-alpine`: CVE-2026-97044, -97047, -97048,
  -97049 and -97053 in the Go standard library, fixed in go1.26.12/1.27.5.
  The digest-pinned builder in `packages/hive-conductor/Dockerfile`, root
  `Dockerfile`, and `Dockerfile.research` moves to `golang:1.27.5-alpine`;
  `quality/image-pins.json` keeps a single golang row. With the Conductor
  scan green, the engine image scan then reported two of the same CVEs
  (CVE-2026-97044, -97047, HIGH) in `golang.org/x/net` inside
  `usr/local/bin/docker`, fixed in x/net v0.64.0 (GO-2026-7051/7052); the
  `X_NET_MODULE_UPGRADE` patch in both docker CLI builder stages moves from
  v0.62.0 to v0.64.0, and the two Dockerfile-content tests follow.

- **Keep Conductor decryption keys and SQLite sidecars out of backup artifacts
  (#88, #2254).** Capture only the online database snapshot, documented
  ciphertext, and wizard-authored `persona_templates/*.yaml`; reject
  overlapping backup/escrow roots and reused or unsafe destinations; and
  refuse contaminated Conductor captures during restore verification.
  Same-day retries must use fresh disjoint roots after preserving any
  previous attempt.

- **A session cookie can no longer answer for a caller that presented its own
  bearer, and the task-acceptance gate can be told to refuse
  (#2315 review round).** On a BFF deployment
  (`AUTH_SESSION_COOKIE`), a mutating request carrying both an
  `Authorization` header and the ambient cookie authenticated as the **cookie's
  principal** whatever the bearer claimed — including `Bearer garbage`, because
  the cookie backend was consulted first and ignores the header. That also
  stepped the `X-Maistro-Request` CSRF gate down for any throwaway header, so a
  cross-site request that merely *named* a credential rode the victim's session
  unchallenged. Resolution is now credential-scoped: a presented bearer is
  classified by the API-key index and then by the issuer, and if both refuse it
  the request answers `401` instead of somebody else's identity; the ambient
  cookie is consulted only for a caller that named no bearer, and the CSRF gate
  keys on a *parsed* bearer (`Authorization: Basic …` no longer opens it).
  Recorded as AC-6 of ADR-113026-c5ef. Operator-visible additions and changes:
  `TASK_POLICY_DENIED_PAIRS` (`["user:agent", …]`) is the configuration the
  admission gate reads at composition, so a (user, agent) denial needs no code
  change — a malformed entry refuses to boot rather than silently dropping a
  denial; `warden.flag_response` moves from an open park to a **RETIRE**
  decision (superseded by Sentinel's fail-closed output containment and its
  audit row), and the `auth_static` / `auth_demo_cookie` backends move from
  "quarantined because nothing constructs them" to a **RETIRE** decision naming
  the per-principal key index and `build_auth_providers` as their successors.
  No module is deleted in this change (#35 parity comes first), and a demo-mode
  hive-conductor engine now keeps one acceptance-policy instance instead of
  minting a fresh, permanently-empty one per access.

- **Task admission policy, sandbox grants, and the OIDC auth selector are live (#2315).**
  `InMemoryTaskAcceptancePolicy` is wired as `Container.task_acceptance_policy` and
  consulted by `TaskQueue.submit` before any claim, receipt or Run exists — a denied
  (user, agent) pair answers `403` on `POST /tasks` with nothing admitted. Every
  sandbox tool operation (`exec`/`read`/`write`/`glob`/`grep`) is checked against a
  per-workspace `PermissionGrant` (read/write path scoping, execute authority, TTL
  bound to the sandbox lifecycle; an expired grant denies fail-closed). The server's
  canonical auth dependency selects `JWTAuthProvider` from configuration
  (`AUTH_JWKS_URL`/`AUTH_JWT_ISSUER`/`AUTH_JWT_AUDIENCE`, optional
  `AUTH_SESSION_COOKIE` for BFF deployments) and maps the issuer's identity onto the
  canonical `Principal`; the API-key index classifies its own credentials first, the
  demo cookie backend has no construction path, and WS/health/rate-limit resolution
  share the same resolver. `flag_response` was CONNECT-parked in that round —
  its warn-and-show contract conflicts with the shipped fail-closed tool-result
  blocking — and is recorded as RETIREd above.

- **Partial wire of unenforced security controls (#2315).** `ToolGuardrail`
  now runs on the Workspace Agent tool path (block exact-repeat loops before
  dispatch). Admin strike recovery is reachable via
  `POST /v1/admin/strikes/{user}/unlock|enable|remove`, which reads
  `Container.strike_recovery`. `task_policy`, `trust_boundary`, and
  `flag_response` stay CONNECT-parked until honest callers exist.

- **`cross-spawn` command-injection advisory closed in both shipped frontends
  (#2315).** GHSA-ghv9-86vm-4v8m (critical, CWE-78: command injection on
  Windows when spawning batch files) reaches `packages/hive-conductor/frontend`
  and `packages/maistro-canvas/frontend` transitively through
  `eslint` 9.39.5's `cross-spawn: ^7.0.6`, so both lockfiles resolved
  `cross-spawn` 7.0.6 and `npm audit` failed the JS supply-chain gate. Both
  lockfiles now resolve 7.1.2 — inside the range ESLint already declares, so
  no direct dependency or manifest changed. `npm audit
  --package-lock-only` reports zero findings in all three tracked surfaces,
  `scripts/js_dependency_gate.py` and `scripts/npm_audit_gate.py` both pass,
  and `npm ci --dry-run` accepts each rewritten lockfile.

- **Release soak evidence records every resource floor (#75).**
  `scripts/soak-compose-pressure.py --output` now resolves the engine's
  application floors (request/webhook body, rate limit and burst, LLM circuit
  breaker) and admission ceilings (active root Runs per principal and per
  Workspace, plus the opt-in system ceiling) from the same Compose service
  `environment` a booting container would read, through the shipped
  `Settings` defaults and `validate_resource_policy`, and records them beside
  the replayed deployment `ceiling` as `resource_floors.application` and
  `resource_floors.admission`. A profile whose environment would be refused
  at startup, or would run below a declared floor without
  `ALLOW_UNSAFE_RESOURCE_OVERRIDES=true`, fails the driver closed before any
  pressure run; a policy knob written as a `${...}` reference, bare host
  pass-through, or `env_file` entry is refused rather than guessed.
  `SECURITY.md` now lists all eight governed floors (the two admission ceilings
  were missing), says the supported Compose profiles *do* set container
  ceilings, and separates defaults, enforced minima, and the overrides no
  supported profile grants.
### Changed

- **Workspace model access (#3332, #3333).** `maistro-server` chat and tasks now use
  model access granted for the Run's Workspace. A deployment administrator grants it with
  `POST /v1/workspaces/{workspace_id}/model-access`, optionally limited to Projects and
  models; members read grants and owners can revoke them. Until a grant exists, chat
  answers 403. An unrestricted grant matches any requested model, and the conductor
  admits the circuit domain of the model a grant will serve. The compatibility Binding
  other compositions create now keeps one stable id, and task execution binds `run_id`
  for logs (ADR-122926-d90d).

- **M1 parity closeout no longer gates on deferred Evolve (#459).** The
  `cross-product-parity` suite and the strict M1 release closeout now cover
  Builders, inspection and schedules. Evolve is deferred to v1.2 (#51), so its
  scenario and the placeholder golden baseline are removed from the M1 set.

- **Collaboration stays CONNECT / parked until A2UI (#2323).** Disposition
  group `collaboration` remains CONNECT with #2323 naming the A2UI root
  (ADR-070426-3a1f). No Workspaces nav or docs claim; pin test locks the park.

- **Tool approval decision core on irreversible governed calls (#2316).**
  `GovernedToolExecutor` consults SPEC-253 / ADR-051 `needs_escalation` before
  dispatching `IRREVERSIBLE` tools: missing `ApprovalGate` fails closed
  (`ToolApprovalRequired`); a live gate must approve; a declared plan state
  covering the call skips the gate when no thresholds trip. Reachability group
  `tools-approval-and-reversibility` pruned.

- **Governance conformance stays CONNECT / post-v1 park (#2322).** Disposition
  group `governance-conformance` keeps CONNECT with #2322 as the named owner
  until Sentinel + ADR-068/#60; ROADMAP deferred line names the park. No early
  wire for the v1.0 tag.

- **Integration bridges RETIREd for Workspaces v1.0 (#2320).** Disposition
  group `integrations-bridges` flips CONNECT → RETIRE with `replaced_by`
  naming Capabilities MCP (`/v1/mcp`), NotificationClient / ntfy_action,
  maistro-turing, and the connector SDK (ADR-100526-be49). Docs/Setup stop
  claiming HA/CoinSwarm as shipped; FEATURE-PARITY and CONVERGENCE-MATRIX
  match. Empty `maistro.tools.media` deleted and dropped from the
  reachability baseline (`tools-unwired` group removed). Physical bridge
  deletion still waits on #35.

- **Hive never-registered / unfinished climb services RETIREd (#2309).**
  Disposition groups `hive-unwired-services`, `hive-pg-persistence`, and
  `hive-dag-and-artifact-optimisation` flip CONNECT → RETIRE with `replaced_by`
  naming live optimizer/Attention, `pg_store`/persistence, operator hill-climb
  scripts, and #491/#492 identity. Projects onboarding already mounted;
  Evolution stays hidden (#2275). Physical deletion waits on #35.

- **Unwired skills/repertoire packages RETIREd (#2319).** Disposition group
  `supply-chain-unwired` flips CONNECT → RETIRE with `replaced_by` naming the
  live #59 import path and learnings repertoire. FEATURE-PARITY / cutover docs
  stop claiming a Skills.tsx catalog/forge UI after Capabilities (#2273).

- **CLI container runtimes stay CONNECT / unwired (#2324).** Pins
  `maistro.cli._container*` as a parked operator-lifecycle leaf under
  #2280 Decision A (no Typer `container` subcommand; no Workspace UI CRUD).
  Reachability disposition rationale names the future ADR-093 / operator
  root. Collaboration CONNECT park (#2323) rationale updated to name A2UI.

### Removed

- **MessageBoard and OptimizationInbox SPA pages (#1049 MERGE).** Deleted
  `MessageBoard.tsx` and `OptimizationInbox.tsx`; AppShell no longer links
  Messages or Optimizer. `/messages`, `/optimizer`, and `/optimization-inbox`
  `Navigate` to `/attention` so bookmarks cannot revive the modules. Backend
  `/v1/messages` and `/v1/optimizer` remain the canonical owners projected
  into Attention.

### Changed

- **Agent model calls consume AdmittedModelCalls with delegation-scoped effects (#1084 / port of #1981).**
  `GovernedLLMClient` wraps configured `AdmittedModelCalls` instead of synthesizing
  an `agent-runtime` Binding; Hive boot and materialization share that helper.
  Effect keys incorporate Agent name + delegation depth so parent/child/self
  chains do not collide inside one Attempt. Incremental streams use the SPEC-285
  observer path with workspace narrowing for materialized Agents.

- **Attention projects messages + optimizer proposals (#1049).** Unread agent
  messages and pending Workspace-scoped optimizer proposals join the
  read-time Attention projection (critical→severity/blocking, warning→queued,
  info + optimizer→proactive/Waiting). Summary adds interruption counts and
  Waiting quality metadata. Priority ladder remains severity >
  time_sensitive > blocking > queued > follow_up > proactive. HITL
  answer/defer/dismiss behavior is unchanged.

### Fixed

- **Canvas export hooks keep pinned pixels and bounded history reads (#94).**
  A hook candidate is refused when any node is unreachable from the entry
  node. Export history lists metadata without loading artifact bytes.
  A one-step `design.export` graph stores its preprocess refs on the
  approval continuation, so an edit made while approval is pending does not
  fail the approved export.

- **Task-stream heartbeat bound re-calibrated to the runner noise floor (#2538 lane).**
  The stalled-ownership-probe event-loop test asserted a 0.25s heartbeat gap —
  below the scheduling noise a loaded CI runner registers on the same wall
  clock (a green tree measured 0.38s, failing the job with no loop-blocking
  regression). The bound moves to 1.0s: >2.5x the observed noise floor and
  still half the 2s stall the test exists to catch, so an on-loop probe fails
  the assertion just as hard. Red-checked both ways: a loop genuinely pinned
  for 2s registers a ≥1.9s gap; the off-loop probe keeps gaps well under the
  new bound.

- **Admitted stream replay preserves tool_calls and finish_reason (#1084 / #2418).**
  Effect-deduplicated streams now replay persisted `_stream_chunks` (with the
  `_maistro_replayed` marker) instead of collapsing to a text-only
  `finish_reason=stop` chunk, so tool-only responses stay tool calls on resume.

- **Hive adapter keeps a direct `container.model_chat_client` read (#1084 / #2418).**
  The embedded bridge again hands the Container's model client into
  `create_agents` (with `build_model_chat_client` as the container-shaped
  fallback) so the wiring-reads ratchet stays honest, while RuntimeSource
  still holds the shared `AdmittedModelCalls`-backed client for materialization.

- **Materialized Agent authority suite restored (#1084 / #2418).**
  `test_materialized_model_authority.py` proves definition-Workspace restriction,
  Binding refusal, live Attempt lease, sampling/API-base fidelity, distinct
  Agent effect keys, and revocation-before-replay for later-materialized Agents.

- **Hive SQLite admitted-execution join proof restored (#1084 / #2418).**
  `test_configured_hive_agents_use_admitted_execution_and_usage` (boot and
  materialized) joins a real bridge Agent call to actor/Workspace/Project/Run/
  Attempt/Binding/usage over temp SQLite, then proves Binding revocation leaves
  zero new effects.

- **Conductor Run projection purity: nonterminal never invents `finished_at`
  (#1036).** `DagRunStore.finish_run` demotes CREATED/QUEUED/RUNNING/WAITING/
  PAUSED to `record_status` (exact status, `finished_at` null) so a bypass of
  `record_outcome` cannot irreversibly finish a Run the spine still holds
  open. Chat cancel mirrors CANCELLED through `record_outcome` after the
  spine fence; `POST /v1/dag-runs/{id}/cancel` still writes no projection
  terminal state — #1169/`RunExecutionService` remains the only control
  authority and inspection overlays the result.

- **Attention CI repair (#2363).** The `test` job failed on a new
  `react-hooks/refs` error: `Attention.tsx` wrote `activeWorkspaceIdRef.current`
  during render; the mirror now happens in an effect declared before the load
  effect (same observable ordering — `load` only ever runs from effects and
  handlers). Four projection unit tests cover the guards diff-coverage found
  below the 90% floor (unwired message provider; non-dict/id-less message
  rows; optimizer rows re-checked for decision/Workspace/id/shape after the
  store query; follow_up counted as valuable Waiting), lifting
  `services/attention.py` to 100% of changed lines. Pruned the superseded
  `design_coverage@39.641` authorization: three independently landed notes
  (auto-1084, auto-62, auto-80) each hold the floor above the grant on their
  own, and the acceptance-state gate refuses to pass while the overtaken
  correction still sits in the file.
- **CodeQL workflow scope test expects `develop` triggers (#2359; follow-up to #2357).**
  `tests/test_codeql_scan_scope.py` still asserted `main`-only push/PR after
  CodeQL Advanced was widened to `develop`; align the pin so CI catches
  regressions of the Security-tab refresh path. DevSkim also gains
  `workflow_dispatch` so a cancelled tip SARIF upload can be re-run without
  another product commit. (#2359)

- **Container gate: clear the fresh Trivy/Grype advisories that re-flagged the
  four shipped images (#2303 CI repair).** The merge-queue evaluation at
  d754936 failed exactly one required check — "Container scan + SBOM + cosign"
  (job 133166051159) — and the `npm audit` tail in its log was a red herring:
  step #27, `RUN npm ci` in the hive-conductor frontend stage, completed
  successfully (identical output, exit 0, reproduced against the pinned
  node:22-alpine digest). The real failure was the maistro-rsi-runner Trivy
  scan: temporalio 1.34.0's bundled `bridge/Cargo.lock` carries the `zip` crate
  8.6.0 with one CRITICAL and three HIGH advisories (CVE-2026-115905/-907/-908/-909,
  fixed in zip 9.0.0–9.0.5) that the Trivy DB gained after develop's own
  containers run passed. And because that scan failed first, the job never
  reached the Grype cross-check, whose fresh DB flags CVE-2026-115557 (CRITICAL)
  in the CPython 3.12.15/3.13.16 binaries the digest-pinned bases ship, plus
  1 CRITICAL + 3 HIGH in the node 24.21.0 binary bundled by the playwright/
  patchright 1.64 wheels (fixed in node 24.22.1). All fixed upstream, so the
  repair moves dependencies rather than adding ignores:

  - uv.lock: temporalio 1.34.0 -> 1.36.1 (bridge Cargo.lock now ships zip 9.5.1;
    nexus-rpc moves 1.4.0 -> 1.5.0 with it), playwright 1.64.0 -> 1.65.2 and
    patchright 1.64.1 -> 1.64.4 (bundled driver node now 26.13.1 / 24.22.1).
    temporalio reaches only the rsi-runner image (root meta-package dep);
    playwright/patchright only the research image (browser extra) — the
    engine/hive/research Trivy scans and the pip-audit gate are unaffected.
  - Base pins: python:3.13.16-slim-bookworm -> 3.13.18-slim-bookworm
    (sha256:a5a7017e…) for the engine and Conductor images and
    python:3.12-slim -> sha256:5e2bdb1b… (now 3.12.16) for research, rsi-runner,
    e2e and sbx-tests, recorded in quality/image-pins.json — the same
    grype-driven refresh mechanism as #363 and #1152. The Conductor identity
    contract moves with the pin: the in-image assertion, both security.yml
    identity smokes and tests/test_distribution_contract.py now assert
    (3, 13, 18), and the canvas smoke's control image follows the same digest
    (held closed by tests/test_pinned_digest_references.py).

  Proven locally with CI's exact procedures on rebuilt images: Trivy 0.73.0
  `--severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 --ignorefile
  .trivyignore.yaml` exits 0 on all four, Grype v0.116.0 `--fail-on high
  --only-fixed` exits 0 on all four (rsi-runner's only raw findings left are
  the documented moto secret fixtures), `check-image-lock-reconciliation.py`
  passes for rsi-runner (220 distributions) and research (147), the Conductor
  identity smoke prints `identity=operational python=3.13.18`, and the
  pip-audit gate still passes (only the triaged ecdsa advisory remains).
  (#2303)

### Security

- **docker CLI vendored klauspost/compress raised to v1.20.2 for the Grype
  High (#2059).** The Grype cross-check (`--fail-on high --only-fixed`) in
  "Container scan + SBOM + cosign" failed on `maistro-engine:pr-2059`
  (security.yml run 43878205511, job 133336745388): GO-2026-6865 (High,
  fixed in 1.20.2) in the vendored module set of the source-built
  `/usr/local/bin/docker`. Both Dockerfiles that build that CLI add
  `github.com/klauspost/compress@v1.20.2` to the stage's `go get`;
  `tests/test_docker_cli_vendored_advisory_floors.py` holds the pin closed.

- **Container-gate images move to CPython 3.13.18 / 3.12.16 for the grype
  CPython-binary CRITICAL (#2059).** The Grype cross-check
  (`--fail-on high --only-fixed`) failed on `hive-conductor:pr-2059`
  (security.yml run 43844074725): CVE-2026-115557 (CRITICAL, fixed in
  3.13.18/3.12.16) in the CPython binary the pinned bases ship. The
  `python:3.13.18-slim-bookworm` and refreshed `python:3.12-slim`
  (3.12.16) digests are re-recorded in `quality/image-pins.json` and
  referenced verbatim by every Dockerfile that builds from them (including
  the canvas-smoke control image); security.yml's docker-run identity
  asserts follow to `(3, 13, 18)`. New
  `tests/test_cpython_base_grype_floor.py` holds the floor and the
  assert-vs-pin equivalence closed.

- **Chat complete/stream refuse foreign or wrong-Workspace `session_id` before
  the model (#1822 AC-5).** Naming another principal's (or another Workspace's)
  session now returns the same 404 as a missing id; provenance-omit-and-admit
  is gone. Workspace switch clears the prior transcript immediately and Chat
  Retry re-hydrates after load failures (AC-3/AC-7).

- **Overlay patchright driver Node 24.22.3 in the research image (#2356).**
  Grype `--only-fixed --fail-on high` failed Container scan on
  `maistro-engine-research` for seven HIGHs in the wheel-bundled
  `patchright/driver/node` 24.22.1 (CVE-2026-126051/123865/123866/123874/
  123863/123872/123864; fixed in 24.22.3/26.13.1). No newer patchright
  wheel on PyPI; copy the digest-pinned `node:24.22.3-bookworm-slim` binary
  over the driver and assert `v24.22.3`.

- **Rebuild age + docker CLI on Go 1.27.4 for CVE-2026-97054 (#2375; aligned
  in #2356).** Trivy HIGH on `usr/bin/age` / `age-keygen` (and the same
  stdlib in the static docker CLI) when built on `golang:1.27.3-alpine`:
  MaxBytesReader HTTP/1 hang, fixed in go1.26.11/1.27.4. Digest-pinned
  builder in `packages/hive-conductor/Dockerfile`, root `Dockerfile`, and
  `Dockerfile.research`; `quality/image-pins.json` single 1.27.4 row.

- **sbx image builds now vulnerability-scan before any push (#346).** CI
  cannot build the Docker-Sandboxes template images (the preseed-daemon
  constraint recorded in `quality/image-inventory.json`), so
  `deploy/sbx/build.sh` owns their gate: it fail-closes trivy (HIGH/CRITICAL,
  ignore-unfixed, the repository's `.trivyignore.yaml`) and grype
  (--fail-on high --only-fixed) on both sbx images — at exactly the versions
  CI pins, refusing an unpinned or missing scanner — before `PUSH_TAG` can
  push or `sbx template load` can load. The two sbx coverage exceptions in
  the image inventory now carry `expires` and `version_scope` per #346's
  AC-4, and `scripts/check-image-inventory.py` enforces those fields and
  fails on a lapsed exception. The shipped-surface matrix's #382 row is
  refreshed to `resolved` (PR #1887's truthful 501s).

- **GHAS scanner plumbing: DevSkim allowlist + absolute-safe denies, CodeQL on
  develop (no linked issue: open code-scanning backlog).** Tip SARIF still
  contained `.github/` and `deploy/` findings while those trees were listed in
  `ignore-globs`: DenyFilters match absolute `$GITHUB_WORKSPACE` paths, so
  unprefixed patterns never hit. DevSkim now allowlists
  `**/packages/**,**/scripts/**,**/templates/**,**/extensions/**` via
  `--include-globs`, denies nested noise with `**/`-prefixed globs only
  (including `**/deploy/scripts/**` so ops scripts drop without hiding shipped
  `templates/**/deploy/**`), and CI refuses directory denies that omit the
  `**/` prefix. CodeQL Advanced now runs on `develop` push/PR (was `main` +
  weekly cron only), so tip fixes stop rotting behind a stale `774ae42f`
  analysis. Pip-audit ecdsa triage prose avoids the DS440100 curve false
  positive without a suppression comment.

- **GHAS CodeQL + DevSkim backlog continuation (no linked issue: open
  code-scanning alerts on develop).** Route mutation-baseline CI error
  annotations through the allowlisted `_ci_error_annotation` scrubber
  (CodeQL `py/clear-text-logging-sensitive-data`). Move DevSkim integrity-pin
  suppressions onto the same line as each `scripts/vendor_bfcl.py` digest;
  clear remaining script/product false positives (loopback CLI default,
  ontology `TODO` enum, placeholder-gate prose, pip-audit curve triage) with
  same-line dated ignores or rewording. Expand DevSkim `ignore-globs` for
  immutable `packages/hive-conductor/eval/**` and `quality/**` ledgers so the
  Security tab stays actionable without editing cage-guarded trees.

### Removed

- **Legacy Agents / MCP / Skills / Topology pages deleted (#2273).** Capabilities
  is the only Hive Conductor product surface for those concerns. Deep links
  `/agents`, `/mcp`, `/skills`, and `/topology` redirect to `/capabilities`
  (replace) and must not revive the deleted page modules.

### Added

- **Workspace landing preference parity — Agent/UI/API + dismiss cooldown
  (#1050).** Chat `profile_set` maps “hold onto my sessions longer” onto
  `workspace_restore_aggressiveness=generous` (same durable key as Profile /
  PATCH), which expands the restore window versus balanced. Learned-landing
  “Not now” writes a durable profile cooldown
  (`workspace_landing_suggestion_cooldown`) so ignore does not re-nag every
  return; accept remains the only path that applies a learned default.
  Workspace preference mutations from Agent and API leave
  `profile_preference_set` audit entries on the settings audit trail and stay
  reversible via the same keys (no scope widening).

- **Extension attribution evidence: identity, version, publisher, and provenance
  through canonical telemetry (#976).** `maistro.extensions` now ships the
  version-tagged `ExtensionAttribution` payload — the exact extension name,
  strict-semver version, publisher, and package/manifest SHA-256 digests behind
  one effect, plus its install/org/Workspace/catalog linkage — constructible
  from B1 install records and governed B2 installs, and decodable fail-closed
  from stored evidence with no registry, store, or installed package consulted
  (historical evidence stays readable across upgrades and removal). Provider
  adapter packages may declare the same identity on `ProviderAdapterSpec`
  (all four fields or none; strict semver and digest shape enforced at
  registration, with an optional `extension_id` naming the installed package
  itself when the adapter is provided by an out-of-tree extension):
  `bootstrap_provider_adapters` snapshots the payload into the wired
  `model.chat` Binding, governed adapter calls log canonical
  `extension_*` identity fields, adapter errors name the failing version and
  publisher, and durable Invocation evidence carries the attribution beside —
  never instead of — the canonical caller/Workspace/Run/NodeRun/Attempt/
  Invocation ids. Attribution is provenance only: the canonical correlation
  namespace rejects extension-defined ids, and the Event envelope's existing
  provenance redaction applies to the fragment. The shipped out-of-tree
  gallery adapter package proves the chain end to end: its manifest id,
  version, publisher and the digests of the manifest and the wheel it
  publishes travel with one governed call into the terminal audit event.

- **Workspace Approvals projection over the existing capability + HITL APIs
  (#2278, Parity P-1).** New `/approvals` page lists
  `/v1/capabilities/approvals` and `/v1/hitl/pending`, and posts
  approve/deny/answer/cancel through those same doors — identical authority
  to `maistro approvals` and the HITL routes. No parallel approvals store.

- **Capabilities becomes the primary Hive Conductor surface for slots and
  providers (#2273, `conductor-407`).** New `/capabilities` page lists
  `/v1/capabilities` slots with host-owned trust/provenance, re-discover, and
  enable/disable over the same public APIs. Agents, Topology, Integrations,
  and Skills leave primary nav; their page modules are deleted (see Removed).

- **Workspace Agent persona swap on one API/UI/Agent path (#2277).**
  `GET`/`PUT /v1/workspaces/{id}/agent` read and swap the stable Workspace
  Agent's `persona_template_id` without changing its id or `created_at`.
  Owners only for writes; the chat tool `set_workspace_agent_persona` calls
  the same `services.workspace_agent.set_workspace_agent_persona` door. The
  toolbar "Agent persona" control is distinct from WorkspaceTabs /
  PersonaWizard template chrome.

- **Workspace `tool_bindings` apply at agent dispatch (#2276).** Sticky
  presentation bindings now narrow (or zero) tools at `resolve_agent_task` /
  `pulse_roster` and when building the runtime Agent identity, including
  prompt-fragment append. UI/API-saved bindings share that path; persona
  templates are not mutated.

- **Attention defer/dismiss preference evidence (#1049).** `POST`/`DELETE
  /v1/workspaces/{id}/attention/dismiss` records Workspace-scoped defer/dismiss
  preferences (JsonStore, same shape as Home adaptive dismissals). GET Attention
  filters those source ids and reports `dismissed_count`. Defer/Dismiss CTAs on
  the Attention page write that door; answering still stays on the HITL answer
  route. Approve/reject pauses submit `{ verdict }` (not a text-only
  `{ answer }`) so the durable store can resume. Does not settle HITL or Run
  state outside that door.

- **DAG Run projection writers honor nonterminal mirroring (#1036).** HTTP
  `_record_run_projection` and live `LiveRunProjection.record_result` now
  mirror CREATED/QUEUED/RUNNING/WAITING/PAUSED via `record_status` /
  `record_outcome` (exact status, `finished_at` null) instead of leaving the
  row at the store default or coercing missing status to `failed`.

- **Bounded learned-landing suggestion (#1050).** Immediate Home→surface hops
  (published streak band) can show a non-blocking proposal to make that surface
  the default. Accept PATCHes `workspace_default_landing`; dismiss suppresses
  further nags for that path. Explicit non-Home default outranks learning.

- **Chat stream abort marks the optimistic turn interrupted (#1822).** Switching
  Workspace/session mid-stream aborts the request, epoch-gates late
  delta/brief/done frames, and marks the in-flight assistant bubble interrupted
  until reopen replaces from GET truth.

- **Recent-return restore consumes restore aggressiveness (#1050 / #1822).**
  Authenticated `/` now prefers the last Workspace surface (tracked in owned
  `hive_last_surface`) when `workspace_restore_aggressiveness` still covers the
  absence (`off` / `brief` 15m / `balanced` 4h+½ session / `generous`
  24h+full session); otherwise it uses `workspace_default_landing` (Home
  baseline). Chat `brief` stream frames honor the same stream-epoch gate as
  content patches so a late interview brief cannot paint onto a switched
  Workspace/session.

- **Goals waiting-human links to Approvals (#65).** A Goal whose execution
  disposition is `waiting_human` offers Open in Approvals with the blocked
  run id — joining the #2278 Approvals surface without a second HITL store.

- **Home Goals section reads Goal inspection (#65).** Workspace Home projections
  list Goals through `services.goal_inspection` (same door as `/goals`) instead
  of reporting the Goal service unavailable or reading the retiring missions
  store.

- **Attention Answer CTA posts to the HITL door (#1049).** The Attention page
  submits answers through `/v1/hitl/{run}/{node}/answer` — the same authority
  as CLI — then refreshes the projection. Defer/dismiss persistence remains a
  later slice.

- **DagRuns Cancel control through the inspection door (#1036).** Non-terminal
  Runs show Cancel on the detail pane; it posts `POST /v1/dag-runs/{id}/cancel`
  (canonical `RunExecutionService.cancel_run`) and re-reads the inspection
  seam — no product-private lifecycle writer.

- **Durable Workspace landing + restore preferences (#1050, partial).** Authenticated
  `/` reads `preferences.workspace_default_landing` from the canonical profile
  store and navigates there (Home / Chat / Goals / Backlog / Work items). Profile
  also exposes `workspace_restore_aggressiveness`
  (`off`/`brief`/`balanced`/`generous`) for how eagerly a prior surface is
  restored after absence. Both fields PATCH/profile_set the same profile
  document; out-of-allow-list writes are refused (400). Missing or invalid
  reads still mean Workspace Home / balanced.

- **Workspace Attention page and nav (#1049, partial).** `/attention` lists the
  existing Workspace Attention projection (HITL pauses + failed Runs) with the
  backend summary and Run inspection links. Answering still uses the HITL API
  named by `answer_href`; defer/dismiss and Messages/Optimizer MERGE remain
  follow-ons.

- **Workspace Home is the default Mission-Control landing (#1048, partial).**
  Authenticated `/` now opens `/home`, which reads the existing Home layout and
  projections APIs, supports pin/unpin against that authority, and shows honest
  empty/unavailable section states (including Goals until #65). Legacy
  Dashboard remains reachable until retirement burn-down. Chat projections use
  the durable Workspace-scoped session index (#1822).

- **Workspace chat sessions are durable and Workspace-scoped (#1822).**
  Hive Conductor keeps conversation metadata in a service-owned
  `conversation_sessions` index and transcripts in `maistro.sessions`
  (SessionStore), not the retiring unscoped `stores.chat_sessions` shim.
  `/v1/chat/sessions` requires `workspace_id`; stream/complete admit with
  `session_id` so turns append into SessionStore. The Chat UI hydrates the
  drawer from that API, restores history on switch, aborts in-flight streams
  on Workspace/session change, and honors Home's `/chat?session=` deep link.
  Home projections read the same index (legacy unscoped rows stay quarantined).

- **`/health` names the Reactor's persistence authority beside every other
  store family (#1178).** `persistence.families` gains a `reactor` entry:
  `fire-and-forget` when the Reactor writes through the canonical `State`
  (one writer on the configured state database; the write is queued and no
  durable-success claim is returned to a caller), and `unavailable` when
  there is no Reactor or it has no `State` bound — never a durable label the
  deployment has not earned. The Reactor's own state writes keep riding the
  canonical State writer; this makes that authority visible where every
  other family's already was, and the persistence map
  (`docs/architecture/CONDACTOR-PERSISTENCE-MAP.md`) records it.

- **Named `cross-product-parity` CI job and M1 closeout strict mode
  (#459, partial).** The #459 cross-product parity suite
  (`tests/cross_product_parity`) now runs as its own required `ci.yml` job
  instead of being folded, unnamed, into the general `test` job. A new
  `workflow_dispatch`-only workflow, `cross-product-parity-strict.yml`, runs
  the same suite with `MAISTRO_PARITY_STRICT=1` (M1 closeout mode): under
  that flag, `dependency_assessment` raises `DependencyUnavailable` instead
  of returning a named blocker, so a scenario that only proves its
  dependency missing fails the suite rather than passing it. It is not part
  of the PR check contract — it fails today on the CONDUCTOR_INSPECTION
  blocker until #1036 lands. Four scenarios (Builders/schedule/Evolve
  activation against Conductor, and the #463 golden-fixture check) also gain
  their own permanently-evidenced blockers so a landed product dependency
  alone cannot read as closure evidence while the scenario itself still only
  checks import/source tokens, or — for the golden fixture — feeds the
  fixture's own example back at itself instead of a real product
  observation.

- **The out-of-tree reference extension repository ships four extension families with a shared publish/sign/catalog workflow (#980).**
  `extensions/reference-gallery/` is a third-party-shaped, multi-package
  repository: a `tool`-family connector, a `skill` (with an extension-level
  dependency the catalog resolves), a `capability-provider` model adapter
  written against the ADR-104 provider-adapter SDK contract, and a
  `renderer-plugin` UI pack. `tools/publish.py` builds every package, binds
  each manifest to its wheel's digest, signs the canonical install payload
  with the publisher's Ed25519 key, and emits a deterministic catalog
  snapshot that `resolve_lock`/`materialize_lock` and the governed
  inspect → authorize → install lifecycle consume — wheels, never editable
  source paths. The same reusable extension gates run in CI against the
  gallery's own namespace policy via `--policy`, and the four packages'
  suites are inventoried and collected like the first-party reference
  extension's.

- **The extension SDK boundary is enforced and a reference extension ships outside the
  core tree (#951).** `extensions/namespace-policy.json` declares the public
  package namespace policy — the public SDK root (`maistro_ext_sdk`) versus the
  product-private roots — and `scripts/check-extension-imports.py` enforces it
  statically against every extension package: product-private imports, repo-relative
  imports, `sys.path` repair, undeclared third-party dependencies, and
  underscore-private modules under a public root all fail. The reference extension
  (`extensions/reference-greeter/`) is a buildable out-of-tree package, and
  `scripts/check-reference-extension.py` builds it, installs it into a fresh venv,
  proves the product's own modules are unimportable there, and runs its tests with
  that interpreter. Authoring guide, manifest reference, lifecycle, and capability
  docs live under `docs/extensions/`.

- **API-wide HTTP content negotiation (ADR-076) is implemented (#96).**
  `maistro-server` and hive-conductor now run the shared
  `maistro.api_versioning.VersionNegotiationMiddleware` from `maistro-core`.
  A request selects an API version via `Accept: application/vnd.maistro.vN`,
  an `api_version` query parameter, or an `api_version` JSON body field (in
  that precedence order); every response advertises `Maistro-API-Version`
  and `Maistro-API-Default`; an unsupported selector is answered `406` and a
  malformed one `400` before any route handler runs. A plain-JSON response to
  an Accept-negotiated request is returned as
  `application/vnd.maistro.vN+json`; other media types (including the
  canvas-local `application/vnd.canvas+json;version=2`) are never rewritten.
  Deprecation signalling (`Deprecation`/`Sunset`/`Link`) is wired behind the
  version table; nothing is deprecated. Requests without a selector behave
  exactly as before, plus the two advertisement headers. Health, metrics,
  OpenAPI/docs, and A2A paths do not negotiate. Business routes stay on their
  stable `/v1` mounts; no `/vN` path duplication exists.

### Changed

- **Evolve model effects require declared, execution-scoped authority (#1087).**
  Manual/request-scoped Evolve work now resolves an operator-declared `model.chat`
  Binding in its canonical Run's Workspace/Project/Node scope and records the real
  Run, NodeRun, Attempt and admitted actor on each Invocation. Configure a model
  Binding for that Project; missing/ambiguous/disabled authority fails closed.
  The synthetic cycle identities, `agent-runtime` scope and raw HTTP fallback are
  removed. Recovered Attempts reuse completed paid effects without duplicate
  quota, while ambiguous or failed model work cannot publish accepted scores.
  Existing replay-safe population/archive/finalize recovery behavior is retained.
  Unattended cadence actor/readiness remains the separate owner-decision hold
  (#1867); this change does not select a service actor or enable cadence.

- **Quality and SAST checks can be retried independently (#1357).** Each Quality
  obligation and SAST scanner has its own job. The existing required check names
  now reject incomplete or unsuccessful dependency results, preserving branch
  protection and merge-queue enforcement. One duplicate credential-authority
  invocation is removed; scanner scopes and proof profiles stay unchanged.

- **Advisory DAG-shape proportionality judge failures are explicit, not silent allows (#1191).**
  `LLMProportionalityJudge` no longer collapses a timeout, provider error, malformed response
  envelope, or malformed judgment into `justified=True`. `ProportionalityVerdict` now carries a
  `disposition` (`allow`/`deny`/`unavailable`): every failure path yields `unavailable` with
  `justified=False`, so it can never read as affirmative approval evidence. `evaluate_dag_shape`
  records the degraded policy as a distinct `approved_degraded` `DagShapeVerdict` status (logged,
  counted in the new `maistro_security_advisory_degraded_total` metric,
  `proportionality_disposition="unavailable"`; `can_execute` still true — the critic stays
  advisory and is not an availability dependency). `agent.synth_dag` threads the disposition into
  the child Run's provenance. Hard Warden/Sentinel gates are unchanged and remain authoritative.

- **v1.0 release contract consolidated into canonical planning docs (no linked issue:
  governance realignment).** Stakeholder decisions from the 2026-10-01 architecture
  review now live in [`ROADMAP.md`](ROADMAP.md) (release contract section),
  [`BACKLOG.md`](BACKLOG.md) (`[conductor-402]`–`[conductor-413]`,
  `[engine-112]`–`[engine-115]`), and
  [`docs/architecture/WORKSPACE-CUTOVER-PLAN.md`](docs/architecture/WORKSPACE-CUTOVER-PLAN.md)
  (§9 v1.0 amendments). Workspaces replaces the legacy Conductor page tree; M1
  RunStore unification ([#251](https://github.com/Agent-StrongHold/Project-mAIstro/issues/251))
  gates UI cutover; Evolution UI hidden until v1.2; Stronghold deferred to engine v1.5.

- **Documentation folder realignment (no linked issue: docs hygiene).** Added
  [`docs/README.md`](docs/README.md) navigation map; updated
  [`docs/product/TERMINOLOGY.md`](docs/product/TERMINOLOGY.md),
  [`docs/WAYS-OF-WORKING.md`](docs/WAYS-OF-WORKING.md), and deployment/shipped-surface
  docs for Workspaces naming; marked [`docs/adr/DECISION-BACKLOG.md`](docs/adr/DECISION-BACKLOG.md)
  as a 2026-05 snapshot; completed [`docs/adr/ADR-INDEX.md`](docs/adr/ADR-INDEX.md)
  for all ADRs (`[engine-113]`); fixed stale `docs/analysis/` citations; superseded
  duplicate [ADR-061526-f383](docs/adr/ADR-061526-f383-foreign-harness-adapters-and-portability.md)
  in favor of ADR-101; added AC Defined spec index to [`docs/specs/README.md`](docs/specs/README.md).

### Fixed

- **Cancelled extension loading no longer strands an install in `INSTALLING`
  (#936).** The install service records an attributed `FAILED` transition and
  re-raises task cancellation, leaving the prior active version untouched.
  The inspected artifact can be retried with its existing frozen grant.

- **Cancelling admitted work under a legacy two-method `TaskAdmitter` no longer
  crashes, and no longer lies (#1338).** #1320 grew the protocol with
  `cancel_run`, and `TaskQueue.cancel` called it unconditionally, so a
  downstream adapter compiled against the earlier `admit`/`record_transition`
  shape raised `AttributeError` on the first cancelled task. The queue now
  probes the capability (`getattr`) — the Protocol is structural, so absence
  is invisible to `isinstance`. An adapter without `cancel_run` keeps its
  admitted work's receipt open and the refusal is logged as
  `task_cancel_unsupported_by_admitter`: physical cancellation is genuinely
  unavailable, and terminalizing the receipt CANCELLED over a Run nothing
  signalled would make "stopped" mean "locally forgotten" (#1242). Work with
  no canonical identity behind it (no admitter wired, no `run_id`) keeps its
  documented receipt-only cancellation, visibly distinct from stopped physical
  execution. Capable adapters still route cancellation through the canonical
  Run/Attempt service unchanged.

- **Governed harness waits can re-enter on the existing recovery timer (#1192).**
  New `agent.spawn_harness` waits persist the original dispatch receipt,
  fixed deadline and canonical poll observation identity before their first
  read. Recovery can consume a completion without redispatching, and local
  expiry preserves uncertain remote outcomes. Registered-DAG recovery receives
  the Container's configured harness adapters. Approval answers cannot become
  fabricated harness completions, and compatibility terminal answers no longer
  authorize ungoverned provider polling. Historical waits without a resume
  instant, the production approval/expiry bridge, and adapter-specific restart
  readiness remain separately gated; this does not close #1192.

- **Conductor batch inspection respects existing projection scope (#1036).**
  Canonical fallback applies only when no projection exists, keeping verdict-list
  visibility consistent with detail and stream admission for colliding run IDs.

- **Hive Graph execution refuses missing canonical authority (#1113).**
  Registered and stored DAGs now require the Container's RunStore and Graph
  continuation owner before admission or execution. Stub/degraded mode reports
  Graph execution unavailability instead of creating process-local Runs.
  Definition/resolver helpers and existing read-only legacy archives remain usable.

- **Prevent competing Graph recovery ticks from stealing a persisted claim (#837).**
  Claim ownership is fenced before orphaned-attempt reconciliation, including
  the WAITING-to-RUNNING activation window. Losing readers leave the owner's
  lifecycle and physical work unchanged; ordinary timer parks release the
  marker and expired claims remain recoverable without redispatch.

- **Rubrics instantiated from pack assets now pin the exact source snapshot
  (#966).** `RubricProvenance` recorded only `pack_id`, so rubrics minted from
  different versions of the same pack were provenance-indistinguishable.
  `RubricProvenance` gained optional `publisher`, `pack_version`,
  `manifest_sha256`, `asset_id`, and `asset_version` fields, and pack rubric
  instantiation populates them from the installed manifest snapshot; catalog
  adoption — which carries no manifest — still records `pack_id` only.

- **Pending HITL discovery is fair instead of filtering after a bounded PAUSED
  prefix (#1109).** `GET /v1/hitl/pending` used to page the generic PAUSED
  listing and filter each page in memory, so `limit` bounded a PAUSED *prefix*
  rather than human work: a run of machine-only pauses longer than one
  request's inspection ceiling hid the human pause behind it from every
  request, each one rereading the same prefix and returning the same empty
  answer. The canonical continuation now carries a pause-kind projection
  (`has_hitl_pause`, maintained beside the deadline projection #1056 uses) on
  every backend — in-memory, SQLite, PostgreSQL (migration 059) — and the
  door pages `list_hitl_paused`, which reads it: human eligibility is decided
  by the store before any page is cut, so no prefix, however long, can stand
  between a person and their work. The projection is an index, not a second
  HITL queue: the durable pause entry stays the source of truth and every
  disclosed record is revalidated against it, with Workspace and Project
  scope still applied from canonical state before disclosure. Deadline-less
  human pauses — invisible to the deadline index — are discoverable, answered
  work leaves the projection on the next read, and repeated requests (and
  restarts) cannot make a pending item vanish by consuming a scan position.
  The Workspace Attention projection, which had duplicated the same
  filter-after-prefix walk against the route's private constants, now walks
  the same canonical `pending_hitl_records` contract. Workspace-wide
  discovery (no Project named) also survives a multi-tenant projection:
  `list_hitl_paused` reports its progress through the projection separately
  from the eligible items it returns (a `ScanPage`, as the due-index scan
  has done since #1098), so a page that assembles to nothing this caller can
  see — another tenant's rows, or a stale projected row — advances the walk
  past itself instead of reading as the end of human work, and a bounded
  walk that stops at its inspection ceiling reports capped, never exhausted.
- **A full Recent Runs page no longer waits on one serialized canonical Run
  read per row (#1333).** Conductor's Recent Runs list overlays canonical
  lifecycle truth through one batched, Workspace-scoped reader call, but the
  reader resolved the page's per-Run lookups with a sequential `await` per id:
  at the supported page cap of 100 and a durable PostgreSQL/SQLite store, one
  dashboard request still serialized up to 100 `get_run` round trips on an
  endpoint built to be polled. `ScopedRunReader.get_runs` now overlaps the
  page's independent lookups (bounded, 16 in flight) while keeping the scoped
  decisions exactly once per Workspace/Project, so the visible-Runs answer and
  its refusal semantics are unchanged; a page resolves in a few overlapping
  waves instead of one wait per row.
- **Chat admission compensation is conditional on the unchanged, unstarted Run (#338).**
  A QUEUED or RUNNING write that commits but loses its response is compensated
  before the existing retryable refusal, without dispatching the turn. The
  stranded-chat sweep now compares the Run snapshot and checks NodeRun absence
  atomically; a concurrent node creation defeats cancellation. SQLite guards
  the physical cancel, node insertion and lifecycle writes against the exact
  persisted parent snapshot, including when a sibling store commits on its
  shared connection. Validation refusals preserve sibling writes. This does not change
  admission liveness policy or recover historical NodeRuns with no Attempt.

- **The installer now honors `docker-compose.override.yml` (#405).** `install.sh`
  always invokes Compose with explicit `-f` files, which disables Compose's own
  automatic override loading, so an override copied into the checkout was
  silently ignored on installer runs while the docs claimed it was picked up.
  A repo-root `docker-compose.override.yml` is now included explicitly — last,
  so operator intent outranks the base file and the wizard's plan override —
  in both delivery modes, and only when the invoking user owns it and it is
  not group/world-writable (an override can remap ports, disable sandbox
  flags, or mount the host Docker socket; anything else aborts the install
  with remediation). The installer prints the effective Compose files and
  validates the merged render before startup (`MAISTRO_PRINT_COMPOSE_CONFIG=1`
  additionally prints the rendered config, credentials included), and
  `MAISTRO_COMPOSE_PROFILES` activates profiles an override assigns.

### Security

- **Develop Gitleaks findings classified as type-annotation false positives and
  re-keyed after a squash merge (#2538).** The two `generic-api-key` findings
  the full-history develop scan reported in
  `packages/maistro-core/src/maistro/security/sentinel/integrity.py` are
  Python parameter type annotations: a parameter named for a private key,
  annotated with the `cryptography` package's Ed25519 type. They are not
  credentials, so there is nothing to revoke and no exposure. PR #2533's
  disposition was keyed to its pre-squash branch head, so the squash merge
  re-opened the findings on develop; two exact commit/path/rule/line
  fingerprints replace the drifted coverage, the branch-head entries stay
  (the `--all` arm still scans that branch's history), and no rule, path
  allowlist, or scan scope changed. Classification and failing-to-green
  evidence in `REPAIR-NOTES-2538-gitleaks-squash-drift.md`.

- **Image lock reconciliation and canvas npm audit follow-up after #2305
  (no linked issue: supply-chain CI on develop).** Hive Conductor Dockerfile
  and `security.yml` expected-member pin move from `setuptools==84.0.0` to
  `84.2.1` so container reconcile matches the lock; `uv.lock` resolves
  `beartype` to a single `0.23.1` (drops the dual 0.22.9/0.23.1 split that
  left the image behind the expected export); canvas frontend
  `package-lock.json` refreshed so `npm audit --omit=dev` reports zero
  vulnerabilities.

- **Protected-branch secret scans recognize two historical soak false positives (#860).**
  Preserve full-history scanning and the default rules while carrying over the
  exact commit/path/rule/line fingerprints for a synthetic local-stack fixture
  and a recorded task-deduplication ID already documented on the soak lane.

- **Boot Agent model tools retain governed admission and logical identity** (#1954 follow-up; [review finding](https://github.com/Agent-StrongHold/Project-mAIstro/pull/1954#discussion_r4189499393)).
  Clarification and model-fallback search use the persisted Run actor/scope and
  configured model Binding through the existing Provider/Invocation boundary.
  Agent, delegation, response-round and ToolCall identity distinguish intentional
  calls while preserving replay. Ambiguous outcomes stop the strategy. The tool
  deadline also bounds third-party adapters, without replacing their catalog or
  retry authority. Hive's configured API prefix and omitted sampling are retained.

- **Hive DAG model-backed tools use governed model egress (#1085, #1370).**
  `clarify` and the model fallback of `web_search` require a configured
  `model.chat` Binding referenced by the DAG node's `model_binding_id`
  (top-level or under `config`). Provider selection, scoped credentials,
  actor/execution correlation, quota and usage use the existing canonical
  effect authority. Missing authority and malformed model answers fail the
  node instead of dispatching with ambient credentials or inventing answers.
  The generic tool Invocation remains in place. Ordinary legacy model and
  sandbox callers and Agent tool composition remain separate convergence work.

- **Unknown model Binding pins refuse before gateway setup or dispatch (#56).**
  Pinned models must have metadata in the configured ProviderRegistry before
  use; registered-but-unavailable pins continue to refuse without fallback.
  Unregistered request aliases retain gateway passthrough with absent cost
  metadata. Hive activation now reports the registration prerequisite clearly:
  supply trusted model metadata through `provider_config_path` before activating
  a pinned health model; LiteLLM `/model/new` registration alone is insufficient.
  Unavailable request-alias diagnostics no longer describe aliases as pins.


- **Protected-branch secret scans recognize two historical soak false positives (#860).**
  Preserve full-history scanning and the default rules while carrying over the
  exact commit/path/rule/line fingerprints for a synthetic local-stack fixture
  and a recorded task-deduplication ID already documented on the soak lane.

- **PostgreSQL quota JSON writes are independent of asyncpg JSON codecs
  (#1362).** Serialized budget definitions, reservation identities, and usage
  evidence are bound as text before PostgreSQL parses JSONB, preventing a
  configured JSON encoder from double-encoding them. Immutable budget checks
  and idempotent evidence comparisons retain their existing semantics. This
  repairs new writes only: existing double-encoded JSONB evidence is not
  migrated and its replay limitation remains. This does not supply missing
  provider-enforced numeric usage bounds (#1196).

- **Default Invocation quota wiring refuses unknown token and monetary bounds
  before provider dispatch (#1362).** Character-count guesses omit byte-level
  tokenization, full message fields, tool and response schemas, and multimodal
  billing; absent output limits cannot be priced as zero. The gateway currently
  has no proven complete-request bound, so default token/micro-USD budgets now
  fail closed even for priced models with `max_tokens`. Request-count policies,
  unconfigured quota admission, and explicitly injected adapter-backed quota
  contexts are unchanged. Numeric-budget usability remains incomplete until an
  adapter enforces a full physical-request bound (#1196).

- **Project wisdom respects GLOBAL organization boundaries (#1247).**
  Project-only `list_by_scope` refuses organization-bound GLOBAL rows without
  caller organization context. Layer 3
  keeps existing project-only AGENT/USER/TEAM changelog rows while including
  only public or same-organization GLOBAL memories. Missing organization context
  cannot expose organization-bound wisdom; authorized same-organization recall
  remains available across the in-memory, SQLite and PostgreSQL store paths.

- **Every base/tool image in every Dockerfile is pinned by immutable digest
  (#349).** Build stages no longer float on mutable tags and the uv installer
  is no longer copied from a `:latest` image, so a registry tag move cannot
  change the code that installs every dependency without a repository diff.
  Each reference is pinned `name:tag@sha256:<digest>` — the digest is the
  resolution authority (a manifest-list index digest, so a fixed target
  platform always resolves the same per-arch artifact), the tag the
  human-readable version annotation. All nine pins are registered in
  `quality/image-pins.json`; the new `check-image-pins` gate (quality.yml)
  rejects `:latest` anywhere and fails any unregistered digest or unpinned
  base without an owned, issue-numbered exemption, so base updates land only
  as reviewable registry-plus-Dockerfile changes — refreshed automatically by
  Dependabot's docker ecosystem, whose PRs carry the changelog, scan, rebuild
  and smoke evidence of the ordinary PR gates. Release images publish with
  SLSA provenance in mode=max and release.yml refuses a release whose
  provenance attestation does not name every pinned base digest.

- **Memory write authority (ADR-057) is enforced at every memory store
  boundary (#390, partial).** Every production memory store — learnings
  (in-memory, SQLite, PostgreSQL and the hybrid-search wrapper's inner store),
  episodic, outcomes and skill mutations — now calls the exposure-mode gate as
  the first statement of each mutating method. A store constructed without a
  declared `MemoryExposureMode` refuses to mutate at all
  (`MemoryUndeclaredModeError`, fail-closed; SPEC-062126-6a31's no-implicit-
  default rule), an agent-actor write or promotion under `system_managed`
  raises `MemoryWriteDenied` before any state changes (denied writes leave no
  partial durable state), and a system actor writes under every mode. The
  decision reads only the declared mode, the actor and the per-block tag —
  never model or persona content. The container declares the deployment's
  posture from the new `AgentConfig.memory.exposure_mode` setting
  (`agent_managed` default — the engine's existing behavior, now explicit;
  set `system_managed` for curated-context deployments). The M4-B lifecycle
  mutations added by the develop sync — `supersede`, `consolidate` and the
  store-level `advance_stage` on all three learning-store backends — are
  gated by the same decision as first statements, behind an explicit ADR-057
  principal kept distinct from the ADR-103 attribution string, so a denied
  supersede retires nothing and stores nothing. Not yet wired, and
  disclosed in KNOWN-GAPS until then: per-call read gating, `hybrid` per-block
  tags (agent writes fail closed under `hybrid`), `memory.write.denied` event
  emission, and a product-reachable E2E proving a denied write.
- **Active root Runs are capped per principal and per Workspace (#1182,
  partial).** Every `RunStore.create_run` (in-memory, SQLite, PostgreSQL) now
  refuses a new root Run with `RunConcurrencyExceeded` once 8 are active for
  its actor principal (across Workspaces) or 32 for its Workspace. "Active"
  means CREATED, QUEUED or RUNNING. Child Runs, parked WAITING/PAUSED Runs and
  terminal Runs hold no slot, and a parked Run resuming is not a new admission.
  A duplicate schedule occurrence is still refused as a duplicate. PostgreSQL
  serializes the insert and the count with transaction-scoped advisory locks,
  so the ceiling holds across replicas. SQLite relies on the store's write
  lock, since that tier is a single process. A SQLite refusal rolls back to a
  savepoint, so a sibling store's open transaction on the shared connection
  is neither committed nor ended. Partial indexes serve both SQLite counts.
  - A chat turn that meets a full ceiling first reclaims slots held by dead
    turns, then asks once more. `recover_stranded_chat_admissions` now also
    cancels chat Runs stranded in CREATED or QUEUED.
  - The ceilings are governed floors in `quality/security-resource-floors.json`
    (`MAX_ACTIVE_ROOT_RUNS_PER_PRINCIPAL`, `MAX_ACTIVE_ROOT_RUNS_PER_WORKSPACE`).
    Operators may lower them, but raising either requires
    `ALLOW_UNSAFE_RESOURCE_OVERRIDES`.
  - Both values appear in maistro-server's `/health` `effective_resource_policy`.
  - maistro-server `/v1/chat/completions` answers a refused turn with 429 and
    `Retry-After`. `Container` chat admission re-raises the refusal instead of
    answering unrecorded.
  - The server's `HTTPException` handler now keeps the raiser's headers.
  - The scheduler already keeps a refused occurrence owed and retries it on a
    later tick.
  - Not yet done: the other HTTP/WebSocket submit surfaces still need to map
    the refusal to 429.

- **Canonical Run reads have a Workspace-membership-scoped seam (#1152,
  partial).** `maistro.runs.scoped_reads.ScopedRunReader`, wired as
  `Container.run_reader` over the Container's own Run, Workspace and Project
  scope stores, reads a Run, its NodeRuns and its Attempts only for a member
  of the Run's Workspace whose Project belongs to it. The initiating
  principal is provenance, not a gate. Missing and foreign ids, a blank
  principal, and a NodeRun or Attempt id from another Run all raise the same
  `RunNotVisible`, and membership is resolved before the Run lookup. Hive's
  DAG-run inspection now reads its canonical lifecycle overlay through this
  reader, so a projection row naming another Workspace's Run no longer
  borrows that Run's status, result or error; the list path batches those
  reads through `ScopedRunReader.get_runs`. maistro-server `/v1/runs`, Hive
  Canvas eval, Hive DAG-run cancel (which still acts on the unscoped
  `run_store`), `actor_principal_id` validation, accounting identity and
  delegation identity are still open.

- **Tool calls fail closed when Sentinel or caller auth is missing (#1165).**
  An `Agent` built without a Sentinel, or handed a turn with no `auth`, used
  to execute tool calls unauthorized; it now returns `Error: Permission denied
  for tool …` and logs why. The standalone ReAct and Artificer strategy paths
  apply the same rule. Callers that construct Agents directly must wire a
  Sentinel whose permission table grants the tools they need.
- **Layer-1 episodic recall is scoped to the current Project (#1047,
  partial).** `DefaultContextAssemblyPolicy.layer1` filtered by `agent_id`
  only, so an agent id used in two Projects/Workspaces recalled Project A's
  AGENT-scope memories inside Project B. `layer1` (and the
  `ContextAssemblyPolicy` protocol) now take a keyword-only `project_id`,
  which `assemble` passes through to the working-memory hot projection and
  both ranked and unranked durable fallback reads; a memory with no project
  is not guessed into one. An empty `project_id` keeps the agent-wide recall;
  nonempty values, including whitespace, remain exact filters.

- **Retired the process-local Home Assistant confirmation store and
  `/v1/confirms` (#48, partial).** `GET /v1/confirms`, `GET
  /v1/confirms/pending` and `POST /v1/confirms/{id}/respond` are no longer
  mounted: the GETs answer 404, and the POST answers 405 wherever the SPA is
  served (its GET-only catch-all owns every path), 404 otherwise. The respond
  route needed only authentication and wrote Home Assistant state; its
  in-memory store (`_PENDING_CONFIRMS`) had no production producer, so it
  could never hold a real confirmation. Nothing in production imported
  `services/ha_tools.py` either (its `ha_confirm`/`ha_control` tool
  definitions were never offered to a model), so the module is deleted with
  `send_confirm` and the store. Human approval has one model: a waiting human
  NodeRun answered through `/v1/hitl`; any future HA push confirmation must be
  a notification transport for that NodeRun.
- **Tool-result governance is pinned across real Agent strategies (#1202,
  partial).** A regression suite drives the shipped ReAct, Artificer and
  BuildersLearning strategies through `Agent.handle` with a real Warden and
  Sentinel (BuildersLearning delegates to ReAct on that path). It checks that
  a PII-bearing or prompt-injection tool result reaches the model as the same
  redacted text or Sentinel refusal, and never raw, for each of them.
  Direct and PlanExecute are not covered yet. Test-only; no runtime behavior
  changes.

- **Hive schedules are bound to their owner's Workspace (#1201, partial).**
  `POST /v1/schedules` now requires a `workspace_id` selection (optional
  `project_id`), admits it through the same canonical Workspace/Project
  authorization as `POST /v1/dags/{id}/run` (403 when absent or not a
  membership), and stamps `user_id`, `workspace_id` and `project_id` from the
  authenticated session; a client-sent `user_id` is ignored and `PUT` cannot
  change owner or scope. List returns only schedules in the caller's
  Workspaces, and get/update/delete/manual run answer the same 404 for a
  missing, foreign, or ownerless (pre-existing) schedule. Only a Workspace
  owner or editor may create, change, delete or manually run a schedule
  (viewers read); an archived Workspace refuses edits and manual runs.
  Removing a member removes their API access; it does not yet stop automatic
  fires of schedules that member owns (tracked in #1201).
  With a configured Container, fires of a bound schedule create their Run in
  the bound Workspace/Project instead of the configured default. Operators:
  schedules created before this change (including the seeded `sch-1`) have no
  Workspace, are no longer visible over the API, and still fire automatically
  in the default Workspace until the automatic-fire half of #1201 lands;
  remove them from the schedule store directly before recreating them from a
  Workspace, or both copies will fire.

- **Canvas visual evaluation no longer reveals whether a Run id exists (#1152,
  partial).** `POST /v1/canvas/eval` now authorizes the selected canonical Run
  against the caller's canonical Workspace universe, the same one DAG-run
  inspection uses, resolved before the Run lookup so a missing and a foreign
  id do the same work. Any member of the Run's Workspace may evaluate it, including a Run another
  member started. A Run in a Workspace the caller does not belong to, a Run with
  no execution principal and a missing Run all get the same 503
  `visual quality evaluation is unavailable`. Previously a foreign Run returned
  403 `Canvas Run is not owned by this principal`. The admin bypass is removed:
  an admin who is not a member of the Run's Workspace is refused like anyone
  else. Hive still has no Project-level check on this route.

- **Workspace access decisions now live in one core seam (#1150, partial).**
  `maistro.workspaces.WorkspaceAuthorizer` answers "may this principal VIEW or
  ADMINISTER this Workspace?" from the Workspace store, with one
  `WorkspaceAuthorizationDenied` for a missing Workspace, a foreign Workspace
  and a blank principal. maistro-server's `require_workspace_membership` and
  `require_workspace_owner` now delegate to it. Unknown actions and non-string
  principals are denied. Responses are unchanged: a denial is 404
  `Workspace not found`, and a member who is not an owner still gets 403.
  Project-level actions and the hive-conductor membership checks do not use
  the seam yet.

- **Design trust review records no longer recommend upgrading content the engine
  blocks (#817, partial).** `scan_and_record` now runs the shared Design
  `scan_blocking_patterns` over the content it records, instead of assigning
  empty flags. Script/iframe/`javascript:` markup, prompt-injection phrasing,
  base64 blobs and hidden Unicode are now recorded as SKULL with explicit flags
  and a `banish` recommendation. `upgrade` is recommended only when the scanner
  the output scan uses finds nothing. The engine's accept/reject outcome is
  unchanged, because the output scan already rejected this content.

- **Concurrent registrations can no longer publish two identities under the
  same username (#1248).** The register route's availability check and the
  UUID-keyed write were separate steps, so the store's key (a fresh UUID, not
  the username) never enforced uniqueness — two requests racing the same
  username could both pass the check and both write, leaving two identities
  answering to one username. The check, invitation spend, and write are now
  one critical section (an in-process lock) backed by a durable claim:
  `ModelStore.put_if_unique` and `PersistedStore.put_model_if_unique` make the
  username claim and the row's insert one SQLite transaction, so the
  uniqueness boundary survives across independent application processes, not
  just within one. `test_concurrent_open_registration_claims_username_once`
  drives eight threads at the same username through the real route (one 200,
  seven 409, one stored identity); `test_independent_process_writers_publish_one_username`
  proves the same claim holds across two separate `multiprocessing` writers
  sharing one SQLite file.

- **pydantic-ai-slim removed from the API and research images, clearing
  CVE-2026-25580 (HIGH) (#1515).** ADR-094 already cut pydantic-ai from the codebase
  (zero `pydantic_ai` imports remain), but both Dockerfiles still installed
  `"pydantic-ai-slim[openai]>=0.1"`, whose unbounded floor resolved to the
  CVE'd 1.30.1 (dragging anyio 4.13.0 into the image with it). The fix line
  (`>=1.56.0`) requires `openai>=2` and cannot co-install with the images'
  `openai<2` pin, so the vestigial install lines are removed outright rather
  than bumped; anyio then resolves to 4.15.1 via starlette/httpx (caught by the
  required Supply chain (pip-audit) check; same reactive class as the anyio
  entry below).

- **anyio bumped 4.13.0 → 4.14.2 (and the 4.15.1 leg some members resolve
  separately), clearing CVE-2026-63374 and CVE-2026-64847 that fail every
  fresh `pip-audit` run (no linked issue: caught by the required Supply
  chain (pip-audit) check on #1502, the same class of reactive advisory fix
  as the gitpython bump above).** Lockfile-only change; no API or behavior
  delta.
- **Due-recovery failures never persist or log credential text (#1143).** A
  node-resolver factory that fails while a due Run is being resumed now
  terminalizes the Run with a stable `NodeResolverUnavailable` message (Run id
  and exception type only) instead of the factory's raw error, and the
  recovery log sanitizer also redacts quoted keys (`{'api_key': ...}`),
  `Authorization`/`Bearer` headers, and provider-style key literals
  (`sk-…`, `ghp_…`, `xox…`, `AKIA…`).
- **gitpython bumped 3.1.59 → 3.1.62, clearing five untriaged advisories that
  fail every fresh `pip-audit` run (#1493).** The lockfile carried
  `gitpython 3.1.59` (transitive via `cosmic-ray`), which `pip-audit --strict`
  now flags with PYSEC-2026-3982/-3983/-3984 and two companions, fix 3.1.60.
  `Supply chain (pip-audit)` is a required check on every PR, so every
  candidate entering the merge queue failed group validation within ~90
  seconds of enqueueing. Lockfile-only change; no API or behavior delta.
- **Canonical Event payloads are scrubbed of credential material before any
  backend can persist them (#1164).** `EventEnvelope` now redacts `payload`
  and `provenance` in its constructor — the one seam the memory, SQLite,
  PostgreSQL and outbox paths all already go through for their size bound — so
  a token pasted into an event can no longer reach durable storage, a replay,
  or an operator's inspection of the event log. Both halves of #1159's policy
  apply: a field whose *name* classifies as credential material
  (`api_key`, `private_key`, `ssh_key`, a bare `key`, …) loses its value, and
  every surviving string is scanned for secret *shapes* (Slack and AWS
  credentials, bearer assignments, PEM blocks, high-entropy runs). Identifiers
  are preserved — `key_arn`, `token_id`, digests, uuid4 ids and ordinary prose
  survive untouched — and the scrub is idempotent, so re-validating a staged
  envelope does not rewrite already-recorded evidence. Rows written before this
  change are read back exactly as they were recorded rather than re-scrubbed on
  read. Mapping *keys* are scanned too, so a token-indexed object cannot carry
  the credential past the scrub in its key, with two keys that redact to the
  same label kept distinct rather than collapsed. A `key` that names what it
  identifies (`effect_key`, `idempotency_key`, `partition_key`, `parent_key`,
  …) now classifies as an identifier in `maistro.security.secret_policy`, so
  the canonical capability events keep the `effect_key` that audit and replay
  consumers join on. The byte ceiling is re-checked after the scrub, because
  redaction can grow a field that passed the ceiling as submitted.
- **An identity-free chat turn is routed as the anonymous principal again
  (#1165 regression, introduced by #1288).** `Container.route_request` had
  stopped substituting `ANONYMOUS_AUTH` for `auth=None`, so a turn that
  carried no identity reached the strategies with `auth=None` — and they
  consult Sentinel only when `auth is not None`, which let an unauthenticated
  turn walk past the fail-closed permission table. The armed-controls refusal
  survived; only the substitution was lost. Both halves are restored through
  one `_resolve_chat_auth`, and the existing regression test for #1165 passes
  again.
- **DevSkim scans the shipped surface instead of everything (no linked issue:
  scanner configuration).** The action ran unconfigured, so the test and
  vendored trees were scanned alongside the shipped ones and supplied 619 of
  its 912 `http://`/`localhost` findings — fixtures that assert an insecure
  URL is refused, loopback addresses in test servers, vendored benchmark
  corpora. A scanner two-thirds noise is one nobody reads. `ignore-globs` now
  names those trees, and only trees: every entry ends in a directory segment,
  because a filename shape reaches across the repository and silently drops
  shipped code (`**/test_*.py` did exactly that in the CodeQL config, where it
  also matched `maistro_rsi/test_inventory.py`). `docs/**` is deliberately not
  excluded, and no rule is suppressed repo-wide. What DevSkim reports about
  shipped code is unchanged; only the noise around it is gone.

- **CodeQL code-scanning alerts cleared across the runtime, gate scripts, and
  frontends (no linked issue: CodeQL code-scanning alerts).** Hive-conductor
  no longer echoes raw exception text to clients from the run-DAG, widget, and
  RSI-run paths (the exception class plus a fixed message is returned; detail
  stays in server logs), the missing-secret log line no longer names the
  secret, and the credential-store warning no longer prints the vault path.
  Path-taking surfaces (demo dashboard ids, SPA fallback, RSI execution
  policy, sandbox workspace, Lulu preflight uploads) now resolve symlinks
  first and decide containment on the resolved path, so a link planted inside
  an allowed directory cannot point out of it, and a configured root that is
  itself a symlink still accepts its own contents rather than refusing every
  legitimate request. Rovo MCP detection matches the URL hostname rather than
  a substring, and Airtable cache fingerprints use a salted PBKDF2 digest. The
  canvas book-maker Express server rate-limits `/api`
  (`API_RATE_LIMIT_PER_MINUTE`, default 600; a non-numeric, zero, or negative
  value is refused with a warning and the default used, rather than becoming
  the NaN limit that removes the cap) and validates print-order ids; the
  bundled hive page keeps its API key in memory instead of `sessionStorage`;
  chat/deck ids come from `crypto.randomUUID()`; export format and quality are
  allowlisted; and book-plan patches refuse prototype keys. Gate scripts
  rename identifiers CodeQL's secret heuristic flagged.
  `.github/codeql/codeql-config.yml` excludes the test and vendored trees from
  scanning; every entry names a location rather than a filename shape, so an
  exclusion cannot reach into `packages/` and quietly drop a shipped module
  from the analysis.

- **Sentinel's permission table is fail-closed, and the production paths can
  both feel it and configure it (#1165).** An empty or omitted deployment
  table now denies every tool instead of authorizing all of them. A chat turn
  that carries no identity is evaluated as the role-less anonymous principal
  rather than walking past the table (the strategies only consult Sentinel
  when an identity is present), so an auth-less request can no longer execute
  tools the table denies; a configured table or strike tracking still refuses
  to run without a real identity. Operators state grants in `maistro.yaml`
  (`security.permission_preset`, `security.permissions`, unknown presets
  refused at load) and Hive reads `MAISTRO_PERMISSION_PRESET` /
  `MAISTRO_PERMISSIONS`; both reach the config the Container is built from.
  Hive's bridge and engine accept the caller's principal on `route`.
- **Frontend transitive advisories closed (no linked issue: Dependabot
  security alerts, no tracked issue).** `packages/hive-conductor/frontend`
  regenerates its lockfile so the transitive `brace-expansion`
  (GHSA-rgw5-rvv9-x895, unbounded intermediate arrays) and `nanoid`
  (GHSA-2v37-7h3g-55p8, zero-size custom generator loop) resolve to patched
  releases; no direct dependency changes. `npm audit` reports zero findings.
  The canvas frontend's own `@vitest/mocker` advisory (GHSA-82fw-gwwq-j7x9,
  path traversal via the redirect mock) is closed on `develop` by #1212's
  move to `vitest` 5, which this branch now takes rather than the 4.x pin it
  originally carried.
- **Python dependency floors raised past their advisories (no linked issue:
  Dependabot security alerts, no tracked issue).** Every `pyproject.toml` in
  the workspace and both backend `requirements.txt` files declared version
  ranges whose lower bound was a release with open advisories, which is what
  Dependabot alerts on for a range: `pydantic` (>=2.4.0, GHSA-mr82-8j83-vxmv),
  `python-multipart` (>=0.0.31, eight advisories through GHSA-v9pg-7xvm-68hf),
  `pyjwt` (>=2.13.0, seven through GHSA-xgmm-8j9v-c9wx), `pytest` (>=9.0.3,
  GHSA-6w46-j5rx-g56g), `pillow` (>=12.3.0, seventeen through
  GHSA-xj96-63gp-2gmr), `fastmcp` (>=3.2.0, eight through
  GHSA-vv7q-7jx5-f767), `pynacl` (>=1.6.2, GHSA-mrfv-m5wm-5w6w), `starlette`
  (>=1.3.1, seven through GHSA-82w8-qh3p-5jfq), `nltk` (>=3.10.3; three
  advisories have no fixed release and remain), and the dev-tools-only
  `guarddog` (>=2.7.1; two have no fixed release and remain). `uv.lock`
  already resolved every one of these at or above the new floor, so no
  installed version changes; the lock's recorded specifiers are refreshed.
- **Bootstrap credential staging is now private, atomic, and never follows a
  link (#809).** `write_bootstrap_credentials` writes secrets to a fresh 0600
  temp file in the same directory and promotes it with `os.replace`, so secret
  bytes never land in a pre-existing permissive inode, a planted symlink at
  the final path is refused rather than followed, and an interruption can no
  longer leave truncated JSON at the staged path. A pre-existing file is
  reused only after parse-validation — existence alone is no longer treated
  as staged input by the CLI's "already staged" skip either.

- **Canonical `EventEnvelope` payloads are now structurally bounded (#1164).**
  `payload`/`provenance` are checked for serialized byte size (256 KiB) and
  container nesting depth (32 levels) in the envelope's own constructor, so
  every backend (in-memory, SQLite, PostgreSQL, outbox) rejects an oversize or
  pathologically nested event before it is ever materialized in persistence,
  rather than each needing its own copy of the check. A non-JSON-encodable
  field is rejected the same way. Violations raise the new, typed
  `EventPayloadTooLarge` rather than failing later inside a store's own
  serialization call. Current emitters are all well under the ceiling, so this
  changes no observed behavior today; it bounds a future caller that isn't
  written yet. A row persisted before this ceiling existed stays readable —
  `SqliteEventStore`/`PgEventStore` reconstruct stored rows without
  re-imposing the new size/depth bound, so upgrading does not turn a
  previously valid event into a read-time crash. Routing an oversize artifact
  through the canonical object store by reference, and scrubbing secrets from
  payloads before persistence (#1159), remain open follow-up work this issue
  explicitly does not claim.

### Added

- **Workspace BacklogItem history service (#101).**
  `maistro.workspaces.backlog_history` records each BacklogItem's life as an
  append-only journal: field and priority edits as before/after pairs, BACKLOG.md
  status moves, claims (#100's reserved fields), blockers and their clearing,
  partial progress that implies no status, decomposition receipts that snapshot
  the parent's acceptance criteria, discovered prerequisites/defects pinned to
  a PROPOSED initial status, exact Goal identity/revision links (#458),
  reconciliation decision references, and Run/evaluation evidence. Closure is
  refused without evidence refs — a completed Run alone is never closure — and
  reopening requires a reason. An in-memory reference store and a SQLite store
  (writing inside the paired Project store's transaction, assigning a
  per-item sequence) share one store contract; the Container wires it on the
  Project store's backend and maistro-server serves member-only reads at
  `GET /v1/workspaces/{workspace_id}/backlog/{item_id}/history`.

- **Governed `image.generate` Capability for Canvas/Design Studio generation
  (#286, partial).** `maistro.capabilities.ImageGenerationEgress.generate`
  runs one image generation through the canonical Binding → policy →
  Binding-scoped credential → Invocation path, via the approved
  `LlmGatewayImageProvider` (`POST {gateway}/v1/images/generations`,
  `response_format=b64_json`, same LiteLLM gateway and credential pool as
  `model.chat`). The Invocation carries Run/NodeRun/Attempt correlation and
  returns decoded image bytes, with usage recorded in `images`; a replayed
  effect key returns the recorded result without a second call. The Binding
  must match its registered record, so a caller-built or altered Binding is
  refused before any HTTP. A gateway error, an empty `data[]`, or a payload
  that is not base64 PNG/JPEG/GIF/WebP is a `FAILED` Invocation plus
  `ImageGenerationError`, never an empty success, and a later Attempt may
  retry it. Generated bytes never enter the Invocation row: the egress writes
  each image to an `ImageBlobStore` port and records only a reference, its
  SHA-256 and its size, because `capability_invocations` has no deletion path
  (`quality/durable-table-retention.json`) and a result carrying the images
  would grow the database, its WAL and every backup by megabytes per call.
  Replay reads the bytes back by reference and checks them against the
  recorded digest; a blob the store no longer holds, or bytes that no longer
  match, raise `ImageBlobUnavailable` rather than regenerating under a
  `COMPLETED` effect key. A store that cannot keep an image raises
  `ImageStorageError` (an `EffectNotApplied`), so the Invocation terminalizes
  `FAILED` and may be retried. `InMemoryImageBlobStore` is the content-addressed
  reference implementation; the durable home, `canvas_blobs`, belongs to
  maistro-canvas, which depends on core, so the store is a port rather than a
  table here. Nothing ships a caller yet: the hive `ImageGenClient` adapter and
  the book-maker POC convergence (#52) will be its consumers.

- **Proposed spec for Workspace work campaigns (#103, partial).**
  SPEC-092626-1831 (Proposed), with its boundary decision ADR-092626-c1e7
  (Proposed), records the campaign contract before any code: a
  campaign is operator policy that narrows eligible BacklogItems and linked
  Goals, with four autonomy modes, durable pin-next/pause/exclude/human-only
  controls, human priority kept separate from the system selection score, and
  audit keyed to actor and policy version. It grants no permissions and owns no
  Goals. The priority combination rule and default mode stay open questions.
  Documentation only: no store, route or runtime behaviour changes yet.

- **The Canvas store's tables are in the root alembic chain (#286, partial).**
  Migration 044 creates `canvases`, `layers`, `generation_jobs` (with the
  SPEC-203 lease columns and the partial pending-claim index),
  `composite_records` and `canvas_blobs`, which `PgCanvasStore` reads and
  writes but no migration here ever created. It adopts rather than assumes an
  empty database: `CREATE TABLE IF NOT EXISTS` plus `ADD COLUMN IF NOT EXISTS`
  for every column, so a deployment whose tables were created outside the
  repository gains any missing columns and keeps its rows. On tables 044
  creates, the `(canvas_id, z_index)` uniqueness is deferred to commit, so
  layer reorder and removal no longer collide on intermediate states; an
  adopted table keeps its own constraints and foreign keys as they were. The five tables move
  from `created_outside_this_repo` into the durable-table retention inventory.
  Operators: `alembic upgrade head` now touches these tables, and `downgrade`
  past 044 drops them, including rows an adopted table held before.

- **Durable user model: `UserModelFact` and self-consented promotion
  (#1047, partial).** New `maistro.memory.user_model` package: a frozen,
  revisioned `UserModelFact` owned by the canonical user id (evidence refs,
  confidence, `active`/`under_review`/`superseded`/`tombstoned` state,
  validity window, sensitivity, reusable flag, correction provenance, persona
  hints), a `UserModelStore` protocol, and an in-memory store.
  `promote_evidence` is the only write path from episodic memory: it
  promotes only the acting user's own memory (cross-user still needs SPEC-242
  consent), audits every attempt, refuses to recreate a tombstoned lineage or
  revive a corrected statement, and puts contradicted facts under review with
  a new revision instead of overwriting them. `correct_fact` and
  `forget_fact` are the owner's explicit revise/delete paths. The decision
  is recorded in ADR-092526-4391 (Proposed). Durable SQLite/PostgreSQL
  stores, the migration, and recall follow in later PRs.

- **`GET /health/ready` reports the serving container's cgroup ceilings
  (#75, partial).** A new `container_limits` field reads cgroup v2
  `memory.max`, `pids.max` and `cpu.max` at the hierarchy root, which under
  a private cgroup namespace is the container's own cgroup. It reports
  `memory_max_bytes`, `pids_max` and `cpu_max_cores`. Each value is a
  number, `"unbounded"` when no limit is set at that level (an enclosing
  cgroup may still impose one), or `"unknown"` when nothing readable is
  there: cgroup v1, a host-root view, or unparseable content. Because the
  `/health` prefix is public and rate-limit exempt, the field is `null`
  unless the caller presents an admin bearer token (or API auth is
  disabled). It never changes readiness status. Compose profiles still
  declare no ceilings (#862).

- **Proposed ADR for the durable cross-Workspace user model (#1047, partial).**
  ADR-092526-4391 (Proposed) records the owner's decisions on #1047. The user model is a
  separate `UserModelFact` record that does not decay. It has revision lineage,
  sensitivity and shareability, a validity window, and tombstones that block
  re-promotion. Promoting a Workspace-, Project- or Agent-scoped fact into the
  same user's model is automatic self-consent with an audit entry, and the ADR
  proposes that amendment to SPEC-242; cross-user and team/org/global widening still need a `ConsentTask`.
  Decision only: no store, migration or runtime behaviour changes yet.

- **Workspace Attention read: `GET /v1/workspaces/{workspace_id}/attention`
  (#1049, partial).** Computes the Workspace's Attention items on every read
  from canonical sources — human-paused NodeRuns in the durable run store and
  failed Runs behind the scoped Run-inspection door — and persists nothing.
  Each item carries its source id, class, rank, a human-readable reason, the
  evidence behind it, and the existing HITL answer route. A persisted HITL
  deadline within 24 hours makes an item `time_sensitive`; every other human
  pause and failed Run is `queued`, and age alone never raises a class. A
  pause whose deadline has already passed stays `queued` without an answer
  link, since the store refuses late answers. A summary (`counts_by_class`,
  `highest_class`, `rising`, `truncated`) lets a UI show what is waiting
  without inventing importance. Items are capped at 200 after ordering. Failed
  Runs come from the bounded Recent Runs projection window. Non-members get the same 404 a missing
  Workspace gets; reading requires `dags.write`, the scope `/v1/hitl/pending`
  takes, since items carry the paused node's question.

- **Every parked Graph pause reason must name a reachable production waker
  (#1192, partial).** A new architecture test maps each
  `PAUSE_RESUME_CONDITIONS` reason to its production waker or to a known-gap
  ledger. For each waker it checks that the entrypoint exists, has a non-test
  production caller (called or handed off by name, one hop), calls the
  canonical API it names, and that the API accepts the status the reason
  actually parks in. It also checks that whatever runs the Run again can
  select a Run holding the reason: a tick filtered to one admission source owns
  only the node kinds that source builds, and one of them must emit the reason.
  A reason parked beside a human pause parks PAUSED with it, so the pair must
  still be released. Every declared accepted status is pinned by equality
  against the shipped API. The human reasons are woken by the Hive HITL answer
  and cancel routes, and the two elapsed-timer reasons by #837's
  registered-DAG due tick. The legacy-DAG and Evolve ticks are shown not to
  qualify, because their Runs never pause. `awaiting_remote_delegation` and
  `awaiting_harness` park WAITING while the only answer path accepts PAUSED,
  so they are ledgered against #1192. HITL deadline expiry is not counted as
  a waker, because only a manual `POST /v1/hitl/expire` triggers it.

- **Every durable table declares its retention, and CI checks it against the
  schema (#325).** `quality/durable-table-retention.json` lists all 63 tables
  in the schema built by Alembic and `.sql` migrations (later drops applied),
  runtime `CREATE TABLE` or ORM `__tablename__`, with backend, owner, data
  class, retention and deletion path. Six tables
  whose DDL lives outside this repository are listed separately.
  `scripts/check-durable-table-inventory.py` fails CI when a table has no
  entry, an entry names a table nothing creates, a deletion path does not
  import, or `security_violations` or `usage_events` is dropped. A table with
  no production-driven purge is recorded as `undecided` against #325. This
  includes `security_violations`, `usage_events`, `task_idempotency` and
  `security_rate_limits`. Nothing is written down
  as retained forever unless someone decided it.

- **Stable Workspace Agent identity and per-user default Workspace
  ([#1037](https://github.com/Agent-StrongHold/Project-mAIstro/issues/1037),
  ADR-092326-7ed7).** Hive's `services/workspace_agent.py`
  `resolve_workspace_agent()` returns a Workspace's single canonical Agent
  (`workspace-agent:{workspace_id}`). It is materialized once, insert-if-absent,
  through the one roster writer (#840), so concurrent first calls converge even
  across processes, and a Workspace deleted mid-materialization leaves no Agent. Its persona
  template (default `program_manager`) can be swapped without changing the id.
  `services/default_workspace.py` `resolve_default_workspace()` gives each
  caller one owned default Workspace. The default is chosen by a durable
  insert-once claim, so racing first requests yield one Workspace. A deleted,
  revoked or demoted default is replaced and never handed back.
  `POST /v1/workspaces/default` (gated by `workspaces.write`) returns the
  caller's default Workspace with its Workspace Agent id. Chat turns do not
  consume either resolver yet; that is the next #1037 slice.

- **Every maistro-core node kind is proven to get the Container's own
  authorities through `Container.node_resolver()` (#44, #1082).** A new sweep
  resolves each registered core kind that declares an authority through a real
  `create_container()` Container and asserts it receives the exact
  Container-owned harness adapters, usage log, A2A delegator, guest peers,
  canonical and graph Run stores, capability-effect context, provider
  registry, LLM router, and resolver, so the Container dropping one and
  letting `build_node_resolver`'s bare default stand in now fails CI. Test
  only; no wiring gap was found.

- **`GET /v1/runs/{run_id}/node-runs` now lists each NodeRun's Attempts,
  including the agent a chat turn dispatched to (#223).** Every NodeRun carries
  an additive `attempts` array of `attempt_id`, `ordinal`, `status`,
  `executor_id`, `created_at`, `started_at`, `finished_at` and `agent`
  (null where none was recorded, as for tasks). This is the public reader for
  ADR-082526-7f02's "the Attempt answers which agent ran". `Attempt.result`
  and `Attempt.error` are deliberately not exposed, since they can carry raw
  provider or exception text.

- **Governed model egress is wired into production Container composition
  (#1079).** `AgentConfig.model_bindings` declares authorized Workspace/Project
  `model.chat` Bindings; `create_container()` bootstraps them into the exact
  per-Container `CapabilityEffectContext` production effect nodes consume, and
  `execute_admitted_runs`, `resume_parked_runs`, and Hive's `dag_agents` all
  resolve `llm.summarize` through the same canonical Provider/Router
  authorities instead of each constructing its own fallback. The physical
  model call now authenticates from the Binding's own scoped credential
  (`CredentialRouting`, resolved from `AgentConfig.litellm_key` at bootstrap)
  rather than a flat environment-variable key, so a call with no authorized
  Binding, or a Binding whose credential isn't registered in its own
  Workspace/Project scope, refuses with `CredentialScopeError` before any
  request reaches the gateway. `test_model_egress_container_composition.py`
  proves production composition end-to-end (Bindings bootstrap through the
  Container, zero configured Bindings authorizes nothing, a Container-resolved
  `llm.summarize` reads real Provider metadata and executes through governed
  Invocation with Run/NodeRun/Attempt correlation, and incorrect Workspace
  scope is rejected before the physical transport is invoked).

- **Workspace BacklogItem service (#98, partial).** `maistro.workspaces.backlog`
  adds a Workspace/Project-scoped `BacklogItem` record, a backend-independent
  `BacklogItemStore` contract with version compare-and-set updates, acyclic
  same-Workspace dependency and parent relations, and an exact
  `(goal_id, goal_revision)` Goal reference. It has in-memory and SQLite
  (`workspace_backlog_items`, `workspace_backlog_dependencies`) stores, wired
  as `Container.backlog_store`. maistro-server serves it at
  `/workspaces/{workspace_id}/backlog`: members read it, contributors and
  owners write it, and a stale `expected_version` gets 409 with the current
  item. On PostgreSQL the store is still in-process and logs a warning.
  BACKLOG.md remains the authority.

- **Canvas generation jobs converge onto canonical Run/NodeRun/Attempt
  execution (#735).** `maistro_canvas`'s durable generation runner is wired to
  the canonical executor: `canvas/executor.py` and `canvas/store.py` carry
  generation-job progress through real `Run`/`NodeRun`/`Attempt` records
  instead of a Canvas-local job shape, and `protocols.py` gains the store
  surface the canonical path needs. `test_canonical_executor_integration.py`
  and `test_store_scope_conformance.py` cover the wiring; the maistro-core
  side lands alongside durable-runs executor and HITL-settlement hardening
  from the same convergence work (resume-lease and HITL-deadline handling,
  `human_approve_draft`/`human_delegate_to_role`/`human_review_and_edit`
  declaring their authorities, and an accepted-outcome-required check on
  parked Run resume).


- **Hive DAG execution (WebSocket run + optimizer) requires and carries a
  canonical Workspace/Project scope (#766).** `services/dag_execution_scope.py`
  resolves a client-selected `workspace_id` through the canonical
  `WorkspaceStore`/`ProjectScopeStore` — membership and active-presentation
  state, not just existence — and returns a `DagExecutionScope`
  (`workspace_id`, `project_id`, `user_id`) rather than a bare Workspace.
  `GET /v1/ws/dags/{dag_id}/run` now requires an explicit, authorized
  selection end-to-end (the prior transitional omitted-workspace path is
  gone) and passes the resolved scope into `execute_dag`/`execute_dag_streaming`
  so canonical execution carries real Workspace/Project identity instead of
  none. `test_dag_execution_scope.py` covers unknown, non-member, and
  archived-Workspace refusal (one shared close code, `1008`, so the boundary
  stays a non-oracle) and the accepting path reaching the normal
  DAG-not-found response.

- **The Workspace Agent interviews before it commits a Goal or CreativeBrief
  (#774, #804, #53; SPEC-091726-7c2a).** `maistro.agents.brief_interview` is a
  deterministic requirements conversation: one required question at a time in
  plain words, free-text answers matched to options or carried verbatim, answers
  the opening turn or the workspace record already holds never asked, "you
  decide" taking a marked default only where one is defensible, "change *field*"
  re-answering anything, and "never mind" dropping with nothing written.
  `commit_brief` is the gate: it returns the draft a Goal revision and a
  CreativeBrief version are written from, with the source of every field and
  the list of assumed ones, and refuses while any required field is missing.
  The first script is a video brief for creator workspaces. Hive hosts the
  interview beside the onboarding one, at `/v1/program/brief` (`start`,
  `answer`, `draft`, and delete), persisted per (user, workspace), and as
  ordinary chat turns: `POST /v1/chat/stream` and `/complete` take a
  `workspace_id`, and a turn there that asks for work is answered by the
  interview instead of the model, with a `brief` event the Chat page renders
  as the "brief so far" panel. The Warden input boundary still runs first.

- **The Workspace has a first-party design system (#1046, #1048, #65;
  ADR-091626-ba4f).** `maistro-design` now bundles `workspace` as a seventh Tier-1 system —
  the first authored in this repo rather than vendored from open-design. It
  shares the Open Design token schema and adds the Workspace grammar as tokens:
  frosted glass over a persona bloom, a fixed four-colour actor quartet (you /
  agent / gate / system), four honest state faces, three undo outcomes and a
  12px type floor. Three persona templates ship (greenhouse — the default —
  slate, studio) in light and dark; a user-authored theme supplies four values
  and is contrast-gated. `components.html` and `preview/home.html` render the
  kit and Workspace Home without scripts. The as-is Conductor stylesheet is
  measured in `docs/product/CONDUCTOR-DESIGN-SYSTEM-AUDIT.md` (8px labels, four
  accents, 56 `!important`, three hand-maintained theme files) as the baseline
  this replaces. Binding the Conductor's `data-theme` to these tokens is a
  separate Workspace-cutover change.

- **Browser sessions are governed at the Playwright boundary (#855).** Every
  network request a `BrowserClient` browser makes — main-frame navigations,
  redirect hops, subresources, and the destinations the browser-use agent
  invents mid-run — now passes a route handler that applies the same canonical
  outbound destination policy used by ordinary HTTP effects
  (ADR-082326-5386), *before* the network stack connects. WebSockets are denied
  outright (Playwright's route layer cannot govern them), service workers are
  blocked at context creation, and every decision is audited as an origin-only
  `BrowserNetEvent`. Operators can layer browser-specific origins via
  `BROWSER_USE_ALLOWED_ORIGINS`; a browser-use build that cannot be handed a
  guarded context is refused rather than run unguarded.

- **Hive Conductor now propagates one request correlation identity into
  maistro-server task admission (#1063).** Hive Conductor registers
  maistro-core's `RequestIDMiddleware` in its own stack (reused, not
  reimplemented), and `MaistroServerTaskBackend` forwards the bound id as an
  outbound `X-Request-ID` header so maistro-server's own `RequestIDMiddleware`
  adopts the same id instead of allocating an unrelated one for the
  service-to-service hop. `TaskRunAdmitter.admit()` records that id on the
  admitted Run's provenance alongside the existing `task_id`/`session_id`/
  `user_id`. A schedule firing — which has no incoming HTTP request — mints
  its own fresh correlation root inside a detached execution context rather
  than admitting uncorrelated or risking a stray id from an unrelated
  Attempt still bound on the same event loop tick. The id is correlation
  metadata only; unlike the signed Workspace-scope headers, it can never
  assert scope or authorization.

- **Recurring schedule admission has cross-backend parity tests (#46).** One
  scenario runs through `ScheduleRunAdmitter` on the in-memory, SQLite and
  PostgreSQL stores (wired by `wire_execution_spine`): an hourly schedule with
  `max_runs=2` fires, is disabled and re-enabled without losing its
  `runs_so_far`/`last_run_id`, fires its last run and is disabled with
  `next_due_at` cleared in the same write. A schedule whose first occurrence
  has not arrived records its `next_due_at` and leaves `due()`. All three
  backends must leave identical cursor state (`enabled`, `runs_so_far`,
  `last_run_id`'s occurrence, `last_fired_at`, `next_due_at`).

### Changed

- **Supply-chain floors raised above four new advisories (#2059).** The frozen
  lock now resolves dnspython ≥ 2.9.2 (CVE-2026-128089), graphql-core ≥ 3.3.1
  (CVE-2026-119286), joserfc ≥ 1.7.6 (CVE-2026-119284) and opentelemetry-api
  ≥ 1.45.2 (CVE-2026-126360); every advisory has a released fix, so none is
  allowlist-triaged. The pip-audit gate verdict is unchanged.

- **Vulture scans have one owner per existing event profile (#1357).** The
  required Vulture Ratchet job owns PR, merge-queue and protected-push scans;
  Quality keeps only its unique topic-push fallback. Scan scope, locked analyzer,
  trusted-base semantics, required status names and debt ledgers are unchanged.

- **A document's status lives in front matter and nowhere else
  (`ADR-092126-a28a`).** (#1532) The duplicated body `**Status:**` line is removed
  from all 94 documents under `docs/adr/` and `docs/specs/` that carried one,
  in both the bare and list-item spellings. Nothing but the gate written to
  police them ever read those lines -- every other tool already read front
  matter -- and storing one fact twice is what produced `#387` in the first
  place: ADR-046's three-week contradiction, 28 more banked behind it, and 19
  specs claiming a status (`Active`) that is not in the vocabulary at all.
  `scripts/check-adr-status-language.py` accordingly changes its first
  category from *agreement* to *absence*: any body status line is a finding
  whatever it says, because one that agrees today is a second place to edit
  tomorrow. Categories 2 and 3 (replacement banners, status-asserting prose)
  are unchanged -- they police claims front matter cannot express. Operators
  and authors read status from front matter, which every tool already acts on;
  the scaffolding never emitted a body line, so nothing needs to change in how
  new documents are written.

- **Feature-parity decisions for v1.0 (#2279, #2280).** Run retry is a
  deliberate v1.0 non-goal (post-v1.0 must be a new Attempt under the same
  Run/NodeRun — never a `RetryRun`). CLI stays operator-lifecycle only; product
  CRUD remains Workspace UI + public HTTP APIs. Recorded in
  `FEATURE-PARITY-MATRIX.md`, `ROADMAP.md` explicit non-goals, and the
  retirement delete map (#2274).

- **Evolution is hidden from the v1.0 shipped product surface (#2275,
  `conductor-411`).** `/evolution` is unregistered from the Hive Conductor
  route table and stays out of nav; the page module remains in-tree for the
  **v1.2** restore. Docs no longer describe Evolution as an available feature.
  Evolve implementation ownership stays with #51. The retirement ledger and
  `route-inventory` record HIDE v1.0 / restore v1.2.

- **Evolve proxy fitness no longer credits text narration (#384).** The
  `proxy_gaia` scorer lost its fuzzy fallbacks (0.9 raw-substring, 0.85
  digit-set, 0.7 word-overlap, and the `max(exact, judged)` merge): only a
  normalized/numeric exact match earns unjudged score, everything else is
  verified solely by the LLM judge (fail-closed 0.0 on judge failure), with an
  optional `judge_llm_call` to verify with a different model than the candidate
  answered with. The `proxy_ragas` scorer's word-overlap primary score, its
  `>= 0.6` judge-skip and its `max(static, judged)` merge are gone — the judge
  runs for every sample and is the only credit path; the static overlap is
  reported as an explicitly uncredited diagnostic. `proxy_bfcl` and
  `proxy_tau_bench` (already structured-call-only since #852) and the two fixed
  scorers now record evidence provenance in `EvalResult.metadata["evidence"]`,
  folded into the new `PipelineGenome.eval_evidence` and surfaced by the new
  `PopulationStore.champion_provenance()`. Stored genomes gain an
  `eval_evidence` field (defaults to `{`). New `benchmarks/calibration.py`
  measures each scorer's narration false-positive rate against held-out
  adversarial fixtures (`calibrate_proxy_scorers`). Serialized-genome consumers
  that rejected unknown fields must tolerate the new key. Both acceptance
  surfaces are operator-reachable: `python -m maistro_rsi evolve` prints the
  champion's per-benchmark score→evidence provenance, and a new
  `python -m maistro_rsi calibrate` runs the harness offline against a stored
  genome and reports each scorer's narration false-positive rate (reporting
  only — the fitness hard gates stay the only scoring authority).

- **Terminal BACKLOG.md items must carry closure evidence (#101, partial).**
  `scripts/check-backlog-consistency.py` now fails an `Implemented` item with
  no PR/issue link or existing repo file, a cited repo path that no longer
  exists, and an `Abandoned` item with no reason. The 21 items closed before
  the rule are frozen with their status in a legacy set that can only shrink,
  so a new closure cannot pass without a link or file. The gate checks that
  evidence is present, not that it proves the claim; a reviewer still judges
  that.

- **The Coverage gate's job timeout is 30 minutes instead of 15.**
  (no linked issue: base-branch CI capacity) The timeout change itself landed
  with #1592; this records it. The gate runs its non-publish suites serially
  after the publish-set floor (six when measured, seven since
  maistro-registry joined; the root `tests/` suite alone took 7m49s on
  #1591), so it was finishing at ~14 minutes and being cancelled at 15 on
  some PRs, which blocks the PR without measuring anything. The measured
  suites, `--source` set, the 87% publish-set floor and the 90% line / 80%
  branch diff thresholds are unchanged. Running those suites as parallel
  producers is tracked separately in #1605.

- **A chat turn that cannot get its canonical Run is refused with a retryable
  503 instead of answered ungoverned (#1108, partial).**
  Owner decision 2026-09-23, amending ADR-082326-c126 and superseding #223 AC4.
  `Container.route_request` raises the new `maistro.runs.chat_refusal.ChatTurnRefused`
  when no chat admitter is wired, admission fails (after compensating any Run it
  persisted), there is no Run store, or the spine fails (with any error) before
  the dispatch started — the `except RunIntegrityError: return await dispatch()`
  fallback is gone, and an error the dispatch itself raised is never turned
  into a retryable refusal, so
  nothing reaches the model outside a Run/NodeRun/Attempt. maistro-server
  `/v1/chat/completions` maps it to `503` + `Retry-After` for both
  `stream=false` and `stream=true` (admission is refused before the
  `StreamingResponse` is built; a refusal inside the stream emits an
  `unavailable` SSE error event), the app's `HTTPException` handler now
  keeps route-supplied headers, and CORS exposes `Retry-After` to browser clients. Post-dispatch spine failures still return the
  answer once as `ChatDispatchUnrecorded`. Hive `/chat/complete`,
  `/chat/stream`, `/voice/intent` and Workspace Agent chat are not yet covered.

- **Hive conversation-only chat and voice turns run as canonical chat Runs
  (#1037).**
  `/v1/chat/complete`, `/v1/chat/stream` and `/v1/voice/intent` now admit
  every model-reaching turn as a Run over the one-node chat Graph in the
  turn's Workspace (the named one when the caller can see it, else the
  caller's default Workspace), call the conversation-only model from inside
  that Run's Attempt stamped with the Workspace Agent, and close the Run
  through the Container (FAILED on a model error). Responses carry `run_id`
  and the Workspace Agent id under `agent` additively (`run_id` on the
  stream's `done` event for `/stream`). A turn that cannot be admitted is
  refused with `503` and `Retry-After` before the model is called -- which
  includes a Hive running on the stub engine with no maistro-core runtime
  (`MAISTRO_ROUTER_API_KEY` unset or the bridge failed to start): chat and
  voice now need the runtime. Tools stay disabled; session ids are recorded
  as Run provenance only.

- **Hive and maistro-server now share one durable Workspace owner (#37,
  ADR-092326-97c4).** The shipped `docker-compose.yml` gives `hive-conductor`
  the same `DATABASE_URL`/`DB_*` as `maistro-engine` and starts it only after
  PostgreSQL and the (self-migrating) engine are healthy, so Hive's embedded
  Container uses the `canonical_workspaces` tables maistro-server serves. On
  that durable path Hive's `stores.workspaces` mirror is imported once
  (journal-idempotent, never resurrecting a Workspace or membership deleted or
  revoked canonically) and is no longer written or replayed; a configured
  database whose Container failed to start now fails Workspace authorization
  closed instead of reviving the mirror. The no-database dev path is unchanged.
  Hive's whole embedded Container (Runs, sessions, learnings, schedules) now
  uses that shared database too, not only its Workspace store.
  Hive's `/health/ready` now counts that store: with a database configured
  and no Container it answers 503 with `ready: false`, so Compose stops
  reporting an instance whose Workspace API only fails. The Hive image now
  ships the agent roster (`agents/` → `/app/backend/agents`), which the
  embedded bridge requires to start at all. `create_container()` no longer
  refuses to build when the `identity` extra is missing (the Python 3.14 Hive
  image cannot install it): it leaves the identity lifecycle stores unwired,
  and the Container's identity methods still raise the ImportError that names
  the extra.

- **`sessions` and `session_turns` are recorded as TTL-purged on both
  backends (#325).**
  The retention inventory said PostgreSQL session rows accumulate, but
  `PgSessionStore.append_messages` (the store the PostgreSQL container wires)
  already deletes expired messages and turn markers inside each writing
  append transaction, as `SqliteSessionStore` does after commit. The purge is
  driven by appends, so expired rows persist until the next one. Both entries are now
  `ttl_purge` with the append path as their deletion path, backed by a SQLite
  and PostgreSQL-gated regression that ages real rows past the TTL and proves
  the next append removes them from both tables.

- **A declared correlation field must have a production producer (#63).** A
  fitness test scans production code (`packages/*/src` and the hive, turing
  and canvas backends) for `bind_execution_context(...)` keywords. It fails
  when no production call binds a `FIELD_NAMES` entry into the execution
  context that log lines, spans and events read, so a newly declared field
  cannot ship without a producer. Nothing binds `invocation_id` or
  `session_id` into that context yet. Both sit on a reviewed allowlist that
  names the owning #63 slice. The test also fails once
  an allowlisted field gains a producer, which keeps the allowlist from going
  stale.

- **The Conductor frontend renders on the Workspace design system (#1046,
  #1048, #65; ADR-091626-ba4f).** `frontend/src/themes/workspace-tokens.css`
  is a byte-for-byte copy of the bundled `workspace` tokens, held identical by
  a backend test; a bridge file binds the old Conductor variable names
  (`--paper`, `--ink`, `--pencil`, `--rule`, `--honey`, `--purple`, the shadow
  scale…) to them so every page keeps rendering while it moves over, with one
  accent, no gradient and no hover glow. Light/dark is now `data-scheme` on
  `<html>` (the user's choice or the OS preference) and a workspace's persona
  template is `data-theme`, so a theme never forces a scheme; the hand-written
  `dark` and `fantasia` stylesheets are gone. The theme catalog
  (`GET /v1/workspaces/themes`) offers the design system's templates,
  greenhouse (default), slate and studio; workspaces stored with `default`,
  `dark` or `fantasia` stay valid and render as greenhouse, greenhouse and
  slate. Bricolage Grotesque ships from the app's origin beside JetBrains
  Mono, and every font size below the 12px floor (23 in the stylesheet, 524
  inline) is raised to it.

- **The merge-queue bot quarantines a head that already failed inside the
  queue (#1438 review follow-up).** `scripts/check-enqueue-merge-queue.py`
  re-requested any policy-green PR head on every scan, including one the
  queue had just ejected, so with batched groups a bad head dragged each new
  group through a rebuild every 30 minutes. The controller now reads the
  recent merge-group run history (the workflow gains `actions: read`),
  attributes each failed entry to its own tree or to a failed entry ahead of
  it via the `gh-readonly-queue/develop/pr-N-<sha>` chain, and holds any head
  whose own entry failed after that head's `gates-ran` first went green. A
  new push or a human enqueue lifts the hold; an unreadable history refuses
  every admission. `scripts/check-required-checks.py` additionally pins
  `grouping_strategy=ALLGREEN`, and `measure-merge-latency.py` reports how
  many dequeued candidates were rebuilt behind another PR's failure.

- **HALF_OPEN circuit-breaker success is now caller-bound (#828).** `record_success()`
  closes a HALF_OPEN circuit only when called by the thread or asyncio task
  whose `allow_request()` call acquired the current exclusive probe lease;
  successes from other callers are ignored. A probe owner can call
  `release_probe()` to let another caller claim the probe.

- **Governance gates read content, not tokens (#385, #387, #391).** The
  release-consistency gate now requires meaningful categorized, issue-linked
  `## [Unreleased]` entries and refuses to publish an empty section at tag
  time; a new registry gate fails ADR/spec body status language that
  contradicts front matter (28 legacy body status lines are baselined and
  ratchet down); pytest runs with `--strict-markers` and CONTRIBUTING's
  marker table is validated against `pyproject.toml`. Operators must do the
  same in kind: placeholder-only Unreleased content fails, and unknown
  pytest markers fail collection.

- **Branch guidance is single-sourced and CI-checked (#381, #383).** README
  no longer recommends the gate-missing `feature/*` spelling; the accepted
  topic-branch prefixes live once in `.github/branch-protection.json` and
  the quality/security push triggers cover every documented prefix; the PR
  template names `develop` as the base and a new `pr-base` CI job fails
  mis-based PRs with the correction (`main` requires the `release` label).

- **README claims reconciled with code (#388).** Schedules execute (Partial,
  not TODO — Run admission, `max_runs`, and the #251 convergence limit stated);
  embedding schema (vector(1536) + HNSW) is stated separately from readiness
  (no production embedding client is constructed, so the column stays NULL);
  the matrix no longer claims scoped pgvector recall is live.

- **`derive_run_terminal_status`'s `work_owed` is now a required keyword
  argument (#1188).** The previous `work_owed: bool = False` default let a
  caller that forgot to pass it derive `COMPLETED` from an empty NodeRun
  collection, silently treating "no observations yet" as "there was never any
  work to observe." Both current production callers already passed it
  explicitly and are unaffected; a caller that omits it now gets a
  `TypeError` at the call site instead of a wrong terminal status at runtime.

### Fixed

- **Turing chat retention uses the canonical admitter window (#131).**
  The standalone Turing execution plane no longer keeps a private window
  that skipped every non-terminal Run and swept only when the next turn
  was admitted. Turns are tracked on `ChatRunAdmitter`: dispatch-pending,
  CREATED/QUEUED, and an in-lease Attempt are the shields, and the bound
  is re-applied when a turn terminalizes. Workspace-scoped admitters share
  one process-wide `max_retained` budget; more users do not multiply it.
  Tracking refuses foreign-Workspace and non-chat Runs.
- **Conductor batch inspection respects existing projection scope (#1036).**
  Canonical fallback applies only when no projection exists, keeping verdict-list
  visibility consistent with detail and stream admission for colliding run IDs.

- **Pending HITL discovery is fair instead of filtering after a bounded PAUSED
  prefix (#1109).** `GET /v1/hitl/pending` used to page the generic PAUSED
  listing and filter each page in memory, so `limit` bounded a PAUSED *prefix*
  rather than human work: a run of machine-only pauses longer than one
  request's inspection ceiling hid the human pause behind it from every
  request, each one rereading the same prefix and returning the same empty
  answer. The canonical continuation now carries a pause-kind projection
  (`has_hitl_pause`, maintained beside the deadline projection #1056 uses) on
  every backend — in-memory, SQLite, PostgreSQL (migration 059) — and the
  door pages `list_hitl_paused`, which reads it: human eligibility is decided
  by the store before any page is cut, so no prefix, however long, can stand
  between a person and their work. The projection is an index, not a second
  HITL queue: the durable pause entry stays the source of truth and every
  disclosed record is revalidated against it, with Workspace and Project
  scope still applied from canonical state before disclosure. Deadline-less
  human pauses — invisible to the deadline index — are discoverable, answered
  work leaves the projection on the next read, and repeated requests (and
  restarts) cannot make a pending item vanish by consuming a scan position.
  The Workspace Attention projection, which had duplicated the same
  filter-after-prefix walk against the route's private constants, now walks
  the same canonical `pending_hitl_records` contract. Workspace-wide
  discovery (no Project named) also survives a multi-tenant projection:
  `list_hitl_paused` reports its progress through the projection separately
  from the eligible items it returns (a `ScanPage`, as the due-index scan
  has done since #1098), so a page that assembles to nothing this caller can
  see — another tenant's rows, or a stale projected row — advances the walk
  past itself instead of reading as the end of human work, and a bounded
  walk that stops at its inspection ceiling reports capped, never exhausted.

- **A full Recent Runs page no longer waits on one serialized canonical Run
  read per row (#1333).** Conductor's Recent Runs list overlays canonical
  lifecycle truth through one batched, Workspace-scoped reader call, but the
  reader resolved the page's per-Run lookups with a sequential `await` per id:
  at the supported page cap of 100 and a durable PostgreSQL/SQLite store, one
  dashboard request still serialized up to 100 `get_run` round trips on an
  endpoint built to be polled. `ScopedRunReader.get_runs` now overlaps the
  page's independent lookups (bounded, 16 in flight) while keeping the scoped
  decisions exactly once per Workspace/Project, so the visible-Runs answer and
  its refusal semantics are unchanged; a page resolves in a few overlapping
  waves instead of one wait per row.

- **Chat admission compensation is conditional on the unchanged, unstarted Run (#338).**
  A QUEUED or RUNNING write that commits but loses its response is compensated
  before the existing retryable refusal, without dispatching the turn. The
  stranded-chat sweep now compares the Run snapshot and checks NodeRun absence
  atomically; a concurrent node creation defeats cancellation. SQLite guards
  the physical cancel, node insertion and lifecycle writes against the exact
  persisted parent snapshot, including when a sibling store commits on its
  shared connection. Validation refusals preserve sibling writes. This does not change
  admission liveness policy or recover historical NodeRuns with no Attempt.

- **Workspace Attention no longer 500s without a graph spine (#1049).** Standalone
  / e2e Conductor (no wired Container graph store) still returns Attention as a
  200 with `summary.hitl_unavailable: true` and any failed-Run projections; HITL
  pauses require the canonical spine and are omitted rather than crashing the
  page.

- **The live scheduler selects durable canonical due state (#46, #1199).**
  Configured Hive ticks now enumerate `ScheduleStore.due()` and re-read each
  definition under the existing route/manual-fire lock before admission.
  A stale selection cannot undo a concurrent edit or resurrect a deletion;
  the per-tick Hive insertion path is retired, while startup backfill and
  canonical route write-through remain. Selection failures still allow
  already-QUEUED Runs to reach the accounting consumer. Admission audits use
  the canonical definition and materialized Run template, rather than a
  drifted Hive projection. Real-tick tests cover no-fire due-cursor
  persistence, one occurrence/Attempt, queued recovery, cursor-crash restart,
  manual/tick serialization and SQLite/PostgreSQL parity. Enabled pending
  manual-fire markers remain selectable even with a future recurrence cursor,
  so lease-checked recovery retains its next-tick cadence without creating an
  extra Run; disabled-marker policy is unchanged. Immediate in-window recovery
  after a recurring cursor-write crash still preserves the same Run without
  crediting the dead winner's count, an existing core limitation under #46.

- **Mission detail does not name an agent the Run did not record (no linked issue: task detail must not name an agent a Run never had).** Hive mission
  rows are a queue, not a Run. Seeded missions and steps named `agent-1`, and
  the stub create path stored `assigned_agents` from the request, which the
  Missions page rendered as an assignment and offered an Assign Agent control
  for. List, detail, steps, status, and create now report no agent, the seed
  names none, and Assign Agent is disabled with that reason. This does not
  read a canonical Run agent; nothing is shown until a response does.

- **Schedules and MCP work from the keyboard alone (#370, partial).** The
  Schedules and MCP view tabs are now ARIA tabs (arrow keys, Home and End); a
  schedule's enable toggle is a labelled switch, so a keyboard user can enable
  or disable a schedule; cron presets are toggle buttons; and an MCP server
  expands through a disclosure button, with its remove button a separate
  control. For pointer users, an MCP server now expands or collapses only
  from its header row, not from its details area or the card's padding.

- **The Agent's dashboard-widget edit no longer overwrites a concurrent UI save (#1048).**
  `create_dashboard_widget` now saves against the revision it read; on a conflict it
  re-reads and re-applies the insertion once (via the pure
  `dashboard_layouts.with_widget`), and on a second conflict reports `created: false`
  instead of erasing the `PUT /v1/dashboard/layout` that landed in between. Partial: the rest
  of #1048 (Workspace-scoped Home, pinned regions, projections) remains.

- **Turing's synchronous bridge no longer blocks the event loop (#397).**
  The provider bridge used to answer event-loop callers by blocking on an
  unbounded `Future.result()`, so one stuck LLM call froze every coroutine on
  that loop. Sync callers now run through a dedicated thread/loop boundary
  (`SyncLoopRunner`) with a bounded timeout (default 120s, configurable via
  `TuringProviderBridge(sync_timeout_seconds=...)`), cancellation propagation
  on timeout/shutdown, and rejection of reentrant calls from the boundary's
  own loop; `TuringProviderBridge.close()` cancels outstanding work. The
  production async paths (chat session, producers) now await the
  `acomplete` seam, so the owning loop keeps progressing during model calls.

- **The Run purge's dependent-reference inventory names every `run_id` table
  (#1175, partial).** `maistro.runs.retention_scope` now records a policy for
  `capability_invocations`, `capability_approvals` and `task_idempotency`
  (preserved as receipt history; `task_idempotency`'s replay window is swept
  by the claim-driven purge below, #325/#1577) and
  for `durable_graph_runs` (not reached by the canonical purge; retention
  still undecided), and exports the inventory as `RUN_REFERENCING_TABLES`. A
  new test scans the Alembic chains (including loop-built `add_column`),
  `.sql` migrations, runtime DDL and ORM models for tables with a `run_id`
  column and fails on any the inventory omits. The
  `PurgeOutcome` docstring no longer claims the purge deletes
  `durable_graph_runs`, and the inventory no longer claims event or
  occurrence-claim counts the purge does not produce.

- **Both shipped DAG Run controls are now proven to admit exactly one
  canonical Run per request (#736, partial).** A new behavioral test counts
  canonical Runs whose `provenance.admission_source == "hive_legacy_dag"` and
  `legacy_dag_id` matches the requested DAG, before and after one `POST
  /v1/dags/{id}/run` and one WS `/v1/ws/dags/{id}/run` in a real Workspace,
  and asserts each request admits exactly one new canonical Run whose id
  equals the response's `run_id` and the `DagRunStore` projection's
  `canonical_run_id`. Test-only; no production behavior changed. The
  WAITING/PAUSED projection half of #736's "cannot be contradicted"
  criterion (`finished_at` stamped irreversibly on `waiting`, shared with
  #1036) remains open.

- **A streamed `/v1/chat/completions` turn no longer cancels a Run left open
  for recovery (#1108, partial).** When the model answered but the Attempt
  could not be recorded (`ChatDispatchUnrecorded`), `Container.route_request`
  deliberately leaves the Run RUNNING for `recover_abandoned_attempts` /
  `AttemptLifecycleReconciler`; the SSE stream's abandoned-Run cleanup then
  overwrote it as CANCELLED ("stream abandoned") even though the answer had
  streamed. The cleanup now steps aside only when an Attempt under the Run is
  still live or COMPLETED — the two shapes `ChatDispatchUnrecorded` leaves for
  recovery — and still cancels a Run abandoned before dispatch or one whose
  own close failed over a failed/refused turn.

- **The Conductor task websocket no longer blocks the event loop on its
  ownership check (#1180, partial).** `EngineService.iter_task_events` ran its
  ownership check through `MaistroServerTaskBackend.get`, a synchronous
  `httpx.Client` GET (30s timeout) on the loop thread, so one slow
  maistro-server response stalled every coroutine in the worker. The
  `TaskBackend` port gains `async get_async`, which the stream now awaits over
  the pooled async client, so a stalled probe no longer pins the loop and
  cancelling the stream takes effect immediately. The async
  `DELETE /v1/missions/{id}` cancel path probes ownership through `get_async`
  too — it ran the same sync `get` on the loop. The remaining synchronous
  `get`/`list_tasks` (threadpool routes only) reuse one owned,
  outbound-guarded client closed by `stop()` instead of building one per call.

- **`/v1/schedules` writes the canonical Schedule definition first (#1199,
  partial).** With a configured Container, create, update and delete now
  write the canonical `ScheduleStore` before the Hive row, which becomes a
  projection. Disabling a schedule disables its canonical row, and a cron or
  timezone change clears `next_due_at` while `runs_so_far` and `last_run_id`
  stay. Deleting a schedule (or clearing its template) removes the canonical
  row, so `due()` no longer returns an orphaned enabled row. A Container
  without a schedule or project store returns 503 and writes nothing; a
  definition the canonical model refuses (such as an unreadable cron) returns
  422; a create whose Hive write then fails deletes the canonical row it had
  already committed rather than leaving an orphan no route can reach. On
  startup the scheduler runs a one-shot backfill that puts every Hive row the
  canonical store is missing *or* whose definition has drifted from it (the
  residual case the old lazy tick could leave — enabled canonically, disabled
  in Hive, from before these routes existed to sync it) — `ScheduleStore.put`
  keeps the recorded cursors either way, so reconciling never rewinds them.
  A tick — and now a manual fire too — re-reads the row under the same
  per-schedule lock the routes hold, so a snapshot taken before an edit or
  delete cannot re-enable, resurrect, or admit a Run for a schedule already
  gone; that lock's process-global dict releases each schedule's entry once
  idle rather than growing with create/delete churn. Standalone mode (no
  Container) is unchanged. The tick still enumerates `stores.schedules`;
  moving it onto `ScheduleStore.due()` is the rest of #1199.

- **Run retention throttles and reports backlog per Workspace
  ([#1175](https://github.com/Agent-StrongHold/Project-mAIstro/issues/1175)).**
  `RunRetentionSweeper` used to keep one last-sweep time for all Workspaces.
  The Turing plane shares one sweeper across every per-user Workspace, so a
  busy Workspace used up the interval and a quiet Workspace's expired Runs
  were almost never swept. The sweeper now keeps a last-sweep time per
  scope, in an LRU-bounded map, and still runs only one sweep at a time.
  `maistro_retention_backlog_remaining{mode}` now counts the scopes whose
  last completed sweep left a backlog. Before, the last sweep to finish
  overwrote the value, so one Workspace draining hid another's backlog. A
  failed sweep leaves the count unchanged. The label is still the mode,
  never a Workspace id (#818).

- **Agent builder, intent routing and RSI Stop work from the keyboard (#370,
  partial).** The Agents builder's strategy cards are a named radio group of
  native radio inputs (arrow keys change the strategy; each is named by its
  strategy and described by its summary). The Intent Map's click-only agent
  cell is now an "Edit routing for <intent>" disclosure button that reveals
  the agent select; Escape collapses it and returns focus to the button (the
  Intent Map is still client-side only and not persisted). On
  the RSI page the Stop control for a running run was a `<span>` nested inside
  the run row's `<button>`, so it could not be reached by keyboard; it is now
  a sibling "Stop run <id>" button (same `POST /v1/rsi/runs/{id}/stop`), and
  the row is a `<button aria-pressed>`. A Playwright journey drives all three
  with keys only and runs axe on `main` (color-contrast excluded).

- **Expired task idempotency claims are now purged (#325, partial).**
  `purge_expired` existed on every `task_idempotency` backend, but nothing in
  production called it, so every `POST /tasks` left a row behind forever. The
  claim path shared by all three backends now runs the purge itself, just
  before claiming. It runs at most once every 300 s per store (monotonic
  clock; the first run comes one interval after the store is built), deletes
  at most 500 rows per run, and never waits for a purge already running. A run
  that deletes a full 500 rows means a backlog, so the next claim purges again
  without waiting. A failed purge is logged and counted in
  `maistro_task_idempotency_purge_failures_total`; it never fails the
  admission. The PostgreSQL purge now re-checks `expires_at` on each
  row it deletes, so a claim another replica just renewed survives. A
  PostgreSQL test covers that race. The retention inventory lists
  `task_idempotency` as `ttl_purge`.

- **`agent.synth_dag` fails its NodeRun when it runs no work (#1193).**
  The node now raises `SynthDagFailed`, so its canonical NodeRun ends FAILED
  with the reason recorded (`SynthDagFailed: ...`) and the parent Run fails,
  when the recursion depth cap is hit, shape review does not approve, the
  synthesized config cannot be dispatched (unregistered, disallowed or
  duplicated kinds, an unusable entry, no Workspace/Project scope), or the
  child Run ends FAILED, CANCELLED or TIMED_OUT — the last naming the child
  Run. It used to complete with `success=False` (or, for an undispatchable
  config, `success=True` and "not executed") inside its output, letting the
  parent Run report success for work that never happened. A child that
  COMPLETED, or is parked WAITING/PAUSED, still completes the node. A failed
  node whose child was dispatched still spends its recursion level, so a
  `max_attempts` retry or a `continue_on_failure` successor starts one level
  deeper rather than spawning again at the same depth. Note the stricter
  outcome for production-composed nodes: with no governed permission source
  wired, the #1165 fail-closed Sentinel never approves a shape, so a Run
  containing `agent.synth_dag` now fails rather than completing with a
  refusal inside its output.

- **Canvas job leases are fenced per claim, and stalled or cancelled jobs
  settle correctly (#735, follow-up to PR #1535).** A worker's completion write
  and lease heartbeat are now fenced on the claim's attempt number, not just
  the worker id. Before, every instance defaulted to `canvas-worker-1`, so a
  stale call could overwrite a newer claim of the same job. Completion and
  reaper writes are now a compare-and-set on `running`, so a user
  cancellation that lands mid-call or during failure reconciliation is no
  longer overwritten as `done`/`failed`. A fenced write against another org's
  job reports "not found", not "lease lost", so it no longer reveals that the
  job exists. Lease expiry is reported as
  `Generation failed: canvas worker lease expired before the job completed.`
  instead of a generic provider error. A claimed job is bounded by the new
  `max_execution_seconds` (default 1800, on `CanvasJobRunner`,
  `build_canvas_runtime` and `build_canvas_router`, and as
  `execution_timeout_s` on `CanvasExecutor`). The canonical runtime enforces
  it as a retryable timeout, not a user cancellation, and lease renewal stops
  once it passes. The shutdown handler no longer waits indefinitely on a
  runner task that ignores cancellation. Admission recovery and
  `claim_next_pending` enforce `max_attempts`, so a job whose worker keeps
  dying before its first stage can no longer run past its retry limit. An
  over-budget `pending` receipt is reaped and failed through canonical
  reconciliation. Recovery writes are a compare-and-set on the state they
  read, and a job's attempt counter never moves backwards.

- **The Reactor persists through the Conductor's one State writer and
  configured state database (#1135, #1178).** `maistro.reactor.Reactor` now takes the Foundation's `State`
  (`state=`): `state_submit` goes through `State.submit`, `state_query`
  through `State.open_reader`, and `reactor_log` is created by the
  `reactor_log_001` State migration. Hive's Foundation passes its State
  (built from `CONDUCTOR_STATE_DB`) instead of hard-coding
  `data_dir/state.db`, so the Reactor no longer opens a second raw SQLite
  writer or writes to a different file than the rest of the Conductor.
  `state_db_path=` is deprecated and refused alongside `state=`.
  `state_submit` is now fire-and-forget like `State.submit` (a failing write
  is logged by the writer, not raised into the handler, and is visible to
  `state_query` once committed). Deployments that set a non-default
  `CONDUCTOR_STATE_DB` previously left `reactor_log` rows in a separate
  `data_dir/state.db`; those rows are not migrated.

- **develop CI is green again: MinIO without registry auth, and the
  credential-authority self-checks judge against a real base.** MinIO archived
  its community server, so `quay.io/minio/minio` now answers 401 and dl.min.io
  answers 410 for every release binary; the `object storage (MinIO)` and
  `coverage (MinIO)` jobs now build the same pinned
  `RELEASE.2025-04-22T22-12-26Z` from source through the Go module proxy
  (checksum-verified against sum.golang.org, no secret) and run the binary on
  the runner. Separately, the three `tests/test_credential_authority.py`
  checks that audit the real repository (#1470) did not request the
  `real_repository_ratchet_base` fixture, so on every push to `develop` their
  baseline resolved to HEAD and `SelfReferentialBaseline` failed them (and the
  quality coverage gate that reruns the suite). They now opt in like the other
  shipped-state gate self-checks and compare against the revision the push
  replaces.

- **The DAG Builder's Run socket now matches `POST /v1/dags/{id}/run`
  (#766).**
  A run started over `/v1/ws/dags/{id}/run` now records the same Recent Runs
  (`DagRunStore`) projection as the HTTP route, keyed by the canonical `run_id`.
  The projection is written as soon as the Run settles, so it is recorded even
  if the client disconnects mid-stream. Like HTTP, the socket runs in
  `interactive` mode and writes a `dag_run` audit entry. A failure that is not
  a Run outcome now shows only `<ExcType>: execution failed; see server logs`,
  never the raw exception message, and the traceback goes to the server log.
  The shipped-surface ledger now lists the socket as `canonical` instead of
  `unresolved`.

- **A Graph Run stranded RUNNING by a crash between its continuation write and
  the canonical mirror is now settled or resumed (#1151).** The persistence
  reconcile that starts every due and queued tick now repairs a RUNNING Run
  whose continuation is already COMPLETED, FAILED or (non-HITL) CANCELLED. A
  COMPLETED Run carries the completed NodeRun's result; a FAILED or CANCELLED
  one states that its original error was not persisted rather than passing a
  NodeRun's error off as the Run's cause. It acts only once the Run's spine has
  been quiet and the same terminal continuation version has been observed for
  60 seconds, so a walker between its two writes is never mistaken for a
  crash. A continuation still QUEUED under a RUNNING Run whose resume claim has
  elapsed (judged at the tick's own evaluation time) is rewritten to mirror
  RUNNING, so the due tick resumes it; a live claim is left alone. Canonical RUNNING Runs are
  swept with a cursor that advances across ticks, so a stranded Run behind any
  number of other RUNNING Runs is reached in a bounded number of ticks.

- **Hive now ticks the Container's canonical recovery seams (#62).**
  `recover_abandoned_attempts`, `recover_stranded_chat_admissions` and
  `resume_parked_runs` are operator-scheduled (ADR-019) and had no production
  caller, so an Attempt whose worker died stayed RUNNING forever, a chat Run
  stranded before its first NodeRun was never compensated, and an elapsed
  `RESUME_ON_ELAPSED` pause never woke. A new `services/canonical_recovery.py`
  cadence (ticks at least 10s apart), started and stopped with the engine
  beside the legacy DAG recovery cadence, ticks all three; one failing half is
  logged without silencing the others, and shutdown drains the half in flight
  rather than cancelling a resume mid-node. A reclaimed Attempt parks its Run
  WAITING for a retry decision; nothing retries it automatically yet.

- **Scheduled multi-node registered DAGs are recovered and woken by Hive's
  recovery cadence (#837).**
  A configured Hive admits schedule fires through `ScheduleRunAdmitter`, and
  the schedule consumer executes only single-node Runs, leaving multi-node
  ones to the durable Graph traversal -- which nothing performed, so a
  scheduled multi-node DAG stayed QUEUED; one parked on an elapsed timer or
  answered after a HITL pause was never picked up again either. New
  `services/registered_dag_recovery.py` hands exactly those Runs (schedule
  source; no executor or `durable_graph`; multi-node and without configured
  `schedule_inputs` for the QUEUED half) to the canonical
  `recover_queued_graph_runs` / `resume_due_graph_runs` seams with the
  admitting path's node resolver, each half on its own held scan
  continuation, and `dag_recovery` runs both with per-half isolation.

- **The DAG Builder's Run button reports the canonical Run truthfully
  (#53).**
  The execution log now shows the canonical `run_id` the run socket already
  sends, with a link that opens that Run in DAG Runs (`/dag-runs?run=<id>`).
  A `waiting`/`paused` Run shows as parked, with its unfinished nodes not
  reported as FAIL, rather than "Connection closed"; `cancelled` and `timed_out` show as
  non-success terminal states; a canonical `failed` frame reads "Failed"
  instead of a bare "Error". "Connection closed" now appears only when the
  socket closes before any terminal or parked frame. Presentation only: no
  backend or lifecycle change.

- **Evolve canonical Runs now record their durable execution owner at
  admission (#51).** `run_canonical_evolution_cycle()` admitted its Run via
  `RunStore.create_run()` without the standard `executor: "durable_graph"`
  provenance marker every other canonical adapter (`canonical_dag_runner.py`,
  `dag_agents.py`) stamps at admission, then passed the same un-marked
  `provenance` dict to `run_durable_graph()` expecting it to backfill the
  marker — but that function only applies its `provenance` argument when it
  creates a brand-new Run itself (`run_store=None`); against a canonical
  `run_store` it adopts the already-admitted Run as-is and silently ignores
  the argument. Every Evolve Run therefore permanently lacked the marker,
  making its executor unidentifiable to audit/history consumers inspecting
  Run provenance. Fixed by setting `"executor": "durable_graph"` directly in
  the provenance dict built before admission, matching the existing
  convention.

- **`ScheduleRunAdmitter` no longer breaks a downstream `ScheduleStore` that
  predates crash-recovery credit (#1533).** `record_fire` grew a `recovered`
  keyword argument, with a default, when `Schedule.recovered_occurrences`
  recovery landed (#1059) -- but the admitter named it on every call
  regardless of whether there was anything to credit, so an external
  `ScheduleStore` implementation using the previously valid
  `record_fire(self, schedule_id, *, fired_at, run_id, next_due_at,
  fires=None, disable=False)` signature raised `TypeError: unexpected
  keyword argument 'recovered'` on every ordinary recurring fire after
  upgrading, not merely a recovering one. `recovered=` is now passed only
  when the set is non-empty, which keeps the common, no-recovery case
  working unchanged against an older store; a genuinely recovered claim
  still names it, and a store that cannot accept it still fails loudly
  rather than silently losing the credit. `maistro-core`'s own
  implementations (the protocol, `InMemoryScheduleStore`,
  `SqliteScheduleStore`, `PgScheduleStore`) already accept the keyword and
  are unaffected.

- **Builders' canonical pipeline executor no longer disagrees with legacy
  gate/revision, step-budget, and failure-reporting semantics (#1067).** A
  post-merge audit of #734/#744 found 4 parity defects in
  `CanonicalGraphPipelineExecutor`, two of which could silently mark a Run
  `COMPLETED` while a gate was still failing or dropping a same-wave
  sibling's stale output into a revised stage's input: (1) a same-wave gate
  revision now invalidates its stale descendants only after the whole ready
  frontier settles, instead of racing a slower sibling's own commit inside
  the failing node's coroutine; (2) a gated stage with no `revise_target`
  already re-offered itself correctly (fixed on `develop` before this audit
  landed); (3) the durable walk's step bound is now derived from Builders'
  own admitted pipeline size and iteration budget instead of inheriting an
  unrelated generic 256-step ceiling that could fail a large valid pipeline;
  (4) two stages failing in the same concurrent wave now project one
  consistent authoritative failed stage and error, derived from canonical's
  own selected failure, instead of a reversed `NodeRun` scan paired with a
  separately racing shared error variable. A follow-up review found three
  correctness gaps in that same fix before merge: the revision ledger's
  `flush()` was applied once per *stage dispatch* rather than once per
  *frontier*, so a fast/immediate dispatcher could still fail a genuine
  wave-mate out of its own admitted wave (the flush now runs from the
  canonical node resolver, which only ever fires once per frontier, strictly
  after the previous frontier's whole dispatch batch has returned); the
  transient "stale guard" skip marker was not cleared before a stage's real
  redispatch, so a stage that failed for real after an earlier stale defer
  was misreported `SKIPPED` instead of `FAILED` (now cleared as soon as the
  stale guard is passed, before any real work is attempted); and the derived
  step bound assumed a skip-only frontier happens at most once per graph
  node for the whole run, undercounting a revision that repeatedly replays
  an already-skipped node's frontier (now scales the free-frontier
  allowance by graph size per real dispatch, not by a flat one-per-node
  total).

- **Every ADR body status line now agrees with its front matter, and the
  body-status ratchet is empty (no linked issue: completes the `#387` cleanup
  begun in the entry below).** The 28 legacy contradictions `#387` banked are
  corrected rather than carried: 25 ADRs whose body said `Proposed` while
  front matter said `Accepted`, 2 saying `Proposed` against `Deferred`, and
  `ADR-001` saying `Accepted` against `Superseded` on a document whose own
  banner already pointed at `ADR-095`. Readers of those 28 were being told a
  weaker status than the lifecycle machine, the AC ladder and the citation
  gate all act on. `quality/adr-status-language-baseline.json` is now `[]`, so
  the gate has nothing left to tolerate and any contradiction it reports is
  new by construction; refilling it is an expansion needing a landed grant
  (`#534`). Two tests that sourced their fixture from the ledger being
  non-empty now introduce and bank their own contradiction, so a clean corpus
  no longer fails the suite that guards it.

- **The body/front-matter status gate no longer exempts documents by the shape
  of their status line (no linked issue: found while fixing the order-dependent
  tests in `tests/test_check_adr_status_language.py`).** `#387`'s category-1
  check matched only a bare `**Status:** X` line, so the 3 ADRs and 20 specs
  that write the same declaration as a Markdown list item (`- **Status:** X`)
  were outside the check entirely -- the form of the line, not its content,
  decided whether a contradiction was visible. It also read only the first word
  of the value, which reported `AC` against a front matter saying `AC Defined`.
  Both forms are now read and the whole value is compared, which surfaced 19
  specs whose body said `Active` while their canonical front matter said
  `AC Defined`; those bodies are corrected to the front-matter value rather
  than banked, so the baseline stays at the 28 legacy entries `#387` recorded.

- **The stranded chat-admission sweep survives a vanished Run (#338).** Two
  defects in the recovery tick #1280 shipped, both found by review after it
  was already queued for merge. `list_node_runs()` raises
  `RunNotFound` on all three stores, and `RunNotFound` is a `KeyError` that
  neither `except` arm caught -- so a Run terminalized by another worker and
  deleted by the chat retention sweeper before this tick's own lookup aborted
  the whole sweep, leaving every later stranded Run uncompensated until the
  next tick hit the same Run. It is now skipped as the settled race it is. The
  scan also asked only for `RunStatus.RUNNING` and rejected foreign Runs
  per-candidate, so an operator whose RUNNING set is mostly scheduled work paid
  for hydrating all of them every tick; it now passes `admission_source` into
  the query, which both SQL backends push down. The per-candidate source check
  stays as defense in depth.

- **Ratchet bases resolve for rebased topic pushes (no linked issue: CI infra).**
  Restores the #727/#534 base rule in three workflows that had drifted off it.
  `quality.yml`'s coverage gate, `ci.yml`'s root suite and
  `vulture-ratchet.yml` named
  `RATCHET_BASE_REV` themselves and fell through to `github.event.before` for
  *every* push. That is right only for a protected branch, which really does
  replace that revision; on a topic branch `before` is the branch's own
  previous tip, and any rebase orphans it — unreachable from every ref, so
  `fetch-depth: 0` (which fetches refs, not orphans) cannot supply it. The
  ratchet then refused with "base revision could not be resolved" and the
  candidate went red on base provenance while its pull-request run passed on
  byte-identical content; a re-run could not clear it, because `before` is
  fixed in the stored event payload. All three now use the integration base
  for topic pushes, matching the two sibling declarations that were already
  correct and what `ratchet_provenance._push_event_base` computes when no base
  is named. A new test pins the shape of every declaration so the two
  behaviours cannot drift apart again.

- **The Simple/Power toggle is removed rather than left silently inert
  (#1409, #1411, #1410).** It promised "Power Mode (DAGs, prompts, topology)" but
  changed nothing observable: `AppShell.tsx`'s navigation never branched on
  it, only `localStorage` did. `ModeToggle`, `ModeProvider` and the
  `hive_ui_mode` key are gone; a browser that stored the key before this
  shipped still gets it swept on sign-out. Persona-driven surface
  configuration — the feature the control was standing in for — is deferred,
  not withdrawn: ADR-081226-e626 gains an amendment recording the removal
  and why, and disambiguating "mode" from the two senses that remain
  (light/dark appearance, `workspace_mode.py`'s authorization sense).
  `tests/e2e/workspace-toolbar.spec.ts` covers it; against the unfixed
  build the drawer still shows the retired control.

- **The shell paints its chrome before the auth chain resolves, and the
  setup-status and whoami probes fire together instead of one after the
  other (#1408).** The Conductor used to await `/v1/setup/status`, then
  `/v1/auth/whoami`, showing a plain "loading hive..." sentence for both
  round trips; whoami's answer never depended on setup's, so the second
  wait bought nothing. Both requests now fire together, and the
  placeholder is the real shell's sidebar-plus-content grid rather than a
  sentence. A fresh, unconfigured instance no longer waits on whoami at
  all before showing the setup wizard — only setup-status's own response
  gates it, so a whoami that is slow or never settles can't strand a new
  operator on the skeleton (caught in review before merge). `tests/e2e/app-shell-loading.spec.ts`
  holds `setup/status` open to prove whoami is requested while it is
  still pending, that the skeleton renders meanwhile, and that a hung
  whoami doesn't block the setup wizard on a fresh instance; each
  assertion fails against the unfixed build.

- **The Jira draft modal's fields answer to their visible labels, and a
  required clarifying question announces as required (#1406).** Every
  clarifying-question and edit-step field rendered its `<label>` as a
  sibling of its `<input>`/`<textarea>`, with no `htmlFor`/`id` pairing, so
  the computed accessible name was empty and a screen reader announced an
  unlabelled textbox. A required clarifying question's `*` was a plain
  visual character with no `aria-required`. The label now wraps its
  control — the same implicit-association pattern `PersonaWizard.tsx`
  already used — and a required clarifying question carries
  `aria-required="true"`. `tests/e2e/work-item-draft-labels.spec.ts`
  covers both steps by accessible role and name; against the unfixed
  build the first assertion fails.

- **The Dashboard's template picker shows a real loading skeleton, not an
  invisible div (#1421).** `TemplatePicker.tsx` rendered
  `<div className="skeleton skeleton-card" />` while its
  `/v1/dashboard/demos` fetch was in flight, but neither `.skeleton` nor
  `.skeleton-card` had a matching CSS rule anywhere in the stylesheet — the
  element existed with no size and no background. Both classes now resolve
  to real rules, reusing the pulse animation the app-shell skeleton
  (`#1408`) already defined. `tests/e2e/template-picker-skeleton.spec.ts`
  slows the fetch and asserts the skeleton has a non-zero bounding box;
  against the unfixed build it times out as hidden.

- **Infinite pulse/spin/bounce animations respect
  `prefers-reduced-motion`, and the shared switch control announces a name
  (#1415, #1414).** Only the skeleton pulse (`#1408`) was guarded; the
  dashboard status dot's `status-pulse` (2.2s), the chat typing
  indicator's `bounce` (1.4s), and a running tool step's `loading-spin`
  (1s) all looped forever regardless of the OS motion setting. All three
  now sit in the same guarded block as the skeleton pulse.
  `tests/e2e/dashboard-reduced-motion.spec.ts` asserts the status dot's
  computed `animation-name` is `none` under a reduced-motion preference
  and `status-pulse` without one; against the unfixed build the first
  assertion fails. Also: `shared.tsx`'s `Toggle`'s `role="switch"` button
  had no accessible name — its label text was a sibling, not associated —
  so it now also carries `aria-label`; `Toggle` has no current consumer in
  the frontend (confirmed via full git history search), so this is a
  source-only fix with no reachable regression test, the same shape as
  `#1413`.

- **Routed pages are code-split instead of riding along in one bundle
  (#1435).** The 24 pages behind `AppShell`'s routes were all statically
  imported into `App.tsx`, so the production build warned on a ~600kB
  chunk and every page paid for every other page's JS regardless of which
  one it rendered. Each is now `React.lazy`-loaded behind a `Suspense`
  boundary reusing the app-shell skeleton (`#1408`) as its fallback; the
  main chunk drops to ~300kB and the build no longer warns. `Setup` and
  `Login` stay eager — one of them is on the critical path for every
  session's first paint. `tests/e2e/route-code-splitting.spec.ts` asserts
  a cold load of `/dashboard` fetches only the Dashboard route's chunk,
  not an unvisited route's; against the unfixed build the first assertion
  fails, since no per-route chunk exists at all.

- **API failures surface as human copy with a recovery hint, not raw
  transport strings (#1436).** The shared request helper
  (`lib/api.ts`) threw `` `${path}: ${detail}` ``, falling back to the
  bare status code (e.g. `500`) when the backend gave no `detail` —
  shown verbatim in toasts and inline errors across the app (an observed
  case: `/v1/workspaces/…/members: Permission 'workspaces.write'
  required...`). The thrown message is now the backend's `detail` alone
  when present (already human copy in this API), or one of a small set
  of status-family sentences with a recovery hint otherwise; the raw
  path/status still travel on the new `ApiError`'s `.path`/`.status` for
  developer diagnostics, not in the primary message. Three call sites
  that bypass the shared helper with their own `fetch()` (`Setup.tsx`,
  `Chat.tsx`'s stream, `LlmProviders.tsx`) reuse the same fallback
  sentences; two others (`KnowledgeBase.tsx`, `Dashboard.tsx`'s
  assistant) already discarded the raw error before display and needed
  no change. `tests/e2e/api-error-copy.spec.ts` mocks a 500 with no
  `detail` and asserts the toast contains neither the route nor a bare
  status number; against the unfixed build it fails on exactly that
  assertion.

- **The shared API client times out and recovers, instead of leaving a
  hung request's spinner up forever (#1423).** `lib/api.ts`'s `request()`
  wrapped `fetch` with no timeout or `AbortController`; only Chat's own
  streaming fetch and the dashboard assistant widget guarded against a
  hung request, so the other ~28 pages that go through the shared client
  did not. It now aborts after 30s, and — same class of bug as #1436 —
  any transport-level failure (the abort, a dropped connection, offline,
  CORS) is wrapped in the same human, retryable `ApiError` a bad HTTP
  status gets, rather than surfacing as a raw `TypeError: Failed to
  fetch` or `AbortError`. `tests/e2e/api-timeout.spec.ts` drives the
  same try/catch/wrapping code the timeout path shares via
  `route.abort()` (fast and deterministic — the real 30s budget isn't
  practical to wait out inside this suite's own CI time limit) and
  asserts the shown message has no raw error name; against the unfixed
  build it fails on exactly that assertion.

- **Toggling a schedule or editing a memory entry no longer costs two
  round trips (#1422).** `Schedules.tsx` and `Memory.tsx` followed every
  create/update/toggle/delete with a GET of the entire collection, the
  same pattern `WorkspaceContext.tsx`'s archive/delete already fixed for
  workspaces. Both pages now patch the changed record into local state
  from the mutation's own response instead. `tests/e2e/optimistic-mutations.spec.ts`
  asserts no collection GET follows a toggle, create, or delete; against
  the unfixed build both specs fail on exactly that assertion.

- **Memory entry delete and update are optimistic, with rollback (#1422,
  partial).** Beyond the single-request fix above, `Memory.tsx`'s
  `deleteEntry` and `updateEntry` still awaited the DELETE/PUT before
  touching local state at all, so the row or edit only appeared after the
  round trip. Both now apply the change (row removal, or the edited fields
  merged into the entry and `sel`) to local state immediately, reconcile
  with the server's response on success, and revert to the pre-mutation
  state on failure. New cases in `tests/e2e/optimistic-mutations.spec.ts`
  hold the DELETE/PUT via `page.route`, assert the UI already reflects the
  change while the request is in flight, then fail it with a 500 and assert
  the rollback; both fail against the unfixed code. Both rollbacks are also
  race-safe: a failed delete restores `sel` only if nothing else was
  selected in the meantime, and a failed update's `entries`/`sel` write (and
  reopening the edit form so the attempted edit isn't lost) is guarded by
  object identity against the exact optimistic snapshot it made, so a
  request that resolves after a newer edit or delete of the same entry
  can't clobber the newer state. Two more e2e cases cover those races. The
  same gap remains open for `Schedules.tsx` `toggleSchedule` and
  `WorkspaceContext.tsx` `archiveWorkspace`.

- **The workspace toolbar explains a first run, truncates long names, shows
  personas by name and tagline, and forgets an account on sign-out (#1426,
  #1431, #1424, #1437, #1418, #1433).** A zero-workspace account now sees a
  one-line explanation of what a workspace is and a "Create workspace"
  action instead of a bare "+". The tab strip holds only tabs and scrolls
  sideways in one row; a long name truncates with an ellipsis and keeps its
  full text in the tooltip, so the toolbar no longer stacks into a column at
  phone width. The create form is a panel below the "+" whose persona picker
  is a radio group showing each persona's name and tagline. The four
  per-account localStorage keys (active workspace, appearance, UI mode,
  onboarding) are stamped with the signed-in user, cleared when a different
  account signs in, cleared on sign-out, and listed with their values on the
  Profile page beside a "Clear browser state" button.
  `tests/e2e/workspace-toolbar.spec.ts` covers each in a real browser.

- **A Workspace and its Root Project are created and deleted in one
  transaction (#1121).** The durable Workspace stores wrote the Workspace row
  and its owner membership, committed, and only then asked the Project store
  for the Root Project on a second connection, with an in-process compensator
  covering an exception between the two and nothing covering a crash there;
  `delete` was the same in reverse. A process that died between the halves
  left a Workspace with no Root Project -- which `root_for_workspace()` treats
  as impossible, so every Run filed to it failed -- or a Project tree with no
  Workspace to reach it by. The PostgreSQL and SQLite Project scope stores now
  expose `TransactionalProjectScopeStore` (`transaction()`, `create_root_in`,
  `purge_workspace_in`), and the Workspace store on the same pool or
  connection issues all of its rows and the Root Project inside that one
  transaction, so either all of it commits or none of it does. On SQLite the
  Workspace store also takes the scope store's write lock rather than one of
  its own, since two locks over one connection is how "cannot start a
  transaction within a transaction" arises. No root is invented lazily on
  read: `root_for_workspace()` stays a true invariant because creation is
  atomic. The conformance suite injects a failure at each seam and reads a
  fresh store back on all three backends.

- **Workspace mutations confirm, ask before they destroy, and cost one
  request (#1407, #1429, #1428, #1430, #1434).** Creating, archiving,
  deleting a workspace, inviting or removing a member and saving tool
  bindings each raise a success toast. Archive takes the same two steps as
  Delete instead of one unconfirmed click. Archived workspaces are listed
  behind an "Archived (n)" disclosure at the end of the tab strip with a
  Restore for each, since the backend has always accepted `PATCH {active:
  true}`. The Tools panel tracks unsaved edits (a badge on the toggle and in
  the panel, Save disabled when clean) and asks before a close would discard
  them. The workspace provider patches the changed record into local state
  after an archive or delete rather than refetching the whole list.
  `tests/e2e/workspace-lifecycle.spec.ts` walks each as the admin account
  and counts the requests.

- **Workspace status messages announce, and wizard fields are named by their
  visible labels (#1405, #1416).** The Conductor's toast container is now a
  polite live region and the error regions of the workspace tab bar, Share
  panel, Tools panel and persona wizard are alerts, so a refused invite or a
  failed save is announced to a screen reader instead of appearing silently
  (WCAG 4.1.3). The draft modal's loading text is a status message. The
  persona wizard's "Persona id" and "Workspace nav sections" fields dropped
  the shorter `aria-label` that overrode their visible labels, so a
  voice-control user can target them by the words on screen (WCAG 2.5.3).
  `tests/e2e/workspace-a11y.spec.ts` asks the accessibility tree for each.

- **Workspace-scoped pages wait for the workspace to resolve (#1427).** On a
  first-ever session the Conductor's Jira drafts, Agents and Missions pages
  fired their workspace-scoped requests before `GET /v1/workspaces` had
  returned, so `/v1/work-items?workspace_id=` went out with an empty id, was
  refused, flashed an error, and was sent again a moment later. The pages now
  wait for the workspace provider's `ready` flag and a resolved id; with no
  workspace at all the drafts page says so instead of erroring, the draft
  modal refuses to suggest, and the guidance thread asks for a workspace
  first. `tests/e2e/workspace-scope.spec.ts` records every request the three
  pages make and fails on one that names a workspace and leaves it blank.

- **Merge-queue builds retain both required PostgreSQL checks (no linked issue:
  observed queue timeout).** The PostgreSQL 17/18 matrix now runs after the
  workflow scope check regardless of path scope. GitHub evaluates a job-level
  condition before expanding its matrix, so skipping it produced one literal
  matrix-name check instead of `postgres (pg17)` and `postgres (pg18)`; the queue
  waited for those missing contexts even though reported checks were green.
  Both real database suites, required check names, and merge rules are unchanged.
  Queue builds for unrelated paths now also run the two PostgreSQL jobs.

- **`/v1/hitl/pending` pages by instant, not by printed offset (#1109).** The
  keyset cursor this scan walks was normalized to UTC in every store, so
  `list_by_status` compares a normalized key -- but the route still built its
  cursor with a bare `.isoformat()`. The two agree only while every
  `created_at` prints the same offset, which is the assumption the
  normalization exists to remove: a row printed at another offset orders one
  way and filters the other, and the walk stops advancing, hiding the human
  pause it was paging toward. The route now spells its cursor with the same
  `cursor_time` helper the stores use.

- **Bounded recovery scans page by instant, bound their own inspection, and no
  longer strand a half-claimed Run (#1098, #1056, #1109, #1127).** Three
  defects found reviewing the fair-scan work, each of which defeated the
  starvation fix it was part of. Keyset cursors ordered rows as timestamps but
  paged past them by comparing the printed ISO strings, which agree only while
  every row prints the same offset -- `01:00+01:00` is the earlier instant than
  `00:30+00:00` yet its string sorts after, so a cursor taken at the first row
  excluded the second from every later page, permanently; cursor keys and the
  index columns written beside them are now normalized to UTC (PostgreSQL was
  already correct, so the three store backends had silently disagreed).
  `CanonicalDurableRunStore.scan_due_page` kept an inspection ceiling
  independent of the walker's, letting one nominally 2,000-row tick inspect
  nearly twice that; the walker's remaining budget is now passed through.
  And `recover_queued_graph_runs` reported *every* unexpected failure as
  candidate-local, including one raised after the candidate was already
  checkpointed and moved to RUNNING -- which stranded that Run permanently,
  since the QUEUED scan no longer returns it and the due index never held it;
  a partial claim now raises instead of being swallowed, while a candidate
  left untouched is still isolated so the tick carries on.

- **The Chat and Deck Builder pages render again over plain HTTP (#1476;
  regression from #1344).** #1344 moved message, session and slide ids off `Math.random`
  onto `crypto.randomUUID()`, which browsers expose only in a secure context
  (`https://`, or `http://localhost`). Agent Conductor's documented homelab
  deployment is reached over plain HTTP at a LAN hostname, and the browser
  e2e harness serves it the same way, so the first render of either page
  threw "crypto.randomUUID is not a function" into the error boundary; the
  e2e walkthrough caught it only when the throw landed before its first
  poll, which is why `hive-conductor-e2e-ui` flickered red. Ids now come from
  `crypto.getRandomValues`, the same CSPRNG and available in every context,
  through a shared `lib/ids.ts`, and the "navigate all key pages without
  errors" e2e test now fails on the error boundary's fallback rather than
  accepting any non-empty body.

- **A chat turn whose canonical record fails *after* the model answered is no
  longer asked again (#1108).** `Container._execute_chat_turn` fell
  back to a fresh `dispatch()` on any `RunIntegrityError` without knowing
  which side of the model call it came from, so a store failure while
  persisting the completed Attempt or reconciling its NodeRun re-ran the
  turn — a second model charge, a second set of agent side effects, a second
  assistant message — while the first answer's evidence sat on disk.
  `ChatAttemptExecutor` now raises `ChatDispatchUnrecorded`, carrying the
  answer it already obtained, for any integrity failure past the dispatch
  boundary; the container hands that answer back and leaves the durable
  Attempt/NodeRun to the existing lease-reclaim and reconciliation paths. A
  dispatch that itself failed and then could not be recorded arrives as its
  own exception rather than the recording error. The pre-dispatch fallback —
  answering a turn whose spine could not be written before the model was
  called — is unchanged; #1108's other half (refusing a turn outright when no
  canonical spine is wired) is not addressed here.

- **A raw store or driver error after the model answered no longer loses the
  answer (#1108).** Only `RunIntegrityError` was classified by
  `ChatAttemptExecutor`, but the PostgreSQL and SQLite stores wrap integrity
  violations and nothing else, so a dropped connection or a locked database on
  the Attempt's COMPLETED write or the NodeRun reconciliation escaped as the
  driver's own exception: the endpoint returned 500 for a turn the model had
  already answered, the Run was closed FAILED over a still-RUNNING Attempt,
  and a client retry meant a second model charge and a second session append.
  Any spine failure after the dispatch now raises `ChatDispatchUnrecorded`
  with the answer, the Run is left open for recovery, and a dispatch failure
  whose recording also failed still arrives as the dispatch's own exception.
  A runtime deadline that cancelled the dispatch still arrives as
  `RuntimeDeadlineExceeded`; a cancel or deadline whose own record then
  fails arrives as the cancellation, never as a bare store error the
  pre-dispatch fallback would answer again; a dispatch that caught the
  deadline and answered late still arrives as `RuntimeDeadlineExceeded`, even
  when its TIMED_OUT record then fails (the deadline is found on either link
  of the exception chain, and the store error is chained as its explicit
  cause so it shows in the traceback); an
  answer behind a Run already fenced CANCELLED ends the turn cancelled rather
  than being handed back; and a failure before the dispatch still propagates
  unchanged without reaching the model.

- **A launch the store refuses no longer masks itself as a lifecycle error
  (#1108 follow-up to #1288).** When the Attempt's own RUNNING write failed,
  the executor's failure path asked the lifecycle for `FAILED` from `CREATED`
  — a transition it has never allowed — so the caller saw
  `InvalidLifecycleTransition` instead of the refusal, and the chat
  pre-dispatch fallback never received the `RunIntegrityError` it answers on.
  An Attempt still `CREATED` now settles as `CANCELLED` carrying the refusal
  as its error (nothing ran, so nothing failed), the refusal propagates, and
  the NodeRun parks for a retry decision exactly as a `FAILED` Attempt would.

- **A task's worker executes under the request id that admitted it
  (#1063).** `TaskRunAdmitter` recorded `X-Request-ID` on the Run's
  provenance, but the worker that later picks the task up runs from the
  dispatcher's own context, after the admitting request has ended, and
  restored nothing — so the execution's ambient context and log lines carried
  no request id at all. `TaskAttemptExecutor` now binds the Run's persisted
  request id, Workspace and Project around the Attempt it runs, so one id
  follows a task from the HTTP boundary through the Run into its execution.

- **The migration chain has one head again, and the debt ledger matches the
  shipped tree (no linked issue: base-branch repair).** Merging #1263 carried
  a renumber made against an older base: it renamed
  `033_project_membership_unique_per_principal.py` to `034_…` and moved its
  `revision` with it, colliding with the `034_hitl_deadline_index` already on
  develop. Git merged it without a conflict — different files — so the chain
  silently grew two `034`s, lost `033`, and forked `035`, and `alembic
  upgrade` could not resolve a path. Project membership is restored to `033`
  (down `032`) and `035_outcome_scope_thumb_index` follows `035` again, so the
  chain is linear: `032 → 033 → 034 → 035 → 035_outcome_scope_thumb_index`.
  No migration body changed; nothing already applied is rewritten. The same
  repair banks the three `capabilities/invocation.py` identities #1310
  introduced without authorizing (`observed_at`, `_validate_reconciliation`,
  `_validate_evidence`), un-breaking the `exact-debt-ledger` gate for every
  candidate.

- **A manual schedule fire claims its run before creating it, and never moves
  the recurrence cursor (#1119).** `ScheduleStore` gains `reserve_fire` /
  `settle_fire`: the quota is counted (and the schedule disabled on
  exhaustion) atomically under the store's lock *before* the Run exists, so
  two "run now" requests racing on the last run yield one Run and one refusal
  instead of `runs_so_far` overshooting `max_runs`, and a failure after the
  Run exists leaves the slot counted rather than a Run the next request
  duplicates. `last_fired_at` and `next_due_at` are no longer stamped with the
  manual fire's instant, so an occurrence the cron already owed is still
  admitted by the next tick; `last_run_id` still points at the manual Run.

- **A schedule's due cursor is recorded on every evaluation, and SQLite
  `record_fire` is serialized (#1199).** `ScheduleRunAdmitter` computed
  `next_due_at` on an evaluation that fired nothing but never persisted it, so
  a schedule whose first occurrence was days away stayed `next_due_at=None`
  and was selected by `ScheduleStore.due()` on every tick until then.
  `record_fire` now takes `fired_at=None` to record the due cursor alone —
  the enumeration cursor (`last_fired_at`), `last_run_id` and `runs_so_far`
  are untouched — and the admitter writes it whenever it changes and nothing
  is owed; a `BUFFER_ONE` occurrence held behind an active Run keeps the
  schedule due rather than hiding it until the occurrence after it.
  `SqliteScheduleStore.record_fire` was a get-then-put with nothing between
  the read and the write, so a tick and a manual fire advancing one schedule
  could both read `runs_so_far = n` and both write `n + 1`, losing each
  other's `last_run_id` and `next_due_at` with it; every SQLite writer now
  goes through one `BEGIN IMMEDIATE` critical section, matching the
  PostgreSQL store's `FOR UPDATE`. That section is the connection's, so the
  container now opens the schedule store its own SQLite connection
  (`Container.schedule_conn`, on the session store's terms) rather than
  sharing the spine's, where its BEGIN collided with a sibling store's open
  transaction and its rollback discarded that sibling's work; a cancelled
  writer waits the queued COMMIT out before deciding whether a rollback is
  real. `ScheduleStore.put` keeps an existing row's recorded cursors
  (`last_fired_at`, `last_run_id`, `runs_so_far`, `next_due_at`) instead of
  writing back the copy the caller read, so the Hive tick's per-tick
  definition refresh can no longer undo a fire that landed between its read
  and its write; a changed recurrence clears `next_due_at` for re-evaluation.
  `record_fire`'s `fires` now follows `fired_at` when omitted (none for a
  due-cursor-only write), so a bounded schedule cannot be spent by one. The
  live Hive tick still enumerates its own schedule rows; moving it onto
  `ScheduleStore.due()` is #1199's remaining scope.

- **HITL settlement repair is fair, idempotent, and keeps the recorded time
  (#737).** Startup reconciliation now finds crash residue (a canonical Run
  still PAUSED under a CANCELLED/TIMED_OUT continuation) from the canonical
  PAUSED side before the per-status scan, so an accumulating COMPLETED prefix
  can no longer starve it; a second tick that loses the race to the same
  repair stops instead of raising; the repaired Run and NodeRun are stamped
  with the durable `decided_at`, not the reconciliation time. The expiry tick
  repairs a continuation whose pause was never mirrored to its Run and widens
  its candidate page past projections it cannot repair. Migration 033
  validates each legacy `resume_at` (ISO-8601 with an explicit offset) before
  casting, leaving malformed or timezone-less values unindexed rather than
  aborting the upgrade or reading them in the session zone.

- **Ambiguous capability Invocations are recoverable, and the recovery is
  safe to operate (#1118).** Reconciliation checks the caller's Workspace and
  Project before returning a terminal Invocation, consults a provider adapter
  outside the service-wide effect lock and refuses its evidence if the row
  moved meanwhile, accepts and backfills scope on Invocations written before
  scope was persisted, announces the reconciled terminal state on the event
  stream, carries recovered usage into an APPLIED settlement, and reads naive
  timestamps as UTC instead of raising during discovery.

- **A scheduled Run whose resumed Attempt died is resumed again by the
  ordinary tick (#1112).** `recover_abandoned_attempts` reclaims a crashed
  resume's Attempt as CANCELLED and parks the Run WAITING, but
  `resumable_pause` read only the newest Attempt, so every later
  `resume_parked_runs` tick skipped the Run and the schedule stayed parked
  forever. The pause is now read past Attempts the recovery sweep reclaimed
  (recognised by the sweep's own error text via `is_reclaimed_attempt`);
  FAILED, TIMED_OUT, and requested-CANCELLED rows still park the Run for
  whoever owns retries.

- **`agent.synth_dag` can no longer report success for a sub-graph nothing
  ran, and node dependencies are declared on the class (#1193).** The
  production node resolver fell through to generic registry construction for
  `agent.synth_dag`, handing it `run_store=None`, and the node then completed
  with `success=True` and "execution skipped" — the third node found built
  without an authority it required (after `llm.summarize`, #1079, and
  `agent.delegate_remote`, #147). A node now declares the Container-owned
  authorities it needs (`BaseNode.required_authorities`) or uses
  (`optional_authorities`); `register_node` refuses a declaration the
  resolver could not honour, and `compose_node` refuses to construct a kind
  whose required authority is missing (`NodeCompositionError`) instead of
  filling it in from the constructor's permissive default. `build_node_resolver`
  builds every kind from those declarations rather than a hand-maintained
  branch list, takes the durable `graph_run_store`, and hands itself on so a
  synthesized child graph is built with the same wiring; the Container
  exposes the one production resolver as `Container.node_resolver()`, and
  Hive's registered-DAG path passes the graph store through. On the
  Container's canonical graph store the node now admits its child Run on the
  spine (parent Run and NodeRun, launch metadata) before the first checkpoint,
  the way `agent.delegate_remote` files its child. A node constructed
  directly without a store fails its NodeResult with `NodeCompositionError`
  naming the missing authority rather than completing.

- **Project membership is one canonical row per `(project, principal)`, and
  is now explicitly revocable (#1148).** `ProjectScopeStore.set_membership`
  used to mint a fresh `membership_id` on every call, so a re-grant, role
  change, or explicit deny accumulated a second, independent row instead of
  replacing the first — `resolve_project_authorization` unions every row it
  finds, so a stale grant a later deny was meant to narrow stayed live
  forever, and there was no way to retract a grant outright. `set_membership`
  now upserts keyed on `(project_id, principal_id)` across all three
  backends, and a new `remove_membership` revokes a membership durably. A
  migration (`033`) deduplicates existing PostgreSQL rows (keeping the most
  recent per pair) before adding the new primary key; a homelab SQLite
  database created by an older release upgrades its
  `canonical_project_memberships` table the same way the first time
  `ensure_schema()` runs against it.

- **A delegated re-grant can no longer silently clear an existing Project
  deny (#1148).** `add_project_membership`'s non-owner path only rejected a
  request that explicitly repeated `denies`, not one that simply omitted
  them — since `set_membership` now replaces the canonical row wholesale
  rather than accumulating a second one, a non-owner's ordinary grant-only
  re-grant would have overwritten an owner-issued deny by omission. The
  route now carries an existing deny forward when the requester cannot
  administer the Workspace.

- **SQLite `move_project` now serializes the cycle check with the reparent
  write (#1147).** PostgreSQL already locked a Workspace's Projects with
  `FOR UPDATE` before checking ancestry; the SQLite twin did a plain
  read-then-write, so two concurrent opposite moves (A under B, B under A)
  could both pass their independent checks and both commit, leaving a cycle
  `lineage()` can never resolve again. `move_project` now takes SQLite's
  write lock (`BEGIN IMMEDIATE`) before reading the tree, matching
  `workspaces.sqlite_store`'s existing pattern; a forced-interleaving
  conformance test (two connections to the same file) proves one of the two
  concurrent moves is refused as a cycle rather than both landing. Every
  other writer on the shared connection (`create`, `update_defaults`,
  `delete`, `put_resource`) now takes the same write-critical section, so an
  unlocked writer left mid-transaction can no longer make a locked writer's
  `BEGIN IMMEDIATE` raise outright.

- **Successful NodeRuns require accepted physical evidence (#1153).** New
  completion transitions reject a missing `AcceptedNodeOutcome`, including for
  no-output work. The historical durable-Graph execution entry points delegate
  to the canonical Attempt executor instead of completing nodes without
  Attempts. Legacy completed records remain readable and may receive matching
  evidence without changing their result or lifecycle timestamps.

- **A chat turn that crashes after admission but before its first physical
  Attempt no longer strands its Run RUNNING forever (#338).** Chat admission
  persists RUNNING durably before dispatch creates the turn's NodeRun; a
  process crash in that gap left a canonical Run claiming work was in flight
  that no sweep could see — `recover_abandoned_attempts` reclaims Attempts by
  expired lease, and there was no Attempt here to carry one. A new operator
  tick, `Container.recover_stranded_chat_admissions()`, compensates a RUNNING
  chat Run with no NodeRun after a bounded grace period, recording
  `execution_never_started` — a new, distinct category from the existing
  `admission_incomplete` (which covers the earlier CREATED/QUEUED gap).

- **Naive Workspace timestamps no longer decode to a different instant
  depending on the reading host (#1149).** `Workspace.created_at`/`updated_at`
  and `WorkspaceMembership.added_at` now normalize a naive datetime to UTC
  deterministically, the same convention `maistro.scheduling.model.Schedule`
  already applies to its own timestamps. Previously, SQLite's `_iso()` helper
  called `astimezone(UTC)` on whatever it was given, which for a naive value
  (e.g. a legacy `created_at` supplied to `create(..., created_at=...)` during
  a convergence import) asked the process's local timezone to interpret it —
  the same stored row would decode to a different instant depending on which
  host read it.

- **Bounded recovery and HITL scans can no longer be starved by an ineligible
  prefix ahead of the eligible work behind it (#1098, #1056, #1109, #1127).**
  `recover_queued_graph_runs`, `resume_due_graph_runs`, `expire_hitl_pauses`,
  and `GET /v1/hitl/pending` previously queried a fixed-size page and filtered
  eligibility afterward: if more rows than the tick's `limit`/the caller's
  page ahead of the eligible ones belonged to another consumer, had no
  deadline yet, or were machine-only pauses, every tick re-read the same
  prefix and the eligible work behind it was never reached, even though it
  was durably correct and its deadline had passed. All four now page the
  underlying store with an advancing keyset cursor and filter as they walk,
  bounded by a fixed inspection ceiling per call so one pathological prefix
  cannot turn a single tick into an unbounded scan — and the three recovery
  ticks (`recover_queued_graph_runs`, `resume_due_graph_runs`,
  `expire_hitl_pauses`) take a `ScanContinuation` the caller holds across
  ticks, so each tick resumes after the last row the previous one inspected
  and restarts from the top only once it has walked off the end: a prefix
  longer than the per-tick ceiling is crossed within a bounded number of
  ticks instead of never. Hive's recovery runner and HITL expiry route hold
  one per (seam, store). `DurableRunStore` and `GraphContinuationStore`
  (memory, SQLite, PostgreSQL) gained an `after` keyset-cursor parameter on
  their status/due listings to support this. A store that filters its own
  page reports progress and results separately, so a page that yields nothing
  is no longer mistaken for the end of the index: `CanonicalDurableRunStore`
  drops due-index rows whose canonical Run has since gone terminal, and a
  settled prefix longer than one page previously reset the scan to the top on
  every tick and hid the live Run behind it.

- **A candidate-local failure during Graph recovery no longer aborts the
  whole tick (#1143).** `recover_queued_graph_runs` and
  `resume_due_graph_runs` previously let any exception other than
  `LiveAttemptOwned` (and a narrow already-settled `KeyError`/`ValueError`
  recheck) escape the per-candidate loop, so one Run whose resume path
  raised — a resolver bug, a downstream API error — silently abandoned every
  other due/queued candidate in the same batch. An unexpected failure tied to
  one candidate is now logged and isolated: the candidate's durable state is
  left untouched for a later retry, and later independent candidates in the
  same tick are still attempted. A failure raised while listing candidates
  (the store/session itself) still aborts the tick, since that failure
  invalidates the whole scan rather than one Run.

- **A resumed scheduled Attempt now carries the same crash-recovery lease as
  its first physical try (#1112, #1124).** `ScheduleAttemptExecutor`'s resume
  path built its `RunExecutionService` without `lease_ttl`, so a fresh Attempt
  created on resume got the default `lease_ttl=None` — no expiry, never
  reclaimable — even though first reach opted into a finite, heartbeat-renewed
  lease. A scheduled Run was therefore crash-recoverable on its first attempt
  and could be stranded `RUNNING` forever after any later timer/HITL pause.
  The resume path now forwards the same `lease_ttl` the executor was
  constructed with.

- **A malformed HITL answer can no longer reset a paused node's durable
  deadline (#1097).** `human.approve_draft`, `human.delegate_to_role`, and
  `human.review_and_edit` recomputed `now + timeout_seconds` whenever a
  resumed answer had a missing, blank, or non-string `verdict`, so repeated
  malformed answers arriving near the deadline could extend a canonical HITL
  pause indefinitely. All three now recover the original deadline from the
  durable pause evidence (`answer_record`'s stamped `_pause` field) the store
  already carries on every resumed answer, and fall back to a freshly
  computed deadline only on a node's very first pause, where no earlier
  deadline exists to preserve.

- **The legacy-event replay bridge has a durable, crash-safe resume position
  instead of restarting from cursor zero every time (#1163).**
  `Container.durable_event_cursor` was a plain process-local `int`, so a
  restart always replayed the entire retained `durable_event_log` regardless
  of how much of it had already settled; correctness survived only on
  `InvocationStore`'s per-`(trigger_id, event_id)` idempotency. A new
  `ConsumerCursorStore` (in-memory, SQLite, and PostgreSQL implementations)
  gives `process_durable_events` a durable position keyed to a fixed
  consumer identity plus a claim lease with a fencing token, so of several
  replicas that might tick the bridge at once, only the lease holder
  re-scans/redispatches a given round, and a stale or reordered write cannot
  regress the recorded position. The durable position advances only after
  the tick's events are confirmed settled, so a crash between "processed"
  and "cursor written" costs at most a replay of already-idempotent work and
  never skips an event still in flight. Nor is it persisted past an id the
  log handed out but has not committed: PostgreSQL allocates `BIGSERIAL`
  ids before commit, so `process_events_batch` reports every id it skipped
  over and the container holds its durable position below the first such
  hole until the id appears or a grace window
  (`Container.durable_event_hole_grace_s`, 60 s) lapses, after which the
  hole is treated as an aborted append. Handler work is never delayed by a
  hole, only the persisted resume point. The `consumer_cursors` table ships
  as Alembic revision `036_consumer_cursors` for deployments whose
  application role cannot create tables, and ADR-086 carries a dated
  amendment recording the cursor's ownership, lease, fencing and gap
  semantics.

- **Canvas retry-budget recovery regression coverage (#1550).** Exercise
  repeated simulated pre-stage worker losses through the real executor,
  canonical adapter and runner, including claim refusal, fenced reaper
  terminalization and a fresh-job dispatch control. The existing retry and
  lease-ownership behavior is unchanged.

### Dependencies

- **Trivy-advisory refresh in the research image venv (#2303 CI repair).**
  The maistro-engine-research Trivy scan (merge-queue job 133112186114 at
  58cc1eb) flagged 13 HIGH advisories with fixed releases available that the
  trivy DB gained after develop's own 2026-11-08 run passed the same scan:
  `oauthlib` 4.0.0 → 4.0.1 (CVE-2026-49272), `pyasn1` 0.6.4 → 0.6.5
  (CVE-2026-119194/-119195/-119196/-119197), `pypdf` 6.21.2 → 7.1.0
  (CVE-2026-119203 … CVE-2026-119209, eight findings fixed in 6.21.3/6.21.4)
  and `soupsieve` 3.0.3 → 4.1.1 (CVE-2026-126190, fixed in 4.0.0). All four
  are transitive dependencies (browser-use, beautifulsoup4, pyasn1-modules,
  requests-oauthlib) with no manifest constraint to raise — pure `uv.lock`
  moves under existing resolution constraints. Proven with CI's exact trivy
  invocation (`--severity HIGH,CRITICAL --ignore-unfixed --exit-code 1
  --ignorefile .trivyignore.yaml`, trivy 0.73.0) on a rebuilt research image:
  exit 0, zero findings. The pip-audit gate (its DB lags trivy on these four)
  still passes with only the triaged ecdsa advisory.

- **Pip-audit-advisory refresh across the lock and the engine docker CLI
  (#2303 CI repair).** The supply-chain gate and the maistro-engine Trivy scan
  both failed on advisories with fixed releases available. `uv.lock` moves
  `dnspython` 2.9.0 → 2.9.2 (CVE-2026-128089), `graphql-core` 3.3.0 → 3.3.2
  (CVE-2026-119286, fixed in 3.3.1), `joserfc` 1.7.5 → 1.8.0 (CVE-2026-119284,
  fixed in 1.7.6), and `opentelemetry-api` 1.45.1 → 1.45.2 (CVE-2026-126360;
  `opentelemetry-sdk` and `opentelemetry-semantic-conventions` move to their
  matching releases). The engine and research images' source-built docker CLI
  moves v29.9.1 → v29.9.3 (5457199, commit-verified in stage): v29.9.3 vendors
  go-jose v4.1.7 upstream (CVE-2026-116587, fixed in v4.1.6), and the still-
  pinned golang.org/x/net 0.60.0 is patched to v0.62.0 on the pinned tag
  (CVE-2026-78661) with `go mod vendor` re-syncing the vendored tree before the
  build. All four Python upgrades are floor moves
  under existing constraints (no manifest change), and the image venvs that
  install from the lock clear the Trivy `dnspython` HIGH in the same change.

- **Pillow and certifi move past their open advisories (#363).** The
  installed `pillow` 12.3.0 carried eight advisories with fixes only in
  13.0.0, and `certifi` 2026.4.22 carried GHSA-6q48-6c7w-9gw2 with its
  fix in 2026.10.19; the supply-chain gate therefore failed on both.
  `maistro-canvas` now requires `pillow>=13.0.0,<14` — the floor is raised
  past the advisories so a fresh resolve cannot pick a vulnerable release
  again, and the `<14` ceiling keeps the next major Pillow release an
  explicit, reviewable decision — and `uv.lock` resolves `pillow` 13.0.0
  and `certifi` 2026.10.19. No code path changes; both distributions keep
  the licenses the license inventory already recorded (MIT-CMU and MPL-2.0).

- **gitpython and graphql-core move past their open advisories (#1852
  repair).** The locked dev set carried `gitpython` 3.1.62
  (CVE-2026-114145, fixed in 3.2.1) and `graphql-core` 3.2.11
  (CVE-2026-75507/75508, fixed in the 3.3.x line), so the pip-audit gate
  (`scripts/pip_audit_gate.py`) failed on advisories outside its triaged
  allowlist. Both are unconstrained transitive dependencies — `cosmic-ray`
  -> `gitpython`, `moto[server]` -> `graphql-core` — so `uv.lock` alone
  resolves them to `gitpython` 3.2.1 and `graphql-core` 3.3.0 (stable, not
  the rc the advisory text named) with no manifest or floor change. No
  shipped runtime image installs either distribution; the affected surfaces
  are the dev toolset and the RSI runner's locked dev set.

- **The license inventory gate stops accepting missing license metadata as a
  license, and stops hiding licensed shipped assets (#363).** Four defects in
  `scripts/check-license-inventory.py` are fixed against the acceptance
  criteria of the license-inventory issue. A producer placeholder
  (`NOASSERTION`, `NONE`, `UNKNOWN`, `LicenseRef-Unknown`) is missing
  metadata, not a license: such a component now requires a reviewed
  resolution instead of passing as `known` (real effect: `pkg:pypi/x25519`,
  whose METADATA declares `License: UNKNOWN`, is now resolved by a reviewed
  record). A file component that carries explicit license evidence (a
  shipped script, a font, a vendored asset) keeps that evidence and its
  copyleft class instead of being rewritten to `not-applicable`; a file
  component with no license at all is still provenance. The copyleft
  classifier now recognises the families the frontend trees actually ship —
  `OFL`, `EUPL` and `CC-BY-SA` — so the three OFL fonts in the conductor's
  npm tree are surfaced for legal review instead of being reported as
  benign (the copyleft count on the same SBOMs moves 423 → 426). The
  inventory also records the policy file it was actually produced with,
  rather than always naming the default. The reviewed resolutions in
  `quality/license-policy.json` are bound to the versions actually reviewed
  (`wcwidth` 0.7.0 / 0.9.2 / 0.9.3), so a later unreviewed release needs
  its own review.

### Removed

- **`RouterEngine` no longer takes a `quota_tracker` constructor argument
  (#1196, partial).** The tracker was stored on `self._quota` and never read:
  `select()` always calls `select_with_usage()` with an empty usage map, so
  no quota check ever ran through the router. Removing the dead parameter
  stops it from being mistaken for — or later wired up as — a second,
  non-authoritative quota-enforcement point; enforcement belongs at the
  canonical Invocation boundary. `RouterEngine()` now takes no arguments. A
  new fitness test (`tests/fitness/test_quota_single_authority.py`)
  AST-scans `maistro.router` for any `QuotaTracker` import, reference or
  constructor parameter so the dependency cannot be quietly revived.
  `Agent._quota_tracker` is unaffected by this change.

- **The pre-durable `run_graph` execution API is retired from `maistro.graph` (#1154).**
  `maistro.graph.run_graph` and `maistro.graph.executor.run_graph` are gone.
  The wrapper built an ephemeral `GraphRun` and started it, recording no
  canonical Run/NodeRun/Attempt evidence and no restart recovery, so physical
  Graph work reached through it was invisible to every recovery sweep — a
  second execution universe beside the durable one. It had no non-test callers.
  Importers use `maistro.graph.durable_runs` for canonical execution, which
  shares no code with the retired path — it never imported `GraphRun`.
  `GraphRun` is still importable from `maistro.graph.run` as Graph-domain
  traversal, but it is not an execution authority and is no longer re-exported
  as one; with the wrapper gone it and `maistro.graph.executor` are reachable
  only from tests. The private
  `_ensure_node_configs` helper went with it — set `NodeConfig.beam_width`
  directly instead of passing `parallel_generations`.

### Security

- **Container-gate repair round: CPython base refreshes, docker/cli v29.9.3,
  and the temporalio/browser-stack floors that close its scan findings (#2110).**
  The `Container scan + SBOM + cosign` gate at d3c793ae074e failed on four
  HIGH findings (one CRITICAL) in `temporalio/bridge/Cargo.lock` — the Rust
  `zip` crate 8.6.0 vendored inside the temporalio 1.34.0 wheel that only the
  rsi-runner image's sync selection installs: CVE-2026-115905 (CRITICAL,
  fixed 9.0.5), CVE-2026-115907/115908/115909 (HIGH, fixed 9.0.0). The root
  lock now pins temporalio 1.36.1 (bridge `zip` 9.5.1; nexus-rpc moves
  1.4.0 → 1.5.0 with its pin). Re-running the gate's grype leg locally on the
  rebuilt image exposed the findings CI would have hit next, and they are
  closed in the same round: the `python:3.12-slim` and
  `python:3.13.16-slim-bookworm` digests move to the 3.12.16 / 3.13.18
  releases (CVE-2026-115557, CRITICAL, fixed 3.12.16/3.13.18, plus
  CVE-2026-114583 / CVE-2026-12345 on the same binary), the docker CLI is
  rebuilt from docker/cli v29.9.3 (vendors go-jose v4.1.7 ≥ the CVE-2026-116587
  fix and klauspost/compress v1.20.2 ≥ the GO-2026-6865 fix; x/net still
  patched in place to v0.62.0 for CVE-2026-78661), and constraint floors pin
  playwright ≥1.65.2 / patchright ≥1.64.4 so the browser drivers stop
  bundling Node 24.21.0 (CVE-2026-106069 / CVE-2026-105483). All pins are
  re-recorded in `quality/image-pins.json`; the conductor identity contract
  asserts 3.13.18; the e2e and sbx-tests images ride the refreshed 3.12
  digest. All four production images rebuild and rescan clean under the
  gate's exact trivy (HIGH/CRITICAL, exit-code 1, ignore-unfixed) and grype
  (--fail-on high --only-fixed) invocations.
|||
- **Windows bootstrap no longer overrides execution policy when it elevates
  or resumes (#2110).** `get.ps1` removed the `-ExecutionPolicy Bypass`
  tokens from its `Invoke-Elevated` and RunOnce resume commands: an
  administrator-approved `AllSigned`/`RemoteSigned` policy now stays in
  force across the elevation and the post-logon resume instead of being
  silently dropped by the installer, and the download-and-run help text
  documents the administrator-approved prerequisite, read-only policy
  inspection, and fail-closed guidance. Ordinary policy resolution, `RunAs`,
  quoting, argument passthrough, and the HKCU RunOnce destination are
  unchanged; static and mocked-PowerShell regressions pin the behavior.

- **Vuln-gated images rebuild their Go binaries on go1.27.3 (#1852 repair).**
  The `age` binaries in the conductor image and the static Docker CLI in the
  engine and research images are compiled in-tree from pinned release tags
  precisely so a patched toolchain can ship them (#363 policy). The pinned
  `golang:1.27.2-alpine` builder now emits stdlib 1.27.2, which trivy flags
  with CVE-2026-111943 (HIGH, crypto/x509 MITM via untrusted intermediate
  certificates, fixed in go1.26.10/1.27.3) — the container gate fails on the
  conductor image's first scan step. All three Dockerfiles move to
  `golang:1.27.3-alpine` (digest re-recorded in `quality/image-pins.json`);
  the rebuilt binaries rescan clean at HIGH/CRITICAL with fixes, and the
  conductor/observability runtime verify steps are unchanged.

|||- **CodeQL / DevSkim backlog cleanup (path injection, stack-trace exposure,
  regex injection, and scan-scope noise)** (no linked issue: GitHub
  code-scanning backlog on develop, not a numbered tracker issue). Remaining
  open CodeQL findings are cleared with `realpath`+`startswith` containment
  (Lulu preflight sinks, RSI promotion export under temp/`RSI_WORK_ROOT`/
  `RSI_EXPORT_ROOTS`, workspace mounts, RSI repo roots), kind-only public
  failure text (including `/health` optional-router outcomes), escaped
  consistency markers, and prototype-safe book-plan / scene field assignment
  (`isSafeObjectKey`). DevSkim drops non-shipped trees (`systems/catalog`,
  `benchmarks/corpora`, `formal/`, `.github/`, `deploy/`, `alembic/`) and dated
  suppressions for integrity-pin / non-crypto RNG / intentional loopback
  defaults so the Security tab is actionable again. Docstring/comment examples
  that only named loopback URLs are reworded so DevSkim does not treat prose as
  a binding. Lockfile bumps `fastmcp`, `setuptools`, and `pypdf` for
  pip-audit/Trivy; canvas frontend `npm audit fix` clears high advisories;
  Trivyignore documents the bookworm-only libbrotli finding.

- **Memory write authority (ADR-057) is enforced at every memory store
  boundary (#390, partial).** Every production memory store — learnings
  (in-memory, SQLite, PostgreSQL and the hybrid-search wrapper's inner store),
  episodic, outcomes and skill mutations — now calls the exposure-mode gate as
  the first statement of each mutating method. A store constructed without a
  declared `MemoryExposureMode` refuses to mutate at all
  (`MemoryUndeclaredModeError`, fail-closed; SPEC-062126-6a31's no-implicit-
  default rule), an agent-actor write or promotion under `system_managed`
  raises `MemoryWriteDenied` before any state changes (denied writes leave no
  partial durable state), and a system actor writes under every mode. The
  decision reads only the declared mode, the actor and the per-block tag —
  never model or persona content. The container declares the deployment's
  posture from the new `AgentConfig.memory.exposure_mode` setting
  (`agent_managed` default — the engine's existing behavior, now explicit;
  set `system_managed` for curated-context deployments). The M4-B lifecycle
  mutations added by the develop sync — `supersede`, `consolidate` and the
  store-level `advance_stage` on all three learning-store backends — are
  gated by the same decision as first statements, behind an explicit ADR-057
  principal kept distinct from the ADR-103 attribution string, so a denied
  supersede retires nothing and stores nothing. Not yet wired, and
  disclosed in KNOWN-GAPS until then: per-call read gating, `hybrid` per-block
  tags (agent writes fail closed under `hybrid`), `memory.write.denied` event
  emission, and a product-reachable E2E proving a denied write.

- **Active root Runs are capped per principal and per Workspace (#1182,
  partial).** Every `RunStore.create_run` (in-memory, SQLite, PostgreSQL) now
  refuses a new root Run with `RunConcurrencyExceeded` once 8 are active for
  its actor principal (across Workspaces) or 32 for its Workspace. "Active"
  means CREATED, QUEUED or RUNNING. Child Runs, parked WAITING/PAUSED Runs and
  terminal Runs hold no slot, and a parked Run resuming is not a new admission.
  A duplicate schedule occurrence is still refused as a duplicate. PostgreSQL
  serializes the insert and the count with transaction-scoped advisory locks,
  so the ceiling holds across replicas. SQLite relies on the store's write
  lock, since that tier is a single process. A SQLite refusal rolls back to a
  savepoint, so a sibling store's open transaction on the shared connection
  is neither committed nor ended. Partial indexes serve both SQLite counts.
  - A chat turn that meets a full ceiling first reclaims slots held by dead
    turns, then asks once more. `recover_stranded_chat_admissions` now also
    cancels chat Runs stranded in CREATED or QUEUED.
  - The ceilings are governed floors in `quality/security-resource-floors.json`
    (`MAX_ACTIVE_ROOT_RUNS_PER_PRINCIPAL`, `MAX_ACTIVE_ROOT_RUNS_PER_WORKSPACE`).
    Operators may lower them, but raising either requires
    `ALLOW_UNSAFE_RESOURCE_OVERRIDES`.
  - Both values appear in maistro-server's `/health` `effective_resource_policy`.
  - maistro-server `/v1/chat/completions` answers a refused turn with 429 and
    `Retry-After`. `Container` chat admission re-raises the refusal instead of
    answering unrecorded.
  - The server's `HTTPException` handler now keeps the raiser's headers.
  - The scheduler already keeps a refused occurrence owed and retries it on a
    later tick.
  - Not yet done: the other HTTP/WebSocket submit surfaces still need to map
    the refusal to 429.

- **Tool calls fail closed when Sentinel or caller auth is missing (#1165).**
  An `Agent` built without a Sentinel, or handed a turn with no `auth`, used
  to execute tool calls unauthorized; it now returns `Error: Permission denied
  for tool …` and logs why. The standalone ReAct and Artificer strategy paths
  apply the same rule. Callers that construct Agents directly must wire a
  Sentinel whose permission table grants the tools they need.

- **Layer-1 episodic recall is scoped to the current Project (#1047,
  partial).** `DefaultContextAssemblyPolicy.layer1` filtered by `agent_id`
  only, so an agent id used in two Projects/Workspaces recalled Project A's
  AGENT-scope memories inside Project B. `layer1` (and the
  `ContextAssemblyPolicy` protocol) now take a keyword-only `project_id`,
  which `assemble` passes through to the working-memory hot projection and
  both ranked and unranked durable fallback reads; a memory with no project
  is not guessed into one. An empty `project_id` keeps the agent-wide recall;
  nonempty values, including whitespace, remain exact filters.

- **Retired the process-local Home Assistant confirmation store and
  `/v1/confirms` (#48, partial).** `GET /v1/confirms`, `GET
  /v1/confirms/pending` and `POST /v1/confirms/{id}/respond` are no longer
  mounted: the GETs answer 404, and the POST answers 405 wherever the SPA is
  served (its GET-only catch-all owns every path), 404 otherwise. The respond
  route needed only authentication and wrote Home Assistant state; its
  in-memory store (`_PENDING_CONFIRMS`) had no production producer, so it
  could never hold a real confirmation. Nothing in production imported
  `services/ha_tools.py` either (its `ha_confirm`/`ha_control` tool
  definitions were never offered to a model), so the module is deleted with
  `send_confirm` and the store. Human approval has one model: a waiting human
  NodeRun answered through `/v1/hitl`; any future HA push confirmation must be
  a notification transport for that NodeRun.

- **Tool-result governance is pinned across real Agent strategies (#1202,
  partial).** A regression suite drives the shipped ReAct, Artificer and
  BuildersLearning strategies through `Agent.handle` with a real Warden and
  Sentinel (BuildersLearning delegates to ReAct on that path). It checks that
  a PII-bearing or prompt-injection tool result reaches the model as the same
  redacted text or Sentinel refusal, and never raw, for each of them.
  Direct and PlanExecute are not covered yet. Test-only; no runtime behavior
  changes.

- **anyio bumped 4.13.0 → 4.14.2 (and the 4.15.1 leg some members resolve
  separately), clearing CVE-2026-63374 and CVE-2026-64847 that fail every
  fresh `pip-audit` run (no linked issue: caught by the required Supply
  chain (pip-audit) check on #1502, the same class of reactive advisory fix
  as the gitpython bump above).** Lockfile-only change; no API or behavior
  delta.

- **Due-recovery failures never persist or log credential text (#1143).** A
  node-resolver factory that fails while a due Run is being resumed now
  terminalizes the Run with a stable `NodeResolverUnavailable` message (Run id
  and exception type only) instead of the factory's raw error, and the
  recovery log sanitizer also redacts quoted keys (`{'api_key': ...}`),
  `Authorization`/`Bearer` headers, and provider-style key literals
  (`sk-…`, `ghp_…`, `xox…`, `AKIA…`).

- **gitpython bumped 3.1.59 → 3.1.62, clearing five untriaged advisories that
  fail every fresh `pip-audit` run (#1493).** The lockfile carried
  `gitpython 3.1.59` (transitive via `cosmic-ray`), which `pip-audit --strict`
  now flags with PYSEC-2026-3982/-3983/-3984 and two companions, fix 3.1.60.
  `Supply chain (pip-audit)` is a required check on every PR, so every
  candidate entering the merge queue failed group validation within ~90
  seconds of enqueueing. Lockfile-only change; no API or behavior delta.

- **Canonical Event payloads are scrubbed of credential material before any
  backend can persist them (#1164).** `EventEnvelope` now redacts `payload`
  and `provenance` in its constructor — the one seam the memory, SQLite,
  PostgreSQL and outbox paths all already go through for their size bound — so
  a token pasted into an event can no longer reach durable storage, a replay,
  or an operator's inspection of the event log. Both halves of #1159's policy
  apply: a field whose *name* classifies as credential material
  (`api_key`, `private_key`, `ssh_key`, a bare `key`, …) loses its value, and
  every surviving string is scanned for secret *shapes* (Slack and AWS
  credentials, bearer assignments, PEM blocks, high-entropy runs). Identifiers
  are preserved — `key_arn`, `token_id`, digests, uuid4 ids and ordinary prose
  survive untouched — and the scrub is idempotent, so re-validating a staged
  envelope does not rewrite already-recorded evidence. Rows written before this
  change are read back exactly as they were recorded rather than re-scrubbed on
  read. Mapping *keys* are scanned too, so a token-indexed object cannot carry
  the credential past the scrub in its key, with two keys that redact to the
  same label kept distinct rather than collapsed. A `key` that names what it
  identifies (`effect_key`, `idempotency_key`, `partition_key`, `parent_key`,
  …) now classifies as an identifier in `maistro.security.secret_policy`, so
  the canonical capability events keep the `effect_key` that audit and replay
  consumers join on. The byte ceiling is re-checked after the scrub, because
  redaction can grow a field that passed the ceiling as submitted.

- **An identity-free chat turn is routed as the anonymous principal again
  (#1165 regression, introduced by #1288).** `Container.route_request` had
  stopped substituting `ANONYMOUS_AUTH` for `auth=None`, so a turn that
  carried no identity reached the strategies with `auth=None` — and they
  consult Sentinel only when `auth is not None`, which let an unauthenticated
  turn walk past the fail-closed permission table. The armed-controls refusal
  survived; only the substitution was lost. Both halves are restored through
  one `_resolve_chat_auth`, and the existing regression test for #1165 passes
  again.

- **DevSkim scans the shipped surface instead of everything (no linked issue:
  scanner configuration).** The action ran unconfigured, so the test and
  vendored trees were scanned alongside the shipped ones and supplied 619 of
  its 912 `http://`/`localhost` findings — fixtures that assert an insecure
  URL is refused, loopback addresses in test servers, vendored benchmark
  corpora. A scanner two-thirds noise is one nobody reads. `ignore-globs` now
  names those trees, and only trees: every entry ends in a directory segment,
  because a filename shape reaches across the repository and silently drops
  shipped code (`**/test_*.py` did exactly that in the CodeQL config, where it
  also matched `maistro_rsi/test_inventory.py`). `docs/**` is deliberately not
  excluded, and no rule is suppressed repo-wide. What DevSkim reports about
  shipped code is unchanged; only the noise around it is gone.

- **Sentinel's permission table is fail-closed, and the production paths can
  both feel it and configure it (#1165).** An empty or omitted deployment
  table now denies every tool instead of authorizing all of them. A chat turn
  that carries no identity is evaluated as the role-less anonymous principal
  rather than walking past the table (the strategies only consult Sentinel
  when an identity is present), so an auth-less request can no longer execute
  tools the table denies; a configured table or strike tracking still refuses
  to run without a real identity. Operators state grants in `maistro.yaml`
  (`security.permission_preset`, `security.permissions`, unknown presets
  refused at load) and Hive reads `MAISTRO_PERMISSION_PRESET` /
  `MAISTRO_PERMISSIONS`; both reach the config the Container is built from.
  Hive's bridge and engine accept the caller's principal on `route`.

- **Frontend transitive advisories closed (no linked issue: Dependabot
  security alerts, no tracked issue).** `packages/hive-conductor/frontend`
  regenerates its lockfile so the transitive `brace-expansion`
  (GHSA-rgw5-rvv9-x895, unbounded intermediate arrays) and `nanoid`
  (GHSA-2v37-7h3g-55p8, zero-size custom generator loop) resolve to patched
  releases; no direct dependency changes. `npm audit` reports zero findings.
  The canvas frontend's own `@vitest/mocker` advisory (GHSA-82fw-gwwq-j7x9,
  path traversal via the redirect mock) is closed on `develop` by #1212's
  move to `vitest` 5, which this branch now takes rather than the 4.x pin it
  originally carried.

- **Python dependency floors raised past their advisories (no linked issue:
  Dependabot security alerts, no tracked issue).** Every `pyproject.toml` in
  the workspace and both backend `requirements.txt` files declared version
  ranges whose lower bound was a release with open advisories, which is what
  Dependabot alerts on for a range: `pydantic` (>=2.4.0, GHSA-mr82-8j83-vxmv),
  `python-multipart` (>=0.0.31, eight advisories through GHSA-v9pg-7xvm-68hf),
  `pyjwt` (>=2.13.0, seven through GHSA-xgmm-8j9v-c9wx), `pytest` (>=9.0.3,
  GHSA-6w46-j5rx-g56g), `pillow` (>=12.3.0, seventeen through
  GHSA-xj96-63gp-2gmr), `fastmcp` (>=3.2.0, eight through
  GHSA-vv7q-7jx5-f767), `pynacl` (>=1.6.2, GHSA-mrfv-m5wm-5w6w), `starlette`
  (>=1.3.1, seven through GHSA-82w8-qh3p-5jfq), `nltk` (>=3.10.3; three
  advisories have no fixed release and remain), and the dev-tools-only
  `guarddog` (>=2.7.1; two have no fixed release and remain). `uv.lock`
  already resolved every one of these at or above the new floor, so no
  installed version changes; the lock's recorded specifiers are refreshed.

- **Bootstrap credential staging is now private, atomic, and never follows a
  link (#809).** `write_bootstrap_credentials` writes secrets to a fresh 0600
  temp file in the same directory and promotes it with `os.replace`, so secret
  bytes never land in a pre-existing permissive inode, a planted symlink at
  the final path is refused rather than followed, and an interruption can no
  longer leave truncated JSON at the staged path. A pre-existing file is
  reused only after parse-validation — existence alone is no longer treated
  as staged input by the CLI's "already staged" skip either.

## [1.0.0] - TBD

First tagged release. Prior to this, the repository had no tags, no release
workflow, and no changelog; `develop` was the only integration point.

### Headline

- **Evolve + RSI ship as first-class v1 features**, not experiments — a genome
  tournament optimizer (`maistro-evolve`) and a recursive self-improvement loop
  (`maistro-rsi`) that proposes, sandboxes, and scores changes to this very
  repository.

  **Read this caveat before trusting a score.** The benchmark scorers are
  **proxy-tier** and are now named accordingly — `proxy_ifeval`, `proxy_bfcl`,
  `proxy_swebench`, `proxy_tau_bench`, `proxy_gaia`, `proxy_ragas`,
  `proxy_terminalbench`, `proxy_swebench_pro`. **None of them runs the official
  published benchmark harness against the official dataset**; all score real
  model output at a small, handcrafted scale. Fidelity is *not* uniform even
  within that tier: `proxy_swebench`/`proxy_terminalbench` execute candidate
  code in a real sandbox and assert a real outcome, `proxy_ifeval` performs
  genuine per-instruction rule checks, while `proxy_bfcl`, `proxy_gaia`, and
  `proxy_tau_bench` each carry a text-mention or fuzzy-substring fallback that
  materially weakens them, and `proxy_ragas` is primarily keyword overlap.
  `proxy_osworld` is defined but not runnable. Per-benchmark detail —
  including the exact degenerate cases — is in
  `packages/maistro-evolve/CLAUDE.md`. Real official-harness adapters are
  v1.1 (SPEC-202).

### Added

- **`maistro-core`** — the shared runtime, published to PyPI: memory
  (learnings, episodic, scopes, outcomes), security (Warden threat detection,
  Sentinel policy, PII filtering), classifier, router, agents, builders, A2A
  delegation, skills, graph execution (ADR-062), ontology (ADR-036),
  resilience (ADR-038), quota, sessions, and the DI container.
- **`maistro-canvas`** — the standalone canvas ability: engine, PIL-based
  compositor, PostgreSQL store, REST routes, and protocol interfaces.
- **`maistro-server`** — a thin FastAPI wrapper over the core library.
- **hive-conductor** — the Agent Conductor application (FastAPI backend +
  React SPA). Not published to PyPI; shipped as a container image.
- **`maistro-bootstrap`** — installer and planner CLI.
- `docs/testing/SUITE-INVENTORY.md` — per-suite collected node-ID counts and
  the exact commands to regenerate them.
- `KNOWN-GAPS.md` — the curated register of shipped-but-limited behavior.

### Fixed

- **Unauthenticated arbitrary file read in the Conductor.** The SPA fallback
  route joined an attacker-controlled path onto the static root without
  containment. Because `pathlib` discards the left operand when the right one
  is absolute, `STATIC_DIR / "/etc/passwd"` resolved to `/etc/passwd` — no
  `..` needed — and the route is not behind `AuthMiddleware`, which
  authenticates only `/v1/` paths. Any file readable by the server process was
  retrievable without credentials, including the credential master key, the
  encrypted credential store, and the session database. Now resolved and
  containment-checked against the static root.

  **Operators upgrading from a pre-1.0.0 checkout that was network-reachable
  should treat the credential master key, stored integration credentials, and
  all active sessions as disclosed, and rotate and purge accordingly.** The fix
  prevents further reads; it cannot undo reads that already happened.
- **The Conductor no longer reports fake success when no LLM is configured.**
  The graph runner returned a normal-looking `{"response": "stub: no LLM
  configured", "done": true}` whenever `LITELLM_*` was unset, so a
  misconfigured deployment produced results indistinguishable from real ones.
  It now refuses outright. Set `ALLOW_STUB_LLM=true` to opt in to stub
  responses; those are labelled `"stub": true` in the payload so nothing
  downstream can mistake one for a real result.

  **This can look like a regression.** The graph runner reads `os.environ` and
  never picks up `LITELLM_API_BASE` from `backend/.env`, so a `.env`-only
  deployment was already silently receiving stubs and will now fail loudly
  instead. docker-compose passes the variable as a real env var and is
  unaffected.
- Canvas authentication no longer returns an admin user regardless of the
  supplied API key.
- Design PNG rendering returns a clean `501` rather than surfacing an
  unhandled `NotImplementedError`.
- Two canvas frontend runtime defects an absent lint gate had been hiding: an
  invalid duplicate ESM export that made a whole module unparseable by the
  linter, and a `ReferenceError` in a normalization fallback path.

### Changed

- Benchmark identifiers renamed to the `proxy_*` form described above. **This
  is a breaking change for any stored genome, fitness configuration, or
  tournament state keyed by the old bare names** (`ifeval`, `swebench`, …).
- Dependencies now carry upper bounds in every package.
- hive-conductor gained a `pyproject.toml` and joined the `uv` workspace.
  `backend/requirements.txt` **remains the install path** used by the
  Dockerfile and CI — change a dependency in both.

### Security

- Warden, Sentinel, and the strike ladder are wired through the DI container.
- Constant-time comparison for privilege and admin-key checks.
- CI runs bandit, semgrep, gitleaks, pip-audit, and container scanning.

### API compatibility

**The stable HTTP surface is the `/v1` route mount.** Clients should
address `/v1/...` paths directly. The `/v1` path segment is the stable
resource mount; the *behavioral* version is negotiated, not taken from the
path.

[ADR-076](docs/adr/ADR-076-http-api-versioning.md) version selection is
**implemented** on both business HTTP surfaces (`maistro-server` and
hive-conductor) by the shared `maistro.api_versioning` middleware: a request
selects a version via the `Accept: application/vnd.maistro.vN` media type, an
`api_version` query parameter, or an `api_version` JSON body field; every
response states the served version (`Maistro-API-Version`) and the default
(`Maistro-API-Default`); an unsupported version is refused with `406`. Only
version 1 exists today; a client that sends no selector gets version 1 and
plain `application/json`. The canvas `application/vnd.canvas+json;version=2`
media-type check at `/v2/canvas` is a canvas-local response-format mechanism,
not the general API-version scheme. Do not treat it as one.

The API version axis is independent of the package version: a `1.x` package
release does not imply a `/v2` HTTP surface.

### Supported deployment profiles

See [`docs/product/DEPLOYMENT-STANCE.md`](docs/product/DEPLOYMENT-STANCE.md)
for the supported-profile matrix. Configurations outside it are not covered by
the v1 support statement.

### Known limitations

Verbatim from [`KNOWN-GAPS.md`](KNOWN-GAPS.md), which is the maintained
register:

> v1.0.0 ships with an in-memory task queue, so a restart loses queued and
> active tasks. Canvas jobs require an external runner; Canvas publish and
> some export formats are not implemented. The mounted Canvas data routes are
> unconfigured in the default shipped service and return `503`. Design Studio
> can discover resources and select artifact modes, but visual generation,
> editing/preview, and publish/export are not available. Conductor can run in
> degraded mode when optional services are unavailable.

[Unreleased]: https://github.com/Agent-StrongHold/Project-mAIstro/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/Agent-StrongHold/Project-mAIstro/releases/tag/v1.0.0
