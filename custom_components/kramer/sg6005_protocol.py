"""Client for the Kramer SG-6005 black burst / colour bar / sync generator.

The unit is reached over TCP through a serial bridge (9600 baud, 8 data bits, no parity, 1 stop bit). Every message
is four bytes in the Protocol 2000 layout:

    instruction, data + 0x80, extended data + 0x80, 0x90 + A0

Data and extended data are 8-bit numbers: bit 7 of each is carried in the last byte (bit 5 for data, bit 6 for
extended data). A0 is the unit's address bit. Replies set bit 6 of the first byte.

Instructions used: 0 reset (data 0 initialise, data 1 factory defaults), 1 read a switch's status, 2 write a switch's
status, 3 press a switch, 4 / 5 read a value's low / high byte, 6 write a value's low byte, 61 identify, 16 error
(always the unit's answer to something it does not accept). The instructions that write the unit's encoder, decoder
and EEPROM are never used.

Behaviour seen on a real unit, which this client allows for:
 * a read is answered with 0x90 in the last byte; a write, a press and an error with 0x80;
 * writing only the low byte of a value is exact and keeps its high byte. Writing a high byte clears the low byte
   and can only set bits in the high byte, so it is never done: a value is changed by writing its low byte, and moved
   into another 256-count window by writing the low byte to the edge and pressing "+" or "-" once;
 * values wrap round at the length of a line and are not clamped over serial, so this client keeps them in range;
 * presses that arrive less than about 40 ms apart, or right after the unit has sent something, are dropped, so
   presses are spaced out and the result is read afterwards;
 * black burst delays can only be selected on the unit while genlock is on;
 * a setting changed on the front panel is announced as a low-byte write, so both bytes are read again.

This module has no Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from datetime import UTC, datetime

from .protocol import (
    QUARANTINE_AFTER,
    KramerCommandError,
    KramerConnectionError,
    KramerTimeoutError,
    _close,
    _enable_keepalive,
)
from .sg6005_defs import (
    BAR_PATTERNS,
    DELAYS,
    IDENTIFY_VERSION,
    INSTR_ERROR,
    INSTR_IDENTIFY,
    INSTR_PRESS,
    INSTR_READ_LS,
    INSTR_READ_MS,
    INSTR_READ_STATUS,
    INSTR_RESET,
    INSTR_WRITE_LS,
    INSTR_WRITE_STATUS,
    NTSC,
    PAL,
    SW_GENLOCK,
    SW_NTSC,
    SW_PAL,
    VALUE_BAR,
    VALUE_MATTE_BY,
    VALUE_MATTE_RY,
    VALUE_MATTE_Y,
    Delay,
    count_to_display,
    display_to_count,
    firmware_text,
    max_count,
    value_number,
)

_LOGGER = logging.getLogger(__name__)

RESPONSE_BIT = 0x40  # set in the first byte of everything the unit sends
PRESS_GAP = 0.06  # seconds between presses (the unit drops presses that come sooner)
GENLOCK_WAIT = 2.5  # the unit echoes a genlock change after about 0.4 s
STANDARD_WAIT = 2.0  # and a change of standard after about 0.2 s
INITIALISE_WAIT = 6.0
FACTORY_WAIT = 12.0  # a factory reset is answered after about 4.5 s

MATTE_VALUES = {"matte_y": VALUE_MATTE_Y, "matte_ry": VALUE_MATTE_RY, "matte_by": VALUE_MATTE_BY}


class Sg6005CommandError(KramerCommandError):
    """The unit did not accept a command."""


class Sg6005RefusedError(Sg6005CommandError):
    """The command cannot be carried out in the unit's present state; the message says why."""


def frame(instruction: int, data: int, extended: int, a0: int) -> bytes:
    """Build one message. Bit 7 of the data and extended data are carried in the last byte."""
    return bytes(
        [
            instruction & 63,
            0x80 | (data & 127),
            0x80 | (extended & 127),
            0x90 | (a0 & 1) | (0x20 if data & 128 else 0) | (0x40 if extended & 128 else 0),
        ]
    )


def decode(message: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Return (instruction, data, extended data, A0) from a message the unit sent."""
    first, second, third, fourth = message
    data = (second & 127) | (0x80 if fourth & 0x20 else 0)
    extended = (third & 127) | (0x80 if fourth & 0x40 else 0)
    return first & 63, data, extended, fourth & 1


def parse_frames(buffer: bytearray) -> list[tuple[int, int, int, int]]:
    """Take complete messages off the front of the buffer (resynchronising on stray bytes)."""
    found: list[tuple[int, int, int, int]] = []
    i = 0
    while i < len(buffer):
        if buffer[i] >= 128:
            i += 1  # a message starts with a byte whose top bit is clear
            continue
        if i + 3 >= len(buffer):
            break  # the rest of this message has not arrived yet
        if buffer[i + 1] >= 128 and buffer[i + 2] >= 128 and buffer[i + 3] >= 128:
            found.append((buffer[i], buffer[i + 1], buffer[i + 2], buffer[i + 3]))
            i += 4
        else:
            i += 1
    del buffer[:i]
    return found


async def async_probe_sg6005(host: str, port: int, a0: int = 0, timeout: float = 5.0) -> str:
    """Connect and ask for the software version; return it (for example "1.3").

    Raises KramerConnectionError if the connection fails and KramerTimeoutError if connected but the unit stays silent.
    """
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, TimeoutError) as err:
        raise KramerConnectionError(f"Cannot connect to {host}:{port}: {err}") from err
    try:
        writer.write(frame(INSTR_IDENTIFY, IDENTIFY_VERSION, 0, a0))
        await writer.drain()
        buffer = bytearray()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise KramerTimeoutError("No reply from the unit")
            try:
                chunk = await asyncio.wait_for(reader.read(256), remaining)
            except TimeoutError as err:
                raise KramerTimeoutError("No reply from the unit") from err
            if not chunk:
                raise KramerConnectionError("Connection closed by the other end")
            buffer.extend(chunk)
            for message in parse_frames(buffer):
                instruction, data, extended, address = decode(message)
                if instruction == INSTR_IDENTIFY and address == (a0 & 1):
                    return firmware_text(data, extended)
    except OSError as err:
        raise KramerConnectionError(str(err)) from err
    finally:
        await _close(writer)


class Sg6005Client:
    """Keeps one connection to an SG-6005 and tracks its settings."""

    def __init__(
        self,
        host: str,
        port: int,
        a0: int = 0,
        *,
        refresh_interval: float = 60.0,
        retry_interval: float = 10.0,
        reconnect_delay: float = 5.0,
        request_timeout: float = 1.5,
    ) -> None:
        """Initialise the client (nothing connects until async_start)."""
        self._host = host
        self._port = port
        self._a0 = a0 & 1
        self._refresh_interval = refresh_interval
        self._retry_interval = retry_interval
        self._reconnect_delay = reconnect_delay
        self._request_timeout = request_timeout

        self._task: asyncio.Task | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._pending: tuple[int, int, asyncio.Future] | None = None
        self._last_traffic = 0.0
        self._strikes: dict[str, int] = {}
        self.quarantined: set[str] = set()  # reads left out because they never get an answer
        self.unmatched: dict[str, str] = {}  # what the unit said instead, by request
        self._listeners: list[Callable[[], None]] = []
        self._refresh_event = asyncio.Event()
        self._ready = asyncio.Event()
        self._full_refresh = True
        self._dirty: set[str] = set()  # settings (by key) to read again after a front-panel change
        self._status_dirty = False

        self.available = False
        self.standard: str | None = None
        self.genlock: bool | None = None
        self.counts: dict[str, int] = {}  # delay key -> count, for the standard and genlock state in use
        self.counts_genlock: dict[str, bool] = {}  # the genlock state a count was read under (SCH differs)
        self.bar: int | None = None
        self.matte: dict[str, int] = {}
        self.firmware: str | None = None
        self.last_reply: datetime | None = None
        self.last_error: str | None = None
        self.last_error_time: datetime | None = None

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------

    @property
    def host(self) -> str:
        """Return the bridge's address."""
        return self._host

    def add_listener(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Register a callback for any state change; returns a remover."""
        self._listeners.append(callback)

        def remove() -> None:
            if callback in self._listeners:
                self._listeners.remove(callback)

        return remove

    def _notify(self) -> None:
        for callback in list(self._listeners):
            try:
                callback()
            except Exception:
                _LOGGER.exception("Error in state listener")

    def _set_available(self, available: bool) -> None:
        if self.available != available:
            self.available = available
            _LOGGER.debug("SG-6005 %s:%s available=%s", self._host, self._port, available)
            self._notify()

    def _record_error(self, message: str) -> None:
        self.last_error = message
        self.last_error_time = datetime.now(UTC)

    def delay_available(self, key: str) -> bool:
        """Return whether the unit is answering and has given a count for this setting."""
        return self.available and key in self.counts and self.standard is not None

    def display(self, delay: Delay) -> float | None:
        """Return the setting as the unit's display shows it (microseconds, lines or degrees)."""
        count = self.counts.get(delay.key)
        if count is None or self.standard is None:
            return None
        return count_to_display(delay, count, self.standard, self.under_genlock(delay))

    def under_genlock(self, delay: Delay) -> bool:
        """Return whether the SCH count in hand belongs to the genlock set (it follows the front panel)."""
        return bool(self.genlock) if delay.key == "sch" else False

    @property
    def refresh_interval(self) -> float:
        """Return the seconds between full refreshes."""
        return self._refresh_interval

    def set_refresh_interval(self, seconds: float) -> None:
        """Change the refresh interval; takes effect straight away."""
        self._refresh_interval = float(seconds)
        self._refresh_event.set()
        self._notify()

    def async_request_refresh(self) -> None:
        """Ask for a full refresh as soon as possible."""
        self._full_refresh = True
        self._refresh_event.set()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def async_start(self) -> None:
        """Start the background connection task."""
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def async_wait_ready(self, timeout: float) -> bool:
        """Wait for the first successful full refresh; False on timeout."""
        try:
            await asyncio.wait_for(self._ready.wait(), timeout)
        except TimeoutError:
            return False
        return True

    async def async_stop(self) -> None:
        """Stop the background task and close the connection."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await _close(self._writer)
        self._writer = None

    # ------------------------------------------------------------------
    # Low-level requests (the caller holds the lock)
    # ------------------------------------------------------------------

    def _send(self, data: bytes) -> None:
        writer = self._writer
        if writer is None or writer.is_closing():
            raise KramerConnectionError("Not connected")
        writer.write(data)
        self._last_traffic = asyncio.get_running_loop().time()

    async def _request(
        self,
        instruction: int,
        data: int,
        extended: int = 0,
        *,
        wait: float | None = None,
        retry: bool = True,
        what: str = "",
    ) -> int:
        """Send one message and wait for its answer; returns the answer's extended data.

        ``what`` says in words what the message is for, and is added to the no-reply message.
        """
        suffix = f" ({what})" if what else ""
        timeout = wait if wait is not None else self._request_timeout
        attempts = 2 if retry else 1
        for attempt in range(attempts):
            loop = asyncio.get_running_loop()
            future: asyncio.Future = loop.create_future()
            self._pending = (instruction, data, future)
            try:
                self._send(frame(instruction, data, extended, self._a0))
                return await asyncio.wait_for(future, timeout)
            except TimeoutError as err:
                if attempt + 1 >= attempts:
                    self.unmatched[what or "request"] = "(nothing)"
                    raise KramerTimeoutError(f"No reply from the device{suffix}") from err
            finally:
                self._pending = None
        raise KramerTimeoutError(f"No reply from the device{suffix}")  # pragma: no cover

    async def _press(self, switch: int) -> None:
        """Press a switch, with a gap before and after (the unit drops presses that come too close together)."""
        loop = asyncio.get_running_loop()
        gap = PRESS_GAP - (loop.time() - self._last_traffic)
        if gap > 0:
            await asyncio.sleep(gap)
        self._send(frame(INSTR_PRESS, switch, 0, self._a0))
        await asyncio.sleep(PRESS_GAP)

    async def _read_status(self, switch: int, what: str) -> bool:
        return bool(await self._request(INSTR_READ_STATUS, switch, what=what))

    async def _read_count(self, number: int, two_bytes: bool, what: str) -> int:
        low = await self._request(INSTR_READ_LS, number, what=f"reading {what}")
        if not two_bytes:
            return low
        high = await self._request(INSTR_READ_MS, number, what=f"reading {what}")
        return (high << 8) | low

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    async def async_set_standard(self, standard: str) -> None:
        """Switch between PAL and NTSC (the settings shown change with it, so everything is read again)."""
        if standard not in (PAL, NTSC):
            raise Sg6005CommandError(f"There is no video standard called {standard}")
        async with self._lock:
            switch = SW_PAL if standard == PAL else SW_NTSC
            await self._request(
                INSTR_WRITE_STATUS, switch, 1, wait=STANDARD_WAIT, what=f"setting the video standard to {standard}"
            )
            self.standard = standard
            self.counts.clear()
            self.counts_genlock.clear()
            self._notify()
        self.async_request_refresh()

    async def async_set_genlock(self, on: bool) -> None:
        """Turn genlock on or off (SCH has its own settings for each, so they are read again)."""
        async with self._lock:
            await self._request(
                INSTR_WRITE_STATUS,
                SW_GENLOCK,
                1 if on else 0,
                wait=GENLOCK_WAIT,
                what=f"turning genlock {'on' if on else 'off'}",
            )
            self.genlock = on
            self._notify()
        self.async_request_refresh()

    async def async_set_bar(self, pattern: int) -> None:
        """Choose the colour bar pattern (0 to 12)."""
        if pattern not in BAR_PATTERNS:
            raise Sg6005CommandError(f"There is no colour bar pattern {pattern}")
        async with self._lock:
            echoed = await self._request(INSTR_WRITE_LS, VALUE_BAR, pattern, what=f"setting the colour bar to {BAR_PATTERNS[pattern]}")
            self.bar = echoed
            self._notify()

    async def async_set_matte(self, key: str, value: int) -> None:
        """Set one component of the colour matte (0 to 255)."""
        if key not in MATTE_VALUES:
            raise Sg6005CommandError(f"There is no matte component {key}")
        wanted = max(0, min(255, int(value)))
        async with self._lock:
            echoed = await self._request(INSTR_WRITE_LS, MATTE_VALUES[key], wanted, what=f"setting {key.replace('_', ' ')}")
            self.matte[key] = echoed
            self._notify()

    async def async_set_delay(self, delay: Delay, shown: float) -> None:
        """Set a delay or phase to a value as the unit's display shows it."""
        async with self._lock:
            standard = self._need_standard()
            genlock = self.under_genlock(delay)
            target = display_to_count(delay, shown, standard, genlock)
            await self._move_to(delay, target)

    async def async_step_delay(self, delay: Delay, direction: int) -> None:
        """Move a delay or phase one step on the display (direction +1 shows a larger number, -1 a smaller one)."""
        async with self._lock:
            standard = self._need_standard()
            current = self.counts.get(delay.key)
            if current is None:
                raise Sg6005CommandError("The device has not reported the present value yet")
            # A larger displayed number is a larger count for H sync, V sync and SCH, and a smaller one for black burst.
            sign = -1 if delay.raised_by != 10 else 1
            target = current + direction * sign
            if not 0 <= target <= max_count(delay, standard):
                raise Sg6005RefusedError(
                    f"{delay.name} is already at the end of its range, so it cannot be moved "
                    f"{'up' if direction > 0 else 'down'} any further"
                )
            await self._move_to(delay, target)

    async def async_reset_defaults(self) -> None:
        """Send the unit's factory-defaults command, then read everything again."""
        async with self._lock:
            await self._request(INSTR_RESET, 1, 0, wait=FACTORY_WAIT, retry=False, what="resetting to the factory defaults")
            self.counts.clear()
            self.counts_genlock.clear()
        self.async_request_refresh()

    def _need_standard(self) -> str:
        if self.standard is None:
            raise Sg6005CommandError("The device has not reported its video standard yet")
        return self.standard

    # ------------------------------------------------------------------
    # Writing a count (the caller holds the lock)
    # ------------------------------------------------------------------

    async def _move_to(self, delay: Delay, target: int) -> None:
        standard = self._need_standard()
        genlock = bool(self.genlock)
        number = value_number(delay, standard, genlock if delay.key == "sch" else False)
        target = max(0, min(max_count(delay, standard), target))
        what = f"setting {delay.name}"
        current = self.counts.get(delay.key)
        if delay.two_bytes and current is None:
            current = await self._read_count(number, True, delay.name)
        if delay.two_bytes and current is not None and (target >> 8) != (current >> 8):
            await self._cross_windows(delay, number, current, target)
        echoed = await self._request(INSTR_WRITE_LS, number, target & 255, what=what)
        if echoed != (target & 255):
            message = f"The device did not accept that value (it kept {echoed}) ({what})"
            self._record_error(message)
            raise Sg6005CommandError(message)
        # The high byte is not part of the echo and is kept by a low-byte write, so read the result back.
        self.counts[delay.key] = await self._read_count(number, delay.two_bytes, delay.name)
        self.counts_genlock[delay.key] = genlock
        self._notify()

    async def _cross_windows(self, delay: Delay, number: int, current: int, target: int) -> None:
        """Move a horizontal delay into the 256-count window that holds ``target``.

        The high byte cannot be written, so for each window crossed the low byte is written to the edge and the
        unit's own "+" or "-" is pressed once (the unit carries into the next window itself).
        """
        if delay.needs_genlock and not self.genlock:
            raise Sg6005RefusedError(
                f"{delay.name} can only be moved this far with genlock turned on, because the device only lets "
                "its black burst delays be selected while genlock is on. Turn genlock on first, or choose a "
                "value closer to the present one."
            )
        window = current >> 8
        goal = target >> 8
        what = f"moving {delay.name}"
        await self._press(delay.switch)  # select the function
        try:
            while window != goal:
                up = goal > window
                edge = 255 if up else 0
                await self._request(INSTR_WRITE_LS, number, edge, what=what)
                await self._press(delay.raised_by if up else delay.lowered_by())
                now = await self._read_count(number, True, delay.name)
                expected = (window + 1) << 8 if up else ((window - 1) << 8) | 255
                if now != expected:
                    # One more try: a press right after the unit sent something can be dropped.
                    await self._press(delay.raised_by if up else delay.lowered_by())
                    now = await self._read_count(number, True, delay.name)
                    if now != expected:
                        self.counts[delay.key] = now
                        message = f"The device did not move {delay.name} into the next range (it reads {now})"
                        self._record_error(message)
                        raise Sg6005CommandError(message)
                window = now >> 8
                self.counts[delay.key] = now
        finally:
            with contextlib.suppress(KramerTimeoutError, KramerConnectionError):
                await self._request(INSTR_WRITE_STATUS, delay.switch, 0, retry=False, what=what)  # deselect it

    # ------------------------------------------------------------------
    # Background task
    # ------------------------------------------------------------------

    async def _run(self) -> None:
        """Connect, refresh and listen; reconnect forever if it drops."""
        while True:
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug("Connection to %s:%s lost: %s", self._host, self._port, err)
            self._set_available(False)
            await asyncio.sleep(self._reconnect_delay)

    async def _session(self) -> None:
        """One connection from open to close."""
        _LOGGER.debug("Connecting to %s:%s", self._host, self._port)
        reader, writer = await asyncio.wait_for(asyncio.open_connection(self._host, self._port), 10)
        self._writer = writer
        _enable_keepalive(writer)
        reader_task = asyncio.create_task(self._read_loop(reader))
        self._full_refresh = True
        try:
            while True:
                try:
                    await self._work()
                except KramerTimeoutError:
                    _LOGGER.debug("Device is not answering; will retry")
                    self._set_available(False)

                interval = self._refresh_interval if self.available else self._retry_interval
                self._refresh_event.clear()
                if not self._dirty and not self._status_dirty and not self._full_refresh:
                    waiter = asyncio.create_task(self._refresh_event.wait())
                    try:
                        await asyncio.wait({reader_task, waiter}, timeout=interval, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        waiter.cancel()
                    if not self._refresh_event.is_set() and not reader_task.done():
                        self._full_refresh = True  # the interval ran out
                if reader_task.done():
                    reader_task.result()
                    raise KramerConnectionError("Connection closed")
        finally:
            reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reader_task
            pending = self._pending
            if pending and not pending[2].done():
                pending[2].set_exception(KramerConnectionError("Connection closed"))
            await _close(writer)
            self._writer = None

    async def _work(self) -> None:
        """Do whatever reading is due: a full refresh, or just what changed on the front panel."""
        if self._full_refresh:
            self._full_refresh = False
            self._dirty.clear()
            self._status_dirty = False
            await self._refresh()
            return
        if self._status_dirty:
            self._status_dirty = False
            async with self._lock:
                if await self._read_state():
                    self._full_refresh = True  # what the settings mean has changed, so read them all again
            self._notify()
        while self._dirty:
            key = min(self._dirty)
            self._dirty.discard(key)
            async with self._lock:
                await self._read_one(key)
            self._notify()

    async def _read_state(self) -> bool:
        """Read the video standard and whether genlock is on; return whether either one has changed."""
        pal = await self._read_status(SW_PAL, "reading the video standard")
        ntsc = await self._read_status(SW_NTSC, "reading the video standard")
        genlock = await self._read_status(SW_GENLOCK, "reading genlock")
        standard = PAL if pal else NTSC if ntsc else self.standard
        changed = (self.standard is not None and standard != self.standard) or (
            self.genlock is not None and genlock != self.genlock
        )
        if changed:
            self.counts.clear()
            self.counts_genlock.clear()
        self.standard, self.genlock = standard, genlock
        return changed

    async def _read_one(self, key: str) -> None:
        """Read one setting again (by delay key, "bar" or a matte key)."""
        if key == "bar":
            self.bar = await self._request(INSTR_READ_LS, VALUE_BAR, what="reading the colour bar")
        elif key in MATTE_VALUES:
            self.matte[key] = await self._request(INSTR_READ_LS, MATTE_VALUES[key], what=f"reading {key.replace('_', ' ')}")
        else:
            delay = next(d for d in DELAYS if d.key == key)
            standard = self._need_standard()
            genlock = bool(self.genlock) if key == "sch" else False
            self.counts[key] = await self._read_count(value_number(delay, standard, genlock), delay.two_bytes, delay.name)
            self.counts_genlock[key] = bool(self.genlock)

    async def _refresh(self) -> None:
        """Read every setting (and, once per connection, the software version)."""
        timeouts = 0
        answered = False
        suspects: list[str] = []
        async with self._lock:
            await self._read_state()
            if self.standard is None:
                raise KramerTimeoutError("No reply from the device")
            keys = [d.key for d in DELAYS] + ["bar", *MATTE_VALUES]
            for key in keys:
                if self._strikes.get(key, 0) >= QUARANTINE_AFTER:
                    if key not in self.quarantined:
                        self.quarantined.add(key)
                        _LOGGER.warning(
                            "The device did not answer a read of %s %d times in a row: leaving it out of the readings",
                            key,
                            QUARANTINE_AFTER,
                        )
                    continue
                try:
                    await self._read_one(key)
                    timeouts = 0
                    for silent in suspects:
                        self._strikes[silent] = self._strikes.get(silent, 0) + 1
                    suspects.clear()
                    answered = True
                    self._strikes.pop(key, None)
                    self.quarantined.discard(key)
                except KramerTimeoutError:
                    timeouts += 1
                    if answered:
                        self._strikes[key] = self._strikes.get(key, 0) + 1
                    else:
                        suspects.append(key)
                    if timeouts >= 3:
                        raise
            if self.firmware is None:
                await self._read_identity()
        self._set_available(True)
        self._ready.set()
        self._notify()

    async def _read_identity(self) -> None:
        """Ask the unit its software version (best effort)."""
        try:
            self._pending = None
            loop = asyncio.get_running_loop()
            future: asyncio.Future = loop.create_future()
            self._pending = (INSTR_IDENTIFY, IDENTIFY_VERSION, future)
            self._send(frame(INSTR_IDENTIFY, IDENTIFY_VERSION, 0, self._a0))
            try:
                major_minor = await asyncio.wait_for(future, self._request_timeout)
            finally:
                self._pending = None
            self.firmware = firmware_text(*major_minor)
        except (TimeoutError, KramerTimeoutError):
            _LOGGER.debug("The device did not answer the request for its software version")

    async def _read_loop(self, reader: asyncio.StreamReader) -> None:
        """Read messages until the connection closes."""
        buffer = bytearray()
        while True:
            chunk = await reader.read(256)
            if not chunk:
                raise KramerConnectionError("Connection closed by the other end")
            buffer.extend(chunk)
            for message in parse_frames(buffer):
                self._handle_frame(message)

    def _handle_frame(self, message: tuple[int, int, int, int]) -> None:
        """Hand a message to whoever is waiting for it, or treat it as a change made on the front panel."""
        _LOGGER.debug("Received %02X %02X %02X %02X", *message)
        instruction, data, extended, address = decode(message)
        if address != self._a0:
            return
        self._last_traffic = asyncio.get_running_loop().time()
        self.last_reply = datetime.now(UTC)
        pending = self._pending
        waiting = pending is not None and not pending[2].done()
        if instruction == INSTR_ERROR:
            if waiting:
                message_text = "The device refused the command"
                self._record_error(message_text)
                pending[2].set_exception(Sg6005CommandError(message_text))  # type: ignore[index]
            return
        # An identify answer carries the answer in its data field, so only its instruction is matched.
        if waiting and pending[0] == instruction and (instruction == INSTR_IDENTIFY or pending[1] == data):  # type: ignore[index]
            if instruction == INSTR_IDENTIFY:
                pending[2].set_result((data, extended))  # type: ignore[index]
            else:
                pending[2].set_result(extended)  # type: ignore[index]
            return
        if self._lock.locked():
            return  # something this client did caused it; the caller reads the result itself
        # Something changed on the front panel.
        if instruction == INSTR_WRITE_STATUS and data in (SW_PAL, SW_NTSC, SW_GENLOCK):
            self._status_dirty = True
            self._refresh_event.set()
        elif instruction == INSTR_WRITE_LS:
            key = self._key_of(data)
            if key is not None:
                self._dirty.add(key)  # only the low byte is announced, so both are read again
                self._refresh_event.set()

    def _key_of(self, number: int) -> str | None:
        """Return which setting a value number belongs to (for the standard and genlock state in use)."""
        if self.standard is None:
            return None
        if number == VALUE_BAR:
            return "bar"
        for key, value in MATTE_VALUES.items():
            if number == value:
                return key
        for delay in DELAYS:
            if number in (value_number(delay, self.standard, False), value_number(delay, self.standard, True)):
                if delay.key == "sch" and number != value_number(delay, self.standard, bool(self.genlock)):
                    continue
                return delay.key
        return None
