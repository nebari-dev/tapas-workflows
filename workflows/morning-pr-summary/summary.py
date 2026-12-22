"""Each weekday morning: the person's open pull requests and review requests, as one Slack
direct message to themselves.

In Tapas it runs as the person: GitHub and Slack calls go through their connected accounts
(the agent helper adds the credentials). Everything GitHub answers is untrusted: only
github.com links are kept and every title is escaped before it goes to Slack.

    pixi run summary                    # in Tapas: inputs come as JAVO_PARAM_*
    pixi run sample                     # on your machine: the sample results, printed
    pixi run summary --slack-user U0123ABCD --dry-run   # through TAPAS_MCP_URL, printed only
"""

import argparse
import datetime
import json
import re
import sys
import urllib.parse

import blocks

# Tool names as a Tapas install names its connectors by default (<connector>__<tool>).
# An admin may name a connector otherwise: check `tools/list` and change these and
# workflow.yaml together.
SEARCH = "github__search_pull_requests"
SEND = "slack__slack_send_message"
QUERIES = {
    "review": "is:pr is:open archived:false review-requested:@me",
    "mine": "is:pr is:open archived:false author:@me",
}
SECTIONS = [("review", "Waiting for your review"), ("mine", "Yours")]
LIMIT = 20
MEMBER_ID = re.compile(r"^[UW][A-Z0-9]{2,20}$")


def slack(text):
    """Text Slack shows as written: no links, mentions or channel pings from it."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def parse(results):
    """The search results (untrusted) as pull requests with only the fields shown."""
    out = {}
    for section, _ in SECTIONS:
        found = results.get(section) or {}
        items = found.get("items", []) if isinstance(found, dict) else found
        out[section] = [p for p in (pull_request(i) for i in items if isinstance(i, dict)) if p]
    return out


def pull_request(item):
    url = str(item.get("html_url", ""))
    parts = urllib.parse.urlsplit(url)
    path = parts.path.strip("/").split("/")
    if parts.scheme != "https" or parts.netloc != "github.com" or len(path) != 4 or path[2] != "pull":
        return None
    try:
        updated = datetime.date.fromisoformat(str(item.get("updated_at", ""))[:10])
    except ValueError:
        updated = None
    user = item.get("user") if isinstance(item.get("user"), dict) else {}
    return {
        "url": url,
        "ref": f"{path[0]}/{path[1]}#{path[3]}",
        "title": blocks.clean(item.get("title"), 200).replace("\n", " "),
        "author": blocks.clean(user.get("login"), 40),
        "updated": updated,
        "draft": item.get("draft") is True,
    }


def age(updated, today):
    if updated is None:
        return ""
    days = (today - updated).days
    return "updated today" if days <= 0 else "updated yesterday" if days == 1 else f"updated {days} days ago"


def render(prs, today):
    lines = [f"*Pull requests, {today:%a} {today.day} {today:%b}*"]
    if not any(prs.values()):
        return "\n".join(lines + ["No open pull requests and no review requests."])
    for section, title in SECTIONS:
        items = prs[section]
        lines.append(f"\n*{title} ({len(items)})*")
        if not items:
            lines.append("None.")
        for p in items[:LIMIT]:
            label = slack(p["ref"]).replace("|", "")
            words = [slack(p["title"])]
            if p["draft"]:
                words[0] += " (draft)"
            if section == "review" and p["author"]:
                words.append("by " + slack(p["author"]))
            if p["updated"]:
                words.append(age(p["updated"], today))
            lines.append(f"• <{p['url']}|{label}> " + ", ".join(words))
        if len(items) > LIMIT:
            lines.append(f"…and {len(items) - LIMIT} more")
    return "\n".join(lines)


def search(mcp):
    return {s: mcp.call(SEARCH, {"query": q, "sort": "updated", "order": "desc", "perPage": 50})
            for s, q in QUERIES.items()}


def run(mcp, slack_user, today, send=True, b=None):
    """Searches GitHub, renders the message and, with send, sends it to slack_user. With b
    (the building blocks), sets the one line people see for the run."""
    if not MEMBER_ID.match(slack_user or ""):
        raise ValueError("slack_user must be your Slack member ID, such as U0123ABCD "
                         "(Slack: your profile, the three dots, Copy member ID)")
    prs = parse(search(mcp))
    text = render(prs, today)
    if send:
        mcp.call(SEND, {"channel_id": slack_user, "message": text})
        if b:
            b.set_result(sent(prs))
    return text


def sent(prs):
    review, mine = len(prs["review"]), len(prs["mine"])
    return (f"Sent you {review} review request{'s' if review != 1 else ''} and {mine} of your own "
            f"pull request{'s' if mine != 1 else ''} on Slack.")


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--slack-user", default=blocks.inputs("slack_user")["slack_user"])
    ap.add_argument("--from", dest="source", help="a JSON file of search results instead of GitHub")
    ap.add_argument("--dry-run", action="store_true", help="print the message, send nothing")
    args = ap.parse_args(argv)
    today = datetime.date.today()
    if args.source:
        with open(args.source) as f:
            text = render(parse(json.load(f)), today)
    else:
        with blocks.MCP() as mcp:
            text = run(mcp, args.slack_user, today, send=not args.dry_run, b=blocks.connect())
    (blocks.output_dir() / "summary.md").write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
