# Tasks

How Tasks Collector knows what a task is. Current as of 2026-12-01 (migrations
through 0113). "What is next" lists what is planned and not built.

## Language

- A board is a tree of items. An item is an **unscheduled task**: something to do
  that isn't planned yet. It has no row of its own; it is a node of `Board.state`.
- A **task** is something planned: for a day, a week, a month. It has a row
  (`Task`), and it stays once it is done.
- A task is made when a board item is planned, when a line is written into a plan,
  or when something is added from the phone. A task written into a plan is not
  written to a board.

## Model

```python
class Task(models.Model):
    id = UUIDField(primary_key=True)
    user = FK(User)                 # who made it; provenance
    text = TextField()              # may carry a step counter: "Do x (3)",
                                    # and tokens: "@daily", "@20:00"
    repeat = CharField()            # "daily" or "": read from the text on save
    remind_at = TimeField(null=True)  # read from the text on save
    done_count = PositiveIntegerField(default=0)
    completed_at = DateTimeField(null=True)   # set when done_count reaches total
    anchor = CharField(max_length=8, unique=True)
    board = FK(Board, SET_NULL, null=True)    # the item it was planned from
    board_item_id = CharField(null=True)
    event_stream = FK(EventStream)  # the stream of a board

class PlanLine(models.Model):       # a plan is its lines, in order
    plan = FK(Plan, related_name="lines")
    position = PositiveIntegerField()
    task = FK(Task, null=True)      # a line with a task shows the task's text
    text = TextField()              # a plain line: no task
    # unique (plan, task)

class ReflectionLine(models.Model): # good, better, best: three lists of lines
    reflection = FK(Reflection, related_name="lines")
    field = CharField(choices=Field)
    position = PositiveIntegerField()
    text = TextField()              # the line's own wording
    task = FK(Task, SET_NULL, null=True)
    completion = FK(TaskCompleted, SET_NULL, null=True)

class TaskCompleted(Event):         # one per step done; deleted when taken back
    task = FK(Task)
    day = DateField()               # the day it was done on, for who did it
    text = TextField()              # "Do x (2)"
    journal = FK(JournalAdded, SET_NULL, null=True)
```

`Plan` and `Reflection` are unique per `(thread, pub_date)`.

- **Done is the task's.** `task.done` is `done_count >= total`, and `total` is the
  counter in the text (one without a counter). Every plan the task is on shows it
  done: a task of the week ticked on Tuesday is done in the week and on Wednesday.
  The one exception is a daily task read from a Daily plan: it is done there when
  it had a step on that day (see "Daily tasks and reminders").
- **One task, several plans.** A task on the day's, the week's and the month's plan
  has three `PlanLine` rows.
- **A counted task** keeps its steps when it moves to another day. Each step is a
  `TaskCompleted`; a step past the total is allowed ("add another").
- **A board item names its task** in `data.taskId`; the task names the item in
  `board` and `board_item_id`. Planning an item whose task is done makes a new task
  for it.

## Access

A task lives in the stream of a board (`Thread.board_stream`): the board its item
is on, or its maker's default board (`board_operations.board_thread_for`) when it
was typed into a plan. Whoever has access to the board has access to the task:
`Task.objects.visible_to(user)`, `editable_by(user)`.

- An item of a shared board is one task for everyone. Whoever plans it second gets
  the same task on their own plan.
- Anyone who can change the board can complete it. The reflection line goes to who
  completed it and to everyone who has the task on a plan, each in their own Daily
  reflection.
- A `TaskCompleted` is filed under the board's thread, in the board's stream, like
  `BoardCommitted`. It shows in the event archive of the board's owner.
- If someone's default board is one shared with them, the tasks they type into
  their own plans live in that shared stream.

## Lines and text

The rows are all there is. `plan.focus` and `reflection.good|better|best` are
properties: the lines joined with newlines. That is what the text readers get:
`plans/`, `reflections/`, `api/events/daily/`, the CLI. (`api/events/daily/`
gives the lines with their anchors when asked with `anchors=1`.)

Text is written into a document in two ways (`services/tasks/documents.py`):

- `write(doc, {field: text}, create_tasks)` for plain text (`plans/`,
  `reflections/`, the day page without JavaScript). With `create_tasks` (text
  someone wrote as a plan) new lines become tasks.
- `DocumentEdit.apply` for text from the day page's editors, whose lines carry
  anchors (next section).

How rewritten text maps onto rows:

| The text now | Plan | Reflection |
|---|---|---|
| line unchanged | row and task kept | row and link kept |
| line reworded in place | the task is renamed | the line keeps its task |
| line taken out | task off this plan | line gone; the task stays done |
| same text typed elsewhere in the same save | still that task | still that link |
| new line | a task¹, or a plain line | a plain line |

¹ On the Daily, Weekly and big-picture plans, from yesterday's plan on, for a line
with a letter or a digit in it. Elsewhere a typed line is a plain line; it becomes
a task when something is done with it (ticked, moved, pulled into a day).

"Reworded" is a guess from how alike two lines are (`REWORDED_RATIO`). That is
for plain text only: the day page knows which line is which (next section).

A task taken off its last plan is deleted unless something remembers it: it was
done at least once, or it is linked to a board item.

## The day page

The Daily / Weekly / big-picture page (`views_today.py`, `today.html`) edits two
plans and a reflection as text with anchors: a task's line ends with ` ^t<anchor>`.

- Each editor is a `<textarea data-task-document>` holding that text, plus a
  hidden `<name>-base` with the text the page was loaded with. Without JavaScript
  that is the whole editor, anchors visible.
- `assets/task_document_editor.js` (a chunk of its own, CodeMirror 6, loaded only
  on this page) puts an editor over each textarea and copies its text back on
  every change. An anchor is drawn as a chip and is one unit: the cursor steps
  over it, Backspace takes it out, cutting a line carries it. Typing after a
  chip, Enter inside a task's line and joining lines keep the anchor at the end
  of the task's line, which is the only place it counts.
- In a plan, clicking a chip does a step of the task or takes the last one back,
  through `api/v1/tasks/<id>/complete|reopen/`. With nothing unsaved the page
  reloads to show the reflection's new line; otherwise it shows after the save.
- Saving applies **what differs between the base and the text**
  (`DocumentEdit.apply`), so what happened elsewhere while the page sat open
  stays: a line added from the phone is not removed, one moved away is not put
  back.

| Done on the page | Plan | Reflection |
|---|---|---|
| a line with its anchor, reworded | renames the task | the line's new wording; the task's text stays |
| the anchor taken off a line | that task is off the plan; the line is a new task | a line of its own; the task stays done |
| a line with its anchor moved to another editor | the same task, on that plan | the same line, under that field |
| a line typed in | a new task | a line of its own |
| a line taken out | off the plan | gone; the task stays done |

An anchor of a task its owner can't change is dropped. The week's and the month's
plan above the day's are listed with what is done struck through.

## Operations

`services/tasks/operations.py`. Each is one transaction; rows are locked board,
then task, then plans and reflections.

- `plan(task, plan)`, `unplan`, `move`, `rename`.
- `task_for_item(user, board, item)` — the task of a board item, made if needed.
- `complete(task, actor, day=, at=, mark=, note=, story=, idempotency_key=, habits=)`:
  1. a `TaskCompleted`, once per idempotency key (and once a day for a daily
     task);
  2. a reflection line for the actor and the other planners — good, or better /
     best for the mark `~` / `^`;
  3. the board item ticked once the task is done;
  4. with a note or a trip, a `JournalAdded` (`- [x] text` and the note). It is not
     run through `process_journal_entry`, which would complete the task again;
  5. a `HabitTracked` for each hashtag of the step's text (next section). A
     journal line that ticks the task passes `habits=False`: the entry's own
     hashtags are tracked when it is processed.
- `reopen(task, done_count=, day=)` takes back the last step: its event,
  reflection lines and habit entries go, the item is unticked. Given
  `done_count`, only while the task has that many steps done; given `day`, only
  while the last step was done on that day. Removing a reflection line never
  reopens a task.

`services/tasks/agenda.py` reads a plan as tasks to show (`plan_tasks`), used by
`api/v1/plans/today/` and the Android list. A plain line is done the way it was
before tasks had rows: when its text is in the same period's reflection.

## A hashtag in a task

A step of a task whose text names a habit (`Write journal #journal (21)`) tracks
the habit, as writing the step's text in the journal would: a `HabitTracked` of
the actor's, on their Daily thread, published when the step was done, in the
trip if the step was saved to one. Its note is the hashtag's part of the step's
text, `#journal (4)`, so a metric token in the task (`#run distance=5km`) is read
as in any note. `HabitTracked.completion` is the step; taking the step back
deletes the entry.

## Daily tasks and reminders

A task's text may carry tokens besides its counter (`services/tasks/tokens.py`).
A token stands on its own: a space or the start of the text before it, a space
or the end after it, so `bob@example.com` is none.

- `@daily`: one step a day, and the task is on each next day's Daily plan until
  all its steps are done.
- `@20:00`: the phones remind at that time while the task is open on the day's
  plan.

`Task.repeat` and `Task.remind_at` are read from the text on every save, the way
`HabitTracked.values` is read from the note. Lists and reflections show the text
without the tokens (`display_text`, `step_text`): `Write journal #journal (5/21)`,
and the reflection says `Write journal #journal (4)`. `text` keeps them; it is
what is edited, and editing a token in or out changes the task from then on.

A daily task is one counted task that travels: `(21)` is 21 steps, and a day
missed makes the run a day longer. It has a line on each day's Daily plan it is
carried to (`services/tasks/daily.py`).

- **Done for a day.** Read from the Daily plan of a day, it is done when a step
  was done on that day (`TaskCompleted.day`), and shows that step: `(4/21)`
  ticked on Monday, `(5/21)` open on Tuesday. Read anywhere else (the week's
  plan, the board, `GET api/v1/tasks/<id>/`) it is a counted task like any other.
  `total` and `done_count` are the task's either way.
- **One step a day.** `complete` for a day that has its step answers with that
  step and does nothing more: a tick queued on the phone and one made on the
  desktop for the same day count once.
- **Carried on read.** `daily.carry(user, day)` puts each open daily task whose
  latest Daily line is before `day` on the plan of `day`. It runs where a day's
  plan is read: `api/v1/tasks/agenda/`, `api/v1/plans/today/` (tc) and the day
  page (for its day and the next). Not for a read-only token, and not for a day
  past today + 2, so browsing far ahead makes no rows. A missed day needs
  nothing: the next day read gets the line. The phones fetch today and tomorrow,
  so tomorrow's plan has the task, open.
- **The last step** done on a day takes the task off the Daily plans after that
  day. Taken back, it is carried again.
- **Skipping and stopping.** Moved to tomorrow (`move`), it skips today: its
  latest line is tomorrow's and nothing is carried back. Taken off a Daily plan
  (`unplan`, "Remove" on the phone; `daily.removed`) it stops repeating:
  `@daily` is taken out of its text, and it is taken off the Daily plans after
  that day, which reads had carried it to (the phones read tomorrow ahead, so
  tomorrow almost always has it). The lines of the days before stay.
- **On the day page** both editors show it, and the rule is the latest day
  (`daily.left`, after the whole edit): deleting the line from both editors
  stops it, deleting today's alone skips today (tomorrow's editor still has
  it), and a line moved from today's editor to tomorrow's is a skip.
- **Taking a step back.** `reopen` with `day` takes back the last step only
  while it was done on that day, so unticking Monday's line never takes back
  Tuesday's step.

On the day page each plan's editor says its day (`data-day`), and a daily
task's chip carries `repeat` and `done_days` (which of the page's two days it
had a step on): done in today's editor, open in tomorrow's. Clicking it sends
the editor's day with `complete`, and with `reopen`.

The reminder is the phones' own: they keep today's and tomorrow's plans and
remind from those (`docs/design-tasks-on-android.md`, `ios/README.md`). The
server sends no notifications.

## API by task id

`views_tasks.py`, for clients that know which task they mean. A token, basic auth
or the session, as everywhere. A task the caller can't change answers 404, like
one that doesn't exist. Every date comes from the client: the server's day is a
different one for part of every night.

| Method and path | Body | Does |
|---|---|---|
| `GET api/v1/tasks/agenda/?date=` | | the plans of that day, its week and its month |
| `POST api/v1/tasks/` | `date`, `thread`?, and `text` or `board_id` + `item_id` | plans what was typed, or a board item; returns the task |
| `GET api/v1/tasks/<id>/` | | the task |
| `PATCH api/v1/tasks/<id>/` | `text` | renames it, on every plan and on its board item |
| `POST api/v1/tasks/<id>/plan/` | `date`, `thread`? | puts it on another plan too |
| `POST api/v1/tasks/<id>/unplan/` | `date`, `thread`? | takes it off a plan; 204 when the task is gone |
| `POST api/v1/tasks/<id>/move/` | `from_date`, `to_date`, `thread`? | to tomorrow, to next week |
| `POST api/v1/tasks/<id>/complete/` | `day`, `at`?, `mark`?, `note`?, `story_id`?, `idempotency_key`? | does a step |
| `POST api/v1/tasks/<id>/reopen/` | `done_count`?, `day`? | takes the last step back |

`thread` is `Daily` (the default), `Weekly` or `big-picture`, and a `date` names
the plan of that thread it falls in.

A client that queues its calls may send one twice (the answer was lost). Each
then leaves things as the first one did: planning a task that is on the plan
changes nothing, `complete` does a step once per `idempotency_key`, and `reopen`
with `done_count` (how many steps the caller saw done) takes a step back only
while the task has that many.

A task comes back as:

```json
{"id": "…", "anchor": "91bd0a44", "text": "Do x (3)", "display": "Do x (2/3)",
 "done": false, "mark": null, "total": 3, "done_count": 1, "completed_at": null,
 "repeat": null, "remind_at": null,
 "board": {"id": 12, "item_id": "…", "thread": "Inbox"},
 "plans": [{"thread": "Daily", "pub_date": "2026-11-11"}]}
```

`repeat` is `"daily"` and `remind_at` a time (`"20:00"`) when the text carries
those tokens; `display` is without them. The answer of `complete` and of
`reopen` with `day` is the task as the Daily plan of that day shows it, which
for a daily task is whether it had a step that day.

`plans` are the caller's own. In an agenda, a plain line has `id` null; posting
its text to `api/v1/tasks/` with the same `date` and `thread` makes it a task.

The Android app uses this API, through an outbox that also works offline
(`docs/design-tasks-on-android.md`).

Also by id: `plans/add-task/` takes `board_id` and `item_id` (its `text` is for
clients that don't send them), and `api/v1/android/board/items/` gives each item's
`id`, `board_id` and whether it is `planned`.

## Anchors

A task's `anchor` names it inside text: a line that ends with ` ^t91bd0a44` is
that task's line, whatever its wording (`documents.split_anchor`, `anchored`).

A journal line `- [x] Called them, at last ^t91bd0a44` completes that task and
puts the line, as worded, into the reflection as the task's. The anchor works for
any task its author can change, planned for that day or not. If the task is
already that far along (a week's reflection repeating a day's), the line is added
as the task's and nothing is done twice. Anchors are taken out of the entry's
stored text. An anchor that names no task of the author's is dropped and the line
is read by its text.

## The CLI

`tc journal` lists the day's, the week's and the month's plan above the comment
(`api/v1/plans/today/`), each task's line ending with its anchor. A line ticked
there in the editor (`[x]`, or `[~]` / `[^]`) is sent as part of the comment
(`journal.ticked_in_plans`), where its anchor completes the task; lines that were
done already are not sent again. `tc focus` on a task picked from the plan seeds
its journal with the task's anchored line.

`tc reflect` for a week or a month lists the reflections and plans of its days
(of its weeks) for the editor, each task's line ending with its anchor
(`tc reflect dump --anchors`, which reads `api/events/daily/?anchors=1`). A line
ticked there goes on to the journal of the week (of the month) with its anchor:
reworded or not it is that task's line in that reflection, and a task that is
done already is not done again. A line without an anchor finds its task by its
text, as a typed one does.

## Boards

- `Board.save` keeps items in one shape (`services/boards/items.py`).
- An item with a task is ticked when its task is done and reads as its task does.
  Ticking, unticking or rewording it on the web board is done to the task.
- The web board saves the whole tree on almost any click, and may hold one from
  before the phone did something. So a tree alone changes no task. The browser
  works out what was done to planned items against the board it loaded
  (`taskOps` in `assets/utils.js`) and sends it with the tree as `task_ops`:
  `{"op": "complete", "item_id", "day", "at", "key"}`, `{"op": "reopen", "item_id"}`,
  `{"op": "rename", "item_id", "text"}`. `BoardViewSet.update` carries them out
  (`services/tasks/board_edits.py`), saves the tree, and then
  `board_links.reapply` makes every planned item agree with its task: its
  `taskId`, its tick, its text.
- Ticking a planned item with a step counter does one step; the item is ticked
  once the task is done.
- "Add to Plan" on the board sends the board and the item's id, and the item
  shows a ◷ once it is planned.
- A commit carries `taskId` with items that stay or move. `board_links.follow`
  then updates the tasks: one whose item moved follows it (and its stream), one
  whose item left the boards is unlinked, and a done task's item that stays (a
  repeating item) is unscheduled again.

## Naming a task by its text

Clients name a task by its id. Text is left in three places, where someone
types what they mean (`services/today/operations.py`):

- `POST api/v1/tasks/` with `text`, and `plans/add-task/` with `text`
  (`plan_text`). The lookup is, in order: a line of that plan; the task of that
  text on the week's or the month's plan, or an open one on a recent day; the
  board item of that text; a new task. A counted task is found with its counter
  in any form (`Do x (3)`, `Do x (2/3)`), and a task with tokens also by its
  text without them, as lists show it: `Do x (2/3)` names `Do x (3) @daily`,
  but `Do x (3) @daily` typed in names no task written without the token
  (`operations.same_task_text`).
- A journal line marked `[x]` / `[~]` / `[^]` without an anchor
  (`services/journalling/`, `planned_task`). It completes the task of that text
  planned for that day, week or month. Failing that it ticks the unscheduled
  task of that text on the author's board. Otherwise it is a reflection line of
  its own.

Text is only used there, to find what a typed line means. Nothing is linked by it.

## History

Migration 0101 gave every line of every plan and reflection a row, and made tasks
of the lines of the plans whose period was not over (Daily from the day before,
the current Weekly and big-picture). Older lines are plain lines, word for word.

The text columns the lines came from (`Plan.focus`, `Reflection.good|better|best`)
were kept as unread copies by 0102 and dropped by 0103. Reversing 0103 brings
them back, saying what the lines say.

## What is next

Nothing is planned. The phones keep the plans they fetch, and today's and
tomorrow's are fetched in the background, so the Today list works without a
connection (`docs/design-tasks-on-android.md`, "Offline").
