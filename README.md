# Tapas workflows

Ready-made workflows for [Tapas](https://github.com/nebari-dev/tapas) (PowerShift). Each one lives
outside PowerShift in its own folder here, and you import it by URL.

A workflow puts PowerShift's general building blocks together for one use case: connectors (GitHub,
Slack, Google Drive), questions to people, state kept between runs, and schedule or answer triggers.
None of them is a PowerShift feature of its own. Each folder is three things at once:

1. an [Agent Skill](https://agentskills.io/specification): its `SKILL.md` works in Claude Code or any
   agent that reads skills;
2. a [pixi](https://pixi.sh) project: it runs on your machine with `pixi run <task>`;
3. a PowerShift workflow: it imports as it is.

## The workflows

| Workflow | What it does | Building blocks | Needs only what PowerShift has today |
|---|---|---|---|
| [morning-pr-summary](workflows/morning-pr-summary) | Each weekday morning, one Slack message to you listing your open pull requests and the ones waiting for your review. | schedule, GitHub and Slack connectors | Yes |
| [report-a-gap](workflows/report-a-gap) | Turns a bug or feature request told in plain words into a GitHub issue that links back to where it was reported, and posts the issue's link in a Slack channel. Nothing goes out until you approve it. | GitHub and Slack connectors, approval of connector writes | Yes |
| [meeting-follow-ups](workflows/meeting-follow-ups) | After a meeting, reads its Google Meet transcript, records who owes what by when, and asks each owner "is it done?" until it is. | Google Drive connector, `ask_person`, `state_*`, schedule and `answer` triggers | Not yet: needs the building blocks below |
| [talk](workflows/talk) | Facilitates a talk between two people who disagree, and ends with next steps both accept, each with an owner and a date. | `ask_person`, `state_*`, `answer` trigger | Not yet: needs the building blocks below |

## What a workflow folder holds

| File | What it is |
|---|---|
| `SKILL.md` | Front matter with `name` (the folder's name: lowercase letters, digits, single hyphens) and `description`, then the instructions: what the workflow does, which building blocks it uses, and the steps for the agent that runs it. |
| `workflow.yaml` | What PowerShift runs: the pixi `task`, its `triggers`, the `inputs` a person fills in, and the connector calls it needs (`access`). See Tapas's [workflow folder reference](https://github.com/nebari-dev/tapas/blob/main/site/src/content/docs/reference/workflow-folder.md). |
| `pixi.toml`, `pixi.lock` | The task and its environment, every package pinned. |
| `*.py`, `tests/`, `examples/`, `fixtures/` | The workflow's code, its tests and sample data. |
| `blocks.py` | A small MCP client (Python standard library only) for the connector tools and PowerShift's own tools, plus a local stand-in for them. The same in every folder: the original is [`shared/blocks.py`](shared/blocks.py). |

How the work is split:

- **Judgement goes to the agent.** Reading a transcript for action items, drafting an issue with
  someone, framing a disagreement neutrally: these are steps in `SKILL.md` for the agent that runs
  the workflow. No workflow makes its own model calls.
- **Everything else is a script.** Checking what the agent or a person wrote, calling connectors,
  asking people, keeping state: plain Python that the tests cover and that runs the same on your
  machine and in PowerShift.
- **Every answer and connector result is untrusted.** Scripts clean and cap text before anyone sees
  it, escape Slack messages so they cannot ping a channel or add links, accept only the links they
  expect, and ignore answers to questions they did not ask.

In a PowerShift run, the scripts reach tools through the agent helper at `http://127.0.0.1:7690/mcp`,
which adds the person's credentials itself: no workflow holds a token. Each run's inputs arrive as
`JAVO_PARAM_<NAME>` variables.

## Import a workflow into PowerShift

Import by repository URL and folder, pinned to a commit, so what you reviewed is what runs:

- **Repository**: `https://github.com/nebari-dev/tapas-workflows`
- **Folder**: `workflows/<name>`, such as `workflows/morning-pr-summary`
- **Commit**: a full 40-character commit SHA of this repository (pick it on the
  [commits page](https://github.com/nebari-dev/tapas-workflows/commits/main)), never a branch

Import by URL is being added to PowerShift. Until it ships, the same works by hand: clone this
repository at that commit into your PowerShift home, then **Workflows**, **Shared workflows**,
**Publish a folder** with the workflow's folder.

After installing a copy: fill in its inputs, approve the connector calls it asks for (its `access`
list in `workflow.yaml`; change the `orgs` of a `repo-in-orgs` rule to your own organisation), and
turn its schedule on if it has one. Connector names are the install's own: if your admin named the
GitHub connector something other than `github`, the tool names in the workflow's script and
`workflow.yaml` need the same change.

## Run a workflow on your machine

Install [pixi](https://pixi.sh) (this repository uses pixi 0.73.0), then in a workflow's folder:

```sh
cd workflows/morning-pr-summary
pixi run sample        # the message for the sample search results; sends nothing
pixi run test
```

Each `SKILL.md` has a "Try it on your machine" or "Run it" section. Off PowerShift, `ask_person` and
the state tools are stood in for: state goes to `.local/state.json`, questions are printed with
their keys, and you play each person's part with the workflow's `answer` command. To run against a
real MCP endpoint instead, set `TAPAS_MCP_URL`.

To use one as a skill in Claude Code, copy or link its folder into `.claude/skills/` and connect the
MCP servers its `compatibility` line names.

## Contribute

1. Make a folder `workflows/<name>/` with `SKILL.md` (its `name` is the folder's), `workflow.yaml`,
   `pixi.toml` with the task `workflow.yaml` names and a `test` task, and `pixi.lock` (`pixi lock`).
2. Copy `shared/blocks.py` into it if the scripts call tools. Change `blocks.py` only in `shared/`,
   then copy it to every folder.
3. Write the tests first (`tests/`, standard library `unittest`), then the code. Keep it small.
4. Say in `SKILL.md` which building blocks it needs, and keep judgement in the agent's steps.
5. Use placeholder data only (`alice`, `bob@example.com`, `example-org`), and never put a token,
   password or `.env` file in a folder: CI refuses files that usually hold credentials.
6. Run the checks below, then open a pull request.

## Development

```sh
pixi run check     # validate every workflow folder
pixi run test      # tests of the checker and of shared/blocks.py
for d in workflows/*/; do pixi lock --check --manifest-path "$d/pixi.toml" && pixi run --manifest-path "$d/pixi.toml" test; done
```

CI ([`.github/workflows/check.yml`](.github/workflows/check.yml)) runs the same on every push and
pull request, in about 25 seconds.

`scripts/check.py` validates each folder as PowerShift reads one: `SKILL.md` front matter (name,
description, no key twice, no hidden characters), every `workflow.yaml` field and limit, the task in
`pixi.toml`, `pixi.lock` present, no links and no credential files. PowerShift publishes no JSON
schema for `workflow.yaml` yet, so the checker mirrors its documented rules by hand; it accepts the
`answer` trigger ahead of PowerShift. Whether each `pixi.lock` matches its `pixi.toml` is
`pixi lock --check`'s job.

Dependencies are pinned exactly and checked before they are added (supply chain):

| Dependency | Pin | Checked |
|---|---|---|
| Python (conda-forge), every workflow | `==3.13.18` | OSV has no conda-forge ecosystem, so the conda-forge builds (Python and the C libraries it brings) are not covered by an OSV query; pixi.lock pins each by hash. |
| PyYAML (conda-forge), the checker only | `==6.0.3` | OSV, PyPI `pyyaml` 6.0.3: no known vulnerabilities. Released 2025-09-25 by the YAML project (github.com/yaml/pyyaml). |
| pixi, in CI | `v0.73.0` | Released 2026-07-15 by prefix.dev. |
| `actions/checkout` | `v7.0.1`, full commit SHA | OSV (GitHub Actions): no known vulnerabilities. |
| `prefix-dev/setup-pixi` | `v0.11.3`, full commit SHA | OSV (GitHub Actions): no known vulnerabilities. |

The workflows need no Python package beyond the standard library: the MCP client and the tests use
only what comes with Python.

## Choices made

- **One MCP client, copied.** Each folder must be complete to import on its own, so `blocks.py` is
  copied into each, and CI fails when a copy differs from `shared/blocks.py`.
- **Connector tool names** are a default install's: `github__search_pull_requests`,
  `github__issue_write` (GitHub's MCP server files issues with `issue_write`, `method: create`),
  `slack__slack_send_message` (arguments `channel_id` and `message`; Slack does not publish its MCP
  tools' names or arguments, so this name, taken from its `slack_send_message_draft` sibling, and
  these arguments are not verified against a live server yet) and
  `gdrive__search_files` / `gdrive__read_file_content`.
- **morning-pr-summary** searches with `@me`, so it needs no GitHub username, and sends to your own
  Slack member ID only (one message per run, a `max-calls-per-run` rule).
- **report-a-gap**: "link back" is a link in the issue to where the gap was reported (the `link`
  field); the Slack post links to the issue. In a PowerShift chat, each write waits for approval, so
  the agent finds the filed issue's address before posting. A run started with the text filled in
  files and posts directly: the person wrote the text and started it.
- **meeting-follow-ups** asks nobody before an item's due date; `not yet` asks again two days later,
  an overdue question is asked again at the next daily run, a decline stops, and asking stops after
  ten times.
- **Inputs without a default** must be filled in when installing. report-a-gap and talk take each
  report or talk as inputs (title and details, or the two people and the topic): fill in the first at
  install, then start a run with other values from the browser for the next one.
- **talk** asks four questions of each person (what matters, what the other needs, next steps,
  agree), at most three rounds, one reminder per unanswered question; owners of next steps are the
  two people.

## Waiting on PowerShift

`talk` and `meeting-follow-ups` are written against building blocks being added to PowerShift. The
names and arguments below are what this repository assumes until PowerShift publishes them; they are
all in [`shared/blocks.py`](shared/blocks.py) (the class `TapasBlocks`) and the workflows'
`workflow.yaml`, so aligning them is a small change:

- `ask_person` with `person`, `question`, `choices`, `due` (YYYY-MM-DD) and `key`;
- `state_get` (`key`, answers `{"value": ...}`), `state_set` (`key`, `value`), `state_list` (`prefix`,
  answers `{"keys": [...]}`) and `state_delete` (`key`);
- the `answer` trigger kind, giving the run the inputs `key`, `answer` and `status` (`answered`,
  `declined` or `overdue`), read as `JAVO_PARAM_KEY` and so on; the question's text is not needed,
  as the key says which it was. They are not declared as `inputs` in `workflow.yaml`, since PowerShift
  asks for every input without a default at install;
- how a run's agent follows `SKILL.md` (finding the transcript, drafting items) inside a run of the
  installed copy, so its state is that copy's;
- import by repository URL, folder and commit.
