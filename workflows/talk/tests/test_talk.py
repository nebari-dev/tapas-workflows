import datetime
import io
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock
import unittest.mock

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import blocks  # noqa: E402
import talk  # noqa: E402

DAY = datetime.date(2026, 12, 22)


def full(q):
    """A question as the person sees it: the question, then its context."""
    return q["question"] + "\n\n" + (q.get("context") or "")
A, B = "alice@example.com", "bob@example.com"


class FakeAgent:
    """Stands in for pi: answers each step from a table, and records what it was given."""

    def __init__(self, **answers):
        self.answers = answers
        self.calls = []

    def __call__(self, instructions, data):
        step = {talk.FRAME: "frame", talk.COMMON: "common", talk.PLAN: "plan"}[instructions]
        self.calls.append((step, data))
        answer = self.answers[step]
        if isinstance(answer, Exception):
            raise answer
        return answer


class TalkTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO())
        talk.start(self.b, A, B, "Who covers support over the holidays", DAY, talk_id="t1")

    def asked(self):
        return self.b.questions()

    def last(self, person):
        return [q for q in self.asked() if q["person"] == person][-1]

    def say(self, person, text, status="answered"):
        talk.answer(self.b, self.last(person)["key"], text, status, DAY)

    def state(self):
        return self.b.state_get("talk:t1")

    def through_views_and_heard(self):
        self.say(A, "I covered last year and I need a break.")
        self.say(B, "I have family visiting and cannot be on call.")
        self.say(A, "Bob needs to be free for his family.")
        self.say(B, "Alice needs a turn off after last year.")

    def through_steps(self):
        self.through_views_and_heard()
        self.say(A, "Ask carol to cover the first week | alice@example.com | 2026-12-23")
        self.say(B, "Write the on-call handover notes | bob@example.com | 2026-12-24")

    def test_start_asks_both_what_matters_and_says_the_other_will_read_it(self):
        self.assertEqual([q["person"] for q in self.asked()], [A, B])
        self.assertIn("Who covers support over the holidays", full(self.asked()[0]))
        self.assertIn("bob@example.com will read", full(self.asked()[0]))
        self.assertEqual(self.asked()[0]["due"], "2026-12-25")
        self.assertEqual(self.state()["stage"], "views")

    def test_each_restates_what_the_other_needs(self):
        self.say(A, "I covered last year and I need a break.")
        self.assertEqual(len(self.asked()), 2)
        self.say(B, "I have family visiting and cannot be on call.")
        self.assertEqual(self.state()["stage"], "heard")
        self.assertIn("I have family visiting", full(self.last(A)))
        self.assertIn("I covered last year", full(self.last(B)))

    def test_both_propose_next_steps_with_an_owner_and_a_date(self):
        self.through_views_and_heard()
        self.assertEqual(self.state()["stage"], "steps")
        self.assertIn("What should happen next", full(self.last(A)))
        self.say(A, "Ask carol to cover | dave@example.com | 2026-12-23")
        self.assertIn("owner must be", full(self.last(A)))
        self.say(A, "Ask carol to cover the first week | alice@example.com | 2026-12-23")
        self.say(B, "Write the on-call handover notes | BOB@example.com | 2026-12-24\nAsk carol to cover the first week | alice@example.com | 2026-12-23")
        self.assertEqual(self.state()["stage"], "agree")
        q = self.last(B)
        self.assertEqual(q["choices"], ["I agree", "Change something"])
        self.assertIn("1. Ask carol to cover the first week (alice@example.com, by 2026-12-23)", full(q))
        self.assertIn("2. Write the on-call handover notes (bob@example.com, by 2026-12-24)", full(q))
        self.assertNotIn("3.", full(q))

    def test_it_ends_when_both_accept_the_same_steps(self):
        self.through_steps()
        self.say(A, "accept")
        self.assertEqual(self.state()["stage"], "agree")
        self.say(B, "accept")
        rec = self.state()
        self.assertEqual(rec["stage"], "done")
        text = talk.summary(rec)
        self.assertIn("Both accepted these next steps", text)
        self.assertIn("| Write the on-call handover notes | bob@example.com | 2026-12-24 |", text)
        told = self.b.notices()
        self.assertEqual([n["person"] for n in told], [A, B, "owner"])
        self.assertIn("has ended. Both accepted the next steps.", told[0]["text"])
        self.assertIn("Write the on-call handover notes (bob@example.com, by 2026-12-24)", told[0]["text"])
        self.assertTrue(all("\n" not in n["text"] and len(n["text"]) <= 500 for n in told))
        self.assertFalse(any(":end:" in q["key"] for q in self.asked()))

    def test_change_starts_another_round_and_old_answers_no_longer_count(self):
        self.through_steps()
        stale = self.last(A)["key"]
        self.say(B, "change")
        self.assertEqual((self.state()["stage"], self.state()["round"]), ("steps", 2))
        self.assertIn("not accepted", full(self.last(A)))
        talk.answer(self.b, stale, "accept", "answered", DAY)
        self.assertEqual(self.state()["stage"], "steps")

    def test_after_three_rounds_without_agreement_it_ends(self):
        self.through_views_and_heard()
        for _ in range(talk.MAX_ROUNDS):
            self.say(A, "Ask carol | alice@example.com | 2026-12-23")
            self.say(B, "Ask carol | alice@example.com | 2026-12-23")
            self.say(A, "change")
        rec = self.state()
        self.assertEqual(rec["stage"], "ended")
        self.assertIn("no next steps both accepted", rec["outcome"])

    def test_a_decline_ends_it_and_an_overdue_question_is_asked_once_more(self):
        self.say(A, "", status="overdue")
        self.assertEqual(len(self.asked()), 3)
        self.assertEqual(self.state()["stage"], "views")
        self.say(A, "", status="overdue")
        self.assertEqual(self.state()["stage"], "ended")
        self.assertIn("alice@example.com did not answer", self.state()["outcome"])

    def test_declined(self):
        self.say(B, "", status="declined")
        self.assertEqual(self.state()["stage"], "ended")
        self.assertIn("bob@example.com declined", self.state()["outcome"])

    def test_forged_keys_change_nothing(self):
        before = self.state()
        for key in ["t1:views:1:2", "t2:views:1:0", "t1:agree:1:0", "x", "", "t1:views:9:0"]:
            talk.answer(self.b, key, "accept", "answered", DAY)
        self.assertEqual(self.state(), before)

    def test_start_needs_two_people_and_a_topic(self):
        for a, b, topic in [(A, A, "x"), (A, "bob!", "x"), (A, B, " ")]:
            with self.assertRaises(ValueError):
                talk.start(self.b, a, b, topic, DAY)


NAMES = {"alice": "Alice Example", "bob": "Bob Example"}


class NamesTest(unittest.TestCase):
    """People are named by their display names, never by "owner" or a username Tapas named."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO(), owner="alice", names=NAMES)

    def say(self, person, text):
        key = [q for q in self.b.questions() if q["person"] == person][-1]["key"]
        talk.answer(self.b, key, text, "answered", DAY)

    def texts(self):
        return "\n".join(full(q) for q in self.b.questions())

    def test_the_owner_and_the_other_are_named_by_their_names(self):
        talk.start(self.b, "owner", "bob", "Who covers support", DAY, talk_id="t1")
        first, second = self.b.questions()
        self.assertEqual((first["person"], second["person"]), ("bob", "owner"))
        self.assertIn("Alice Example sees this differently", full(first))
        self.assertIn("Bob Example sees this differently", full(second))
        self.say("owner", "I need a break.")
        self.say("bob", "Family visit.")
        self.assertIn("what does Bob Example need?", full(self.b.questions()[-2]))
        self.assertIn("what does Alice Example need?", full(self.b.questions()[-1]))
        self.assertEqual(self.b.state_get("talk:t1")["names"], {"owner": "Alice Example", "bob": "Bob Example"})
        for bad in ["owner sees", "owner will read", "does owner", "bob sees", "does bob", "bob will read"]:
            self.assertNotIn(bad, self.texts())

    def test_without_the_owner_the_first_name_learned_names_the_second(self):
        talk.start(self.b, "alice", "bob", "Who covers support", DAY, talk_id="t1")
        first, second = self.b.questions()
        self.assertIn("Alice Example sees this differently", full(second))
        self.say("alice", "I need a break.")
        self.say("bob", "Family visit.")
        self.assertIn("what does Bob Example need?", full(self.b.questions()[-2]))

    def test_a_step_s_owner_may_be_written_by_name_and_is_shown_by_name(self):
        talk.start(self.b, "owner", "bob", "Who covers support", DAY, talk_id="t1")
        for person, text in [("owner", "a"), ("bob", "b"), ("owner", "c"), ("bob", "d")]:
            self.say(person, text)
        self.say("owner", "Ask carol to cover | Bob Example | 2026-12-23")
        self.say("bob", "Write the notes | alice example | 2026-12-24")
        agree = full(self.b.questions()[-1])
        self.assertIn("1. Ask carol to cover (Bob Example, by 2026-12-23)", agree)
        self.assertIn("2. Write the notes (Alice Example, by 2026-12-24)", agree)
        self.say("owner", "accept")
        self.say("bob", "accept")
        text = talk.summary(self.b.state_get("talk:t1"))
        self.assertIn("Between Alice Example and Bob Example", text)
        self.assertIn("| Write the notes | Alice Example | 2026-12-24 |", text)


class ResultTest(unittest.TestCase):
    """Each run sets the one plain line people see for it, with names."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO(), owner="alice", names=NAMES)
        talk.start(self.b, "owner", "bob", "Who covers support", DAY, talk_id="t1")

    def say(self, person, text, status="answered"):
        key = [q for q in self.b.questions() if q["person"] == person][-1]["key"]
        talk.answer(self.b, key, text, status, DAY)

    def test_each_run_says_what_it_did(self):
        self.assertEqual(self.b.result(), "Asked Alice Example and Bob Example what matters to them about \u201cWho covers support\u201d.")
        self.say("owner", "I need a break.")
        self.assertEqual(self.b.result(), "Noted Alice Example's answer; waiting for Bob Example.")
        self.say("bob", "Family visit.")
        self.assertEqual(self.b.result(), "Asked Alice Example and Bob Example what the other needs.")
        self.say("owner", "c")
        self.say("bob", "d")
        self.assertEqual(self.b.result(), "Asked Alice Example and Bob Example for next steps.")
        self.say("owner", "Ask carol | Bob Example | 2026-12-23")
        self.say("bob", "Write notes | Alice Example | 2026-12-24")
        self.assertEqual(self.b.result(), "Asked Alice Example and Bob Example to agree to 2 next steps.")
        self.say("owner", "I agree")
        self.say("bob", "I agree")
        self.assertEqual(self.b.result(), "Both accepted 2 next steps.")

    def test_a_re_ask_an_end_and_an_answer_not_waited_on(self):
        for person, text in [("owner", "a"), ("bob", "b"), ("owner", "c"), ("bob", "d")]:
            self.say(person, text)
        self.say("owner", "no idea")
        self.assertEqual(self.b.result(), "Asked Alice Example again: the answer could not be used.")
        self.say("bob", "", status="declined")
        self.assertEqual(self.b.result(), "The talk ended. Bob Example declined to go on.")
        talk.answer(self.b, "t1:views:1:0", "late", "answered", DAY)
        self.assertEqual(self.b.result(), "Nothing to do: this talk is not waiting on that answer.")


class AgentStepsTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO())

    def test_the_agent_frames_the_topic_neutrally_before_anyone_is_asked(self):
        agent = FakeAgent(frame={"topic": "Who covers support over the holidays"}, common={})
        talk.start(self.b, A, B, "Bob refuses to cover support again", DAY, talk_id="t1", agent=agent)
        self.assertEqual(agent.calls[0], ("frame", {"topic": "Bob refuses to cover support again"}))
        self.assertIn("\u201cWho covers support over the holidays\u201d", full(self.b.questions()[0]))
        self.assertNotIn("refuses", full(self.b.questions()[0]))

    def test_a_framing_that_is_not_a_short_topic_starts_nothing(self):
        for bad in [{}, {"topic": ""}, {"topic": "x" * 300}, ["x"]]:
            with self.assertRaises(ValueError):
                talk.start(self.b, A, B, "Bob refuses", DAY, agent=FakeAgent(frame=bad, common={}))
        self.assertEqual(self.b.questions(), [])

    def test_before_next_steps_the_agent_says_where_they_agree_and_differ(self):
        agent = FakeAgent(frame={"topic": "Support over the holidays"},
                          common={"agree": "Both want the support queue covered.", "differ": "Who gives up their time."})
        talk.start(self.b, A, B, "Support", DAY, talk_id="t1", agent=agent)
        for person, text in [(A, "I need a break."), (B, "Family visit."), (A, "Bob needs time."), (B, "Alice needs rest.")]:
            key = [q for q in self.b.questions() if q["person"] == person][-1]["key"]
            talk.answer(self.b, key, text, "answered", DAY, agent=agent)
        step, data = agent.calls[-1]
        self.assertEqual(step, "common")
        self.assertEqual(data["views"], {A: "I need a break.", B: "Family visit."})
        q = full(self.b.questions()[-1])
        self.assertIn("Where you agree: Both want the support queue covered.", q)
        self.assertIn("Where you differ: Who gives up their time.", q)

    def test_without_the_agent_s_summary_the_talk_still_goes_on(self):
        agent = FakeAgent(frame={"topic": "Support"}, common=blocks.AgentUnavailable("no model"))
        talk.start(self.b, A, B, "Support", DAY, talk_id="t1", agent=agent)
        for person, text in [(A, "a"), (B, "b"), (A, "c"), (B, "d")]:
            key = [q for q in self.b.questions() if q["person"] == person][-1]["key"]
            talk.answer(self.b, key, text, "answered", DAY, agent=agent)
        self.assertEqual(self.b.state_get("talk:t1")["stage"], "steps")
        self.assertNotIn("Where you agree", full(self.b.questions()[-1]))


class PlainWordsTest(unittest.TestCase):
    """People propose next steps in plain words; the run's agent places them."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO(), owner="alice", names=NAMES)

    def say(self, person, text, status="answered", agent=None):
        key = [q for q in self.b.questions() if q["person"] == person][-1]["key"]
        talk.answer(self.b, key, text, status, DAY, agent=agent)

    def to_steps(self, agent):
        talk.start(self.b, "owner", "bob", "Who covers support", DAY, talk_id="t1", agent=agent)
        for person, text in [("owner", "a"), ("bob", "b"), ("owner", "c"), ("bob", "d")]:
            self.say(person, text, agent=agent)

    def test_plain_words_become_steps_both_are_asked_to_agree_to(self):
        agent = FakeAgent(frame={"topic": "Who covers support"}, common={}, plan={
            "steps": [{"what": "Ship reports behind a flag", "owner": "owner", "due": "2026-12-26"},
                      {"what": "Finish payments testing", "owner": "Bob Example", "due": "2026-12-23"}],
            "unclear": []})
        self.to_steps(agent)
        self.assertIn("What should happen next", self.b.questions()[-1]["question"])
        self.say("owner", "Ship reports this week behind a flag.", agent=agent)
        self.say("bob", "I finish payments testing by Wednesday.", agent=agent)
        step, data = agent.calls[-1]
        self.assertEqual(step, "plan")
        self.assertEqual(data["today"], "2026-12-22")
        self.assertEqual(data["people"], [{"id": "owner", "name": "Alice Example"}, {"id": "bob", "name": "Bob Example"}])
        self.assertEqual(data["proposals"], {"owner": "Ship reports this week behind a flag.",
                                             "bob": "I finish payments testing by Wednesday."})
        q = self.b.questions()[-1]
        self.assertEqual(q["choices"], ["I agree", "Change something"])
        self.assertIn("1. Ship reports behind a flag (Alice Example, by 2026-12-26)", q["context"])
        self.assertIn("2. Finish payments testing (Bob Example, by 2026-12-23)", q["context"])
        self.say("owner", "I agree", agent=agent)
        self.say("bob", "I agree", agent=agent)
        self.assertEqual(self.b.state_get("talk:t1")["stage"], "done")

    def test_what_the_agent_cannot_place_is_asked_about_once_in_plain_words(self):
        agent = FakeAgent(frame={"topic": "Who covers support"}, common={}, plan={
            "steps": [{"what": "Ship reports", "owner": "owner", "due": "2026-12-26"}],
            "unclear": [{"person": "bob", "question": "By when will you finish payments testing?"}]})
        self.to_steps(agent)
        self.say("owner", "Ship reports this week.", agent=agent)
        self.say("bob", "I finish payments testing soon.", agent=agent)
        q = self.b.questions()[-1]
        self.assertEqual((q["person"], q["question"]), ("bob", "By when will you finish payments testing?"))
        self.assertIn("I finish payments testing soon.", q["context"])
        self.say("bob", "By Wednesday.", agent=agent)
        step, data = agent.calls[-1]
        self.assertEqual(step, "plan")
        self.assertIn("By Wednesday.", data["proposals"]["bob"])
        self.assertEqual(self.b.state_get("talk:t1")["stage"], "agree")
        self.assertEqual([q["person"] for q in self.b.questions()[-2:]], ["owner", "bob"])

    def test_steps_the_agent_got_wrong_are_not_used_and_are_shown_as_not_placed(self):
        agent = FakeAgent(frame={"topic": "Who covers support"}, common={}, plan={
            "steps": [{"what": "Ship reports", "owner": "owner", "due": "2026-12-26"},
                      {"what": "Ask carol", "owner": "carol", "due": "2026-12-26"},
                      {"what": "Look back", "owner": "bob", "due": "2020-01-01"}],
            "unclear": [{"person": "mallory", "question": "Who are you?"}]})
        self.to_steps(agent)
        self.say("owner", "x", agent=agent)
        self.say("bob", "y", agent=agent)
        rec = self.b.state_get("talk:t1")
        self.assertEqual((rec["stage"], [s["what"] for s in rec["steps"]]), ("agree", ["Ship reports"]))
        self.assertIn("Not placed", self.b.questions()[-1]["context"])
        self.assertIn("Ask carol", self.b.questions()[-1]["context"])

    def test_writing_a_change_instead_of_choosing_is_that_person_s_new_proposal(self):
        agent = FakeAgent(frame={"topic": "Who covers support"}, common={}, plan={
            "steps": [{"what": "Ship reports", "owner": "owner", "due": "2026-12-26"}], "unclear": []})
        self.to_steps(agent)
        self.say("owner", "x", agent=agent)
        self.say("bob", "y", agent=agent)
        n = len(self.b.questions())
        self.say("bob", "Ship reports next month instead.", agent=agent)
        rec = self.b.state_get("talk:t1")
        self.assertEqual((rec["stage"], rec["round"]), ("steps", 2))
        self.assertEqual(rec["answers"]["steps"], {"1": "Ship reports next month instead."})
        self.assertEqual([q["person"] for q in self.b.questions()[n:]], ["owner"])


class EndNoticeTest(unittest.TestCase):
    def test_in_a_run_the_owner_s_notice_links_to_the_summary(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d).resolve()
            run = home / "jobs" / "talk" / "r1"
            with unittest.mock.patch.dict(talk.blocks.os.environ, {"HOME": str(home), "JAVO_OUTPUT_DIR": str(run)}):
                b = blocks.LocalBlocks(str(home / "state"), out=io.StringIO(), owner="alice", names=NAMES)
                talk.start(b, "owner", "bob", "Support", DAY, talk_id="t1")
                key = [q for q in b.questions() if q["person"] == "bob"][-1]["key"]
                talk.answer(b, key, "", "declined", DAY)
            told = {n["person"]: n for n in b.notices()}
            self.assertEqual(set(told), {"owner", "bob"})
            self.assertEqual(told["owner"]["link"], "/files/view?path=jobs/talk/r1/talk-t1.md")
            self.assertIsNone(told["bob"]["link"])
            self.assertIn("Bob Example declined to go on.", told["owner"]["text"])


class LimitTest(unittest.TestCase):
    """Every question counts; at the limit the talk ends and both are told."""

    def test_answers_it_cannot_use_count_and_end_the_talk(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO())
            talk.start(b, A, B, "Support", DAY, talk_id="t1")
            for person, text in [(A, "a"), (B, "b"), (A, "c"), (B, "d")]:
                key = [q for q in b.questions() if q["person"] == person][-1]["key"]
                talk.answer(b, key, text, "answered", DAY)
            for _ in range(talk.MAX_ASKS):
                if b.state_get("talk:t1")["stage"] == "ended":
                    break
                key = [q for q in b.questions() if q["person"] == A][-1]["key"]
                talk.answer(b, key, "no idea", "answered", DAY)
            rec = b.state_get("talk:t1")
            self.assertEqual(rec["stage"], "ended")
            self.assertIn(f"After {talk.MAX_ASKS} questions", rec["outcome"])
            self.assertEqual(len(b.questions()), talk.MAX_ASKS)
            told = b.notices()
            self.assertEqual([n["person"] for n in told], [A, B, "owner"])
            self.assertTrue(all("has ended" in n["text"] for n in told))


class AgentStopTest(unittest.TestCase):
    """An agent step with no answer, even when asked again, ends the run in one line."""

    def test_the_run_stops_in_one_plain_line(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        cwd = os.getcwd()
        os.chdir(d.name)
        self.addCleanup(os.chdir, cwd)

        def silent(instructions, data, folder, tools="none", wants="answer"):
            raise blocks.AgentNoAnswer(f"the run's agent gave no answer with {wants}, even when asked again")

        env = {k: v for k, v in os.environ.items() if not k.startswith(("JAVO_", "TAPAS_"))}
        env.update({})
        with mock.patch.object(talk.blocks, "agent", silent), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(talk.main(["start", "--a", "alice", "--b", "bob", "--topic", "Who covers support", "--agent"]), 1)
        self.assertEqual(pathlib.Path(".local/result.txt").read_text(), "Stopped: the run's agent gave no answer with a neutral topic, even when asked again.")


if __name__ == "__main__":
    unittest.main()
