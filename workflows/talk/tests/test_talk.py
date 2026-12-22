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
A, B = "alice@example.com", "bob@example.com"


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
        self.assertIn("Who covers support over the holidays", self.asked()[0]["question"])
        self.assertIn("bob@example.com will read", self.asked()[0]["question"])
        self.assertEqual(self.asked()[0]["due"], "2026-12-25")
        self.assertEqual(self.state()["stage"], "views")

    def test_each_restates_what_the_other_needs(self):
        self.say(A, "I covered last year and I need a break.")
        self.assertEqual(len(self.asked()), 2)
        self.say(B, "I have family visiting and cannot be on call.")
        self.assertEqual(self.state()["stage"], "heard")
        self.assertIn("I have family visiting", self.last(A)["question"])
        self.assertIn("I covered last year", self.last(B)["question"])

    def test_both_propose_next_steps_with_an_owner_and_a_date(self):
        self.through_views_and_heard()
        self.assertEqual(self.state()["stage"], "steps")
        self.assertIn("what | owner | YYYY-MM-DD", self.last(A)["question"])
        self.say(A, "Ask carol to cover | dave@example.com | 2026-12-23")
        self.assertIn("owner must be", self.last(A)["question"])
        self.say(A, "Ask carol to cover the first week | alice@example.com | 2026-12-23")
        self.say(B, "Write the on-call handover notes | BOB@example.com | 2026-12-24\nAsk carol to cover the first week | alice@example.com | 2026-12-23")
        self.assertEqual(self.state()["stage"], "agree")
        q = self.last(B)
        self.assertEqual(q["choices"], ["accept", "change"])
        self.assertIn("1. Ask carol to cover the first week (alice@example.com, by 2026-12-23)", q["question"])
        self.assertIn("2. Write the on-call handover notes (bob@example.com, by 2026-12-24)", q["question"])
        self.assertNotIn("3.", q["question"])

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
        self.assertIn("not accepted", self.last(A)["question"])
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


if __name__ == "__main__":
    unittest.main()
