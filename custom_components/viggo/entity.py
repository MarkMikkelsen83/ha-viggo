"""Fælles basis for Viggo-entiteter."""
from __future__ import annotations

from datetime import datetime

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import ViggoCoordinator
from .api import Child
from .const import DOMAIN


def local(d: datetime) -> datetime:
    return d.replace(tzinfo=dt_util.get_default_time_zone())


class ViggoEntity(CoordinatorEntity[ViggoCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coord: ViggoCoordinator, child_id: str | None, key: str) -> None:
        super().__init__(coord)
        self.child_id = child_id
        school = coord.client.school
        entry_id = coord.config_entry.entry_id
        if child_id:
            child = coord.data.children[child_id]
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{school}_{child_id}")},
                name=f"Viggo {child.first_name}", manufacturer="Viggo",
                model=school, entry_type=DeviceEntryType.SERVICE,
                configuration_url=coord.client.base)
            self._attr_unique_id = f"{school}_{child_id}_{key}"
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{school}_{entry_id}")},
                name=f"Viggo {school}", manufacturer="Viggo",
                model=school, entry_type=DeviceEntryType.SERVICE,
                configuration_url=coord.client.base)
            self._attr_unique_id = f"{school}_{entry_id}_{key}"

    @property
    def child(self) -> Child | None:
        return self.coordinator.data.children.get(self.child_id) if self.child_id else None

    @property
    def available(self) -> bool:
        return super().available and (self.child_id is None or self.child is not None)
