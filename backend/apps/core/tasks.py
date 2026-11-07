"""Housekeeping of the job queue itself (task P3-I08). Cron times are in UTC.

The every-minute jobs leave about 2,900 finished rows a day in Procrastinate's own table; its
built-in task deletes finished jobs (succeeded, failed, cancelled, aborted) after a week [E].
"""

from __future__ import annotations

from procrastinate import builtin_tasks
from procrastinate.contrib.django import app

KEEP_FINISHED_JOBS_HOURS = 7 * 24  # [E] long enough to look into a failure

# Daily at 22:05 UTC (03:35 in India).
app.periodic(
    cron="5 22 * * *",
    periodic_id="remove-old-jobs",
    queueing_lock="remove-old-jobs",
    task_kwargs={
        "max_hours": KEEP_FINISHED_JOBS_HOURS,
        "remove_failed": True,
        "remove_cancelled": True,
        "remove_aborted": True,
    },
)(builtin_tasks.remove_old_jobs)
