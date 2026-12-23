"""Home Assistant level tests for 0.18.0: the VS-44HN, Other model (Protocol 3000) and preset contents reading."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kramer.const import DOMAIN

from ..vs44hn_sim import Vs44hnSim
from .guard import guard_is_on, unguard

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


async def setup(hass: HomeAssistant, sim: Vs44hnSim, **options) -> MockConfigEntry:
    """Set up a VS-44HN entry against the simulator."""
    port = await sim.start()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"ip_address": "127.0.0.1", "port": port, "model": "vs-44hn", "model_name": "VS-44HN", "inputs": 4, "outputs": 4, "supports_modes": False},
        options=options,
        title="Matrix",
        unique_id=f"127.0.0.1:{port}:vs44",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def eid(hass, entry, domain: str, key: str) -> str | None:
    """Find an entity by its key."""
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{key}")


async def wait_for(check, seconds: float = 10.0) -> bool:
    """Wait until check() is true."""
    for _ in range(int(seconds / 0.05)):
        if check():
            return True
        await asyncio.sleep(0.05)
    return bool(check())


async def test_vs44hn_entities(hass: HomeAssistant) -> None:
    """Signal and display sensors, the three buttons and the preset switch exist; resets are disabled by default."""
    sim = Vs44hnSim()
    sim.display[2] = 0
    entry = await setup(hass, sim)
    try:
        assert hass.states.get(eid(hass, entry, "sensor", "status")).state == "online"
        assert hass.states.get(eid(hass, entry, "binary_sensor", "signal_1")).state == "on"
        assert hass.states.get(eid(hass, entry, "binary_sensor", "display_2")).state == "off"
        assert hass.states.get(eid(hass, entry, "binary_sensor", "signal_1")).name.endswith("Source: In 001 present")
        assert hass.states.get(eid(hass, entry, "binary_sensor", "display_1")).name.endswith("Display: Out 001 connected")
        assert hass.states.get(eid(hass, entry, "button", "identify")) is not None
        registry = er.async_get(hass)
        for key in ("restart", "factory_reset"):
            reg = registry.async_get(eid(hass, entry, "button", key))
            assert reg.disabled_by is not None
        assert hass.states.get(eid(hass, entry, "switch", "read_presets")).state == "off"
        assert hass.states.get(eid(hass, entry, "switch", "panel_lock")).state == "off"
        assert not any(line.startswith("#01@") for line in sim.log)
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_identify_button_sends_idv(hass: HomeAssistant) -> None:
    """Pressing Identify sends the command."""
    sim = Vs44hnSim()
    entry = await setup(hass, sim)
    try:
        await hass.services.async_call("button", "press", {"entity_id": eid(hass, entry, "button", "identify")}, blocking=True)
        assert "#IDV" in sim.log
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_reset_buttons_need_two_presses(hass: HomeAssistant) -> None:
    """Restart does nothing while the guard is off; with it on, one press restarts and the guard goes off."""
    sim = Vs44hnSim()
    entry = await setup(hass, sim)
    try:
        registry = er.async_get(hass)
        entity = eid(hass, entry, "button", "restart")
        registry.async_update_entity(entity, disabled_by=None)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(entity).state == "unavailable"
        await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)  # skipped
        assert "#RESET" not in sim.log
        await unguard(hass, entry)
        assert hass.states.get(entity).attributes["effect"].startswith("Will restart the device.")
        await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
        assert any(line.startswith("#RESET") for line in sim.log)
        assert not guard_is_on(hass, entry)
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_preset_contents_in_status_sensor(hass: HomeAssistant) -> None:
    """With the switch on, the Status sensor lists what each filled preset holds."""
    sim = Vs44hnSim()
    sim.presets[2] = {1: 4, 2: 3, 3: 2, 4: 1}
    entry = await setup(hass, sim, read_presets=True, preset_read_minutes=5)
    try:
        status = eid(hass, entry, "sensor", "status")
        assert await wait_for(lambda: hass.states.get(status).attributes["presets"]["contents"])
        presets = hass.states.get(status).attributes["presets"]
        assert presets["contents"]["2"]["video"] == [4, 3, 2, 1]
        assert presets["contents"]["2"]["audio"] == []
        assert presets["contents_read"]
        number = eid(hass, entry, "number", "preset_read_minutes")
        assert hass.states.get(number).state in ("5", "5.0")
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_switch_turns_reading_on_without_reload(hass: HomeAssistant) -> None:
    """Switching the setting on starts reading, and it is remembered in the options."""
    sim = Vs44hnSim()
    sim.presets[1] = dict(sim.routes)
    entry = await setup(hass, sim)
    try:
        await hass.services.async_call("switch", "turn_on", {"entity_id": eid(hass, entry, "switch", "read_presets")}, blocking=True)
        assert entry.options["read_presets"] is True
        status = eid(hass, entry, "sensor", "status")
        assert await wait_for(lambda: hass.states.get(status).attributes["presets"]["contents"])
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_config_flow_vs44hn(hass: HomeAssistant) -> None:
    """The VS-44HN needs only a name and address (no machine number)."""
    sim = Vs44hnSim()
    port = await sim.start()
    try:
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "vs-44hn"})
        assert result["step_id"] == "connection"
        assert "machine" not in {str(k) for k in result["data_schema"].schema}
        assert result["description_placeholders"]["note"] == "The unit must be in Protocol 3000, which is its factory setting."
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"name": "Matrix", "ip_address": "127.0.0.1", "port": port}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert "machine" not in result["data"]
    finally:
        await sim.stop()


async def test_config_flow_vs44hn_no_reply_gives_front_panel_advice(hass: HomeAssistant) -> None:
    """A unit in Protocol 2000 gets the approved advice."""
    import custom_components.kramer.protocol3000 as p3

    sim = Vs44hnSim()
    sim.p2000 = True
    port = await sim.start()
    original = p3.async_probe_3000

    async def quick(host, port, timeout=0.5):
        return await original(host, port, timeout=0.5)

    try:
        import custom_components.kramer.config_flow as cf

        cf.async_probe_3000 = quick
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "vs-44hn"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"name": "Matrix", "ip_address": "127.0.0.1", "port": port}
        )
        assert result["errors"]["base"] == "no_reply_vs44hn"
    finally:
        cf.async_probe_3000 = original
        await sim.stop()


async def test_config_flow_other_3000_reads_size(hass: HomeAssistant) -> None:
    """Other model (Protocol 3000) takes its size and name from the device."""
    sim = Vs44hnSim()
    port = await sim.start()
    try:
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "other-3000"})
        assert result["description_placeholders"]["intro"] == "Device IP address."
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"name": "Big matrix", "ip_address": "127.0.0.1", "port": port}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["data"]["model"] == "other-3000"
        assert (result["data"]["inputs"], result["data"]["outputs"], result["data"]["preset_slots"]) == (4, 4, 8)
        assert result["data"]["model_name"] == "VS-44HN"
    finally:
        await sim.stop()


async def test_config_flow_other_3000_manual_when_size_not_reported(hass: HomeAssistant) -> None:
    """If the device does not report its size, a manual form is shown."""
    sim = Vs44hnSim()
    sim.no_model_info = True
    port = await sim.start()
    try:
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "other-3000"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"name": "Matrix", "ip_address": "127.0.0.1", "port": port}
        )
        assert result["step_id"] == "other_3000"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"model_name": "Mystery", "inputs": 4, "outputs": 4, "preset_slots": 0}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["data"]["model_name"] == "Mystery"
    finally:
        await sim.stop()
