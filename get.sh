#!/usr/bin/env bash
set -euo pipefail

# Public bootstrapper.
#
# Usage:
#   curl -fsSL https://get.hiveconductor.dev | bash
#   curl -fsSL https://raw.githubusercontent.com/Agent-StrongHold/Project-mAIstro/main/get.sh | bash
#
# This script needs bash and is the entrypoint for macOS, Linux, and WSL2.
# On native Windows (no bash), use get.ps1 instead — from PowerShell:
#   irm https://raw.githubusercontent.com/Agent-StrongHold/Project-mAIstro/main/get.ps1 | iex
# get.ps1 sets up WSL2 + Ubuntu, then runs this same script inside it.
#
# This script installs/updates the maistro-server source tree, then delegates to
# ./install.sh so the same interactive feature/deployment flow is used everywhere.
#
# Version selection (E5/#298, ADR-073126-c4e1):
#
#   ./get.sh                          # latest RELEASE tag (default)
#   ./get.sh --version v1.0.0         # exactly that release tag
#   MAISTRO_VERSION=v1.0.0-rc1 ./get.sh
#   ./get.sh --channel dev            # develop branch, for contributors
#   ./get.sh --branch my/topic        # any branch, for development
#
# The default used to be "clone branch main", which made "install v1.0.0"
# inexpressible and meant two people running the same command a week apart got
# different code. The default is now a tag, which is immutable.
#
# Re-running with a different selection (--channel dev after a stable install,
# --branch my/topic, --version vX.Y.Z) switches the existing checkout to that
# ref (#411): the requested ref is fetched by explicit refspec first, the
# switch is refused while tracked source files carry uncommitted changes, and
# a failed switch rolls the checkout back to where it was. Untracked files —
# .env, data, anything else the user put there — are never touched.

# SECURITY-REVIEW: MAISTRO_REPO selects an external GitHub source; every use
# below remains a quoted URL or argv value and is never evaluated as shell code.
REPO="${MAISTRO_REPO:-Agent-StrongHold/Project-mAIstro}"
# No default: an empty MAISTRO_BRANCH means "resolve a release tag". Defaulting
# it to `main` here would make an explicit branch request indistinguishable
# from no request at all.
BRANCH="${MAISTRO_BRANCH:-}"
VERSION="${MAISTRO_VERSION:-}"
CHANNEL="${MAISTRO_CHANNEL:-stable}"
# 1 = refuse to install anything when no release tag can be resolved, instead
# of falling back to a branch. For CI and for anyone who needs the install to
# be reproducible or not at all.
REQUIRE_RELEASE="${MAISTRO_REQUIRE_RELEASE:-0}"
# Branch installed when the stable channel has no release to resolve. `main` and
# not `develop` on purpose: ADR-073126-c4e1 §2 makes `main` the only branch a
# final release tag may point at, so it is the closest thing to "the released
# line" while no release exists.
NO_RELEASE_FALLBACK_BRANCH="main"
LEGACY_DIR="$HOME/.maistro"
# The engine is maistro-server (#2672); the default install directory moved
# with it. PREVIOUS_NAME_DIR is where every pre-rename install lives — it is
# read (moved / its .env carried over), never written.
PREVIOUS_NAME_DIR="$HOME/.maistro/maistro-engine"  # legacy-name: maistro-engine
DEFAULT_INSTALL_DIR="$HOME/.maistro/maistro-server"
INSTALL_DIR="${MAISTRO_DIR:-$DEFAULT_INSTALL_DIR}"
REPO_URL="https://github.com/${REPO}.git"
ARCHIVE_MARKER=".maistro-archive-install"

# Set by resolve_ref(): REF_KIND is `tag` or `branch`, REF is the tag/branch
# name, ARCHIVE_URL is the matching codeload tarball, and IMAGE_TAG is the
# container tag install.sh should pin the compose stack to.
REF_KIND=""
REF=""
ARCHIVE_URL=""
IMAGE_TAG=""

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

info() { echo -e "${BLUE}[maistro]${NC} $*"; }
ok() { echo -e "${GREEN}[ok]${NC} $*"; }
warn() { echo -e "${YELLOW}[warn]${NC} $*"; }
fail() { echo -e "${RED}[error]${NC} $*" >&2; exit 1; }

usage() {
    cat <<'EOF'
Usage: get.sh [options] [-- install.sh options]

Version selection:
  --version VERSION   Install exactly this release tag (e.g. v1.0.0, v1.0.0-rc1).
                      A bare 1.0.0 is accepted and normalized to v1.0.0.
  --channel stable    Latest published release tag. This is the default.
  --channel dev       The 'develop' branch — for contributors, not for users.
  --branch NAME       Any branch, for development. Overrides --channel.
  --require-release   Fail instead of falling back to a branch when no release
                      tag can be resolved.
  -h, --help          Show this help.

Re-running with a different channel switches the existing checkout to that
ref (#411). The switch is refused while tracked source files carry
uncommitted changes — commit or stash them first. Your .env, data, and other
untracked files are kept on every path.

Everything after `--`, and any unrecognized option, is passed straight through
to install.sh (e.g. --answers-file, --skip-wizard, --no-start).

Environment:
  MAISTRO_VERSION, MAISTRO_CHANNEL, MAISTRO_BRANCH, MAISTRO_REQUIRE_RELEASE,
  MAISTRO_REPO (default: Agent-StrongHold/Project-mAIstro), MAISTRO_DIR,
  MAISTRO_SHA256SUMS_URL (override; a tagged install verifies install.sh
    against the release's own SHA256SUMS by default),
  MAISTRO_GITHUB_TOKEN (only used to raise the GitHub API rate limit).
EOF
}

# Normalize a user-supplied version to the tag form the repo actually uses.
# `1.0.0` and `v1.0.0` name the same release to a human; only one of them is a
# real ref, so accept both and emit the real one.
normalize_version() {
    local v="$1"
    [[ "$v" == v* ]] && printf '%s\n' "$v" || printf 'v%s\n' "$v"
}

# Latest published release tag via the GitHub API, or empty when there is none.
#
# /releases/latest deliberately excludes prereleases and drafts, which is the
# behavior we want for a default install: an rc must be asked for by name, never
# handed to someone who just ran the one-liner.
latest_release_tag() {
    command -v curl >/dev/null 2>&1 || return 0
    local api="https://api.github.com/repos/${REPO}/releases/latest"
    local -a auth=()
    local token="${MAISTRO_GITHUB_TOKEN:-${GITHUB_TOKEN:-}}"
    [[ -n "$token" ]] && auth=(-H "Authorization: Bearer ${token}")
    local body
    # No -f: a 404 (no releases yet) is an expected answer here, not an error,
    # and the caller distinguishes "no releases" from "could not ask".
    body="$(curl -sSL --max-time 20 -H 'Accept: application/vnd.github+json' \
        "${auth[@]}" "$api" 2>/dev/null)" || return 0
    printf '%s' "$body" \
        | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' \
        | head -1
}

# Decide what to install, once, before anything is downloaded. Explicit beats
# implicit throughout: --version wins over --branch wins over --channel.
resolve_ref() {
    if [[ -n "$VERSION" ]]; then
        REF_KIND="tag"
        REF="$(normalize_version "$VERSION")"
        info "Installing release ${REF} (requested explicitly)."
    elif [[ -n "$BRANCH" ]]; then
        REF_KIND="branch"
        REF="$BRANCH"
        warn "Installing branch '${REF}' — a branch moves. Use --version vX.Y.Z for a reproducible install."
    elif [[ "$CHANNEL" == "dev" ]]; then
        REF_KIND="branch"
        REF="develop"
        warn "Channel 'dev': installing the 'develop' branch. Unreleased code — expect breakage."
    elif [[ "$CHANNEL" == "stable" ]]; then
        REF="$(latest_release_tag)"
        if [[ -n "$REF" ]]; then
            REF_KIND="tag"
            info "Installing latest release ${REF}."
        else
            # No releases published yet (today: the repo has zero tags), or the
            # API was unreachable. Neither is a reason to install silently —
            # say exactly what is about to happen and how to avoid it.
            if [[ "$REQUIRE_RELEASE" == "1" || "$REQUIRE_RELEASE" == "true" ]]; then
                fail "No published release found for ${REPO} and MAISTRO_REQUIRE_RELEASE=1 was set. Nothing installed."
            fi
            REF_KIND="branch"
            REF="$NO_RELEASE_FALLBACK_BRANCH"
            warn "No published release found for ${REPO} (the GitHub API returned none, or was unreachable)."
            warn "Falling back to the '${REF}' branch, which is where release tags are cut from."
            warn "This is NOT a pinned install: '${REF}' moves. To pin, re-run with --version vX.Y.Z"
            warn "once a release exists, or with --require-release to fail instead of falling back."
        fi
    else
        fail "Unknown channel '${CHANNEL}'. Use --channel stable or --channel dev."
    fi

    if [[ "$REF_KIND" == "tag" ]]; then
        ARCHIVE_URL="https://github.com/${REPO}/archive/refs/tags/${REF}.tar.gz"
        # A tagged install pins the container images to the matching tag, so
        # the compose stack and the source tree are the same release.
        IMAGE_TAG="$REF"
        # Verify the laid-down install.sh against the SHA256SUMS manifest the
        # release workflow attaches to this release (#84: checksums verify
        # externally, with no env var required). Deterministic from the tag;
        # an explicit MAISTRO_SHA256SUMS_URL wins as an override.
        if [[ -z "${MAISTRO_SHA256SUMS_URL:-}" ]]; then
            MAISTRO_SHA256SUMS_URL="https://github.com/${REPO}/releases/download/${REF}/SHA256SUMS"
        fi
    else
        ARCHIVE_URL="https://github.com/${REPO}/archive/refs/heads/${REF}.tar.gz"
        # No published image corresponds to an arbitrary branch commit, so a
        # branch install uses the moving tag — and install.sh builds from
        # source anyway unless image_pull is explicitly readied.
        IMAGE_TAG="latest"
    fi
}

# Existing checkouts may still point at a retired default remote. REPO is the
# source of truth for where updates should come from, so converge origin before
# fetch.
ensure_git_origin() {
    local current expected current_slug expected_slug
    expected="$REPO_URL"
    current="$(git -C "$INSTALL_DIR" remote get-url origin 2>/dev/null || true)"
    if [[ -z "$current" ]]; then
        info "Adding origin remote ${expected}..."
        git -C "$INSTALL_DIR" remote add origin "$expected"
        return
    fi
    current_slug="$(printf '%s\n' "${current%.git}" \
        | sed -nE 's|^https://github.com/([^/]+/[^/]+)$|\1|p;s|^git@github.com:([^/]+/[^/]+)$|\1|p')"
    expected_slug="$REPO"
    if [[ "$current_slug" != "$expected_slug" ]]; then
        info "Retargeting checkout remote from ${current} to ${expected}..."
        git -C "$INSTALL_DIR" remote set-url origin "$expected"
    fi
}

# The checkout's current position, for messages and for rollback: the branch
# name when HEAD is on one, else the short SHA of the detached commit.
current_ref_label() {
    local branch
    branch="$(git -C "$INSTALL_DIR" symbolic-ref -q --short HEAD || true)"
    if [[ -n "$branch" ]]; then
        printf '%s' "$branch"
    else
        git -C "$INSTALL_DIR" rev-parse --short HEAD 2>/dev/null || printf 'unknown'
    fi
}

# True when the checkout already sits on the requested ref: on branch $REF, or
# at tag $REF. Anything else — another branch, another tag, a detached HEAD —
# makes this run a channel change, which is the case that must not proceed on
# a dirty tree.
is_on_requested_ref() {
    if [[ "$REF_KIND" == "tag" ]]; then
        local tagged
        # rev-list -n 1 peels an annotated tag to its commit, like ^{commit},
        # without the brace syntax the install-function gate cannot tell from
        # an invoked command.
        tagged="$(git -C "$INSTALL_DIR" rev-list -n 1 "refs/tags/${REF}" 2>/dev/null || true)"
        [[ -n "$tagged" && "$tagged" == "$(git -C "$INSTALL_DIR" rev-parse HEAD)" ]]
    else
        [[ "$(git -C "$INSTALL_DIR" symbolic-ref -q --short HEAD || true)" == "$REF" ]]
    fi
}

# True when a tracked file differs from HEAD, staged or not. Untracked files
# (.env, data, notes) never count: a checkout cannot touch them.
has_dirty_tracked_changes() {
    ! git -C "$INSTALL_DIR" diff-index --quiet HEAD --
}

# Fetch the requested ref into the ref the checkout step reads, by explicit
# refspec.
#
# The bare `git fetch --depth 1 origin develop` this used to run is exactly
# what broke a channel change (#411): the one-liner installs a single-branch
# clone (`--depth 1 --branch <ref>`), whose remote.origin.fetch maps only that
# one branch, so a named branch landed in FETCH_HEAD alone and
# refs/remotes/origin/develop was never created — the `checkout -B develop
# origin/develop` after it then died with "'origin/develop' is not a commit".
# Naming the destination ref sidesteps the clone's refspec entirely, and
# naming the source side (refs/heads/ or refs/tags/) keeps the fetch from ever
# asking the remote for an arbitrary SHA. --force lets the target ref move
# non-fast-forward, which a shallow tip routinely is relative to whatever a
# previous channel left behind.
fetch_requested_ref() {
    local spec
    if [[ "$REF_KIND" == "tag" ]]; then
        spec="refs/tags/${REF}:refs/tags/${REF}"
    else
        spec="refs/heads/${REF}:refs/remotes/origin/${REF}"
    fi
    if ! git -C "$INSTALL_DIR" fetch --depth 1 --force origin "$spec"; then
        fail "Could not fetch ${REF} from ${REPO_URL}. Your checkout is untouched, still on $(current_ref_label). Check the spelling of the ref and your network connection, then re-run."
    fi
}

# Put the checkout back the way a failed switch found it. Never --force: the
# switch is gated on a clean tree, so everything in the worktree is either the
# user's (untracked files survive any checkout) or an artifact of the aborted
# switch, and a plain checkout restores the position without discarding data.
# If even that fails, hand the user the exact command to inspect.
restore_previous_checkout() {
    local prev_head="$1" prev_branch="$2"
    warn "Switching to ${REF} failed; restoring the previous checkout..."
    if [[ -n "$prev_branch" ]]; then
        git -C "$INSTALL_DIR" checkout -q -B "$prev_branch" "$prev_head" && return 0
    else
        git -C "$INSTALL_DIR" checkout -q --detach "$prev_head" && return 0
    fi
    warn "Could not restore the previous checkout automatically — inspect 'git -C ${INSTALL_DIR} status'."
}

# Check out the fetched ref. On failure, restore the previous position and
# stop: a channel change must never leave the tree half-switched (#411).
switch_to_requested_ref() {
    local prev_head prev_branch
    prev_head="$(git -C "$INSTALL_DIR" rev-parse HEAD)"
    prev_branch="$(git -C "$INSTALL_DIR" symbolic-ref -q --short HEAD || true)"
    if [[ "$REF_KIND" == "tag" ]]; then
        # --force so re-running with the same tag after an upstream retag
        # (which should never happen — tags are immutable per ADR-073126-c4e1
        # §2 — but would otherwise wedge the checkout) still converges. It
        # stays off for a dirty tree: re-running with the same tag must never
        # discard the user's uncommitted edits (#411); git then refuses only a
        # real conflict, and the rollback below puts the position back.
        local force_args=(--force)
        if has_dirty_tracked_changes; then
            force_args=()
        fi
        if ! git -C "$INSTALL_DIR" checkout ${force_args[@]+"${force_args[@]}"} --detach "refs/tags/${REF}"; then
            restore_previous_checkout "$prev_head" "$prev_branch"
            fail "Could not check out ${REF}; your checkout is back on $(current_ref_label)."
        fi
    elif ! git -C "$INSTALL_DIR" checkout -B "$REF" "refs/remotes/origin/${REF}"; then
        restore_previous_checkout "$prev_head" "$prev_branch"
        fail "Could not check out ${REF}; your checkout is back on $(current_ref_label)."
    fi
}

# Files an earlier run of this installer can leave in $INSTALL_DIR without a
# checkout ever landing there. Anything else in the directory might be the
# user's, so it is never adopted.
UNFINISHED_INSTALL_FILES=(.env .DS_Store)

# True when $1 holds nothing but what an unfinished install leaves behind:
# a .env (the user's keys, which must survive) and macOS Finder litter.
#
# Before this, that state was unrecoverable. An install that died after the
# .env was written -- an older get.sh migrated it *before* cloning -- left a
# directory that is not a git checkout, so every later run of the one-liner
# stopped at "exists but is not a git checkout", and the only way forward was
# to find the directory and move it aside by hand.
is_unfinished_install() {
    local dir="$1" entry name allowed
    [[ -d "$dir" && ! -e "$dir/.git" ]] || return 1
    [[ -f "$dir/.env" ]] || return 1
    for entry in "$dir"/.[!.]* "$dir"/..?* "$dir"/*; do
        [[ -e "$entry" ]] || continue
        name="${entry##*/}"
        allowed=1
        local f
        for f in "${UNFINISHED_INSTALL_FILES[@]}"; do
            [[ "$name" == "$f" ]] && allowed=0
        done
        [[ $allowed -eq 0 ]] || return 1
    done
    return 0
}

# Clone beside the unfinished directory, carry its .env across, and swap.
# Nothing is removed until the clone has succeeded, and the old directory is
# taken down with rmdir -- which refuses a non-empty directory -- so a file
# this function did not expect makes it stop rather than delete it.
adopt_unfinished_install() {
    local staging="${INSTALL_DIR}.clone.$$"
    warn "Found an unfinished install at $INSTALL_DIR: only its .env is there, no checkout."
    info "Cloning maistro-server ${REF} fresh and keeping that .env..."
    rm -rf "$staging"
    if ! git clone --depth 1 --branch "$REF" "$REPO_URL" "$staging"; then
        rm -rf "$staging"
        fail "Clone failed; $INSTALL_DIR is untouched. Re-run once the network or repository is reachable."
    fi
    mv "$INSTALL_DIR/.env" "$staging/.env"
    rm -f "$INSTALL_DIR/.DS_Store"
    rmdir "$INSTALL_DIR" || fail "$INSTALL_DIR gained unexpected content during install; the fresh checkout is at $staging."
    mv "$staging" "$INSTALL_DIR"
    ok "Recovered the unfinished install at ${REF}; your .env was kept."
}

download_with_git() {
    if [[ -d "$INSTALL_DIR/.git" ]]; then
        info "Updating existing maistro-server checkout at $INSTALL_DIR..."
        ensure_git_origin
        # Refuse a channel change on a dirty tree: the user's uncommitted
        # source edits would otherwise be silently discarded (the tag path
        # ran checkout --force unconditionally) or half-mixed into the new
        # ref (#411). A same-ref re-run keeps git's own protection, as before.
        if ! is_on_requested_ref && has_dirty_tracked_changes; then
            fail "The checkout at $INSTALL_DIR has uncommitted changes to tracked files, and switching from $(current_ref_label) to ${REF} would discard or mix them. Commit, stash, or remove the changes first (your .env and other untracked files are kept either way), then re-run."
        fi
        fetch_requested_ref
        switch_to_requested_ref
        ok "Updated source checkout to ${REF}."
        return
    fi

    if [[ -e "$INSTALL_DIR" ]]; then
        if is_unfinished_install "$INSTALL_DIR"; then
            adopt_unfinished_install
            return
        fi
        fail "$INSTALL_DIR exists but is not a git checkout. Move it aside or set MAISTRO_DIR."
    fi

    info "Cloning maistro-server ${REF} into $INSTALL_DIR..."
    # `--branch` takes a tag name too, and with --depth 1 leaves HEAD detached
    # at the tag — which is what a pinned install should look like.
    git clone --depth 1 --branch "$REF" "$REPO_URL" "$INSTALL_DIR"
    ok "Cloned source checkout at ${REF}."
}

download_with_archive() {
    if [[ -e "$INSTALL_DIR" && ! -e "$INSTALL_DIR/$ARCHIVE_MARKER" ]]; then
        fail "$INSTALL_DIR exists but was not created by this installer. Move it aside or set MAISTRO_DIR."
    fi
    command -v curl >/dev/null 2>&1 || fail "curl is required when git is unavailable."
    command -v tar >/dev/null 2>&1 || fail "tar is required when git is unavailable."

    if [[ -e "$INSTALL_DIR/$ARCHIVE_MARKER" ]]; then
        # The marker records the ref it came from (readers only test for the
        # file's existence), so a channel switch can be announced as one.
        local previous_ref
        previous_ref="$(head -1 "$INSTALL_DIR/$ARCHIVE_MARKER" 2>/dev/null || true)"
        if [[ -n "$previous_ref" && "$previous_ref" != "$REF" ]]; then
            info "Switching archive install from ${previous_ref} to ${REF} (only .env is preserved)."
        fi
        info "Updating existing maistro-server archive checkout at $INSTALL_DIR..."
    else
        info "Downloading maistro-server ${REF} archive..."
    fi

    local tmp
    tmp="$(mktemp -d "${TMPDIR:-/tmp}/maistro.XXXXXX")"
    curl -fsSL "$ARCHIVE_URL" | tar -xz -C "$tmp" --strip-components=1
    if [[ -e "$INSTALL_DIR/$ARCHIVE_MARKER" ]]; then
        # Updating in place: drop the old tree (keep .env) before laying down the
        # fresh archive, so files removed/renamed upstream don't linger as stale.
        find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 ! -name '.env' -exec rm -rf {} +
    fi
    mkdir -p "$INSTALL_DIR"
    cp -R "$tmp"/. "$INSTALL_DIR"/
    rm -rf "$tmp"
    printf '%s\n' "$REF" >"$INSTALL_DIR/$ARCHIVE_MARKER"
    ok "Source archive is up to date."
}

migrate_legacy_install() {
    # The previous public installer wrote .env directly into ~/.maistro.
    # The new default is the nested ~/.maistro/maistro-server checkout. If
    # we're on the default path and the old .env exists without a new one,
    # copy it over so existing users keep their tokens and provider keys.
    [[ "$INSTALL_DIR" == "$DEFAULT_INSTALL_DIR" ]] || return 0
    [[ -f "$LEGACY_DIR/.env" ]] || return 0
    [[ -f "$INSTALL_DIR/.env" ]] && return 0

    warn "Found legacy install at $LEGACY_DIR — migrating .env to $INSTALL_DIR."
    # The migration runs scripts/secret_env.py, so it needs an interpreter —
    # resolved through the same bootstrap contract install.sh uses (#1821).
    # This used to be a bare `python3`, invoked before install.sh could fix
    # anything up: on a host without Python the migration died mid-flight;
    # on PEP 668 hosts the old pip-based uv fallback would have refused.
    # Resolution happens BEFORE anything is created, so a failure below
    # leaves both .env files exactly as they were.
    # shellcheck source=scripts/bootstrap-runtime.sh
    source "$INSTALL_DIR/scripts/bootstrap-runtime.sh"
    ensure_python
    mkdir -p "$INSTALL_DIR"
    # `cp` creates under the caller's umask and the old `chmod 600` ran after
    # the credentials were already on disk (#357). Pipe through the installer's
    # helper instead, which creates the destination at 0600 with O_CREAT|O_EXCL
    # before the first byte. `|| true` is gone with it: a migration that
    # silently failed left the user believing their keys had moved.
    if ! "${PYTHON_CMD[@]}" "$INSTALL_DIR/scripts/secret_env.py" create "$INSTALL_DIR/.env" \
            < "$LEGACY_DIR/.env"; then
        fail "Could not migrate $LEGACY_DIR/.env to $INSTALL_DIR/.env (see above). Your existing file is untouched."
    fi
    ok "Migrated .env. Old copy left at $LEGACY_DIR/.env — remove it once verified."
}

adopt_renamed_install() {
    # An install made before the engine rename (#2672) keeps updating in
    # place at its existing path. The directory is NOT moved: the compose
    # project name (and with it the pgdata/conductor/workspace named
    # volumes) derives from the directory name, so silently relocating an
    # install would strand its data behind a new project name. Existing
    # installs resolve to the previous-named directory; fresh installs get
    # the new default; an explicit MAISTRO_DIR is the operator's decision,
    # not ours to second-guess. Moving an existing install is documented in
    # MIGRATION.md as an operator-driven step.
    [[ "$INSTALL_DIR" == "$DEFAULT_INSTALL_DIR" ]] || return 0
    [[ -e "$PREVIOUS_NAME_DIR" ]] || return 0
    if [[ ! -e "$INSTALL_DIR" ]]; then
        info "Found previous install at $PREVIOUS_NAME_DIR — updating it in place (the engine is now maistro-server; see MIGRATION.md)."
        INSTALL_DIR="$PREVIOUS_NAME_DIR"
    fi
}

# A fresh install at the new default path starts empty; a pre-rename
# install always resolves to its existing directory in adopt_renamed_install
# above, where its .env already lives, so no credential carry-over is needed.

bootstrap_source() {
    # Resolve a previous-named install BEFORE downloading, so an old
    # checkout updates in place at its existing path. adopt_renamed_install
    # never creates $INSTALL_DIR — doing so would trip the "exists but not a
    # checkout" guard in download_with_git and the missing-marker guard in
    # download_with_archive, blocking legacy users from installing/updating.
    # Tag the install as the curl bootstrapper's responsibility so install.sh
    # records install_surface=curl in the upgrade manifest (#353).
    export MAISTRO_INSTALL_SURFACE=curl
    adopt_renamed_install
    if command -v git >/dev/null 2>&1; then
        download_with_git
    else
        warn "git not found; falling back to source archive download."
        download_with_archive
    fi
    migrate_legacy_install
}

resolve_args_paths() {
    # Rewrite relative --answers-file paths to absolute while cwd is still
    # the caller's, before run_installer cd's into INSTALL_DIR.
    local args=() arg prev=""
    for arg in "$@"; do
        if [[ "$prev" == "--answers-file" && "$arg" != /* ]]; then
            arg="$(cd "$(dirname "$arg")" && pwd)/$(basename "$arg")"
        elif [[ "$arg" == --answers-file=* && "${arg#--answers-file=}" != /* ]]; then
            local rel="${arg#--answers-file=}"
            arg="--answers-file=$(cd "$(dirname "$rel")" && pwd)/$(basename "$rel")"
        fi
        args+=("$arg")
        prev="$arg"
    done
    printf '%s\0' "${args[@]}"
}

# Verify the downloaded install.sh against a published SHA256SUMS manifest
# before executing it (SPEC-072726-3439 Phase 5, #84). For a tagged install
# resolve_ref() defaults MAISTRO_SHA256SUMS_URL to that release's published
# manifest — the SHA256SUMS asset release.yml attaches to every release — so
# verification is the default, not an opt-in. The variable remains an override
# (mirror, air-gapped cache). A branch install has no manifest to point at, so
# there verification only runs when the variable is set explicitly.
verify_installer_checksum() {
    [[ -n "${MAISTRO_SHA256SUMS_URL:-}" ]] || return 0
    command -v curl >/dev/null 2>&1 || fail "curl is required for checksum verification."

    local sha_cmd
    if command -v sha256sum >/dev/null 2>&1; then
        sha_cmd="sha256sum"
    elif command -v shasum >/dev/null 2>&1; then
        sha_cmd="shasum -a 256"
    else
        fail "sha256sum or shasum is required for checksum verification."
    fi

    info "Verifying install.sh against $MAISTRO_SHA256SUMS_URL ..."
    local sums expected actual
    sums="$(curl -fsSL "$MAISTRO_SHA256SUMS_URL")" || fail "Could not fetch checksum manifest."
    expected="$(printf '%s\n' "$sums" | awk '$NF == "install.sh" {print $1}' | head -1)"
    [[ -n "$expected" ]] || fail "Checksum manifest has no entry for install.sh."
    actual="$($sha_cmd "$INSTALL_DIR/install.sh" | awk '{print $1}')"
    if [[ "$actual" != "$expected" ]]; then
        fail "install.sh checksum mismatch (expected $expected, got $actual). Refusing to run it."
    fi
    ok "install.sh checksum verified."
}

run_installer() {
    local resolved=()
    if [[ $# -gt 0 ]]; then
        while IFS= read -r -d '' item; do
            resolved+=("$item")
        done < <(resolve_args_paths "$@")
        set -- "${resolved[@]}"
    fi

    cd "$INSTALL_DIR"
    chmod +x ./install.sh 2>/dev/null || true

    # Pin the compose stack's images to the same release as the source tree.
    # install.sh derives this itself from `git describe` when it is unset, but
    # the archive path has no git metadata to derive it from, so pass it
    # explicitly and let one decision cover both download paths.
    export MAISTRO_IMAGE_TAG="${MAISTRO_IMAGE_TAG:-$IMAGE_TAG}"
    # Same delegation for the install manifest: an archive checkout has no
    # `git remote` for install.sh to read, and `maistro upgrade` refuses an
    # archive whose manifest has no source_url.
    export MAISTRO_SOURCE_URL="${MAISTRO_SOURCE_URL:-${REPO_URL%.git}}"

    if [[ -t 0 ]]; then
        exec bash ./install.sh "$@"
    fi

    # Hand the wizard the user's terminal when stdin is the curl pipe. Test by
    # *opening* /dev/tty, not with `-r`: the node exists and is world-readable
    # on every macOS and Linux host, so `[[ -r /dev/tty ]]` is true even with
    # no controlling terminal -- and then the redirect below fails with
    # "Device not configured" and `exec` takes the whole install down with it.
    # That is every non-interactive run of the one-liner: cloud-init/user-data,
    # `ssh host 'curl ... | bash'` without -t, CI, launchd. Gate C never saw it
    # because it runs install.sh directly and skips this hand-off entirely.
    if { : < /dev/tty; } 2>/dev/null; then
        exec bash ./install.sh "$@" < /dev/tty
    fi

    exec bash ./install.sh "$@"
}

# Consume only get.sh's own options; everything else is install.sh's business
# and is forwarded verbatim. Unrecognized options are forwarded rather than
# rejected so install.sh stays free to grow flags without get.sh needing to
# learn about each one.
parse_args() {
    PASSTHROUGH=()
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --version)
                [[ $# -ge 2 ]] || fail "--version requires a value (e.g. --version v1.0.0)"
                VERSION="$2"
                shift 2
                ;;
            --version=*)
                VERSION="${1#--version=}"
                shift
                ;;
            --channel)
                [[ $# -ge 2 ]] || fail "--channel requires a value (stable or dev)"
                CHANNEL="$2"
                shift 2
                ;;
            --channel=*)
                CHANNEL="${1#--channel=}"
                shift
                ;;
            --branch)
                [[ $# -ge 2 ]] || fail "--branch requires a value"
                BRANCH="$2"
                shift 2
                ;;
            --branch=*)
                BRANCH="${1#--branch=}"
                shift
                ;;
            --require-release)
                REQUIRE_RELEASE=1
                shift
                ;;
            -h | --help)
                usage
                exit 0
                ;;
            --)
                shift
                PASSTHROUGH+=("$@")
                break
                ;;
            *)
                PASSTHROUGH+=("$1")
                shift
                ;;
        esac
    done
}

main() {
    parse_args "$@"
    resolve_ref

    echo ""
    echo "maistro-server public installer"
    printf 'repo:   %s\n' "${REPO}"
    printf '%-8s%s\n' "${REF_KIND}:" "${REF}"
    printf 'images: %s\n' "${IMAGE_TAG}"
    printf 'dir:    %s\n' "${INSTALL_DIR}"
    echo ""

    bootstrap_source
    verify_installer_checksum
    if [[ ${#PASSTHROUGH[@]} -gt 0 ]]; then
        run_installer "${PASSTHROUGH[@]}"
    else
        run_installer
    fi
}

main "$@"
