"""Test helper: switch a device's "Guarded: 0. Unguard for 10 seconds?" switch on."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.kramer.const import DOMAIN


def guard_entity(hass: HomeAssistant, entry) -> str:
    """Return the guard switch's entity id."""
    return er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{entry.entry_id}_guard")


async def unguard(hass: HomeAssistant, entry) -> None:
    """Allow guarded actions (as the switch does when it is turned on)."""
    await hass.services.async_call("switch", "turn_on", {"entity_id": guard_entity(hass, entry)}, blocking=True)
    await hass.async_block_till_done()


def guard_is_on(hass: HomeAssistant, entry) -> bool:
    """Return whether the guard switch is on."""
    return hass.states.get(guard_entity(hass, entry)).state == "on"
