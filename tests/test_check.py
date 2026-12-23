"""Tests of scripts/check.py, the validator CI runs on every workflow folder."""

import os
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check  # noqa: E402

SKILL = "---\nname: demo\ndescription: Says hello.\n---\n\n# Demo\n"
SPEC = "task: run\ntriggers:\n  - kind: schedule\n"
PIXI = '[workspace]\nname = "demo"\n\n[tasks]\nrun = "python run.py"\n'


class FolderTest(unittest.TestCase):
    def folder(self, files):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = pathlib.Path(d.name) / "demo"
        path.mkdir()
        base = {"SKILL.md": SKILL, "workflow.yaml": SPEC, "pixi.toml": PIXI, "pixi.lock": "version: 6\n"}
        base.update(files)
        for name, text in base.items():
            if text is None:
                continue
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_text(text)
        return path

    def errors(self, **files):
        return check.check_folder(self.folder({k.replace("__", "."): v for k, v in files.items()}))

    def test_a_complete_folder_passes(self):
        self.assertEqual(self.errors(), [])

    def test_every_required_file(self):
        self.assertIn("pixi.lock: missing", self.errors(pixi__lock=None))
        self.assertIn("workflow.yaml: missing", self.errors(workflow__yaml=None))

    def test_skill_front_matter(self):
        self.assertTrue(any("front matter" in e for e in self.errors(SKILL__md="# no front matter\n")))
        self.assertTrue(any("name" in e for e in self.errors(SKILL__md="---\nname: Demo_1\ndescription: x\n---\n")))
        self.assertTrue(any("folder" in e for e in self.errors(SKILL__md="---\nname: other\ndescription: x\n---\n")))
        self.assertTrue(any("description" in e for e in self.errors(SKILL__md="---\nname: demo\n---\n")))
        self.assertTrue(any("twice" in e for e in self.errors(SKILL__md="---\nname: demo\nname: demo\ndescription: x\n---\n")))
        self.assertTrue(any("hidden" in e for e in self.errors(SKILL__md="---\nname: demo\ndescription: a​b\n---\n")))

    def test_spec_fields(self):
        self.assertTrue(any("task" in e for e in self.errors(workflow__yaml="triggers:\n  - kind: schedule\n")))
        self.assertTrue(any("trigger" in e for e in self.errors(workflow__yaml="task: run\ntriggers: []\n")))
        self.assertTrue(any("'TASK'" in e for e in self.errors(workflow__yaml=SPEC + "TASK: run\n")))
        self.assertTrue(any("kind" in e for e in self.errors(workflow__yaml="task: run\ntriggers:\n  - kind: webhook\n")))
        self.assertTrue(any("timeZone" in e for e in self.errors(workflow__yaml="task: run\ntriggers:\n  - kind: schedule\n    cron: '0 8 * * *'\n")))
        self.assertTrue(any("[tasks]" in e for e in self.errors(workflow__yaml="task: other\ntriggers:\n  - kind: schedule\n")))

    def test_inputs_and_access(self):
        bad_input = SPEC + "inputs:\n  - name: 1x\n    type: text\n"
        errs = self.errors(workflow__yaml=bad_input)
        self.assertTrue(any("inputs[0].name" in e for e in errs))
        self.assertTrue(any("inputs[0].type" in e for e in errs))
        self.assertTrue(any("default" in e for e in self.errors(workflow__yaml=SPEC + "inputs:\n  - name: n\n    type: integer\n    default: two\n")))
        access = SPEC + "access:\n  calls: [github__get_me, Bad]\n  rules:\n    - template: max-calls-per-run\n      params: {tool: slack__post, n: 1}\n"
        self.assertTrue(any("Bad" in e for e in self.errors(workflow__yaml=access)))
        unlisted = access.replace(", Bad]", "]")
        self.assertTrue(any("slack__post" in e for e in self.errors(workflow__yaml=unlisted)))

    def test_the_answer_trigger_asking_people_and_a_model(self):
        spec = SPEC + "  - kind: answer\naccess:\n  askPeople: true\nmodel: true\n"
        self.assertEqual(self.errors(workflow__yaml=spec), [])
        cron = "task: run\ntriggers:\n  - kind: answer\n    cron: '0 8 * * *'\n    timeZone: UTC\n"
        self.assertTrue(any("triggers[0]" in e for e in self.errors(workflow__yaml=cron)))
        self.assertTrue(any("askPeople" in e for e in self.errors(workflow__yaml=SPEC + "access:\n  askPeople: yes please\n")))
        self.assertTrue(any("model" in e for e in self.errors(workflow__yaml=SPEC + "model: gpt\n")))
        twice = "task: run\ntriggers:\n  - kind: answer\n  - kind: answer\n"
        self.assertTrue(any("more than once" in e for e in self.errors(workflow__yaml=twice)))

    def test_with_the_answer_trigger_every_input_has_a_default(self):
        spec = "task: run\ntriggers:\n  - kind: answer\ninputs:\n  - {name: key, type: string, default: \"\"}\n  - {name: item, type: string}\n"
        errs = self.errors(workflow__yaml=spec)
        self.assertTrue(any("inputs[1]" in e and "'item'" in e and "default" in e for e in errs), errs)
        self.assertEqual(self.errors(workflow__yaml=spec.replace("type: string}\n", "type: string, default: \"\"}\n")), [])
        scheduled = spec.replace("kind: answer", "kind: schedule")
        self.assertEqual(self.errors(workflow__yaml=scheduled), [])

    def test_a_typed_input_s_default_must_parse_as_its_type(self):
        for kind, bad in [("number", ""), ("integer", ""), ("boolean", ""), ("boolean", "yes")]:
            spec = SPEC + f"inputs:\n  - {{name: n, type: {kind}, default: \"{bad}\"}}\n"
            self.assertTrue(any("inputs[0].default" in e for e in self.errors(workflow__yaml=spec)), (kind, bad))
        spec = SPEC + "inputs:\n  - {name: n, type: number, default: \"0\"}\n  - {name: b, type: boolean, default: \"false\"}\n"
        self.assertEqual(self.errors(workflow__yaml=spec), [])

    def test_trigger_inputs_default_to_empty_text(self):
        spec = SPEC + "inputs:\n  - {name: key, type: string, default: \"\"}\n"
        self.assertEqual(self.errors(workflow__yaml=spec), [])
        self.assertTrue(any("default" in e for e in self.errors(workflow__yaml=SPEC + "inputs:\n  - {name: n, type: integer, default: 7}\n")))

    def test_credential_files_and_links_are_refused(self):
        self.assertTrue(any(".env" in e for e in self.errors(**{".env": "A=1"})))
        self.assertTrue(any("id_rsa" in e for e in self.errors(**{"keys/id_rsa": "x"})))
        path = self.folder({})
        os.symlink("/etc/hosts", path / "hosts")
        self.assertTrue(any("link" in e for e in check.check_folder(path)))

    def test_ignored_folders_are_not_read(self):
        self.assertEqual(self.errors(**{".pixi/envs/default/x.pem": "x"}), [])


class RepositoryTest(unittest.TestCase):
    def test_this_repository_passes(self):
        self.assertEqual(check.check_repo(ROOT), [])


if __name__ == "__main__":
    unittest.main()
