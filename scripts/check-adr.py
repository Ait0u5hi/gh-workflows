#!/usr/bin/env python3
"""Check architecture decision records against the shared format (MADR 4.0.0 with a revisit-by date and a
required Confirmation section; templates/adr-template.md).

    python3 scripts/check-adr.py adr/0007-x.md [more files]
    python3 scripts/check-adr.py --deleted-from origin/main [files]

For each file given:
  - front matter (between --- lines at the top) holds status, date, revisit-by and visibility; both dates are
    YYYY-MM-DD; visibility is "internal" (the record stays in a private repository) or "public" (a record
    written for users and contributors, which the public-text check then lets into a public repository);
  - sections "Context and Problem Statement", "Considered Options", "Decision Outcome", "Consequences" and
    "Confirmation" are present (any heading level) and hold text other than comments;
  - "Considered Options" lists two or more options;
  - a status "superseded by ..." names a record that exists next to this one (a path, or a number such as
    ADR-0012 matched against a file name starting 0012).
With --deleted-from BASE it also reports every file in an adr/ directory deleted between BASE and HEAD:
superseded records are kept, never deleted.

Only new or edited records need to follow this format; existing records keep their shape. Pass the files a
change adds or edits.

Exit 0 = clean. Exit 1 = findings, one line each: "<file>: <rule>: <detail>". Exit 2 = bad usage or a file
that cannot be read.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REQUIRED_FIELDS = ("status", "date", "revisit-by", "visibility")
VISIBILITIES = ("internal", "public")
DATE_FIELDS = ("date", "revisit-by")
REQUIRED_SECTIONS = ("Context and Problem Statement", "Considered Options", "Decision Outcome",
                     "Consequences", "Confirmation")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEADING = re.compile(r"^(#{2,6})\s+(.+?)\s*#*\s*$")
LIST_ITEM = re.compile(r"^\s*(?:[*+-]|\d+[.)])\s+\S")
COMMENT = re.compile(r"<!--.*?-->", re.S)
SUPERSEDED = re.compile(r"^superseded by\s+(.+)$", re.I)


def front_matter(text: str) -> dict[str, str] | None:
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    out: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return out
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if sep:
            out[key.strip()] = value.strip().strip("\"'")
    return None  # no closing ---


def sections(text: str) -> dict[str, str]:
    """Heading title -> its body up to the next heading of any level (comments removed)."""
    body = COMMENT.sub("", text)
    out: dict[str, str] = {}
    current = None
    for line in body.split("\n"):
        m = HEADING.match(line)
        if m:
            current = m.group(2).strip()
            out.setdefault(current, "")
            continue
        if current is not None:
            out[current] += line + "\n"
    return out


def superseded_target_exists(target: str, here: Path) -> bool:
    link = re.search(r"\(([^)]+\.md)\)", target)
    candidates = [link.group(1)] if link else []
    candidates.append(target.strip())
    for c in candidates:
        if (here.parent / c).is_file():
            return True
    num = re.search(r"(\d{3,5})", target)
    if num:
        n = num.group(1)
        return any(p.name.startswith(n) and p != here for p in here.parent.glob("*.md"))
    return False


def check_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    findings = []
    fm = front_matter(text)
    if fm is None:
        findings.append(f"{path}: missing-front-matter: no --- block at the top")
        fm = {}
    else:
        for key in REQUIRED_FIELDS:
            if not fm.get(key):
                findings.append(f"{path}: missing-field: {key}")
        for key in DATE_FIELDS:
            if fm.get(key) and not DATE.match(fm[key]):
                findings.append(f"{path}: bad-date: {key} is {fm[key]!r}, expected YYYY-MM-DD")
        vis = re.sub(r"\s+#.*$", "", fm.get("visibility") or "").strip("\"' ")
        if vis and vis.lower() not in VISIBILITIES:
            findings.append(f"{path}: bad-visibility: visibility is {vis!r}, expected internal or public")
        m = SUPERSEDED.match(fm.get("status", ""))
        if m and not superseded_target_exists(m.group(1), path):
            findings.append(f"{path}: superseded-target-missing: {m.group(1)!r} names no record in {path.parent}")
    secs = sections(text)
    for name in REQUIRED_SECTIONS:
        if name not in secs:
            findings.append(f"{path}: missing-section: {name}")
        elif not secs[name].strip():
            findings.append(f"{path}: empty-section: {name}")
    if "Considered Options" in secs:
        n = sum(1 for line in secs["Considered Options"].split("\n") if LIST_ITEM.match(line))
        if n < 2:
            findings.append(f"{path}: too-few-options: Considered Options lists {n}, needs 2 or more")
    return findings


def deleted_records(base: str) -> list[str]:
    r = subprocess.run(["git", "diff", "--name-only", "--diff-filter=D", "--no-renames", f"{base}...HEAD"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise OSError(f"git diff against {base} failed: {r.stderr.strip()}")
    return [p for p in r.stdout.splitlines() if "adr" in Path(p).parts[:-1]]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="check-adr.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--deleted-from", metavar="BASE", help="also refuse adr/ files deleted since BASE")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if not args.files and not args.deleted_from:
        ap.print_usage(sys.stderr)
        print("check-adr.py: give ADR files, --deleted-from BASE, or both", file=sys.stderr)
        return 2
    findings: list[str] = []
    try:
        for f in args.files:
            findings += check_file(f)
        if args.deleted_from:
            findings += [f"{p}: deleted: superseded records are kept, never deleted"
                         for p in deleted_records(args.deleted_from)]
    except (OSError, UnicodeDecodeError) as e:
        print(f"check-adr.py: {e}", file=sys.stderr)
        return 2
    for line in findings:
        print(line)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
