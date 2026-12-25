#!/usr/bin/env python3
"""Tests for `push-check.py ci`, for the action that runs it and for the workflows that call the action.

A test writes a GitHub event for real commits of its own repository. gitleaks is the stand-in of test_push_check.
"""
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

import yaml

spec = importlib.util.spec_from_file_location("push_check_tests", Path(__file__).with_name("test_push_check.py"))
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
NAME, KEY, OWNER = t.NAME, t.KEY, t.OWNER
REPO = t.SCRIPTS.parent
ZERO = "0" * 40


class Scan(t.Case):
    def setUp(self):
        super().setUp()
        self.env.update(GITHUB_REPOSITORY="O/public", PRIVATE_NAMES=f"# machines\n{NAME}\n", GITHUB_EVENT_PATH=str(self.tmp / "event"))
        self.base = self.head()

    def head(self):
        return self.git(self.work, "rev-parse", "HEAD")

    def pr(self, title="Add a file", body=None, ref="topic", repo="o/public"):
        return {"action": "opened", "pull_request": {
            "title": title, "body": body, "base": {"sha": self.base, "ref": "main"},
            "head": {"sha": self.head(), "ref": ref, "repo": repo and {"full_name": repo}}}}

    def push_event(self, before=None, after=None, ref="refs/heads/main"):
        return {"before": before or self.base, "after": after or self.head(), "ref": ref}

    def scan(self, event, *args):
        Path(self.env["GITHUB_EVENT_PATH"]).write_text(json.dumps(event), encoding="utf-8")
        r = self.run_(sys.executable, "-I", t.SCRIPTS / "push-check.py", "ci", "--gitleaks", self.gitleaks, *args, cwd=self.work)
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn(NAME, (r.stdout + r.stderr).lower())
        self.assertNotIn(KEY, r.stdout + r.stderr)
        return r

    def red(self, rule, event, *args):
        r = self.scan(event, *args)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(rule, "\n".join(ln for ln in r.stdout.splitlines() if ln.startswith("FAIL ")))
        return r.stdout

    def green(self, event, *args):
        r = self.scan(event, *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("FAIL", r.stdout)
        return r.stdout

    def test_a_clean_pull_request_and_push(self):
        self.commit(self.work, {"a.md": "fine\n"}, "Add")
        self.commit(self.work, {"a.md": "fine too\n"}, "Edit")
        for event in (self.pr(body="Why."), self.pr(), self.push_event()):
            self.assertIn("public-scan: 0 to fix, 0 to look at, in 2 commit(s) (1 private names)", self.green(event))

    def test_a_private_name_or_a_secret_in_a_commit(self):
        for files, message, rule in (({"a.md": f"on {NAME}\n"}, "Add", "a.md:1: [name]"),
                                     ({"a.md": "x\n"}, f"On {NAME}", "[commit name]"),
                                     ({f"{NAME}.md": "x\n"}, "Add", "(a file path): [name]"),
                                     ({"a.md": f"x\nkey {KEY}\n"}, "Add", "a.md:2: [secret]"),
                                     ({"a.md": "x\n"}, f"Key {KEY}", "message:1: [secret]")):
            self.commit(self.work, files, message)
            self.commit(self.work, {"a.md": "fine\n"}, "Later")  # the tip is not all that is read
            self.red(rule, self.pr())
            self.red(rule, self.push_event())
            self.git(self.work, "reset", "-q", "--hard", self.base)

    def test_a_private_name_or_a_secret_around_the_commits(self):
        self.commit(self.work, {"a.md": "fine\n"}, "Add")
        self.red("(a branch or tag name): [name]", self.pr(ref=f"fix/{NAME}-start"))
        self.red("(a branch or tag name): [name]", self.push_event(ref=f"refs/heads/{NAME}"))
        self.red("the pull request's title, line 1: [name]", self.pr(title=f"Fix {NAME}"))
        self.red("the pull request's body, line 3: [name]", self.pr(body=f"Why\n\non {NAME}"))
        self.red("the pull request's title:1: [secret]", self.pr(title=f"Use {KEY}"))
        self.red("the pull request's body:2: [secret]", self.pr(body=f"Why\n{KEY}"))

    def test_other_rules_are_printed_and_fail_a_strict_run(self):
        self.commit(self.work, {"app/[name]/a.md": f"By {OWNER}.\n"}, "Add")
        for event in (self.pr(body=f"By {OWNER}."), self.push_event()):
            out = self.green(event)
            self.assertIn("note ", out)
            self.assertIn("app/[name]/a.md:1: [phrase]", out)
            self.red("[phrase]", event, "--strict")
        self.assertIn("note the pull request's body, line 1: [phrase]", self.green(self.pr(body=f"By {OWNER}.")))

    def test_an_internal_document_fails_without_strict(self):
        self.commit(self.work, {"docs/decisions.md": "# Log\n"}, "Add")
        self.red("docs/decisions.md: [internal-doc]", self.pr())
        self.red("docs/decisions.md: [internal-doc]", self.push_event())
        self.git(self.work, "reset", "-q", "--hard", self.base)
        self.commit(self.work, {"docs/decisions.md": "<!-- visibility: public -->\n# Log\n"}, "Add")
        self.green(self.pr())

    def test_what_the_base_has_does_not_fail(self):
        self.commit(self.work, {"old.md": f"on {NAME} {KEY}\n" + "line\n" * 40}, f"On {NAME}")
        self.base = self.head()
        self.commit(self.work, {"old.md": f"on {NAME} {KEY}\n" + "line\n" * 41}, "Edit")
        self.green(self.pr())
        self.green(self.push_event())
        # Everything is new to a new branch, after a forced push whose old commits are gone, and by hand.
        for event in (self.push_event(before=ZERO), self.push_event(before="1" * 40), {"inputs": None}):
            self.assertIn("in 3 commit(s)", self.red("[secret]", event))

    def test_the_list_of_allowed_files_can_only_add_findings(self):
        self.commit(self.work, {".github/public-text-files.txt": "*.md\n.github/*\n", "a.txt": "x\n"}, "Add")
        self.assertIn("a.txt: [file]", self.green(self.pr()))
        self.red("a.txt: [file]", self.pr(), "--strict")
        self.commit(self.work, {"b.md": f"on {NAME} {KEY}\n"}, "Add")
        out = self.red("b.md:1: [name]", self.pr())
        self.assertIn("b.md:1: [secret]", out)

    def test_a_base_that_moved_on(self):
        self.git(self.work, "checkout", "-q", "-b", "topic")
        self.commit(self.work, {"a.md": "fine\n"}, "Add")
        topic = self.pr()
        self.git(self.work, "checkout", "-q", "main")
        self.commit(self.work, {"b.md": f"on {NAME}\n"}, "Published")
        topic["pull_request"]["base"]["sha"] = self.head()
        self.assertIn("in 1 commit(s)", self.green(topic))

    def test_a_deletion_and_an_edited_title(self):
        self.green(self.push_event(after=ZERO))
        self.green(self.pr())  # no commit of its own
        self.red("title", self.pr(title=f"Fix {NAME}"))

    def test_no_names(self):
        for value in ("", " \n"):
            self.env["PRIVATE_NAMES"] = value
            for event in (self.pr(), self.push_event(), {}):
                self.assertIn("the secret PRIVATE_NAMES", self.red("could not run", event))
        self.env["PRIVATE_NAMES"] = "# only a comment\n"
        self.red("could not run", self.pr())
        self.env["PRIVATE_NAMES"] = "none\n"  # a clone's word for "no list" is no list of names for a scan
        for event in (self.pr(), self.push_event()):
            self.red("could not run", event)

    def test_a_fork(self):
        self.env["PRIVATE_NAMES"] = ""
        self.commit(self.work, {"a.md": "x\n"}, "Add")
        for repo in ("someone/public", None):  # None: the fork was deleted
            out = self.green(self.pr(repo=repo))
            self.assertIn("::warning::", out)
            self.assertIn("(no private names)", out)
        self.commit(self.work, {"a.md": f"key {KEY}\n"}, "Edit")
        self.red("[secret]", self.pr(repo="someone/public"))

    def test_a_check_that_cannot_run_fails(self):
        pr = self.pr()
        pr["pull_request"]["base"]["sha"] = "1" * 40
        self.assertIn("fetch-depth: 0", self.red("could not run", pr))
        self.program(self.gitleaks, f"#!/bin/sh\necho ERR /srv/{NAME}/x >&2\n")
        r = self.scan(self.pr())  # which sees to it that the name is not printed
        self.assertEqual(r.returncode, 1)
        self.assertIn("is not shown", r.stdout)
        self.assertIn("nothing was checked", r.stdout)
        self.assertNotIn("public already", r.stdout)
        self.program(self.gitleaks, "#!/bin/sh\nexit 0\n")
        self.red("did not find the example", self.pr())
        self.gitleaks.unlink()
        self.red("could not run", self.pr())
        del self.env["GITHUB_EVENT_PATH"]
        r = self.run_(sys.executable, t.SCRIPTS / "push-check.py", "ci", cwd=self.work)
        self.assertEqual(r.returncode, 1)

    def test_nothing_of_the_pull_request_is_read_as_a_workflow_command(self):
        self.commit(self.work, {"::error::x ##[error]y.md": f"By {OWNER}.\n", "a\n::set-env name=A::b": f"By {OWNER}.\n"}, "Add")
        lines = self.green(self.pr(title="::warning::x", body=f"a\n::error::By {OWNER}")).splitlines()
        stop = next(n for n, ln in enumerate(lines) if ln.startswith("::stop-commands::"))
        go = lines.index(f"::{lines[stop].split('::')[2]}::")
        self.assertGreaterEqual(len(lines[stop].split("::")[2]), 32)
        self.assertTrue([ln for ln in lines[stop:go] if "::error::x" in ln])
        for line in lines[:stop] + lines[go + 1:]:
            self.assertFalse("error" in line or "set-env" in line, line)

    def test_the_action(self):
        action = yaml.safe_load((REPO / "actions/public-scan/action.yml").read_text(encoding="utf-8"))
        step, = action["runs"]["steps"]
        self.assertNotIn("${{", step["run"])
        # The checked-out repository brings modules the script imports; none of them may run.
        self.commit(self.work, {f"{m}.py": "raise SystemExit('imported')\n" for m in ("json", "argparse", "secrets")}, "Add")
        self.env.update(GITHUB_ACTION_PATH=str(REPO / "actions/public-scan"), STRICT="maybe", https_proxy="http://127.0.0.1:9")
        Path(self.env["GITHUB_EVENT_PATH"]).write_text(json.dumps(self.pr()), encoding="utf-8")
        r = self.run_("bash", "-c", step["run"], cwd=self.work)
        self.assertIn("strict must be", r.stdout)
        for strict in ("true", "false"):
            self.env["STRICT"] = strict
            r = self.run_("bash", "-c", step["run"], cwd=self.work)
            # It gets as far as the download of gitleaks, which this test does not allow.
            self.assertEqual(r.returncode, 1)
            self.assertIn("public-scan: 1 to fix, 0 to look at, in 1 commit(s) (1 private names)", r.stdout, r.stderr)

    def test_the_callers_have_the_same_triggers(self):
        own, template = (yaml.safe_load((REPO / p).read_text(encoding="utf-8"))
                         for p in (".github/workflows/public-scan.yml", "templates/public-scan.yml"))
        self.assertIn("edited", own[True]["pull_request"]["types"])
        # GitHub drops a waiting run when a newer one joins its group, and no later run reads that push.
        self.assertEqual(own["concurrency"]["group"], "public-scan-${{ github.event.pull_request.number || github.run_id }}")
        for key in (True, "permissions", "concurrency"):
            self.assertEqual(own[key], template[key])
        for w in (own, template):
            self.assertEqual(w["jobs"]["public-scan"]["secrets"], {"private-names": "${{ secrets.PRIVATE_NAMES }}"})


class Leftovers(t.Case):
    def test_a_secret_in_a_folder_named_like_a_file_type(self):
        self.passes()
        self.commit(self.work, {f"{d}/a.py": f"key {KEY}\n" for d in ("api.v2", "x.bin", "y.SVG", "a/z.pdf/b", "go.mod", "go.sum", "go.work", "gradle.lockfile")}, "Add")
        self.assertEqual(self.refused("api.v2/a.py:1: [secret]").count("[secret]"), 8)

    def test_no_temporary_folder_stays(self):
        self.env["TMPDIR"] = str(self.tmp / "temporary")
        os.mkdir(self.env["TMPDIR"])
        started = self.tmp / "started"
        self.program(self.gitleaks, f"#!/bin/sh\ntouch {started}\nexec sleep 60\n")
        version = next((self.dest / "versions").iterdir())
        line = f"refs/heads/main {self.git(self.work, 'rev-parse', 'HEAD')} refs/heads/main {ZERO}\n"
        for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):  # windows-footgun: ok
            p = subprocess.Popen([sys.executable, str(version / "push-check.py"), "hook", "x", self.url()], cwd=self.work,
                                 env=self.env, stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 # nohup and background shells hand down ignored signals
                                 preexec_fn=lambda s=s: signal.signal(s, signal.SIG_DFL))
            p.stdin.write(line)
            p.stdin.close()
            for _ in range(600):
                if started.exists():
                    break
                time.sleep(0.05)
            self.assertEqual(len(os.listdir(self.env["TMPDIR"])), 1)
            p.send_signal(s)
            self.assertNotEqual(p.wait(30), 0)
            self.assertNotIn("Traceback", p.stderr.read())
            p.stderr.close()
            self.assertEqual(os.listdir(self.env["TMPDIR"]), [])
            started.unlink()


if __name__ == "__main__":
    unittest.main()
