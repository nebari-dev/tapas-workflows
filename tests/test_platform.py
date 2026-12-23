"""Runs workflows the way PowerShift does: each run's parameters are the inputs it is given,
else their defaults, as text; typed ones must parse, as PowerShift's runner parses them. An
answer-started run is given only key, answer and status.

These tests run each approval workflow's own script, start to answer, with the local
building blocks (in a folder of their own), so a workflow whose answer runs PowerShift
would refuse (ParametersInvalid) fails here.
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))

import blocks  # noqa: E402

FLOWS = {
    "purchase-approval": ("purchase.py", {"item": "A standing desk", "amount": "200", "reason": "My back.",
                                          "manager": "bob", "finance": "carol"}),
    "release-signoff": ("signoff.py", {"release": "v2.0", "people": "alice,bob"}),
    "conference-approval": ("conference.py", {"conference": "Example Conf 2027", "start_date": "2027-03-10",
                                              "end_date": "2027-03-12", "cost": "1800", "justification": "A talk.",
                                              "manager": "bob", "division_head": "carol", "hr": "erin"}),
}


def declared(folder):
    return yaml.safe_load((ROOT / "workflows" / folder / "workflow.yaml").read_text()).get("inputs", [])


class ParamsTest(unittest.TestCase):
    """blocks.platform_params gives a run its parameters as PowerShift does."""

    INPUTS = [{"name": "item", "type": "string", "default": ""}, {"name": "amount", "type": "number", "default": "0"},
              {"name": "urgent", "type": "boolean", "default": "false"}, {"name": "key", "type": "string", "default": ""}]

    def test_given_values_else_defaults_as_text(self):
        env = blocks.platform_params(self.INPUTS, {"key": "p1:1", "amount": "12.5"})
        self.assertEqual(env, {"JAVO_PARAM_ITEM": "", "JAVO_PARAM_AMOUNT": "12.5", "JAVO_PARAM_URGENT": "false",
                               "JAVO_PARAM_KEY": "p1:1"})

    def test_an_input_with_no_value_or_a_value_of_the_wrong_type_is_refused(self):
        with self.assertRaisesRegex(blocks.ParametersInvalid, "amount"):
            blocks.platform_params([{"name": "amount", "type": "number"}], {})
        with self.assertRaisesRegex(blocks.ParametersInvalid, "amount"):
            blocks.platform_params([{"name": "amount", "type": "number", "default": ""}], {})
        with self.assertRaisesRegex(blocks.ParametersInvalid, "urgent"):
            blocks.platform_params(self.INPUTS, {"urgent": "yes"})
        with self.assertRaisesRegex(blocks.ParametersInvalid, "nope"):
            blocks.platform_params(self.INPUTS, {"nope": "1"})


class EveryWorkflowTest(unittest.TestCase):
    def test_every_answer_run_and_every_bare_manual_run_has_valid_parameters(self):
        for folder in sorted(p.name for p in (ROOT / "workflows").iterdir() if p.is_dir()):
            spec = yaml.safe_load((ROOT / "workflows" / folder / "workflow.yaml").read_text())
            if not any(t["kind"] == "answer" for t in spec["triggers"]):
                continue
            with self.subTest(folder):
                blocks.platform_params(spec.get("inputs", []), {"key": "x:1", "answer": "Approve", "status": "answered"})
                blocks.platform_params(spec.get("inputs", []), {})


class FlowTest(unittest.TestCase):
    """Each approval flow: a manual run without the request is refused in one sentence, a manual
    run with it asks someone, and the run the answer starts (key, answer and status only) goes on."""

    def run_script(self, folder, script, given, cwd, trigger="manual"):
        env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "TAPAS_LOCAL_TRIGGER": trigger,
               **blocks.platform_params(declared(folder), given)}
        return subprocess.run([sys.executable, str(ROOT / "workflows" / folder / script)], cwd=cwd, env=env,
                              capture_output=True, text=True, timeout=60)

    def check(self, folder):
        script, request = FLOWS[folder]
        with tempfile.TemporaryDirectory() as d:
            cwd = pathlib.Path(d)
            empty = self.run_script(folder, script, {}, cwd)
            self.assertEqual(empty.returncode, 1, empty.stderr)
            self.assertNotIn("Traceback", empty.stderr)
            refusal = (cwd / ".local" / "result.txt").read_text()
            self.assertTrue(refusal.endswith(".") and "\n" not in refusal, refusal)
            self.assertFalse((cwd / ".local" / "questions.jsonl").exists())

            started = self.run_script(folder, script, request, cwd)
            self.assertEqual(started.returncode, 0, started.stderr)
            asked = [json.loads(line) for line in (cwd / ".local" / "questions.jsonl").read_text().splitlines()]
            self.assertTrue(asked)

            answered = self.run_script(folder, script, {"key": asked[0]["key"], "answer": "Approve",
                                                        "status": "answered"}, cwd, trigger="answer")
            self.assertEqual(answered.returncode, 0, answered.stderr)
            self.assertNotEqual((cwd / ".local" / "result.txt").read_text(), "")
            self.assertNotIn("Nothing to do", (cwd / ".local" / "result.txt").read_text())

    def test_purchase_approval(self):
        self.check("purchase-approval")

    def test_release_signoff(self):
        self.check("release-signoff")

    def test_conference_approval(self):
        self.check("conference-approval")

    def test_conference_approval_s_scheduled_run_reminds(self):
        with tempfile.TemporaryDirectory() as d:
            cwd = pathlib.Path(d)
            done = self.run_script("conference-approval", "conference.py", {}, cwd, trigger="schedule")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual((cwd / ".local" / "result.txt").read_text(), "Nothing to remind.")


if __name__ == "__main__":
    unittest.main()
