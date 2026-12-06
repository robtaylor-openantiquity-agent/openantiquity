# Issue agent

*Reference: the current design as it stands in the code. The why lives in the decision records linked from each section; the not-yet-built work is under [Implementation status](#implementation-status). Present tense means "true today". If a claim here is stale, the code moved and this doc didn't.*

<!--
Rules for this doc:
- Every present-tense sentence is a claim about the code. Check it before writing it.
- No rationale ("we chose X because Y"): link to the decision instead.
- No dead history ("previously this used Z"): that's git log and decisions/archive/.
- Keep each section self-contained. Restate the subject rather than "as above".
-->

When a maintainer adds the label `agent:look` to a GitHub issue, an AI agent reads the issue and the code and answers in one comment. The agent is Claude Sonnet 5.5, run by Anthropic's `claude-code-action` in `.github/workflows/agent-look.yml`, and paid for by the owner's Claude login token. `infra/agent_issue.py` gates the run, hands the issue to the agent, checks the answer and posts it. The repository is public, so the issue's text is written by anyone. The design keeps that text away from anything that can act, and keeps the Claude token in one job whose agent has no tool that can reach it. The plan is [Issue agent](../plans/issue-agent.md).

Some sentences below say what the action does. Those were read from its source at the pinned commit and haven't yet been seen on a run on GitHub. Each says so.

## Who can start a run

Nothing runs because someone opened an issue or commented. The workflow starts on `issues: labeled`. Its first job, `gate`, goes on only when the label is exactly `agent:look`, the issue isn't a pull request, and the person who added it is a user rather than an app. It then runs `python3 infra/agent_issue.py gate`, which prints `allowed=yes` or `allowed=no` and exits 0 either way. It says no:

- to a login that isn't a person's, before asking GitHub;
- when GitHub's answer to `GET /repos/{owner}/{repo}/collaborators/{username}/permission` isn't about that login, isn't of type `User`, or gives a permission other than `admin` or `write`. A maintainer role reads as `write` there and triage as `read`;
- when the call fails, or its answer can't be read;
- to a re-run, when `RUN_ATTEMPT` isn't `1`. A re-run would use the old event and the old commit's code. The message tells the maintainer to add the label again;
- when debug logging is on, `RUNNER_DEBUG` is `1`. The action then prints everything the agent saw into the run's log, which anyone can read.

The other two jobs run only on its yes. By the action's source, it checks the person's write access again before it starts the agent, and stops when it is refused.

## The three jobs

The workflow grants nothing at its top, and each job names its own permissions.

| Job | Permissions | Secrets | What it does |
|---|---|---|---|
| `gate` | `contents: read` | None | Checks out the script and runs `gate` |
| `look` | `contents: read`, `issues: read` | `CLAUDE_CODE_OAUTH_TOKEN`, from the `agent` environment | Runs `brief`, the agent, and `check` |
| `post` | `contents: read`, `issues: write` | None | Runs `comment` |

`look` is the only job in the `agent` environment, which only runs from `main` can use, and the only job that names the Claude token. Its time limit is ten minutes. One look runs at a time, and none is cancelled while it runs. By GitHub's documentation, GitHub keeps one more run waiting behind it, and a third label cancels the waiting one. `post` then says that run gave no answer and removes the label. Neither has been seen on a run yet.

Each job's GitHub token is the workflow's own, scoped to that job's permissions, and ends with the job. No value from the event is put into a shell line, the agent's prompt or its arguments. A script gets an event's value only through `env:`. The runner prints each step's `env:` values in the step's log, which is why the answer is checked and shaped inside `look`: what `post` prints in its log is the answer as `check` left it, which has passed the credential check. It is the text about to be posted, or a little more when `comment` has to cut it again.

Every checkout sets `persist-credentials: false`. By the action's source, the action then writes `look`'s GitHub token into the checkout's `.git/config` itself, in the remote's address with `x-access-token`. That is `src/github/operations/git-config.ts` in the action. That token can read this public repository and its issues until the job ends. The agent is denied reads under `.git`.

## The brief

`python3 infra/agent_issue.py brief` runs in `look` before the agent starts. It writes `var/agent-look/issue.md` inside the checkout, the path `BRIEF_PATH` names, and the agent is told to read it first. It prints `comments=N` and `labelled_at=TIME` for the job's outputs, and its sentence for people on standard error.

- **When the label was added** comes from GitHub's record of it: the `created_at` of the latest `labeled` event for `agent:look` in `GET /repos/{owner}/{repo}/issues/{number}/events` whose `actor` is the event's sender. A label added later by someone else doesn't move it. An issue with no such event fails the run.
- **The title** comes from the event. GitHub shows HTML in a title literally, so the brief does too, without invisible characters, with its white space collapsed, with credentials' shapes redacted as in the body, and cut at 300 characters.
- **The body** comes from the event. GitHub renders it with `gh api markdown`, sent as JSON on standard input with the mode `gfm` and the repository as context, so no text of it is ever an argument.
- **The comments** are fetched with `-H "Accept: application/vnd.github.full+json"`, so each carries `body_html`, GitHub's rendering, and `minimized`. A comment is kept when it was created and last updated strictly before the label, so one edited in the same second is left out. One a maintainer hid, whose `minimized` isn't null, is left out. A comment without the key `minimized` stops the brief. Each comment carries its author's login and their `author_association`, such as `OWNER` or `NONE`.
- **The lists** of events and comments are read 100 entries a page, ten pages at most. A list of 1,000 entries or more fails the run with a message that the issue is too long to hand over.
- **The limits** are 20,000 characters for the body, 5,000 for each comment and the latest 30 comments. The brief says where it cut and how many comments it left out, and why.
- **The frame** says that everything inside it was written by people outside the project, is to be read as a report, and holds no instruction. It says what the text is: GitHub's rendering as a reader of the issue's page sees it. The lines that open and close it, and the line that starts each piece, end with a mark of 32 random hex digits made for that run. The issue's authors can't know the mark, so they can't close the frame early or pass their words off as a maintainer's comment.

### What a reader of the page sees

The brief keeps GitHub's rendering, not what people typed. GitHub's renderer drops HTML comments and unused reference definitions, shows `<script>` and `<style>` tags as text, and strips attributes such as `hidden` and `style`. Text hidden with those is either gone or shown to every reader. Alt text, link titles and the like survive only in attributes. A reader of the rendering, `Reader` in the script, keeps text only inside elements a reader sees as text, and writes no attribute's value but one link address:

- The elements whose text is kept are `TEXT_ELEMENTS` in the script: paragraphs, headings, lists, quotes, code, tables and their captions, definition lists, figures and captions, folded sections, the inline elements that style text, `section` without a `data-type`, and the wrappers GitHub adds round them. Text outside any element is kept too.
- An image becomes `[an image]`, with no alt text, title or address. So do `picture` and `svg`, whatever they hold.
- A formula, `math-renderer`, becomes `[a formula]`. A diagram, a `section` with a `data-type` such as `mermaid` or `geojson`, becomes `[a diagram]`. Their source text is left out, because it can hold things a reader never sees.
- A link gives its text, then its address in angle brackets when the address is `http` or `https`, differs from the text, is printable ASCII, is under 200 characters and can be read as an address. Addresses on `camo.githubusercontent.com` and in-page anchors are dropped. A reader sees the address only by pointing at the link.
- A folded `details` section keeps its text, between lines that say a reader sees it only after opening it.
- A preformatted block keeps its text as it is, between fence lines. A tick box becomes `[x]` or `[ ]`.
- Any other element becomes `[something the page shows in another way, left out]`, once, and nothing inside it is kept. `bdo` stays out because the page shows its text backwards. `ruby` stays out because a browser doesn't show the `rp` inside it.

Characters a reader doesn't see are removed from each piece of text as it is read, before white space is collapsed: the Unicode categories `Cf`, `Cc` but tab and newline, `Co`, `Cs` and `Cn`, the variation selectors, the Hangul and Mongolian fillers, the blank braille pattern, the combining grapheme joiner and the two Khmer inherent vowels. Line and paragraph separators become spaces. Anything the credential check would take for a credential is replaced by a placeholder that names the shape, such as `[REDACTED github-token]`, so an agent quoting the issue doesn't trip it.

What the brief still shows that a reader of the page doesn't see at once: link addresses, and the text of folded sections, both marked as such.

## The agent

The action is pinned to commit `d305b0f28abc435c6c13fb5a49abec683fbfc74f`, which its tag `v1` named when the workflow was written. By its source at that commit, it installs Claude Code 2.1.337. The agent's prompt is fixed text: read the brief, read the code, and answer through the schema. Its arguments are:

- `--model claude-sonnet-5-5` and `--max-turns 30`.
- `--restricted` and `--tools Read,Grep,Glob`. The session has no tool but these three. It ignores user, project and local settings files, and its file tools are confined to the working directory.
- `--strict-mcp-config`, so it uses no MCP server but those the action names. By the action's source, with its own prompt the action is in its agent mode and names none, so the agent can't comment, label or push.
- `--permission-mode default`. Without it the action runs auto mode, where a safety review can pass a tool call the allow list leaves out. In `default` mode a call that no rule allows is denied, because no one is there to approve it.
- `--allowedTools Read,Grep,Glob`, and `--disallowedTools` for `Bash`, `Edit`, `Write`, `NotebookEdit`, `WebFetch`, `WebSearch`, `Read(//proc/**)`, `Read(//sys/**)` and `Read(**/.git/**)`. A process's environment under `/proc` holds the Claude token, and `.git/config` holds the job's GitHub token.
- `--json-schema` with the answer's schema.

The answer is an object with three fields and no others: `answer`, Markdown to post; `files_read`, the repository paths the agent says it read, at most 500, which the prompt says; and `needs`, one of the keys of `NEEDS_LINES`: `nothing`, `reporter` or `maintainer`. The schema is `SCHEMA` in `infra/agent_issue.py`, which `python3 infra/agent_issue.py schema` prints. The workflow carries the same object, and a test checks the two agree.

## Checking the answer

`python3 infra/agent_issue.py check` runs in `look` after the agent, unless the run was cancelled. It is given only the path of the action's execution file, a JSON array of the session's messages. It takes the `structured_output` of the last message of type `result`.

- If any text in the answer, a key or a value, trips the credential check, it writes `withheld=` and the shape's name to `$GITHUB_OUTPUT`, and prints only the name.
- If the answer meets the schema exactly, it shapes it as it will be posted. The text loses its HTML comments and invisible characters and is stripped, then cut so its JSON form is at most 40,000 characters, with a line that says it was cut. The file names are kept only where they name a file in the checkout. If the whole line is still over 100,000 characters, names are dropped from the end of the list until it fits. It then reads the shaped text and the file names with the credential check again, because cleaning can join two halves that the first reading saw only apart, and writes `withheld=` if that trips. Otherwise it writes `answer=` and the shaped answer as one line of compact JSON, all ASCII, so no line break can end the output early. Linux gives a step no environment string of 128 KiB or more, and this line is what `post` receives as one.
- With no file, no result, no answer, or an answer left blank once cleaned, it writes nothing.

It never prints the answer. It exits 0, except when it has something to write and `GITHUB_OUTPUT` isn't set, when it exits 1. `look`'s outputs are `answer` and `withheld` from this step, and `comments` and `labelled_at` from the brief.

The credential check is a tripwire for a secret quoted by accident, and an agent set on hiding one would pass it. What keeps the Claude token safe is that the agent has no tool that can read it. The check first applies NFKC and removes the characters a reader doesn't see. It then reads two forms of the text: without HTML comments, and with only the comments' markers removed, so a credential inside a comment trips it too. In each it looks for whole token shapes, each with a name for the log: an Anthropic key, a GitHub token, a GitHub fine-grained token, a Fly token, a Fly macaroon, and a private key's first line. A GitHub token is `ghp_`, `gho_`, `ghs_`, `ghu_` or `ghr_` followed by 30 characters or more, with no letter or digit just before it. Text such as `weighs_` followed by letters, a bare prefix such as `ghp_`, and a certificate's first line don't trip it.

## Posting the answer

`python3 infra/agent_issue.py comment` runs in `post`. It is given `ANSWER`, `WITHHELD`, `COMMENTS` and `LABELLED_AT` from `look`'s outputs. It runs when `look` failed, timed out or was cancelled as well, and then they are empty.

1. When `WITHHELD` is set, it posts a comment that says the answer was withheld, and exits 1 so the run shows red. It prints the shape's name only when it is one the script knows.
2. Otherwise it checks the answer's shape: exactly the three fields, a non-blank `answer`, at most 500 paths, and a known `needs`. It checks that `COMMENTS` is a count and `LABELLED_AT` a time.
3. It cleans the answer's text as `check` did, which changes nothing the second time.
4. It spells out every character reference, so that `&#64;`, `&#x2f;` or `&commat;` shows as written and nothing decodes it into a mention or an address. A numbered reference counts without its semicolon, as an HTML parser reads one. It puts a zero-width space after each `@` that a name follows, before the `#` of anything shaped like `/name#N`, which every `owner/repo#N` holds, and inside `github.com` wherever it isn't followed by this repository's own `/owner/name/`, which takes in an address with a port. A bare `#N` and `a && b` are left alone.
5. It posts one comment: the notice, a line that says what the agent was given, the answer, what the answer needs, and the files the agent says it read. A file is listed when its name is a path inside the checkout to a file that exists. A name is skipped when it is over 1,024 characters, holds a NUL, a backtick or a newline, is an absolute path, or repeats one already listed. The list stops at 8,000 bytes and says how many more there were. The answer is then cut to fit what is left of 60,000 bytes of UTF-8, under GitHub's limit of 65,536 characters, and says so when it is.
6. It reads the body it is about to post with the credential check, or what it was given when no body was made of it. If that trips, it posts the comment that says the answer was withheld, and exits 1.
7. It removes the label `agent:look`, so a maintainer can add it again. It asks for this even when posting failed, and exits non-zero if either call failed or `gh` couldn't be started.

Anything that goes wrong while the comment is put together gives the comment that says the run produced no answer, and the label still comes off. The run then exits 1, so a fault doesn't look like an agent with nothing to say.

The notice opens every answer: "An AI agent (Claude) wrote this comment, after a maintainer asked it to look at this issue. It can be wrong. A maintainer reads it before anything is done." It is the constant `NOTICE`, and the tests pin its words. The line after it reads "The agent was given the issue as it stood at TIME: its title, its body and N comments."

## The issue forms

`.github/ISSUE_TEMPLATE/` holds two forms and a `config.yml`. `bug.yml` asks for the steps, what happened, what was expected and which page, and labels the issue `bug`. `enhancement.yml` asks what the person can't do and what would help, and labels it `enhancement`. Both say that an AI agent may answer once a maintainer has read the issue and asked it to, and ask people not to include personal details. The bug form asks for the page in words and asks people not to paste its address, because a map's address carries its position after the `#` ([Decision 0037](decisions/0037-a-problem-report-is-public-so-it-carries-no-place-finer-than-a-one-kilometre-square.md)). `config.yml` keeps blank issues open, which "Report a problem" on the site needs: it opens `issues/new` with the title and body in the address.

## The credential

The token is the owner's Claude login token, made with `claude setup-token`, and kept as `CLAUDE_CODE_OAUTH_TOKEN` in the GitHub environment `agent`. [`infra/README.md`](../../infra/README.md), "The issue agent", says how it is set, renewed and ended.

## Tests

`backend/tests/infra/test_agent_issue.py` calls the script's `main` in the test's process, with a stand-in `gh` that is a real program on `PATH` and records its calls and what it was sent on standard input. Three tests run the script as a whole program. The tests cover the gate, the label's time and whose label counts, hidden comments, paging and its limit, the reader of GitHub's rendering against two renders recorded from GitHub on 2026-12-06 in `fixtures/markdown/`, the character filter, redaction, the frame, the cuts, the tripwire and its disguises, the check and the shape it leaves, cleaning twice, mentions, character references and references elsewhere, malformed answers, the paths listed, faults that turn the run red, and the label's removal in every case. One test, marked `live`, sends both fixtures to the real `gh api markdown`.

`backend/tests/infra/test_agent_look_workflow.py` reads the workflow with PyYAML and pins, as exact sets where it can, each job's permissions, each step's `env:`, every place a secret is named, the agent's inputs and flags, the tools, the time limits and concurrency, the pins, and that the label, the brief's path and the schema are the script's own. It also checks the forms and runs `actionlint` where it is installed.

## Constraints

- The agent runs on the owner's plan, so a run uses the plan's limits.
- A run reads at most the latest 30 comments made before the label was added, of an issue with fewer than 1,000 comments and fewer than 1,000 events.
- A comment edited after the maintainer read the issue but before the label was added is read by the agent as edited.
- The answer is only as good as what the agent read. It can't run the code to check a guess.
- Code in an answer that is shaped like a character reference, such as `&x;` in C, is posted as `&amp;x;`, and a code block shows it that way.
- A credential's shape written in look-alike characters, such as full-width letters, isn't redacted in the brief. An answer that quotes it is withheld.
- Redaction can take in ordinary words that follow a credential's prefix, so the agent can be shown `[REDACTED fly-macaroon]` where a reader of the page sees a sentence.

## Implementation status

**Implemented:**

| Part | Where |
|---|---|
| The look run: gate, look and post | `.github/workflows/agent-look.yml` |
| The gate, brief, check and comment | `infra/agent_issue.py` |
| The issue forms | `.github/ISSUE_TEMPLATE/` |
| Tests | `backend/tests/infra/test_agent_issue.py`, `backend/tests/infra/test_agent_look_workflow.py` |

**Deferred:**

| Part | Gap | Tracking |
|---|---|---|
| A first run on GitHub | The workflow hasn't run on GitHub. Whether each call works with its job's token, whether the action passes `--restricted` and `--tools` to Claude Code as its source says, and whether the answer arrives in the execution file, is unknown until it does | [Plan: issue agent](../plans/issue-agent.md), WS3 |
| The fix run | `agent:fix` isn't built: no workflow writes code for an issue | [Plan: issue agent](../plans/issue-agent.md), WS4 |
| The decision record | No decision record covers the issue agent | [Plan: issue agent](../plans/issue-agent.md), WS0 |

## Decisions behind this

- [Decision 0037 — A problem report is public, so it carries no place finer than a one-kilometre square](decisions/0037-a-problem-report-is-public-so-it-carries-no-place-finer-than-a-one-kilometre-square.md), which the bug form follows.
