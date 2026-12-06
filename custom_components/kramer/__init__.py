"""The Kramer matrix switcher integration."""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from typing import Any

import voluptuous as vol
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .address import blocking_entry
from .card import async_register_card
from .const import (
    CONF_AUDIO_INPUT_NAMES,
    CONF_AUDIO_OUTPUT_NAMES,
    CONF_CUSTOM_REFRESH,
    CONF_ADDRESS_SWITCH,
    CONF_DIP8,
    CONF_EDID_ALL_MINUTES,
    CONF_EDID_BLANK_SECONDS,
    CONF_FORCE_LOCK,
    CONF_HOST,
    CONF_INPUT_NAMES,
    CONF_INPUTS,
    CONF_MACHINE,
    CONF_MODES,
    CONF_OUTPUT_NAMES,
    CONF_OUTPUTS,
    CONF_PORT,
    CONF_PRESET_DESCRIPTIONS,
    CONF_PRESET_READ_MINUTES,
    CONF_READ_PRESETS,
    CONF_REFRESH_SECONDS,
    DEFAULT_3000_PORT,
    DEFAULT_EDID_ALL_MINUTES,
    DEFAULT_EDID_BLANK_SECONDS,
    DEFAULT_MACHINE,
    DEFAULT_PORT,
    DEFAULT_PRESET_READ_MINUTES,
    DEFAULT_REFRESH,
    DEFAULT_VP729_PORT,
    DOMAIN,
    MAX_PRESET_READ_MINUTES,
    MAX_REFRESH,
    MIN_PRESET_READ_MINUTES,
    MIN_REFRESH,
)
from .entity import KramerConfigEntry, KramerData, Sg6005Data, Sp11dData, Vp436Data, Vp729Data
from .models import (
    MODELS,
    PROTOCOL_2BYTE,
    PROTOCOL_3000,
    DIP8_ON,
    dip8_address,
    is_sg6005,
    is_sp11d,
    is_vp436,
    is_vp729,
    resolve_audio_levels,
    resolve_flash_busy,
    resolve_model_key,
    resolve_model_name,
    resolve_preset_slots,
    resolve_protocol,
    resolve_retry_error,
    resolve_supports_lock,
    resolve_supports_off,
)
from .presets import parse_descriptions
from .protocol import KramerClient
from .protocol3000 import Kramer3000Client
from .sg6005_protocol import Sg6005Client
from .services import async_register_services
from .sp11d_protocol import Sp11dClient
from .twobyte import KramerTwoByteClient, TwoByteSpec
from .vp436_protocol import Vp436Client
from .vp729_protocol import Vp729Client

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA: vol.Schema = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

P3000_PLATFORMS = [*PLATFORMS, Platform.BUTTON]

VP729_PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

SP11D_PLATFORMS = VP729_PLATFORMS
VP436_PLATFORMS = VP729_PLATFORMS
SG6005_PLATFORMS = VP729_PLATFORMS

REFRESH_KEYS = (
    CONF_CUSTOM_REFRESH,
    CONF_REFRESH_SECONDS,
    CONF_READ_PRESETS,
    CONF_PRESET_READ_MINUTES,
    CONF_EDID_BLANK_SECONDS,
    CONF_EDID_ALL_MINUTES,
)


def refresh_settings(options: Mapping[str, Any]) -> tuple[bool, int]:
    """Return (custom refresh on, seconds) from saved options, kept within the allowed range."""
    try:
        seconds = int(options.get(CONF_REFRESH_SECONDS, DEFAULT_REFRESH))
    except (TypeError, ValueError):
        seconds = DEFAULT_REFRESH
    return bool(options.get(CONF_CUSTOM_REFRESH, False)), max(MIN_REFRESH, min(MAX_REFRESH, seconds))


def preset_reading_settings(options: Mapping[str, Any]) -> tuple[bool, int]:
    """Return (read preset contents on, minutes between reads) from saved options, kept within the allowed range."""
    try:
        minutes = int(options.get(CONF_PRESET_READ_MINUTES, DEFAULT_PRESET_READ_MINUTES))
    except (TypeError, ValueError):
        minutes = DEFAULT_PRESET_READ_MINUTES
    return bool(options.get(CONF_READ_PRESETS, False)), max(MIN_PRESET_READ_MINUTES, min(MAX_PRESET_READ_MINUTES, minutes))


def effective_refresh(custom: bool, seconds: int) -> int:
    """Return the interval in use: the default unless custom refresh is on."""
    return seconds if custom else DEFAULT_REFRESH


def default_input_names(count: int, suffix: str = "") -> list[str]:
    """Return Input 001, Input 002 ... (with a suffix such as " Video" if given)."""
    return [f"Input {i:03d}{suffix}" for i in range(1, count + 1)]


def default_output_names(count: int, suffix: str = "") -> list[str]:
    """Return Output 001, Output 002 ... with an optional suffix such as " Video"."""
    return [f"Output {i:03d}{suffix}" for i in range(1, count + 1)]


def effective_names(
    saved: list[str] | None,
    defaults: list[str],
    legacy: Sequence[Collection[str]] | None = None,
) -> list[str]:
    """Use saved names where customised; defaults for blanks and old-style defaults."""
    saved = saved or []
    names = []
    for i, default in enumerate(defaults):
        name = saved[i] if i < len(saved) else ""
        if not name or (legacy and name in legacy[i]):
            name = default
        names.append(name)
    return names


def legacy_input_names(count: int) -> list[set[str]]:
    """Return the earlier default names for each input: 01, then Input 01."""
    return [{f"{i:02d}", f"Input {i:02d}", f"Input {i:03d}"} for i in range(1, count + 1)]


def legacy_output_names(count: int) -> list[set[str]]:
    """Return the earlier default names for each output: Output 01, then Output 001."""
    return [{f"Output {i:02d}", f"Output {i:03d}"} for i in range(1, count + 1)]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions and the dashboard card (once, for all units)."""
    async_register_services(hass)
    await async_register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KramerConfigEntry) -> bool:
    """Set up a unit from a config entry."""
    data = entry.data
    if (holder := blocking_entry(hass, entry)) is not None:
        # Two enabled devices cannot share an IP address and port, so this one waits (and retries) without connecting.
        raise ConfigEntryNotReady(
            f'Another enabled Kramer device ("{holder.title}") is configured to use the same IP/port as this device, '
            "which prevents this device from connecting. Devices cannot share an IP/port while both are enabled. "
            "Either reconfigure one to use a unique IP/port, or disable one of them in Home Assistant."
        )
    if is_vp729(data):
        return await _setup_vp729(hass, entry)
    if is_sp11d(data):
        return await _setup_sp11d(hass, entry)
    if is_vp436(data):
        return await _setup_vp436(hass, entry)
    if is_sg6005(data):
        return await _setup_sg6005(hass, entry)
    try:
        inputs = int(data[CONF_INPUTS])
        outputs = int(data[CONF_OUTPUTS])
    except (KeyError, TypeError, ValueError) as err:
        raise ConfigEntryError(
            "This entry was created by an older version. Use the three-dot menu "
            "and choose Reconfigure to pick your model."
        ) from err

    custom_refresh, refresh_seconds = refresh_settings(entry.options)
    preset_slots = resolve_preset_slots(data)
    breakaway = bool(data.get(CONF_MODES, True))
    protocol = resolve_protocol(data)
    levels = resolve_audio_levels(data)
    if protocol == PROTOCOL_2BYTE:
        model = MODELS[resolve_model_key(data.get("model"))]
        client: KramerClient = KramerTwoByteClient(
            data[CONF_HOST],
            int(data.get(CONF_PORT, DEFAULT_PORT)),
            int(data.get(CONF_MACHINE, DEFAULT_MACHINE)),
            TwoByteSpec(
                model.reply_id,
                inputs,
                outputs,
                model.has_all,
                model.supports_off,
                bool(model.audio_levels),
                model.off_command_base,
                model.off_all_command,
                model.off_status_base,
            ),
            audio_levels=levels,
            refresh_interval=effective_refresh(custom_refresh, refresh_seconds),
        )
    elif protocol == PROTOCOL_3000:
        client = Kramer3000Client(
            data[CONF_HOST],
            int(data.get(CONF_PORT, DEFAULT_3000_PORT)),
            inputs,
            outputs,
            preset_slots=preset_slots,
            refresh_interval=effective_refresh(custom_refresh, refresh_seconds),
            supports_lock=resolve_supports_lock(data),
            edid_blank_seconds=float(entry.options.get(CONF_EDID_BLANK_SECONDS, DEFAULT_EDID_BLANK_SECONDS)),
            edid_all_minutes=float(entry.options.get(CONF_EDID_ALL_MINUTES, DEFAULT_EDID_ALL_MINUTES)),
        )
    else:
        client = KramerClient(
            data[CONF_HOST],
            int(data.get(CONF_PORT, DEFAULT_PORT)),
            int(data.get(CONF_MACHINE, DEFAULT_MACHINE)),
            inputs,
            outputs,
            supports_modes=bool(data.get(CONF_MODES, True)),
            preset_slots=preset_slots,
            refresh_interval=effective_refresh(custom_refresh, refresh_seconds),
            supports_lock=resolve_supports_lock(data),
            audio_levels=levels,
            retry_error=resolve_retry_error(data),
            flash_busy=resolve_flash_busy(data),
        )
    read_presets, preset_read_minutes = preset_reading_settings(entry.options)
    client.set_preset_reading(read_presets, preset_read_minutes)
    output_names = effective_names(
        entry.options.get(CONF_OUTPUT_NAMES),
        default_output_names(outputs, " Video" if breakaway else ""),
        legacy_output_names(outputs),
    )
    entry.runtime_data = KramerData(
        client=client,
        model_name=resolve_model_name(data),
        input_names=effective_names(
            entry.options.get(CONF_INPUT_NAMES),
            default_input_names(inputs, " Video" if breakaway else ""),
            legacy_input_names(inputs),
        ),
        audio_input_names=(
            effective_names(entry.options.get(CONF_AUDIO_INPUT_NAMES), default_input_names(inputs, " Audio"))
            if breakaway
            else []
        ),
        output_names=output_names,
        audio_output_names=(
            effective_names(
                entry.options.get(CONF_AUDIO_OUTPUT_NAMES),
                default_output_names(outputs, " Audio"),
                legacy_output_names(outputs),
            )
            if breakaway
            else []
        ),
        supports_modes=bool(data.get(CONF_MODES, True)),
        supports_off=resolve_supports_off(data),
        supports_lock=resolve_supports_lock(data),
        preset_slots=preset_slots,
        preset_descriptions=parse_descriptions(entry.options.get(CONF_PRESET_DESCRIPTIONS), preset_slots),
        custom_refresh=custom_refresh,
        refresh_seconds=refresh_seconds,
        applied_options=_without_refresh(entry.options),
        protocol=protocol,
        audio_levels=levels,
        read_presets=read_presets,
        preset_read_minutes=preset_read_minutes,
    )

    await client.async_start()
    # Entities start unavailable and fill in when the unit answers, so a unit
    # that is off at start-up never blocks Home Assistant.
    if not await client.async_wait_ready(10):
        _LOGGER.warning("Kramer unit at %s is not answering yet; will keep trying", data[CONF_HOST])

    await hass.config_entries.async_forward_entry_setups(entry, P3000_PLATFORMS if protocol == PROTOCOL_3000 else PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _setup_vp729(hass: HomeAssistant, entry: KramerConfigEntry) -> bool:
    """Set up a VP-729 presentation scaler/switcher."""
    data = entry.data
    custom_refresh, refresh_seconds = refresh_settings(entry.options)
    client = Vp729Client(
        data[CONF_HOST],
        int(data.get(CONF_PORT, DEFAULT_VP729_PORT)),
        refresh_interval=effective_refresh(custom_refresh, refresh_seconds),
    )
    entry.runtime_data = Vp729Data(
        client=client,
        model_name=resolve_model_name(data),
        custom_refresh=custom_refresh,
        refresh_seconds=refresh_seconds,
        applied_options=_without_refresh(entry.options),
    )
    await client.async_start()
    # The first read of a unit takes a few seconds, so wait a little longer than for a matrix.
    if not await client.async_wait_ready(20):
        _LOGGER.warning("VP-729 at %s is not answering yet; will keep trying", data[CONF_HOST])

    await hass.config_entries.async_forward_entry_setups(entry, VP729_PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _setup_sp11d(hass: HomeAssistant, entry: KramerConfigEntry) -> bool:
    """Set up an SP-11D digital video processor."""
    data = entry.data
    custom_refresh, refresh_seconds = refresh_settings(entry.options)
    client = Sp11dClient(
        data[CONF_HOST],
        int(data.get(CONF_PORT, DEFAULT_PORT)),
        dip8_address(data.get(CONF_DIP8)),
        refresh_interval=effective_refresh(custom_refresh, refresh_seconds),
        force_lock=bool(data.get(CONF_FORCE_LOCK, False)),
    )
    entry.runtime_data = Sp11dData(
        client=client,
        model_name=resolve_model_name(data),
        custom_refresh=custom_refresh,
        refresh_seconds=refresh_seconds,
        applied_options=_without_refresh(entry.options),
    )
    await client.async_start()
    # Entities start unavailable and fill in when the unit answers, so a unit that is off never blocks start-up.
    if not await client.async_wait_ready(10):
        _LOGGER.warning("SP-11D at %s is not answering yet; will keep trying", data[CONF_HOST])

    await hass.config_entries.async_forward_entry_setups(entry, SP11D_PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _setup_vp436(hass: HomeAssistant, entry: KramerConfigEntry) -> bool:
    """Set up a VP-436 / VP-437XL presentation switcher/scaler."""
    data = entry.data
    custom_refresh, refresh_seconds = refresh_settings(entry.options)
    client = Vp436Client(
        data[CONF_HOST],
        int(data.get(CONF_PORT, DEFAULT_PORT)),
        refresh_interval=effective_refresh(custom_refresh, refresh_seconds),
    )
    entry.runtime_data = Vp436Data(
        client=client,
        model_name=resolve_model_name(data),
        custom_refresh=custom_refresh,
        refresh_seconds=refresh_seconds,
        applied_options=_without_refresh(entry.options),
    )
    await client.async_start()
    # Entities start unavailable and fill in when the device answers, so a device that is off never blocks start-up.
    # The first read takes a few seconds (every setting is read one at a time).
    if not await client.async_wait_ready(20):
        _LOGGER.warning("VP-436/437XL at %s is not answering yet; will keep trying", data[CONF_HOST])

    await hass.config_entries.async_forward_entry_setups(entry, VP436_PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _setup_sg6005(hass: HomeAssistant, entry: KramerConfigEntry) -> bool:
    """Set up an SG-6005 black burst / colour bar / sync generator."""
    data = entry.data
    custom_refresh, refresh_seconds = refresh_settings(entry.options)
    client = Sg6005Client(
        data[CONF_HOST],
        int(data.get(CONF_PORT, DEFAULT_PORT)),
        1 if data.get(CONF_ADDRESS_SWITCH) == DIP8_ON else 0,
        refresh_interval=effective_refresh(custom_refresh, refresh_seconds),
    )
    entry.runtime_data = Sg6005Data(
        client=client,
        model_name=resolve_model_name(data),
        custom_refresh=custom_refresh,
        refresh_seconds=refresh_seconds,
        applied_options=_without_refresh(entry.options),
    )
    await client.async_start()
    # Entities start unavailable and fill in when the device answers, so a device that is off never blocks start-up.
    if not await client.async_wait_ready(10):
        _LOGGER.warning("SG-6005 at %s is not answering yet; will keep trying", data[CONF_HOST])

    await hass.config_entries.async_forward_entry_setups(entry, SG6005_PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


def _without_refresh(options: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in options.items() if k not in REFRESH_KEYS}


async def _reload(hass: HomeAssistant, entry: KramerConfigEntry) -> None:
    """Reload after options or reconfiguration change (not for refresh-interval changes alone)."""
    if _without_refresh(entry.options) == entry.runtime_data.applied_options:
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: KramerConfigEntry) -> bool:
    """Unload an entry."""
    other = is_vp729(entry.data) or is_sp11d(entry.data) or is_vp436(entry.data) or is_sg6005(entry.data)
    platforms = VP729_PLATFORMS if other else P3000_PLATFORMS if resolve_protocol(entry.data) == PROTOCOL_3000 else PLATFORMS
    unloaded = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unloaded:
        await entry.runtime_data.client.async_stop()
    return unloaded
