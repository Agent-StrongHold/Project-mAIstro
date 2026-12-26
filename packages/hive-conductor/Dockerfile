# Build from monorepo root:
#   docker build -f packages/hive-conductor/Dockerfile . -t hive-conductor
# Or via docker-compose (context is set to monorepo root in docker-compose.yml).
#
# The Conductor identity contract is pinned to CPython 3.13: coincurve 21.0.0
# publishes the required Linux wheels for cp313, but not cp314. Keep the exact
# patch version here so a moving base tag cannot silently change that contract.
# 3.13.16 -> 3.13.18 (#2303 CI repair): grype's fresh DB flags CVE-2026-115557
# (CRITICAL) in the 3.13.16 interpreter binary; the fix landed in 3.13.18, and
# the in-image assertion below moves with the pin so the contract stays exact.
# A fat builder makes a self-contained venv; the runtime copies only the venv and
# app sources.
#
# Since #2304 the builder and the runtime OS layer are deliberately different
# bases: pybuild keeps the CPython 3.13.18 pin above (it IS the contract
# interpreter, refreshed from 3.13.16 in the #2304 container-gate round: the
# gate's grype leg flags CVE-2026-115557, Critical, fixed in 3.13.18 — the
# same advisory class that forced the 3.13.15 → 3.13.16 refresh in #363),
# runtime-apt is only the Debian OS/security-patch layer and
# moved to python:3.15.2-slim-bookworm, and the final stage grafts the
# builder's exact CPython installation so the copied venv runs on the contract
# interpreter without any managed download. See the stage comments below.
# ---- frontend build ----
# Digest-pinned (#349); node:26.15.0-alpine index digest verified 2026-12-17 (#3092:
# grype HIGH CVE-2026-143941 on 26.13.x/26.14.x frontend bases; fixed in 26.15.0).
FROM node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS frontend
WORKDIR /build
COPY packages/hive-conductor/frontend/package.json packages/hive-conductor/frontend/package-lock.json ./
# `--audit-level=high` as a flag, not `npm config set audit-level=high && npm ci`:
# the JS supply-chain gate asserts this file installs with a literal `RUN npm ci`
# so the image reconciles to the audited lockfile
# (tests/test_js_dependency_gate.py::test_builds_reconcile_to_the_audited_lockfiles),
# and prefixing the command broke that assertion while adding nothing the flag
# does not. Intent unchanged: a moderate advisory must not fail an image build,
# high/critical still does, and scripts/npm_audit_gate.py owns the lockfile verdict.
RUN npm ci --audit-level=high
COPY packages/hive-conductor/frontend/ ./
ARG VITE_POC_MODE=
ENV VITE_POC_MODE=${VITE_POC_MODE}
# Lets the gateway serve Hive at a sub-path (e.g. VITE_BASE_PATH=/pm/) without
# breaking asset URLs. Defaults to / so standalone builds are unaffected.
ARG VITE_BASE_PATH=/
ENV VITE_BASE_PATH=${VITE_BASE_PATH}
# Perceived-load telemetry (#1420). Collection stays OFF unless the builder
# sets VITE_RUM_ENABLED=true (and the runtime sets RUM_INGEST_ENABLED=true):
# both sides must opt in before any observation exists. docs/RUM.md is the
# contract; the sample rate defaults to 1.0 and the build id defaults to
# "dev" when the builder does not name the build.
ARG VITE_RUM_ENABLED=
ENV VITE_RUM_ENABLED=${VITE_RUM_ENABLED}
ARG VITE_RUM_SAMPLE_RATE=1
ENV VITE_RUM_SAMPLE_RATE=${VITE_RUM_SAMPLE_RATE}
ARG VITE_RUM_BUILD_ID=
ENV VITE_RUM_BUILD_ID=${VITE_RUM_BUILD_ID}
RUN npm run build

# ---- age build ----
# age v1.3.1 remains the latest upstream release, but its prebuilt Linux binary
# was compiled before several 2026 Go/x/crypto and stdlib fixes, and no released
# age artifact embeds a toolchain carrying the 2026 stdlib fixes (trivy:
# CVE-2026-78667/78669/97031 HIGH in stdlib 1.25.x, then CVE-2026-111943 HIGH in
# stdlib 1.27.2 — crypto/x509 MITM via untrusted intermediate certificates,
# fixed in 1.26.10/1.27.3). Build the exact immutable
# release tag ourselves with a patched Go toolchain/dependency set so the
# runtime does not inherit vulnerabilities from an otherwise-current source
# release. The release tag resolves to b8564ad; fail if upstream ever disagrees.
# The 1.27.3 rebuild then aged out itself: CVE-2026-97054 (net/http
# MaxBytesReader connection handling, HIGH, fixed in go1.26.11/1.27.4) flagged
# age-keygen's stdlib 1.27.3 in the #2375 Container scan gate (security.yml run
# 44477475371 job 135401410021, 2026-11-19), so the builder moved to
# 1.27.4-alpine, retiring the 2026-10-22 1.27.3 index (#1152 lineage).
# That 1.27.4 builder aged out in turn: five stdlib HIGHs (CVE-2026-97044/97047/
# 97048/97049/97053, fixed in go1.26.12/1.27.5) flagged age/age-keygen's stdlib
# 1.27.4 in the Container scan gate (security.yml run 49950069748 job
# 153959445807, 2026-12-16), so the builder moved to 1.27.5-alpine.
# Digest-pinned (#349); golang:1.27.5-alpine resolved to this index digest 2026-12-16.
FROM golang:1.27.5-alpine@sha256:5f45016684b61f62471a0fb44e9f5db16a4583df2cd2897c8e601123415c124d AS agebuild
ARG AGE_VERSION=1.3.1
ARG AGE_COMMIT_SHORT=b8564ad
RUN apk add --no-cache git && \
    git clone --branch "v${AGE_VERSION}" --depth 1 https://github.com/FiloSottile/age.git /src/age && \
    cd /src/age && \
    test "$(git rev-parse --short=7 HEAD)" = "${AGE_COMMIT_SHORT}" && \
    go get golang.org/x/crypto@v0.55.0 && \
    mkdir -p /out && \
    CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/age ./cmd/age && \
    CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/age-keygen ./cmd/age-keygen

# ---- builder: self-contained venv (has shell/pip) ----
# Digest-pinned (#349). This stage IS the identity contract: the CPython that
# builds the venv is the CPython the shipped app runs on, so it keeps the
# exact registered 3.13.18 build that coincurve 21.0.0 ships cp313 wheels for
# and that the build smoke below asserts (refreshed from 3.13.16 in the #2304
# container-gate round: grype flags CVE-2026-115557, Critical, fixed in
# 3.13.18 — same patch-refresh-within-the-line policy as #363/#1152; develop
# landed the identical refresh from the #1373 CI-repair lane). #2304
# moved the runtime OS layer to
# python:3.15.2-slim-bookworm (see runtime-apt); bumping this stage to match
# would leave no interpreter satisfying the contract on the base -- uv's
# managed-download fallback resolves an unregistered 3.13.15, which is
# exactly the silent interpreter change the header forbids.
FROM python:3.13.18-slim-bookworm@sha256:a5a7017efc5969e00ae2b91c8eb0631049a569652aa4ffc4501769049ae45c72 AS pybuild
WORKDIR /app
# uv is the installer tool image — pinned to the 0.12.21 release by digest
# (#349); a `:latest` tag could swap the installer under every build with no
# repository diff, and an immutable digest cannot. The same pinned uv
# generated the committed uv.lock this image installs from (#348).
COPY --from=ghcr.io/astral-sh/uv:0.12.21@sha256:a7aed3216253ee804de3e2d8afa5073baa1a177335345d43845cd4165e43b711 /uv /usr/local/bin/uv
ENV PATH="/app/venv/bin:$PATH" \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=120 \
    UV_MAX_RETRIES=10
# The lock covers the whole workspace, so uv needs every member's
# pyproject.toml to verify `--locked` (lock-vs-pyproject drift fails the
# build). Only the five members the image installs end up in the venv; the
# other members are build-time metadata and never reach the runtime stage.
# `extensions/` is copied for the same reason: the reference extension is a
# workspace member, and the export resolves its selection by building the
# workspace root, which fails without the member's pyproject.toml in the
# context. It is never installed and never reaches the runtime stage.
COPY pyproject.toml uv.lock README.md ./
COPY packages/ packages/
COPY extensions/ extensions/
# Install the exact locked requirement set for this image's dependency contract
# (hive-conductor over maistro-core[bcrypt,identity] + design/evolve/bootstrap
# + canvas), then the workspace members themselves, non-editable, --no-deps:
#   --locked   fails the build if uv.lock is out of date with any
#              pyproject.toml — lock drift is a red build, not a silent
#              re-resolution;
#   --require-hashes
#              every downloaded artifact is verified against the lock's
#              hashes, so an unresolvable locked artifact fails the build
#              instead of silently substituting whatever the index serves;
#   --no-config
#              the install consumes the export and nothing else. The root
#              pyproject.toml carries a `constraint-dependencies` floor
#              (aiohttp>=3.14.4 — the CVE-2026-111064 floor the pip-audit
#              gate needs over the dev environment), and `uv pip install`
#              run inside the project folds that floor into the install
#              request. `--require-hashes` rejects an unpinned requirement,
#              so the build would fail on a floor for a package this image
#              does not ship aiohttp for. The floor still binds where it
#              belongs: `uv lock` and `uv sync` read the manifest, and the
#              lock is what this image installs.
# This replaces the previous `pip install /packages/... -r
# backend/requirements.txt`, which re-resolved every transitive at build time
# from range floors while the scanners audited the lock (#348). The identity
# wheel contract below is unchanged in kind and now enforced by the lock
# itself: the lock's bip-utils/coincurve/pynacl pins ARE the contract, the ARGs
# assert them, and the smoke test at the end of this stage fails the build on
# any mismatch. backend/requirements.txt remains the CI test resolution (the
# backend suite installs only that file); the shipped image no longer reads it,
# so the test tools it carried (pytest, hypothesis) also leave the image.
# setuptools stays an EXACT pin (the lock's own setuptools version, satisfying
# the >= 78.1.1 security floor) — a pin, not a resolution.
ARG BIP_UTILS_VERSION=2.14.1
ARG COINCURVE_VERSION=21.0.0
ARG PYNACL_VERSION=1.6.2
RUN uv export --locked --package hive-conductor \
      --no-dev --no-emit-workspace \
      --format requirements-txt --output-file /tmp/lock-requirements.txt \
 && uv venv --python 3.13 /app/venv \
 && uv pip install --python /app/venv/bin/python \
      --no-config --require-hashes --no-cache -r /tmp/lock-requirements.txt \
 && uv pip install --python /app/venv/bin/python --no-deps --no-cache \
      ./packages/maistro-core ./packages/maistro-bootstrap ./packages/maistro-canvas \
      ./packages/maistro-design ./packages/maistro-evolve \
 && uv pip install --python /app/venv/bin/python --no-cache "setuptools==84.2.1" \
 && uv pip check --python /app/venv/bin/python
# Deliberate timezone database (#290). The scheduler resolves every schedule
# zone through `zoneinfo.ZoneInfo`, INCLUDING `ZoneInfo("UTC")` — with no tz
# database CPython raises `ZoneInfoNotFoundError` for even the UTC key, and
# the Conductor catches scheduler startup failure and keeps serving, so a
# zone-less image looks healthy while scheduling is silently down. The Debian
# base happens to ship a transitive /usr/share/zoneinfo today, but nothing in
# this file asked for it, so a base-image refresh could drop it unnoticed.
# Pin the audited `tzdata` wheel inside the self-contained venv instead: it
# travels with the one artifact the runtime stage copies, and the runtime
# stage's PYTHONTZPATH below makes this wheel the ONLY source Python consults.
# (Installed by exact pin, not from the lock export: tzdata is deliberately
# not a runtime dependency of any workspace member, so `uv export` cannot
# carry it — the ARG below is the auditable pin.)
ARG TZDATA_VERSION=2026.3
RUN uv pip install --python /app/venv/bin/python --no-cache "tzdata==${TZDATA_VERSION}"
# Tracing is opt-in at build time, and this is the door (#668).
#
# `backend/adapters/telemetry_langfuse.py` speaks OTLP using the OpenTelemetry
# API, SDK and HTTP exporter. Those are `maistro-core[observability]`, and the
# image deliberately does not carry an exporter it will not use -- the adapter
# is inert unless OTEL_EXPORTER_OTLP_ENDPOINT is set. But #514 left no way to
# opt *in* either: setting the endpoint on a container built from this file
# could not work, and the adapter reported that as tracing being switched off.
#
# Default 0, so the ordinary image is unchanged in size and contents. A build
# that wants tracing says so:
#
#     docker build --build-arg INSTALL_OBSERVABILITY=1 ...
ARG INSTALL_OBSERVABILITY=0
# Same lock discipline as the base install: the observability profile is a
# second `uv export --locked` of the SAME package (its `[observability]`
# extra), so the exporter dists are the locked, hash-verified pins too (#348).
RUN if [ "$INSTALL_OBSERVABILITY" = "1" ]; then \
        uv export --locked --package hive-conductor --extra observability \
          --no-dev --no-emit-workspace \
          --format requirements-txt --output-file /tmp/lock-requirements-otel.txt \
        && uv pip install --python /app/venv/bin/python --no-config --require-hashes --no-cache \
             -r /tmp/lock-requirements-otel.txt \
        && uv pip check --python /app/venv/bin/python; \
    fi

# #406: bip-utils pins pytoniq-core-fork, whose wheel installs a generic
# top-level `examples` namespace package. Both PyPI releases of the fork ship
# it and pip cannot exclude a subpath, so the payload is pruned at build time
# and the whole environment is then re-checked in production mode — placed
# AFTER every install that can touch site-packages (identity stack, backend
# requirements, optional observability), because a gate that runs before the
# last dependency lands does not gate that dependency. A silent no-op prune
# fails this build, not the next audit. RECORD is rewritten, so the syft SBOM
# keeps the fork provenance (pkg:pypi/pytoniq-core-fork) with the pruned file
# inventory.
COPY scripts/check-dependency-namespaces.py scripts/prune-dependency-namespaces.py /tmp/
RUN python /tmp/prune-dependency-namespaces.py \
    && python /tmp/check-dependency-namespaces.py --production \
    && rm -rf /tmp/check-dependency-namespaces.py /tmp/prune-dependency-namespaces.py
# The image build is the first contract test: exercise the same identity import
# and derivation that setup uses, and fail if a native wheel was not selected.
RUN python -c "import importlib.metadata as m, sys; from maistro.identity import ConductorSeed; assert sys.version_info[:3] == (3, 13, 18), sys.version; assert m.version('bip-utils') == '${BIP_UTILS_VERSION}'; assert m.version('coincurve') == '${COINCURVE_VERSION}'; assert m.version('pynacl') == '${PYNACL_VERSION}'; seed = ConductorSeed.generate(); assert seed.did_key().startswith('did:key:z'); seed.zero()" && \
    if [ "$INSTALL_OBSERVABILITY" = "1" ]; then \
        python -c "import opentelemetry, opentelemetry.sdk, opentelemetry.exporter.otlp"; \
    fi
# Seed dir for conductor state (SQLite/vault/state). Created under the writable
# /app workdir because the -dev base runs as nonroot and cannot write to /. The
# runtime stage COPY --chown's it to /data so a mounted named volume inherits
# writable nonroot ownership.
RUN mkdir -p /app/state_seed

# ---- thin runtime: same pinned CPython ABI, nonroot ----
# The security-patch layer lives in its own stage so CI can name it in
# `--no-cache-filter` (#795): a plain `RUN apt-get upgrade` has a cache key
# that never changes, so the GHA cache can replay a pre-advisory mirror state
# forever — the same mechanism that shipped maistro-engine with libexpat1
# 2.5.0-1+deb12u4 after deb12u5 (CVE-2025-59375/CVE-2026-77214) had published.
# security.yml builds this stage with `--no-cache-filter runtime-apt`. The
# 2026-10-22 base-digest bump (#1152) additionally invalidates the previously
# cached apt layer.
#
# #2304: this stage is the OS/security-patch layer only and carries no
# interpreter contract, so it builds on python:3.15.2-slim-bookworm (digest
# registered in quality/image-pins.json). The interpreter the app runs on is
# NOT this stage's: the final stage grafts pybuild's registered CPython
# 3.13.18 build so the shipped venv resolves.
# Digest-pinned (#349). Moved 3.15.0 -> 3.15.2 in the #2304 container-gate
# round: the gate's grype leg flags CVE-2026-115557 (Critical, fixed 3.15.2)
# on the 3.15.0 CPython binary this base ships (the OS python stays in the
# final image even though the app runs on the grafted 3.13.18 build, so the
# binary is scanned). 3.15.2 is still Debian 12 (bookworm), so the grafted
# binary runs against the glibc it was built against.
FROM python:3.15.2-slim-bookworm@sha256:96599df822d0e1c6bb700014a05c7f3c8cabc6e0f7ff3c4f9f69cee033b4b5d9 AS runtime-apt

# Security patches the pinned base digest froze at its 2026-10-22 build (trivy:
# perl-base x3 CRITICAL + x4 HIGH, libpcre2 HIGH on debian 12.15, all fixed in
# current point releases). Same hardening policy as Dockerfile.research.
RUN apt-get update && apt-get upgrade -y \
    && apt-get autoremove -y --purge \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/* /tmp/*

FROM runtime-apt
WORKDIR /app
ENV PATH="/app/venv/bin:$PATH" \
    PYTHONPATH=/app/backend:/app \
    # Durable state lives at /data/conductor — inside the volume Compose and
    # the `docker run -v <vol>:/data` quickstart mount at /data, not at the
    # mount root: `maistro security restore` swaps the data directory itself
    # by rename, and a mount point cannot be renamed (EBUSY). See README.md,
    # "Persistent state".
    CONDUCTOR_DATA_DIR=/data/conductor \
    # #309 grammar (rsi-canonical-containment): the runtime stage ships only
    # packages/hive-conductor/backend, so the policy's workspace-layout lookup
    # cannot find packages/maistro-rsi/src/maistro_rsi/model_identifiers.py.
    # Copy the canonical grammar file and point RSI_MODEL_GRAMMAR_FILE at it —
    # the module is stdlib-only by design, safe to load standalone.
    RSI_MODEL_GRAMMAR_FILE=/app/maistro_rsi_grammar/model_identifiers.py \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    # Timezone source contract (#290): the pinned `tzdata` wheel inside the
    # venv is the single zone database. Removing the wheel fails the smoke
    # test below at build time, and a runtime gap surfaces as degraded
    # `tz_database` health on /health, never as a silently idle scheduler.
    PYTHONTZPATH=/app/venv/lib/python3.13/site-packages/tzdata/zoneinfo
# #2304: the runtime OS layer (runtime-apt above) is no longer the image the
# venv was built in, so the builder's exact CPython installation is grafted
# in: the venv's interpreter symlinks point at /usr/local/bin/python3.13,
# which the 3.15 base does not ship. All three paths come from the same
# digest-pinned pybuild image (the registered 3.13.18 build), and both bases
# are Debian 12 (bookworm), so the grafted binary runs against the glibc it
# was built against. No managed download exists anywhere in the shipped
# image: every interpreter byte is fixed by a ledger row.
COPY --from=pybuild /usr/local/bin/python3.13 /usr/local/bin/python3.13
COPY --from=pybuild /usr/local/lib/libpython3.13.so.1.0 /usr/local/lib/libpython3.13.so.1.0
COPY --from=pybuild /usr/local/lib/python3.13 /usr/local/lib/python3.13
# ldconfig registers the grafted libpython3.13.so.1.0 the same way the base
# image registers its own (ld.so.conf.d already covers /usr/local/lib).
RUN ldconfig
COPY --from=pybuild /app/venv /app/venv
COPY --from=agebuild /out/age /out/age-keygen /usr/bin/
COPY packages/maistro-rsi/src/maistro_rsi/model_identifiers.py /app/maistro_rsi_grammar/model_identifiers.py
COPY packages/hive-conductor/backend/ /app/backend/
COPY packages/hive-conductor/cage/ /app/cage/
COPY packages/hive-conductor/eval/ /app/eval/
COPY packages/hive-conductor/dags/ /app/dags/
# The canonical agent roster. The default MAISTRO_AGENTS_DIR ("agents")
# resolves against the backend directory, and the embedded bridge builds its
# roster with require_agents=True: without these files it fails to start, and
# with DATABASE_URL set every Workspace request then fails closed (#37).
COPY agents/ /app/backend/agents/
COPY --from=frontend /build/dist /app/frontend/dist
# Persistent conductor state dir, pre-owned by the nonroot uid (see pybuild).
# CONDUCTOR_DATA_DIR points at /data/conductor, one level INSIDE the volume
# Compose mounts at /data: the data directory itself must not be the mount
# root, because `maistro security restore` swaps it by rename and a mount
# point cannot be renamed (EBUSY) — see README.md, "Persistent state".
COPY --from=pybuild /app/state_seed /data/conductor
RUN chown -R 65532:65532 /data
# pip is a build-time tool, not a runtime surface: nothing in the shipped app
# invokes it, and its vendored dependency tree (pip/_vendor/vendor.txt: msgpack
# 1.1.2, urllib3 2.7.0, setuptools 70.3.0 -- present in both the venv's pip and
# the base interpreter's) is exactly what the trivy gate flagged. Drop pip from
# the shipped filesystem; the venv keeps everything the app imports.
RUN rm -rf /app/venv/lib/python3.13/site-packages/pip* \
           /app/venv/bin/pip* \
           /usr/local/lib/python3.13/site-packages/pip* \
           /usr/local/lib/python3.15/site-packages/pip* \
           /usr/local/bin/pip*
# Image smoke test (#290): the shipped runtime must resolve UTC and a real
# region zone through the deliberate PYTHONTZPATH source, with DST-correct
# offsets. A build that lost the tzdata wheel (or broke PYTHONTZPATH) fails
# here instead of shipping a scheduler that silently never fires. Runs as
# root only because it precedes the USER directive below.
RUN python -c "import os, zoneinfo; assert os.path.isdir(os.environ['PYTHONTZPATH']), os.environ['PYTHONTZPATH']; utc = zoneinfo.ZoneInfo('UTC'); ny = zoneinfo.ZoneInfo('America/New_York'); berlin = zoneinfo.ZoneInfo('Europe/Berlin'); from datetime import datetime, timezone as tz; winter = datetime(2026, 1, 15, 12, 0, tzinfo=tz.utc).astimezone(berlin).utcoffset(); summer = datetime(2026, 7, 15, 12, 0, tzinfo=tz.utc).astimezone(berlin).utcoffset(); assert (winter.total_seconds(), summer.total_seconds()) == (3600.0, 7200.0), (winter, summer); print('tz smoke ok: UTC/America/New_York/Europe/Berlin via', os.environ['PYTHONTZPATH'])"
# Exercise the production cron dialect against the image's actual database,
# not the test runner's wheel or today's season. ADR-082126-f69c requires a
# spring gap to be skipped and a repeated fall wall time to fire only once.
RUN python - <<'PY'
from datetime import UTC, datetime
from maistro.scheduling.cron import parse_cron

cron = parse_cron('30 2 * * *')
spring = cron.next_fire(datetime(2026, 3, 28, 23, tzinfo=UTC), timezone='Europe/Berlin')
assert spring.astimezone(UTC) == datetime(2026, 3, 30, 0, 30, tzinfo=UTC), spring
fall = cron.next_fire(datetime(2026, 10, 24, 23, tzinfo=UTC), timezone='Europe/Berlin')
assert fall.astimezone(UTC) == datetime(2026, 10, 25, 0, 30, tzinfo=UTC), fall
following = cron.next_fire(fall, timezone='Europe/Berlin')
assert following.astimezone(UTC) == datetime(2026, 10, 26, 1, 30, tzinfo=UTC), following
print('tz cron smoke ok: spring gap skipped; fall fold fires once')
PY
# #2546: host-context COPYs preserve the builder's file modes. A worktree
# checked out under a restrictive umask (e.g. 077) would land backend/,
# cage/, eval/, dags/, agents/ and their contents root-owned -rw-------, and
# the runtime user below could not read a single one (first request — and
# the require_agents roster at import — would fail on unreadable files).
# Normalize before dropping privileges, regardless of the builder umask:
# a+rX grants read everywhere and keeps the execute bit only where one
# already exists (dirs traversable, executables executable); /data keeps its
# explicit 65532 ownership from the chown above (a+rX never touches owner
# or write bits).
RUN chmod -R a+rX /app
EXPOSE 8101
WORKDIR /app/backend
# Keep the app nonroot even though the pinned runtime is a slim Python image.
USER 65532
# exec-form, stdlib healthcheck — no curl/shell dependency.
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8101/health/ready', timeout=4).status==200 else 1)"]
# Base image's ENTRYPOINT is `python`, so invoke uvicorn via `python -m`.
ENTRYPOINT ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8101"]
