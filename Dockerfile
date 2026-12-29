# maistro-engine API image — Debian slim runtime (glibc, nonroot uid 65532).
# The runtime keeps `git` apt-installed for the git tools. The image is
# vuln-gated like the rest (#346): security.yml scans PR/merge-queue/nightly
# candidates and release.yml re-scans every pushed release digest, so its apt
# layer applies the security patches the pinned base digest froze.
#
# The RESEARCH browser surface (browser-use + Playwright + Chromium) — previously
# baked in here and "the single largest remaining CVE source" — has been split
# into Dockerfile.research. Chromium needs a Debian/X-libs base and can't run on
# a distroless runtime, so shedding it is what keeps this image's CVE surface
# small.
# maistro's browser client lazy-imports browser_use (tools/browser/client.py), so
# this image boots fine without it and the tool raises a clear, actionable error
# if invoked here — point deployments at Dockerfile.research for that role.
#
# Pattern mirrors Dockerfile.chainguard: a fat -dev builder produces a
# self-contained venv; the thin runtime copies only the venv + app sources.

# ─── fat Wolfi builder: self-contained venv (has shell/pip/apk, glibc) ───
# Pin the interpreter major/minor.  The identity stack includes native crypto
# dependencies (notably coincurve), so following `latest` across a Python major
# can turn an otherwise reproducible image into a source-build failure.
# Digest-pinned (#349): a tag move must not change what installs every
# dependency without a repository diff. Refresh via Dependabot's docker
# ecosystem and record the new digest in quality/image-pins.json.
#
# #2430 evaluated Dependabot's 3.13.18 -> 3.15.2 index bump and rejected it,
# re-confirming the #2136 wheel ceiling on 2026-11-21 against the committed
# lock AND first-hand in-container (python:3.15.2@96599df8 + pinned uv):
# with the venv line left at --python 3.13, uv cannot use the 3.15 base
# interpreter and silently downloads an un-pinned managed CPython 3.13.15
# into the build — the copied venv then dangles on the fresh 3.15 runtime
# stage and /app/venv/bin/python exits 127 (dead image, demonstrated); with
# the venv line bumped to match, `uv pip install --require-hashes` fails
# closed instead: psycopg-binary 3.3.4 ships no cp315 wheel and no sdist at
# all (the research and RSI-runner installs select the same artifact);
# coincurve 21.0.0 (still latest upstream per PyPI) stops at cp313; cffi
# 2.0.0 stops at cp314 and its sdist needs libffi headers no builder
# installs. The static guard tests/test_root_image_interpreter_lines.py
# names 20 cp315-unservable lock entries vs zero on this line and pins the
# venv line to the FROM line so the download path cannot slip through. The
# 3.15.2 index itself is real (`docker manifest inspect` resolves,
# linux/amd64 present) — the images are simply unbuildable/unshippable on
# it. Re-attempt only when every linux-relevant locked distribution ships a
# cp315 binary artifact.
FROM python:3.13.18-slim-bookworm@sha256:a5a7017efc5969e00ae2b91c8eb0631049a569652aa4ffc4501769049ae45c72 AS builder
WORKDIR /app
# uv is the installer tool image — digest-pinned to the 0.12.21 release
# (#349): a `:latest` tag could swap the installer under every build with no
# repository diff, and an immutable digest cannot. The same pinned uv
# generated the committed uv.lock, and `uv export --locked` below is
# version-sensitive (#348).
COPY --from=ghcr.io/astral-sh/uv:0.12.21@sha256:a7aed3216253ee804de3e2d8afa5073baa1a177335345d43845cd4165e43b711 /uv /usr/local/bin/uv
# The venv is created below, and this PATH is what makes the prune step at
# the end of the builder stage act on the VENV's site-packages instead of the
# base image's: `python` resolves to /app/venv/bin/python once the venv
# exists, and the prune script prunes the purelib of the interpreter that
# runs it. Without this line the prune would patch the base image's
# site-packages, leave the venv's `examples` payload in place, and the
# build-time assertion would check an environment nobody ships.
ENV PATH="/app/venv/bin:$PATH" \
    UV_LINK_MODE=copy
ENV UV_HTTP_TIMEOUT=120
ENV UV_MAX_RETRIES=10
# The lock covers the whole workspace, so uv needs every member's
# pyproject.toml to verify `--locked` (lock-vs-pyproject drift fails the
# build). Only the three packages the image installs end up in the venv; the
# other members are build-time metadata and never reach the runtime stage.
#
# `extensions/` is copied for the same reason. The reference extension is a
# workspace member, and `uv export --locked --package ...` resolves the
# selection by building the workspace root — which fails without the
# member's pyproject.toml in the context ("reference-greeter references a
# workspace in tool.uv.sources ... but is not a workspace member"). The
# extension is not installed and never reaches the runtime stage; its
# metadata is what the lock check needs.
COPY pyproject.toml uv.lock README.md ./
COPY packages/ packages/
COPY extensions/ extensions/

# Export the exact locked requirement set for THIS image's contract, then
# install it with --require-hashes:
#   --package maistro-server --extra image
#               the image's contract is maistro-server's `image` extra: the
#               core surfaces the API server ships (identity, llm, sandbox,
#               observability), the Canvas package (#1825 — without it
#               `_wire_canvas_ability()` hit ImportError and every Canvas
#               route answered 503 forever), and the openai pin the image
#               has always carried. Naming the contract in the lock — rather
#               than in a pip command line in this file — is what makes "the
#               shipped dependency set is exactly the locked one" a property
#               of the repository instead of a promise;
#   --locked    fails the build if uv.lock is out of date with any
#               pyproject.toml — lock drift is a red build, not a silent
#               re-resolution;
#   --no-dev    dev tooling never ships. Without it `uv export` also exports
#               the workspace's dev dependency group, and the image would
#               carry pytest, ruff and mypy: the set the scanners audit
#               would no longer be the set the image ships;
#   --no-emit-workspace
#               third-party pins only, every line carrying hashes; the
#               workspace members are installed separately (below) from the
#               copied sources, non-editable;
#   --require-hashes
#               every downloaded artifact is verified against the lock's
#               hashes, so an unresolvable locked artifact fails the build
#               instead of silently substituting whatever the index serves;
#   --no-config
#               the install consumes the export and nothing else. The root
#               pyproject.toml carries a `constraint-dependencies` floor
#               (aiohttp>=3.14.4 — the CVE-2026-111064 floor the pip-audit
#               gate needs over the dev environment), and `uv pip install`
#               run inside the project folds that floor into the install
#               request. `--require-hashes` rejects an unpinned requirement,
#               so the build would fail on a floor for a package this image
#               does not ship aiohttp for. The floor still binds where it
#               belongs: `uv lock` and `uv sync` read the manifest, and the
#               lock is what this image installs.
RUN uv export --locked --package maistro-server --extra image \
      --no-dev --no-emit-workspace \
      --format requirements-txt --output-file /tmp/lock-requirements.txt \
 && uv venv --python 3.13 /app/venv \
 && uv pip install --python /app/venv/bin/python \
      --no-config --require-hashes --no-cache -r /tmp/lock-requirements.txt \
 && uv pip install --python /app/venv/bin/python --no-deps --no-cache \
      ./packages/maistro-core ./packages/maistro-server ./packages/maistro-canvas \
 && uv pip check --python /app/venv/bin/python \
 && /app/venv/bin/python -c "import importlib.metadata as m; assert m.version('maistro-core') and m.version('maistro-server') and m.version('maistro-canvas'); import maistro_server.main; print('builder smoke ok')"
# #406: the identity stack's locked bip-utils pins pytoniq-core-fork, whose
# wheel installs a generic top-level `examples` namespace package into this
# venv (examples/boc/*, examples/hashmaps/dict.py, examples/tl/*). It cannot
# be upgraded away (both PyPI releases ship it; bip-utils pins <0.2.0), and
# pip cannot exclude a subpath at install time, so the payload is pruned here
# — build-time and asserted in the same layer so a silent no-op prune fails
# the image build instead of the next audit. RECORD is rewritten, so the syft
# SBOM keeps recording the fork distribution (pkg:pypi/pytoniq-core-fork)
# with a file inventory that shows exactly what the patch removed.
COPY scripts/check-dependency-namespaces.py scripts/prune-dependency-namespaces.py /tmp/
RUN python /tmp/prune-dependency-namespaces.py \
    && python /tmp/check-dependency-namespaces.py --production \
    && rm -rf /tmp/check-dependency-namespaces.py /tmp/prune-dependency-namespaces.py

# ---- docker CLI build ----
# The published docker:29-cli binary is built with go1.26.8 (trivy: stdlib
# CVE-2026-78667/78669/97031 HIGH, fixed in go1.26.9/1.27.2; later
# CVE-2026-111943 HIGH in go1.27.2, fixed in go1.26.10/1.27.3) and no released
# docker:xx-cli tag ships a newer toolchain (29.1/29.2 ship older ones). Build
# the exact same immutable release tag ourselves on the patched toolchain --
# the same policy as the age stage in packages/hive-conductor/Dockerfile. The
# tag resolves to 5457199; fail if upstream ever disagrees. docker/cli has no
# root go.mod (vendor.mod + vendor/ instead); renaming them is the module-mode
# build the vendored tree is designed for. Builder moved to 1.27.3-alpine
# (#1152, and independently re-resolved by #1095's trunk-CI repair): CVE-2026-111943
# (crypto/x509 MITM via untrusted intermediates, HIGH, fixed in go1.26.10/1.27.3)
# flags the 1.27.2 stdlib inside the built binary. That 1.27.3 builder aged out
# in turn: CVE-2026-97054 (net/http MaxBytesReader connection handling, HIGH,
# fixed in go1.26.11/1.27.4) flags the 1.27.3 stdlib inside the built binary
# (#2375 Container scan gate, security.yml run 44477475371, 2026-11-19), so the
# builder moved to 1.27.4-alpine, retiring both 1.27.3 indexes. The 1.27.4
# builder then aged out too: five stdlib HIGHs (CVE-2026-97044/97047/97048/
# 97049/97053, fixed in go1.26.12/1.27.5) flag the 1.27.4 stdlib inside the
# built binary (Container scan gate, security.yml run 49950069748 job
# 153959445807, 2026-12-16), so the builder moved to 1.27.5-alpine.
#
# 29.9.3 bump (CR1373 CI repair, 2026-11-16): trivy flagged the vendored
# dependency set of v29.9.1 — go-jose/v4 4.1.5 (CVE-2026-116587, DoS via
# crafted RSA JWK parameters, HIGH, fixed in 4.1.6) and golang.org/x/net
# 0.60.0 (CVE-2026-78661, DoS via crafted HTML input, HIGH, fixed in 0.62.0)
# inside usr/local/bin/docker. v29.9.3 vendors go-jose 4.1.7 upstream but
# still pins x/net 0.60.0 (v29.9.2 carries both unfixed), so the tag bump
# alone cannot close the second advisory: x/net is patched onto the pinned
# tag below the way the agebuild stage patches x/crypto, and `go mod vendor`
# re-syncs the vendored tree to the renamed go.mod before the build.
# The #2059 round raises one more module on the same seam: the vendored
# module set also carries github.com/klauspost/compress v1.20.1 (GO-2026-6865
# High, fixed 1.20.2 — reported by the Grype cross-check's `--fail-on high`
# against the same binary, security.yml run 43878205511 job 133336745388,
# 2026-11-16); it is patched onto the pinned tag below alongside x/net so
# neither the Trivy gate (HIGH, exit-code 1) nor Grype fails on
# /usr/local/bin/docker.
# Digest-pinned (#349); re-pinned 2026-12-16 (container-gate repair, security.yml
# run 49950069748) to golang:1.27.5-alpine (the five stdlib HIGHs above, fixed
# in go1.26.12/1.27.5; index linux/amd64 child config reads GOLANG_VERSION=1.27.5
# on Alpine 3.25). Earlier: 2026-11-19 (#2375) 1.27.4-alpine for CVE-2026-97054.
# #2120 note: the earlier v29.9.1 repair round pinned go-jose/v4 4.1.6 and
# klauspost/compress 1.20.2 onto the tag; v29.9.3 vendors both fix versions
# upstream (go-jose 4.1.7, compress 1.20.2 — verified in its vendor.sum), so
# only the x/net patch below remains.
FROM golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS dockerclibuild
ARG DOCKER_CLI_VERSION=29.9.3
ARG DOCKER_CLI_COMMIT_SHORT=5457199
# 2026-11-16 (#2110 CI-repair round): the v29.9.1 vendored tree carried three
# HIGH findings in the docker binary. The trivy leg (security.yml
# `Container scan + SBOM + cosign`, HIGH/CRITICAL, exit 1) flagged
# CVE-2026-78661 (x/net/html DoS via crafted HTML input, fixed in v0.62.0)
# and CVE-2026-116587 (go-jose DoS via crafted RSA parameters in JWKs,
# fixed in v4.1.6); the grype cross-check leg then added GO-2026-6865
# (klauspost/compress, fixed in v1.20.2) on a v29.9.1 build that had cleared
# the trivy pair. Tag bumped to v29.9.3, which vendors go-jose v4.1.7 (≥ the
# fix) and klauspost/compress v1.20.2 (vendor.sum verified 2026-11-16). No
# docker/cli tag ships x/net ≥ v0.62.0 yet (v29.9.3 still vendors v0.60.0),
# so the build upgrades that module in place, with develop's belt-and-braces
# klauspost/compress pin beside it holding the module at the fix version the
# tag already vendors — this tree already compiles
# in module mode (vendor.mod -> go.mod above), and vendor.mod's own header
# names `go mod vendor` as the way it is managed. Both pins below are exact,
# and the commit assert still fails the build if the tag moves under us.
# 2026-12-16: the x/net pin moved v0.62.0 -> v0.64.0. CVE-2026-97044 (IDNA
# hostname conversion size limit, GO-2026-7051) and CVE-2026-97047 (httputil
# ReverseProxy trailers, GO-2026-7052) are HIGH in x/net below v0.64.0 and
# flagged usr/local/bin/docker in the Container scan gate (security.yml run
# 49962650036 job 154001418703). v0.64.0 is the fix version in the Go
# vulnerability database and is on the module proxy; v0.62.0 stays the floor
# for CVE-2026-78661.
# Exact module pin for the vendored upgrade; keep in sync with the comment
# block above and with Dockerfile.research's identical stage.
ARG X_NET_MODULE_UPGRADE=golang.org/x/net@v0.64.0
RUN apk add --no-cache git && \
    git clone --branch "v${DOCKER_CLI_VERSION}" --depth 1 https://github.com/docker/cli.git /src/docker-cli && \
    cd /src/docker-cli && \
    test "$(git rev-parse --short=7 HEAD)" = "${DOCKER_CLI_COMMIT_SHORT}" && \
    cp vendor.mod go.mod && cp vendor.sum go.sum && \
    go get "${X_NET_MODULE_UPGRADE}" github.com/klauspost/compress@v1.20.2 && go mod vendor && \
    mkdir -p /out && \
    # -mod=mod: the tag ships a vendor/ directory; the patched go.mod above
    # supersedes it, so build from the module set, not the vendored tree.
    CGO_ENABLED=0 go build -trimpath -mod=mod -tags grpcnotrace \
      -ldflags="-s -w -X github.com/docker/cli/cli/version.Version=v${DOCKER_CLI_VERSION} -X github.com/docker/cli/cli/version.GitCommit=${DOCKER_CLI_COMMIT_SHORT}" \
      -o /out/docker ./cmd/docker

# ─── Thin Debian runtime: apt keeps `git` available ─────────────────────
# Provides the `git` binary the orchestrator's git tools (maistro.tools.git —
# used by orchestrator/waves/fan_in.py) exec directly; the previous distroless
# runtime shed git and broke those tools. This image IS vuln-gated like the
# rest (#346): security.yml/release.yml scan it, so the apt layer also applies
# the security patches the pinned base digest froze (trivy: libpcre2 HIGH on
# debian 12.15; libexpat1 2.5.0-1+deb12u4 -> deb12u5 for CVE-2025-59375 /
# CVE-2026-77214 on the 2026-10-22 pin refresh), matching
# Dockerfile.research's hardening.
#
# The security-patch layer lives in its own stage so CI can name it in
# `--no-cache-filter` (#795). A plain `RUN apt-get upgrade` has a cache key
# that never changes — same base digest, same instruction — so the GHA cache
# silently replayed a months-old mirror state forever: the 2026-10-22 gate
# failed on libexpat1 2.5.0-1+deb12u4 (CVE-2025-59375/CVE-2026-77214, fixed
# in deb12u5) in an image whose Dockerfile nobody had touched, because the
# cached layer predated the security update and `apt-get upgrade` never
# re-ran to pick it up. security.yml builds this stage with
# `--no-cache-filter runtime-apt` so every candidate re-consults the security
# mirror; release.yml builds cold and needs no flag. The 2026-10-22
# base-digest bump (#1152) additionally invalidated the previously cached
# apt layer. Same base as the builder — see the #2430 rejection note above:
# 3.15.2 is unbuildable for this image's locked install set.
FROM python:3.13.18-slim-bookworm@sha256:a5a7017efc5969e00ae2b91c8eb0631049a569652aa4ffc4501769049ae45c72 AS runtime-apt
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && apt-get upgrade -y \
    && apt-get autoremove -y --purge \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/* /tmp/*

FROM runtime-apt
WORKDIR /app
# /usr/local/bin is on PATH so the static docker CLI (copied below) is found when
# the sandbox tool shells out to `docker run`.
ENV PATH="/app/venv/bin:/usr/local/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --from=builder /app/venv /app/venv
# On-disk assets the app reads at runtime (agent YAML, prompts, migrations).
COPY packages/maistro-core   packages/maistro-core
COPY packages/maistro-server packages/maistro-server
# maistro-canvas is deliberately NOT copied here: the wheel carries no on-disk
# assets (pure Python), so the runtime must resolve `maistro_canvas` from the
# venv alone — which is exactly what the #1825 smoke asserts, on image contents
# only, with no network and no mounts. Copying the source tree would blur that
# proof boundary without serving any runtime read.
COPY alembic/ alembic/
COPY alembic.ini .
COPY config/ config/
COPY pyproject.toml uv.lock README.md ./
# Static docker CLI built from the pinned upstream release tag on the patched
# Go toolchain (stage above) — talks to a mounted /var/run/docker.sock, a single
# static binary, no daemon. Historically: 29-cli's published binary embedded
# go1.26.8 stdlib (trivy HIGHs); before that 27-cli embedded go1.22.11
# (CVE-2025-68121 crypto/tls + 21 HIGHs, trivy).
COPY --from=dockerclibuild /out/docker /usr/local/bin/docker
# pip (and its vendored dependency tree — trivy flagged msgpack 1.1.2,
# urllib3 2.7.0 and setuptools 70.3.0 from pip/_vendor/vendor.txt in both the
# venv's pip and the base interpreter's) is build tooling; nothing in the
# shipped app invokes it at runtime.
RUN rm -rf /app/venv/lib/python3.13/site-packages/pip* \
           /app/venv/bin/pip* \
           /usr/local/lib/python3.13/site-packages/pip* \
           /usr/local/bin/pip*
# #2546: COPY preserves the host files' modes. A build context checked out
# under a restrictive umask (e.g. 077) lands every host-copied file
# root-owned -rw------- — alembic.ini, alembic/, config/ and the two
# packages' on-disk assets (agent YAML, prompts, migrations) included — and
# the runtime user below cannot read any of them: maistro_server.entrypoint
# then dies in run_migrations with "No 'script_location' key found in
# configuration" because Config() sees no keys in an unreadable alembic.ini
# (reproduced: image with -rw------- /app/alembic.ini, uid 65532 cat ->
# Permission denied; same context + the chmod line -> readable, exit 0).
# Normalize in one step before dropping privileges, independent of the
# builder's umask: a+rX grants read everywhere and the execute bit only where
# one already exists, so directories stay traversable and venv/bin + the
# static docker CLI keep running; nothing becomes group/world-writable.
RUN chmod -R a+rX /app
# Provider keys are written at startup. UID 65532 has no writable home, so the
# image owns this directory and the server is pointed at it.
RUN mkdir -p /var/lib/maistro/provider \
    && chown 65532:65532 /var/lib/maistro/provider \
    && chmod 700 /var/lib/maistro/provider
ENV MAISTRO_DATA_DIR=/var/lib/maistro/provider
EXPOSE 8000
STOPSIGNAL SIGTERM
# Drop to an unprivileged numeric uid for runtime.
USER 65532
# exec-form, stdlib healthcheck — no curl in the image.
HEALTHCHECK --interval=10s --timeout=5s --retries=3 \
    CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health/live', timeout=4).status==200 else 1)"]
# The entrypoint owns schema migration under a PostgreSQL advisory lock, then
# execs uvicorn. Readiness is therefore impossible until the current schema is
# installed, including on an empty volume.
ENTRYPOINT ["python", "-m", "maistro_server.entrypoint"]
