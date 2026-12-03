# Additional project installations

These are separate-account installations of the same reporter, not additions to
Brain in Cup's account-scoped `registry.json`. All use `us-east-1`, the
`mattermost-amplify-notifications` stack name in their own account, and `["*"]`
branch coverage (including future branches). No Amplify app, domain, build
configuration, or build execution is changed.

| Project | Account | App | Registry | Mattermost channel | Main site |
| --- | --- | --- | --- | --- | --- |
| Arcane Kitchen | `617394174030` | `d230098t91lnqf` | [`registry.arcane-kitchen.json`](../integrations/amplify-mattermost/registry.arcane-kitchen.json) | `arcane-kitchen` (`7jooxkgwp3f488kkaru6pdfkcy`) | <https://arcane.kitchen> |
| Elevator Robot | `390403901682` | `d34psddjw0xqdu` | [`registry.elevatorrobot.json`](../integrations/amplify-mattermost/registry.elevatorrobot.json) | `elevator-robot` (`ijzejousjpgxj853qqd356nqzc`) | <https://elevatorrobot.com> |

Each installation has its own channel-locked **Amplify deployment notifications**
webhook and Secrets Manager secret. Arcane Kitchen's existing GitHub webhook is
separate and unchanged. Webhook values are not recorded here or in registries.
Sky (`d2hvo2c7bk36dc`) is deliberately excluded.

## Deployment record

Deployed and verified on 2026-12-03. Both account-local stacks are
`UPDATE_COMPLETE` with `Enabled=true`; both Lambdas are Active. Each has only its
own app route, wildcard branch coverage, enabled app-filtered deployment events,
and enabled five-minute reconciliation. The deployed inline source SHA256 is
`2e15afbb0473ecdc1cd6a35713b2ecce56e419c39a299a64dc48f1dfbb7c402f`, matching
Brain exactly; reporter/generator source and Brain's registry were not edited.

Reviewed CREATE change sets added only the 12 generated reporter resources per
account, initially disabled. Dedicated hook values were populated privately before
enabling. Enablement change sets preserve the exact template: direct changes are
rule State, with CloudFormation-derived rule-ARN references in Lambda permissions
and the DLQ policy. An initial overly strict local review assertion stopped before
execution; inspection confirmed both stacks still disabled, then all dependent
entries were validated explicitly before execution. No AWS deployment failed.

Scheduled reconciliation seeded these detailed snapshots before the explicit
initial reconciliation calls; those calls both succeeded with `delivered: 0`,
confirming duplicate suppression rather than posting duplicate snapshots:

- Arcane Kitchen: `main`, deployment **#10**, **SUCCEED**; observed
  `2026-12-03 13:54:58 UTC`.
  [Verified report](https://bender.elevatorrobot.com/elevator-robot/pl/np3d8kmbrbnd3cgnf88d49bzdr).
- Elevator Robot: `main`, deployment **#82**, **SUCCEED**; observed
  `2026-12-03 13:54:17 UTC`.
  [Verified report](https://bender.elevatorrobot.com/elevator-robot/pl/y8whh4kx7pgsuc1aegbnftpknw).

Both posts contain status/timing/commit fields, BUILD/DEPLOY/VERIFY step tables,
navigation links, and a details card. The live Deployments `/apps` endpoint lists
Brain plus both additions, and `/reports` parses each project's correct snapshot
and steps. Both DLQs had zero visible and in-flight messages at verification.

This verifies seeded/scheduled delivery, explicit reconciliation, duplicate
suppression, and plugin readback—not later genuine Amplify event delivery. No
build was triggered. Observe the next naturally occurring deployment separately.
Failure/error rendering and reconciliation behavior are covered by the existing
23 passing unit tests; no live failing build was manufactured.

Final readback confirms all Amplify app/branch/domain configuration digests
(including Sky), Brain stack/template/Lambda/routes, and all existing Mattermost
hooks are unchanged. Existing GitHub plugin configuration remains present; only
the scoped Deployments Apps setting was patched.

Local validation:

```sh
python3 -m unittest discover -s integrations/amplify-mattermost -p 'test_*.py' -v
python3 integrations/amplify-mattermost/template.py integrations/amplify-mattermost/registry.arcane-kitchen.json
python3 integrations/amplify-mattermost/template.py integrations/amplify-mattermost/registry.elevatorrobot.json
git diff --check
```

Both generated templates also passed AWS `validate-template` and reviewed change
sets in their explicit target account.

## Operations

Use the [activation sequence](amplify-mattermost.md#activation-and-maintenance)
with the correct per-account registry and approved explicit profile. Never put
another account's app ID in Brain's registry or reuse a GitHub webhook.

The Deployments plugin Apps configuration is appended narrowly, preserving Brain
and any unrelated entries; it contains metadata only and respects channel access.

To pause an installation, review/apply a parameter-only CloudFormation update to
`Enabled=false` in that account. Do not delete app/source resources. Removing a
project's plugin entry or revoking its dedicated hook requires a separately
explicitly authorized change. Secrets are retained on stack deletion; deletion
and cleanup are not part of this rollout.

Each account adds one webhook secret (normally about $0.40/month plus API calls),
one 256 MiB Lambda, two EventBridge rules (five-minute reconciliation), an
on-demand DynamoDB table, encrypted SQS DLQ, and a 14-day CloudWatch log group.
Usage and regional pricing determine additional charges; this is not a billing
measurement. Existing delivery TTL and DLQ retention match Brain (90 and 14 days).
