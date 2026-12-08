#!/usr/bin/env python3
"""Coverage matrix: which checks from checks.yaml each repo actually runs.

For every repo path given, reports each catalog check the repo runs:

  via ci          a `uses:` (job-level reusable workflow or step-level composite
                  action) that points at this library, with the ref it pins and
                  the check's mode after the call's `with:` inputs are applied
                  (an input that switches a check off removes it; the check's
                  enforce_input flips report to enforce)
  via pre-commit  a hook in .pre-commit-config.yaml whose repo is this library,
                  with its rev; a hook limited to the manual stage counts as
                  report, since it never runs on commit

plus whether a pre-commit hook is installed in the checkout, and anything it
could not attribute (a hook id the catalog does not know, a hook repo with no
rev, a workflow that does not parse). Local `./` and `$/` refs count only in the library
itself, which dogfoods its own reusables that way; there, workflows triggered
only by workflow_call are skipped, since they run only when a caller (already
counted) calls them.

Read-only: it parses files and never runs git, pre-commit or the network.
Needs Python 3.10+ and PyYAML.

Exit status: 0 = report printed, 2 = bad usage (including a path that is not a
directory).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REMOTE_USES = re.compile(r"^(?P<owner>[^/@\s]+)/(?P<repo>[^/@\s]+)/(?P<path>[^@\s]+)@(?P<ref>\S+)$")


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repos", nargs="+", metavar="REPO", help="path to a local checkout")
    ap.add_argument("--catalog", default=str(ROOT / "checks.yaml"), help="checks.yaml to read (default: this library's)")
    ap.add_argument("--library", default="gh-workflows",
                    help="repo name of this library in uses:/repo: references (default: gh-workflows; any owner matches)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    a = ap.parse_args(argv)
    for repo in a.repos:
        if not Path(repo).is_dir():
            ap.error(f"not a directory: {repo}")
    return a


def _yaml():
    import yaml

    return yaml


def _entry_key(path: str):
    """('workflow', name) or ('action', 'actions/name') for a library path, else None."""
    path = path.strip("/")
    if path.startswith(".github/workflows/"):
        return ("workflow", Path(path).name)
    if path.startswith("actions/"):
        return ("action", "/".join(path.split("/")[:2]))
    return None


def build_index(catalog: dict):
    """(entry key -> [(check, item)], pre-commit hook id -> check)."""
    ci: dict = {}
    hooks: dict = {}
    for check in catalog.get("checks", []):
        eps = check.get("entry_points") or {}
        for item in eps.get("ci") or []:
            item = {"uses": item} if isinstance(item, str) else dict(item)
            key = _entry_key(item["uses"])
            if key:
                ci.setdefault(key, []).append((check, item))
        if eps.get("pre_commit_id"):
            hooks[eps["pre_commit_id"]] = check
    return ci, hooks


def truthy(value):
    """True/False for a literal input value, None when it is an expression we cannot evaluate."""
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if "${{" in text:
        return None
    return text in ("true", "1", "yes", "on")


def _mode(check: dict, inputs: dict) -> str:
    name = check.get("enforce_input")
    if name and name in inputs:
        flag = truthy(inputs[name])
        return "unknown" if flag is None else ("enforce" if flag else "report")
    return check["mode"]


def resolve_uses(uses: str, library: str, is_library: bool):
    """(entry key, ref) when `uses` points at this library, else None."""
    uses = uses.strip()
    if uses.startswith(("./", "$/")):  # both mean "this repository"
        return (_entry_key(uses[2:]), "local") if is_library else None
    m = REMOTE_USES.match(uses)
    if not m or m.group("repo") != library:
        return None
    return _entry_key(m.group("path")), m.group("ref")


def _only_workflow_call(data: dict) -> bool:
    """True when a workflow's sole trigger is workflow_call (PyYAML may parse `on` as True)."""
    on = data.get("on", data.get(True))
    if isinstance(on, str):
        return on == "workflow_call"
    if isinstance(on, (list, dict)):
        return set(on) == {"workflow_call"}
    return False


def ci_runs(repo: Path, index: dict, library: str, is_library: bool, unknown: list) -> list:
    runs = []
    wf_dir = repo / ".github" / "workflows"
    files = sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml"))) if wf_dir.is_dir() else []
    for wf in files:
        rel = wf.relative_to(repo).as_posix()
        try:
            data = _yaml().safe_load(wf.read_text(encoding="utf-8"))
        except Exception as exc:  # a broken workflow is a finding, not a crash
            unknown.append(f"{rel}: does not parse ({type(exc).__name__})")
            continue
        jobs = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(jobs, dict):
            continue
        if is_library and _only_workflow_call(data):
            continue  # the library's reusables run only when called; their callers are counted
        calls = []
        for job in jobs.values():
            if not isinstance(job, dict):
                continue
            if isinstance(job.get("uses"), str):
                calls.append((job["uses"], job.get("with") or {}))
            for step in job.get("steps") or []:
                if isinstance(step, dict) and isinstance(step.get("uses"), str):
                    calls.append((step["uses"], step.get("with") or {}))
        for uses, inputs in calls:
            hit = resolve_uses(uses, library, is_library)
            if not hit or not hit[0]:
                continue
            key, ref = hit
            inputs = inputs if isinstance(inputs, dict) else {}
            for check, item in index.get(key, []):
                mode = _mode(check, inputs)
                gate = item.get("enabled_by")
                if gate:
                    on = truthy(inputs.get(gate, item.get("enabled_default", True)))
                    if on is False:
                        continue
                    if on is None:
                        mode = "unknown"
                runs.append({"check": check["id"], "via": "ci", "entry": key[1], "ref": ref,
                             "mode": mode, "file": rel})
    return runs


def _is_library_url(url: str, library: str) -> bool:
    url = url.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    return url == library or re.split(r"[/:]", url)[-1] == library


def precommit_runs(repo: Path, hooks: dict, library: str, unknown: list) -> list:
    cfg_path = repo / ".pre-commit-config.yaml"
    if not cfg_path.is_file():
        return []
    try:
        cfg = _yaml().safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        unknown.append(f".pre-commit-config.yaml: does not parse ({type(exc).__name__})")
        return []
    runs = []
    for entry in (cfg.get("repos") or []) if isinstance(cfg, dict) else []:
        if not isinstance(entry, dict) or not _is_library_url(str(entry.get("repo", "")), library):
            continue
        rev = entry.get("rev")
        if not rev:
            unknown.append(f".pre-commit-config.yaml: {entry.get('repo')} has no rev")
        for hook in entry.get("hooks") or []:
            hook_id = hook.get("id") if isinstance(hook, dict) else None
            check = hooks.get(hook_id)
            if check is None:
                unknown.append(f".pre-commit-config.yaml: hook id {hook_id!r} is not in the catalog")
                continue
            stages = hook.get("stages") or []
            mode = "report" if stages and set(stages) <= {"manual"} else "enforce"
            runs.append({"check": check["id"], "via": "pre-commit", "entry": hook_id,
                         "ref": str(rev) if rev else None, "mode": mode, "file": ".pre-commit-config.yaml"})
    return runs


def precommit_installed(repo: Path) -> bool:
    """A pre-commit-generated hook exists in the checkout's hooks dir (core.hooksPath is not consulted)."""
    git = repo / ".git"
    if git.is_file():  # worktree or submodule: `gitdir: <path>`
        text = git.read_text(encoding="utf-8", errors="replace").strip()
        if not text.startswith("gitdir:"):
            return False
        git = (repo / text[len("gitdir:"):].strip()).resolve()
        common = git / "commondir"
        if common.is_file():
            git = (git / common.read_text(encoding="utf-8").strip()).resolve()
    hook = git / "hooks" / "pre-commit"
    return hook.is_file() and "pre-commit" in hook.read_text(encoding="utf-8", errors="replace")


def report(repo_arg: str, catalog: dict, library: str) -> dict:
    repo = Path(repo_arg)
    ci_index, hook_index = build_index(catalog)
    is_library = (repo / "checks.yaml").is_file() and (repo / ".pre-commit-hooks.yaml").is_file()
    unknown: list = []
    runs = ci_runs(repo, ci_index, library, is_library, unknown)
    runs += precommit_runs(repo, hook_index, library, unknown)
    return {"repo": repo_arg, "precommit_installed": precommit_installed(repo), "runs": runs, "unknown": unknown}


def _cell(runs: list) -> str:
    if not runs:
        return "-"
    return ", ".join(sorted({f"{r['mode']} @{r['ref'] or '?'}" for r in runs}))


def text(reports: list, catalog: dict) -> str:
    ids = [c["id"] for c in catalog["checks"]]
    lines = []
    for rep in reports:
        lines += [f"== {rep['repo']}", f"   pre-commit hook installed: {'yes' if rep['precommit_installed'] else 'no'}"]
        ran = [cid for cid in ids if any(r["check"] == cid for r in rep["runs"])]
        if ran:
            width = max(len(c) for c in ran)
            lines.append(f"   {'check'.ljust(width)}  {'ci'.ljust(28)}  pre-commit")
            for cid in ran:
                ci = [r for r in rep["runs"] if r["check"] == cid and r["via"] == "ci"]
                pc = [r for r in rep["runs"] if r["check"] == cid and r["via"] == "pre-commit"]
                lines.append(f"   {cid.ljust(width)}  {_cell(ci).ljust(28)}  {_cell(pc)}")
        not_run = [cid for cid in ids if cid not in ran]
        lines.append(f"   not run: {', '.join(not_run) if not_run else '(none)'}")
        for u in rep["unknown"]:
            lines.append(f"   unattributed: {u}")
        lines.append("")
    return "\n".join(lines)


def main(argv=None) -> int:
    a = parse_args(argv)
    catalog = _yaml().safe_load(Path(a.catalog).read_text(encoding="utf-8"))
    reports = [report(r, catalog, a.library) for r in a.repos]
    if a.json:
        print(json.dumps({"catalog": a.catalog, "repos": reports}, indent=2))
    else:
        print(text(reports, catalog))
    return 0


if __name__ == "__main__":
    sys.exit(main())
