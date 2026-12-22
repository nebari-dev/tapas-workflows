"""After a meeting: record who owes what by when, then ask each owner "is it done?" until it is.

Reading transcripts for action items needs judgement: the run's agent (pi, with SKILL.md and
only the run's MCP tools) finds the Google Meet transcripts that are new since the last run
and pulls out their items. This script checks the items, keeps them in the workflow's state
and does the asking, with Tapas's building blocks: ask_person, state_* and the `answer`
trigger. Answers are untrusted: only "done" closes an item, and keys that name no question
this workflow asked change nothing. Every write carries the revision it read, so runs that
overlap (two answers at once) never undo each other, and a question goes out only once the
state that expects its answer is saved.

    pixi run follow-ups                      # in Tapas: an answer (answer trigger), else nudge and scan
    pixi run follow-ups start --meeting "Weekly sync" --items examples/items.json
    pixi run follow-ups nudge                # ask the owners whose items are due
    pixi run follow-ups answer --key weekly-sync-ab12cd:0 --answer done
    pixi run follow-ups report
"""

import argparse
import datetime
import json
import pathlib
import re
import secrets
import sys

import blocks

HERE = pathlib.Path(__file__).resolve().parent
PREFIX = "meeting:"
SCAN = "scan"
SEEN = 500       # transcripts remembered as read
KEEP_DAYS = 30   # a meeting whose items are all closed is forgotten this long after it was recorded
ASK_DAYS = 2     # days an owner has to answer, and days between "not yet" and asking again
MAX_ASKS = 10    # then stop asking and leave the item for a person to chase
CHOICES = ["done", "not yet"]
CLOSED = {"done", "declined", "stopped"}
FIELDS = {"owner", "what", "due"}
FILE_ID = re.compile(r"^[A-Za-z0-9_-]{1,200}$")
# A username on the platform (some platforms use email addresses), or owner.
OWNER = re.compile(r"^([^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}|[a-z0-9][a-z0-9._-]{0,63})$")
KEY = re.compile(r"^([a-z0-9-]{1,60}):([0-9]{1,3})$")
FIND = ("Find the Google Meet transcripts in Drive created since the date below that are not in "
        "`seen`, and pull out the action items of each, as steps 1 and 2 of the agent's steps in "
        "SKILL.md say, without asking anyone anything. End your answer with only this JSON: "
        "[{\"file_id\": \"...\", \"meeting\": \"...\", \"items\": [{\"owner\": \"...\", "
        "\"what\": \"...\", \"due\": \"YYYY-MM-DD\"}]}], or [] when there are none.")


def check_items(items):
    """The items as the agent wrote them, or ValueError naming the one to fix."""
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        raise ValueError("items must be a list of at least one and at most 50 action items")
    out = []
    for n, item in enumerate(items):
        at = f"items[{n}]"
        if not isinstance(item, dict) or set(item) != FIELDS:
            raise ValueError(f"{at} must have exactly owner, what and due")
        owner = str(item["owner"]).strip().lower()
        if not OWNER.match(owner):
            raise ValueError(f"{at}.owner must be the person's username on the platform (or owner)")
        what = blocks.clean(item["what"], 300).replace("\n", " ")
        if not what:
            raise ValueError(f"{at}.what must say what is owed")
        try:
            due = datetime.date.fromisoformat(str(item["due"])).isoformat()
        except ValueError:
            raise ValueError(f"{at}.due must be a date, YYYY-MM-DD") from None
        out.append({"owner": owner, "what": what, "due": due, "status": "open", "asked": 0,
                    "pending": False, "next_ask": due})
    return out


def start(b, meeting, items, today, meeting_id=None):
    """Records a meeting's action items; each owner is asked from the item's due date."""
    meeting = blocks.clean(meeting, 200).replace("\n", " ") or "a meeting"
    checked = check_items(items)
    slug = re.sub(r"[^a-z0-9]+", "-", meeting.lower()).strip("-")[:40] or "meeting"
    meeting_id = meeting_id or f"{slug}-{secrets.token_hex(3)}"
    b.state_set(PREFIX + meeting_id, {"meeting": meeting, "recorded": today.isoformat(), "items": checked}, rev=0)
    return meeting_id


def due_question(rec, item):
    return (f"Is this done: {item['what']}?",
            f"From the meeting “{rec['meeting']}”, due {item['due']}. If not yet, you will be asked "
            f"again in {ASK_DAYS} days.")


def nudge(b, today):
    """Asks every owner whose item is due and has no question waiting. Each meeting is
    claimed first (its items marked as asked, written with its revision), then asked."""
    for state_key in b.state_list(PREFIX):
        meeting_id = state_key[len(PREFIX):]

        def claim(rec):
            asks = []
            if not isinstance(rec, dict):
                return None, asks
            if all(i["status"] in CLOSED for i in rec["items"]) and \
                    today > datetime.date.fromisoformat(rec["recorded"]) + datetime.timedelta(days=KEEP_DAYS):
                return None, "forget"
            for n, item in enumerate(rec["items"]):
                if item["status"] != "open" or item["pending"] or today < datetime.date.fromisoformat(item["next_ask"]):
                    continue
                item["asked"] += 1
                item["pending"] = True
                q, context = due_question(rec, item)
                asks.append((n, {"person": item["owner"], "question": q, "context": context, "choices": CHOICES,
                                 "due": (today + datetime.timedelta(days=ASK_DAYS)).isoformat(),
                                 "key": f"{meeting_id}:{n}"}))
            return (rec if asks else None), asks

        _, asks = blocks.update(b, state_key, claim)
        if asks == "forget":
            b.state_delete(state_key)
            continue
        names = {}
        for n, a in asks:
            name = send(b, state_key, n, a)
            if name:
                names[n] = name
        if names:
            def keep(rec):
                if not isinstance(rec, dict):
                    return None, None
                for n, name in names.items():
                    if n < len(rec["items"]):
                        rec["items"][n]["owner_name"] = name
                return rec, None

            blocks.update(b, state_key, keep)


def send(b, state_key, n, a):
    """Asks one owner, and answers their display name as Tapas gave it (personName). Someone
    the platform cannot ask (no such username, or too many open questions) is asked about
    through the workflow's owner instead; if that fails too, the item is no longer marked as
    asked, so a later run tries again."""
    try:
        got = b.ask_person(**a)
        return blocks.clean((got or {}).get("personName"), 100).replace("\n", " ")
    except blocks.ToolError as e:
        why = str(e)
    if a["person"] != "owner":
        try:
            b.ask_person(**{**a, "person": "owner",
                            "context": blocks.clean(f"PowerShift could not ask {a['person']}: {why}\n\n{a['context']}",
                                                    blocks.CONTEXT)})
            return None
        except blocks.ToolError as e:
            why = str(e)
    print(f"Could not ask about {state_key} item {n}: {why}")

    def unclaim(rec):
        if not isinstance(rec, dict) or n >= len(rec["items"]):
            return None, None
        rec["items"][n]["pending"] = False
        return rec, None

    blocks.update(b, state_key, unclaim)


def answer(b, key, text, status, today):
    """Records an owner's answer (status answered, declined or overdue) to a question asked."""
    m = KEY.match(key or "")
    if not m:
        print(f"No question of this workflow has the key {blocks.clean(key, 80)!r}; nothing changed.")
        return
    n = int(m.group(2))

    def change(rec):
        if not isinstance(rec, dict) or n >= len(rec.get("items", [])):
            return None, (f"No question of this workflow has the key {key!r}; nothing changed.", None)
        item = rec["items"][n]
        if item["status"] != "open" or not item["pending"]:
            return None, ("That question was already answered; nothing changed.", None)
        item["pending"] = False
        word = blocks.clean(text, 50).lower()
        if status == "answered" and word == "done":
            item["status"], item["done_on"] = "done", today.isoformat()
        elif status == "declined":
            item["status"] = "declined"
        elif item["asked"] >= MAX_ASKS:
            item["status"] = "stopped"
            return rec, ("", (f"Stopped asking {item.get('owner_name') or item['owner']} about \u201c{item['what']}\u201d "
                              f"(from \u201c{rec['meeting']}\u201d) after {MAX_ASKS} questions without a done."))
        else:
            wait = 0 if status == "overdue" else ASK_DAYS
            item["next_ask"] = (today + datetime.timedelta(days=wait)).isoformat()
        return rec, ("", None)

    _, (note, tell) = blocks.update(b, PREFIX + m.group(1), change)
    if note:
        print(note)
    if tell:
        b.tell_person("owner", blocks.clean(tell, blocks.QUESTION))


def scan(b, agent, today):
    """Asks the agent for transcripts new since the last scan, and records each one's items.
    A transcript whose items fail the checks is reported and not read again."""
    state = b.state_get(SCAN) or {}
    since = state.get("since") or (today - datetime.timedelta(days=1)).isoformat()
    seen = [f for f in state.get("seen", []) if isinstance(f, str)]
    found = agent(FIND, {"since": since, "seen": list(seen)})
    if not isinstance(found, list) or not all(isinstance(m, dict) for m in found):
        raise ValueError("the agent's answer is not a list of transcripts")
    wanted = [m for m in found if FILE_ID.match(str(m.get("file_id", "")))]

    def mark(state):
        seen = [f for f in (state or {}).get("seen", []) if isinstance(f, str)]
        new = []
        for m in wanted:
            if m["file_id"] not in seen and all(m["file_id"] != x["file_id"] for x in new):
                new.append(m)
        return {"since": today.isoformat(), "seen": (seen + [m["file_id"] for m in new])[-SEEN:]}, new

    _, new = blocks.update(b, SCAN, mark)
    for m in new:
        try:
            print(f"Recorded {start(b, m.get('meeting'), m.get('items'), today)}.")
        except ValueError as e:
            print(f"Transcript {m['file_id']}: its items were not recorded: {e}")


def run(b, agent, today):
    """A scheduled or started run: ask owners whose items are due, then look for new
    transcripts, then ask about any new item already due."""
    nudge(b, today)
    scan(b, agent, today)
    nudge(b, today)


def report(b):
    """Every meeting's items and where each stands, as Markdown."""
    lines = ["# Meeting follow-ups"]
    for state_key in b.state_list(PREFIX):
        rec = b.state_get(state_key)
        if not isinstance(rec, dict):
            continue
        lines += ["", f"## {rec['meeting']}", "", "| What | Owner | Due | State |", "|---|---|---|---|"]
        for item in rec["items"]:
            state = f"done {item['done_on']}" if item["status"] == "done" else item["status"]
            what = item["what"].replace("|", "/")
            lines.append(f"| {what} | {item.get('owner_name') or item['owner']} | {item['due']} | {state} |")
    return "\n".join(lines)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["start", "nudge", "answer", "report", "run"])
    ap.add_argument("--meeting")
    ap.add_argument("--items", help="a JSON file of action items")
    ap.add_argument("--key")
    ap.add_argument("--answer", default="")
    ap.add_argument("--status", default="answered", choices=["answered", "declined", "overdue"])
    ap.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.date.today())
    args = ap.parse_args(argv)
    b = blocks.connect()
    command = args.command
    if command is None:  # a Tapas run: an answer (the answer trigger), else the schedule or a start
        given = blocks.inputs("key", "answer", "status")
        if given["key"]:
            command, args.key, args.answer, args.status = "answer", given["key"], given["answer"], given["status"]
        else:
            command = "run"
    if command == "start":
        with open(args.items) as f:
            print(f"Recorded as {start(b, args.meeting, json.load(f), args.today)}.")
        nudge(b, args.today)
    elif command == "answer":
        answer(b, args.key, args.answer, args.status or "answered", args.today)
    elif command == "nudge":
        nudge(b, args.today)
    elif command == "run":
        run(b, lambda instructions, data: blocks.agent(instructions, data, HERE, tools="mcp"), args.today)
    text = report(b)
    (blocks.output_dir() / "follow-ups.md").write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
