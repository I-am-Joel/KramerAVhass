"""Front-panel lock switch."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import (
    KramerConfigEntry,
    KramerData,
    KramerEntity,
    Sg6005Data,
    Sp11dData,
    Vp436Data,
    Vp729Data,
    save_preset_reading,
    save_refresh,
)
from .p3000_entity import is_3000
from .sg6005_entity import build as sg6005_build
from .sp11d_entity import build as sp11d_build
from .vp436_entity import build as vp436_build
from .vp729_defs import KIND_SWITCH
from .vp729_entity import build as vp729_build


async def async_setup_entry(
    hass: HomeAssistant, entry: KramerConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the lock switch, only for units that have one."""
    data = entry.runtime_data
    entities: list[SwitchEntity] = [KramerCustomRefreshSwitch(entry)]
    if not isinstance(data, KramerData) or is_3000(data):
        entities.append(KramerGuardSwitch(entry))  # the models that have guarded buttons
    if isinstance(data, Vp729Data):
        entities += vp729_build(entry, KIND_SWITCH)
    elif isinstance(data, Sp11dData):
        entities += sp11d_build(entry, KIND_SWITCH)
    elif isinstance(data, Vp436Data):
        entities += vp436_build(entry, KIND_SWITCH)
    elif isinstance(data, Sg6005Data):
        entities += sg6005_build(entry, "switch")
    else:
        if data.supports_lock and data.client.lock_supported is not False:
            entities.append(KramerLockSwitch(entry))
        if data.preset_slots > 0:
            entities.append(KramerReadPresetsSwitch(entry))
    async_add_entities(entities)


class KramerGuardSwitch(KramerEntity, SwitchEntity):
    """Allows the guarded buttons (resets, restarts and overwrites) for 10 seconds, then turns itself off."""

    _attr_name = "Guarded: 0. Unguard for 10 seconds?"
    _attr_icon = "mdi:shield-lock-open-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "guard")
        self._guard = self._data.guard

    @property
    def is_on(self) -> bool:
        """Return whether guarded actions are allowed at the moment."""
        return self._guard.on

    async def async_added_to_hass(self) -> None:
        """Follow the device and the guard."""
        await super().async_added_to_hass()
        self.async_on_remove(self._guard.add_listener(self.async_write_ha_state))

    async def async_will_remove_from_hass(self) -> None:
        """Stop the timer."""
        self._guard.turn_off()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Allow guarded actions for the next 10 seconds."""
        self._guard.turn_on(self.hass)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop allowing guarded actions."""
        self._guard.turn_off()


class KramerCustomRefreshSwitch(KramerEntity, SwitchEntity):
    """On = use the refresh interval set below instead of the default (60 seconds)."""

    _attr_translation_key = "custom_refresh"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "custom_refresh")
        self._entry = entry

    @property
    def available(self) -> bool:
        """Return True: this is a Home Assistant setting, so it works even if the unit is off."""
        return True

    @property
    def is_on(self) -> bool:
        """Return whether the custom interval is in use."""
        return self._data.custom_refresh

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Use the custom interval."""
        save_refresh(self.hass, self._entry, custom=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Go back to the default interval."""
        save_refresh(self.hass, self._entry, custom=False)


class KramerLockSwitch(KramerEntity, SwitchEntity):
    """On = front panel locked."""

    _attr_translation_key = "panel_lock"

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "panel_lock")

    @property
    def available(self) -> bool:
        """Return whether the unit answers and supports the lock."""
        return super().available and self._client.lock_supported is not False

    @property
    def is_on(self) -> bool | None:
        """Return whether the panel is locked."""
        return self._client.locked

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Lock the panel."""
        await self._call(self._client.async_set_lock(True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Unlock the panel."""
        await self._call(self._client.async_set_lock(False))


class KramerReadPresetsSwitch(KramerEntity, SwitchEntity):
    """On = read what each filled preset holds (at start-up, after a store, and every few minutes)."""

    _attr_translation_key = "read_presets"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "read_presets")
        self._entry = entry

    @property
    def available(self) -> bool:
        """Return True: this is a Home Assistant setting, so it works even if the device is off."""
        return True

    @property
    def is_on(self) -> bool:
        """Return whether the preset contents are being read."""
        return self._data.read_presets

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start reading the preset contents."""
        save_preset_reading(self.hass, self._entry, enabled=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop reading the preset contents."""
        save_preset_reading(self.hass, self._entry, enabled=False)
