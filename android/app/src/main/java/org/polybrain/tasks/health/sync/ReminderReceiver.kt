package org.polybrain.tasks.health.sync

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Runs [ReminderScheduler.fire] when the reminder alarm goes off, after a
 * restart (alarms don't survive one) and when the clock or the time zone is
 * changed (the alarm was set for a moment of the old one).
 *
 * A receiver and not a WorkManager job: Doze holds a job back at exactly the
 * moment an allow-while-idle alarm gets through, and an expedited job needs a
 * notification of its own below Android 12.
 */
class ReminderReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action !in ACTIONS) return
        val app = context.applicationContext
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                // A receiver has about ten seconds, fetching the plans
                // included.
                withTimeoutOrNull(RUN_TIMEOUT_MS) { ReminderScheduler.fire(app) }
            } catch (t: Throwable) {
                // Nothing to tell anyone; the next plans fetched or task
                // call queued sets the alarm again.
            } finally {
                pending.finish()
            }
        }
    }

    private companion object {
        const val RUN_TIMEOUT_MS = 9_000L

        // The alarm's own, and those of the manifest's filter.
        val ACTIONS = setOf(
            ReminderScheduler.ACTION_REMIND,
            Intent.ACTION_BOOT_COMPLETED,
            Intent.ACTION_TIMEZONE_CHANGED,
            Intent.ACTION_TIME_CHANGED,
        )
    }
}
