#!/usr/bin/env python3
"""The checks catalog: validate checks.yaml, render docs/checks.md from it, and
check that the committed doc, the reusable workflows and the pre-commit hooks
all agree with it.

  checks_catalog.py render [--root DIR]
      write DIR/docs/checks.md from DIR/checks.yaml
  checks_catalog.py check [--root DIR]
      exit 1 when checks.yaml is invalid, a .github/workflows/reusable-*.yml maps
      to no check, .pre-commit-hooks.yaml disagrees with the catalog, or
      docs/checks.md differs from a fresh render
  checks_catalog.py exec [--default-env NAME=VALUE ...] SCRIPT [ARG ...]
      run scripts/SCRIPT, setting each NAME=VALUE only where the environment
      leaves NAME unset. This is how a pre-commit hook hands a CI input default
      to a script that is configured through the environment (content-scan.sh).

render and check need PyYAML; exec is stdlib only, so a hook runs wherever
python3 does.

Exit status: 0 = ok, 1 = a disagreement was found (check) or the script's own
status (exec), 2 = bad usage.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = Path("docs") / "checks.md"
MODES = ("report", "enforce")
ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
REQUIRED = ("id", "refuses", "red_case", "entry_points", "mode")
ENTRY_POINTS = ("ci", "pre_commit_id", "script")


def _yaml():
    import yaml  # deferred: `exec` must not need PyYAML

    return yaml


def load_catalog(path: Path) -> dict:
    return _yaml().safe_load(Path(path).read_text(encoding="utf-8"))


def load_hooks(root: Path) -> dict:
    """Hook id -> hook mapping from root/.pre-commit-hooks.yaml ({} if absent)."""
    path = Path(root) / ".pre-commit-hooks.yaml"
    if not path.is_file():
        return {}
    hooks = _yaml().safe_load(path.read_text(encoding="utf-8")) or []
    return {h["id"]: h for h in hooks if isinstance(h, dict) and "id" in h}


def ci_items(check: dict) -> list[dict]:
    """The check's CI entry points, each normalised to {uses, enabled_by, enabled_default}."""
    out = []
    for item in (check.get("entry_points") or {}).get("ci") or []:
        if isinstance(item, str):
            out.append({"uses": item, "enabled_by": None, "enabled_default": True})
        elif isinstance(item, dict):
            out.append({"uses": item.get("uses"), "enabled_by": item.get("enabled_by"),
                        "enabled_default": item.get("enabled_default", True)})
        else:
            out.append({"uses": None, "enabled_by": None, "enabled_default": True})
    return out


def _entry_exists(root: Path, uses: str) -> bool:
    if uses.startswith(".github/workflows/"):
        return (root / uses).is_file()
    if uses.startswith("actions/"):
        return (root / uses / "action.yml").is_file() or (root / uses / "action.yaml").is_file()
    return False


def _inputs(root: Path, uses: str) -> dict:
    """The inputs a reusable workflow or composite action declares."""
    path = root / uses
    if not path.is_file():
        path = next(p for p in (path / "action.yml", path / "action.yaml") if p.is_file())
    data = _yaml().safe_load(path.read_text(encoding="utf-8"))
    on = data.get("on", data.get(True))  # PyYAML reads the key `on` as True
    if isinstance(on, dict):
        data = on.get("workflow_call") or {}
    return data.get("inputs") or {}


def _input_problems(check: dict, item: dict, root: Path) -> list[str]:
    """Where the catalog's switches disagree with the inputs the entry point really has."""
    errs, inputs, uses = [], _inputs(root, item["uses"]), item["uses"]
    gate = item["enabled_by"]
    if gate is not None:
        if gate not in inputs:
            errs.append(f"{check['id']}: {uses} has no input `{gate}`")
        elif (inputs[gate] or {}).get("default") is not item["enabled_default"]:
            errs.append(f"{check['id']}: {uses}: input `{gate}` does not default to {item['enabled_default']}")
    flip = check.get("enforce_input")
    if flip is not None:
        if flip not in inputs:
            errs.append(f"{check['id']}: {uses} has no input `{flip}`")
        elif (inputs[flip] or {}).get("default") is not (check.get("mode") == "enforce"):
            errs.append(f"{check['id']}: mode is {check.get('mode')}, but {uses}'s `{flip}` defaults the other way")
    return errs


def validate(catalog: dict, root: Path) -> list[str]:
    """Every structural problem in the catalog, as human-readable strings."""
    root = Path(root)
    if not isinstance(catalog, dict) or not isinstance(catalog.get("checks"), list):
        return ["checks.yaml must be a mapping with a `checks:` list"]
    errs: list[str] = []
    seen: set[str] = set()
    for n, check in enumerate(catalog["checks"]):
        if not isinstance(check, dict):
            errs.append(f"checks[{n}] is not a mapping")
            continue
        cid = check.get("id", f"checks[{n}]")
        for field in REQUIRED:
            if field not in check:
                errs.append(f"{cid}: missing required field `{field}`")
        if not ID_RE.match(str(cid)):
            errs.append(f"{cid}: id must be kebab-case")
        if cid in seen:
            errs.append(f"{cid}: duplicate id")
        seen.add(cid)
        refuses = check.get("refuses")
        if "refuses" in check and (not isinstance(refuses, str) or not refuses.strip() or "\n" in refuses.strip()):
            errs.append(f"{cid}: `refuses` must be one non-empty line")
        red = check.get("red_case")
        if "red_case" in check and (not isinstance(red, str) or not red.strip()):
            errs.append(f"{cid}: `red_case` must be a reference or 'none-yet'")
        if "mode" in check and check.get("mode") not in MODES:
            errs.append(f"{cid}: mode must be one of {'|'.join(MODES)}, got {check.get('mode')!r}")
        enforce_input = check.get("enforce_input")
        if enforce_input is not None and not isinstance(enforce_input, str):
            errs.append(f"{cid}: `enforce_input` must be an input name")
        eps = check.get("entry_points")
        if "entry_points" not in check:
            continue
        if not isinstance(eps, dict):
            errs.append(f"{cid}: `entry_points` must be a mapping")
            continue
        for key in ENTRY_POINTS:
            if key not in eps:
                errs.append(f"{cid}: entry_points missing `{key}`")
        if not isinstance(eps.get("ci", []), list):
            errs.append(f"{cid}: entry_points.ci must be a list")
            continue
        for item in ci_items(check):
            uses = item["uses"]
            if not isinstance(uses, str) or not _entry_exists(root, uses):
                errs.append(f"{cid}: CI entry point {uses!r} is not a workflow or action in this repo")
            else:
                errs += _input_problems({**check, "id": cid}, item, root)
            if item["enabled_by"] is not None and not isinstance(item["enabled_default"], bool):
                errs.append(f"{cid}: {uses}: `enabled_default` must be true or false")
        script = eps.get("script")
        if script is not None and not (isinstance(script, str) and (root / script).is_file()):
            errs.append(f"{cid}: script {script!r} does not exist")
        if eps.get("pre_commit_id") and not script:
            errs.append(f"{cid}: a pre-commit hook needs a script (one implementation)")
    return errs


def uncovered_reusables(catalog: dict, root: Path) -> list[str]:
    """Reusable workflows in root that no catalog check names as a CI entry point."""
    covered = {Path(item["uses"]).name for check in catalog.get("checks", [])
               for item in ci_items(check)
               if isinstance(item["uses"], str) and item["uses"].startswith(".github/workflows/")}
    wf = Path(root) / ".github" / "workflows"
    found = sorted(p.name for p in list(wf.glob("reusable-*.yml")) + list(wf.glob("reusable-*.yaml")))
    return [name for name in found if name not in covered]


def hook_disagreements(catalog: dict, hooks: dict) -> list[str]:
    """Where .pre-commit-hooks.yaml and the catalog disagree."""
    errs: list[str] = []
    named: set[str] = set()
    for check in catalog.get("checks", []):
        eps = check.get("entry_points") or {}
        hook_id = eps.get("pre_commit_id")
        if not hook_id:
            continue
        named.add(hook_id)
        hook = hooks.get(hook_id)
        if hook is None:
            errs.append(f"{check['id']}: pre_commit_id {hook_id!r} is not in .pre-commit-hooks.yaml")
            continue
        script = eps.get("script") or ""
        if Path(script).name not in str(hook.get("entry", "")):
            errs.append(f"{check['id']}: hook {hook_id!r} does not run the catalog script {script!r}")
    for hook_id in sorted(set(hooks) - named):
        errs.append(f".pre-commit-hooks.yaml: hook {hook_id!r} is not a pre_commit_id in checks.yaml")
    return errs


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def _code(value) -> str:
    return f"`{value}`" if value else "-"


def _ci_label(item: dict) -> str:
    name = Path(item["uses"]).name if item["uses"].startswith(".github/") else item["uses"]
    if item["enabled_by"]:
        state = "on" if item["enabled_default"] else "off"
        return f"`{name}` (input `{item['enabled_by']}`, default {state})"
    return f"`{name}`"


def render(catalog: dict) -> str:
    """docs/checks.md, deterministically, from the catalog."""
    out = [
        "<!-- GENERATED from checks.yaml by scripts/checks_catalog.py - do not edit by hand.",
        "     Edit checks.yaml, then run: python3 scripts/checks_catalog.py render -->",
        "",
        "# Checks catalog",
        "",
        catalog.get("intro", "").strip(),
        "",
        "## Rules",
        "",
    ]
    for rule in catalog.get("rules", []):
        out += [f"### {rule['title']}", "", rule["text"].strip(), ""]
    out += ["## Modes", ""]
    for mode, meaning in (catalog.get("modes") or {}).items():
        out.append(f"- `{mode}`: {meaning}")
    out += [
        "",
        "## Checks",
        "",
        "| id | refuses | mode | CI | pre-commit | script |",
        "|---|---|---|---|---|---|",
    ]
    for check in catalog["checks"]:
        eps = check["entry_points"]
        ci = ", ".join(_ci_label(i) for i in ci_items(check)) or "-"
        out.append(
            f"| `{check['id']}` | {_cell(check['refuses'])} | {check['mode']} | {ci} "
            f"| {_code(eps.get('pre_commit_id'))} | {_code(eps.get('script'))} |")
    out += ["", "## Details", ""]
    for check in catalog["checks"]:
        eps = check["entry_points"]
        mode = check["mode"]
        if check.get("enforce_input"):
            mode += f" (per-repo flip: input `{check['enforce_input']}`)"
        out += [
            f"### `{check['id']}`: {check.get('title', check['id'])}",
            "",
            f"- Refuses: {_cell(check['refuses'])}",
            f"- Red case: {_cell(check['red_case'])}",
            f"- Mode: {mode}",
            f"- CI: {', '.join(_ci_label(i) for i in ci_items(check)) or '-'}",
            f"- Pre-commit: {_code(eps.get('pre_commit_id'))}",
            f"- Script: {_code(eps.get('script'))}",
        ]
        if check.get("note"):
            out.append(f"- Note: {_cell(check['note'])}")
        out.append("")
    out += ["## Using the entry points", "", catalog.get("usage", "").strip(), ""]
    return "\n".join(out)


def check_all(root: Path) -> list[str]:
    root = Path(root)
    catalog = load_catalog(root / "checks.yaml")
    problems = validate(catalog, root)
    if problems:
        return problems  # the rest assumes a well-formed catalog
    problems += [f"{name}: maps to no check in checks.yaml"
                 for name in uncovered_reusables(catalog, root)]
    problems += hook_disagreements(catalog, load_hooks(root))
    doc = root / DOC
    if not doc.is_file() or doc.read_text(encoding="utf-8") != render(catalog):
        problems.append(f"{DOC.as_posix()}: stale - run python3 scripts/checks_catalog.py render")
    return problems


def cmd_render(a) -> int:
    root = Path(a.root)
    catalog = load_catalog(root / "checks.yaml")
    errs = validate(catalog, root)
    if errs:
        for e in errs:
            print(f"  {e}")
        print("FAIL: checks.yaml is invalid; docs/checks.md not written")
        return 1
    (root / DOC).write_text(render(catalog), encoding="utf-8")
    print(f"wrote {DOC.as_posix()}")
    return 0


def cmd_check(a) -> int:
    problems = check_all(Path(a.root))
    for p in problems:
        print(f"  {p}")
    if problems:
        print(f"FAIL: {len(problems)} problem(s)")
        return 1
    print("PASS: catalog, reusables, pre-commit hooks and docs/checks.md agree")
    return 0


def cmd_exec(a) -> int:
    script = a.script
    if Path(script).name != script:
        print(f"exec: SCRIPT must be a file name under scripts/, got {script!r}", file=sys.stderr)
        return 2
    path = ROOT / "scripts" / script
    if not path.is_file():
        print(f"exec: no such script: scripts/{script}", file=sys.stderr)
        return 2
    env = dict(os.environ)
    for pair in a.default_env:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            print(f"exec: --default-env expects NAME=VALUE, got {pair!r}", file=sys.stderr)
            return 2
        env.setdefault(name, value)
    return subprocess.run([str(path), *a.args], env=env).returncode


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, help_ in (("render", cmd_render, "write docs/checks.md"),
                            ("check", cmd_check, "fail on any disagreement")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--root", default=str(ROOT), help="library root (default: this checkout)")
        p.set_defaults(fn=fn)
    p = sub.add_parser("exec", help="run a scripts/ entry with environment defaults")
    p.add_argument("--default-env", action="append", default=[], metavar="NAME=VALUE")
    p.add_argument("script", help="file name under scripts/")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p.set_defaults(fn=cmd_exec)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
