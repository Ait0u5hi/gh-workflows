#!/usr/bin/env python3
"""Run every .pre-commit-hooks.yaml entry against fixture repos.

Each hook entry is executed the way pre-commit's `script` language runs it:
entry[0] resolved against this repo's root, the remaining entry words and the
hook's `args` passed through, and (unless `pass_filenames: false`) the
fixture's matching files appended, with the fixture repo as the working
directory. A clean fixture must exit 0; a fixture carrying the check's
red-case shape must exit non-zero, for the reason the check names (the
output is asserted, so a crash does not count as a catch).

Fixture content that the checks refuse is generated at test time into a
temporary directory, never committed.
"""
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
HOOKS = {h["id"]: h for h in yaml.safe_load((REPO / ".pre-commit-hooks.yaml").read_text(encoding="utf-8"))}

STANDARD_LINK = "https://github.com/Ait0u5hi/gh-workflows/blob/main/docs/CONTRIBUTION-STANDARD.md"
REPO_DOCS_OK = {
    "CONTRIBUTING.md": f"Read {STANDARD_LINK} first.\n",
    "CODE_OF_CONDUCT.md": "Be kind.\n",
    "SECURITY.md": "Report privately.\n",
    "LICENSE": "MIT\n",
    ".github/PULL_REQUEST_TEMPLATE.md": "- [ ] tests\n",
}

# hook id -> (clean fixture files, red fixture files, text the red run must print)
FIXTURES = {
    "windows-footguns": (
        {"ok.py": "import os\nprint(os.getcwd())\n"},
        # red case: os.kill(pid, 0) is not a no-op on Windows (bpo-14484)
        {"bad.py": "import os\nos.kill(1234, 0)\n"},  # windows-footgun: ok - fixture text
        "os.kill(pid, 0)",  # windows-footgun: ok - expected linter output, not a call
    ),
    "content-scan": (
        {".github/content-scan-patterns.txt": "\\bexample-private-host\\b\n",
         "README.md": "Public text only.\n"},
        {".github/content-scan-patterns.txt": "\\bexample-private-host\\b\n",
         "README.md": "Public text only.\n",
         "notes.md": "ssh example-private-host\n"},
        "example-private-host",
    ),
    "public-text": (
        {"README.md": "Public text only.\n"},
        {"README.md": "Runs on example-private-host.\n"},
        "README.md:1: [name]",
    ),
    "doc-commands": (
        {"CONTRIBUTING.md": "Search first:\n\n```bash\ngh pr list --state merged\n```\n"},
        # red case: a documented `gh search prs --state all`, which gh rejects
        {"CONTRIBUTING.md": "Search first:\n\n```bash\ngh search prs --state all\n```\n"},
        "INVALID",
    ),
    "repo-docs": (
        REPO_DOCS_OK,
        {k: v for k, v in REPO_DOCS_OK.items() if k != "SECURITY.md"},
        "MISSING  SECURITY.md",
    ),
}

TYPE_SUFFIXES = {"python": (".py", ".pyi"), "markdown": (".md", ".markdown")}


def selected(hook, files):
    """The subset of fixture files pre-commit would hand this hook."""
    out = []
    for name in sorted(files):
        if hook.get("files") and not re.search(hook["files"], name):
            continue
        if hook.get("exclude") and re.search(hook["exclude"], name):
            continue
        types = hook.get("types", [])
        if any(not name.endswith(TYPE_SUFFIXES[t]) for t in types):
            continue
        out.append(name)
    return out


def run_hook(hook, files):
    tmp = Path(tempfile.mkdtemp())
    try:
        for name, content in files.items():
            p = tmp / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(tmp)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(tmp), "add", "-A"], check=True, capture_output=True)
        entry = shlex.split(hook["entry"])
        cmd = [str(REPO / entry[0]), *entry[1:], *hook.get("args", [])]
        if hook.get("pass_filenames", True):
            cmd += selected(hook, files)
        env = {k: v for k, v in os.environ.items() if k not in ("PATTERNS_FILE", "PATTERNS_SECRET")}
        env["PRIVATE_NAMES"] = "example-private-host"  # public-text refuses to run without a list
        return subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class HookFixtures(unittest.TestCase):
    def test_every_hook_has_a_fixture(self):
        self.assertEqual(set(HOOKS), set(FIXTURES))

    def _needs(self, hook_id):
        if hook_id == "content-scan" and shutil.which("rg") is None:
            self.skipTest("content-scan needs ripgrep on PATH")

    def test_clean_fixture_exits_zero(self):
        for hook_id, (clean, _red, _marker) in FIXTURES.items():
            with self.subTest(hook=hook_id):
                self._needs(hook_id)
                hook = HOOKS[hook_id]
                if hook.get("pass_filenames", True):
                    self.assertTrue(selected(hook, clean), "clean fixture selects no files")
                r = run_hook(hook, clean)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_red_fixture_exits_nonzero_for_the_named_reason(self):
        for hook_id, (_clean, red, marker) in FIXTURES.items():
            with self.subTest(hook=hook_id):
                self._needs(hook_id)
                r = run_hook(HOOKS[hook_id], red)
                self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn(marker, r.stdout + r.stderr)

    def test_content_scan_hook_uses_the_ci_default_patterns_file(self):
        # The CI entry point defaults patterns-file to .github/content-scan-patterns.txt;
        # the local entry point must too, so a repo configured for one is configured for both.
        self._needs("content-scan")
        r = run_hook(HOOKS["content-scan"], {"README.md": "no patterns file here\n"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(".github/content-scan-patterns.txt", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
