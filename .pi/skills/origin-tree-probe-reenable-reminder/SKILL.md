---
name: origin-tree-probe-reenable-reminder
description: Reminder to re-enable the nightly probe check cron job. Fires once on 2026-12-10 asking whether to resume the paused job. Use when the reminder triggers or to manually check the status.
---
# Origin Tree Probe Re-enable Reminder

This skill delivers a reminder about the paused nightly probe check job.

## When to use

- Scheduled: fires once on 2026-12-10 09:00
- Manual: checking the status of the paused probe job

## Background

On 2026-11-10, Josh paused the daily cron job "origin-tree nightly probe check" (job id `a49cdac934aa`) and asked to be reminded in a month about whether to turn it back on.

The GitHub Actions probe workflow itself is also disabled at the repo level (since 2026-11-10) — it still exists but no longer fires on schedule. The `probe` branch holds the 2026-11-09 snapshot and goes stale.

## Message to deliver

Short message (Matrix DM, bold, no tables, under 80 words):

1. The nightly probe check cron job has been paused since 2026-11-10.
2. The GitHub Actions probe workflow is also disabled — it still exists but no longer runs on schedule. The `probe` branch holds the 2026-11-09 snapshot.
3. Ask whether to resume:
   - Cron job: `cronjob_manage action=resume job_id=a49cdac934aa`
   - GitHub Actions: `gh workflow enable "nightly source probe"` (in the origin-tree repo)
4. Do NOT resume either yourself; just ask.

## Notes

- This is a read-only reminder — change no files and do not touch the repo.
- The original cron job was a daily read-and-report; the Actions workflow was the actual probe runner. Both are off.
- If resumed, the first probe run will produce a fresh snapshot; the first cron report will be based on week-old data.