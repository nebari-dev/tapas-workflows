"""A request to attend a conference: the manager approves, then the division head; only then
is HR told.

Built from Tapas's building blocks only: ask_person to the current stage's approver (with
choices Approve and Deny), the answer trigger, a weekday schedule for reminders, state,
tell_person notices, the run's one-line result, and one Slack message to HR's channel when
one is set (the only connector call, declared in workflow.yaml).

The point of the workflow is one rule: HR hears of a request only after both approvals,
never before. The requester is told at every step (received, waiting on the division head,
approved, denied with the reason). Only the current stage's approver decides: an answer to a
question of an earlier stage changes nothing and is logged as stale. A question waiting 2
business days is asked again (at most once a day), and at 5 the owner, and the next approver
when there is one, are told. Every question counts toward one limit. The decision log is an
append-only list in state, and each run writes it as a record file. The same request asked
for again (same requester, conference and dates) is the request already there.

    pixi run conference                    # in Tapas: request, answer or remind, by the run's inputs
    pixi run conference request --conference "Example Conf 2027" --start-date 2027-03-10 ...
    pixi run conference answer --key <key printed> --answer Approve
    pixi run conference remind
"""

import argparse
import datetime
import decimal
import hashlib
import re
import sys

import blocks

PREFIX = "conf:"
DUE_DAYS = 14
REMIND_AFTER = 2   # business days a question waits before it is asked again
ESCALATE_AFTER = 5  # business days before the owner (and the next approver) are told
MAX_ASKS = 12
CHOICES = ["Approve", "Deny"]
LABEL = {"manager": "manager", "division": "division head"}
APPROVER = {"manager": "manager", "division": "division_head"}
DONE = ("approved", "denied", "stopped")
PERSON = re.compile(r"^([^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}|[a-z0-9][a-z0-9._-]{0,63})$")
CHANNEL = re.compile(r"^[CG][A-Z0-9]{2,20}$")
SEND = "slack__slack_send_message"


def business_days(since, today):
    """Monday to Friday days after since, up to and including today."""
    days, d = 0, since
    while d < today:
        d += datetime.timedelta(days=1)
        days += d.weekday() < 5
    return days


def a_date(text, what):
    try:
        return datetime.date.fromisoformat(str(text).strip())
    except ValueError:
        raise ValueError(f"{what} must be a date, YYYY-MM-DD") from None


def request(b, today, conference, start_date, end_date, cost, currency, presenting, justification,
            requester, manager, division_head, hr, hr_channel=""):
    """Records a request and asks the manager; the same request again is the one already there."""
    conference = blocks.clean(conference, 120).replace("\n", " ")
    if not conference:
        raise ValueError("conference must name the conference")
    start, end = a_date(start_date, "start_date"), a_date(end_date, "end_date")
    if end < start:
        raise ValueError("end_date must not be before start_date")
    try:
        amount = decimal.Decimal(str(cost).strip())
    except decimal.InvalidOperation:
        raise ValueError("cost must be a number") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("cost must be a number of zero or more")
    currency = str(currency or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("currency must be a three-letter code, such as EUR")
    requester, manager, division_head, hr = blocks.as_owner(b, [requester or "owner", manager or "",
                                                                division_head or "", hr or ""])
    for name, person in (("manager", manager), ("division_head", division_head), ("hr", hr)):
        if not PERSON.match(person):
            raise ValueError(f"{name} must be a username on the platform")
    hr_channel = str(hr_channel or "").strip()
    if hr_channel and not CHANNEL.match(hr_channel):
        raise ValueError("hr_channel must be a Slack channel ID such as C0123ABCD, or empty")
    request_id = hashlib.sha256(f"{requester}|{conference.lower()}|{start}|{end}".encode()).hexdigest()[:12]
    existing = b.state_get(PREFIX + request_id)
    if isinstance(existing, dict):
        b.set_result(f"Already requested: {status_line(existing, today)[0].lower()}{status_line(existing, today)[1:]}")
        return request_id
    rec = {"conference": conference, "start": start.isoformat(), "end": end.isoformat(),
           "cost": str(amount.quantize(1) if amount == amount.to_integral_value() else amount.quantize(decimal.Decimal("0.01"))),
           "currency": currency, "presenting": str(presenting).strip().lower() in ("true", "yes", "1"),
           "justification": blocks.clean(justification, 800), "requester": requester, "manager": manager,
           "division_head": division_head, "hr": hr, "hr_channel": hr_channel, "stage": "manager", "reason": False,
           "asked": 0, "keys": [], "past": {}, "since": today.isoformat(), "reminded": "", "escalated": False,
           "log": [], "names": {}, "outcome": "", "hr_told": False}
    if requester == "owner":
        rec["names"]["owner"] = b.owner_name()
    # The requester is told first: Tapas's answer names them for the manager's question.
    got = b.tell_person(requester, f"Received: your request to attend {conference} ({dates(rec)}). "
                                   "Your manager decides first.")
    name = blocks.clean((got or {}).get("personName"), 100)
    if name:
        rec["names"][requester] = name
    asks = [decision(rec, request_id, today)]
    b.state_set(PREFIX + request_id, rec, rev=0)  # saved first: the answer may come back at once
    finish_run(b, request_id, rec, asks, [], today)
    return request_id


def who(rec, person):
    return rec["names"].get(person) or person


def approver(rec):
    return rec[APPROVER[rec["stage"]]]


def dates(rec):
    return f"{rec['start']} to {rec['end']}"


def new_key(rec, request_id):
    rec["asked"] += 1
    key = f"{request_id}:{rec['asked']}"
    rec["keys"].append(key)
    return key


def decision(rec, request_id, today, note=""):
    """Counts and makes the question asking the current stage's approver to decide."""
    context = (f"Presenting: {'yes' if rec['presenting'] else 'no'}. Justification: {rec['justification']}")
    if rec["stage"] == "division":
        context += f"\n{who(rec, rec['manager'])} (manager) approved it."
    if note:
        context = f"{note}\n{context}"
    return {"person": approver(rec), "key": new_key(rec, request_id),
            "question": f"Approve {who(rec, rec['requester'])} attending {rec['conference']} ({dates(rec)}) "
                        f"for {rec['cost']} {rec['currency']}?",
            "context": blocks.clean(context, blocks.CONTEXT), "choices": CHOICES,
            "due": (today + datetime.timedelta(days=DUE_DAYS)).isoformat()}


def why(rec, request_id, today):
    return {"person": approver(rec), "key": new_key(rec, request_id),
            "question": f"Why are you denying {who(rec, rec['requester'])} attending {rec['conference']}? A sentence "
                        f"is enough; {who(rec, rec['requester'])} will read it.",
            "due": (today + datetime.timedelta(days=DUE_DAYS)).isoformat()}


def next_stage(rec, stage, today):
    """Moves to stage: the questions asked so far no longer decide anything."""
    rec["past"].update({k: rec["stage"] for k in rec["keys"]})
    rec["keys"], rec["stage"] = [], stage
    rec["since"], rec["reminded"], rec["escalated"] = today.isoformat(), "", False


def log(rec, person, stage, decided, today, comment="", stale=False):
    rec["log"].append({"who": person, "name": who(rec, person), "stage": LABEL[stage], "decision": decided,
                       "at": today.isoformat(), "comment": comment, "stale": stale})


def answer(b, key, text, status, today, slack=None):
    """Takes an approver's answer (answered, declined or overdue)."""
    request_id = (key or "").split(":", 1)[0]
    if not re.fullmatch(r"[a-f0-9]{12}", request_id):
        b.set_result("Nothing to do: no request is waiting on that answer.")
        return

    def change(rec):
        asks, tells = [], []
        if not isinstance(rec, dict):
            return None, ("Nothing to do: no request is waiting on that answer.", asks, tells)
        if key in rec["past"] or (rec["stage"] in DONE and key in rec["keys"]):
            stage = rec["past"].get(key) or rec["stage"]
            person = rec[APPROVER.get(stage, "manager")]
            log(rec, person, stage if stage in LABEL else "manager", blocks.pick(text, CHOICES) or blocks.clean(text, 100)
                or status, today, stale=True)
            return rec, (f"Recorded a stale answer from {who(rec, person)}; the request has moved on.", asks, tells)
        if key not in rec["keys"] or rec["stage"] in DONE:
            return None, ("Nothing to do: no request is waiting on that answer.", asks, tells)
        person, label = approver(rec), f"{who(rec, approver(rec))} ({LABEL[rec['stage']]})"
        if rec["reason"]:  # why they denied: the denial stands even without one
            comment = (blocks.clean(text, 500).replace("\n", " ") if status == "answered" else "") or "(no reason given)"
            log(rec, person, rec["stage"], "denied", today, comment)
            end(rec, "denied", f"{label}: {comment}", tells, today)
        elif status in ("declined", "overdue"):
            end(rec, "stopped", f"{label} {'declined to decide' if status == 'declined' else 'did not decide in time'}.",
                tells, today)
        else:
            choice = blocks.pick(text, CHOICES)
            if choice == "Approve":
                log(rec, person, rec["stage"], "approved", today)
                if rec["stage"] == "manager":
                    next_stage(rec, "division", today)
                    asks.append(decision(rec, request_id, today))
                    tells.append((rec["requester"], f"{label} approved your request to attend {rec['conference']}. "
                                                    "Waiting on {next} (division head)."))
                else:
                    end(rec, "approved", "", tells, today)
            elif choice == "Deny":
                rec["past"].update({k: rec["stage"] for k in rec["keys"]})
                rec["keys"], rec["reason"] = [], True
                asks.append(why(rec, request_id, today))
            else:
                asks.append(decision(rec, request_id, today, note="Please choose Approve or Deny."))
        if rec["stage"] not in DONE and rec["asked"] > MAX_ASKS:
            asks = []
            end(rec, "stopped", f"No decision after {MAX_ASKS} questions.", tells, today)
        return rec, ("", asks, tells)

    rec, (note, asks, tells) = blocks.update(b, PREFIX + request_id, change)
    if note:
        b.set_result(note)
        return
    finish_run(b, request_id, rec, asks, tells, today, slack=slack)


def end(rec, stage, outcome, tells, today):
    rec["past"].update({k: rec["stage"] for k in rec["keys"]})
    rec["keys"], rec["stage"], rec["outcome"] = [], stage, outcome
    what = f"your request to attend {rec['conference']}"
    line = {"approved": f"Approved: {what} ({dates(rec)}). HR has been told.",
            "denied": f"Denied: {what}. {outcome}", "stopped": f"Stopped: {what}. {outcome}"}[stage]
    tells += [(rec["requester"], line), ("owner", line)]
    if stage == "approved":
        rec["hr_told"] = True  # the one place HR is told: after both approvals


def hr_line(rec):
    return (f"Approved: {who(rec, rec['requester'])} attends {rec['conference']} ({dates(rec)}), "
            f"{rec['cost']} {rec['currency']}{', presenting' if rec['presenting'] else ''}.")


def remind(b, today):
    """A scheduled run: asks again an approver waiting 2 business days or more (once a day),
    and at 5 tells the owner and the next approver."""
    lines = []
    for state_key in b.state_list(PREFIX):
        request_id = state_key[len(PREFIX):]

        def change(rec):
            asks, tells = [], []
            if not isinstance(rec, dict) or rec["stage"] in DONE:
                return None, (asks, tells, "")
            waited = business_days(datetime.date.fromisoformat(rec["since"]), today)
            if waited < REMIND_AFTER or rec["reminded"] == today.isoformat():
                return None, (asks, tells, "")
            rec["reminded"] = today.isoformat()
            note = f"Reminder: waiting since {rec['since']}."
            asks.append(why(rec, request_id, today) if rec["reason"] else decision(rec, request_id, today, note=note))
            label = f"{who(rec, approver(rec))} ({LABEL[rec['stage']]})"
            line = f"Reminded {label}, {waited} business days."
            if waited >= ESCALATE_AFTER and not rec["escalated"]:
                rec["escalated"] = True
                text = (f"Escalated: {who(rec, rec['requester'])}'s request to attend {rec['conference']} has waited "
                        f"{waited} business days on {label}.")
                tells.append(("owner", text))
                if rec["stage"] == "manager":  # never HR: HR hears only of approved requests
                    tells.append((rec["division_head"], text))
                line += " Escalated."
            if rec["asked"] > MAX_ASKS:
                asks = []
                end(rec, "stopped", f"No decision after {MAX_ASKS} questions.", tells, today)
                line = f"Stopped: no decision after {MAX_ASKS} questions."
            return rec, (asks, tells, line)

        rec, (asks, tells, line) = blocks.update(b, state_key, change)
        if rec is not None:
            finish_run(b, request_id, rec, asks, tells, today, set_line=False)
            lines.append(line)
    b.set_result(" ".join(lines) or "Nothing to remind.")


def finish_run(b, request_id, rec, asks, tells, today, slack=None, set_line=True):
    """Tells and asks (learning the names Tapas gives), tells HR after full approval, keeps
    the names, and sets the run's one line."""
    names = dict(rec["names"])

    def tell_all():
        seen = set()
        for person, text in tells:
            person = blocks.as_owner(b, [person])[0]
            if person in seen:
                continue
            seen.add(person)
            nxt = who({"names": names}, rec["division_head"])
            got = b.tell_person(person, blocks.clean(text.replace("{next}", nxt), blocks.QUESTION))
            name = blocks.clean((got or {}).get("personName"), 100)
            if name:
                names[person] = name

    for a in asks:
        blocks.ask(b, names, a.pop("person"), a.pop("question"), **a)
    tell_all()
    if names != rec["names"]:
        rec["names"] = names

        def keep(saved):
            if not isinstance(saved, dict):
                return None, None
            saved["names"].update(names)
            return saved, None

        blocks.update(b, PREFIX + request_id, keep)
    line = status_line(rec, today)
    if rec["stage"] == "approved" and any(t[1].startswith("Approved:") for t in tells):
        b.tell_person(rec["hr"], hr_line(rec))
        if rec["hr_channel"] and slack:
            try:
                slack(rec["hr_channel"], hr_line(rec))
            except blocks.ToolError as e:
                line += f" The Slack message to HR failed: {e}"
    if set_line:
        b.set_result(blocks.one_line(line))


def status_line(rec, today):
    if rec["stage"] == "approved":
        return f"Approved: {who(rec, rec['requester'])} to attend {rec['conference']}. HR has been told."
    if rec["stage"] == "denied":
        return f"Denied: {who(rec, rec['requester'])} will not attend {rec['conference']}. {rec['outcome']}"
    if rec["stage"] == "stopped":
        return f"Stopped: {rec['outcome']}"
    waited = business_days(datetime.date.fromisoformat(rec["since"]), today)
    return (f"Waiting on {who(rec, approver(rec))} ({LABEL[rec['stage']]}), {waited} business "
            f"day{'s' if waited != 1 else ''}.")


def record(rec):
    """The decision record: the request and every decision, stale ones too."""
    lines = [f"# Conference request: {rec['conference']} ({dates(rec)})", "",
             f"{who(rec, rec['requester'])} asked to attend, {rec['cost']} {rec['currency']}, presenting: "
             f"{'yes' if rec['presenting'] else 'no'}. Justification: {rec['justification']}", "",
             "| Who | Stage | Decision | When | Comment | Stale |", "|---|---|---|---|---|---|"]
    lines += [f"| {e['name']} | {e['stage']} | {e['decision']} | {e['at']} | {e['comment'].replace('|', '/')} | "
              f"{'yes' if e['stale'] else 'no'} |" for e in rec["log"]]
    lines += ["", f"Now: {rec['stage']}. HR told: {'yes' if rec['hr_told'] else 'no'}."]
    return "\n".join(lines)


def slack_sender():
    """Sends one message through the person's Slack connector (the run's MCP)."""
    def send(channel, text):
        safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        with blocks.MCP() as mcp:
            mcp.call(SEND, {"channel_id": channel, "message": safe})
    return send


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["request", "answer", "remind"])
    fields = ("conference", "start_date", "end_date", "cost", "justification", "requester", "manager",
              "division_head", "hr", "hr_channel", "key")
    for name in fields:
        ap.add_argument("--" + name.replace("_", "-"), dest=name, default="")
    ap.add_argument("--currency", default="EUR")
    ap.add_argument("--presenting", default="false")
    ap.add_argument("--answer", default="")
    ap.add_argument("--status", default="answered", choices=["answered", "declined", "overdue"])
    ap.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.date.today())
    args = ap.parse_args(argv)
    b = blocks.connect()
    if args.command is None:  # a Tapas run: an answer, a new request, or the weekday schedule
        given = blocks.inputs(*fields, "currency", "presenting", "answer", "status")
        for name, value in given.items():
            if value:
                setattr(args, name, value)
        args.command = ("answer" if given["key"] else "request" if given["conference"] or b.trigger() != "schedule"
                        else "remind")
    touched = []
    if args.command == "request":
        try:
            touched.append(request(b, args.today, args.conference, args.start_date, args.end_date, args.cost,
                                   args.currency, args.presenting, args.justification, args.requester, args.manager,
                                   args.division_head, args.hr, args.hr_channel))
        except ValueError as e:
            return blocks.refuse(b, e)
    elif args.command == "answer":
        answer(b, args.key, args.answer, args.status, args.today, slack=slack_sender())
        touched.append(args.key.split(":", 1)[0])
    else:
        remind(b, args.today)
        touched = [k[len(PREFIX):] for k in b.state_list(PREFIX)]
    for request_id in touched:
        rec = b.state_get(PREFIX + request_id) if re.fullmatch(r"[a-f0-9]{12}", request_id or "") else None
        if isinstance(rec, dict):
            (blocks.output_dir() / f"conference-{request_id}.md").write_text(record(rec) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
