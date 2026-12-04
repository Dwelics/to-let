"""The background jobs as a whole (task P3-I08): what runs when, that nothing piles up, and that
a real Procrastinate worker runs our jobs against PostgreSQL."""

from __future__ import annotations

from collections import Counter

import pytest
from django.db import connections
from procrastinate import exceptions
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.accounts import tasks as account_tasks
from apps.listings.tasks import freshness_timers
from apps.media import tasks as media_tasks
from apps.media.models import MediaStatus

# What runs when (cron in UTC; India = UTC + 5:30).
SCHEDULE = {
    "media.process_media": "* * * * *",  # clips, retries, abandoned uploads
    "outbox.send_due": "* * * * *",  # messages (never 9 pm - 8 am in India)
    "listings.freshness_timers": "7 * * * *",  # 7 days -> fresh answer; 21 days -> expired
    "accounts.purge_auth_records": "45 21 * * *",  # 03:15 India
    "outbox.purge_finished": "55 21 * * *",  # 03:25 India
    "builtin:procrastinate.builtin_tasks.remove_old_jobs": "5 22 * * *",  # 03:35 India
    "demo.keep_fresh": "10 2 * * *",  # 07:40 India; demo mode only (ADR-0010 D-57)
    "listings.owner_checks": "30 3 * * *",  # 09:00 India: the weekly "still free?" (P4-I06)
    "seeker.alerts": "20 * * * *",  # "Tell me when one comes" (P4-I07)
    "posting.timers": "* * * * *",  # posted homes move on; owners' answers (ADR-0011)
}


def test_every_job_runs_on_its_schedule():
    found = {
        task_name: periodic.cron
        for (task_name, _id), periodic in app.periodic_registry.periodic_tasks.items()
    }

    assert found == SCHEDULE


def test_no_job_can_pile_up():
    """Each periodic job has a queueing lock (at most one waiting), and the every-minute and
    hourly ones a lock too (never two runs at once)."""
    for (task_name, _id), periodic in app.periodic_registry.periodic_tasks.items():
        task, kwargs = periodic.task, periodic.configure_kwargs
        assert kwargs.get("queueing_lock") or task.queueing_lock, task_name
        if SCHEDULE[task_name].split()[1] == "*":  # every minute or every hour
            assert task.lock, task_name


@pytest.mark.django_db
def test_a_second_waiting_copy_is_refused():
    freshness_timers.defer(timestamp=1)

    with pytest.raises(exceptions.AlreadyEnqueued):
        freshness_timers.defer(timestamp=2)


@pytest.fixture
def short_lived_connections():
    """The worker runs plain tasks in a thread pool, and Procrastinate closes that thread's
    Django connection after each task only when it is "old" (CONN_MAX_AGE, 60 s in our
    settings, which suits a long-running worker). Here every connection is old at once, so
    none outlives the test (else the test database can't be dropped at the end)."""
    database = connections.settings["default"]
    kept = database["CONN_MAX_AGE"]
    database["CONN_MAX_AGE"] = 0
    yield
    database["CONN_MAX_AGE"] = kept


@pytest.mark.django_db(transaction=True)
def test_a_real_worker_runs_a_job_against_postgresql(short_lived_connections):
    freshness_timers.defer(timestamp=0)

    with app.replace_connector(app.connector.get_worker_connector()):
        app.run_worker(wait=False, install_signal_handlers=False, listen_notify=False)

    assert ProcrastinateJob.objects.filter(
        task_name="listings.freshness_timers", status="succeeded"
    ).exists()


def test_the_media_job_processes_and_cleans_up(monkeypatch):
    monkeypatch.setattr(
        media_tasks.pipeline,
        "process_pending",
        lambda limit: Counter({MediaStatus.READY: 2, MediaStatus.UPLOADED: 1}),
    )
    monkeypatch.setattr(media_tasks.pipeline, "purge_abandoned", lambda: 3)

    assert media_tasks.process_media(timestamp=0) == {
        "ready": 2,
        "failed": 0,
        "retry": 1,
        "purged": 3,
    }


def test_the_login_clean_up_job(monkeypatch):
    monkeypatch.setattr(account_tasks, "purge_auth_records", lambda: (4, 1))
    monkeypatch.setattr(account_tasks, "purge_idle_login_counts", lambda: 2)

    assert account_tasks.purge_auth_records_job(timestamp=0) == {
        "codes": 4,
        "sessions": 1,
        "login_counts": 2,
    }
