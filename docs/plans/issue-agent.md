# Plan — Issue agent: a maintainer's label sends an issue to an agent, and a preview shows the fix before it lands

**Status:** Active. The owner agreed the settings and made the token on 2026-12-06. A ruleset protects `main`, and the token is in an environment only `main` can read. No workflow is built.

<!--
Status lifecycle:
  Proposed → Active → Implemented (YYYY-MM-DD)
  (also: Deferred; Withdrawn (YYYY-MM-DD) if dropped)
The first word must be one of these; doctool.py lint checks it.
Update in place; don't stack past states.
When Implemented or Withdrawn, move this file to docs/plans/archive/ with
  uv run docs/scripts/doctool.py archive docs/plans/<this-file>.md
so links to and from it are repointed.
-->

## Goal

A bug or an enhancement raised on GitHub is looked at by an agent once a maintainer labels it. The agent confirms a bug with a failing test before it fixes it, and agrees the approach to an enhancement in the issue before it builds it. It pushes a branch. A maintainer reads the branch and opens the pull request, and the pull request's preview lets the reporter check the change before it lands.

No decision record covers this yet. WS0 writes one.

## Prerequisites

- Previews run for pull requests from the repository's own branches ([Decision 0045](../architecture/decisions/0045-a-maintainer-s-pull-request-gets-a-preview-at-one-of-ten-fixed-addresses-with-a-database-forked-from-a-nightly-copy-of-the-live-one.md)).
- Decision 0045 set a condition for the day anyone but the owner can push a branch: the `preview` environment asks for approval before a run reads its tokens, or the workflow runs the previews script from `main` and only builds the pull request's code. An agent that pushes branches is that day. WS2 meets the condition and lands before WS4 is switched on.
- The owner chose three things on 2026-12-06. A maintainer's label starts the agent writing code. The agent runs Claude models only. The owner's own Claude login pays for the runs, and an API key replaces it if the runs use too much of the plan.
- The owner agreed to three settings on GitHub on 2026-12-06 and made the login token that day, after being told what a leaked token would cost ("What this design doesn't cover").
- Every change to GitHub's settings or secrets is made in the main session, on the owner's word, never by a sub-agent.

## Where things stand (2026-12-06)

- WS0 The decision record: not written.
- WS1 Settings, labels and forms: two of the three settings were made on 2026-12-06, and the owner's token is in the `agent` environment. The limit on the `preview` environment waits for WS2. Labels and forms aren't made.
- WS2 Previews run from `main`: not started.
- WS3 The look run: not started.
- WS4 The fix run: not started.
- WS5 Checks and review on the agent's branch: not started.

## How it will work

**Every run starts with a maintainer.** A maintainer puts `agent:look` on an issue to have the agent read it and answer, and `agent:fix` to have it write code. Nothing runs because someone opened an issue or left a comment. There are three reasons.

- **Anthropic's terms.** The owner's plan is a Max plan, which the Consumer Terms govern. Anthropic's documents give the plan's login token for [CI pipelines and scripts](https://code.claude.com/docs/en/authentication) and offer it in the [GitHub Action's own set-up](https://code.claude.com/docs/en/github-actions), so a run the owner starts is a use Anthropic describes. Nothing in the documents covers a run that a stranger starts. The nearest sentences point against it: plan limits "assume ordinary, individual usage" ([legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)), and the [Usage Policy](https://www.anthropic.com/legal/aup) bars services that "route requests through consumer subscriptions". This is a reading of the documents on 2026-12-06 and not legal advice.
- **The action's own warning.** Letting people without write access start a run needs the input `allowed_non_write_users`, which the action's [security notes](https://github.com/anthropics/claude-code-action/blob/main/docs/security.md) mark as risky and fit only for a job that can do almost nothing.
- **Spending.** Nobody but a maintainer can spend the owner's plan.

**The agent's GitHub token is the workflow's own `GITHUB_TOKEN`.** No GitHub App is installed and no personal token is made. Three things follow, and WS4's exit criteria check each on a real run. The token can't push a change to a workflow file. A push made with it starts no workflow, so nothing runs on the agent's branch until a person acts. It can't open a pull request, because the repository's setting that lets Actions create pull requests is off, so the agent leaves a link and a maintainer opens the pull request.

**A preview is made only when a maintainer asks for one.** `preview.yml` will run on `pull_request_target`, so its steps come from `main` whatever the branch holds. It will run `main`'s copy of `infra/fly_previews.py` and hand it the pull request's tree only as the thing to build. It will deploy when the person who opened, pushed to or labelled the pull request has write access. The owner's own pull requests get previews as they do today. After the agent pushes again, a maintainer puts `preview` on the pull request to deploy the new commit.

**A maintainer reads the diff before each preview.** A preview runs the branch's code at a public address, beside a copy of the live database and on the organisation's private network. The workflow can't judge that code. The person who opens the pull request or adds `preview` is the check.

**The steps for one bug:**

1. A reporter opens an issue with the bug form.
2. A maintainer reads it and adds `agent:look`. The agent reads the issue and the code, and answers in one comment: what it thinks is wrong, or what it needs to know. The maintainer adds the label again after the reporter replies.
3. A maintainer adds `agent:fix`. The agent writes a test that fails for the reason the issue gives. If it can't make one fail, it says so and stops. Otherwise it fixes the code, runs the backend and frontend suites, pushes `claude/issue-N` and leaves a comment with the link that opens the pull request.
4. A maintainer reads the diff and opens the pull request. CI runs and the preview deploys. The reporter is asked to check the preview.
5. If the reporter says it isn't right, a maintainer asks the agent again on the pull request. The agent pushes, CI is started for the new commit, and a maintainer adds `preview` after reading it.
6. A maintainer lands the pull request as now.

An enhancement follows the same steps, with one difference at step 2. The agent proposes an approach and its open questions, and `agent:fix` waits until the reporter and a maintainer have agreed the approach in the issue.

**Models.** Sonnet 5.5 does the look and the fix. Opus 5.5 reviews the pull request. Fable isn't used.

**Every comment the agent writes says an AI wrote it.** The Usage Policy requires an agent that talks to people outside to say so.

### What this design doesn't cover

- **A leaked login token.** The fix run holds the owner's login token while it reads an issue's text and runs the repository's tests. A crafted issue could try to make the agent send the token out. The run strips the token from the processes it starts, allows only named commands, and starts only after a maintainer has read the issue. If the token leaked anyway, it would give its holder the owner's plan until it is revoked or its year ends. An API key in a workspace with a spending limit would cap the loss at the limit and can be revoked in the Console. How a login token is revoked isn't known yet. WS1 finds out and writes it in the runbook.
- **Reporters signing in on a preview.** Decision 0045's other condition applies before anyone but the owner has an account: the privacy notice says copies are made for testing, or the nightly copy leaves out what the site serves to nobody. Until then a reporter checks a preview without signing in.
- **A first look without a maintainer.** It would need an API key and a job that can only read, comment and label. It is left out until labelling each issue is a chore.

## Workstreams

### WS0 — The decision record

**Status:** Not started.

One record for what was chosen and why: every run starts with a maintainer, the agent pushes with `GITHUB_TOKEN`, previews run from `main`, and the owner's login pays. Pull request 37 holds drafts numbered 0046 to 0071, so the record takes its number after that pull request's fate is known.

**Exit criteria:**

- The record is accepted and the index lists it.
- Decision 0045's forward-link names the area doc that describes previews run from `main`.

### WS1 — Settings, labels and forms

**Status:** In flight. Made on 2026-12-06, on the owner's yes: the ruleset `main: only the owner updates`, which refuses an update, a force push or a deletion of `main` from anyone but a repository admin, and the environment `agent`, which only runs from `main` can use and which holds `CLAUDE_CODE_OAUTH_TOKEN`. The limit on the `preview` environment is made when WS2 lands. Today's `preview.yml` runs on `pull_request`, and the limit would refuse every such run, including the one that gives a closed pull request's slot back.

**Deliverables:**

- Three settings: the ruleset on `main`, the `agent` environment limited to `main`, and the same limit on the `preview` environment.
- The agent's token in the `agent` environment. The owner makes it with `claude setup-token` and keeps it in `.env` as `CLAUDE_CODE_OAUTH_TOKEN`, and `var/handoff/tools/env_to_gh_secret.py` pipes it across unread.
- Labels `agent:look` and `agent:fix` for issues and `preview` for pull requests.
- Issue forms for a bug and an enhancement under `.github/ISSUE_TEMPLATE/`. The bug form asks for the steps, what happened, what was expected and the address of the page. Both say that an AI agent may answer and that a maintainer starts it.
- A note in `infra/README.md` on how the login token is made, renewed after its year and revoked.

**Exit criteria:**

- A push to `main` from a token other than the owner's is refused.
- A run from a branch other than `main` that names the `preview` or `agent` environment is refused its secrets.

### WS2 — Previews run from `main`

**Status:** Not started.

`infra/fly_previews.py deploy` takes the tree to build as an argument, which defaults to the script's own repository. The pull request's own `infra/Dockerfile` and `infra/fly/preview.toml` are still the ones used, since they run on Fly and not on the runner. `preview.yml` moves to `pull_request_target`, checks out `main` for the script and the pull request's head for the build, and adds the `labeled` event for the `preview` label. It deploys only when the person behind the event has write access. A pull request that closes still gives its slot up whoever closed it.

**Deliverables:**

- The script's new argument, with tests written first.
- The new `preview.yml`, and `infra/README.md` and `docs/architecture/testing.md` brought into line.

**Exit criteria:**

- A pull request whose branch changes `infra/fly_previews.py` is deployed by `main`'s copy of the script, seen in the run's log.
- The owner's own pull request gets a preview when it opens and after each push, as before.
- A pull request event from someone without write access deploys nothing and says why in a comment.
- `preview` on a pull request deploys its head commit.
- Decision 0045's condition is met, and the plan for previews says so.

### WS3 — The look run

**Status:** Not started.

A workflow on `issues: labeled`, for `agent:look` only. The job can read the repository and write to issues, and nothing else. The agent can read and search files and can post one comment through a script that adds the AI notice. It runs Sonnet 5.5, one run at a time, with a limit on turns and a ten-minute limit on the job. It removes `agent:look` when it finishes so the label can be added again.

**Exit criteria:**

- On a test issue, the label gives one comment that carries the AI notice and names the files it read.
- The same label from an account without write access starts nothing.
- A run's log shows no value from the `agent` environment.

### WS4 — The fix run

**Status:** Not started. Waits for WS1 and WS2.

A workflow on `issues: labeled` for `agent:fix`, and on a maintainer's `@claude` comment on a pull request the agent's branch belongs to. The job has the suites' needs set up before the agent starts: PostGIS as a service, `uv sync` and `pnpm install`. The agent may run the project's test, lint and type-check commands and git, and no other command. Its prompt gives the order: a failing test first for a bug, then the change, then the suites, then the push.

**Exit criteria:**

- A test bug gets a branch whose first commit is a failing test and whose head passes the suites.
- A push from the run that changes a file under `.github/workflows/` is refused.
- The run's push starts no workflow.
- The run can't open a pull request, and its comment carries the link that does.
- An issue the agent can't reproduce gets a comment that says so, and no branch.

### WS5 — Checks and review on the agent's branch

**Status:** Not started.

The agent's later pushes start no workflow, so the fix run starts CI for the new commit itself with `workflow_dispatch`, which a workflow's own token may do. CI holds no secret. A review by Opus 5.5 runs when the pull request opens and leaves its findings as comments.

**Exit criteria:**

- After the agent's second push to an open pull request, CI's result for the new commit shows on the pull request.
- The review's comments appear on a test pull request and carry the AI notice.

## Phase exit criteria

When all of these are true, this plan closes:

- [ ] One real bug has gone from an issue to a landed pull request by these steps, and its reporter or the owner checked the fix on the preview.
- [ ] One enhancement has had its approach agreed in its issue before any code was written.
- [ ] Decision 0045's condition on who can push is met.
- [ ] The decision record is accepted, and an area doc describes the workflows as built.
- [ ] All workstreams shipped or explicitly deferred to a successor plan.

## References

- [Decision 0045](../architecture/decisions/0045-a-maintainer-s-pull-request-gets-a-preview-at-one-of-ten-fixed-addresses-with-a-database-forked-from-a-nightly-copy-of-the-live-one.md) — previews, and the two conditions this plan meets or waits on
- [Pull-request previews](pull-request-previews.md) — the plan that built previews
- [Owner actions](owner-actions.md) — the owner's list
- [Claude Code GitHub Actions](https://code.claude.com/docs/en/github-actions) and the action's [security notes](https://github.com/anthropics/claude-code-action/blob/main/docs/security.md) — who can start a run, and what the action does with other people's text
- [Anthropic's Consumer Terms](https://www.anthropic.com/legal/consumer-terms) and [Usage Policy](https://www.anthropic.com/legal/aup) — read on 2026-12-06
