# GitHub notifications in Mattermost

The **Brain in Cup** channel (`#brainincup`) receives detailed development
notifications through a channel-locked Mattermost incoming webhook.
The repository secret `BRAININCUP_MATTERMOST_WEBHOOK_URL` holds its URL.
Never place that URL in source, workflow output, or a PR.

## Events and details

- PRs: opened (including drafts), edited, reopened, new commits, closed/merged,
  draft/readiness changes, assignments, labels, review requests, milestones,
  locking, auto-merge settings, and merge-queue changes.
- PR discussion comments: created, edited, and deleted. Ordinary issue comments
  are filtered out.
- Reviews: submitted, edited, and dismissed; inline review comments:
  created, edited, and deleted.
- `main` pushes: commit summaries and a comparison link, including direct pushes
  and merge commits. A PR merge produces a PR-status notification and a separate
  main-update summary.

PR messages include the title/link, actor, author, branches, available change
statistics, commit IDs, and a bounded description or comment/review excerpt.
Deleted inline-comment contents cannot be retrieved from GitHub; those messages
identify the PR, actor, and comment ID instead.

## Workflow boundary

`mattermost-notifications.yml` handles `pull_request_target`, PR discussion
comments, `main` pushes, and manual connection tests. Its secret-bearing job
checks out **only `main`**, with persisted checkout credentials disabled.
No PR head code or artifacts are executed.

Review events use the secret-free `mattermost-review-events.yml` relay because
fork PR workflows cannot access repository secrets. A successful run forwards
only the event type/action and numeric PR/review/comment IDs in its run name.
The trusted `workflow_run` receiver validates that reference and fetches details
from fixed GitHub API routes. Fork workflows remain subject to GitHub's configured
approval policy. Re-running a notification workflow can resend its message.

Events are not grouped into cancel-in-progress concurrency queues. Transient
Mattermost delivery errors retry up to three times, then fail the Actions job.
Delivery is at-least-once: a timeout after acceptance or a manual rerun can
produce a duplicate. Failures are visible in **Actions → Mattermost notifications**.
External text is escaped and mentions are neutralized.

## Verify and maintain

```sh
python3 -m unittest discover -s scripts/notifications -p 'test_*.py' -v
gh workflow run mattermost-notifications.yml --ref main
```

The first command is offline. The second sends a clearly labeled connection-test
message to the configured channel. Workflow code becomes active after merging
to `main`; local tests alone do not establish live delivery.

To rotate the destination, create a channel-locked incoming webhook in Mattermost
and update the repository secret using `gh secret set` through standard input.
For rollback, disable **Mattermost notifications** in GitHub Actions and revoke
that incoming webhook. The application build and AWS deployment are independent
of this integration.
