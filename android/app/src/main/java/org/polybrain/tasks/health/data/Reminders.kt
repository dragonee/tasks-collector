package org.polybrain.tasks.health.data

import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.format.DateTimeFormatter

// Which tasks to remind of, and when. There is no push from the server: the
// phone decides from the plans it keeps (SavedPlans: today and tomorrow)
// with the task calls it has queued on top, as the Today list does. The
// alarm and the notification are sync/ReminderScheduler's.
//
// Nothing here touches Android, so it is tested on the JVM.

/** [task] is to be reminded of at [at] on [day]. */
data class Reminder(val day: LocalDate, val at: LocalTime, val task: Task) {
    val moment: LocalDateTime get() = day.atTime(at)
}

private val TIME = DateTimeFormatter.ofPattern("HH:mm")

/**
 * One for each open row of the Daily plan of [day] that has a time, daily or
 * not. A daily task with all its steps done is not open, whatever its row of
 * another day says.
 */
fun reminders(day: LocalDate, rows: List<Task>): List<Reminder> = rows.mapNotNull { row ->
    val at = row.remindAt?.let { runCatching { LocalTime.parse(it, TIME) }.getOrNull() }
    if (at == null || row.done || (row.isDaily && row.doneCount >= row.total)) null
    else Reminder(day, at, row)
}

/**
 * The reminders of [today] and of the day after: the Daily plans [account]
 * last fetched for them, with the outbox's task calls on top. A call the
 * server refused is left out, as the list leaves it out: the task is not
 * done for it.
 */
fun reminders(plans: SavedPlans, outbox: Outbox, account: String, today: LocalDate): List<Reminder> {
    val ops = outbox.tasks().filterNot { it.failedPermanently }.mapNotNull { it.task }
    return listOf(today, today.plusDays(1)).flatMap { day ->
        val kept = plans.load(account, day.toString())?.agenda?.daily?.tasks.orEmpty()
        reminders(day, kept.withPending(ops, day.toString()))
    }
}

/**
 * What to do now: notify of [due], and look again at [next] (null: there is
 * nothing left to remind of in the plans kept).
 */
data class ReminderPlan(val due: List<Reminder>, val next: LocalDateTime?)

/**
 * What to do at [now], when reminders up to [upTo] have been raised. Due is
 * what is today's and fell after [upTo], up to [now]: none is raised twice,
 * one missed while the phone was off is raised later the same day, and
 * yesterday's never. With something due, the next look is [now].
 */
fun List<Reminder>.at(now: LocalDateTime, upTo: LocalDateTime): ReminderPlan {
    val due = filter { it.day == now.toLocalDate() && it.moment > upTo && it.moment <= now }
    val next = if (due.isNotEmpty()) now else filter { it.moment > now }.minOfOrNull { it.moment }
    return ReminderPlan(due, next)
}
