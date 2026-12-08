#!/usr/bin/env python3
"""Tests for scripts/checks_matrix.py, the per-repo coverage matrix.

Fixture repos are written to temporary directories. The assertions that
matter are the ones a coverage report can get silently wrong: a reusable
from some other repo counted as ours, an input that switches a check off
(or flips it to enforce) ignored, a pre-commit hook from an unrelated repo
attributed to the catalog, and a --help that does work.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "checks_matrix.py"

CI_WORKFLOW = textwrap.dedent("""\
    name: CI
    on: pull_request
    permissions: {}
    jobs:
      osv:
        uses: ExampleOrg/gh-workflows/.github/workflows/reusable-osv.yml@v1
        with:
          fail-on-vuln: true
      validation:
        uses: ExampleOrg/gh-workflows/.github/workflows/reusable-python-validation.yml@v1
        with:
          meta-lint: false
      codeql:
        uses: ExampleOrg/gh-workflows/.github/workflows/reusable-codeql.yml@main
      scan:
        runs-on: ubuntu-latest
        steps:
          - uses: ExampleOrg/gh-workflows/actions/content-scan@v1
      lookalike:
        uses: someone-else/other-workflows/.github/workflows/reusable-security.yml@v1
    """)

PRECOMMIT = textwrap.dedent("""\
    repos:
      - repo: https://github.com/ExampleOrg/gh-workflows
        rev: v1
        hooks:
          - id: windows-footguns
          - id: repo-docs
            stages: [manual]
          - id: no-such-hook
      - repo: https://github.com/someone-else/hooks
        rev: v2
        hooks:
          - id: content-scan
    """)


def make_repo(files):
    root = Path(tempfile.mkdtemp())
    for name, content in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return root


def run(*args, cwd=None):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd,
                          capture_output=True, text=True, timeout=60)


def runs_for(report, check):
    return [r for r in report["runs"] if r["check"] == check]


class Matrix(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo({
            ".github/workflows/ci.yml": CI_WORKFLOW,
            ".pre-commit-config.yaml": PRECOMMIT,
        })
        self.empty = make_repo({"README.md": "nothing here\n"})

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)
        shutil.rmtree(self.empty, ignore_errors=True)

    def report(self, *paths):
        r = run("--json", *map(str, paths))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_ci_uses_are_attributed_with_ref_and_mode(self):
        rep = self.report(self.repo)["repos"][0]
        osv = runs_for(rep, "osv")
        self.assertEqual(len(osv), 1)
        # osv is report-only by default; fail-on-vuln: true flips it.
        self.assertEqual((osv[0]["via"], osv[0]["ref"], osv[0]["mode"]), ("ci", "v1", "enforce"))
        codeql = runs_for(rep, "codeql")
        self.assertEqual((codeql[0]["ref"], codeql[0]["mode"]), ("main", "report"))

    def test_composite_action_steps_count(self):
        rep = self.report(self.repo)["repos"][0]
        scan = runs_for(rep, "content-scan")
        self.assertEqual([(s["via"], s["entry"]) for s in scan], [("ci", "actions/content-scan")])

    def test_inputs_that_switch_a_check_off_are_honoured(self):
        rep = self.report(self.repo)["repos"][0]
        self.assertEqual(len(runs_for(rep, "ruff")), 1)          # on by default in validation
        self.assertEqual(runs_for(rep, "meta-lint"), [])         # meta-lint: false
        self.assertEqual(runs_for(rep, "plugin-manifest"), [])   # opt-in, default off

    def test_uses_from_another_repo_are_not_counted(self):
        rep = self.report(self.repo)["repos"][0]
        self.assertEqual(runs_for(rep, "gitleaks"), [])

    def test_precommit_hooks_from_this_library_only(self):
        rep = self.report(self.repo)["repos"][0]
        fg = runs_for(rep, "windows-footguns")
        self.assertEqual([(r["via"], r["ref"], r["mode"]) for r in fg], [("pre-commit", "v1", "enforce")])
        rd = runs_for(rep, "repo-docs")
        self.assertEqual([(r["via"], r["mode"]) for r in rd], [("pre-commit", "report")])  # manual stage
        self.assertEqual(runs_for(rep, "content-scan")[0]["via"], "ci")  # the other repo's hook ignored
        self.assertEqual(len(runs_for(rep, "content-scan")), 1)
        self.assertTrue(any("no-such-hook" in u for u in rep["unknown"]), rep["unknown"])

    def test_precommit_installed_is_reported(self):
        rep = self.report(self.repo)["repos"][0]
        self.assertFalse(rep["precommit_installed"])
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(parents=True)
        hook.write_text("#!/usr/bin/env bash\n# File generated by pre-commit\n", encoding="utf-8")
        rep = self.report(self.repo)["repos"][0]
        self.assertTrue(rep["precommit_installed"])

    def test_a_repo_with_nothing_reports_nothing(self):
        rep = self.report(self.empty)["repos"][0]
        self.assertEqual(rep["runs"], [])
        self.assertEqual(rep["unknown"], [])

    def test_several_repos_in_one_call(self):
        out = self.report(self.repo, self.empty)
        self.assertEqual([Path(r["repo"]).resolve() for r in out["repos"]],
                         [self.repo.resolve(), self.empty.resolve()])

    def test_this_library_counts_its_own_local_reusables(self):
        # gh-workflows dogfoods its governance reusables through local ./ refs.
        rep = self.report(REPO)["repos"][0]
        ran = {r["check"] for r in rep["runs"] if r["via"] == "ci"}
        self.assertLessEqual({"contributor-check", "windows-footguns", "repo-docs", "pr-title",
                              "doc-commands"}, ran)
        # The library's reusables run only when called; the `$/actions/...` steps inside
        # them are not runs of this repo, so they must not be counted a second time.
        self.assertEqual({(r["ref"], r["file"]) for r in rep["runs"] if r["check"] == "windows-footguns"},
                         {("local", ".github/workflows/pr-governance.yml")})
        self.assertEqual(runs_for(rep, "content-scan"), [])

    def test_self_repository_refs_count_only_in_the_library(self):
        # `$/` means "the repository this workflow file lives in", like `./`.
        wf = "on: push\njobs:\n  j:\n    runs-on: x\n    steps:\n      - uses: $/actions/content-scan\n"
        for is_library in (True, False):
            with self.subTest(is_library=is_library):
                root = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, root, ignore_errors=True)
                (root / ".github" / "workflows").mkdir(parents=True)
                (root / ".github" / "workflows" / "ci.yml").write_text(wf, encoding="utf-8")
                if is_library:
                    for marker in ("checks.yaml", ".pre-commit-hooks.yaml"):
                        (root / marker).write_text("", encoding="utf-8")
                runs = runs_for(self.report(root)["repos"][0], "content-scan")
                self.assertEqual([r["ref"] for r in runs], ["local"] if is_library else [])

    def test_text_output_names_the_checks(self):
        r = run(str(self.repo))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("osv", r.stdout)
        self.assertIn("enforce", r.stdout)
        self.assertIn("windows-footguns", r.stdout)

    def test_a_missing_path_is_an_error_not_an_empty_report(self):
        r = run(str(self.empty / "does-not-exist"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


LIB = "ExampleOrg/gh-workflows"
SECURITY = LIB + "/.github/workflows/reusable-security.yml" + "@v2"
SCAN = LIB + "/actions/content-scan" + "@v2"


class HowACallIsWritten(unittest.TestCase):
    """A check that is switched off, may be skipped, or cannot fail the job is not shown as enforced."""

    def report(self, files):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        for rel, content in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        r = run("--json", str(root))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["repos"][0]

    def modes(self, files):
        return [r["mode"] for r in self.report(files)["runs"]]

    def job(self, **extra):
        return self.modes({".github/workflows/ci.yml": {"on": "push", "jobs": {"j": {"uses": SECURITY, **extra}}}})

    def step(self, job=None, **extra):
        steps = [{"uses": SCAN, **extra}]
        return self.modes({".github/workflows/ci.yml": {
            "on": "push", "jobs": {"j": {"runs-on": "x", "steps": steps, **(job or {})}}}})

    def test_plain_calls_enforce(self):
        self.assertEqual(self.job(), ["enforce"])
        self.assertEqual(self.step(), ["enforce"])

    def test_a_literal_false_is_not_a_run(self):
        for value in (False, "false", "${{ false }}"):
            with self.subTest(value=value):
                self.assertEqual(self.job(**{"if": value}), [])
                self.assertEqual(self.step(**{"if": value}), [])
                self.assertEqual(self.step(job={"if": value}), [])

    def test_a_literal_true_changes_nothing(self):
        self.assertEqual(self.job(**{"if": "${{ true }}"}), ["enforce"])

    def test_an_if_expression_is_conditional(self):
        for value in ("${{ !github.event.repository.private }}", "github.ref == 'x'", "${{ a }} && ${{ false }}"):
            with self.subTest(value=value):
                self.assertEqual(self.job(**{"if": value}), ["conditional"])
                self.assertEqual(self.step(**{"if": value}), ["conditional"])

    def test_continue_on_error(self):
        self.assertEqual(self.step(**{"continue-on-error": True}), ["report"])
        self.assertEqual(self.step(job={"continue-on-error": True}), ["report"])
        self.assertEqual(self.step(**{"continue-on-error": "${{ matrix.soft }}"}), ["unknown"])
        self.assertEqual(self.step(**{"continue-on-error": False}), ["enforce"])

    def test_default_stages_apply_when_the_hook_sets_none(self):
        def config(hook):
            return {".pre-commit-config.yaml": {"default_stages": ["manual"], "repos": [
                {"repo": f"https://github.com/{LIB}", "rev": "v2", "hooks": [hook]}]}}
        self.assertEqual(self.modes(config({"id": "repo-docs"})), ["report"])
        self.assertEqual(self.modes(config({"id": "repo-docs", "stages": ["pre-commit"]})), ["enforce"])

    def test_the_library_name_is_matched_in_any_case(self):
        uses = SECURITY.replace("gh-workflows", "GH-Workflows")
        self.assertEqual(self.modes({".github/workflows/ci.yml": {"on": "push", "jobs": {"j": {"uses": uses}}}}),
                         ["enforce"])

    def test_a_check_inside_the_repos_own_composite_action_counts(self):
        files = {
            ".github/workflows/ci.yml": {"on": "push", "jobs": {"j": {"runs-on": "x", "steps": [
                {"uses": "./.github/actions/x"}]}}},
            ".github/actions/x/action.yml": {"runs": {"using": "composite", "steps": [
                {"uses": SCAN}, {"uses": "./.github/actions/x"}]}},  # refers to itself: must end
        }
        self.assertEqual(self.modes(files), ["enforce"])
        files[".github/workflows/ci.yml"]["jobs"]["j"]["steps"][0]["if"] = False
        self.assertEqual(self.modes(files), [])

    def test_a_workflow_that_only_runs_when_called_needs_a_caller(self):
        files = {".github/workflows/called.yml": {"on": {"workflow_call": {}}, "jobs": {"j": {"uses": SECURITY}}}}
        self.assertEqual(self.modes(files), [])
        files[".github/workflows/ci.yml"] = {"on": "push", "jobs": {"j": {"uses": "./.github/workflows/called.yml"}}}
        self.assertEqual(self.modes(files), ["enforce"])
        caller = files[".github/workflows/ci.yml"]["jobs"]["j"]
        caller["if"] = "github.ref == 'x'"
        self.assertEqual(self.modes(files), ["conditional"])
        caller["if"] = False
        self.assertEqual(self.modes(files), [])
        files[".github/workflows/called.yml"]["jobs"]["again"] = {"uses": "./.github/workflows/called.yml"}
        self.assertEqual(self.modes(files), [])  # calls itself: must end

    def test_a_malformed_workflow_does_not_lose_the_report(self):
        rep = self.report({
            ".github/workflows/bad.yml": {"on": "push", "jobs": {"j": {"steps": 3}}},
            ".github/workflows/ci.yml": {"on": "push", "jobs": {"j": {"uses": SECURITY}}},
        })
        self.assertEqual([r["check"] for r in rep["runs"]], ["gitleaks"])
        self.assertTrue(any("bad.yml" in u for u in rep["unknown"]), rep["unknown"])

    def test_a_malformed_pre_commit_config_does_not_lose_the_report(self):
        entry = {"repo": f"https://github.com/{LIB}", "rev": "v2"}
        for config in ({"repos": 3}, {"repos": [{**entry, "hooks": 3}]},
                       {"repos": [{**entry, "hooks": [{"id": "repo-docs", "stages": 3}]}]}):
            with self.subTest(config=config):
                rep = self.report({
                    ".pre-commit-config.yaml": config,
                    ".github/workflows/ci.yml": {"on": "push", "jobs": {"j": {"uses": SECURITY}}},
                })
                self.assertEqual([r["check"] for r in rep["runs"]], ["gitleaks"])
                self.assertTrue(any("pre-commit-config" in u for u in rep["unknown"]), rep["unknown"])


class Argv(unittest.TestCase):
    def test_help_has_no_side_effects(self):
        cwd = Path(tempfile.mkdtemp())
        try:
            env = dict(os.environ, HOME=str(cwd))
            r = subprocess.run([sys.executable, str(SCRIPT), "--help"], cwd=cwd, env=env,
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("usage", r.stdout.lower())
            self.assertEqual(list(cwd.iterdir()), [])
        finally:
            shutil.rmtree(cwd, ignore_errors=True)

    def test_unknown_arguments_are_refused(self):
        r = run("--no-such-flag", str(REPO))
        self.assertEqual(r.returncode, 2)

    def test_at_least_one_repo_is_required(self):
        r = run()
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
