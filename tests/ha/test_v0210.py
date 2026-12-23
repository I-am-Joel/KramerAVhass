"""Tests for 0.21.0: the guard switch and guarded buttons, the new actions, and the new names."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.kramer import names
from custom_components.kramer.const import DOMAIN
from custom_components.kramer.sp11d_entity import Sp11dStoreButton

from ..sp11d_sim import Sp11dSim
from ..vp436_sim import Vp436Sim
from ..vp729_sim import Vp729Sim
from ..vs44hn_sim import Vs44hnSim
from .guard import guard_entity, guard_is_on, unguard
from .test_v0170 import sp_done, sp_ent, sp_setup
from .test_v0171 import vp_done, vp_ent, vp_setup
from .test_v0180 import eid as p3000_eid
from .test_v0180 import setup as p3000_setup
from .test_vp729 import entity_id as v729_eid
from .test_vp729 import setup as v729_setup


def test_short_trims_only_default_port_names() -> None:
    """Default Input and Output names become In and Out; a name the user set is never changed."""
    assert names.short("Input 001") == "In 001"
    assert names.short("Output 012 Video") == "Out 012 Video"
    assert names.short("Output 003 Audio") == "Out 003 Audio"
    assert names.short("Output Lounge") == "Output Lounge"
    assert names.short("Input 1 spare") == "Input 1 spare"
    assert names.short("Lounge Video") == "Lounge Video"


def test_tidy_keeps_the_default_suffix_and_unknown_names() -> None:
    """The (default=..) part stays, and a name with no entry is returned as it was."""
    assert names.tidy(names.VP729_NAMES, "Audio input volume (default=0)") == "Audio: in vol (default=0)"
    assert names.tidy(names.VP729_NAMES, "Mute") == "Mute"
    assert names.tidy(names.VP729_NAMES, "Input 3 source type (default=Video)", names.VP729_RULES) == (
        "In: 3 source type (default=Video)"
    )
    assert names.tidy(names.VP729_NAMES, "Advanced input mode HA", names.VP729_RULES) == "Advanced: in mode HA"
    assert names.tidy(names.VP729_NAMES, "Save profile 4", names.VP729_RULES) == "Guarded: save profile 4"


def test_guard_texts_exist() -> None:
    """The refusal text for a guarded press made from a script is in the translations."""
    text = json.loads((Path(__file__).parents[2] / "custom_components/kramer/translations/en.json").read_text())
    assert text["exceptions"]["guard_off"]["message"].startswith("Guarded actions are not switched on.")


async def test_the_guard_switch_times_out_and_follows_one_action(hass: HomeAssistant) -> None:
    """The guard turns itself off after 10 seconds, and after one guarded action."""
    sim = Sp11dSim()
    entry = await sp_setup(hass, sim)
    reg = er.async_get(hass).async_get(guard_entity(hass, entry))
    assert reg.original_name == "Guarded: 0. Unguard for 10 seconds?"
    assert reg.entity_category.value == "config"
    assert not guard_is_on(hass, entry)
    await unguard(hass, entry)
    assert guard_is_on(hass, entry)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert not guard_is_on(hass, entry)
    await unguard(hass, entry)
    store = sp_ent(hass, entry, "button", "store_preset_2")
    assert hass.states.get(store).state != "unavailable"
    await hass.services.async_call("button", "press", {"entity_id": store}, blocking=True)
    assert not guard_is_on(hass, entry)
    assert hass.states.get(store).state == "unavailable"
    await sp_done(hass, entry, sim)


async def test_a_guarded_press_from_a_script_is_refused_while_guarded(hass: HomeAssistant) -> None:
    """If a press reaches a guarded button while the guard is off, nothing is sent and the reason is given."""
    sim = Sp11dSim()
    entry = await sp_setup(hass, sim)
    button = Sp11dStoreButton(entry, 5)
    button.hass = hass
    with pytest.raises(ServiceValidationError) as err:
        await button.async_press()
    assert err.value.translation_key == "guard_off"
    assert sim.presets[4][5] == 0
    await sp_done(hass, entry, sim)


async def test_every_guarded_model_has_the_switch(hass: HomeAssistant) -> None:
    """The switch is on the models with guarded buttons: Protocol 3000, SP-11D, VP-436, VP-729 and SG-6005."""
    sim = Vp729Sim()
    entry = await v729_setup(hass, sim)
    assert guard_entity(hass, entry)
    assert hass.states.get(v729_eid(hass, entry, "button", "save_profile_3")).state == "unavailable"
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()
    sim = Vs44hnSim()
    entry = await p3000_setup(hass, sim)
    assert guard_entity(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_vp729_save_profile_is_guarded(hass: HomeAssistant) -> None:
    """Save profile does nothing while guarded; with the guard on, one press saves and the guard goes off."""
    sim = Vp729Sim()
    entry = await v729_setup(hass, sim)
    button = v729_eid(hass, entry, "button", "save_profile_3")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert "Y 0 72 2" not in sim.log
    await unguard(hass, entry)
    state = hass.states.get(button)
    assert state.name.endswith("Guarded: save profile 3")
    assert state.attributes["effect"] == (
        "Will overwrite stored profile 3 with the device's current settings. This cannot be undone."
    )
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert "Y 0 72 2" in sim.log
    assert not guard_is_on(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_vp729_save_profile_action(hass: HomeAssistant) -> None:
    """The action refuses without the confirm option, then saves."""
    sim = Vp729Sim()
    entry = await v729_setup(hass, sim)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id).id
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "save_vp729_profile", {"device_id": device, "profile": 3}, blocking=True)
    assert str(err.value) == (
        "Nothing was changed. This action will overwrite stored profile 3 with the device's current settings. "
        "Set Confirm overwrite to go ahead."
    )
    assert "Y 0 72 2" not in sim.log
    await hass.services.async_call(
        DOMAIN, "save_vp729_profile", {"device_id": device, "profile": 3, "confirm_overwrite": True}, blocking=True
    )
    assert "Y 0 72 2" in sim.log
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_sp11d_store_action(hass: HomeAssistant) -> None:
    """The action refuses without confirm_overwrite, then stores; it works with the guard off."""
    sim = Sp11dSim()
    entry = await sp_setup(hass, sim)
    sim.live[5] = 33
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id).id
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "store_sp11d_preset", {"device_id": device, "preset": 4}, blocking=True)
    assert str(err.value) == (
        "Nothing was changed. This action will overwrite whatever is stored in preset 4 with the device's current "
        "settings. Set Confirm overwrite to go ahead."
    )
    assert any(instruction == 35 for instruction, *_ in sim.log) is False
    await hass.services.async_call(
        DOMAIN, "store_sp11d_preset", {"device_id": device, "preset": 4, "confirm_overwrite": True}, blocking=True
    )
    assert any(instruction == 35 for instruction, *_ in sim.log)
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "store_sp11d_preset", {"device_id": device, "preset": 17, "confirm_overwrite": True}, blocking=True
        )
    await sp_done(hass, entry, sim)


async def test_restart_action(hass: HomeAssistant) -> None:
    """The restart action refuses without confirm, then restarts; other models are refused."""
    sim = Vs44hnSim()
    entry = await p3000_setup(hass, sim)
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id).id
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "restart_device", {"device_id": device}, blocking=True)
    assert str(err.value) == (
        "Nothing was changed. This action will restart the device. Routes, presets, the front panel lock and EDIDs "
        "are kept, and the connection drops for a few seconds. Set Confirm to go ahead."
    )
    assert "#RESET" not in sim.log
    await hass.services.async_call(DOMAIN, "restart_device", {"device_id": device, "confirm": True}, blocking=True)
    assert any(line.startswith("#RESET") for line in sim.log)
    assert p3000_eid(hass, entry, "button", "restart") is not None
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_vp436_names(hass: HomeAssistant) -> None:
    """The VP-436 names follow your list, including the three that stay as they were."""
    sim = Vp436Sim()
    entry = await vp_setup(hass, sim)
    state = hass.states.get
    assert state(vp_ent(hass, entry, "button", "volume_up")).name.endswith("Audio: vol up")
    assert state(vp_ent(hass, entry, "number", "input_volume")).name.endswith("Audio: in vol")
    assert state(vp_ent(hass, entry, "number", "output_volume")).name.endswith("Audio: out vol")
    assert state(vp_ent(hass, entry, "select", "input")).name.endswith("Input: source")
    assert state(vp_ent(hass, entry, "select", "resolution")).name.endswith("Output: resolution (default=Native)")
    assert state(vp_ent(hass, entry, "binary_sensor", "signal_detected")).name.endswith("Input: signal detected")
    assert state(vp_ent(hass, entry, "button", "reboot")).name.endswith("Device: reboot")
    await vp_done(hass, entry, sim)
