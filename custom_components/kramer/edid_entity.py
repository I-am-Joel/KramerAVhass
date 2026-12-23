"""EDID entities for Protocol 3000 matrices: what each input and display holds, and a profile selector per input."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError

from .edid import decode, max_pcm_channels, supported_audio, supported_video
from .edid_actions import load_profile
from .edid_store import CUSTOM, EdidStore
from .names import short
from .entity import KramerConfigEntry, KramerEntity, base_output_name
from .protocol3000 import Kramer3000Client


def _client(entity: KramerEntity) -> Kramer3000Client:
    client = entity._client  # noqa: SLF001
    assert isinstance(client, Kramer3000Client)  # noqa: S101
    return client


def _attributes(data: bytes) -> dict[str, Any]:
    """Describe an EDID without including its raw bytes."""
    info = decode(data)
    return {
        "monitor_name": info.monitor_name,
        "manufacturer": info.manufacturer,
        "preferred_resolution": info.resolution,
        "preferred_refresh_hz": round(info.refresh, 2) if info.refresh else None,
        "video_modes": supported_video(data),
        "audio_formats": supported_audio(data),
        "max_pcm_audio_channels": max_pcm_channels(data),
    }


class KramerInputEdidSensor(KramerEntity, SensorEntity):
    """What the unit holds as the EDID of one input (what the source connected to it is told)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:television-guide"

    def __init__(self, entry: KramerConfigEntry, number: int, name: str, store: EdidStore) -> None:
        """Initialise."""
        super().__init__(entry, f"edid_{number}")
        self._number = number
        self._store = store
        self._attr_name = f"EDID: {short(name)}"

    async def async_added_to_hass(self) -> None:
        """Also update when the saved profiles change."""
        await super().async_added_to_hass()
        self.async_on_remove(self._store.add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        """Return whether the EDID has been read."""
        return super().available and self._number in _client(self).edids

    @property
    def native_value(self) -> str | None:
        """Return the monitor name and preferred mode, for example ``Yamaha 1920x1080 @ 60 Hz``."""
        data = _client(self).edids.get(self._number)
        return decode(data).summary if data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the saved profile it matches (if any) and the decoded details."""
        data = _client(self).edids.get(self._number)
        if not data:
            return {}
        return {"profile": self._store.match(data) or CUSTOM, **_attributes(data)}


class KramerDisplayEdidSensor(KramerEntity, SensorEntity):
    """The EDID the display on one output reports (its name and preferred mode)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:television"

    def __init__(self, entry: KramerConfigEntry, number: int, name: str) -> None:
        """Initialise."""
        super().__init__(entry, f"display_edid_{number}")
        self._number = number
        self._attr_name = f"EDID: {short(base_output_name(name))} display"

    @property
    def available(self) -> bool:
        """Return whether this output has been read."""
        return super().available and self._number in _client(self).display_edids

    @property
    def native_value(self) -> str | None:
        """Return the display's name and preferred mode, or ``No display``."""
        data = _client(self).display_edids.get(self._number)
        return decode(data).summary if data else "No display"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the decoded details."""
        data = _client(self).display_edids.get(self._number)
        return _attributes(data) if data else {}


class KramerEdidProfileSelect(KramerEntity, SelectEntity):
    """Choose a saved EDID profile to put on an input; shows Custom when the EDID is not a saved profile."""

    _attr_icon = "mdi:television-guide"

    def __init__(self, entry: KramerConfigEntry, number: int, name: str, store: EdidStore) -> None:
        """Initialise."""
        super().__init__(entry, f"edid_profile_{number}")
        self._entry = entry
        self._number = number
        self._store = store
        self._attr_name = f"EDID: {short(name)} profile"

    async def async_added_to_hass(self) -> None:
        """Also update when the saved profiles change."""
        await super().async_added_to_hass()
        self.async_on_remove(self._store.add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        """Return whether the EDID has been read."""
        return super().available and self._number in _client(self).edids

    @property
    def options(self) -> list[str]:
        """Return Custom and every saved profile."""
        return [CUSTOM, *self._store.profile_names()]

    @property
    def current_option(self) -> str | None:
        """Return the profile that matches what the input holds, or Custom."""
        data = _client(self).edids.get(self._number)
        return None if data is None else self._store.match(data) or CUSTOM

    async def async_select_option(self, option: str) -> None:
        """Load the chosen profile onto the input."""
        if option == CUSTOM:
            raise ServiceValidationError("Choose a saved profile. Custom means an EDID that is not saved as a profile.")
        try:
            await load_profile(self.hass, self._data, self._number, option)  # type: ignore[arg-type]
        finally:
            self.async_write_ha_state()
