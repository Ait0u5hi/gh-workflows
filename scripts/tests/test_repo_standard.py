#!/usr/bin/env python3
"""Tests for scripts/repo-standard.py: `init` starts a repo from the standard, `check` refuses a repo off it.

The assertions that matter: a repo made by `init` (once its placeholders and licence are written) passes; each
required file and each required check, removed or switched off, is refused by name; a placeholder left in is
refused; `init` never overwrites or writes through a link, pins every reusable to a commit and keeps the to-dos the
templates' notes carried.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "repo-standard.py"
REQUIRED_FILES = ("CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md", "LICENSE",
                  ".github/PULL_REQUEST_TEMPLATE.md", ".github/CODEOWNERS", ".github/dependabot.yml")
PR_CHECKS = ("pr-title", "pr-body", "agent-footer", "contributor-check", "windows-footguns", "repo-docs",
             "doc-commands")
SKIP_NAME = {"windows-footguns": "crossplatform-lint"}


# No git configuration from the machine: a global user.email would change what init maps.
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", timeout=120, check=False, env=ENV)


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

    def init(self, *extra):
        r = run("init", self.root, "--ref", "HEAD", *extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def started(self, python=True):
        if python:
            (self.root / "app.py").write_text("print('hi')\n", encoding="utf-8")
        r = self.init()
        (self.root / "LICENSE").write_text("licence text\n", encoding="utf-8")
        write_placeholders(self.root)
        return r

    def check(self):
        r = run("check", self.root, "--json")
        return r.returncode, json.loads(r.stdout)

    def gap_names(self, out):
        return [g.split(":")[0] for g in out["missing_files"] + out["missing_checks"]]

    def edit(self, rel, old, new):
        path = self.root / rel
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8")

    # --- a repo on the standard -------------------------------------------------------------------------------

    def test_a_repo_started_from_the_standard_passes(self):
        self.started()
        code, out = self.check()
        self.assertEqual((code, out["missing_files"], out["missing_checks"]), (0, [], []))

    def test_check_without_json_exits_by_the_result(self):
        r = run("check", self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAIL", r.stdout)
        self.started()
        r = run("check", self.root)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("PASS", r.stdout)

    # --- files -----------------------------------------------------------------------------------------------

    def test_an_empty_repo_is_refused_with_every_gap_named(self):
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertEqual(set(self.gap_names(out)), {*REQUIRED_FILES, "public-scan", *PR_CHECKS})

    def test_each_required_file_is_required(self):
        self.started()
        for rel in REQUIRED_FILES:
            with self.subTest(rel):
                path = self.root / rel
                kept = path.read_bytes()
                path.unlink()
                code, out = self.check()
                path.write_bytes(kept)
                self.assertEqual((code, self.gap_names(out)), (1, [rel]))

    def test_an_empty_file_a_folder_or_a_link_does_not_count(self):
        self.started()
        lic = self.root / "LICENSE"
        lic.write_text("", encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), ["LICENSE"])
        lic.unlink()
        lic.mkdir()
        self.assertEqual(self.gap_names(self.check()[1]), ["LICENSE"])
        lic.rmdir()
        (self.root / "elsewhere").write_text("licence\n", encoding="utf-8")
        lic.symlink_to(self.root / "elsewhere")
        self.assertEqual(self.gap_names(self.check()[1]), ["LICENSE"])

    def test_the_other_places_github_reads_count(self):
        self.started()
        (self.root / ".github" / "CODEOWNERS").rename(self.root / "CODEOWNERS")
        (self.root / ".github" / "dependabot.yml").rename(self.root / ".github" / "dependabot.yaml")
        (self.root / "LICENSE").rename(self.root / "LICENSE.md")
        code, out = self.check()
        self.assertEqual((code, out["missing_files"]), (0, []))

    def test_the_copy_github_shows_is_the_one_checked(self):
        self.started()
        shown = self.root / ".github" / "SECURITY.md"
        shown.write_text("", encoding="utf-8")  # a good root copy sits behind it
        (self.root / "SECURITY.md").write_text("Report privately\n", encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), ["SECURITY.md"])
        shown.write_text("Report privately\n", encoding="utf-8")
        (self.root / "SECURITY.md").write_text("", encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), [])

    def test_another_licence_name_counts_beside_a_bad_licence(self):
        self.started()
        lic = self.root / "LICENSE"
        (self.root / "LICENSE.md").write_bytes(lic.read_bytes())
        lic.write_text("", encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), [])
        lic.unlink()
        lic.symlink_to("LICENSE.md")
        self.assertEqual(self.gap_names(self.check()[1]), [])

    def test_a_file_through_a_folder_linked_outside_the_repo_does_not_count(self):
        self.started()
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "SECURITY.md").write_text("Report privately\n", encoding="utf-8")
        for rel in ("SECURITY.md", ".github/SECURITY.md", "docs/SECURITY.md"):
            (self.root / rel).unlink(missing_ok=True)
        shutil.rmtree(self.root / "docs", ignore_errors=True)
        (self.root / "docs").symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.gap_names(self.check()[1]), ["SECURITY.md"])

    def test_pr_template_names_differ_only_in_case_and_share_a_place(self):
        self.started()
        good = self.root / ".github" / "PULL_REQUEST_TEMPLATE.md"
        (self.root / "PULL_REQUEST_TEMPLATE.md").write_bytes(good.read_bytes())
        good.unlink()
        (self.root / ".github" / "pull_request_template.md").write_text("", encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), [".github/PULL_REQUEST_TEMPLATE.md"])

    def test_a_placeholder_left_in_is_refused(self):
        self.started()
        path = self.root / "SECURITY.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n{{CURRENT_MAJOR}}\n", encoding="utf-8")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertTrue(any(g.startswith("SECURITY.md: still holds") for g in out["missing_files"]))

    def test_a_placeholder_in_the_readme_is_refused_but_not_one_in_a_code_block(self):
        self.started()
        readme = self.root / "README.md"
        readme.write_text("# app\n\n```text\n{{NAME}} is an example\n```\n", encoding="utf-8")
        self.assertEqual(self.check()[0], 0)
        readme.write_text("# app\n\n{{ONE_PARAGRAPH}}\n", encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), ["README.md"])

    def test_contributing_must_link_the_standard_outside_a_comment(self):
        self.started()
        path = self.root / "CONTRIBUTING.md"
        path.write_text("# Contributing\n", encoding="utf-8")
        _code, out = self.check()
        self.assertIn("CONTRIBUTING.md: does not link the shared contribution standard", out["missing_files"])
        path.write_text("# C\n<!-- https://github.com/Ait0u5hi/gh-workflows/blob/main/docs/CONTRIBUTION-STANDARD.md -->\n",
                        encoding="utf-8")
        self.assertIn("CONTRIBUTING.md: does not link the shared contribution standard", self.check()[1]["missing_files"])

    # --- checks ----------------------------------------------------------------------------------------------

    def test_each_pr_check_switched_off_with_skip_is_refused(self):
        self.started()
        for cid in PR_CHECKS:
            with self.subTest(cid):
                wf = self.root / ".github" / "workflows" / "pr-checks.yml"
                kept = wf.read_text(encoding="utf-8")
                self.edit(".github/workflows/pr-checks.yml", "      runs-on: ubuntu-latest",
                          f"      runs-on: ubuntu-latest\n      skip: '{SKIP_NAME.get(cid, cid)}'")
                code, out = self.check()
                wf.write_text(kept, encoding="utf-8")
                self.assertEqual((code, self.gap_names(out)), (1, [cid]))

    def test_repo_docs_skip_switches_repo_docs_off(self):
        self.started()
        self.edit(".github/workflows/pr-checks.yml", "      runs-on: ubuntu-latest",
                  "      runs-on: ubuntu-latest\n      repo-docs-skip: 'LICENSE'")
        self.assertEqual(self.gap_names(self.check()[1]), ["repo-docs"])

    def test_a_missing_workflow_is_refused(self):
        self.started()
        for name, gap in (("public-scan.yml", ["public-scan"]), ("osv.yml", ["osv"]),
                          ("quality-ratchet.yml", ["quality-ratchet"])):
            with self.subTest(name):
                wf = self.root / ".github" / "workflows" / name
                kept = wf.read_bytes()
                wf.unlink()
                code, out = self.check()
                wf.write_bytes(kept)
                self.assertEqual((code, self.gap_names(out)), (1, gap))

    def test_a_check_that_cannot_fail_or_does_not_run_on_pull_requests_is_refused(self):
        self.started()
        wf = self.root / ".github" / "workflows" / "public-scan.yml"
        kept = wf.read_text(encoding="utf-8")
        self.edit(".github/workflows/public-scan.yml", "  public-scan:\n", "  public-scan:\n    continue-on-error: true\n")
        self.assertEqual(self.gap_names(self.check()[1]), ["public-scan"])
        wf.write_text(re.sub(r"(?ms)^on:.*?^(?=\S)", "on:\n  workflow_dispatch:\n\n", kept), encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), ["public-scan"])

    def test_another_owner_or_a_bad_ref_does_not_count(self):
        self.started()
        wf = self.root / ".github" / "workflows" / "public-scan.yml"
        kept = wf.read_text(encoding="utf-8")
        wf.write_text(kept.replace("Ait0u5hi/gh-workflows", "someone-else/gh-workflows"), encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), ["public-scan"])
        wf.write_text(re.sub(r"(reusable-public-scan\.yml)@\S+", r"\1@nope", kept), encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), ["public-scan"])

    def test_a_repo_without_python_does_not_need_osv_or_the_ratchet(self):
        self.started(python=False)
        for name in ("osv.yml", "quality-ratchet.yml"):
            self.assertFalse((self.root / ".github" / "workflows" / name).exists())
        code, out = self.check()
        self.assertEqual((code, out["missing_checks"]), (0, []))

    def test_python_only_under_build_folders_is_not_python(self):
        (self.root / "build").mkdir()
        (self.root / "build" / "gen.py").write_text("x = 1\n", encoding="utf-8")
        self.init()
        self.assertFalse((self.root / ".github" / "workflows" / "osv.yml").exists())

    # --- init ------------------------------------------------------------------------------------------------

    def test_init_never_overwrites(self):
        (self.root / "SECURITY.md").write_text("ours\n", encoding="utf-8")
        (self.root / ".github").mkdir()
        (self.root / ".github" / "CODEOWNERS").write_text("* @someone\n", encoding="utf-8")
        r = self.init()
        self.assertEqual((self.root / "SECURITY.md").read_text(encoding="utf-8"), "ours\n")
        self.assertEqual((self.root / ".github" / "CODEOWNERS").read_text(encoding="utf-8"), "* @someone\n")
        self.assertIn("kept   SECURITY.md", r.stdout)
        self.assertIn("kept   .github/CODEOWNERS", r.stdout)

    def test_init_keeps_a_file_in_another_place_github_reads(self):
        (self.root / ".github").mkdir()
        (self.root / ".github" / "CONTRIBUTING.md").write_text("ours\n", encoding="utf-8")
        self.init()
        self.assertFalse((self.root / "CONTRIBUTING.md").exists())

    def test_init_never_writes_through_a_link(self):
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        (self.root / "SECURITY.md").symlink_to(outside / "planted.md")
        self.init()
        self.assertFalse((outside / "planted.md").exists())

    def test_init_writes_nothing_when_a_path_is_blocked(self):
        (self.root / ".github").write_text("a file where a folder must go\n", encoding="utf-8")
        r = run("init", self.root, "--ref", "HEAD")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".github"])

    def test_init_pins_every_reusable_to_a_commit(self):
        self.started()
        refs = []
        for wf in (self.root / ".github" / "workflows").glob("*.yml"):
            refs += re.findall(r"uses: Ait0u5hi/gh-workflows/\S+@(\S+)", wf.read_text(encoding="utf-8"))
        self.assertEqual(len(refs), 6)
        for ref in refs:
            self.assertRegex(ref, r"^([0-9a-f]{40}|[0-9a-f]{64})$")

    def test_init_strips_the_copy_me_notes_and_keeps_their_to_dos(self):
        r = self.started()
        for rel in ("CONTRIBUTING.md", "CODE_OF_CONDUCT.md", ".github/workflows/pr-checks.yml",
                    ".github/workflows/public-scan.yml"):
            self.assertNotIn("Copy to", (self.root / rel).read_text(encoding="utf-8"), rel)
        self.assertTrue((self.root / ".github" / "workflows" / "pr-checks.yml").read_text(encoding="utf-8")
                        .startswith("name: PR Checks"))
        for todo in ("PRIVATE_NAMES", "PR_FORBIDDEN_WORDS", "quality-ratchet.py update"):
            self.assertIn(todo, r.stdout)

    def test_init_says_to_delete_what_pr_checks_replaces(self):
        wf = self.root / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "pr-format.yml").write_text("name: PR Format\n", encoding="utf-8")
        r = self.init()
        self.assertIn(".github/workflows/pr-format.yml: delete it", r.stdout)

    def test_dry_run_writes_nothing(self):
        r = run("init", self.root, "--ref", "HEAD", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("would write", r.stdout)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_init_fills_the_repo_name_and_contact(self):
        self.init("--name", "widget", "--contact", "maintainers@example.com")
        self.assertIn("# Contributing to widget", (self.root / "CONTRIBUTING.md").read_text(encoding="utf-8"))
        self.assertIn("maintainers@example.com", (self.root / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8"))

    def test_init_writes_unix_line_endings(self):
        self.init()
        self.assertNotIn(b"\r\n", (self.root / "SECURITY.md").read_bytes())

    def test_writing_only_the_listed_to_dos_is_enough(self):
        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        r = self.init()
        listed = re.findall(r"^  (\S+): write (\{\{[A-Z_]+\}\})$", r.stdout, re.MULTILINE)
        self.assertIn(("CONTRIBUTING.md", "{{SETUP_COMMANDS}}"), listed)  # kept in a code block by the template
        for rel, name in listed:
            path = self.root / rel
            text = path.read_text(encoding="utf-8")
            path.write_text(re.sub(r"\{\{" + name[2:-2] + r"(:[^}]*)?\}\}", "written", text), encoding="utf-8")
        (self.root / "LICENSE").write_text("licence\n", encoding="utf-8")
        code, out = self.check()
        self.assertEqual((code, out["missing_files"]), (0, []))
        self.assertNotIn("{{", (self.root / "CONTRIBUTING.md").read_text(encoding="utf-8"))

    def test_a_template_placeholder_in_a_code_block_is_refused(self):
        self.started()
        self.edit("CONTRIBUTING.md", "## Build and test", "## Build and test\n\n```bash\n{{VERIFY_COMMAND}}\n```\n")
        self.assertEqual(self.gap_names(self.check()[1]), ["CONTRIBUTING.md"])

    def test_a_skip_decided_at_run_time_counts_as_off(self):
        self.started()
        self.edit(".github/workflows/pr-checks.yml", "      runs-on: ubuntu-latest",
                  "      runs-on: ubuntu-latest\n      skip: ${{ vars.SKIP }}")
        self.assertEqual(set(self.gap_names(self.check()[1])), set(PR_CHECKS))

    def test_the_owner_in_another_case_counts(self):
        self.started()
        wf = self.root / ".github" / "workflows" / "public-scan.yml"
        wf.write_text(wf.read_text(encoding="utf-8").replace("Ait0u5hi/gh-workflows", "ait0u5hi/gh-workflows"),
                      encoding="utf-8")
        self.assertEqual(self.check()[0], 0)

    def test_an_old_major_tag_does_not_count(self):
        self.started()
        wf = self.root / ".github" / "workflows" / "public-scan.yml"
        wf.write_text(re.sub(r"(reusable-public-scan\.yml)@\S+", r"\1@v1", wf.read_text(encoding="utf-8")),
                      encoding="utf-8")
        self.assertEqual(self.gap_names(self.check()[1]), ["public-scan"])

    def test_init_maps_the_commit_email(self):
        self.init("--email", "dev@example.com", "--login", "dev-login")
        self.assertEqual((self.root / "contributors" / "emails" / "dev@example.com").read_text(encoding="utf-8"),
                         "# maintainer\ndev-login\n")

    def test_init_refuses_an_email_that_is_not_one(self):
        r = run("init", self.root, "--ref", "HEAD", "--email", "../../escaped/x")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse((self.root.parent / "escaped").exists())

    def test_init_maps_a_noreply_email_from_git_but_not_another(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, timeout=30, env=ENV)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "person@example.com"], check=True,
                       timeout=30, env=ENV)
        self.init()
        self.assertFalse((self.root / "contributors").exists())
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "dev@users.noreply.github.com"],
                       check=True, timeout=30, env=ENV)
        self.init()
        self.assertTrue((self.root / "contributors" / "emails" / "dev@users.noreply.github.com").is_file())

    def test_init_keeps_an_existing_mapping_and_lists_a_missing_one(self):
        r = self.init()
        self.assertIn("contributors/emails/<commit email>", r.stdout)
        mapping = self.root / "contributors" / "emails" / "dev@example.com"
        mapping.parent.mkdir(parents=True)
        mapping.write_text("ours\n", encoding="utf-8")
        r = self.init("--email", "dev@example.com")
        self.assertEqual(mapping.read_text(encoding="utf-8"), "ours\n")
        self.assertIn("kept   contributors/emails/dev@example.com", r.stdout)

    def test_a_ref_without_the_templates_is_one_line(self):
        r = run("init", self.root, "--ref", "HEAD~999999")
        self.assertIn(r.returncode, (1,))
        self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_bad_usage(self):
        self.assertEqual(run("check", self.root / "nope").returncode, 2)


if __name__ == "__main__":
    unittest.main()
