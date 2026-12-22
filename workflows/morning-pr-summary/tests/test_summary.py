import datetime
import io
import json
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import blocks  # noqa: E402
import summary  # noqa: E402

TODAY = datetime.date(2026, 12, 22)
FIXTURE = json.loads((HERE / "fixtures" / "search.json").read_text())


class FakeMCP:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def call(self, tool, args):
        self.calls.append((tool, args))
        return self.answers.get(args.get("query", tool), {})


class RenderTest(unittest.TestCase):
    def test_lists_review_requests_first_then_the_person_s_own(self):
        text = summary.render(summary.parse(FIXTURE), TODAY)
        self.assertLess(text.index("Waiting for your review (1)"), text.index("Yours (2)"))
        self.assertIn("• <https://github.com/example-org/widgets/pull/7|example-org/widgets#7> Fix the login form, by bob, updated 2 days ago", text)
        self.assertIn("(draft)", text)
        self.assertIn("updated today", text)

    def test_untrusted_text_cannot_ping_or_link(self):
        text = summary.render(summary.parse(FIXTURE), TODAY)
        self.assertNotIn("<!channel>", text)
        self.assertIn("&lt;!channel&gt; add caching", text)
        self.assertNotIn("evil.example.com", text)

    def test_nothing_open(self):
        self.assertEqual(
            summary.render({"review": [], "mine": []}, TODAY),
            "*Pull requests, Tue 22 Dec*\nNo open pull requests and no review requests.",
        )

    def test_a_long_list_is_cut(self):
        item = FIXTURE["mine"]["items"][0]
        many = summary.parse({"mine": {"items": [item] * 30}, "review": {"items": []}})
        self.assertIn("and 10 more", summary.render(many, TODAY))


class RunTest(unittest.TestCase):
    def fake(self):
        return FakeMCP({summary.QUERIES["review"]: FIXTURE["review"], summary.QUERIES["mine"]: FIXTURE["mine"]})

    def test_searches_then_sends_one_direct_message(self):
        mcp = self.fake()
        text = summary.run(mcp, "U0123ABCD", TODAY)
        tools = [t for t, _ in mcp.calls]
        self.assertEqual(tools, [summary.SEARCH, summary.SEARCH, summary.SEND])
        self.assertEqual(mcp.calls[-1][1], {"channel_id": "U0123ABCD", "message": text})

    def test_the_run_says_what_it_sent(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO())
            summary.run(self.fake(), "U0123ABCD", TODAY, b=b)
            self.assertEqual(b.result(), "Sent you 1 review request and 2 of your own pull requests on Slack.")

    def test_dry_run_sends_nothing(self):
        mcp = self.fake()
        summary.run(mcp, "U0123ABCD", TODAY, send=False)
        self.assertNotIn(summary.SEND, [t for t, _ in mcp.calls])

    def test_a_slack_member_id_is_required(self):
        for bad in ["", "alice", "#general", "U1 2"]:
            with self.assertRaises(ValueError):
                summary.run(self.fake(), bad, TODAY)


if __name__ == "__main__":
    unittest.main()
