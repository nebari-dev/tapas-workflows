"""Checks every folder under workflows/ the way Tapas reads a workflow folder.

workflow.yaml is validated against schemas/workflow.schema.json (Tapas's schema, vendored and
extended with the fields Tapas's spec adds: the answer trigger, access.askPeople and model),
then against the rules a schema cannot say (the task is in pixi.toml, each trigger kind and
input once, a default of the input's type, a rule's tool on the call list). SKILL.md's front
matter is checked as Tapas reads it, and a folder may hold no credential files or links.
Whether pixi.lock is in sync with pixi.toml is `pixi lock --check`'s job, in CI.

Usage: python scripts/check.py [folder ...]   (default: every folder under workflows/)
"""

import fnmatch
import json
import pathlib
import re
import sys
import tomllib
import unicodedata

import jsonschema
import yaml

NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
INTEGER = re.compile(r"^-?[0-9]+$")
NUMBER = re.compile(r"^-?[0-9]+([.][0-9]+)?$")
# Files that usually hold credentials, as Tapas refuses them on publish (and a few more).
CREDENTIALS = [".env", ".env.*", "*.env", "id_rsa", "id_rsa.*", "id_ed25519", "id_ed25519.*", "id_ecdsa", "id_dsa",
               "*.pem", "*.key", "*.p12", "*.pfx", ".netrc", "_netrc", ".npmrc", ".pypirc", "credentials.json",
               "token.json", "*.keystore"]
SKIP_DIRS = {".git", ".pixi", ".local", "__pycache__"}


class UniqueKeyLoader(yaml.SafeLoader):
    """A YAML loader that refuses a key given twice: another reader must not see another value."""


def _mapping(loader, node, deep=False):
    keys = set()
    for k, _ in node.value:
        key = loader.construct_object(k, deep=deep)
        if key in keys:
            raise yaml.constructor.ConstructorError(None, None, f"key {key!r} is given twice", k.start_mark)
        keys.add(key)
    return loader.construct_mapping(node, deep)


UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load_yaml(text):
    return yaml.load(text, Loader=UniqueKeyLoader)


def visible(text):
    """No control, format (zero-width, bidirectional), private-use or unassigned characters."""
    return all(c in "\n\t" or unicodedata.category(c) not in {"Cc", "Cf", "Co", "Cn", "Cs"} for c in text)


def files_of(folder):
    """Every file Tapas would bundle (it also leaves out what .gitignore lists; this checks those too)."""
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]) or (path.is_dir() and rel.name in SKIP_DIRS):
            continue
        if path.is_symlink() or path.is_file():
            yield rel, path


def check_skill(folder, errors):
    text = (folder / "SKILL.md").read_text().replace("\r\n", "\n")
    if not text.startswith("---\n"):
        errors.append("SKILL.md: starts with front matter between --- lines")
        return
    head, sep, _ = text[4:].partition("\n---\n")
    if not sep and not text.endswith("\n---"):
        errors.append("SKILL.md: front matter has no closing --- line")
        return
    try:
        fm = load_yaml(head)
    except yaml.YAMLError as e:
        errors.append(f"SKILL.md: front matter: {str(e).splitlines()[0]} ({' '.join(str(e).split())})")
        return
    if not isinstance(fm, dict):
        errors.append("SKILL.md: front matter is a mapping")
        return
    name, desc = fm.get("name"), fm.get("description")
    if not isinstance(name, str) or len(name) > 64 or not NAME.match(name):
        errors.append(f"SKILL.md: name {name!r} must be 1 to 64 lowercase letters, digits and single hyphens")
    elif name != folder.name:
        errors.append(f"SKILL.md: name {name!r} must be the folder's name, {folder.name!r}")
    if not isinstance(desc, str) or not 1 <= len(desc) <= 1024:
        errors.append("SKILL.md: description must be 1 to 1024 characters")
    elif not visible(desc):
        errors.append("SKILL.md: description has hidden or control characters")


SCHEMA = json.loads((pathlib.Path(__file__).resolve().parents[1] / "schemas" / "workflow.schema.json").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)


def where(path):
    """A JSON path as workflow.yaml's fields read: triggers[0].kind."""
    out = ""
    for part in path:
        out += f"[{part}]" if isinstance(part, int) else ("." if out else "") + str(part)
    return out


def check_spec(folder, errors):
    try:
        spec = load_yaml((folder / "workflow.yaml").read_text())
    except yaml.YAMLError as e:
        errors.append(f"workflow.yaml: {' '.join(str(e).split())}")
        return
    found = sorted(VALIDATOR.iter_errors(spec), key=lambda e: list(map(str, e.absolute_path)))
    for e in found:
        errors.append(f"workflow.yaml: {where(e.absolute_path) or 'the file'}: {e.message}")
    if found:
        return
    # What the schema cannot say, as Tapas checks it.
    check_task(folder, spec["task"], errors)
    kinds = [t["kind"] for t in spec["triggers"]]
    for i, t in enumerate(spec["triggers"]):
        if kinds.index(t["kind"]) != i:
            errors.append(f"workflow.yaml: triggers[{i}].kind {t['kind']!r} is listed more than once")
        if t.get("cron") and len(t["cron"].split()) != 5:
            errors.append(f"workflow.yaml: triggers[{i}].cron must have five fields")
    names = set()
    on_answer = "answer" in kinds
    for i, item in enumerate(spec.get("inputs", [])):
        if item["name"] in names:
            errors.append(f"workflow.yaml: inputs[{i}].name {item['name']!r} is listed more than once")
        names.add(item["name"])
        if on_answer and "default" not in item:
            # A run the answer trigger starts is given only key, answer and status: every
            # other input comes from its default, so one with none cannot run.
            errors.append(f"workflow.yaml: inputs[{i}] {item['name']!r} needs a default: the answer trigger's "
                          "runs give only key, answer and status")
        if "default" not in item:
            continue
        default = item["default"]
        # PowerShift parses typed parameters as text (Go's ParseInt, ParseFloat, ParseBool):
        # an empty default is not a number or a boolean, and the run would be refused.
        ok = {"integer": INTEGER.match(default), "number": NUMBER.match(default),
              "boolean": default in ("true", "false")}.get(item["type"], True)
        if not ok:
            errors.append(f"workflow.yaml: inputs[{i}].default must be a {item['type']}, such as "
                          f"{ {'integer': '0', 'number': '0', 'boolean': 'false'}[item['type']]!r}")
        if not visible(item.get("description", "")):
            errors.append(f"workflow.yaml: inputs[{i}].description has hidden or control characters")
    calls = spec.get("access", {}).get("calls", [])
    for i, r in enumerate(spec.get("access", {}).get("rules", [])):
        if r["params"]["tool"] not in calls:
            errors.append(f"workflow.yaml: access.rules[{i}].params.tool {r['params']['tool']!r} "
                          "names no call of access.calls")


def check_task(folder, task, errors):
    try:
        tasks = tomllib.loads((folder / "pixi.toml").read_text()).get("tasks", {})
    except tomllib.TOMLDecodeError as e:
        errors.append(f"pixi.toml: {e}")
        return
    if task not in tasks:
        errors.append(f"pixi.toml: [tasks] has no task {task!r}, the task workflow.yaml runs")


def check_folder(folder):
    folder = pathlib.Path(folder)
    errors = []
    for rel, path in files_of(folder):
        if path.is_symlink():
            errors.append(f"{rel}: a workflow folder holds only regular files, not links")
        elif any(fnmatch.fnmatch(rel.name, p) for p in CREDENTIALS):
            errors.append(f"{rel}: looks like a credentials file; keep it out of the folder")
    required = ["SKILL.md", "workflow.yaml", "pixi.toml", "pixi.lock"]
    for name in required:
        if not (folder / name).is_file():
            errors.append(f"{name}: missing")
    if errors:
        return errors
    check_skill(folder, errors)
    check_spec(folder, errors)
    return errors


def check_repo(root):
    """Every workflow folder, and each copy of shared/blocks.py the same as the original."""
    root = pathlib.Path(root)
    shared = (root / "shared" / "blocks.py").read_bytes()
    errors = []
    folders = sorted(p for p in (root / "workflows").iterdir() if p.is_dir())
    if not folders:
        errors.append("workflows/: no workflow folders")
    for folder in folders:
        errors += [f"{folder.relative_to(root)}/{e}" for e in check_folder(folder)]
        copy = folder / "blocks.py"
        if copy.exists() and copy.read_bytes() != shared:
            errors.append(f"{copy.relative_to(root)}: differs from shared/blocks.py; copy it again")
    return errors


def main(argv):
    root = pathlib.Path(__file__).resolve().parents[1]
    if argv:
        errors = [f"{f}/{e}" for f in argv for e in check_folder(f)]
    else:
        errors = check_repo(root)
    for e in errors:
        print(e)
    if not errors:
        print("Every workflow folder passes.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
