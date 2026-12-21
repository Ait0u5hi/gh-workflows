# Ephemeral self-hosted runner (one job per container)

For a **private** repository that **agents push branches to**. Private repos run CI on our own machines, but an
agent-pushed branch is agent-written code: its tests and scripts run in CI, and the branch can change workflow
files too. A persistent runner on the host hands that code the host (issue #35). This kit gives it what a GitHub-hosted runner gives it instead: a fresh machine that is thrown away.

## What a job gets

| | |
|---|---|
| A fresh container | from `Dockerfile` here (Ubuntu 24.04 + the newest runner release, SHA-256 checked); removed after the job; nothing carries to the next job |
| A single-use registration | a just-in-time config GitHub issues for one runner and one job; no registration token or PAT inside |
| The internet | GitHub, package registries, toolchain downloads, as on a hosted runner |
| Not the LAN, not the host | `setup-host.sh` drops traffic from the job network to every private range and to the host itself |
| Nothing of the host | no mounts, no docker socket, no host env, all capabilities dropped, no sudo, `no-new-privileges` |
| Limits | 12 GB memory, 4 CPUs, 4096 processes by default (`CI_RUNNER_MEMORY`, `CI_RUNNER_CPUS`), so CI cannot starve a model server on the same machine |

`ci-runner.sh` checks the isolation before its first job and every 20 jobs after: a probe container must fail
to reach the host's sshd and the LAN gateway. If it can, the loop stops and runs nothing.

What it does not do: the job still has the repository's `GITHUB_TOKEN` (scope it with `permissions:` in each
workflow) and any secret a workflow passes it. Give agents a publishing token **without** the Workflows
permission, so an agent branch cannot add a workflow that reads secrets.

## Labels

Each runner registers with `self-hosted, linux, <ARM64|X64>, ephemeral`. Workflows ask for
`runs-on: [self-hosted, linux, ephemeral]`. Register only this kind of runner for a repository agents push to:
a branch can name any label, so the labels choose nothing; which runners exist is the control.

## Set up (once per host, then once per repository)

1. Host, as root: `sudo ./setup-host.sh install` (needs docker; the person's own `sudo`).
2. A fine-grained token owned by the repositories' owner, for the repositories this host serves, with
   **Administration: Read and write** (to ask for JIT configs) and nothing else. Save it without echoing it:
   `mkdir -p ~/.config/ci-runner && (umask 077; read -rs -p 'token: ' t && printf %s "$t" > ~/.config/ci-runner/token)`
3. Install the kit: `install -D -m 0755 ci-runner.sh ~/.local/share/ci-runner/ci-runner.sh`, copy `Dockerfile`
   beside it, and `install -D -m 0644 'ci-runner@.service' ~/.config/systemd/user/ci-runner@.service`.
4. Per repository: `echo REPO=OWNER/NAME > ~/.config/ci-runner/NAME.env` and
   `systemctl --user enable --now ci-runner@NAME` (with `loginctl enable-linger` so it runs without a login).

One loop runs one job at a time. Start a second instance with another env file for more slots.
