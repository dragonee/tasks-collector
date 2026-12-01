"""What a task's text says besides what to do and its step counter.

- ``@daily``: one step a day, and the task is carried onto each next day's
  Daily plan until all its steps are done (``daily``).
- ``@20:00``: the phones remind at that time while the task is open on the
  day's plan.

A token stands on its own: at the start of the text or after a space, and at
the end or before a space. ``bob@example.com`` has none.

``Task.repeat`` and ``Task.remind_at`` are read from the text on every save.
Lists and reflections show the text without the tokens (``strip``); the text
itself keeps them, being what is edited.
"""

import datetime
import re

DAILY = "daily"

REPEAT_RE = re.compile(r"(?<!\S)@daily(?!\S)", re.IGNORECASE)
REMIND_AT_RE = re.compile(r"(?<!\S)@([01]?\d|2[0-3]):([0-5]\d)(?!\S)")


def repeat_of(text):
    """``"daily"`` for a text with ``@daily``, else ``""``."""
    return DAILY if REPEAT_RE.search(text or "") else ""


def remind_at_of(text):
    """The time of the first ``@HH:MM`` in ``text``, or None."""
    match = REMIND_AT_RE.search(text or "")
    if match is None:
        return None
    return datetime.time(int(match.group(1)), int(match.group(2)))


def _without(text, pattern):
    """``text`` with every match of ``pattern`` taken out, with the spaces
    before it."""
    if not text or pattern.search(text) is None:
        return text
    return re.sub(r"[ \t]*" + pattern.pattern, "", text, flags=pattern.flags).strip()


def strip(text):
    """``text`` without its tokens: "Write journal (21) @daily @20:00" is
    shown as "Write journal (21)"."""
    return _without(_without(text, REPEAT_RE), REMIND_AT_RE)


def without_repeat(text):
    """``text`` without ``@daily``: the text of a task that no longer
    repeats."""
    return _without(text, REPEAT_RE)
