# One GitHub Actions job per container: the image the ephemeral runner kit starts (see README.md here).
# Nothing of the host is in it: no mounts, no credentials, no docker socket. The runner registers with a
# just-in-time config that the host passes in, runs one job, and the container is removed.
FROM ubuntu:24.04

ARG RUNNER_VERSION
ARG RUNNER_ARCH
ARG RUNNER_SHA256
RUN test -n "$RUNNER_VERSION" && test -n "$RUNNER_ARCH" && test -n "$RUNNER_SHA256"

# What the hosted ubuntu image gives the jobs that run here: git, a compiler, python3, curl, unzip and the
# libraries the runner itself needs (libicu). setup-node / setup-python / setup-bun bring their own versions.
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      ca-certificates curl git jq unzip xz-utils zstd build-essential python3 python3-venv python3-pip \
      libicu74 libkrb5-3 zlib1g libssl3 tzdata \
 && rm -rf /var/lib/apt/lists/*

# osv-scanner for reusable-osv.yml's `scanner: local` (a job container has no docker for the action's image).
ARG OSV_VERSION=2.8.0
ARG OSV_SHA256_ARM64=ec0fa80a543d7d932b9dbc2e8dab5ccf683a10ca236dde51070509bb04a43f63
ARG OSV_SHA256_X64=8ef2f8645e489d8801cfa658c6e7baca2a51e8972170a09e80bedd4ccb768494
RUN case "$RUNNER_ARCH" in arm64) a=arm64; h=$OSV_SHA256_ARM64 ;; x64) a=amd64; h=$OSV_SHA256_X64 ;; esac \
 && curl -fsSL -o /usr/local/bin/osv-scanner \
      "https://github.com/google/osv-scanner/releases/download/v${OSV_VERSION}/osv-scanner_linux_${a}" \
 && echo "${h}  /usr/local/bin/osv-scanner" | sha256sum -c - && chmod 0755 /usr/local/bin/osv-scanner

# A user of its own with no sudo: a job cannot become root in the container.
RUN useradd --create-home --uid 1001 runner && install -d -o runner -g runner /opt/actions-runner
USER runner
WORKDIR /opt/actions-runner

RUN curl -fsSL -o runner.tar.gz \
      "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/actions-runner-linux-${RUNNER_ARCH}-${RUNNER_VERSION}.tar.gz" \
 && echo "${RUNNER_SHA256}  runner.tar.gz" | sha256sum -c - \
 && tar xzf runner.tar.gz && rm runner.tar.gz

LABEL org.opencontainers.image.description="Ephemeral GitHub Actions runner: one job, then removed" \
      runner.version="${RUNNER_VERSION}"

# The host's kit passes the JIT config as the one argument; no token is ever stored in the image.
ENTRYPOINT ["./run.sh", "--jitconfig"]
