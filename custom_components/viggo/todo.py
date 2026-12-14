"""To-do-liste 'Lektier' pr. barn. Afkrydsning markerer lektien som gennemført i Viggo."""
from __future__ import annotations

from datetime import timedelta

from homeassistant.components.todo import (TodoItem, TodoItemStatus, TodoListEntity,
                                           TodoListEntityFeature)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import ViggoError, week_start
from .entity import ViggoEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord = entry.runtime_data
    add([ViggoHomeworkTodo(coord, cid) for cid in coord.data.children])


def _fag(subject: str) -> str:
    import re
    return re.sub(r"\s+\d+\.?\s*kl\b.*$", "", subject).strip() or subject


class ViggoHomeworkTodo(ViggoEntity, TodoListEntity):
    _attr_translation_key = "homework"
    _attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM

    def __init__(self, coord, cid):
        super().__init__(coord, cid, "homework_todo")

    def _homework(self):
        # Fra sidste uges mandag og frem (så glemte lektier stadig kan krydses af).
        start = week_start(dt_util.now().date()) - timedelta(days=7)
        return [h for h in self.child.homework if h.day >= start and h.id]

    @property
    def todo_items(self) -> list[TodoItem]:
        return [TodoItem(
            uid=f"{h.id}:{h.day.isoformat()}",
            summary=f"{_fag(h.subject)}: {h.text.splitlines()[0] if h.text else ''}"[:255],
            description=h.text,
            due=h.day,
            status=TodoItemStatus.COMPLETED if h.done else TodoItemStatus.NEEDS_ACTION,
        ) for h in sorted(self._homework(), key=lambda h: (h.day, h.time))]

    async def async_update_todo_item(self, item: TodoItem) -> None:
        hid, _, day = (item.uid or "").partition(":")
        hw = next((h for h in self._homework() if h.id == hid and h.day.isoformat() == day), None)
        if hw is None:
            raise HomeAssistantError("Lektien findes ikke længere i Viggo")
        done = item.status == TodoItemStatus.COMPLETED
        if done == hw.done:
            return
        try:
            await self.coordinator.client.set_homework_done(hw.id, done)
        except ViggoError as err:
            raise HomeAssistantError(f"Viggo: {err}") from err
        hw.done = done
        self.async_write_ha_state()
