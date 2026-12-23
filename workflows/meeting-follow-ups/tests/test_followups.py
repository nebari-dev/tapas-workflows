import datetime
import io
import json
import os
from unittest import mock
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import blocks  # noqa: E402
import followups  # noqa: E402

DAY = datetime.date(2026, 12, 22)
ITEMS = json.loads((HERE / "examples" / "items.json").read_text())


def days(n):
    return DAY + datetime.timedelta(days=n)


class FollowUpsTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO())

    def start(self):
        return followups.start(self.b, "Weekly sync", ITEMS, DAY, meeting_id="weekly-sync-1")

    def test_start_records_who_owes_what_by_when_and_asks_nobody_before_the_due_date(self):
        self.start()
        rec = self.b.state_get("meeting:weekly-sync-1")
        self.assertEqual(rec["meeting"], "Weekly sync")
        self.assertEqual([(i["owner"], i["due"], i["status"]) for i in rec["items"]],
                         [("bob@example.com", "2026-12-23", "open"), ("carol@example.com", "2026-12-28", "open")])
        self.assertEqual(self.b.questions(), [])

    def test_on_the_due_date_the_owner_is_asked_once(self):
        self.start()
        followups.nudge(self.b, days(1))
        followups.nudge(self.b, days(1))
        q = self.b.questions()
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["person"], "bob@example.com")
        self.assertEqual(q[0]["choices"], ["done", "not yet"])
        self.assertEqual(q[0]["key"], "weekly-sync-1:0")
        self.assertEqual(q[0]["due"], "2026-12-25")
        self.assertEqual(q[0]["question"], "Is this done: Send the draft budget to alice?")
        self.assertIn("Weekly sync", q[0]["context"])

    def test_done_closes_the_item(self):
        self.start()
        followups.nudge(self.b, days(1))
        followups.answer(self.b, "weekly-sync-1:0", "done", "answered", days(1))
        followups.nudge(self.b, days(9))
        item = self.b.state_get("meeting:weekly-sync-1")["items"][0]
        self.assertEqual((item["status"], item["done_on"]), ("done", "2026-12-23"))
        self.assertEqual([q["person"] for q in self.b.questions()], ["bob@example.com", "carol@example.com"])

    def test_not_yet_asks_again_after_a_few_days_until_done(self):
        self.start()
        followups.nudge(self.b, days(1))
        followups.answer(self.b, "weekly-sync-1:0", "not yet", "answered", days(1))
        followups.nudge(self.b, days(2))
        self.assertEqual(len(self.b.questions()), 1)
        followups.nudge(self.b, days(3))
        self.assertEqual([q["key"] for q in self.b.questions()], ["weekly-sync-1:0", "weekly-sync-1:0"])

    def test_an_overdue_question_is_asked_again_and_a_declined_one_stops(self):
        self.start()
        followups.nudge(self.b, days(1))
        followups.answer(self.b, "weekly-sync-1:0", "", "overdue", days(3))
        followups.nudge(self.b, days(3))
        self.assertEqual(len(self.b.questions()), 2)
        followups.answer(self.b, "weekly-sync-1:0", "", "declined", days(4))
        followups.nudge(self.b, days(9))
        self.assertEqual(self.b.state_get("meeting:weekly-sync-1")["items"][0]["status"], "declined")
        self.assertEqual([q["person"] for q in self.b.questions()].count("bob@example.com"), 2)

    def test_asking_stops_after_the_limit(self):
        self.start()
        for n in range(1, 40, 2):
            followups.nudge(self.b, days(n))
            followups.answer(self.b, "weekly-sync-1:0", "not yet", "answered", days(n))
        item = self.b.state_get("meeting:weekly-sync-1")["items"][0]
        self.assertEqual((item["status"], item["asked"]), ("stopped", followups.MAX_ASKS))
        self.assertEqual(self.b.notices(), [{"person": "owner", "link": None, "text":
                         f"Stopped asking bob@example.com about \u201cSend the draft budget to alice\u201d "
                         f"(from \u201cWeekly sync\u201d) after {followups.MAX_ASKS} questions without a done."}])

    def test_unknown_or_forged_keys_change_nothing(self):
        self.start()
        before = self.b.state_get("meeting:weekly-sync-1")
        for key in ["nope:0", "weekly-sync-1:9", "weekly-sync-1:x", "../x:0", ""]:
            followups.answer(self.b, key, "done", "answered", DAY)
        self.assertEqual(self.b.state_get("meeting:weekly-sync-1"), before)

    def test_an_answer_to_a_question_not_asked_changes_nothing(self):
        self.start()
        followups.answer(self.b, "weekly-sync-1:0", "done", "answered", DAY)
        self.assertEqual(self.b.state_get("meeting:weekly-sync-1")["items"][0]["status"], "open")

    def test_bad_items_are_refused_with_what_to_fix(self):
        bad = [
            ([], "at least one"),
            ([{"owner": "bob@example.com", "what": "", "due": "2026-12-23"}], r"items\[0\].what"),
            ([{"owner": "not an owner!", "what": "x", "due": "2026-12-23"}], r"items\[0\].owner"),
            ([{"owner": "bob@example.com", "what": "x", "due": "tomorrow"}], r"items\[0\].due"),
            ([{"owner": "bob@example.com", "what": "x", "due": "2026-12-23", "extra": 1}], r"items\[0\]"),
        ]
        for items, msg in bad:
            with self.assertRaisesRegex(ValueError, msg):
                followups.start(self.b, "M", items, DAY)

    def test_the_report_lists_every_item_with_its_state(self):
        self.start()
        followups.nudge(self.b, days(1))
        followups.answer(self.b, "weekly-sync-1:0", "done", "answered", days(1))
        text = followups.report(self.b)
        self.assertIn("## Weekly sync", text)
        self.assertIn("| Send the draft budget to alice | bob@example.com | 2026-12-23 | done 2026-12-23 |", text)
        self.assertIn("| Book the room for the offsite | carol@example.com | 2026-12-28 | open |", text)


class Refusing(blocks.LocalBlocks):
    """Local blocks where Tapas cannot ask some people (an unknown username, too many open questions)."""

    refuse = set()

    def ask_person(self, person, question, **kw):
        if person in self.refuse:
            raise blocks.ToolError(f"POST /api/run/questions: HTTP 422: cannot ask {person}")
        return super().ask_person(person, question, **kw)


class AskingTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = Refusing(d.name, out=io.StringIO())
        followups.start(self.b, "Weekly sync", ITEMS, DAY, meeting_id="w1")

    def test_someone_the_platform_cannot_ask_is_asked_about_through_the_owner(self):
        self.b.refuse = {"bob@example.com"}
        followups.nudge(self.b, days(1))
        q = self.b.questions()[0]
        self.assertEqual((q["person"], q["key"]), ("owner", "w1:0"))
        self.assertIn("could not ask bob@example.com", q["context"])

    def test_when_nobody_can_be_asked_a_later_run_tries_again(self):
        self.b.refuse = {"bob@example.com", "owner"}
        followups.nudge(self.b, days(1))
        self.assertFalse(self.b.state_get("meeting:w1")["items"][0]["pending"])
        self.b.refuse = set()
        followups.nudge(self.b, days(2))
        self.assertEqual(self.b.questions()[0]["person"], "bob@example.com")

    def test_a_meeting_with_every_item_closed_is_forgotten_after_a_while(self):
        followups.nudge(self.b, days(6))
        for n in (0, 1):
            followups.answer(self.b, f"w1:{n}", "done", "answered", days(6))
        followups.nudge(self.b, days(followups.KEEP_DAYS))
        self.assertEqual(self.b.state_list(followups.PREFIX), ["meeting:w1"])
        followups.nudge(self.b, days(followups.KEEP_DAYS + 1))
        self.assertEqual(self.b.state_list(followups.PREFIX), [])


class NamesTest(unittest.TestCase):
    def test_the_report_names_owners_by_the_names_tapas_gives(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO(), names={"bob@example.com": "Bob Example"})
            followups.start(b, "Weekly sync", ITEMS, DAY, meeting_id="w1")
            followups.nudge(b, days(1))
            self.assertEqual(b.state_get("meeting:w1")["items"][0]["owner_name"], "Bob Example")
            self.assertIn("| Send the draft budget to alice | Bob Example | 2026-12-23 | open |", followups.report(b))
            self.assertIn("| Book the room for the offsite | carol@example.com |", followups.report(b))


class ResultTest(unittest.TestCase):
    """Each run sets the one plain line people see for it, with names."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO(), names={"bob@example.com": "Bob Example"})
        followups.start(self.b, "Weekly sync", ITEMS, DAY, meeting_id="w1")

    def test_a_run_says_whom_it_asked_and_what_it_found(self):
        found = [{"file_id": "f9", "meeting": "Planning", "items": [{"owner": "dana", "what": "x", "due": "2026-12-30"}]}]
        followups.run(self.b, lambda instructions, data: found, days(1))
        self.assertEqual(self.b.result(), "Asked Bob Example whether their item is done. Found 1 new meeting: Planning.")
        followups.run(self.b, lambda instructions, data: [], days(1))
        self.assertEqual(self.b.result(), "Nothing was due and there were no new meetings.")

    def test_an_answer_says_what_it_recorded(self):
        followups.nudge(self.b, days(1))
        followups.answer(self.b, "w1:0", "not yet", "answered", days(1))
        self.assertEqual(self.b.result(), "Bob Example: not yet, \u201cSend the draft budget to alice\u201d. Asking again on 2026-12-25.")
        followups.nudge(self.b, days(3))
        followups.answer(self.b, "w1:0", "done", "answered", days(3))
        self.assertEqual(self.b.result(), "Bob Example: done, \u201cSend the draft budget to alice\u201d.")
        followups.answer(self.b, "w1:0", "done", "answered", days(3))
        self.assertEqual(self.b.result(), "Nothing to do: no question is waiting on that answer.")


def no_agent(instructions, data):
    raise AssertionError("the agent must not run")


class ConnectorsTest(unittest.TestCase):
    """Without its Drive calls approved, a run says what to approve, and the owner is told once."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder = d.name

    def test_unapproved_calls_say_what_to_approve_and_tell_the_owner_once(self):
        b = blocks.LocalBlocks(self.folder, out=io.StringIO(), tools=[])
        followups.run(b, no_agent, DAY)
        self.assertEqual(b.result(), followups.APPROVE_CALLS)
        followups.run(b, no_agent, days(1))
        self.assertEqual([n["person"] for n in b.notices()], ["owner"])
        self.assertIn(followups.APPROVE_CALLS, b.notices()[0]["text"])

    def test_once_approved_it_reads_transcripts_and_would_tell_again_if_they_went(self):
        b = blocks.LocalBlocks(self.folder, out=io.StringIO(), tools=[])
        followups.run(b, no_agent, DAY)
        b.tool_names = ["gdrive__search_files", "gdrive__read_file_content", "gcalendar__search_events"]
        followups.run(b, lambda instructions, data: [], days(1))
        self.assertEqual(b.result(), "Nothing was due and there were no new meetings.")
        b.tool_names = []
        followups.run(b, no_agent, days(2))
        self.assertEqual(len(b.notices()), 2)

    def test_an_agent_with_no_answer_ends_the_run_in_one_line(self):
        cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, cwd)

        def silent(instructions, data, folder, tools="none", wants="answer"):
            raise blocks.AgentNoAnswer(f"the run's agent gave no answer with {wants}, even when asked again")

        with mock.patch.object(followups.blocks, "agent", silent), mock.patch.dict(os.environ, {}, clear=False):
            for name in ("JAVO_RUN_DIR", "TAPAS_HELPER_URL", "JAVO_PARAM_KEY"):
                os.environ.pop(name, None)
            self.assertEqual(followups.main(["run"]), 1)
        self.assertEqual(pathlib.Path(".local/result.txt").read_text(),
                         "Stopped: the run's agent gave no answer with the new transcripts' action items, even when asked again.")


class ScanTest(unittest.TestCase):
    """The run's agent finds new transcripts and pulls out their items; the script records them."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.b = blocks.LocalBlocks(d.name, out=io.StringIO())
        self.given = []

    def agent(self, answer):
        def run(instructions, data):
            self.given.append(data)
            return answer
        return run

    def meetings(self):
        return [self.b.state_get(k)["meeting"] for k in self.b.state_list(followups.PREFIX)]

    def test_new_transcripts_become_follow_ups_and_are_not_read_twice(self):
        found = [
            {"file_id": "f1", "meeting": "Weekly sync", "items": ITEMS},
            {"file_id": "f2", "meeting": "Planning", "items": [{"owner": "not an owner!", "what": "x", "due": "2026-12-23"}]},
        ]
        followups.scan(self.b, self.agent(found), DAY)
        self.assertEqual(self.given, [{"since": "2026-12-21", "seen": []}])
        self.assertEqual(self.meetings(), ["Weekly sync"])
        self.assertEqual(self.b.state_get("scan"), {"since": "2026-12-22", "seen": ["f1", "f2"]})
        followups.scan(self.b, self.agent(found), days(1))
        self.assertEqual(self.given[-1], {"since": "2026-12-22", "seen": ["f1", "f2"]})
        self.assertEqual(self.meetings(), ["Weekly sync"])

    def test_an_answer_that_is_not_a_list_records_nothing(self):
        for bad in [{"file_id": "f1"}, "none", [1, 2]]:
            with self.assertRaises(ValueError):
                followups.scan(self.b, self.agent(bad), DAY)
        self.assertIsNone(self.b.state_get("scan"))
        self.assertEqual(self.meetings(), [])

    def test_a_run_nudges_before_it_scans_so_a_missing_agent_still_asks(self):
        followups.start(self.b, "Weekly sync", ITEMS, DAY, meeting_id="w1")

        def broken(instructions, data):
            raise blocks.AgentUnavailable("no model")

        with self.assertRaises(blocks.AgentUnavailable):
            followups.run(self.b, broken, days(1))
        self.assertEqual([q["person"] for q in self.b.questions()], ["bob@example.com"])


if __name__ == "__main__":
    unittest.main()
