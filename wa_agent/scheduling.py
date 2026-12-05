"""Viewing slots: business hours minus what is already booked."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class Scheduler:
    def __init__(self, hours: dict, booked_starts, clock):
        self.days = set(hours.get("days", DAY_NAMES[:5]))
        self.start = time.fromisoformat(hours.get("start", "09:00"))
        self.end = time.fromisoformat(hours.get("end", "17:00"))
        self.slot = timedelta(minutes=int(hours.get("slot_minutes", 30)))
        self.window = int(hours.get("booking_window_days", 14))
        self.booked_starts = booked_starts  # callable -> set of ISO strings
        self.clock = clock

    def slots_on(self, day: date) -> list[datetime]:
        if DAY_NAMES[day.weekday()] not in self.days:
            return []
        now = self.clock()
        if day < now.date() or day > (now + timedelta(days=self.window)).date():
            return []
        taken = self.booked_starts()
        out = []
        t = datetime.combine(day, self.start)
        last = datetime.combine(day, self.end) - self.slot
        # need at least 2 hours' notice
        earliest = now + timedelta(hours=2)
        while t <= last:
            if t >= earliest and t.isoformat(timespec="minutes") not in taken:
                out.append(t)
            t += self.slot
        return out

    def next_slots(self, from_day: date | None = None, limit: int = 6) -> list[datetime]:
        day = from_day or self.clock().date()
        out: list[datetime] = []
        for i in range(self.window + 1):
            out.extend(self.slots_on(day + timedelta(days=i)))
            if len(out) >= limit:
                break
        return out[:limit]

    def is_free(self, start: datetime) -> bool:
        return start in self.slots_on(start.date())

    def end_of(self, start: datetime) -> datetime:
        return start + self.slot


def fmt_slot(dt: datetime) -> str:
    hour = dt.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ").lower()
    return f"{dt.strftime('%a')} {dt.day} {dt.strftime('%b')}, {hour}"
