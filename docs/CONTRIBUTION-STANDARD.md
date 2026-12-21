# The Ait0u5hi contribution standard

The shared rules for contributing to any repo in this fleet. Each repo keeps a short
`CONTRIBUTING.md` that links here and adds only what is specific to it — build commands, language
gotchas, where its decision records live. This document is the part that does not vary.

If you are reading this because you want to change something: the short version is **one concern per
PR, a Conventional-Commit title, and evidence a reviewer can re-run in one line.**

---

## Starting a new repository

A new repository starts from the standard, before its first commit of code. From a clone of this
library:

```bash
python3 scripts/repo-standard.py init path/to/new-repo     # copies what is missing, never overwrites
python3 scripts/repo-standard.py check path/to/new-repo    # must pass before the first push
```

`init` adds CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, CODEOWNERS, the pull request and issue templates,
Dependabot, the zizmor config, a contributor mapping for a noreply commit email, and the caller workflows (PR checks, public scan, dependency review, CodeQL, and OSV
and the quality ratchet for Python). It copies them from this library's `origin/main` and pins each reusable to
that commit. It never overwrites a file, in any place GitHub reads it. Then it lists what is left by hand:
placeholders, a licence, the `PRIVATE_NAMES` and `PR_FORBIDDEN_WORDS` repository secrets, the ratchet baseline,
and any `pr-format.yml` or `pr-governance.yml` that `pr-checks.yml` replaces. `check` refuses the repo until the
files are there and the required checks run on pull requests in a mode that can fail them. Run `check` on an
existing repo to find what it lacks. Copying another repo's setup is not a substitute: it carries that repo's gaps
with it. The defaults (the CODEOWNERS entry, the conduct contact) are this library's maintainer's; pass `--contact`
and edit CODEOWNERS for a repo someone else maintains.

## 1. Contribution priorities

Roughly the order things get attention:

1. **Bug fixes** — crashes, wrong behaviour, data loss.
2. **Security hardening** — injection, path traversal, credential exposure, supply chain.
3. **Cross-platform correctness** — these repos target portable Linux and Windows.
4. **Robustness** — error handling, retries, graceful degradation.
5. **Features** — welcome, but say what problem they solve before building.
6. **Documentation** — especially fixing something that is wrong or unrunnable.

## 2. Before you start: search first

Duplicates are common and a minute up front keeps the queue clean.

```bash
# --state takes open OR closed, not "all" - run it twice.
gh search issues --repo Ait0u5hi/<repo> --state open  "<your terms>"
gh search issues --repo Ait0u5hi/<repo> --state closed "<your terms>"
gh search prs    --repo Ait0u5hi/<repo> --state closed "<your terms>"
```

**The tracker lags the code.** Plenty of requested features already exist in-tree, so search the
source too, not just issues.

> Search with `rg -uu` (or `grep -r`), not bare `rg`: ripgrep skips gitignored and hidden files by
> default and still exits cleanly, so an incomplete answer looks like a clean one.

## 3. Ground rules

1. **Conventional Commits.** `type(scope): summary` for every commit subject and PR title.
   - Types: `feat fix docs style refactor perf test build ci chore revert`.
   - Imperative mood ("add", not "added"), no closing period, 72 characters or fewer.
   - The scope is the area touched (`render-lint`, `tokens`, `ci`), never the repository name, and
     no card id or other suffix goes in the title.
   - `!` after the type or scope marks a breaking change: `feat(tokens)!: rename muted to subtle`.
   - The body (optional, after one blank line) says why the change was needed, wrapped at 72
     columns. Reference issues as `Refs #12`; `Closes #12` goes in the PR body, not in commits.
   The PR title becomes the squashed commit subject, and it is checked (see §7).
2. **One concern per PR, one logical change per commit.** No unrelated commits riding along. A drive-by cleanup in a bug-fix PR
   makes the bug fix harder to review and harder to revert.
3. **Pin third-party GitHub Actions by commit SHA**, with a `# vX.Y.Z` comment. A moving tag is a
   supply-chain hole. Reusables from this org may be referenced as `@v2` or `@main`.
4. **Cross-platform Python.** No unguarded `os.killpg`, `signal.SIGKILL`, `os.fork`, or hardcoded
   `/tmp`. Use `tempfile`, `pathlib`, and `subprocess` timeouts. If a line is genuinely
   platform-gated, mark it `# windows-footgun: ok`. The `crossplatform-lint` check enforces this.
5. **No secrets, ever** — not in code, tests, fixtures or examples. Config takes environment
   variable references. Note that some repos scan *every tracked text file* for absolute home paths
   and IPs, so write paths as `~/...` or relative even in documentation.

## 4. Attribution

Map your commit email once so CI passes:

```bash
python3 scripts/add_contributor.py <your-git-email> <your-github-login>
```

Bot emails (`github-actions`, `dependabot`, `+…@users.noreply.github.com`) resolve automatically.

**Credit the human first.** The person who made the decisions is the commit author, with their
GitHub noreply address as the commit email. An AI tool is never the author or a co-author.

**Trailers.** Only these, in the last paragraph of the message:

- `Assisted-by: Claude Code` when an AI tool wrote or substantially changed the commit. The tool
  name only: no model name, no version, no link.
- `Co-authored-by: Name <login@users.noreply.github.com>` for a human who co-wrote it.
- `Signed-off-by:` only where a repository requires a DCO, and only by a human.

**Never in a commit message:** links to chat or agent sessions (`claude.ai/...`, session ids),
`Claude-Session:` or `Copilot-Session:` trailers, `Co-authored-by:` naming an AI, machine names, home
paths, private IPs, private repository names, secrets, or `@mentions`.

Existing history is not rewritten to meet these rules; they apply to new commits.

## 5. Architecture Decision Records

When a change settles a durable question — why this design and not the obvious alternative — write
an ADR rather than burying the reasoning in a PR description. Every record says who it is for in its
front matter, `visibility: internal` or `visibility: public`:

- **internal** (the default when unsure): the record lives in a private repository's `adr/`
  directory. In a public repository the public-text check refuses it (rule `internal-doc`), as it
  refuses any new file in an `adr/` directory or with `adr` or `decision` in its name.
- **public**: a record written for users and contributors, which may sit in the public repository's
  `adr/` directory; the check lets it through on that line alone. It states the decision, the options
  in plain terms and what follows for someone using or changing the code. Comparisons with named
  tools or peers, market research, plans and cost reasoning stay in an internal record in the private
  repository, and the public record does not link to it. Every other public-text rule (private names,
  paths, internal phrasing) still applies to it.

Write one when the decision is expensive to reverse, when you rejected a reasonable alternative for
a non-obvious reason, or when the next person will otherwise ask "why on earth is it like this".

When a decision replaces an earlier one, retire the old one in the same PR: mark it superseded and
have the new one name what it supersedes. A decision record that quietly stops being true is worse
than none.

**Format (since 2026-12): [MADR 4.0.0](https://github.com/adr/madr/tree/4.0.0)** with three additions:
`revisit-by` and `visibility` fields in the front matter, and an `Adoption trigger` section that names the event which
would reopen a deferred or rejected option. MADR's `Confirmation` section (how compliance is checked)
is required, not optional. Start from [`templates/adr-template.md`](../templates/adr-template.md).

`python3 scripts/check-adr.py <files>` checks the front matter (`status`, `date`, `revisit-by`,
`visibility`), the required sections and that at least two options were considered;
`--deleted-from <base>` also refuses a record deleted from an `adr/` directory. A superseded record
is kept with status `superseded by ADR-NNNN`, never deleted.

Records written before this format keep their shape. Use the template for every new record, and move
a record to it when you edit it for any other reason.

## 6. Security

- **Do not open a public issue for a vulnerability.** Use the repo's private advisory form
  (Security → Report a vulnerability) — see that repo's `SECURITY.md`.
- Treat anything from outside the process as untrusted: web pages, tool output, model output, file
  contents. Validate at the boundary; never pass it to a shell unquoted.
- **Dependency pinning:** post-1.0 dependencies get a compatible-release bound with an upper limit;
  pre-1.0 gets a tight minor window. No unbounded requirements.

## 7. Pull requests

**Branch naming:** `fix/short-description`, `feat/short-description`, `docs/short-description`.

**Before you open it:**
- Run the repo's full verification (`make validate` / `make ci` — the repo's `CONTRIBUTING.md` says
  which). Do not stop at the type checker.
- Re-read your own diff. Most review comments are things the author would have caught on a re-read.

**In the description, give evidence a reviewer can re-run.** This is the single thing that most
speeds up review: a claim plus the one-line command that checks it — an exact `file:line`, a
paste-able script, the actual command output. "I tested it" is not evidence; a command a reviewer
can run and see the same result is.

**The template.** Every PR body uses the shared template: **Why**, **What changes**, **Evidence**,
**Not verified**, **AI assistance**, **Checklist**. The account default lives in the public
`Ait0u5hi/.github` repository; `templates/PULL_REQUEST_TEMPLATE.md` here is the same text for repos
that keep their own copy. Card PRs tick their acceptance criteria under Evidence.

**AI disclosure** lives in the PR, not in history: one plain line under `## AI assistance` (the tool
and what it did, or "None"), plus the `source:agent` or `source:human` label. No session links,
transcripts or model versions anywhere in the PR title, body or comments. An agent that opens a PR
leaves out any attribution footer; the `agent-footer` check strips one that slips through.

**Merging.** Squash, with the commit title set to the PR title and the message set to the commit
messages, so the PR body never enters git history. Delete the branch after merge. Apply once per
repo:

```sh
gh api -X PATCH repos/OWNER/REPO \
  -F allow_squash_merge=true \
  -f squash_merge_commit_title=PR_TITLE -f squash_merge_commit_message=COMMIT_MESSAGES \
  -f merge_commit_title=PR_TITLE -f merge_commit_message=PR_TITLE \
  -F delete_branch_on_merge=true
```

**What must be green:** the `pr-governance` checks (attribution, cross-platform lint, required repo
docs, PR title, documented commands).

## 8. The verification bar

**A test must be able to fail for the reason it names.**

That sounds obvious and is routinely violated. The common shape:

```python
# Useless. Cannot fail when the feature breaks.
assert "setError" in bundle_source
```

Substring-presence assertions are **monotone under text addition** — `x in text` can never start
failing because someone *added* code. So a test built only from `in` checks cannot detect a missing
render, a value written but never read, or a branch that stopped executing. It will sit green
through the exact regression it was written to catch. (Measured case: a regression test asserted a
state declaration and two setter calls while claiming to pin a *rendered* error surface; the value
was written four times and read zero times, the feature was broken, and the suite was green.)

Instead:

- **Red before green.** Confirm the test fails *before* the fix and passes after. A test that has
  never failed has never been tested.
- **Assert on behaviour** — the returned value, the rendered output, the side effect — not on the
  presence of the code that is supposed to produce it.
- **A self-report is not evidence.** "I verified this" from a person or an agent is a claim. The
  command output is the evidence.
- **Prefer a gate that refuses over a document that asks.** Where these two disagree, only the gate
  is load-bearing. Adopted is not the same as enforced.

## 9. Where enforcement is real, and where it is not

Being straight about this, because pretending otherwise is the failure mode §8 warns about.

- **`gh-workflows` is public**, so rulesets are available to it, and since 2026-11-11 they are on:
  `main` requires a squash-merged pull request whose CI and PR Governance checks (meta-lint,
  unit-tests, contributor-check, crossplatform-lint, repo-docs, pr-title, doc-commands) pass,
  with no bypass, and `v*` tags can only be created, moved or deleted by a repository admin. A red
  check there genuinely blocks the merge.
- **Private repos on a free plan** can't use branch protection or rulesets at all
  (`403 Upgrade to GitHub Pro or make this repository public`). Their checks run and report, but
  **nothing stops a merge past a red check**. Treat them as advisory.
- Wherever checks are advisory, the real gate is human review — ideally by someone other than the
  author — before the change is merged or released.
- On `pull_request`, GitHub runs the workflow files from the PR itself, so a PR can edit the check
  that judges it. Only a required check, plus review of `.github/workflows/` changes, closes that.

If you are contributing to a private repo here, the checks are a courtesy to you, not a wall. Read
them.
