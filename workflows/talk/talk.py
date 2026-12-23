"""A facilitated talk between two people who disagree, ending with next steps both accept.

The talk goes in four stages, each a question to both people through Tapas's ask_person:

1. views: what matters most to you here, and why?
2. heard: here is what the other wrote; in your own words, what do they need?
3. steps: what should happen next, who does it, by when? (in plain words)
4. agree: here are the next steps; I agree, or change something (another round)

It keeps the talk in the workflow's state and runs again on each answer (the `answer`
trigger). What needs judgement goes to the run's agent (pi, with SKILL.md, no tools at all):
framing the topic neutrally, saying where the two agree and differ, and turning what each
proposed in plain words into next steps with an owner and a date. Answers are untrusted:
they are cleaned and capped before anyone sees them, and an answer to a key this talk is not
waiting on changes nothing. Every question counts toward one limit; when a talk ends, for
whatever reason, both people are told in one line.

    pixi run talk                       # in Tapas: start or answer, from the run's inputs
    pixi run talk start --a alice --b bob --topic "Who covers support"
    pixi run talk start ... --agent     # the same, with your own pi for the agent's steps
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
MAX_ASKS = 16    # every question of a talk counts, re-asks included; then it ends
MAX_STEPS = 10
STAGES = ["views", "heard", "steps", "agree"]
AGREE = ["I agree", "Change something"]
YES = {"i agree", "agree", "accept", "yes"}
CHANGE = {"change something", "change"}
# A username on the platform (some platforms use email addresses), or owner.
PERSON = re.compile(r"^([^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}|[a-z0-9][a-z0-9._-]{0,63})$")
KEY = re.compile(r"^([a-z0-9-]{1,40}):(views|heard|steps|clarify|agree):([0-9]{1,2}):([01])$")
FRAME = ("Frame the topic below neutrally, as step 1 of the agent's steps in SKILL.md says, without "
         "asking anyone anything. End your answer with only this JSON: {\"topic\": \"...\"}, at most 15 words.")
COMMON = ("Two people have each said what matters to them and what the other needs (below). Without "
          "taking sides or adding proposals, say in one sentence each where they agree and where they "
          "differ. End your answer with only this JSON: {\"agree\": \"...\", \"differ\": \"...\"}.")
PLAN = ("Turn what each person proposed (below) into next steps, as step 3 of the agent's steps in "
        "SKILL.md says, without asking anyone anything. Each step has what, an owner (the id of one of "
        "the two people) and a due date (YYYY-MM-DD: resolve words such as Wednesday or next week "
        "against `today`). Add no step nobody proposed. For anything you cannot place (no clear owner "
        "or date), add one short question in plain words to `unclear`, for the person who proposed it. "
        "End your answer with only this JSON: {\"steps\": [{\"what\": \"...\", \"owner\": \"...\", "
        "\"due\": \"YYYY-MM-DD\"}], \"unclear\": [{\"person\": \"...\", \"question\": \"...\"}]}.")


def who(rec, person):
    """How the talk names a person: their display name once Tapas has given it, else as given."""
    return rec.get("names", {}).get(person) or person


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
    rec = {"topic": topic, "people": people, "stage": "views", "round": 1, "answers": {}, "steps": [],
           "unplaced": [], "nudged": {}, "asked": 0, "outcome": "", "started": today.isoformat(), "names": {}}
    if "owner" in people:
        rec["names"]["owner"] = b.owner_name()
    asks = []
    ask_both(asks, rec, today)
    b.state_set(PREFIX + talk_id, rec, rev=0)  # saved first: an answer may come back at once
    rec = send(b, talk_id, rec, asks)
    b.set_result(f"Asked {both(rec)} what matters to them about \u201c{rec['topic']}\u201d.")
    return talk_id


def both(rec):
    return " and ".join(who(rec, p) for p in rec["people"])


ASKED = {"views": "what matters to them.", "heard": "what the other needs.", "steps": "for next steps.",
         "clarify": "about what they proposed."}


def result(rec, asks, i):
    """The one line people see for a run that took person i's answer."""
    if rec["stage"] == "done":
        n = len(rec["steps"])
        return f"Both accepted {n} next step{'s' if n != 1 else ''}."
    if rec["stage"] == "ended":
        return f"The talk ended. {rec['outcome']}"
    asked = [a for a in asks if "i" in a]
    if not asked:
        return f"Noted {who(rec, rec['people'][i])}'s answer; waiting for {who(rec, rec['people'][1 - i])}."
    names = " and ".join(who(rec, rec["people"][a["i"]]) for a in sorted(asked, key=lambda a: a["i"]))
    if any(a["error"] for a in asked):
        return f"Asked {names} again: the answer could not be used."
    if rec["stage"] == "agree":
        n = len(rec["steps"])
        return f"Asked {names} to agree to {n} next step{'s' if n != 1 else ''}."
    return f"Asked {names} {ASKED[rec['stage']]}"


def question(rec, i, error=""):
    """Person i's question at the talk's stage, and its context: the other's words, quoted."""
    me, other = who(rec, rec["people"][i]), who(rec, rec["people"][1 - i])
    said = rec["answers"].get("views", {})
    if rec["stage"] == "views":
        q = f"What matters most to you about “{rec['topic']}”, and why?"
        context = f"{other} sees this differently. A few sentences are enough; {other} will read what you write."
    elif rec["stage"] == "heard":
        q = f"In your own words: what does {other} need?"
        context = f"{other} wrote:\n\n“{said.get(str(1 - i), '')}”\n\n{other} will read what you write."
    elif rec["stage"] == "steps":
        q = "What should happen next, who does it, and by when? A sentence or two is enough."
        common = rec.get("common")
        context = f"Where you agree: {common['agree']}\nWhere you differ: {common['differ']}\n\n" if common else ""
        context += f"Each step is done by you or {other}."
        if rec["steps"]:
            context += f"\n\nThe last proposal was not accepted by everyone:\n{numbered(rec)}"
        context += (f"\n\nWhat each of you said matters:\n{who(rec, rec['people'][0])}: “{said.get('0', '')}”\n"
                    f"{who(rec, rec['people'][1])}: “{said.get('1', '')}”")
    elif rec["stage"] == "clarify":
        q = rec["unclear"][str(i)]
        context = f"About what you proposed: “{rec['answers']['steps'].get(str(i), '')}”"
    else:
        q = f"Do you agree to these next steps on “{rec['topic']}”?"
        context = numbered(rec)
        if rec["unplaced"]:
            context += "\n\nNot placed (no clear owner or date): " + "; ".join(rec["unplaced"])
    if error:
        context = f"Please try again: {error}\n\n{context}"
    return q, blocks.clean(context, blocks.CONTEXT)


def notice(rec):
    """The one line that tells a person how the talk ended, and what was agreed."""
    text = f"The talk on \u201c{rec['topic']}\u201d has ended. {rec['outcome']}"
    steps = "; ".join(f"{s['what']} ({who(rec, s['owner'])}, by {s['due']})" for s in rec["steps"])
    if steps and rec["stage"] == "done":
        text += f" Agreed: {steps}."
    elif steps:
        agreed = [who(rec, rec["people"][int(k)]) for k in rec["answers"].get("agree", {})]
        text += f" The last proposal: {steps}." + (f" {' and '.join(agreed)} agreed to it." if agreed else "")
    return blocks.clean(text, blocks.QUESTION).replace("\n", " ")


def numbered(rec):
    return "\n".join(f"{n}. {s['what']} ({who(rec, s['owner'])}, by {s['due']})" for n, s in enumerate(rec["steps"], 1))


def ask(asks, rec, i, today, error=""):
    """Adds person i's question to asks, counted: written out and sent only once the talk's new
    state is saved (send), so it can name people by what Tapas answered for the questions
    before it."""
    rec["asked"] = rec.get("asked", 0) + 1
    asks.append({"i": i, "error": error, "due": (today + datetime.timedelta(days=DUE_DAYS)).isoformat()})


def ask_both(asks, rec, today):
    for i in (0, 1):
        ask(asks, rec, i, today)


def finish(asks, rec, outcome, done=False):
    """Ends the talk: both people are told how, and the owner where to read it all."""
    rec["stage"] = "done" if done else "ended"
    rec["outcome"] = outcome
    asks[:] = [{"end": p} for p in rec["people"]] + ([] if "owner" in rec["people"] else [{"end": "owner"}])


def send(b, talk_id, rec, asks):
    """Asks each question, first those whose other person Tapas has already named, and keeps
    the names Tapas answers (personName) in the talk, for every later question."""
    before = dict(rec.get("names", {}))
    rec = {**rec, "names": dict(before)}
    left = list(asks)
    while left:
        a = next((a for a in left if "end" in a or rec["people"][1 - a["i"]] in rec["names"]), left[0])
        left.remove(a)
        if "end" in a:
            person = a["end"]
            summary_file = blocks.output_dir() / f"talk-{talk_id}.md"
            got = b.tell_person(person, notice(rec), link=blocks.file_link(summary_file) if person == "owner" else None)
        else:
            person = rec["people"][a["i"]]
            q, context = question(rec, a["i"], a["error"])
            got = b.ask_person(person, q, context=context, choices=AGREE if rec["stage"] == "agree" else None,
                               due=a["due"], key=f"{talk_id}:{rec['stage']}:{rec['round']}:{a['i']}")
        name = blocks.clean((got or {}).get("personName"), 100).replace("\n", " ")
        if name:
            rec["names"][person] = name
    learned = {k: v for k, v in rec["names"].items() if before.get(k) != v}
    if learned:
        def keep(saved):
            if not isinstance(saved, dict):
                return None, None
            saved.setdefault("names", {}).update(learned)
            return saved, None

        blocks.update(b, PREFIX + talk_id, keep)
    return rec


def parse_steps(text, rec, today):
    """Next steps written as `what | owner | YYYY-MM-DD`, one per line, or ValueError: what a
    talk without an agent (on your machine, without --agent) takes."""
    people = rec["people"]
    named = {p: p for p in people} | {who(rec, p).lower(): p for p in people}
    steps = []
    for line in [line for line in text.splitlines() if line.strip()][:MAX_STEPS]:
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 3 or not parts[0]:
            raise ValueError(f"write each step as: what | owner | YYYY-MM-DD (not “{line[:80]}”)")
        steps.append(checked_step(rec, {"what": parts[0], "owner": parts[1], "due": parts[2]}, named, today))
    if not steps:
        raise ValueError("propose at least one next step")
    return steps


def checked_step(rec, step, named, today):
    """One step, checked: a what, one of the two as owner, a date not passed; else ValueError."""
    what = blocks.clean(step.get("what"), 200).replace("\n", " ")
    owner = str(step.get("owner", "")).strip().lower()
    if not what:
        raise ValueError("a step must say what is done")
    if owner not in named:
        p = rec["people"]
        raise ValueError(f"the owner must be {who(rec, p[0])} or {who(rec, p[1])} (not {owner[:80]})")
    try:
        day = datetime.date.fromisoformat(str(step.get("due", "")))
    except ValueError:
        raise ValueError(f"the date must be YYYY-MM-DD (not {str(step.get('due'))[:20]})") from None
    if day < today:
        raise ValueError(f"the date {day} has passed")
    return {"what": what, "owner": named[owner], "due": day.isoformat()}


def plan(rec, agent, today):
    """The agent's next steps from what both proposed (and any clarification), checked: steps
    it got wrong are not used, and it says what it could not place."""
    people = rec["people"]
    named = {p: p for p in people} | {who(rec, p).lower(): p for p in people}
    proposals = {p: rec["answers"]["steps"].get(str(n), "") for n, p in enumerate(people)}
    for n, p in enumerate(people):
        if str(n) in rec["answers"].get("clarify", {}):
            proposals[p] += (f"\n(Asked: {rec['unclear'][str(n)]} Answer: "
                             f"{rec['answers']['clarify'][str(n)]})")
    got = agent(PLAN, {"today": today.isoformat(), "topic": rec["topic"],
                       "people": [{"id": p, "name": who(rec, p)} for p in people], "proposals": proposals})
    if not isinstance(got, dict) or not isinstance(got.get("steps"), list):
        raise ValueError("the agent's answer has no list of steps")
    steps, unplaced = [], []
    for s in got["steps"][:MAX_STEPS]:
        try:
            steps.append(checked_step(rec, s if isinstance(s, dict) else {}, named, today))
        except ValueError as e:
            unplaced.append(blocks.clean(s.get("what") if isinstance(s, dict) else s, 200) + f" ({e})")
    unclear = {}
    for u in got.get("unclear") or []:
        person = str((u or {}).get("person", "")).strip().lower() if isinstance(u, dict) else ""
        q = blocks.clean(u.get("question"), 300).replace("\n", " ") if isinstance(u, dict) else ""
        if person in named and q:
            unclear.setdefault(str(people.index(named[person])), q)
    return combine(steps), unplaced, unclear


def answer(b, key, text, status, today, agent=None):
    """Takes one person's answer (status answered, declined or overdue) and moves the talk on.
    The talk is written with the revision it was read at, so two answers that arrive together
    never undo each other; the questions go out once it is saved."""
    m = KEY.match(key or "")
    if not m:
        print(f"This talk is not waiting on the key {blocks.clean(key, 80)!r}; nothing changed.")
        b.set_result("Nothing to do: this talk is not waiting on that answer.")
        return
    talk_id, stage, rnd, i = m.group(1), m.group(2), int(m.group(3)), int(m.group(4))

    def change(rec):
        asks = []
        if not isinstance(rec, dict) or rec["stage"] != stage or rec["round"] != rnd:
            return None, ("This talk is not waiting on that key; nothing changed.", asks)
        got = rec["answers"].setdefault(stage, {})
        if str(i) in got or (stage == "clarify" and str(i) not in rec.get("unclear", {})):
            return None, ("That person already answered this question; nothing changed.", asks)
        person = who(rec, rec["people"][i])
        if status == "declined":
            finish(asks, rec, f"{person} declined to go on.")
        elif status == "overdue":
            nudge = f"{stage}:{rnd}:{i}"
            if rec["nudged"].get(nudge):
                finish(asks, rec, f"{person} did not answer in time.")
            else:
                rec["nudged"][nudge] = True
                ask(asks, rec, i, today)
        else:
            take(asks, rec, i, text, today, agent)
        if rec["stage"] not in ("done", "ended") and rec["asked"] > MAX_ASKS:
            finish(asks, rec, f"After {MAX_ASKS} questions there were no next steps both accepted.")
        return rec, ("", asks)

    rec, (note, asks) = blocks.update(b, PREFIX + talk_id, change)
    if note:
        print(note)
        b.set_result("Nothing to do: this talk is not waiting on that answer.")
        return
    if asks:
        rec = send(b, talk_id, rec, asks)
    b.set_result(result(rec, asks, i))


def take(asks, rec, i, text, today, agent=None):
    stage, got = rec["stage"], rec["answers"][rec["stage"]]
    if stage == "steps" and not agent:
        try:
            got[str(i)] = parse_steps(text or "", rec, today)
        except ValueError as e:
            ask(asks, rec, i, today, error=str(e))
            return
    elif stage == "agree":
        word = blocks.clean(text, 200)
        if word.lower() in YES:
            got[str(i)] = "agree"
        else:
            next_round(asks, rec, today, i, None if word.lower() in CHANGE else word)
            return
    else:
        got[str(i)] = blocks.clean(text, 700) or "(no answer)"
    if stage == "clarify":
        if len(got) < len(rec["unclear"]):
            return
        rec["steps"], rec["unplaced"], _ = plan(rec, agent, today)
        to_agree(asks, rec, today)
        return
    if len(got) < 2:
        return
    if stage == "agree":
        finish(asks, rec, "Both accepted the next steps.", done=True)
    elif stage == "steps" and agent:
        rec["steps"], rec["unplaced"], rec["unclear"] = plan(rec, agent, today)
        if rec["unclear"]:
            rec["stage"] = "clarify"
            for n in sorted(rec["unclear"]):
                ask(asks, rec, int(n), today)
        else:
            to_agree(asks, rec, today)
    elif stage == "steps":
        rec["steps"], rec["unplaced"] = combine(got["0"] + got["1"]), []
        to_agree(asks, rec, today)
    else:
        if stage == "heard" and agent:
            rec["common"] = common_ground(rec, agent)
        rec["stage"] = STAGES[STAGES.index(stage) + 1]
        ask_both(asks, rec, today)


def to_agree(asks, rec, today):
    """Both are asked to agree to the steps; with no step placed, they propose again."""
    if not rec["steps"]:
        next_round(asks, rec, today)
        return
    rec["stage"] = "agree"
    ask_both(asks, rec, today)


def common_ground(rec, agent):
    """Where the two agree and differ, from the run's agent, or None when it has none: the
    talk goes on with their own words, which the next question quotes anyway."""
    said = {k: {who(rec, rec["people"][int(i)]): v for i, v in rec["answers"].get(k, {}).items()}
            for k in ("views", "heard")}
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


def next_round(asks, rec, today, by=None, proposal=None):
    """Another round of next steps. A person who wrote their own change instead of choosing
    has proposed already and is not asked again."""
    if rec["round"] >= MAX_ROUNDS:
        finish(asks, rec, f"After {MAX_ROUNDS} rounds there were no next steps both accepted.")
        return
    rec["round"] += 1
    rec["stage"] = "steps"
    for k in ("steps", "clarify", "agree"):
        rec["answers"].pop(k, None)
    rec["unclear"] = {}
    if proposal and by is not None:
        rec["answers"]["steps"] = {str(by): proposal}
    for n in (0, 1):
        if str(n) not in rec["answers"].get("steps", {}):
            ask(asks, rec, n, today)


def summary(rec):
    a, b = (who(rec, p) for p in rec["people"])
    said = rec["answers"].get("views", {})
    lines = [f"# Talk: {rec['topic']}", "", f"Between {a} and {b}, started {rec['started']}.", ""]
    if rec["stage"] == "done":
        lines += ["Both accepted these next steps:", "", "| What | Owner | Due |", "|---|---|---|"]
        lines += [f"| {s['what'].replace('|', '/')} | {who(rec, s['owner'])} | {s['due']} |" for s in rec["steps"]]
    elif rec["stage"] == "ended":
        lines.append(rec["outcome"])
        if rec["steps"]:
            lines += ["", "The last proposal:", "", numbered(rec)]
    else:
        lines.append(f"Going on: stage {rec['stage']}, round {rec['round']}.")
    if said:
        lines += ["", "## What each said matters", ""]
        lines += [f"- {who(rec, rec['people'][int(k)])}: {v}" for k, v in sorted(said.items())]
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
        wants = {FRAME: "a neutral topic", COMMON: "where the two agree and differ", PLAN: "the next steps"}

        def agent(instructions, data):
            return blocks.agent(instructions, data, HERE, wants=wants.get(instructions, "answer"))
    if args.command is None:  # a Tapas run: its trigger decides
        given = blocks.inputs("person_a", "person_b", "topic", "key", "answer", "status")
        if given["key"]:
            args.command, args.key, args.answer = "answer", given["key"], given["answer"]
            args.status = given["status"] or "answered"
        else:
            args.command, args.a, args.b, args.topic = "start", given["person_a"], given["person_b"], given["topic"]
    if args.command == "start":
        try:
            talk_id = start(b, args.a, args.b, args.topic, args.today, agent=agent)
        except blocks.AgentUnavailable as e:
            return blocks.stop(b, e)
        except ValueError as e:
            return blocks.refuse(b, e)
        print(f"Started talk {talk_id}.")
    elif args.command == "answer":
        try:
            answer(b, args.key, args.answer, args.status, args.today, agent=agent)
        except blocks.AgentUnavailable as e:
            return blocks.stop(b, e)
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
