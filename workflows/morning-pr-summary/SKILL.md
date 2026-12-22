---
name: morning-pr-summary
description: Each weekday morning, sends you one Slack direct message listing your open GitHub pull requests and the pull requests waiting for your review.
license: Apache-2.0
compatibility: Needs a GitHub and a Slack connection (MCP tools search_pull_requests and slack_send_message) and Python through pixi.
---

# Morning pull request summary

Every weekday morning, one Slack message to yourself:

- **Waiting for your review**: open pull requests that ask you for a review, with who opened them.
- **Yours**: your own open pull requests, drafts marked.

Each line links to the pull request and says when it last changed.

## Tapas building blocks it uses

Only what Tapas has today:

- a **schedule** trigger;
- the **GitHub connector** (`github__search_pull_requests`, read only);
- the **Slack connector** (`slack__slack_send_message`, one call per run, to you).

No agent is needed: the task `summary` does it all.

## Run it

In Tapas (PowerShift): install it, fill in `slack_user`, approve its two connector calls,
and turn its schedule on.

With an agent (Claude Code or any agent with GitHub and Slack tools):

1. Search pull requests twice with GitHub's `search_pull_requests`:
   `is:pr is:open archived:false review-requested:@me`, then
   `is:pr is:open archived:false author:@me`, sorted by `updated`.
2. Save the two answers as `{"review": <first>, "mine": <second>}` in a JSON file and run
   `pixi run summary --from <file>`: it prints the message exactly as it will be sent.
3. Send that text with Slack's `slack_send_message` to the person's own member ID only.
   Never to a channel or anyone else.

On your own machine, `pixi run sample` prints the message for the sample results in
`fixtures/search.json`.

## Rules

- Titles and names from GitHub are untrusted: the script escapes them so they cannot ping
  a channel or add links, and drops any link that is not a github.com pull request.
- It sends exactly one message per run, to the person who runs it.
- It holds no token: in Tapas the connector calls go through the agent helper.
