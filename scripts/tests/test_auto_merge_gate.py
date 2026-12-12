#!/usr/bin/env python3
"""Tests for auto-merge-gate.py. Each case changes one fact of a pull request that
would merge, and must hold it back (or make it wait) for the gate it names."""
import copy
import importlib.util
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "amg", Path(__file__).resolve().parents[1] / "auto-merge-gate.py")
amg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(amg)

REPO = "owner/repo"
SHA = "a" * 40
CFG = {
    "repo": REPO, "default_branch": "main", "max_files": 5, "max_lines": 100,
    "prefixes": ["claude/"], "protected": amg.DEFAULT_PROTECTED,
    "required": [], "self_checks": {"auto-merge / auto-merge", "auto-merge"},
}
PR = {
    "number": 7, "draft": False, "labels": [], "mergeable": True,
    "changed_files": 1, "additions": 10, "deletions": 2,
    "head": {"ref": "claude/fix-typo", "sha": SHA, "repo": {"full_name": REPO}},
    "base": {"ref": "main"},
}
FILES = [{"filename": "docs/guide.md"}]
RUNS = [{"name": "ci", "status": "completed", "conclusion": "success"},
        {"name": "public-scan / public-scan", "status": "completed", "conclusion": "success"}]
STATUS = {"total_count": 0, "state": "pending"}


def run(pr=None, files=None, runs=None, status=None, cfg=None):
    return amg.decide(pr or PR, FILES if files is None else files, RUNS if runs is None else runs,
                      status or STATUS, cfg or CFG)


def changed(**kw):
    pr = copy.deepcopy(PR)
    for k, v in kw.items():
        pr[k] = v
    return pr


class Decide(unittest.TestCase):
    def test_default_prefixes_leave_fleet_branches_to_their_own_gate(self):
        cfg = amg.config_from_env({"GITHUB_REPOSITORY": REPO, "HEAD_SHA": SHA})
        self.assertEqual(cfg["prefixes"], ["claude/"])
        pr = copy.deepcopy(PR); pr["head"]["ref"] = "fleet/0123abcd"
        self.assertHeld(run(pr=pr, cfg=dict(CFG, prefixes=cfg["prefixes"])), "agent_branch")

    def test_small_green_agent_pr_merges(self):
        self.assertEqual(run(), ("merge", []))

    def assertHeld(self, result, gate, verdict="hold"):
        self.assertEqual(result[0], verdict, result)
        self.assertTrue(any(r.startswith(gate) for r in result[1]), result)

    def test_fork_is_held(self):
        pr = copy.deepcopy(PR); pr["head"]["repo"] = {"full_name": "someone/repo"}
        self.assertHeld(run(pr=pr), "same_repo")
        pr["head"]["repo"] = None
        self.assertHeld(run(pr=pr), "same_repo")

    def test_other_base_is_held(self):
        self.assertHeld(run(pr=changed(base={"ref": "release"})), "base_default")

    def test_draft_is_held(self):
        self.assertHeld(run(pr=changed(draft=True)), "not_draft")

    def test_non_agent_branch_is_held(self):
        pr = copy.deepcopy(PR); pr["head"]["ref"] = "feature/x"
        self.assertHeld(run(pr=pr), "agent_branch")
        pr["head"]["ref"] = "xclaude/x"
        self.assertHeld(run(pr=pr), "agent_branch")

    def test_opt_out_label_is_held(self):
        self.assertHeld(run(pr=changed(labels=[{"name": "no-auto-merge"}])), "no_opt_out")

    def test_caps(self):
        self.assertEqual(run(pr=changed(changed_files=5), files=FILES * 5)[0], "merge")
        self.assertHeld(run(pr=changed(changed_files=6), files=FILES * 6), "files_cap")
        self.assertEqual(run(pr=changed(additions=60, deletions=40))[0], "merge")
        self.assertHeld(run(pr=changed(additions=60, deletions=41)), "lines_cap")

    def test_incomplete_file_list_is_held(self):
        self.assertHeld(run(pr=changed(changed_files=2)), "protected_path")

    def test_protected_paths_are_held(self):
        for path in [".github/workflows/ci.yml", ".github/dependabot.yml", "src/auth/login.py",
                     "lib/crypto/aes.rs", "config/client_secret.json", "requirements-dev.txt",
                     "package.json", "web/package-lock.json", "Cargo.toml", "Cargo.lock",
                     "go.mod", "go.sum", "pyproject.toml", "uv.lock", "Makefile",
                     "actions/x/action.yml", "CODEOWNERS", ".env.local", "LICENSE",
                     "Dockerfile", "certs/server.PEM"]:
            with self.subTest(path=path):
                self.assertHeld(run(files=[{"filename": path}]), "protected_path")

    def test_rename_out_of_a_protected_path_is_held(self):
        files = [{"filename": "docs/old-ci.yml", "previous_filename": ".github/workflows/ci.yml"}]
        self.assertHeld(run(files=files), "protected_path")

    def test_extra_protected_pattern(self):
        cfg = dict(CFG, protected=amg.DEFAULT_PROTECTED + ["scripts/push-check.py"])
        self.assertHeld(run(files=[{"filename": "scripts/push-check.py"}], cfg=cfg), "protected_path")

    def test_unprotected_paths_merge(self):
        for path in ["README.md", "src/app/main.py", "docs/authoring.md", "tests/test_x.py"]:
            with self.subTest(path=path):
                self.assertEqual(run(files=[{"filename": path}])[0], "merge")

    def test_failed_check_is_held(self):
        for c in ["failure", "cancelled", "timed_out", "action_required", "stale", None]:
            with self.subTest(conclusion=c):
                runs = RUNS + [{"name": "lint", "status": "completed", "conclusion": c}]
                self.assertHeld(run(runs=runs), "checks")

    def test_running_check_waits(self):
        runs = RUNS + [{"name": "lint", "status": "in_progress", "conclusion": None}]
        self.assertHeld(run(runs=runs), "checks", verdict="wait")

    def test_no_check_waits(self):
        self.assertHeld(run(runs=[]), "checks", verdict="wait")
        only_self = [{"name": "auto-merge / auto-merge", "status": "completed", "conclusion": "success"}]
        self.assertHeld(run(runs=only_self), "checks", verdict="wait")

    def test_required_check_missing_waits(self):
        cfg = dict(CFG, required=["secrets"])
        self.assertHeld(run(cfg=cfg), "checks", verdict="wait")
        runs = RUNS + [{"name": "secrets", "status": "completed", "conclusion": "success"}]
        self.assertEqual(run(runs=runs, cfg=cfg)[0], "merge")

    def test_commit_status(self):
        self.assertHeld(run(status={"total_count": 1, "state": "pending"}), "checks", verdict="wait")
        self.assertHeld(run(status={"total_count": 1, "state": "failure"}), "checks")
        self.assertEqual(run(status={"total_count": 1, "state": "success"})[0], "merge")

    def test_not_mergeable_waits(self):
        for m in [None, False]:
            self.assertHeld(run(pr=changed(mergeable=m)), "mergeable", verdict="wait")


class Config(unittest.TestCase):
    ENV = {"GITHUB_REPOSITORY": REPO, "HEAD_SHA": SHA, "GITHUB_TOKEN": "x"}

    def test_defaults_match_fleet_housekeeping_caps(self):
        cfg = amg.config_from_env(self.ENV)
        self.assertEqual((cfg["max_files"], cfg["max_lines"]), (5, 100))
        self.assertEqual(cfg["method"], "merge")

    def test_bad_values_refuse(self):
        for extra in [{"MERGE_METHOD": "force"}, {"HEAD_SHA": "main"}, {"HEAD_SHA": "a" * 41}, {"HEAD_SHA": "A" * 40},
                      {"MAX_FILES": "x"}, {"MAX_LINES": "0"}, {"BRANCH_PREFIXES": " "}]:
            with self.subTest(extra=extra):
                self.assertIsNone(amg.config_from_env({**self.ENV, **extra}))

    def test_sha256_repository_commit_is_valid(self):
        # A repository in git's SHA-256 object format names its commits with 64 hex digits.
        cfg = amg.config_from_env({**self.ENV, "HEAD_SHA": "b" * 64})
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg["head_sha"], "b" * 64)

    def test_kill_switch_merges_nothing(self):
        self.assertEqual(amg.main({**self.ENV, "AUTO_MERGE_DISABLED": "true"}), 0)


class Glob(unittest.TestCase):
    def test_double_star_matches_any_depth_and_top(self):
        rx = amg.glob_to_regex("**/auth/**")
        self.assertTrue(rx.match("auth/x.py"))
        self.assertTrue(rx.match("a/b/auth/x.py"))
        self.assertFalse(rx.match("a/authors/x.py"))

    def test_single_star_stays_in_one_part(self):
        self.assertFalse(amg.glob_to_regex("*.lock").match("a/b.lock"))
        self.assertTrue(amg.glob_to_regex("**/*.lock").match("a/b.lock"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
