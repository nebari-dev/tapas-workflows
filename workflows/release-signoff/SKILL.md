---
name: release-signoff
description: Asks 2 to 10 people at once whether a release can ship. All must approve by the due date; one decline stops it and tells everyone, and when all approve you are told.
license: Apache-2.0
compatibility: Needs Tapas's ask_person, tell_person, state and run result building blocks with the answer trigger, and Python through pixi. No connector and no model.
---

# Release sign-off

A parallel step with a due date: everyone named is asked "Can v2.0 ship?" (`Approve` /
`Decline`) at the same time, with the same due date.

- **All approve** by the due date: you are told, in one line, that it can ship.
- **One decline**, a declined question, or a sign-off not given by the due date: it stops,
  and everyone asked and you are told why, as a notice with nothing to answer.

Words of a person's own instead of a choice are asked again; every question counts, and
after 20 in all it stops. Each run's one line says where it stands ("2 of 3 signed off
v2.0; waiting on Bob Example.").

## Tapas building blocks it uses

- **`ask_person`** (`POST /api/run/questions`) to each person at once, with choices and a
  due date; `access: {askPeople: true}` lets it ask people other than you;
- the **`answer` trigger**: each answer runs it again, with the inputs `key`, `answer`
  and `status`;
- **state** (`/api/run/state`): one key per release, written with its revision, so answers
  that arrive together never undo each other;
- **`tell_person`** (`POST /api/run/notices`): how it ended;
- **the run's result** (`PUT /api/run/result`): where it stands, in one line.

People are named by their display names as Tapas gives them. Nothing goes outside the
platform.

## Run it

In Tapas (PowerShift): run it with `release`, `people` (such as `alice,bob,carol`),
`due_days` and `notes`.

On your machine, the building blocks are stood in for (`.local/`):

```sh
pixi run signoff start --release v2.0 --people alice,bob,carol --notes "Fixes the login bug."
pixi run signoff answer --key <key printed> --answer Approve
```
