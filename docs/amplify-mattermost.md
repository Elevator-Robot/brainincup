# Amplify deployment reports in Mattermost

`integrations/amplify-mattermost/` provides a multi-app deployment reporter using
supported AWS EventBridge/Lambda and Mattermost incoming-webhook APIs.
It is independent of the application backend and Amplify's build specification.
Source and local tests alone do not activate reporting; the stack must be deployed,
its destination secrets populated, and its rules enabled.

## What appears in the channel

Each deployment report includes:

- App, branch, environment, deployment number, status, and trigger type.
- Commit message/hash, repository link, and commit link where supported.
- Start/end times, elapsed duration, and when the state was observed.
- Build/deploy/verification step statuses, durations, and available failure reasons.
- A bounded, filtered, best-effort-redacted error excerpt when a failed step's log
  is available; the full-log link opens the authenticated AWS console.
- Links to the deployment, branch site when its hostname is known, and configured
  app sites.

Mattermost message attachments keep the operational details visible in the channel
on desktop and mobile. The post's **info** button adds a desktop details panel with
account/region, app identity, repository, commit time, and branch build settings.
This uses the stable attachment/card format supported by the installed server;
it requires no custom Mattermost server plugin.

Reports are snapshots, labeled with their observation time. Step changes can
produce another progress report; completion produces the final report.
The reporter reads deployment state and cannot start, stop, or roll back builds.

## Delivery

1. An `Amplify Deployment Status Change` event invokes the reporter.
2. The reporter fetches current `GetJob`, app, and branch metadata. Delayed events
   therefore cannot force it to report an older event's status as current.
3. A DynamoDB lease/fingerprint suppresses duplicates and backward status changes.
4. The app's channel-locked webhook is loaded from Secrets Manager and receives
   the formatted report.
5. Every five minutes, reconciliation checks configured branches, seeds each
   branch's latest deployment, and recovers jobs active/completed within the last
   day. Pagination is bounded to 20 pages per listing.

Amplify service events are best-effort. Reconciliation reduces missed updates;
it is not an unlimited historical backfill. AWS retries delivery failures and
retains exhausted events in an encrypted dead-letter queue for up to 14 days.
A timeout after Mattermost accepted a post can still produce a duplicate.
Deployment delivery records expire after 90 days; logs retain 14 days.

URLs embedded in external descriptions/error text are removed entirely; approved
navigation links are constructed separately. Presigned log/artifact URLs and
webhook values are never included in posts or application logs.
Log retrieval is anonymous, HTTPS-only, bounded to 64 KiB, and
does not follow redirects. Error filtering/redaction is best effort, not a way to
make arbitrary secret-bearing build logs safe: build scripts must avoid printing
credentials themselves.

## Configure and add apps

`integrations/amplify-mattermost/registry.json` records the configured app routes.
For another installation, start with `config.example.json` in the same directory.
Separate-account project registries and their deployment record are documented in
[project installations](amplify-mattermost-projects.md).
The registry contains metadata only:

- `mattermost_origin`: the HTTPS Mattermost server.
- `apps[].id`: an Amplify app in the deployment account and `us-east-1`.
- `label`: the channel-facing app name.
- `branches`: exact names or glob patterns; `["*"]` includes future branches.
- `sites`: optional branch-to-public-site origins.

For each app, create a channel-locked Mattermost incoming webhook. Add the app to
the registry and regenerate/update the same stack. Secret resource identities are
derived from app IDs, so reordering apps does not swap destinations.
One stack supports up to ten apps within the Lambda environment-size budget.
Separate AWS accounts use separate stacks; they can report to the same Mattermost
server.

```sh
python3 -m unittest discover -s integrations/amplify-mattermost -p 'test_*.py' -v
python3 integrations/amplify-mattermost/template.py path/to/registry.json
```

The generator emits a self-contained CloudFormation JSON template with inline
Python code; generating it never contacts AWS. It creates scoped read-only
Amplify permissions, the reporter, event/scheduled rules, a delivery table,
per-app webhook secrets, log group, and dead-letter queue.

### Activation and maintenance

Follow [AWS access](AWS_ACCESS.md): account inspection belongs to `aws-readonly`,
and deployment requires an explicit `@aws-mutating` authorization.

The authorized operator:

1. Deploys in `us-east-1` with `Enabled=false`.
2. Populates each output webhook-secret ARN using the corresponding Mattermost
   incoming webhook URL, passed privately through stdin or an SDK—not template
   parameters, source, or command arguments.
3. Updates the stack with `Enabled=true`.
4. Invokes reconciliation using the same scheduled-event envelope (account,
   region, source `aws.events`, detail type `Scheduled Event`).
5. Verifies the invocation and reads the resulting reports in Mattermost. Verify
   a later genuine deployment event separately from the initial reconciliation.

For a new app, use the same disabled-update/populate/enable sequence. Secrets are
retained if removed from CloudFormation; revoke old webhooks and delete unused
secrets explicitly during an authorized cleanup.

To pause, update `Enabled=false`. To rotate a destination, replace only that app's
secret value; the function reloads it on each invocation. Inspect Lambda errors
and the stack's dead-letter queue when a report is missing.

## Supported interfaces

- [AWS Amplify deployment events](https://docs.aws.amazon.com/eventbridge/latest/ref/events-ref-amplify.html)
- [Mattermost incoming webhooks and details cards](https://docs.mattermost.com/integrations-guide/incoming-webhooks)
- [Mattermost message attachments](https://docs.mattermost.com/developers/integrate/reference/message-attachments/)
