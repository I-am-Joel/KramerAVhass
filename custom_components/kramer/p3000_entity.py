"""Entities for Protocol 3000 matrices: signal and display sensors, and the identify, restart and factory reset buttons."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.button import ButtonEntity

from .entity import DoublePressButton, KramerConfigEntry, KramerData, KramerEntity, base_output_name
from .protocol3000 import Kramer3000Client

RESTART_WARNING = (
    "The device will restart. Routes, presets, the front panel lock and EDIDs are kept, "
    "and the connection drops for a few seconds."
)
IDENTIFY_DESCRIPTION = (
    "Lights every button and indicator on the unit's front panel for a couple of seconds, then returns it to its "
    "previous state, so you can tell it apart from similar units. Changes nothing."
)
RESTART_DESCRIPTION = (
    "Restarts the unit. Routes, presets, the front panel lock and EDIDs are kept. The connection drops for a few seconds."
)
FACTORY_RESET_DESCRIPTION = (
    "Erases all presets, sets every output to the input with the same number, and restores the default EDID on every "
    "input. The IP address and front panel lock are kept."
)
FACTORY_RESET_WARNING = (
    "This erases all presets, sets every output to the input with the same number and restores the default EDID "
    "on every input. The IP address and front panel lock are kept. This cannot be undone. Are you sure?"
)


def is_3000(data: object) -> bool:
    """Return whether a config entry's runtime data belongs to a Protocol 3000 matrix."""
    return isinstance(data, KramerData) and isinstance(data.client, Kramer3000Client)


class KramerSignalSensor(KramerEntity, BinarySensorEntity):
    """On while the device sees a signal on one of its inputs."""

    def __init__(self, entry: KramerConfigEntry, number: int, name: str) -> None:
        """Initialise."""
        super().__init__(entry, f"signal_{number}")
        self._number = number
        self._attr_name = f"{name} signal"

    @property
    def available(self) -> bool:
        """Return whether the device has reported this input."""
        return super().available and self._number in self._client.signal

    @property
    def is_on(self) -> bool | None:
        """Return whether a signal is present."""
        return self._client.signal.get(self._number)


class KramerDisplaySensor(KramerEntity, BinarySensorEntity):
    """On while a display is connected to one of the outputs."""

    def __init__(self, entry: KramerConfigEntry, number: int, name: str) -> None:
        """Initialise."""
        super().__init__(entry, f"display_{number}")
        self._number = number
        self._attr_name = f"{base_output_name(name)} display connected"

    @property
    def available(self) -> bool:
        """Return whether the device has reported this output."""
        return super().available and self._number in self._client.display

    @property
    def is_on(self) -> bool | None:
        """Return whether a display is connected."""
        return self._client.display.get(self._number)


class KramerReadEdidsButton(KramerEntity, ButtonEntity):
    """Reads every input and display EDID from the unit again. Changes nothing on the unit."""

    _attr_name = "Read EDIDs"
    _attr_icon = "mdi:television-guide"

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "read_edids")

    async def async_press(self) -> None:
        """Read the EDIDs again (in the background)."""
        await self._call(self._client.async_read_all_edids())  # type: ignore[attr-defined]


class KramerIdentifyButton(KramerEntity, ButtonEntity):
    """Lights every button and indicator on the front panel for a couple of seconds."""

    _attr_name = "Identify unit"
    _attr_icon = "mdi:flashlight"

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "identify")

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Say what pressing it does."""
        return {"description": IDENTIFY_DESCRIPTION}

    async def async_press(self) -> None:
        """Identify the device."""
        await self._call(self._client.async_identify())


class KramerRestartButton(DoublePressButton):
    """Restarts the device. Disabled until switched on; needs two presses."""

    _attr_name = "Restart unit"
    _attr_icon = "mdi:restart"
    _attr_entity_registry_enabled_default = False
    _warning = RESTART_WARNING

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "restart")

    @property
    def extra_state_attributes(self) -> dict[str, bool | str]:
        """Show whether the button is armed, and what pressing it does."""
        return {**super().extra_state_attributes, "description": RESTART_DESCRIPTION}

    async def _act(self) -> None:
        await self._call(self._client.async_restart())


class KramerFactoryResetButton(DoublePressButton):
    """Erases the presets and restores the default routes and EDIDs. Disabled until switched on; needs two presses."""

    _attr_name = "Factory reset (erases presets and EDIDs)"
    _attr_icon = "mdi:restore-alert"
    _attr_entity_registry_enabled_default = False
    _warning = FACTORY_RESET_WARNING

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "factory_reset")

    @property
    def extra_state_attributes(self) -> dict[str, bool | str]:
        """Show whether the button is armed, and what pressing it does."""
        return {**super().extra_state_attributes, "description": FACTORY_RESET_DESCRIPTION}

    async def _act(self) -> None:
        await self._call(self._client.async_factory_reset())


def build_buttons(entry: KramerConfigEntry) -> list[KramerEntity]:
    """Return the buttons of a Protocol 3000 matrix."""
    return [
        KramerIdentifyButton(entry),
        KramerReadEdidsButton(entry),
        KramerRestartButton(entry),
        KramerFactoryResetButton(entry),
    ]
