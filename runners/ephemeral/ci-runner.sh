#!/usr/bin/env bash
# Ephemeral self-hosted runner for ONE repository: each job runs in a fresh container that is removed after it.
#
#   ci-runner.sh OWNER/REPO
#
# Why: a private repo that agents push branches to runs agent-written code in CI (its tests, its scripts, and any
# workflow file a branch changes). A persistent runner on the host gives that code the host. Here it gets a
# throwaway container instead, as a GitHub-hosted runner would: no host folder, no credential, no docker socket,
# no way to the LAN or the host's own services, capped memory and CPU, and nothing left for the next job.
#
# The host keeps the one credential, a fine-grained token with Administration: read and write on the repository
# (needed to ask GitHub for a just-in-time runner config), in $CI_RUNNER_HOME/token (mode 600). Each loop asks
# for a single-use JIT config, starts one container with it, and waits for it to end.
#
# Refuses to start a job unless the isolation holds (setup-host.sh made the network and its firewall rules): a
# probe container must fail to reach the host and the LAN gateway. See README.md in this folder.
set -euo pipefail

REPO=${1:?usage: ci-runner.sh OWNER/REPO}
[[ $REPO =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "ci-runner: not OWNER/REPO: $REPO" >&2; exit 2; }
CONF=${CI_RUNNER_HOME:-$HOME/.config/ci-runner}
TOKEN_FILE=$CONF/token
NET=${CI_RUNNER_NETWORK:-ci-ephemeral}
IMAGE=${CI_RUNNER_IMAGE:-ci-runner-ephemeral}
MEMORY=${CI_RUNNER_MEMORY:-12g}
CPUS=${CI_RUNNER_CPUS:-4}
EXTRA_LABELS=${CI_RUNNER_LABELS:-ephemeral}
REBUILD_DAYS=${CI_RUNNER_REBUILD_DAYS:-7}
HERE=$(cd "$(dirname "$0")" && pwd)
API=https://api.github.com

case "$(uname -m)" in
  x86_64) ARCH=x64; ARCH_LABEL=X64 ;;
  aarch64|arm64) ARCH=arm64; ARCH_LABEL=ARM64 ;;
  *) echo "ci-runner: no runner build for $(uname -m)" >&2; exit 2 ;;
esac

say() { echo "ci-runner[$REPO]: $*" >&2; }

token() {
  [[ -f $TOKEN_FILE ]] || { say "no token at $TOKEN_FILE (see README.md: Set up)"; exit 2; }
  local mode; mode=$(stat -c %a "$TOKEN_FILE")
  [[ $mode == 600 || $mode == 400 ]] || { say "$TOKEN_FILE is mode $mode; it must be 600"; exit 2; }
  cat "$TOKEN_FILE"
}

gh_api() {  # METHOD PATH [JSON]
  local auth; auth="Authorization: Bearer $(token)"
  curl -fsS -X "$1" -H "$auth" -H "Accept: application/vnd.github+json" -H "X-GitHub-Api-Version: 2022-11-28" \
    "$API$2" ${3:+--data "$3"}
}

# The image, built from the newest runner release and its published SHA-256, again after REBUILD_DAYS.
build_image() {
  local created age
  created=$(docker image inspect -f '{{.Created}}' "$IMAGE" 2>/dev/null || true)
  if [[ -n $created ]]; then
    age=$(( ( $(date +%s) - $(date -d "$created" +%s) ) / 86400 ))
    (( age < REBUILD_DAYS )) && return 0
  fi
  local rel version sha
  # Public data: asked without the token, so the image can be built before a token exists.
  rel=$(curl -fsS -H "Accept: application/vnd.github+json" "$API/repos/actions/runner/releases/latest")
  version=$(jq -r .tag_name <<<"$rel"); version=${version#v}
  # The release notes carry each build's hash between markers: <!-- BEGIN SHA linux-arm64 -->HASH<!-- END SHA ... -->
  sha=$(jq -r .body <<<"$rel" | sed -n "s/.*<!-- BEGIN SHA linux-${ARCH} -->\([0-9a-f]\{64\}\)<!-- END SHA linux-${ARCH} -->.*/\1/p" | head -1)
  [[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && ${#sha} == 64 ]] || { say "could not read the runner release ($version / $sha)"; return 1; }
  say "building $IMAGE with runner $version"
  docker build --pull -t "$IMAGE" --build-arg RUNNER_VERSION="$version" --build-arg RUNNER_ARCH="$ARCH" \
    --build-arg RUNNER_SHA256="$sha" "$HERE"
}

# Fail closed: a probe container on the job network must reach neither the host nor the LAN gateway.
check_isolation() {
  docker network inspect "$NET" >/dev/null 2>&1 || { say "no docker network $NET: run setup-host.sh as root first"; return 1; }
  local host_ip gw probe=()
  host_ip=$(docker network inspect -f '{{(index .IPAM.Config 0).Gateway}}' "$NET")
  gw=$(ip route show default 2>/dev/null | awk '{print $3; exit}')
  probe+=("$host_ip:22")
  [[ -n $gw ]] && probe+=("$gw:53" "$gw:80" "$gw:443")
  local target
  for target in "${probe[@]}"; do
    if docker run --rm --network "$NET" --cap-drop ALL --entrypoint bash "$IMAGE" -c \
         "timeout 3 bash -c '</dev/tcp/${target%:*}/${target#*:}'" >/dev/null 2>&1; then
      say "isolation broken: a job container reached $target; refusing to run jobs (run setup-host.sh as root)"
      return 1
    fi
  done
}

run_one() {
  local name="eph-$(hostname -s)-$(date +%s)-$RANDOM" body jit
  body=$(jq -nc --arg n "$name" --arg labels "self-hosted,linux,$ARCH_LABEL,$EXTRA_LABELS" \
    '{name: $n, runner_group_id: 1, labels: ($labels | split(",")), work_folder: "_work"}')
  jit=$(gh_api POST "/repos/$REPO/actions/runners/generate-jitconfig" "$body" | jq -r .encoded_jit_config)
  [[ -n $jit && $jit != null ]] || { say "no JIT config from GitHub"; return 1; }
  # Nothing of the host goes in: no -v/--mount, no socket, no env beyond the JIT config, no capabilities.
  docker run --rm --name "$name" --network "$NET" \
    --memory "$MEMORY" --memory-swap "$MEMORY" --cpus "$CPUS" --pids-limit 4096 \
    --cap-drop ALL --security-opt no-new-privileges \
    "$IMAGE" "$jit"
}

jobs=0
while true; do
  if ! build_image; then sleep 300; continue; fi
  if (( jobs % 20 == 0 )); then
    check_isolation || exit 3
  fi
  if run_one; then jobs=$((jobs + 1)); sleep 2; else sleep 60; fi
done
