"""A task typed as "Write journal #journal (21) @daily @20:00": the tokens of
its text, one step a day, carried from day to day, and the habit its hashtag
tracks."""

import datetime

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from django.urls import reverse

from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from ..models import HabitTracked, PlanLine, Reflection, Task, TaskCompleted, Thread
from ..services.tasks import operations as tasks
from ..services.tasks import tokens
from ..services.trips import start_trip
from .factories import (
    complete,
    make_habit,
    make_profile,
    make_thread,
    make_token,
    plan_task,
    trip_links,
)

MONDAY = datetime.date(2026, 6, 22)
TUESDAY = MONDAY + datetime.timedelta(days=1)
WEDNESDAY = MONDAY + datetime.timedelta(days=2)
THURSDAY = MONDAY + datetime.timedelta(days=3)
SUNDAY = MONDAY + datetime.timedelta(days=6)

JOURNAL = "Write journal #journal (21) @daily @20:00"


class TokensTestCase(SimpleTestCase):
    def test_the_tokens_are_read_and_shown_without(self):
        self.assertEqual(tokens.repeat_of(JOURNAL), "daily")
        self.assertEqual(tokens.remind_at_of(JOURNAL), datetime.time(20, 0))
        self.assertEqual(tokens.strip(JOURNAL), "Write journal #journal (21)")
        self.assertEqual(tokens.strip("@daily @7:05 Stretch"), "Stretch")
        self.assertEqual(tokens.remind_at_of("Stretch @7:05"), datetime.time(7, 5))
        self.assertEqual(
            tokens.without_repeat(JOURNAL), "Write journal #journal (21) @20:00"
        )

    def test_the_text_a_list_shows_names_the_task(self):
        for text in (
            JOURNAL,
            "Write journal #journal (21)",
            "Write journal #journal (5/21)",
        ):
            with self.subTest(text=text):
                self.assertTrue(tasks.same_task_text(JOURNAL, text))
        # Typed with a token, it is another task than one written without.
        self.assertFalse(
            tasks.same_task_text("Write journal (21)", "Write journal (21) @daily")
        )

    def test_a_token_stands_on_its_own(self):
        for text in (
            "mail bob@example.com",
            "write to news@daily.example",
            "lunch@12:00",
            "at @daily, or not",
            "past midnight @24:00",
        ):
            with self.subTest(text=text):
                self.assertEqual(tokens.repeat_of(text), "")
                self.assertIsNone(tokens.remind_at_of(text))
                self.assertEqual(tokens.strip(text), text)


class DailyTaskTestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="u", password="x")
        cls.daily = Thread.objects.daily(cls.user)
        cls.weekly = make_thread(cls.user, "Weekly")
        cls.inbox = make_thread(cls.user, "Inbox")
        make_profile(cls.user, default_board_thread=cls.inbox)

    def setUp(self):
        self.client.force_authenticate(user=self.user)

    def _post(self, name, data=None, **kwargs):
        return self.client.post(reverse(name, kwargs=kwargs), data or {}, format="json")

    def _create(self, text=JOURNAL, day=MONDAY):
        response = self._post("task-create", {"date": day.isoformat(), "text": text})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return response.json()

    def _complete(self, task, day, **data):
        response = self._post(
            "task-complete", {"day": day.isoformat(), **data}, task_id=task["id"]
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.json()

    def _reopen(self, task, **data):
        response = self._post("task-reopen", data, task_id=task["id"])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.json()

    def _agenda(self, day, client=None):
        response = (client or self.client).get(
            reverse("task-agenda"), {"date": day.isoformat()}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.json()

    def _day(self, day):
        """The day's Daily plan as (display, done) of each task."""
        return [
            (task["display"], task["done"])
            for task in self._agenda(day)["daily"]["tasks"]
        ]

    def _days_on(self, task_id):
        """The days of the Daily plans the task is on."""
        return list(
            PlanLine.objects.filter(task_id=task_id, plan__thread=self.daily)
            .order_by("plan__pub_date")
            .values_list("plan__pub_date", flat=True)
        )

    def _text(self, task):
        return Task.objects.get(pk=task["id"]).text


class TokensOfATaskTestCase(DailyTaskTestCase):
    def test_clients_are_told_the_tokens_and_shown_the_text_without(self):
        task = self._create()

        self.assertEqual(
            {key: task[key] for key in ("text", "display", "repeat", "remind_at")},
            {
                "text": JOURNAL,
                "display": "Write journal #journal (1/21)",
                "repeat": "daily",
                "remind_at": "20:00",
            },
        )
        plain = self._create(text="call bank")
        self.assertEqual((plain["repeat"], plain["remind_at"]), (None, None))

    def test_repeat_and_remind_at_follow_a_rename(self):
        task = plan_task(self.user, "Write journal (21)", MONDAY)
        self.assertEqual((task.repeat, task.remind_at), ("", None))

        tasks.rename(task, "Write journal (21) @daily @20:00")
        task.refresh_from_db()
        self.assertEqual((task.repeat, task.remind_at), ("daily", datetime.time(20)))

        tasks.rename(task, "Write journal (21) @21:30")
        task.refresh_from_db()
        self.assertEqual((task.repeat, task.remind_at), ("", datetime.time(21, 30)))

    def test_the_reflection_says_the_step_without_the_tokens(self):
        task = self._create()

        self._complete(task, MONDAY)

        reflection = Reflection.objects.get(thread=self.daily, pub_date=MONDAY)
        self.assertEqual(reflection.good, "Write journal #journal (1)")


class DayByDayTestCase(DailyTaskTestCase):
    def test_done_for_the_day_it_had_its_step_on(self):
        task = self._create()
        self._post(
            "task-plan",
            {"thread": "Weekly", "date": MONDAY.isoformat()},
            task_id=task["id"],
        )

        self._complete(task, MONDAY)

        self.assertEqual(self._day(MONDAY), [("Write journal #journal (1/21)", True)])
        self.assertEqual(self._day(TUESDAY), [("Write journal #journal (2/21)", False)])
        # Read anywhere else it is a counted task like any other.
        (in_the_week,) = self._agenda(MONDAY)["weekly"]["tasks"]
        self.assertEqual(
            (in_the_week["display"], in_the_week["done"], in_the_week["done_count"]),
            ("Write journal #journal (2/21)", False, 1),
        )
        detail = self.client.get(reverse("task-detail", kwargs={"task_id": task["id"]}))
        self.assertEqual(
            (detail.json()["display"], detail.json()["done"]),
            ("Write journal #journal (2/21)", False),
        )

    def test_one_step_a_day(self):
        task = self._create()

        first = self._complete(task, MONDAY, idempotency_key="phone")
        again = self._complete(task, MONDAY, idempotency_key="desktop")

        self.assertEqual(TaskCompleted.objects.count(), 1)
        self.assertEqual(
            (first["done"], first["done_count"], first["display"]),
            (True, 1, "Write journal #journal (1/21)"),
        )
        self.assertEqual((again["done"], again["done_count"]), (True, 1))
        reflection = Reflection.objects.get(thread=self.daily, pub_date=MONDAY)
        self.assertEqual(reflection.good, "Write journal #journal (1)")

        tuesday = self._complete(task, TUESDAY)
        self.assertEqual(
            (tuesday["done"], tuesday["done_count"], tuesday["display"]),
            (True, 2, "Write journal #journal (2/21)"),
        )

    def test_a_step_is_taken_back_only_on_its_own_day(self):
        task = self._create()
        self._complete(task, MONDAY)
        self._complete(task, TUESDAY)

        on_monday = self._reopen(task, day=MONDAY.isoformat())

        self.assertEqual(
            (on_monday["done"], on_monday["done_count"]),
            (True, 2),
        )
        self.assertEqual(TaskCompleted.objects.count(), 2)

        on_tuesday = self._reopen(task, day=TUESDAY.isoformat())

        self.assertEqual(
            (on_tuesday["done"], on_tuesday["done_count"], on_tuesday["display"]),
            (False, 1, "Write journal #journal (2/21)"),
        )
        self.assertEqual(self._day(MONDAY), [("Write journal #journal (1/21)", True)])

    def test_the_bodies_the_phones_send(self):
        # Their JSON encoders write defaults, nulls included.
        task = self._create()
        self._complete(task, MONDAY)

        reopened = self._reopen(task, done_count=None, day=None)

        self.assertEqual(reopened["done_count"], 0)

    def test_a_missed_day_is_carried_over(self):
        task = self._create()
        self._complete(task, MONDAY)

        self.assertEqual(
            self._day(WEDNESDAY), [("Write journal #journal (2/21)", False)]
        )
        self.assertEqual(self._days_on(task["id"]), [MONDAY, WEDNESDAY])
        # Read again, nothing more is made.
        self._day(WEDNESDAY)
        self.assertEqual(self._days_on(task["id"]), [MONDAY, WEDNESDAY])

    def test_the_cli_plans_carry_it_too(self):
        task = self._create()

        response = self.client.get(
            reverse("today-plans"), {"date": TUESDAY.isoformat()}
        )

        (shown,) = response.json()["daily"]["tasks"]
        self.assertEqual(
            (shown["id"], shown["text"], shown["done"]),
            (task["id"], "Write journal #journal (1/21)", False),
        )

    def test_a_read_only_token_carries_nothing(self):
        task = self._create()
        reader = APIClient()
        reader.credentials(
            HTTP_AUTHORIZATION=f"Token {make_token(self.user, read_only=True).key}"
        )

        self.assertEqual(self._agenda(WEDNESDAY, client=reader)["daily"]["tasks"], [])
        self.assertEqual(self._days_on(task["id"]), [MONDAY])

    def test_not_carried_far_ahead(self):
        today = datetime.date.today()
        task = self._create(day=today)

        self.assertEqual(self._day(today + datetime.timedelta(days=3)), [])
        self.assertEqual(self._days_on(task["id"]), [today])

        self.assertEqual(len(self._day(today + datetime.timedelta(days=2))), 1)

    def test_the_last_step_takes_it_off_the_days_after(self):
        task = self._create(text="Stretch (2) @daily")
        self._complete(task, MONDAY)
        self._day(TUESDAY)
        self._day(WEDNESDAY)
        self.assertEqual(self._days_on(task["id"]), [MONDAY, TUESDAY, WEDNESDAY])

        done = self._complete(task, TUESDAY)

        self.assertEqual((done["done"], done["done_count"]), (True, 2))
        self.assertEqual(self._days_on(task["id"]), [MONDAY, TUESDAY])
        self.assertEqual(self._day(THURSDAY), [])

        self._reopen(task, day=TUESDAY.isoformat())

        self.assertEqual(self._day(WEDNESDAY), [("Stretch (2/2)", False)])

    def test_moved_to_tomorrow_is_not_carried_back(self):
        task = self._create()

        self._post(
            "task-move",
            {"from_date": MONDAY.isoformat(), "to_date": TUESDAY.isoformat()},
            task_id=task["id"],
        )

        self.assertEqual(self._day(MONDAY), [])
        self.assertEqual(self._days_on(task["id"]), [TUESDAY])
        self.assertEqual(self._text(task), JOURNAL)

    def test_moved_to_tomorrow_that_has_it_already_it_goes_on(self):
        # The phone fetched tomorrow's plan, which carried it there.
        task = self._create()
        self._day(TUESDAY)

        self._post(
            "task-move",
            {"from_date": MONDAY.isoformat(), "to_date": TUESDAY.isoformat()},
            task_id=task["id"],
        )

        self.assertEqual(self._text(task), JOURNAL)
        self.assertEqual(self._days_on(task["id"]), [TUESDAY])
        self.assertEqual(
            self._day(WEDNESDAY), [("Write journal #journal (1/21)", False)]
        )

    def test_removed_from_a_day_it_stops_repeating(self):
        task = self._create()
        self._complete(task, MONDAY)
        # Today is Tuesday; the phone fetched Wednesday ahead.
        self._day(TUESDAY)
        self._day(WEDNESDAY)

        gone = self._post(
            "task-unplan", {"date": TUESDAY.isoformat()}, task_id=task["id"]
        )

        self.assertEqual(gone.json()["repeat"], None)
        self.assertEqual(self._text(task), "Write journal #journal (21) @20:00")
        # Off the days after, which only reads had put it on; Monday stays.
        self.assertEqual(self._days_on(task["id"]), [MONDAY])
        self.assertEqual(self._day(WEDNESDAY), [])
        self.assertEqual(self._day(THURSDAY), [])
        self.assertEqual(self._days_on(task["id"]), [MONDAY])

    def test_removed_from_a_weeks_plan_it_goes_on(self):
        task = self._create()
        week = {"thread": "Weekly", "date": MONDAY.isoformat()}
        self._post("task-plan", week, task_id=task["id"])

        self._post("task-unplan", week, task_id=task["id"])

        self.assertEqual(self._text(task), JOURNAL)
        self.assertEqual(len(self._day(TUESDAY)), 1)


class HabitOfATaskTestCase(DailyTaskTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.habit = make_habit(cls.user, "Journal", keywords=["journal"])

    def test_a_step_tracks_the_habit_its_hashtag_names(self):
        task = self._create()
        for day in (MONDAY, TUESDAY, WEDNESDAY):
            self._complete(task, day)

        self._complete(task, THURSDAY, at="2026-06-25T20:30:00+02:00")

        self.assertEqual(HabitTracked.objects.count(), 4)
        completion = TaskCompleted.objects.get(day=THURSDAY)
        tracked = HabitTracked.objects.get(completion=completion)
        self.assertEqual(
            (
                tracked.habit,
                tracked.note,
                tracked.occured,
                tracked.thread,
                tracked.published,
                tracked.created_by,
            ),
            (
                self.habit,
                "#journal (4)",
                True,
                self.daily,
                datetime.datetime(2026, 6, 25, 18, 30, tzinfo=datetime.timezone.utc),
                self.user,
            ),
        )

    def test_the_same_day_again_tracks_nothing_more(self):
        task = self._create()

        self._complete(task, MONDAY)
        self._complete(task, MONDAY)

        self.assertEqual(HabitTracked.objects.count(), 1)

    def test_taking_the_step_back_takes_the_entry(self):
        task = self._create()
        self._complete(task, MONDAY)
        self._complete(task, TUESDAY)

        self._reopen(task, day=TUESDAY.isoformat())

        self.assertEqual(
            list(HabitTracked.objects.values_list("note", flat=True)),
            ["#journal (1)"],
        )

    def test_saved_to_a_trip_so_is_the_entry(self):
        task = self._create(text="Write journal #journal")
        trip = start_trip(self.user, title="Away")

        self._complete(task, MONDAY, story_id=trip.pk)

        tracked = HabitTracked.objects.get()
        self.assertTrue(trip_links(story=trip, event=tracked).exists())

    def _journal(self, comment, published):
        response = self.client.post(
            "/journal/",
            {
                "comment": comment,
                "thread": "Daily",
                "published": published,
                "tags": [],
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_a_journal_line_naming_the_task_tracks_it_once(self):
        task = self._create()
        anchor = Task.objects.get().anchor

        self._journal(
            f"- [x] Write journal #journal (1/21) ^t{anchor}", "2026-06-22T20:00:00Z"
        )

        self.assertEqual(Task.objects.get(pk=task["id"]).done_count, 1)
        self.assertEqual(
            list(HabitTracked.objects.values_list("note", flat=True)),
            ["#journal (1/21)"],
        )

    def test_a_journal_line_naming_it_as_lists_show_it(self):
        # Typed by hand, without the anchor.
        task = self._create()
        self._complete(task, MONDAY)
        self._day(TUESDAY)

        self._journal("- [x] Write journal #journal (2/21)", "2026-06-23T20:00:00Z")

        self.assertEqual(Task.objects.get(pk=task["id"]).done_count, 2)
        self.assertEqual(
            TaskCompleted.objects.get(task_id=task["id"], day=TUESDAY).text,
            "Write journal #journal (2)",
        )
        self.assertEqual(self._day(TUESDAY), [("Write journal #journal (2/21)", True)])
        self.assertEqual(HabitTracked.objects.count(), 2)


class DayPageTestCase(DailyTaskTestCase):
    """The day page has today's plan and tomorrow's: a daily task is on both,
    done on the one it had its step on."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.today = datetime.date.today()
        self.tomorrow = self.today + datetime.timedelta(days=1)
        self.url = reverse("public-today") + f"?date={self.today}&thread=Daily"

    def _fields(self, today="", tomorrow="", today_base="", tomorrow_base=""):
        """What the page posts: each editor's text and the text it loaded."""
        fields = {
            "thread": "Daily",
            "today_plan-focus": today,
            "today_plan-focus-base": today_base,
            "tomorrow_plan-focus": tomorrow,
            "tomorrow_plan-focus-base": tomorrow_base,
        }
        for name in ("reflection-good", "reflection-better", "reflection-best"):
            fields[name] = fields[f"{name}-base"] = ""
        return fields

    def _save(self, fields):
        response = self.client.post(self.url, fields)
        self.assertEqual(response.status_code, 302)

    def test_each_plan_shows_the_task_for_its_day(self):
        task = complete(
            plan_task(self.user, JOURNAL, self.today), self.user, self.today
        )

        response = self.client.get(self.url)

        editors = response.context["editors"]
        line = f"{JOURNAL} ^t{task.anchor}"
        self.assertEqual(editors["today_plan_focus"]["text"], line)
        self.assertEqual(editors["tomorrow_plan_focus"]["text"], line)
        self.assertEqual(editors["today_plan_focus"]["day"], self.today)
        self.assertEqual(editors["tomorrow_plan_focus"]["day"], self.tomorrow)
        self.assertContains(response, f'data-day="{self.tomorrow.isoformat()}"')
        self.assertEqual(
            response.context["chips"][task.anchor],
            {
                "id": str(task.pk),
                "text": JOURNAL,
                "display": "Write journal #journal (2/21)",
                "done": False,
                "total": 21,
                "done_count": 1,
                "repeat": "daily",
                "done_days": [self.today.isoformat()],
            },
        )

    def test_a_line_moved_to_tomorrows_plan_keeps_repeating(self):
        task = plan_task(self.user, JOURNAL, self.today)
        line = f"{JOURNAL} ^t{task.anchor}"

        self._save(self._fields(tomorrow=line, today_base=line))

        task.refresh_from_db()
        self.assertEqual(task.text, JOURNAL)
        self.assertEqual(self._days_on(task.pk), [self.tomorrow])

    def test_taken_off_both_plans_it_stops_repeating(self):
        task = complete(
            plan_task(self.user, JOURNAL, self.today), self.user, self.today
        )
        self.client.get(self.url)
        line = f"{JOURNAL} ^t{task.anchor}"

        self._save(self._fields(today_base=line, tomorrow_base=line))

        task.refresh_from_db()
        self.assertEqual(task.text, "Write journal #journal (21) @20:00")
        self.assertEqual(self._days_on(task.pk), [])

    def test_taken_off_todays_plan_alone_it_skips_today(self):
        task = complete(
            plan_task(self.user, JOURNAL, self.today), self.user, self.today
        )
        self.client.get(self.url)
        line = f"{JOURNAL} ^t{task.anchor}"

        self._save(self._fields(tomorrow=line, today_base=line, tomorrow_base=line))

        task.refresh_from_db()
        self.assertEqual(task.text, JOURNAL)
        self.assertEqual(self._days_on(task.pk), [self.tomorrow])
