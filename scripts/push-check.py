#!/usr/bin/env python3
"""Check what a `git push` is about to make public, on the machine that pushes.

A branch pushed to a public repository is public at once; a workflow that runs afterwards is too late.
`install` puts this check in front of every push of the current user, in every clone, through one folder
of git hooks (`git config --global core.hooksPath`).

  push-check.py install --names FILE|none [--email ADDRESS|none ...] [--pr-only FILE|none]
                        [--direct-ok OWNER/NAME|none ...] [--dest DIR]
      copy this check (as committed in this checkout) and a pinned, checksum-verified gitleaks to DIR
      (default: ~/.local/share/push-check) and turn it on. Run `install` again to update; an option that is
      left out then keeps its value.
  push-check.py status [FOLDER ...]
      say whether it is on and which version runs, and list the clones under each FOLDER, among those with
      a network remote, whose pushes or hooks it does not reach. Exit 1 when it is off or a clone is listed.
  push-check.py uninstall [--dest DIR]
      turn it off; the folder stays.
  push-check.py hook REMOTE URL
      what git runs before a push, with the pushed refs on standard input.
  push-check.py text --repo OWNER/NAME
      check text that is about to be posted to a repository rather than pushed: a pull request's or issue's title,
      body or comment, release notes. Standard input is JSON, a list of {"where": ..., "text": ...}. For a public,
      public-bound or unknown target, every text rule of a push applies, with the private names and gitleaks;
      exit 1 lists what was found (names not shown), 2 when the check could not run, 0 otherwise. A push check
      never sees such text, and public-scan only reads a pull request's title and body once they are public.
  push-check.py ci [--strict] [--gitleaks FILE]
      what actions/public-scan runs on GitHub, for pushes that no hook saw: the same checks over the commits of
      the pull request or push in GITHUB_EVENT_PATH (any other event: the whole history), the branch name and
      the pull request's title and body. The private names come from the variable PRIVATE_NAMES. A private name,
      a secret or an internal document (a decision log, plan, roadmap, design note or comparison) fails the
      run. Findings of the other text rules are printed and fail it only with --strict:
      GitHub and automation write such text themselves. Commit addresses are not checked.

Which pushes are checked. GitHub is asked about the target. Public repositories, and private ones with the
topic `public-bound` (meant to be public later), are checked; other private ones are not. A folder on this
machine is never checked. A network target that GitHub cannot answer for is treated as public.

What is checked: only what the target does not have yet, so older problems never block a push.
  - check-public-text.py --new: files and commit messages;
  - private names in branch and tag names and in author, committer and tagger lines, and the message of each tag;
  - gitleaks with its built-in rules: files, commit messages and tag messages. It gets the new files as plain
    files, so no git setting or attribute hides one, and a repository's own .gitleaks.toml or .gitleaksignore is
    not used. Files the rules skip by name (lock files, images) and binary files (with a NUL byte) are not read,
    and gitleaks can miss a secret beyond the first 100 KB of a text without blank lines;
  - when --email was given: that each commit's author and committer address and each tag's tagger address is one
    of those, so a personal or machine address is not published. GitHub's own committer address is always fine.
A check that cannot run refuses the push.

Pull requests only. With --pr-only FILE, a push that changes or deletes the main branch of a repository in that
list is refused, whatever the repository's visibility and however the push is spelled (main, HEAD:main, +main);
every other branch, and the first push of the main branch, pass. FILE is YAML or JSON and is read at every push:
  projects:
    - publish: {mode: pr, remote: owner/name, base: main}    # base: the main branch; main when left out
Entries with another mode, and repositories that are not listed, are left alone. --direct-ok OWNER/NAME lets a
listed repository take direct pushes all the same. When FILE cannot be read, pushes to main and master of any
GitHub repository are refused. Not seen: a push through an ssh host alias, or under a repository's old name.

A false alarm is let through where it is, visibly: the marker `public-text: allow` or `gitleaks:allow` on the
line. A commit that is not pushed yet can still be changed (git commit --amend, git rebase).

Other hooks. core.hooksPath replaces a clone's own hooks folder, so every hook git runs is passed on to the
clone's .git/hooks. A tracked .githooks folder runs instead after `git config pushcheck.ownHooks true` in
that clone: never set core.hooksPath in a clone, it turns this check off there (`status` lists such clones).
Not passed on, and listed by `status`: the hook types in NOT_PASSED_ON below.
A program that installs hooks looks at core.hooksPath too, and refuses or wants to write there. Give it the
clone's own folder: `GIT_CONFIG_GLOBAL=/dev/null pre-commit install`, the same with `git lfs install --local`.

Exit 0 = nothing to refuse, 1 = refused (hook, ci) or not fully on (status), 2 = bad usage or a failed install.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import io
import json
import os
import platform
import re
import secrets
import shlex
import signal
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOPIC = "public-bound"
GITHUB_COMMITTER = "noreply" + "@github.com"  # of a commit made on github.com
FILES = ("push-check.py", "check-public-text.py")

GITLEAKS_VERSION = "8.30.1"
GITLEAKS_SHA256 = {  # of gitleaks_<version>_linux_<arch>.tar.gz, from the release's checksums file
    "arm64": "e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080",
    "x64": "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb",
}
PLANTED = "ghp_" + "x7Kq9ZbT2mVw4RnY8sLd1HfJ6cPa3GuE5oXi"  # made up; gitleaks must find it in every run
# gitleaks takes a file with one of these anywhere in its name for an archive, and skips it.
ARCHIVE_ENDING = re.compile(r"(?i)\.(?=7z|br|bz2|gz|lz|mz|rar|s2|sz|tar|xz|zip|zst|zz)")
# The same for these at the end of a folder's name: the rules skip images, fonts, documents and programs.
FILE_TYPE = re.compile(r"(?i)\.(?=(?:bmp|gif|jpe?g|png|svg|tiff?|eot|[ot]tf|woff2?|docx?|xlsx?|pdf|bin|socket|vsidx|v2"
                       r"|w?suo|dll|pdb|exe|gltf|gem|js|map|toml|xml|json|lock|lockfile|refactorlog|mod|sum|work)$)")
# The findings that fail a `ci` run without --strict: a private name, a secret, and an internal document
# (GitHub and automation never write one, so it is not noise).
PRIVATE = re.compile(r": \[(?:(?:commit )?name|secret)\] .*\(not shown\)$|: \[internal-doc\] ")
ARCH = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x64", "amd64": "x64"}

PASSED_ON = (
    "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit",
    "prepare-commit-msg", "commit-msg", "post-commit", "pre-rebase", "post-checkout", "post-merge",
    "pre-push", "post-rewrite", "pre-auto-gc", "sendemail-validate",
    "p4-changelist", "p4-prepare-changelist", "p4-post-changelist", "p4-pre-submit",
    "pre-receive", "update", "post-receive", "post-update",
)
# Git behaves differently as soon as one of the first two exists, and runs the others on every ref or
# index update, so a stand-in would cost more than it gives.
NOT_PASSED_ON = ("push-to-checkout", "proc-receive", "reference-transaction", "post-index-change")

DISPATCH = """#!/bin/sh
# Installed by push-check.py; do not edit. Checks a push, then runs the clone's own hook of the same name.
name=${{0##*/}}
own="$(git rev-parse --git-common-dir)/hooks/$name"
if [ "$(git config --local --type=bool --get pushcheck.ownHooks 2>/dev/null)" = true ]; then
  own="$(git rev-parse --show-toplevel)/.githooks/$name"
fi
if [ "$name" = pre-push ]; then
  refs=$(cat)
  printf '%s\\n' "$refs" | python3 {check} hook "$@" || exit 1
  [ -x "$own" ] || exit 0
  if [ -n "$refs" ]; then printf '%s\\n' "$refs"; fi | "$own" "$@"
  exit $?
fi
[ -x "$own" ] || exit 0
exec "$own" "$@"
"""


class Refuse(Exception):
    """The push must not go out; the text says why."""


def git(*args, stdin=None, check=True):
    p = subprocess.run(["git", *args], input=stdin, capture_output=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise Refuse(f"git {args[0]} failed: {p.stderr.strip()}")
    return p.stdout if p.returncode == 0 else ""


# --- where a push goes ------------------------------------------------------------------------------------

def github_repo(url):
    """'owner/name' when the address is a GitHub repository, else None."""
    m = (re.match(r"(?i)^(?:https?|ssh|git|git\+ssh)://(?:[^/@]*@)?(?:www\.|ssh\.)?github\.com(?::\d+)?/+([^/]+)/([^/]+?)/*$", url)
         or re.match(r"(?i)^(?:[^/@:]+@)?(?:ssh\.)?github\.com:/*([^/]+)/([^/]+?)/*$", url))
    if not m:
        return None
    return f"{m.group(1)}/{re.sub(r'(?i)(?:[.]wiki)?(?:[.]git)?$', '', m.group(2))}"


def is_local(url):
    """Whether git reads the address as a path on this machine (git's own rule, url_is_local_not_ssh)."""
    if re.match(r"(?i)^file://", url):
        return True
    if re.match(r"^[A-Za-z0-9][A-Za-z0-9+.-]*://", url) or re.match(r"^[A-Za-z0-9]+::", url):
        return False
    colon, slash = url.find(":"), url.find("/")
    return colon < 0 or 0 <= slash < colon


def target_state(url):
    """(state, what to call the target): local, private, bound, public or unknown."""
    if is_local(url):
        return "local", "a folder on this machine"
    repo = github_repo(url)
    if not repo:
        return "unknown", "a target that is not on GitHub"
    try:
        p = subprocess.run(["gh", "api", f"repos/{repo}"], capture_output=True, encoding="utf-8", timeout=30,
                           env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_HOST": "github.com"})
        data = json.loads(p.stdout) if p.returncode == 0 else None
        if data is not None:
            if data["private"] is not True:
                return "public", repo
            return ("bound" if TOPIC in (data.get("topics") or []) else "private"), repo
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        pass
    return "unknown", repo


def new_range(url, tips, remote_shas):
    """(git revision arguments for the commits the target lacks or None, the objects its refs point to).

    The target itself is asked what it has: tracking refs may describe another address or an old state."""
    try:
        p = subprocess.run(["git", "ls-remote", url], capture_output=True, encoding="utf-8", errors="replace",
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=60)
    except subprocess.TimeoutExpired:
        raise Refuse("the target did not say within a minute what it has") from None
    have = {line.split("\t")[0] for line in p.stdout.splitlines()} if p.returncode == 0 else set()
    have |= set(remote_shas)
    known = []
    for line in git("cat-file", "--batch-check=%(objecttype) %(objectname)",
                    stdin="".join(f"{s}^{{commit}}\n" for s in sorted(have))).splitlines():
        kind, _, sha = line.partition(" ")
        if kind == "commit":
            known.append(sha)
    revs = "".join(f"{t}\n" for t in tips) + "".join(f"^{s}\n" for s in known)
    new, edge = set(), []
    for line in git("rev-list", "--boundary", "--stdin", stdin=revs).splitlines():
        if line.startswith("-"):
            edge.append(line[1:])  # the target's newest commits below the new ones: all that must be left out
        else:
            new.add(line)
    # A tip the target has is left out: it can lie beside the edge, and its commits would then count as new.
    tips = [t for t in dict.fromkeys(tips) if t in new]
    return ([*tips, "--not", *edge] if edge else tips) or None, have


# --- the checks -------------------------------------------------------------------------------------------

def load_public_text():
    spec = importlib.util.spec_from_file_location("check_public_text", HERE / "check-public-text.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def config(root):
    """The settings `install` wrote next to the installed versions."""
    path = root / "config.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refuse(f"cannot read {path.name}: {e}; run push-check.py install again") from None


def new_tags(refs, have):
    """(tagger line, message) of each tag object that is pushed and that the target does not have."""
    for sha, _ref in refs:
        while sha not in have and git("cat-file", "-t", sha).strip() == "tag":
            head, _, message = git("cat-file", "tag", sha).partition("\n\n")
            yield next((ln for ln in head.split("\n") if ln.startswith("tagger ")), ""), message
            sha = re.match(r"object (\S+)", head).group(1)


def text_problems(cpt, refs, tags, revs, emails=()):
    """Findings of the public-text check, of ref names, tag messages and identities."""
    out = []

    def identity(where, name, email, always_fine=""):
        if cpt.names_in(f"{name} <{email}>", placeholders=False):
            out.append(f"{where}: [name] a private name (not shown)")
        elif emails and email.lower() not in emails and email != always_fine:
            out.append(f"{where}: [identity] an address that is not on your list (not shown)")

    for _sha, ref in refs:
        name = re.sub(r"^refs/(?:heads|tags|notes)/", "", ref)
        # The other text rules do not apply to a ref name: a branch may be named after a work item.
        if cpt.names_in(name, placeholders=False) or cpt.names_in(re.sub(r"[/_.-]+", " ", name), placeholders=False):
            out.append("(a branch or tag name): [name] a private name (not shown)")
    for tagger, message in tags:
        m = re.match(r"tagger (.*)<([^>]*)>", tagger)
        if m:
            identity("a tag's tagger", m.group(1).strip(), m.group(2))
        out += cpt.text_findings(message, lambda n: f"a tag message, line {n}", code_aware=False)
    if revs:
        for line in git("log", "--no-show-signature", "--encoding=UTF-8",
                        "--format=%H%x00author%x00%an%x00%ae%n%H%x00committer%x00%cn%x00%ce", *revs).split("\n")[:-1]:
            commit, role, name, email = line.split("\0")
            identity(f"commit {commit[:12]} {role}", name, email, GITHUB_COMMITTER if role == "committer" else "")
        out += cpt.check_new(".", revs)
    return out


def secret_problems(program, cpt, texts, revs):
    """Secrets in the new commits and in other (name, text) pairs that the old version of a file did not have.

    gitleaks can read git history itself, but then sees what `git log -p` prints under the user's settings, which
    can be nothing. Here it reads a folder with the old and new version of each changed file."""
    with tempfile.TemporaryDirectory(prefix="push-check-") as tmp:
        folder, numbers, versions = Path(tmp) / "files", {}, []

        def put(path, text, key=None):
            """Write a text under its number and its own path, by which the rules decide; return the number."""
            key = key or len(numbers)
            if key not in numbers:
                n = numbers[key] = len(numbers)
                parts = [p if p not in ("", ".", "..", ".git") else "_" for p in path.split("/")]
                target = folder.joinpath(str(n), *(FILE_TYPE.sub("_", p) for p in parts[:-1]),
                                         ARCHIVE_ENDING.sub("_", parts[-1]))
                target.parent.mkdir(parents=True)
                # The space: a text that starts like a binary file would be skipped.
                target.write_bytes(b" " + text.encode("utf-8", "replace"))
            return numbers[key]

        planted = put("planted", PLANTED + "\n")
        for where, text in texts:
            versions.append((where, put("message", text), []))
        if revs:  # without commits (text about to be posted) no repository is needed here
            with cpt.Objects(".") as objects:
                def put_blob(path, blob):
                    return put(path, cpt.decode(objects.read(blob)) or "", (path, blob))

                for sha, parents in cpt.commits(".", *revs):
                    versions.append((f"commit {sha[:12]} message", put("message", cpt.message(objects, sha)), []))
                    for rel, olds, mode, blob in cpt.own_changes(".", sha, parents):
                        if mode != cpt.GITLINK:
                            where = "(a file path that is not shown)" if cpt.names_in(rel) else cpt.printable(rel)
                            versions.append((f"commit {sha[:12]} {where}", put_blob(rel, blob),
                                             [put_blob(old, b) for old, m, b in olds if m != cpt.GITLINK]))
        found = run_gitleaks(program, folder, Path(tmp) / "report.json")
    if not found[planted]:
        raise Refuse("gitleaks did not find the example planted for it")
    out = []
    for where, new, olds in versions:
        known = collections.Counter()
        for old in olds:
            known |= collections.Counter((rule, secret) for rule, secret, _line in found[old])
        for rule, secret, line in found[new]:
            if known[rule, secret] > 0:
                known[rule, secret] -= 1
            else:
                out.append(f"{where}:{line}: [secret] {rule} (not shown)")
    return out


def run_gitleaks(program, folder, report):
    """{number of the file: [(rule, secret, line)]} for a folder of <number>/<path>."""
    if not os.access(program, os.X_OK):
        raise Refuse("gitleaks is not installed; run push-check.py install again")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GITLEAKS_")}
    env["GITLEAKS_CONFIG_TOML"] = "[extend]\nuseDefault = true\n"
    p = subprocess.run([program, "dir", "--no-banner", "--no-color", "--exit-code", "3", "--log-level", "error",
                        "--report-format", "json", "--report-path", str(report), "."],
                       cwd=folder, env=env, capture_output=True, encoding="utf-8", errors="replace")
    # 3 is a finding, and there is always the planted one; some errors are only said on standard error.
    if p.returncode not in (0, 3) or "ERR" in p.stderr:
        raise Refuse(f"gitleaks could not finish: {p.stderr.strip()[-400:]}")
    found = collections.defaultdict(list)
    for f in json.loads(report.read_text(encoding="utf-8")) if report.is_file() else ():
        found[int(f["File"].split("/")[0])].append((f["RuleID"], f["Secret"], f["StartLine"]))
    return found


# --- pull requests only -------------------------------------------------------------------------------------

# Run by the Python that `install` ran under: the `python3` of a push may be one without PyYAML.
READ_LIST = "import json, sys, yaml; print(json.dumps(yaml.safe_load(open(sys.argv[1], encoding='utf-8')), default=str))"


OWNER_NAME = re.compile(r"[\w.-]+/(?!.*\.git$)[\w.-]+")


def pr_only_branches(cfg):
    """{'owner/name' in lower case: its main branches} of the repositories that take pull requests only."""
    try:
        # From "/": `-c` imports from the current folder first, and that is the pushed clone.
        p = subprocess.run([cfg["python"], "-c", READ_LIST, cfg["pr_only"]], capture_output=True, encoding="utf-8",
                           errors="replace", timeout=30, cwd="/")
        if p.returncode != 0:
            raise Refuse((p.stderr.strip().splitlines() or ["no reason given"])[-1])
        found = collections.defaultdict(set)
        projects = json.loads(p.stdout)["projects"]
        if not isinstance(projects, list):
            raise Refuse("projects is not a list")
        for project in projects:
            publish = project.get("publish") or {}
            if str(publish.get("mode")).lower() == "pr" and publish.get("remote"):
                if not OWNER_NAME.fullmatch(publish["remote"]):
                    raise Refuse("a remote in it is not written as owner/name")  # it would never match a push
                found[publish["remote"].lower()].add(publish.get("base") or "main")
    except (Refuse, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as e:
        raise Refuse(f"cannot read the --pr-only list: {reason(e)}") from None
    for repo in cfg.get("direct_ok", []):
        found.pop(repo, None)
    return found


def direct_push_problem(url, changed):
    """Why a push that changes or deletes these existing refs needs a pull request instead, or None."""
    repo = github_repo(url)
    branches = {ref[len("refs/heads/"):] for ref in changed if ref.startswith("refs/heads/")}
    if not repo or not branches or re.search(r"(?i)\.wiki(?:\.git)?/*$", url):
        return None
    try:
        cfg = config(HERE.parent.parent)
        if not cfg.get("pr_only") or repo.lower() in cfg.get("direct_ok", []):
            return None
        closed = pr_only_branches(cfg).get(repo.lower(), set()) & branches
    except Refuse as e:
        return f"{e}, so pushes to main and master are refused" if branches & {"main", "master"} else None
    return f"{min(closed)} of this repository changes only through a pull request" if closed else None


def cmd_hook(a):
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"  # a local `git replace` must not hide what the push sends
    refs, remote_shas, changed, unseen = [], [], [], False
    for line in sys.stdin.buffer.read().decode("utf-8", "replace").split("\n"):
        if not line.strip():
            continue
        # From the right: the local ref comes first, as the user typed it, and may hold spaces (:/some text).
        sha, ref, remote_sha = line.rsplit(" ", 3)[-3:]
        if remote_sha.strip("0"):
            remote_shas.append(remote_sha)
            changed.append(ref)
            unseen = unseen or not git("cat-file", "-t", remote_sha, check=False)
        if sha.strip("0"):  # else a deletion
            refs.append((sha, ref))
    problem = direct_push_problem(a.url, changed)
    if problem:
        print(printable(None, f"push-check: refused, nothing was pushed ({problem})."), file=sys.stderr)
        print("  Push a branch and open a pull request: git push origin HEAD:refs/heads/<branch>", file=sys.stderr)
        return 1
    if not refs:
        return 0
    state, target = target_state(a.url)
    if state in ("local", "private"):
        return 0
    why = {"public": f"{target} is public", "bound": f"{target} is marked {TOPIC}",
           "unknown": f"could not ask GitHub about {target}, so it is treated as public"}[state]
    cpt = None
    try:
        root = HERE.parent.parent  # <dest>/versions/<commit>/push-check.py
        cfg = config(root)
        cpt = load_public_text()
        if cfg["names"] != "none":
            names = Path(cfg["names"])
            if not names.is_file():
                raise Refuse("the private-name list is missing")
            os.environ["PRIVATE_NAMES"] = names.read_text(encoding="utf-8-sig")
            if not os.environ["PRIVATE_NAMES"].strip():
                raise Refuse("the private-name list is empty")
            if os.environ["PRIVATE_NAMES"].strip() == "none":
                raise Refuse("the private-name list holds only the word none; a machine without a list is "
                             "installed with --names none")
            cpt.load_names(".")
            del os.environ["PRIVATE_NAMES"]
        tips = []
        for sha, _ref in refs:
            commit = git("rev-parse", "--verify", "-q", sha + "^{commit}", check=False).strip()
            if not commit:
                raise Refuse("a pushed ref does not point to a commit; push it with --no-verify if that is meant")
            tips.append(commit)
        revs, have = new_range(a.url, tips, remote_shas)
        tags = list(new_tags(refs, have))
        problems = text_problems(cpt, refs, tags, revs, cfg["emails"])
        if revs or tags:
            problems += secret_problems(gitleaks_path(root), cpt, [("a tag message", m) for _t, m in tags], revs)
    except Exception as e:  # whatever went wrong, the push was not checked
        problems = [f"the check could not run: {reason(e)}"]
    if not problems:
        return 0
    lines = [f"push-check: refused, nothing was pushed ({why})."]
    lines += [f"  {line}" for p in problems for line in p.splitlines()]
    if unseen:
        lines.append("  The target has commits this clone does not: run `git fetch` first, then push again.")
    lines.append("  Change the commits (git commit --amend, git rebase) and push again.")
    if cpt and cpt.names_in(lines[0]):  # the target's own name
        lines[0] = "push-check: refused, nothing was pushed."
    for line in lines:
        print(printable(cpt, line), file=sys.stderr)
    return 1


def reason(e):
    return str(e) if isinstance(e, (Refuse, RuntimeError)) else getattr(e, "strerror", None) or type(e).__name__


def printable(cpt, line):
    if cpt and cpt.names_in(line):  # in a path that git or gitleaks prints
        return "  (a line that holds a private name is not shown)"
    return line.encode("ascii", "backslashreplace").decode()


# --- on GitHub ----------------------------------------------------------------------------------------------

def event_parts(event):
    """(revision arguments or None, [(sha, ref)], [(name, text)]) of a GitHub event."""
    def known(sha):
        return bool(sha.strip("0")) and git("cat-file", "-t", sha, check=False).strip() == "commit"

    pr = event.get("pull_request")
    if pr:
        base, head = pr["base"]["sha"], pr["head"]["sha"]
        if not known(base) or not known(head):
            raise Refuse("the pull request's commits are not here: check out with fetch-depth: 0")
        return ([head, "--not", base], [(head, "refs/heads/" + pr["head"]["ref"])],
                [("the pull request's title", pr["title"]), ("the pull request's body", pr["body"] or "")])
    if "before" in event and "after" in event:  # a push
        if not event["after"].strip("0"):
            return None, [], []  # a deletion
        # A new branch, or one whose old commits are gone after a forced push: everything counts as new.
        return ([event["after"], *(["--not", event["before"]] if known(event["before"]) else [])],
                [(event["after"], event["ref"])], [])
    return ["HEAD"], [], []


def cmd_ci(a):
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    cpt, problems, note, count, ran = None, [], "", 0, False
    try:
        cpt = load_public_text()
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        head = ((event.get("pull_request") or {}).get("head") or {}).get("repo") or {}
        if os.environ.get("PRIVATE_NAMES", "").strip():
            note = cpt.load_names(".").strip(" ()")
        elif "pull_request" in event and head.get("full_name", "").lower() != os.environ["GITHUB_REPOSITORY"].lower():
            note = "no private names"
            print("::warning::GitHub gives no secrets to a pull request from a fork, so private names were not looked "
                  "for. Run the check with the names before merging.")
        else:
            raise Refuse("there is no private-name list. Add it to the repository as the secret PRIVATE_NAMES, one name "
                         "per line; pull requests by Dependabot need it as a Dependabot secret too")
        os.environ.pop("PRIVATE_NAMES", None)
        revs, refs, texts = event_parts(event)
        count = int(git("rev-list", "--count", *revs)) if revs else 0
        problems = text_problems(cpt, refs, [], revs if count else None)
        for where, text in texts:
            problems += cpt.text_findings(text, lambda n, where=where: f"{where}, line {n}", code_aware=False)
        with tempfile.TemporaryDirectory(prefix="push-check-") as tmp:
            program = a.gitleaks or str(Path(tmp) / "gitleaks")
            if not a.gitleaks:
                fetch_gitleaks(Path(program))
            problems += secret_problems(program, cpt, texts, revs if count else None)
        failed = [p for p in problems if a.strict or PRIVATE.search(p)]
        ran = True
    except Exception as e:  # whatever went wrong, nothing was checked
        problems = failed = [f"the check could not run: {reason(e)}"]
    # Paths and commit text come from the pull request: no line of them may be read as a workflow command.
    token = secrets.token_hex(16)
    print(f"::stop-commands::{token}")
    for p in problems:
        for line in p.splitlines():
            print(printable(cpt, f"{'FAIL' if p in failed else 'note'} {line}"))
    print(f"::{token}::")
    print(f"public-scan: {len(failed)} to fix, {len(problems) - len(failed)} to look at, in {count} commit(s)"
          + (f" ({note})" if note else ""))
    if not ran:
        print("::error::public-scan could not run, so nothing was checked. The log says why.")
    elif failed:
        print("::error::public-scan failed. What it found is public already: replace a secret at its provider first, "
              "then remove the text and rewrite the branch.")
    return 1 if failed else 0


# --- text about to be posted -------------------------------------------------------------------------------

def cmd_text(a):
    state, target = target_state(f"https://github.com/{a.repo}.git")
    if state in ("local", "private"):
        return 0
    try:
        texts = json.loads(sys.stdin.read() or "[]")
        if not isinstance(texts, list) or not all(isinstance(x, dict) and isinstance(x.get("text"), str)
                                                  for x in texts):
            raise Refuse("standard input is not a list of {\"where\", \"text\"}")
        root = HERE.parent.parent if (HERE.parent.parent / "config.json").is_file() else default_dest()
        cfg, cpt = config(root), load_public_text()
        if cfg["names"] != "none":
            names = Path(cfg["names"])
            if not names.is_file():
                raise Refuse("the private-name list is missing")
            os.environ["PRIVATE_NAMES"] = names.read_text(encoding="utf-8-sig")
            if not os.environ["PRIVATE_NAMES"].strip():
                raise Refuse("the private-name list is empty")
            if os.environ["PRIVATE_NAMES"].strip() == "none":
                raise Refuse("the private-name list holds only the word none; a machine without a list is "
                             "installed with --names none")
            cpt.load_names(".")
            del os.environ["PRIVATE_NAMES"]
        pairs = [(str(x.get("where") or "the text"), x["text"]) for x in texts]
        problems = []
        for where, text in pairs:
            problems += cpt.text_findings(text, lambda n, where=where: f"{where}, line {n}", code_aware=False)
        if pairs:
            problems += secret_problems(gitleaks_path(root), cpt, pairs, None)
    except Exception as e:  # whatever went wrong, the text was not checked
        print(printable(None, f"push-check: the text could not be checked: {reason(e)}"), file=sys.stderr)
        return 2
    if not problems:
        return 0
    why = {"public": "the repository is public", "bound": f"the repository is marked {TOPIC}",
           "unknown": "GitHub did not say whether the repository is private, so it is treated as public"}[state]
    print(f"push-check: this text would be public ({why}):", file=sys.stderr)
    for p in problems:
        for line in p.splitlines():
            print(printable(cpt, f"  {line}"), file=sys.stderr)
    return 1


# --- install, status, uninstall -----------------------------------------------------------------------------

def default_dest():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "push-check"


def global_hooks_path():
    return git("config", "--global", "--type=path", "--get", "core.hooksPath", check=False).strip()


def gitleaks_path(root):
    return root / "bin" / f"gitleaks-{GITLEAKS_VERSION}"


def gitleaks_works(program):
    try:
        p = subprocess.run([program, "version"], capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        return p.returncode == 0 and GITLEAKS_VERSION in p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def fetch_gitleaks(target):
    """Download the pinned release, compare its checksum, and put the program at `target`."""
    arch = ARCH.get(platform.machine().lower())
    if sys.platform != "linux" or not arch:
        raise Refuse(f"no pinned gitleaks for {sys.platform} {platform.machine()}")
    url = (f"https://github.com/gitleaks/gitleaks/releases/download/v{GITLEAKS_VERSION}/"
           f"gitleaks_{GITLEAKS_VERSION}_linux_{arch}.tar.gz")
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != GITLEAKS_SHA256[arch]:
        raise Refuse("the downloaded gitleaks does not match its pinned checksum")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        program = tar.extractfile("gitleaks").read()
    write(target, program, 0o755)


def write(path, data, mode=0o644):
    """Write a file in one step, so a push that runs meanwhile sees the old one or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def cmd_install(a):
    dest = Path(a.dest).expanduser().absolute()
    hooks = dest / "hooks"
    current = global_hooks_path()
    if current and Path(current).expanduser() != hooks:
        raise Refuse(f"core.hooksPath is already set to {current}; remove it first (git config --global --unset core.hooksPath)")
    before = config(dest) if (dest / "config.json").is_file() else {}
    names = a.names or before.get("names")
    if not names:
        raise Refuse("say which private names to look for: --names FILE, or --names none")
    emails = before.get("emails", []) if a.email is None else sorted({e.lower() for e in a.email} - {"none"})
    if names != "none":
        names = str(Path(names).expanduser().absolute())
        if not Path(names).is_file():
            raise Refuse(f"no such file: {names}")
    pr_only = a.pr_only or before.get("pr_only", "none")
    direct_ok = (before.get("direct_ok", []) if a.direct_ok is None
                 else sorted({r.lower() for r in a.direct_ok} - {"none"}))
    if any(not OWNER_NAME.fullmatch(r) for r in direct_ok):
        raise Refuse("--direct-ok takes OWNER/NAME")
    if pr_only == "none" and a.direct_ok and direct_ok:
        raise Refuse("--direct-ok needs a --pr-only list")
    settings = {"names": names, "emails": emails}
    if pr_only != "none":
        settings |= {"pr_only": str(Path(pr_only).expanduser().absolute()), "direct_ok": direct_ok,
                     "python": sys.executable}
        pr_only_branches(settings)  # a list that cannot be read is refused here, not at the next push
    # The committed files, never the working tree: what runs can be named by its commit.
    commit = git("-C", str(HERE), "rev-parse", "HEAD").strip()
    version = dest / "versions" / commit
    for name in FILES:
        write(version / name, git("-C", str(HERE), "show", f"{commit}:./{name}").encode("utf-8"), 0o755)
    if not gitleaks_works(gitleaks_path(dest)):
        fetch_gitleaks(gitleaks_path(dest))
    write(dest / "config.json", json.dumps(settings, indent=2).encode() + b"\n", 0o600)
    dispatch = DISPATCH.format(check=shlex.quote(str(version / "push-check.py"))).encode()
    for name in PASSED_ON:
        write(hooks / name, dispatch, 0o755)
    git("config", "--global", "core.hooksPath", str(hooks))
    print(f"push-check {commit[:12]} is on for every clone of this user ({hooks})")
    return 0


def cmd_uninstall(a):
    hooks = Path(a.dest).expanduser().absolute() / "hooks"
    current = global_hooks_path()
    if current and Path(current).expanduser() == hooks:
        git("config", "--global", "--unset", "core.hooksPath")
        print("push-check is off")
    else:
        print("push-check was not on")
    return 0


def clones(folder):
    """Each clone, worktree and bare repository under the folder."""
    for top, dirs, files in os.walk(folder):
        if ".git" in dirs or ".git" in files:
            yield Path(top)
        elif "HEAD" in files and "objects" in dirs and "refs" in dirs:
            yield Path(top)
            dirs[:] = []
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".venv")]


def cmd_status(a):
    ok = True
    hooks = global_hooks_path()
    script = Path(hooks).expanduser() / "pre-push" if hooks else None
    m = re.search(r"python3 (.*/versions/([0-9a-f]+)/push-check\.py'?) hook",
                  script.read_text(encoding="utf-8", errors="replace")) if script and script.is_file() else None
    if m:
        print(f"on: version {m.group(2)[:12]}, {hooks}")
        dispatch = DISPATCH.format(check=m.group(1))
        for name in PASSED_ON:
            hook = script.with_name(name)
            if not os.access(hook, os.X_OK) or hook.read_text(encoding="utf-8", errors="replace") != dispatch:
                print(f"changed or missing: {hook}; run push-check.py install again")
                ok = False
        try:
            cfg = config(script.parent.parent)
            if cfg.get("pr_only"):
                print(f"pull requests only: {len(pr_only_branches(cfg))} repositories; direct pushes allowed: "
                      f"{', '.join(cfg.get('direct_ok', [])) or 'none'}")
        except Refuse as e:
            print(e)
            ok = False
    else:
        print("off: run push-check.py install")
        ok = False
    seen = set()
    for folder in a.folders:
        for clone in clones(folder):
            common = git("-C", str(clone), "rev-parse", "--path-format=absolute", "--git-common-dir", check=False).strip()
            # The value in force there: from the clone, one worktree of it, or a file that its config includes.
            own = git("-C", str(clone), "config", "--type=path", "--get", "core.hooksPath", check=False).strip()
            if not common or (common, own) in seen:
                continue
            first = all(c != common for c, _own in seen)
            seen.add((common, own))
            urls = git("-C", str(clone), "remote", "-v", check=False).splitlines()
            if all(is_local(u.split("\t", 1)[1].rsplit(" ", 1)[0]) for u in urls if "\t" in u):
                continue  # no remote, or only folders on this machine: nothing to make public
            if own != hooks:
                print(f"not reached: {clone} sets core.hooksPath to {own}")
                ok = False
            for name in NOT_PASSED_ON if first else ():
                if os.access(Path(common) / "hooks" / name, os.X_OK):
                    print(f"hook not run: {clone} has a {name} hook")
                    ok = False
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("install", help="install or update, and turn on")
    p.add_argument("--names", help="file with private names, one per line; or none")
    p.add_argument("--email", action="append", help="an address commits may carry (repeatable); none: any")
    p.add_argument("--pr-only", metavar="FILE", help="list of the repositories whose main branch takes pull requests "
                   "only; or none")
    p.add_argument("--direct-ok", action="append", metavar="OWNER/NAME", help="a listed repository that takes direct "
                   "pushes all the same (repeatable); or none")
    p.add_argument("--dest", default=str(default_dest()))
    p.set_defaults(fn=cmd_install)
    p = sub.add_parser("uninstall", help="turn off")
    p.add_argument("--dest", default=str(default_dest()))
    p.set_defaults(fn=cmd_uninstall)
    p = sub.add_parser("status", help="what is on, and which clones are not reached")
    p.add_argument("folders", nargs="*", metavar="FOLDER")
    p.set_defaults(fn=cmd_status)
    p = sub.add_parser("hook", help="run by git before a push")
    p.add_argument("remote")
    p.add_argument("url")
    p.set_defaults(fn=cmd_hook)
    p = sub.add_parser("text", help="check text about to be posted (JSON on standard input)")
    p.add_argument("--repo", required=True, metavar="OWNER/NAME")
    p.set_defaults(fn=cmd_text)
    p = sub.add_parser("ci", help="run by a workflow on GitHub")
    p.add_argument("--strict", action="store_true", help="every finding fails the run")
    p.add_argument("--gitleaks", metavar="FILE", help="use this program, do not download the pinned one")
    p.set_defaults(fn=cmd_ci)
    a = ap.parse_args(argv)
    # Leave through the normal exit, which removes the temporary folder.
    for s in (signal.SIGTERM, signal.SIGHUP):  # windows-footgun: ok (Linux only, see fetch_gitleaks)
        if signal.getsignal(s) == signal.SIG_DFL:
            signal.signal(s, lambda *_: sys.exit(1))
    try:
        return a.fn(a)
    except KeyboardInterrupt:
        return 1
    except (Refuse, OSError) as e:
        print(f"push-check: {e}", file=sys.stderr)
        return 1 if a.cmd == "hook" else 2


if __name__ == "__main__":
    sys.exit(main())
