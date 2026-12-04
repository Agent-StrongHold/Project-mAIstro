#!/usr/bin/env bash
set -euo pipefail
# Run the FULL RSI self-improvement loop with COMPLETE isolation: the agent,
# git, tests, coverage, and the whole fitness scorecard all execute inside an
# ephemeral container. The host filesystem is never touched and nothing syncs
# back — agent-authored code only ever runs in the sandbox.
#
# This is the correct isolation model. `maistro_rsi --isolation container`
# only sandboxes the agent's *edits* and then runs the tests back on the host;
# running the whole loop in-container closes that gap (and sidesteps host-OS
# quirks like Windows temp-dir permissions).
#
# Prereqs:
#   docker build -f Dockerfile.rsi-runner -t maistro-rsi-runner:latest .
#   A running LiteLLM gateway on the host at :4000 with a `code` model group.
#
# Usage:
#   tools/run_rsi_isolated.sh [CYCLES] [ENV_FILE] [MODEL] [REPORT_EVERY] [REPORT_DIR] [GENOME_MODELS] [EVOLVE_GOAL]
#     CYCLES         number of self-improvement cycles       (default 150)
#     ENV_FILE       .env with the gateway key (LITELLM_*)   (default: the install's)
#     MODEL          LiteLLM model alias for the agent       (default: code)
#     REPORT_EVERY   emit a checkpoint report every N cycles (default 5; 0 = end only)
#     REPORT_DIR     host dir to receive reports + export/   (default ./rsi-reports/<ts>)
#     GENOME_MODELS  CSV of per-model groups to evolve over — ACTIVATES UNIFIED
#                    LIVE EVOLUTION (population.db in REPORT_DIR; the population
#                    IS the roster; lineage continues across runs that share a
#                    REPORT_DIR). Empty = classic non-evolving run.
#     EVOLVE_GOAL    operator goal for the hyper-mutator     (default: test-first + spec doctrine)
#
# The baseline ratchets forward across the WHOLE run — a checkpoint is an
# observation point, not a reset — so each report covers cumulative progress and
# REPORT_DIR/export/ always holds the complete promotion set to date (harvestable,
# and recoverable if a long run is interrupted). REPORT_DIR is mounted at
# /run/reports, OUTSIDE the edited /workspace, so the agent can't see or touch it.

CYCLES="${1:-150}"
ENV_FILE="${2:-}"
MODEL="${3:-code}"
REPORT_EVERY="${4:-5}"
REPORT_DIR="${5:-}"
GENOME_MODELS="${6:-}"
EVOLVE_GOAL="${7:-Do substantive test-first work: finish contracted spec acceptance criteria and prove them with @pytest.mark.ac tests; raise ambition without lowering tdd_rigor — a feature only counts when it ships with tests written first.}"
# Model identifiers are validated HERE, before the gateway .env is mounted
# anywhere (#309). `GENOME_MODELS` used to be interpolated into a `bash -lc`
# payload that had just sourced /run/gateway.env, so one apostrophe in a model
# name executed shell beside the credentials -- and the value is network-derived,
# because the free-router step below rewrites it from a container that queried
# OpenRouter. Refusing early means a malformed roster costs an exit code while
# nothing sensitive is in reach.
#
# The grammar and its limits live in maistro_rsi.model_identifiers, which is
# testable in a way a shell regex is not; this only calls it.
# Rooted at the script rather than at $PWD: the validator has to be findable
# from wherever the wrapper was invoked, and a path that silently misses would
# turn "refuse the roster" into "skip the check".
REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PACKAGE_PATHS="packages/maistro-core/src:packages/maistro-evolve/src:packages/maistro-rsi/src:packages/maistro-bootstrap/src"
# The FILE, not `python3 -m maistro_rsi.model_identifiers`. `-m` initialises the
# package first, and `maistro_rsi/__init__` imports `coordinator` and its
# third-party dependencies -- so on a host with only this script's documented
# prerequisites (Docker and a gateway) `-m` fails before Docker ever starts and
# a perfectly valid roster exits 64. The module imports only the standard
# library precisely so running it by path needs nothing installed.
VALIDATOR="${REPO_ROOT}/packages/maistro-rsi/src/maistro_rsi/model_identifiers.py"
validate_roster() {
    # $1 = label for the error, $2 = raw roster, $3 = "single" to refuse a list.
    # Echoes the canonical form.
    local label="$1" raw="$2" mode="${3:-}" canonical
    local -a flags=(--roster "$raw")
    if [[ -z "$raw" ]]; then
        return 0
    fi
    if [[ "$mode" == single ]]; then
        flags+=(--single)
    fi
    if ! canonical="$(python3 "$VALIDATOR" "${flags[@]}" 2>&1)"; then
        echo "error: $label rejected -- $canonical" >&2
        exit 64
    fi
    printf '%s' "$canonical"
}

GENOME_MODELS="$(validate_roster GENOME_MODELS "$GENOME_MODELS")"
EMERGENCY_MODELS="$(validate_roster MAISTRO_RSI_EMERGENCY_MODELS "${MAISTRO_RSI_EMERGENCY_MODELS:-}")"
# `--single`: the downstream flag takes one model. Accepting a list here and
# refusing it in-container would move the refusal to AFTER the gateway
# credentials are mounted, which is the boundary this validation exists to sit
# in front of.
LOCAL_FALLBACK_MODEL="$(validate_roster \
    MAISTRO_RSI_LOCAL_FALLBACK_MODEL "${MAISTRO_RSI_LOCAL_FALLBACK_MODEL:-}" single)"

IMAGE="${MAISTRO_RSI_IMAGE:-maistro-rsi-runner:latest}"
# The LiteLLM gateway is published to host-loopback only (compose maps
# 127.0.0.1:4000:4000), so it is NOT reachable via host.docker.internal. Instead
# join the compose network and reach the gateway by its container name. We use
# the container name `maistro-litellm` (not the `litellm` service alias) on
# purpose: the builders agent rewrites a `://litellm:` URL to 127.0.0.1 (a
# bare-host convenience that would misfire in-container), and that pattern does
# not match `://maistro-litellm:`.
# Default to whatever network the gateway container is actually on. Compose names
# the default network `<project>_default`, which varies by layout — `maistro_default`
# for the C:\maistro install, `maistro-server_default` for a repo-root `docker
# compose up` — so hardcoding one breaks the other. The `maistro-litellm`
# container_name is fixed across layouts, so inspect it; fall back if it's not up.
NETWORK="${MAISTRO_RSI_NETWORK:-}"
if [[ -z "$NETWORK" ]]; then
    NETWORK="$(docker inspect maistro-litellm \
        --format '{{range $k,$_ := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' \
        2>/dev/null | head -1)"
    NETWORK="${NETWORK:-maistro_default}"
fi
GATEWAY_URL="${MAISTRO_RSI_GATEWAY_URL:-http://maistro-litellm:4000}"  # DevSkim: ignore DS137138 until 2027-12-31

# Default the reports dir to a timestamped host dir next to the repo, and make it
# an absolute path docker can bind-mount.
if [[ -z "$REPORT_DIR" ]]; then
    REPORT_DIR="$(pwd)/rsi-reports/$(date +%Y%m%d-%H%M%S)"
fi
mkdir -p "$REPORT_DIR"
REPORT_DIR="$(cd "$REPORT_DIR" && pwd)"

# Locate the .env holding the gateway key if not given.
if [[ -z "$ENV_FILE" ]]; then
    _legacy_env="$HOME/.maistro/maistro-engine/.env"  # legacy-name: maistro-engine — pre-rename install path
    for c in "/c/maistro/.env" "$HOME/.maistro/maistro-server/.env" "$_legacy_env" "C:/maistro/.env"; do
        [[ -f "$c" ]] && { ENV_FILE="$c"; break; }
    done
fi
[[ -f "$ENV_FILE" ]] || { echo "error: no gateway .env found (pass as arg 2)"; exit 2; }

# Windows/git-bash: docker.exe needs Windows-style mount SOURCES, and MSYS path
# conversion would otherwise rewrite the container-side mount TARGETS
# (/run/gateway.env, /run/reports) into Windows paths and silently break both
# mounts — the symptom is "stub" LLM responses (the .env never mounts) and empty
# host reports. Convert sources to mixed (C:/...) form and disable MSYS conversion
# for the docker call. No-op on Linux/macOS (cygpath absent).
ENV_MOUNT="$ENV_FILE"
REPORT_MOUNT="$REPORT_DIR"
if command -v cygpath >/dev/null 2>&1; then
    ENV_MOUNT="$(cygpath -m "$ENV_FILE")"
    REPORT_MOUNT="$(cygpath -m "$REPORT_DIR")"
    export MSYS_NO_PATHCONV=1
fi

# Scope tests/coverage to the evolve + rsi suites, excluding the optional-dep
# benchmarks tests that error at collection without their extras. Relative paths
# resolve under each candidate worktree, so the tests exercise the candidate's
# own edited source (not the container's installed copy).
TEST_CMD='python -m pytest packages/maistro-evolve/tests packages/maistro-rsi/tests --ignore=packages/maistro-evolve/tests/benchmarks -q'
COV_ARGS='packages/maistro-evolve/tests packages/maistro-rsi/tests --ignore=packages/maistro-evolve/tests/benchmarks'
COV_SOURCE='packages/maistro-evolve/src,packages/maistro-rsi/src'

# Source files to improve, one per cycle (the loop rotates through them), drawn
# from BOTH target packages.
E='packages/maistro-evolve/src/maistro_evolve'
R='packages/maistro-rsi/src/maistro_rsi'
# Improvement targets are algorithm/behavior files ONLY. The loop must never be
# allowed to edit the files that constrain or score it: the quarantine gate,
# fitness/scorecard/tournament scoring, population culling, audit log, and the
# harvest/merge PR-creation path are all deliberately EXCLUDED so a candidate
# can't weaken its own containment (RSI-containment review K-3/E-1).
TARGETS="$E/serialize.py,$E/diversity.py,$E/crossover.py,$E/mutate.py,\
$E/optimizer.py,$E/reflect.py,$E/harness.py,$E/cycle.py,$E/architecture_fit.py,\
$E/types.py,$R/competitors.py,$R/scout.py,$R/evolve_bridge.py,$R/htr.py,\
$R/coordinator.py"

# Free-router expansion (before the roster is frozen): a `openrouter/free` /
# `or-free-router` entry is a random-model SELECTOR, not a scorable model. Resolve
# it to concrete, gateway-registered $0 aliases HERE — the main run's container
# deliberately drops OPENROUTER_API_KEY, so only this step (a short-lived helper
# container that DOES see the key from the mounted .env) can hit OpenRouter-direct
# to learn each concrete pick and register it. No-op if no sentinel is present.
if [[ -n "$GENOME_MODELS" && "$GENOME_MODELS" == *free* ]]; then
    echo "  resolving free-router roster to concrete \$0 aliases (helper container)…"
    # The payload is a quoted heredoc: the HOST expands nothing in it. Every
    # candidate-controlled value crosses as an environment variable that the
    # CONTAINER's bash expands as a variable, so a quote in a model name is a
    # character in a string rather than a token in a command (#309).
    read -r -d '' FREE_ROUTER_PAYLOAD <<'INNER' || true
sed 's/\r$//' /run/gateway.env > /tmp/e.env
set -a; . /tmp/e.env; set +a
export LITELLM_URL="$RSI_GATEWAY_URL" LITELLM_BASE_URL="$RSI_GATEWAY_URL" LITELLM_PROXY_URL="$RSI_GATEWAY_URL"
source /workspace/.venv/bin/activate 2>/dev/null || true
python -m maistro_rsi.free_router --roster "$RSI_GENOME_MODELS" --free-count 2
INNER
    EXPANDED="$(docker run --rm --network "$NETWORK" \
        -v "${ENV_MOUNT}:/run/gateway.env:ro" \
        -e "PYTHONPATH=$PACKAGE_PATHS" \
        -e "RSI_GATEWAY_URL=$GATEWAY_URL" \
        -e "RSI_GENOME_MODELS=$GENOME_MODELS" \
        "$IMAGE" bash -lc "$FREE_ROUTER_PAYLOAD" 2>/dev/null | tr -d '\r' | tail -1)"
    if [[ -n "$EXPANDED" && "$EXPANDED" == *,* || "$EXPANDED" == openrouter/* ]]; then
        echo "  free-router expanded: $GENOME_MODELS -> $EXPANDED"
        # Re-validated, because THIS is the network-derived value: it is the
        # stdout of a container that just queried OpenRouter. Validating only
        # the operator's original argument would check the one string that was
        # never the threat.
        GENOME_MODELS="$(validate_roster "free-router expansion" "$EXPANDED")"
    else
        echo "  warning: free-router expansion empty; loop will fall back to DEFAULT_FREE_MODEL in-container"
    fi
fi

# RLPHD promotion review. Default ON (safe posture): a self-improving loop must
# not auto-open PRs without the review gate. This is deliberately conservative —
# a COLD review model emits a constant p=0.5 that reverts ~100% of promotions to
# flagged/ (no auto-PRs) — but "nothing auto-promotes" is the correct default for
# an experimental/opt-in subsystem. Set MAISTRO_RSI_PROMOTION_REVIEW=off to run
# fully unattended, relying only on the fitness scorecard.
PROMOTION_REVIEW="${MAISTRO_RSI_PROMOTION_REVIEW:-on}"

# Unified live evolution: GENOME_MODELS set ⇒ the population (persisted in
# REPORT_DIR/population.db, host-visible, lineage continues across runs that
# share a REPORT_DIR) is the roster. The GOAL rides in as an env var — never
# interpolate free text into the inner bash command line.
# The flags are no longer assembled here as a string to be re-split by the
# inner shell. Their VALUES cross as environment variables and the payload
# builds an argument array from them, so word-splitting stays under the control
# of quoted expansions rather than of whatever the values happen to contain.
ROSTER_SIZE="${MAISTRO_RSI_ROSTER_SIZE:-4}"

echo "RSI (full isolation) -> image=$IMAGE cycles=$CYCLES model=$MODEL gateway=$GATEWAY_URL"
echo "  reports -> $REPORT_DIR (every $REPORT_EVERY cycles)"
if [[ -n "$GENOME_MODELS" ]]; then
    echo "  UNIFIED LIVE EVOLUTION over models: $GENOME_MODELS"
    echo "  population.db persists in REPORT_DIR (same dir = same lineage)"
fi

# Keep the gateway secret OUT of the editable workspace. Mount the .env OUTSIDE
# /workspace (so the builders agent's workspace-rooted read_file/search can't
# reach it), source it into THIS process's env only, then override the URL. The
# agent's shell commands run with a curated _SAFE_ENV that doesn't inherit these
# vars, and the clone the agent edits excludes the gitignored .env — so the key
# reaches the LiteLLM call but not the agent's tools.
# Mount the reports dir RW at /run/reports — OUTSIDE /workspace, so checkpoint
# reports + the rolling export leave the container while staying invisible to the
# workspace-rooted agent tools.
# Resource + capability guardrails. This wrapper is the PRIMARY isolation tier
# for unattended runs on Windows (docker sbx's microVM path is unstable on this
# host — see the sbx-windows-blocked note); it must be more than "just a
# container." Caps are generous vs the measured ≈800MB/2cpu sequential peak —
# a runaway ceiling, not a squeeze. --cap-drop=ALL + no-new-privileges strip
# ambient privilege the agent's subprocesses never need (git/uv/pytest run
# fine without caps); --pids-limit bounds fork storms. Overridable via env for
# a beefier host. NOTE: the report-dir-hidden-from-agent property is enforced
# in depth by the run_command path guard (SandboxedShell._check_paths); the
# stronger OS backstop (non-root USER in the image + 0700 report dir) is the
# companion Dockerfile change.
MEM_LIMIT="${MAISTRO_RSI_MEMORY:-6g}"
CPU_LIMIT="${MAISTRO_RSI_CPUS:-4}"
PIDS_LIMIT="${MAISTRO_RSI_PIDS:-1024}"

# The inner command, as a quoted heredoc so the HOST expands nothing in it
# (#309). Every value it needs arrives as an environment variable below and is
# expanded by the CONTAINER's bash, inside quotes, as a variable. Nothing the
# operator or the network supplies becomes shell source -- which matters most
# here, because the first thing this payload does is source the gateway
# credentials.
#
# `RSI_GOAL` was already carried this way and is the shape the rest now
# follows; the comment beside it said "never interpolate free text into the
# inner bash command line" while the line under it interpolated the roster.
read -r -d '' MAIN_PAYLOAD <<'INNER' || true
sed 's/\r$//' /run/gateway.env > /tmp/gw.env
set -a; . /tmp/gw.env; set +a
export LITELLM_URL="$RSI_GATEWAY_URL" LITELLM_BASE_URL="$RSI_GATEWAY_URL" LITELLM_PROXY_URL="$RSI_GATEWAY_URL"
unset DB_PASSWORD LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY LANGFUSE_NEXTAUTH_SECRET LANGFUSE_SALT \
      API_KEYS OPENAI_API_KEY ANTHROPIC_API_KEY GEMINI_API_KEY MISTRAL_API_KEY \
      GROQ_API_KEY CEREBRAS_API_KEY COHERE_API_KEY NVIDIA_API_KEY OPENROUTER_API_KEY SAMBANOVA_API_KEY \
      XAI_API_KEY DEEPSEEK_API_KEY TOGETHER_API_KEY FIREWORKS_API_KEY DEEPINFRA_API_KEY 2>/dev/null || true
source /workspace/.venv/bin/activate

# Built as arrays, so word-splitting is decided by these quoted expansions
# rather than by whatever the values contain.
REVIEW=()
if [ "$RSI_PROMOTION_REVIEW" = off ]; then
    REVIEW=(--no-promotion-review)
fi
LIVE=()
if [ -n "$RSI_GENOME_MODELS" ]; then
    LIVE=(--genome-db /run/reports/population.db
          --genome-models "$RSI_GENOME_MODELS"
          --roster-size "$RSI_ROSTER_SIZE"
          --emergency-models "$RSI_EMERGENCY_MODELS"
          --local-fallback-model "$RSI_LOCAL_FALLBACK_MODEL"
          --evolve-goal "$RSI_GOAL")
fi

python -m maistro_rsi run \
    --repo /workspace \
    --test-cmd "$RSI_TEST_CMD" \
    --cycles "$RSI_CYCLES" --fitness --model "$RSI_MODEL" \
    --coverage-source "$RSI_COV_SOURCE" \
    --coverage-pytest-args "$RSI_COV_ARGS" \
    --targets "$RSI_TARGETS" \
    --agent-turns "$RSI_AGENT_TURNS" \
    --scout \
    "${REVIEW[@]}" \
    "${LIVE[@]}" \
    --report-every "$RSI_REPORT_EVERY" \
    --report-dir /run/reports \
    --export-patches /run/reports/export \
    --work-root /tmp/rsi-work
INNER

exec docker run --rm \
    --network "$NETWORK" \
    --add-host=host.docker.internal:host-gateway \
    --memory="$MEM_LIMIT" \
    --cpus="$CPU_LIMIT" \
    --pids-limit="$PIDS_LIMIT" \
    --security-opt=no-new-privileges \
    --cap-drop=ALL \
    -v "${ENV_MOUNT}:/run/gateway.env:ro" \
    -v "${REPORT_MOUNT}:/run/reports" \
    -e "RSI_GOAL=$EVOLVE_GOAL" \
    -e "PYTHONPATH=$PACKAGE_PATHS" \
    -e "RSI_GATEWAY_URL=$GATEWAY_URL" \
    -e "RSI_TEST_CMD=$TEST_CMD" \
    -e "RSI_CYCLES=$CYCLES" \
    -e "RSI_MODEL=$MODEL" \
    -e "RSI_COV_SOURCE=$COV_SOURCE" \
    -e "RSI_COV_ARGS=$COV_ARGS" \
    -e "RSI_TARGETS=$TARGETS" \
    -e "RSI_AGENT_TURNS=${MAISTRO_RSI_AGENT_TURNS:-6}" \
    -e "RSI_REPORT_EVERY=$REPORT_EVERY" \
    -e "RSI_PROMOTION_REVIEW=$PROMOTION_REVIEW" \
    -e "RSI_GENOME_MODELS=$GENOME_MODELS" \
    -e "RSI_ROSTER_SIZE=$ROSTER_SIZE" \
    -e "RSI_EMERGENCY_MODELS=$EMERGENCY_MODELS" \
    -e "RSI_LOCAL_FALLBACK_MODEL=$LOCAL_FALLBACK_MODEL" \
    "$IMAGE" \
    bash -lc "$MAIN_PAYLOAD"
