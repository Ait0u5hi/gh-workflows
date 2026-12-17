#!/usr/bin/env python3
"""The PR body check refuses a body that lacks the template's sections, holds a
claude.ai link, or holds a forbidden word, and passes a body in the format.

Why: hosted agent sessions write their own PR bodies (no Checklist, a
person's name, a project-thread link) unless something refuses them; the
template alone does not reach a body passed with `gh pr create --body`.

The script is READ OUT OF the reusable workflow, so test and gate cannot drift.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github" / "workflows" / "reusable-pr-body.yml"
SECTIONS = "Why|What changes|Evidence|Not verified|AI assistance|Checklist"
GOOD = "".join(f"## {s}\n\ntext\n\n" for s in SECTIONS.split("|"))


def script():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    run = next(s for s in wf["jobs"]["check"]["steps"] if s.get("id") == "check")["run"]
    start = run.index("\n", run.index("<<'PY'")) + 1
    return run[start:run.index("\nPY\n", start)]


def check(body, title="feat(x): y", forbidden="", secret=""):
    env = {**os.environ, "SECTIONS": SECTIONS, "FORBIDDEN": forbidden, "FORBIDDEN_SECRET": secret,
           "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-I", "-c", script()], input=json.dumps({"title": title, "body": body}),
                       capture_output=True, text=True, env=env)
    return r.returncode, r.stdout


class PrBody(unittest.TestCase):
    def test_passes_a_body_in_the_format(self):
        self.assertEqual(check(GOOD)[0], 0)

    def test_refuses_a_missing_checklist(self):
        code, out = check(GOOD.replace("## Checklist", "## Notes"))
        self.assertEqual(code, 1)
        self.assertIn("'## Checklist'", out)

    def test_refuses_an_empty_body(self):
        code, out = check("")
        self.assertEqual(code, 1)
        self.assertEqual(out.count("missing section"), 6)

    def test_headings_match_case_insensitively_with_trailing_space(self):
        self.assertEqual(check(GOOD.replace("## Why\n", "## why  \n"))[0], 0)

    def test_refuses_a_claude_link(self):
        link = "https://claude" + ".ai/x"  # built at run time: the public scan refuses such links in committed text
        code, out = check(GOOD + f"[thread]({link})\n")
        self.assertEqual(code, 1)
        self.assertIn("claude.ai link", out)

    def test_refuses_a_forbidden_word_in_body_or_title_whole_word_only(self):
        self.assertEqual(check(GOOD + "Asked by Zed.\n", forbidden="zed")[0], 1)
        self.assertEqual(check(GOOD, title="fix: Zed's bug", forbidden="Zed")[0], 1)
        self.assertEqual(check(GOOD + "Zedonk.\n", forbidden="Zed")[0], 0)

    def test_empty_forbidden_list_refuses_nothing_extra(self):
        self.assertEqual(check(GOOD, forbidden="|")[0], 0)


if __name__ == "__main__":
    unittest.main()

class ForbiddenWordsSecret(unittest.TestCase):
    """The words may come as a secret, so a public repo's run log does not print them."""

    def test_the_step_reads_the_secret(self):
        wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        step = next(s for s in wf["jobs"]["check"]["steps"] if s.get("id") == "check")
        self.assertEqual(step["env"]["FORBIDDEN_SECRET"], "${{ secrets.forbidden_words }}")
        self.assertFalse(wf[True]["workflow_call"]["secrets"]["forbidden_words"]["required"])

    def test_refuses_a_word_given_only_as_the_secret(self):
        code, out = check(GOOD, title="fix(x): hi Zelda", secret="Zelda")
        self.assertEqual(code, 1)
        self.assertIn("a forbidden word in the title", out)

    def test_refuses_a_word_given_only_as_the_input(self):
        self.assertEqual(check(GOOD, title="fix(x): hi Zelda", forbidden="Zelda")[0], 1)

    def test_uses_both_when_both_are_given(self):
        self.assertEqual(check(GOOD + "Link\n", forbidden="Zelda", secret="Link")[0], 1)
        self.assertEqual(check(GOOD, title="fix(x): Zelda", forbidden="Zelda", secret="Link")[0], 1)

    def test_one_word_per_line_works_too(self):
        self.assertEqual(check(GOOD, title="fix(x): hi Link", secret="Zelda\nLink\n")[0], 1)

    def test_says_when_no_words_were_given(self):
        code, out = check(GOOD)
        self.assertEqual(code, 0)
        self.assertIn("No forbidden words given", out)
