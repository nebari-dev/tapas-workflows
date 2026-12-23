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

| Workflow | What it does | Building blocks | Needs PowerShift 0.5.48 or later |
|---|---|---|---|
| [morning-pr-summary](workflows/morning-pr-summary) | Each weekday morning, one Slack message to you listing your open pull requests and the ones waiting for your review. | schedule, GitHub and Slack connectors | No |
| [report-a-gap](workflows/report-a-gap) | Turns a bug or feature request told in plain words into a GitHub issue that links back to where it was reported, and posts the issue's link in a Slack channel. Nothing goes out until you approve it. | GitHub and Slack connectors; in a chat, approval of connector writes; in a run, the run's model, `ask_person`, state, `answer` trigger | In a chat, no. As a run, yes |
| [meeting-follow-ups](workflows/meeting-follow-ups) | After a meeting, reads its Google Meet transcript, records who owes what by when, and asks each owner "is it done?" until it is. | the run's model, Google Drive and Calendar connectors, `ask_person` of other people, state, schedule and `answer` triggers | Yes |
| [talk](workflows/talk) | Facilitates a talk between two people who disagree, and ends with next steps both accept, each with an owner and a date. | the run's model, `ask_person` of other people, state, `answer` trigger | Yes |
| [purchase-approval](workflows/purchase-approval) | A purchase request approved by the manager, then by finance when the amount is over a threshold. A decline asks why; the requester and you are told how it ended, and a decision record is kept. | `ask_person` of other people with choices, `answer` trigger, state, notices, result line | Yes |
| [release-signoff](workflows/release-signoff) | Asks 2 to 10 people at once whether a release can ship; all must approve by the due date, and one decline stops it and tells everyone. | `ask_person` of several people at once with a due date, `answer` trigger, state, notices, result line | Yes |
| [conference-approval](workflows/conference-approval) | A request to attend a conference, approved by the manager and then the division head. HR is told only after both approve; reminders after 2 business days, escalation at 5, a decision log. | `ask_person` of other people, `answer` and schedule triggers, state, notices, result line; optionally one Slack message to HR's channel | Yes |

The last three are examples of flows with approvals, built only from those building blocks:
purchase-approval shows sequential steps with a condition and a reason for a decline,
release-signoff a parallel step with one due date, and conference-approval stages with an
invariant (HR hears only of approved requests), reminders on a schedule counted in business days,
stale answers logged, and a repeated request that is the one already there. In each, every
question counts toward a limit, and a declined or overdue step ends the flow and tells the
requester.

## What a workflow folder holds

| File | What it is |
|---|---|
| `SKILL.md` | Front matter with `name` (the folder's name: lowercase letters, digits, single hyphens) and `description`, then the instructions: what the workflow does, which building blocks it uses, and the steps for the agent that runs it. |
| `workflow.yaml` | What PowerShift runs: the pixi `task`, its `triggers` (`schedule`, `answer`), the `inputs` a person fills in, what it may reach (`access`: connector calls and their rules, and `askPeople` to ask anyone but its owner) and whether its runs use a model (`model`). See Tapas's [workflow folder reference](https://github.com/nebari-dev/tapas/blob/main/site/src/content/docs/reference/workflow-folder.md). |
| `pixi.toml`, `pixi.lock` | The task and its environment, every package pinned. |
| `*.py`, `tests/`, `examples/`, `fixtures/` | The workflow's code, its tests and sample data. |
| `blocks.py` | Python standard library only: PowerShift's building blocks (asking people, state with revisions) through the run's API routes, a small MCP client for the connector tools, a local stand-in for both, and `agent()`, which runs the run's agent for one step. The same in every folder: the original is [`shared/blocks.py`](shared/blocks.py). |

How the work is split:

- **Judgement goes to the run's agent.** Reading a transcript for action items, drafting an issue,
  framing a disagreement neutrally: these are steps in `SKILL.md`. In a run, the workflow's task
  hands each such step to [pi](https://github.com/earendil-works/pi) (`blocks.agent`): `pi -p` with
  `SKILL.md` appended to its system prompt (`--append-system-prompt`), the step's instructions and
  its data marked as untrusted, the fewest tools the step needs (none at all, or only the run's MCP
  tools: never a shell or files), and its session in `$JAVO_RUN_DIR/agent`, which the run's page
  shows as a chat. The agent answers with JSON; the script checks it before anything uses it. No
  workflow calls a model API itself.
- **Everything else is a script.** Checking what the agent or a person wrote, calling connectors,
  asking people, keeping state, limits: plain Python that the tests cover and that runs the same on
  your machine and in PowerShift.
- **Every answer and connector result is untrusted.** Scripts clean and cap text before anyone sees
  it, escape Slack messages so they cannot ping a channel or add links, accept only the links they
  expect, and ignore answers to questions they did not ask. An agent step that sees people's
  answers gets no tools at all, and every connector write is made by Python, from checked data.
- **State is written with its revision.** Two answers can arrive together and start two runs: each
  run writes what it read with that read's revision (`blocks.update`), and on a clash reads again.
  A question goes out only after the state that expects its answer is saved.

In a PowerShift run, everything goes through the run's agent helper at `http://127.0.0.1:7690`,
which adds the run's credentials itself: no workflow holds a token. Asking people, telling them
something (one line with nothing to answer) and state use the run's own routes
(`/api/run/questions`, `/api/run/notices`, `/api/run/state`, and `/api/run/result` for the run's
one line), which work whether or not connectors
are on; connector tools use `/mcp`. Each run's inputs arrive as `JAVO_PARAM_<NAME>` variables; an
answer-started run gets `key`, `answer` and `status` (`answered`, `declined` or `overdue`). Before pi
starts, `blocks.agent` runs PowerShift's own `pi-setup.mjs` (from the pod's platform files,
`/opt/javo/agents`) with `PI_CODING_AGENT_DIR` in the run folder, so pi gets the run's model (for a
workflow with `model: true`) and the run's MCP, and nothing of the person's own pi setup is touched.
On your machine, pi uses your own pi setup.

## Import a workflow into PowerShift

Import by repository URL and folder, pinned to a commit, so what you reviewed is what runs:

- **Repository**: `https://github.com/nebari-dev/tapas-workflows`
- **Folder**: `workflows/<name>`, such as `workflows/morning-pr-summary`
- **Commit**: a full 40-character commit SHA of this repository (pick it on the
  [commits page](https://github.com/nebari-dev/tapas-workflows/commits/main)), never a branch

In PowerShift: **Workflows**, **Import**, with the repository, folder and commit; or ask the chat
to import it, and approve the plan it proposes.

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
their keys, and you play each person's part with the workflow's `answer` command. Agent steps run
your own pi (`pixi run talk start ... --agent`), signed in to your own model provider. To run
against a real helper instead, set `TAPAS_HELPER_URL` (and `TAPAS_MCP_URL` for its `/mcp`).

To use one as a skill in Claude Code, copy or link its folder into `.claude/skills/` and connect the
MCP servers its `compatibility` line names.

## Contribute

1. Make a folder `workflows/<name>/` with `SKILL.md` (its `name` is the folder's), `workflow.yaml`,
   `pixi.toml` with the task `workflow.yaml` names and a `test` task, and `pixi.lock` (`pixi lock`).
2. Copy `shared/blocks.py` into it if the scripts call tools. Change `blocks.py` only in `shared/`,
   then copy it to every folder.
3. Write the tests first (`tests/`, standard library `unittest`), then the code. Keep it small.
4. Say in `SKILL.md` which building blocks it needs, and keep judgement in the agent's steps.
5. Give every input a default when the workflow has the `answer` trigger: a run an answer starts
   is given only `key`, `answer` and `status`, and every other input is its default. Inputs
   arrive as text (`JAVO_PARAM_<NAME>`): a number as its digits, a boolean as `true` or `false`.
   PowerShift parses typed inputs before the run starts, so a `number` or `boolean` needs a
   default of its type (`"0"`, `"false"`), never `""`; the checker refuses both mistakes, and
   `tests/test_platform.py` runs the approval flows with exactly the parameters PowerShift gives.
   A manual run missing what it needs ends in one plain sentence and asks nobody
   (`blocks.refuse`).
6. Use placeholder data only (`alice`, `bob@example.com`, `example-org`), and never put a token,
   password or `.env` file in a folder: CI refuses files that usually hold credentials.
7. Run the checks below, then open a pull request.

## Development

```sh
pixi run check     # validate every workflow folder
pixi run test      # tests of the checker and of shared/blocks.py
pixi run check-mirror  # every linux-64 package of every pixi.lock is in PowerShift's mirror
for d in workflows/*/; do pixi lock --check --manifest-path "$d/pixi.toml" && pixi run --manifest-path "$d/pixi.toml" test; done
```

CI ([`.github/workflows/check.yml`](.github/workflows/check.yml)) runs the same on every push and
pull request, in about 25 seconds.

`scripts/check.py` validates each folder as PowerShift reads one: `SKILL.md` front matter (name,
description, no key twice, no hidden characters), `workflow.yaml` against
[`schemas/workflow.schema.json`](schemas/workflow.schema.json), then the rules a schema cannot say
(the task is in `pixi.toml`, each trigger kind and input once, a default of its input's type, a
rule's tool on the call list), `pixi.lock` present, no links and no credential files. The schema is
PowerShift's own, vendored from its import change and extended with what PowerShift's workflow spec
adds that the schema does not have yet (the `answer` trigger, `access.askPeople`, `model`); its
`$comment` names the commit. Whether each `pixi.lock` matches its `pixi.toml` is
`pixi lock --check`'s job.

PowerShift installs a workflow's packages from the conda-forge OCI mirror
(`ghcr.io/channel-mirrors/conda-forge`), not from conda-forge itself, so a build conda-forge
has but the mirror lacks cannot be installed in a run. `scripts/check_mirror.py` checks every
linux-64 package of every workflow's `pixi.lock` against the mirror (one anonymous token per
package, HEAD requests at once) and names any that is missing. To relock a workflow against
the mirror, so that only builds it has are picked:

```sh
cd workflows/<name>
pixi config set --local mirrors '{"https://conda.anaconda.org/conda-forge": ["oci://ghcr.io/channel-mirrors/conda-forge"]}'
pixi config set --local repodata-config.disable-sharded true   # the mirror has no sharded repodata
rm pixi.lock && pixi lock
```

The settings go to the folder's `.pixi/config.toml`, which is not committed. The four folders were also read with PowerShift's own workflow reader:
all four pass.

Dependencies are pinned exactly and checked before they are added (supply chain):

| Dependency | Pin | Checked |
|---|---|---|
| Python (conda-forge), every workflow | `==3.13.18` | OSV has no conda-forge ecosystem, so the conda-forge builds (Python and the C libraries it brings) are not covered by an OSV query; pixi.lock pins each by hash. |
| PyYAML (conda-forge), the checker only | `==6.0.3` | OSV, PyPI `pyyaml` 6.0.3: no known vulnerabilities. Released 2025-09-25 by the YAML project (github.com/yaml/pyyaml). |
| jsonschema (conda-forge), the checker only | `==4.26.0` | OSV, PyPI: no known vulnerabilities for jsonschema 4.26.0 or what it brings: referencing 0.37.0, jsonschema-specifications 2025.9.1 (all github.com/python-jsonschema), rpds-py 2026.9.1 (github.com/crate-py/rpds), attrs 26.1.0, typing_extensions 4.16.0. Each release is older than a month. |
| pi-coding-agent (conda-forge), talk, meeting-follow-ups, report-a-gap | `==1.4.0` | The version PowerShift's own agents environment pins. OSV, npm `@earendil-works/pi-coding-agent` 1.4.0: no known vulnerabilities; npm maintainers mitsuhiko, badlogic, rwachtler, repository github.com/earendil-works/pi. The conda-forge feedstock (recipe maintainers xhochy, moritzwilksch, janjagusch) builds it from the npm tarball, checked by sha256; the package has no link scripts. |
| Node.js (conda-forge), the same three | `==22.23.4` | The version PowerShift's own agents environment pins; it runs PowerShift's `pi-setup.mjs` and pi. OSV has no conda-forge ecosystem. |
| pixi, in CI | `v0.73.0` | Released 2026-07-15 by prefix.dev. |
| `actions/checkout` | `v7.0.1`, full commit SHA | OSV (GitHub Actions): no known vulnerabilities. |
| `prefix-dev/setup-pixi` | `v0.11.3`, full commit SHA | OSV (GitHub Actions): no known vulnerabilities. |

The workflows need no Python package beyond the standard library: the MCP client and the tests use
only what comes with Python. The tests stand in for pi, so they run without a model.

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
  field, which a chat fills in; a run credits the reporter and PowerShift); the Slack post links to
  the issue. In a PowerShift chat, each write waits for approval, so the agent finds the filed
  issue's address before posting. A run cannot wait on a write's approval, so it asks the person who
  installed it to approve the exact draft (`ask_person`) and files only on `file it`.
- **meeting-follow-ups** looks for new transcripts on every scheduled run, so follow-ups start
  without anyone asking. Owners are usernames on the platform: one the agent cannot match becomes
  the person who installed the workflow, with the name at the start of the item, and someone the
  platform refuses to ask is asked about through that person instead.
- **talk**: the agent frames the topic before anyone is asked (a framing that is not one short line
  stops the start), and before next steps says where the two agree and differ; if that second step
  fails, the talk goes on with the two people's own words.
- **meeting-follow-ups** asks nobody before an item's due date; `not yet` asks again two days later,
  an overdue question is asked again at the next daily run, a decline stops, and asking stops after
  ten times.
- **Inputs a run fills** (`key`, `answer`, `status`, and talk's people and topic, report-a-gap's
  report) are declared with `default: ""`, as PowerShift's guide says: a talk or report starts when
  you run the copy with them filled in. Settings (report-a-gap's repository and channel) have no
  default, so installing asks for them; its `reporter` defaults to your name on the platform.
- **Questions are short; what they quote goes in `context`.** PowerShift takes questions of 500
  characters and contexts of 2000, so a report-a-gap draft's body is at most 1700 characters: the
  person approving it sees all of it.
- **talk** asks four questions of each person (what matters, what the other needs, next steps in
  plain words, agree), at most three rounds and 16 questions in all, one reminder per unanswered
  question; owners of next steps are the two people. However a talk ends, both are told in one line.
- **Every run says what it did in one plain line** (`set_result`, `PUT /api/run/result`), with
  people's names: "Asked Alice Example and Bob Example what matters to them.", "Both accepted 2
  next steps.", "Filed https://github.com/example-org/widgets/issues/42 and posted it in Slack."
  Activity shows that line, not the last words of the run's agent.
- **A message that only informs is a notice, never a question**: talk's ending, report-a-gap's
  "filed" and meeting-follow-ups' "stopped asking" arrive on the Activity page with nothing to
  answer (`tell_person`).
- **People are named by their display names** in every question, context and summary: the owner's
  from the run's information, others' from Tapas's answer when they are first asked, kept in the
  workflow's state for later runs.

## What PowerShift needs

PowerShift 0.5.48 or later has every building block these workflows use: `ask_person` and
`tell_person`, state, the `answer` trigger, `access.askPeople`, a model for workflow runs
(`model: true`), a run's result line, and import by repository URL, folder and commit. On an
older PowerShift, `talk`, `meeting-follow-ups` and report-a-gap's runs work only on your machine,
where the building blocks are stood in for.
