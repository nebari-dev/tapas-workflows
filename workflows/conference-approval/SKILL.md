---
name: conference-approval
description: A request to attend a conference, approved by the manager and then the division head. HR is told only after both approve; the requester is told at every step, approvers are reminded after 2 business days, and a decision log is kept.
license: Apache-2.0
compatibility: Needs Tapas's ask_person, tell_person, state and run result building blocks with the answer and schedule triggers, Python through pixi, and optionally a Slack connection (MCP tool slack_send_message) for HR's channel. No model.
---

# Conference approval

Someone asks to attend a conference: its name, dates, total cost, whether they are
presenting, and why it is worth it.

1. **Manager**: "Approve Dana Example attending Example Conf 2027 (2027-03-10 to
   2027-03-12) for 1800 EUR?" (`Approve` / `Deny`).
2. **Division head**, only after the manager approves: the same question, saying the
   manager approved.
3. **A denial** at either stage asks the denier why, in plain words, and ends the request.
4. **Full approval**: only now is HR told, by a notice to the `hr` person and, when
   `hr_channel` is set, one Slack message to that channel. Never before: this is the rule
   the workflow exists for.

The requester is told at every step (received, waiting on the division head, approved,
denied with the reason), in one line with nothing to answer. Only the current stage's
approver decides: an answer to an earlier stage's question changes nothing and is logged
as stale.

Reminders, on the weekday schedule: a question waiting 2 or more business days (Monday to
Friday) is asked again, at most once a day; at 5 the owner is told, and the next approver
when there is one (never HR). Every question counts, and after 12 in all the request
stops. A question declined, or not answered within 14 days, stops it too.

The same request again (same requester, conference and dates) is the request already
there, not a second one. The decision log (who, stage, decision, when, comment, stale) is
an append-only list in the workflow's state, and each run writes it as
`conference-<id>.md`.

The approvers are inputs today. An org chart (a connector, or a file the workflow reads)
could fill in the manager, division head and HR later.

## Tapas building blocks it uses

- **`ask_person`** (`POST /api/run/questions`) to the current approver, with choices and a
  due date; `access: {askPeople: true}` lets it ask them;
- the **`answer` trigger** (inputs `key`, `answer`, `status`) and a **schedule** trigger
  (the reminders);
- **state** (`/api/run/state`): one key per request, written with its revision;
- **`tell_person`** (`POST /api/run/notices`): the requester at every step, the owner and
  the next approver on escalation, HR after full approval;
- **the run's result** (`PUT /api/run/result`): "Waiting on Bob Example (division head),
  1 business day.";
- the **Slack connector**, `slack__slack_send_message`, only to `hr_channel` and only after
  full approval, at most once per run (a `max-calls-per-run` rule).

People are named by their display names as Tapas gives them.

## Run it

In Tapas (PowerShift): install it with `manager`, `division_head`, `hr` and, if you want
it, `hr_channel`; turn the weekday schedule on for reminders; run it with the request's
`conference`, `start_date`, `end_date`, `cost`, `currency`, `presenting` and
`justification`.

On your machine, the building blocks are stood in for (`.local/`):

```sh
pixi run conference request --conference "Example Conf 2027" --start-date 2027-03-10 --end-date 2027-03-12 \
  --cost 1800 --justification "A talk on our search work." --manager bob --division-head carol --hr erin
pixi run conference answer --key <key printed> --answer Approve
pixi run conference remind --today 2026-12-28
```
