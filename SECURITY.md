# Maistro Engine — Security Model

**Scope:** `maistro-engine` (the homelab-and-library monorepo: `maistro-core`, `maistro-canvas`,
`maistro-server`, `maistro-turing`, `maistro-evolve`, `hive-conductor`). Multi-tenancy, hard tenant
isolation, and IdP integration are out of scope here — they are Stronghold's, the downstream
product that imports this engine and adds them (ADR-019).

---

## Threat model

The full threat model — assets, ranked adversaries, trust boundaries, and defense posture — lives
in **[ADR-072](docs/adr/ADR-072-threat-model.md)**. It is not duplicated here; the summary:

- **Primary adversary: malicious third-party code** (a bad skill, a compromised MCP server, a
  poisoned dependency). Defense is structural — signing, microVM isolation, trust tiers — never
  "ask the model to behave."
- Secondary adversaries, ranked: prompt injection, local device/LAN compromise, a compromised
  federation peer, an over-privileged or drifting agent.
- Trust boundaries are scanned by Warden (both directions at the MCP boundary) and adjudicated by
  Sentinel (every tool call) — specified in **[ADR-073](docs/adr/ADR-073-warden-sentinel.md)**.
- Accepted risks / explicitly out of scope for the engine: physical coercion of the operator,
  nation-state targeted attacks, hypervisor-beneath-the-microVM compromise, and multi-tenant
  isolation (Stronghold's threat model, not this repo's).

---

## Defense-in-depth layers

| Layer | Mechanism | Engine module |
| --- | --- | --- |
| **1. Gate** | Untrusted-input entry point into the Conduit pipeline | `maistro/conduit.py` |
| **2. Warden** | Trust-boundary scanner: fast-tier heuristics (regex/pattern/anomaly, free) escalate only ambiguous input to an LLM judge (risk `0..1`). Scans user input, tool results, and — at the MCP boundary — both ingress and egress | `maistro/security/warden/detector.py`, `heuristics.py`, `semantic.py`, `llm_classifier.py`, `sanitizer.py`, `patterns.py` |
| **3. Sentinel (AuthZ / elevation)** | Policy decision + enforcement point (PDP/PEP) at the tool-call boundary. Evaluates CLASSIFY → AUTHORIZE → BUDGET → GATE (ADR-068) in order, stopping at first deny | `maistro/security/sentinel/policy.py`, `validator.py`, `elevation.py`, `approver_graph.py`, `rlphd.py` |
| **4. Skill / tool trust tiers** | Skill body size cap + `security_scan()` (exec/eval/subprocess/credential/injection patterns) at import; dangerous-command and dangerous-tool-name detection at call time. Governed tool contracts construct `ReversibilityRegistry` and resolve host-owned classifications before canonical Invocation dispatch (`tools/contracts.py`); caller-supplied tier strings cannot override them. This does **not** establish reversibility-based approval gating: `Sentinel.resolve_tier` still does not consult the registry (#346). Skill scanning runs on the CRUD write paths and `POST /v1/skills/scan` (#347), but those are content-only: skills created that way do not pass `import_pipeline.import_skill`, so no signing, T3 sandboxing, or rescan-on-use binding applies to them | `maistro/skills/parser.py`, `skills/import_pipeline.py`, `security/dangerous_tools.py`, `tools/reversibility_registry.py` |
| **5. Resource protection** | Quota tracking, per-key rate limiting, circuit breakers/retry/fallback, secret redaction on log output, result-size truncation (see inventory below) | `maistro/quota/tracker.py`, `security/rate_limiter.py`, `resilience/`, `security/redact.py` + `security/log_redaction.py`, `security/sentinel/token_optimizer.py` |
| **6. Sandbox isolation** | Untrusted agent/tool code MUST run behind a hardware-VM boundary (microVM), not a shared-kernel container; the Docker-socket-mounting sandbox is deprecated for untrusted workloads (ADR-093) | `maistro/tools/sandbox/`, `maistro/sandbox/protocol.py` |

This is the engine's version of Stronghold's Gate → Warden → Identity → Skill → Resource
five-layer model, with sandbox isolation (ADR-093) called out as its own layer because it is a
harder guarantee (hypervisor boundary) than the container/RBAC layers above it.

### Scan result states (#288)

Every security scan surface (agent config scans, the skills content scan, the HITL answer
gate) distinguishes four states, and a scan that did not run is never allowed to read as
clean. The MCP server-record scan has no scanner wired and is the explicit-unsupported case
(`501`, #389) rather than a fabricated verdict:

- **clean** — the analysis *completed* and found nothing. Scan-route results say what ran and
  on what: `scanner.name` / `scanner.policy_version` (Warden's `WARDEN_POLICY_VERSION` for the
  agent and HITL scans; the skills content scanner's `SKILL_SECURITY_SCAN_VERSION` for
  `POST /v1/skills/scan`), `target` (kind and id of the artifact walked), `scanned_at`
  (completion timestamp), and `scanned_values` (how many strings the walk judged). Agent
  definitions written through a scanned write path (CRUD, Forge, chat-tool) persist the same
  stamp in `config["provenance"]["scan"]` — and Forge's artifact records it again in
  `config["forge"]["scan"]` — so a stored `clean` row can always show the completed analysis
  behind it. (Persona-spawn and canonical-roster materialization are not scanned write paths;
  they project trusted internal content and carry no scan stamp rather than a fabricated one.)
- **flagged (findings)** — the analysis completed and found patterns; each finding names the
  path inside the target where it hit (`config.prompt: …`), so a human can act on it.
- **unknown / failed** — the scanner could not run, raised, or timed out. The HTTP scan routes
  answer `503` with *no findings list* (a client must not be able to mistake a failed scan for
  an empty one); each route also bounds the whole walk at `SCAN_TIMEOUT_SECONDS` (the same wall
  the chat gate uses) and runs the synchronous Warden walk on a worker thread, so a CPU-bound
  detector cannot starve the deadline: a detector that hangs produces the same explicit unknown
  instead of a hung request. Definition writes fail closed with nothing stored
  (`AgentScannerUnavailable`, surfaced as `503` on the Forge route); the chat gate refuses the
  turn with its scanner-error / scanner-timeout reasons. Warden's per-pattern regex timeout
  fails closed too: it becomes a `regex_error:` finding, i.e. flagged — never silently clean.
- **unsupported** — no scanner is wired for the target, so the surface refuses with `501`
  (the MCP server-record scan) instead of reporting a verdict it did not compute.
- **over-budget** — the target exceeds the bounded walk (nesting depth, value count, string
  size) and is refused with `413` (`ScanBudgetExceeded`) rather than truncated into a
  partial — and therefore unearned — clean.

The surface set itself is checked, not trusted:
`packages/hive-conductor/backend/tests/test_scan_contract.py` enumerates every `POST …/scan`
route from the live app and must find each one backed by its registered handler. A surface
with no scanner wired is pinned to an explicit `501` refusal, never a `clean` result, and the
test parses `routes/` and `services/` to forbid the unconditional
`{"findings": [], "status": "clean"}` literal anywhere in production code — the shape the
agent scan used to answer before #418 and the MCP server-record scan answered until #389.

### Account credential storage

Conductor accounts are hashed with **Argon2id** (`maistro/security/passwords.py`), OWASP
interactive-login parameters: 64 MiB memory, 3 iterations, parallelism 4, 32-byte hash,
16-byte salt. bcrypt hashes still **verify** so pre-existing accounts keep working, and a
successful login rewrites any non-current hash to Argon2id — so the bcrypt population drains
by use rather than needing a migration. A stored hash that cannot be decoded denies the login;
it never admits, and never overwrites the stored value.

This row is evidence-backed rather than asserted: `packages/maistro-core/tests/security/`
`test_passwords.py` covers hash/verify/rehash and every malformed-input branch, and
`packages/hive-conductor/backend/tests/test_auth_password_storage.py` proves the product
claims on the real HTTP path — registration stores Argon2id, a bcrypt row is upgraded on its
owner's first login without changing the password, a failed login leaves the hash untouched,
and four shapes of corrupt hash return 401.

### Account creation / registration policy (#313)

Who may create the next account is a **durable policy, closed by default** — not a property of
the user table. The register route is unauthenticated, and its old gate (`at least one user
exists ⇒ registration open`) meant finishing initial setup *enabled* public signup forever:
the exact inversion of what bootstrap is for.

- **Bootstrap** mints the first owner exactly once, through the one-shot `/v1/setup/complete`.
  The endpoint takes a conflict-safe first-run *claim* before any account exists, so concurrent
  first-user attempts provision exactly one owner; a failed attempt releases the claim so setup
  stays retryable, and registration stays closed throughout.
- **Steady state**: registration is closed. `/v1/auth/register` consults the durable policy
  record (`packages/hive-conductor/backend/services/registration_policy.py`) and fails closed — a
  missing, unreadable, corrupt, or mid-bootstrap record all read as *closed*. Nothing in a
  partial initialization can produce *open*, because *open* is a value only an authenticated
  administrator writes, acknowledged only after the stored record reads back as what was sent.
- **Opening it** takes explicit admin action: `PUT /v1/auth/registration/policy`
  (`open`/`closed`), audited, or a **single-use invitation** (`POST /v1/auth/registration/invitations`)
  — a 256-bit token stored only as a SHA-256 digest, shown once, expiring, and spent by one
  conflict-safe insert so the same code can never create two accounts. Invitations and policy
  survive restarts (SQLite-backed `kv_store` records, same as settings).
- **Exposure**: `/v1/setup/status` publishes exactly the mode (`registration.mode`) so the login
  page can require an invitation code when it must — and nothing else: no usernames, no user
  counts, and the setup config (which names the admin) is no longer served to strangers.

Evidence: `packages/hive-conductor/backend/tests/test_registration_policy.py` covers first setup,
post-setup refusal, admin open/close, invitation issue/replay/expiry/concurrent redemption,
restart durability (real SQLite reopen), concurrent bootstrap, and five corrupt-record shapes.

## Resource-limits inventory

Real numeric caps found in the engine (grepped, not asserted from memory — each cites its
file and the **constant name**, never a line number: a line number rots silently on any edit
above it, and two rows in this table had already drifted that way. `check-security-inventory.py`
verifies every path, name and value below against the code on each PR — see that script's
docstring for what it cannot check):

| Limit | Value | File:constant | Purpose |
| --- | --- | --- | --- |
| Warden regex scan window | 50 KiB, 2 KiB overlap | `security/warden/detector.py` (`_SCAN_WINDOW_CHARS = 50 * 1024`, `_SCAN_OVERLAP_CHARS = 2 * 1024`) | ReDoS / pathological-input protection while still catching cross-chunk patterns |
| Warden pattern-match timeout | 0.5 s | `security/warden/detector.py` (`_PATTERN_TIMEOUT_S`) | Bounds a single regex pass |
| Warden heuristic instruction-density threshold | 0.15 | `security/warden/heuristics.py` (`INSTRUCTION_DENSITY_THRESHOLD`) | Flags imperative-verb-dense (likely-injected) content |
| Skill body size | 50,000 chars | `skills/parser.py` (`MAX_SKILL_BODY_LENGTH`) | Context-window-stuffing protection, enforced at both parse (`parser.py`) and import (`import_pipeline.py`) |
| Learning store cap | 10,000 entries | `memory/learnings/store.py` (`MAX_LEARNINGS`) | OOM protection (FIFO-style bound on the in-memory store) |
| `find_relevant` result cap | 10 results (default) | `memory/learnings/store.py` (`max_results: int = 10`) | Context-overflow protection |
| Learning `list_all` page cap | 200 entries (default) | `memory/learnings/store.py` (`limit: int = 200`) | Bounds a single audit/listing call |
| Tool-result truncation | 4,000 chars | `security/sentinel/token_optimizer.py` (`MAX_RESULT_LENGTH`) | Token-budget / context-stuffing protection on oversized tool results |
| Task-spec description length | 50,000 chars | `security/trust_boundary.py` (`MAX_TASK_DESCRIPTION_CHARS`), enforced in `TaskSpec.validate_spec` | Prompt-stuffing prevention on cross-trust-boundary task specs |
| Permission grant TTL | 3,600 s | `security/trust_boundary.py` (`DEFAULT_GRANT_TTL_SECONDS`) | Time-boxes a `PermissionGrant` |
| Self-elevation grant TTL | 300 s | `security/sentinel/elevation.py` (`DEFAULT_SELF_ELEVATION_TTL_SECONDS`) | Bounds a sudo-style re-auth grant (ADR-068 §D). **Not yet in force:** no surface issues grants, so nothing is bounded by this today (owner: epic #17, M2-A — see `KNOWN-GAPS.md`) |
| Scoped-2FA grant TTL | 120 s | `security/sentinel/elevation.py` (`DEFAULT_SCOPED_2FA_TTL_SECONDS`) | Bounds an agent's owner-signed elevation request. **Not yet in force** — same reason |
| Rate limiter window / burst window | 60 s / 1 s | `security/rate_limiter.py` (`self._window`, `self._burst_window`) | Sliding-window + burst limiting per key |
| Rate limiter key eviction age | 300 s | `security/rate_limiter.py` (`_KEY_EVICTION_AGE_S`) | Bounds in-memory key table growth |
| Circuit breaker defaults | N=5 failures / W=60s window / T=30s cooldown | ADR-038 §2 (implemented in `resilience/`) | Per-upstream-dependency failure isolation |
| Active root Runs per principal / per Workspace | 8 / 32 | `security/resource_policy.py` (`BASELINE_MAX_ACTIVE_ROOT_RUNS_PER_PRINCIPAL` / `BASELINE_MAX_ACTIVE_ROOT_RUNS_PER_WORKSPACE`), enforced by `runs/concurrency.py` (`RunConcurrencyLimits.check` inside every `RunStore.create_run`) (#1182) | One principal or Workspace cannot hold all execution capacity; WAITING/PAUSED hold no slot and a refused admission is backpressure, not a failure |
| Secret-redaction entropy fallback | 4.0 bits/char, over runs of 32 chars or more | `security/redact.py` (`_ENTROPY_BITS_PER_CHAR_THRESHOLD`, `_MIN_SECRET_LENGTH`), ADR-064, installed by `security/log_redaction.py` | 30+ named patterns plus this fallback for unknown key formats, merged in a single span pass. Scrubs API keys, JWTs, private-key blocks, connection strings, etc. **Operative on both log pipelines** — every stdlib handler (Conductor + uvicorn) and the structlog processor chain (`maistro-server`), covering `%`-args and exception tracebacks. `/health` reports `log_redaction_active`. It does **not** cover anything that bypasses logging — `print()`, an HTTP response body, or a value written straight to disk |

### Configurable limits and their enforced floors

Eight of the caps above are deployment policy rather than code constants
(`SPEC-082226-2a10`, `security/resource_policy.py`; the governed values live in
`quality/security-resource-floors.json`). **The shipped default and the
enforced floor are the same number** — the value the engine has always shipped is
also the weakest one it will accept. Tightening is always allowed; crossing the
floor in the weakening direction fails `Settings` validation at startup, naming
the setting and the override that would permit it.

| Setting (env var) | Default = floor | Tighter means | Enforced by |
| --- | --- | --- | --- |
| `MAX_REQUEST_BODY_BYTES` | 1,048,576 | smaller | `PayloadSizeLimitMiddleware` |
| `MAX_WEBHOOK_BODY_BYTES` | 1,048,576 | smaller | webhook routes |
| `RATE_LIMIT_PER_MINUTE` | 60 | smaller | `security/rate_limiter.py` |
| `RATE_LIMIT_BURST` | 10 | smaller | `security/rate_limiter.py` |
| `CIRCUIT_BREAKER_FAILURE_THRESHOLD` | 5 | smaller | `agents/circuit_breaker.py` (LLM provider) |
| `CIRCUIT_BREAKER_RECOVERY_TIMEOUT_S` | 60.0 | **larger** | `agents/circuit_breaker.py` (LLM provider) |
| `MAX_ACTIVE_ROOT_RUNS_PER_PRINCIPAL` | 8 | smaller | `runs/concurrency.py`, at `RunStore.create_run` (#1182) |
| `MAX_ACTIVE_ROOT_RUNS_PER_WORKSPACE` | 32 | smaller | `runs/concurrency.py`, at `RunStore.create_run` (#1182) |

`MAX_ACTIVE_ROOT_RUNS_SYSTEM` is the opt-in system-wide admission ceiling beside
the two governed per-principal and per-Workspace floors: unset is the baseline,
so configuring it can only tighten admission and it is not a floor. The
ceilings are *admission* limits — they bound how much concurrent root-Run
work one tenant may hold — and they compose with the *runtime* limits above
and the *deployment* ceilings below rather than replacing either.

Recovery timeout is the one that inverts: a shorter cooldown reopens the circuit
to a failing provider sooner, so *larger* is the safer direction.

`RATE_LIMIT_BURST=0` is the limiter's "no separate burst check" sentinel, not a
limit of zero — the burst window is skipped and the per-minute limit is the only
bound. A *nonzero* burst above the per-minute limit is capped by it for the same
reason: the limiter checks the minute window first and returns before the burst
window is consulted. The floor compares what the limiter enforces either way, so
`RATE_LIMIT_PER_MINUTE=2` is accepted with a burst of 0 or 50 (both admit two a
second, tighter than 10) while 6,000 with no burst throttle is refused.

Non-finite values are refused in every mode, override included. `nan` fails
every comparison, so it passed the floor checks and then disabled the control it
was set on — a circuit breaker with a `nan` recovery timeout opens and never
becomes half-open.

`ALLOW_UNSAFE_RESOURCE_OVERRIDES=true` is the only way to configure a value below
its floor, and it exists for development and deliberate unsafe deployments.
`DEBUG` does not grant it — weakening a security limit takes its own statement,
not a flag another subsystem might set for unrelated reasons. Non-positive values
are rejected in every mode, unsafe included.

#### Defaults, enforced minima, and what no override grants

The three layers are told apart by what an operator may do to each:

- **Application defaults** (request/webhook body, rate limit and burst, LLM
  circuit breaker): tighten freely; loosen only with the explicit unsafe override
  above, which is a development posture and must not certify a release.
- **Admission ceilings** (active root Runs per principal and per Workspace): the
  same rule — lower freely, raise only with the override. The system-wide ceiling
  is opt-in and can only tighten.
- **Deployment ceilings** (`mem_limit`, `memswap_limit`, `pids_limit`, `cpus` on
  every service of the supported Compose profiles, #862): tuned only within the
  checked safety ranges of `scripts/check-compose-resources.py`. **No supported
  profile offers an override that removes a container ceiling or makes it
  effectively unbounded**; an operator who wants that is outside the support
  contract, not configuring a flag. See
  [`docs/install/resource-containment.md`](docs/install/resource-containment.md)
  for the per-role values, the OOM/restart semantics, and the distinction between
  a security containment ceiling and performance tuning.

The release soak record (`scripts/soak-compose-pressure.py --output`, run by the
`soak-pressure` workflow for #860) carries all three: the replayed deployment
`ceiling`, plus `resource_floors.application` and `resource_floors.admission`
resolved from the same profile's environment through the engine's own
`Settings` defaults and startup validation, so the evidence states what the
stack enforces rather than only what the Compose text says. A profile whose
environment would run below a floor without the override, or would be refused
at startup, fails that driver closed.

The anonymous health endpoints intentionally return only liveness/readiness
status. The secured metrics interface and deployment policy are documented in
[`docs/security/metrics-endpoint.md`](docs/security/metrics-endpoint.md); do
not add operational configuration or dependency details to public probes.

### Metrics endpoint

`GET /metrics` requires the canonical service-key registry and its dedicated
`admin:metrics` scope. Scraper identity, TLS, trusted-proxy, network-policy,
label, and cardinality-backstop requirements are documented in
[`docs/security/metrics-endpoint.md`](docs/security/metrics-endpoint.md).

### Readiness diagnostics

`GET /health/ready` reports the effective values under
`effective_resource_policy`, including `unsafe_overrides_enabled`, so what a
process is actually enforcing can be read rather than inferred from the
environment it was supposed to have been given — but only when the request
carries a valid admin-scoped bearer token against an auth-enabled deployment.
Every other caller gets the status-only minimal contract, because `/health`
is unauthenticated and exempt from rate limiting, and dependency/policy/backend
detail helps an attacker size an attack.
The same admin-gated response carries `run_concurrency_limits` (the effective
per-principal, per-Workspace and opt-in system admission ceilings beside the
governed floors) and `container_limits`: the cgroup v2 memory,
PID and CPU ceilings set at the hierarchy root. Under a private cgroup
namespace, which is the Docker/containerd default on v2 hosts, that root is the
container's own cgroup. `"unbounded"` means no limit is set at that level,
though an enclosing cgroup may still impose one. `"unknown"` means nothing
readable is there: cgroup v1, a non-namespaced host-root view, or unparseable
content. Deployment capacity helps an attacker size a resource-exhaustion
attempt, so both — like the rest of the detailed payload — are
withheld from non-admin callers, and an auth-disabled deployment serves the
minimal contract to everyone. The engine reports these values but does not
enforce them; the supported Compose profiles set them (#862), and
`container_limits` is how an operator confirms the running container actually
received them.

### Gaps against Stronghold's inventory

Stronghold's `SECURITY.md` carries several caps the engine does not (yet) have an equivalent for:

| Stronghold had | Engine has | Status |
| --- | --- | --- |
| Tool-argument size/depth limit (100 KiB / 32 container levels, JSON-bomb protection) | **Present** — `security/sentinel/argument_limits.py::check_argument_limits` runs in `Sentinel.pre_call` before schema validation and execution; it measures compact UTF-8 JSON bytes, checks depth iteratively, and fails closed for non-JSON values | ✅ (SPEC-082126-7a31) |
| SSRF blocklist (private networks, cloud metadata endpoints, loopback) for outbound tool/skill HTTP calls | **Present** — `security/ssrf.py::validate_outbound_url` refuses any URL that is not http(s) with a resolvable host on the public internet, checking every address the host resolves to (private, loopback, link-local, reserved, multicast, unspecified, and the RFC 6598 shared range `100.64.0.0/10`, which no stdlib predicate names) and refusing a name it cannot resolve at all. Applied at `maistro.http`'s pooled transport by `security/outbound.py` (ADR-082326-5386), and at the sync seam `maistro.http::sync_client` builds for the approvals CLI, so a module is covered by routing through the shared pool rather than by remembering to call the guard — redirect hops included, since httpx re-enters the transport for each one. Configured endpoints — the LiteLLM/Ollama gateway, ntfy, a Home Assistant URL — are allowed by exact origin, seeded from settings. The **filesystem** path blocklist (`security/patterns.py:BLOCKED_HOST_PATHS`) is separate and unrelated | `partial` — covered at both the async and sync seams, proxy mounts included; the measured reach is in Known Limitation 1, and the rebinding window between the guard's lookup and the client's remains open |
| `hmac.compare_digest`-based constant-time comparison for API keys | Present: `security/secret_equal.py` | ✅ (engine has this) |
| PostgreSQL persistence with org-scoped queries by default | InMemory stores are the default; PostgreSQL implementations exist (`persistence/`) but require explicit configuration | Matches engine's own known limitation below, not a regression |

---

## OWASP Top 10 for LLM Applications (2025) — short mapping

| ID | Threat | Engine mitigation |
| --- | --- | --- |
| LLM01 | Prompt Injection | Warden fast-tier heuristics + LLM-judge escalation on ambiguity (`security/warden/`) |
| LLM02 | Sensitive Information Disclosure | Sentinel PII filter (`security/sentinel/pii_filter.py`) + secret redaction on both log pipelines (`security/redact.py` installed by `security/log_redaction.py`, ADR-064). The PII filter reaches only callers of the Sentinel post-call pipeline, which the Conductor chat path does not traverse (#350) |
| LLM03 | Supply Chain (skills / MCP / dependencies) | Skill content scan on the CRUD write paths (`skills/parser.py::security_scan`) + microVM isolation for untrusted code (ADR-093). **Two caveats:** `import_pipeline.import_skill`'s full gate has no production caller, and **signed code-registry entries (`code_registry/verify.py`, ADR-069) are not operative** — `CodeRegistry.register()` is never called, so nothing is signature-checked at load (owner: epic #17, M2-A — see `KNOWN-GAPS.md`) |
| LLM04 | Data / Model Poisoning | Warden scan on tool results before they re-enter context; learning promotion gate (`memory/learnings/promoter.py`) |
| LLM05 | Improper Output Handling | Sentinel post-call pipeline: Warden scan + PII filter + token-result truncation (`security/sentinel/token_optimizer.py`) |
| LLM06 | Excessive Agency | ADR-068 tier ladder (open → role-auto → self-elevation → delegated-approval → admin-elevation → blocked); agents hold a strict **subset** of their owning human's authority, never more |
| LLM07 | System Prompt Leakage | Warden pattern set includes system-prompt-extraction detection (`security/warden/patterns.py`) |
| LLM08 | Embedding Weaknesses | Learning embeddings module (`memory/learnings/embeddings.py`); no cross-tenant cache concern in-engine (soft scopes only) |
| LLM09 | Misinformation | Classifier three-phase confidence scoring (keyword → LLM fallback → complexity) informs when to escalate rather than guess |
| LLM10 | Unbounded Consumption | Size caps throughout (see resource-limits inventory above) + quota tracker + rate limiter |

---

## Known Limitations (honest assessment)

1. **SSRF protection is applied at the shared-client transport, not at call sites.**
   `validate_outbound_url` in `security/ssrf.py` refuses anything that is not http(s) with a
   resolvable host, and checks every address the host resolves to — which normalises the
   obfuscations (`2852039166`, `0x7f000001`, `127.1`, `[::ffff:169.254.169.254]`,
   `metadata.google.internal`) to the address they denote. A host that cannot be resolved is
   refused rather than allowed.

   It used to be a function each call site had to remember to call. That is still visible in the
   code and is worth stating, because it is the thing this change makes *stop* mattering:
   measured (`measured-outbound-http`), of the **38** modules in `maistro-core` that can open an
   outbound connection, **5** call the guard directly. Read as a coverage figure that number is
   wrong now, and it was the honest figure before — which is the whole argument for moving the
   control. The fifth call site is not a call site at all but a second enforcement seam:
   `tools/browser/guard.py` applies this policy to every request a Playwright browser context
   makes (#855), because a browser is not an HTTP client and the httpx transport cannot see
   where it navigates.

   What replaced it: `security/outbound.py` applies the policy at the transport `maistro.http`
   hands to every pooled client (ADR-082326-5386), so a module is covered by routing through the
   shared pool. Measured (`measured-outbound-seam`) — **38** of the census route through the pool
   and **0** build their own client. Redirect hops are validated per hop, because httpx re-enters
   the transport for each one; the browser seam re-validates per hop the same way, because
   Chromium consults the route handler for every navigation, redirect and subresource before the
   network stack connects. `tasks/progress_webhook` and `integrations/ntfy` built private
   clients and were moved onto the pool so the seam actually reaches them. The connector/source
   SDK joins the census the same way: `connectors/sync.py` imports `httpx` to normalize upstream
   failures at the engine boundary, and every request it drives rides the pooled session the
   host hands the connector, so the seam reaches it without its own client. The proactive-
   discovery fetch (#1051) joins it the same way: `capabilities/providers/discovery_source.py`
   imports `httpx` to classify connect failures, and its governed feed fetch rides
   `shared_client` from `maistro.http`, so the seam reaches it without its own client. Google
   OIDC verification (#2706) joins it the same way: `auth/google.py` imports `httpx` for the
   verifier transport contract, and its JWKS fetch rides the pooled client the OAuth core hands
   it, so the seam reaches it without its own client. The read-only GitHub worksurface boundary
   (#2808) joins it the same way: `tools/git/github_worksurface.py` imports `httpx` for typed
   error classification and routes its GitHub REST reads through `shared_client` from
   `maistro.http`, so the seam reaches it without its own client. The Builders gateway modules
   relocated into `maistro-core` (ADR-121526-610a) join the census the same way:
   `builders/responses_callable.py` imports `httpx` and builds through
   `maistro.http::sync_client` (`SyncGuardedTransport`), and `builders/model_selector.py` imports
   `httpx` only to type the caller-supplied client its model listing reads through — its probe
   and the client that probe built were retired (#2879) — so the seam reaches both without
   private client constructors.

   The last private client was `cli/_approvals.py`, a *synchronous* `httpx.Client` the async-only
   pool had nothing to lend. It now builds through `maistro.http::sync_client`, whose transports
   (`security/outbound.py::SyncGuardedTransport`) carry the same policy object and the same
   validator the pooled transports do, and it registers its operator-configured conductor origin
   as its one allowance when the client is built (#67). Refused classes now include the RFC 6598
   shared range (`100.64.0.0/10`, carrier-grade NAT) explicitly — the stdlib predicates file it
   under "shared address space" rather than "private", so no Python release this repo runs on
   names it — and the IPv6 translation forms (IPv4-mapped, 6to4, NAT64 well-known prefix) are
   covered by the stdlib predicates and pinned by tests.

   Configured destinations are allowed by exact origin (scheme, host, port), seeded from settings
   rather than a hand-maintained list, so the engine still reaches its own LiteLLM/Ollama
   gateway. An allowance names one endpoint; it does not widen to other ports on that host or to
   private addresses generally.

   Proxy egress is covered: httpx builds its own mounts from `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY`
   and each of them is wrapped, so a deployment behind a proxy is both guarded and still able to
   reach its proxy.

   Two limits, stated rather than implied: the guard resolves the name and the HTTP client
   resolves it again when it connects, so a name that answers differently between those two
   lookups is not caught; and a transport that fabricates responses (`httpx.MockTransport`, which
   is how the test suite avoids the network) is not wrapped, because it opens no socket.

2. **No dedicated tool-argument size cap.** Sentinel validates schema and permissions
   (`security/sentinel/validator.py`) but a JSON-bomb-sized tool-call argument is not rejected by
   a specific byte-size gate the way skill bodies (50 KB) and tool results (4,000 chars) are.
3. **Sentinel decision signing is process-local unless the deployment supplies a durable seed.**
   Sentinel signs every decision (allow, deny, elevate, and the gate outcomes) with Ed25519 over a
   canonical payload covering identity, scope, timestamp, policy snapshot, decision payload, the
   `inputs_hash` of the call, and the violations list. The record stores only public material —
   signature, `key_id`, algorithm, public key — and the audit table has no column for private keys
   (`security/sentinel/integrity.py`). Verification has two modes: resolving the record's own
   public key proves the row was not edited in place, while pinning an independently held
   verification-key reference (`inspect_decision(..., trusted_keys=...)`, published by
   `DecisionSigner.keyring` / `Sentinel.verification_keyring`) is what rejects a store-writing
   attacker who swaps the public key and re-signs — so production verifiers must pin. Retired public
   keys are retained for verification history and retired private keys are dropped at rotation.
   Records written before signing landed resolve to `IntegrityStatus.UNSIGNED` and are reported as
   unverifiable, never as signed. `MAISTRO_SENTINEL_SIGNING_KEY` (base64url raw 32-byte Ed25519
   seed) is read by the container at composition time to keep the same `key_id` across restarts; it
   is not persisted, and a malformed value fails startup rather than silently falling back to a
   fresh process-ephemeral key. Without that variable the default signer is still generated per
   process, so embedded verification works after restart but a pinned verifier has no stable
   reference to trust. `policy.decision` events are appended to the existing ADR-086 durable event
   log with the same public verification material; an event-log failure is logged but does not
   discard the signed audit record. Arguments rejected as non-JSON or over the resource ceiling
   have no available `inputs_hash` (empty string); the signed violation documents the refusal.
   Hashing a rejected JSON bomb must not bypass the resource gate. The existing store-level audit
   proof remains separate from the Sentinel decision envelope (`decision_signature` in SQL).
4. **InMemory stores are the default.** Learning store, audit log, quota tracker, and session
   store all default to in-memory implementations; data is lost on restart. PostgreSQL
   implementations exist under `persistence/` but require explicit `database_url` configuration —
   nothing forces the switch.
5. **PII filter is pattern-based.** `security/sentinel/pii_filter.py` is regex-driven;
   homoglyph/encoding-based evasion is only partially mitigated (Warden applies NFKD normalization
   before scanning, but the PII filter itself does not). `security/redact.py` additionally carries a
   Shannon-entropy fallback (`_looks_like_secret`, >4.0 bits/char with a mixed charset) that catches
   unknown key formats an earlier revision of this section wrongly said it lacked; that fallback
   does not extend to the PII filter. The PII filter's credential detectors beyond prefixes — the
   Slack `xox*` family, validated AWS secret access keys, and generic secret-named assignments —
   share their compiled shapes with `redact.py` through `security/secret_policy.py` (#1159), which
   is also the one field-name classifier for approval-evidence redaction
   (`capabilities/approval_store.py`); the classifier splits separator AND camel-case boundaries
   on the original spelling (`private_key`, `privateKey`, `SigningKey` all classify; a lowering
   regression that let camelCase synonyms bypass approval evidence is covered by test), and
   identifier-valued names (`aws_access_key_id`, `awsAccessKeyId`, `key_arn`) stay readable by
   policy. Both filters consume full PEM blocks — the base64 body between the BEGIN/END markers
   is the reusable credential, so redacting the header alone is not enough — and
   `Violation.detail` is redacted at construction in both `security/_types.py` and
   `types/security.py`. The shared assignment shape does not claim an unquoted value containing a
   mid-value `=` (`key=abc=def12345`) — quote such values — and never re-claims a value from the
   reserved `[REDACTED…` label namespace, which is what makes redaction idempotent across the
   multiple boundaries that apply it. The PII filter — not the log redactor — owns decoding views
   (percent/Base64) and the homoglyph fold; the entropy fallback remains log-path only.
   **Redaction covers the log pipelines only** — a secret placed
   in an HTTP response body or written directly to a file is not scrubbed.
6. **Warden's configured LLM-judge tier fails closed on uncertainty.** When L3 is invoked, only an
   exact `safe` response clears the judge. Provider errors, timeouts, empty/malformed responses,
   and partial/prose classifications are projected onto the suspicious/non-clean path and carry an
   `llm_judge_inconclusive:*` reasoning trace so classifier failure is observable rather than
   silently treated as safe. A judge that cannot be consulted at all fails closed the same way
   (`llm_judge_inconclusive:classifier_unavailable`) — with an L3 client configured, an
   unreachable classifier is uncertainty, not absence. If no L3 client is configured, Warden
   continues to rely on its deterministic layers. See `SPEC-082126-5f6a` and
   `packages/maistro-core/tests/security/warden/test_detector.py`.
7. **No content-safety / toxicity filtering.** Warden's scope is threat detection (injection,
   exfiltration, dangerous commands), not hate-speech or general content moderation.
8. **No Tier-1 or Tier-2 sandbox backend is shipped yet.** ADR-093 mandates a microVM
   (Firecracker/Kata/Hyperlight) or, at minimum, gVisor for unattended execution, with a Tier-3
   floor only for interactive/supervised sessions. A real **Tier-3** backend now ships
   (`maistro.sandbox.backends.bubblewrap`), and CI exercises it against the kernel — real
   execution, host-filesystem invisibility, timeout kill, empty network namespace — rather than
   against a fake (#76). Tiers 1 and 2 are *probed* but have no backend, so a host that can only
   reach Tier 3 **refuses** `UNTRUSTED_CODE` and `BENCHMARK_EVAL` rather than running them on the
   weakest available rung; a host with nothing refuses everything. That refusal is the current
   state of the guarantee: it is fail-closed, not satisfied. See
   [`docs/security/SANDBOX-SUPPORT-MATRIX.md`](docs/security/SANDBOX-SUPPORT-MATRIX.md). The
   SPEC-190 conformance and escape suite now ships and runs in CI (#80):
   `packages/maistro-core/tests/sandbox/test_escape_conformance.py` exercises the filesystem,
   process, namespace, device, host-socket, credential and privilege surfaces against the real
   kernel, along with memory, CPU and file-size exhaustion and post-timeout cleanup. It
   establishes that the Tier-3 guardrail is real; it does not turn Tier 3 into a boundary
   against hostile code, which is what Tiers 1 and 2 are still for.
   The Builder sandbox has the matching conformance evidence (#80, M2-B5, reconciled onto
   M2-B1's canonical selector, #2241): the production `ContainerBuilderSandbox` no longer
   carries a private Docker path — it asks the host-evidenced `maistro.sandbox` selector for
   a backend satisfying `BUILDER_AGENT`'s vm-tier floor and **refuses**
   (`NoSuitableBackendError`) without one. That fail-closed refusal is the lane-level proof
   where no vm-tier backend is evidenced: CI's `sandbox-conformance` job executes exactly
   that proof on a runner with none, then provisions a rootless userns daemon and runs the
   real `maistro-builders` image contract on it — non-root uid, `--network=none`, enforced
   `--memory`. `packages/maistro-core/tests/builders/interactive/test_container_sandbox.py`
   instantiates the production adapter everywhere: policy admission and the denylist seed boundary
   (proven not to copy `.env`, `.git/config`, `.git/hooks` or key-shaped files, and never to
   materialize what a worktree symlink points at), isolation until the explicit sync-back
   (which never brings `.git` back), path escapes, exec bridging and teardown; where the
   Kata profile is evidenced, that file's live lane asserts network default-deny and host
   isolation against the real VM. Backend conformance and escape coverage itself lives in
   `packages/maistro-core/tests/sandbox/` — filesystem, process, namespace, device,
   host-socket, credential and privilege surfaces, memory/CPU/file-size exhaustion and
   post-timeout cleanup against a real kernel, network default-deny against the namespace,
   and the construction-level credential boundary — executed in CI by the `coverage
   (no services)` producer with bubblewrap installed, and against the selected Kata VM by
   its live conformance suite where that profile is evidenced. The supported-backend matrix
   (including the builder adapter section) is
   [`docs/security/SANDBOX-SUPPORT-MATRIX.md`](docs/security/SANDBOX-SUPPORT-MATRIX.md); the
   M2-B1 reconciliation of this lane is recorded in
   [`docs/testing/inventory-notes/README.md`](docs/testing/inventory-notes/README.md) (folded slug `cr1450-develop-sync-m2b1-reconciliation`; counts in [`docs/testing/inventory/baseline.json`](docs/testing/inventory/baseline.json)).
9. **The configurable floors cover eight limits, not every cap in the inventory.** Request/webhook
   body size, rate limit and burst, the LLM circuit breaker's threshold and recovery timeout,
   and the per-principal/per-Workspace active-root-Run ceilings
   are deployment policy with an enforced floor (see *Configurable limits and their enforced
   floors* above). Everything else in the inventory — the Warden scan window and pattern timeout,
   skill body size, the learning-store caps, tool-result truncation, the grant TTLs, ADR-038's
   per-dependency `N=5, W=60s, T=30s` — is still a code constant. A deployment needing a different
   value for one of those changes code, and nothing enforces a floor on it.
10. **This document itself is new.** It was authored as part of a Wave-1 governance pass and has
    not yet been exercised by an incident or a red-team engagement against this specific text —
    treat every "✅" above as "code review confirms this exists and is tested," not "this has
    survived an attack."

---

## Reporting a vulnerability

If you discover a security vulnerability in `maistro-engine`, please report it privately rather
than opening a public issue.

- Use GitHub's private vulnerability reporting: open a draft security advisory under this
  repository's **Security** tab (`Security → Advisories → Report a vulnerability`).
- Include a description of the issue, affected component/module path, reproduction steps, and
  potential impact.
- Do not include real credentials, tokens, or production data in the report — describe the class
  of secret rather than pasting a live one.

We follow coordinated disclosure: acknowledge receipt promptly, investigate, and publish an
advisory once a fix is available or a mitigation is documented. This project has no dedicated
security team or SLA at this time — response times are best-effort.

## Known scanning carve-out: `cage/` and `eval/`

`packages/hive-conductor/{cage,eval}` are excluded from the semgrep sweep
(`security.yml`) **and** frozen by `cage-guard.yml`, which fails any PR
touching them. Those two facts together mean the code that executes
model-generated output is currently neither scanned nor modifiable through the
normal PR flow — a deliberate freeze, recorded here so it reads as a decision
rather than an oversight.

How a legitimate change lands today: a maintainer disables the `cage-guard`
requirement for the specific PR in the GitHub UI (branch-protection admin),
merges, and re-enables it. The right end state is a tailored semgrep ruleset
for these paths (the generic rules false-positive on intentional `exec`) plus
a documented override label — tracked as follow-up work, not claimed as done.
