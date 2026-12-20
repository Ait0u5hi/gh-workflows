#!/usr/bin/env python3
"""Tests for scripts/repo-standard.py: `init` starts a repo from the standard, `check` refuses a repo off it.

The assertions that matter: a fresh repo made by `init` (once its placeholders are written) passes, each
missing file or check is refused by name, a template placeholder left in is refused, `init` never overwrites
a file, and every reusable reference it writes is pinned to a commit, never a moving tag.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "repo-standard.py"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", timeout=120, check=False)


def write_placeholders(root: Path):
    """Stand in for the author: replace every {{...}} the templates leave."""
    for path in root.rglob("*"):
        if path.is_file() and ".git" not in path.parts:
            text = path.read_text(encoding="utf-8")
            new = re.sub(r"\{\{[A-Z][A-Z_]*[^}]*\}\}", "written", text)
            if new != text:
                path.write_text(new, encoding="utf-8")


class RepoStandard(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def started(self, python=True):
        if python:
            (self.root / "app.py").write_text("print('hi')\n", encoding="utf-8")
        r = run("init", self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        (self.root / "LICENSE").write_text("licence text\n", encoding="utf-8")
        write_placeholders(self.root)
        return r

    def check(self):
        r = run("check", self.root, "--json")
        return r.returncode, json.loads(r.stdout)

    def test_a_repo_started_from_the_standard_passes(self):
        self.started()
        code, out = self.check()
        self.assertEqual((code, out["missing_files"], out["missing_checks"]), (0, [], []))

    def test_an_empty_repo_is_refused_with_every_gap_named(self):
        code, out = self.check()
        self.assertEqual(code, 1)
        named = " ".join(out["missing_files"] + out["missing_checks"])
        for gap in ("CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md", "LICENSE", "CODEOWNERS",
                    "dependabot.yml", "public-scan", "pr-title", "pr-body", "repo-docs"):
            self.assertIn(gap, named)

    def test_a_missing_workflow_is_refused(self):
        self.started()
        (self.root / ".github" / "workflows" / "public-scan.yml").unlink()
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertEqual([g.split(":")[0] for g in out["missing_checks"]], ["public-scan"])

    def test_python_repos_also_need_osv_and_the_ratchet(self):
        self.started()
        (self.root / ".github" / "workflows" / "osv.yml").unlink()
        code, out = self.check()
        self.assertEqual((code, [g.split(":")[0] for g in out["missing_checks"]]), (1, ["osv"]))

    def test_a_repo_without_python_does_not_need_them(self):
        self.started(python=False)
        for name in ("osv.yml", "quality-ratchet.yml"):
            self.assertFalse((self.root / ".github" / "workflows" / name).exists())
        code, out = self.check()
        self.assertEqual((code, out["missing_checks"]), (0, []))

    def test_a_placeholder_left_in_is_refused(self):
        self.started()
        path = self.root / "SECURITY.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n{{CURRENT_MAJOR}}\n", encoding="utf-8")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertTrue(any(g.startswith("SECURITY.md: still holds") for g in out["missing_files"]))

    def test_contributing_must_link_the_standard(self):
        self.started()
        (self.root / "CONTRIBUTING.md").write_text("# Contributing\n", encoding="utf-8")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("CONTRIBUTING.md: does not link the shared contribution standard", out["missing_files"])

    def test_init_never_overwrites(self):
        (self.root / "SECURITY.md").write_text("ours\n", encoding="utf-8")
        r = run("init", self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / "SECURITY.md").read_text(encoding="utf-8"), "ours\n")
        self.assertIn("kept   SECURITY.md", r.stdout)

    def test_init_pins_every_reusable_to_a_commit(self):
        self.started()
        refs = []
        for wf in (self.root / ".github" / "workflows").glob("*.yml"):
            refs += re.findall(r"uses: Ait0u5hi/gh-workflows/\S+@(\S+)", wf.read_text(encoding="utf-8"))
        self.assertTrue(refs)
        for ref in refs:
            self.assertRegex(ref, r"^([0-9a-f]{40}|[0-9a-f]{64})$")

    def test_dry_run_writes_nothing(self):
        r = run("init", self.root, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("would write", r.stdout)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_init_fills_the_repo_name_and_contact(self):
        r = run("init", self.root, "--name", "widget", "--contact", "maintainers@example.com")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("# Contributing to widget", (self.root / "CONTRIBUTING.md").read_text(encoding="utf-8"))
        self.assertIn("maintainers@example.com", (self.root / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8"))

    def test_bad_usage(self):
        self.assertEqual(run("check", self.root / "nope").returncode, 2)


if __name__ == "__main__":
    unittest.main()
