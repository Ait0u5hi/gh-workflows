#!/usr/bin/env python3
"""The repository standard: start a repo from it, and check that a repo still meets it.

    repo-standard.py init  ROOT [--contact EMAIL] [--python] [--dry-run]
    repo-standard.py check ROOT [--json]

`init` copies every standard file this library ships into ROOT and never overwrites one that is
already there: CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, the pull request and issue templates,
Dependabot, the zizmor config, and the caller workflows (PR checks, public scan, OSV, dependency
review, CodeQL, and the quality ratchet for a Python repo). Every reusable-workflow reference is
pinned to the commit of this checkout, not a moving tag. Placeholders it cannot fill (`{{...}}` in
CONTRIBUTING and SECURITY) are listed at the end for the author to write; `check` refuses them
until they are written.

`check` refuses (exit 1) a repo that is missing a required file or does not run a required check,
and names each gap with the file `init` would add for it. A check counts when a workflow calls this
library's reusable for it, in any mode (scripts/checks_matrix.py reads the workflows). Run it before
a repo's first push and in its CI; a gap is fixed by `init`, which adds only what is missing.

Required everywhere: the files check-repo-docs.py requires, plus CODEOWNERS and dependabot.yml; and
the checks public-scan, pr-title, pr-body, agent-footer, contributor-check, windows-footguns,
repo-docs and doc-commands. Required when the repo holds Python: osv and quality-ratchet.
Advised (printed, never refused): codeql, dependency-review and issue templates.

Exit 0 = meets the standard (check) or files written (init). Exit 1 = gaps. Exit 2 = bad usage.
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
TEMPLATES = LIBRARY / "templates"
STANDARD_URL = "gh-workflows/blob/main/docs/CONTRIBUTION-STANDARD.md"
REUSABLE_REF = re.compile(r"(Ait0u5hi/gh-workflows/\.github/workflows/reusable-[\w-]+\.yml)@[\w.\-]+")
PLACEHOLDER = re.compile(r"\{\{[A-Z][A-Z_]*[^}]*\}\}")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "build", "dist"}

# target path in the repo -> template it comes from
BASE_FILES = {
    "CONTRIBUTING.md": "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md": "CODE_OF_CONDUCT.md",
    "SECURITY.md": "SECURITY.md",
    ".github/PULL_REQUEST_TEMPLATE.md": "PULL_REQUEST_TEMPLATE.md",
    ".github/ISSUE_TEMPLATE/bug_report.md": "ISSUE_TEMPLATE/bug_report.md",
    ".github/ISSUE_TEMPLATE/feature_request.md": "ISSUE_TEMPLATE/feature_request.md",
    ".github/dependabot.yml": "dependabot.yml",
    ".github/zizmor.yml": "zizmor.yml",
    ".github/workflows/pr-checks.yml": "pr-checks.yml",
    ".github/workflows/public-scan.yml": "public-scan.yml",
    ".github/workflows/dependency-review.yml": "dependency-review.yml",
    ".github/workflows/codeql.yml": "codeql.yml",
}
PYTHON_FILES = {
    ".github/workflows/osv.yml": "osv.yml",
    ".github/workflows/quality-ratchet.yml": "quality-ratchet.yml",
}

REQUIRED_FILES = {
    "CONTRIBUTING.md": "how to contribute; links the shared standard",
    "CODE_OF_CONDUCT.md": "the behavioural baseline",
    "SECURITY.md": "where to report a vulnerability privately",
    "LICENSE": "what others may do with the code (init does not choose a licence)",
    ".github/PULL_REQUEST_TEMPLATE.md": "the six-section pull request template",
    ".github/CODEOWNERS": "who reviews each change",
    ".github/dependabot.yml": "keeps SHA-pinned actions current",
}
ADVISED_FILES = {".github/ISSUE_TEMPLATE": "issue templates make reports actionable"}

# check id -> the workflow file init adds for it
REQUIRED_CHECKS = {
    "public-scan": "public-scan.yml",
    "pr-title": "pr-checks.yml",
    "pr-body": "pr-checks.yml",
    "agent-footer": "pr-checks.yml",
    "contributor-check": "pr-checks.yml",
    "windows-footguns": "pr-checks.yml",
    "repo-docs": "pr-checks.yml",
    "doc-commands": "pr-checks.yml",
}
PYTHON_CHECKS = {"osv": "osv.yml", "quality-ratchet": "quality-ratchet.yml"}
ADVISED_CHECKS = {"codeql": "codeql.yml", "dependency-review": "dependency-review.yml"}


def has_python(root: Path) -> bool:
    for path in root.rglob("*.py"):
        if not SKIP_DIRS.intersection(path.relative_to(root).parts):
            return True
    return False


def library_commit() -> str:
    out = subprocess.run(["git", "-C", str(LIBRARY), "rev-parse", "HEAD"], capture_output=True, text=True,
                         timeout=30, check=False)
    sha = out.stdout.strip()
    if out.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
        raise SystemExit("repo-standard: cannot read this checkout's commit; run it from a git clone of gh-workflows")
    return sha


def contact_default() -> str:
    text = (LIBRARY / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")
    found = re.search(r"enforcement at \*\*([^*\s]+@[^*\s]+)\*\*", text)
    return found.group(1) if found else ""


def render(template: str, text: str, sha: str, contact: str, name: str = "") -> str:
    if text.startswith("<!--"):  # the template's own copy-me note
        end = text.find("-->")
        if end != -1 and "Copy to" in text[:end]:
            text = text[end + 3:].lstrip("\n")
    lines = text.splitlines(keepends=True)
    while lines and lines[0].startswith("# Copy to"):  # a workflow template's copy-me note
        lines.pop(0)
        while lines and lines[0].startswith("#") and not lines[0].startswith("# ---"):
            lines.pop(0)
    text = "".join(lines).lstrip("\n")
    text = REUSABLE_REF.sub(lambda m: f"{m.group(1)}@{sha}", text)
    if contact:
        text = text.replace("{{CONTACT_EMAIL}}", contact)
    if name:
        text = text.replace("{{REPO_NAME}}", name)
    return text


def cmd_init(a) -> int:
    root = Path(a.root)
    python = a.python or has_python(root)
    sha = library_commit()
    contact = a.contact or contact_default()
    plan = dict(BASE_FILES, **(PYTHON_FILES if python else {}))
    written, kept, todo = [], [], []
    for target, template in plan.items():
        dest = root / target
        if dest.exists():
            kept.append(target)
            continue
        text = render(template, (TEMPLATES / template).read_text(encoding="utf-8"), sha, contact,
                      a.name or root.resolve().name)
        if not a.dry_run:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
        written.append(target)
        todo += [f"{target}: {p.split(':')[0]}}}}}" if ":" in p else f"{target}: {p}"
                 for p in sorted(set(PLACEHOLDER.findall(text)))]
    owners = root / ".github" / "CODEOWNERS"
    if not owners.exists():
        if not a.dry_run:
            owners.parent.mkdir(parents=True, exist_ok=True)
            owners.write_text("# Every change is reviewed by the maintainer.\n* @Ait0u5hi\n", encoding="utf-8")
        written.append(".github/CODEOWNERS")
    verb = "would write" if a.dry_run else "wrote"
    for target in written:
        print(f"{verb}  {target}")
    for target in kept:
        print(f"kept   {target} (already there)")
    if not (root / "LICENSE").exists():
        todo.append("LICENSE: choose a licence and add it (Apache-2.0 is the default for new public repos)")
    if todo:
        print("\nStill to write by hand:")
        for item in todo:
            print(f"  {item}")
    print(f"\nReusable workflows pinned to {sha[:12]}. Then: repo-standard.py check {a.root}")
    return 0


def load_matrix():
    spec = importlib.util.spec_from_file_location("checks_matrix", LIBRARY / "scripts" / "checks_matrix.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def gaps(root: Path) -> dict:
    matrix = load_matrix()
    catalog = matrix._yaml().safe_load((LIBRARY / "checks.yaml").read_text(encoding="utf-8"))
    rep = matrix.report(str(root), catalog, "gh-workflows")
    running = {r["check"] for r in rep["runs"] if r.get("via") == "ci"}
    python = has_python(root)
    missing_files = [f"{name}: {why}" for name, why in REQUIRED_FILES.items() if not (root / name).exists()]
    contributing = root / "CONTRIBUTING.md"
    if contributing.is_file() and STANDARD_URL not in contributing.read_text(encoding="utf-8", errors="replace"):
        missing_files.append("CONTRIBUTING.md: does not link the shared contribution standard")
    for name in [*BASE_FILES, *PYTHON_FILES]:
        path = root / name
        if path.is_file() and PLACEHOLDER.search(path.read_text(encoding="utf-8", errors="replace")):
            missing_files.append(f"{name}: still holds a {{{{PLACEHOLDER}}}} from the template; write it")
    needed = dict(REQUIRED_CHECKS, **(PYTHON_CHECKS if python else {}))
    missing_checks = [f"{cid}: add .github/workflows/{wf}" for cid, wf in needed.items() if cid not in running]
    advised = [f"{name}: {why}" for name, why in ADVISED_FILES.items() if not (root / name).exists()]
    advised += [f"{cid}: add .github/workflows/{wf}" for cid, wf in ADVISED_CHECKS.items() if cid not in running]
    return {"repo": str(root), "python": python, "missing_files": missing_files, "missing_checks": missing_checks,
            "advised": advised, "unattributed": rep["unknown"]}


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
        print(f"\nFAIL: `python3 scripts/repo-standard.py init {a.root}` (from gh-workflows) adds what is missing; "
              "write any placeholder it lists")
        return 1
    print("\nPASS: meets the repository standard")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="copy the standard files into a repo, never overwriting")
    p.add_argument("root")
    p.add_argument("--contact", help="code of conduct contact address (default: the one in this library's)")
    p.add_argument("--name", help="the repo's name in CONTRIBUTING (default: the folder's name)")
    p.add_argument("--python", action="store_true", help="add the Python workflows even with no .py file yet")
    p.add_argument("--dry-run", action="store_true")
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
