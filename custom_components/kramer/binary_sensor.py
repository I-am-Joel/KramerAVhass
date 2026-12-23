"""Connection status."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import (
    KramerConfigEntry,
    KramerEntity,
    Sg6005Data,
    Sp11dData,
    Vp436Data,
    Vp729Data,
    audio_input_to_name,
    base_output_name,
    input_to_name,
    link_icon,
)
from .names import short
from .p3000_entity import KramerDisplaySensor, KramerSignalSensor, is_3000
from .protocol import MODE_AFV


async def async_setup_entry(
    hass: HomeAssistant, entry: KramerConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the connection sensor, and an In step sensor per output on models with separate audio."""
    data = entry.runtime_data
    entities: list[KramerEntity] = [KramerConnectionSensor(entry)]
    if isinstance(data, Vp436Data):
        entities.append(Vp436SignalSensor(entry))
    elif isinstance(data, Sp11dData):
        entities.append(KramerFrontPanelBusySensor(entry))
    elif isinstance(data, Sg6005Data):
        pass  # only the connection sensor
    elif not isinstance(data, Vp729Data):
        if data.has_audio:
            entities += [
                KramerInStepSensor(entry, number, name) for number, name in enumerate(data.output_names, start=1)
            ]
        if data.client.busy_supported:
            entities.append(KramerFrontPanelBusySensor(entry))
        if is_3000(data):
            entities += [KramerSignalSensor(entry, number, name) for number, name in enumerate(data.input_names, start=1)]
            entities += [KramerDisplaySensor(entry, number, name) for number, name in enumerate(data.output_names, start=1)]
    async_add_entities(entities)


class KramerConnectionSensor(KramerEntity, BinarySensorEntity):
    """On while the unit is answering."""

    _attr_translation_key = "connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "connection")

    @property
    def available(self) -> bool:
        """Always readable, because it reports the connection itself."""
        return True

    @property
    def is_on(self) -> bool:
        """Return whether the unit is answering."""
        return self._client.available


class KramerFrontPanelBusySensor(KramerEntity, BinarySensorEntity):
    """On while the device is waiting for an entry on its front panel (a button is flashing) and refuses commands."""

    _attr_name = "Front panel: busy (indicated by a flashing button)"
    _attr_icon = "mdi:gesture-tap-button"

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "front_panel_busy")

    @property
    def available(self) -> bool:
        """Readable while the device answers, and while it is refusing commands because it is busy."""
        return self._client.available or self._client.busy

    @property
    def is_on(self) -> bool:
        """Return whether the device is waiting for a front-panel entry."""
        return self._client.busy


class Vp436SignalSensor(KramerEntity, BinarySensorEntity):
    """On while the device sees a signal on the input in use (read from the device; it does not announce changes)."""

    _attr_name = "Input: signal detected"
    _attr_icon = "mdi:video-input-hdmi"

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "signal_detected")

    @property
    def available(self) -> bool:
        """Return whether the device has reported the signal state."""
        return self._client.signal_detected is not None and self._client.available

    @property
    def is_on(self) -> bool | None:
        """Return whether a signal is present."""
        return self._client.signal_detected


class KramerInStepSensor(KramerEntity, BinarySensorEntity):
    """On while an output's audio comes from the same input as its video (read from the unit)."""

    def __init__(self, entry: KramerConfigEntry, output: int, name: str) -> None:
        """Initialise."""
        super().__init__(entry, f"in_step_{output}")
        self._output = output
        self._attr_name = f"Route: {short(base_output_name(name))} in step"

    @property
    def available(self) -> bool:
        """Return whether the unit has reported both routes."""
        return super().available and self._client.in_step(self._output) is not None

    @property
    def is_on(self) -> bool | None:
        """Return whether audio and video are in step."""
        return self._client.in_step(self._output)

    @property
    def icon(self) -> str | None:
        """Show a linked or broken chain."""
        return link_icon(self._client.in_step(self._output))

    @property
    def extra_state_attributes(self) -> dict[str, str | bool | None]:
        """Show the two inputs and whether the unit is in Audio follows video."""
        mode = self._client.mode
        return {
            "video_input": input_to_name(self._data, self._client.routes.get(self._output)),
            "audio_input": audio_input_to_name(self._data, self._client.audio_routes.get(self._output)),
            "audio_follow_video": None if mode is None else mode == MODE_AFV,
        }
