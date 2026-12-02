"""Tests for the Protocol 3000 client (VS-44HN and other Protocol 3000 matrices), against a simulated unit."""

from __future__ import annotations

import asyncio

import pytest

from custom_components.kramer.protocol import KramerCommandError, KramerConnectionError, KramerTimeoutError
from custom_components.kramer.protocol3000 import (
    Kramer3000Client,
    async_probe_3000,
    parse_counts,
    parse_line,
    parse_pairs,
)

from .vs44hn_sim import Vs44hnSim, make_edid


@pytest.fixture
async def sim():
    """Provide a running simulated unit."""
    unit = Vs44hnSim()
    await unit.start()
    yield unit
    await unit.stop()


async def make_client(sim: Vs44hnSim, **kwargs) -> Kramer3000Client:
    """Start a client against the simulator and wait for its first full read."""
    client = Kramer3000Client(
        "127.0.0.1",
        sim.port,
        4,
        4,
        preset_slots=8,
        refresh_interval=30,
        reconnect_delay=0.2,
        request_timeout=0.5,
        read_edids=kwargs.pop("read_edids", False),
        **kwargs,
    )
    await client.async_start()
    assert await client.async_wait_ready(5)
    return client


async def until(condition, timeout: float = 3.0) -> None:
    """Wait for a condition to become true."""
    end = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < end, "condition not met in time"
        await asyncio.sleep(0.02)


# -- parsing ---------------------------------------------------------------


def test_parse_line_variants() -> None:
    """Prefix, colon, spacing and errors are all understood."""
    assert parse_line("~01@VID 1>1, 2>2").args == "1>1, 2>2"
    reply = parse_line("~01@INFO-IO: IN 4, OUT 4")
    assert (reply.name, reply.args) == ("INFO-IO", "IN 4, OUT 4")
    assert parse_line("~01@ERR002").error == 2
    assert parse_line("~01@VID ERR003").error == 3
    assert parse_line("   ") is None
    assert parse_line("Protocol start").name == "Protocol"


def test_parse_pairs_and_counts() -> None:
    """Pairs tolerate spaces, and the sizes come out of the two info replies."""
    assert parse_pairs("1>1, 2>2,3 > *") == [(1, "1"), (2, "2"), (3, "*")]
    assert parse_counts("IN 4, OUT 4", "VID 8, AUD 0") == (4, 4, 8)
    assert parse_counts("", "") == (None, None, None)


# -- probe -----------------------------------------------------------------


async def test_probe_reads_model_and_size(sim: Vs44hnSim) -> None:
    """The probe reports the model name and size."""
    found = await async_probe_3000("127.0.0.1", sim.port, timeout=2)
    assert found == {"model": "VS-44HN", "inputs": 4, "outputs": 4, "presets": 8}


async def test_probe_without_size_information(sim: Vs44hnSim) -> None:
    """A device that does not report its size still passes, with None for the sizes."""
    sim.no_model_info = True
    found = await async_probe_3000("127.0.0.1", sim.port, timeout=2)
    assert found["model"] == "VS-44HN"
    assert found["inputs"] is None and found["presets"] is None


async def test_probe_silent_unit_times_out(sim: Vs44hnSim) -> None:
    """A unit in Protocol 2000 (or silent) gives a timeout, not a hang."""
    sim.p2000 = True
    with pytest.raises(KramerTimeoutError):
        await async_probe_3000("127.0.0.1", sim.port, timeout=0.6)


async def test_probe_refused_connection() -> None:
    """Nothing listening gives a connection error."""
    with pytest.raises(KramerConnectionError):
        await async_probe_3000("127.0.0.1", 1, timeout=1)


# -- client ----------------------------------------------------------------


async def test_refresh_reads_everything(sim: Vs44hnSim) -> None:
    """Routes, lock, presets, signal, display and identity are read at start."""
    sim.routes[2] = 4
    sim.presets[3] = {1: 1, 2: 1, 3: 1, 4: 1}
    sim.display[2] = 0
    client = await make_client(sim)
    try:
        assert client.available
        assert client.routes == {1: 1, 2: 4, 3: 3, 4: 4}
        assert client.locked is False
        assert client.preset_defined == {n: n == 3 for n in range(1, 9)}
        assert client.signal == dict.fromkeys(range(1, 5), True)
        assert client.display[2] is False and client.display[1] is True
        await until(lambda: client.identity_checked)
        assert client.identity["number"] == "VS-44HN"
        assert client.identity["firmware"] == "04.00.00.0000"
        assert not any("MACHINE" in line or line.startswith("#01@") for line in sim.log)
    finally:
        await client.async_stop()


async def test_set_route_and_all_outputs(sim: Vs44hnSim) -> None:
    """Routing one output, then every output, is sent and recorded."""
    client = await make_client(sim)
    try:
        await client.async_set_route(2, 3)
        assert sim.routes[2] == 3 and client.routes[2] == 3
        await client.async_set_route(0, 1)
        assert set(sim.routes.values()) == {1} and set(client.routes.values()) == {1}
        await client.async_set_route(3, 0 + 2)
        with pytest.raises(Exception, match="out of range"):
            await client.async_set_route(9, 1)
    finally:
        await client.async_stop()


async def test_audio_and_mode_are_refused(sim: Vs44hnSim) -> None:
    """The unit has no separate audio or modes."""
    client = await make_client(sim)
    try:
        with pytest.raises(Exception, match="no separate audio"):
            await client.async_set_audio_route(1, 1)
        with pytest.raises(Exception, match="no routing modes"):
            await client.async_set_mode(1)
    finally:
        await client.async_stop()


async def test_lock_round_trip(sim: Vs44hnSim) -> None:
    """The front panel can be locked and unlocked."""
    client = await make_client(sim)
    try:
        await client.async_set_lock(True)
        assert sim.locked == 1 and client.locked is True
        await client.async_set_lock(False)
        assert sim.locked == 0 and client.locked is False
    finally:
        await client.async_stop()


async def test_front_panel_changes_arrive_at_once(sim: Vs44hnSim) -> None:
    """Announcements update the state without a refresh."""
    client = await make_client(sim)
    try:
        sim.announce("VID 4>1")
        await until(lambda: client.routes[1] == 4)
        sim.announce("LOCK-FP 1")
        await until(lambda: client.locked is True)
        sim.announce("SIGNAL 2,0")
        await until(lambda: client.signal[2] is False)
        sim.announce("DISPLAY 3,0")
        await until(lambda: client.display[3] is False)
        sim.announce("PRST-STO 5")
        await until(lambda: client.preset_defined[5] is True)
    finally:
        await client.async_stop()


async def test_presets_store_recall_and_read(sim: Vs44hnSim) -> None:
    """Store, check, read and recall a preset; an empty one is refused clearly."""
    client = await make_client(sim)
    try:
        await client.async_set_route(1, 4)
        await client.async_store_preset(2)
        assert sim.presets[2][1] == 4 and client.preset_defined[2] is True
        assert await client.async_preset_defined(2) is True
        assert await client.async_preset_defined(1) is False
        held = await client.async_read_preset(2)
        assert held.video[1] == 4 and held.audio == {}
        assert (await client.async_read_preset(6)).video == {}
        await client.async_set_route(1, 1)
        await client.async_recall_preset(2)
        assert client.routes[1] == 4
        with pytest.raises(KramerCommandError, match="empty"):
            await client.async_recall_preset(7)
    finally:
        await client.async_stop()


async def test_identify_restart_and_factory_reset(sim: Vs44hnSim) -> None:
    """Identify is a plain command; a restart reconnects; a factory reset clears the presets."""
    client = await make_client(sim)
    try:
        await client.async_identify()
        assert "#IDV" in sim.log
        sim.presets[1] = dict(sim.routes)
        await client.async_restart()
        await until(lambda: not client.available, 3)
        await until(lambda: client.available, 5)
        assert client.preset_defined[1] is True  # a restart keeps presets
        await client.async_factory_reset()
        await until(lambda: client.available and not client.preset_defined.get(1, False), 8)
        assert not sim.presets
    finally:
        await client.async_stop()


async def test_unavailable_when_silent_then_recovers(sim: Vs44hnSim) -> None:
    """A silent unit makes the client unavailable without hanging, and it recovers when the unit answers."""
    sim.silent = True
    client = Kramer3000Client(
        "127.0.0.1", sim.port, 4, 4, preset_slots=8, refresh_interval=30, retry_interval=0.3, request_timeout=0.2
    )
    await client.async_start()
    try:
        assert not await client.async_wait_ready(1.5)
        assert not client.available
        sim.silent = False
        assert await client.async_wait_ready(5)
        assert client.available
    finally:
        await client.async_stop()


async def test_signal_and_display_not_reported_are_left_out(sim: Vs44hnSim) -> None:
    """A unit that refuses SIGNAL? and DISPLAY? is not treated as faulty."""
    original = sim._command

    async def refuse(w, line):
        if line.startswith(("#SIGNAL?", "#DISPLAY?")):
            sim.log.append(line)
            sim._say(w, "ERR002")
            return False
        return await original(w, line)

    sim._command = refuse
    client = await make_client(sim)
    try:
        assert client.available
        assert client.signal_supported is False and client.display_supported is False
        assert client.signal == {}
    finally:
        await client.async_stop()


# -- preset contents reading ------------------------------------------------


async def test_preset_contents_off_by_default(sim: Vs44hnSim) -> None:
    """Nothing is read unless the switch is on."""
    sim.presets[1] = dict(sim.routes)
    client = await make_client(sim)
    try:
        assert client.preset_contents == {}
        assert not any(line.startswith("#PRST-VID?") for line in sim.log)
    finally:
        await client.async_stop()


async def test_preset_contents_read_when_switched_on(sim: Vs44hnSim) -> None:
    """Switching on reads every filled preset; a store marks them stale so the next refresh re-reads."""
    sim.presets[1] = {1: 2, 2: 2, 3: 3, 4: 4}
    client = await make_client(sim)
    try:
        client.set_preset_reading(True, 5)
        await until(lambda: 1 in client.preset_contents)
        assert client.preset_contents[1].video == {1: 2, 2: 2, 3: 3, 4: 4}
        assert client.preset_contents_time is not None
        await client.async_set_route(1, 4)
        await client.async_store_preset(2)
        await until(lambda: 2 in client.preset_contents)
        assert client.preset_contents[2].video[1] == 4
        client.set_preset_reading(False, 5)
        assert client.preset_contents == {} and client.preset_contents_time is None
    finally:
        await client.async_stop()


async def test_changes_refused_while_reading(sim: Vs44hnSim) -> None:
    """While the contents are being read a change is refused with a clear message (not queued)."""
    client = await make_client(sim)
    try:
        client.reading_presets = True
        for call in (
            client.async_set_route(1, 2),
            client.async_set_lock(True),
            client.async_store_preset(1),
            client.async_recall_preset(1),
            client.async_restart(),
            client.async_factory_reset(),
        ):
            with pytest.raises(KramerCommandError, match="currently reading presets"):
                await call
        assert not any(line.startswith(("#VID 1>2", "#LOCK-FP 1", "#PRST-STO", "#RESET")) for line in sim.log)
    finally:
        await client.async_stop()


async def test_line_buffer_is_capped(sim: Vs44hnSim) -> None:
    """A flood of data with no line end cannot grow the buffer without limit, and later lines still work."""
    client = await make_client(sim)
    try:
        for writer in sim.writers:
            writer.write(b"x" * 20000 + b"\r\n")
        await asyncio.sleep(0.1)
        sim.announce("VID 3>1")
        await until(lambda: client.routes[1] == 3)
    finally:
        await client.async_stop()


# ----------------------------------------------------------------------
# EDID
# ----------------------------------------------------------------------


async def test_edid_read_input_and_display(sim: Vs44hnSim) -> None:
    """GEDID and GEDID-EXT replies span several lines; a blank (all FF) display EDID reads as no display."""
    sim.display[3] = 0
    sim.display_edid[3] = None
    client = await make_client(sim, read_edids=True)
    try:
        assert await client.async_read_edid(2) == sim.edid[2]
        assert await client.async_read_display_edid(1) == sim.display_edid[1]
        assert await client.async_read_display_edid(3) is None
        await until(lambda: client.edids.get(1) == sim.edid[1] and 3 in client.display_edids)
        assert client.display_edids[3] is None
    finally:
        await client.async_stop()


async def test_edid_load_and_check(sim: Vs44hnSim) -> None:
    """A load sends 62-byte packets with acknowledgements and the EDID is read back."""
    new = make_edid("Yamaha", 1920, 1080)
    client = await make_client(sim)
    try:
        await client.async_load_edid(2, new)
        assert sim.edid[2] == new
        await until(lambda: client.edids.get(2) == new)
        assert not client.edid_busy
    finally:
        await client.async_stop()


async def test_edid_load_retries_then_succeeds(sim: Vs44hnSim) -> None:
    """A refused load is tried again (the first text sent afterwards is refused, then the unit is normal)."""
    new = make_edid("Retry")
    sim.fail_loads = 2
    client = await make_client(sim)
    try:
        await client.async_load_edid(1, new)
        assert sim.edid[1] == new
    finally:
        await client.async_stop()


async def test_edid_load_gives_up_after_three_tries(sim: Vs44hnSim) -> None:
    """After three refusals the error says so and the input keeps its previous EDID."""
    before = sim.edid[1]
    sim.fail_loads = 99
    client = await make_client(sim)
    try:
        with pytest.raises(KramerCommandError, match="three tries|3 tries"):
            await client.async_load_edid(1, make_edid("Never"))
        assert sim.edid[1] == before
        await client.async_set_route(1, 2)  # the unit is usable again straight away
    finally:
        await client.async_stop()


async def test_edid_load_refuses_invalid(sim: Vs44hnSim) -> None:
    """An EDID that fails the checks is never sent."""
    client = await make_client(sim)
    try:
        bad = bytearray(make_edid())
        bad[20] ^= 0xFF
        with pytest.raises(KramerCommandError):
            await client.async_load_edid(1, bytes(bad))
        assert not any(line.startswith("#LDEDID") for line in sim.log)
    finally:
        await client.async_stop()


async def test_edid_copy_and_reset_to_default(sim: Vs44hnSim) -> None:
    """Copy a display's EDID to an input; the default comes from an output with no display."""
    sim.display[4] = 0
    sim.display_edid[4] = None
    client = await make_client(sim)
    try:
        await client.async_copy_display_edid(1, 3)
        assert sim.edid[3] == sim.display_edid[1]
        await client.async_reset_edid_to_default(3)
        assert sim.edid[3] == sim.default_edid
        sim.display[4] = 1
        await client._read_cables()
        sim.display = dict.fromkeys(sim.display, 1)
        client.display = dict.fromkeys(client.display, True)
        sim.display_edid[4] = make_edid("TV4")
        with pytest.raises(KramerCommandError, match="Restore a backup"):
            await client.async_reset_edid_to_default(3)
    finally:
        await client.async_stop()


async def test_refresh_is_held_back_during_a_load(sim: Vs44hnSim) -> None:
    """No other command reaches the unit between #LDEDID and the final OK."""
    client = await make_client(sim)
    try:
        sim.log.clear()
        load = asyncio.create_task(client.async_load_edid(1, make_edid("Quiet")))
        await asyncio.sleep(0.05)
        route = asyncio.create_task(client.async_set_route(1, 3))
        await asyncio.gather(load, route)
        order = [line for line in sim.log if line.startswith(("#LDEDID", "#VID 3", "#GEDID"))]
        assert order.index("#LDEDID 1,256") < order.index("#GEDID 1") < [i for i, line in enumerate(order) if line.startswith("#VID")][0]
    finally:
        await client.async_stop()


def test_supported_modes_and_audio() -> None:
    """Video modes and audio formats are read from the extension block."""
    from custom_components.kramer.edid import max_pcm_channels, supported_audio, supported_video

    edid = make_edid()
    assert supported_video(edid) == ["1920x1080p: 24, 50, 60 Hz", "1280x720p: 50, 60 Hz"]
    assert supported_audio(edid) == ["LPCM 2ch"]
    assert max_pcm_channels(edid) == 2
    assert supported_video(bytes(256)) == []


async def test_blank_display_edid_is_asked_again_without_writing(sim: Vs44hnSim, monkeypatch) -> None:
    """A display in standby gives no EDID; when it turns on the next read shows it, and only reads are sent."""
    monkeypatch.setattr("custom_components.kramer.protocol3000.EDID_WATCH_TICK", 0.05)
    sim.display_edid[3] = None
    client = await make_client(sim, read_edids=True, edid_blank_seconds=0.2)
    try:
        await until(lambda: 3 in client.display_edids, 10)
        assert client.display_edids[3] is None
        sim.display_edid[3] = make_edid("TV3")
        await until(lambda: client.display_edids.get(3) is not None, 10)
        assert not any(
            line.startswith(("#LDEDID", "#CPEDID", "#FACTORY", "#RESET")) or (line.startswith("#VID ") and ">" in line)
            for line in sim.log
        )
    finally:
        await client.async_stop()
