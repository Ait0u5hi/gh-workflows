#!/usr/bin/env python3
"""Delete a repository's old Actions artifacts, keeping the newest few of each kind.

Artifact storage on a private repo counts against the account's shared Actions and Packages
storage (500 MB on the free plan) for every hour an artifact exists. A workflow that uploads a
build on every push piles up copies that nobody downloads: one repo here held 35 copies of a
160 MB build, 5.6 GB in all, under a 7-day retention.

An artifact's "kind" is its name with a trailing "-<number>" removed, so `build-ci-229` and
`build-ci-230` are one kind (`build-ci`) and `osv-scanner-sarif` is its own. The newest `--keep`
artifacts of each kind stay; every other unexpired artifact is deleted. Expired artifacts are
already gone from storage and are skipped, and nothing younger than
`--min-age-minutes` (default 60) is deleted, so a run still in progress keeps its own artifacts.

Reads GITHUB_REPOSITORY, GITHUB_API_URL and GH_TOKEN (needs `actions: write`).
Exit 0 = done (or nothing to do). Exit 1 = a delete or list call failed. Exit 2 = bad usage.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
from datetime import datetime, timedelta, timezone
import urllib.request
from collections import defaultdict

# Only "-<digits>" at the very end: "coverage-python-3.12" and "linux-arm64" keep their names.
# A matrix that names artifacts "x-18", "x-20" would be one kind; pick another --keep or name.
RUN_COUNTER = re.compile(r"-\d+$")


def kind_of(name: str) -> str:
    """Name with a trailing run counter removed; a name that is all digits stays itself."""
    stripped = RUN_COUNTER.sub("", name)
    return stripped or name


def plan(artifacts: list[dict], keep: int, min_age_minutes: int = 0,
         now: datetime | None = None) -> list[dict]:
    """The artifacts to delete: unexpired ones past the newest `keep` of their kind.

    An artifact younger than `min_age_minutes` is never deleted: a run still in progress may
    not have downloaded its own artifact yet.
    """
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(minutes=min_age_minutes)
    groups: dict[str, list[dict]] = defaultdict(list)
    for art in artifacts:
        if not art.get("expired"):
            groups[kind_of(art["name"])].append(art)
    doomed = []
    for arts in groups.values():
        # created_at is ISO 8601 UTC, so text order is time order; id breaks ties.
        arts.sort(key=lambda a: (a["created_at"], a["id"]), reverse=True)
        doomed.extend(a for a in arts[keep:] if _created(a) <= cutoff)
    return doomed


def _created(art: dict) -> datetime:
    return datetime.fromisoformat(art["created_at"].replace("Z", "+00:00"))


def _request(method: str, url: str, token: str) -> tuple[int, dict]:
    req = urllib.request.Request(url, method=method, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed https API URL
        body = resp.read()
        return resp.status, (json.loads(body) if body else {})


def list_artifacts(api: str, repo: str, token: str) -> list[dict]:
    out, page = [], 1
    while True:
        _, data = _request("GET", f"{api}/repos/{repo}/actions/artifacts?per_page=100&page={page}", token)
        batch = data.get("artifacts", [])
        out.extend(batch)
        if len(batch) < 100:
            return out
        page += 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", type=int, default=1, help="newest artifacts to keep per kind (default 1)")
    ap.add_argument("--min-age-minutes", type=int, default=60,
                    help="never delete an artifact younger than this (default 60)")
    ap.add_argument("--dry-run", action="store_true", help="list what would go, delete nothing")
    args = ap.parse_args(argv)
    if args.keep < 0 or args.min_age_minutes < 0:
        print("--keep and --min-age-minutes must be 0 or more", file=sys.stderr)
        return 2
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GH_TOKEN", "")
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    if not repo or not token:
        print("GITHUB_REPOSITORY and GH_TOKEN must be set", file=sys.stderr)
        return 2

    try:
        artifacts = list_artifacts(api, repo, token)
    except (OSError, ValueError) as exc:  # URLError, timeouts, bad JSON
        print(f"listing artifacts failed: {exc}", file=sys.stderr)
        return 1
    doomed = plan(artifacts, args.keep, args.min_age_minutes)
    live = sum(a["size_in_bytes"] for a in artifacts if not a.get("expired"))
    freed = sum(a["size_in_bytes"] for a in doomed)
    verb = "would delete" if args.dry_run else "deleting"
    print(f"{len(artifacts)} artifacts, {live / 1e6:.1f} MB unexpired; {verb} {len(doomed)} ({freed / 1e6:.1f} MB)")

    failed = 0
    for art in doomed:
        print(f"  {art['name']}  {art['size_in_bytes'] / 1e6:.1f} MB  {art['created_at']}")
        if args.dry_run:
            continue
        try:
            _request("DELETE", f"{api}/repos/{repo}/actions/artifacts/{art['id']}", token)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:  # already gone (expired or deleted by a parallel run)
                continue
            print(f"    delete failed: HTTP {exc.code}", file=sys.stderr)
            failed += 1
        except (OSError, ValueError) as exc:  # URLError, timeouts
            print(f"    delete failed: {exc}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
