"""A purchase request: the manager approves it, then finance too when it is over a threshold.

Built from Tapas's building blocks only: ask_person with choices (Approve, Decline), the
answer trigger, state, tell_person notices and the run's one-line result. A decline asks
why, in plain words. A step declined or not answered by its due date ends the request, and
the requester and the owner are told either way. Each run writes the decision record
(who decided what, when, with their comments) to its output folder. Answers are untrusted:
only the choices count, words of a person's own are asked again, and every question counts
toward one limit.

    pixi run purchase                    # in Tapas: start, or take an answer, from the run's inputs
    pixi run purchase start --item "A standing desk" --amount 200 --manager bob --finance carol
    pixi run purchase answer --key <key printed> --answer Approve
"""

import argparse
import datetime
import decimal
import re
import secrets
import sys

import blocks

PREFIX = "purchase:"
DUE_DAYS = 3
MAX_ASKS = 6
CHOICES = ["Approve", "Decline"]
STEPS = {"manager": "Manager", "finance": "Finance"}
PERSON = re.compile(r"^([^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}|[a-z0-9][a-z0-9._-]{0,63})$")
NOTHING = "Nothing to do: this request is not waiting on that answer."


def money(text, what):
    try:
        value = decimal.Decimal(str(text).strip())
    except decimal.InvalidOperation:
        raise ValueError(f"{what} must be a number, such as 250 or 1250.50") from None
    if not value.is_finite() or value < 0:
        raise ValueError(f"{what} must be a number of zero or more")
    return value


def shown(value):
    return str(value.quantize(1)) if value == value.to_integral_value() else str(value.quantize(decimal.Decimal("0.01")))


def start(b, item, amount, currency, reason, requester, manager, finance, threshold, today, request_id=None):
    """Records the request and asks the manager. Nothing is asked if the request is incomplete."""
    item = blocks.clean(item, 120).replace("\n", " ")
    if not item:
        raise ValueError("item must say what to buy")
    value, limit = money(amount, "amount"), money(threshold or "0", "threshold")
    if value <= 0:
        raise ValueError("amount must be more than zero")
    currency = str(currency or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("currency must be a three-letter code, such as EUR or USD")
    requester, manager, finance = blocks.as_owner(b, [requester or "owner", manager or "", finance or ""])
    if not PERSON.match(manager):
        raise ValueError("manager must be a username on the platform")
    if value > limit and not PERSON.match(finance):
        raise ValueError(f"finance must be a username on the platform: {shown(value)} is over {shown(limit)}")
    rec = {"item": item, "amount": shown(value), "currency": currency, "reason": blocks.clean(reason, 400),
           "requester": requester, "manager": manager, "finance": finance, "finance_needed": value > limit,
           "stage": "manager", "asked": 0, "waiting": "", "decisions": [], "names": {}, "outcome": "",
           "requested": today.isoformat()}
    if requester == "owner":
        rec["names"]["owner"] = b.owner_name()
    request_id = request_id or secrets.token_hex(4)
    asks = [approval(rec, request_id, "manager", today)]
    b.state_set(PREFIX + request_id, rec, rev=0)  # saved first: the answer may come back at once
    finish_run(b, request_id, rec, asks)
    return request_id


def who(rec, person):
    return rec["names"].get(person) or person


def what(rec):
    return f"{rec['item']} for {rec['amount']} {rec['currency']}"


def approval(rec, request_id, step, today, error=""):
    """Counts and makes the question asking the step's person to approve."""
    rec["asked"] += 1
    rec["waiting"] = f"{request_id}:{rec['asked']}"
    rec["due"] = (today + datetime.timedelta(days=DUE_DAYS)).isoformat()
    context = f"Requested by {who(rec, rec['requester'])}. Reason: {rec['reason']}"
    if step == "finance":
        context += f"\n{who(rec, rec['manager'])} approved it."
    if error:
        context = f"{error}\n{context}"
    return {"person": rec[step], "question": f"Approve buying {what(rec)}?", "context": blocks.clean(context, blocks.CONTEXT),
            "choices": CHOICES, "due": rec["due"], "key": rec["waiting"]}


def why(rec, request_id, step, today):
    """Counts and makes the plain-words question asking why the step's person declined."""
    rec["asked"] += 1
    rec["waiting"] = f"{request_id}:{rec['asked']}"
    rec["due"] = (today + datetime.timedelta(days=DUE_DAYS)).isoformat()
    return {"person": rec[step], "question": f"Why are you declining {what(rec)}? {who(rec, rec['requester'])} will read it.",
            "due": rec["due"], "key": rec["waiting"]}


def decide(rec, step, decision, today, comment=""):
    rec["decisions"].append({"step": STEPS[step], "person": rec[step], "name": who(rec, rec[step]),
                             "decision": decision, "at": today.isoformat(), "comment": comment})


def answer(b, key, text, status, today):
    """Takes the answer of the person the request waits on (answered, declined or overdue)."""
    request_id = (key or "").split(":", 1)[0]
    if not re.fullmatch(r"[a-z0-9]{1,32}", request_id):
        b.set_result(NOTHING)
        return

    def change(rec):
        asks = []
        if not isinstance(rec, dict) or rec["waiting"] != key or rec["stage"] in ("approved", "declined", "stopped"):
            return None, None
        rec["waiting"] = ""
        step = rec.get("declining") or rec["stage"]
        name = who(rec, rec[step])
        if rec.get("declining"):  # the reason for a decline: the decline stands even without one
            comment = (blocks.clean(text, 500).replace("\n", " ") if status == "answered" else "") or "(no reason given)"
            decide(rec, step, "declined", today, comment)
            rec["stage"], rec["outcome"] = "declined", f"{name}: {comment}"
        elif status == "declined":
            stop(rec, f"{name} declined to answer.")
        elif status == "overdue":
            stop(rec, f"{name} did not answer by {rec['due']}.")
        else:
            choice = blocks.pick(text, CHOICES)
            if choice == "Approve":
                decide(rec, step, "approved", today)
                if step == "manager" and rec["finance_needed"]:
                    rec["stage"] = "finance"
                    asks.append(approval(rec, request_id, "finance", today))
                else:
                    rec["stage"] = "approved"
            elif choice == "Decline":
                rec["declining"] = step
                asks.append(why(rec, request_id, step, today))
            else:
                asks.append(approval(rec, request_id, step, today, error="Please choose Approve or Decline."))
        if rec["asked"] > MAX_ASKS and rec["stage"] not in ("approved", "declined", "stopped"):
            asks = []
            stop(rec, f"No clear answer after {MAX_ASKS} questions.")
        return rec, asks

    rec, asks = blocks.update(b, PREFIX + request_id, change)
    if rec is None:
        b.set_result(NOTHING)
        return
    finish_run(b, request_id, rec, asks)


def stop(rec, outcome):
    rec["stage"], rec["outcome"] = "stopped", outcome


def finish_run(b, request_id, rec, asks):
    """Asks what the request waits on, keeps the names Tapas gives, tells the requester and
    the owner when it ended, and sets the run's one line."""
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

        blocks.update(b, PREFIX + request_id, keep)
    line = summary_line(rec)
    if rec["stage"] in ("approved", "declined", "stopped"):
        link = blocks.file_link(blocks.output_dir() / f"purchase-{request_id}.md")
        blocks.tell_all(b, [rec["requester"], "owner"], line, owner_link=link)
    b.set_result(line)


def summary_line(rec):
    if rec["stage"] == "approved":
        approvers = " and ".join(d["name"] for d in rec["decisions"] if d["decision"] == "approved")
        return f"Approved: {what(rec)}. {approvers} approved."
    if rec["stage"] == "declined":
        return blocks.clean(f"Declined: {what(rec)}. {rec['outcome']}", blocks.QUESTION)
    if rec["stage"] == "stopped":
        return blocks.clean(f"Stopped: {what(rec)}. {rec['outcome']}", blocks.QUESTION)
    step = rec.get("declining") or rec["stage"]
    if rec.get("declining"):
        return f"{who(rec, rec[step])} declined; asked them why."
    if step == "finance":
        return f"{who(rec, rec['manager'])} approved; asked {who(rec, rec['finance'])} to approve."
    return f"Asked {who(rec, rec['manager'])} to approve {what(rec)}."


def record(rec):
    """The decision record: who decided what, when, with their comments."""
    lines = [f"# Purchase request: {rec['item']}, {rec['amount']} {rec['currency']}", "",
             f"Requested by {who(rec, rec['requester'])} on {rec['requested']}. Reason: {rec['reason']}", "",
             "| Step | Who | Decision | When | Comment |", "|---|---|---|---|---|"]
    lines += [f"| {d['step']} | {d['name']} | {d['decision']} | {d['at']} | {d['comment'].replace('|', '/')} |"
              for d in rec["decisions"]]
    outcome = {"approved": "approved.", "declined": "declined.", "stopped": f"stopped. {rec['outcome']}"}
    waiting = rec.get("declining") or rec["stage"]
    lines += ["", "Outcome: " + (outcome[rec["stage"]] if rec["stage"] in outcome
                                 else f"waiting for {who(rec, rec[waiting])}.")]
    return "\n".join(lines)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["start", "answer"])
    for name in ("item", "amount", "reason", "requester", "manager", "finance", "key"):
        ap.add_argument("--" + name, default="")
    ap.add_argument("--currency", default="EUR")
    ap.add_argument("--threshold", default="1000")
    ap.add_argument("--answer", default="")
    ap.add_argument("--status", default="answered", choices=["answered", "declined", "overdue"])
    ap.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.date.today())
    args = ap.parse_args(argv)
    b = blocks.connect()
    if args.command is None:  # a Tapas run: its trigger decides
        given = blocks.inputs("item", "amount", "currency", "reason", "requester", "manager", "finance",
                              "threshold", "key", "answer", "status")
        for name, value in given.items():
            if value:
                setattr(args, name, value)
        args.command = "answer" if given["key"] else "start"
    if args.command == "start":
        try:
            request_id = start(b, args.item, args.amount, args.currency, args.reason, args.requester, args.manager,
                               args.finance, args.threshold, args.today)
        except ValueError as e:
            return blocks.refuse(b, e)
    else:
        answer(b, args.key, args.answer, args.status, args.today)
        request_id = args.key.split(":", 1)[0]
    rec = b.state_get(PREFIX + request_id) if re.fullmatch(r"[a-z0-9]{1,32}", request_id or "") else None
    if isinstance(rec, dict):
        text = record(rec)
        (blocks.output_dir() / f"purchase-{request_id}.md").write_text(text + "\n")
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
