#!/usr/bin/env python3
"""reusable-osv.yml skips the code-scanning upload on private repos by default.

Why: code scanning on a private personal-account repo needs GitHub Advanced
Security. Without it the upload fails every run after about 45 s ("Code
scanning is not enabled for this repository"), hidden by continue-on-error.
The SARIF artifact still carries the findings.
"""
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github" / "workflows" / "reusable-osv.yml"


def load():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def evaluate(cond, mode, private):
    """Evaluate the step's `if:` for the inputs this test cares about."""
    expr = cond.strip()
    assert expr.startswith("${{") and expr.endswith("}}"), expr
    expr = expr[3:-2]
    py = (expr.replace("!cancelled()", "True")
              .replace("inputs.code-scanning", repr(mode))
              .replace("!github.event.repository.private", repr(not private))
              .replace("&&", " and ").replace("||", " or "))
    return eval(py, {"__builtins__": {}})  # noqa: S307 - a fixed expression from our own file


class OsvCodeScanning(unittest.TestCase):
    def steps(self, name):
        return [s for j in load()["jobs"].values() for s in j["steps"] if s.get("name") == name]

    def test_input_defaults_to_auto(self):
        inputs = load()[True]["workflow_call"]["inputs"]
        self.assertEqual(inputs["code-scanning"]["default"], "auto")

    def test_upload_and_url_follow_the_input(self):
        steps = self.steps("Upload to code scanning") + self.steps("Print code-scanning URL")
        self.assertEqual(len(steps), 3)
        cases = {("auto", False): True, ("auto", True): False,
                 ("always", True): True, ("never", False): False}
        for s in steps:
            for (mode, private), want in cases.items():
                with self.subTest(step=s["name"], mode=mode, private=private):
                    self.assertEqual(evaluate(s["if"], mode, private), want)

    def test_every_scan_job_refuses_an_unknown_value(self):
        for name, job in load()["jobs"].items():
            with self.subTest(job=name):
                step = next(s for s in job["steps"] if s.get("name") == "Validate code-scanning input")
                self.assertIn("auto|always|never)", step["run"])
                self.assertIn("exit 1", step["run"])

    def test_sarif_artifact_is_uploaded_either_way(self):
        for s in self.steps("Upload SARIF artifact"):
            self.assertEqual(s["if"], "${{ !cancelled() }}")


if __name__ == "__main__":
    unittest.main()
