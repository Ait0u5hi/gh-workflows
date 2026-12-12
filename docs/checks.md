<!-- GENERATED from checks.yaml by scripts/checks_catalog.py - do not edit by hand.
     Edit checks.yaml, then run: python3 scripts/checks_catalog.py render -->

# Checks catalog

Every check this library provides, what it refuses, how it is reached, and whether it blocks by default. `scripts/checks_matrix.py` reports which of these a given repo actually runs, through which entry point, at which ref and in which mode. A call that its own `if:` switches off is left out, and one that an `if:` may skip or that cannot fail the job is not shown as enforced.

## Rules

### One implementation, three entry points

A check is implemented once: a script under `scripts/`, or, when it wraps a third-party tool or lives inline, one reusable workflow. That one implementation is reached three ways. (1) CI: a reusable workflow or composite action, the backstop at PR time. (2) Local: a pre-commit hook in `.pre-commit-hooks.yaml`, which runs before the commit, costs no Actions minutes and also reaches repos that have no remote. (3) Agent gates: automation and coding-assistant hooks call the same script from a pinned tag, never from a live working tree. A new entry point wraps the existing script; it never re-implements the check, and the unit tests fail if a hook's entry does not invoke the script the catalog names.

### Report-only first, then flip per repo

Callers pin a moving major tag (`@v2`), so a change to a reusable reaches every caller at once. A new blocking check therefore ships report-only first: its entry points take an `enforce` input that defaults to false, and a finding is printed without failing the job. It flips to enforce one repo at a time, by setting that input in the repo's caller stub, once the check has produced zero false positives in that repo. The catalog's `mode` records what a caller on the defaults gets; `checks_matrix.py` shows each repo's effective mode.

## Modes

- `report`: a finding is printed or uploaded (for example to the Security tab), but the job does not fail
- `enforce`: a finding fails the job, or the commit when run from pre-commit

## Checks

| id | refuses | mode | CI | pre-commit | script |
|---|---|---|---|---|---|
| `windows-footguns` | Python that breaks on Windows (bare os.killpg / os.fork / signal.SIGKILL, os.kill(pid, 0), open() without encoding=, ...) | enforce | `reusable-crossplatform-lint.yml`, `actions/windows-footguns` | `windows-footguns` | `scripts/check-windows-footguns.py` |
| `content-scan` | Text matching the caller's forbidden-pattern list (private hostnames, internal jargon, journal-voice phrases) | enforce | `reusable-content-scan.yml`, `actions/content-scan` | `content-scan` | `scripts/content-scan.sh` |
| `public-text` | Private names, home-folder paths, private addresses, ids of private systems and insider phrases, in files, commit messages or pull request text | enforce | - | `public-text` | `scripts/check-public-text.py` |
| `public-scan` | A private name or a secret in the commits of the pull request or push (the whole history on dispatch), or in the pull request's branch name, title or body | enforce | `reusable-public-scan.yml`, `actions/public-scan` | - | `scripts/push-check.py` |
| `auto-merge` | To merge a pull request from a fork, a draft, a branch outside the agent prefixes, one over 5 files or 100 lines, one touching a protected path (workflows, dependency and lock files, auth, crypto, secrets, licences), or one with a check that did not pass | report | `reusable-auto-merge.yml`, `actions/auto-merge` | - | `scripts/auto-merge-gate.py` |
| `contributor-check` | A PR whose commit author emails have no mapping under contributors/emails/ | enforce | `reusable-contributor-check.yml` | - | - |
| `doc-commands` | In a doc's fenced shell blocks, a `--state` value that gh rejects (gh search issues/prs, gh issue list, gh pr list), or a gh or git command that does not split into shell words | enforce | `reusable-doc-commands.yml` | `doc-commands` | `scripts/check-doc-commands.py` |
| `repo-docs` | A repo missing CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, LICENSE or the PR template, or whose CONTRIBUTING does not link the shared standard | enforce | `reusable-repo-docs.yml` | `repo-docs` | `scripts/check-repo-docs.py` |
| `pr-title` | A PR title that is not a Conventional Commit | enforce | `reusable-pr-title.yml` | - | - |
| `gitleaks` | A secret in the commits of the pull request or push (the whole history on a schedule, on dispatch, or with the local scanner) | enforce | `reusable-security.yml` | - | - |
| `osv` | A dependency pinned at a version with a known OSV advisory | report | `reusable-osv.yml` | - | - |
| `codeql` | Code patterns CodeQL reports as vulnerabilities | report | `reusable-codeql.yml` | - | - |
| `dependency-review` | A PR that adds a dependency with a known vulnerability at or above fail-on-severity (default high) | enforce | `reusable-dependency-review.yml` | - | - |
| `spellcheck` | Misspellings codespell recognises in source and docs | enforce | `reusable-spellcheck.yml` | - | - |
| `link-check` | A broken link in markdown | enforce | `reusable-link-check.yml` | - | - |
| `ruff` | Python that fails ruff lint | enforce | `reusable-python-ci.yml` (input `run-ruff`, default on), `reusable-python-validation.yml` | - | - |
| `python-tests` | A Python repo whose pytest suite fails | enforce | `reusable-python-ci.yml`, `reusable-python-eval.yml` | - | - |
| `meta-lint` | Workflows that fail actionlint, yamllint or zizmor | enforce | `reusable-python-validation.yml` (input `meta-lint`, default on) | - | - |
| `plugin-manifest` | A plugin.yaml missing its required keys, or Python sources that do not compile | enforce | `reusable-python-validation.yml` (input `plugin-validate`, default off) | - | - |
| `node-ci` | A Node package whose install or build fails (and typecheck or tests, when the caller turns them on) | enforce | `reusable-node-ci.yml` | - | - |
| `go-ci` | A Go module that fails go build, go vet or go test (and golangci-lint, when the caller turns it on) | enforce | `reusable-go-ci.yml` | - | - |
| `deep-lint` | Files that fail super-linter's ruff, YAML, Actions, bash or markdown linters | enforce | `reusable-deep-lint.yml` | - | - |
| `release-notes` | A release tag that is not a plain v-version, or whose notes cannot be generated from the caller's cliff.toml | enforce | `reusable-release.yml` | - | - |

## Details

### `windows-footguns`: Cross-platform footguns

- Refuses: Python that breaks on Windows (bare os.killpg / os.fork / signal.SIGKILL, os.kill(pid, 0), open() without encoding=, ...)
- Red case: upstream: bpo-14484 (os.kill(pid, 0) is not a no-op on Windows)
- Mode: enforce
- CI: `reusable-crossplatform-lint.yml`, `actions/windows-footguns`
- Pre-commit: `windows-footguns`
- Script: `scripts/check-windows-footguns.py`
- Note: Suppress a genuinely platform-gated line with `# windows-footgun: ok`.

### `content-scan`: Forbidden content

- Refuses: Text matching the caller's forbidden-pattern list (private hostnames, internal jargon, journal-voice phrases)
- Red case: none-yet
- Mode: enforce
- CI: `reusable-content-scan.yml`, `actions/content-scan`
- Pre-commit: `content-scan`
- Script: `scripts/content-scan.sh`
- Note: The library ships no wordlist; patterns come from the caller's committed file, a secret, or both.

### `public-text`: Text for outside readers

- Refuses: Private names, home-folder paths, private addresses, ids of private systems and insider phrases, in files, commit messages or pull request text
- Red case: none-yet
- Mode: enforce
- CI: -
- Pre-commit: `public-text`
- Script: `scripts/check-public-text.py`
- Note: The private names come from outside the repo (`PRIVATE_NAMES`, or the file in git config `publictext.names`; `none` for a clone without a list); with neither the check refuses to run. A repo can list its allowed files in `.github/public-text-files.txt`. `--new` reports only what the given commits add. Paths and names are also found with JSON or numeric HTML escapes, percent-encoded, and with dashes (`-home-<name>-repo`). Not found: base64, the home folder of Windows, and `-home-<name>` alone outside `projects/`.

### `public-scan`: Private names and secrets in what a push made public

- Refuses: A private name or a secret in the commits of the pull request or push (the whole history on dispatch), or in the pull request's branch name, title or body
- Red case: none-yet
- Mode: enforce
- CI: `reusable-public-scan.yml`, `actions/public-scan`
- Pre-commit: -
- Script: `scripts/push-check.py`
- Note: The names come from a repository secret; a run without it fails, except for a pull request from a fork. The other rules of `public-text` are printed and fail the run only with `strict: true`. The same script, installed on a machine, checks a push before it leaves (README, Push check).

### `auto-merge`: Merge small agent pull requests once every check passed

- Refuses: To merge a pull request from a fork, a draft, a branch outside the agent prefixes, one over 5 files or 100 lines, one touching a protected path (workflows, dependency and lock files, auth, crypto, secrets, licences), or one with a check that did not pass
- Red case: none-yet
- Mode: report
- CI: `reusable-auto-merge.yml`, `actions/auto-merge`
- Pre-commit: -
- Script: `scripts/auto-merge-gate.py`
- Note: Not a check but the merge itself: it never fails a run, it merges or says which gate held the pull request back. The caps and the first protected patterns are the fleet's housekeeping caps and security_touch_patterns. A caller runs on workflow_run and lists every workflow that runs on pull requests. Kill switch: the repository variable AUTO_MERGE_DISABLED = true; opt one pull request out with the label no-auto-merge.

### `contributor-check`: Contributor attribution

- Refuses: A PR whose commit author emails have no mapping under contributors/emails/
- Red case: none-yet
- Mode: enforce
- CI: `reusable-contributor-check.yml`
- Pre-commit: -
- Script: -

### `doc-commands`: Documented commands are runnable

- Refuses: In a doc's fenced shell blocks, a `--state` value that gh rejects (gh search issues/prs, gh issue list, gh pr list), or a gh or git command that does not split into shell words
- Red case: upstream: NousResearch/hermes-agent CONTRIBUTING.md documented `gh search prs --state all`, which gh rejects
- Mode: enforce
- CI: `reusable-doc-commands.yml`
- Pre-commit: `doc-commands`
- Script: `scripts/check-doc-commands.py`

### `repo-docs`: Required contribution docs

- Refuses: A repo missing CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, LICENSE or the PR template, or whose CONTRIBUTING does not link the shared standard
- Red case: none-yet
- Mode: enforce
- CI: `reusable-repo-docs.yml`
- Pre-commit: `repo-docs`
- Script: `scripts/check-repo-docs.py`
- Note: Presence only, by design; content quality stays advisory.

### `pr-title`: Conventional-Commit PR title

- Refuses: A PR title that is not a Conventional Commit
- Red case: none-yet
- Mode: enforce
- CI: `reusable-pr-title.yml`
- Pre-commit: -
- Script: -
- Note: The title is the landed subject only when the repo squash-merges; disable merge commits and rebase merges.

### `gitleaks`: Secret scan

- Refuses: A secret in the commits of the pull request or push (the whole history on a schedule, on dispatch, or with the local scanner)
- Red case: none-yet
- Mode: enforce
- CI: `reusable-security.yml`
- Pre-commit: -
- Script: -
- Note: Uses gitleaks' built-in rules; the scanned repo's own `.gitleaks.toml` is ignored unless `use-repo-config: true`. A secret older than the pull request is found only by a full-history run.

### `osv`: Dependency CVEs (OSV)

- Refuses: A dependency pinned at a version with a known OSV advisory
- Red case: none-yet
- Mode: report (per-repo flip: input `fail-on-vuln`)
- CI: `reusable-osv.yml`
- Pre-commit: -
- Script: -
- Note: Results go to the Security tab; the job fails only with `fail-on-vuln: true`.

### `codeql`: CodeQL code scanning

- Refuses: Code patterns CodeQL reports as vulnerabilities
- Red case: none-yet
- Mode: report
- CI: `reusable-codeql.yml`
- Pre-commit: -
- Script: -
- Note: Results go to the Security tab. The job is skipped on every repo whose visibility is private, so it reports nothing there.

### `dependency-review`: Dependency review

- Refuses: A PR that adds a dependency with a known vulnerability at or above fail-on-severity (default high)
- Red case: none-yet
- Mode: enforce
- CI: `reusable-dependency-review.yml`
- Pre-commit: -
- Script: -

### `spellcheck`: Spellcheck

- Refuses: Misspellings codespell recognises in source and docs
- Red case: none-yet
- Mode: enforce
- CI: `reusable-spellcheck.yml`
- Pre-commit: -
- Script: -

### `link-check`: Link check

- Refuses: A broken link in markdown
- Red case: none-yet
- Mode: enforce
- CI: `reusable-link-check.yml`
- Pre-commit: -
- Script: -
- Note: Runs on a weekly schedule, off the PR path, because external links flap.

### `ruff`: Python lint (ruff)

- Refuses: Python that fails ruff lint
- Red case: none-yet
- Mode: enforce
- CI: `reusable-python-ci.yml` (input `run-ruff`, default on), `reusable-python-validation.yml`
- Pre-commit: -
- Script: -

### `python-tests`: Python tests

- Refuses: A Python repo whose pytest suite fails
- Red case: none-yet
- Mode: enforce
- CI: `reusable-python-ci.yml`, `reusable-python-eval.yml`
- Pre-commit: -
- Script: -
- Note: Skips cleanly until the repo has tests.

### `meta-lint`: Workflow lint

- Refuses: Workflows that fail actionlint, yamllint or zizmor
- Red case: none-yet
- Mode: enforce
- CI: `reusable-python-validation.yml` (input `meta-lint`, default on)
- Pre-commit: -
- Script: -

### `plugin-manifest`: Plugin manifest

- Refuses: A plugin.yaml missing its required keys, or Python sources that do not compile
- Red case: none-yet
- Mode: enforce
- CI: `reusable-python-validation.yml` (input `plugin-validate`, default off)
- Pre-commit: -
- Script: -

### `node-ci`: Node CI

- Refuses: A Node package whose install or build fails (and typecheck or tests, when the caller turns them on)
- Red case: none-yet
- Mode: enforce
- CI: `reusable-node-ci.yml`
- Pre-commit: -
- Script: -

### `go-ci`: Go CI

- Refuses: A Go module that fails go build, go vet or go test (and golangci-lint, when the caller turns it on)
- Red case: none-yet
- Mode: enforce
- CI: `reusable-go-ci.yml`
- Pre-commit: -
- Script: -

### `deep-lint`: Deep lint (super-linter)

- Refuses: Files that fail super-linter's ruff, YAML, Actions, bash or markdown linters
- Red case: none-yet
- Mode: enforce
- CI: `reusable-deep-lint.yml`
- Pre-commit: -
- Script: -
- Note: Weekly and on dispatch only, never per PR.

### `release-notes`: Release notes

- Refuses: A release tag that is not a plain v-version, or whose notes cannot be generated from the caller's cliff.toml
- Red case: none-yet
- Mode: enforce
- CI: `reusable-release.yml`
- Pre-commit: -
- Script: -
- Note: Release automation rather than a PR gate; catalogued so every reusable maps to an entry.

## Using the entry points

### Pre-commit

Add this library to a repo's `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/Ait0u5hi/gh-workflows
    rev: <commit SHA or tag that contains .pre-commit-hooks.yaml>
    hooks:
      - id: windows-footguns
      - id: content-scan
      - id: public-text
      - id: doc-commands
      - id: repo-docs
```

The hooks run the same scripts the CI entry points run, with the same
defaults: `content-scan` reads `.github/content-scan-patterns.txt` (set
`PATTERNS_FILE` to use another file) and needs `rg` on `PATH`; `doc-commands`
checks `CONTRIBUTING.md` unless the hook's `files:` is overridden. pre-commit
caches a `rev` by name, so a moved tag is not re-fetched; pin a commit SHA, or
run `pre-commit clean` after the tag moves.

### Coverage matrix

```bash
python3 scripts/checks_matrix.py path/to/repo-a path/to/repo-b
python3 scripts/checks_matrix.py --json path/to/repo-a
```

For each repo it lists the catalog checks run through CI (`uses:` of this
library's reusables and actions, with their `with:` inputs applied) and
through pre-commit (`.pre-commit-config.yaml` entries that reference this
library, with their `rev`), the mode of each, and whether a pre-commit hook
is installed in the checkout.

### Keeping the catalog honest

```bash
python3 scripts/checks_catalog.py check
```

fails when `docs/checks.md` is stale, when a `reusable-*.yml` maps to no
check, or when `.pre-commit-hooks.yaml` and this catalog disagree.
