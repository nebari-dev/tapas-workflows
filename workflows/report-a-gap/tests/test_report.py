import datetime
import io
import os
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import blocks  # noqa: E402
import report  # noqa: E402

DRAFT = json.loads((HERE / "examples" / "draft.json").read_text())


class FakeMCP:
    def __init__(self, issue_answer):
        self.issue_answer = issue_answer
        self.calls = []

    def call(self, tool, args):
        self.calls.append((tool, args))
        return self.issue_answer if tool == report.ISSUE else {"ok": True}


class RenderTest(unittest.TestCase):
    def test_an_issue_with_the_kind_s_label_and_a_link_back(self):
        issue = report.issue(DRAFT)
        self.assertEqual((issue["owner"], issue["repo"], issue["method"]), ("example-org", "widgets", "create"))
        self.assertEqual(issue["labels"], ["bug"])
        self.assertEqual(issue["title"], "Export to CSV drops the last row")
        self.assertTrue(issue["body"].startswith("## What happened"))
        self.assertIn("Reported by alice from [PowerShift](https://powershift.example.com/activity/r-1).", issue["body"])

    def test_a_feature_gets_the_enhancement_label(self):
        self.assertEqual(report.issue(dict(DRAFT, kind="feature"))["labels"], ["enhancement"])

    def test_a_bad_draft_is_refused_with_what_to_fix(self):
        cases = {
            "title": dict(DRAFT, title="two\nlines"),
            "repo": dict(DRAFT, repo="not a repo"),
            "link": dict(DRAFT, link="javascript:alert(1)"),
            "kind": dict(DRAFT, kind="question"),
            "channel": dict(DRAFT, channel="#general"),
            "body": dict(DRAFT, body=""),
        }
        for field, draft in cases.items():
            with self.assertRaisesRegex(ValueError, field):
                report.issue(draft) if field != "channel" else report.check_channel(draft["channel"])

    def test_without_a_link_the_issue_names_the_reporter_only(self):
        body = report.issue(dict(DRAFT, link=""))["body"]
        self.assertTrue(body.endswith("Reported by alice from PowerShift."))

    def test_the_slack_message_links_the_issue_and_cannot_ping(self):
        text = report.slack_text(dict(DRAFT, title="<!here> crash"), "https://github.com/example-org/widgets/issues/42")
        self.assertEqual(text, "New bug report from alice: <https://github.com/example-org/widgets/issues/42|example-org/widgets#42> &lt;!here&gt; crash")


class FileTest(unittest.TestCase):
    def test_files_the_issue_then_posts_its_link(self):
        mcp = FakeMCP({"html_url": "https://github.com/example-org/widgets/issues/42", "number": 42})
        url = report.file(mcp, DRAFT)
        self.assertEqual(url, "https://github.com/example-org/widgets/issues/42")
        self.assertEqual([t for t, _ in mcp.calls], [report.ISSUE, report.SEND])
        self.assertEqual(mcp.calls[1][1]["channel_id"], "C0123ABCD")
        self.assertIn("issues/42|", mcp.calls[1][1]["message"])

    def test_an_issue_waiting_for_approval_posts_nothing_yet(self):
        mcp = FakeMCP({"approveUrl": "https://powershift.example.com/plans/p-1"})
        self.assertIsNone(report.file(mcp, DRAFT))
        self.assertEqual([t for t, _ in mcp.calls], [report.ISSUE])

    def test_an_answer_that_is_not_the_repository_s_issue_posts_nothing(self):
        mcp = FakeMCP({"html_url": "https://evil.example.com/issues/1"})
        with self.assertRaises(ValueError):
            report.file(mcp, DRAFT)
        self.assertEqual(len(mcp.calls), 1)


DAY = datetime.date(2026, 12, 22)
REPORT = "The CSV export of the orders table leaves out the last row."
AGENT_DRAFT = {"kind": "bug", "title": "Export to CSV drops the last row", "body": "## What happened\n\nThe last row is missing."}


class RunTest(unittest.TestCase):
    """A run: the agent drafts, the owner approves the exact draft, then it is filed."""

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

    def start(self, answer=AGENT_DRAFT):
        return report.start(self.b, self.agent(answer), REPORT, "example-org/widgets", "C0123ABCD", "alice", DAY,
                            report_id="r1")

    def test_the_agent_drafts_and_the_owner_is_asked_to_approve_that_exact_draft(self):
        self.start()
        self.assertEqual(self.given, [{"report": REPORT, "reporter": "alice"}])
        q = self.b.questions()[0]
        self.assertEqual((q["person"], q["choices"], q["key"], q["due"]), ("owner", ["file it", "cancel"], "r1", "2026-12-29"))
        self.assertIn("example-org/widgets", q["question"])
        self.assertTrue(q["context"].startswith("Export to CSV drops the last row\n\n## What happened"))
        self.assertIn("Reported by alice from PowerShift.", q["context"])
        self.assertEqual(self.b.state_get("report:r1")["title"], "Export to CSV drops the last row")

    def test_without_a_reporter_the_issue_credits_the_owner_by_name(self):
        self.b = blocks.LocalBlocks(self.b.folder, out=io.StringIO(), owner="alice", names={"alice": "Alice Example"})
        report.start(self.b, self.agent(AGENT_DRAFT), REPORT, "example-org/widgets", "C0123ABCD", "", DAY, report_id="r2")
        self.assertEqual(self.given[-1]["reporter"], "Alice Example")
        self.assertIn("Reported by Alice Example from PowerShift.", self.b.questions()[-1]["context"])

    def test_a_draft_that_fails_the_checks_asks_nobody(self):
        with self.assertRaises(ValueError):
            self.start(dict(AGENT_DRAFT, title="two\nlines"))
        with self.assertRaises(ValueError):
            self.start(["not", "a", "draft"])
        with self.assertRaisesRegex(ValueError, "at most 1700"):
            self.start(dict(AGENT_DRAFT, body="x" * 1701))
        self.assertEqual(self.b.questions(), [])

    def test_only_file_it_files_and_posts(self):
        self.start()
        mcp = FakeMCP({"html_url": "https://github.com/example-org/widgets/issues/42"})
        report.file(mcp, report.on_answer(self.b, "r1", "file it", "answered"))
        self.assertEqual([t for t, _ in mcp.calls], [report.ISSUE, report.SEND])
        self.assertEqual(mcp.calls[0][1]["title"], "Export to CSV drops the last row")
        self.assertIsNone(self.b.state_get("report:r1"))

    def test_once_filed_the_owner_is_told_where_with_nothing_to_answer(self):
        self.start()
        mcp = FakeMCP({"html_url": "https://github.com/example-org/widgets/issues/42"})
        url = report.file_approved(self.b, mcp, report.on_answer(self.b, "r1", "file it", "answered"))
        self.assertEqual(url, "https://github.com/example-org/widgets/issues/42")
        self.assertEqual(self.b.notices(), [{"person": "owner", "link": None, "text":
                         "Filed your bug report: https://github.com/example-org/widgets/issues/42, and posted it in Slack (C0123ABCD)."}])
        self.assertEqual(len(self.b.questions()), 1)

    def test_each_run_says_what_it_did(self):
        self.start()
        self.assertEqual(self.b.result(), "Drafted \u201cExport to CSV drops the last row\u201d; waiting for your approval.")
        mcp = FakeMCP({"html_url": "https://github.com/example-org/widgets/issues/42"})
        report.file_approved(self.b, mcp, report.on_answer(self.b, "r1", "file it", "answered"))
        self.assertEqual(self.b.result(), "Filed https://github.com/example-org/widgets/issues/42 and posted it in Slack (C0123ABCD).")
        self.start()
        report.on_answer(self.b, "r1", "cancel", "answered")
        self.assertEqual(self.b.result(), "Not filed: you chose cancel.")
        self.start()
        report.on_answer(self.b, "r1", "", "overdue")
        self.assertEqual(self.b.result(), "Not filed: the draft was not approved in time.")
        report.on_answer(self.b, "r9", "file it", "answered")
        self.assertEqual(self.b.result(), "Nothing to do: no draft is waiting on that answer.")

    def test_cancel_decline_or_no_answer_sends_nothing(self):
        for answer, status in [("cancel", "answered"), ("", "declined"), ("", "overdue")]:
            self.start()
            self.assertIsNone(report.on_answer(self.b, "r1", answer, status))
            self.assertIsNone(self.b.state_get("report:r1"))

    def test_an_unknown_key_sends_nothing(self):
        self.start()
        for key in ["r2", "", "../r1", "report:r1"]:
            self.assertIsNone(report.on_answer(self.b, key, "file it", "answered"))
        self.assertIsNotNone(self.b.state_get("report:r1"))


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
        env.update({"JAVO_PARAM_REPORT": "Export drops a row.", "JAVO_PARAM_REPO": "example-org/widgets", "JAVO_PARAM_CHANNEL": "C0123ABCD"})
        with mock.patch.object(report.blocks, "agent", silent), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(report.main([]), 1)
        self.assertEqual(pathlib.Path(".local/result.txt").read_text(), "Stopped: the run's agent gave no answer with the issue's draft, even when asked again.")


if __name__ == "__main__":
    unittest.main()
