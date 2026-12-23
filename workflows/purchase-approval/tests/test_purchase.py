import datetime
import io
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import blocks  # noqa: E402
import purchase  # noqa: E402

DAY = datetime.date(2026, 12, 23)
NAMES = {"alice": "Alice Example", "bob": "Bob Example", "carol": "Carol Example", "dana": "Dana Example"}


class Flow(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO(), owner="alice", names=NAMES)

    def start(self, amount="200", requester="", threshold="1000", finance="carol"):
        return purchase.start(self.b, "A standing desk", amount, "eur", "My back hurts by noon.", requester,
                              "bob", finance, threshold, DAY, request_id="p1")

    def say(self, text, status="answered"):
        purchase.answer(self.b, self.b.questions()[-1]["key"], text, status, DAY)

    def rec(self):
        return self.b.state_get("purchase:p1")


class HappyPathTest(Flow):
    def test_under_the_threshold_the_manager_alone_approves(self):
        self.start()
        q = self.b.questions()[0]
        self.assertEqual((q["person"], q["question"], q["choices"], q["due"]),
                         ("bob", "Approve buying A standing desk for 200 EUR?", ["Approve", "Decline"], "2026-12-26"))
        self.assertEqual(q["context"], "Requested by Alice Example. Reason: My back hurts by noon.")
        self.assertEqual(self.b.result(), "Asked Bob Example to approve A standing desk for 200 EUR.")
        self.say("Approve")
        self.assertEqual(self.rec()["stage"], "approved")
        self.assertEqual(len(self.b.questions()), 1)
        told = self.b.notices()
        self.assertEqual([n["person"] for n in told], ["owner"])
        self.assertEqual(told[0]["text"], "Approved: A standing desk for 200 EUR. Bob Example approved.")
        self.assertEqual(self.b.result(), "Approved: A standing desk for 200 EUR. Bob Example approved.")
        self.assertEqual([(d["name"], d["decision"]) for d in self.rec()["decisions"]], [("Bob Example", "approved")])

    def test_over_the_threshold_finance_approves_too_and_the_requester_is_told(self):
        self.start(amount="1250.5", requester="dana")
        self.assertIn("Requested by dana.", self.b.questions()[0]["context"])
        self.say("approve")
        q = self.b.questions()[-1]
        self.assertEqual((q["person"], q["question"]), ("carol", "Approve buying A standing desk for 1250.50 EUR?"))
        self.assertIn("Bob Example approved it.", q["context"])
        self.assertEqual(self.b.result(), "Bob Example approved; asked Carol Example to approve.")
        self.say("Approve")
        told = self.b.notices()
        self.assertEqual([n["person"] for n in told], ["dana", "owner"])
        self.assertEqual(told[0]["text"],
                         "Approved: A standing desk for 1250.50 EUR. Bob Example and Carol Example approved.")

    def test_the_decision_record_says_who_decided_what_and_when(self):
        self.start()
        self.say("Approve")
        text = purchase.record(self.rec())
        self.assertIn("# Purchase request: A standing desk, 200 EUR", text)
        self.assertIn("Requested by Alice Example on 2026-12-23. Reason: My back hurts by noon.", text)
        self.assertIn("| Manager | Bob Example | approved | 2026-12-23 |  |", text)
        self.assertIn("Outcome: approved.", text)


class DeclineTest(Flow):
    def test_a_decline_asks_why_in_plain_words_and_tells_the_requester(self):
        self.start(requester="dana")
        self.say("Decline")
        q = self.b.questions()[-1]
        self.assertEqual((q["person"], q["choices"]), ("bob", None))
        self.assertEqual(q["question"], "Why are you declining A standing desk for 200 EUR? dana will read it.")
        self.say("Over budget this quarter.")
        self.assertEqual(self.rec()["stage"], "declined")
        told = self.b.notices()
        self.assertEqual([n["person"] for n in told], ["dana", "owner"])
        self.assertEqual(told[0]["text"],
                         "Declined: A standing desk for 200 EUR. Bob Example: Over budget this quarter.")
        self.assertIn("| Manager | Bob Example | declined | 2026-12-23 | Over budget this quarter. |",
                      purchase.record(self.rec()))

    def test_a_decline_stands_when_its_reason_never_comes(self):
        self.start()
        self.say("Decline")
        self.say("", status="overdue")
        self.assertEqual(self.rec()["stage"], "declined")
        self.assertEqual(self.b.notices()[0]["text"], "Declined: A standing desk for 200 EUR. Bob Example: (no reason given)")

    def test_words_of_their_own_are_asked_again_and_count_toward_the_limit(self):
        self.start()
        for _ in range(purchase.MAX_ASKS):
            if self.rec()["stage"] != "manager":
                break
            self.say("maybe next month?")
        self.assertEqual(self.b.questions()[1]["context"].split("\n")[0], "Please choose Approve or Decline.")
        self.assertEqual(len(self.b.questions()), purchase.MAX_ASKS)
        self.assertEqual(self.rec()["stage"], "stopped")
        self.assertIn("Stopped: A standing desk for 200 EUR.", self.b.notices()[0]["text"])


class NoAnswerTest(Flow):
    def test_an_overdue_step_ends_it_and_tells_the_requester(self):
        self.start(requester="dana")
        self.say("", status="overdue")
        self.assertEqual(self.rec()["stage"], "stopped")
        self.assertEqual(self.b.notices()[0]["text"],
                         "Stopped: A standing desk for 200 EUR. Bob Example did not answer by 2026-12-26.")
        self.assertEqual(self.b.result(), self.b.notices()[0]["text"])

    def test_declining_the_question_ends_it(self):
        self.start()
        self.say("", status="declined")
        self.assertEqual(self.b.notices()[0]["text"],
                         "Stopped: A standing desk for 200 EUR. Bob Example declined to answer.")

    def test_answers_it_is_not_waiting_on_change_nothing(self):
        self.start()
        stale = self.b.questions()[0]["key"]
        self.say("Approve")
        before = self.rec()
        for key in [stale, "p1:9", "nope", ""]:
            purchase.answer(self.b, key, "Decline", "answered", DAY)
        self.assertEqual(self.rec(), before)
        self.assertEqual(self.b.result(), "Nothing to do: this request is not waiting on that answer.")


class StartTest(Flow):
    def test_a_request_must_be_complete(self):
        for kwargs in [{"amount": "-5"}, {"amount": "lots"}, {"amount": "5000", "finance": ""}]:
            with self.assertRaises(ValueError):
                self.start(**kwargs)
        with self.assertRaises(ValueError):
            purchase.start(self.b, "Desk", "200", "euros", "r", "", "bob", "", "1000", DAY)
        with self.assertRaises(ValueError):
            purchase.start(self.b, "Desk", "200", "EUR", "r", "", "", "", "1000", DAY)
        self.assertEqual(self.b.questions(), [])


if __name__ == "__main__":
    unittest.main()
