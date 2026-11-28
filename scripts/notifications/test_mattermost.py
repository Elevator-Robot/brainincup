import copy
import io
import json
import unittest
import urllib.error
from unittest.mock import Mock

from mattermost import REVIEW_WORKFLOW, deliver, notification

REPO = "Elevator-Robot/brainincup"
PR = {
    "number": 123, "title": "feat(chat): reveal replies", "body": "Summary of the change.",
    "state": "open", "user": {"login": "author"}, "head": {"label": "author:feature", "sha": "a" * 40},
    "base": {"ref": "main"}, "commits": 3, "changed_files": 4, "additions": 50, "deletions": 12,
}


def values(message):
    return {field["title"]: field["value"] for field in message["attachments"][0]["fields"]}


class NotificationsTest(unittest.TestCase):
    def setUp(self):
        self.pr = copy.deepcopy(PR)
        self.github = Mock(return_value=self.pr)

    def notify(self, event, payload):
        return notification(event, payload, REPO, "actor", self.github)

    def test_opened_draft_and_new_commits_include_details(self):
        for action in ["opened", "synchronize"]:
            with self.subTest(action=action):
                message = self.notify("pull_request_target", {"action": action, "pull_request": self.pr,
                                                              "before": "b" * 40, "after": "a" * 40})
                self.assertIn("#123 feat(chat): reveal replies", message["text"])
                self.assertEqual(values(message)["Changes"], "4 files · +50 / −12")
                self.assertEqual(values(message)["Branches"], "author:feature → main")
                self.assertIn("Summary", message["attachments"][0]["text"])
        self.pr["draft"] = True
        self.assertIn("New draft PR", self.notify("pull_request_target", {"action": "opened", "pull_request": self.pr})["text"])
        self.github.assert_not_called()

    def test_edits_identify_changed_fields_and_neutralize_mentions(self):
        self.pr["title"] = "[malicious](https://example.com) @channel"
        self.pr["body"] = "@here ![image](https://example.com/image)"
        message = self.notify("pull_request_target", {"action": "edited", "pull_request": self.pr,
                                                      "changes": {"title": {"from": "Previous title"}, "body": {}}})
        self.assertEqual(values(message)["Previous title"], "Previous title")
        self.assertEqual(values(message)["Edited fields"], "title, body")
        self.assertNotIn("@channel", json.dumps(message, ensure_ascii=False))
        self.assertNotIn("@here", json.dumps(message, ensure_ascii=False))
        self.assertEqual(message["attachments"][0]["title_link"], f"https://github.com/{REPO}/pull/123")
        self.assertIn(r"\[malicious\]", message["text"])

    def test_merge_and_closed_are_distinct(self):
        closed = self.notify("pull_request_target", {"action": "closed", "pull_request": self.pr})
        self.assertIn("PR closed", closed["text"])
        self.pr.update(merged=True, merge_commit_sha="b" * 40)
        merged = self.notify("pull_request_target", {"action": "closed", "pull_request": self.pr})
        self.assertIn("Merged into main", merged["text"])
        self.assertEqual(values(merged)["Merge commit"], "b" * 12)

    def test_assignment_review_request_and_label_changes_are_described(self):
        for action, key, value, label in [
            ("assigned", "assignee", {"login": "reviewer"}, "Assignee"),
            ("review_requested", "requested_team", {"name": "maintainers"}, "Review team"),
            ("unlabeled", "label", {"name": "ready"}, "Label"),
        ]:
            with self.subTest(action=action):
                message = self.notify("pull_request_target", {"action": action, "pull_request": self.pr, key: value})
                self.assertIn(label, values(message))

    def test_only_pr_discussion_comments_are_sent_including_edits_and_deletions(self):
        payload = {"action": "created", "issue": {"number": 123}, "comment": {"id": 5, "body": "A comment"}}
        self.assertIsNone(self.notify("issue_comment", payload))
        self.github.assert_not_called()
        payload["issue"]["pull_request"] = {"url": "ignored"}
        for action in ["created", "edited", "deleted"]:
            payload["action"] = action
            message = self.notify("issue_comment", payload)
            self.assertIn("PR comment " + action, message["text"])
            self.assertEqual(message["attachments"][0]["text"], "A comment")
        self.github.assert_called_with(f"/repos/{REPO}/pulls/123")

    def review(self, event="pull_request_review", action="submitted"):
        return {"workflow_run": {
            "name": "Mattermost PR review events", "path": REVIEW_WORKFLOW,
            "event": event, "conclusion": "success", "actor": {"login": "reviewer"},
            "display_title": f"mattermost-review:{event}:{action}:123:9",
            "pull_requests": [{"number": 123}],
        }}

    def test_reviews_fetch_trusted_details_and_accept_fork_runs_without_pr_list(self):
        for action in ["submitted", "edited", "dismissed"]:
            with self.subTest(action=action):
                self.github.side_effect = [self.pr, {"state": "APPROVED", "body": "Looks good.", "user": {"login": "reviewer"}}]
                payload = self.review(action=action)
                payload["workflow_run"]["pull_requests"] = []
                message = self.notify("workflow_run", payload)
                self.assertIn("Review " + action, message["text"])
                self.assertEqual(values(message)["Actor"], "reviewer")
                self.assertEqual(message["attachments"][0]["text"], "Looks good.")
                self.github.assert_called_with(f"/repos/{REPO}/pulls/123/reviews/9")

    def test_review_comments_include_location_and_handle_deleted_contents(self):
        self.github.side_effect = [self.pr, {"body": "Please rename this.", "path": "src/App.tsx", "line": 12,
                                            "pull_request_url": f"https://api.github.com/repos/{REPO}/pulls/123"}]
        message = self.notify("workflow_run", self.review("pull_request_review_comment", "edited"))
        self.assertEqual(values(message)["File"], "src/App.tsx:12")
        self.github.side_effect = None
        message = self.notify("workflow_run", self.review("pull_request_review_comment", "deleted"))
        self.assertIn("no longer available", message["attachments"][0]["text"])

    def test_relay_rejects_forged_event_references_and_unrelated_comments(self):
        for key, value in [
            ("path", ".github/workflows/unrelated.yml"),
            ("display_title", "mattermost-review:pull_request_review:submitted:123:9; malicious"),
            ("display_title", "mattermost-review:pull_request_review:merged:123:9"),
            ("event", "push"),
            ("pull_requests", [{"number": 999}]),
        ]:
            with self.subTest(key=key, value=value):
                payload = self.review()
                payload["workflow_run"][key] = value
                with self.assertRaises(ValueError):
                    self.notify("workflow_run", payload)
        self.github.assert_not_called()
        self.github.side_effect = [self.pr, {"pull_request_url": "https://example.com/unrelated"}]
        with self.assertRaises(ValueError):
            self.notify("workflow_run", self.review("pull_request_review_comment", "created"))

    def test_push_only_notifies_main_and_bounds_commit_summaries(self):
        payload = {"ref": "refs/heads/feature", "before": "a" * 40, "after": "b" * 40,
                   "commits": [{"id": "b" * 40, "message": "Merge pull request #123\nDetails", "author": {"name": "Aaron"}}] * 12}
        self.assertIsNone(self.notify("push", payload))
        payload["ref"] = "refs/heads/main"
        message = self.notify("push", payload)
        self.assertEqual(values(message)["Commits in push"], "12")
        self.assertIn("2 more commits", message["attachments"][0]["text"])
        self.assertIn("Merge pull request #123", message["attachments"][0]["text"])
        self.assertEqual(message["attachments"][0]["title_link"], f"https://github.com/{REPO}/compare/{'a' * 40}...{'b' * 40}")

    def test_other_repositories_are_rejected_and_test_message_is_explicit(self):
        with self.assertRaises(ValueError):
            self.notify("push", {"repository": {"full_name": "other/repo"}})
        self.assertIn("connection test", self.notify("workflow_dispatch", {})["text"])

    def test_large_and_empty_text_remains_bounded(self):
        self.pr["body"] = "x" * 100000
        message = self.notify("pull_request_target", {"action": "opened", "pull_request": self.pr})
        self.assertLess(len(json.dumps(message)), 5000)
        self.pr["body"] = None
        self.assertEqual(self.notify("pull_request_target", {"action": "opened", "pull_request": self.pr})["attachments"][0]["text"], "")


class DeliveryTest(unittest.TestCase):
    def test_retry_transient_errors_and_acknowledge_success(self):
        opener = Mock()
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b"ok"
        opener.open.side_effect = [urllib.error.HTTPError("hidden", 429, "rate limit", {}, io.BytesIO()), response]
        sleep = Mock()
        deliver("https://example.com/hooks/secret", {"text": "test"}, opener, sleep)
        self.assertEqual(opener.open.call_count, 2)
        sleep.assert_called_once_with(2)

    def test_permanent_failure_does_not_retry_or_expose_webhook(self):
        opener = Mock()
        opener.open.side_effect = urllib.error.HTTPError("https://example.com/hooks/secret", 400, "bad request", {}, io.BytesIO())
        with self.assertRaisesRegex(RuntimeError, "HTTP 400") as error:
            deliver("https://example.com/hooks/secret", {}, opener)
        self.assertNotIn("secret", str(error.exception))
        opener.open.assert_called_once()

    def test_retries_are_bounded_and_recipient_is_not_payload_controlled(self):
        opener = Mock()
        opener.open.side_effect = urllib.error.URLError("hidden")
        with self.assertRaisesRegex(RuntimeError, "three attempts"):
            deliver("https://example.com/hooks/secret", {}, opener, Mock())
        self.assertEqual(opener.open.call_count, 3)
        for url in ["", "http://example.com/hooks/key", "https://user:pass@example.com/hooks/key", "https://example.com/other"]:
            with self.assertRaises(ValueError):
                deliver(url, {}, opener)


if __name__ == "__main__":
    unittest.main()
