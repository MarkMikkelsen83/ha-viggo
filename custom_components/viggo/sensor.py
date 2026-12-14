"""Sensorer: skema i dag og lektier pr. barn, samt ulæste beskeder."""
from __future__ import annotations

import re
from datetime import timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .api import week_start
from .entity import ViggoEntity, local

DAGE = ["Mandag", "Tirsdag", "Onsdag", "Torsdag", "Fredag", "Lørdag", "Søndag"]


def _hm(d) -> str:
    return d.strftime("%H:%M")


def _lessons_for(child, day):
    return [l for l in child.lessons if l.start.date() == day]


def _lesson_dict(l) -> dict:
    return {"fra": _hm(l.start), "til": _hm(l.end), "fag": l.title, "lokale": l.room,
            "laerer": ", ".join(l.teachers), "initialer": l.initials,
            **({"note": l.note} if l.note else {})}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord = entry.runtime_data
    ents: list[SensorEntity] = [ViggoMessages(coord), ViggoEvents(coord)]
    for cid in coord.data.children:
        ents += [ViggoNow(coord, cid), ViggoToday(coord, cid), ViggoTomorrow(coord, cid),
                 ViggoOffTime(coord, cid), ViggoHomeworkWeek(coord, cid, 0),
                 ViggoHomeworkWeek(coord, cid, 1), ViggoLastWeek(coord, cid),
                 ViggoAbsence(coord, cid), ViggoRoom(coord, cid), ViggoBoard(coord, cid),
                 ViggoBirthday(coord, cid)]
    add(ents)



def _fag(title: str) -> str:
    """'Dansk 7kl MN' → 'Dansk'."""
    return re.sub(r"\s+\d+\.?\s*kl\b.*$", "", title).strip() or title



def _week(child, a, b) -> dict:
    """Lektier, timernes indhold og særlige aftaler for perioden a..b."""
    hw = sorted((h for h in child.homework if a <= h.day <= b), key=lambda h: (h.day, h.time))
    indhold, aftaler, last_note, seen = [], [], None, set()
    for l in child.lessons:
        if not (a <= l.start.date() <= b):
            continue
        d = {"dato": l.start.date().isoformat(), "dag": DAGE[l.start.weekday()], "fra": _hm(l.start),
             "til": _hm(l.end), "fag": _fag(l.title), "laerer": ", ".join(l.teachers)}
        if not l.initials:  # ikke en almindelig fagtime → aftale/begivenhed
            key = (l.title, l.start.date())
            if key not in seen:
                seen.add(key)
                aftaler.append({**d, "lokale": l.room, **({"note": l.note} if l.note else {})})
        note = l.note.strip()
        if note and note != last_note and not note.lower().startswith("for undervisningsindhold"):
            indhold.append({**d, "indhold": note})
        last_note = note or last_note
    return {
        "uge": a.isocalendar()[1], "fra": a.isoformat(), "til": b.isoformat(),
        "ikke_gennemfoert": sum(1 for h in hw if not h.done),
        "lektier": [{"dato": h.day.isoformat(), "dag": DAGE[h.day.weekday()], "fag": _fag(h.subject),
                     "tid": h.time, "tekst": h.text, "gennemfoert": h.done} for h in hw],
        "aftaler": aftaler,
        "indhold": indhold,
    }

class ViggoNow(ViggoEntity, SensorEntity):
    """Faget barnet har lige nu. Opdateres hvert minut."""
    _attr_translation_key = "now"
    _attr_icon = "mdi:human-male-board"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "now")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._tick, timedelta(minutes=1)))

    @callback
    def _tick(self, _now) -> None:
        self.async_write_ha_state()

    def _status(self):
        now = dt_util.now()
        ls = _lessons_for(self.child, now.date())
        cur = [l for l in ls if local(l.start) <= now < local(l.end)]
        nxt = next((l for l in ls if local(l.start) > now), None)
        if cur:
            return _fag(cur[0].title), cur[0], nxt
        if not ls:
            return "Fri", None, None
        if now < local(ls[0].start):
            return "Ikke startet", None, nxt
        if nxt:
            return "Frikvarter", None, nxt
        return "Fri", None, None

    @property
    def native_value(self):
        return self._status()[0]

    @property
    def extra_state_attributes(self):
        _, cur, nxt = self._status()
        a = {"i_time": cur is not None}
        if cur:
            a.update(fag=cur.title, lokale=cur.room, fra=_hm(cur.start), til=_hm(cur.end),
                     laerer=", ".join(cur.teachers), initialer=cur.initials)
            if cur.note:
                a["note"] = cur.note
        if nxt:
            a.update(naeste_fag=_fag(nxt.title), naeste_lokale=nxt.room, naeste_fra=_hm(nxt.start),
                     naeste_laerer=", ".join(nxt.teachers))
        return a

class ViggoToday(ViggoEntity, SensorEntity):
    _attr_translation_key = "today"
    _attr_icon = "mdi:school"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "today")

    @property
    def native_value(self):
        ls = _lessons_for(self.child, dt_util.now().date())
        return f"{_hm(ls[0].start)}–{_hm(max(l.end for l in ls))}" if ls else "Fri"

    @property
    def extra_state_attributes(self):
        now = dt_util.now()
        ls = _lessons_for(self.child, now.date())
        nxt = next((l for l in ls if local(l.end) > now), None)
        return {
            "timer": [_lesson_dict(l) for l in ls],
            "antal_timer": len(ls),
            "nu_eller_naeste": _lesson_dict(nxt) if nxt else None,
            "barn": self.child.name,
            "billede": self.child.image,
        }


class ViggoTomorrow(ViggoEntity, SensorEntity):
    """Næste skoledag (i morgen, eller mandag i weekenden)."""
    _attr_translation_key = "next_day"
    _attr_icon = "mdi:calendar-arrow-right"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "next_day")

    def _next_day(self):
        today = dt_util.now().date()
        days = sorted({l.start.date() for l in self.child.lessons if l.start.date() > today})
        return days[0] if days else None

    @property
    def native_value(self):
        d = self._next_day()
        if not d:
            return None
        ls = _lessons_for(self.child, d)
        return f"{_hm(ls[0].start)}–{_hm(max(l.end for l in ls))}"

    @property
    def extra_state_attributes(self):
        d = self._next_day()
        if not d:
            return {"dato": None, "timer": []}
        ls = _lessons_for(self.child, d)
        return {"dato": d.isoformat(), "timer": [_lesson_dict(l) for l in ls], "antal_timer": len(ls)}


class ViggoOffTime(ViggoEntity, SensorEntity):
    """Tidspunkt hvor barnet har fri i dag (til Node-RED/notifikationer)."""
    _attr_translation_key = "off_time"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "off_time")

    @property
    def native_value(self):
        ls = _lessons_for(self.child, dt_util.now().date())
        return local(max(l.end for l in ls)) if ls else None


class ViggoHomeworkWeek(ViggoEntity, SensorEntity):
    """Lektier for denne uge (offset 0) eller næste uge (offset 1). Tilstand = antal lektier."""
    _attr_icon = "mdi:book-open-variant"
    _attr_native_unit_of_measurement = "lektier"

    def __init__(self, coord, cid, offset: int):
        super().__init__(coord, cid, "homework_week" if offset == 0 else "homework_next_week")
        self._attr_translation_key = "homework_week" if offset == 0 else "homework_next_week"
        self._offset = offset

    def _range(self):
        mon = week_start(dt_util.now().date()) + timedelta(days=7 * self._offset)
        return mon, mon + timedelta(days=6)

    def _items(self):
        a, b = self._range()
        return sorted((h for h in self.child.homework if a <= h.day <= b), key=lambda h: (h.day, h.time))

    @property
    def native_value(self):
        return len(self._items())

    @property
    def extra_state_attributes(self):
        a, b = self._range()
        tomorrow = dt_util.now().date() + timedelta(days=1)
        return {**_week(self.child, a, b),
                "til_i_morgen": [f"{_fag(h.subject)}: {h.text}" for h in self._items()
                                 if h.day == tomorrow and not h.done]}


class ViggoLastWeek(ViggoEntity, SensorEntity):
    """Sidste uge: lektier og indholdet af timerne (lærerens noter). Tilstand = antal lektier."""
    _attr_translation_key = "last_week"
    _attr_icon = "mdi:history"
    _attr_native_unit_of_measurement = "lektier"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "last_week")

    def _range(self):
        mon = week_start(dt_util.now().date()) - timedelta(days=7)
        return mon, mon + timedelta(days=6)

    @property
    def native_value(self):
        a, b = self._range()
        return sum(1 for h in self.child.homework if a <= h.day <= b)

    @property
    def extra_state_attributes(self):
        a, b = self._range()
        return _week(self.child, a, b)


class ViggoAbsence(ViggoEntity, SensorEntity):
    """Fravær: tilstand = antal registreringer i perioden; de 10 seneste med dato og årsag."""
    _attr_translation_key = "absence"
    _attr_icon = "mdi:account-clock"
    _attr_native_unit_of_measurement = "fravær"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "absence")

    @property
    def native_value(self):
        return len(self.child.absences)

    @property
    def extra_state_attributes(self):
        def fmt(d):
            return d.strftime("%d-%m-%Y %H:%M")

        def row(a):
            return {"fra": fmt(a.start), "til": fmt(a.end), "dato": a.start.date().isoformat(),
                    "aarsag": a.reason, "type": a.kind, "varighed": a.duration,
                    **({"time": a.lesson} if a.lesson else {}),
                    "registreret_af": a.registered_by}

        alle = [row(a) for a in self.child.absences]
        return {"fordeling": self.child.absence_summary, "seneste": alle[:10], "alle": alle}


class ViggoBoard(ViggoEntity, SensorEntity):
    """Opslagstavlen i barnets klasserum (ugebreve m.m.)."""
    _attr_translation_key = "board"
    _attr_icon = "mdi:bulletin-board"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "board")

    @property
    def native_value(self):
        r = self.child.room
        return r.board[0].title[:250] if r and r.board else None

    @property
    def extra_state_attributes(self):
        r = self.child.room
        return {
            "rum": r.name if r else None, "klassetrin": self.child.grade,
            "opslag": [{"fra": p.author, "dato": p.posted, "titel": p.title, "tekst": p.text}
                       for p in (r.board[:5] if r else [])],
        }


class ViggoRoom(ViggoEntity, SensorEntity):
    """Seneste tråde i barnets klasse-forum (rummet findes ud fra klassetrinnet)."""
    _attr_translation_key = "room"
    _attr_icon = "mdi:forum-outline"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "room")

    @property
    def native_value(self):
        r = self.child.room
        return r.threads[0].subject[:250] if r and r.threads else None

    @property
    def extra_state_attributes(self):
        r = self.child.room
        if not r:
            return {"rum": None, "klassetrin": self.child.grade, "opslag": []}
        return {
            "rum": r.name, "klassetrin": self.child.grade,
            "nyeste_id": max((t.id for t in r.threads), default=None),
            "opslag": [{"id": t.id, "fra": t.author, "dato": t.posted, "emne": t.subject,
                        "uddrag": t.preview, "svar": t.replies} for t in r.threads[:10]],
        }


class ViggoMessages(ViggoEntity, SensorEntity):
    _attr_translation_key = "messages"
    _attr_icon = "mdi:email-outline"
    _attr_native_unit_of_measurement = "ulæste"

    def __init__(self, coord):
        super().__init__(coord, None, "messages")

    @property
    def native_value(self):
        return sum(1 for m in self.coordinator.data.messages if m.unread)

    @property
    def extra_state_attributes(self):
        ms = self.coordinator.data.messages
        return {
            "nyeste_id": max((m.id for m in ms), default=None),
            "beskeder": [{"id": m.id, "fra": m.sender, "emne": m.subject, "uddrag": m.preview,
                          "modtaget": m.received, "ulaest": m.unread} for m in ms[:10]],
        }


class ViggoBirthday(ViggoEntity, SensorEntity):
    """Klassekammerater med fødselsdag i dag (Viggos fødselsdagsliste ∩ barnets klasse)."""
    _attr_translation_key = "birthday"
    _attr_icon = "mdi:cake-variant"

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "birthday")

    def _names(self):
        cm = self.child.classmates
        return [n for uid, n in self.coordinator.data.birthdays if uid in cm or uid == self.child_id]

    @property
    def native_value(self):
        n = self._names()
        return ", ".join(n) if n else "Ingen"

    @property
    def extra_state_attributes(self):
        n = self._names()
        return {"navne": n, "antal": len(n), "klasse": self.child.class_name,
                "antal_i_klassen": len(self.child.classmates)}


class ViggoEvents(ViggoEntity, SensorEntity):
    """Kommende begivenheder fra forsiden ('Dine begivenheder')."""
    _attr_translation_key = "events"
    _attr_icon = "mdi:calendar-star"
    _attr_native_unit_of_measurement = "begivenheder"

    def __init__(self, coord):
        super().__init__(coord, None, "events")

    @property
    def native_value(self):
        return len(self.coordinator.data.events)

    @property
    def extra_state_attributes(self):
        return {"begivenheder": [{
            "titel": e.title,
            "start": local(e.start).isoformat() if e.start else None,
            "slut": local(e.end).isoformat() if e.end else None,
            "tekst": e.text,
        } for e in self.coordinator.data.events]}
