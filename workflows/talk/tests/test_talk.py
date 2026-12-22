import datetime
import io
import pathlib
import sys
import tempfile
import unittest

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
        step = "frame" if "topic" in instructions.split(".")[0].lower() else "common"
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
        self.assertIn("what | owner | YYYY-MM-DD", full(self.last(A)))
        self.say(A, "Ask carol to cover | dave@example.com | 2026-12-23")
        self.assertIn("owner must be", full(self.last(A)))
        self.say(A, "Ask carol to cover the first week | alice@example.com | 2026-12-23")
        self.say(B, "Write the on-call handover notes | BOB@example.com | 2026-12-24\nAsk carol to cover the first week | alice@example.com | 2026-12-23")
        self.assertEqual(self.state()["stage"], "agree")
        q = self.last(B)
        self.assertEqual(q["choices"], ["accept", "change"])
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
        n = len(self.asked())
        self.say(B, "accept")
        self.assertEqual(len(self.asked()), n)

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


if __name__ == "__main__":
    unittest.main()
