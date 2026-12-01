"""A task that repeats daily: "Write journal (21) @daily".

It is one counted task that travels. It takes one step a day
(``operations.complete``) and has a line on each day's Daily plan it was
carried to (``carry``), until all its steps are done. Read from the Daily
plan of a day, it is done when a step was done on that day (``agenda``);
read from anywhere else it is a counted task like any other.
"""

import datetime

from django.db import transaction
from django.db.models import Max

from ...models import PlanLine, Task, TaskCompleted, Thread
from ..progress import marker_value
from . import documents, operations
from .tokens import DAILY, without_repeat

# How far past the server's day a read still carries a task: the phones
# fetch today and tomorrow, and the server's day is not the user's.
CARRY_AHEAD = datetime.timedelta(days=2)


def steps_on(tasks, days):
    """{(task id, day): step} for those of ``tasks`` that repeat daily, for
    each of ``days`` they had a step on. One query; none when no task
    repeats."""
    repeating = [task.pk for task in tasks if task.repeat == DAILY]
    if not repeating or not days:
        return {}

    steps = {}
    completions = TaskCompleted.objects.filter(
        task__in=repeating, day__in=days
    ).values_list("task_id", "day", "text")
    for task_id, day, text in completions:
        # The text of a step shows it: "Write journal (4)".
        step = marker_value(text) or 1
        steps[(task_id, day)] = max(step, steps.get((task_id, day), 0))
    return steps


def _behind(user, day):
    """The open daily tasks ``user`` may change whose latest line on their
    Daily plans is on a day before ``day``."""
    tasks = (
        Task.objects.editable_by(user)
        .filter(
            repeat=DAILY,
            plan_lines__plan__thread__user=user,
            plan_lines__plan__thread__name=Thread.DAILY,
        )
        .annotate(latest=Max("plan_lines__plan__pub_date"))
        .filter(latest__lt=day)
    )
    return [task for task in tasks if not task.done]


def carry(user, day):
    """Put each open daily task of ``user``'s on their Daily plan of ``day``
    when the latest Daily plan it is on is of a day before.

    Run where a day's plan is read, so a daily task is on each day until it
    is done: a day missed needs nothing, the next day read gets the line.
    Not for a day past today + ``CARRY_AHEAD``, so browsing far ahead makes
    no rows.
    """
    from ..today.operations import lock_day

    if day > datetime.date.today() + CARRY_AHEAD:
        return
    if not _behind(user, day):
        return

    with transaction.atomic():
        thread = lock_day(user)
        # Again under the lock: another read may have carried them meanwhile.
        behind = _behind(user, day)
        if not behind:
            return
        plan = documents.plan_for(thread, day, create=True)
        for task in behind:
            documents.append_task(plan, task)


def finished(task, day):
    """``task`` had its last step done on ``day``: it is taken off the Daily
    plans after that day (the lines reads of those days carried it to)."""
    PlanLine.objects.filter(
        task=task, plan__thread__name=Thread.DAILY, plan__pub_date__gt=day
    ).delete()


def _stop_repeating(task):
    operations.rename(task, without_repeat(task.text))


def removed(task, plan):
    """``task`` was taken off ``plan`` ("Remove" on the phone). A daily task
    taken off a Daily plan stops repeating: ``@daily`` is taken out of its
    text, and it is taken off the Daily plans after that day, which reads
    carried it to (the phones read tomorrow's plan ahead). The lines of the
    days before stay."""
    if plan.thread.name != Thread.DAILY:
        return
    task = Task.objects.filter(pk=task.pk, repeat=DAILY).first()
    if task is None:
        return
    finished(task, plan.pub_date)
    _stop_repeating(task)


def left(lines):
    """``lines`` are (task, plan) of tasks whose lines were taken out of
    plans in one edit of the day page.

    A daily task taken off the latest Daily plan it was on stops repeating:
    ``@daily`` is taken out of its text, or the next read would carry it
    back. Taken off an earlier day (it is on a later one: tomorrow's editor
    still has it, or the line was moved there) it skipped that day and goes
    on.
    """
    latest = {}
    for task, plan in lines:
        if task.repeat != DAILY or plan.thread.name != Thread.DAILY:
            continue
        known = latest.get(task.pk)
        if known is None or plan.pub_date > known.pub_date:
            latest[task.pk] = plan

    for task in Task.objects.filter(pk__in=latest, repeat=DAILY):
        plan = latest[task.pk]
        later = PlanLine.objects.filter(
            task=task, plan__thread=plan.thread, plan__pub_date__gte=plan.pub_date
        )
        if not later.exists():
            _stop_repeating(task)
