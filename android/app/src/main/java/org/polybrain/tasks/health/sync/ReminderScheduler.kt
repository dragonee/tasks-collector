package org.polybrain.tasks.health.sync

import android.Manifest
import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import java.time.LocalDateTime
import java.time.ZoneId
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.polybrain.tasks.health.MainActivity
import org.polybrain.tasks.health.R
import org.polybrain.tasks.health.data.Outbox
import org.polybrain.tasks.health.data.Reminder
import org.polybrain.tasks.health.data.SavedPlans
import org.polybrain.tasks.health.data.Settings
import org.polybrain.tasks.health.data.TasksClient
import org.polybrain.tasks.health.data.at
import org.polybrain.tasks.health.data.refresh
import org.polybrain.tasks.health.data.reminders

/**
 * Task reminders (which are due is `data/Reminders.kt`): one alarm, set for
 * the next moment a task with a time is to be reminded of, and the
 * notifications.
 *
 * [schedule] is called whenever what the phone knows of the plans changes:
 * plans fetched, a task call queued, sent or thrown away. It never notifies.
 * The alarm runs [fire] (through [ReminderReceiver]), the one place that
 * does.
 *
 * The alarm is inexact (`setAndAllowWhileIdle`), so it needs no exact-alarm
 * permission: it goes off at the moment or after it, usually within
 * minutes, and gets through Doze.
 */
object ReminderScheduler {

    /** The alarm's broadcast. */
    const val ACTION_REMIND = "org.polybrain.tasks.health.action.REMIND"

    /** What a tapped reminder opens [MainActivity] with: the Today list. */
    const val ACTION_OPEN_TODAY = "org.polybrain.tasks.health.action.OPEN_TODAY"

    private const val CHANNEL_ID = "task_reminders"

    // One id for all of them; the tag (the task's key) tells them apart.
    private const val NOTIFICATION_ID = 4301

    // How long [fire] waits for the plans before it goes by the ones kept.
    private const val REFRESH_TIMEOUT_MS = 5_000L

    // The alarm, a restart and a clock change may come at once: each sees
    // the mark the one before moved, so nothing is raised twice.
    private val lock = Mutex()

    /**
     * Set the alarm for the next reminder, or cancel it when there is none
     * (or nobody is logged in), and take down the reminders shown of tasks
     * that are no longer open today.
     */
    suspend fun schedule(context: Context) {
        lock.withLock { scheduleLocked(context.applicationContext) }
    }

    /**
     * The alarm went off (or the phone restarted, or its clock changed):
     * notify of what is due, move the mark, set the next alarm.
     *
     * A task is often ticked in tc or on the web minutes before, so when
     * something looks due the plans are fetched again first. A fetch that
     * fails or takes too long leaves the plans kept.
     */
    suspend fun fire(context: Context) {
        val app = context.applicationContext
        lock.withLock {
            val settings = Settings(app)
            val snapshot = settings.snapshot()
            if (!snapshot.isConfigured) return
            withContext(Dispatchers.IO) {
                val account = SavedPlans.account(snapshot.serverUrl, snapshot.apiToken)
                val plans = SavedPlans(app)
                val outbox = Outbox(app)
                val now = LocalDateTime.now()
                val upTo = upTo(settings, now)
                fun due() = reminders(plans, outbox, account, now.toLocalDate()).at(now, upTo).due

                if (due().isNotEmpty()) {
                    withTimeoutOrNull(REFRESH_TIMEOUT_MS) {
                        runCatching {
                            plans.refresh(
                                TasksClient.build(snapshot.serverUrl, snapshot.apiToken),
                                account,
                                now.toLocalDate(),
                            )
                        }
                    }
                }
                val due = due()
                if (due.isNotEmpty() && notificationsAllowed(app)) {
                    // Refused at the last moment: the mark still moves.
                    runCatching { notify(app, due) }
                }
                settings.setRemindedUpTo(now.toString())
            }
            scheduleLocked(app)
        }
    }

    private suspend fun scheduleLocked(app: Context) = withContext(Dispatchers.IO) {
        val alarms = app.getSystemService(AlarmManager::class.java)
        val alarm = alarmIntent(app)
        val settings = Settings(app)
        val snapshot = settings.snapshot()
        if (!snapshot.isConfigured) {
            alarms.cancel(alarm)
            takeDown(app, stillOpen = emptySet())
            return@withContext
        }
        val now = LocalDateTime.now()
        val open = reminders(
            SavedPlans(app),
            Outbox(app),
            SavedPlans.account(snapshot.serverUrl, snapshot.apiToken),
            now.toLocalDate(),
        )
        val next = open.at(now, upTo(settings, now)).next
        if (next == null) {
            alarms.cancel(alarm)
        } else {
            alarms.setAndAllowWhileIdle(
                AlarmManager.RTC_WAKEUP,
                next.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli(),
                alarm,
            )
        }
        takeDown(app, open.filter { it.day == now.toLocalDate() }.map { it.task.key }.toSet())
    }

    /**
     * Up to when reminders have been raised. The first time, now: what fell
     * before the phone looked at all is not raised.
     */
    private suspend fun upTo(settings: Settings, now: LocalDateTime): LocalDateTime =
        settings.remindedUpTo()?.let { runCatching { LocalDateTime.parse(it) }.getOrNull() }
            ?: now.also { settings.setRemindedUpTo(it.toString()) }

    private fun alarmIntent(context: Context): PendingIntent = PendingIntent.getBroadcast(
        context,
        0,
        Intent(context, ReminderReceiver::class.java).setAction(ACTION_REMIND),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun notificationsAllowed(context: Context): Boolean {
        if (
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            return false
        }
        return context.getSystemService(NotificationManager::class.java).areNotificationsEnabled()
    }

    /** One notification for each task, the task as the list shows it. */
    private fun notify(context: Context, due: List<Reminder>) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_ID,
                context.getString(R.string.reminder_channel_name),
                NotificationManager.IMPORTANCE_DEFAULT,
            )
        )
        // Brings the app's one activity to the front rather than stacking
        // another, as OAuthCallbackActivity does.
        val openToday = PendingIntent.getActivity(
            context,
            0,
            Intent(context, MainActivity::class.java)
                .setAction(ACTION_OPEN_TODAY)
                .addFlags(
                    Intent.FLAG_ACTIVITY_NEW_TASK or
                        Intent.FLAG_ACTIVITY_CLEAR_TOP or
                        Intent.FLAG_ACTIVITY_SINGLE_TOP,
                ),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        for (reminder in due) {
            val notification = NotificationCompat.Builder(context, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_popup_reminder)
                .setContentTitle(reminder.task.shown)
                .setContentText(context.getString(R.string.reminder_still_open))
                .setCategory(NotificationCompat.CATEGORY_REMINDER)
                .setContentIntent(openToday)
                .setAutoCancel(true)
                .build()
            manager.notify(reminder.task.key, NOTIFICATION_ID, notification)
        }
    }

    /** Take down the reminders shown of tasks not in [stillOpen] (their keys). */
    private fun takeDown(context: Context, stillOpen: Set<String>) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.activeNotifications
            .filter { it.id == NOTIFICATION_ID && it.tag != null && it.tag !in stillOpen }
            .forEach { manager.cancel(it.tag, it.id) }
    }
}
