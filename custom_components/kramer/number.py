"""Refresh interval setting."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import MAX_PRESET_READ_MINUTES, MAX_REFRESH, MIN_PRESET_READ_MINUTES, MIN_REFRESH
from .entity import (
    KramerConfigEntry,
    KramerEntity,
    Sg6005Data,
    Sp11dData,
    Vp436Data,
    Vp729Data,
    save_preset_reading,
    save_refresh,
)
from .sg6005_entity import build as sg6005_build
from .sp11d_entity import build as sp11d_build
from .vp436_entity import build as vp436_build
from .vp729_defs import KIND_NUMBER
from .vp729_entity import build as vp729_build


async def async_setup_entry(
    hass: HomeAssistant, entry: KramerConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the refresh interval setting (and, for a VP-729, its numeric settings)."""
    entities: list[KramerEntity] = [KramerRefreshInterval(entry)]
    if isinstance(entry.runtime_data, Vp729Data):
        entities += vp729_build(entry, KIND_NUMBER)
    elif isinstance(entry.runtime_data, Sp11dData):
        entities += sp11d_build(entry, KIND_NUMBER)
    elif isinstance(entry.runtime_data, Vp436Data):
        entities += vp436_build(entry, KIND_NUMBER)
    elif isinstance(entry.runtime_data, Sg6005Data):
        entities += sg6005_build(entry, "number")
    elif entry.runtime_data.preset_slots > 0:
        entities.append(KramerPresetReadMinutes(entry))
    async_add_entities(entities)


class KramerRefreshInterval(KramerEntity, NumberEntity):
    """How often the whole unit is re-read. Only usable while Custom refresh is on."""

    _attr_translation_key = "refresh_interval"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = MIN_REFRESH
    _attr_native_max_value = MAX_REFRESH
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "refresh_interval")
        self._entry = entry

    @property
    def available(self) -> bool:
        """Greyed out (unavailable) while Custom refresh is off, so the default cannot be changed by accident."""
        return self._data.custom_refresh

    @property
    def native_value(self) -> float:
        """Return the saved interval."""
        return self._data.refresh_seconds

    async def async_set_native_value(self, value: float) -> None:
        """Save and apply a new interval."""
        save_refresh(self.hass, self._entry, seconds=int(value))


class KramerPresetReadMinutes(KramerEntity, NumberEntity):
    """How often what each preset holds is read again. Only usable while "Read preset contents" is on."""

    _attr_translation_key = "preset_read_minutes"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = MIN_PRESET_READ_MINUTES
    _attr_native_max_value = MAX_PRESET_READ_MINUTES
    _attr_native_step = 1

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "preset_read_minutes")
        self._entry = entry

    @property
    def available(self) -> bool:
        """Greyed out (unavailable) while reading the preset contents is off."""
        return self._data.read_presets

    @property
    def native_value(self) -> float:
        """Return the saved number of minutes."""
        return self._data.preset_read_minutes

    async def async_set_native_value(self, value: float) -> None:
        """Save and apply a new number of minutes."""
        save_preset_reading(self.hass, self._entry, minutes=int(value))
