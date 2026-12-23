"""File a bug or feature request as a GitHub issue, then post its link in a Slack channel.

The draft (kind, title, body, repo, channel, reporter, link) is written by an agent from
the person's own words, as SKILL.md says; this script checks it, files it and posts it.

In a Tapas run (the task `report`), the run's agent (pi, with SKILL.md) drafts from the
`report` input, the owner is asked to approve that exact draft (ask_person), and only their
"file it" (the `answer` trigger) files the issue and posts it.

    pixi run report                                    # in Tapas: draft and ask, or file on approval
    pixi run preview examples/draft.json               # what would go out; sends nothing
    python report.py file DRAFT.json                   # file and post through TAPAS_MCP_URL
    python report.py slack DRAFT.json --issue-url URL  # post only, once an approved issue exists
"""

import argparse
import datetime
import json
import pathlib
import re
import secrets
import sys
import urllib.parse

import blocks

HERE = pathlib.Path(__file__).resolve().parent

# Tool names as a Tapas install names its connectors by default (<connector>__<tool>).
# If an admin named a connector otherwise, change these and workflow.yaml together.
ISSUE = "github__issue_write"
SEND = "slack__slack_send_message"
KINDS = {"bug": ("bug", "bug report"), "feature": ("enhancement", "feature request")}
REPO = re.compile(r"^([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})$")
BODY = 1700      # the whole draft fits the approval question's context (2000)
RUN_KEY = re.compile(r"^[a-z0-9]{1,32}$")
APPROVE = ["file it", "cancel"]
DRAFT = ("Draft the issue for the report below, as step 2 of the agent's steps in SKILL.md says, "
         "without asking anyone anything and without inventing facts the report does not give. "
         "End your answer with only this JSON: {\"kind\": \"bug or feature\", \"title\": \"...\", "
         "\"body\": \"Markdown\"}.")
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
    body = blocks.clean(draft.get("body"), BODY + 1)
    if not body:
        raise ValueError("body must say what happened or what is missing")
    if len(body) > BODY:
        raise ValueError(f"body must be at most {BODY} characters, so the person approving it sees all of it")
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


def start(b, agent, text, repo, channel, reporter, today, report_id=None):
    """The agent drafts from the person's words; the owner is asked to approve that exact
    draft. Nothing goes out here."""
    text = blocks.clean(text, 8000)
    if not text:
        raise ValueError("report must say, in plain words, what is broken or missing")
    reporter = blocks.clean(reporter, 80).replace("\n", " ") or b.owner_name()
    got = agent(DRAFT, {"report": text, "reporter": reporter})
    if not isinstance(got, dict):
        raise ValueError("the agent's draft is not an object with kind, title and body")
    draft = {"kind": got.get("kind"), "title": got.get("title", ""), "body": got.get("body", ""),
             "repo": repo, "channel": check_channel(channel), "reporter": reporter, "link": ""}
    i = issue(draft)
    report_id = report_id or secrets.token_hex(4)
    b.state_set(f"report:{report_id}", draft, rev=0)  # saved first: the answer may come back at once
    b.ask_person(
        "owner",
        f"File this {KINDS[draft['kind']][1]} in {i['owner']}/{i['repo']} and post its link in Slack "
        f"({draft['channel']})?",
        context=blocks.clean(f"{i['title']}\n\n{i['body']}", blocks.CONTEXT),
        choices=APPROVE,
        due=(today + datetime.timedelta(days=7)).isoformat(),
        key=report_id,
    )
    b.set_result(f"Drafted \u201c{i['title']}\u201d; waiting for your approval.")
    return report_id


def on_answer(b, key, answer, status):
    """The draft to file and post when the owner chose "file it", else None. Either way the
    draft is no longer kept."""
    draft = b.state_get(f"report:{key}") if RUN_KEY.match(key or "") else None
    if not isinstance(draft, dict):
        print(f"No draft waits on the key {blocks.clean(key, 80)!r}; nothing sent.")
        b.set_result("Nothing to do: no draft is waiting on that answer.")
        return None
    b.state_delete(f"report:{key}")
    if status != "answered" or blocks.clean(answer, 20).lower() != APPROVE[0]:
        print("Not approved: nothing was filed or posted.")
        b.set_result("Not filed: you chose cancel." if status == "answered" else
                     "Not filed: you declined it." if status == "declined" else
                     "Not filed: the draft was not approved in time.")
        return None
    return draft


def file_approved(b, mcp, draft):
    """Files and posts an approved draft, then tells the owner where it is (nothing to answer)."""
    url = file(mcp, draft)
    if url:
        b.tell_person("owner", blocks.clean(f"Filed your {KINDS[draft['kind']][1]}: {url}, and posted it in "
                                            f"Slack ({draft['channel']}).", blocks.QUESTION))
        b.set_result(f"Filed {url} and posted it in Slack ({draft['channel']}).")
    else:
        b.set_result("The issue waits for approval; nothing posted yet.")
    return url


def run():
    """A Tapas run: an approval (the answer trigger) files; otherwise the agent drafts."""
    given = blocks.inputs("report", "repo", "channel", "reporter", "key", "answer", "status")
    b = blocks.connect()
    if given["key"]:
        draft = on_answer(b, given["key"], given["answer"], given["status"] or "answered")
        if draft:
            with blocks.MCP() as mcp:
                url = file_approved(b, mcp, draft)
            print(f"Filed {url} and posted it." if url else "Not filed.")
    else:
        try:
            report_id = start(b, lambda instructions, data: blocks.agent(instructions, data, HERE,
                                                                         wants="the issue's draft"),
                              given["report"], given["repo"], given["channel"], given["reporter"],
                              datetime.date.today())
        except blocks.AgentUnavailable as e:
            return blocks.stop(b, e)
        except ValueError as e:
            return blocks.refuse(b, e)
        print(f"Drafted; waiting for your approval on your Activity page (key {report_id}).")
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["preview", "file", "slack"])
    ap.add_argument("draft", nargs="?", help="the draft, a JSON file")
    ap.add_argument("--issue-url")
    args = ap.parse_args(argv)
    if args.command is None:
        return run()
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
