"""A facilitated talk between two people who disagree, ending with next steps both accept.

The talk goes in four stages, each a question to both people through Tapas's ask_person:

1. views: what matters most to you here, and why?
2. heard: here is what the other wrote; in your own words, what do they need?
3. steps: propose next steps, each with an owner and a date;
4. agree: do you both accept this list? (accept or change; change starts another round)

It keeps the talk in the workflow's state and runs again on each answer (the `answer`
trigger). Two steps need judgement and go to the run's agent (pi, with SKILL.md): framing the
topic neutrally before anyone is asked, and saying where the two agree and differ before
they propose next steps. Answers are untrusted: they are cleaned and capped before the other person sees
them, and an answer to a key this talk is not waiting on changes nothing.

    pixi run talk                       # in Tapas: start or answer, from the run's inputs
    pixi run talk start --a alice@example.com --b bob@example.com --topic "Who covers support"
    pixi run talk start ... --agent     # the same, with your own pi framing the topic
    pixi run talk answer --key <key printed> --answer "..."
"""

import argparse
import datetime
import pathlib
import re
import secrets
import sys

import blocks

HERE = pathlib.Path(__file__).resolve().parent
PREFIX = "talk:"
DUE_DAYS = 3
MAX_ROUNDS = 3
MAX_STEPS = 10
STAGES = ["views", "heard", "steps", "agree"]
# A username on the platform (some platforms use email addresses), or owner.
PERSON = re.compile(r"^([^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}|[a-z0-9][a-z0-9._-]{0,63})$")
FRAME = ("Frame the topic below neutrally, as step 1 of the agent's steps in SKILL.md says, without "
         "asking anyone anything. End your answer with only this JSON: {\"topic\": \"...\"}, at most 15 words.")
COMMON = ("Two people have each said what matters to them and what the other needs (below). Without "
          "taking sides or adding proposals, say in one sentence each where they agree and where they "
          "differ. End your answer with only this JSON: {\"agree\": \"...\", \"differ\": \"...\"}.")
KEY = re.compile(r"^([a-z0-9-]{1,40}):(views|heard|steps|agree):([0-9]{1,2}):([01])$")


def start(b, person_a, person_b, topic, today, talk_id=None, agent=None):
    people = [str(p).strip().lower() for p in (person_a, person_b)]
    if not all(PERSON.match(p) for p in people) or people[0] == people[1]:
        raise ValueError("a talk is between two different people, each a username on the platform (or owner)")
    topic = blocks.clean(topic, 200).replace("\n", " ")
    if not topic:
        raise ValueError("topic must say what the two disagree about")
    if agent:
        framed = agent(FRAME, {"topic": topic})
        topic = framed.get("topic") if isinstance(framed, dict) else None
        if not isinstance(topic, str) or not 0 < len(topic) <= 200 or blocks.clean(topic, 200) != topic.strip():
            raise ValueError("the agent did not frame the topic as one short line")
        topic = topic.strip()
    talk_id = talk_id or secrets.token_hex(4)
    rec = {"topic": topic, "people": people, "stage": "views", "round": 1, "answers": {},
           "steps": [], "nudged": {}, "outcome": "", "started": today.isoformat()}
    asks = []
    ask_both(asks, talk_id, rec, today)
    b.state_set(PREFIX + talk_id, rec, rev=0)  # saved first: an answer may come back at once
    send(b, asks)
    return talk_id


def question(rec, i, error=""):
    """Person i's question at the talk's stage, and its context: the other's words, quoted."""
    other = rec["people"][1 - i]
    said = rec["answers"].get("views", {})
    if rec["stage"] == "views":
        q = f"What matters most to you about \u201c{rec['topic']}\u201d, and why?"
        context = f"{other} sees this differently. A few sentences are enough; {other} will read what you write."
    elif rec["stage"] == "heard":
        q = f"In your own words: what does {other} need?"
        context = f"{other} wrote:\n\n\u201c{said.get(str(1 - i), '')}\u201d\n\n{other} will read what you write."
    elif rec["stage"] == "steps":
        q = "Propose next steps you could both accept, one per line, as: what | owner | YYYY-MM-DD."
        common = rec.get("common")
        context = f"Where you agree: {common['agree']}\nWhere you differ: {common['differ']}\n\n" if common else ""
        context += f"The owner of each step is {rec['people'][i]} or {other}."
        if rec["steps"]:
            context += f"\n\nThe last proposal was not accepted by everyone:\n{numbered(rec['steps'])}"
        context += (f"\n\nWhat each of you said matters:\n{rec['people'][0]}: \u201c{said.get('0', '')}\u201d\n"
                    f"{rec['people'][1]}: \u201c{said.get('1', '')}\u201d")
    else:
        q = f"Do you accept these next steps on \u201c{rec['topic']}\u201d? Choose change to propose other ones."
        context = numbered(rec["steps"])
    if error:
        context = f"Please try again: {error}\n\n{context}"
    return q, blocks.clean(context, blocks.CONTEXT)


def numbered(steps):
    return "\n".join(f"{n}. {s['what']} ({s['owner']}, by {s['due']})" for n, s in enumerate(steps, 1))


def ask(asks, talk_id, rec, i, today, error=""):
    """Adds person i's question to asks: sent only once the talk's new state is saved."""
    q, context = question(rec, i, error)
    asks.append({
        "person": rec["people"][i], "question": q, "context": context,
        "choices": ["accept", "change"] if rec["stage"] == "agree" else None,
        "due": (today + datetime.timedelta(days=DUE_DAYS)).isoformat(),
        "key": f"{talk_id}:{rec['stage']}:{rec['round']}:{i}",
    })


def ask_both(asks, talk_id, rec, today):
    for i in (0, 1):
        ask(asks, talk_id, rec, i, today)


def send(b, asks):
    for a in asks:
        b.ask_person(**a)


def parse_steps(text, people, today):
    """Next steps written as `what | owner | YYYY-MM-DD`, one per line, or ValueError."""
    steps = []
    for line in [line for line in text.splitlines() if line.strip()][:MAX_STEPS]:
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 3 or not parts[0]:
            raise ValueError(f"write each step as: what | owner | YYYY-MM-DD (not \u201c{line[:80]}\u201d)")
        what, owner, due = blocks.clean(parts[0], 200), parts[1].lower(), parts[2]
        if owner not in people:
            raise ValueError(f"the owner must be {people[0]} or {people[1]} (not {owner[:80]})")
        try:
            day = datetime.date.fromisoformat(due)
        except ValueError:
            raise ValueError(f"the date must be YYYY-MM-DD (not {due[:20]})") from None
        if day < today:
            raise ValueError(f"the date {due} has passed")
        steps.append({"what": what, "owner": owner, "due": day.isoformat()})
    if not steps:
        raise ValueError("propose at least one next step")
    return steps


def answer(b, key, text, status, today, agent=None):
    """Takes one person's answer (status answered, declined or overdue) and moves the talk on.
    The talk is written with the revision it was read at, so two answers that arrive together
    never undo each other; the questions go out once it is saved."""
    m = KEY.match(key or "")
    if not m:
        print(f"This talk is not waiting on the key {blocks.clean(key, 80)!r}; nothing changed.")
        return
    talk_id, stage, rnd, i = m.group(1), m.group(2), int(m.group(3)), int(m.group(4))

    def change(rec):
        asks = []
        if not isinstance(rec, dict) or rec["stage"] != stage or rec["round"] != rnd:
            return None, ("This talk is not waiting on that key; nothing changed.", asks)
        got = rec["answers"].setdefault(stage, {})
        if str(i) in got:
            return None, ("That person already answered this question; nothing changed.", asks)
        person = rec["people"][i]
        if status == "declined":
            finish(rec, f"{person} declined to go on.")
        elif status == "overdue":
            nudge = f"{stage}:{rnd}:{i}"
            if rec["nudged"].get(nudge):
                finish(rec, f"{person} did not answer in time.")
            else:
                rec["nudged"][nudge] = True
                ask(asks, talk_id, rec, i, today)
        else:
            take(asks, talk_id, rec, i, text, today, agent)
        return rec, ("", asks)

    _, (note, asks) = blocks.update(b, PREFIX + talk_id, change)
    if note:
        print(note)
    send(b, asks)


def take(asks, talk_id, rec, i, text, today, agent=None):
    stage, got = rec["stage"], rec["answers"][rec["stage"]]
    if stage == "steps":
        try:
            got[str(i)] = parse_steps(text or "", rec["people"], today)
        except ValueError as e:
            ask(asks, talk_id, rec, i, today, error=str(e))
            return
    elif stage == "agree":
        word = blocks.clean(text, 20).lower()
        if word == "change":
            next_round(asks, talk_id, rec, today)
            return
        if word != "accept":
            ask(asks, talk_id, rec, i, today, error="choose accept or change")
            return
        got[str(i)] = word
    else:
        got[str(i)] = blocks.clean(text, 700) or "(no answer)"
    if len(got) < 2:
        return
    if stage == "agree":
        finish(rec, "Both accepted the next steps.", done=True)
        return
    if stage == "steps":
        rec["steps"] = combine(got["0"] + got["1"])
    if stage == "heard" and agent:
        rec["common"] = common_ground(rec, agent)
    rec["stage"] = STAGES[STAGES.index(stage) + 1]
    ask_both(asks, talk_id, rec, today)


def common_ground(rec, agent):
    """Where the two agree and differ, from the run's agent, or None when it has none: the
    talk goes on with their own words, which the next question quotes anyway."""
    said = {k: {rec["people"][int(i)]: v for i, v in rec["answers"].get(k, {}).items()} for k in ("views", "heard")}
    try:
        got = agent(COMMON, {"topic": rec["topic"], **said})
    except (blocks.AgentUnavailable, ValueError) as e:
        print(f"Going on without the agent's summary: {e}")
        return None
    if not isinstance(got, dict):
        return None
    common = {k: blocks.clean(got.get(k), 400).replace("\n", " ") for k in ("agree", "differ")}
    return common if all(common.values()) else None


def combine(steps):
    seen, out = set(), []
    for s in steps:
        k = (s["what"].lower(), s["owner"], s["due"])
        if k not in seen:
            seen.add(k)
            out.append(s)
    return out[:MAX_STEPS]


def next_round(asks, talk_id, rec, today):
    if rec["round"] >= MAX_ROUNDS:
        finish(rec, f"After {MAX_ROUNDS} rounds there were no next steps both accepted. Meet and talk it through.")
        return
    rec["round"] += 1
    rec["stage"] = "steps"
    rec["answers"].pop("steps", None)
    rec["answers"].pop("agree", None)
    ask_both(asks, talk_id, rec, today)


def finish(rec, outcome, done=False):
    rec["stage"] = "done" if done else "ended"
    rec["outcome"] = outcome


def summary(rec):
    a, b = rec["people"]
    said = rec["answers"].get("views", {})
    lines = [f"# Talk: {rec['topic']}", "", f"Between {a} and {b}, started {rec['started']}.", ""]
    if rec["stage"] == "done":
        lines += ["Both accepted these next steps:", "", "| What | Owner | Due |", "|---|---|---|"]
        lines += [f"| {s['what'].replace('|', '/')} | {s['owner']} | {s['due']} |" for s in rec["steps"]]
    elif rec["stage"] == "ended":
        lines.append(rec["outcome"])
    else:
        lines.append(f"Going on: stage {rec['stage']}, round {rec['round']}.")
    if said:
        lines += ["", "## What each said matters", ""]
        lines += [f"- {rec['people'][int(k)]}: {v}" for k, v in sorted(said.items())]
    return "\n".join(lines)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["start", "answer", "show"])
    ap.add_argument("--a")
    ap.add_argument("--b")
    ap.add_argument("--topic")
    ap.add_argument("--key")
    ap.add_argument("--answer", default="")
    ap.add_argument("--status", default="answered", choices=["answered", "declined", "overdue"])
    ap.add_argument("--agent", action="store_true", help="on your machine: run your own pi for the agent's steps")
    ap.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.date.today())
    args = ap.parse_args(argv)
    b = blocks.connect()
    agent = None
    if blocks.in_tapas() or args.agent:
        def agent(instructions, data):
            return blocks.agent(instructions, data, HERE)
    if args.command is None:  # a Tapas run: its trigger decides
        given = blocks.inputs("person_a", "person_b", "topic", "key", "answer", "status")
        if given["key"]:
            args.command, args.key, args.answer = "answer", given["key"], given["answer"]
            args.status = given["status"] or "answered"
        else:
            args.command, args.a, args.b, args.topic = "start", given["person_a"], given["person_b"], given["topic"]
    if args.command == "start":
        talk_id = start(b, args.a, args.b, args.topic, args.today, agent=agent)
        print(f"Started talk {talk_id}.")
    elif args.command == "answer":
        answer(b, args.key, args.answer, args.status, args.today, agent=agent)
        talk_id = (KEY.match(args.key or "") or [None, None])[1]
    else:
        talk_id = args.key
    rec = b.state_get(PREFIX + talk_id) if talk_id else None
    if isinstance(rec, dict):
        text = summary(rec)
        (blocks.output_dir() / f"talk-{talk_id}.md").write_text(text + "\n")
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
