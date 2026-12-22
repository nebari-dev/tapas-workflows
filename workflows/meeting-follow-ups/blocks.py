"""Tapas building blocks for a workflow's scripts, with the Python standard library only.

In a Tapas run, the agent helper at http://127.0.0.1:7690/mcp offers the person's connector
tools (named <connector>__<tool>) and Tapas's own tools (ask_person, state_*). It adds the
credentials itself: a script never holds a token. MCP is a small client for it.

On your own machine there is no helper: LocalBlocks keeps state in a JSON file and prints
questions instead of asking anyone, so a workflow can be tried with `pixi run`.

This file is the same in every workflow folder (CI checks it against shared/blocks.py):
change it there and copy it.
"""

import json
import os
import pathlib
import sys
import unicodedata
import urllib.error
import urllib.request

HELPER_URL = "http://127.0.0.1:7690/mcp"
PROTOCOL = "2025-06-18"


class ToolError(Exception):
    """A tool call that failed or was refused. Do not retry it or work around it."""


def clean(text, limit):
    """Text from a person or a connector, safe to show: no control or hidden characters
    (newlines and tabs kept), at most limit characters. Every answer and connector result
    goes through this before it is shown to anyone."""
    if text is None:
        return ""
    kept = "".join(
        c for c in str(text) if c in "\n\t" or not unicodedata.category(c).startswith(("C", "Zl", "Zp"))
    ).strip()
    return kept if len(kept) <= limit else kept[: limit - 1] + "…"


def inputs(*names):
    """A Tapas run's inputs: each job parameter arrives as JAVO_PARAM_<NAME>."""
    return {n: os.environ.get("JAVO_PARAM_" + n.upper(), "") for n in names}


def in_tapas():
    """Whether this runs in a Tapas run (or with an MCP endpoint named in TAPAS_MCP_URL)."""
    return bool(os.environ.get("JAVO_RUN_DIR") or os.environ.get("TAPAS_MCP_URL"))


def output_dir():
    """Where a run writes what it makes: the run folder in Tapas, ./.local elsewhere."""
    d = pathlib.Path(os.environ.get("JAVO_OUTPUT_DIR") or ".local")
    d.mkdir(parents=True, exist_ok=True)
    return d


class MCP:
    """A minimal MCP client over streamable HTTP: initialize, tools/call, then end the session."""

    def __init__(self, url=None, timeout=120):
        self.url = url or os.environ.get("TAPAS_MCP_URL") or HELPER_URL
        self.timeout = timeout
        self.session = None
        self.next_id = 0
        self._request("initialize", {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "tapas-workflows", "version": "1"},
        })
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def call(self, tool, arguments):
        """Calls a tool and answers its structured content, else its text parsed as JSON,
        else the text. The answer is untrusted: check and clean it before use."""
        result = self._request("tools/call", {"name": tool, "arguments": arguments})
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError"):
            raise ToolError(f"{tool}: {text}")
        if "structuredContent" in result:
            return result["structuredContent"]
        try:
            return json.loads(text)
        except ValueError:
            return text

    def close(self):
        """Ends the session: a person has a limited number of them."""
        if self.session:
            req = urllib.request.Request(self.url, method="DELETE", headers=self._headers())
            try:
                urllib.request.urlopen(req, timeout=self.timeout).close()
            except (urllib.error.URLError, OSError):
                pass
            self.session = None

    def _headers(self):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session:
            h["Mcp-Session-Id"] = self.session
            h["MCP-Protocol-Version"] = PROTOCOL
        return h

    def _request(self, method, params):
        self.next_id += 1
        msg_id = self.next_id
        body, kind = self._send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params})
        for msg in _messages(body, kind):
            if msg.get("id") != msg_id:
                continue
            if "error" in msg:
                raise ToolError(f"{params.get('name', method)}: {msg['error'].get('message', 'error')}")
            return msg.get("result", {})
        raise ToolError(f"{method}: no answer from {self.url}")

    def _send(self, msg):
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode(), headers=self._headers(), method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            self.session = resp.headers.get("Mcp-Session-Id") or self.session
            return resp.read().decode(), resp.headers.get("Content-Type", "")


def _messages(body, kind):
    """The JSON-RPC messages of an answer: one JSON document, or an event stream's data lines."""
    if not body.strip():
        return []
    if "text/event-stream" not in kind:
        msg = json.loads(body)
        return msg if isinstance(msg, list) else [msg]
    out = []
    for event in body.replace("\r\n", "\n").split("\n\n"):
        data = "\n".join(line[5:].lstrip() for line in event.split("\n") if line.startswith("data:"))
        if data:
            out.append(json.loads(data))
    return out


class TapasBlocks:
    """Tapas's building blocks, called through the agent helper.

    ask_person asks a named person (or "owner", the person who installed the workflow) a
    question that they answer on their Activity page. When it is answered, declined or
    overdue, the workflow runs again with the question, the answer and the key as inputs.
    state_* keep JSON values per installed copy of the workflow.
    """

    def __init__(self, mcp):
        self.mcp = mcp

    def ask_person(self, person, question, choices=None, due=None, key=None):
        args = {"person": person, "question": question}
        if choices:
            args["choices"] = list(choices)
        if due:
            args["due"] = due
        if key:
            args["key"] = key
        return self.mcp.call("ask_person", args)

    def state_get(self, key):
        got = self.mcp.call("state_get", {"key": key})
        return got.get("value") if isinstance(got, dict) else None

    def state_set(self, key, value):
        self.mcp.call("state_set", {"key": key, "value": value})

    def state_list(self, prefix=""):
        got = self.mcp.call("state_list", {"prefix": prefix})
        keys = got.get("keys", []) if isinstance(got, dict) else []
        return sorted(k for k in keys if isinstance(k, str) and k.startswith(prefix))

    def state_delete(self, key):
        self.mcp.call("state_delete", {"key": key})


class LocalBlocks:
    """The same building blocks on your own machine: state in <folder>/state.json, questions
    printed and kept in <folder>/questions.jsonl. Answer one with the workflow's `answer`
    command to play the person's part."""

    def __init__(self, folder=".local", out=None):
        self.folder = pathlib.Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.state_file = self.folder / "state.json"
        self.questions_file = self.folder / "questions.jsonl"
        self.out = out or sys.stdout

    def _state(self):
        return json.loads(self.state_file.read_text()) if self.state_file.exists() else {}

    def _save(self, state):
        self.state_file.write_text(json.dumps(state, indent=2, sort_keys=True))

    def ask_person(self, person, question, choices=None, due=None, key=None):
        q = {"person": person, "question": question, "choices": choices, "due": due, "key": key}
        with self.questions_file.open("a") as f:
            f.write(json.dumps(q) + "\n")
        extra = f" [{' / '.join(choices)}]" if choices else ""
        print(f"\nQuestion for {person} (key {key}, due {due}){extra}:\n{question}\n", file=self.out)
        return {"key": key}

    def questions(self):
        if not self.questions_file.exists():
            return []
        return [json.loads(line) for line in self.questions_file.read_text().splitlines() if line]

    def state_get(self, key):
        return self._state().get(key)

    def state_set(self, key, value):
        state = self._state()
        state[key] = json.loads(json.dumps(value))
        self._save(state)

    def state_list(self, prefix=""):
        return sorted(k for k in self._state() if k.startswith(prefix))

    def state_delete(self, key):
        state = self._state()
        state.pop(key, None)
        self._save(state)


def connect():
    """The building blocks for where this runs: Tapas's through the helper, else local ones."""
    if in_tapas():
        mcp = MCP()
        return mcp, TapasBlocks(mcp)
    return None, LocalBlocks()
