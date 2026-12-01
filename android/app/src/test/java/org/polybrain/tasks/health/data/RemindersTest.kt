package org.polybrain.tasks.health.data

import java.io.File
import java.nio.file.Files
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test

/** Which tasks the phone reminds of, from the plans kept and the calls queued. */
class RemindersTest {

    private lateinit var dir: File
    private lateinit var plans: SavedPlans
    private lateinit var outbox: Outbox

    private val today = LocalDate.of(2026, 11, 11)
    private val tomorrow = today.plusDays(1)
    private val account = SavedPlans.account("https://tasks", "token")

    // As the server shows them on a day's plan.
    private val journal = Task(
        id = "t-journal",
        text = "Write journal #journal (21) @daily @20:00",
        display = "Write journal #journal (5/21)",
        total = 21,
        doneCount = 4,
        repeat = "daily",
        remindAt = "20:00",
    )
    private val call = Task(id = "t-call", text = "Call mum @18:30", display = "Call mum", remindAt = "18:30")
    private val bank = Task(id = "t-bank", text = "call bank")

    @Before
    fun setUp() {
        dir = Files.createTempDirectory("reminders-test").toFile()
        plans = SavedPlans(File(dir, "plans"))
        outbox = Outbox(File(dir, "outbox"))
    }

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    /** The plans of [day] as fetched by [by]. */
    private fun keep(day: LocalDate, vararg tasks: Task, by: String = account) = plans.save(
        by,
        day.toString(),
        AgendaResponse(daily = AgendaPlan("Daily", day.toString(), tasks.toList())),
        today = today,
    )

    private fun queue(type: TaskOp.Type, task: Task, day: LocalDate = today) =
        outbox.enqueueTask(TaskOp(type, task, day.toString()), "${day}T19:00:00+01:00")

    private fun at(time: String, day: LocalDate = today): LocalDateTime =
        day.atTime(LocalTime.parse(time))

    private fun kept() = reminders(plans, outbox, account, today)

    @Test
    fun `an open task with a time is due once its time has come`() {
        keep(today, journal, call, bank)
        val open = kept()

        // Daily or not; one without a time has none.
        assertEquals(listOf("t-journal", "t-call"), open.map { it.task.id })

        val early = open.at(at("18:00"), upTo = at("17:00"))
        assertEquals(emptyList<Reminder>(), early.due)
        assertEquals(at("18:30"), early.next)

        val onTime = open.at(at("18:30"), upTo = at("18:00"))
        assertEquals(listOf("t-call"), onTime.due.map { it.task.id })
        // Something to notify of: the scheduler looks again at once.
        assertEquals(at("18:30"), onTime.next)

        val after = open.at(at("18:31"), upTo = at("18:30"))
        assertEquals(emptyList<Reminder>(), after.due)
        assertEquals(at("20:00"), after.next)
    }

    @Test
    fun `a task done, or ticked and not sent yet, is not reminded of`() {
        keep(today, journal.copy(done = true, doneCount = 5), call)
        queue(TaskOp.Type.COMPLETE, call)

        assertEquals(emptyList<Reminder>(), kept())
    }

    @Test
    fun `a tick the server refused does not count as done`() {
        keep(today, call)
        val tick = queue(TaskOp.Type.COMPLETE, call)
        outbox.update(tick.copy(failedPermanently = true, lastError = "HTTP 409"))

        assertEquals(listOf("t-call"), kept().map { it.task.id })
    }

    @Test
    fun `tomorrow's reminder comes from tomorrow's plan, whatever was ticked today`() {
        keep(today, journal)
        // Fetched before today's tick: tomorrow's line is open.
        keep(tomorrow, journal)
        queue(TaskOp.Type.COMPLETE, journal)

        val open = kept()
        assertEquals(listOf(tomorrow), open.map { it.day })

        val plan = open.at(at("19:30"), upTo = at("19:00"))
        assertEquals(emptyList<Reminder>(), plan.due)
        assertEquals(at("20:00", tomorrow), plan.next)
    }

    @Test
    fun `a daily task with all its steps done is not reminded of on the next day`() {
        val last = journal.copy(doneCount = 20, display = "Write journal #journal (21/21)")
        keep(today, last)
        keep(tomorrow, last)
        queue(TaskOp.Type.COMPLETE, last)

        assertEquals(emptyList<Reminder>(), kept())
    }

    @Test
    fun `nothing is raised twice`() {
        keep(today, journal)
        val open = kept()

        assertEquals(listOf("t-journal"), open.at(at("20:03"), upTo = at("19:00")).due.map { it.task.id })

        // The mark moved to the moment it was raised: looking again (the
        // alarm, a restart) raises nothing, and a task reopened after it
        // stays quiet.
        val again = open.at(at("20:30"), upTo = at("20:03"))
        assertEquals(emptyList<Reminder>(), again.due)
        assertNull(again.next)
    }

    @Test
    fun `one missed while the phone was off is raised later that day only`() {
        keep(today, call)
        val open = kept()

        assertEquals(listOf("t-call"), open.at(at("22:00"), upTo = at("18:00")).due.map { it.task.id })

        // Off until the morning after: yesterday's is never raised.
        val nextMorning = open.at(at("07:00", tomorrow), upTo = at("18:00"))
        assertEquals(emptyList<Reminder>(), nextMorning.due)
        assertNull(nextMorning.next)
    }

    @Test
    fun `a time that doesn't read as HH colon mm is ignored`() {
        keep(
            today,
            call.copy(id = "a", remindAt = "8pm"),
            call.copy(id = "b", remindAt = "25:00"),
            call.copy(id = "c", remindAt = ""),
            call.copy(id = "d", remindAt = "7:15"),
            call.copy(id = "e", remindAt = "07:15"),
        )

        val open = kept()

        assertEquals(listOf("e"), open.map { it.task.id })
        assertEquals(LocalTime.of(7, 15), open.single().at)
    }

    @Test
    fun `another account's plans give nothing`() {
        keep(today, journal, call, by = SavedPlans.account("https://tasks", "another token"))

        assertEquals(emptyList<Reminder>(), kept())
    }
}
