import Foundation
import Testing
@testable import TasksHealth

struct TaskTests {

    private func task(_ id: String?, _ text: String, done: Bool = false) -> PlannedTask {
        PlannedTask(id: id, text: text, done: done)
    }

    /// As `TasksClient` encodes a request, with the keys in a known order.
    private func json(_ body: some Encodable) throws -> String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = .sortedKeys
        return String(decoding: try encoder.encode(body), as: UTF8.self)
    }

    @Test func anAgendaAsTheServerSendsIt() throws {
        let agenda = try JSONDecoder().decode(
            AgendaResponse.self,
            from: Data(
                """
                {"date": "2026-11-11",
                 "daily": {"thread": "Daily", "pub_date": "2026-11-11", "tasks": [
                   {"id": "7b1e", "anchor": "91bd0a44", "text": "Do x (3)",
                    "display": "Do x (2/3)", "done": false, "mark": null, "total": 3,
                    "done_count": 1, "completed_at": null,
                    "board": {"id": 12, "item_id": "i-1", "thread": "Inbox"},
                    "plans": [{"thread": "Daily", "pub_date": "2026-11-11"}]}]},
                 "weekly": {"thread": "Weekly", "pub_date": "2026-11-15", "tasks": [
                   {"id": null, "anchor": null, "text": "a plain line",
                    "display": "a plain line", "done": true, "mark": "~", "total": 1,
                    "done_count": 1, "completed_at": null, "board": null, "plans": []}]},
                 "monthly": {"thread": "big-picture", "pub_date": "2026-11-30", "tasks": []}}
                """.utf8
            )
        )

        #expect(agenda.daily.tasks.count == 1)
        let counted = try #require(agenda.daily.tasks.first)
        #expect(counted.id == "7b1e")
        #expect(counted.shown == "Do x (2/3)")
        #expect(counted.total == 3)
        #expect(counted.doneCount == 1)
        #expect(!counted.isCountedAndDone)

        #expect(agenda.weekly.tasks.count == 1)
        let plain = try #require(agenda.weekly.tasks.first)
        #expect(plain.id == nil)
        #expect(plain.key == "text:a plain line")
        #expect(plain.mark == "~")
        #expect(agenda.monthly.tasks.isEmpty)
    }

    @Test func aDailyTaskWithATimeAsTheServerSendsIt() throws {
        let agenda = try JSONDecoder().decode(
            AgendaResponse.self,
            from: Data(
                """
                {"daily": {"tasks": [
                   {"id": "t-j", "text": "Write journal #journal (21) @daily @20:00",
                    "display": "Write journal #journal (5/21)", "done": true, "total": 21,
                    "done_count": 5, "repeat": "daily", "remind_at": "20:00"},
                   {"id": "t-c", "text": "call bank", "display": "call bank",
                    "repeat": null, "remind_at": null}]}}
                """.utf8
            )
        )

        let tasks = agenda.daily.tasks
        try #require(tasks.count == 2)
        #expect(tasks[0].repeats == "daily")
        #expect(tasks[0].isDaily)
        #expect(tasks[0].remindAt == "20:00")
        // Shown without the tokens it was written with.
        #expect(tasks[0].shown == "Write journal #journal (5/21)")
        #expect(tasks[1].repeats == nil)
        #expect(!tasks[1].isDaily)
        #expect(tasks[1].remindAt == nil)
    }

    @Test func aTaskFromBeforeRemindersReadsAsNeitherDailyNorTimed() throws {
        // As an older server sends it, and as a plan or a call kept by an
        // older build has it.
        let task = try JSONDecoder().decode(
            PlannedTask.self,
            from: Data(#"{"id": "t-x", "text": "Do x (3)", "total": 3, "done_count": 1}"#.utf8)
        )

        #expect(task.repeats == nil)
        #expect(task.remindAt == nil)
        #expect(!task.isDaily)
    }

    @Test func whatIsKeptOfATaskKeepsItsRepeatAndItsTime() throws {
        let task = PlannedTask(id: "t-j", text: "Write journal (21) @daily @20:00", repeats: "daily", remindAt: "20:00")

        let kept = try JSONDecoder().decode(PlannedTask.self, from: JSONEncoder().encode(task))

        #expect(kept == task)
        // Under the server's names.
        let body = try json(task)
        #expect(body.contains(#""repeat":"daily""#))
        #expect(body.contains(#""remind_at":"20:00""#))
    }

    @Test func aDailyTaskTickedTodayIsNotOneWithAllItsStepsDone() {
        let journal = PlannedTask(
            text: "Write journal (21) @daily", done: true, total: 21, doneCount: 5, repeats: "daily"
        )

        // So unticking it takes the day's step back, with no Add another / Reset.
        #expect(!journal.isCountedAndDone)
    }

    @Test func aRowIsToldFromTheOthersByItsTask() {
        // Two tasks may read the same; a plain line has only its text.
        #expect(task("a", "same").key == "a")
        #expect(task("b", "same").key == "b")
        #expect(task(nil, "same").key == "text:same")
    }

    @Test func onlyACountedTaskWithAllItsStepsDoneOffersAnother() {
        #expect(PlannedTask(text: "Do x (3)", total: 3, doneCount: 3).isCountedAndDone)
        #expect(PlannedTask(text: "Do x (3)", total: 3, doneCount: 4).isCountedAndDone)
        #expect(!PlannedTask(text: "Do x (3)", total: 3, doneCount: 2).isCountedAndDone)
        #expect(!PlannedTask(text: "plain", total: 1, doneCount: 1).isCountedAndDone)
    }

    @Test func aTaskOfTheWeekDoneOnAnotherDayIsNotOfferedAgain() {
        let week = [
            task("done-yesterday", "write report", done: true),
            task("on-today", "call bank"),
            task("left", "read a book"),
            task(nil, "an old plain line"),
        ]
        let today = [task("on-today", "call bank"), task("other", "buy bread")]

        #expect(weekPlanLeft(week, today: today).map(\.text) == ["read a book", "an old plain line"])
    }

    @Test func aRequestToPlanWhatWasTypedNamesNoBoardItem() throws {
        // The server wants either text or an item; nulls would be sent too.
        #expect(
            try json(PlanTextRequest(text: "call bank", date: "2026-11-11"))
                == #"{"date":"2026-11-11","text":"call bank","thread":"Daily"}"#
        )
        #expect(
            try json(PlanItemRequest(boardId: 12, itemId: "i-1", date: "2026-11-11"))
                == #"{"board_id":12,"date":"2026-11-11","item_id":"i-1","thread":"Daily"}"#
        )
    }
}
