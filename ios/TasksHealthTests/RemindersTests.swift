import Foundation
import Testing
@testable import TasksHealth

/// Which tasks are reminded of, and when: from the plans kept for today and
/// tomorrow with the outbox's task calls on top.
final class RemindersTests {

    private let dir = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    private let plans: SavedPlans
    private let outbox: Outbox

    private let today = Day(year: 2026, month: 11, day: 12)
    private var tomorrow: Day { today.adding(days: 1) }
    private let account = SavedPlans.account(serverUrl: "https://tasks", apiToken: "token")
    private let calendar = Stamp.calendar(TimeZone(identifier: "Europe/Warsaw")!)

    /// Open on its fifth step of 21, at 20:00.
    private let journal = PlannedTask(
        id: "t-j",
        text: "Write journal #journal (21) @daily @20:00",
        display: "Write journal #journal (5/21)",
        total: 21,
        doneCount: 4,
        repeats: "daily",
        remindAt: "20:00"
    )
    /// Not daily, with a time.
    private let call = PlannedTask(id: "t-call", text: "Call mum @18:30", display: "Call mum", remindAt: "18:30")
    /// No time.
    private let bank = PlannedTask(id: "t-bank", text: "call bank")

    init() {
        plans = SavedPlans(dir: dir.appending(path: "plans"))
        outbox = Outbox(dir: dir.appending(path: "outbox"))
    }

    deinit {
        try? FileManager.default.removeItem(at: dir)
    }

    /// The Daily plan of `day` as the server gave it to `account`.
    private func keep(_ day: Day, _ rows: PlannedTask..., account: String? = nil) async {
        var agenda = AgendaResponse()
        agenda.daily.tasks = rows
        await plans.save(account: account ?? self.account, day: day.iso, agenda: agenda, today: today)
    }

    @discardableResult
    private func queue(_ type: TaskOp.Kind, _ task: PlannedTask, on day: Day) async -> OutboxItem {
        await outbox.enqueueTask(TaskOp(type: type, task: task, date: day.iso), published: "t")
    }

    private func open() async -> [Reminder] {
        await reminders(plans: plans, outbox: outbox, account: account, today: today)
    }

    private func moment(_ day: Day, _ hour: Int, _ minute: Int) -> Date {
        calendar.date(from: DateComponents(year: day.year, month: day.month, day: day.day, hour: hour, minute: minute))
            ?? .distantPast
    }

    private func upcoming(_ reminders: [Reminder], at now: Date) -> [Reminder] {
        TasksHealth.upcoming(reminders, now: now, calendar: calendar)
    }

    // MARK: Which tasks

    @Test func anOpenTaskWithATimeIsPlannedUntilItsTimeComes() {
        let found = reminders(day: today, rows: [call, bank])

        #expect(found == [Reminder(day: today, at: TimeOfDay("18:30")!, task: call)])
        #expect(upcoming(found, at: moment(today, 18, 29)).count == 1)
        // Its time has come: iOS has shown it, or the app was not running
        // to plan it; nothing is raised late.
        #expect(upcoming(found, at: moment(today, 18, 30)).isEmpty)
        #expect(upcoming(found, at: moment(today, 21, 0)).isEmpty)
    }

    @Test func aTaskDoneOrTickedOnThePhoneIsNotRemindedOf() async {
        var doneCall = call
        doneCall.done = true
        await keep(today, doneCall, journal)

        await queue(.complete, journal, on: today)

        #expect(await open().isEmpty)
    }

    @Test func aTickTheServerRefusedIsNotTakenForDone() async {
        await keep(today, call)
        var refused = await queue(.complete, call, on: today)
        refused.failedPermanently = true
        await outbox.update(refused)

        #expect(await open().map(\.task.id) == ["t-call"])
    }

    @Test func aTaskWithoutATimeOrWithOneThatIsNoTimeIsNotRemindedOf() {
        let rows = ["8pm", "25:00", "20:60", "9:00", "20:00:00", "+1:00", "", "ab:cd"].map {
            PlannedTask(id: $0, text: "x", remindAt: $0)
        }

        #expect(reminders(day: today, rows: rows + [bank]).isEmpty)
        #expect(TimeOfDay("09:05").map { [$0.hour, $0.minute] } == [9, 5])
        #expect(TimeOfDay("23:59").map { [$0.hour, $0.minute] } == [23, 59])
        #expect(TimeOfDay("00:00").map { [$0.hour, $0.minute] } == [0, 0])
    }

    @Test func aDailyTaskWithAllItsStepsDoneIsNotRemindedOfOnAnyDay() async {
        // On its last step today, and on tomorrow's plan as fetched before
        // the last step was ticked.
        var last = journal
        last.doneCount = 20
        last.display = "Write journal #journal (21/21)"
        await keep(today, last)
        await keep(tomorrow, last)

        await queue(.complete, last, on: today)

        #expect(await open().isEmpty)
    }

    @Test func tomorrowsReminderComesFromTomorrowsPlanDespiteTodaysTick() async throws {
        // The server put the daily task on tomorrow's plan, open.
        await keep(today, journal, call)
        await keep(tomorrow, journal)

        await queue(.complete, journal, on: today)

        let found = await open()
        #expect(found.filter { $0.day == today }.map(\.task.id) == ["t-call"])
        let onTomorrow = try #require(found.first { $0.day == tomorrow })
        #expect(onTomorrow.task.id == "t-j")
        #expect(!onTomorrow.task.done)
        #expect(onTomorrow.task.shown == "Write journal #journal (6/21)")
    }

    @Test func aTaskMovedToTomorrowIsRemindedOfTomorrowNotToday() async {
        await keep(today, call)
        await keep(tomorrow)

        await outbox.enqueueTask(
            TaskOp(type: .move, task: call, date: today.iso, toDate: tomorrow.iso), published: "t"
        )

        let found = await open()
        #expect(found.map(\.day) == [tomorrow])
        #expect(found.map(\.task.id) == ["t-call"])
    }

    @Test func onlyTodaysAndTomorrowsPlansAreRead() async {
        await keep(today.adding(days: -1), call)
        await keep(today.adding(days: 2), call)

        #expect(await open().isEmpty)
    }

    @Test func anotherAccountsPlansGiveNothing() async {
        let other = SavedPlans.account(serverUrl: "https://tasks", apiToken: "another token")
        await keep(today, call, journal, account: other)
        await keep(tomorrow, journal, account: other)

        #expect(await open().isEmpty)
    }

    // MARK: The days after the plans kept

    @Test func aDailyTaskIsRemindedOfOnTheSixDaysAfterTheLastPlanKept() async {
        await keep(today, journal, call)
        await keep(tomorrow, journal, call)

        let found = await open()
        let daily = found.filter { $0.task.id == "t-j" }

        #expect(daily.map(\.day) == (0...7).map { today.adding(days: $0) })
        #expect(Set(daily.map(\.at)) == [TimeOfDay("20:00")!])
        // Each says the step it will be on if none is missed.
        #expect(daily.map(\.task.shown).suffix(2) == ["Write journal #journal (11/21)", "Write journal #journal (12/21)"])
        #expect(daily.allSatisfy { !$0.task.done })
        // A task that is not daily is on no plan after its own.
        #expect(found.filter { $0.task.id == "t-call" }.map(\.day) == [today, tomorrow])
    }

    @Test func withoutTomorrowsPlanTheDaysAfterAreCountedFromToday() async {
        await keep(today, journal)

        let days = await open().map(\.day)

        #expect(days == (0...6).map { today.adding(days: $0) })
    }

    @Test func noMoreDaysAheadThanStepsAreLeft() async {
        // Tomorrow is the 19th step of 21: two more days after it.
        var late = journal
        late.doneCount = 18
        late.display = "Write journal #journal (19/21)"
        await keep(tomorrow, late)

        let found = await open()

        #expect(found.map(\.day) == [tomorrow, tomorrow.adding(days: 1), tomorrow.adding(days: 2)])
        #expect(found.last?.task.shown == "Write journal #journal (21/21)")
    }

    @Test func todaysOpenStepCountsAsOneOfThoseLeft() async {
        // The 20th step today and tomorrow: done today, tomorrow's is the last.
        var late = journal
        late.doneCount = 19
        late.display = "Write journal #journal (20/21)"
        await keep(today, late)
        await keep(tomorrow, late)

        #expect(await open().map(\.day) == [today, tomorrow])
    }

    @Test func nothingIsKeptNothingIsRemindedOf() async {
        #expect(await open().isEmpty)
    }

    // MARK: The notifications

    @Test func aReminderIsNamedByItsDayAndItsTask() {
        let reminder = Reminder(day: today, at: TimeOfDay("20:00")!, task: journal)
        let plainLine = Reminder(day: tomorrow, at: TimeOfDay("07:05")!, task: PlannedTask(text: "a | b"))

        #expect(reminder.identifier == "reminder|2026-11-12|t-j")
        #expect(plainLine.identifier == "reminder|2026-11-13|text:a | b")
        #expect(Reminder.taskKey(of: reminder.identifier) == "t-j")
        #expect(Reminder.taskKey(of: plainLine.identifier) == "text:a | b")
        #expect(Reminder.taskKey(of: "trip-tracking") == nil)
        #expect(Reminder.taskKey(of: "reminder|2026-11-12") == nil)
    }

    @Test func aReminderGoesOffAtItsTimeOnItsDayInTheZoneThePhoneIsIn() {
        let reminder = Reminder(day: today, at: TimeOfDay("07:05")!, task: call)

        #expect(reminder.dateComponents == DateComponents(year: 2026, month: 11, day: 12, hour: 7, minute: 5))
        // Read in whatever zone the phone is in when the day comes.
        #expect(reminder.dateComponents.timeZone == nil)
        #expect(reminder.moment(calendar: calendar) == moment(today, 7, 5))
    }

    @Test func theSoonestAreKeptOnceEachAsManyAsIOSKeeps() {
        let many = (0..<70).reversed().map {
            Reminder(day: today.adding(days: $0), at: TimeOfDay("20:00")!, task: call)
        }
        let twice = many + many

        let planned = upcoming(twice, at: moment(today, 12, 0))

        #expect(planned.count == plannedNotificationsKept)
        #expect(planned.first?.day == today)
        #expect(planned.last?.day == today.adding(days: plannedNotificationsKept - 1))
        #expect(Set(planned.map(\.identifier)).count == planned.count)
    }

    @Test func whatIsNoLongerWantedIsTakenDownAndNothingElse() {
        let todays = Reminder(day: today, at: TimeOfDay("20:00")!, task: journal)
        let tomorrows = Reminder(day: tomorrow, at: TimeOfDay("20:00")!, task: journal)
        let yesterdays = "reminder|2026-11-11|t-j"

        // Ticked today: today's shown reminder goes, tomorrow's stays.
        #expect(
            unwanted([todays.identifier, tomorrows.identifier, yesterdays, "not-a-reminder"], wanted: [tomorrows])
                == [todays.identifier, yesterdays]
        )
    }
}
