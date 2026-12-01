package org.polybrain.tasks.health.data

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.core.handlers.ReplaceFileCorruptionHandler
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import org.polybrain.tasks.health.BuildConfig

// An unclean shutdown can leave the file zero-filled; without a handler every
// read throws CorruptionException and the app crashes on launch. Start over
// from empty prefs instead (debug builds then fall back to the DEV_* defaults).
private val Context.dataStore: DataStore<Preferences> by preferencesDataStore(
    name = "settings",
    corruptionHandler = ReplaceFileCorruptionHandler { emptyPreferences() },
)

data class SettingsSnapshot(
    val serverUrl: String,
    val apiToken: String,
    val lastSyncEpochMs: Long,
    val lastSyncError: String,
) {
    val isConfigured: Boolean get() = serverUrl.isNotBlank() && apiToken.isNotBlank()
}

class Settings(private val context: Context) {

    val flow: Flow<SettingsSnapshot> = context.dataStore.data.map { prefs ->
        // Fall back to build-time defaults (injected from android/local.properties
        // or env vars on debug builds; empty on release) when DataStore is blank.
        // This lets a fresh debug install of the app come up already pointed at
        // the dev server without needing to type into Settings every time.
        SettingsSnapshot(
            serverUrl = prefs[SERVER_URL].orEmpty()
                .ifBlank { BuildConfig.DEV_SERVER_URL },
            apiToken = prefs[API_TOKEN].orEmpty()
                .ifBlank { BuildConfig.DEV_API_TOKEN },
            lastSyncEpochMs = prefs[LAST_SYNC_MS] ?: 0L,
            lastSyncError = prefs[LAST_SYNC_ERROR].orEmpty(),
        )
    }

    suspend fun snapshot(): SettingsSnapshot = flow.first()

    suspend fun saveServerConfig(url: String, token: String) {
        context.dataStore.edit { prefs ->
            prefs[SERVER_URL] = url.trim()
            prefs[API_TOKEN] = token.trim()
        }
    }

    /**
     * The login the browser is open for (see [OAuthLogin]). Kept here rather
     * than in memory: Android may well kill the app while the user is in the
     * browser typing their password.
     */
    suspend fun savePendingLogin(pending: OAuthLogin.Pending) {
        context.dataStore.edit { prefs ->
            prefs[LOGIN_SERVER_URL] = pending.serverUrl
            prefs[LOGIN_VERIFIER] = pending.verifier
            prefs[LOGIN_STATE] = pending.state
        }
    }

    suspend fun pendingLogin(): OAuthLogin.Pending? {
        val prefs = context.dataStore.data.first()
        return OAuthLogin.Pending(
            serverUrl = prefs[LOGIN_SERVER_URL] ?: return null,
            verifier = prefs[LOGIN_VERIFIER] ?: return null,
            state = prefs[LOGIN_STATE] ?: return null,
        )
    }

    suspend fun clearPendingLogin() {
        context.dataStore.edit { prefs ->
            prefs.remove(LOGIN_SERVER_URL)
            prefs.remove(LOGIN_VERIFIER)
            prefs.remove(LOGIN_STATE)
        }
    }

    suspend fun recordSyncSuccess(epochMs: Long) {
        context.dataStore.edit { prefs ->
            prefs[LAST_SYNC_MS] = epochMs
            prefs.remove(LAST_SYNC_ERROR)
        }
    }

    suspend fun recordSyncFailure(error: String) {
        context.dataStore.edit { prefs ->
            prefs[LAST_SYNC_ERROR] = error
        }
    }

    /**
     * IDs of bike-ride sessions already posted to the server. Used by
     * [HealthSyncWorker] to avoid re-posting the same ride on each 7-day
     * window re-sync. Kept as an opaque set — we don't need ordering or
     * timestamps because sessions don't mutate after they finish.
     */
    suspend fun syncedBikeSessionIds(): Set<String> =
        context.dataStore.data.first()[SYNCED_BIKE_SESSION_IDS].orEmpty()

    suspend fun addSyncedBikeSessionIds(ids: Collection<String>) {
        if (ids.isEmpty()) return
        context.dataStore.edit { prefs ->
            val existing = prefs[SYNCED_BIKE_SESSION_IDS].orEmpty()
            prefs[SYNCED_BIKE_SESSION_IDS] = existing + ids
        }
    }

    /**
     * Story ids whose trips are currently being location-tracked on this phone.
     * The local source of truth for whether [TripLocationService] should run:
     * survives an app kill (tracking resumes on reopen) but not a reboot.
     */
    suspend fun trackedStoryIds(): Set<String> =
        context.dataStore.data.first()[TRACKED_STORY_IDS].orEmpty()

    suspend fun addTrackedStoryId(id: Long) {
        context.dataStore.edit { prefs ->
            prefs[TRACKED_STORY_IDS] = prefs[TRACKED_STORY_IDS].orEmpty() + id.toString()
        }
    }

    suspend fun removeTrackedStoryId(id: Long) {
        context.dataStore.edit { prefs ->
            prefs[TRACKED_STORY_IDS] = prefs[TRACKED_STORY_IDS].orEmpty() - id.toString()
        }
    }

    suspend fun replaceTrackedStoryIds(ids: Collection<Long>) {
        context.dataStore.edit { prefs ->
            prefs[TRACKED_STORY_IDS] = ids.map { it.toString() }.toSet()
        }
    }

    /**
     * Whether location tracking is paused. Global (a single [TripLocationService]
     * records one shared trail), decoupled from a trip being active: pausing
     * stops sampling without dropping the trail; only finishing the last trip
     * clears it. Reset to false when the last trip finishes.
     */
    suspend fun trackingPaused(): Boolean =
        context.dataStore.data.first()[TRACKING_PAUSED] ?: false

    suspend fun setTrackingPaused(paused: Boolean) {
        context.dataStore.edit { prefs -> prefs[TRACKING_PAUSED] = paused }
    }

    val trackingPausedFlow: Flow<Boolean> =
        context.dataStore.data.map { it[TRACKING_PAUSED] ?: false }

    /**
     * The moment (a local date and time, ISO 8601) up to which task
     * reminders have been raised: one that falls before it is not raised
     * again (see `sync/ReminderScheduler`). Null until the first look.
     */
    suspend fun remindedUpTo(): String? = context.dataStore.data.first()[REMINDED_UP_TO]

    suspend fun setRemindedUpTo(value: String) {
        context.dataStore.edit { prefs -> prefs[REMINDED_UP_TO] = value }
    }

    /** Whether the Today screen has asked for notifications, for reminders. */
    suspend fun notificationsAsked(): Boolean =
        context.dataStore.data.first()[NOTIFICATIONS_ASKED] ?: false

    suspend fun setNotificationsAsked() {
        context.dataStore.edit { prefs -> prefs[NOTIFICATIONS_ASKED] = true }
    }

    private companion object {
        val SERVER_URL = stringPreferencesKey("server_url")
        val API_TOKEN = stringPreferencesKey("api_token")
        val LOGIN_SERVER_URL = stringPreferencesKey("login_server_url")
        val LOGIN_VERIFIER = stringPreferencesKey("login_verifier")
        val LOGIN_STATE = stringPreferencesKey("login_state")
        val LAST_SYNC_MS = longPreferencesKey("last_sync_ms")
        val LAST_SYNC_ERROR = stringPreferencesKey("last_sync_error")
        val SYNCED_BIKE_SESSION_IDS = stringSetPreferencesKey("synced_bike_session_ids")
        val TRACKED_STORY_IDS = stringSetPreferencesKey("tracked_story_ids")
        val TRACKING_PAUSED = booleanPreferencesKey("tracking_paused")
        val REMINDED_UP_TO = stringPreferencesKey("reminded_up_to")
        val NOTIFICATIONS_ASKED = booleanPreferencesKey("notifications_asked")
    }
}
