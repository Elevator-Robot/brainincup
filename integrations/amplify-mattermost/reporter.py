"""Amplify deployment reporting through Mattermost's supported webhook API."""

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from fnmatch import fnmatchcase

REGION = "us-east-1"
TERMINAL = {"SUCCEED", "FAILED", "CANCELLED"}
RANK = {"CREATED": 0, "PENDING": 1, "PROVISIONING": 2, "RUNNING": 3,
        "CANCELLING": 4, "SUCCEED": 5, "FAILED": 5, "CANCELLED": 5}
COLORS = {"SUCCEED": "#2d9b69", "FAILED": "#d74b4b", "CANCELLED": "#858a94"}


def timestamp(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=value.tzinfo or timezone.utc).timestamp()
    if isinstance(value, (float, int)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return None


def utc(value):
    value = timestamp(value)
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if value else "—"


def duration(start, end):
    start, end = timestamp(start), timestamp(end)
    if not start or not end:
        return "in progress" if start else "—"
    seconds = max(0, int(end - start))
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours}h {minutes}m {seconds}s" if hours else f"{minutes}m {seconds}s"


def redact(value):
    """Best-effort redaction before sharing bounded error context, never raw logs."""
    value = str(value or "")
    value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
    # Credentials can live in userinfo, paths, or queries. Construct approved
    # navigation links separately; never preserve URLs supplied in error text.
    value = re.sub(r"https?://[^\s<>\"']+", "[URL redacted]", value, flags=re.I)
    value = re.sub(r"(?i)(bearer\s+)\S+", r"\1[redacted]", value)
    value = re.sub(r"(?i)(\b[\w.-]*(?:secret|password|passwd|token|api[_-]?key|credential)[\w.-]*[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)", r"\1[redacted]", value)
    value = re.sub(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", "[redacted]", value)
    value = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b", "[redacted]", value)
    return value.replace("@", "@\u200b")


def plain(value, limit=500):
    value = redact(value).strip()
    value = value[:limit] + ("…" if len(value) > limit else "")
    return re.sub(r"([\\`*_{}\[\]<>!|])", r"\\\1", value)


def error_excerpt(log):
    lines = [line.strip() for line in redact(log).splitlines()
             if re.search(r"\b\w*(?:error|exception)\b|\b(failed|fatal)\b|\bTS\d{4}\b|\b\w+_FAILED\b", line, re.I)]
    return "\n".join(lines[-8:])[-1800:]


def field(title, value, short=True):
    return {"title": title, "value": plain(value) or "—", "short": short}


def deployment_message(route, app, branch, job, account, observed_at, excerpt=""):
    summary, steps = job["summary"], job.get("steps", [])
    app_id, branch_name = app["appId"], branch["branchName"]
    status, job_id = summary["status"], str(int(summary["jobId"]))
    console = (f"https://{REGION}.console.aws.amazon.com/amplify/apps/"
               f"{urllib.parse.quote(app_id, safe='')}/branches/"
               f"{urllib.parse.quote(branch_name, safe='')}/deployments/{job_id}")
    commit = summary.get("commitId", "")
    repository = app.get("repository", "").removesuffix(".git").rstrip("/")
    github_repository = bool(re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository))
    commit_url = ""
    if github_repository and re.fullmatch(r"[0-9a-fA-F]{7,64}", commit):
        commit_url = repository + "/commit/" + commit
    heading = f"{plain(route['label'], 100)} · {plain(branch_name, 120)} · deployment #{job_id} · {status}"
    stage = branch.get("stage", "unspecified")
    fields = [
        field("Status", status), field("Environment", stage),
        field("Branch", branch_name), field("Deployment", "#" + job_id),
        field("Trigger", summary.get("jobType")), field("Commit", commit[:12] or "manual deployment"),
        field("Started", utc(summary.get("startTime"))),
        field("Finished", utc(summary.get("endTime")) if status in TERMINAL else "in progress"),
        field("Duration", duration(summary.get("startTime"), summary.get("endTime"))),
        field("Observed", utc(observed_at)),
    ]
    step_rows = ["| Step | Status | Duration |", "|:--|:--|:--|"]
    reasons = []
    for step in steps[:20]:
        step_rows.append(f"| {plain(step.get('stepName'), 80)} | {plain(step.get('status'), 40)} | "
                         f"{duration(step.get('startTime'), step.get('endTime'))} |")
        if step.get("statusReason"):
            reasons.append(f"**{plain(step.get('stepName'), 80)}:** {plain(step['statusReason'], 700)}")
    body = "**Commit:** " + (plain(summary.get("commitMessage"), 1000) or "No commit message available.")
    if steps:
        body += "\n\n" + "\n".join(step_rows)
    if reasons:
        body += "\n\n" + "\n".join(reasons[:5])
    if excerpt:
        body += "\n\n**Failure context** (filtered, redacted excerpt):\n" + "\n".join("> " + plain(line, 400) for line in excerpt.splitlines()[-8:])
    links = [f"[Deployment details / full logs]({console})"]
    if github_repository:
        links.append(f"[Repository]({repository})")
    if commit_url:
        links.append(f"[Commit]({commit_url})")
    domain = app.get("defaultDomain", "")
    prefix = branch.get("displayName") or branch_name
    if re.fullmatch(r"[a-z0-9-]+", prefix) and re.fullmatch(r"[a-z0-9.-]+\.amplifyapp\.com", domain):
        links.append(f"[Branch site](https://{prefix}.{domain})")
    site = route.get("sites", {}).get(branch_name, "")
    if re.fullmatch(r"https://[A-Za-z0-9.-]+(?::443)?/?", site):
        links.append(f"[App site]({site})")
    body += "\n\n" + " · ".join(links)
    detail = (f"## {heading}\n\n{body}\n\n"
              f"**App:** {plain(app.get('name'))} (`{plain(app_id)}`)\n\n"
              f"**Account / region:** `{plain(account)}` / `{REGION}`\n\n"
              f"**Repository:** {plain(repository.removeprefix('https://github.com/')) if github_repository else plain(repository)}\n\n"
              f"**Commit time:** {utc(summary.get('commitTime'))}\n\n"
              f"**Automatic builds:** {'enabled' if branch.get('enableAutoBuild') else 'disabled'}\n\n"
              f"**Pull-request preview:** {'enabled' if branch.get('enablePullRequestPreview') else 'disabled'}")
    # Essential context stays in the post on mobile; the desktop info panel adds
    # metadata. Attachments are supported on the installed Mattermost version.
    return {
        "text": "### " + heading,
        "attachments": [{
            "fallback": heading, "color": COLORS.get(status, "#3d8bd9"),
            "title": "Amplify deployment", "title_link": console,
            "fields": fields, "text": body,
            "footer": f"{REGION} · AWS account {account} · app {app_id}",
        }],
        "props": {"card": detail},
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def post_webhook(url, message):
    parsed = urllib.parse.urlsplit(url)
    expected = os.environ["MATTERMOST_ORIGIN"]
    if (parsed.scheme != "https" or parsed.netloc != urllib.parse.urlsplit(expected).netloc
            or not re.fullmatch(r"/hooks/[a-z0-9]+", parsed.path)
            or parsed.query or parsed.fragment):
        raise ValueError("Invalid Mattermost webhook destination")
    request = urllib.request.Request(url, data=json.dumps(message).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
            if response.read(100).strip() != b"ok":
                raise RuntimeError("Mattermost did not acknowledge delivery")
    except (urllib.error.URLError, TimeoutError) as error:
        if isinstance(error, urllib.error.HTTPError):
            error.close()
        raise RuntimeError("Mattermost delivery failed") from None


def read_error_log(url):
    parsed = urllib.parse.urlsplit(url)
    # GetJob provides a temporary S3/CloudFront URL. Never forward that URL to
    # Mattermost, follow redirects, or send AWS credentials with this request.
    host = parsed.hostname or ""
    if (parsed.scheme != "https" or parsed.username or parsed.password
            or not (host.endswith(".amazonaws.com") or host.endswith(".cloudfront.net"))):
        return ""
    request = urllib.request.Request(url, headers={"Range": "bytes=-65536"})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=15) as response:
            log = response.read(65537)
            # If the server ignores Range, avoid calling the beginning a tail.
            if len(log) > 65536 and response.status != 206:
                return ""
            return error_excerpt(log[-65536:].decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError) as error:
        if isinstance(error, urllib.error.HTTPError):
            error.close()
        return ""


def safe_sdk_error(error):
    """Allowlist SDK diagnostic metadata; never log messages, URLs, or responses."""
    response = getattr(error, "response", {})
    if not isinstance(response, dict):
        return {}
    failure, metadata = response.get("Error", {}), response.get("ResponseMetadata", {})
    if not isinstance(failure, dict) or not isinstance(metadata, dict):
        return {}
    result = {}
    for key, value, pattern in [
        ("operation", getattr(error, "operation_name", None), r"[A-Za-z][A-Za-z0-9]{0,63}"),
        ("error_code", failure.get("Code"), r"[A-Za-z][A-Za-z0-9.]{0,79}"),
        ("request_id", metadata.get("RequestId"), r"[A-Za-z0-9-]{1,128}"),
    ]:
        if isinstance(value, str) and re.fullmatch(pattern, value):
            result[key] = value
    message = failure.get("Message", "")
    if isinstance(message, str):
        match = re.search(
            r"(?<![A-Za-z0-9/:])arn:aws:amplify:us-east-1:[0-9]{12}:apps/[a-z0-9]{1,20}"
            r"(?:/[A-Za-z0-9/_*%.-]+)?", message)
        if match:
            result["resource_arn"] = match[0]
    return result


def conditional_failure(error):
    return getattr(error, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException"


class Ledger:
    """Per-deployment lease, monotonic state, and delivery fingerprint."""

    def __init__(self, client, table):
        self.client, self.table = client, table

    def claim(self, key, status, fingerprint, now):
        owner = uuid.uuid4().hex
        values = {":owner": {"S": owner}, ":lease": {"N": str(int(now + 180))},
                  ":now": {"N": str(int(now))}, ":rank": {"N": str(RANK[status])},
                  ":fingerprint": {"S": fingerprint}, ":false": {"BOOL": False},
                  ":expiry": {"N": str(int(now + 90 * 86400))}}
        try:
            self.client.update_item(
                TableName=self.table, Key={"deployment": {"S": key}},
                UpdateExpression="SET lease_until = :lease, lease_owner = :owner, expires_at = :expiry",
                ConditionExpression="(attribute_not_exists(terminal) OR terminal = :false) AND "
                                    "(attribute_not_exists(delivered_fingerprint) OR delivered_fingerprint <> :fingerprint) AND "
                                    "(attribute_not_exists(status_rank) OR status_rank <= :rank) AND "
                                    "(attribute_not_exists(lease_until) OR lease_until < :now)",
                ExpressionAttributeValues=values,
            )
            return owner
        except Exception as error:
            if conditional_failure(error):
                return None
            raise

    def complete(self, key, owner, status, fingerprint):
        self.client.update_item(
            TableName=self.table, Key={"deployment": {"S": key}},
            UpdateExpression="SET delivered_fingerprint = :fingerprint, status_rank = :rank, "
                             "terminal = :terminal REMOVE lease_until, lease_owner",
            ConditionExpression="lease_owner = :owner",
            ExpressionAttributeValues={":owner": {"S": owner}, ":fingerprint": {"S": fingerprint},
                                       ":rank": {"N": str(RANK[status])},
                                       ":terminal": {"BOOL": status in TERMINAL}},
        )

    def release(self, key, owner):
        try:
            self.client.update_item(
                TableName=self.table, Key={"deployment": {"S": key}},
                UpdateExpression="REMOVE lease_until, lease_owner",
                ConditionExpression="lease_owner = :owner",
                ExpressionAttributeValues={":owner": {"S": owner}},
            )
        except Exception as error:
            if not conditional_failure(error):
                raise


class Reporter:
    def __init__(self, amplify, secrets, ledger, routes, account, now=time.time,
                 deliver=post_webhook, read_log=read_error_log):
        self.amplify, self.secrets, self.ledger = amplify, secrets, ledger
        self.routes, self.account, self.now = routes, account, now
        self.deliver, self.read_log = deliver, read_log
        self.apps, self.branches, self.webhooks = {}, {}, {}

    def allowed(self, app_id, branch):
        route = self.routes.get(app_id)
        return bool(route and any(fnmatchcase(branch, pattern) for pattern in route["branches"]))

    def report(self, app_id, branch_name, job_id):
        if not self.allowed(app_id, branch_name) or not re.fullmatch(r"\d{1,20}", str(job_id)):
            return "ignored"
        route = self.routes[app_id]
        job = self.amplify.get_job(appId=app_id, branchName=branch_name, jobId=str(job_id))["job"]
        summary = job["summary"]
        status = summary["status"]
        if status not in RANK or int(summary["jobId"]) != int(job_id):
            raise ValueError("Unexpected Amplify deployment response")
        fingerprint = hashlib.sha256(json.dumps([status, [
            [step.get("stepName"), step.get("status")] for step in job.get("steps", [])
        ]]).encode()).hexdigest()
        key = f"{app_id}/{branch_name}/{int(job_id)}"
        owner = self.ledger.claim(key, status, fingerprint, self.now())
        if not owner:
            return "already delivered or in flight"
        try:
            if app_id not in self.apps:
                self.apps[app_id] = self.amplify.get_app(appId=app_id)["app"]
            branch_key = (app_id, branch_name)
            if branch_key not in self.branches:
                self.branches[branch_key] = self.amplify.get_branch(appId=app_id, branchName=branch_name)["branch"]
            if app_id not in self.webhooks:
                self.webhooks[app_id] = self.secrets.get_secret_value(SecretId=route["webhook_secret_arn"])["SecretString"]
            excerpt = ""
            for step in job.get("steps", []):
                if step.get("status") == "FAILED" and step.get("logUrl"):
                    excerpt = self.read_log(step["logUrl"])
                    break
            message = deployment_message(route, self.apps[app_id], self.branches[branch_key],
                                         job, self.account, self.now(), excerpt)
            self.deliver(self.webhooks[app_id], message)
            self.ledger.complete(key, owner, status, fingerprint)
            return "delivered"
        except Exception:
            self.ledger.release(key, owner)
            raise

    def pages(self, method, key, **kwargs):
        token = None
        for _ in range(20):
            response = method(**kwargs, **({"nextToken": token} if token else {}))
            yield from response.get(key, [])
            token = response.get("nextToken")
            if not token:
                return
        raise RuntimeError("Amplify pagination limit reached")

    def reconcile(self):
        failed, delivered = 0, 0
        cutoff = self.now() - 86400
        for app_id in self.routes:
            try:
                for branch in self.pages(self.amplify.list_branches, "branches", appId=app_id, maxResults=50):
                    name = branch["branchName"]
                    if not self.allowed(app_id, name):
                        continue
                    self.branches[(app_id, name)] = branch
                    # Always seed the latest deployment; also recover every job
                    # completed/started within the last day, including pagination.
                    for index, job in enumerate(self.pages(self.amplify.list_jobs, "jobSummaries",
                                                          appId=app_id, branchName=name, maxResults=50)):
                        recent = max(timestamp(job.get("startTime")) or 0, timestamp(job.get("endTime")) or 0)
                        if index and recent < cutoff and job.get("status") in TERMINAL:
                            break
                        try:
                            delivered += self.report(app_id, name, job["jobId"]) == "delivered"
                        except Exception as error:
                            failed += 1
                            print(json.dumps({"operation": "reconcile_job", **safe_sdk_error(error)}))
            except Exception as error:
                failed += 1
                print(json.dumps({"operation": "reconcile_app", **safe_sdk_error(error)}))
        if failed:
            raise RuntimeError("Some deployment notifications failed; retry scheduled")
        return {"delivered": delivered}


def handler(event, context):
    import boto3
    from botocore.config import Config

    try:
        if os.environ.get("AWS_REGION") != REGION:
            raise ValueError("This integration is restricted to us-east-1")
        routes = json.loads(os.environ["APP_ROUTES"])
        account = os.environ["ACCOUNT_ID"]
        if event.get("account") != account or event.get("region") != REGION:
            return {"ignored": "account or region"}
        config = Config(connect_timeout=5, read_timeout=15, retries={"mode": "standard", "max_attempts": 3})
        reporter = Reporter(
            boto3.client("amplify", region_name=REGION, config=config),
            boto3.client("secretsmanager", region_name=REGION, config=config),
            Ledger(boto3.client("dynamodb", region_name=REGION, config=config), os.environ["DELIVERY_TABLE"]),
            routes, account,
        )
        if event.get("source") == "aws.events" and event.get("detail-type") == "Scheduled Event":
            return reporter.reconcile()
        if event.get("source") != "aws.amplify" or event.get("detail-type") != "Amplify Deployment Status Change":
            return {"ignored": "event type"}
        detail = event["detail"]
        return {"result": reporter.report(detail["appId"], detail["branchName"], detail["jobId"])}
    except Exception as error:
        # SDK/network exceptions can contain presigned log URLs or secret values.
        diagnostic = safe_sdk_error(error)
        if diagnostic:
            print(json.dumps(diagnostic))
        raise RuntimeError("Amplify-to-Mattermost reporting failed; retry or inspect the dead-letter queue.") from None
