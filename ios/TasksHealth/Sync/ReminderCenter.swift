import Foundation
import UserNotifications

/// The task reminders as local notifications. `plan()` keeps one planned for
/// each open task with a time on the plans kept for today and tomorrow (and
/// the days after for a daily task, see `ahead`), at that time on its day,
/// and takes down a shown one whose task is no longer open.
///
/// iOS shows a planned notification at its time whether the app runs or not,
/// and runs nothing of the app then: a reminder says what the phone knew at
/// the last `plan()`. So it is planned again whenever that changes: plans
/// saved, a task call queued, sent, refused, retried or thrown away, a login
/// gone.
@MainActor
final class ReminderCenter: NSObject, UNUserNotificationCenterDelegate {

    private let settings: Settings
    private let outbox: Outbox
    private let savedPlans: SavedPlans

    /// Turns to today's list: what tapping a reminder does.
    var onOpen: (() -> Void)?

    /// One plan at a time, in the order asked for: a later one reads what an
    /// earlier one may not have, and must not be undone by it.
    private var planning: Task<Void, Never>?
    private var askedToNotify = false

    init(settings: Settings, outbox: Outbox, savedPlans: SavedPlans) {
        self.settings = settings
        self.outbox = outbox
        self.savedPlans = savedPlans
        super.init()
        // Set before the app has finished launching, so a tap that launched
        // it reaches `didReceive`.
        UNUserNotificationCenter.current().delegate = self
    }

    /// Make the planned and shown reminders what the plans kept and the
    /// outbox say now. Returns the work, for a caller that has to wait for
    /// it (a background refresh).
    @discardableResult
    func plan() -> Task<Void, Never> {
        let previous = planning
        let next = Task {
            await previous?.value
            await reconcile()
        }
        planning = next
        return next
    }

    /// Ask to show notifications, once per launch, unless the user has been
    /// asked before: the first time a task with a time is on the list.
    func askToNotify() {
        guard !askedToNotify else { return }
        askedToNotify = true
        Task { await Self.askIfNotYetAsked() }
    }

    private func reconcile() async {
        let snapshot = settings.snapshot
        let now = Date()
        // Logged out: none, so they don't outlive the login.
        var open: [Reminder] = []
        if snapshot.isConfigured {
            let account = SavedPlans.account(serverUrl: snapshot.serverUrl, apiToken: snapshot.apiToken)
            open = await reminders(plans: savedPlans, outbox: outbox, account: account, today: Day(now))
        }
        await Self.apply(planned: upcoming(open, now: now), shown: open)
    }

    // The centre is not to be handed between threads: what talks to it
    // takes it where it runs, and only plain values go in and out.

    /// Have `planned` and nothing else of the reminders planned, and take
    /// down a shown one that is not among `shown`.
    private nonisolated static func apply(planned: [Reminder], shown: [Reminder]) async {
        let center = UNUserNotificationCenter.current()
        let pending = await center.pendingNotificationRequests().map(\.identifier)
        center.removePendingNotificationRequests(withIdentifiers: unwanted(pending, wanted: planned))
        let delivered = await center.deliveredNotifications().map(\.request.identifier)
        center.removeDeliveredNotifications(withIdentifiers: unwanted(delivered, wanted: shown))
        // One planned again replaces itself, with its text as it is now.
        for reminder in planned {
            try? await center.add(request(reminder))
        }
    }

    private nonisolated static func request(_ reminder: Reminder) -> UNNotificationRequest {
        let content = UNMutableNotificationContent()
        content.title = reminder.task.shown
        content.body = "Still open today"
        content.sound = .default
        let trigger = UNCalendarNotificationTrigger(dateMatching: reminder.dateComponents, repeats: false)
        return UNNotificationRequest(identifier: reminder.identifier, content: content, trigger: trigger)
    }

    private nonisolated static func askIfNotYetAsked() async {
        let center = UNUserNotificationCenter.current()
        guard await center.notificationSettings().authorizationStatus == .notDetermined else { return }
        _ = try? await center.requestAuthorization(options: [.alert, .sound])
    }

    // MARK: UNUserNotificationCenterDelegate

    /// A reminder that comes while the app is open shows as a banner too.
    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .list, .sound]
    }

    /// A reminder tapped opens today's list.
    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse
    ) async {
        guard Reminder.taskKey(of: response.notification.request.identifier) != nil else { return }
        await MainActor.run { onOpen?() }
    }
}
