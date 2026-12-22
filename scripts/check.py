"""Checks every folder under workflows/ the way Tapas reads a workflow folder.

Tapas publishes no JSON schema for workflow.yaml yet, so this mirrors the rules of its
"Workflow folder" reference page by hand: SKILL.md front matter, workflow.yaml fields,
the task in pixi.toml, pixi.lock present, no credential files and no links. The `answer`
trigger kind is accepted ahead of Tapas (see PENDING_TRIGGERS). Whether pixi.lock is in
sync with pixi.toml is `pixi lock --check`'s job, in CI.

Usage: python scripts/check.py [folder ...]   (default: every folder under workflows/)
"""

import fnmatch
import pathlib
import re
import sys
import tomllib
import unicodedata

import yaml

NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
TASK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,63}$")
PARAM = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
CALL = re.compile(r"^[a-z][a-z0-9]{1,30}__[A-Za-z0-9_.-]+$")
INTEGER = re.compile(r"^-?[0-9]+$")
NUMBER = re.compile(r"^-?[0-9]+([.][0-9]+)?$")
TRIGGERS = {"schedule"}
# Trigger kinds Tapas is adding (feat/workflow-blocks). Accepted here so the workflows that
# need them can be written now; Tapas refuses them until it ships them.
PENDING_TRIGGERS = {"answer"}
TYPES = {"string", "integer", "number", "boolean"}
FIELDS = {
    "": {"task", "triggers", "inputs", "access"},
    "trigger": {"kind", "cron", "timeZone"},
    "input": {"name", "type", "default", "description"},
    "access": {"calls", "rules"},
    "rule": {"template", "params"},
}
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


def unknown(obj, kind, where, errors):
    if not isinstance(obj, dict):
        errors.append(f"workflow.yaml: {where or 'the file'} must be a mapping")
        return True
    for k in obj:
        if k not in FIELDS[kind]:
            errors.append(f"workflow.yaml: unknown field {(where + '.' if where else '') + str(k)!r}")
    return False


def check_spec(folder, errors):
    try:
        spec = load_yaml((folder / "workflow.yaml").read_text())
    except yaml.YAMLError as e:
        errors.append(f"workflow.yaml: {' '.join(str(e).split())}")
        return
    if unknown(spec, "", "", errors):
        return
    task = spec.get("task")
    if not isinstance(task, str) or not TASK.match(task):
        errors.append("workflow.yaml: task is required: a pixi task name (letters, digits, _ . : -, at most 64)")
    else:
        check_task(folder, task, errors)
    check_triggers(spec.get("triggers"), errors)
    check_inputs(spec.get("inputs") or [], errors)
    check_access(spec.get("access") or {}, errors)


def check_task(folder, task, errors):
    try:
        tasks = tomllib.loads((folder / "pixi.toml").read_text()).get("tasks", {})
    except tomllib.TOMLDecodeError as e:
        errors.append(f"pixi.toml: {e}")
        return
    if task not in tasks:
        errors.append(f"pixi.toml: [tasks] has no task {task!r}, the task workflow.yaml runs")


def check_triggers(triggers, errors):
    if not isinstance(triggers, list) or not triggers:
        errors.append("workflow.yaml: at least one trigger is required")
        return
    seen = set()
    for i, t in enumerate(triggers):
        at = f"triggers[{i}]"
        if unknown(t, "trigger", at, errors):
            continue
        kind = t.get("kind")
        if kind not in TRIGGERS | PENDING_TRIGGERS:
            errors.append(f"workflow.yaml: {at}.kind {kind!r} must be one of {sorted(TRIGGERS | PENDING_TRIGGERS)}")
        if kind in seen:
            errors.append(f"workflow.yaml: {at}.kind {kind!r} is listed more than once")
        seen.add(kind)
        if bool(t.get("cron")) != bool(t.get("timeZone")):
            errors.append(f"workflow.yaml: {at}: a suggested cron and timeZone are given together")
        if t.get("cron") and len(str(t["cron"]).split()) != 5:
            errors.append(f"workflow.yaml: {at}.cron must have five fields")


def check_inputs(items, errors):
    if not isinstance(items, list) or len(items) > 32:
        errors.append("workflow.yaml: inputs is a list of at most 32")
        return
    names = set()
    for i, item in enumerate(items):
        at = f"inputs[{i}]"
        if unknown(item, "input", at, errors):
            continue
        name, kind, default = item.get("name"), item.get("type"), item.get("default")
        if not isinstance(name, str) or not PARAM.match(name):
            errors.append(f"workflow.yaml: {at}.name must start with a letter or _ and hold letters, digits and _")
        if name in names:
            errors.append(f"workflow.yaml: {at}.name {name!r} is listed more than once")
        names.add(name)
        if kind not in TYPES:
            errors.append(f"workflow.yaml: {at}.type must be one of {sorted(TYPES)}")
        if default is not None:
            text = str(default).lower() if isinstance(default, bool) else str(default)
            ok = {"integer": INTEGER.match(text), "number": NUMBER.match(text),
                  "boolean": text in ("true", "false")}.get(kind, True)
            if not ok or len(text) > 1024:
                errors.append(f"workflow.yaml: {at}.default must be a {kind}")
        desc = item.get("description", "")
        if not isinstance(desc, str) or len(desc) > 500 or not visible(desc):
            errors.append(f"workflow.yaml: {at}.description is visible text of at most 500 characters")


def check_access(access, errors):
    if unknown(access, "access", "access", errors):
        return
    calls, rules = access.get("calls") or [], access.get("rules") or []
    if len(calls) > 16 or len(rules) > 16:
        errors.append("workflow.yaml: access has at most 16 calls and 16 rules")
    for i, c in enumerate(calls):
        if not isinstance(c, str) or not CALL.match(c) or len(c) > 128:
            errors.append(f"workflow.yaml: access.calls[{i}] {c!r} must be named <connector>__<tool>")
    if len(set(map(str, calls))) != len(calls):
        errors.append("workflow.yaml: access.calls lists a call more than once")
    for i, r in enumerate(rules):
        at = f"access.rules[{i}]"
        if unknown(r, "rule", at, errors):
            continue
        if not r.get("template"):
            errors.append(f"workflow.yaml: {at}.template is required")
        params = r.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("tool"), str):
            errors.append(f"workflow.yaml: {at}.params must be a mapping with a tool")
        elif params["tool"] not in calls:
            errors.append(f"workflow.yaml: {at}.params.tool {params['tool']!r} names no call of access.calls")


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
