import datetime
import io
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import blocks  # noqa: E402
import conference  # noqa: E402

WED = datetime.date(2026, 12, 23)
NAMES = {"alice": "Alice Example", "bob": "Bob Example", "carol": "Carol Example",
         "dana": "Dana Example", "erin": "Erin Example"}


def day(n):
    return WED + datetime.timedelta(days=n)


class Flow(unittest.TestCase):
    """dana asks to attend; bob is her manager, carol the division head, erin in HR."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO(), owner="alice", names=NAMES)
        self.posted = []

    def slack(self, channel, text):
        self.posted.append((channel, text))

    def start(self, today=WED, **kw):
        args = dict(conference="Example Conf 2027", start_date="2027-03-10", end_date="2027-03-12", cost="1800",
                    currency="EUR", presenting="true", justification="I am giving a talk on our search work.",
                    requester="dana", manager="bob", division_head="carol", hr="erin", hr_channel="C0HR1234")
        args.update(kw)
        return conference.request(self.b, today=today, **args)

    def last(self, person):
        return [q for q in self.b.questions() if q["person"] == person][-1]

    def say(self, person, text, status="answered", today=WED, key=None):
        conference.answer(self.b, key or self.last(person)["key"], text, status, today, slack=self.slack)

    def rec(self):
        return self.b.state_get(self.b.state_list("conf:")[0])

    def told(self, person):
        return [n["text"] for n in self.b.notices() if n["person"] == person]

    def assert_hr_not_told(self):
        self.assertEqual(self.told("erin"), [])
        self.assertEqual(self.posted, [])


class HappyPathTest(Flow):
    def test_manager_then_division_head_approve_then_hr_and_the_requester_are_told(self):
        self.start()
        self.assertEqual(self.told("dana"), ["Received: your request to attend Example Conf 2027 (2027-03-10 to "
                                             "2027-03-12). Your manager decides first."])
        q = self.last("bob")
        self.assertEqual(q["question"], "Approve Dana Example attending Example Conf 2027 (2027-03-10 to 2027-03-12) "
                                        "for 1800 EUR?")
        self.assertEqual(q["choices"], ["Approve", "Deny"])
        self.assertIn("Presenting: yes. Justification: I am giving a talk on our search work.", q["context"])
        self.assertEqual(self.b.result(), "Waiting on Bob Example (manager), 0 business days.")
        self.say("bob", "Approve")
        self.assertEqual(self.told("dana")[-1], "Bob Example (manager) approved your request to attend Example Conf "
                                                "2027. Waiting on Carol Example (division head).")
        self.assertIn("Bob Example (manager) approved it.", self.last("carol")["context"])
        self.assert_hr_not_told()
        self.say("carol", "Approve", today=day(1))
        self.assertEqual(self.told("erin"), ["Approved: Dana Example attends Example Conf 2027 (2027-03-10 to "
                                             "2027-03-12), 1800 EUR, presenting."])
        self.assertEqual(self.posted, [("C0HR1234", "Approved: Dana Example attends Example Conf 2027 (2027-03-10 to "
                                                    "2027-03-12), 1800 EUR, presenting.")])
        self.assertEqual(self.told("dana")[-1], "Approved: your request to attend Example Conf 2027 (2027-03-10 to "
                                                "2027-03-12). HR has been told.")
        self.assertEqual(self.told("owner")[-1], self.told("dana")[-1])
        self.assertEqual(self.b.result(), "Approved: Dana Example to attend Example Conf 2027. HR has been told.")
        log = self.rec()["log"]
        self.assertEqual([(e["name"], e["stage"], e["decision"], e["at"], e["stale"]) for e in log],
                         [("Bob Example", "manager", "approved", "2026-12-23", False),
                          ("Carol Example", "division head", "approved", "2026-12-24", False)])
        self.assertIn("| Carol Example | division head | approved | 2026-12-24 |  | no |", conference.record(self.rec()))

    def test_without_an_hr_channel_nothing_is_posted(self):
        self.start(hr_channel="")
        self.say("bob", "Approve")
        self.say("carol", "Approve")
        self.assertEqual(len(self.told("erin")), 1)
        self.assertEqual(self.posted, [])


class DenyTest(Flow):
    def test_a_manager_denial_asks_why_ends_it_and_never_tells_hr(self):
        self.start()
        self.say("bob", "Deny")
        q = self.last("bob")
        self.assertEqual((q["question"], q["choices"]),
                         ("Why are you denying Dana Example attending Example Conf 2027? A sentence is enough; "
                          "Dana Example will read it.", None))
        self.say("bob", "The travel budget is frozen.")
        self.assertEqual(self.rec()["stage"], "denied")
        self.assertEqual(self.told("dana")[-1], "Denied: your request to attend Example Conf 2027. Bob Example "
                                                "(manager): The travel budget is frozen.")
        self.assertEqual([q["person"] for q in self.b.questions()], ["bob", "bob"])
        self.assert_hr_not_told()

    def test_a_division_head_denial_ends_it_and_never_tells_hr(self):
        self.start()
        self.say("bob", "Approve")
        self.say("carol", "Deny")
        self.say("carol", "Not this year.")
        self.assertEqual(self.told("dana")[-1], "Denied: your request to attend Example Conf 2027. Carol Example "
                                                "(division head): Not this year.")
        self.assertEqual([e["decision"] for e in self.rec()["log"]], ["approved", "denied"])
        self.assert_hr_not_told()


class StaleTest(Flow):
    def test_an_answer_from_a_past_stage_changes_nothing_and_is_recorded_as_stale(self):
        self.start()
        first = self.last("bob")["key"]
        self.say("bob", "Approve")
        self.say("bob", "Deny", key=first)
        rec = self.rec()
        self.assertEqual(rec["stage"], "division")
        self.assertEqual(rec["log"][-1]["stale"], True)
        self.assertEqual((rec["log"][-1]["name"], rec["log"][-1]["decision"]), ("Bob Example", "Deny"))
        self.assertEqual(self.b.result(), "Recorded a stale answer from Bob Example; the request has moved on.")
        self.say("carol", "Approve")
        self.assertEqual(self.rec()["stage"], "approved")

    def test_an_unknown_key_changes_nothing(self):
        self.start()
        before = self.rec()
        conference.answer(self.b, "nope:1", "Approve", "answered", WED, slack=self.slack)
        self.assertEqual(self.rec(), before)


class ReminderTest(Flow):
    def test_after_two_business_days_the_approver_is_asked_again_once_a_day(self):
        self.start()
        conference.remind(self.b, day(1))
        self.assertEqual(len(self.b.questions()), 1)
        conference.remind(self.b, day(2))
        self.assertEqual(self.b.result(), "Reminded Bob Example (manager), 2 business days.")
        conference.remind(self.b, day(2))
        self.assertEqual(len(self.b.questions()), 2)
        self.assertEqual(self.b.result(), "Nothing to remind.")
        q = self.last("bob")
        self.assertIn("Reminder: waiting since 2026-12-23.", q["context"])
        self.say("bob", "Approve", today=day(2))
        self.assertEqual(self.rec()["stage"], "division")
        self.assert_hr_not_told()

    def test_weekends_do_not_count(self):
        self.start(today=day(2))
        conference.remind(self.b, day(5))
        self.assertEqual(len(self.b.questions()), 1)
        conference.remind(self.b, day(6))
        self.assertEqual(len(self.b.questions()), 2)

    def test_after_five_business_days_the_owner_and_the_next_approver_are_told_once(self):
        self.start()
        for n in (2, 5, 6):
            conference.remind(self.b, day(n))
        self.assertEqual(self.told("owner"), [])
        conference.remind(self.b, day(7))
        text = ("Escalated: Dana Example's request to attend Example Conf 2027 has waited 5 business days on "
                "Bob Example (manager).")
        self.assertEqual(self.told("owner"), [text])
        self.assertEqual(self.told("carol"), [text])
        conference.remind(self.b, day(8))
        self.assertEqual(len(self.told("owner")), 1)
        self.assert_hr_not_told()

    def test_escalating_at_the_last_stage_tells_only_the_owner(self):
        self.start()
        self.say("bob", "Approve")
        for n in (2, 5, 6, 7):
            conference.remind(self.b, day(n))
        self.assertEqual(len(self.told("owner")), 1)
        self.assert_hr_not_told()

    def test_every_ask_counts_and_the_limit_stops_it(self):
        self.start()
        for n in range(conference.MAX_ASKS + 2):
            if self.rec()["stage"] != "manager":
                break
            self.say("bob", "let me think")
        self.assertEqual(self.rec()["stage"], "stopped")
        self.assertEqual(len(self.b.questions()), conference.MAX_ASKS)
        self.assertIn("Stopped: your request to attend Example Conf 2027.", self.told("dana")[-1])
        self.assert_hr_not_told()


class DuplicateTest(Flow):
    def test_the_same_request_again_returns_the_existing_one(self):
        first = self.start()
        self.say("bob", "Approve")
        again = self.start(today=day(1), justification="Same, asked twice.")
        self.assertEqual(again, first)
        self.assertEqual(len(self.b.questions()), 2)
        self.assertEqual(self.b.result(), "Already requested: waiting on Carol Example (division head), 1 business day.")
        other = self.start(conference="Another Conf 2027")
        self.assertNotEqual(other, first)


class StartTest(Flow):
    def test_a_request_must_be_complete(self):
        for kw in [{"end_date": "2027-03-01"}, {"cost": "-1"}, {"hr_channel": "#general"}, {"division_head": ""},
                   {"conference": ""}, {"start_date": "soon"}]:
            with self.assertRaises(ValueError):
                self.start(**kw)
        self.assertEqual(self.b.questions(), [])


if __name__ == "__main__":
    unittest.main()
