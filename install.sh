#!/usr/bin/env bash
set -euo pipefail

# maistro-server local installer.
#
# This script is intentionally conservative:
#   - it asks feature/deployment questions through maistro-install when a TTY exists;
#   - it preserves existing .env files and appends only missing runtime keys;
#   - it binds services to localhost by default;  # DevSkim: ignore DS162092 until 2027-12-31
#   - it starts the checked-out source tree with docker/podman compose.

# Where this script lives, so its helpers resolve whatever the caller's cwd is.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Effective port configuration (#361) resolves in one place, with Compose
# interpolation's own precedence:
#   1. process environment (explicit override)
#   2. $ENV_FILE (what Compose reads when the environment is unset)
#   3. these defaults
# BIND_HOST/PORT below are the *requested* values used when writing a fresh
# .env; resolve_effective_config() recomputes the effective set after
# sync_env_file, and every consumer (the compose invocation, health probes,
# the first-run bootstrap callback, printed URLs) reads only that resolved
# set — then start_engine reads the published mapping back from compose
# before polling, so what is probed and printed is what compose bound.
# The loopback bind is the supported local-install posture, not debug code
# (devskim DS162092 matches the literal below).
DEFAULT_BIND_HOST="127.0.0.1" # devskim: ignore DS162092 until 2027-12-31
DEFAULT_ENGINE_PORT="8000"
DEFAULT_CONDUCTOR_PORT="8101"

COMPOSE_FILE="${MAISTRO_COMPOSE_FILE:-docker-compose.yml}"
ENV_FILE="${MAISTRO_ENV_FILE:-.env}"
BIND_HOST="${MAISTRO_BIND_HOST:-$DEFAULT_BIND_HOST}"
PORT="${MAISTRO_PORT:-$DEFAULT_ENGINE_PORT}"
PLAN_DIR="${MAISTRO_INSTALL_PLAN_DIR:-.maistro-install}"
ANSWERS_FILE="${MAISTRO_INSTALL_ANSWERS:-}"
SKIP_WIZARD="${MAISTRO_SKIP_WIZARD:-0}"
START_STACK="${MAISTRO_START_STACK:-1}"
AUTO_INSTALL_DEPS="${MAISTRO_AUTO_INSTALL_DEPS:-0}"
MACOS_RUNTIME="${MAISTRO_MACOS_RUNTIME:-}"
INSTALL_CLI="${MAISTRO_INSTALL_CLI:-1}"
OPEN_BROWSER="${MAISTRO_OPEN_BROWSER:-1}"

# How this install was launched — recorded so `maistro upgrade` can report it.
# get.sh sets MAISTRO_INSTALL_SURFACE=curl; a direct `./install.sh` is a checkout.
INSTALL_SURFACE="${MAISTRO_INSTALL_SURFACE:-checkout}"
# Marker an archive install leaves at the install root (get.sh writes it;
# install.sh reads it to classify archive vs. source-tree upgrades).
ARCHIVE_MARKER="${MAISTRO_ARCHIVE_MARKER:-.maistro-archive-install}"

# Docker API floor the embedded docker CLI can negotiate (Engine 25 exposes
# API 1.44; Engine 24 tops out at 1.43). The engine images COPY the CLI from
# docker:29-cli, whose floor rose with the go1.26.8 toolchain rebuild that
# fixed CVE-2025-68121 (+21 HIGHs) in the previously embedded go1.22.11 CLI.
MIN_DOCKER_API_VERSION="1.44"

# Compose floor the stack's schema needs. The compose files use conditional
# `depends_on` (service_healthy / service_completed_successfully), healthcheck
# wiring and secrets — Compose v2 features the legacy python `docker-compose`
# (v1, EOL) cannot parse, which is why install.sh no longer falls back to it
# (#407). The floor is a preflight convenience, not the real contract: when a
# front-end hides a parseable version, the schema-parse probe in
# ensure_compose_supported decides instead.
MIN_COMPOSE_VERSION="2.17.0"

# Container tag the generated image_pull compose pins to (E5/#298). get.sh
# exports this to match the release it just checked out; when install.sh is run
# directly out of a tree, derive it from the tag that tree is sitting on so a
# `git checkout v1.0.0 && ./install.sh` also pins correctly. `latest` is the
# fallback for a branch checkout, where no published image corresponds to the
# working tree anyway.
resolve_image_tag() {
    local tag=""
    if command -v git >/dev/null 2>&1 && git rev-parse --git-dir >/dev/null 2>&1; then
        tag="$(git describe --tags --exact-match 2>/dev/null || true)"
    fi
    printf '%s\n' "${tag:-latest}"
}
MAISTRO_IMAGE_TAG="${MAISTRO_IMAGE_TAG:-$(resolve_image_tag)}"
export MAISTRO_IMAGE_TAG

OS_NAME="$(uname -s)"
ARCH="$(uname -m)"
CHOSEN_RUNTIME=""

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

PYTHON_CMD=()
UV_CMD=()
COMPOSE_CMD=()
COMPOSE_FILES=()

info() { echo -e "${BLUE}[maistro]${NC} $*"; }
ok() { echo -e "${GREEN}[ok]${NC} $*"; }
warn() { echo -e "${YELLOW}[warn]${NC} $*"; }
fail() { echo -e "${RED}[error]${NC} $*" >&2; exit 1; }

is_macos() { [[ "$OS_NAME" == "Darwin" ]]; }

# True inside a WSL2 (or WSL1) distro. WSL sets WSL_DISTRO_NAME/WSL_INTEROP;
# /proc/version also names the Microsoft-patched kernel on every WSL release.
is_wsl() {
    [[ -n "${WSL_DISTRO_NAME:-}" || -n "${WSL_INTEROP:-}" ]] && return 0
    grep -qi "microsoft" /proc/version 2>/dev/null
}

# Ask a yes/no question. Returns 0 for yes. Honours MAISTRO_AUTO_INSTALL_DEPS=1
# for non-interactive runs; refuses (returns 1) when there is no terminal.
confirm() {
    local prompt="$1"
    if [[ "$AUTO_INSTALL_DEPS" == "1" || "$AUTO_INSTALL_DEPS" == "true" ]]; then
        info "$prompt -> auto-confirmed (MAISTRO_AUTO_INSTALL_DEPS)"
        return 0
    fi

    local reply
    if [[ -t 0 ]]; then
        read -r -p "$prompt [y/N] " reply
    elif [[ -r /dev/tty ]]; then
        read -r -p "$prompt [y/N] " reply < /dev/tty
    else
        warn "No interactive terminal to confirm: $prompt"
        warn "Re-run with MAISTRO_AUTO_INSTALL_DEPS=1 to allow automatic installation."
        return 1
    fi
    [[ "$reply" =~ ^[Yy]([Ee][Ss])?$ ]]
}

usage() {
    cat <<EOF
Usage: ./install.sh [options]

Options:
  --answers-file PATH  Use a maistro-install answers YAML file instead of prompts.
  --skip-wizard       Skip the feature/deployment questionnaire.
  --no-start          Generate/repair files but do not start compose.
  --no-cli            Do not install the host 'maistro' CLI (builders TUI).
  --no-open           Do not open the Conductor UI in a browser when ready.
  --plan-dir PATH     Directory for materialized install plan artifacts.
  -h, --help          Show this help.

Environment:
  MAISTRO_DIR, MAISTRO_PORT, HIVE_PORT, MAISTRO_BIND_HOST, MAISTRO_INSTALL_ANSWERS,
  MAISTRO_SKIP_WIZARD, MAISTRO_START_STACK, MAISTRO_COMPOSE_FILE,
  MAISTRO_AUTO_INSTALL_DEPS (1 = install deps on macOS without prompting),
  MAISTRO_MACOS_RUNTIME (colima | docker-desktop = preselect, skip the prompt),
  MAISTRO_INSTALL_CLI (0 = do not install the host 'maistro' CLI),
  MAISTRO_OPEN_BROWSER (0 = do not open the Conductor UI when ready),
  MAISTRO_IMAGE_TAG (container tag the image_pull compose pins to; defaults to
    the release tag this checkout sits on, else 'latest'),
  MAISTRO_COMPOSE_PROFILES (space/comma-separated Compose profiles to activate,
    e.g. "llm,data" — an override that assigns services to profiles starts
    nothing until its profiles are active),
  MAISTRO_PRINT_COMPOSE_CONFIG (1 = also print the fully rendered Compose
    config before startup; it includes credentials interpolated from .env),
  MAISTRO_SOURCE_URL (upstream repo URL recorded in the install manifest for
    archive checkouts; get.sh sets it, since archives carry no git metadata).

  docker-compose.override.yml: when present at the repo root it is included
  explicitly in this installer's compose invocation (which uses -f files, so
  Compose's own automatic override loading never applies), after the base
  file and the wizard's plan override — but only when the invoking user owns
  it and it is not group/world-writable; anything else aborts the install.

  Ports and the bind address resolve like Compose interpolation: the process
  environment wins, then the .env file, then the built-in defaults (engine
  8000, Conductor 8101, the loopback bind default). The installer reads
  the published mapping back from compose before health polling, so the
  probes and the printed URLs always follow the effective ports.

macOS:
  When no container runtime is found, the installer asks whether to install
  Docker Desktop or Colima (via Homebrew) and starts it. Existing Docker
  Desktop / Colima installs are detected and started instead of reinstalling.

Windows:
  There is no native Windows path for this script — it needs bash. Run
  get.ps1 from PowerShell first; it sets up WSL2 + Ubuntu (handling the
  required reboot) and then runs this installer inside the distro.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --answers-file)
            [[ $# -ge 2 ]] || fail "--answers-file requires a path"
            ANSWERS_FILE="$2"
            shift 2
            ;;
        --skip-wizard)
            SKIP_WIZARD=1
            shift
            ;;
        --no-start)
            START_STACK=0
            shift
            ;;
        --no-cli)
            INSTALL_CLI=0
            shift
            ;;
        --no-open)
            OPEN_BROWSER=0
            shift
            ;;
        --plan-dir)
            [[ $# -ge 2 ]] || fail "--plan-dir requires a path"
            PLAN_DIR="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            fail "Unknown option: $1"
            ;;
    esac
done

# --- answers-file preflight (issue #409) ------------------------------------
#
# Validate the answers contract before anything is installed, so an unattended
# run fails once with every problem named instead of after a mutation it
# cannot take back. get.ps1 runs the equivalent checks on the Windows side
# before WSL2 setup or an elevation prompt; this is the common mutation point
# for both entrypoints. Schema-level unknown-key and type validation happens
# in maistro-install (InstallAnswersV1, extra="forbid") once Python is up;
# everything checkable without it is checked here.
ANSWERS_PROBLEMS=()
if [[ -n "$ANSWERS_FILE" ]]; then
    if [[ "$SKIP_WIZARD" == "1" || "$SKIP_WIZARD" == "true" ]]; then
        ANSWERS_PROBLEMS+=(
            "--answers-file is set together with --skip-wizard (or MAISTRO_SKIP_WIZARD=1): a skipped questionnaire never reads the answers file, so the install would silently ignore it. Remove one of the two."
        )
    fi
    if [[ -d "$ANSWERS_FILE" ]]; then
        ANSWERS_PROBLEMS+=(
            "answers file '$ANSWERS_FILE' is a directory. Pass the YAML file itself (template: docs/install/examples/answers-v1-minimal.yaml)."
        )
    elif [[ ! -f "$ANSWERS_FILE" ]]; then
        ANSWERS_PROBLEMS+=(
            "answers file '$ANSWERS_FILE' does not exist (cwd: $PWD). Pass the path to a v1 answers file (template: docs/install/examples/answers-v1-minimal.yaml), or drop --answers-file to install interactively."
        )
    fi
fi
if [[ ${#ANSWERS_PROBLEMS[@]} -gt 0 ]]; then
    for problem in "${ANSWERS_PROBLEMS[@]}"; do
        echo -e "${RED}[error]${NC} $problem" >&2
    done
    exit 1
fi

# The user-owned Python/uv bootstrap contract (#1821): uv first (its official
# standalone installer needs neither Python nor pip), then a helper interpreter
# (3.11+ floor) reused from the host or provisioned by uv — with the wizard
# package's separate 3.12+ requirement validated by ensure_package_python, so
# an accepted helper interpreter is never reported as satisfying package
# execution. Defined in one place, shared with get.sh's legacy migration:
# shellcheck source=scripts/bootstrap-runtime.sh
source "$SCRIPT_DIR/scripts/bootstrap-runtime.sh"

random_secret() {
    local prefix="${1:-}"
    local bytes="${2:-32}"
    "${PYTHON_CMD[@]}" - "$prefix" "$bytes" <<'PY'
import secrets
import sys

prefix = sys.argv[1]
size = int(sys.argv[2])
print(prefix + secrets.token_urlsafe(size))
PY
}

env_has() {
    local key="$1"
    [[ -f "$ENV_FILE" ]] && grep -qE "^${key}=" "$ENV_FILE"
}

env_get() {
    local key="$1"
    if [[ -f "$ENV_FILE" ]]; then
        grep -E "^${key}=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- || true
    fi
}

# --- One resolved port configuration (#361) ---------------------------------
# Compose interpolates ${MAISTRO_BIND_HOST}, ${MAISTRO_PORT} and ${HIVE_PORT}
# from the process environment first, then the .env file, then its in-file
# default. The installer used to read only the process environment, so a port
# customized in .env started correctly and then failed health polling and
# printed the wrong URL. Every installer consumer now reads one resolution
# with Compose's own precedence, and start_engine reads the published
# mapping back from compose before polling.

# Match Compose's env-file parsing for the values this installer resolves:
# an inline comment counts only when a whitespace precedes the '#', and one
# level of matching quotes is removed.
normalize_env_value() {
    local value
    value="$(printf '%s' "$1" | sed -e 's/[[:space:]]\{1\}[[:space:]]*#.*$//' -e 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    case "$value" in
        \"*\") value="${value#\"}"; value="${value%\"}" ;;
        \'*\') value="${value\'}"; value="${value%\'}" ;;
    esac
    printf '%s\n' "$value"
}

# Resolve Compose interpolation over one normalized value (#361 review):
# ${NAME}, ${NAME:-default}, ${NAME-default} and $NAME, resolved the way
# Compose does -- process environment first, then $ENV_FILE -- so an existing
# .env line like MAISTRO_PORT=${DEV_PORT:-9001} validates as 9001 instead of
# failing port validation on the literal expression. `$$` is Compose's
# literal-$ escape. One pass over the value: substituted text is not
# re-scanned, matching Compose. $self names the key currently being resolved,
# so a .env self-reference like HIVE_PORT=\${HIVE_PORT:-9101} falls through to
# its default instead of reading back its own expression. An unbalanced ${ is
# left literal -- Compose rejects it at parse time -- and the numeric port
# check below still refuses anything unresolved.
resolve_compose_value() {
    local self="$1" value="$2" out="" rest="$2" sentinel=$'\x01'
    local head body name op default resolved present
    value="${value//\$\$/$sentinel}"
    rest="$value"
    while [[ "$rest" == *'$'* ]]; do
        head="${rest%%\$*}"
        rest="${rest#*\$}"
        case "$rest" in
            '{'*)
                body="${rest#\{}"
                case "$body" in
                    *'}'*) body="${body%%\}*}"; rest="${rest#*\}}" ;;
                    *) out+="${head}\${"; rest="${rest#\{}"; break ;;
                esac
                name="${body%%:-*}"
                if [[ "$name" == "$body" ]]; then
                    name="${body%%-*}"
                    if [[ "$name" == "$body" ]]; then
                        op=""; default=""
                    else
                        op="-"; default="${body#"$name"-}"
                    fi
                else
                    op=":-"; default="${body#"$name":-}"
                fi
                if [[ ! "$name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
                    out+="${head}\${${body}}"
                    continue
                fi
                present=0; resolved=""
                if [[ "$name" == "$self" ]]; then
                    : # self-reference: never read the key's own .env entry
                elif [[ -n "${!name+x}" ]]; then
                    present=1; resolved="${!name}"
                elif env_has "$name"; then
                    resolved="$(normalize_env_value "$(env_get "$name" || true)")"
                    present=1
                fi
                case "$op" in
                    ':-') [[ -z "$resolved" ]] && resolved="$default" ;;
                    '-')  (( present )) || resolved="$default" ;;
                    *)    (( present )) || resolved="" ;;
                esac
                out+="${head}${resolved}"
                ;;
            [A-Za-z_]*)
                [[ "$rest" =~ ^([A-Za-z_][A-Za-z0-9_]*)(.*)$ ]]
                name="${BASH_REMATCH[1]}"
                rest="${BASH_REMATCH[2]}"
                resolved=""
                if [[ "$name" != "$self" ]]; then
                    if [[ -n "${!name+x}" ]]; then
                        resolved="${!name}"
                    elif env_has "$name"; then
                        resolved="$(normalize_env_value "$(env_get "$name" || true)")"
                    fi
                fi
                out+="${head}${resolved}"
                ;;
            *)
                out+="${head}\$"
                if [[ -n "$rest" ]]; then
                    out+="${rest:0:1}"
                    rest="${rest:1}"
                fi
                ;;
        esac
    done
    value="${out}${rest}"
    printf '%s\n' "${value//"$sentinel"/\$}"
}

# Resolve one setting with Compose interpolation's precedence: process
# environment, then $ENV_FILE, then the documented default.
setting_value() {
    local key="$1" default="$2" value=""
    if [[ -n "${!key:-}" ]]; then
        printf '%s\n' "${!key}"
        return 0
    fi
    value="$(normalize_env_value "$(env_get "$key" || true)")"
    if [[ -n "$value" ]]; then
        value="$(resolve_compose_value "$key" "$value")"
        # An entry that resolves to nothing (e.g. ${MISSING:-}) falls through
        # to the default, like a blank .env line does.
        if [[ -n "$value" ]]; then
            printf '%s\n' "$value"
            return 0
        fi
    fi
    printf '%s\n' "$default"
}

# Where a setting's effective value came from. Non-secret by construction —
# this exact string is printed in the port diagnostics (#361).
setting_source() {
    local key="$1"
    if [[ -n "${!key:-}" ]]; then
        printf 'environment %s' "$key"
        return 0
    fi
    if [[ -n "$(normalize_env_value "$(env_get "$key" || true)")" ]]; then
        printf '.env %s' "$key"
        return 0
    fi
    printf 'default'
}

# A resolved port must be a number Compose will accept. A bad value fails
# here, naming its source, instead of surfacing later as a false health
# failure or a wrong printed URL (#361). The bounds check parses in base 10
# explicitly: bare arithmetic would read leading zeroes as octal, so `08`
# only failed via an "value too great for base" diagnostic and `00065536`
# slipped through as octal 27486.
validate_port_value() {
    local key="$1" value="$2" source_label="$3"
    if [[ ! "$value" =~ ^[0-9]+$ ]] || ((10#$value < 1 || 10#$value > 65535)); then
        fail "Port setting ${key} resolved to '${value}' (source: ${source_label}); expected a number between 1 and 65535."
    fi
}

# Compose's host-address:port syntax brackets IPv6 literals ([::1]:8000:8000).  # DevSkim: ignore DS162092 until 2027-12-31
# Bracket a bare literal so the same value works for the compose mapping and
# the printed URLs; anything else (IPv4, a bracketed literal, a hostname)
# passes through unchanged.
normalize_bind_host() {
    local host="$1"
    if [[ "$host" == *:* && "$host" != \[* ]]; then
        host="[${host}]"
    fi
    printf '%s\n' "$host"
}

http_base_url() {
    local host="$1" port="$2"
    if [[ "$host" == *:* && "$host" != \[* ]]; then
        host="[${host}]"
    fi
    # The printed/probed URL is the operator's own bind address; TLS terminates
    # at an optional fronting proxy, so the local scheme is http by design
    # (devskim DS137138 matches the scheme literal below).
    printf 'http://%s:%s' "$host" "$port" # devskim: ignore DS137138 until 2027-12-31
}

refresh_base_urls() {
    ENGINE_BASE_URL="$(http_base_url "$ENGINE_BIND_HOST" "$ENGINE_PORT")"
    CONDUCTOR_BASE_URL="$(http_base_url "$ENGINE_BIND_HOST" "$CONDUCTOR_PORT")"
}

# The one resolved port configuration (#361). Sets ENGINE_BIND_HOST,
# ENGINE_PORT, CONDUCTOR_PORT (+ ENGINE_BASE_URL / CONDUCTOR_BASE_URL) and
# exports them for the compose invocation, so interpolation, probes,
# callbacks, and printed URLs cannot disagree about a port. Diagnostics name
# the non-secret source of each value.
resolve_effective_config() {
    local bind_source port_source conductor_source
    bind_source="$(setting_source MAISTRO_BIND_HOST)"
    port_source="$(setting_source MAISTRO_PORT)"
    conductor_source="$(setting_source HIVE_PORT)"

    ENGINE_BIND_HOST="$(normalize_bind_host "$(setting_value MAISTRO_BIND_HOST "$DEFAULT_BIND_HOST")")"
    ENGINE_PORT="$(setting_value MAISTRO_PORT "$DEFAULT_ENGINE_PORT")"
    validate_port_value MAISTRO_PORT "$ENGINE_PORT" "$port_source"
    CONDUCTOR_PORT="$(setting_value HIVE_PORT "$DEFAULT_CONDUCTOR_PORT")"
    validate_port_value HIVE_PORT "$CONDUCTOR_PORT" "$conductor_source"

    export MAISTRO_BIND_HOST="$ENGINE_BIND_HOST"
    export MAISTRO_PORT="$ENGINE_PORT"
    export HIVE_PORT="$CONDUCTOR_PORT"
    refresh_base_urls

    info "Engine bind address ${ENGINE_BIND_HOST} (source: ${bind_source})"
    info "Engine port ${ENGINE_PORT} (source: ${port_source})"
    info "Conductor port ${CONDUCTOR_PORT} (source: ${conductor_source})"
}

# Read the published host port back from the compose front-end (#361): the
# authoritative answer to which port the stack actually bound, including any
# override file's remap (the mechanism a reverse-proxy-fronted deployment
# exercises too). Echoes the front-end's host:port and returns 0; returns 1
# when it cannot answer (container not up, unsupported subcommand) and the
# caller falls back to the resolved configuration, saying so.
compose_published_port() {
    local service="$1" private_port="$2"
    "${COMPOSE_CMD[@]}" "${COMPOSE_FILES[@]}" port "$service" "$private_port" 2>/dev/null
}

# Compose's `port` front-end reports wildcard bindings (0.0.0.0, [::]) that a  # DevSkim: ignore DS162092 until 2027-12-31
# browser cannot open; loopback is the address that reaches them. A concrete
# host is kept as-is, so a mapping like 127.0.0.2:9005 from an override file
# probes and prints at 127.0.0.2, the address the stack actually bound.
binding_host_for_urls() {
    case "$1" in
        # Rewriting the wildcard to loopback is the point of this branch, not
        # debug code (devskim DS162092 matches the literal below).
        0.0.0.0|::|\[::\]) printf '127.0.0.1\n' ;; # devskim: ignore DS162092 until 2027-12-31
        *) printf '%s\n' "$1" ;;
    esac
}

# Poll what compose actually bound, not what we resolved (#361). A successful
# read-back overrides the resolved host and port; a failed one keeps the
# resolution and says why. The wildcard address a front-end reports for an
# any-host binding becomes loopback; a concrete host from the mapping is
# retained verbatim so probes and printed URLs cannot disagree with Compose.
read_back_effective_ports() {
    local published engine_read=false conductor_read=false

    published="$(compose_published_port maistro-server 8000 || true)"
    if [[ -n "$published" ]]; then
        ENGINE_BIND_HOST="$(binding_host_for_urls "${published%:*}")"
        ENGINE_PORT="${published##*:}"
        validate_port_value MAISTRO_PORT "$ENGINE_PORT" "compose mapping (${published})"
        engine_read=true
    fi

    published="$(compose_published_port hive-conductor 8101 || true)"
    if [[ -n "$published" ]]; then
        ENGINE_BIND_HOST="$(binding_host_for_urls "${published%:*}")"
        CONDUCTOR_PORT="${published##*:}"
        validate_port_value HIVE_PORT "$CONDUCTOR_PORT" "compose mapping (${published})"
        conductor_read=true
    fi

    if [[ "$engine_read" == true || "$conductor_read" == true ]]; then
        refresh_base_urls
        export MAISTRO_BIND_HOST="$ENGINE_BIND_HOST"
        export MAISTRO_PORT="$ENGINE_PORT"
        export HIVE_PORT="$CONDUCTOR_PORT"
    fi

    [[ "$engine_read" == true ]] \
        || warn "Could not read the engine's published port back from compose; polling the resolved configuration (${ENGINE_PORT})."
    [[ "$conductor_read" == true ]] \
        || warn "Could not read the Conductor's published port back from compose; polling the resolved configuration (${CONDUCTOR_PORT})."

    info "Probing engine at ${ENGINE_BASE_URL} and Conductor at ${CONDUCTOR_BASE_URL}."
}

# Every write to $ENV_FILE goes through scripts/secret_env.py (#357).
#
# `printf >>` and `cat >` create the file under the caller's umask -- 0644 on a
# typical system -- and the old code narrowed it with `chmod 600` only after
# every secret had already been written. Any process that could read the
# directory could read the credentials in that window, and a crash inside it
# left them world-readable for good.
#
# The helper creates a new file with O_CREAT|O_EXCL at 0600 and replaces an
# existing one through a same-directory temp file, so the mode is never wider
# than 0600 and an interrupted run leaves the previous file intact.
# Usage: secret_env_run <command> [args...]   -- $ENV_FILE is inserted as the
# path argument the CLI expects immediately after the command.
secret_env_run() {
    local command="$1"
    shift
    ensure_python
    "${PYTHON_CMD[@]}" "$SCRIPT_DIR/scripts/secret_env.py" "$command" "$ENV_FILE" "$@"
}

append_env_once() {
    local key="$1"
    local value="$2"
    if ! env_has "$key"; then
        secret_env_run append-once -- "$key" "$value"
    fi
}

# Like append_env_once but also replaces an existing blank value in place.
# Use for secrets that compose requires non-empty; a prior install may have
# written the key with an empty value as a placeholder.
fill_env_value() {
    # `--` ends option parsing: a generated or carried-over value may start
    # with '-' (random_secret emits urlsafe text), and argparse would read
    # such a value as an option string — "the following arguments are
    # required: value" on ~1 run in 8 before this marker was here.
    secret_env_run set-key --only-if-blank -- "$1" "$2"
}

# Ensure API_KEYS (a JSON array) contains token. Preserves other existing keys.
ensure_api_keys_contains() {
    secret_env_run ensure-api-keys -- "$1"
}

# Insert or replace a key in $ENV_FILE. Unlike append_env_once this keeps the
# key's position and overwrites whatever value is there.
set_env_value() {
    secret_env_run set-key -- "$1" "$2"
}

# Drop a key's line from $ENV_FILE if present (#402 renames). No-op when the
# key is absent, so the ordinary re-run never rewrites the file.
remove_env_key() {
    secret_env_run remove-key -- "$1"
}

append_provider_placeholders() {
    local key
    for key in \
        OPENAI_API_KEY \
        ANTHROPIC_API_KEY \
        GEMINI_API_KEY \
        CEREBRAS_API_KEY \
        COHERE_API_KEY \
        GROQ_API_KEY \
        MISTRAL_API_KEY \
        NVIDIA_API_KEY \
        OPENROUTER_API_KEY \
        SAMBANOVA_API_KEY \
        XAI_API_KEY \
        DEEPSEEK_API_KEY \
        TOGETHER_API_KEY \
        FIREWORKS_API_KEY \
        DEEPINFRA_API_KEY
    do
        append_env_once "$key" ""
    done
}

# The mode is established at creation now, not here (#357). This remains as a
# check: if the file somehow is not 0600 and owned by this user, say so loudly
# rather than assume. `check` never rewrites the file, so a refusal here is
# information, not a repair that might mask the cause.
verify_env_file() {
    secret_env_run check \
        || warn "$ENV_FILE did not pass the credential-file safety check above."
}

write_new_env() {
    local token router_key delegation_key db_pass litellm_key langfuse_secret langfuse_salt
    token="$(random_secret "" 32)"
    router_key="$(random_secret "" 32)"
    delegation_key="$(random_secret "" 32)"
    db_pass="$(random_secret "" 24)"
    litellm_key="$(random_secret "sk-" 32)"
    langfuse_secret="$(random_secret "" 32)"
    langfuse_salt="$(random_secret "" 24)"

    # Piped into `create`, which makes the file with O_CREAT|O_EXCL at 0600.
    # Exclusive on purpose: sync_env_file only calls this when the file is
    # absent, so a file appearing in between is something else writing to
    # the same path and must not be clobbered with credentials.
    secret_env_run create <<EOF
# Generated by install.sh. Do not commit this file.
# Regenerate with: rm .env && ./install.sh

# API access
# MAISTRO_ROUTER_API_KEY is the Conductor's credential for calling the engine:
# the conductor presents it as a bearer token and the engine matches it against
# the secret half of the API_KEYS entry below. Nothing reads MAISTRO_ACCESS_TOKEN
# (#402 removed that alias), so the credential lives under its consumer's name.
MAISTRO_ROUTER_API_KEY=${token}
API_KEYS=["conductor:${token}"]
ADMIN_API_KEYS=[]
ROUTER_API_KEY=${router_key}
TASK_DELEGATION_KEY=${delegation_key}
REQUIRE_AUTH=true
MAISTRO_BIND_HOST=${BIND_HOST}
MAISTRO_PORT=${PORT}
HIVE_PORT=${HIVE_PORT:-$DEFAULT_CONDUCTOR_PORT}

# Database
POSTGRES_PASSWORD=${db_pass}
DB_PASSWORD=${db_pass}
DATABASE_URL=postgresql://maistro:${db_pass}@postgres:5432/maistro

# LiteLLM gateway
LITELLM_MASTER_KEY=${litellm_key}
LITELLM_URL=http://litellm:4000  # DevSkim: ignore DS137138 until 2027-12-31
LITELLM_BASE_URL=http://litellm:4000  # DevSkim: ignore DS137138 until 2027-12-31
LITELLM_PROXY_URL=http://litellm:4000  # DevSkim: ignore DS137138 until 2027-12-31
LITELLM_API_BASE=http://litellm:4000/v1  # DevSkim: ignore DS137138 until 2027-12-31
LITELLM_API_KEY=${litellm_key}
LITELLM_PROXY_KEY=${litellm_key}

# Default model aliases. Change after adding at least one provider key below.
DEFAULT_MODEL=gemini/gemini-2.5-flash
CHAT_DEFAULT_MODEL=gemini/gemini-2.5-flash
MAISTRO_BUILDERS_MODEL=gemini/gemini-2.5-flash

# Langfuse
LANGFUSE_NEXTAUTH_SECRET=${langfuse_secret}
LANGFUSE_SALT=${langfuse_salt}
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=

# Provider API keys. Leave blank for providers you do not use.
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
GEMINI_API_KEY=
CEREBRAS_API_KEY=
COHERE_API_KEY=
GROQ_API_KEY=
MISTRAL_API_KEY=
NVIDIA_API_KEY=
OPENROUTER_API_KEY=
SAMBANOVA_API_KEY=
XAI_API_KEY=
DEEPSEEK_API_KEY=
TOGETHER_API_KEY=
FIREWORKS_API_KEY=
DEEPINFRA_API_KEY=

# Evolve / benchmark defaults
BENCHMARK_FIDELITY=proxy
EOF

    verify_env_file
    ok "Generated $ENV_FILE with local credentials."
}

repair_existing_env() {
    local token router_key delegation_key db_pass litellm_key

    warn "$ENV_FILE exists; preserving values and appending missing installer keys."

    # #402 rename: the conductor's engine credential used to be written as
    # MAISTRO_ACCESS_TOKEN. Carry the existing value over to its real name
    # rather than rotating it, so clients already presenting the token keep
    # authenticating, then delete the old line -- a dead credential-shaped
    # alias in .env is exactly the false confidence #402 removes.
    token="$(env_get MAISTRO_ROUTER_API_KEY)"
    if [[ -z "$token" ]]; then
        token="$(env_get MAISTRO_ACCESS_TOKEN)"
    fi
    if [[ -z "$token" ]]; then
        token="$(random_secret "" 32)"
    fi
    fill_env_value MAISTRO_ROUTER_API_KEY "$token"
    remove_env_key MAISTRO_ACCESS_TOKEN

    router_key="$(env_get ROUTER_API_KEY)"
    if [[ -z "$router_key" ]]; then
        router_key="$(random_secret "" 32)"
        fill_env_value ROUTER_API_KEY "$router_key"
    fi

    delegation_key="$(env_get TASK_DELEGATION_KEY)"
    if [[ -z "$delegation_key" ]]; then
        delegation_key="$(random_secret "" 32)"
        fill_env_value TASK_DELEGATION_KEY "$delegation_key"
    fi

    db_pass="$(env_get DB_PASSWORD)"
    if [[ -z "$db_pass" ]]; then
        db_pass="$(env_get POSTGRES_PASSWORD)"
    fi
    if [[ -z "$db_pass" ]]; then
        db_pass="$(random_secret "" 24)"
    fi

    litellm_key="$(env_get LITELLM_MASTER_KEY)"
    if [[ -z "$litellm_key" ]]; then
        litellm_key="$(random_secret "sk-" 32)"
    fi

    # API_KEYS is the server's actual auth list; ensure our token is in it
    # even if the key already existed (blank or with other entries). #843:
    # every entry needs an explicit principal — the installer's key is the
    # Conductor service's credential. Migrate a legacy plain entry written by
    # an older install (same secret, now attributed), then ensure membership.
    secret_env_run migrate-api-keys -- "$token" "conductor"
    ensure_api_keys_contains "conductor:${token}"
    append_env_once ADMIN_API_KEYS "[]"
    append_env_once REQUIRE_AUTH "true"
    append_env_once MAISTRO_BIND_HOST "$BIND_HOST"
    append_env_once MAISTRO_PORT "$PORT"
    append_env_once HIVE_PORT "${HIVE_PORT:-$DEFAULT_CONDUCTOR_PORT}"
    append_env_once POSTGRES_PASSWORD "$db_pass"
    fill_env_value DB_PASSWORD "$db_pass"
    append_env_once DATABASE_URL "postgresql://maistro:${db_pass}@postgres:5432/maistro"
    fill_env_value LITELLM_MASTER_KEY "$litellm_key"
    append_env_once LITELLM_URL "http://litellm:4000"  # DevSkim: ignore DS137138 until 2027-12-31
    append_env_once LITELLM_BASE_URL "http://litellm:4000"  # DevSkim: ignore DS137138 until 2027-12-31
    append_env_once LITELLM_PROXY_URL "http://litellm:4000"  # DevSkim: ignore DS137138 until 2027-12-31
    append_env_once LITELLM_API_BASE "http://litellm:4000/v1"  # DevSkim: ignore DS137138 until 2027-12-31
    fill_env_value LITELLM_API_KEY "$litellm_key"
    fill_env_value LITELLM_PROXY_KEY "$litellm_key"
    append_env_once DEFAULT_MODEL "gemini/gemini-2.5-flash"
    append_env_once CHAT_DEFAULT_MODEL "gemini/gemini-2.5-flash"
    append_env_once MAISTRO_BUILDERS_MODEL "gemini/gemini-2.5-flash"
    fill_env_value LANGFUSE_NEXTAUTH_SECRET "$(random_secret "" 32)"
    fill_env_value LANGFUSE_SALT "$(random_secret "" 24)"
    append_env_once LANGFUSE_PUBLIC_KEY ""
    append_env_once LANGFUSE_SECRET_KEY ""
    append_env_once BENCHMARK_FIDELITY "proxy"
    append_provider_placeholders
    verify_env_file
    ok "Repaired missing/blank installer keys in $ENV_FILE."
}

validate_env_contract() {
    ensure_python
    "${PYTHON_CMD[@]}" - "$ENV_FILE" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
values: dict[str, str] = {}
for line in path.read_text(encoding="utf-8").splitlines():
    if not line or line.lstrip().startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    values[key] = value

try:
    api_keys = json.loads(values.get("API_KEYS", ""))
except json.JSONDecodeError as exc:
    raise SystemExit(f"Invalid API_KEYS: expected a JSON array ({exc.msg}).") from exc
if not isinstance(api_keys, list) or not api_keys or not all(
    isinstance(item, str) and item for item in api_keys
):
    raise SystemExit("Invalid API_KEYS: expected a non-empty JSON array of strings.")

# #843: every entry must name an explicit canonical principal. The server
# refuses to boot on a plain entry (it used to authenticate as an invented
# `default` user); fail here, at install time, with the rewrite rule.
def _entry_secret(entry: str) -> str:
    return entry.split(":", 1)[1] if ":" in entry else entry


for position, entry in enumerate(api_keys, start=1):
    stripped = entry.strip()
    problems = []
    if stripped.startswith("sk-"):
        problems.append("secret-shaped key with no principal prefix")
    elif ":" not in stripped:
        problems.append("plain secret-only key")
    else:
        principal, _, secret = stripped.partition(":")
        if not principal.strip():
            problems.append("missing principal before ':'")
        elif not secret:
            problems.append("missing secret after ':'")
    if problems:
        raise SystemExit(
            f"Invalid API_KEYS entry {position}: {problems[0]}. Rewrite it as "
            "'principal:secret' (or 'principal:admin:secret'), e.g. rewrite a "
            "legacy key 'API_KEYS=[\"<secret>\"]' as "
            "'API_KEYS=[\"ops:<secret>\"]' — the same secret keeps working, "
            "now attributed to the named principal. See "
            "docs/install/api-key-identity.md."
        )

# The conductor's bearer credential must be one of API_KEYS' secrets, or
# every engine call it makes gets 401 (#402: it used to be validated under
# the name MAISTRO_ACCESS_TOKEN, which nothing reads any more).
routing_key = values.get("MAISTRO_ROUTER_API_KEY", "")
if not routing_key or routing_key not in (_entry_secret(e) for e in api_keys):
    raise SystemExit("MAISTRO_ROUTER_API_KEY must be present in API_KEYS.")
router_key = values.get("ROUTER_API_KEY", "")
if len(router_key) < 32:
    raise SystemExit("ROUTER_API_KEY must contain at least 32 characters.")
PY
    ok "Validated the generated authentication configuration."
}

sync_env_file() {
    ensure_python
    if [[ -f "$ENV_FILE" ]]; then
        repair_existing_env
    else
        write_new_env
    fi
}

# Locate a Compose v2 front-end for ONE runtime and set COMPOSE_CMD (#1820).
# Returns 1 when that runtime has no working Compose v2 front-end. This only
# checks the CLI; daemon/engine readiness is verified separately.
# Deliberately no `docker-compose`/`podman-compose` fallback (#407): those are
# Compose v1-generation engines the stack's conditional `depends_on` schema
# breaks on, and a front-end the full stack has not been tested with must
# never be advertised as one.
runtime_compose_cmd() {
    local rt="$1"
    command -v "$rt" >/dev/null 2>&1 || return 1
    "$rt" compose version >/dev/null 2>&1 || return 1
    COMPOSE_CMD=("$rt" compose)
}

# Locate a Compose v2 front-end and set COMPOSE_CMD. Returns 1 if none is
# present. This only checks the CLI; daemon readiness is verified separately.
#
# #1820: the persisted selection (delivery.json `container_runtime`, written
# by the wizard's plan builder; overridable by MAISTRO_CONTAINER_RUNTIME when
# no plan pins one) is honored here. An explicit docker/podman selection
# probes ONLY that CLI: with both CLIs installed, a working selected Podman
# used to lose to this function's docker-first probe even when the Docker
# daemon was inaccessible. A selection can narrow the probe; it can never be
# silently switched to the other runtime.
detect_compose_cmd() {
    local selected
    selected="$(selected_container_runtime)"
    case "$selected" in
        docker | podman)
            runtime_compose_cmd "$selected"
            return
            ;;
    esac
    # Unselected (auto, or a plan written before #1820): the documented,
    # tested probe order — Docker first, then Podman. Both CLIs present means
    # Docker compose, by policy.
    if runtime_compose_cmd docker; then
        return 0
    fi
    runtime_compose_cmd podman
}

# First dotted-numeric token in the selected front-end's `version` output, if
# it prints one. Output shapes vary across front-ends and providers ("Docker
# Compose version v2.39.2", "v2.24.6-desktop.1"), so scan rather than parse a
# fixed layout. Returns 1 when nothing parseable comes back; the schema probe
# in ensure_compose_supported decides in that case.
compose_reported_version() {
    local out
    out="$("${COMPOSE_CMD[@]}" version 2>/dev/null || true)"
    out="$(grep -oE '[0-9]+(\.[0-9]+)+' <<<"$out" | head -n 1 || true)"
    [[ -n "$out" ]] || return 1
    echo "$out"
}

# Platform-specific pointer to a modern Compose v2, phrased for where the
# installer is actually running (macOS, WSL2, plain Linux).
compose_upgrade_instructions() {
    if is_macos; then
        echo "On macOS: update Docker Desktop (Settings > Software updates), or install the standalone plugin with 'brew install docker-compose'."
    elif is_wsl; then
        echo "In WSL2: add Docker's apt repository, then 'sudo apt-get install -y docker-compose-plugin' (https://docs.docker.com/engine/install/ubuntu/#install-using-the-repository), or update Docker Desktop on the Windows side."
    else
        echo "On Linux: install the compose plugin — Debian/Ubuntu: 'sudo apt-get install -y docker-compose-plugin'; Fedora/RHEL: 'sudo dnf install docker-compose-plugin'; or see https://docs.docker.com/compose/install/linux/."
    fi
}

# Refuse any compose front-end known unable to parse/run the stack (#407).
# Two gates, in order of certainty:
#   1. a parseable version below MIN_COMPOSE_VERSION fails outright;
#   2. a missing or unparseable version string proves nothing by itself, so
#      the front-end is feature-probed against the real compose files —
#      parsing the stack's schema is exactly the capability the version
#      floor stands in for.
# Runs after compose_files(), so the probe sees the same file set `up` gets.
ensure_compose_supported() {
    local version
    if version="$(compose_reported_version)"; then
        if version_ge "$version" "$MIN_COMPOSE_VERSION"; then
            ok "Compose $version meets the required minimum $MIN_COMPOSE_VERSION."
            return 0
        fi
        fail "Compose v$MIN_COMPOSE_VERSION+ is required; detected version $version is below the floor and cannot reliably run this stack's schema. $(compose_upgrade_instructions) Then re-run ./install.sh."
    fi

    local probe_err
    probe_err="$("${COMPOSE_CMD[@]}" "${COMPOSE_FILES[@]}" config --quiet 2>&1 >/dev/null | head -n 2 || true)"
    if "${COMPOSE_CMD[@]}" "${COMPOSE_FILES[@]}" config --quiet >/dev/null 2>&1; then
        warn "${COMPOSE_CMD[*]} did not report a usable version, but it parses the stack compose files; proceeding on that evidence."
        return 0
    fi
    fail "${COMPOSE_CMD[*]} reported no usable Compose version and could not be verified against the stack compose files (conditional depends_on and related schema need Compose v2 >= $MIN_COMPOSE_VERSION). The compose error was: ${probe_err:-none}. $(compose_upgrade_instructions) Then re-run ./install.sh."
}

# True when the docker CLI exists and the daemon answers.
docker_daemon_ready() {
    command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1
}

# True when Podman answers for the invoking account (#1820): `podman info`
# proves the same thing for Podman's rootless store that `docker info` proves
# for the Docker daemon — this account, unprivileged, can operate it.
podman_runtime_ready() {
    command -v podman >/dev/null 2>&1 && podman info >/dev/null 2>&1
}

# True when the SELECTED front-end's engine answers (#1820). Runtime
# access validation uses the selected runtime — a Docker check must never
# stand in for a Podman one, or vice versa.
selected_runtime_ready() {
    case "${COMPOSE_CMD[0]:-}" in
        docker) docker_daemon_ready ;;
        podman) podman_runtime_ready ;;
        *) return 1 ;;
    esac
}

# Platform-phrased remedy for a selected runtime with no working Compose v2
# front-end (#1820).
selected_runtime_install_hint() {
    case "$1" in
        podman)
            echo "Install Podman and a Compose v2 provider — Fedora/RHEL: 'sudo dnf install podman podman-compose'; Debian/Ubuntu: 'sudo apt-get install -y podman podman-compose' (or provide Docker's compose plugin so 'podman compose' can use it); macOS: 'brew install podman && podman machine init && podman machine start'. Then re-run ./install.sh."
            ;;
        *)
            echo "$(compose_upgrade_instructions) Then re-run ./install.sh."
            ;;
    esac
}

# Numeric dotted-version comparison: true when $1 >= $2. Pure bash on purpose —
# macOS ships a sort too old for `sort -V`, and these are always short API
# versions like "1.43".
version_ge() {
    local -a left right
    IFS=. read -r -a left <<< "$1"
    IFS=. read -r -a right <<< "$2"
    local segment l r
    for segment in 0 1 2; do
        l="${left[$segment]:-0}"
        r="${right[$segment]:-0}"
        [[ "$l" =~ ^[0-9]+$ ]] || l=0
        [[ "$r" =~ ^[0-9]+$ ]] || r=0
        if (( l > r )); then return 0; fi
        if (( l < r )); then return 1; fi
    done
    return 0
}

# The engine images embed the docker CLI v29, which only negotiates API 1.44+ —
# a daemon older than Engine 25 would break the builder sandboxes mid-install
# with a cryptic negotiation error. Refuse it here instead. Skips quietly when
# there is no docker CLI (podman-only hosts) or no answering daemon — the
# bootstrap paths already report those.
# Docker Desktop keeps registry credentials behind a helper backed by the macOS
# keychain (`credsStore: desktop`). When the keychain cannot put up its prompt
# -- an ssh session, launchd, a locked login keychain -- that helper blocks
# forever, and so does every pull and every build behind it: `compose up
# --build` sits at "load metadata for docker.io/library/python" with no output
# and no end. It ignores SIGTERM and SIGALRM, so nothing short of SIGKILL
# stops it. Measured on a real Mac: a 14-minute wait with docker-buildx's only
# child a `docker-credential-desktop get` that never returned.
#
# One bounded probe up front turns that into a clear error in seconds. `list`
# reads the keychain the same way `get` does but needs no input, and on a
# healthy helper it answers in milliseconds.
check_docker_credential_helper() {
    command -v docker >/dev/null 2>&1 || return 0
    [[ ${#PYTHON_CMD[@]} -gt 0 ]] || return 0
    local config store helper secs rc
    config="${DOCKER_CONFIG:-$HOME/.docker}/config.json"
    [[ -f "$config" ]] || return 0
    store="$("${PYTHON_CMD[@]}" - "$config" 2>/dev/null <<'PY'
import json
import sys

try:
    print(json.load(open(sys.argv[1], encoding="utf-8")).get("credsStore", ""))
except Exception:
    pass
PY
)"
    [[ -n "$store" ]] || return 0
    helper="docker-credential-$store"
    command -v "$helper" >/dev/null 2>&1 || return 0

    secs="${MAISTRO_CRED_HELPER_TIMEOUT:-15}"
    rc=0
    run_with_timeout "$secs" "$helper" list >/dev/null 2>&1 || rc=$?
    if [[ $rc -eq 124 ]]; then
        # Guidance in a heredoc so it reads as prose, not as shell words.
        cat >&2 <<EOF

Every image pull and build waits on $helper, so the install would hang here
with no further output. On macOS this almost always means the keychain needs
you:

  - run the installer from Terminal on this Mac (not over ssh), and approve
    the keychain prompt if one appears; or
  - unlock the login keychain:
      security unlock-keychain ~/Library/Keychains/login.keychain-db

If you do not pull from private registries, removing "credsStore": "$store"
from $config also works: the images this stack uses are public.
Set MAISTRO_CRED_HELPER_TIMEOUT to wait longer than ${secs}s.

EOF
        fail "Docker's credential helper ($helper) did not answer within ${secs}s."
    fi
    return 0
}

ensure_docker_engine_supported() {
    command -v docker >/dev/null 2>&1 || return 0

    local api
    api="$(docker version --format '{{.Server.APIVersion}}' 2>/dev/null || true)"
    if [[ -z "$api" ]]; then
        return 0
    fi

    if version_ge "$api" "$MIN_DOCKER_API_VERSION"; then
        ok "Docker Engine API $api meets the required minimum $MIN_DOCKER_API_VERSION."
    else
        fail "Docker Engine 25+ (API $MIN_DOCKER_API_VERSION+) required — the embedded docker CLI (v29) cannot negotiate with older daemons (detected API $api). Upgrade Docker Engine, then re-run."
    fi
}

ensure_homebrew() {
    if command -v brew >/dev/null 2>&1; then
        ok "Homebrew found: $(brew --version | head -n 1)"
        return
    fi

    if ! confirm "Homebrew is not installed but is needed to install a container runtime. Install Homebrew now?"; then
        fail "Homebrew is required. Install it from https://brew.sh/ and re-run ./install.sh."
    fi

    info "Installing Homebrew (you may be prompted for your password)..."
    NONINTERACTIVE=1 /bin/bash -c \
        "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

    # Put brew on PATH for this session (Apple Silicon and Intel locations).
    local brew_bin
    for brew_bin in /opt/homebrew/bin/brew /usr/local/bin/brew; do
        if [[ -x "$brew_bin" ]]; then
            eval "$("$brew_bin" shellenv)"
            break
        fi
    done

    command -v brew >/dev/null 2>&1 \
        || fail "Homebrew installed but 'brew' is not on PATH. Open a new shell and re-run ./install.sh."
    ok "Homebrew installed: $(brew --version | head -n 1)"
}

wait_for_docker_daemon() {
    info "Waiting for the Docker daemon to become ready..."
    local attempts=0
    until docker info >/dev/null 2>&1; do
        attempts=$((attempts + 1))
        if [[ $attempts -gt 60 ]]; then
            return 1
        fi
        sleep 2
    done
    ok "Docker daemon is ready."
}

# Run a command with the one-time administrator elevation an install may need
# (#1820). Root needs none; every other account needs sudo. The caller checks
# that sudo exists and reports the prerequisite itself — a missing sudo must
# never reach this function as a raw shell error.
run_elevated() {
    if [[ $EUID -eq 0 ]]; then
        "$@"
    else
        sudo "$@"
    fi
}

start_colima() {
    info "Starting the Colima container VM (first run can take a minute)..."
    if ! colima start; then
        warn "colima start failed. Check 'colima status' and retry."
        return 1
    fi
    wait_for_docker_daemon
}

# Set CHOSEN_RUNTIME to "colima" or "docker-desktop". Honours
# MAISTRO_MACOS_RUNTIME, asks interactively, and defaults to Colima when
# non-interactive (headless and license-free).
choose_macos_runtime() {
    CHOSEN_RUNTIME=""
    case "$MACOS_RUNTIME" in
        colima | docker-desktop)
            CHOSEN_RUNTIME="$MACOS_RUNTIME"
            return 0
            ;;
        "") ;;
        *)
            warn "Ignoring unknown MAISTRO_MACOS_RUNTIME='$MACOS_RUNTIME' (use 'colima' or 'docker-desktop')."
            ;;
    esac

    if [[ "$AUTO_INSTALL_DEPS" == "1" || "$AUTO_INSTALL_DEPS" == "true" ]]; then
        info "Non-interactive run: defaulting to Colima (headless)."
        CHOSEN_RUNTIME="colima"
        return 0
    fi

    local reply
    if [[ -t 0 || -r /dev/tty ]]; then
        echo ""
        echo "Which container runtime should I install?"
        echo "  1) Colima         - free, headless, scriptable (recommended)"
        echo "  2) Docker Desktop - GUI app; may require a paid license for larger orgs"
        if [[ -t 0 ]]; then
            read -r -p "Choose [1/2] (default 1): " reply
        else
            read -r -p "Choose [1/2] (default 1): " reply < /dev/tty
        fi
    else
        info "No interactive terminal: defaulting to Colima."
        CHOSEN_RUNTIME="colima"
        return 0
    fi

    case "$reply" in
        2 | docker* | desktop | D | d) CHOSEN_RUNTIME="docker-desktop" ;;
        *) CHOSEN_RUNTIME="colima" ;;
    esac
}

install_colima_stack() {
    ensure_homebrew
    info "Installing Colima and the Docker CLI via Homebrew..."
    brew install colima docker docker-compose
    ok "Colima and Docker CLI installed."
    start_colima
}

install_docker_desktop() {
    ensure_homebrew
    info "Installing Docker Desktop via Homebrew (large download)..."
    brew install --cask docker
    ok "Docker Desktop installed."
    info "Launching Docker Desktop; accept any permission/license prompts it shows..."
    open -a Docker >/dev/null 2>&1 || warn "Could not launch Docker Desktop automatically."
    wait_for_docker_daemon \
        || warn "Docker Desktop did not finish starting. Complete its first-run setup, then re-run ./install.sh."
}

# Bring a Docker daemon up on macOS, installing one via Homebrew + Colima when
# nothing is present. Prefers an already-installed runtime before installing.
bootstrap_macos_runtime() {
    # Docker CLI is present but the daemon is down — try to start what's installed.
    if command -v docker >/dev/null 2>&1; then
        warn "The docker CLI is installed but the daemon is not responding."
        if command -v colima >/dev/null 2>&1; then
            start_colima
            return
        fi
        if [[ -d "/Applications/Docker.app" ]]; then
            info "Starting Docker Desktop..."
            open -a Docker >/dev/null 2>&1 || warn "Could not launch Docker Desktop."
            wait_for_docker_daemon \
                || warn "Docker Desktop did not finish starting. Open it manually, then re-run."
            return
        fi
        warn "Could not determine how to start the Docker daemon. Start Docker Desktop or run 'colima start', then re-run."
        return
    fi

    # Nothing installed — let the user pick a runtime, then install it.
    info "No container runtime detected on this Mac."
    if ! confirm "Install a container runtime now?"; then
        warn "Skipping container runtime install."
        warn "Install Docker Desktop (https://docker.com/products/docker-desktop) or Colima, then re-run ./install.sh."
        return
    fi

    choose_macos_runtime
    case "$CHOSEN_RUNTIME" in
        docker-desktop) install_docker_desktop ;;
        *) install_colima_stack ;;
    esac
}

# Start dockerd directly when there's no init system managing it — the common
# case inside a fresh WSL2 distro, which usually boots without systemd unless
# the user opted in via /etc/wsl.conf. Falls back through service/systemctl
# first since those are the supervised, restart-safe path when available.
start_dockerd_unsupervised() {
    if command -v service >/dev/null 2>&1 && service docker start >/dev/null 2>&1; then
        :
    elif command -v systemctl >/dev/null 2>&1 && systemctl start docker >/dev/null 2>&1; then
        :
    elif command -v dockerd >/dev/null 2>&1; then
        info "No init system managing dockerd (typical under WSL2); starting it directly."
        # The daemon's own log goes to the install's own state directory, not
        # /var/log (#1820): an ordinary account cannot create
        # /var/log/dockerd.log, so the old path printed a raw "Permission
        # denied" and then waited out the whole readiness budget on a daemon
        # that could never start — the operator saw neither the engine's error
        # nor a usable log. Both candidate paths belong to the account that
        # runs the install, so nothing root-owned is left behind.
        local log_file="${PLAN_DIR}/dockerd.log"
        mkdir -p "$PLAN_DIR" 2>/dev/null || true
        if ! : > "$log_file" 2>/dev/null; then
            log_file="./dockerd.log"
        fi
        info "Docker daemon log: $log_file"
        nohup dockerd > "$log_file" 2>&1 &
        disown
    fi
    wait_for_docker_daemon
}

# Install Docker Engine via apt when nothing is present. This is the free,
# headless equivalent of the macOS Homebrew+Colima path — and is exactly what
# a fresh WSL2 Ubuntu distro needs, since it ships with no container runtime
# at all. Scoped to apt-based distros; other package managers fall through to
# the generic failure message in ensure_compose_runtime.
bootstrap_apt_docker_runtime() {
    if command -v docker >/dev/null 2>&1; then
        warn "The docker CLI is installed but the daemon is not responding."
        start_dockerd_unsupervised \
            || warn "Could not start the Docker daemon. Start it manually (e.g. 'sudo service docker start'), then re-run."
        return
    fi

    command -v apt-get >/dev/null 2>&1 || return 0

    info "No container runtime detected."
    if ! confirm "Install Docker Engine now via apt?"; then
        warn "Skipping container runtime install."
        warn "Install Docker Engine (https://docs.docker.com/engine/install/) or Podman, then re-run ./install.sh."
        return
    fi

    # The one-time administrator prerequisite, identified BEFORE any mutation
    # (#1820). The package install needs elevation; the account that operates
    # the daemon afterwards may need nothing more. A missing or denied
    # elevation is a RECOVERABLE prerequisite report — the exact administrator
    # command and the instruction to re-run the installer — not a raw sudo
    # error and not a half-finished install the operator cannot diagnose.
    if [[ $EUID -ne 0 ]] && ! command -v sudo >/dev/null 2>&1; then
        fail "Installing Docker Engine needs a one-time administrator action, and 'sudo' is not available on this host. Ask an administrator to run: apt-get update && apt-get install -y docker.io docker-compose-plugin — then re-run ./install.sh."
    fi

    info "Installing Docker Engine via apt (one-time administrator action; you may be prompted for your password)..."
    if ! run_elevated apt-get update -qq; then
        fail "The one-time administrator step failed: 'apt-get update' could not be run with elevation. Ask an administrator to run: apt-get update && apt-get install -y docker.io docker-compose-plugin — then re-run ./install.sh."
    fi
    if ! run_elevated apt-get install -y -qq docker.io docker-compose-plugin; then
        fail "The one-time administrator step failed: 'apt-get install docker.io docker-compose-plugin' did not complete. Finish it as an administrator: apt-get install -y docker.io docker-compose-plugin — then re-run ./install.sh."
    fi
    ok "Docker Engine installed."
    start_dockerd_unsupervised
}

ensure_compose_runtime() {
    local selected
    selected="$(selected_container_runtime)"

    if detect_compose_cmd; then
        # Only a docker front-end has a daemon to bring up here; the platform
        # bootstraps exist for a docker selection or an unselected auto. They
        # are never offered as a way to satisfy a podman selection (#1820).
        if [[ "${COMPOSE_CMD[0]}" == "docker" ]] && ! docker_daemon_ready; then
            if is_macos; then
                bootstrap_macos_runtime
            else
                bootstrap_apt_docker_runtime
            fi
        fi
        # Access validation uses the selected runtime (#1820): after any
        # bootstrap, the invoking account must actually be able to operate it.
        # Package installation alone (sudo apt-get install docker.io) does not
        # grant that — daemon/socket access for this account is checked here,
        # and its absence is a recoverable prerequisite report, not a silent
        # switch to the other runtime.
        if ! selected_runtime_ready; then
            fail "The container runtime ${COMPOSE_CMD[0]} is installed but does not answer as this account. The installer never switches to another runtime to proceed. Start it (or fix its socket permissions for this user), then re-run ./install.sh."
        fi
        ok "Compose runtime: ${COMPOSE_CMD[*]}"
        return
    fi

    # An explicit selection with no working Compose v2 front-end fails here,
    # naming the selection and its remedy (#1820): bootstrapping the OTHER
    # runtime is exactly the silent switch the selection forbids.
    #
    # But explicitness comes from the RAW wizard answer, not the resolved
    # plan field: an auto default materializes as container_runtime: docker,
    # and a fresh host has no front-end yet — treating that resolved token
    # as a docker selection would exit here instead of offering the
    # macOS/apt Docker bootstrap the unselected path documents (#1820
    # review). Podman has no bootstrap path (the macOS picker offers Docker
    # Desktop/Colima; apt installs Docker Engine), so an auto that resolved
    # to podman keeps the same named-runtime failure an explicit podman
    # selection gets.
    case "$selected" in
        docker)
            if container_runtime_selection_is_explicit; then
                fail "The selected container runtime ($selected) has no working Compose v2 front-end. $(selected_runtime_install_hint "$selected")"
            fi
            ;;
        podman)
            fail "The selected container runtime ($selected) has no working Compose v2 front-end. $(selected_runtime_install_hint "$selected")"
            ;;
    esac

    # Unselected (auto): the documented bootstrap order decides what may be
    # installed — the macOS runtime picker, else Docker Engine via apt.
    if is_macos; then
        bootstrap_macos_runtime
    else
        bootstrap_apt_docker_runtime
    fi
    if detect_compose_cmd; then
        if ! selected_runtime_ready; then
            fail "The container runtime ${COMPOSE_CMD[0]} is installed but does not answer as this account. The installer never switches to another runtime to proceed. Start it (or fix its socket permissions for this user), then re-run ./install.sh."
        fi
        ok "Compose runtime: ${COMPOSE_CMD[*]}"
        return
    fi

    fail "No Compose v2 runtime found. Install Docker Desktop, Docker Engine with the compose plugin, or Podman, then retry."
}

run_feature_wizard() {
    if [[ "$SKIP_WIZARD" == "1" || "$SKIP_WIZARD" == "true" ]]; then
        warn "Skipping maistro-install questionnaire."
        return
    fi

    ensure_uv
    # The wizard runs packages/maistro-bootstrap, whose requires-python is
    # >= 3.12 — a requirement distinct from the 3.11+ helper floor. Resolve
    # and verify what uv will actually execute it on before starting, so a
    # host with only an older interpreter fails here, with the reason, rather
    # than mid-wizard (#1821).
    ensure_package_python
    mkdir -p "$PLAN_DIR"

    local args=(run --project packages/maistro-bootstrap maistro-install --materialize-dir "$PLAN_DIR" --maistro-root "$PWD")
    if [[ -n "$ANSWERS_FILE" ]]; then
        args+=(--answers-file "$ANSWERS_FILE")
    fi

    info "Collecting feature, deployment, provider, observability, sandbox, and crypto choices..."
    if [[ -n "$ANSWERS_FILE" ]]; then
        "${UV_CMD[@]}" "${args[@]}"
    elif [[ -t 0 ]]; then
        "${UV_CMD[@]}" "${args[@]}"
    elif [[ -r /dev/tty ]]; then
        "${UV_CMD[@]}" "${args[@]}" < /dev/tty
    else
        fail "No interactive terminal available. Re-run with --answers-file or MAISTRO_SKIP_WIZARD=1."
    fi

    ok "Installer plan written to $PLAN_DIR."
}

http_ok() {
    local url="$1"
    if command -v curl >/dev/null 2>&1; then
        curl -sf "$url" >/dev/null 2>&1 && return 0
    fi
    "${PYTHON_CMD[@]}" - "$url" <<'PY' >/dev/null 2>&1
import sys
import urllib.request

try:
    with urllib.request.urlopen(sys.argv[1], timeout=4) as response:
        raise SystemExit(0 if response.status == 200 else 1)
except Exception:
    raise SystemExit(1)
PY
}

# Read the wizard's delivery mode from the materialized plan (empty when the
# wizard was skipped). delivery.json is machine-written JSON, so a grep is safe.
delivery_mode() {
    local f="$PLAN_DIR/delivery.json"
    [[ -f "$f" ]] || return 0
    grep -o '"mode"[[:space:]]*:[[:space:]]*"[a-z_]*"' "$f" | head -1 | grep -o '[a-z_]*"$' | tr -d '"'
}

# The container runtime selection this install must honor (#1820).
# Precedence, first match wins:
#   1. the persisted plan (delivery.json `container_runtime`) — the wizard
#      resolved the answers once; every later re-run honors what was chosen
#      rather than re-probing, so recovery/upgrade name the same front-end;
#   2. an explicit MAISTRO_CONTAINER_RUNTIME pin (docker|podman) — the escape
#      hatch for wizardless (MAISTRO_SKIP_WIZARD=1) runs, where no plan exists;
#   3. auto — the documented, tested docker-then-podman probe order.
# A plan never gets silently overruled by ambient state, and an unknown token
# degrades to auto with a warning instead of inventing a selection.
selected_container_runtime() {
    local f="$PLAN_DIR/delivery.json" v override
    if [[ -f "$f" ]]; then
        v="$(grep -o '"container_runtime"[[:space:]]*:[[:space:]]*"[a-z]*"' "$f" | head -1 | grep -o '[a-z]*"$' | tr -d '"')"
        case "$v" in
            docker | podman)
                echo "$v"
                return 0
                ;;
        esac
    fi
    override="${MAISTRO_CONTAINER_RUNTIME:-}"
    case "$override" in
        docker | podman)
            echo "$override"
            return 0
            ;;
        auto | "") ;;
        *)
            # >&2: every caller consumes this function via command substitution
            # (write_install_manifest among them), so stdout must stay only the
            # runtime token — never the ANSI-colored diagnostic.
            warn "Ignoring unknown MAISTRO_CONTAINER_RUNTIME='$override' (use 'docker', 'podman', or 'auto')." >&2
            ;;
    esac
    echo "auto"
}

# True when the runtime was EXPLICITLY selected, as opposed to an auto that
# merely resolved to a front-end: the raw wizard answer (delivery.json
# `container_runtime_selection`, written by plan.py beside the resolved
# `container_runtime`) names docker/podman, or the MAISTRO_CONTAINER_RUNTIME
# pin does when no plan selection exists. The resolved field alone proves
# nothing — the wizard materializes an unanswered "auto" as docker there, so
# keying the fail-vs-bootstrap gate on it stranded fresh hosts before the
# Docker bootstrap (#1820 review). A plan's raw selection outranks the
# environment pin, same precedence selected_container_runtime documents.
container_runtime_selection_is_explicit() {
    local f="$PLAN_DIR/delivery.json" sel override
    if [[ -f "$f" ]]; then
        sel="$(grep -o '"container_runtime_selection"[[:space:]]*:[[:space:]]*"[a-z]*"' "$f" | head -1 | grep -o '[a-z]*"$' | tr -d '"')"
        case "$sel" in
            docker | podman) return 0 ;;
            auto) return 1 ;;
        esac
    fi
    override="${MAISTRO_CONTAINER_RUNTIME:-}"
    case "$override" in
        docker | podman) return 0 ;;
        *) return 1 ;;
    esac
}

# Effective delivery mode the stack actually uses: image_pull only when the
# wizard selected it AND the pinned images are published (standalone compose
# file present); anything else — wizard skipped, images not ready — falls back
# to a source build. Kept as a pure helper so write_install_manifest() can
# record it before compose_files() runs in main() (and even when --no-start
# skips it), so `maistro upgrade` replays the same delivery path (#353).
effective_delivery_mode() {
    if [[ "$(delivery_mode)" == "image_pull" \
        && "${MAISTRO_IMAGE_PULL_READY:-0}" == "1" \
        && -f "$PLAN_DIR/compose.install.yml" ]]; then
        echo "image_pull"
    else
        echo "source_build"
    fi
}

# --- Operator override (docker-compose.override.yml), #405 -------------------
#
# This installer always invokes compose with explicit `-f` files, which
# disables Compose's own automatic docker-compose.override.yml loading: an
# override an operator copied into the checkout was silently ignored on
# installer runs while the docs claimed it was "picked up automatically". The
# decision recorded here (#405): the root override IS a supported automatic
# input — compose_files() includes it explicitly, last, so operator intent
# outranks both the base file and the wizard's plan override.

# Pure decision over (octal mode, owner uid) so tests can cover the
# foreign-owner case without root: returns 0 only when the file is safe to
# execute as part of this install.
override_file_is_safe() {
    local mode="$1" owner="$2"
    # Group/world-writable means any local user can rewrite what `up` will
    # run; ownership by another uid means that user can chmod it back.
    (( 8#$mode & 8#022 )) && return 1
    [[ "$owner" == "$EUID" ]] || return 1
    return 0
}

# Echo "<octal-mode> <owner-uid>" for a path; exits 1 when it cannot be
# stat'ed (missing, dangling symlink). Python rather than stat(1): macOS
# ships BSD stat and Linux GNU stat with different format flags, and python3
# is already a documented installer dependency. PURE: prints only the data,
# so it is safe to call inside a command substitution — run ensure_python
# beforehand (require_safe_override_file does) and never inside the
# substitution itself.
override_file_state() {
    "${PYTHON_CMD[@]}" - "$1" <<'PY'
import os
import stat
import sys

try:
    st = os.stat(sys.argv[1])
except OSError as exc:
    print(f"cannot stat {sys.argv[1]}: {exc.strerror}", file=sys.stderr)
    raise SystemExit(1)
print(f"{stat.S_IMODE(st.st_mode):04o} {st.st_uid}")
PY
}

# Refuse an override this user does not exclusively control. Failing (rather
# than warning-and-skipping) is deliberate: an override can remap ports,
# disable sandbox flags, or mount the host Docker socket, so running one
# another local user could have written is a privilege-escalation path — and
# silently ignoring the file would recreate exactly the divergence between
# the docs and the invocation this installer reconciles (#405).
require_safe_override_file() {
    local path="$1" state mode owner
    # Out here, not inside the substitution below: ensure_python announces
    # itself through ok(), and anything it prints inside $(...) would be
    # captured as if it were the stat data.
    ensure_python
    if ! state="$(override_file_state "$path")"; then
        fail "Cannot inspect the Compose override file '$path' (missing, a dangling symlink, or unreadable). Remove it or replace it with a real file, then re-run."
    fi
    read -r mode owner <<< "$state"
    if ! override_file_is_safe "$mode" "$owner"; then
        if (( 8#$mode & 8#022 )); then
            fail "Compose override '$path' is group/world-writable (mode $mode); a file any local user can rewrite must not run as part of this install. Fix with: chmod go-w '$path'"
        fi
        fail "Compose override '$path' is owned by uid $owner, not by the invoking user ($EUID); its owner could rewrite what this install executes. Fix with: sudo chown $EUID '$path'"
    fi
}

compose_files() {
    COMPOSE_FILES=(-f "$COMPOSE_FILE")
    # --remove-orphans: a pre-rename (#2672) stack still runs the old
    # `maistro-engine` container, which the renamed compose file no longer  # legacy-name: maistro-engine
    # defines; without the flag it survives `up` as an orphan holding the
    # published API port, and the new service cannot bind it.
    COMPOSE_UP_ARGS=(up -d --build --remove-orphans)
    if [[ "$(effective_delivery_mode)" == "image_pull" ]]; then
        # Standalone file: no build: keys anywhere, and no --build — pinned
        # images only. --project-directory keeps .env interpolation and
        # relative bind mounts anchored at the repo root.
        COMPOSE_FILES=(--project-directory "$PWD" -f "$PLAN_DIR/compose.install.yml")
        COMPOSE_UP_ARGS=(up -d --remove-orphans)
        info "Delivery: image_pull — pinned images (tag ${MAISTRO_IMAGE_TAG}) from $PLAN_DIR/compose.install.yml (no local build)."
    elif [[ "$(delivery_mode)" == "image_pull" ]]; then
        warn "delivery_mode=image_pull selected, but pinned images are not published yet."
        warn "Falling back to source build (identical runtime behavior, longer install)."
    fi
    # The wizard's plan override and the operator's root override (#405) are
    # both execution config this install will run, so both go through the
    # same safety gate: owned by the invoking user, not group/world-writable.
    # The root override is appended last — operator intent outranks the plan.
    local override="$PLAN_DIR/compose.override.yml"
    if [[ -e "$override" || -L "$override" ]]; then
        require_safe_override_file "$override"
        COMPOSE_FILES+=("-f" "$override")
    fi
    local root_override="docker-compose.override.yml"
    if [[ -e "$root_override" || -L "$root_override" ]]; then
        require_safe_override_file "$root_override"
        COMPOSE_FILES+=("-f" "$root_override")
    fi
    # Activate Compose profiles the operator asked for (#405): an override
    # that assigns services to profiles starts nothing while the profiles are
    # inactive, so MAISTRO_COMPOSE_PROFILES carries the documented `--profile`
    # workflow into the installer's own invocation. Comma or space separated.
    local p
    local -a profiles=()
    if [[ -n "${MAISTRO_COMPOSE_PROFILES:-}" ]]; then
        for p in ${MAISTRO_COMPOSE_PROFILES//,/ }; do
            [[ -n "$p" ]] || continue
            profiles+=("--profile" "$p")
        done
    fi
    if [[ ${#profiles[@]} -gt 0 ]]; then
        COMPOSE_FILES=("${profiles[@]}" "${COMPOSE_FILES[@]}")
    fi
}

# Print the effective Compose invocation and validate the merged render
# before anything starts (#405). With override files in play the operator
# must see the exact file set, and a bad override must fail here — naming the
# exact command — rather than surface as a half-started stack. The fully
# rendered config is printed only on MAISTRO_PRINT_COMPOSE_CONFIG=1: it
# contains every value interpolated from $ENV_FILE, credentials included.
# Plain `config` (not `config --quiet`) keeps the validation compatible with
# every backend detect_compose_cmd accepts, including podman-compose.
show_compose_plan() {
    local entry kind=""
    info "Effective Compose invocation: ${COMPOSE_CMD[*]} ${COMPOSE_FILES[*]} ${COMPOSE_UP_ARGS[*]:-}"
    for entry in "${COMPOSE_FILES[@]}"; do
        case "$entry" in
            -f) kind="file" ;;
            --profile) kind="profile" ;;
            --project-directory) kind="project" ;;
            *)
                case "$kind" in
                    file) info "  Compose file: $entry" ;;
                    profile) info "  Active profile: $entry" ;;
                    project) info "  Project directory: $entry" ;;
                esac
                kind=""
                ;;
        esac
    done
    if ! "${COMPOSE_CMD[@]}" "${COMPOSE_FILES[@]}" config >/dev/null; then
        fail "Rendered Compose config failed validation (${COMPOSE_CMD[*]} ${COMPOSE_FILES[*]} config). Fix the files above and re-run."
    fi
    ok "Rendered Compose config validated before startup."
    if [[ "${MAISTRO_PRINT_COMPOSE_CONFIG:-0}" == "1" || "${MAISTRO_PRINT_COMPOSE_CONFIG:-}" == "true" ]]; then
        warn "Printing the rendered config: it includes every value interpolated from $ENV_FILE, credentials included. Do not paste it into tickets or logs."
        "${COMPOSE_CMD[@]}" "${COMPOSE_FILES[@]}" config
    fi
}

# Record the host Docker socket path so the builder mount works regardless of
# runtime. Docker Desktop uses /var/run/docker.sock; Colima exposes it under
# ~/.colima/<profile>/docker.sock. Only meaningful for docker (not podman).
record_docker_sock() {
    command -v docker >/dev/null 2>&1 || return 0

    local host path
    host="$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null || true)"
    [[ -n "$host" ]] || host="${DOCKER_HOST:-}"

    case "$host" in
        unix://*) path="${host#unix://}" ;;
        "") path="/var/run/docker.sock" ;;
        *)
            warn "Docker endpoint '$host' is not a unix socket; the builder docker.sock mount may not apply."
            warn "Set MAISTRO_DOCKER_SOCK in $ENV_FILE manually if the builder sandbox needs it."
            return 0
            ;;
    esac

    if [[ "$path" != "/var/run/docker.sock" ]]; then
        info "Detected non-default Docker socket at $path; recording MAISTRO_DOCKER_SOCK."
        set_env_value MAISTRO_DOCKER_SOCK "$path"
    fi
}

# On ARM64 (Apple Silicon), best-effort check that the pinned third-party images
# publish arm64 manifests. Locally-built images (engine, conductor) are native.
# Advisory only — missing manifests just mean QEMU emulation, never a hard stop.
report_arch() {
    case "$ARCH" in
        arm64 | aarch64) ;;
        *) return 0 ;;
    esac
    command -v docker >/dev/null 2>&1 || return 0

    info "ARM64 host detected; checking base images for native arm64 builds..."

    # The images come from the compose file itself. This list was hardcoded
    # and had drifted: it checked pgvector:pg17 while the stack runs pg18, so
    # the one image it was meant to vouch for was never looked at.
    #
    # Skip names with no "/": in this stack those are the locally built
    # engine and conductor images, which are native by construction and not
    # in any registry to inspect.
    local images
    images="$("${COMPOSE_CMD[@]}" "${COMPOSE_FILES[@]}" config --images 2>/dev/null | sort -u)" || images=""
    [[ -n "$images" ]] || { warn "Could not list the stack's images; skipping the arm64 check."; return 0; }

    # A config with no credential helper. On Docker Desktop for Mac,
    # `credsStore: desktop` makes `docker manifest inspect` block forever
    # whenever the helper cannot reach the keychain UI -- measured at 8+
    # minutes with no output while the registries answered in under half a
    # second, and 7 seconds without the helper. These are public images, so
    # the lookup needs no credentials at all; that it asked for them froze the
    # installer at this line on every Apple Silicon Mac it happened to.
    local anon_config
    anon_config="$(mktemp -d "${TMPDIR:-/tmp}/maistro-anon-docker.XXXXXX")"
    printf '{}\n' > "$anon_config/config.json"

    local img missing=0 unknown=0 out rc
    while IFS= read -r img; do
        [[ -n "$img" && "$img" == */* ]] || continue
        # To a file, not `$(...)`: a pipe stays open while anything holds its
        # write end, so a killed `docker` whose child -- the credential helper
        # on a real Mac -- is still alive would block the read forever, and
        # the timeout would bound nothing.
        rc=0
        DOCKER_CONFIG="$anon_config" run_with_timeout "${MAISTRO_ARCH_CHECK_TIMEOUT:-20}" \
            docker manifest inspect "$img" > "$anon_config/manifest" 2>/dev/null || rc=$?
        out="$(cat "$anon_config/manifest" 2>/dev/null)"
        if [[ $rc -eq 0 ]] && grep -q "arm64" <<< "$out"; then
            ok "arm64 image available: $img"
        elif [[ $rc -eq 0 ]]; then
            warn "No arm64 manifest for $img — Docker will emulate it (slower)."
            missing=$((missing + 1))
        else
            # Not the same claim. Saying "will be emulated" here -- what this
            # used to print -- told users a native image was not native.
            warn "Could not check $img (registry slow or unreachable); continuing."
            unknown=$((unknown + 1))
        fi
    done <<< "$images"
    rm -rf "$anon_config"

    [[ $missing -eq 0 ]] || warn "Emulated images run via QEMU; functional but slower on Apple Silicon."
    [[ $unknown -eq 0 ]] || info "Unchecked images are pulled normally; this check is advisory only."
    return 0
}

# Run "$@" but give up after $1 seconds, returning 124 like coreutils'
# timeout(1) -- which macOS does not ship, so it cannot be assumed here.
#
# Written for this script's `set -euo pipefail`, which every line here has to
# survive: `wait` on the watcher returns 143 once it is killed, `kill` fails if
# it already exited, and `pkill` returns 1 when there are no children -- and
# under -e each of those aborts the install. An earlier draft did exactly that
# on a *successful* lookup, so every `|| true` below is load-bearing. The
# watcher gets its own `set +e` so a childless command is still killed.
run_with_timeout() {
    local secs="$1" pid watcher rc=0
    shift
    "$@" &
    pid=$!
    # Stop, then reap, then kill. `docker` blocked in a credential helper is
    # waiting on that child, so the child has to go too -- but killing it
    # first lets the parent resume and finish in the gap before its own kill
    # lands: CI caught a "hung" lookup printing a clean result that way. A
    # stopped parent cannot run, and SIGSTOP cannot be caught, so nothing
    # moves between the three signals.
    (
        set +e
        sleep "$secs"
        kill -STOP "$pid" 2>/dev/null
        pkill -9 -P "$pid" 2>/dev/null
        kill -9 "$pid" 2>/dev/null
    ) &
    watcher=$!
    wait "$pid" 2>/dev/null || rc=$?
    kill "$watcher" 2>/dev/null || true
    wait "$watcher" 2>/dev/null || true
    if [[ $rc -eq 137 ]]; then
        return 124
    fi
    return "$rc"
}

# #1820: these are Docker-runtime validations (engine API floor, macOS
# credential-helper deadlock, docker.sock discovery). Under a Podman selection
# they must not run: validating the UNSELECTED docker engine would fail an
# install on an unrelated old Docker daemon, and a docker.sock mapping is
# meaningless for Podman's rootless store. Lifted verbatim by
# tests/test_install_runtime_selection.py.
docker_only_preflight_checks() {
    [[ "${COMPOSE_CMD[0]:-}" == "docker" ]] || return 0
    ensure_docker_engine_supported
    check_docker_credential_helper
    record_docker_sock
}

start_engine() {
    if [[ "$START_STACK" == "0" || "$START_STACK" == "false" ]]; then
        warn "Skipping compose start because --no-start or MAISTRO_START_STACK=0 was set."
        return
    fi

    ensure_compose_runtime
    docker_only_preflight_checks
    # compose_files first: report_arch reads the image list from the same
    # file set `up` will use, so an addon's images are checked too — and
    # ensure_compose_supported feature-probes that same set before anything
    # is built or started.
    compose_files
    # Floor gate first: reject a front-end below the schema floor before
    # printing a plan for it (#407).
    ensure_compose_supported
    # Then show (and validate) exactly what will start — effective files,
    # active profiles, merged render — before `up` runs (#405).
    show_compose_plan
    report_arch
    info "Starting maistro-server..."
    "${COMPOSE_CMD[@]}" "${COMPOSE_FILES[@]}" "${COMPOSE_UP_ARGS[@]}"

    # Read the mapping compose actually bound back before polling (#361):
    # what we resolved is the fallback, what compose published is the truth.
    read_back_effective_ports

    wait_for_engine_health
    wait_for_conductor_health
}

# Poll the resolved-and-read-back configuration (#361). The URLs come from the
# one resolved port configuration — never from the process environment
# directly — so a port customized in .env is probed where it actually binds.
wait_for_engine_health() {
    info "Waiting for engine health..."
    local attempts=0
    until http_ok "${ENGINE_BASE_URL}/health/live" || http_ok "${ENGINE_BASE_URL}/health"; do
        attempts=$((attempts + 1))
        if [[ $attempts -gt 60 ]]; then
            fail "Engine did not become healthy. Check: ${COMPOSE_CMD[*]} ${COMPOSE_FILES[*]} logs maistro-server"
        fi
        sleep 2
    done
    ok "Engine healthy."
}

wait_for_conductor_health() {
    info "Waiting for Conductor UI health..."
    local attempts=0
    until http_ok "${CONDUCTOR_BASE_URL}/health/ready"; do
        attempts=$((attempts + 1))
        if [[ $attempts -gt 60 ]]; then
            fail "Conductor did not become ready. Check: ${COMPOSE_CMD[*]} ${COMPOSE_FILES[*]} logs hive-conductor"
        fi
        sleep 2
    done
    ok "Conductor healthy."
}

# Overwrite a secret-bearing file in place, then unlink it.
#
# NOT secure erasure, and nothing here says it is (#360). On a journaling,
# copy-on-write or compressing filesystem, and on any SSD with wear levelling,
# the original blocks can survive untouched however many zeros are written over
# the logical file. It is worth doing anyway on the plain-file case; it is not
# worth claiming.
#
# It replaces a shell version that was strictly worse than `rm`:
#
#     size="$(wc -c < "$f")"; head -c "$size" /dev/zero > "$f"
#
# The `>` truncates to zero *before* `head` writes anything, so the original
# blocks go back to the allocator first and the zeros land wherever the
# filesystem picks. If that write then failed, the file was left truncated and
# never overwritten — while still printing "shredded". scripts/secret_env.py
# opens the descriptor without O_TRUNC so the zeros reach the blocks the secret
# is actually in, and refuses a symlink or a file it does not own rather than
# zeroing whatever is on the other end.
purge_file() {
    local f="$1"
    [[ -e "$f" ]] || return 0
    if ! secret_file_run purge "$f"; then
        # Python unavailable or the helper refused. Removing the name is the
        # part that always works, and leaving the file would be worse.
        rm -f "$f"
    fi
}

# scripts/secret_env.py against a path that is not $ENV_FILE. secret_env_run
# hardcodes $ENV_FILE, which is right for every caller it has and wrong for the
# two secret-bearing files this section handles.
secret_file_run() {
    local command="$1" path="$2"
    shift 2
    ensure_python
    "${PYTHON_CMD[@]}" "$SCRIPT_DIR/scripts/secret_env.py" "$command" "$path" "$@"
}

# First-run provisioning from the terminal (SPEC-072726-3439 Phase 3): POST
# the wizard-staged credentials to /v1/setup/complete, show the mnemonic
# once, then shred the file. A 409 (already provisioned) is terminal
# consumption — shred there too; only pre-commit failures keep the file for
# retry. Without a staged file, account setup continues in the web UI.
bootstrap_first_run() {
    local creds="${MAISTRO_BOOTSTRAP_CREDENTIALS_FILE:-$PLAN_DIR/bootstrap-credentials.json}"
    local base="$CONDUCTOR_BASE_URL"

    if [[ ! -f "$creds" ]]; then
        info "No staged bootstrap credentials — account setup continues in the web UI."
        return
    fi
    if [[ "$START_STACK" == "0" || "$START_STACK" == "false" ]]; then
        warn "Stack not started; leaving $creds staged for the next run."
        return
    fi

    ensure_python

    # Not a second opinion about first-run state: this probes the same
    # authority the SPA AuthGuard polls (routes/setup.py::_is_setup_complete
    # via GET /v1/setup/status), so the terminal path and the browser path
    # cannot disagree about whether setup still needs doing (#443).
    if curl -sf "$base/v1/setup/status" 2>/dev/null | grep -q '"setup_complete"[[:space:]]*:[[:space:]]*true'; then
        info "Setup already complete — removing staged credentials (consumed)."
        purge_file "$creds"
        return
    fi

    info "Creating first-run accounts from staged credentials..."
    local resp_file="$PLAN_DIR/.setup-response.json" http_code

    # The response carries the 24-word recovery phrase. `curl -o` supplies a
    # mode only when it *creates* the file, and then under the caller's umask
    # — 0644 on a typical system — so the phrase was landing world-readable and
    # stayed that way until the purge (#360). Reserving the path at 0600 first
    # means curl opens an existing file and reuses its mode: there is no
    # instant at which the phrase exists at a wider one.
    #
    # `reserve` purges anything already at the path rather than failing on it.
    # A leftover from an interrupted run is itself secret-bearing, so refusing
    # to proceed would preserve exactly the file we want gone.
    secret_file_run reserve "$resp_file"

    # Until this function returns, an interrupt must not leave the phrase on
    # disk. There was no trap at all before, and the most likely interruption
    # point is the "type yes" prompt below — which blocks indefinitely, by
    # design, with the file at its most interesting.
    #
    # $creds is deliberately NOT purged here: on a pre-commit failure it is
    # kept for retry, which is the existing contract and is stated to the
    # operator on that path.
    trap 'purge_file "$resp_file"; trap - INT TERM EXIT; exit 130' INT TERM
    trap 'purge_file "$resp_file"' EXIT

    http_code="$(curl -sS -o "$resp_file" -w '%{http_code}' \
        -H 'Content-Type: application/json' \
        --data-binary "@$creds" \
        "$base/v1/setup/complete" 2>/dev/null || echo 000)"

    case "$http_code" in
        200)
            ok "Admin and daily-driver accounts created."
            "${PYTHON_CMD[@]}" - "$resp_file" <<'PY'
import json, sys

with open(sys.argv[1], encoding="utf-8") as fh:
    data = json.load(fh)
config = data.get("config", {})
if not config.get("vault_initialized", False):
    print("[warn] vault was not initialized (age missing?) — secrets stay env-based.")
mnemonic = data.get("mnemonic")
if mnemonic:
    words = mnemonic if isinstance(mnemonic, list) else str(mnemonic).split()
    bar = "=" * 64
    print()
    print(bar)
    print("  RECOVERY PHRASE — shown ONCE. Write these 24 words down now.")
    print(bar)
    for i in range(0, len(words), 6):
        print("   " + "  ".join(f"{n+1:2}.{w}" for n, w in enumerate(words[i:i+6], start=i)))
    print(bar)
    if not config.get("identity_persisted", False):
        print("  [warn] The seed was NOT persisted to the vault — this phrase")
        print("  is the ONLY copy of your identity root.")
    print()
PY
            if grep -q '"mnemonic"' "$resp_file" && [[ -t 0 || -r /dev/tty ]]; then
                local confirmed=""
                while [[ "$confirmed" != "yes" ]]; do
                    if [[ -t 0 ]]; then
                        read -r -p "Type 'yes' once you have written the phrase down: " confirmed
                    else
                        read -r -p "Type 'yes' once you have written the phrase down: " confirmed < /dev/tty
                    fi
                done
            fi
            purge_file "$resp_file"
            purge_file "$creds"
            ok "Staged credentials removed. Log in to the UI with your admin or daily-driver account."
            note_residual_risk
            ;;
        409)
            info "Setup already complete (409) — removing staged credentials (consumed)."
            purge_file "$resp_file"
            purge_file "$creds"
            ;;
        *)
            warn "Bootstrap failed (HTTP $http_code). Credentials kept at $creds for retry."
            # stderr redirected before stdin, so a missing $resp_file is silent
            # (a failed input redirect reports on the stderr in effect at the time).
            warn "Response: $(head -c 400 2>/dev/null < "$resp_file")"
            warn "Retry with: curl -sS -H 'Content-Type: application/json' --data-binary @$creds $base/v1/setup/complete"
            ;;
    esac

    # Every branch above falls through to here, so one reset covers all three.
    # Leaving the INT trap installed would hijack Ctrl-C for the rest of the
    # install, and leaving the EXIT trap would run a purge of a path this
    # function no longer owns.
    purge_file "$resp_file"
    trap - INT TERM EXIT
}

# Say what the removal above does and does not promise (#360). The installer
# used to print "shredded", which reads as "the bytes are gone"; on a
# journaling or copy-on-write filesystem, or any SSD with wear levelling, they
# may not be. An operator who needs that guarantee has to know to act, and the
# only place they will read this is here.
note_residual_risk() {
    info "The file was overwritten in place before being unlinked. That is not"
    info "secure erasure: on journaling/copy-on-write filesystems and on SSDs,"
    info "the original blocks may persist. If your threat model includes"
    info "recovery from this disk, rely on full-disk encryption and key"
    info "destruction rather than on this step."
}

# Durable install manifest consumed by `maistro upgrade`. Records the install
# type (git/tag/archive), the authoritative root, the release ref and the
# image tag so upgrade resolves its target from metadata — never from the
# caller's current directory (#353). Written once install.sh has settled the
# source tree and credentials; get.sh delegates here, so every supported curl
# and direct-checkout install produces one.
# The runtime the install manifest records (#1820). The manifest is written
# before start_engine resolves COMPOSE_CMD, so a wizardless or legacy-plan
# install would record the literal `auto` — and `maistro upgrade`
# (_resolve_compose_runtime) honors only a docker/podman recording, re-running
# its docker-first lookup on `auto`. A Podman-owned stack would then be handed
# to a merely-present Docker CLI on the first upgrade. Prefer the front-end
# start_engine resolved; under an unresolved auto, probe the documented
# docker-then-podman order read-only (runtime_compose_cmd runs `compose
# version`, never a bootstrap) and record whoever answers. Only when neither
# answers right now does the manifest keep `auto`, so upgrade keeps probing
# instead of inventing a selection.
manifest_container_runtime() {
    if [[ -n "${COMPOSE_CMD[0]:-}" ]]; then
        echo "${COMPOSE_CMD[0]}"
        return 0
    fi
    local selected
    selected="$(selected_container_runtime)"
    case "$selected" in
        docker | podman)
            echo "$selected"
            return 0
            ;;
    esac
    if runtime_compose_cmd docker || runtime_compose_cmd podman; then
        echo "${COMPOSE_CMD[0]}"
        return 0
    fi
    echo "auto"
}

write_install_manifest() {
    local manifest_dir="$PLAN_DIR"
    local manifest="$manifest_dir/install-manifest.json"
    mkdir -p "$manifest_dir" 2>/dev/null || true
    local itype="" ref="" rev="" source_url="" ts version_json

    if [[ -f "$ARCHIVE_MARKER" ]]; then
        itype="archive"
        ref="$MAISTRO_IMAGE_TAG"
        version_json="null"
        # An archive checkout has no git metadata to derive the upstream from,
        # so get.sh hands the repo URL over explicitly (same delegation as
        # MAISTRO_IMAGE_TAG). Without it, `maistro upgrade` preflight rejects
        # every archive install before running any command.
        source_url="$(sed 's#\.git$##' <<< "${MAISTRO_SOURCE_URL:-}")"
    elif git rev-parse --git-dir >/dev/null 2>&1; then
        rev="$(git rev-parse HEAD 2>/dev/null || true)"
        source_url="$(git remote get-url origin 2>/dev/null | sed 's#\.git$##' || true)"
        if git describe --tags --exact-match >/dev/null 2>&1; then
            itype="tag"
            ref="$(git describe --tags --exact-match 2>/dev/null || true)"
            version_json="\"$ref\""
        else
            itype="git"
            ref="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
            version_json="null"
        fi
    else
        warn "Could not classify the install type (no git checkout or archive marker); \
writing no install manifest. 'maistro upgrade' will fall back to detection."
        return 0
    fi

    ts="$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo unknown)"
    cat > "$manifest" <<MANIFEST_EOF
{
  "kind": "maistro_install_manifest",
  "schema_version": 1,
  "install_type": "$itype",
  "install_root": "$PWD",
  "install_surface": "$INSTALL_SURFACE",
  "version": $version_json,
  "ref": "$ref",
  "revision": "$rev",
  "image_tag": "$MAISTRO_IMAGE_TAG",
  "delivery_mode": "$(effective_delivery_mode)",
  "container_runtime": "$(manifest_container_runtime)",
  "source_url": "$source_url",
  "plan_dir": "$PLAN_DIR",
  "installed_at": "$ts"
}
MANIFEST_EOF
    ok "Wrote install manifest ($itype@$ref) to $manifest"

    # Discovery pointer: `maistro upgrade` reads the manifest from the
    # canonical <root>/.maistro-install regardless of where the plan
    # artifacts were materialized, so a custom --plan-dir install leaves a
    # copy there recording the selected plan_dir. Without it, upgrade would
    # discard the manifest and regenerate guessed compose defaults.
    if [[ "$PLAN_DIR" != ".maistro-install" && "$PLAN_DIR" != "$PWD/.maistro-install" ]]; then
        mkdir -p "$PWD/.maistro-install" 2>/dev/null || true
        cp "$manifest" "$PWD/.maistro-install/install-manifest.json" 2>/dev/null || true
        ok "Recorded plan_dir pointer at $PWD/.maistro-install/install-manifest.json"
    fi
}

# The front-end recovery/success text names (#1820). A --no-start run
# (MAISTRO_START_STACK=0/--no-start) never enters start_engine, so COMPOSE_CMD
# is unresolved; the old `:-docker compose` fallback then printed Docker
# commands for an install whose plan selected Podman — recovery text naming
# the OTHER runtime is exactly what #1820 forbids. Prefer the resolved
# front-end; else probe the selection's own CLI (a read-only `compose
# version`, never a bootstrap); else name the selection literally, so the
# text is actionable even on a machine where the front-end answers later.
compose_line_cmd() {
    if [[ -n "${COMPOSE_CMD[*]:-}" ]]; then
        echo "${COMPOSE_CMD[*]}"
        return 0
    fi
    local selected
    selected="$(selected_container_runtime)"
    case "$selected" in
        docker | podman)
            if runtime_compose_cmd "$selected"; then
                echo "${COMPOSE_CMD[*]}"
            else
                echo "$selected compose"
            fi
            return 0
            ;;
    esac
    # auto: the same documented docker-then-podman order detect_compose_cmd
    # probes with; a literal fallback keeps the text honest when neither
    # CLI answers right now.
    if runtime_compose_cmd docker || runtime_compose_cmd podman; then
        echo "${COMPOSE_CMD[*]}"
        return 0
    fi
    echo "docker compose"
}

# Write operator recovery commands next to the plan artifacts and echo the
# path in print_success (SPEC-072726-3439 Phase 3).
write_recovery_md() {
    mkdir -p "$PLAN_DIR"
    # Declare and assign separately (SC2155): compose_line_cmd probes the
    # selected runtime read-only and its failure is handled inside the
    # function, so `local` must not mask that exit status.
    local compose_line
    compose_line="$(compose_line_cmd) ${COMPOSE_FILES[*]:--f $COMPOSE_FILE}"
    cat > "$PLAN_DIR/RECOVERY.md" <<EOF
# Maistro recovery & operations

Generated by install.sh on $(date -u +"%Y-%m-%dT%H:%M:%SZ"). All commands run
from the repo root: $PWD

| Action   | Command |
|----------|---------|
| Status   | \`$compose_line ps\` |
| Logs     | \`$compose_line logs -f --tail=200\` |
| Restart  | \`$compose_line restart\` |
| Stop     | \`$compose_line down\` |
| Start    | \`$compose_line up -d\` |
| Backup   | \`$compose_line exec postgres pg_dump -U maistro maistro > backup.sql\` |
| Teardown | \`$compose_line down -v\`  (deletes all volumes/data) |

A generated Makefile with the same targets lives at \`$PLAN_DIR/Makefile\`.

## Identity recovery

If crypto identity was enabled at setup, the 24-word recovery phrase shown
once during install can re-materialize the identity root. Keep it offline.

## Re-running the installer

Re-running ./install.sh over a healthy install performs updates only — it
will not overwrite accounts (setup is one-shot) and will not re-prompt for
credentials.
EOF
    ok "Recovery commands written to $PLAN_DIR/RECOVERY.md"
}

# Install the host-side `maistro` CLI so `maistro builders` (the interactive
# coding TUI) works after a curl install. Installs from the checked-out source:
# maistro-core (the CLI + entrypoint) plus maistro-bootstrap (builders agent
# loop/session/sandbox, and the typer/rich the CLI imports), with textual +
# anthropic for the TUI. This sidesteps the maistro-core[builders] extra, which
# would try to resolve maistro-bootstrap from PyPI.
install_cli() {
    if [[ "$INSTALL_CLI" == "0" || "$INSTALL_CLI" == "false" ]]; then
        warn "Skipping host CLI install (--no-cli or MAISTRO_INSTALL_CLI=0)."
        return
    fi

    local core="$PWD/packages/maistro-core"
    local bootstrap="$PWD/packages/maistro-bootstrap"
    local rsi="$PWD/packages/maistro-rsi"
    local evolve="$PWD/packages/maistro-evolve"
    if [[ ! -d "$core" || ! -d "$bootstrap" ]]; then
        warn "Cannot find maistro-core/maistro-bootstrap sources; skipping CLI install."
        return
    fi

    ensure_uv
    info "Installing the 'maistro' CLI on the host (enables the 'maistro builders' TUI)..."
    # The package to install commands from is the positional argument (a path is
    # accepted); --with adds the extra requirements the CLI/TUI need at runtime.
    local -a with_args=(
        --with "$bootstrap"
        --with "textual>=0.61"
        --with "anthropic>=0.28"
    )
    # Add the RSI self-improvement stack + its objective code-quality toolchain so
    # `python -m maistro_rsi run --fitness` can score candidates (ruff/mypy/bandit/
    # radon/pylint/interrogate/complexipy/vulture/coverage must be importable, or
    # the fitness gates silently degrade to "unenforced").
    [[ -d "$rsi" ]] && with_args+=(--with "$rsi")
    [[ -d "$evolve" ]] && with_args+=(--with "$evolve")
    local qtool
    for qtool in ruff mypy bandit radon pylint interrogate complexipy vulture coverage; do
        with_args+=(--with "$qtool")
    done
    if "${UV_CMD[@]}" tool install --force "${with_args[@]}" "$core"; then
        ok "Installed the 'maistro' CLI (+ RSI fitness toolchain)."
        # Ensure the uv tool bin dir (e.g. ~/.local/bin) is on PATH for new shells.
        "${UV_CMD[@]}" tool update-shell >/dev/null 2>&1 || true
        persist_repo_root
    else
        warn "Could not install the 'maistro' CLI. Retry later from the repo root with:"
        warn "  uv tool install --with packages/maistro-bootstrap --with textual --with anthropic packages/maistro-core"
    fi
}

# `maistro builders` runs on the bare host, not in a container, so it needs to
# know where this checkout (and its .env / LiteLLM gateway) lives even when
# run from some other project directory later. Persist MAISTRO_REPO_ROOT so
# new shells pick it up without the user exporting it manually every time.
persist_repo_root() {
    local root="$PWD"
    if command -v setx >/dev/null 2>&1; then
        # Windows (including Git Bash/MSYS) — persists via the registry,
        # picked up by shells opened after this one.
        setx MAISTRO_REPO_ROOT "$root" >/dev/null 2>&1 || true
    fi
    local rc line="export MAISTRO_REPO_ROOT=\"$root\""
    for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
        [[ -f "$rc" ]] || continue
        grep -q "MAISTRO_REPO_ROOT=" "$rc" 2>/dev/null && continue
        {
            echo ""
            echo "# maistro-server install.sh — lets 'maistro builders' find this checkout from any directory."
            echo "$line"
        } >> "$rc"
    done
    ok "Set MAISTRO_REPO_ROOT=$root for new shells (open a new terminal for it to take effect)."
}

print_success() {
    echo ""
    echo "maistro-server is ready"
    echo "  Engine API:  ${ENGINE_BASE_URL}"
    echo "  Conductor:   ${CONDUCTOR_BASE_URL}  (chat, DAGs, deck builder)"
    echo "  Token:       stored in $ENV_FILE as MAISTRO_ROUTER_API_KEY (not printed)"
    echo "  Install dir: $PWD"
    echo "  Plan dir:    $PLAN_DIR"
    echo ""
    echo "Commands:"
    echo "  Logs:  $(compose_line_cmd) ${COMPOSE_FILES[*]:--f $COMPOSE_FILE} logs -f maistro-server"
    echo "  Stop:  $(compose_line_cmd) ${COMPOSE_FILES[*]:--f $COMPOSE_FILE} down"
    echo ""
    if [[ "$INSTALL_CLI" != "0" && "$INSTALL_CLI" != "false" ]]; then
        echo "Local CLI:"
        echo "  maistro builders   Interactive coding TUI (open a new terminal first — picks up the LiteLLM gateway automatically)"
        echo "  maistro --help     All commands"
        echo "  (If 'maistro' is not found, run 'uv tool update-shell' and open a new shell.)"
        echo ""
    fi
    echo "Security note: services are bound to localhost by default. Do not set"  # DevSkim: ignore DS162092 until 2027-12-31
    echo "MAISTRO_BIND_HOST=0.0.0.0 until auth, network, and sandbox exposure have been reviewed."  # DevSkim: ignore DS162092 until 2027-12-31
    echo ""
}

# Open the Conductor UI once the stack is up. macOS uses `open`; under WSL
# there's no X server, so hand off to the Windows side (explorer.exe/cmd.exe);
# plain Linux uses `xdg-open` when a display is present. Skipped with
# --no-open / MAISTRO_OPEN_BROWSER=0.
open_browser() {
    [[ "$OPEN_BROWSER" == "0" || "$OPEN_BROWSER" == "false" ]] && return 0
    [[ "$START_STACK" == "0" || "$START_STACK" == "false" ]] && return 0

    local url="$CONDUCTOR_BASE_URL"
    if is_macos && command -v open >/dev/null 2>&1; then
        info "Opening the Conductor UI: $url"
        open "$url" >/dev/null 2>&1 || true
    elif is_wsl; then
        info "Opening the Conductor UI on the Windows side: $url"
        if command -v explorer.exe >/dev/null 2>&1; then
            explorer.exe "$url" >/dev/null 2>&1 || true
        elif command -v cmd.exe >/dev/null 2>&1; then
            cmd.exe /c start "$url" >/dev/null 2>&1 || true
        fi
    elif command -v xdg-open >/dev/null 2>&1 && [[ -n "${DISPLAY:-}" ]]; then
        info "Opening the Conductor UI: $url"
        xdg-open "$url" >/dev/null 2>&1 || true
    fi
}

main() {
    echo ""
    echo "maistro-server installer"
    echo "security-first agent runtime"
    echo ""

    [[ -f "$COMPOSE_FILE" ]] || fail "Missing $COMPOSE_FILE. Run this from the maistro-server repo root."
    run_feature_wizard
    write_install_manifest
    sync_env_file
    validate_env_contract
    resolve_effective_config
    start_engine
    bootstrap_first_run
    write_recovery_md
    install_cli
    print_success
    open_browser
}

main
