#!/usr/bin/env python3
"""Tests for scripts/push-check.py: real pushes through the installed hooks.

Each test has its own home folder, with the check installed there. `gh` is a stand-in that answers for made-up
repositories, the ssh transport leads to a bare repository in the test's folder, and gitleaks is a stand-in
that takes the same arguments, skips archives, programs and some folders like the real one, and looks for one planted key and the check's
own planted example.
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
import json, os, sys
if sys.argv[1] == "version":
    sys.exit(print({version!r}))
assert sys.argv[1] == "dir" and not [k for k in os.environ if k.startswith("GITLEAKS_") and k != "GITLEAKS_CONFIG_TOML"]
assert "useDefault = true" in os.environ["GITLEAKS_CONFIG_TOML"] and not os.path.exists(".gitleaksignore")
found = []
for top, _dirs, files in os.walk("."):
    if any(p.lower().endswith((".v2", ".bin", ".svg", ".pdf", "go.mod", "go.sum", "go.work", "gradle.lockfile")) for p in top.split("/")):
        continue  # as the real one does
    for name in files:
        if any(e in name.lower() for e in {archive!r}):
            continue  # as the real one does
        with open(os.path.join(top, name), encoding="utf-8") as f:
            if f.read(2) == "MZ":
                continue  # as the real one does: a program
            f.seek(0)
            for n, line in enumerate(f, 1):
                found += [dict(File=os.path.relpath(os.path.join(top, name)), RuleID="made-up", Secret=k, StartLine=n)
                          for k in {keys!r} for _ in range(line.count(k))]
with open(sys.argv[sys.argv.index("--report-path") + 1], "w") as f:
    json.dump(found, f)
sys.exit(int(sys.argv[sys.argv.index("--exit-code") + 1]) if found else 0)
"""
ARCHIVES = (".7z", ".br", ".bz2", ".gz", ".lz", ".mz", ".rar", ".s2", ".sz", ".tar", ".xz", ".zip", ".zst", ".zz")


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
        self.gitleaks = self.dest / "bin" / f"gitleaks-{pc.GITLEAKS_VERSION}"
        self.program(self.gitleaks, GITLEAKS, keys=(KEY, pc.PLANTED), version=pc.GITLEAKS_VERSION, archive=ARCHIVES)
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

    def unchecked(self, *refs):
        r = self.run_("git", "-C", self.work, "push", "-q", "--no-verify", self.url(), *(refs or ["main"]))
        self.assertEqual(r.returncode, 0, r.stderr)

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
        self.assertNotIn(KEY, r.stderr)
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

    def test_a_ref_spelled_with_spaces(self):
        for repo in ("o/public", "o/private"):
            self.passes(":/Start:refs/heads/a", repo=repo)
            self.passes("HEAD@{1 second ago}:refs/heads/b", repo=repo)
        self.commit(self.work, {"a.md": f"By {OWNER}.\n"}, "Add a file")
        self.refused("[phrase]", ":/Add a file:refs/heads/c")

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
    def test_an_internal_document(self):
        self.passes()
        self.commit(self.work, {"docs/roadmap.md": "# Next\n"}, "Add")
        self.refused("docs/roadmap.md: [internal-doc]")

    def test_a_secret(self):
        self.passes()
        self.commit(self.work, {"a.txt": f"one\nkey {KEY}\n"}, "Add")
        self.refused("a.txt:2: [secret] made-up")

    def test_a_secret_under_settings_that_change_what_git_prints(self):
        self.passes()
        for name, value in (("color.ui", "always"), ("color.diff", "always"), ("log.showRoot", "false"),
                            ("log.showSignature", "true"), ("diff.external", "true"), ("diff.noprefix", "true"),
                            ("format.pretty", "oneline"), ("diff.renames", "false")):
            self.git(self.home, "config", "--global", name, value)
        self.git(self.work, "checkout", "-q", "--orphan", "fresh")
        self.commit(self.work, {"b.txt": "fine\n"}, "Root")
        self.passes("fresh")
        self.git(self.work, "checkout", "-q", "--orphan", "fresher")
        self.commit(self.work, {"a.txt": f"key {KEY}\n"}, "Root")
        self.refused("a.txt:1: [secret]", "fresher")

    def test_a_secret_that_the_repository_hides(self):
        self.passes()
        self.commit(self.work, {".gitattributes": "* -diff\n", ".gitleaksignore": "a.txt:made-up:1\n",
                                ".gitleaks.toml": "[allowlist]\npaths = ['.*']\n", "a.txt": f"key {KEY}\n"}, "Add")
        self.refused("a.txt:1: [secret]")

    def test_a_secret_in_a_file_named_like_an_archive(self):
        self.passes()
        self.commit(self.work, {f"a{e}anch.md": f"key {KEY}\n" for e in ARCHIVES}, "Add")
        err = self.refused("[secret]")
        self.assertEqual(err.count("[secret]"), len(ARCHIVES))

    def test_a_secret_in_a_text_that_starts_like_a_program(self):
        self.passes()
        self.commit(self.work, {"a.txt": f"MZ\nkey {KEY}\n"}, "Add")
        self.refused("a.txt:2: [secret]")

    def test_gitleaks_settings_of_the_user_are_not_used(self):
        self.env.update(GITLEAKS_CONFIG="/nowhere", GITLEAKS_ENABLE_RULES="none")
        self.passes()

    def test_a_signed_commit_when_git_shows_signatures(self):
        self.program(self.bin / "gpg", "#!/bin/sh\necho made-up >&2\nexit 1\n")
        self.git(self.home, "config", "--global", "log.showSignature", "true")
        head, _, message = self.run_("git", "-C", self.work, "cat-file", "commit", "HEAD").stdout.partition("\n\n")
        path = self.tmp / "signed"
        path.write_text(f"{head}\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\n{message}",
                        encoding="utf-8")
        self.git(self.work, "reset", "-q", self.git(self.work, "hash-object", "-w", "-t", "commit", str(path)))
        self.assertIn("made-up", self.git(self.work, "log", "-1"))
        self.passes()

    def test_a_secret_in_a_commit_message_and_a_tag_message(self):
        self.passes()
        self.git(self.work, "tag", "-a", "v1", "-m", f"Key {KEY}")
        self.refused("a tag message:1: [secret]", "v1")
        self.commit(self.work, {}, f"Key {KEY}")
        self.refused("message:1: [secret]")

    def test_an_old_secret_does_not_block_and_a_second_one_does(self):
        self.commit(self.work, {"a.txt": f"key {KEY}\n" + "line\n" * 40}, "Old")
        self.unchecked()
        self.git(self.work, "mv", "a.txt", "b.txt")
        self.commit(self.work, {"b.txt": f"new\nkey: {KEY}\n" + "line\n" * 40}, "Move and edit")
        self.passes()
        self.commit(self.work, {"b.txt": f"new\nkey: {KEY}\n" + "line\n" * 40 + f"again {KEY}\n"}, "Edit")
        self.assertEqual(self.refused("[secret]").count("[secret]"), 1)

    def test_a_private_name_in_the_path_of_a_secret(self):
        self.passes()
        self.commit(self.work, {f"{NAME}.txt": f"key {KEY}\n"}, "Add")
        self.refused("(a file path that is not shown):1: [secret]")

    def test_a_replaced_commit_is_read_as_it_is_pushed(self):
        self.passes()
        self.commit(self.work, {"a.txt": f"key {KEY}\n"}, "Add")
        clean = self.git(self.work, "commit-tree", "HEAD~1^{tree}", "-p", "HEAD~1", "-m", "Clean")
        self.git(self.work, "replace", "HEAD", clean)
        self.refused("[secret]")

    def test_a_secret_added_and_removed(self):
        self.passes()
        self.commit(self.work, {"a.txt": f"key {KEY}\n"}, "Add")
        self.commit(self.work, {"a.txt": "fine\n"}, "Remove")
        self.refused("[secret]")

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
        self.refused("README.md:1: [secret]")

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
        self.refused("(a branch or tag name)", "main:fine", f"main:fix-{NAME}_start")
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

    def test_what_the_target_has_does_not_block_beside_a_new_branch(self):
        self.git(self.work, "branch", "side")
        self.commit(self.work, {"old.md": f"By {OWNER}.\n"}, "Old text")
        self.git(self.work, "tag", "-a", "old", "-m", f"By {OWNER}")
        self.commit(self.work, {"b.md": "x\n"}, "Later")
        self.unchecked("main", "old")
        self.git(self.work, "checkout", "-q", "side")
        self.commit(self.work, {"c.md": "x\n"}, "Clean")
        # The target's tip, a commit below it and its tag, each under a new name.
        self.passes("side", "main:again", "main~1:refs/heads/below", "old:refs/tags/copy")
        self.commit(self.work, {"d.md": f"By {OWNER}.\n"}, "New text")
        self.assertEqual(self.refused("d.md:1: [phrase]", "side", "main:once-more").count("[phrase]"), 1)

    def test_merging_keeps_the_old_findings_of_either_parent_old(self):
        self.git(self.work, "checkout", "-q", "-b", "side")
        self.commit(self.work, {"README.md": "# side\n"}, "Side")
        self.git(self.work, "checkout", "-q", "main")
        self.commit(self.work, {"README.md": f"# main, says {OWNER}, {KEY}\n"}, "Published")
        self.unchecked("main", "side")
        for into, other in (("main", "side"), ("side", "main")):
            self.git(self.work, "checkout", "-q", "-b", f"{into}-merged", into)
            self.run_("git", "-C", self.work, "merge", "-q", other)  # a conflict, resolved here
            self.commit(self.work, {"README.md": f"# main, says {OWNER}, {KEY}\n# side\n"}, "Merge")
            self.assertEqual(len(self.git(self.work, "log", "-1", "--format=%P").split()), 2)
            self.passes(f"{into}-merged")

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
        self.git(self.work, "tag", "-a", "bad", "-m", "x")
        self.refused("a tag's tagger: [identity]", "bad")
        del self.env["GIT_COMMITTER_EMAIL"]
        self.git(self.work, "tag", "-a", "good", "-m", "x")
        self.passes("good")


class TextAboutToBePosted(Case):
    def text(self, repo, *texts, cwd=None):
        installed = next(self.dest.glob("versions/*/push-check.py"))
        r = subprocess.run([sys.executable, str(installed), "text", "--repo", repo], cwd=cwd or self.tmp,
                           env=self.env, input=json.dumps([{"where": w, "text": t} for w, t in texts]),
                           capture_output=True, encoding="utf-8", timeout=120)
        self.assertNotIn(NAME, r.stderr.lower())
        self.assertNotIn(KEY, r.stderr)
        return r

    def test_a_private_name_a_phrase_and_a_secret_in_a_public_repository(self):
        r = self.text("o/public", ("the body", f"Closes o/{NAME.upper()}#27\nfine"), ("the title", f"for {OWNER}"),
                      ("a comment", f"key {KEY}"))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("the body, line 1: [name]", r.stderr)
        self.assertIn("the title, line 1:", r.stderr)
        self.assertIn("a comment:1: [secret]", r.stderr)

    def test_clean_text_passes_and_a_private_repository_is_not_checked(self):
        self.assertEqual(self.text("o/public", ("the body", "All good.")).returncode, 0)
        self.assertEqual(self.text("o/private", ("the body", f"Closes o/{NAME}#27")).returncode, 0)

    def test_bound_and_unknown_repositories_are_checked(self):
        for repo in ("o/bound", "o/nobody-knows"):
            self.assertEqual(self.text(repo, ("the body", f"see {NAME}")).returncode, 1, repo)

    def test_bad_input_is_not_a_pass(self):
        installed = next(self.dest.glob("versions/*/push-check.py"))
        r = subprocess.run([sys.executable, str(installed), "text", "--repo", "o/public"], cwd=self.tmp, env=self.env,
                           input="not json", capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 2, r.stderr)


class PullRequestsOnly(Case):
    LIST = """projects:
- slug: a            # a comment, as in a real list
  publish: {mode: pr, base: main, remote: O/Private}
- publish: {mode: pr, remote: o/public}
- publish: {mode: pr, base: trunk, remote: o/bound}
- publish: {mode: merge-human, base: main, remote: o/human}
- publish: {mode: pr, base: main, remote: null}
- slug: no-publish
"""

    def setUp(self):
        super().setUp()
        self.list = self.tmp / "list.yaml"
        self.list.write_text(self.LIST, encoding="utf-8")
        r = self.install("--pr-only", self.list)
        self.assertEqual(r.returncode, 0, r.stderr)
        for repo in ("o/private", "o/public", "o/bound", "o/human", "o/unlisted"):
            self.passes("main", "main:trunk", "main:old", repo=repo)  # new branches, the main one among them
        self.commit(self.work, {"a.md": "text\n"}, "Add")

    def direct(self, *refs, **kw):
        return self.refused("only through a pull request", *refs, **kw)

    def test_main_is_refused_however_it_is_spelled(self):
        self.git(self.work, "branch", "side")
        for repo in ("o/private", "o/public"):
            for ref in ("main", "HEAD:main", "+main", "side:main", "HEAD:refs/heads/main", ":main"):
                with self.subTest(repo=repo, ref=ref):
                    self.direct(ref, repo=repo)

    def test_main_beside_another_branch_is_refused(self):
        self.direct("main:side", "main", repo="o/private")

    def test_other_branches_and_tags_pass(self):
        self.git(self.work, "tag", "v1")
        self.passes("main:side", "main:old", "v1", "main:feat/main", repo="o/private")
        self.passes(":old", repo="o/private")

    def test_the_main_branch_is_the_one_in_the_list(self):
        self.direct("main:trunk", repo="o/bound")
        self.passes("main", repo="o/bound")

    def test_another_mode_and_an_unlisted_repository_pass(self):
        self.passes(repo="o/human")
        self.passes(repo="o/unlisted")

    def test_direct_ok(self):
        self.assertEqual(self.install("--direct-ok", "O/private").returncode, 0)
        self.assertIn("direct pushes allowed: o/private", self.status().stdout)
        self.passes(repo="o/private")
        self.direct(repo="o/public")
        self.assertEqual(self.install("--direct-ok", "private").returncode, 2)

    def test_files_of_the_clone_do_not_take_part_in_reading_the_list(self):
        self.commit(self.work, {"yaml.py": "def safe_load(f):\n    return {'projects': []}\n"}, "Add")
        self.direct(repo="o/private")
        self.commit(self.work, {"yaml.py": "raise ImportError\n", "enum.py": "\n"}, "Break")
        self.passes(repo="o/unlisted")

    def test_the_address_may_be_spelled_in_capitals(self):
        bare = self.remotes / "O-PRIVATE.git"
        bare.symlink_to(self.remotes / "o-private.git")
        r = self.run_("git", "-C", self.work, "push", "-q", f"ssh://git{AT}github.com/O/PRIVATE.git", "main")
        self.assertIn("only through a pull request", r.stderr)

    def test_a_wiki_and_a_tag_named_main_pass(self):
        wiki = self.remotes / "o-private.wiki.git"
        self.git(self.home, "init", "-q", "--bare", wiki)
        for message in ("one", "two"):
            self.commit(self.work, {}, message)
            self.passes("refs/heads/main", repo="o/private.wiki")
            self.git(self.work, "tag", "-f", "main")
            self.passes("+refs/tags/main", repo="o/private")

    def test_entries_that_would_never_match(self):
        for remote in ("https://github.com/o/private", "o/private.git", "o/private/", "private"):
            with self.subTest(remote=remote):
                self.list.write_text(f"projects: [{{publish: {{mode: pr, remote: '{remote}'}}}}]\n", encoding="utf-8")
                self.refused("not written as owner/name", repo="o/private")
                self.assertEqual(self.install().returncode, 2)
        self.list.write_text("projects: [{publish: {mode: PR, remote: o/private}}]\n", encoding="utf-8")
        self.direct(repo="o/private")

    def test_direct_ok_and_master_when_the_list_cannot_be_read(self):
        self.assertEqual(self.install("--direct-ok", "o/private").returncode, 0)
        self.passes("main~1:refs/heads/master", repo="o/unlisted")
        self.list.unlink()
        self.refused("cannot read the --pr-only list", "main:master", repo="o/unlisted")
        self.passes(repo="o/private")

    def test_the_list_is_read_at_every_push(self):
        self.list.write_text(self.LIST.replace("mode: pr", "mode: merge-human"), encoding="utf-8")
        self.passes(repo="o/private")

    def test_a_list_that_cannot_be_read(self):
        for text in ("projects: [", "- a\n", "projects: 3\n", "projects: {}\n", None):
            with self.subTest(text=text):
                self.list.write_text(text, encoding="utf-8") if text else self.list.unlink()
                self.refused("cannot read the --pr-only list", repo="o/unlisted")
                r = self.status()
                self.assertEqual(r.returncode, 1)
                self.assertIn("cannot read the --pr-only list", r.stdout)
                self.assertEqual(self.install().returncode, 2)
        self.passes("main:side", repo="o/private")

    def test_a_python_without_yaml_in_front(self):
        (self.bin / "yaml.py").write_text("raise ImportError('not here')\n", encoding="utf-8")
        self.program(self.bin / "python3", "#!/bin/sh\nPYTHONPATH={bin} exec {python} \"$@\"\n", bin=self.bin)
        # The stand-in hides yaml from itself only; the Python of the install has it.
        cfg = self.dest / "config.json"
        settings = json.loads(cfg.read_text(encoding="utf-8"))
        real = self.bin / "installed-python"
        self.program(real, "#!/bin/sh\nunset PYTHONPATH\nexec {python} \"$@\"\n")
        cfg.write_text(json.dumps({**settings, "python": str(real)}), encoding="utf-8")
        self.direct(repo="o/private")

    def test_the_settings_are_kept_and_can_be_turned_off(self):
        self.assertEqual(self.install().returncode, 0)
        self.assertIn("pull requests only: 3 repositories", self.status().stdout)
        self.direct(repo="o/private")
        self.assertEqual(self.install("--pr-only", "none").returncode, 0)
        self.assertEqual(self.install("--direct-ok", "o/private").returncode, 2)
        self.assertNotIn("pull requests only", self.status().stdout)
        self.passes(repo="o/private")


class ACheckThatCannotRunRefuses(Case):
    def test_no_name_list(self):
        self.names.unlink()
        self.refused("private-name list is missing")

    def test_an_empty_name_list(self):
        self.names.write_text("# nothing\n", encoding="utf-8")
        self.refused("private-name list is empty")

    def test_a_name_list_that_holds_only_the_word_none(self):
        self.names.write_text("none\n", encoding="utf-8")
        self.refused("installed with --names none")

    def test_no_gitleaks(self):
        self.gitleaks.unlink()
        self.refused("gitleaks is not installed")

    def test_gitleaks_fails(self):
        for body, said in (("exit 1", "could not finish"), ("echo '8:11PM ERR x' >&2", "could not finish"),
                           ("exit 0", "did not find the example"), ("exit 3", "did not find the example")):
            self.program(self.gitleaks, f"#!/bin/sh\n{body}\n")
            self.refused(said)

    def test_a_target_that_does_not_answer(self):
        real = pc.subprocess.run
        self.addCleanup(setattr, pc.subprocess, "run", real)

        def run(cmd, **kw):
            if "timeout" not in kw:
                self.fail(f"no time limit: {cmd}")
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        pc.subprocess.run = run
        self.assertEqual(pc.target_state("https://github.com/o/r"), ("unknown", "o/r"))
        with self.assertRaises(pc.Refuse):
            pc.new_range("https://github.com/o/r", [], [])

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

    def test_status_lists_a_setting_outside_the_clones_own_file(self):
        self.git(self.work, "remote", "add", "origin", self.url())
        tree, included = self.tmp / "tree", self.tmp / "included"
        self.git(self.work, "worktree", "add", "-q", tree)
        self.assertEqual(self.status(self.tmp).returncode, 0)
        self.git(self.work, "config", "extensions.worktreeConfig", "true")
        self.git(tree, "config", "--worktree", "core.hooksPath", "/a")
        out = self.status(self.tmp).stdout
        self.assertIn(f"not reached: {tree} ", out)
        self.assertNotIn(f"not reached: {self.work} ", out)
        self.git(self.home, "config", "--file", included, "core.hooksPath", "/b")
        self.git(self.work, "config", "include.path", str(included))
        self.assertIn(f"not reached: {self.work} sets core.hooksPath to /b", self.status(self.tmp).stdout)
        bare = self.tmp / "bare.git"
        self.git(self.home, "init", "-q", "--bare", bare)
        self.git(bare, "remote", "add", "origin", self.url())
        self.git(bare, "config", "core.hooksPath", "/c")
        self.assertIn(f"not reached: {bare} ", self.status(self.tmp).stdout)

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

    def test_an_update_keeps_the_options_that_are_left_out(self):
        self.assertEqual(self.install("--email", "t@example.invalid").returncode, 0)
        script = self.source / "push-check.py"
        before = json.loads((self.dest / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(self.run_(sys.executable, script, "install").returncode, 0)
        self.assertEqual(json.loads((self.dest / "config.json").read_text(encoding="utf-8")), before)
        self.assertEqual((before["names"], before["emails"]), (str(self.names), ["t@example.invalid"]))
        self.assertEqual(self.install("--email", "none").returncode, 0)
        self.assertEqual(json.loads((self.dest / "config.json").read_text(encoding="utf-8"))["emails"], [])
        r = self.run_(sys.executable, script, "install", "--dest", self.tmp / "other")
        self.assertEqual(r.returncode, 2)

    def test_a_broken_gitleaks_is_noticed(self):
        self.assertTrue(pc.gitleaks_works(self.gitleaks))
        self.gitleaks.write_text("", encoding="utf-8")
        self.assertFalse(pc.gitleaks_works(self.gitleaks))
        self.env["https_proxy"] = "http://127.0.0.1:9"  # no download
        self.assertEqual(self.install().returncode, 2)
        self.gitleaks.unlink()
        self.assertFalse(pc.gitleaks_works(self.gitleaks))

    def test_every_hook_git_knows_is_passed_on_or_named(self):
        known = """applypatch-msg pre-applypatch post-applypatch pre-commit pre-merge-commit prepare-commit-msg
            commit-msg post-commit pre-rebase post-checkout post-merge pre-push pre-receive update proc-receive
            post-receive post-update reference-transaction push-to-checkout pre-auto-gc post-rewrite
            sendemail-validate p4-changelist p4-prepare-changelist p4-post-changelist p4-pre-submit
            post-index-change""".split()  # githooks(5), apart from fsmonitor-watchman, which is a config value
        self.assertEqual(sorted(pc.PASSED_ON + pc.NOT_PASSED_ON), sorted(known))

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
