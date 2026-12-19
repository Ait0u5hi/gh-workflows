#!/usr/bin/env python3
"""reusable-pr-checks.yml runs the same scripts as the single-check reusables.

The combined job exists only to save runner slots: each of its check steps is a
byte-for-byte copy of the `run:` body in the reusable it names. This test reads
both files and fails when a copy drifts, so a fix to one check must land in both.
"""
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
WF = REPO / ".github" / "workflows"
COMBINED = WF / "reusable-pr-checks.yml"

# combined step name -> (single reusable, its job, its step name or id)
COPIES = {
    "Refuse untrusted PR code on a self-hosted runner":
        ("reusable-crossplatform-lint.yml", "windows-footguns", "Refuse untrusted PR code on a self-hosted runner"),
    "agent-footer: strip the footer lines": ("reusable-agent-footer.yml", "strip", "strip"),
    "agent-footer: write the body back": ("reusable-agent-footer.yml", "strip", "Write the body back"),
    "pr-title: conventional PR title": ("reusable-pr-title.yml", "lint-title", "Check PR title"),
    "pr-body: read the live title and body": ("reusable-pr-body.yml", "check", "Read the live title and body"),
    "pr-body: PR body format": ("reusable-pr-body.yml", "check", "check"),
    "contributor-check: unmapped contributor emails":
        ("reusable-contributor-check.yml", "check-attribution", "Check for unmapped contributor emails"),
    "repo-docs: required contribution docs": ("reusable-repo-docs.yml", "repo-docs", "Check required docs"),
    "doc-commands: documented commands are runnable":
        ("reusable-doc-commands.yml", "doc-commands", "Validate documented commands"),
}
CHECKS = "agent-footer pr-title pr-body contributor-check crossplatform-lint repo-docs doc-commands".split()


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def combined_steps():
    return load(COMBINED)["jobs"]["pr-checks"]["steps"]


def step(steps, key):
    return next(s for s in steps if key in (s.get("name"), s.get("id")))


class PrChecks(unittest.TestCase):
    def test_every_copied_step_matches_its_original(self):
        steps = combined_steps()
        for name, (f, job, key) in COPIES.items():
            with self.subTest(step=name):
                original = step(load(WF / f)["jobs"][job]["steps"], key)["run"]
                self.assertEqual(step(steps, name)["run"], original, f"{name} drifted from {f}")

    def test_footgun_step_uses_the_same_action(self):
        lint = step(load(WF / "reusable-crossplatform-lint.yml")["jobs"]["windows-footguns"]["steps"],
                    "Scan changed Python for Windows footguns")
        self.assertEqual(step(combined_steps(), "crossplatform-lint: Windows footguns")["uses"], lint["uses"])

    def test_every_check_can_be_skipped_by_name(self):
        text = COMBINED.read_text(encoding="utf-8")
        for check in CHECKS:
            with self.subTest(check=check):
                self.assertIn(f"' {check} '", text)

    def test_no_step_reading_the_checkout_runs_after_the_guard_refuses(self):
        steps = combined_steps()
        first = next(i for i, s in enumerate(steps) if s.get("uses", "").startswith("actions/checkout"))
        for s in steps[first:]:
            with self.subTest(step=s.get("name")):
                self.assertIn("steps.guard.outcome != 'failure'", s["if"])

    def test_body_is_read_after_the_footer_is_stripped(self):
        names = [s.get("name") for s in combined_steps()]
        self.assertLess(names.index("agent-footer: write the body back"),
                        names.index("pr-body: read the live title and body"))

    def test_template_calls_the_combined_reusable_with_write_access_to_the_pr(self):
        job = load(REPO / "templates" / "pr-checks.yml")["jobs"]["pr-checks"]
        self.assertIn("reusable-pr-checks.yml", job["uses"])
        self.assertEqual(job["permissions"]["pull-requests"], "write")


if __name__ == "__main__":
    unittest.main()
