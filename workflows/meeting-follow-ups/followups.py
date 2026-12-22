"""After a meeting: record who owes what by when, then ask each owner "is it done?" until it is.

The agent reads the transcript and writes the action items (SKILL.md); this script keeps
them in the workflow's state and does the asking, with Tapas's building blocks:
ask_person, state_* and the `answer` trigger. Answers are untrusted: only "done" closes an
item, and keys that name no question this workflow asked change nothing.

    pixi run follow-ups                      # in Tapas: start, answer or nudge, from the run's inputs
    pixi run follow-ups start --meeting "Weekly sync" --items examples/items.json
    pixi run follow-ups nudge                # ask the owners whose items are due
    pixi run follow-ups answer --key weekly-sync-ab12cd:0 --answer done
    pixi run follow-ups report
"""

import argparse
import datetime
import json
import re
import secrets
import sys

import blocks

PREFIX = "meeting:"
ASK_DAYS = 2      # days an owner has to answer, and days between "not yet" and asking again
MAX_ASKS = 10     # then stop asking and leave the item for a person to chase
CHOICES = ["done", "not yet"]
FIELDS = {"owner", "what", "due"}
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}$")
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
KEY = re.compile(r"^([a-z0-9-]{1,60}):([0-9]{1,3})$")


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
        if not (EMAIL.match(owner) or USERNAME.match(owner)):
            raise ValueError(f"{at}.owner must be the person's email or username (or owner)")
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
    b.state_set(PREFIX + meeting_id, {"meeting": meeting, "recorded": today.isoformat(), "items": checked})
    return meeting_id


def nudge(b, today):
    """Asks every owner whose item is due and has no question waiting."""
    for state_key in b.state_list(PREFIX):
        rec = b.state_get(state_key)
        if not isinstance(rec, dict):
            continue
        changed = False
        for n, item in enumerate(rec.get("items", [])):
            if item["status"] != "open" or item["pending"] or today < datetime.date.fromisoformat(item["next_ask"]):
                continue
            b.ask_person(
                item["owner"],
                f"From the meeting “{rec['meeting']}”: {item['what']} (due {item['due']}). Is it done?",
                choices=CHOICES,
                due=(today + datetime.timedelta(days=ASK_DAYS)).isoformat(),
                key=f"{state_key[len(PREFIX):]}:{n}",
            )
            item["asked"] += 1
            item["pending"] = True
            changed = True
        if changed:
            b.state_set(state_key, rec)


def answer(b, key, text, status, today):
    """Records an owner's answer (status answered, declined or overdue) to a question asked."""
    m = KEY.match(key or "")
    rec = b.state_get(PREFIX + m.group(1)) if m else None
    if not isinstance(rec, dict) or int(m.group(2)) >= len(rec.get("items", [])):
        print(f"No question of this workflow has the key {blocks.clean(key, 80)!r}; nothing changed.")
        return
    item = rec["items"][int(m.group(2))]
    if item["status"] != "open" or not item["pending"]:
        print("That question was already answered; nothing changed.")
        return
    item["pending"] = False
    word = blocks.clean(text, 50).lower()
    if status == "answered" and word == "done":
        item["status"], item["done_on"] = "done", today.isoformat()
    elif status == "declined":
        item["status"] = "declined"
    elif item["asked"] >= MAX_ASKS:
        item["status"] = "stopped"
    else:
        wait = 0 if status == "overdue" else ASK_DAYS
        item["next_ask"] = (today + datetime.timedelta(days=wait)).isoformat()
    b.state_set(PREFIX + m.group(1), rec)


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
            lines.append(f"| {what} | {item['owner']} | {item['due']} | {state} |")
    return "\n".join(lines)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["start", "nudge", "answer", "report"])
    ap.add_argument("--meeting")
    ap.add_argument("--items", help="a JSON file of action items")
    ap.add_argument("--key")
    ap.add_argument("--answer", default="")
    ap.add_argument("--status", default="answered", choices=["answered", "declined", "overdue"])
    ap.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.date.today())
    args = ap.parse_args(argv)
    mcp, b = blocks.connect()
    try:
        command = args.command
        if command is None:  # a Tapas run: its trigger decides
            given = blocks.inputs("meeting", "items", "key", "answer", "status")
            if given["key"]:
                command, args.key, args.answer, args.status = "answer", given["key"], given["answer"], given["status"]
            elif given["items"]:
                command, args.meeting = "start", given["meeting"]
                items = json.loads(given["items"])
            else:
                command = "nudge"
        elif command == "start":
            with open(args.items) as f:
                items = json.load(f)
        if command == "start":
            print(f"Recorded as {start(b, args.meeting, items, args.today)}.")
            nudge(b, args.today)
        elif command == "answer":
            answer(b, args.key, args.answer, args.status or "answered", args.today)
        elif command == "nudge":
            nudge(b, args.today)
        text = report(b)
        (blocks.output_dir() / "follow-ups.md").write_text(text + "\n")
        print(text)
    finally:
        if mcp:
            mcp.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
