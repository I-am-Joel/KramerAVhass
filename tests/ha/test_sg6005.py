"""Home Assistant level tests for the SG-6005, against the simulated unit."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kramer.const import DOMAIN

from ..sg6005_sim import Sg6005Sim

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


async def setup(hass: HomeAssistant, sim: Sg6005Sim) -> MockConfigEntry:
    """Set up the integration against the simulated SG-6005."""
    port = await sim.start()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"ip_address": "127.0.0.1", "port": port, "model": "sg-6005", "model_name": "SG-6005", "address_switch": "off"},
        title="Generator",
        unique_id=f"127.0.0.1:{port}:sg6005",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def entity_id(hass, entry, domain: str, key: str) -> str:
    """Find an entity by its key."""
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{key}")
    assert found, f"no {domain} {key}"
    return found


async def test_entities_and_states(hass: HomeAssistant) -> None:
    """Entities are created with the unit's values and the names carry (default=...)."""
    sim = Sg6005Sim()
    entry = await setup(hass, sim)
    status = hass.states.get(entity_id(hass, entry, "sensor", "status"))
    assert status.state == "online"
    assert status.attributes["type"] == "signal_generator"
    assert status.attributes["standard"] == "PAL"
    assert status.attributes["firmware"] == "1.3"
    assert hass.states.get(entity_id(hass, entry, "select", "video_standard")).state == "PAL"
    assert hass.states.get(entity_id(hass, entry, "switch", "genlock")).state == "off"
    bar = hass.states.get(entity_id(hass, entry, "select", "colour_bar"))
    assert "default=" in bar.attributes["friendly_name"]
    hsync = hass.states.get(entity_id(hass, entry, "number", "h_sync"))
    assert float(hsync.state) == 0
    assert "(default=0 µs)" in hsync.attributes["friendly_name"]
    sch = hass.states.get(entity_id(hass, entry, "number", "sch"))
    assert sch.attributes["normal"] == 0
    assert hass.states.get(entity_id(hass, entry, "sensor", "firmware")).state == "1.3"
    assert hass.states.get(entity_id(hass, entry, "sensor", "configured_host")).state == "127.0.0.1"
    assert hass.states.get(entity_id(hass, entry, "sensor", "configured_port")).state == str(entry.data["port"])
    assert hass.states.get(entity_id(hass, entry, "binary_sensor", "connection")).state == "on"
    # The reset button is off until the user switches it on.
    reg = er.async_get(hass).async_get(entity_id(hass, entry, "button", "reset_defaults"))
    assert reg.disabled_by is not None
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_controls_write(hass: HomeAssistant) -> None:
    """Standard, genlock, colour bar, a delay and a step reach the unit."""
    sim = Sg6005Sim()
    entry = await setup(hass, sim)
    call = hass.services.async_call
    await call("select", "select_option", {"entity_id": entity_id(hass, entry, "select", "colour_bar"), "option": "Grey screen"}, blocking=True)
    assert sim.values[9] == 12
    await call("number", "set_value", {"entity_id": entity_id(hass, entry, "number", "v_sync"), "value": 1.0}, blocking=True)
    assert sim.values[23] == 6
    await call("button", "press", {"entity_id": entity_id(hass, entry, "button", "v_sync_up")}, blocking=True)
    assert sim.values[23] == 7
    await call("switch", "turn_on", {"entity_id": entity_id(hass, entry, "switch", "genlock")}, blocking=True)
    assert sim.genlock is True
    await call("select", "select_option", {"entity_id": entity_id(hass, entry, "select", "video_standard"), "option": "NTSC"}, blocking=True)
    assert sim.standard == "ntsc"
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_setup_when_unit_off(hass: HomeAssistant) -> None:
    """A unit that is off leaves the entities unavailable and the status offline, without blocking start-up."""
    sim = Sg6005Sim()
    sim.silent = True
    entry = await setup(hass, sim)
    assert hass.states.get(entity_id(hass, entry, "sensor", "status")).state == "offline"
    assert hass.states.get(entity_id(hass, entry, "number", "h_sync")).state == "unavailable"
    await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_config_flow(hass: HomeAssistant) -> None:
    """The model is chosen, the address given with its switch position, and the unit is probed."""
    sim = Sg6005Sim()
    port = await sim.start()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "sg-6005"})
    assert result["step_id"] == "connection"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "Black burst", "ip_address": "127.0.0.1", "port": port, "address_switch": "off"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["model"] == "sg-6005"
    assert result["data"]["address_switch"] == "off"
    await hass.async_block_till_done()
    for entry in hass.config_entries.async_entries(DOMAIN):
        await hass.config_entries.async_unload(entry.entry_id)
    await sim.stop()


async def test_config_flow_no_reply(hass: HomeAssistant) -> None:
    """A silent unit gives the SG-6005's own advice."""
    sim = Sg6005Sim()
    sim.silent = True
    port = await sim.start()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "sg-6005"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Black burst", "ip_address": "127.0.0.1", "port": port, "address_switch": "off"}
    )
    assert result["errors"]["base"] == "no_reply_sg6005"
    await sim.stop()
