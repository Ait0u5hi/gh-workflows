#!/usr/bin/env python3
"""Merge a small agent pull request on its own once every check on it has passed.

Run by reusable-auto-merge.yml after a caller's workflow_run event. It reads the
pull request through the API only: no file of the pull request is checked out or
run. It merges only when every gate below holds, and otherwise says which gate
held it back and exits 0, so a refusal is never a red check.

Gates, cheapest first (the shape of the fleet's merge_auto_chain):
  kill_switch     the repository variable AUTO_MERGE_DISABLED is "true"
  one_pr          exactly one open pull request has this head commit
  same_repo       the head branch lives in this repository (never a fork)
  base_default    it targets the default branch
  not_draft       it is ready for review
  agent_branch    its branch starts with one of the agent prefixes
  no_opt_out      it does not carry the label no-auto-merge
  files_cap       at most max-files changed files
  lines_cap       at most max-lines added plus deleted lines
  protected_path  no changed path (old or new name) matches a protected pattern
  checks          at least one other check ran; every check on the head commit
                  finished as success, skipped or neutral; every commit status
                  is success; each required check name is among them
  mergeable       GitHub reports it mergeable
The merge names the head commit, so a push after the checks ran makes it fail.

When the default branch requires a merge queue (a ruleset's merge_queue rule),
GitHub refuses a direct merge, so the gate adds the pull request to the queue
instead, naming the same head commit; the queue then tests it on top of the
commits ahead of it and merges it with the ruleset's merge method. Adding to
the queue needs a token with pull-requests: write as well as contents: write.

Exit 0 = merged, waiting or held back. Exit 1 = an API call failed. Exit 2 = bad usage.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

# the fleet's security_touch_patterns, then what
# changes how this repository builds, checks or depends on others.
DEFAULT_PROTECTED = [
    "**/auth/**", "**/crypto/**", "**/*secret*", "**/requirements*.txt",
    "**/package.json", "**/Cargo.toml", "**/go.mod",
    ".github/**", "**/action.yml", "**/action.yaml", "**/CODEOWNERS",
    "**/*.lock", "**/package-lock.json", "**/pnpm-lock.yaml", "**/go.sum",
    "**/pyproject.toml", "**/setup.py", "**/setup.cfg", "**/Pipfile*",
    "**/requirements/**", "**/Makefile", "**/Dockerfile*", "**/*.pem",
    "**/*.key", "**/.env*", "**/*credential*", "**/*token*",
    "**/SECURITY.md", "**/LICENSE*", "**/NOTICE*",
]
GOOD_CONCLUSIONS = {"success", "skipped", "neutral"}
OPT_OUT_LABEL = "no-auto-merge"
MERGE_METHODS = {"merge", "squash", "rebase"}


def glob_to_regex(pattern: str) -> re.Pattern:
    """`**/` = any folders (or none), `**` = anything, `*` = within one path part."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?"); i += 3
        elif pattern.startswith("**", i):
            out.append(".*"); i += 2
        elif pattern[i] == "*":
            out.append("[^/]*"); i += 1
        elif pattern[i] == "?":
            out.append("[^/]"); i += 1
        else:
            out.append(re.escape(pattern[i])); i += 1
    return re.compile("".join(out) + r"\Z", re.IGNORECASE)


def protected_hits(paths, patterns):
    """(path, pattern) for every path a pattern matches."""
    compiled = [(p, glob_to_regex(p)) for p in patterns]
    return [(path, p) for path in paths for p, rx in compiled if rx.match(path)]


def decide(pr, files, check_runs, statuses, cfg):
    """Return ("merge" | "wait" | "hold", [reasons]). Pure: no I/O, for the tests."""
    held = []
    if pr["head"]["repo"] is None or pr["head"]["repo"]["full_name"] != cfg["repo"]:
        return "hold", ["same_repo: the branch is in another repository"]
    if pr["base"]["ref"] != cfg["default_branch"]:
        held.append("base_default: it does not target the default branch")
    if pr.get("draft"):
        held.append("not_draft: it is a draft")
    if not any(pr["head"]["ref"].startswith(p) for p in cfg["prefixes"]):
        held.append("agent_branch: the branch is not an agent branch")
    if any(l["name"] == OPT_OUT_LABEL for l in pr.get("labels", [])):
        held.append(f"no_opt_out: it carries the label {OPT_OUT_LABEL}")
    if pr["changed_files"] > cfg["max_files"]:
        held.append(f"files_cap: {pr['changed_files']} files, the cap is {cfg['max_files']}")
    lines = pr["additions"] + pr["deletions"]
    if lines > cfg["max_lines"]:
        held.append(f"lines_cap: {lines} lines, the cap is {cfg['max_lines']}")
    if len(files) != pr["changed_files"]:
        held.append("protected_path: the file list is incomplete")
    paths = []
    for f in files:
        paths.append(f["filename"])
        if f.get("previous_filename"):
            paths.append(f["previous_filename"])
    hits = protected_hits(paths, cfg["protected"])
    if hits:
        held.append(f"protected_path: {len(hits)} changed path(s) match a protected pattern")
    if held:
        return "hold", held

    others = [c for c in check_runs if c["name"] not in cfg["self_checks"]]
    if not others:
        return "wait", ["checks: no other check has run yet"]
    running = [c for c in others if c["status"] != "completed"]
    bad = [c for c in others if c["status"] == "completed" and c["conclusion"] not in GOOD_CONCLUSIONS]
    if bad:
        return "hold", [f"checks: {len(bad)} check(s) did not pass"]
    names = {c["name"] for c in others}
    missing = [n for n in cfg["required"] if n not in names]
    if running or missing:
        return "wait", [f"checks: {len(running)} still running, {len(missing)} required not started"]
    if statuses["total_count"] and statuses["state"] != "success":
        verdict = "wait" if statuses["state"] == "pending" else "hold"
        return verdict, [f"checks: commit status is {statuses['state']}"]
    if pr.get("mergeable") is not True:
        return "wait", ["mergeable: GitHub has not reported it mergeable"]
    return "merge", []


ENQUEUE = """mutation($id: ID!, $sha: GitObjectID!) {
  enqueuePullRequest(input: {pullRequestId: $id, expectedHeadOid: $sha}) {
    mergeQueueEntry { position }
  }
}"""


def queue_required(rules):
    """True when the branch rules GitHub reports for the default branch include a merge queue."""
    return any(r.get("type") == "merge_queue" for r in rules or [])


def enqueue_message(reply):
    """(added, words) from the reply to the enqueue mutation. Pure, for the tests."""
    errors = (reply or {}).get("errors") or []
    if errors:
        kinds = sorted({e.get("type") or "ERROR" for e in errors})
        hint = (" (the token needs pull-requests: write and contents: write)"
                if "FORBIDDEN" in kinds else "")
        return False, f"GitHub refused to add it to the merge queue ({', '.join(kinds)}){hint}"
    entry = (((reply or {}).get("data") or {}).get("enqueuePullRequest") or {}).get("mergeQueueEntry")
    if not entry:
        return False, "GitHub did not report a merge queue entry"
    return True, f"added to the merge queue at position {entry.get('position')}"


class Api:
    def __init__(self, base, repo, token, graphql_url=None):
        self.base, self.repo, self.token = base.rstrip("/"), repo, token
        self.graphql_url = graphql_url or f"{self.base}/graphql"

    def _send(self, url, method, body):
        req = urllib.request.Request(
            url, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.token}",
                     "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")

    def call(self, method, path, body=None):
        return self._send(f"{self.base}/repos/{self.repo}{path}", method, body)

    def graphql(self, query, variables):
        return self._send(self.graphql_url, "POST", {"query": query, "variables": variables})

    def pages(self, path, key=None, limit=30):
        out = []
        for page in range(1, limit + 1):
            sep = "&" if "?" in path else "?"
            got = self.call("GET", f"{path}{sep}per_page=100&page={page}")
            items = got[key] if key else got
            out.extend(items)
            if len(items) < 100:
                break
        return out


def config_from_env(env):
    try:
        cfg = {
            "repo": env["GITHUB_REPOSITORY"],
            "max_files": int(env.get("MAX_FILES", "5")),
            "max_lines": int(env.get("MAX_LINES", "100")),
            # fleet/ is left out on purpose: fleet cards merge through the fleet's own
            # publish gate, which also wants an independent reviewer.
            "prefixes": env.get("BRANCH_PREFIXES", "claude/").split(),
            "protected": DEFAULT_PROTECTED + env.get("PROTECTED_PATHS", "").split(),
            "required": env.get("REQUIRED_CHECKS", "").split(),
            "self_checks": {env.get("SELF_CHECK", "auto-merge / auto-merge"), "auto-merge"},
            "method": env.get("MERGE_METHOD", "merge"),
            "head_sha": env["HEAD_SHA"],
            "dry_run": env.get("DRY_RUN", "false") == "true",
        }
    except (KeyError, ValueError) as e:
        print(f"::error::auto-merge: bad configuration ({e.__class__.__name__})")
        return None
    if cfg["method"] not in MERGE_METHODS or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", cfg["head_sha"]):
        print("::error::auto-merge: merge-method or head commit is not valid")
        return None
    if not cfg["prefixes"] or cfg["max_files"] < 1 or cfg["max_lines"] < 1:
        print("::error::auto-merge: caps and branch prefixes must be set")
        return None
    return cfg


def main(env=os.environ):
    if env.get("AUTO_MERGE_DISABLED", "").lower() == "true":
        print("kill_switch: AUTO_MERGE_DISABLED is true; nothing merges")
        return 0
    cfg = config_from_env(env)
    if cfg is None:
        return 2
    api = Api(env.get("GITHUB_API_URL", "https://api.github.com"), cfg["repo"], env["GITHUB_TOKEN"],
              env.get("GITHUB_GRAPHQL_URL"))
    try:
        cfg["default_branch"] = api.call("GET", "")["default_branch"]
        prs = [p for p in api.call("GET", f"/commits/{cfg['head_sha']}/pulls")
               if p["state"] == "open" and p["head"]["sha"] == cfg["head_sha"]]
        if len(prs) != 1:
            print(f"one_pr: {len(prs)} open pull requests have this commit; nothing merges")
            return 0
        pr = api.call("GET", f"/pulls/{prs[0]['number']}")
        files = api.pages(f"/pulls/{pr['number']}/files")
        runs = api.pages(f"/commits/{cfg['head_sha']}/check-runs?filter=latest", key="check_runs")
        statuses = api.call("GET", f"/commits/{cfg['head_sha']}/status")
        verdict, reasons = decide(pr, files, runs, statuses, cfg)
        print(f"pull request #{pr['number']}: {verdict}")
        for r in reasons:
            print(f"  {r}")
        if verdict != "merge":
            return 0
        branch = urllib.parse.quote(cfg["default_branch"], safe="")
        queued = queue_required(api.call("GET", f"/rules/branches/{branch}"))
        if cfg["dry_run"]:
            print("dry run: every gate holds; " + ("not adding it to the merge queue" if queued else "not merging"))
            return 0
        if queued:
            added, words = enqueue_message(api.graphql(ENQUEUE, {"id": pr["node_id"], "sha": cfg["head_sha"]}))
            print(f"#{pr['number']}: {words}" if added else f"::warning::auto-merge: #{pr['number']}: {words}; nothing merged")
            return 0
        api.call("PUT", f"/pulls/{pr['number']}/merge",
                 {"merge_method": cfg["method"], "sha": cfg["head_sha"]})
        print(f"merged #{pr['number']} at its checked head commit ({cfg['method']})")
        return 0
    except urllib.error.HTTPError as e:
        if e.code in (405, 409, 422):
            print(f"::warning::auto-merge: GitHub refused the merge (HTTP {e.code}); nothing merged")
            return 0
        print(f"::error::auto-merge: API call failed (HTTP {e.code})")
        return 1
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as e:
        print(f"::error::auto-merge: API call failed ({e.__class__.__name__})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
