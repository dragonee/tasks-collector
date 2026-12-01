import Foundation

// Which tasks to remind of, and when. There is no push from the server: the
// phone decides from the plans it keeps (`SavedPlans`: today and tomorrow)
// with the task calls it has queued on top, as the Today list does. The
// notifications themselves are `Sync/ReminderCenter.swift`'s.
//
// iOS shows a notification planned ahead at its time without running the
// app, so what is planned is every reminder still to come, each once; there
// is no mark of what was raised already.
//
// Nothing here touches UserNotifications, so it is unit-tested.

/// A time of day as a task's `remindAt` gives it, "20:00".
struct TimeOfDay: Hashable, Sendable {
    let hour: Int
    let minute: Int

    /// Nil unless `text` is HH:mm, two digits each, a time of day.
    init?(_ text: String) {
        let parts = text.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 2,
              parts.allSatisfy({ $0.count == 2 && $0.allSatisfy { $0.isASCII && $0.isWholeNumber } }),
              let hour = Int(parts[0]), let minute = Int(parts[1]),
              (0..<24).contains(hour), (0..<60).contains(minute)
        else { return nil }
        self.hour = hour
        self.minute = minute
    }
}

/// `task` is to be reminded of at `at` on `day`.
struct Reminder: Equatable, Sendable {
    let day: Day
    let at: TimeOfDay
    let task: PlannedTask

    /// What every reminder's identifier starts with.
    static let prefix = "reminder|"

    /// What names its notification: one for each day and task, so planning
    /// it again replaces it.
    var identifier: String { "\(Self.prefix)\(day.iso)|\(task.key)" }

    /// When it goes off: the day and the time, read in the zone the phone
    /// is in by then.
    var dateComponents: DateComponents {
        DateComponents(year: day.year, month: day.month, day: day.day, hour: at.hour, minute: at.minute)
    }

    func moment(calendar: Calendar = .current) -> Date {
        calendar.date(from: dateComponents) ?? .distantPast
    }

    /// The key of the task a reminder's identifier names; nil for one that
    /// is not a reminder's.
    static func taskKey(of identifier: String) -> String? {
        guard identifier.hasPrefix(prefix) else { return nil }
        // The day, a bar, and the key, which may have bars of its own.
        let rest = identifier.dropFirst(prefix.count)
        guard rest.count > 11, rest.dropFirst(10).first == "|" else { return nil }
        return String(rest.dropFirst(11))
    }
}

/// One for each open row of the Daily plan of `day` that has a time, daily or
/// not. A daily task with all its steps done is not open, whatever its row of
/// another day says.
func reminders(day: Day, rows: [PlannedTask]) -> [Reminder] {
    rows.compactMap { row in
        guard let at = row.remindAt.flatMap(TimeOfDay.init),
              !row.done,
              !(row.isDaily && row.doneCount >= row.total)
        else { return nil }
        return Reminder(day: day, at: at, task: row)
    }
}

/// The reminders of `today` and of the day after: the Daily plans `account`
/// last fetched for them, with the outbox's task calls on top. A call the
/// server refused is left out, as the list leaves it out: the task is not
/// done for it. A daily task open on the last of those days whose plan is
/// kept is reminded on the days after it too (`ahead`).
func reminders(plans: SavedPlans, outbox: Outbox, account: String, today: Day) async -> [Reminder] {
    let ops = await outbox.tasks().filter { !$0.failedPermanently }.compactMap(\.task)
    var all: [Reminder] = []
    var lastKept: Day?
    for day in [today, today.adding(days: 1)] {
        let saved = await plans.load(account: account, day: day.iso)
        if saved != nil { lastKept = day }
        let rows = (saved?.agenda.daily.tasks ?? []).withPending(ops, on: day.iso)
        all += reminders(day: day, rows: rows)
    }
    if let lastKept {
        all += ahead(all, after: lastKept)
    }
    return all
}

/// The daily tasks open on `last`, the last day whose plan is kept, reminded
/// at the same time on the `days` after it as well: iOS may not run the app
/// for days, and those days' steps cannot have been done yet. `reminders`
/// are those of the days kept: each day a task is open on is a step to be
/// done before the days after. It is reminded of on no more days than it has
/// steps left after those, and each says the step it will be on if none is
/// missed.
func ahead(_ reminders: [Reminder], after last: Day, days: Int = 6) -> [Reminder] {
    reminders.filter { $0.day == last && $0.task.isDaily }.flatMap { reminder in
        let before = reminders.count { $0.task.key == reminder.task.key }
        let left = reminder.task.total - reminder.task.doneCount - before
        return (0..<max(0, min(days, left))).map { k in
            Reminder(
                day: last.adding(days: k + 1),
                at: reminder.at,
                task: reminder.task.stepped(by: before + k)
            )
        }
    }
}

/// How many notifications iOS keeps planned for an app: the soonest this
/// many, the rest are dropped.
let plannedNotificationsKept = 64

/// The reminders to have planned at `now`: those still to come, one for
/// each identifier, soonest first, as many as iOS keeps.
func upcoming(_ reminders: [Reminder], now: Date, calendar: Calendar = .current) -> [Reminder] {
    var seen = Set<String>()
    let coming = reminders
        .map { (reminder: $0, moment: $0.moment(calendar: calendar)) }
        .filter { $0.moment > now && seen.insert($0.reminder.identifier).inserted }
        .sorted { $0.moment < $1.moment }
        .map(\.reminder)
    return Array(coming.prefix(plannedNotificationsKept))
}

/// The reminders among `identifiers` that are not among `wanted`, to be
/// taken down: of the notifications planned, those no longer to come; of
/// those shown, those whose task is no longer open on their day (or whose
/// day is past). Identifiers that are no reminder's are left alone.
func unwanted(_ identifiers: [String], wanted: [Reminder]) -> [String] {
    let keep = Set(wanted.map(\.identifier))
    return identifiers.filter { Reminder.taskKey(of: $0) != nil && !keep.contains($0) }
}
