"""Home Assistant level tests for the EDID functions of a VS-44HN."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.kramer.edid import to_hex

from ..vs44hn_sim import Vs44hnSim, make_edid
from .test_v0180 import eid, setup, wait_for

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


async def ready(hass: HomeAssistant, entry) -> str:
    """Wait for the first EDID read of input 1 and return the status entity used as a target."""
    sensor = eid(hass, entry, "sensor", "edid_1")
    assert await wait_for(lambda: hass.states.get(sensor).state not in ("unavailable", "unknown"), 15)
    display = eid(hass, entry, "sensor", "display_edid_4")
    assert await wait_for(lambda: hass.states.get(display).state not in ("unavailable", "unknown"), 15)
    return eid(hass, entry, "sensor", "status")


async def test_edid_entities(hass: HomeAssistant) -> None:
    """Every input has an EDID sensor and a profile selector (enabled), every output a display EDID sensor."""
    sim = Vs44hnSim()
    sim.display[4] = 0
    sim.display_edid[4] = None
    entry = await setup(hass, sim)
    try:
        await ready(hass, entry)
        assert hass.states.get(eid(hass, entry, "sensor", "edid_1")).state == "Input 1 1920x1080 @ 60 Hz"
        assert hass.states.get(eid(hass, entry, "sensor", "edid_1")).name.endswith("Input 001 EDID")
        assert hass.states.get(eid(hass, entry, "sensor", "display_edid_4")).state == "No display"
        assert hass.states.get(eid(hass, entry, "sensor", "display_edid_2")).state == "Display 2 1920x1080 @ 60 Hz"
        select = hass.states.get(eid(hass, entry, "select", "edid_profile_2"))
        assert select.state == "Custom"
        assert select.attributes["options"] == ["Custom"]
        assert er.async_get(hass).async_get(select.entity_id).disabled_by is None
        assert "hex" not in str(hass.states.get(eid(hass, entry, "sensor", "edid_1")).attributes).lower()
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_save_load_and_undo(hass: HomeAssistant) -> None:
    """Save from an input, load it on another with the selector, and keep the replaced EDID as a Previous slot."""
    sim = Vs44hnSim()
    entry = await setup(hass, sim)
    try:
        target = await ready(hass, entry)
        old_three = sim.edid[3]
        await hass.services.async_call(
            "kramer", "save_edid_profile", {"entity_id": target, "name": "Lounge", "input": 1}, blocking=True
        )
        select = eid(hass, entry, "select", "edid_profile_3")
        assert hass.states.get(eid(hass, entry, "select", "edid_profile_1")).state == "Lounge"
        assert "Lounge" in hass.states.get(select).attributes["options"]
        await hass.services.async_call(
            "select", "select_option", {"entity_id": select, "option": "Lounge"}, blocking=True
        )
        assert sim.edid[3] == sim.edid[1]
        assert hass.states.get(select).state == "Lounge"
        assert "Previous - input 3" in hass.states.get(select).attributes["options"]
        await hass.services.async_call(
            "select", "select_option", {"entity_id": select, "option": "Previous - input 3"}, blocking=True
        )
        assert sim.edid[3] == old_three
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "select", "select_option", {"entity_id": select, "option": "Custom"}, blocking=True
            )
        with pytest.raises(ServiceValidationError, match="already exists"):
            await hass.services.async_call(
                "kramer", "save_edid_profile", {"entity_id": target, "name": "lounge", "input": 2}, blocking=True
            )
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_import_text_and_file(hass: HomeAssistant, tmp_path) -> None:
    """Pasted hex text and an allowed file can be saved; invalid or disallowed ones are refused."""
    sim = Vs44hnSim()
    entry = await setup(hass, sim)
    try:
        await ready(hass, entry)
        edid = make_edid("Pasted")
        await hass.services.async_call(
            "kramer", "save_edid_profile", {"name": "Pasted text", "text": to_hex(edid)}, blocking=True
        )
        path = tmp_path / "tv.bin"
        path.write_bytes(make_edid("File TV"))
        hass.config.allowlist_external_dirs = {str(tmp_path)}
        await hass.services.async_call("kramer", "save_edid_profile", {"name": "From file", "file": str(path)}, blocking=True)
        select = hass.states.get(eid(hass, entry, "select", "edid_profile_1"))
        assert {"Pasted text", "From file"} <= set(select.attributes["options"])
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call("kramer", "save_edid_profile", {"name": "Bad", "text": "00 11 22"}, blocking=True)
        hass.config.allowlist_external_dirs = set()
        with pytest.raises(ServiceValidationError, match="not allowed"):
            await hass.services.async_call("kramer", "save_edid_profile", {"name": "Nope", "file": str(path)}, blocking=True)
        with pytest.raises(ServiceValidationError, match="exactly one"):
            await hass.services.async_call("kramer", "save_edid_profile", {"name": "None"}, blocking=True)
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_copy_reset_backup_restore(hass: HomeAssistant) -> None:
    """Copy a display EDID, reset to default via an empty output, then back up and restore."""
    sim = Vs44hnSim()
    sim.display[4] = 0
    sim.display_edid[4] = None
    entry = await setup(hass, sim)
    try:
        target = await ready(hass, entry)
        await hass.services.async_call("kramer", "copy_display_edid", {"entity_id": target, "output": 2, "input": 1}, blocking=True)
        assert sim.edid[1] == sim.display_edid[2]
        await hass.services.async_call("kramer", "backup_edid_inputs", {"entity_id": target, "name": "Set A"}, blocking=True)
        await hass.services.async_call("kramer", "reset_input_edid", {"entity_id": target, "input": 1}, blocking=True)
        assert sim.edid[1] == sim.default_edid
        await hass.services.async_call("kramer", "restore_edid_backup", {"entity_id": target, "name": "Set A"}, blocking=True)
        assert sim.edid[1] == sim.display_edid[2]
        sim.display_edid[4] = make_edid("TV4")
        sim.display[4] = 1
        client = entry.runtime_data.client
        client.display = dict.fromkeys(client.display, True)
        with pytest.raises(HomeAssistantError, match="Restore a backup"):
            await hass.services.async_call("kramer", "reset_input_edid", {"entity_id": target, "input": 1}, blocking=True)
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_options_flow_edid_screens(hass: HomeAssistant) -> None:
    """The Configure menu offers EDID profiles; back up, then delete behind a confirmation."""
    sim = Vs44hnSim()
    entry = await setup(hass, sim)
    try:
        await ready(hass, entry)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert "edid" in result["menu_options"]
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edid"})
        assert result["step_id"] == "edid"
        assert "Input 001" in result["description_placeholders"]["summary"]
        assert "edid_restore" not in result["menu_options"]
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edid_backup"})
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"name": "Before"})
        # The dialogue stays open: back on the EDID menu, with what happened shown and Back and Finish offered.
        assert result["type"] == FlowResultType.MENU and result["step_id"] == "edid"
        assert "Before" in result["description_placeholders"]["result"]
        assert result["menu_options"][-2:] == ["init", "finish"]
        assert "edid_restore" in result["menu_options"]
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "init"})
        assert result["step_id"] == "init"
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edid"})
        assert result["description_placeholders"]["result"] == ""  # shown once only
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edid_delete"})
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"item": "backup:Before", "confirm": False}
        )
        assert result["errors"]["confirm"] == "confirm_required"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"item": "backup:Before", "confirm": True}
        )
        assert result["type"] == FlowResultType.MENU and result["step_id"] == "edid"
        assert "Deleted" in result["description_placeholders"]["result"]
        done = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "finish"})
        assert done["type"] == FlowResultType.CREATE_ENTRY
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()


async def test_modes_attributes_button_save_labels_and_reading_options(hass: HomeAssistant) -> None:
    """Modes show on the sensors, the Read EDIDs button reads again, the save screen says what is there now."""
    sim = Vs44hnSim()
    entry = await setup(hass, sim)
    try:
        await ready(hass, entry)
        attrs = hass.states.get(eid(hass, entry, "sensor", "edid_1")).attributes
        assert attrs["video_modes"] == ["1920x1080p: 24, 50, 60 Hz", "1280x720p: 50, 60 Hz"]
        assert attrs["audio_formats"] == ["LPCM 2ch"]
        assert attrs["max_pcm_audio_channels"] == 2
        sim.log.clear()
        await hass.services.async_call("button", "press", {"entity_id": eid(hass, entry, "button", "read_edids")}, blocking=True)
        assert await wait_for(lambda: "#GEDID 1" in sim.log and "#GEDID-EXT 1" in sim.log, 15)

        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edid"})
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edid_save"})
        labels = {o["value"]: o["label"] for o in result["data_schema"].schema["source"].config["options"]}
        assert labels["output:1"] == "Display on Output 001 (currently Display 1 1920x1080 @ 60 Hz)"
        assert labels["input:1"].startswith("EDID on Input 001 (currently Input 1 ")
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edid"})
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "edid_reading"})
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"edid_blank_seconds": 20, "edid_all_minutes": 15}
        )
        assert result["type"] == FlowResultType.MENU and result["step_id"] == "edid"
        assert "saved" in result["description_placeholders"]["result"]
        assert entry.options["edid_blank_seconds"] == 20
        assert entry.runtime_data.client._edid_blank_seconds == 20
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await sim.stop()
