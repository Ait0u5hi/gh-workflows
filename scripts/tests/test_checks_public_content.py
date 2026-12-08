#!/usr/bin/env python3
"""The checks-library files are published: scan them for content that must
never reach a public repo.

Refused: an absolute home-directory path or a home-relative tilde path, an
RFC1918 or carrier-grade-NAT (the 100.64/10 shared range) address, a host
under the .local/.lan/.internal pseudo-TLDs, a personal email address (only
GitHub noreply and example.* domains are allowed), and the shapes a private
tracker reference takes (another repo's name joined to an issue number by a
hash, a 12-hex-digit work-item id, or the word "card" followed by a
kebab-case id).

The patterns are written so this file does not match itself (for example the
home path is spelled with a character class), which keeps it in its own scan
set; the SelfTest class proves each pattern still fires.
"""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Every file the checks library adds, plus the README section it appends.
SCANNED = [
    "checks.yaml",
    "docs/checks.md",
    ".pre-commit-hooks.yaml",
    "scripts/checks_catalog.py",
    "scripts/checks_matrix.py",
    "scripts/tests/test_checks_catalog.py",
    "scripts/tests/test_checks_hooks.py",
    "scripts/tests/test_checks_matrix.py",
    "scripts/tests/test_checks_public_content.py",
]
README_HEADING = "## Checks catalog"


def readme_section(text):
    """The README's catalog section only: the rest of the README is older text with its own review."""
    _before, heading, rest = text.partition("\n" + README_HEADING + "\n")
    return heading + rest.split("\n## ", 1)[0]

OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
FORBIDDEN = {
    "home path": re.compile(r"/h[o]me/"),
    "tilde path": re.compile(r"(?<![\w~])~" + "/"),
    "RFC1918 address": re.compile(
        r"\b(?:10\.%(o)s|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.%(o)s\.%(o)s\b" % {"o": OCTET}),
    "CGNAT address": re.compile(
        r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.%(o)s\.%(o)s\b" % {"o": OCTET}),
    "private hostname": re.compile(r"\b[\w-]+\.(?:local|lan|internal)\b(?![\w-])"),
    "private tracker ref": re.compile(r"(?<![\w.-])(?!gh-workflows#)[A-Za-z][\w.-]*#\d+\b"),
    "work-item hex id": re.compile(r"(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])"),
    "card id": re.compile(r"\bcards?\s+`?[a-z0-9]+(?:-[a-z0-9]+){2,}"),
}
EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
ALLOWED_EMAIL_DOMAINS = re.compile(r"^(?:users\.noreply\.github\.com|noreply\.github\.com|example\.(?:com|org|net))$")


def findings(text):
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for name, pat in FORBIDDEN.items():
            if pat.search(line):
                out.append((n, name))
        for m in EMAIL.finditer(line):
            if not ALLOWED_EMAIL_DOMAINS.match(m.group(1)):
                out.append((n, "personal email"))
    return out


class PublicContent(unittest.TestCase):
    def test_scanned_files_exist(self):
        missing = [p for p in SCANNED if not (REPO / p).is_file()]
        self.assertEqual(missing, [])
        self.assertIn("checks.yaml", readme_section((REPO / "README.md").read_text(encoding="utf-8")))

    def test_no_forbidden_content(self):
        hits = []
        for rel in SCANNED:
            path = REPO / rel
            if path.is_file():
                hits += [f"{rel}:{n}: {name}" for n, name in findings(path.read_text(encoding="utf-8"))]
        section = readme_section((REPO / "README.md").read_text(encoding="utf-8"))
        hits += [f"README.md {README_HEADING}, line {n}: {name}" for n, name in findings(section)]
        self.assertEqual(hits, [])


class SelfTest(unittest.TestCase):
    """Each pattern must fire on the shape it names (built by concatenation so
    this file stays clean), and stay quiet on the look-alikes this repo uses."""

    RED = {
        "home path": "see /ho" + "me/someone/project",
        "tilde path": "cp x ~" + "/.config/tool",
        "RFC1918 address": "ssh 192." + "168.1.20",
        "CGNAT address": "peer 100." + "101.7.9",
        "private hostname": "curl http://build-box." + "lan:8080/",
        "private tracker ref": "fixed in some-private-repo" + "#205",
        "work-item hex id": "picked up 0a1b2c" + "3d4e5f today",
        "card id": "see card " + "abc-def-ghi",
        "personal email": "mail jane." + "doe@" + "mailbox.test",
    }
    GREEN = [
        "uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1",
        "echo \"$HOME/.local/bin\" >> \"$GITHUB_PATH\"",
        "41898282+github-actions[bot]@users.noreply.github.com",
        "tracked in gh-workflows" + "#34",
        "ripgrep 14.1.1 and 10.0 are versions, not addresses",
        "an RFC1918 range such as 10.x is described, not written",
    ]

    def test_each_pattern_fires(self):
        for name, sample in self.RED.items():
            with self.subTest(pattern=name):
                self.assertIn(name, [f for _n, f in findings(sample)])

    def test_look_alikes_stay_quiet(self):
        for sample in self.GREEN:
            with self.subTest(sample=sample):
                self.assertEqual(findings(sample), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
