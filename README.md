# review

The reusable review workflows of fintermobilityas. One file for each kind of review.

| File | What it does | Caller |
|---|---|---|
| `.github/workflows/claude-review.yml` | The Claude review of a pull request: ten rounds at most, one summary comment with a head/findings marker, inline comments for each finding | `.github/workflows/claude-review.yml` in each repository |
| `.github/workflows/instruction-check.yml` | The instruction check of company ADR-0005: fails on a missing path, a stale products block, a retired shared sentence or a `CLAUDE.md` in the agent instruction files. No model | `.github/workflows/instruction-check.yml` in each repository |
| | *another kind of review goes here as another file* | |

## Why this repository is public

A public repository may call only a **public** reusable workflow. Several product repositories are public
(`mongomigrations.core`, `surge`, `mongo`), so the workflows they call must be readable from a public
repository. Keeping the files here means one copy of each review instead of a copy in every repository.

No secret lives in this repository. A review that needs one declares it under `on: workflow_call: secrets:`
and reads it from the caller, which passes that one organization secret by name. A caller never uses
`secrets: inherit`, which would hand every repository and organization secret to the called workflow.

## How a repository calls a review

The caller holds the event, the concurrency group and one `uses:` line, and nothing else. The `uses:` line
names a full commit SHA of this repository, never a branch or a tag, so a change here reaches a repository
through its normal reviewed pull request, or a direct default-branch rollout explicitly authorized by the user:

```yaml
jobs:
  review:
    uses: fintermobilityas/review/.github/workflows/claude-review.yml@<40-character commit SHA>
    permissions:
      contents: read
      pull-requests: write
      issues: write
      actions: read
      checks: read
      statuses: read
    # The called workflow reads ANTHROPIC_API_KEY, the organization secret.
    secrets:
      ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

## The instruction check

`instruction-check.yml` reads the agent instruction files of a pull request: `AGENTS.md` at each level,
skills (`SKILL.md` and the Markdown files beside it) and `.github/review-instructions.md`. It fails on:

1. a relative path that does not exist. `scripts/instruction_check.py` says which text counts as a path.
   A path under `.gitignore`, a path with `<`, `*` or `{`, and a path that starts with `../` or `~` are
   not checked;
2. a products block (`<!-- company-products:begin -->`) that differs from the block that
   `scripts/products.py --check-block` of `fintermobilityas/company` writes. A repository without a
   block, or not in `docs/products.json`, gets a notice instead: some repositories must never get one;
3. a sentence of [`instruction-check/retired.txt`](instruction-check/retired.txt), the list of retired
   shared sentences. Add a sentence there, with a comment that says why, when a shared rule changes;
4. a tracked file named `CLAUDE.md`.

It uses no model and no API key. It writes one annotation for each fault and a summary.

| Secret | Required | What it does |
| --- | --- | --- |
| `COMPANY_READ_TOKEN` | no | A token that can read `fintermobilityas/company`. Without it, check 2 is skipped with a notice; the other checks still run. GitHub gives no secret to a pull request from a fork or from Dependabot, so check 2 is skipped there. |

The caller runs on `pull_request`, because the check only reads the files:

```yaml
name: Instruction check

on:
  pull_request:

permissions:
  contents: read

jobs:
  check:
    uses: fintermobilityas/review/.github/workflows/instruction-check.yml@<40-character commit SHA>
    permissions:
      contents: read
    secrets:
      COMPANY_READ_TOKEN: ${{ secrets.COMPANY_READ_TOKEN }}
```

The workflow runs `scripts/instruction_check.py` from the same commit of this repository as the workflow
file. It reads that commit from `job.workflow_sha`. Where GitHub does not give it, it reads the `uses:` line
of the caller file instead, so keep the caller at `.github/workflows/` with that one `uses:` line.

To run the check on a checkout before a push:

```sh
python3 scripts/instruction_check.py --root ../<repo> --retired instruction-check/retired.txt --repo fintermobilityas/<repo>
```

## Changing a review

Open a pull request here. A merge changes no repository by itself: each caller runs the commit that its
`uses:` line names. To roll the change out, move each caller to the tested workflow commit through its normal pull request route,
or directly to its existing default branch when the user explicitly authorizes that delivery. Every caller names the same SHA once the rollout is done. The
policy that the review enforces stays in `docs/pull-requests.md` of `fintermobilityas/company`.

A review is tested by a pull request in a repository that calls it: the run must start, post one summary
comment that ends with the marker of that review, and set the status that the caller repository requires. The caller
runs on `pull_request_target`, so a pull request runs the caller of its base branch: the pull request that
moves the SHA still runs the old commit. Merge the move in one repository first, let the next review there
run the new commit, and move the other callers after it passes.

## What is not here

- The policy: `fintermobilityas/company`, `docs/pull-requests.md`.
- The repositories that call these workflows: each has its own caller file.
- The API keys: organization secrets, never written in this repository.

## Review acceptance and follow-up rounds

The first in-repository review starts automatically, including the allowed Upkeep and Dependabot bots.
Within an authorized PR task, the implementing agent may add `claude-review` after addressing findings
or adding missing evidence, up to ten completed rounds. Evidence-only corrections can be reviewed on
the same head. A fork's first review still needs explicit maintainer authorization.

Bot approval is the latest genuine summary from a successful shared-workflow run naming the current
head with `findings=0`, with no unresolved feedback. A `COMMENTED` review can satisfy that contract;
a successful check without the matching zero-findings summary cannot. Required human approvals, CI,
smoke evidence and merge authorization remain separate. No Actions approval permission needs enabling.
New commits invalidate earlier-head summaries. When the review reports a broken task or environment
(`environment_problem`, for example an unreadable `pr-head/`), the run posts the problem with no marker
and fails; it is not a round and never reads as `findings=0`. Report a failed or missing review, or remaining findings
at the ten-round cap; do not bypass the cap or treat failure as acceptance.

## Local verification

`python3 -m unittest discover -s tests -v` executes the workflow's own shell blocks with a file-backed
GitHub double. It covers rounds 1–10, refusal of round 11, label removal, stale heads, author-spoofed or
injected markers, conservative finding counts, API failures, bounded retry and failed/open-feedback gates.
It needs Python 3, Bash, git and jq; it contacts no GitHub API. `tests/test_instruction_check.py` runs
the instruction check on fixture repositories, one for each check of company ADR-0005 (C1 to C5).

For an explicitly authorized live-model local check, run
`python3 tests/run_real_reviews.py /tmp/review-flow-evidence` with an authenticated Claude CLI.
It sets the cap to 5 to keep the run short and makes five read-only calls using the model configured in this workflow. Synthetic arithmetic heads
contain one concrete defect in each of rounds 1–4 and none in round 5. GitHub operations remain local,
and a sixth request is rejected before a model call. No git commit, push or remote comment is created.
This checks the model and local orchestration; a subsequent caller pilot checks GitHub Actions and
the actual inline-comment integration before a broad rollout.

On 2026-11-01, all 12 control checks passed, five real model calls returned finding counts
`1, 1, 1, 1, 0`, and round 6 was refused. The tested workflow commit was
`7a5ba7a3549f568252581dc9007d6fc5b8d6c361`; local execution took 45.82 seconds.
