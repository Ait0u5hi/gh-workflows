#!/usr/bin/env python3
"""Tests for check-adr.py.

Each test runs the script as its own process, so a tree without the script fails test by test with a named
assertion rather than one import error for the whole file. Every check must be able to FAIL for the reason it
names: each required field and section is removed on its own and must produce its own finding.
"""
import importlib.util
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check-adr.py"
TEMPLATE = ROOT / "templates" / "adr-template.md"

GOOD = """---
status: accepted
date: 2026-12-12
decision-makers: the maintainers
revisit-by: 2027-06-12
VISIBILITY_LINE
---

# Use one ADR format

## Context and Problem Statement

Our repositories use four different decision record shapes.

## Considered Options

* MADR 4.0.0
* Keep each repository's own shape

## Decision Outcome

Chosen option: "MADR 4.0.0", because it is maintained and widely used.

### Consequences

* Good, because every record reads the same way.

### Confirmation

check-adr.py runs over every new or edited record.

## Adoption trigger

Adopted now.
""".replace("VISIBILITY_LINE", "visibility" + ": internal")  # built, so this file is not itself marked


def run(*args, cwd=None):
    r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, cwd=cwd)
    return r.returncode, r.stdout + r.stderr


def adr_dir(**files):
    d = Path(tempfile.mkdtemp()) / "adr"
    d.mkdir()
    for name, text in files.items():
        (d / name).write_text(text)
    return d


class CheckAdr(unittest.TestCase):
    def check(self, text, name="0002-x.md", **others):
        d = adr_dir(**{name: text}, **others)
        return run(str(d / name))

    def test_good_record_passes(self):
        rc, out = self.check(GOOD)
        self.assertEqual(rc, 0, out)

    def test_filled_template_passes(self):
        self.assertTrue(TEMPLATE.is_file(), "templates/adr-template.md is missing")
        text = TEMPLATE.read_text()
        filled = re.sub(r"\{[^{}\n]*\}", "filled in", text)
        filled = re.sub(r"^status:.*$", "status: proposed", filled, flags=re.M)
        filled = re.sub(r"^date:.*$", "date: 2026-12-12", filled, flags=re.M)
        filled = re.sub(r"^revisit-by:.*$", "revisit-by: 2027-12-12", filled, flags=re.M)
        filled = re.sub(r"^visibility:.*$", "visibility: public", filled, flags=re.M)
        rc, out = self.check(filled)
        self.assertEqual(rc, 0, out)

    def test_template_keeps_madr_licence_and_link(self):
        text = TEMPLATE.read_text() if TEMPLATE.is_file() else ""
        self.assertIn("MIT OR CC0-1.0", text)
        self.assertIn("github.com/adr/madr", text)
        self.assertIn("4.0.0", text)

    def test_each_missing_front_matter_field_is_named(self):
        for key in ("status", "date", "revisit-by", "visibility"):
            with self.subTest(key=key):
                text = re.sub(rf"^{key}:.*\n", "", GOOD, flags=re.M)
                rc, out = self.check(text)
                self.assertEqual(rc, 1, out)
                self.assertIn(f"missing-field: {key}", out)

    def test_each_missing_section_is_named(self):
        for heading in ("Context and Problem Statement", "Considered Options", "Decision Outcome",
                        "Consequences", "Confirmation"):
            with self.subTest(heading=heading):
                text = re.sub(rf"^#+ {heading}\n", "", GOOD, flags=re.M)
                rc, out = self.check(text)
                self.assertEqual(rc, 1, out)
                self.assertIn(f"missing-section: {heading}", out)

    def test_empty_section_is_named(self):
        text = GOOD.replace("check-adr.py runs over every new or edited record.\n", "<!-- todo -->\n")
        rc, out = self.check(text)
        self.assertEqual(rc, 1, out)
        self.assertIn("empty-section: Confirmation", out)

    def test_one_considered_option_fails(self):
        text = GOOD.replace("* Keep each repository's own shape\n", "")
        rc, out = self.check(text)
        self.assertEqual(rc, 1, out)
        self.assertIn("too-few-options", out)

    def test_bad_date_fails(self):
        for key, bad in (("date", "12/12/2026"), ("revisit-by", "next year")):
            with self.subTest(key=key):
                text = re.sub(rf"^{key}:.*$", f"{key}: {bad}", GOOD, flags=re.M)
                rc, out = self.check(text)
                self.assertEqual(rc, 1, out)
                self.assertIn(f"bad-date: {key}", out)

    def test_visibility_must_be_internal_or_public(self):
        for good in ("internal", "public"):
            with self.subTest(value=good):
                rc, out = self.check(GOOD.replace("visibility: internal", f"visibility: {good}"))
                self.assertEqual(rc, 0, out)
        rc, out = self.check(GOOD.replace("visibility: internal", "visibility: public  # for users"))
        self.assertEqual(rc, 0, out)
        rc, out = self.check(GOOD.replace("visibility: internal", "visibility: secret"))
        self.assertEqual(rc, 1, out)
        self.assertIn("bad-visibility", out)

    def test_template_placeholder_is_not_a_visibility_marker(self):
        # The template is copied into public and private repositories alike: its own front matter must not
        # read as visibility: internal or public to the public-text check until someone fills it in.
        text = TEMPLATE.read_text() if TEMPLATE.is_file() else ""
        self.assertIn("visibility: {internal | public}", text)
        spec = importlib.util.spec_from_file_location("cpt", ROOT / "scripts" / "check-public-text.py")
        cpt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cpt)
        marker = cpt.VISIBILITY_RE
        self.assertEqual(marker.findall("\n".join(text.splitlines()[:40])), [])

    def test_superseded_by_must_name_an_existing_record(self):
        text = GOOD.replace("status: accepted", "status: superseded by ADR-0009")
        rc, out = self.check(text)
        self.assertEqual(rc, 1, out)
        self.assertIn("superseded-target-missing", out)
        rc, out = self.check(text, **{"0009-newer.md": GOOD})
        self.assertEqual(rc, 0, out)

    def test_no_front_matter_fails(self):
        rc, out = self.check(GOOD.split("---\n", 2)[2])
        self.assertEqual(rc, 1, out)
        self.assertIn("missing-front-matter", out)

    def test_usage_errors_exit_2(self):
        rc, out = run()
        self.assertEqual(rc, 2, out)
        rc, out = run("/nonexistent/adr/0001-x.md")
        self.assertEqual(rc, 2, out)


def git(cwd, *a):
    subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                        "HOME": tempfile.gettempdir(), "PATH": "/usr/bin:/bin"})


class DeletedFrom(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "adr").mkdir()
        (self.repo / "adr" / "0001-old.md").write_text(GOOD)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        git(self.repo, "tag", "base")

    def test_deleting_an_adr_is_refused(self):
        git(self.repo, "rm", "-q", "adr/0001-old.md")
        git(self.repo, "commit", "-q", "-m", "drop")
        rc, out = run("--deleted-from", "base", cwd=self.repo)
        self.assertEqual(rc, 1, out)
        self.assertIn("adr/0001-old.md: deleted", out)

    def test_adding_an_adr_is_allowed(self):
        (self.repo / "adr" / "0002-new.md").write_text(GOOD)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "add")
        rc, out = run("--deleted-from", "base", "adr/0002-new.md", cwd=self.repo)
        self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
