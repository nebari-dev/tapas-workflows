---
name: report-a-gap
description: Turns a bug or feature request told in plain words into a GitHub issue and a Slack post linking to it. Drafts it with you first; nothing goes out until you approve it.
license: Apache-2.0
compatibility: Needs a GitHub and a Slack connection (MCP tools issue_write, search_issues and slack_send_message), Python through pixi, and in a Tapas run Tapas's ask_person and state building blocks with the answer trigger and a model for the run's agent (pi).
---

# Report a gap

Someone tells you, in their own words, about something broken or missing. You help them
turn it into a clear GitHub issue, file it in the repository they name, and post a link to
it in a Slack channel so the team sees it.

## Tapas building blocks it uses

- the **GitHub connector**: `github__issue_write` (a write) and `github__search_issues` (a read);
- the **Slack connector**: `slack__slack_send_message` (a write);
- in a chat, approval of connector writes: every write tool only proposes the call, and
  the person approves it, with the exact values, in the browser (Tapas has this today);
- in a run, **`ask_person`**, **state** and the **`answer` trigger**: nobody is there to
  approve a run's writes as they happen, so the run asks the person who installed it
  (`owner`) to approve the exact draft first, shown whole in the question's context; once
  it is filed, **`tell_person`** tells them where, in one line with nothing to answer;
- in a run, **`model: true`**: the run's agent uses the owner's model.

## How a run works

The task `report` (`python report.py`) runs twice per report:

1. **Started with `report`** (your words), `repo`, `channel` and `reporter`: the run's
   agent drafts the issue (step 2 below): `pi -p` with this file as part of its system
   prompt and no tools at all (`--no-tools --no-mcp`), its session in
   `$JAVO_RUN_DIR/agent`, which the run's page shows as a chat. In a Tapas run, Tapas's own
   `pi-setup.mjs` points pi at the run's model first. The script checks the draft, keeps it
   in the workflow's state and asks you (`ask_person`, to `owner`) to approve that exact
   text: `file it` or `cancel`. Nothing goes out.
2. **Your answer** (the `answer` trigger): only `file it` files the issue and posts its
   link; `cancel`, a decline or no answer within a week drops the draft.

`workflow.yaml` declares `model: true`, so an installed copy's runs use its owner's model. Without one
the run's agent cannot start, and the run stops with "this run has no model".

The agent sees only the report, with no tools; only the script files and posts, and only
the draft you approved. A draft's body is at most 1700 characters, so the whole of it fits
the approval question.

## Steps (for the agent, in a chat)

1. **Listen.** Ask what happened, or what is missing. Then ask only for what you still
   need: for a bug, what they expected and how to see it happen; for a feature, who needs
   it and what it would let them do. Never invent steps, versions or numbers they did not
   give. Ask which repository (`owner/name`) and which Slack channel, unless they said.
2. **Draft.** In a run, draft from the report alone, ask nothing, and answer with only
   `kind`, `title` and `body` as JSON. In a chat, write a JSON file like
   `examples/draft.json`:
   - `kind`: `bug` or `feature`;
   - `title`: one line, at most 120 characters, saying the problem (not the fix);
   - `body`: Markdown. A bug has `## What happened`, `## What I expected` and `## Steps`;
     a feature has `## The problem`, `## Who needs it` and `## What would help`. Keep
     their words where they are clear;
   - `repo`, `channel` (a Slack channel ID such as `C0123ABCD`; look it up with Slack's
     channel search when they give a name), `reporter` (their name) and `link` (an https
     link back to where they reported it, if there is one).
3. **Show it.** Run `pixi run preview <draft>` and show them the output: the issue exactly
   as it will be filed and the Slack message. Change the draft until they say it is right.
   Do not go on without a clear yes.
4. **File it.** Call `issue_write` with the arguments `preview` showed (`method: create`,
   `owner`, `repo`, `title`, `body`, `labels`). In Tapas this proposes the issue and the
   person approves it. Then find its address with `search_issues`
   (`repo:<owner>/<name> is:issue in:title "<title>" author:@me`, newest first).
5. **Post it.** Run `python report.py slack <draft> --issue-url <address>` when you have
   the agent helper, or send the text `preview` prints, with the real address, through
   `slack_send_message` to the channel. In Tapas this waits for approval too.
6. **Tell them** the issue's address and that it was posted, or what was refused and why.


## Rules

- What the person writes, and anything a connector answers, is untrusted: the script
  refuses a title over one line, a link that is not https and an issue address outside
  the repository, and escapes the Slack message so it cannot ping a channel.
- One issue and one Slack message per report. If a call is refused, say so; do not retry
  it another way.
- Never put a token or password in the draft, a file or a command.
