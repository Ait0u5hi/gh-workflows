#!/usr/bin/env python3
"""Quality ratchet: fail only on findings that are not already in the baseline.

Runs lint, dead-code, duplication and type tools over a repository, turns each
finding into a fingerprint that does not depend on its line number, and compares
the counts with a committed baseline file. Old findings are tolerated; a new one
is reported (and, with --enforce, fails). Fixed findings are reported so the
baseline can be shrunk with `update`.

Probes (each is an existing tool; this script only compares results):
  lint        ruff check --output-format json
  dead-code   vulture
  duplicates  pylint --disable=all --enable=duplicate-code --output-format json
  types       basedpyright --outputjson (errors and warnings)

Usage:
  quality-ratchet.py check  [--probe P ...] [--baseline FILE] [--enforce] [PATH ...]
  quality-ratchet.py update [--probe P ...] [--baseline FILE] [--accept-new] [PATH ...]
  `update` only shrinks an existing baseline unless --accept-new is given, so a new
  finding cannot be waved through by re-running it; a baseline diff that grows is a
  deliberate exception and needs review like code.
  --report PROBE=FILE reads a tool's saved output instead of running the tool.

Exit codes: 0 no new findings, or report mode; 1 new findings with --enforce;
2 a usage error, an unreadable baseline, or a tool that failed or is missing.
A tool that cannot run never passes silently.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

BASELINE_VERSION = 1
DEFAULT_BASELINE = ".quality-baseline.json"
PROBES = ("lint", "dead-code", "duplicates", "types")
DEFAULT_PROBES = ("lint", "dead-code", "duplicates")


class ToolError(Exception):
    """A probe could not produce a verdict."""


@dataclass(frozen=True)
class Finding:
    probe: str
    path: str
    line: int
    rule: str
    message: str

    def fingerprint(self) -> str:
        key = "\x1f".join((self.probe, self.path, self.rule, normalize(self.message)))
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]

    def render(self) -> str:
        first = self.message.splitlines()[0] if self.message else ""
        return f"{self.path}:{self.line}: [{self.probe} {self.rule}] {first}"


def normalize(message: str) -> str:
    """Drop what moves when unrelated code moves: line ranges and bare numbers.

    Digits inside a name (`a1`, `utf8`) are kept, so renaming `a1` to `a2` is a change.
    """
    text = re.sub(r"\[\d+:\d+\]", "[]", message)
    text = re.sub(r"(?<![A-Za-z_\d])\d+(?![A-Za-z_\d])", "#", text)
    return re.sub(r"\s+", " ", text).strip()


def label(message: str) -> str:
    """The message as stored in the baseline: quoted code is elided.

    The baseline is committed, and tool messages quote source text (names, string
    literals), sometimes re-joined from pieces, so a quoted span can read as a secret or
    a private name to a leak check. The label is for people only; the fingerprint keeps
    the full message.
    """
    # A single quote after a letter is an apostrophe ("Don't"), not the start of a quote,
    # unless the letters are a lone string prefix (b'..', f'..', rb'..').
    text = re.sub(r"`[^`]*`|(?<![A-Za-z])(?:[bfruBFRU]{1,2})?'[^']*'|\"[^\"]*\"", "...", normalize(message))
    return text[:160]


def rel(path: str, root: Path) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(root.resolve())
        except ValueError:
            return path
    return p.as_posix().removeprefix("./")


# --- parsers: tool output -> findings -------------------------------------------------


def parse_lint(text: str, root: Path) -> list[Finding]:
    data = _json(text, "lint")
    if not isinstance(data, list):
        raise ToolError("lint: expected a JSON list from ruff")
    out = []
    for item in data:
        if item.get("code") == "E902":  # ruff could not read a file: no verdict on it
            raise ToolError(f"lint: ruff could not read {item.get('filename')}: {item.get('message')}")
        loc = item.get("location") or {}
        out.append(Finding("lint", rel(item.get("filename", "?"), root), int(loc.get("row") or 0),
                           str(item.get("code") or item.get("name") or "?"), str(item.get("message", ""))))
    return out


_VULTURE = re.compile(r"^(?P<path>.+?):(?P<line>\d+): (?P<msg>.+?)(?: \(\d+% confidence(?:, \d+ lines?)?\))?$")


def parse_dead_code(text: str, root: Path) -> list[Finding]:
    out = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line:
            continue
        m = _VULTURE.match(line)
        if not m:
            raise ToolError(f"dead-code: cannot read vulture line: {line[:120]!r}")
        msg = m["msg"]
        rule = msg.split(" '", 1)[0]  # "unused function", "unreachable code after 'return'"
        out.append(Finding("dead-code", rel(m["path"], root), int(m["line"]), rule, msg))
    return out


def parse_duplicates(text: str, root: Path) -> list[Finding]:
    data = _json(text or "[]", "duplicates")
    if not isinstance(data, list):
        raise ToolError("duplicates: expected a JSON list from pylint")
    out = []
    for item in data:
        if item.get("type") in ("fatal", "error") or item.get("symbol") in ("syntax-error", "parse-error"):
            # pylint reports its own failures in the same list; a file it could not
            # parse was never compared, so that is no verdict, not a clean run.
            raise ToolError(f"duplicates: pylint failed on {item.get('path')}: {item.get('symbol')}")
        if item.get("symbol") != "duplicate-code":
            continue
        msg = str(item.get("message", ""))
        lines = msg.splitlines()
        modules = sorted(l[2:].split(":", 1)[0] for l in lines if l.startswith("=="))
        # The fingerprint is the set of modules only. The block pylint quotes, and its
        # length, can differ between two runs on the same tree, so neither may be part
        # of it. Two separate duplicated blocks between the same modules count twice.
        # The cost: a duplicated block that grows, or is swapped for another between the
        # same modules, keeps the same fingerprint and count, so it is not reported.
        summary = f"similar lines in {', '.join(modules)}"
        # The path pylint reports is whichever copy it met first, so it is left out of
        # the fingerprint by keying on the sorted module set instead.
        out.append(Finding("duplicates", ",".join(modules), int(item.get("line") or 0), "R0801", summary))
    return out


def parse_types(text: str, root: Path) -> list[Finding]:
    data = _json(text, "types")
    if not isinstance(data, dict) or "generalDiagnostics" not in data:
        raise ToolError("types: expected basedpyright --outputjson output")
    out = []
    for d in data["generalDiagnostics"]:
        if d.get("severity") not in ("error", "warning"):
            continue
        line = int(((d.get("range") or {}).get("start") or {}).get("line", -1)) + 1
        out.append(Finding("types", rel(d.get("file", "?"), root), line, str(d.get("rule") or d["severity"]),
                           str(d.get("message", ""))))
    return out


PARSERS = {"lint": parse_lint, "dead-code": parse_dead_code, "duplicates": parse_duplicates, "types": parse_types}


def _json(text: str, probe: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ToolError(f"{probe}: tool output is not JSON ({exc})") from exc


# --- runners: run the tool ----------------------------------------------------------


def command(probe: str, paths: list[str]) -> list[str]:
    if probe == "lint":
        return ["ruff", "check", "--output-format", "json", "--exit-zero", "--", *paths]
    if probe == "dead-code":
        return ["vulture", "--", *paths]
    if probe == "duplicates":
        return ["pylint", "--disable=all", "--enable=duplicate-code", "--recursive=y",
                "--output-format=json", "--exit-zero", "--", *paths]
    if probe == "types":
        # basedpyright takes no `--`; main() refuses any path that starts with "-".
        return ["basedpyright", "--outputjson", *paths]
    raise ToolError(f"unknown probe {probe!r}")


# Exit codes a tool uses to say "I ran and found things"; anything else is a failure.
OK_EXIT = {"lint": {0}, "dead-code": {0, 3}, "duplicates": {0}, "types": {0, 1}}


def run_probe(probe: str, paths: list[str]) -> str:
    cmd = command(probe, paths)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise ToolError(f"{probe}: {cmd[0]} is not installed") from exc
    if proc.returncode not in OK_EXIT[probe]:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-5:]
        raise ToolError(f"{probe}: {cmd[0]} exited {proc.returncode}: " + " | ".join(tail))
    if probe == "dead-code" and proc.stderr.strip():
        # vulture exits 3 both for dead code and for a file it could not parse; the
        # parse error goes to stderr, so anything there means a file went unchecked.
        raise ToolError(f"dead-code: vulture reported: {proc.stderr.strip().splitlines()[0]}")
    return proc.stdout


def collect(probes: list[str], paths: list[str], reports: dict[str, str], root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for probe in probes:
        if probe in reports:
            try:
                text = Path(reports[probe]).read_text(encoding="utf-8")
            except OSError as exc:
                raise ToolError(f"{probe}: cannot read report {reports[probe]}: {exc}") from exc
        else:
            text = run_probe(probe, paths)
        findings.extend(PARSERS[probe](text, root))
    return findings


# --- baseline -----------------------------------------------------------------------


def load_baseline(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ToolError(f"cannot read baseline {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != BASELINE_VERSION or not isinstance(data.get("findings"), dict):
        raise ToolError(f"baseline {path} is not a version {BASELINE_VERSION} quality baseline")
    return data["findings"]


def build_baseline(findings: list[Finding], probes: list[str], old: dict) -> dict:
    entries: dict[str, dict] = {}
    for f in findings:
        e = entries.setdefault(f.fingerprint(), {"probe": f.probe, "path": f.path, "rule": f.rule,
                                                  "message": label(f.message), "count": 0})
        e["count"] += 1
    # Keep entries of probes this run did not cover, so a partial update never erases them.
    for fp, e in old.items():
        if e.get("probe") not in probes:
            entries[fp] = e
    return {"version": BASELINE_VERSION, "findings": dict(sorted(entries.items()))}


def compare(findings: list[Finding], baseline: dict, probes: list[str]):
    by_fp: dict[str, list[Finding]] = {}
    for f in findings:
        by_fp.setdefault(f.fingerprint(), []).append(f)
    new: list[Finding] = []
    for fp, group in by_fp.items():
        allowed = int((baseline.get(fp) or {}).get("count", 0))
        if len(group) > allowed:
            # Which copies are "new" cannot be known without line history; show every
            # copy of a fingerprint whose count grew, and say how many are extra.
            new.extend(sorted(group, key=lambda f: (f.path, f.line))[allowed:])
    current = Counter({fp: len(g) for fp, g in by_fp.items()})
    fixed = sum(max(0, int(e.get("count", 0)) - current.get(fp, 0))
                for fp, e in baseline.items() if e.get("probe") in probes)
    return sorted(new, key=lambda f: (f.probe, f.path, f.line)), fixed


# --- main ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=("check", "update"))
    ap.add_argument("paths", nargs="*", default=["."])
    ap.add_argument("--probe", action="append", choices=PROBES,
                    help=f"probe to run; repeatable (default: {' '.join(DEFAULT_PROBES)})")
    ap.add_argument("--baseline", default=DEFAULT_BASELINE)
    ap.add_argument("--enforce", action="store_true", help="exit 1 on new findings (default: report only)")
    ap.add_argument("--accept-new", action="store_true",
                    help="let `update` add findings the baseline does not hold (default: update only shrinks it)")
    ap.add_argument("--report", action="append", default=[], metavar="PROBE=FILE",
                    help="read a probe's saved tool output instead of running the tool")
    args = ap.parse_intermixed_args(argv)

    probes = list(dict.fromkeys(args.probe or DEFAULT_PROBES))
    reports: dict[str, str] = {}
    for item in args.report:
        probe, sep, file = item.partition("=")
        if not sep or probe not in PROBES:
            print(f"quality-ratchet: bad --report {item!r}; use PROBE=FILE with PROBE in {PROBES}", file=sys.stderr)
            return 2
        reports[probe] = file
        if probe not in probes:
            probes.append(probe)

    bad = [p for p in args.paths if p.startswith("-")]
    if bad:
        print(f"quality-ratchet: refusing path that looks like an option: {bad[0]!r}", file=sys.stderr)
        return 2

    root = Path.cwd()
    baseline_path = Path(args.baseline)
    try:
        baseline = load_baseline(baseline_path)
        findings = collect(probes, args.paths, reports, root)
    except ToolError as exc:
        print(f"quality-ratchet: no verdict: {exc}", file=sys.stderr)
        return 2

    if args.mode == "update":
        if baseline_path.exists() and not args.accept_new:
            grown, _ = compare(findings, baseline, probes)
            if grown:
                for f in grown:
                    print(f.render())
                print(f"quality-ratchet: refusing to add {len(grown)} new finding(s) to the baseline; fix them, "
                      "or pass --accept-new for a deliberate, reviewed exception")
                return 1
        data = build_baseline(findings, probes, baseline)
        baseline_path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        total = sum(e["count"] for e in data["findings"].values())
        print(f"quality-ratchet: wrote {baseline_path} with {total} finding(s) across {len(data['findings'])} fingerprint(s)")
        return 0

    new, fixed = compare(findings, baseline, probes)
    if not baseline_path.exists():
        print(f"quality-ratchet: no baseline at {baseline_path}; every finding counts as new. "
              f"Run `quality-ratchet.py update` once and commit the file to start the ratchet.")
    for f in new:
        print(f.render())
    print(f"quality-ratchet: {len(findings)} finding(s), {len(new)} new, {fixed} fixed "
          f"(probes: {', '.join(probes)})")
    if fixed:
        print("quality-ratchet: fixed findings are still in the baseline; run `update` to lock the gain in")
    if new:
        if args.enforce:
            print("quality-ratchet: FAIL: fix the new findings above, or, for a deliberate exception, "
                  "suppress it in the tool's own config with a reason")
            return 1
        print("quality-ratchet: report mode: new findings do not fail the run (pass --enforce to fail)")
    return 0


def entry() -> int:
    try:
        return main()
    except Exception as exc:  # noqa: BLE001 - an unexpected tool output must not read as "new findings"
        print(f"quality-ratchet: no verdict: internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(entry())
