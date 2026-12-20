"""Hours worked from check-in and check-out punches. No Frappe import, so it is unit-testable.

A day's hours are the sum of its IN -> OUT pairs, not first check-in to last check-out, so a break
between two sessions is not counted. The punches are read in time order:

- an IN opens a session and the next OUT closes it; the pair counts on the day of its IN, so a
  pair that crosses midnight counts in full on the day it started;
- an OUT with no open session (consecutive OUTs, or a day that starts with an OUT) is ignored;
- an IN while a session is open restarts the session from the later IN (consecutive INs), so a
  forgotten check-out never stretches over the next check-in;
- an IN with no OUT counts nothing until something closes it. The 23:50 auto check-out is a real
  OUT punch, so the session it closes counts up to 23:50;
- a pair longer than MAX_PAIR_HOURS is not counted: it is a missed check-out, not work.

Used by the Check-in and Attendance report and by the Attendance record a check-out writes.
"""

from __future__ import annotations

from datetime import date, datetime

MAX_PAIR_HOURS = 24


def _day(value) -> date:
    return value.date() if isinstance(value, datetime) else value


def paired_seconds(logs) -> dict:
    """Seconds worked per day from IN -> OUT pairs, keyed by the date of each pair's IN.

    logs are one employee's punches (each with log_type and time); they are sorted here.
    """
    worked = {}
    opened = None
    for log in sorted(logs, key=lambda row: row.time):
        if log.log_type == "IN":
            opened = log.time  # a second IN restarts the open session
        elif log.log_type == "OUT" and opened is not None:
            seconds = (log.time - opened).total_seconds()
            if 0 < seconds <= MAX_PAIR_HOURS * 3600:
                day = _day(opened)
                worked[day] = worked.get(day, 0) + seconds
            opened = None
    return worked


def day_hours(logs, day) -> float:
    """Hours worked on day (pairs whose IN is on that day), rounded to two places."""
    return round(paired_seconds(logs).get(_day(day), 0) / 3600, 2)
