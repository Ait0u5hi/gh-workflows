#!/usr/bin/env python3
"""Tests for scripts/push-check.py: real pushes through the installed hooks.

Each test has its own home folder, with the check installed there. `gh` is a stand-in that answers for made-up
repositories, the ssh transport leads to a bare repository in the test's folder, and gitleaks is a stand-in
that reads what the real one reads (`git log -p <log-opts>`, or standard input) and looks for one planted key.
A refused push is shown to leave the target unchanged and to name its rule; each kind has a clean push beside it.
"""
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("push_check", SCRIPTS / "push-check.py")
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)

OWNER = "the " + "owner"
AT = "@"  # kept apart, so that no line here reads as an address
KEY = "PLANTED" + "SECRETKEY"
NAME = "zanzibox"
REPOS = {"o/public": {"private": False}, "o/private": {"private": True, "topics": []},
         "o/bound": {"private": True, "topics": ["public-bound"]}}

GH = """#!{python}
import json, sys
repos = json.loads({repos!r})
name = sys.argv[2].removeprefix("repos/")
if sys.argv[1] != "api" or name not in repos:
    sys.exit("HTTP 404")
print(json.dumps(repos[name]))
"""
SSH = """#!{python}
import shlex, subprocess, sys
program, path = shlex.split(sys.argv[-1])
name = path.strip("/").removesuffix(".git").replace("/", "-")
sys.exit(subprocess.run([program, {remotes!r} + "/" + name + ".git"]).returncode)
"""
GITLEAKS = """#!{python}
import subprocess, sys
if sys.argv[1] == "git":
    opts = sys.argv[sys.argv.index("--log-opts") + 1].split()
    p = subprocess.run(["git", "log", "-p", "-U0", *opts], capture_output=True, encoding="utf-8", errors="replace")
    if p.returncode:
        print("ERR " + p.stderr, file=sys.stderr)
        sys.exit(1)
    text = p.stdout
else:
    text = sys.stdin.read()
if {key!r} in text:
    who = subprocess.run(["git", "log", "-1", "--format=File: %s%nAuthor: %an%nEmail: %ae"], capture_output=True, encoding="utf-8")
    print("Finding: REDACTED\\n" + who.stdout)
    sys.exit(int(sys.argv[sys.argv.index("--exit-code") + 1]))
"""


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, self.bin, self.remotes = self.tmp / "home", self.tmp / "bin", self.tmp / "remotes"
        for d in (self.home, self.bin, self.remotes):
            d.mkdir()
        self.program(self.bin / "gh", GH, repos=json.dumps(REPOS))
        self.program(self.bin / "ssh", SSH, remotes=str(self.remotes))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "XDG_", "GITLEAKS_"))}
        self.env.update(HOME=str(self.home), PATH=f"{self.bin}{os.pathsep}{self.env['PATH']}",
                        GIT_SSH_COMMAND=shlex.quote(str(self.bin / "ssh")), GIT_CONFIG_NOSYSTEM="1")
        self.git(self.home, "config", "--global", "user.name", "t")
        self.git(self.home, "config", "--global", "user.email", "t@example.invalid")
        self.git(self.home, "config", "--global", "init.defaultBranch", "main")
        self.dest = self.home / ".local" / "share" / "push-check"
        self.source = self.tmp / "source"
        self.source.mkdir()
        for name in pc.FILES:
            shutil.copy(SCRIPTS / name, self.source / name)
        self.git(self.source, "init", "-q")
        self.commit(self.source, {}, "The check")
        self.program(self.dest / "bin" / f"gitleaks-{pc.GITLEAKS_VERSION}", GITLEAKS, key=KEY)
        self.names = self.tmp / "names"
        self.names.write_text(f"# machines\n{NAME}\n", encoding="utf-8")
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.work = self.clone("work")

    def program(self, path, text, **values):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.format(python=sys.executable, **values), encoding="utf-8")
        path.chmod(0o755)

    def run_(self, *cmd, cwd=None):
        return subprocess.run([str(c) for c in cmd], cwd=cwd or self.home, env=self.env, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=120)

    def git(self, repo, *args):
        r = self.run_("git", "-C", repo, *args)
        self.assertEqual(r.returncode, 0, f"git {args}: {r.stdout}{r.stderr}")
        return r.stdout.strip()

    def install(self, *args):
        return self.run_(sys.executable, self.source / "push-check.py", "install", "--names", self.names, *args)

    def status(self, *folders):
        return self.run_(sys.executable, self.source / "push-check.py", "status", *folders)

    def clone(self, name):
        repo = self.tmp / name
        self.git(self.home, "init", "-q", repo)
        self.commit(repo, {"README.md": "# demo\n"}, "Start")
        return repo

    def commit(self, repo, files, message):
        for rel, text in files.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", message)

    def url(self, repo="o/public"):
        bare = self.remotes / (repo.replace("/", "-") + ".git")
        if not bare.exists():
            self.git(self.home, "init", "-q", "--bare", bare)
        return f"ssh://git{AT}github.com/{repo}.git"

    def refs(self, repo="o/public"):
        return self.git(self.remotes / (repo.replace("/", "-") + ".git"), "for-each-ref")

    def push(self, *refs, repo="o/public", work=None):
        return self.run_("git", "-C", work or self.work, "push", "-q", self.url(repo), *(refs or ["main"]))

    def passes(self, *refs, **kw):
        r = self.push(*refs, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)

    def refused(self, rule, *refs, repo="o/public", **kw):
        self.url(repo)
        before = self.refs(repo)
        r = self.push(*refs, repo=repo, **kw)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("push-check: refused", r.stderr)
        self.assertIn(rule, r.stderr)
        self.assertNotIn(NAME, r.stderr.lower())
        self.assertEqual(self.refs(repo), before)
        return r.stderr


class WhichPushesAreChecked(Case):
    def test_public(self):
        self.passes()
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add")
        self.refused("a.md:1: [phrase]")

    def test_a_private_repository_marked_public_bound(self):
        self.passes(repo="o/bound")
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add")
        self.assertIn("public-bound", self.refused("[phrase]", repo="o/bound"))

    def test_another_private_repository_is_not(self):
        self.commit(self.work, {"a.md": f"By {OWNER} on {NAME}, {KEY}.\n"}, "Add")
        self.passes(repo="o/private")

    def test_a_target_github_does_not_answer_for(self):
        self.passes(repo="o/elsewhere")
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add")
        self.assertIn("could not ask GitHub", self.refused("[phrase]", repo="o/elsewhere"))

    def test_a_folder_on_this_machine_is_not(self):
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add")
        self.url("x/local")
        bare = self.remotes / "x-local.git"
        for n, url in enumerate((str(bare), f"file://{bare}", os.path.relpath(bare, self.work))):
            r = self.run_("git", "-C", self.work, "push", "-q", url, f"main:b{n}")
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_addresses(self):
        for url in ("https://github.com/o/r", "https://github.com/o/r.git", f"https://u:t{AT}github.com/o/r.git/",
                    f"git{AT}github.com:o/r.git", f"ssh://git{AT}github.com/o/r.git",
                    f"ssh://git{AT}ssh.github.com:443/o/r.git",
                    "github.com:o/r", "HTTPS://GitHub.com/o/r", "https://github.com/o/r.wiki.git"):
            self.assertEqual((pc.github_repo(url), pc.is_local(url)), ("o/r", False), url)
        for url in ("https://example.com/o/r", "https://github.com.example.com/o/r", "https://gist.github.com/abc",
                    "host:path", "ext::sh -c x"):
            self.assertEqual((pc.github_repo(url), pc.is_local(url)), (None, False), url)
        for url in ("/srv/x.git", "../x", "x", "file:///srv/x", "./a:b"):
            self.assertTrue(pc.is_local(url), url)


class WhatIsChecked(Case):
    def test_a_secret(self):
        self.passes()
        self.commit(self.work, {"a.txt": f"key {KEY}\n"}, "Add")
        self.refused("gitleaks found")

    def test_what_gitleaks_prints_hides_a_private_name_and_the_address(self):
        self.passes()
        self.commit(self.work, {"a.txt": f"key {KEY}\n"}, f"Add {NAME}")
        err = self.refused("gitleaks found")
        self.assertIn("  Finding: REDACTED", err)
        self.assertIn("is not shown", err)
        self.assertNotIn("example.invalid", err)

    def test_a_replaced_commit_is_read_as_it_is_pushed(self):
        self.passes()
        self.commit(self.work, {"a.txt": f"key {KEY}\n"}, "Add")
        clean = self.git(self.work, "commit-tree", "HEAD~1^{tree}", "-p", "HEAD~1", "-m", "Clean")
        self.git(self.work, "replace", "HEAD", clean)
        self.refused("gitleaks found")

    def test_a_secret_added_and_removed(self):
        self.passes()
        self.commit(self.work, {"a.txt": f"key {KEY}\n"}, "Add")
        self.commit(self.work, {"a.txt": "fine\n"}, "Remove")
        self.refused("gitleaks found")

    def merge(self, text):
        self.passes()
        self.git(self.work, "checkout", "-q", "-b", "side")
        self.commit(self.work, {"README.md": "# side\n"}, "Side")
        self.git(self.work, "checkout", "-q", "main")
        self.commit(self.work, {"README.md": "# main\n"}, "Main")
        self.run_("git", "-C", self.work, "merge", "-q", "side")
        self.commit(self.work, {"README.md": text}, "Merge")
        self.assertEqual(len(self.git(self.work, "log", "-1", "--format=%P").split()), 2)

    def test_a_secret_written_in_a_merge(self):
        self.merge(f"# both {KEY}\n")
        self.refused("in a merge commit")

    def test_a_clean_merge(self):
        self.merge("# both\n")
        self.passes()

    def test_a_private_name_in_text_message_path_branch_tag_and_author(self):
        self.passes()
        start = self.git(self.work, "rev-parse", "HEAD")

        def reset():
            self.git(self.work, "reset", "-q", "--hard", start)

        self.commit(self.work, {"a.md": f"on {NAME}\n"}, "Add")
        self.refused("[name]")
        reset()
        self.commit(self.work, {"a.md": "x\n"}, f"Fix {NAME}")
        self.refused("[commit name]")
        reset()
        self.commit(self.work, {f"{NAME}.md": "x\n"}, "Add")
        self.refused("(a file path)")
        reset()
        self.refused("(a branch or tag name)", f"main:fix-{NAME}_start")
        self.git(self.work, "tag", "-a", "v1", "-m", f"From {NAME}")
        self.refused("a tag message", "v1")
        self.git(self.work, "tag", "-a", "v2", "-m", "Clean")
        self.passes("v2")
        self.git(self.work, "-c", f"user.email=me@{NAME}", "commit", "-q", "--allow-empty", "-m", "Edit")
        self.refused("author: [name]")

    def test_a_tag_of_a_tag_is_read_and_a_tag_of_a_tree_is_refused(self):
        self.passes()
        self.git(self.work, "tag", "-a", "inner", "-m", f"From {NAME}")
        self.git(self.work, "tag", "-a", "outer", "-m", "Clean", "inner")
        self.refused("a tag message", "outer")
        self.git(self.work, "tag", "tree", "HEAD^{tree}")
        self.refused("does not point to a commit", "tree")

    def test_a_branch_may_be_named_after_a_work_item(self):
        self.passes("main:fleet/9a18cf" + "20f0ba")

    def test_what_the_target_has_does_not_block(self):
        self.commit(self.work, {"old.md": f"By {OWNER}.\n" + "line\n" * 9}, "Old text")
        r = self.run_("git", "-C", self.work, "push", "-q", "--no-verify", self.url(), "main")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.commit(self.work, {"old.md": f"By {OWNER}.\n" + "line\n" * 10}, "Edit")
        self.passes()
        self.passes("main:other")  # a new branch at the same commit

    def test_merging_the_target_keeps_its_old_findings_old(self):
        self.passes()
        self.git(self.work, "checkout", "-q", "-b", "side")
        self.commit(self.work, {"README.md": "# side\n"}, "Side")
        self.git(self.work, "checkout", "-q", "main")
        self.commit(self.work, {"README.md": f"# main, says {OWNER}\n"}, "Published")
        r = self.run_("git", "-C", self.work, "push", "-q", "--no-verify", self.url(), "main")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.git(self.work, "checkout", "-q", "side")
        self.run_("git", "-C", self.work, "merge", "-q", "main")  # a conflict, resolved here
        self.commit(self.work, {"README.md": f"# main, says {OWNER}\n# side\n"}, "Merge main")
        self.assertEqual(len(self.git(self.work, "log", "-1", "--format=%P").split()), 2)
        self.passes("side")

    def test_tracking_refs_of_another_address_do_not_count(self):
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add")
        self.git(self.work, "remote", "add", "origin", self.url("o/private"))
        self.git(self.work, "push", "-q", "origin", "main")
        self.git(self.work, "remote", "set-url", "origin", self.url())
        r = self.run_("git", "-C", self.work, "push", "-q", "origin", "main")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("[phrase]", r.stderr)

    def test_a_target_that_is_ahead_gives_a_hint(self):
        self.passes()
        other = self.tmp / "other"
        self.git(self.home, "clone", "-q", self.url(), other)
        self.commit(other, {"b.md": "x\n"}, "Elsewhere")
        self.git(other, "push", "-q", "origin", "main")
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add")
        self.assertIn("git fetch", self.refused("[phrase]", "+main"))

    def test_a_deletion_passes(self):
        self.passes("main:gone")
        self.passes(":gone")

    def test_several_refs_in_one_push(self):
        self.passes()
        self.git(self.work, "checkout", "-q", "-b", "bad")
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add")
        self.refused("[phrase]", "main:fine", "bad")

    def test_a_worktree(self):
        self.passes()
        tree = self.tmp / "tree"
        self.git(self.work, "worktree", "add", "-q", "-b", "side", tree)
        self.commit(tree, {"a.md": "fine\n"}, "Add")
        self.passes("side", work=tree)
        self.commit(tree, {"a.md": f"By {OWNER}.\n"}, "Edit")
        self.refused("[phrase]", "side", work=tree)

    def test_commit_addresses(self):
        self.assertEqual(self.install("--email", "T@example.invalid", "--email", "b@example.invalid").returncode, 0)
        self.passes()
        for role in ("author", "committer"):
            self.env[f"GIT_{role.upper()}_EMAIL"] = "someone@example.invalid"
            self.commit(self.work, {}, "Edit")
            del self.env[f"GIT_{role.upper()}_EMAIL"]
            err = self.refused(f"{role}: [identity]")
            self.assertNotIn("someone@", err)
            self.git(self.work, "reset", "-q", "--hard", "HEAD~1")
        self.env["GIT_COMMITTER_EMAIL"] = pc.GITHUB_COMMITTER
        self.commit(self.work, {}, "Merged on GitHub")
        self.passes()


class ACheckThatCannotRunRefuses(Case):
    def test_no_name_list(self):
        self.names.unlink()
        self.refused("private-name list is missing")

    def test_an_empty_name_list(self):
        self.names.write_text("# nothing\n", encoding="utf-8")
        self.refused("private-name list is empty")

    def test_no_gitleaks(self):
        (self.dest / "bin" / f"gitleaks-{pc.GITLEAKS_VERSION}").unlink()
        self.refused("gitleaks is not installed")

    def test_gitleaks_fails(self):
        self.program(self.dest / "bin" / f"gitleaks-{pc.GITLEAKS_VERSION}", "#!/bin/sh\nexit 1\n")
        self.refused("gitleaks could not finish")
        # The real one exits 0 when its `git log` fails, and says so on standard error only.
        self.program(self.dest / "bin" / f"gitleaks-{pc.GITLEAKS_VERSION}", "#!/bin/sh\necho '8:11PM ERR x' >&2\n")
        self.refused("gitleaks could not finish")

    def test_no_config(self):
        (self.dest / "config.json").unlink()
        self.refused("config.json")

    def test_no_check(self):
        shutil.rmtree(self.dest / "versions")
        self.assertNotEqual(self.push().returncode, 0)
        self.assertEqual(self.refs(), "")


class OtherHooks(Case):
    def hook(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def test_the_clones_own_hooks_run(self):
        log = shlex.quote(str(self.tmp / "log"))
        self.hook(self.work / ".git" / "hooks" / "commit-msg", f'echo "commit-msg $1" >> {log}')
        self.hook(self.work / ".git" / "hooks" / "pre-push", f'echo "pre-push $2" >> {log}; cat >> {log}')
        self.commit(self.work, {"a.md": "x\n"}, "Add")
        self.passes()
        text = (self.tmp / "log").read_text(encoding="utf-8")
        self.assertIn("commit-msg .git/COMMIT_EDITMSG", text)
        self.assertIn(f"pre-push {self.url()}", text)
        self.assertIn(f"refs/heads/main {self.git(self.work, 'rev-parse', 'HEAD')} refs/heads/main", text)

    def test_the_clones_own_hook_can_refuse(self):
        self.hook(self.work / ".git" / "hooks" / "pre-commit", "exit 1")
        self.assertNotEqual(self.run_("git", "-C", self.work, "commit", "--allow-empty", "-m", "x").returncode, 0)
        self.hook(self.work / ".git" / "hooks" / "pre-push", "exit 1")
        for repo in ("o/public", "o/private"):
            self.assertNotEqual(self.push(repo=repo).returncode, 0)
            self.assertEqual(self.refs(repo), "")

    def test_a_tracked_hooks_folder_needs_the_opt_in(self):
        self.hook(self.work / ".githooks" / "pre-commit", "exit 1")
        self.assertEqual(self.run_("git", "-C", self.work, "commit", "--allow-empty", "-m", "x").returncode, 0)
        self.git(self.work, "config", "pushcheck.ownHooks", "true")
        self.assertNotEqual(self.run_("git", "-C", self.work, "commit", "--allow-empty", "-m", "x").returncode, 0)

    def test_server_hooks_of_a_bare_repository_run(self):
        self.url("o/private")
        marker = self.tmp / "received"
        self.hook(self.remotes / "o-private.git" / "hooks" / "post-receive", f"touch {shlex.quote(str(marker))}")
        self.passes(repo="o/private")
        self.assertTrue(marker.is_file())


class InstallAndStatus(Case):
    def test_status_is_clean_and_names_the_version(self):
        r = self.status(self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(self.git(self.source, "rev-parse", "HEAD")[:12], r.stdout)

    def test_status_lists_a_clone_it_does_not_reach(self):
        self.git(self.work, "config", "core.hooksPath", ".githooks")
        self.assertEqual(self.status(self.tmp).returncode, 0)  # no remote: nothing to make public
        self.git(self.work, "remote", "add", "backup", str(self.remotes))
        self.assertEqual(self.status(self.tmp).returncode, 0)
        self.git(self.work, "remote", "add", "origin", self.url())
        r = self.status(self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"not reached: {self.work}", r.stdout)

    def test_status_notices_a_changed_or_missing_hook(self):
        hook = self.dest / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\n", encoding="utf-8")
        self.assertIn(f"changed or missing: {hook}", self.status().stdout)
        hook.unlink()
        r = self.status()
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"changed or missing: {hook}", r.stdout)
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(self.status().returncode, 0)

    def test_status_lists_a_hook_that_is_not_passed_on(self):
        hook = self.work / ".git" / "hooks" / "reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\n", encoding="utf-8")
        hook.chmod(0o755)
        self.git(self.work, "remote", "add", "origin", self.url())
        r = self.status(self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("reference-transaction", r.stdout)

    def test_install_uses_the_committed_files(self):
        with open(self.source / "check-public-text.py", "a", encoding="utf-8") as f:
            f.write("raise SystemExit('not committed')\n")
        self.assertEqual(self.install().returncode, 0)
        self.passes()

    def test_an_update_replaces_the_version(self):
        self.commit(self.source, {"note": "x"}, "Next")
        self.assertEqual(self.install().returncode, 0)
        self.assertIn(self.git(self.source, "rev-parse", "HEAD")[:12], self.status().stdout)
        self.passes()

    def test_another_hooks_folder_is_not_replaced(self):
        self.git(self.home, "config", "--global", "core.hooksPath", "/somewhere")
        r = self.install()
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.git(self.home, "config", "--global", "core.hooksPath"), "/somewhere")

    def test_uninstall(self):
        r = self.run_(sys.executable, self.source / "push-check.py", "uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.status().returncode, 1)
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add")
        self.passes()

    def test_a_download_with_another_checksum_is_refused(self):
        real = pc.urllib.request.urlopen
        self.addCleanup(setattr, pc.urllib.request, "urlopen", real)
        pc.urllib.request.urlopen = lambda *_a, **_k: open(__file__, "rb")
        platform, machine = pc.sys.platform, pc.platform.machine
        self.addCleanup(setattr, pc.platform, "machine", machine)
        pc.platform.machine = lambda: "x86_64"
        if platform != "linux":
            self.skipTest("the pinned program is for Linux")
        target = self.tmp / "gitleaks"
        with self.assertRaises(pc.Refuse) as e:
            pc.fetch_gitleaks(target)
        self.assertIn("checksum", str(e.exception))
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
