"""A release sign-off: everyone named is asked at once, and all must approve by the due date.

Built from Tapas's building blocks only: ask_person to each person at the same time (a
parallel step) with choices and one due date, the answer trigger, state, tell_person and
the run's one-line result. One decline, a declined question or a sign-off not given by the
due date stops it, and everyone is told; when all approve, the owner is told. Answers are
untrusted: only the choices count, words of a person's own are asked again, and every
question counts toward one limit.

    pixi run signoff                     # in Tapas: ask everyone, or take an answer, from the inputs
    pixi run signoff start --release v2.0 --people alice,bob,carol
    pixi run signoff answer --key <key printed> --answer Approve
"""

import argparse
import datetime
import re
import secrets
import sys

import blocks

PREFIX = "release:"
MAX_ASKS = 20
CHOICES = ["Approve", "Decline"]
PERSON = re.compile(r"^([^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}|[a-z0-9][a-z0-9._-]{0,63})$")


def listed(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def start(b, release, people, due_days, notes, today, release_id=None):
    """Asks everyone at once whether the release can ship, all with the same due date."""
    release = blocks.clean(release, 100).replace("\n", " ")
    if not release:
        raise ValueError("release must name what ships, such as v2.0")
    people = blocks.as_owner(b, [p.strip() for p in str(people or "").split(",") if p.strip()])
    if not 2 <= len(people) <= 10 or len(set(people)) != len(people) or not all(PERSON.match(p) for p in people):
        raise ValueError("people must be 2 to 10 different usernames on the platform, separated by commas")
    days = int(due_days or 3)
    if not 1 <= days <= 60:
        raise ValueError("due_days must be 1 to 60")
    rec = {"release": release, "people": people, "notes": blocks.clean(notes, 1000),
           "due": (today + datetime.timedelta(days=days)).isoformat(), "stage": "open", "asked": 0,
           "waiting": {}, "approved": [], "names": {}, "outcome": ""}
    release_id = release_id or secrets.token_hex(4)
    asks = [question(rec, release_id, n) for n in range(len(people))]
    b.state_set(PREFIX + release_id, rec, rev=0)  # saved first: answers may come back at once
    finish_run(b, release_id, rec, asks)
    return release_id


def who(rec, n):
    return rec["names"].get(rec["people"][n]) or rec["people"][n]


def question(rec, release_id, n, error=""):
    """Counts and makes person n's sign-off question."""
    rec["asked"] += 1
    key = f"{release_id}:{n}:{rec['asked']}"
    rec["waiting"][str(n)] = key
    context = "\n".join(x for x in [error, rec["notes"],
                                    f"Everyone asked must approve by {rec['due']}; one decline stops it."] if x)
    return {"person": rec["people"][n], "question": f"Can {rec['release']} ship?",
            "context": blocks.clean(context, blocks.CONTEXT), "choices": CHOICES, "due": rec["due"], "key": key}


def answer(b, key, text, status, today):
    """Takes one person's sign-off (answered, declined or overdue)."""
    release_id = (key or "").split(":", 1)[0]
    if not re.fullmatch(r"[a-z0-9]{1,32}", release_id):
        b.set_result("Nothing to do: this sign-off is not waiting on that answer.")
        return

    def change(rec):
        asks = []
        if not isinstance(rec, dict):
            return None, ("Nothing to do: this sign-off is not waiting on that answer.", asks)
        if rec["stage"] != "open":
            return None, (f"Nothing to do: {rec['release']}'s sign-off has ended.", asks)
        n = next((int(k) for k, v in rec["waiting"].items() if v == key), None)
        if n is None:
            return None, ("Nothing to do: this sign-off is not waiting on that answer.", asks)
        rec["waiting"].pop(str(n))
        name = who(rec, n)
        choice = blocks.pick(text, CHOICES) if status == "answered" else None
        if status == "declined":
            stop(rec, f"{name} declined to answer.")
        elif status == "overdue":
            stop(rec, f"{name} did not sign off by {rec['due']}.")
        elif choice == "Approve":
            rec["approved"].append(n)
            if len(rec["approved"]) == len(rec["people"]):
                rec["stage"] = "approved"
        elif choice == "Decline":
            stop(rec, f"{name} declined.")
        else:
            asks.append(question(rec, release_id, n, error="Please choose Approve or Decline."))
        if rec["stage"] == "open" and rec["asked"] > MAX_ASKS:
            asks = []
            stop(rec, f"no clear answer after {MAX_ASKS} questions.")
        return rec, ("", asks)

    rec, (note, asks) = blocks.update(b, PREFIX + release_id, change)
    if rec is None:
        b.set_result(note)
        return
    finish_run(b, release_id, rec, asks)


def stop(rec, outcome):
    rec["stage"], rec["outcome"] = "stopped", outcome


def finish_run(b, release_id, rec, asks):
    """Asks, keeps the names Tapas gives, tells people how it ended, sets the run's line."""
    names = dict(rec["names"])
    for a in asks:
        blocks.ask(b, names, a.pop("person"), a.pop("question"), **a)
    if names != rec["names"]:
        rec["names"] = names

        def keep(saved):
            if not isinstance(saved, dict):
                return None, None
            saved["names"].update(names)
            return saved, None

        blocks.update(b, PREFIX + release_id, keep)
    everyone = listed([who(rec, n) for n in range(len(rec["people"]))])
    if rec["stage"] == "approved":
        line = f"{rec['release']} can ship: {everyone} approved."
        blocks.tell_all(b, ["owner"], line)
    elif rec["stage"] == "stopped":
        line = blocks.clean(f"{rec['release']} will not ship: {rec['outcome']}", blocks.QUESTION)
        blocks.tell_all(b, rec["people"] + ["owner"],
                        blocks.clean(f"{line} No need to answer its sign-off question any more.", blocks.QUESTION))
    elif not rec["approved"]:
        line = f"Asked {everyone} to sign off {rec['release']} by {rec['due']}."
    else:
        waiting = listed([who(rec, n) for n in range(len(rec["people"])) if n not in rec["approved"]])
        line = f"{len(rec['approved'])} of {len(rec['people'])} signed off {rec['release']}; waiting on {waiting}."
    b.set_result(line)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["start", "answer"])
    for name in ("release", "people", "notes", "key"):
        ap.add_argument("--" + name, default="")
    ap.add_argument("--due-days", dest="due_days", default="3")
    ap.add_argument("--answer", default="")
    ap.add_argument("--status", default="answered", choices=["answered", "declined", "overdue"])
    ap.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.date.today())
    args = ap.parse_args(argv)
    b = blocks.connect()
    if args.command is None:  # a Tapas run: its trigger decides
        given = blocks.inputs("release", "people", "due_days", "notes", "key", "answer", "status")
        for name, value in given.items():
            if value:
                setattr(args, name, value)
        args.command = "answer" if given["key"] else "start"
    if args.command == "start":
        try:
            print(f"Started sign-off {start(b, args.release, args.people, args.due_days, args.notes, args.today)}.")
        except ValueError as e:
            return blocks.refuse(b, e)
    else:
        answer(b, args.key, args.answer, args.status, args.today)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
