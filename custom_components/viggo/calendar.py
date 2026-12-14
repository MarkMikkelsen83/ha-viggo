"""Kalender pr. barn med skemaet fra Viggo."""
from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import Lesson, week_start
from .entity import ViggoEntity, local


def _event(l: Lesson) -> CalendarEvent:
    return CalendarEvent(start=local(l.start), end=local(l.end), summary=l.title,
                         location=l.room or None, description=l.note or None, uid=l.id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord = entry.runtime_data
    add([ViggoCalendar(coord, cid) for cid in coord.data.children])


class ViggoCalendar(ViggoEntity, CalendarEntity):
    _attr_translation_key = "schedule"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "calendar")
        self._cache: dict = {}

    @property
    def event(self) -> CalendarEvent | None:
        now = dt_util.now()
        for l in self.child.lessons:
            if local(l.end) > now:
                return _event(l)
        return None

    async def async_get_events(self, hass: HomeAssistant, start: datetime, end: datetime) -> list[CalendarEvent]:
        have = {l.start.date() for l in self.child.lessons}
        lessons = list(self.child.lessons)
        known_from = week_start(dt_util.now().date())
        known_to = known_from + timedelta(days=14)
        wk = week_start(dt_util.as_local(start).date())
        last = dt_util.as_local(end).date()
        fetched = 0
        while wk <= last and fetched < 8:  # højst 8 uger pr. visning
            if not (known_from <= wk < known_to):
                key = wk.isoformat()
                if key not in self._cache:
                    self._cache[key] = await self.coordinator.client.lessons(self.child_id, wk)
                    fetched += 1
                lessons += [l for l in self._cache[key] if l.start.date() not in have]
            wk += timedelta(days=7)
        seen, out = set(), []
        for l in sorted(lessons, key=lambda x: x.start):
            k = (l.id, l.start)
            if k in seen:
                continue
            seen.add(k)
            if local(l.end) > start and local(l.start) < end:
                out.append(_event(l))
        return out
