import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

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


class InputsTest(unittest.TestCase):
    def test_a_run_s_inputs_make_a_draft(self):
        env = {"title": "T", "details": "D", "kind": "", "repo": "example-org/widgets", "channel": "C1",
               "reporter": "", "link": ""}
        self.assertEqual(report.draft_from_inputs(env), {
            "kind": "bug", "title": "T", "body": "D", "repo": "example-org/widgets", "channel": "C1",
            "reporter": "the owner of this workflow", "link": ""})


if __name__ == "__main__":
    unittest.main()
