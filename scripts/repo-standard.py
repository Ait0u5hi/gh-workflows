#!/usr/bin/env python3
"""The repository standard: start a repo from it, and check that a repo still meets it.

    repo-standard.py init  ROOT [--name NAME] [--contact EMAIL] [--python] [--dry-run] [--ref REF]
    repo-standard.py check ROOT [--json]

`init` copies every standard file this library ships into ROOT and never overwrites a file that is already
there, in any of the places GitHub accepts it: CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, CODEOWNERS, the pull
request and issue templates, Dependabot, the zizmor config, a contributor mapping for the repo's commit email, and
the caller workflows (PR checks, public scan, dependency review, CodeQL, and OSV and the quality ratchet for a Python
repo). The files come from this
library's `origin/main` commit and every reusable-workflow reference is pinned to that commit, so what is copied
is what is pinned, and the pin is a commit GitHub has. It then lists what is left to do by hand: placeholders
(`{{...}}`), the licence, repository secrets, workflows the new ones replace, the ratchet baseline.

`check` refuses (exit 1) a repo that:
  - lacks a required file, or has it empty, as a folder or as a link (CONTRIBUTING, CODE_OF_CONDUCT, SECURITY,
    LICENSE, the pull request template, CODEOWNERS, Dependabot; each in any place GitHub reads it);
  - has a CONTRIBUTING that does not link the shared contribution standard (outside an HTML comment);
  - still holds a `{{PLACEHOLDER}}` outside a code block in those files, the README or the copied workflows;
  - does not run a required check from this library (any owner other than Ait0u5hi does not count) on
    `pull_request`, in blocking mode: public-scan, pr-title, pr-body, agent-footer, contributor-check,
    windows-footguns, repo-docs and doc-commands, and for a repo with Python also osv and quality-ratchet (those
    two may report only). A check switched off with an `if:`, `continue-on-error`, or reusable-pr-checks.yml's
    `skip:` / `repo-docs-skip:` inputs does not count.
Advised, printed but never refused: codeql, dependency-review, issue templates, and removing pr-format.yml or
pr-governance.yml beside pr-checks.yml (they would run the same checks twice).

Run `init` when a repo is created and `check` before its first push. There is no CI entry point yet.

Exit 0 = meets the standard (check) or done (init). Exit 1 = gaps, or init could not write. Exit 2 = bad usage.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

LIBRARY = Path(__file__).resolve().parents[1]
OWNER = "Ait0u5hi"
STANDARD_URL = "gh-workflows/blob/main/docs/CONTRIBUTION-STANDARD.md"
REUSABLE_REF = re.compile(r"(Ait0u5hi/gh-workflows/\.github/workflows/reusable-[\w-]+\.yml)@[\w.\-]+")
USES = re.compile(r"^(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)/(?P<path>[^@]+)@(?P<ref>\S+)$")
GOOD_REF = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64}|v2|main)$")  # a commit, or the current major or main
PLACEHOLDER = re.compile(r"\{\{[A-Z][A-Z_]*[^}]*\}\}")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.DOTALL | re.MULTILINE)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "build", "dist", ".tox", ".mypy_cache",
             ".cache", ".ruff_cache", ".pytest_cache"}

# target in the repo -> (template, the other places GitHub reads the same file)
BASE_FILES = {
    "CONTRIBUTING.md": ("CONTRIBUTING.md", [".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md"]),
    "CODE_OF_CONDUCT.md": ("CODE_OF_CONDUCT.md", [".github/CODE_OF_CONDUCT.md", "docs/CODE_OF_CONDUCT.md"]),
    "SECURITY.md": ("SECURITY.md", [".github/SECURITY.md", "docs/SECURITY.md"]),
    ".github/PULL_REQUEST_TEMPLATE.md": ("PULL_REQUEST_TEMPLATE.md",
                                         [".github/pull_request_template.md", "PULL_REQUEST_TEMPLATE.md",
                                          "pull_request_template.md", "docs/PULL_REQUEST_TEMPLATE.md",
                                          "docs/pull_request_template.md"]),
    ".github/ISSUE_TEMPLATE/bug_report.md": ("ISSUE_TEMPLATE/bug_report.md", []),
    ".github/ISSUE_TEMPLATE/feature_request.md": ("ISSUE_TEMPLATE/feature_request.md", []),
    ".github/dependabot.yml": ("dependabot.yml", [".github/dependabot.yaml"]),
    ".github/zizmor.yml": ("zizmor.yml", [".github/zizmor.yaml"]),
    ".github/workflows/pr-checks.yml": ("pr-checks.yml", []),
    ".github/workflows/public-scan.yml": ("public-scan.yml", []),
    ".github/workflows/dependency-review.yml": ("dependency-review.yml", []),
    ".github/workflows/codeql.yml": ("codeql.yml", []),
}
PYTHON_FILES = {
    ".github/workflows/osv.yml": ("osv.yml", []),
    ".github/workflows/quality-ratchet.yml": ("quality-ratchet.yml", []),
}
CODEOWNERS = (".github/CODEOWNERS", ["CODEOWNERS", "docs/CODEOWNERS"])
CODEOWNERS_TEXT = f"# Every change is reviewed by the maintainer.\n* @{OWNER}\n"

REQUIRED_FILES = {  # name -> (other places, why)
    "CONTRIBUTING.md": (BASE_FILES["CONTRIBUTING.md"][1], "how to contribute; links the shared standard"),
    "CODE_OF_CONDUCT.md": (BASE_FILES["CODE_OF_CONDUCT.md"][1], "the behavioural baseline"),
    "SECURITY.md": (BASE_FILES["SECURITY.md"][1], "where to report a vulnerability privately"),
    "LICENSE": (["LICENSE.md", "LICENSE.txt", "COPYING"], "what others may do with the code (init does not choose one)"),
    ".github/PULL_REQUEST_TEMPLATE.md": (BASE_FILES[".github/PULL_REQUEST_TEMPLATE.md"][1],
                                         "the six-section pull request template"),
    ".github/CODEOWNERS": (CODEOWNERS[1], "who reviews each change"),
    ".github/dependabot.yml": ([".github/dependabot.yaml"], "keeps SHA-pinned actions current"),
}
ADVISED_FILES = {".github/ISSUE_TEMPLATE": "issue templates make reports actionable"}

REQUIRED_CHECKS = {  # check id -> the workflow file init adds for it
    "public-scan": "public-scan.yml",
    "pr-title": "pr-checks.yml",
    "pr-body": "pr-checks.yml",
    "agent-footer": "pr-checks.yml",
    "contributor-check": "pr-checks.yml",
    "windows-footguns": "pr-checks.yml",
    "repo-docs": "pr-checks.yml",
    "doc-commands": "pr-checks.yml",
}
PYTHON_CHECKS = {"osv": "osv.yml", "quality-ratchet": "quality-ratchet.yml"}  # report-only by design
ADVISED_CHECKS = {"codeql": "codeql.yml", "dependency-review": "dependency-review.yml"}
BLOCKING = {"enforce", "conditional"}
SKIP_INPUT_NAMES = {"windows-footguns": "crossplatform-lint"}  # check id -> its name in pr-checks' `skip:`

# What a template's copy-me note told the reader to do, kept as a to-do when the note is stripped.
TODO_NOTES = {
    "public-scan.yml": "repository secret PRIVATE_NAMES: the private-name list (the hub's sync sends it to public "
                       "repos); the public scan fails every run without it",
    "pr-checks.yml": "repository secret PR_FORBIDDEN_WORDS: words the PR body check refuses (a secret, never a "
                     "variable: inputs show in public logs)",
    "quality-ratchet.yml": "commit a baseline: python3 <gh-workflows>/scripts/quality-ratchet.py update --accept-new "
                           "<paths>, then set enforce: true once report-mode runs show no false positives",
}
REPLACED_BY_PR_CHECKS = (".github/workflows/pr-format.yml", ".github/workflows/pr-governance.yml")


def present(root: Path, name: str, others=()) -> Path | None:
    """A good copy under one of the file's names, or None. Good: a non-empty regular file in the repo, not a link.

    Copies with the same file name are places, and GitHub shows the first one present (.github/, then the root,
    then docs/), so a good copy behind an empty or linked one does not count. Different names (LICENSE.md, COPYING)
    are alternatives: any one of them that is good counts."""
    groups: dict[str, list[str]] = {}
    for rel in (name, *others):
        groups.setdefault(Path(rel).name.lower(), []).append(rel)
    for places in groups.values():
        for rel in sorted(places, key=lambda r: not r.startswith(".github/")):
            path = root / rel
            if not (path.exists() or path.is_symlink()):
                continue
            if (not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(root.resolve())
                    and path.stat().st_size > 0):
                return path
            break  # the copy GitHub shows is not good; the places behind it do not count
    return None


def taken(root: Path, name: str, others=()) -> bool:
    """Something is already at one of the places (a file, folder or link, even a dangling one)."""
    return any((root / rel).exists() or (root / rel).is_symlink() for rel in (name, *others))


def has_python(root: Path) -> bool:
    for path in root.rglob("*.py"):
        if not SKIP_DIRS.intersection(path.relative_to(root).parts):
            return True
    return False


def git(*args: str) -> str:
    out = subprocess.run(["git", "-C", str(LIBRARY), *args], capture_output=True, text=True, encoding="utf-8",
                         timeout=60, check=False)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f"git {args[0]} failed")
    return out.stdout


def library_commit(ref: str = "origin/main") -> str:
    """The commit to copy from and pin to. origin/main by default: a commit GitHub has, so a caller pinned to it
    resolves; another ref (tests) may name a commit GitHub never saw."""
    try:
        sha = git("rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"repo-standard: cannot read {ref} of this gh-workflows clone ({exc}); "
                         "run `git fetch origin main` in it") from None
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise SystemExit(f"repo-standard: {ref} is not a commit")
    return sha


def template_text(sha: str, template: str) -> str:
    try:
        return git("show", f"{sha}:templates/{template}")
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"repo-standard: commit {sha[:12]} has no templates/{template} ({exc})") from None


def contact_default(sha: str) -> str:
    found = re.search(r"enforcement at \*\*([^*\s]+@[^*\s]+)\*\*", git("show", f"{sha}:CODE_OF_CONDUCT.md"))
    return found.group(1) if found else ""


def strip_note(text: str) -> str:
    """Remove the template's own copy-me note: a leading HTML comment, or the leading # block of a workflow."""
    if text.startswith("<!--"):
        end = text.find("-->")
        if end != -1 and "Copy to" in text[:end]:
            text = text[end + 3:].lstrip("\n")
    lines = text.splitlines(keepends=True)
    if lines and lines[0].startswith("# Copy to"):
        while lines and lines[0].startswith("#"):
            lines.pop(0)
    return "".join(lines).lstrip("\n")


def render(text: str, sha: str, contact: str, name: str) -> str:
    text = REUSABLE_REF.sub(lambda m: f"{m.group(1)}@{sha}", strip_note(text))
    if contact:
        text = text.replace("{{CONTACT_EMAIL}}", contact)
    if name:
        text = text.replace("{{REPO_NAME}}", name)
    return text


def template_names() -> set[str]:
    """The placeholder names the templates use, such as SETUP_COMMANDS."""
    names = set()
    for path in (LIBRARY / "templates").rglob("*"):
        if path.is_file():
            names |= {_name(p) for p in PLACEHOLDER.findall(path.read_text(encoding="utf-8", errors="replace"))}
    return names


def _name(found: str) -> str:
    return found[2:].split(":")[0].split("}")[0].strip()


def placeholders(text: str, known: set[str] | None = None) -> list[str]:
    """Placeholders left in the text: a name a template uses counts anywhere, even in a code block (the
    CONTRIBUTING template keeps two there); any other {{NAME}} counts only outside code blocks, where a doc
    example cannot be."""
    known = template_names() if known is None else known
    found = {_name(p) for p in PLACEHOLDER.findall(text) if _name(p) in known}
    found |= {_name(p) for p in PLACEHOLDER.findall(FENCE.sub("", text))}
    return sorted("{{" + n + "}}" for n in found)


EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def repo_email(root: Path) -> str:
    """The repo's commit email, only when it is a GitHub noreply address: any other one would become a file name in
    a repo that may be public, so it is left to the author to map by hand."""
    out = subprocess.run(["git", "-C", str(root), "config", "user.email"], capture_output=True, text=True,
                         encoding="utf-8", timeout=30, check=False)
    email = out.stdout.strip()
    ok = out.returncode == 0 and EMAIL.fullmatch(email) and email.endswith("@users.noreply.github.com")
    return email if ok else ""


def cmd_init(a) -> int:
    root = Path(a.root).resolve()
    python = a.python or has_python(root)
    sha = library_commit(a.ref)
    contact = a.contact or contact_default(sha)
    plan = {**BASE_FILES, **(PYTHON_FILES if python else {})}
    writes, kept, todo = [], [], []
    for target, (template, others) in plan.items():
        if taken(root, target, others):
            kept.append(target)
            continue
        text = render(template_text(sha, template), sha, contact, a.name or root.name)
        writes.append((target, text))
        todo += [f"{target}: write {p}" for p in placeholders(text)]
        if template in TODO_NOTES:
            todo.append(TODO_NOTES[template])
    if taken(root, *CODEOWNERS):
        kept.append(CODEOWNERS[0])
    else:
        writes.append((CODEOWNERS[0], CODEOWNERS_TEXT))
    if a.email and not EMAIL.fullmatch(a.email):
        print(f"repo-standard: --email {a.email!r} is not an email address; nothing was written", file=sys.stderr)
        return 1
    email = a.email or repo_email(root)
    if email:  # the contributor check reads the caller repo's own mapping
        mapping = f"contributors/emails/{email}"
        if taken(root, mapping):
            kept.append(mapping)
        else:
            writes.append((mapping, f"# maintainer\n{a.login}\n"))
    else:
        todo.append("contributors/emails/<commit email>: map each author email to a login (the contributor check "
                    "refuses unmapped authors); init maps only a noreply address by itself, or the one --email names")
    # Check every destination before writing any, so a blocked path never leaves half a setup.
    for target, _ in writes:
        dest = root / target
        if root not in dest.resolve().parents:
            print(f"repo-standard: {target} would land outside the repo; nothing was written", file=sys.stderr)
            return 1
        for parent in [p for p in dest.parents if p != root and root in p.parents]:
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                print(f"repo-standard: {parent.relative_to(root)} is in the way of {target}; nothing was written",
                      file=sys.stderr)
                return 1
    verb = "would write" if a.dry_run else "wrote"
    for target, text in writes:
        if not a.dry_run:
            dest = root / target
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(dest, "x", encoding="utf-8", newline="\n") as f:  # "x": never replace a file
                f.write(text)
        print(f"{verb}  {target}")
    for target in kept:
        print(f"kept   {target} (already there)")
    if not present(root, "LICENSE", REQUIRED_FILES["LICENSE"][0]):
        todo.append("LICENSE: choose a licence and add it (Apache-2.0 is the default for new public repos)")
    if any(t == ".github/workflows/pr-checks.yml" for t, _ in writes):
        todo += [f"{old}: delete it; pr-checks.yml runs the same checks" for old in REPLACED_BY_PR_CHECKS
                 if (root / old).exists()]
    if todo:
        print("\nStill to do by hand:")
        for item in todo:
            print(f"  {item}")
    print(f"\nFiles from gh-workflows {sha[:12]} ({a.ref}); reusable workflows pinned to it. "
          f"Then: repo-standard.py check {a.root}")
    return 0


def load_matrix():
    spec = importlib.util.spec_from_file_location("checks_matrix", LIBRARY / "scripts" / "checks_matrix.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def on_pull_request(data: dict) -> bool:
    on = data.get("on", data.get(True))  # YAML 1.1 reads a bare `on:` key as True
    if isinstance(on, str):
        return on == "pull_request"
    if isinstance(on, list):
        return "pull_request" in on
    return isinstance(on, dict) and "pull_request" in on


def workflow_facts(matrix, root: Path) -> dict:
    """Per workflow file: does it run on pull_request, which (owner, entry) it calls, and what pr-checks skips."""
    facts = {}
    wf_dir = root / ".github" / "workflows"
    files = sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml"))) if wf_dir.is_dir() else []
    for path in files:
        rel = path.relative_to(root).as_posix()
        yaml = matrix._yaml()
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):  # an unreadable workflow runs nothing we can count
            data = None
        if not isinstance(data, dict):
            continue
        calls, skipped = set(), set()
        jobs = data.get("jobs") if isinstance(data.get("jobs"), dict) else {}
        for uses, given, _nodes in matrix.workflow_calls(root, jobs, False):
            m = USES.match(uses)
            if not m or m.group("repo").lower() != "gh-workflows":
                continue
            entry = m.group("path").rsplit("/", 1)[-1]
            if m.group("owner").lower() == OWNER.lower() and GOOD_REF.match(m.group("ref")):
                calls.add(entry)
            if entry == "reusable-pr-checks.yml" and isinstance(given, dict):
                skip, docs_skip = str(given.get("skip") or ""), str(given.get("repo-docs-skip") or "")
                if "${{" in skip:  # decided at run time: nothing it could switch off counts
                    skipped |= {"agent-footer", "pr-title", "pr-body", "contributor-check", "crossplatform-lint",
                                "repo-docs", "doc-commands"}
                skipped |= set(skip.split())
                if docs_skip.strip():
                    skipped.add("repo-docs")
        facts[rel] = {"pull_request": on_pull_request(data), "calls": calls, "skipped": skipped}
    return facts


def running_checks(root: Path) -> dict:
    """check id -> best mode among the runs that count."""
    matrix = load_matrix()
    catalog = matrix._yaml().safe_load((LIBRARY / "checks.yaml").read_text(encoding="utf-8"))
    rep = matrix.report(str(root), catalog, "gh-workflows")
    facts = workflow_facts(matrix, root)
    modes, unattributed = {}, list(rep["unknown"])
    for run in rep["runs"]:
        fact = facts.get(run.get("file", ""))
        if run.get("via") != "ci" or not fact or not fact["pull_request"] or run["entry"] not in fact["calls"]:
            continue
        if run["entry"] == "reusable-pr-checks.yml" and SKIP_INPUT_NAMES.get(run["check"], run["check"]) in fact["skipped"]:
            continue
        if run["check"] in modes and modes[run["check"]] in BLOCKING:
            continue
        modes[run["check"]] = run["mode"]
    return {"modes": modes, "unattributed": unattributed}


def gaps(root: Path) -> dict:
    found = running_checks(root)
    modes = found["modes"]
    python = has_python(root)
    missing_files = [f"{name}: {why}" for name, (others, why) in REQUIRED_FILES.items()
                     if not present(root, name, others)]
    contributing = present(root, "CONTRIBUTING.md", REQUIRED_FILES["CONTRIBUTING.md"][0])
    if contributing and STANDARD_URL not in COMMENT.sub("", contributing.read_text(encoding="utf-8", errors="replace")):
        missing_files.append("CONTRIBUTING.md: does not link the shared contribution standard")
    scanned = {"README.md": []}
    scanned.update({name: others for name, (_t, others) in {**BASE_FILES, **PYTHON_FILES}.items()})
    known = template_names()
    for name, others in scanned.items():
        path = present(root, name, others)
        if path and placeholders(path.read_text(encoding="utf-8", errors="replace"), known):
            missing_files.append(f"{path.relative_to(root).as_posix()}: still holds a template placeholder; write it")
    needed = {**REQUIRED_CHECKS, **(PYTHON_CHECKS if python else {})}
    missing_checks = []
    for cid, wf in needed.items():
        mode = modes.get(cid)
        if mode is None:
            missing_checks.append(f"{cid}: add .github/workflows/{wf} (run on pull_request)")
        elif cid in REQUIRED_CHECKS and mode not in BLOCKING:
            missing_checks.append(f"{cid}: runs in {mode} mode; it must be able to fail the pull request")
    advised = [f"{name}: {why}" for name, why in ADVISED_FILES.items() if not (root / name).is_dir()]
    advised += [f"{cid}: add .github/workflows/{wf}" for cid, wf in ADVISED_CHECKS.items() if cid not in modes]
    if (root / ".github/workflows/pr-checks.yml").exists():
        advised += [f"{old}: delete it; pr-checks.yml runs the same checks" for old in REPLACED_BY_PR_CHECKS
                    if (root / old).exists()]
    return {"repo": str(root), "python": python, "missing_files": missing_files, "missing_checks": missing_checks,
            "advised": advised, "unattributed": found["unattributed"]}


def cmd_check(a) -> int:
    result = gaps(Path(a.root))
    failed = bool(result["missing_files"] or result["missing_checks"])
    if a.json:
        print(json.dumps(dict(result, ok=not failed), indent=2))
        return 1 if failed else 0
    print(f"Repository standard: {result['repo']}{' (Python)' if result['python'] else ''}")
    for line in result["missing_files"]:
        print(f"  MISSING file   {line}")
    for line in result["missing_checks"]:
        print(f"  MISSING check  {line}")
    for line in result["advised"]:
        print(f"  advised        {line}")
    for line in result["unattributed"]:
        print(f"  unattributed   {line}")
    if failed:
        print(f"\nFAIL: `python3 scripts/repo-standard.py init {a.root}` (from gh-workflows) adds missing files; "
              "write any placeholder, and fix a check that is switched off")
        return 1
    print("\nPASS: meets the repository standard")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="copy the standard files into a repo, never overwriting")
    p.add_argument("root")
    p.add_argument("--name", help="the repo's name in CONTRIBUTING (default: the folder's name)")
    p.add_argument("--contact", help="code of conduct contact address (default: the one in this library's)")
    p.add_argument("--python", action="store_true", help="add the Python workflows even with no .py file yet")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--email", help="the commit email to map in contributors/emails/ (default: the repo's git user.email)")
    p.add_argument("--login", default=OWNER, help=f"the GitHub login that email maps to (default: {OWNER})")
    p.add_argument("--ref", default="origin/main",
                   help="the gh-workflows commit to copy from and pin to (default: origin/main, which GitHub has)")
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("check", help="refuse a repo that misses the standard")
    p.add_argument("root")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)
    a = ap.parse_args(argv)
    if not Path(a.root).is_dir():
        ap.error(f"not a directory: {a.root}")
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
