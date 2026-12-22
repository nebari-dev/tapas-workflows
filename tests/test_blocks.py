"""Tests of shared/blocks.py: the MCP client over streamable HTTP and the local stand-in."""

import io
import json
import pathlib
import sys
import tempfile
import threading
import unittest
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

    def test_a_refused_call_raises_with_the_tool_s_text(self):
        with blocks.MCP(self.url) as mcp:
            with self.assertRaisesRegex(blocks.ToolError, "fails: not allowed"):
                mcp.call("fails", {})
            with self.assertRaisesRegex(blocks.ToolError, "unknown tool"):
                mcp.call("nope", {})

    def test_tapas_blocks_send_the_building_block_arguments(self):
        with blocks.MCP(self.url) as mcp:
            b = blocks.TapasBlocks(mcp)
            b.ask_person("bob", "Done?", choices=["done", "not yet"], due="2026-12-24", key="k-1")
        self.assertEqual(
            FakeMCP.calls[-1]["arguments"],
            {"person": "bob", "question": "Done?", "choices": ["done", "not yet"], "due": "2026-12-24", "key": "k-1"},
        )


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

    def test_questions_are_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            b = blocks.LocalBlocks(d, out=io.StringIO())
            b.ask_person("alice", "Why?", key="k")
            self.assertEqual(b.questions(), [{"person": "alice", "question": "Why?", "choices": None, "due": None, "key": "k"}])


class CleanTest(unittest.TestCase):
    def test_clean_drops_control_characters_and_caps_length(self):
        self.assertEqual(blocks.clean("a\x00b‮c\nd", 100), "abc\nd")
        self.assertEqual(blocks.clean("x" * 10, 4), "xxx…")
        self.assertEqual(blocks.clean(None, 4), "")


if __name__ == "__main__":
    unittest.main()
