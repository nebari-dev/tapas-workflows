import datetime
import io
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import blocks  # noqa: E402
import signoff  # noqa: E402

DAY = datetime.date(2026, 12, 23)
NAMES = {"alice": "Alice Example", "bob": "Bob Example", "carol": "Carol Example", "dana": "Dana Example"}


class Flow(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO(), owner="dana", names=NAMES)
        signoff.start(self.b, "v2.0", "alice, bob,carol", 3, "Fixes the login bug.", DAY, release_id="r1")

    def say(self, person, text, status="answered"):
        key = [q for q in self.b.questions() if q["person"] == person][-1]["key"]
        signoff.answer(self.b, key, text, status, DAY)

    def rec(self):
        return self.b.state_get("release:r1")

    def told(self):
        return [(n["person"], n["text"]) for n in self.b.notices()]


class ParallelTest(Flow):
    def test_everyone_is_asked_at_once_with_one_due_date(self):
        qs = self.b.questions()
        self.assertEqual([q["person"] for q in qs], ["alice", "bob", "carol"])
        self.assertEqual({(q["question"], q["due"]) for q in qs}, {("Can v2.0 ship?", "2026-12-26")})
        self.assertEqual(qs[0]["choices"], ["Approve", "Decline"])
        self.assertIn("Fixes the login bug.", qs[0]["context"])
        self.assertIn("Everyone asked must approve by 2026-12-26", qs[0]["context"])
        self.assertEqual(self.b.result(),
                         "Asked Alice Example, Bob Example and Carol Example to sign off v2.0 by 2026-12-26.")

    def test_when_all_approve_the_owner_is_told(self):
        self.say("alice", "Approve")
        self.say("carol", "Approve")
        self.assertEqual(self.b.result(), "2 of 3 signed off v2.0; waiting on Bob Example.")
        self.assertEqual(self.told(), [])
        self.say("bob", "approve")
        self.assertEqual(self.rec()["stage"], "approved")
        self.assertEqual(self.told(), [("owner", "v2.0 can ship: Alice Example, Bob Example and Carol Example approved.")])
        self.assertEqual(self.b.result(), "v2.0 can ship: Alice Example, Bob Example and Carol Example approved.")


class OutageTest(Flow):
    def test_an_approval_survives_the_platform_restarting(self):
        key = [q for q in self.b.questions() if q["person"] == "alice"][-1]["key"]
        self.b.outages = ["HTTP 502", "HTTP 503"]
        self.b.log = io.StringIO()
        signoff.answer(self.b, key, "Approve", "answered", DAY)
        self.assertEqual(self.rec()["approved"], [0])
        self.assertEqual(len(self.b.log.getvalue().splitlines()), 2)


class StopTest(Flow):
    def test_one_decline_stops_it_and_tells_everyone(self):
        self.say("alice", "Approve")
        self.say("bob", "Decline")
        self.assertEqual(self.rec()["stage"], "stopped")
        text = "v2.0 will not ship: Bob Example declined. No need to answer its sign-off question any more."
        self.assertEqual(self.told(), [("alice", text), ("bob", text), ("carol", text), ("owner", text)])
        n = len(self.b.notices())
        self.say("carol", "Approve")
        self.assertEqual(len(self.b.notices()), n)
        self.assertEqual(self.b.result(), "Nothing to do: v2.0's sign-off has ended.")

    def test_an_overdue_sign_off_stops_it(self):
        self.say("carol", "", status="overdue")
        self.assertIn("v2.0 will not ship: Carol Example did not sign off by 2026-12-26.", self.told()[0][1])

    def test_declining_the_question_stops_it(self):
        self.say("alice", "", status="declined")
        self.assertIn("v2.0 will not ship: Alice Example declined to answer.", self.told()[0][1])

    def test_words_of_their_own_are_asked_again_and_count(self):
        self.say("alice", "looks fine to me")
        q = self.b.questions()[-1]
        self.assertEqual((q["person"], q["context"].split("\n")[0]), ("alice", "Please choose Approve or Decline."))
        self.assertEqual(self.rec()["asked"], 4)
        old = self.b.questions()[0]["key"]
        signoff.answer(self.b, old, "Approve", "answered", DAY)
        self.assertEqual(self.rec()["approved"], [])


class LimitTest(unittest.TestCase):
    def test_every_ask_counts_and_the_limit_stops_it(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO(), owner="dana", names=NAMES)
            signoff.start(b, "v2.0", "alice,bob", 3, "", DAY, release_id="r1")
            for _ in range(signoff.MAX_ASKS):
                if b.state_get("release:r1")["stage"] != "open":
                    break
                key = [q for q in b.questions() if q["person"] == "alice"][-1]["key"]
                signoff.answer(b, key, "hmm", "answered", DAY)
            self.assertEqual(b.state_get("release:r1")["stage"], "stopped")
            self.assertEqual(len(b.questions()), signoff.MAX_ASKS)
            self.assertIn("no clear answer", b.notices()[0]["text"])


class StartTest(unittest.TestCase):
    def test_two_to_ten_different_people(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO())
            for people in ["alice", "alice,alice", ",".join(f"p{n}" for n in range(11)), "alice,bob!"]:
                with self.assertRaises(ValueError):
                    signoff.start(b, "v2.0", people, 3, "", DAY)
            with self.assertRaises(ValueError):
                signoff.start(b, "", "alice,bob", 3, "", DAY)
            self.assertEqual(b.questions(), [])


if __name__ == "__main__":
    unittest.main()
