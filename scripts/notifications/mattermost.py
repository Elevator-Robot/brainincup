"""GitHub event notifications. Standard library only; never executes PR content."""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REVIEW_WORKFLOW = ".github/workflows/mattermost-review-events.yml"
REVIEW_ACTIONS = {
    "pull_request_review": {"submitted", "edited", "dismissed"},
    "pull_request_review_comment": {"created", "edited", "deleted"},
}
PR_ACTIONS = {
    "opened", "edited", "reopened", "synchronize", "closed", "ready_for_review",
    "converted_to_draft", "assigned", "unassigned", "labeled", "unlabeled",
    "review_requested", "review_request_removed", "locked", "unlocked",
    "auto_merge_enabled", "auto_merge_disabled", "enqueued", "dequeued",
    "milestoned", "demilestoned",
}


def text(value, limit=1800):
    """Render external text literally and prevent accidental Mattermost mentions."""
    value = str("" if value is None else value).replace("\r", "").strip()
    if len(value) > limit:
        value = value[:limit].rstrip() + "…"
    value = value.replace("@", "@\u200b")
    return re.sub(r"([\\`*_{}\[\]<>!|])", r"\\\1", value)


def field(title, value, short=True):
    return {"title": title, "value": text(value, 500) or "—", "short": short}


def card(title, url, fields, body="", color="#76d9e8"):
    return {
        "text": f"### {title}",
        "attachments": [{
            "color": color,
            "title": "View on GitHub",
            "title_link": url,
            "text": text(body),
            "fields": fields,
        }],
    }


def pr_card(repo, pr, action, actor, body=None, extra=None):
    number = int(pr["number"])
    title = f"{action} · #{number} {text(pr['title'], 220)}"
    fields = [
        field("Repository", repo), field("Actor", actor),
        field("PR author", (pr.get("user") or {}).get("login")),
        field("State", "merged" if pr.get("merged") else "draft" if pr.get("draft") else pr.get("state")),
    ]
    head, base = pr.get("head") or {}, pr.get("base") or {}
    if head or base:
        fields.append(field("Branches", f"{head.get('label', head.get('ref', '?'))} → {base.get('ref', '?')}", False))
    if "changed_files" in pr:
        fields.append(field("Changes", f"{pr['changed_files']} files · +{pr.get('additions', 0)} / −{pr.get('deletions', 0)}"))
    if "commits" in pr:
        fields.append(field("Commits", pr["commits"]))
    if head.get("sha"):
        fields.append(field("Head commit", head["sha"][:12]))
    if pr.get("merged") and pr.get("merge_commit_sha"):
        fields.append(field("Merge commit", pr["merge_commit_sha"][:12]))
    if pr.get("labels"):
        fields.append(field("Labels", ", ".join(label["name"] for label in pr["labels"])))
    fields.extend(extra or [])
    return card(title, f"https://github.com/{repo}/pull/{number}", fields,
                pr.get("body") if body is None else body,
                "#b294ff" if pr.get("merged") else "#76d9e8")


def review_notification(payload, repo, github):
    run = payload["workflow_run"]
    if run.get("conclusion") != "success" or run.get("name") != "Mattermost PR review events":
        return None
    if run.get("path", "").split("@", 1)[0] != REVIEW_WORKFLOW:
        raise ValueError("Unexpected review workflow path")
    match = re.fullmatch(
        r"mattermost-review:(pull_request_review|pull_request_review_comment):([a-z_]+):([1-9]\d*):([1-9]\d*)",
        run.get("display_title", ""),
    )
    if not match:
        raise ValueError("Invalid review event reference")
    event, action, number, object_id = match.groups()
    if event != run.get("event") or action not in REVIEW_ACTIONS[event]:
        raise ValueError("Review event does not match the source workflow")
    associated = run.get("pull_requests") or []
    if associated and int(number) not in [pr["number"] for pr in associated]:
        raise ValueError("Review refers to an unrelated pull request")
    # A fork workflow's title is untrusted metadata. Fetch content from fixed
    # GitHub API routes, never an artifact, URL, or executable supplied by it.
    pr = github(f"/repos/{repo}/pulls/{number}")
    if pr["number"] != int(number):
        raise ValueError("Unexpected pull request response")
    actor = (run.get("actor") or {}).get("login", "GitHub")
    if event == "pull_request_review":
        review = github(f"/repos/{repo}/pulls/{number}/reviews/{object_id}")
        extra = [field("Reviewer", (review.get("user") or {}).get("login")),
                 field("Review result", review.get("state", "").replace("_", " "))]
        return pr_card(repo, pr, f"Review {action}", actor,
                       body=review.get("body") or "No review text.", extra=extra)
    if action == "deleted":
        # GitHub no longer serves deleted comments. The PR and comment ID still
        # identify the event without inventing deleted contents.
        comment = {}
    else:
        comment = github(f"/repos/{repo}/pulls/comments/{object_id}")
        if comment.get("pull_request_url") != f"https://api.github.com/repos/{repo}/pulls/{number}":
            raise ValueError("Review comment belongs to another pull request")
    extra = [field("Comment ID", object_id)]
    if comment.get("path"):
        extra.append(field("File", f"{comment['path']}:{comment.get('line') or comment.get('original_line') or '?'}", False))
    return pr_card(repo, pr, f"Review comment {action}", actor,
                   body=comment.get("body") or "Comment deleted; its contents are no longer available.",
                   extra=extra)


def notification(event, payload, repo, actor, github):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("Invalid repository")
    if (payload.get("repository") or {}).get("full_name", repo).lower() != repo.lower():
        raise ValueError("Event belongs to a different repository")
    actor = (payload.get("sender") or {}).get("login", actor)
    if event == "pull_request_target":
        action = payload.get("action")
        if action not in PR_ACTIONS:
            return None
        pr = payload["pull_request"]
        description = {
            "opened": "New draft PR" if pr.get("draft") else "New PR",
            "synchronize": "PR updated with new commits",
            "ready_for_review": "PR ready for review",
            "converted_to_draft": "PR converted to draft",
        }.get(action, "PR " + action.replace("_", " "))
        if action == "closed" and pr.get("merged"):
            description = "Merged into " + text((pr.get("base") or {}).get("ref", "?"), 100)
        extra = []
        for key, label, value_key in [
            ("label", "Label", "name"), ("assignee", "Assignee", "login"),
            ("requested_reviewer", "Requested reviewer", "login"),
            ("requested_team", "Review team", "name"), ("milestone", "Milestone", "title"),
        ]:
            if payload.get(key):
                extra.append(field(label, payload[key].get(value_key)))
        changes = payload.get("changes") or {}
        if changes:
            extra.append(field("Edited fields", ", ".join(changes), False))
        if (changes.get("title") or {}).get("from"):
            extra.append(field("Previous title", changes["title"]["from"], False))
        if action == "synchronize":
            extra.append(field("Commit range", f"{payload.get('before', '?')[:12]} → {payload.get('after', '?')[:12]}", False))
        return pr_card(repo, pr, description, actor, extra=extra)
    if event == "issue_comment":
        issue = payload["issue"]
        if not issue.get("pull_request") or payload.get("action") not in {"created", "edited", "deleted"}:
            return None
        pr = github(f"/repos/{repo}/pulls/{int(issue['number'])}")
        comment = payload["comment"]
        return pr_card(repo, pr, "PR comment " + payload["action"], actor,
                       body=comment.get("body") or "No comment text.",
                       extra=[field("Comment author", (comment.get("user") or {}).get("login")),
                              field("Comment ID", comment["id"])])
    if event == "workflow_run":
        return review_notification(payload, repo, github)
    if event == "push":
        if payload.get("ref") != "refs/heads/main" or payload.get("deleted"):
            return None
        before, after = payload.get("before", ""), payload.get("after", "")
        if not all(re.fullmatch(r"[0-9a-f]{40,64}", sha) for sha in [before, after]):
            raise ValueError("Invalid main commit range")
        commits = payload.get("commits") or [payload.get("head_commit")]
        commits = [commit for commit in commits if commit]
        lines = [f"{commit['id'][:12]} · {commit['message'].splitlines()[0]} · {(commit.get('author') or {}).get('name', 'unknown author')}"
                 for commit in commits[:10]]
        if len(commits) > 10:
            lines.append(f"…and {len(commits) - 10} more commits; see the comparison.")
        fields = [field("Repository", repo), field("Actor", actor),
                  field("Branch", "main"), field("Commits in push", len(commits)),
                  field("Commit range", f"{before[:12]} → {after[:12]}", False)]
        if payload.get("forced"):
            fields.append(field("Update type", "Force push"))
        return card("Main updated · " + text(repo), f"https://github.com/{repo}/compare/{before}...{after}",
                    fields, "\n".join(lines), "#b294ff")
    if event == "workflow_dispatch":
        return card("Brain in Cup GitHub notifications · connection test",
                    f"https://github.com/{repo}/actions",
                    [field("Repository", repo), field("Triggered by", actor)],
                    "Notifications are connected for PR lifecycle changes, new commits, comments, reviews, and updates to main.")
    return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def github_get(path):
    request = urllib.request.Request("https://api.github.com" + path, headers={
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError):
        raise RuntimeError("Could not load notification details from GitHub") from None


def deliver(url, message, opener=None, sleep=time.sleep):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or not parsed.path.startswith("/hooks/"):
        raise ValueError("Mattermost webhook secret is missing or invalid")
    opener = opener or urllib.request.build_opener(NoRedirect)
    request = urllib.request.Request(url, data=json.dumps(message).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    for attempt in range(3):
        try:
            with opener.open(request, timeout=20) as response:
                if response.read(100).strip() != b"ok":
                    raise RuntimeError("Mattermost did not acknowledge the notification")
                return
        except urllib.error.HTTPError as error:
            if error.code != 429 and error.code < 500:
                raise RuntimeError(f"Mattermost rejected the notification (HTTP {error.code})") from None
        except (urllib.error.URLError, TimeoutError):
            pass
        if attempt < 2:
            sleep(2 ** (attempt + 1))
    # Never put the webhook URL, its secret path, or request headers in logs.
    raise RuntimeError("Mattermost delivery failed after three attempts")


def main():
    event = os.environ["GITHUB_EVENT_NAME"]
    payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    message = notification(event, payload, os.environ["GITHUB_REPOSITORY"],
                           os.environ["GITHUB_ACTOR"], github_get)
    if message is None:
        print("No relevant PR/main notification for this event.")
        return
    deliver(os.environ.get("MATTERMOST_WEBHOOK_URL", ""), message)
    print(f"Delivered {event} notification to Mattermost.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, RuntimeError) as error:
        print(f"Notification failed: {error}", file=sys.stderr)
        sys.exit(1)
