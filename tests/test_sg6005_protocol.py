"""Tests for the SG-6005 client against the simulated unit, with no Home Assistant involved."""

from __future__ import annotations

import pytest

from custom_components.kramer.protocol import KramerConnectionError, KramerTimeoutError
from custom_components.kramer.sg6005_defs import (
    BY_KEY,
    H_BLACK,
    H_SYNC,
    NTSC,
    PAL,
    SCH,
    V_BLACK,
    count_to_display,
    display_to_count,
)
from custom_components.kramer.sg6005_protocol import (
    Sg6005Client,
    Sg6005RefusedError,
    async_probe_sg6005,
    decode,
    frame,
    parse_frames,
)
from tests.sg6005_sim import Sg6005Sim


@pytest.fixture
async def unit():
    """Start a simulated unit and connect a client to it."""
    sim = Sg6005Sim()
    port = await sim.start()
    client = Sg6005Client("127.0.0.1", port, 0, refresh_interval=3600, reconnect_delay=0.1, request_timeout=0.5)
    await client.async_start()
    assert await client.async_wait_ready(5)
    yield sim, client
    await client.async_stop()
    await sim.stop()


def test_frame_layout() -> None:
    """High bits of data and extended data travel in the last byte."""
    assert frame(6, 56, 255, 0) == bytes([6, 0xB8, 0xFF, 0xD0])
    assert frame(2, 3, 1, 1) == bytes([2, 0x83, 0x81, 0x91])
    assert decode((0x46, 0xB8, 0xFF, 0xD0)) == (6, 56, 255, 0)
    buffer = bytearray([0xB8, 0x46, 0xB8, 0xFF, 0xD0, 0x41, 0x81])
    assert parse_frames(buffer) == [(0x46, 0xB8, 0xFF, 0xD0)]
    assert bytes(buffer) == bytes([0x41, 0x81])


def test_display_maths() -> None:
    """Factory counts show as zero (SCH PAL genlock shows -180), and the maths round-trips."""
    assert count_to_display(H_BLACK, 447, PAL) == 0
    assert count_to_display(H_BLACK, 420, PAL) == 1.0
    assert count_to_display(V_BLACK, 11, NTSC) == 1.0
    assert count_to_display(SCH, 51, PAL, True) == -180.0
    assert display_to_count(H_BLACK, 1.0, PAL) == 420
    assert display_to_count(H_BLACK, 9999, PAL) == 0  # clamped, not wrapped
    assert display_to_count(H_SYNC, 9999, NTSC) == 1715
    assert display_to_count(H_SYNC, -9999, NTSC) == 0


async def test_probe_reads_version() -> None:
    """The probe returns the software version."""
    sim = Sg6005Sim()
    port = await sim.start()
    assert await async_probe_sg6005("127.0.0.1", port, 0, timeout=2) == "1.3"
    sim.silent = True
    with pytest.raises(KramerTimeoutError):
        await async_probe_sg6005("127.0.0.1", port, 0, timeout=0.5)
    await sim.stop()
    with pytest.raises(KramerConnectionError):
        await async_probe_sg6005("127.0.0.1", port, 0, timeout=0.5)


async def test_refresh_reads_everything(unit) -> None:
    """The client reads the state, every setting and the version."""
    _, client = unit
    assert client.available
    assert (client.standard, client.genlock, client.firmware) == (PAL, False, "1.3")
    assert all(client.display(d) == 0 for d in BY_KEY.values() if d is not SCH)
    assert client.display(SCH) == 0
    assert client.bar == 1
    assert client.matte == {"matte_y": 100, "matte_ry": 120, "matte_by": 130}


async def test_write_same_window_keeps_high_byte(unit) -> None:
    """A low-byte write moves the setting exactly and leaves its high byte alone."""
    sim, client = unit
    await client.async_set_delay(H_SYNC, -1.0)
    assert sim.values[22] >> 8 == 1721 >> 8
    assert client.display(H_SYNC) == -1.0
    assert not any(instr == 7 for instr, _, _ in sim.received)  # the high byte is never written


async def test_out_of_range_is_clamped(unit) -> None:
    """Values past the end of the range are held at the end, never wrapped."""
    _, client = unit
    await client.async_set_delay(V_BLACK, 99)
    assert client.counts["v_black_burst"] == 0
    await client.async_set_delay(V_BLACK, -99)
    assert client.counts["v_black_burst"] == 31


async def test_cross_window_with_genlock(unit) -> None:
    """A move into another 256-count window uses the edge write and one press, and checks the result."""
    sim, client = unit
    await client.async_set_genlock(True)
    await client.async_wait_ready(1)
    await client._work()
    await client.async_set_delay(H_BLACK, 10.0)  # count 447 - 270 = 177: window 0 (from window 1)
    assert client.counts["h_black_burst"] == 177
    assert sim.values[20] == 177
    assert sim.selected == 0  # deselected afterwards


async def test_cross_window_refused_without_genlock(unit) -> None:
    """The black burst delay cannot be moved between windows with genlock off, and the reason is given."""
    sim, client = unit
    with pytest.raises(Sg6005RefusedError, match="genlock"):
        await client.async_set_delay(H_BLACK, 10.0)
    assert sim.values[20] == 447


async def test_step_buttons(unit) -> None:
    """A step moves the shown value by one unit, in the direction of the displayed number."""
    _, client = unit
    await client.async_step_delay(V_BLACK, 1)  # shown value up = count down
    assert client.counts["v_black_burst"] == 12
    await client.async_step_delay(SCH, 1)
    assert client.counts["sch"] == 104
    await client.async_set_delay(V_BLACK, 99)  # held at the top of the range
    with pytest.raises(Sg6005RefusedError, match="end of its range"):
        await client.async_step_delay(V_BLACK, 1)


async def test_standard_and_genlock_change(unit) -> None:
    """Changing the standard or genlock re-reads the settings that depend on them."""
    sim, client = unit
    await client.async_set_standard(NTSC)
    await client._work()
    assert client.standard == NTSC
    assert client.counts["h_sync"] == 1709
    await client.async_set_genlock(True)
    await client._work()
    assert client.genlock is True
    assert client.counts["sch"] == 153
    assert client.display(SCH) == 0


async def test_front_panel_change_is_read_again(unit) -> None:
    """An announced low-byte write marks the setting to be read again, both bytes."""
    sim, client = unit
    sim.values[23] = (1 << 8) | 5  # V sync... PAL h sync is 22; use PAL h_sync
    sim.values[22] = (6 << 8) | 200
    sim.announce(6, 22, 200)
    await client._work()
    for _ in range(50):
        await __import__("asyncio").sleep(0.02)
        if client.counts["h_sync"] == (6 << 8) | 200:
            break
    assert client.counts["h_sync"] == (6 << 8) | 200


async def test_reset_defaults(unit) -> None:
    """The factory reset restores the counts and the client reads them again."""
    sim, client = unit
    await client.async_set_delay(V_BLACK, 3)
    await client.async_reset_defaults()
    await client._work()
    assert client.counts["v_black_burst"] == 13
    assert (0, 1, 0) in sim.received


async def test_silent_unit_goes_unavailable() -> None:
    """A unit that never answers leaves the client unavailable and does not hang."""
    sim = Sg6005Sim()
    sim.silent = True
    port = await sim.start()
    client = Sg6005Client("127.0.0.1", port, 0, request_timeout=0.1, retry_interval=0.2, reconnect_delay=0.1)
    await client.async_start()
    assert not await client.async_wait_ready(1)
    assert not client.available
    await client.async_stop()
    await sim.stop()
