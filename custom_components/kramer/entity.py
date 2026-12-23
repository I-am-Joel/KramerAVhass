"""Shared pieces for Kramer entities."""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import datetime

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_call_later

from .const import (
    CONF_CUSTOM_REFRESH,
    CONF_PRESET_READ_MINUTES,
    CONF_READ_PRESETS,
    CONF_REFRESH_SECONDS,
    DEFAULT_REFRESH,
    DOMAIN,
    SOURCE_MIXED,
    SOURCE_OFF,
)
from .models import PROTOCOL_2000, PROTOCOL_ASCII, PROTOCOL_SG6005, PROTOCOL_SP11D, model_label
from .protocol import KramerClient, KramerError
from .sg6005_protocol import Sg6005Client
from .sp11d_protocol import Sp11dClient
from .vp436_protocol import Vp436Client
from .vp729_protocol import Vp729Client

GUARD_SECONDS = 10


class Guard:
    """The "Guarded" switch's state for one device: on for ``GUARD_SECONDS``, then off again.

    A guarded button (a reset, a restart, or the overwrite of a stored preset or profile) is only
    available while this is on, so one press then does the action and nothing is shown as an
    error. The guard also switches itself off as soon as a guarded action has been carried out.
    """

    def __init__(self) -> None:
        """Initialise (off)."""
        self.on = False
        self._cancel: CALLBACK_TYPE | None = None
        self._listeners: list[CALLBACK_TYPE] = []

    def add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call ``listener`` whenever the guard changes; return the function that stops this."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _changed(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _stop_timer(self) -> None:
        if self._cancel is not None:
            self._cancel()
            self._cancel = None

    def turn_on(self, hass: HomeAssistant) -> None:
        """Allow guarded actions for ``GUARD_SECONDS`` (switching on again restarts the time)."""
        self._stop_timer()
        self.on = True
        self._cancel = async_call_later(hass, GUARD_SECONDS, self._timed_out)
        self._changed()

    def turn_off(self) -> None:
        """Stop allowing guarded actions."""
        self._stop_timer()
        if self.on:
            self.on = False
            self._changed()

    @callback
    def _timed_out(self, _now: datetime) -> None:
        self._cancel = None
        self.turn_off()


@dataclass
class KramerData:
    """Everything the platforms need, stored on the config entry."""

    client: KramerClient
    model_name: str
    input_names: list[str]
    output_names: list[str]
    supports_modes: bool
    supports_off: bool = True
    supports_lock: bool = True
    preset_slots: int = 0
    preset_descriptions: dict[int, str] = field(default_factory=dict)
    audio_input_names: list[str] = field(default_factory=list)
    audio_output_names: list[str] = field(default_factory=list)
    custom_refresh: bool = False
    refresh_seconds: int = 60
    applied_options: dict = field(default_factory=dict)
    protocol: str = PROTOCOL_2000
    guard: Guard = field(default_factory=Guard)
    audio_levels: tuple[int, ...] = ()
    read_presets: bool = False
    preset_read_minutes: int = 5

    @property
    def breakaway(self) -> bool:
        """Return whether this model can route audio and video separately."""
        return self.supports_modes

    @property
    def has_audio(self) -> bool:
        """Return whether separate audio routing is available (the unit has not shown it lacks it)."""
        return self.supports_modes and self.client.audio_supported is not False


@dataclass
class Vp729Data:
    """Everything the platforms need for a VP-729, stored on the config entry.

    The refresh settings and the client's availability, listener and last-error
    members match KramerData, so the shared refresh-interval entities, the
    connection sensor and the diagnostic sensors work for both kinds of unit.
    """

    client: Vp729Client
    model_name: str
    custom_refresh: bool = False
    refresh_seconds: int = 60
    applied_options: dict = field(default_factory=dict)
    protocol: str = PROTOCOL_ASCII
    guard: Guard = field(default_factory=Guard)


@dataclass
class Sp11dData:
    """Everything the platforms need for an SP-11D, stored on the config entry.

    Like Vp729Data, it carries the refresh settings and a client with the same availability,
    listener and last-error members, so the shared entities work for every kind of device.
    """

    client: Sp11dClient
    model_name: str
    custom_refresh: bool = False
    refresh_seconds: int = 60
    applied_options: dict = field(default_factory=dict)
    protocol: str = PROTOCOL_SP11D
    guard: Guard = field(default_factory=Guard)


@dataclass
class Vp436Data:
    """Everything the platforms need for a VP-436/437XL, stored on the config entry (see Vp729Data)."""

    client: Vp436Client
    model_name: str
    custom_refresh: bool = False
    refresh_seconds: int = 60
    applied_options: dict = field(default_factory=dict)
    protocol: str = PROTOCOL_ASCII
    guard: Guard = field(default_factory=Guard)


@dataclass
class Sg6005Data:
    """Everything the platforms need for an SG-6005, stored on the config entry (see Vp729Data)."""

    client: Sg6005Client
    model_name: str
    custom_refresh: bool = False
    refresh_seconds: int = 60
    applied_options: dict = field(default_factory=dict)
    protocol: str = PROTOCOL_SG6005
    guard: Guard = field(default_factory=Guard)


type KramerConfigEntry = ConfigEntry[KramerData | Vp729Data | Sp11dData | Vp436Data | Sg6005Data]


def source_options(data: KramerData) -> list[str]:
    """Return the selectable sources: every input name plus Off."""
    if data.supports_off:
        return [*data.input_names, SOURCE_OFF]
    return list(data.input_names)


def audio_source_options(data: KramerData) -> list[str]:
    """Return the selectable audio sources: every audio input name plus Off."""
    if data.supports_off:
        return [*data.audio_input_names, SOURCE_OFF]
    return list(data.audio_input_names)


def audio_input_to_name(data: KramerData, number: int | None) -> str | None:
    """Convert an input number to its audio name (0 = Off)."""
    if number is None:
        return None
    if number == 0:
        return SOURCE_OFF
    if 1 <= number <= len(data.audio_input_names):
        return data.audio_input_names[number - 1]
    return None


def audio_name_to_input(data: KramerData, name: str) -> int:
    """Convert an audio source name to an input number (Off = 0)."""
    if name == SOURCE_OFF:
        return 0
    return data.audio_input_names.index(name) + 1


LINK_ICON = "mdi:link"
UNLINK_ICON = "mdi:link-off"


def link_icon(in_step: bool | None) -> str | None:
    """Return the chain icon for video and audio being in step (or not)."""
    if in_step is None:
        return None
    return LINK_ICON if in_step else UNLINK_ICON


def source_options_for_status(data: KramerData) -> list[str]:
    """Return the sources, plus Mixed only while the outputs differ (it is a status and cannot be chosen)."""
    options = source_options(data)
    if input_to_name(data, data.client.common_all) is None:
        options.append(SOURCE_MIXED)
    return options


def base_output_name(name: str) -> str:
    """Return an output's name without a trailing " Video", for things that cover both layers."""
    return name.removesuffix(" Video")


def input_to_name(data: KramerData, number: int | None) -> str | None:
    """Convert an input number to its name (0 = Off)."""
    if number is None:
        return None
    if number == 0:
        return SOURCE_OFF
    if 1 <= number <= len(data.input_names):
        return data.input_names[number - 1]
    return None


def name_to_input(data: KramerData, name: str) -> int:
    """Convert a source name to an input number (Off = 0)."""
    if name == SOURCE_OFF:
        return 0
    return data.input_names.index(name) + 1


class KramerEntity(Entity):
    """Base class: push-updated, one device per unit."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: KramerConfigEntry, key: str) -> None:
        """Initialise the entity."""
        self._data = entry.runtime_data
        self._client = entry.runtime_data.client
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer="Kramer",
            model=model_label(self._data.model_name, self._data.protocol),
            name=entry.title,
        )

    @property
    def available(self) -> bool:
        """Return whether the unit is answering."""
        return self._client.available

    async def async_added_to_hass(self) -> None:
        """Subscribe to state changes."""
        self.async_on_remove(self._client.add_listener(self.async_write_ha_state))

    async def _call(self, coro: Awaitable[None]) -> None:
        """Run a client command, turning failures into Home Assistant errors."""
        try:
            await coro
        except KramerError as err:
            raise HomeAssistantError(f"Kramer command failed: {err}") from err


def save_refresh(
    hass: HomeAssistant, entry: KramerConfigEntry, *, custom: bool | None = None, seconds: int | None = None
) -> None:
    """Remember the refresh settings in the entry's options and apply them to the running unit."""
    data = entry.runtime_data
    if custom is not None:
        data.custom_refresh = custom
    if seconds is not None:
        data.refresh_seconds = int(seconds)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, CONF_CUSTOM_REFRESH: data.custom_refresh, CONF_REFRESH_SECONDS: data.refresh_seconds},
    )
    data.client.set_refresh_interval(data.refresh_seconds if data.custom_refresh else DEFAULT_REFRESH)


def save_preset_reading(
    hass: HomeAssistant, entry: KramerConfigEntry, *, enabled: bool | None = None, minutes: int | None = None
) -> None:
    """Remember the preset-contents settings in the entry's options and apply them to the running device."""
    data = entry.runtime_data
    if enabled is not None:
        data.read_presets = enabled
    if minutes is not None:
        data.preset_read_minutes = int(minutes)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_READ_PRESETS: data.read_presets,
            CONF_PRESET_READ_MINUTES: data.preset_read_minutes,
        },
    )
    data.client.set_preset_reading(data.read_presets, data.preset_read_minutes)


class GuardedButton(KramerEntity, ButtonEntity):
    """A guarded button: it is available only while the device's "Guarded: 0. Unguard for 10 seconds?" switch is on.

    One press then carries the action out and switches the guard off again, so nothing is
    shown as an error, and an accidental press (or an automation that was never meant to) does
    nothing while the guard is off. ``effect`` says what pressing it does.
    """

    _effect = ""

    def __init__(self, entry: KramerConfigEntry, key: str) -> None:
        """Initialise."""
        super().__init__(entry, key)
        self._guard: Guard = self._data.guard

    @property
    def armed(self) -> bool:
        """Whether guarded actions are allowed at the moment."""
        return self._guard.on

    @property
    def available(self) -> bool:
        """Answering, and guarded actions are allowed."""
        return super().available and self._guard.on

    @property
    def extra_state_attributes(self) -> dict[str, bool | str]:
        """Show whether guarded actions are allowed, and what pressing the button does."""
        return {"armed": self.armed, "effect": self._effect}

    async def async_added_to_hass(self) -> None:
        """Follow the device and the guard."""
        await super().async_added_to_hass()
        self.async_on_remove(self._guard.add_listener(self.async_write_ha_state))

    async def _act(self) -> None:
        raise NotImplementedError

    async def async_press(self) -> None:
        """Carry the action out (the guard is checked here too, in case the press came from a script)."""
        if not self._guard.on:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="guard_off")
        self._guard.turn_off()
        await self._act()
