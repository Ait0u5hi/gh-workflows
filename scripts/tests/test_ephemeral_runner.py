#!/usr/bin/env python3
"""The ephemeral runner kit (runners/ephemeral) keeps a job's container empty of the host. These tests pin the
promises its README makes, so an edit that mounts a folder, passes the host's environment or gives back a
capability fails here before it reaches a host."""
import ipaddress
import re
import subprocess
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[2] / "runners" / "ephemeral"
RUNNER = (KIT / "ci-runner.sh").read_text()
SETUP = (KIT / "setup-host.sh").read_text()
DOCKERFILE = (KIT / "Dockerfile").read_text()


def docker_runs(script):
    """Every `docker run ...` command in the script, its continuation lines joined."""
    joined = re.sub(r"\\\n\s*", " ", script)
    return [line.strip() for line in joined.splitlines() if re.search(r"\bdocker run\b", line)]


class JobContainer(unittest.TestCase):
    def test_the_scripts_parse(self):
        for name in ("ci-runner.sh", "setup-host.sh"):
            subprocess.run(["bash", "-n", str(KIT / name)], check=True)

    def test_no_container_gets_anything_of_the_host(self):
        runs = docker_runs(RUNNER)
        self.assertEqual(len(runs), 2, runs)  # the isolation probe and the job
        for run in runs:
            for flag in ("-v ", "--volume", "--mount", "-e ", "--env", "--privileged", "docker.sock", "--cap-add",
                         "--network host", "--pid ", "--pid=", "--ipc", "--device"):
                self.assertNotIn(flag, run, f"{flag.strip()} in: {run}")
            self.assertIn("--cap-drop ALL", run)
            self.assertIn("--rm", run)
            self.assertIn('--network "$NET"', run)

    def test_the_job_container_is_limited_and_cannot_gain_privileges(self):
        job = [r for r in docker_runs(RUNNER) if '"$jit"' in r]
        self.assertEqual(len(job), 1, job)
        for flag in ("--security-opt no-new-privileges", "--memory ", "--memory-swap", "--cpus ", "--pids-limit"):
            self.assertIn(flag, job[0])

    def test_isolation_is_checked_before_jobs_and_a_failure_stops_the_loop(self):
        loop = RUNNER[RUNNER.index("jobs=0"):]
        self.assertLess(loop.index("check_isolation"), loop.index("run_one"))
        self.assertIn("check_isolation || exit", loop)

    def test_the_token_stays_on_the_host_and_must_be_private(self):
        self.assertIn("must be 600", RUNNER)
        for run in docker_runs(RUNNER):
            self.assertNotIn("token", run.lower())

    def test_the_image_runs_as_a_user_without_sudo_and_checks_the_runner_download(self):
        users = re.findall(r"^USER\s+(\S+)", DOCKERFILE, re.M)
        self.assertTrue(users and users[-1] not in ("root", "0"), users)
        self.assertNotIn("sudo", DOCKERFILE.split("useradd", 1)[1].split("\n", 1)[0])
        self.assertNotRegex(DOCKERFILE, r"(?m)^VOLUME")
        self.assertIn("sha256sum -c", DOCKERFILE)


class HostFirewall(unittest.TestCase):
    def test_private_ranges_and_the_host_are_dropped(self):
        ranges = [ipaddress.ip_network(r) for r in re.search(r'PRIVATE="([^"]+)"', SETUP).group(1).split()]
        # Every range dropped is a non-public one, so the job keeps the internet; the README names which.
        self.assertGreaterEqual(len(ranges), 5)
        self.assertTrue(all(not n.is_global for n in ranges), ranges)
        self.assertIn('rule DOCKER-USER -i "$BRIDGE" -d "$range" -j DROP', SETUP)
        self.assertIn('rule INPUT -i "$BRIDGE" -j DROP', SETUP)


if __name__ == "__main__":
    unittest.main()
