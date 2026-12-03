import copy
import io
import json
import os
import sys
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import Mock, patch

import reporter
import template

NOW = 1795881600
APP = {"appId": "dexample123", "name": "Example", "repository": "https://github.com/example/app.git",
       "defaultDomain": "dexample123.amplifyapp.com"}
BRANCH = {"branchName": "main", "displayName": "main", "stage": "PRODUCTION",
          "enableAutoBuild": True, "enablePullRequestPreview": False}
ROUTE = {"label": "Example", "branches": ["*"], "webhook_secret_arn": "arn:example:webhook",
         "sites": {"main": "https://app.example.com"}}
JOB = {
    "summary": {"jobId": "0000000042", "status": "SUCCEED", "jobType": "RELEASE",
                "commitId": "a" * 40, "commitMessage": "feat(app): add a useful feature",
                "startTime": NOW - 90, "endTime": NOW - 5, "commitTime": NOW - 100},
    "steps": [
        {"stepName": "BUILD", "status": "SUCCEED", "startTime": NOW - 90, "endTime": NOW - 20},
        {"stepName": "DEPLOY", "status": "SUCCEED", "startTime": NOW - 20, "endTime": NOW - 5},
    ],
}


class ConditionalFailure(Exception):
    response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class MemoryLedger:
    """Behavioral double: test notification delivery against state transitions."""

    def __init__(self):
        self.sent = {}
        self.pending = {}

    def claim(self, key, status, fingerprint, now):
        previous = self.sent.get(key)
        if key in self.pending or previous and (previous[0] in reporter.TERMINAL or previous[1] == fingerprint):
            return None
        self.pending[key] = "owner"
        return "owner"

    def complete(self, key, owner, status, fingerprint):
        assert self.pending.pop(key) == owner
        self.sent[key] = (status, fingerprint)

    def release(self, key, owner):
        assert self.pending.pop(key) == owner


class RenderingTest(unittest.TestCase):
    def render(self, job=None, branch=None, excerpt=""):
        return reporter.deployment_message(ROUTE, APP, branch or BRANCH, job or JOB, "123456789012", NOW, excerpt)

    def test_success_has_inline_steps_timings_commit_links_and_detail_panel(self):
        result = self.render()
        self.assertIn("deployment #42 · SUCCEED", result["text"])
        attachment = result["attachments"][0]
        fields = {field["title"]: field["value"] for field in attachment["fields"]}
        self.assertEqual(fields["Duration"], "1m 25s")
        self.assertEqual(fields["Environment"], "PRODUCTION")
        self.assertIn("| BUILD | SUCCEED | 1m 10s |", attachment["text"])
        self.assertIn("https://github.com/example/app/commit/" + "a" * 40, attachment["text"])
        self.assertIn("[App site](https://app.example.com)", attachment["text"])
        self.assertIn("Account / region", result["props"]["card"])
        self.assertNotIn("logUrl", json.dumps(result))

    def test_slash_branch_names_are_encoded_and_unsafe_website_prefix_is_not_invented(self):
        branch = dict(BRANCH, branchName="deploy/feat/example", displayName="deploy/feat/example")
        result = self.render(branch=branch)
        self.assertIn("/branches/deploy%2Ffeat%2Fexample/", result["attachments"][0]["title_link"])
        self.assertNotIn("[Branch site]", result["attachments"][0]["text"])

    def test_failure_context_redacts_credentials_and_only_selects_errors(self):
        log = "\n".join([
            "ordinary output with no error",
            "Token: first-secret",
            "ERROR: API_KEY=hidden-value failed",
            "FATAL: Authorization: Bearer bearer-value",
            "Error downloading https://logs.example.com/file?X-Amz-Signature=signed-secret",
            "Error calling https://user:url-password@service.example/hooks/path-secret",
            "ERROR: AWS access key AKIAABCDEFGHIJKLMNOP",
            "Error: github_pat_abcdef12345",
            "TS2345: invalid argument @channel",
            "[INFO] [CloudFormationDeploymentError] stack is in UPDATE_ROLLBACK_FAILED state",
        ])
        excerpt = reporter.error_excerpt(log)
        result = self.render(excerpt=excerpt)
        encoded = json.dumps(result, ensure_ascii=False)
        for secret in ["hidden-value", "bearer-value", "signed-secret", "url-password", "path-secret",
                       "AKIAABCDEFGHIJKLMNOP", "github_pat_abcdef12345", "@channel"]:
            self.assertNotIn(secret, encoded)
        self.assertIn("TS2345", encoded)
        self.assertIn("CloudFormationDeploymentError", encoded)
        self.assertIn("redacted", encoded)

    def test_running_missing_timestamps_and_long_untrusted_content(self):
        job = copy.deepcopy(JOB)
        job["summary"].update(status="RUNNING", endTime=None, commitMessage="@here [link](https://bad.example)\n" * 500)
        result = self.render(job)
        encoded = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("@here", encoded)
        self.assertIn("in progress", encoded)
        self.assertLess(len(encoded), 15000)
        self.assertEqual(reporter.duration(None, None), "—")


class ReporterTest(unittest.TestCase):
    def setUp(self):
        self.amplify = Mock()
        self.amplify.get_job.return_value = {"job": copy.deepcopy(JOB)}
        self.amplify.get_app.return_value = {"app": APP}
        self.amplify.get_branch.return_value = {"branch": BRANCH}
        self.secrets = Mock()
        self.secrets.get_secret_value.return_value = {"SecretString": "https://mattermost.example.com/hooks/secret"}
        self.ledger = MemoryLedger()
        self.deliver = Mock()
        self.read_log = Mock(return_value="ERROR: build failed")
        self.reporter = reporter.Reporter(self.amplify, self.secrets, self.ledger,
                                          {APP["appId"]: ROUTE}, "123456789012", lambda: NOW,
                                          self.deliver, self.read_log)

    def test_unknown_apps_and_unconfigured_branches_never_access_aws(self):
        self.reporter.routes = {APP["appId"]: dict(ROUTE, branches=["main", "release/*"])}
        for app, branch, job in [("other", "main", "42"), (APP["appId"], "private", "42"),
                                 (APP["appId"], "main", "../42")]:
            self.assertEqual(self.reporter.report(app, branch, job), "ignored")
        self.amplify.get_job.assert_not_called()
        self.secrets.get_secret_value.assert_not_called()

    def test_duplicate_and_delayed_events_do_not_resend_terminal_deployment(self):
        self.assertEqual(self.reporter.report(APP["appId"], "main", "42"), "delivered")
        self.assertEqual(self.reporter.report(APP["appId"], "main", "0000000042"), "already delivered or in flight")
        self.amplify.get_job.return_value["job"]["summary"]["status"] = "RUNNING"
        self.reporter.report(APP["appId"], "main", "42")
        self.deliver.assert_called_once()

    def test_delivery_failure_releases_lease_and_retry_sends(self):
        self.deliver.side_effect = RuntimeError("destination unavailable")
        with self.assertRaises(RuntimeError):
            self.reporter.report(APP["appId"], "main", "42")
        self.assertFalse(self.ledger.pending)
        self.assertFalse(self.ledger.sent)
        self.deliver.side_effect = None
        self.assertEqual(self.reporter.report(APP["appId"], "main", "42"), "delivered")

    def test_step_progress_and_terminal_changes_are_delivered(self):
        job = self.amplify.get_job.return_value["job"]
        job["summary"].update(status="RUNNING", endTime=None)
        job["steps"][1]["status"] = "PENDING"
        self.reporter.report(APP["appId"], "main", "42")
        job["steps"][1]["status"] = "RUNNING"
        self.reporter.report(APP["appId"], "main", "42")
        job["summary"]["status"] = "SUCCEED"
        job["steps"][1]["status"] = "SUCCEED"
        self.reporter.report(APP["appId"], "main", "42")
        self.assertEqual(self.deliver.call_count, 3)

    def test_failed_job_fetches_only_error_excerpt_and_never_posts_presigned_url(self):
        job = self.amplify.get_job.return_value["job"]
        job["summary"]["status"] = "FAILED"
        job["steps"][0].update(status="FAILED", logUrl="https://example.s3.amazonaws.com/log?secret=value")
        self.reporter.report(APP["appId"], "main", "42")
        self.read_log.assert_called_once()
        self.assertNotIn("secret=value", json.dumps(self.deliver.call_args.args[1]))
        self.assertIn("build failed", json.dumps(self.deliver.call_args.args[1]))

    def test_multi_app_routing_uses_each_apps_own_secret(self):
        second = "dsecond456"
        self.reporter.routes[second] = dict(ROUTE, label="Second app", webhook_secret_arn="arn:example:second")
        self.amplify.get_app.side_effect = [{"app": APP}, {"app": dict(APP, appId=second)}]
        self.secrets.get_secret_value.side_effect = [{"SecretString": "first"}, {"SecretString": "second"}]
        self.reporter.report(APP["appId"], "main", "42")
        self.reporter.report(second, "main", "42")
        self.assertEqual([call.args[0] for call in self.deliver.call_args_list], ["first", "second"])

    def test_reconciliation_pages_branches_jobs_and_seeds_latest_old_deployment(self):
        self.amplify.list_branches.side_effect = [{"branches": [], "nextToken": "next"}, {"branches": [BRANCH]}]
        latest = dict(JOB["summary"], startTime=NOW - 10 * 86400, endTime=NOW - 10 * 86400 + 60)
        self.amplify.list_jobs.return_value = {"jobSummaries": [latest]}
        self.assertEqual(self.reporter.reconcile(), {"delivered": 1})
        self.assertEqual(self.amplify.list_branches.call_count, 2)
        self.assertEqual(self.amplify.list_branches.call_args.kwargs["nextToken"], "next")

    def test_reconciliation_attempts_other_jobs_when_one_fails(self):
        self.amplify.list_branches.return_value = {"branches": [BRANCH]}
        self.amplify.list_jobs.return_value = {"jobSummaries": [JOB["summary"], dict(JOB["summary"], jobId="43")]}
        self.amplify.get_job.side_effect = [RuntimeError("unavailable"), {"job": {**JOB, "summary": dict(JOB["summary"], jobId="43")}}]
        with self.assertRaisesRegex(RuntimeError, "Some deployment"):
            self.reporter.reconcile()
        self.deliver.assert_called_once()


class DiagnosticsTest(unittest.TestCase):
    def test_sdk_diagnostics_allowlist_metadata_and_resource_not_message(self):
        error = RuntimeError("must not print exception text")
        error.operation_name = "ListBranches"
        arn = "arn:aws:amplify:us-east-1:123456789012:apps/dexample123/branches"
        error.response = {
            "Error": {"Code": "AccessDeniedException", "Message":
                      "not authorized on resource: " + arn +
                      " URL https://user:password@example.com/hooks/private?token=secret"},
            "ResponseMetadata": {"RequestId": "a123-456", "HTTPHeaders": {"authorization": "secret"}},
        }
        self.assertEqual(reporter.safe_sdk_error(error), {
            "operation": "ListBranches", "error_code": "AccessDeniedException",
            "request_id": "a123-456", "resource_arn": arn,
        })

    def test_untrusted_or_non_sdk_error_fields_are_not_logged(self):
        error = RuntimeError("https://user:password@example.com/private")
        self.assertEqual(reporter.safe_sdk_error(error), {})
        error.operation_name = "https://example.com/operation-secret"
        error.response = {"Error": {"Code": "https://example.com/code-secret",
                                   "Message": "https://example.com/private"},
                          "ResponseMetadata": {"RequestId": "invalid secret value"}}
        self.assertEqual(reporter.safe_sdk_error(error), {})


class LedgerTest(unittest.TestCase):
    def test_conditional_collision_is_not_a_failure_and_access_errors_are(self):
        client = Mock()
        ledger = reporter.Ledger(client, "table")
        client.update_item.side_effect = ConditionalFailure()
        self.assertIsNone(ledger.claim("key", "RUNNING", "hash", NOW))
        client.update_item.side_effect = RuntimeError("access denied")
        with self.assertRaises(RuntimeError):
            ledger.claim("key", "RUNNING", "hash", NOW)

    def test_lease_completion_requires_owner_and_persists_terminal_state(self):
        client = Mock()
        ledger = reporter.Ledger(client, "table")
        owner = ledger.claim("key", "SUCCEED", "hash", NOW)
        claim = client.update_item.call_args.kwargs
        self.assertIn("status_rank <= :rank", claim["ConditionExpression"])
        ledger.complete("key", owner, "SUCCEED", "hash")
        done = client.update_item.call_args.kwargs
        self.assertEqual(done["ConditionExpression"], "lease_owner = :owner")
        self.assertEqual(done["ExpressionAttributeValues"][":terminal"], {"BOOL": True})


class NetworkTest(unittest.TestCase):
    @patch.dict(os.environ, {"MATTERMOST_ORIGIN": "https://mattermost.example.com"})
    def test_webhook_is_origin_locked_and_redirects_are_refused(self):
        for url in ["http://mattermost.example.com/hooks/secret", "https://other.example/hooks/secret",
                    "https://mattermost.example.com/hooks/secret?redirect=bad",
                    "https://user:pass@mattermost.example.com/hooks/secret"]:
            with self.assertRaises(ValueError):
                reporter.post_webhook(url, {})
        self.assertIsNone(reporter.NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.example"))

    @patch("reporter.urllib.request.build_opener")
    def test_log_fetch_is_bounded_anonymous_and_failure_is_nonfatal(self, build_opener):
        self.assertEqual(reporter.read_error_log("https://localhost/private"), "")
        build_opener.assert_not_called()
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b"ERROR: build failed"
        response.status = 206
        build_opener.return_value.open.return_value = response
        result = reporter.read_error_log("https://example.s3.amazonaws.com/log?signature=secret")
        self.assertIn("build failed", result)
        request = build_opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_header("Range"), "bytes=-65536")
        self.assertIsNone(request.get_header("Authorization"))
        response.read.assert_called_once_with(65537)
        build_opener.return_value.open.side_effect = urllib.error.HTTPError("secret", 403, "", {}, io.BytesIO())
        self.assertEqual(reporter.read_error_log("https://example.s3.amazonaws.com/log"), "")


class TemplateTest(unittest.TestCase):
    def setUp(self):
        self.config = {"mattermost_origin": "https://mattermost.example.com",
                       "apps": [{"id": APP["appId"], "label": "Example", "branches": ["*"]}]}

    def test_secret_identity_survives_reordering_apps_and_permissions_are_scoped(self):
        self.config["apps"].append({"id": "dsecond456", "label": "Second", "branches": ["main"]})
        first = template.build(self.config)
        self.config["apps"].reverse()
        second = template.build(self.config)
        secrets = lambda value: {key for key, resource in value["Resources"].items()
                                 if resource["Type"] == "AWS::SecretsManager::Secret"}
        self.assertEqual(secrets(first), secrets(second))
        policies = first["Resources"]["ReporterRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertFalse(any(policy["Resource"] == "*" for policy in policies))
        actions = json.dumps([policy["Action"] for policy in policies])
        for forbidden in ["amplify:StartJob", "amplify:StopJob", "amplify:UpdateApp", "secretsmanager:PutSecretValue"]:
            self.assertNotIn(forbidden, actions)
        self.assertEqual(first["Parameters"]["Enabled"]["Default"], "false")

    def test_list_branches_uses_the_app_scoped_runtime_collection_resource(self):
        resources = template.build(self.config)["Resources"]
        statements = resources["ReporterRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        permission = next(s for s in statements if "amplify:ListBranches" in s["Action"])
        self.assertEqual(permission["Resource"], [{"Fn::Sub":
            "arn:${AWS::Partition}:amplify:us-east-1:${AWS::AccountId}:apps/dexample123/branches/*"}])
        self.assertNotIn("amplify:GetApp", permission["Action"])

    def test_invalid_routes_are_rejected_and_generated_source_compiles(self):
        compiled = template.build(self.config)
        compile(compiled["Resources"]["Reporter"]["Properties"]["Code"]["ZipFile"], "index.py", "exec")
        for bad in [
            {**self.config, "mattermost_origin": "http://example.com"},
            {**self.config, "apps": self.config["apps"] * 2},
            {**self.config, "apps": [{"id": "bad/id", "label": "Example", "branches": ["*"]}]},
        ]:
            with self.assertRaises(ValueError):
                template.build(bad)


class EventEntryTest(unittest.TestCase):
    @patch.dict(os.environ, {"AWS_REGION": "us-east-1", "APP_ROUTES": "{}",
                            "ACCOUNT_ID": "123456789012", "DELIVERY_TABLE": "table"})
    def test_event_uses_exact_job_even_when_event_status_differs_from_api_vocabulary(self):
        modules = {"boto3": Mock(), "botocore.config": SimpleNamespace(Config=Mock())}
        event = {"account": "123456789012", "region": "us-east-1", "source": "aws.amplify",
                 "detail-type": "Amplify Deployment Status Change",
                 "detail": {"appId": APP["appId"], "branchName": "deploy/feat/example", "jobId": "42", "jobStatus": "STARTED"}}
        with patch.dict(sys.modules, modules), patch.object(reporter, "Reporter") as factory:
            factory.return_value.report.return_value = "delivered"
            self.assertEqual(reporter.handler(event, None), {"result": "delivered"})
            factory.return_value.report.assert_called_once_with(APP["appId"], "deploy/feat/example", "42")
            factory.return_value.reconcile.assert_not_called()

    @patch.dict(os.environ, {"AWS_REGION": "us-east-1", "APP_ROUTES": "{}",
                            "ACCOUNT_ID": "123456789012", "DELIVERY_TABLE": "table"})
    def test_other_accounts_regions_and_events_are_ignored(self):
        modules = {"boto3": Mock(), "botocore.config": SimpleNamespace(Config=Mock())}
        with patch.dict(sys.modules, modules), patch.object(reporter, "Reporter") as factory:
            for event in [{"account": "999999999999", "region": "us-east-1"},
                          {"account": "123456789012", "region": "us-west-2"}]:
                self.assertEqual(reporter.handler(event, None), {"ignored": "account or region"})
            factory.assert_not_called()
            event = {"account": "123456789012", "region": "us-east-1", "source": "other"}
            self.assertEqual(reporter.handler(event, None), {"ignored": "event type"})
            factory.return_value.report.assert_not_called()


if __name__ == "__main__":
    unittest.main()
