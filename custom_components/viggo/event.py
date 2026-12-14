"""Hændelser når der kommer noget nyt i Viggo (til automationer / Node-RED)."""
from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import ViggoEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord = entry.runtime_data
    add([ViggoAccountEvent(coord)] + [ViggoChildEvent(coord, cid) for cid in coord.data.children])


class _NewItems(ViggoEntity, EventEntity):
    """Basis: sammenlign nøgler før/efter opdatering; første opdatering registreres stille."""

    def _items(self) -> dict[str, tuple[str, dict]]:
        raise NotImplementedError

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._seen = set(self._items()) if self.coordinator.data else set()

    @callback
    def _handle_coordinator_update(self) -> None:
        if self.child_id and self.child is None:
            return super()._handle_coordinator_update()
        items = self._items()
        new = [v for k, v in items.items() if k not in self._seen]
        self._seen |= set(items)
        for etype, data in new:
            self._trigger_event(etype, data)
            self.async_write_ha_state()
        if not new:
            super()._handle_coordinator_update()


class ViggoChildEvent(_NewItems):
    _attr_translation_key = "child_news"
    _attr_event_types = ["ny_lektie", "nyt_opslag", "ny_traad", "nyt_fravaer"]

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "news")

    def _items(self):
        c = self.child
        out = {}
        for h in c.homework:
            out[f"hw:{h.id}:{h.day}"] = ("ny_lektie", {"barn": c.first_name, "dato": h.day.isoformat(),
                                                      "fag": h.subject, "tekst": h.text})
        if c.room:
            for p in c.room.board:
                out[f"bb:{p.author}:{p.title}"] = ("nyt_opslag", {"barn": c.first_name, "fra": p.author,
                                                                   "titel": p.title, "tekst": p.text[:1000]})
            for t in c.room.threads:
                out[f"fo:{t.id}"] = ("ny_traad", {"barn": c.first_name, "fra": t.author, "emne": t.subject,
                                                  "uddrag": t.preview})
        for a in c.absences:
            out[f"ab:{a.start.isoformat()}:{a.reason}"] = ("nyt_fravaer", {
                "barn": c.first_name, "fra": a.start.isoformat(), "til": a.end.isoformat(),
                "aarsag": a.reason, "registreret_af": a.registered_by})
        return out


class ViggoAccountEvent(_NewItems):
    _attr_translation_key = "account_news"
    _attr_event_types = ["ny_besked", "ny_begivenhed"]

    def __init__(self, coord):
        super().__init__(coord, None, "news")

    def _items(self):
        d = self.coordinator.data
        out = {f"msg:{m.id}": ("ny_besked", {"fra": m.sender, "emne": m.subject, "uddrag": m.preview})
               for m in d.messages}
        for e in d.events:
            out[f"ev:{e.id or e.title}:{e.start}"] = ("ny_begivenhed", {
                "titel": e.title, "start": e.start.isoformat() if e.start else None})
        return out
