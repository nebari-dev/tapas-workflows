"""File a bug or feature request as a GitHub issue, then post its link in a Slack channel.

The draft (kind, title, body, repo, channel, reporter, link) is written by the person or
their agent, as SKILL.md says. This script checks it, files it and posts it: no model call.

    pixi run report                                    # in Tapas: the run's inputs (JAVO_PARAM_*)
    pixi run preview examples/draft.json               # what would go out; sends nothing
    python report.py file DRAFT.json                   # file and post through TAPAS_MCP_URL
    python report.py slack DRAFT.json --issue-url URL  # post only, once an approved issue exists
"""

import argparse
import json
import re
import sys
import urllib.parse

import blocks

# Tool names as a Tapas install names its connectors by default (<connector>__<tool>).
# If an admin named a connector otherwise, change these and workflow.yaml together.
ISSUE = "github__issue_write"
SEND = "slack__slack_send_message"
KINDS = {"bug": ("bug", "bug report"), "feature": ("enhancement", "feature request")}
REPO = re.compile(r"^([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})$")
CHANNEL = re.compile(r"^[CGD][A-Z0-9]{2,20}$")


def slack(text):
    """Text Slack shows as written: no links, mentions or channel pings from it."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def check_channel(channel):
    if not CHANNEL.match(channel or ""):
        raise ValueError("channel must be a Slack channel ID such as C0123ABCD (channel details, at the bottom)")
    return channel


def issue(draft):
    """The issue_write arguments for a draft, or ValueError naming the field to fix."""
    kind = draft.get("kind")
    if kind not in KINDS:
        raise ValueError("kind must be bug or feature")
    title = str(draft.get("title", "")).strip()
    if not title or "\n" in title or len(title) > 120 or blocks.clean(title, 120) != title:
        raise ValueError("title must be one line of 1 to 120 visible characters")
    body = blocks.clean(draft.get("body"), 20000)
    if not body:
        raise ValueError("body must say what happened or what is missing")
    m = REPO.match(str(draft.get("repo", "")))
    if not m:
        raise ValueError("repo must be owner/name, such as example-org/widgets")
    link = str(draft.get("link") or "")
    if link and urllib.parse.urlsplit(link).scheme != "https":
        raise ValueError("link must be an https address, or left out")
    reporter = blocks.clean(draft.get("reporter"), 80).replace("\n", " ") or "someone"
    source = f"[PowerShift]({link})" if link else "PowerShift"
    return {
        "method": "create",
        "owner": m.group(1),
        "repo": m.group(2),
        "title": title,
        "body": f"{body}\n\n---\nReported by {reporter} from {source}.",
        "labels": [KINDS[kind][0]],
    }


def issue_ref(draft, url):
    """owner/repo#N for the repository's own issue URL, else ValueError: never link elsewhere."""
    owner, repo = REPO.match(draft["repo"]).groups()
    m = re.match(rf"^https://github\.com/({re.escape(owner)})/({re.escape(repo)})/issues/([0-9]+)$", str(url), re.I)
    if not m:
        raise ValueError(f"the issue's address is not an issue of {owner}/{repo}: {blocks.clean(url, 200)}")
    return f"{owner}/{repo}#{m.group(3)}"


def slack_text(draft, url):
    kind = KINDS[draft["kind"]][1]
    reporter = blocks.clean(draft.get("reporter"), 80).replace("\n", " ") or "someone"
    return f"New {kind} from {slack(reporter)}: <{url}|{issue_ref(draft, url)}> {slack(draft['title'].strip())}"


def file(mcp, draft):
    """Files the issue and posts its link. Answers the issue's URL, or None when the issue
    waits for the person's approval (then nothing is posted yet)."""
    check_channel(draft.get("channel"))
    answer = mcp.call(ISSUE, issue(draft))
    url = answer.get("html_url") or answer.get("url") if isinstance(answer, dict) else None
    if not url:
        approve = answer.get("approveUrl") if isinstance(answer, dict) else None
        print("The issue waits for your approval" + (f": {approve}" if approve else "") +
              ". Once it is filed, post it with: python report.py slack DRAFT.json --issue-url <its address>")
        return None
    post(mcp, draft, url)
    return url


def post(mcp, draft, url):
    mcp.call(SEND, {"channel_id": check_channel(draft.get("channel")), "message": slack_text(draft, url)})


def draft_from_inputs(values):
    return {
        "kind": values["kind"] or "bug",
        "title": values["title"],
        "body": values["details"],
        "repo": values["repo"],
        "channel": values["channel"],
        "reporter": values["reporter"] or "the owner of this workflow",
        "link": values["link"],
    }


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["preview", "file", "slack"])
    ap.add_argument("draft", nargs="?", help="the draft, a JSON file")
    ap.add_argument("--issue-url")
    args = ap.parse_args(argv)
    if args.command is None:
        draft = draft_from_inputs(blocks.inputs("kind", "title", "details", "repo", "channel", "reporter", "link"))
    else:
        with open(args.draft) as f:
            draft = json.load(f)
    if args.command == "preview":
        i = issue(draft)
        check_channel(draft.get("channel"))
        example = f"https://github.com/{i['owner']}/{i['repo']}/issues/0"
        print(f"Issue in {i['owner']}/{i['repo']}, label {i['labels'][0]}:\n\n# {i['title']}\n\n{i['body']}\n")
        print(f"Slack message to {draft['channel']}:\n\n{slack_text(draft, example)}")
        return 0
    with blocks.MCP() as mcp:
        if args.command == "slack":
            post(mcp, draft, args.issue_url)
            print(f"Posted {args.issue_url}")
        else:
            url = file(mcp, draft)
            if url:
                print(f"Filed {url} and posted it to {draft['channel']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
