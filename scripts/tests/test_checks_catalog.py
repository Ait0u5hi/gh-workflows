#!/usr/bin/env python3
"""Tests for the checks catalog (checks.yaml), its generated doc
(docs/checks.md) and its pre-commit entry point (.pre-commit-hooks.yaml).

Each test names one way the catalog can silently stop describing the repo:
a reusable workflow no catalog entry covers, a doc edited by hand or not
regenerated, a pre-commit hook id that disagrees with the catalog. Every
check that guards one of these has a synthetic red case here too, so a
green run means the check could have failed, not that it cannot.
"""
import copy
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "checks_catalog.py"

_spec = importlib.util.spec_from_file_location("checks_catalog", SCRIPT)
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)

# The checks that existed before the catalog did; the catalog is seeded with them.
SEEDED = {
    "windows-footguns", "content-scan", "contributor-check", "doc-commands",
    "repo-docs", "pr-title", "gitleaks", "osv", "codeql", "dependency-review",
    "spellcheck", "link-check",
}
# The script-backed checks that must be reachable from pre-commit.
SCRIPT_HOOKS = {"windows-footguns", "content-scan", "doc-commands", "repo-docs"}


def load():
    return cc.load_catalog(REPO / "checks.yaml")


def copy_repo():
    """A throwaway copy of the working tree (no .git), for red-case runs."""
    tmp = Path(tempfile.mkdtemp())
    dst = tmp / "repo"
    shutil.copytree(REPO, dst, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    return tmp, dst


class CatalogShape(unittest.TestCase):
    def test_catalog_validates(self):
        self.assertEqual(cc.validate(load(), REPO), [])

    def test_seeded_with_the_existing_checks(self):
        ids = {c["id"] for c in load()["checks"]}
        self.assertLessEqual(SEEDED, ids, f"missing seeded checks: {sorted(SEEDED - ids)}")

    def test_every_check_carries_the_required_fields(self):
        for check in load()["checks"]:
            with self.subTest(check=check.get("id")):
                for field in ("id", "refuses", "red_case", "entry_points", "mode"):
                    self.assertIn(field, check)
                self.assertIn(check["mode"], ("report", "enforce"))
                for ep in ("ci", "pre_commit_id", "script"):
                    self.assertIn(ep, check["entry_points"])
                self.assertTrue(str(check["red_case"]).strip())
                self.assertNotIn("\n", str(check["refuses"]).strip(), "refuses must be one line")

    def test_validate_refuses_a_missing_field(self):
        cat = copy.deepcopy(load())
        del cat["checks"][0]["refuses"]
        errs = cc.validate(cat, REPO)
        self.assertTrue(any("refuses" in e for e in errs), errs)

    def test_validate_refuses_a_bad_mode(self):
        cat = copy.deepcopy(load())
        cat["checks"][0]["mode"] = "sometimes"
        errs = cc.validate(cat, REPO)
        self.assertTrue(any("mode" in e for e in errs), errs)

    def test_validate_refuses_a_duplicate_id(self):
        cat = copy.deepcopy(load())
        cat["checks"].append(copy.deepcopy(cat["checks"][0]))
        errs = cc.validate(cat, REPO)
        self.assertTrue(any("duplicate" in e for e in errs), errs)

    def test_validate_refuses_an_entry_point_that_does_not_exist(self):
        cat = copy.deepcopy(load())
        cat["checks"][0]["entry_points"]["ci"] = [".github/workflows/reusable-nope.yml"]
        errs = cc.validate(cat, REPO)
        self.assertTrue(any("reusable-nope.yml" in e for e in errs), errs)


    def _changed(self, cid, change):
        cat = copy.deepcopy(load())
        change(next(c for c in cat["checks"] if c["id"] == cid))
        return cc.validate(cat, REPO)

    def test_validate_refuses_a_mode_its_enforce_input_contradicts(self):
        errs = self._changed("osv", lambda c: c.update(mode="enforce"))
        self.assertTrue(any("fail-on-vuln" in e for e in errs), errs)

    def test_validate_refuses_an_enforce_input_the_workflow_does_not_have(self):
        errs = self._changed("osv", lambda c: c.update(enforce_input="no-such-input"))
        self.assertTrue(any("no-such-input" in e for e in errs), errs)

    def test_validate_refuses_an_enabling_input_the_workflow_does_not_have(self):
        errs = self._changed("ruff", lambda c: c["entry_points"]["ci"][0].update(enabled_by="no-such-input"))
        self.assertTrue(any("no-such-input" in e for e in errs), errs)

    def test_validate_refuses_a_wrong_enabled_default(self):
        errs = self._changed("ruff", lambda c: c["entry_points"]["ci"][0].update(enabled_default=False))
        self.assertTrue(any("run-ruff" in e for e in errs), errs)


class ReusableCoverage(unittest.TestCase):
    def test_every_reusable_maps_to_a_catalog_id(self):
        self.assertEqual(cc.uncovered_reusables(load(), REPO), [])

    def test_an_uncovered_reusable_is_reported(self):
        tmp, root = copy_repo()
        try:
            (root / ".github" / "workflows" / "reusable-brand-new.yml").write_text(
                "on: {workflow_call: {}}\n", encoding="utf-8")
            self.assertEqual(cc.uncovered_reusables(load(), root), ["reusable-brand-new.yml"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class DocDrift(unittest.TestCase):
    def test_committed_doc_matches_a_fresh_render(self):
        committed = (REPO / "docs" / "checks.md").read_text(encoding="utf-8")
        self.assertEqual(committed, cc.render(load()),
                         "docs/checks.md is stale: run python3 scripts/checks_catalog.py render")

    def _check(self, root):
        return subprocess.run(
            [sys.executable, str(root / "scripts" / "checks_catalog.py"), "check", "--root", str(root)],
            capture_output=True, text=True, timeout=60)

    def test_check_command_is_green_on_this_tree_and_red_on_a_stale_doc(self):
        tmp, root = copy_repo()
        try:
            r = self._check(root)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            doc = root / "docs" / "checks.md"
            doc.write_text(doc.read_text(encoding="utf-8") + "\nhand edit\n", encoding="utf-8")
            r = self._check(root)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("docs/checks.md", r.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_check_command_is_red_on_an_uncovered_reusable(self):
        tmp, root = copy_repo()
        try:
            (root / ".github" / "workflows" / "reusable-brand-new.yml").write_text(
                "on: {workflow_call: {}}\n", encoding="utf-8")
            r = self._check(root)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("reusable-brand-new.yml", r.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_doc_states_the_rollout_and_entry_point_rules(self):
        doc = (REPO / "docs" / "checks.md").read_text(encoding="utf-8").lower()
        self.assertIn("report-only first", doc)
        self.assertIn("false positive", doc)
        self.assertIn("one implementation", doc)
        self.assertIn("three entry points", doc)

    def test_doc_lists_every_check(self):
        doc = (REPO / "docs" / "checks.md").read_text(encoding="utf-8")
        for check in load()["checks"]:
            self.assertIn(f"`{check['id']}`", doc)


class PreCommitAgreement(unittest.TestCase):
    def setUp(self):
        self.hooks = cc.load_hooks(REPO)

    def test_script_backed_checks_are_exposed_under_the_catalog_id(self):
        by_id = {c["id"]: c for c in load()["checks"]}
        for cid in SCRIPT_HOOKS:
            with self.subTest(check=cid):
                hook_id = by_id[cid]["entry_points"]["pre_commit_id"]
                self.assertTrue(hook_id, f"{cid} has no pre_commit_id")
                self.assertIn(hook_id, self.hooks)

    def test_hooks_and_catalog_agree(self):
        self.assertEqual(cc.hook_disagreements(load(), self.hooks), [])

    def test_a_catalog_id_missing_from_the_hooks_file_is_reported(self):
        cat = copy.deepcopy(load())
        cat["checks"][0]["entry_points"]["pre_commit_id"] = "not-a-hook"
        errs = cc.hook_disagreements(cat, self.hooks)
        self.assertTrue(any("not-a-hook" in e for e in errs), errs)

    def test_a_hook_the_catalog_does_not_name_is_reported(self):
        hooks = dict(self.hooks)
        hooks["stray-hook"] = {"id": "stray-hook", "entry": "scripts/stray.py"}
        errs = cc.hook_disagreements(load(), hooks)
        self.assertTrue(any("stray-hook" in e for e in errs), errs)

    def test_each_hook_runs_the_catalog_script(self):
        # One implementation: the hook must invoke the same script the catalog names,
        # not a copy or a re-implementation.
        for check in load()["checks"]:
            hook_id = check["entry_points"]["pre_commit_id"]
            if not hook_id:
                continue
            with self.subTest(check=check["id"]):
                script = check["entry_points"]["script"]
                self.assertTrue(script)
                self.assertIn(Path(script).name, self.hooks[hook_id]["entry"])

    def test_hook_entry_executables_are_executable(self):
        # pre-commit's script language runs entry[0] directly; without the x bit it fails.
        for hook in self.hooks.values():
            with self.subTest(hook=hook["id"]):
                exe = REPO / hook["entry"].split()[0]
                self.assertTrue(exe.is_file(), exe)
                self.assertTrue(exe.stat().st_mode & 0o111, f"{exe} is not executable")


class AdditiveOnly(unittest.TestCase):
    """The catalog layer is additive: no reusable, action or template that the
    pinned callers resolve may depend on it, so adding it cannot change what
    those callers run."""

    NEW = ("checks.yaml", "checks_catalog", "checks_matrix", ".pre-commit-hooks", "docs/checks.md")

    def test_no_caller_facing_file_references_the_catalog_layer(self):
        hits = []
        for top in (".github", "actions", "templates"):
            for p in sorted((REPO / top).rglob("*")):
                if not p.is_file():
                    continue
                text = p.read_text(encoding="utf-8", errors="replace")
                hits += [f"{p.relative_to(REPO)}: {n}" for n in self.NEW if n in text]
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
