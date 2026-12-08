"""Entities for the Kramer SG-6005 black burst / colour bar / sync generator."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import MATCH_ALL, EntityCategory
from homeassistant.core import callback

from .const import TYPE_SIGNAL_GENERATOR
from .entity import DoublePressButton, KramerConfigEntry, KramerEntity
from .sg6005_defs import (
    BAR_FACTORY,
    BAR_PATTERNS,
    DELAYS,
    NTSC,
    PAL,
    Delay,
    display_range,
    normal_display,
    step_of,
)
from .sg6005_protocol import MATTE_VALUES

STATUS_SCHEMA_VERSION = 1
RESET_WARNING = (
    "This will restore every setting on the device to its factory default. This cannot be undone. Are you sure?"
)

# "(default=...)" is what the device holds after a factory reset. SCH is shown without it in its name, because
# its normal value is -180° for PAL with genlock on and 0° otherwise (the "normal" attribute carries the right one).
_NORMAL_IN_NAME = {
    "h_black_burst": "0 µs",
    "v_black_burst": "0 lines",
    "h_sync": "0 µs",
    "v_sync": "0 lines",
}
_MATTE_NAMES = {"matte_y": "Matte Y", "matte_ry": "Matte R-Y", "matte_by": "Matte B-Y"}


def _name(delay: Delay) -> str:
    return f"{delay.name} (default={_NORMAL_IN_NAME[delay.key]})" if delay.key in _NORMAL_IN_NAME else delay.name


class Sg6005Select(KramerEntity, SelectEntity):
    """The video standard."""

    _attr_name = "Video standard"
    _attr_icon = "mdi:television-classic"
    _attr_options = [PAL, NTSC]

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "video_standard")

    @property
    def available(self) -> bool:
        """Available once the device has said which standard it is in."""
        return self._client.available and self._client.standard is not None

    @property
    def current_option(self) -> str | None:
        """Return PAL or NTSC."""
        return self._client.standard

    async def async_select_option(self, option: str) -> None:
        """Change the standard (the delays shown change with it)."""
        await self._call(self._client.async_set_standard(option))


class Sg6005BarSelect(KramerEntity, SelectEntity):
    """The colour bar pattern."""

    _attr_name = f"Colour bar (default={BAR_PATTERNS[BAR_FACTORY]})"
    _attr_icon = "mdi:palette"
    _attr_options = list(BAR_PATTERNS.values())

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "colour_bar")
        self._by_name = {name: number for number, name in BAR_PATTERNS.items()}

    @property
    def available(self) -> bool:
        """Available once the device has given the pattern."""
        return self._client.available and self._client.bar is not None

    @property
    def current_option(self) -> str | None:
        """Return the pattern's name, or None if the device holds a number that is not a pattern."""
        return BAR_PATTERNS.get(self._client.bar) if self._client.bar is not None else None

    async def async_select_option(self, option: str) -> None:
        """Choose a pattern."""
        await self._call(self._client.async_set_bar(self._by_name[option]))


class Sg6005GenlockSwitch(KramerEntity, SwitchEntity):
    """Genlock on or off.

    Whether a reference signal is actually present cannot be read: only the front-panel light shows it.
    """

    _attr_name = "Genlock"
    _attr_icon = "mdi:sync"

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "genlock")

    @property
    def available(self) -> bool:
        """Available once the device has reported genlock."""
        return self._client.available and self._client.genlock is not None

    @property
    def is_on(self) -> bool | None:
        """Return whether genlock is switched on."""
        return self._client.genlock

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn genlock on."""
        await self._call(self._client.async_set_genlock(True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn genlock off."""
        await self._call(self._client.async_set_genlock(False))


class Sg6005DelayNumber(KramerEntity, NumberEntity):
    """A delay or phase, in the units the device's own display uses."""

    _attr_mode = NumberMode.BOX

    def __init__(self, entry: KramerConfigEntry, delay: Delay) -> None:
        """Initialise."""
        super().__init__(entry, delay.key)
        self._delay = delay
        self._attr_name = _name(delay)
        self._attr_icon = delay.icon
        self._attr_native_unit_of_measurement = delay.unit
        self._attr_native_step = step_of(delay)

    @property
    def available(self) -> bool:
        """Available once the device has given a value for this setting."""
        return self._client.delay_available(self._delay.key)

    def _range(self) -> tuple[float, float]:
        standard = self._client.standard or PAL
        return display_range(self._delay, standard, self._client.under_genlock(self._delay))

    @property
    def native_min_value(self) -> float:
        """Return the lowest value the device can hold (it depends on the standard)."""
        return self._range()[0]

    @property
    def native_max_value(self) -> float:
        """Return the highest value the device can hold."""
        return self._range()[1]

    @property
    def native_value(self) -> float | None:
        """Return the value as the device's display shows it."""
        return self._client.display(self._delay)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what the device holds after a factory reset (for SCH it depends on the standard and genlock)."""
        if self._client.standard is None:
            return {}
        return {"normal": normal_display(self._delay, self._client.standard, self._client.under_genlock(self._delay))}

    async def async_set_native_value(self, value: float) -> None:
        """Send the value to the device."""
        await self._call(self._client.async_set_delay(self._delay, float(value)))


class Sg6005MatteNumber(KramerEntity, NumberEntity):
    """One component of the colour matte (raw 0 to 255, as on the device's front panel)."""

    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = 255
    _attr_native_step = 1
    _attr_icon = "mdi:palette-swatch"

    def __init__(self, entry: KramerConfigEntry, key: str) -> None:
        """Initialise."""
        super().__init__(entry, key)
        self._key = key
        self._attr_name = _MATTE_NAMES[key]

    @property
    def available(self) -> bool:
        """Available once the device has given the value."""
        return self._client.available and self._key in self._client.matte

    @property
    def native_value(self) -> float | None:
        """Return the value the device holds."""
        return self._client.matte.get(self._key)

    async def async_set_native_value(self, value: float) -> None:
        """Send the value to the device."""
        await self._call(self._client.async_set_matte(self._key, int(value)))


class Sg6005StepButton(KramerEntity, ButtonEntity):
    """Moves a delay or phase by one step on the display, like the + and - buttons on the front panel."""

    def __init__(self, entry: KramerConfigEntry, delay: Delay, direction: int) -> None:
        """Initialise."""
        super().__init__(entry, f"{delay.key}_{'up' if direction > 0 else 'down'}")
        self._delay = delay
        self._direction = direction
        self._attr_name = f"{delay.name} {'+' if direction > 0 else '-'}1 step"
        self._attr_icon = "mdi:plus-box" if direction > 0 else "mdi:minus-box"

    @property
    def available(self) -> bool:
        """Needs the present value."""
        return self._client.delay_available(self._delay.key)

    async def async_press(self) -> None:
        """Move one step, unless already at the end of the range."""
        await self._call(self._client.async_step_delay(self._delay, self._direction))


class Sg6005ResetButton(DoublePressButton):
    """Restores every setting to its factory default. Disabled until switched on."""

    _attr_name = "Double press to reset all defaults"
    _attr_icon = "mdi:restore-alert"
    _attr_entity_registry_enabled_default = False
    _warning = RESET_WARNING

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "reset_defaults")

    async def _act(self) -> None:
        await self._call(self._client.async_reset_defaults())


class Sg6005FirmwareSensor(KramerEntity, SensorEntity):
    """The software version the device reports (read once per connection)."""

    _attr_name = "Firmware version"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "firmware")

    @property
    def available(self) -> bool:
        """Available once the device has answered."""
        return self._client.available and self._client.firmware is not None

    @property
    def native_value(self) -> str | None:
        """Return for example 1.3."""
        return self._client.firmware


class Sg6005StatusSensor(KramerEntity, SensorEntity):
    """Online or offline, with a picture of the device's settings for dashboards and automations.

    Contract (schema_version 1): attributes are only ever added, never renamed,
    removed or changed in type. Attributes are not recorded in history.
    """

    _attr_translation_key = "status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, entry: KramerConfigEntry) -> None:
        """Initialise."""
        super().__init__(entry, "status")
        self._title = entry.title
        self._timer: Any = None

    async def async_added_to_hass(self) -> None:
        """Subscribe to changes, combining bursts into one update."""
        self.async_on_remove(self._client.add_listener(self._schedule_write))
        self.async_on_remove(self._cancel_timer)

    @callback
    def _schedule_write(self) -> None:
        if self._timer is None:
            self._timer = self.hass.loop.call_later(0.2, self._flush)

    @callback
    def _flush(self) -> None:
        self._timer = None
        self.async_write_ha_state()

    @callback
    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    @property
    def available(self) -> bool:
        """Stay available while the device is off."""
        return True

    @property
    def native_value(self) -> str:
        """Return online while the device answers, otherwise offline."""
        return "online" if self._client.available else "offline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the settings in the device's own display units."""
        client = self._client
        settings: dict[str, Any] = {}
        if client.available:
            for delay in DELAYS:
                value = client.display(delay)
                if value is not None:
                    settings[delay.key] = value
            if client.bar is not None:
                settings["colour_bar"] = BAR_PATTERNS.get(client.bar, client.bar)
            for key in MATTE_VALUES:
                if key in client.matte:
                    settings[key] = client.matte[key]
        return {
            "schema_version": STATUS_SCHEMA_VERSION,
            "type": TYPE_SIGNAL_GENERATOR,
            "name": self._title,
            "model": self._data.model_name,
            "protocol": self._data.protocol,
            "standard": client.standard if client.available else None,
            "genlock": client.genlock if client.available else None,
            "firmware": client.firmware,
            "settings": settings,
            "last_error": {
                "message": client.last_error,
                "time": client.last_error_time.isoformat() if client.last_error_time else None,
            },
        }


def build(entry: KramerConfigEntry, kind: str) -> list[KramerEntity]:
    """Return the entities of one kind: select, switch, number, button or sensor."""
    if kind == "select":
        return [Sg6005Select(entry), Sg6005BarSelect(entry)]
    if kind == "switch":
        return [Sg6005GenlockSwitch(entry)]
    if kind == "number":
        return [*(Sg6005DelayNumber(entry, d) for d in DELAYS), *(Sg6005MatteNumber(entry, k) for k in MATTE_VALUES)]
    if kind == "button":
        entities: list[KramerEntity] = [Sg6005StepButton(entry, d, change) for d in DELAYS for change in (1, -1)]
        entities.append(Sg6005ResetButton(entry))
        return entities
    return [Sg6005StatusSensor(entry), Sg6005FirmwareSensor(entry)]
