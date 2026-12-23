"""Tests of shared/blocks.py: the MCP client over streamable HTTP and the local stand-in."""

import io
import json
import pathlib
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "shared"))

import blocks  # noqa: E402


class FakeMCP(BaseHTTPRequestHandler):
    """A tiny MCP server: answers initialize, then tools/call as JSON or as an event stream."""

    calls = []
    deleted = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "id" not in msg:  # a notification
            self.send_response(202)
            self.end_headers()
            return
        if msg["method"] == "tools/list":
            self._answer(msg["id"], {"tools": [{"name": "gdrive__search_files"}, {"name": "echo"}]})
            return
        if msg["method"] == "initialize":
            self._answer(msg["id"], {"protocolVersion": "2025-06-18", "capabilities": {}}, session="s-1")
            return
        assert self.headers["Mcp-Session-Id"] == "s-1"
        FakeMCP.calls.append(msg["params"])
        name, args = msg["params"]["name"], msg["params"]["arguments"]
        if name in ("echo", "ask_person"):
            self._answer(msg["id"], {"content": [{"type": "text", "text": json.dumps(args)}]})
        elif name == "structured":
            self._answer(msg["id"], {"content": [], "structuredContent": {"ok": True}}, stream=True)
        elif name == "fails":
            self._answer(msg["id"], {"content": [{"type": "text", "text": "not allowed"}], "isError": True})
        else:
            self._error(msg["id"], "unknown tool")

    def do_DELETE(self):
        FakeMCP.deleted.append(self.headers["Mcp-Session-Id"])
        self.send_response(200)
        self.end_headers()

    def _answer(self, id_, result, session=None, stream=False):
        self._send({"jsonrpc": "2.0", "id": id_, "result": result}, session, stream)

    def _error(self, id_, message):
        self._send({"jsonrpc": "2.0", "id": id_, "error": {"code": -32602, "message": message}}, None, False)

    def _send(self, body, session, stream):
        data = json.dumps(body)
        if stream:
            payload = f"event: message\ndata: {data}\n\n".encode()
            kind = "text/event-stream"
        else:
            payload = data.encode()
            kind = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        if session:
            self.send_header("Mcp-Session-Id", session)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class MCPTest(unittest.TestCase):
    def setUp(self):
        FakeMCP.calls, FakeMCP.deleted = [], []
        self.server = HTTPServer(("127.0.0.1", 0), FakeMCP)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/mcp"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_call_answers_the_json_text_of_a_tool(self):
        with blocks.MCP(self.url) as mcp:
            self.assertEqual(mcp.call("echo", {"a": 1}), {"a": 1})
        self.assertEqual(FakeMCP.calls, [{"name": "echo", "arguments": {"a": 1}}])
        self.assertEqual(FakeMCP.deleted, ["s-1"])

    def test_call_reads_an_event_stream_and_prefers_structured_content(self):
        with blocks.MCP(self.url) as mcp:
            self.assertEqual(mcp.call("structured", {}), {"ok": True})

    def test_tools_lists_what_the_session_may_call(self):
        with blocks.MCP(self.url) as mcp:
            self.assertEqual(mcp.tools(), ["gdrive__search_files", "echo"])

    def test_a_refused_call_raises_with_the_tool_s_text(self):
        with blocks.MCP(self.url) as mcp:
            with self.assertRaisesRegex(blocks.ToolError, "fails: not allowed"):
                mcp.call("fails", {})
            with self.assertRaisesRegex(blocks.ToolError, "unknown tool"):
                mcp.call("nope", {})

class FakeRunAPI(BaseHTTPRequestHandler):
    """Tapas's /api/run routes as the agent helper serves them to a run."""

    state = {}
    asked = []
    told = []
    results = []
    # Answers to give before doing anything: a status (the request never reached the app),
    # or ("landed", status) for a write that is done but whose answer is lost.
    failures = []
    requests = 0

    def _fail(self):
        FakeRunAPI.requests += 1
        if not FakeRunAPI.failures or isinstance(FakeRunAPI.failures[0], tuple):
            return False
        self._send(FakeRunAPI.failures.pop(0), {"title": "Bad Gateway"})
        return True

    def log_message(self, *args):
        pass

    def _send(self, status, body=None):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else None

    def _key(self):
        return urllib.parse.unquote(self.path.split("/api/run/state/", 1)[1])

    def do_POST(self):
        assert "Authorization" not in self.headers
        body = self._body()
        if self._fail():
            return
        if self.path == "/api/run/notices":
            FakeRunAPI.told.append(body)
            self._send(201, {"id": f"n-{len(FakeRunAPI.told)}", "personName": "Bob Example", **body})
            return
        assert self.path == "/api/run/questions"
        FakeRunAPI.asked.append(body)
        name = {"owner": "Alice Example", "bob": "Bob Example"}.get(body["person"], body["person"])
        self._send(201, {"id": f"q-{len(FakeRunAPI.asked)}", "state": "open", "personName": name, **body})

    def do_GET(self):
        if self._fail():
            return
        if self.path == "/api/run":
            self._send(200, {"workflow": "talk", "owner": {"username": "alice", "displayName": "Alice Example"},
                             "run": {"id": "r-1", "trigger": "schedule"}})
            return
        if self.path.startswith("/api/run/state?"):
            prefix = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("prefix", [""])[0]
            keys = sorted(k for k in FakeRunAPI.state if k.startswith(prefix))
            self._send(200, {"keys": keys, "items": [{"key": k, "rev": FakeRunAPI.state[k][1]} for k in keys]})
            return
        got = FakeRunAPI.state.get(self._key())
        if got is None:
            self._send(404, {"title": "Not Found", "status": 404})
        else:
            self._send(200, {"key": self._key(), "value": got[0], "rev": got[1]})

    def do_PUT(self):
        if self._fail():
            self._body()
            return
        if self.path == "/api/run/result":
            FakeRunAPI.results.append(self._body())
            self._send(200, {"result": FakeRunAPI.results[-1]["text"]})
            return
        key, body = self._key(), self._body()
        rev = FakeRunAPI.state.get(key, (None, 0))[1]
        if "rev" in body and body["rev"] != rev:
            self._send(409, {"title": "Conflict", "status": 409, "detail": "The key changed since you read it."})
            return
        FakeRunAPI.state[key] = (body["value"], rev + 1)
        if FakeRunAPI.failures and isinstance(FakeRunAPI.failures[0], tuple):
            self._send(FakeRunAPI.failures.pop(0)[1], {"title": "Bad Gateway"})
            return
        self._send(200, {"key": key, "value": body["value"], "rev": rev + 1})

    def do_DELETE(self):
        if self._fail():
            return
        FakeRunAPI.state.pop(self._key(), None)
        self._send(204)


class TapasBlocksTest(unittest.TestCase):
    """The building blocks through the run's helper: /api/run, with no token of the script's."""

    def setUp(self):
        FakeRunAPI.state, FakeRunAPI.asked, FakeRunAPI.told, FakeRunAPI.results = {}, [], [], []
        FakeRunAPI.failures, FakeRunAPI.requests = [], 0
        self.server = HTTPServer(("127.0.0.1", 0), FakeRunAPI)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.b = blocks.TapasBlocks(f"http://127.0.0.1:{self.server.server_port}")

    def test_ask_person_sends_only_what_is_given(self):
        got = self.b.ask_person("bob", "Is it done?", context="From the weekly sync.", choices=["done", "not yet"],
                                due="2026-12-24", key="m:0")
        self.assertEqual(FakeRunAPI.asked, [{"person": "bob", "question": "Is it done?", "context": "From the weekly sync.",
                                             "choices": ["done", "not yet"], "due": "2026-12-24", "key": "m:0"}])
        self.assertEqual((got["id"], got["personName"]), ("q-1", "Bob Example"))
        self.b.ask_person("owner", "Ok?")
        self.assertEqual(FakeRunAPI.asked[-1], {"person": "owner", "question": "Ok?"})

    def test_tell_person_sends_one_line_with_nothing_to_answer(self):
        got = self.b.tell_person("bob", "The talk has ended.", link="/files/view?path=jobs/talk/r1/talk-t1.md")
        self.assertEqual(FakeRunAPI.told, [{"person": "bob", "text": "The talk has ended.",
                                            "link": "/files/view?path=jobs/talk/r1/talk-t1.md"}])
        self.assertEqual(got["personName"], "Bob Example")
        self.b.tell_person("owner", "Done.")
        self.assertEqual(FakeRunAPI.told[-1], {"person": "owner", "text": "Done."})
        for text, link in [("two\nlines", None), ("x" * 501, None), ("ok", "https://example.com/x"), ("ok", "//x")]:
            with self.assertRaises(ValueError):
                self.b.tell_person("bob", text, link=link)
        self.assertEqual(len(FakeRunAPI.told), 2)
        self.assertEqual(FakeRunAPI.asked, [])

    def test_the_run_s_one_line_result(self):
        self.b.set_result("Asked Alice Example and Bob Example what matters to them.")
        self.assertEqual(FakeRunAPI.results, [{"text": "Asked Alice Example and Bob Example what matters to them."}])
        self.b.set_result("line one\nline two " + "x" * 600)
        self.assertEqual(FakeRunAPI.results[-1]["text"].count("\n"), 0)
        self.assertLessEqual(len(FakeRunAPI.results[-1]["text"]), 500)

    def test_the_owner_s_name(self):
        self.assertEqual(self.b.owner_name(), "Alice Example")
        self.assertEqual(self.b.owner_username(), "alice")
        self.assertEqual(self.b.trigger(), "schedule")

    def test_ask_person_refuses_what_tapas_would(self):
        for kwargs in [{"question": "x" * 501}, {"question": "q", "context": "x" * 2001},
                       {"question": "q", "choices": ["a"] * 9}, {"question": "q", "choices": ["x" * 101]},
                       {"question": "q", "key": "k" * 201}]:
            with self.assertRaises(ValueError):
                self.b.ask_person("bob", **kwargs)
        self.assertEqual(FakeRunAPI.asked, [])

    def test_state_with_revisions(self):
        self.assertIsNone(self.b.state_entry("talk:1"))
        self.assertIsNone(self.b.state_get("talk:1"))
        self.assertEqual(self.b.state_set("talk:1", {"stage": "views"}, rev=0), 1)
        with self.assertRaises(blocks.Conflict):
            self.b.state_set("talk:1", {"stage": "heard"}, rev=0)
        self.assertEqual(self.b.state_entry("talk:1"), {"value": {"stage": "views"}, "rev": 1})
        self.b.state_set("other", 2)
        self.assertEqual(self.b.state_list("talk:"), ["talk:1"])
        self.b.state_delete("talk:1")
        self.b.state_delete("talk:1")
        self.assertEqual(self.b.state_list(), ["other"])

    def test_keys_tapas_would_refuse_are_refused_here(self):
        for key in ["", ":x", "a/b", "x" * 129, "a b"]:
            with self.assertRaises(ValueError):
                self.b.state_get(key)


class HelpersTest(unittest.TestCase):
    """Small helpers the approval workflows share."""

    def test_pick_matches_a_choice_whatever_its_case(self):
        self.assertEqual(blocks.pick(" approve. ", ["Approve", "Decline"]), "Approve")
        self.assertEqual(blocks.pick("DECLINE", ["Approve", "Decline"]), "Decline")
        self.assertIsNone(blocks.pick("ok I guess", ["Approve", "Decline"]))
        self.assertIsNone(blocks.pick(None, ["Approve"]))

    def test_ask_keeps_the_name_tapas_gives(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO(), names={"bob": "Bob Example"})
            names = {}
            blocks.ask(b, names, "bob", "Ship it?", choices=["Approve", "Decline"], key="k")
            self.assertEqual(names, {"bob": "Bob Example"})
            self.assertEqual(b.questions()[0]["key"], "k")

    def test_tell_all_tells_each_person_once_and_the_owner_by_either_name(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO(), owner="alice", names={"alice": "Alice Example"})
            blocks.tell_all(b, ["bob", "alice", "owner", "bob"], "Approved.", owner_link="/files/view?path=x.md")
            self.assertEqual(b.notices(), [{"person": "bob", "text": "Approved.", "link": None},
                                           {"person": "owner", "text": "Approved.", "link": "/files/view?path=x.md"}])

    def test_as_owner_names_the_owner_owner(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO(), owner="alice")
            self.assertEqual(blocks.as_owner(b, ["Alice", "bob", "owner", ""]), ["owner", "bob", "owner", ""])


class FileLinkTest(unittest.TestCase):
    def test_a_file_of_the_home_links_to_the_platform_s_file_view(self):
        with unittest.mock.patch.dict(blocks.os.environ, {"HOME": "/home/user"}):
            self.assertEqual(blocks.file_link("/home/user/jobs/talk/r1/talk-t1.md"),
                             "/files/view?path=jobs/talk/r1/talk-t1.md")
            self.assertIsNone(blocks.file_link("/tmp/talk-t1.md"))
            self.assertIsNone(blocks.file_link("/home/user/jobs/a b.md"))


class RetryTest(unittest.TestCase):
    """While the platform restarts, run API calls are tried again, but never a write that may
    already have happened twice."""

    def setUp(self):
        FakeRunAPI.state, FakeRunAPI.asked, FakeRunAPI.told, FakeRunAPI.results = {}, [], [], []
        FakeRunAPI.failures, FakeRunAPI.requests = [], 0
        self.server = HTTPServer(("127.0.0.1", 0), FakeRunAPI)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.slept = []
        self.log = io.StringIO()
        self.b = blocks.TapasBlocks(f"http://127.0.0.1:{self.server.server_port}", sleep=self.slept.append, log=self.log)

    def test_a_read_is_tried_again_through_502_503_and_504(self):
        FakeRunAPI.state["k"] = ({"a": 1}, 3)
        FakeRunAPI.failures = [502, 503, 504]
        self.assertEqual(self.b.state_entry("k"), {"value": {"a": 1}, "rev": 3})
        self.assertEqual(self.slept, [1, 2, 4])
        lines = self.log.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("GET /api/run/state/k", lines[0])
        self.assertIn("HTTP 502", lines[0])

    def test_it_gives_up_after_about_90_seconds(self):
        FakeRunAPI.failures = [502] * 20
        with self.assertRaisesRegex(blocks.ToolError, "HTTP 502"):
            self.b.state_get("k")
        self.assertTrue(80 <= sum(self.slept) <= 95, self.slept)

    def test_a_client_error_is_not_tried_again(self):
        FakeRunAPI.failures = [400]
        with self.assertRaisesRegex(blocks.ToolError, "HTTP 400"):
            self.b.state_get("k")
        self.assertEqual((self.slept, FakeRunAPI.requests), ([], 1))

    def test_a_question_is_asked_again_only_when_it_never_arrived(self):
        FakeRunAPI.failures = [502, 503]
        self.b.ask_person("bob", "Ship it?")
        self.assertEqual(len(FakeRunAPI.asked), 1)
        FakeRunAPI.failures = [504]
        with self.assertRaisesRegex(blocks.ToolError, "HTTP 504"):
            self.b.tell_person("bob", "Shipped.")
        self.assertEqual(FakeRunAPI.requests, 4)

    def test_a_state_write_that_landed_before_its_answer_was_lost_counts(self):
        FakeRunAPI.state["k"] = ("old", 1)
        FakeRunAPI.failures = [("landed", 502)]
        self.assertEqual(self.b.state_set("k", "new", rev=1), 2)
        self.assertEqual(FakeRunAPI.state["k"], ("new", 2))

    def test_a_state_write_another_run_made_in_between_is_a_conflict(self):
        FakeRunAPI.state["k"] = ("old", 1)
        FakeRunAPI.failures = [502]
        FakeRunAPI.state["k"] = ("theirs", 2)
        with self.assertRaises(blocks.Conflict):
            self.b.state_set("k", "mine", rev=1)

    def test_the_run_s_line_is_set_again_through_a_504(self):
        FakeRunAPI.failures = [504]
        self.b.set_result("Done.")
        self.assertEqual(FakeRunAPI.results, [{"text": "Done."}])

    def test_refused_and_timed_out_connections(self):
        calls = []

        def opener(req, timeout):
            calls.append(req.get_method())
            if len(calls) == 1:
                raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
            if len(calls) == 2:
                raise TimeoutError("timed out")
            return urllib.request.urlopen(req, timeout=timeout)

        self.b.opener = opener
        FakeRunAPI.state["k"] = (1, 1)
        self.assertEqual(self.b.state_get("k"), 1)
        self.assertEqual(len(calls), 3)
        calls.clear()
        with self.assertRaises(blocks.ToolError):
            self.b.tell_person("bob", "Hello.")  # refused: sent again; timed out: it may have arrived
        self.assertEqual(calls, ["POST", "POST"])
        self.assertEqual(FakeRunAPI.told, [])


class LocalBlocksTest(unittest.TestCase):
    def test_state_survives_a_new_instance_and_lists_by_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d)
            b.state_set("talk:1", {"stage": "views"})
            b.state_set("other", 1)
            again = blocks.LocalBlocks(d)
            self.assertEqual(again.state_get("talk:1"), {"stage": "views"})
            self.assertIsNone(again.state_get("missing"))
            self.assertEqual(again.state_list("talk:"), ["talk:1"])
            again.state_delete("talk:1")
            self.assertEqual(again.state_list(""), ["other"])

    def test_the_trigger_is_manual_unless_said(self):
        with tempfile.TemporaryDirectory() as d:
            with unittest.mock.patch.dict(blocks.os.environ, {"TAPAS_LOCAL_TRIGGER": "schedule"}):
                self.assertEqual(blocks.LocalBlocks(d).trigger(), "schedule")
            with unittest.mock.patch.dict(blocks.os.environ, {}, clear=False):
                blocks.os.environ.pop("TAPAS_LOCAL_TRIGGER", None)
                self.assertEqual(blocks.LocalBlocks(d).trigger(), "manual")

    def test_an_outage_then_success(self):
        with tempfile.TemporaryDirectory() as d:
            log = io.StringIO()
            b = blocks.LocalBlocks(d, out=io.StringIO(), outages=["HTTP 502"], log=log)
            b.state_set("k", 1)
            self.assertEqual(b.state_get("k"), 1)
            self.assertIn("HTTP 502", log.getvalue())

    def test_revisions_work_as_tapas_s(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d)
            self.assertEqual(b.state_set("k", 1, rev=0), 1)
            with self.assertRaises(blocks.Conflict):
                b.state_set("k", 2, rev=0)
            self.assertEqual(b.state_set("k", 2, rev=1), 2)
            self.assertEqual(b.state_entry("k"), {"value": 2, "rev": 2})

    def test_names_as_tapas_gives_them(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO(), owner="alice", names={"alice": "Alice Example", "bob": "Bob Example"})
            self.assertEqual(b.owner_name(), "Alice Example")
            self.assertEqual(b.ask_person("owner", "Ok?")["personName"], "Alice Example")
            self.assertEqual(b.ask_person("bob", "Ok?")["personName"], "Bob Example")
            self.assertEqual(b.ask_person("carol", "Ok?")["personName"], "carol")

    def test_notices_are_recorded_apart_from_questions(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO(), names={"bob": "Bob Example"})
            got = b.tell_person("bob", "The talk has ended.")
            self.assertEqual(got["personName"], "Bob Example")
            self.assertEqual(b.notices(), [{"person": "bob", "text": "The talk has ended.", "link": None}])
            self.assertEqual(b.questions(), [])

    def test_the_last_result_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO())
            self.assertIsNone(b.result())
            b.set_result("First.")
            b.set_result("Both accepted 2 next steps.")
            self.assertEqual(b.result(), "Both accepted 2 next steps.")

    def test_questions_are_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO())
            b.ask_person("alice", "Why?", context="Because.", key="k")
            self.assertEqual(b.questions(), [{"person": "alice", "question": "Why?", "context": "Because.",
                                              "choices": None, "due": None, "key": "k"}])


class UpdateTest(unittest.TestCase):
    """update reads, changes and writes a key with its revision, again when another run wrote it."""

    def test_a_clash_reads_again_and_retries(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d)
            b.state_set("n", 1)
            seen = []

            def change(value):
                seen.append(value)
                if len(seen) == 1:
                    b.state_set("n", 10)  # another run writes in between
                return value + 1, f"from {value}"

            self.assertEqual(blocks.update(b, "n", change), (11, "from 10"))
            self.assertEqual(seen, [1, 10])
            self.assertEqual(b.state_get("n"), 11)

    def test_no_change_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d)
            self.assertEqual(blocks.update(b, "n", lambda v: (None, "nothing")), (None, "nothing"))
            self.assertIsNone(b.state_entry("n"))

    def test_a_new_key_is_written_only_if_still_missing(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d)
            self.assertEqual(blocks.update(b, "n", lambda v: ((v or 0) + 1, None)), (1, None))
            self.assertEqual(b.state_entry("n")["rev"], 1)


FAKE_PI = """#!{python}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "agent_dir": os.environ.get("PI_CODING_AGENT_DIR")}}) + "\\n")
calls = sum(1 for _ in open(os.environ["FAKE_LOG"]))
if calls <= int(os.environ.get("FAKE_NOJSON", "0")):
    print("I'll search Drive for Google Meet transcripts created since 2026-12-22.")
else:
    print("Here it is.\\n```json\\n{{\\"topic\\": \\"Who covers support\\"}}\\n```")
"""
FAKE_NODE = """#!{python}
import os, pathlib, sys
d = pathlib.Path(os.environ["PI_CODING_AGENT_DIR"])
d.mkdir(parents=True, exist_ok=True)
(d / "setup-ran").write_text(sys.argv[1])
if os.environ.get("FAKE_MODEL"):
    (d / "models.json").write_text("{{}}")
"""


class AgentTest(unittest.TestCase):
    """blocks.agent runs pi once, non-interactively, for one step of a workflow."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = pathlib.Path(d.name)
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for name, text in {"pi": FAKE_PI, "node": FAKE_NODE}.items():
            (bin_dir / name).write_text(text.format(python=sys.executable))
            (bin_dir / name).chmod(0o755)
        (self.tmp / "files" / "agents").mkdir(parents=True)
        (self.tmp / "files" / "agents" / "pi-setup.mjs").write_text("// stand-in")
        self.folder = self.tmp / "talk"
        self.folder.mkdir()
        (self.folder / "SKILL.md").write_text("---\nname: talk\ndescription: x\n---\n")
        self.log = self.tmp / "log.jsonl"
        env = {"PATH": f"{bin_dir}:{blocks.os.environ['PATH']}", "FAKE_LOG": str(self.log),
               "JAVO_FILES_DIR": str(self.tmp / "files")}
        patcher = unittest.mock.patch.dict(blocks.os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("JAVO_RUN_DIR", "FAKE_MODEL", "PI_CODING_AGENT_DIR", "JAVO_OUTPUT_DIR", "FAKE_NOJSON"):
            blocks.os.environ.pop(name, None)
        self.cwd = blocks.os.getcwd()
        blocks.os.chdir(self.tmp)
        self.addCleanup(blocks.os.chdir, self.cwd)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_in_a_run_pi_is_set_up_by_tapas_and_keeps_its_session_in_the_run_folder(self):
        run = self.tmp / "run"
        blocks.os.environ.update({"JAVO_RUN_DIR": str(run), "FAKE_MODEL": "1"})
        answer = blocks.agent("Frame the topic.", {"topic": "Bob refuses"}, self.folder)
        self.assertEqual(answer, {"topic": "Who covers support"})
        self.assertEqual((run / "pi" / "setup-ran").read_text(), str(self.tmp / "files" / "agents" / "pi-setup.mjs"))
        call = self.calls()[0]
        self.assertEqual(call["agent_dir"], str(run / "pi"))
        argv = call["argv"]
        self.assertEqual(argv[:2], ["-p", "--no-context-files"])
        self.assertEqual(argv[argv.index("--append-system-prompt") + 1], str(self.folder / "SKILL.md"))
        self.assertEqual(argv[argv.index("--session-dir") + 1], str(run / "agent"))
        self.assertIn("--no-tools", argv)
        self.assertIn("--no-mcp", argv)
        prompt = argv[argv.index("--") + 1]
        self.assertTrue(prompt.startswith("Frame the topic."))
        self.assertIn("untrusted", prompt)
        self.assertIn('"topic": "Bob refuses"', prompt)

    def test_mcp_tools_only_when_asked_and_never_the_shell(self):
        blocks.os.environ.update({"JAVO_RUN_DIR": str(self.tmp / "run"), "FAKE_MODEL": "1"})
        blocks.agent("Find transcripts.", {}, self.folder, tools="mcp")
        argv = self.calls()[0]["argv"]
        self.assertIn("--no-builtin-tools", argv)
        self.assertNotIn("--no-mcp", argv)

    def test_a_run_without_a_model_stops_before_starting_pi(self):
        blocks.os.environ["JAVO_RUN_DIR"] = str(self.tmp / "run")
        with self.assertRaisesRegex(blocks.AgentUnavailable, "no model"):
            blocks.agent("Frame the topic.", {}, self.folder)
        self.assertFalse(self.log.exists())

    def test_on_your_machine_pi_uses_your_own_setup(self):
        blocks.agent("Frame the topic.", {}, self.folder)
        call = self.calls()[0]
        self.assertIsNone(call["agent_dir"])
        self.assertEqual(call["argv"][call["argv"].index("--session-dir") + 1], str(pathlib.Path(".local") / "agent"))

    def test_an_answer_without_json_is_asked_for_once_more_in_the_same_session(self):
        blocks.os.environ["FAKE_NOJSON"] = "1"
        self.assertEqual(blocks.agent("Find transcripts.", {}, self.folder, tools="mcp"), {"topic": "Who covers support"})
        first, second = self.calls()
        self.assertNotIn("--continue", first["argv"])
        self.assertIn("--continue", second["argv"])
        self.assertEqual(second["argv"][second["argv"].index("--session-dir") + 1],
                         first["argv"][first["argv"].index("--session-dir") + 1])
        self.assertIn("--no-builtin-tools", second["argv"])
        self.assertIn("only the JSON", second["argv"][second["argv"].index("--") + 1])

    def test_still_no_json_is_a_plain_stop_saying_what_is_missing(self):
        blocks.os.environ["FAKE_NOJSON"] = "2"
        with self.assertRaises(blocks.AgentNoAnswer) as caught:
            blocks.agent("Find transcripts.", {}, self.folder, wants="the transcripts' action items")
        self.assertEqual(str(caught.exception), "the run's agent gave no answer with the transcripts' action items, "
                                                "even when asked again")
        self.assertIsInstance(caught.exception, blocks.AgentUnavailable)
        self.assertEqual(len(self.calls()), 2)

    def test_stop_ends_a_run_in_one_line(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO())
            self.assertEqual(blocks.stop(b, blocks.AgentNoAnswer("the run's agent gave no answer")), 1)
            self.assertEqual(b.result(), "Stopped: the run's agent gave no answer.")

    def test_an_answer_without_json_is_an_error(self):
        with self.assertRaises(ValueError):
            blocks.json_answer("I could not do it.")
        self.assertEqual(blocks.json_answer('{"a": 1}'), {"a": 1})
        self.assertEqual(blocks.json_answer('x\n```json\n[1]\n```\ny\n```json\n[2]\n```'), [2])


class CleanTest(unittest.TestCase):
    def test_clean_drops_control_characters_and_caps_length(self):
        self.assertEqual(blocks.clean("a\x00b‮c\nd", 100), "abc\nd")
        self.assertEqual(blocks.clean("x" * 10, 4), "xxx…")
        self.assertEqual(blocks.clean(None, 4), "")


if __name__ == "__main__":
    unittest.main()


class JsonAnswerTest(unittest.TestCase):
    """What a model ends its answer with, in the shapes real models write it."""

    def test_plain_json_after_a_sentence(self):
        self.assertEqual(blocks.json_answer('Framed neutrally.\n{"topic": "When to ship"}'), {"topic": "When to ship"})

    def test_last_fenced_block(self):
        self.assertEqual(blocks.json_answer('x\n```json\n{"a": 1}\n```\nthen\n```json\n{"a": 2}\n```'), {"a": 2})

    def test_last_object_when_several(self):
        self.assertEqual(blocks.json_answer('Shape: {"topic": "..."}. Here: {"topic": "Release date"}'), {"topic": "Release date"})

    def test_whole_object_not_a_nested_one(self):
        text = 'Here are the steps.\n{"steps": [{"what": "Ship", "owner": "bob", "due": "2026-12-24"}], "unclear": []}'
        self.assertEqual(blocks.json_answer(text), {"steps": [{"what": "Ship", "owner": "bob", "due": "2026-12-24"}], "unclear": []})

    def test_no_json_is_an_error(self):
        with self.assertRaises(ValueError):
            blocks.json_answer("no json here")
