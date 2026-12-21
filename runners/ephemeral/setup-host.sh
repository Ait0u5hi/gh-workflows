#!/usr/bin/env bash
# Root, once per host (and at every boot through the unit it installs): the docker network the ephemeral runner's
# job containers use, and firewall rules that keep them off the LAN and off the host's own services. Internet
# access stays (GitHub, package registries), as on a GitHub-hosted runner.
#
#   sudo ./setup-host.sh install    # rules now + ci-ephemeral-net.service to reapply them after a reboot
#   sudo ./setup-host.sh apply      # rules now (what the unit runs)
#   sudo ./setup-host.sh remove     # rules, unit and network gone
set -euo pipefail
NET=${CI_RUNNER_NETWORK:-ci-ephemeral}
BRIDGE=${CI_RUNNER_BRIDGE:-ci-eph0}
PRIVATE="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10"  # public-text: allow (the private-use ranges the firewall blocks, not an address)
UNIT=/etc/systemd/system/ci-ephemeral-net.service

[[ $(id -u) == 0 ]] || { echo "setup-host: run as root" >&2; exit 2; }

rule() {  # TABLE-ARGS...: add once
  iptables -C "$@" 2>/dev/null || iptables -I "$@"
}
unrule() {
  while iptables -C "$@" 2>/dev/null; do iptables -D "$@"; done
}

apply() {
  docker network inspect "$NET" >/dev/null 2>&1 || \
    docker network create --driver bridge -o com.docker.network.bridge.name="$BRIDGE" "$NET" >/dev/null
  # Forwarded traffic from the job network to any private range: dropped (the LAN, other docker networks).
  iptables -N DOCKER-USER 2>/dev/null || true
  local range
  for range in $PRIVATE; do rule DOCKER-USER -i "$BRIDGE" -d "$range" -j DROP; done
  # Traffic from the job network to the host itself (its sshd, model server, Workroom page): dropped.
  rule INPUT -i "$BRIDGE" -j DROP
  echo "setup-host: $NET (on $BRIDGE) can reach the internet only"
}

remove() {
  local range
  for range in $PRIVATE; do unrule DOCKER-USER -i "$BRIDGE" -d "$range" -j DROP; done
  unrule INPUT -i "$BRIDGE" -j DROP
  if [[ -f $UNIT ]]; then systemctl disable --now ci-ephemeral-net.service || true; rm -f "$UNIT"; systemctl daemon-reload; fi
  docker network rm "$NET" >/dev/null 2>&1 || true
  echo "setup-host: removed"
}

case "${1:-}" in
  apply) apply ;;
  install)
    apply
    install -m 0755 "$0" /usr/local/sbin/ci-ephemeral-net
    cat >"$UNIT" <<EOF
[Unit]
Description=Firewall for the ephemeral CI runner's job network
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
Environment=CI_RUNNER_NETWORK=$NET CI_RUNNER_BRIDGE=$BRIDGE
ExecStart=/usr/local/sbin/ci-ephemeral-net apply

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload && systemctl enable ci-ephemeral-net.service >/dev/null
    echo "setup-host: installed $UNIT" ;;
  remove) remove ;;
  *) echo "usage: setup-host.sh install|apply|remove" >&2; exit 2 ;;
esac
