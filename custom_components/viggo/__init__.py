"""Viggo – skema, lektier og beskeder fra <skole>.viggo.dk."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import timedelta

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (Child, Message, ViggoAuthError, ViggoClient, ViggoError,
                  ViggoTwoFactorRequired, week_start)
from .const import CONF_FINGERPRINT, CONF_SCHOOL, DOMAIN, UPDATE_MINUTES

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.CALENDAR]


@dataclass
class ViggoData:
    children: dict[str, Child]
    messages: list[Message]


def make_client(hass: HomeAssistant, data: dict) -> ViggoClient:
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    return ViggoClient(session, data[CONF_SCHOOL], data[CONF_USERNAME],
                       data[CONF_PASSWORD], data[CONF_FINGERPRINT])


class ViggoCoordinator(DataUpdateCoordinator[ViggoData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: ViggoClient) -> None:
        super().__init__(hass, _LOGGER, name=f"Viggo {client.school}", config_entry=entry,
                         update_interval=timedelta(minutes=UPDATE_MINUTES))
        self.client = client
        self._teachers: dict[str, list[str]] = {}  # fagtitel → lærere (cache)
        self._teachers_day = None
        self._slow: dict = {}       # fravær + klasserum (hentes højst en gang i timen)
        self._slow_at = None

    async def _async_update_data(self) -> ViggoData:
        today = dt_util.now().date()
        try:
            kids = await self.client.children()
            ws = week_start(today)
            hw = await self.client.homework(ws - timedelta(days=7))  # sidste + denne uge
            hw_next = await self.client.homework(ws)                  # denne + næste uge
            if self._teachers_day != today:  # lærer-cache fornyes en gang i døgnet
                self._teachers, self._teachers_day = {}, today
            for k in kids:
                # Sidste, denne og næste uge.
                lessons, seen = [], set()
                for off in (-7, 0, 7):
                    for l in await self.client.lessons(k.id, ws + timedelta(days=off)):
                        key = l.id + l.start.isoformat()
                        if key not in seen:
                            seen.add(key)
                            lessons.append(l)
                for l in lessons:
                    if l.title not in self._teachers:
                        try:
                            self._teachers[l.title] = await self.client.teachers(l.id)
                        except (ViggoError, aiohttp.ClientError):
                            self._teachers[l.title] = []
                    l.teachers = self._teachers[l.title]
                k.lessons = sorted(lessons, key=lambda l: l.start)
                items, ids = [], set()
                for h in hw.get(k.id, []) + hw_next.get(k.id, []):
                    key = (h.id, h.day)
                    if key not in ids:
                        ids.add(key)
                        items.append(h)
                k.homework = items
            msgs = await self.client.messages()
            now = dt_util.now()
            if self._slow_at is None or now - self._slow_at > timedelta(hours=1):
                slow = {"abs": {}, "rooms": {}, "child_room": {}}
                for k in kids:
                    slow["abs"][k.id] = await self.client.absences(k.id)
                rooms = await self.client.rooms()
                for k in kids:
                    g = k.grade
                    room = next((r for r in rooms if g and re.search(rf"(?<!\d){g}(?!\d)", r.name)), None)
                    if room:
                        if room.id not in slow["rooms"]:
                            room.threads = await self.client.room_threads(room.id)
                            room.board = await self.client.room_board(room.id)
                            slow["rooms"][room.id] = room
                        slow["child_room"][k.id] = slow["rooms"][room.id]
                self._slow, self._slow_at = slow, now
            for k in kids:
                k.absences, k.absence_summary = self._slow.get("abs", {}).get(k.id, ([], {}))
                k.room = self._slow.get("child_room", {}).get(k.id)
        except (ViggoTwoFactorRequired, ViggoAuthError) as err:
            raise ConfigEntryAuthFailed(str(err) or "Viggo kræver nyt login") from err
        except (ViggoError, aiohttp.ClientError, TimeoutError) as err:
            raise UpdateFailed(f"Viggo svarer ikke: {err}") from err
        return ViggoData(children={k.id: k for k in kids}, messages=msgs)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = make_client(hass, dict(entry.data))
    coord = ViggoCoordinator(hass, entry, client)
    await coord.async_config_entry_first_refresh()
    entry.runtime_data = coord
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
