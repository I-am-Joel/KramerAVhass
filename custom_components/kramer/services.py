"""Actions (services) for the Kramer integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from . import edid_actions
from .const import DOMAIN, SOURCE_OFF
from .entity import KramerConfigEntry, KramerData, Sp11dData, Vp729Data, base_output_name
from .p3000_entity import RESTART_EFFECT, is_3000
from .presets import resolve_slot
from .protocol import MODE_AFV, MODE_BREAKAWAY, KramerError
from .sp11d_defs import PRESET_COUNT
from .vp729_defs import PROFILE_COUNT, PROFILE_SAVE_FN, PROFILE_SAVE_SETTLE_SECONDS, PROFILE_SAVE_TIMEOUT

SERVICE_SET_ROUTE = "set_route"
SERVICE_STORE_PRESET = "store_preset"
SERVICE_RECALL_PRESET = "recall_preset"
SERVICE_SET_ROUTING_MODE = "set_routing_mode"
SERVICE_SET_AUDIO_LEVEL = "set_audio_level"
SERVICE_STORE_SP11D_PRESET = "store_sp11d_preset"
SERVICE_SAVE_VP729_PROFILE = "save_vp729_profile"
SERVICE_RESTART_DEVICE = "restart_device"

ATTR_INPUT = "input"
ATTR_OUTPUTS = "outputs"
ATTR_LAYER = "layer"
ATTR_SLOT = "preset"
ATTR_AUDIO_ONLY = "audio_only"
ATTR_CONFIRM_OVERWRITE = "confirm_overwrite"
ATTR_CONFIRM = "confirm"
ATTR_PROFILE = "profile"

ATTR_MODE = "mode"

SERVICE_SAVE_EDID_PROFILE = "save_edid_profile"
SERVICE_LOAD_EDID_PROFILE = "load_edid_profile"
SERVICE_DELETE_EDID_PROFILE = "delete_edid_profile"
SERVICE_BACKUP_EDID = "backup_edid_inputs"
SERVICE_RESTORE_EDID = "restore_edid_backup"
SERVICE_COPY_DISPLAY_EDID = "copy_display_edid"
SERVICE_RESET_EDID = "reset_input_edid"

ATTR_NAME = "name"
ATTR_OUTPUT = "output"
ATTR_TEXT = "text"
ATTR_FILE = "file"

ALL = "all"

_SET_ROUTE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_INPUT): cv.string,
        vol.Required(ATTR_OUTPUTS): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional(ATTR_LAYER, default="both"): vol.In(["both", "video", "audio"]),
    }
).extend(cv.TARGET_SERVICE_FIELDS)

_ROUTING_MODE_SCHEMA = vol.Schema(
    {vol.Required(ATTR_MODE): vol.In(["afv", "breakaway"])},
).extend(cv.TARGET_SERVICE_FIELDS)

_AUDIO_LEVEL_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_OUTPUTS): vol.All(cv.ensure_list, [cv.string]),
        vol.Required("level"): vol.Coerce(int),
    }
).extend(cv.TARGET_SERVICE_FIELDS)

_STORE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SLOT): cv.string,
        vol.Optional(ATTR_AUDIO_ONLY, default=False): cv.boolean,
        vol.Optional(ATTR_CONFIRM_OVERWRITE, default=False): cv.boolean,
    }
).extend(cv.TARGET_SERVICE_FIELDS)

_STORE_SP11D_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SLOT): vol.All(vol.Coerce(int), vol.Range(min=1, max=PRESET_COUNT)),
        vol.Optional(ATTR_CONFIRM_OVERWRITE, default=False): cv.boolean,
    }
).extend(cv.TARGET_SERVICE_FIELDS)

_SAVE_VP729_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PROFILE): vol.All(vol.Coerce(int), vol.Range(min=1, max=PROFILE_COUNT)),
        vol.Optional(ATTR_CONFIRM_OVERWRITE, default=False): cv.boolean,
    }
).extend(cv.TARGET_SERVICE_FIELDS)

_RESTART_SCHEMA = vol.Schema({vol.Optional(ATTR_CONFIRM, default=False): cv.boolean}).extend(cv.TARGET_SERVICE_FIELDS)

_RECALL_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SLOT): cv.string,
        vol.Optional(ATTR_AUDIO_ONLY, default=False): cv.boolean,
    }
).extend(cv.TARGET_SERVICE_FIELDS)

_PORT = vol.All(vol.Coerce(int), vol.Range(min=1, max=16))

_SAVE_EDID_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_NAME): cv.string,
        vol.Optional(ATTR_INPUT): _PORT,
        vol.Optional(ATTR_OUTPUT): _PORT,
        vol.Optional(ATTR_TEXT): cv.string,
        vol.Optional(ATTR_FILE): cv.string,
    }
).extend(cv.TARGET_SERVICE_FIELDS)

_LOAD_EDID_SCHEMA = vol.Schema({vol.Required(ATTR_NAME): cv.string, vol.Required(ATTR_INPUT): _PORT}).extend(
    cv.TARGET_SERVICE_FIELDS
)
_DELETE_EDID_SCHEMA = vol.Schema({vol.Required(ATTR_NAME): cv.string})
_NAME_ONLY_SCHEMA = vol.Schema({vol.Required(ATTR_NAME): cv.string}).extend(cv.TARGET_SERVICE_FIELDS)
_COPY_EDID_SCHEMA = vol.Schema({vol.Required(ATTR_OUTPUT): _PORT, vol.Required(ATTR_INPUT): _PORT}).extend(
    cv.TARGET_SERVICE_FIELDS
)
_RESET_EDID_SCHEMA = vol.Schema({vol.Required(ATTR_INPUT): _PORT}).extend(cv.TARGET_SERVICE_FIELDS)


def _target_entries(
    hass: HomeAssistant,
    call: ServiceCall,
    kind: type | None = None,
    missing: str = "is not a switcher, so it has no routes to set",
) -> list[KramerConfigEntry]:
    """Return the loaded Kramer entries named by the call's target (of one kind of device, if ``kind`` is given)."""
    device_ids: set[str] = set(cv.ensure_list(call.data.get("device_id") or []))
    ent_reg = er.async_get(hass)
    for entity_id in cv.ensure_list(call.data.get("entity_id") or []):
        entity = ent_reg.async_get(entity_id)
        if entity and entity.device_id:
            device_ids.add(entity.device_id)

    dev_reg = dr.async_get(hass)
    entries: list[KramerConfigEntry] = []
    for device_id in device_ids:
        device = dev_reg.async_get(device_id)
        if device is None:
            continue
        for entry_id in device.config_entries:
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != DOMAIN or entry in entries:
                continue
            if entry.state is not ConfigEntryState.LOADED:
                raise ServiceValidationError(f"{entry.title} is not loaded")
            if not isinstance(entry.runtime_data, kind or KramerData):
                raise ServiceValidationError(f"{entry.title} {missing}")
            entries.append(entry)
    if not entries:
        raise ServiceValidationError("Choose a Kramer switcher as the target of this action")
    return entries


def _resolve_input(data: KramerData, token: str) -> int:
    """Turn an input number or name into an input number (Off = 0)."""
    text = token.strip()
    if text.casefold() == SOURCE_OFF.casefold():
        if not data.supports_off:
            raise ServiceValidationError(f"{data.model_name} cannot disconnect an output")
        return 0
    if text.isdigit():
        number = int(text)
        if number == 0 and not data.supports_off:
            raise ServiceValidationError(f"{data.model_name} cannot disconnect an output")
        if 0 <= number <= len(data.input_names):
            return number
        raise ServiceValidationError(f"Input {number} does not exist (1 to {len(data.input_names)})")
    for names in (data.input_names, data.audio_input_names):
        for index, name in enumerate(names, start=1):
            if name.casefold() == text.casefold():
                return index
    raise ServiceValidationError(f'No input is named "{text}"')


def _resolve_outputs(data: KramerData, tokens: list[str]) -> list[int]:
    """Turn output numbers and names into output numbers (0 = all outputs)."""
    if any(t.strip().casefold() == ALL for t in tokens):
        return [0]
    outputs: list[int] = []
    for token in tokens:
        text = token.strip()
        number: int | None = None
        if text.isdigit():
            number = int(text)
            if not 1 <= number <= len(data.output_names):
                raise ServiceValidationError(f"Output {number} does not exist (1 to {len(data.output_names)})")
        else:
            for index, name in enumerate(data.output_names, start=1):
                names = {name, base_output_name(name)}
                if index <= len(data.audio_output_names):
                    names.add(data.audio_output_names[index - 1])
                if text.casefold() in {n.casefold() for n in names}:
                    number = index
                    break
        if number is None:
            raise ServiceValidationError(f'No output is named "{text}"')
        if number not in outputs:
            outputs.append(number)
    if not outputs:
        raise ServiceValidationError('Name at least one output, or use "all"')
    return outputs


def _resolve_preset_slot(data: KramerData, token: str) -> int:
    try:
        return resolve_slot(token, data.preset_descriptions, data.preset_slots)
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err


def _check_audio_only(data: KramerData, audio_only: bool) -> None:
    if audio_only and not data.supports_modes:
        raise ServiceValidationError(f"{data.model_name} has no separate audio presets")


async def _run(coro: Any) -> None:
    try:
        await coro
    except KramerError as err:
        raise HomeAssistantError(f"Kramer command failed: {err}") from err


async def _handle_set_route(hass: HomeAssistant, call: ServiceCall) -> None:
    """Route one input to one or more outputs."""
    for entry in _target_entries(hass, call):
        data = entry.runtime_data
        input_number = _resolve_input(data, call.data[ATTR_INPUT])
        outputs = _resolve_outputs(data, call.data[ATTR_OUTPUTS])
        layer = call.data[ATTR_LAYER]
        if layer == "audio":
            if not data.has_audio:
                raise ServiceValidationError(f"{data.model_name} has no separate audio")
            if data.client.mode == MODE_AFV:
                raise ServiceValidationError(
                    "Switch the mode to Breakaway first. In Audio follows video the unit moves audio "
                    "together with video, so audio cannot be changed on its own."
                )
        done: list[int] = []
        for output in outputs:
            try:
                if layer == "audio":
                    await data.client.async_set_audio_route(output, input_number)
                elif layer == "video":
                    await data.client.async_set_route(output, input_number)
                else:
                    await data.client.async_set_all_layers(output, input_number)
            except KramerError as err:
                if done:
                    raise HomeAssistantError(
                        f"Kramer command failed on output {output}: {err}. Already switched: {done}"
                    ) from err
                raise HomeAssistantError(f"Kramer command failed: {err}") from err
            done.append(output)


async def _handle_set_routing_mode(hass: HomeAssistant, call: ServiceCall) -> None:
    """Choose Audio follows video or Breakaway."""
    for entry in _target_entries(hass, call):
        data = entry.runtime_data
        if not data.supports_modes:
            raise ServiceValidationError(f"{data.model_name} has no routing modes")
        await _run(data.client.async_set_mode(MODE_AFV if call.data[ATTR_MODE] == "afv" else MODE_BREAKAWAY))


async def _handle_set_audio_level(hass: HomeAssistant, call: ServiceCall) -> None:
    """Set the audio level of one or more outputs (only the levels the model allows are accepted)."""
    for entry in _target_entries(hass, call):
        data = entry.runtime_data
        if not data.audio_levels:
            raise ServiceValidationError(f"{data.model_name} has no audio level setting")
        level = call.data["level"]
        if level not in data.audio_levels:
            allowed = ", ".join(str(value) for value in data.audio_levels)
            raise ServiceValidationError(f"{level} dB is not available on {data.model_name} (choose from {allowed})")
        outputs = _resolve_outputs(data, call.data[ATTR_OUTPUTS])
        if outputs == [0]:
            outputs = list(range(1, len(data.output_names) + 1))
        for output in outputs:
            await _run(data.client.async_set_level(output, level))


async def _handle_store_preset(hass: HomeAssistant, call: ServiceCall) -> None:
    """Store the present routing in a slot (refuses a filled slot unless confirmed)."""
    for entry in _target_entries(hass, call):
        data = entry.runtime_data
        slot = _resolve_preset_slot(data, call.data[ATTR_SLOT])
        audio_only = call.data[ATTR_AUDIO_ONLY]
        _check_audio_only(data, audio_only)
        try:
            filled = await data.client.async_preset_defined(slot)
        except KramerError as err:
            raise HomeAssistantError(f"Kramer command failed: {err}") from err
        if filled and not call.data[ATTR_CONFIRM_OVERWRITE]:
            raise ServiceValidationError(
                f"Preset {slot} already exists and storing would overwrite it. "
                f"Set {ATTR_CONFIRM_OVERWRITE} to true if that is what you want."
            )
        await _run(data.client.async_store_preset(slot, audio_only))


def _refuse(effect: str, option: str) -> ServiceValidationError:
    """Say nothing was changed, what the action would do, and which option confirms it."""
    return ServiceValidationError(f"Nothing was changed. This action will {effect}. Set {option} to go ahead.")


async def _handle_store_sp11d_preset(hass: HomeAssistant, call: ServiceCall) -> None:
    """Store the SP-11D's present settings in a preset (always overwrites, so it must be confirmed)."""
    entries = _target_entries(hass, call, Sp11dData, "is not an SP-11D, so it has no presets to store")
    preset = call.data[ATTR_SLOT]
    if not call.data[ATTR_CONFIRM_OVERWRITE]:
        raise _refuse(
            f"overwrite whatever is stored in preset {preset} with the device's current settings", "Confirm overwrite"
        )
    for entry in entries:
        await _run(entry.runtime_data.client.async_store(preset))


async def _handle_save_vp729_profile(hass: HomeAssistant, call: ServiceCall) -> None:
    """Store the VP-729's present settings in one of its profiles (always overwrites, so it must be confirmed)."""
    entries = _target_entries(hass, call, Vp729Data, "is not a VP-729, so it has no profiles to save")
    profile = call.data[ATTR_PROFILE]
    if not call.data[ATTR_CONFIRM_OVERWRITE]:
        raise _refuse(
            f"overwrite stored profile {profile} with the device's current settings", "Confirm overwrite"
        )
    for entry in entries:
        client = entry.runtime_data.client
        if client.busy or client.standby:
            raise ServiceValidationError(f"{entry.title} is busy or in standby, so it cannot save a profile now")
        await _run(
            client.async_press(
                PROFILE_SAVE_FN,
                profile - 1,
                settle=PROFILE_SAVE_SETTLE_SECONDS,
                timeout=PROFILE_SAVE_TIMEOUT,
                busy=True,
            )
        )


async def _handle_restart_device(hass: HomeAssistant, call: ServiceCall) -> None:
    """Restart a Protocol 3000 matrix (routes, presets, the front panel lock and EDIDs are kept)."""
    entries = _target_entries(hass, call)
    for entry in entries:
        if not is_3000(entry.runtime_data):
            raise ServiceValidationError(f"{entry.title} is not a Protocol 3000 matrix, so it cannot be restarted here")
    if not call.data[ATTR_CONFIRM]:
        raise _refuse(RESTART_EFFECT.removeprefix("Will ").rstrip("."), "Confirm")
    for entry in entries:
        await _run(entry.runtime_data.client.async_restart())


async def _handle_recall_preset(hass: HomeAssistant, call: ServiceCall) -> None:
    """Recall a stored setup."""
    for entry in _target_entries(hass, call):
        data = entry.runtime_data
        slot = _resolve_preset_slot(data, call.data[ATTR_SLOT])
        audio_only = call.data[ATTR_AUDIO_ONLY]
        _check_audio_only(data, audio_only)
        await _run(data.client.async_recall_preset(slot, audio_only))


def _edid_entries(hass: HomeAssistant, call: ServiceCall) -> list[KramerConfigEntry]:
    """Return the targeted Protocol 3000 switchers (EDID functions are not available on other models)."""
    entries = _target_entries(hass, call)
    for entry in entries:
        if not is_3000(entry.runtime_data):
            raise ServiceValidationError(f"{entry.title} does not support EDID functions")
    return entries


async def _handle_save_edid(hass: HomeAssistant, call: ServiceCall) -> None:
    """Save an EDID from an input, a display, pasted text or a file under a name."""
    given = [key for key in (ATTR_INPUT, ATTR_OUTPUT, ATTR_TEXT, ATTR_FILE) if call.data.get(key) not in (None, "")]
    if len(given) != 1:
        raise ServiceValidationError("Give exactly one of: input, output, text or file.")
    name = call.data[ATTR_NAME]
    if ATTR_TEXT in given:
        await edid_actions.save_profile_from_text(hass, name, call.data[ATTR_TEXT])
    elif ATTR_FILE in given:
        await edid_actions.save_profile_from_file(hass, name, call.data[ATTR_FILE])
    else:
        entries = _edid_entries(hass, call)
        if len(entries) != 1:
            raise ServiceValidationError("Choose one switcher to read the EDID from.")
        data = entries[0].runtime_data
        if ATTR_INPUT in given:
            await edid_actions.save_profile_from_input(hass, data, call.data[ATTR_INPUT], name)
        else:
            await edid_actions.save_profile_from_display(hass, data, call.data[ATTR_OUTPUT], name)


def async_register_services(hass: HomeAssistant) -> None:
    """Register the actions."""

    async def set_route(call: ServiceCall) -> None:
        await _handle_set_route(hass, call)

    async def set_routing_mode(call: ServiceCall) -> None:
        await _handle_set_routing_mode(hass, call)

    async def set_audio_level(call: ServiceCall) -> None:
        await _handle_set_audio_level(hass, call)

    async def store_preset(call: ServiceCall) -> None:
        await _handle_store_preset(hass, call)

    async def store_sp11d_preset(call: ServiceCall) -> None:
        await _handle_store_sp11d_preset(hass, call)

    async def save_vp729_profile(call: ServiceCall) -> None:
        await _handle_save_vp729_profile(hass, call)

    async def restart_device(call: ServiceCall) -> None:
        await _handle_restart_device(hass, call)

    async def recall_preset(call: ServiceCall) -> None:
        await _handle_recall_preset(hass, call)

    async def save_edid(call: ServiceCall) -> None:
        await _handle_save_edid(hass, call)

    async def load_edid(call: ServiceCall) -> None:
        for entry in _edid_entries(hass, call):
            await edid_actions.load_profile(hass, entry.runtime_data, call.data[ATTR_INPUT], call.data[ATTR_NAME])

    async def delete_edid(call: ServiceCall) -> None:
        await edid_actions.delete_profile(hass, call.data[ATTR_NAME])

    async def backup_edid(call: ServiceCall) -> None:
        entries = _edid_entries(hass, call)
        if len(entries) != 1:
            raise ServiceValidationError("Choose one switcher to back up.")
        await edid_actions.backup_inputs(hass, entries[0].runtime_data, call.data[ATTR_NAME])

    async def restore_edid(call: ServiceCall) -> None:
        for entry in _edid_entries(hass, call):
            await edid_actions.restore_backup(hass, entry.runtime_data, call.data[ATTR_NAME])

    async def copy_edid(call: ServiceCall) -> None:
        for entry in _edid_entries(hass, call):
            await edid_actions.copy_display(hass, entry.runtime_data, call.data[ATTR_OUTPUT], call.data[ATTR_INPUT])

    async def reset_edid(call: ServiceCall) -> None:
        for entry in _edid_entries(hass, call):
            await edid_actions.reset_to_default(hass, entry.runtime_data, call.data[ATTR_INPUT])

    hass.services.async_register(DOMAIN, SERVICE_SAVE_EDID_PROFILE, save_edid, schema=_SAVE_EDID_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_LOAD_EDID_PROFILE, load_edid, schema=_LOAD_EDID_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_DELETE_EDID_PROFILE, delete_edid, schema=_DELETE_EDID_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_BACKUP_EDID, backup_edid, schema=_NAME_ONLY_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_RESTORE_EDID, restore_edid, schema=_NAME_ONLY_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_COPY_DISPLAY_EDID, copy_edid, schema=_COPY_EDID_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_RESET_EDID, reset_edid, schema=_RESET_EDID_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SET_ROUTE, set_route, schema=_SET_ROUTE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SET_ROUTING_MODE, set_routing_mode, schema=_ROUTING_MODE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SET_AUDIO_LEVEL, set_audio_level, schema=_AUDIO_LEVEL_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_STORE_PRESET, store_preset, schema=_STORE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_RECALL_PRESET, recall_preset, schema=_RECALL_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_STORE_SP11D_PRESET, store_sp11d_preset, schema=_STORE_SP11D_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SAVE_VP729_PROFILE, save_vp729_profile, schema=_SAVE_VP729_SCHEMA
    )
    hass.services.async_register(DOMAIN, SERVICE_RESTART_DEVICE, restart_device, schema=_RESTART_SCHEMA)
