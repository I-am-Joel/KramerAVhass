"""Kramer Protocol 3000 client (text commands over Ethernet).

Protocol 3000 sends one text command per line, for example ``#VID 1>2<CR>`` (route input 1 to
output 2). The device answers ``~01@VID 1>2<CR><LF>``. It also announces things on its own: a
front-panel route, preset store or recall, a lock change, a signal appearing or disappearing on an
input, a display being connected or removed on an output, and a restart. This client listens for those so
the entities update at once, and still reads everything on a refresh as a safety net.

Findings from a VS-44HN (firmware 04.00.00.0000, Protocol 3000 version 1.08) that shape this module:

* the machine number in ``#nn@`` is not needed over Ethernet, so it is never sent;
* the manual asks for 200 ms between commands, so a command waits until that has passed;
* spacing in replies varies (``1>1, 1>2`` or ``1>1,1>2``; ``INFO-IO: IN 4`` has a colon), so replies are parsed loosely;
* an error is ``~01@ERR002`` (not available) or ``~01@VID ERR003`` (out of range);
* a reading of a preset that is empty answers ``ERR003``;
* a restart sends a start-up banner and the current routes without the ``~01@`` prefix.

This module has no Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from .edid import (
    EDID_SIZE,
    EdidError,
    build_packets,
    is_blank,
    parse_edid_reply,
    validate,
)
from .protocol import (
    QUARANTINE_AFTER,
    KramerCommandError,
    KramerConnectionError,
    KramerClient,
    KramerError,
    KramerTimeoutError,
    PresetContents,
    _close,
)

_LOGGER = logging.getLogger(__name__)

MIN_GAP = 0.2  # seconds the manual asks for between commands
MAX_BUFFER = 4096  # most bytes kept while waiting for a line end
SLOW_TIMEOUT = 8.0  # a restart or factory reset can take a few seconds to answer
EDID_READ_TIMEOUT = 5.0  # reading an EDID takes about a second
EDID_STEP_TIMEOUT = 3.0  # most time to wait for each step of an EDID load
EDID_LOAD_TRIES = 3
DEFAULT_EDID_BLANK_SECONDS = 30  # how often an output whose display gave no EDID is asked again
DEFAULT_EDID_ALL_MINUTES = 30  # how often every EDID is read again
EDID_WATCH_TICK = 5.0  # how often the watcher looks at the clock

_PAIR = re.compile(r"(\d+)\s*>\s*(\d+|\*)")
_LINE = re.compile(r"^~(\d+)@(.*)$")
_ERROR = re.compile(r"^ERR\s*0*(\d+)", re.IGNORECASE)

_ERROR_TEXT = {
    1: "the command or its parameters were not valid",
    2: "the command is not available",
    3: "a value was out of range",
}


@dataclass(frozen=True)
class Reply:
    """One line from the device, split into its parts."""

    text: str
    name: str  # the command it answers or announces ("VID"), or "" for a bare error
    args: str  # everything after the name
    error: int | None  # the error number if the line carries one


def parse_line(line: str) -> Reply | None:
    """Split a line from the device (``~01@VID 1>2``) into name and arguments; None for an empty line."""
    text = line.strip()
    if not text:
        return None
    match = _LINE.match(text)
    body = match.group(2).strip() if match else text
    error = _ERROR.match(body)
    if error:
        return Reply(text, "", "", int(error.group(1)))
    name, _, args = body.partition(" ")
    name = name.rstrip(":")
    args = args.strip()
    error = _ERROR.match(args)
    return Reply(text, name, args, int(error.group(1)) if error else None)


def parse_pairs(args: str) -> list[tuple[int, str]]:
    """Return the ``in>out`` pairs in a reply as (input, output) with the output left as text (it may be ``*``)."""
    return [(int(i), o) for i, o in _PAIR.findall(args)]


def describe_error(code: int) -> str:
    """Say what an error number means, in words."""
    return _ERROR_TEXT.get(code, f"error {code}")


def parse_numbers(args: str) -> list[int]:
    """Return the whole numbers in a reply (``1, 0`` gives [1, 0])."""
    return [int(n) for n in re.findall(r"\d+", args)]


def parse_counts(info_io: str, info_prst: str) -> tuple[int | None, int | None, int | None]:
    """Return (inputs, outputs, presets) from the replies to INFO-IO? and INFO-PRST?; None where not given."""
    io = re.search(r"IN\s*(\d+)\D+OUT\s*(\d+)", info_io, re.IGNORECASE)
    prst = re.search(r"VID\s*(\d+)", info_prst, re.IGNORECASE)
    return (
        int(io.group(1)) if io else None,
        int(io.group(2)) if io else None,
        int(prst.group(1)) if prst else None,
    )


async def _ask(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, command: str, name: str, timeout: float
) -> Reply:
    """Send one command on a fresh connection and return the reply with this name (used by the setup checks)."""
    writer.write(f"#{command}\r".encode())
    await writer.drain()
    buffer = bytearray()
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while True:
        remaining = end - loop.time()
        if remaining <= 0:
            raise KramerTimeoutError(f"No reply to {command}")
        try:
            chunk = await asyncio.wait_for(reader.read(256), remaining)
        except TimeoutError as err:
            raise KramerTimeoutError(f"No reply to {command}") from err
        if not chunk:
            raise KramerConnectionError("Connection closed")
        buffer.extend(chunk)
        for raw in re.split(rb"[\r\n]+", bytes(buffer)):
            reply = parse_line(raw.decode("ascii", errors="replace"))
            if reply is not None and reply.name == name:
                return reply
        if len(buffer) > MAX_BUFFER:
            del buffer[:-MAX_BUFFER]


async def async_probe_3000(host: str, port: int, timeout: float = 5.0) -> dict[str, object]:
    """Connect and ask for the protocol version, model name and (if given) the size; return what was found.

    The result has "model" (text or None), "inputs", "outputs" and "presets" (numbers or None).
    Raises KramerConnectionError if the connection fails and KramerTimeoutError if the device stays
    silent or does not answer in Protocol 3000.
    """
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, TimeoutError) as err:
        raise KramerConnectionError(f"Cannot connect to {host}:{port}: {err}") from err
    try:
        reply = await _ask(reader, writer, "PROT-VER?", "PROT-VER", timeout)
        if reply.error is not None or "3000" not in reply.args:
            raise KramerCommandError("The device did not report Protocol 3000")
        found: dict[str, object] = {"model": None, "inputs": None, "outputs": None, "presets": None}

        async def optional(command: str, name: str) -> str:
            await asyncio.sleep(MIN_GAP)
            try:
                answer = await _ask(reader, writer, command, name, 2.0)
            except KramerError:
                return ""
            return "" if answer.error is not None else answer.args

        found["model"] = (await optional("MODEL?", "MODEL")).strip() or None
        inputs, outputs, presets = parse_counts(await optional("INFO-IO?", "INFO-IO"), await optional("INFO-PRST?", "INFO-PRST"))
        found.update({"inputs": inputs, "outputs": outputs, "presets": presets})
        return found
    except OSError as err:
        raise KramerConnectionError(str(err)) from err
    finally:
        await _close(writer)


class Kramer3000Client(KramerClient):
    """Keeps one connection to a Protocol 3000 matrix and tracks its state."""

    def __init__(
        self,
        host: str,
        port: int,
        inputs: int,
        outputs: int,
        *,
        preset_slots: int = 0,
        refresh_interval: float = 60.0,
        retry_interval: float = 10.0,
        reconnect_delay: float = 5.0,
        request_timeout: float = 1.5,
        supports_lock: bool = True,
        read_edids: bool = True,
        edid_blank_seconds: float = DEFAULT_EDID_BLANK_SECONDS,
        edid_all_minutes: float = DEFAULT_EDID_ALL_MINUTES,
    ) -> None:
        """Initialise the client (nothing connects until async_start)."""
        super().__init__(
            host,
            port,
            1,
            inputs,
            outputs,
            supports_modes=False,
            preset_slots=preset_slots,
            refresh_interval=refresh_interval,
            retry_interval=retry_interval,
            reconnect_delay=reconnect_delay,
            request_timeout=request_timeout,
            supports_lock=supports_lock,
        )
        self.audio_supported = False
        self.signal: dict[int, bool] = {}
        self.display: dict[int, bool] = {}
        self.signal_supported: bool | None = None
        self.display_supported: bool | None = None
        self._last_send = 0.0
        # EDIDs: what the unit holds for each input, and what each connected display reported
        self.edids: dict[int, bytes] = {}
        self.display_edids: dict[int, bytes | None] = {}
        self.edid_busy = False  # True while an EDID is being loaded
        self._edid_stale_inputs: set[int] = set(range(1, inputs + 1))
        self._edid_stale_outputs: set[int] = set(range(1, outputs + 1))
        self._capture: asyncio.Queue[str] | None = None  # every line goes here while an EDID exchange runs
        self._edid_reader: asyncio.Task | None = None
        self._read_edids = read_edids  # False leaves the EDIDs unread until asked (used by tests)
        self._edid_blank_seconds = float(edid_blank_seconds)
        self._edid_all_seconds = float(edid_all_minutes) * 60
        self._edid_watcher: asyncio.Task | None = None

    # ------------------------------------------------------------------
    # Request / reply plumbing
    # ------------------------------------------------------------------

    async def _request3(
        self,
        command: str,
        name: str,
        extra: Callable[[Reply], bool] | None = None,
        *,
        attempts: int = 2,
        quiet: bool = False,
        what: str | None = None,
        timeout: float | None = None,
    ) -> Reply:
        """Send ``#command`` and wait for the reply that carries ``name`` (or an error).

        A quiet request is one the device may legitimately refuse (feature detection), so a failure is
        not recorded as an error. ``what`` says in words what the request was for.
        """
        suffix = f" ({what})" if what else ""

        def matches(reply: Reply) -> bool:
            if reply.error is not None:
                return reply.name in ("", name)
            return reply.name == name and (extra is None or extra(reply))

        loop = asyncio.get_running_loop()
        async with self._lock:
            for attempt in range(attempts):
                writer = self._writer
                if writer is None or writer.is_closing():
                    raise KramerConnectionError("Not connected")
                wait = MIN_GAP - (loop.time() - self._last_send)
                if wait > 0:
                    await asyncio.sleep(wait)
                future: asyncio.Future = loop.create_future()
                self._pending = (matches, future)
                self._pending_what = what
                try:
                    writer.write(f"#{command}\r".encode())
                    await writer.drain()
                    self._last_send = loop.time()
                    reply = await asyncio.wait_for(future, timeout or self._request_timeout)
                except TimeoutError:
                    _LOGGER.debug("No reply to %s (attempt %s of %s)", command, attempt + 1, attempts)
                    continue
                except OSError as err:
                    raise KramerConnectionError(str(err)) from err
                finally:
                    self._pending = None
                if reply.error is not None:
                    message = f"Unit reported: {describe_error(reply.error)}{suffix}"
                    if not quiet:
                        self._record_error(message)
                    raise KramerCommandError(message)
                self._answers += 1
                return reply
        if not quiet:
            self._record_error(f"No reply from the unit{suffix}")
        raise KramerTimeoutError(f"No reply from the unit{suffix}")

    async def _read3(
        self, key: str, command: str, name: str, *, what: str, quiet: bool = False, extra: Callable[[Reply], bool] | None = None
    ) -> Reply | None:
        """Ask for one value of the refresh; None if this read is being left out (see KramerClient._read)."""
        if self._strikes.get(key, 0) >= QUARANTINE_AFTER:
            if key not in self.quarantined:
                self.quarantined.add(key)
                _LOGGER.warning(
                    "The device did not answer %s %d times in a row: leaving it out of the readings", what, QUARANTINE_AFTER
                )
            return None
        try:
            reply = await self._request3(command, name, extra, quiet=quiet, what=what)
        except KramerTimeoutError:
            if self._answers and not quiet:
                self._strikes[key] = self._strikes.get(key, 0) + 1
            raise
        self._strikes.pop(key, None)
        self.quarantined.discard(key)
        return reply

    async def _read_loop(self, reader: asyncio.StreamReader) -> None:
        """Read lines until the connection closes."""
        buffer = bytearray()
        while True:
            chunk = await reader.read(256)
            if not chunk:
                raise KramerConnectionError("Connection closed by the other end")
            buffer.extend(chunk)
            while (match := re.search(rb"[\r\n]", buffer)) is not None:
                raw = bytes(buffer[: match.start()])
                del buffer[: match.end()]
                self._dispatch_line(raw.decode("ascii", errors="replace"))
            if len(buffer) > MAX_BUFFER:
                del buffer[:-MAX_BUFFER]

    def _dispatch_line(self, line: str) -> None:
        """Hand a line to whoever is waiting for it, or treat it as an announcement."""
        capture = self._capture
        if capture is not None:
            if line.strip():
                capture.put_nowait(line.strip())
            return
        reply = parse_line(line)
        if reply is None:
            return
        _LOGGER.debug("Received %s", reply.text)
        self.last_reply = datetime.now(UTC)
        pending = self._pending
        if pending and not pending[1].done():
            if pending[0](reply):
                pending[1].set_result(reply)
                return
            self.unmatched[self._pending_what or "request"] = reply.text
        self._handle_announcement(reply)

    def _handle_announcement(self, reply: Reply) -> None:
        """Handle something the device said on its own (front-panel use, a restart, a cable change)."""
        name, args = reply.name, reply.args
        if reply.error is not None:
            _LOGGER.debug("Ignoring unrequested error %s", reply.text)
        elif name == "VID":
            self._apply_pairs(args)
        elif name == "LOCK-FP":
            self.locked = args.upper().startswith(("ON", "1"))
            self._notify()
        elif name == "PRST-STO":
            numbers = parse_numbers(args)
            if numbers and 1 <= numbers[0] <= self._preset_slots:
                self.preset_defined = {**self.preset_defined, numbers[0]: True}
                self._contents_stale = True
                self._refresh_event.set()  # read what the presets hold again
                self._notify()
        elif name == "PRST-RCL":
            self._refresh_event.set()  # the routes changed, so read them again
        elif name == "SIGNAL":
            numbers = parse_numbers(args)
            if len(numbers) >= 2 and 1 <= numbers[0] <= self._inputs:
                self.signal = {**self.signal, numbers[0]: numbers[1] == 1}
                self._notify()
        elif name == "DISPLAY":
            numbers = parse_numbers(args)
            if len(numbers) >= 2 and 1 <= numbers[0] <= self._outputs:
                self.display = {**self.display, numbers[0]: numbers[1] == 1}
                if numbers[1] == 1:
                    self._edid_stale_outputs.add(numbers[0])
                    self._refresh_event.set()
                else:
                    self.display_edids = {**self.display_edids, numbers[0]: None}
                self._notify()
        elif "protocol start" in reply.text.lower():
            _LOGGER.debug("The device restarted; refreshing")
            self._mark_edids_stale()
            self._refresh_event.set()
        else:
            _LOGGER.debug("Ignoring %s", reply.text)

    def _apply_pairs(self, args: str) -> None:
        """Record the routes in a VID reply or announcement (an output of * means every output)."""
        for input_number, output in parse_pairs(args):
            self._apply_route(0 if output == "*" else int(output), input_number)
        self._notify()

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    async def async_set_route(self, output: int, input_number: int) -> None:
        """Route an input to one output (output 0 = all outputs). Input 0 disconnects the output."""
        self._check_not_reading()
        if not 0 <= output <= self._outputs:
            raise KramerError(f"Output {output} is out of range")
        if not 0 <= input_number <= self._inputs:
            raise KramerError(f"Input {input_number} is out of range")
        if output == 0 and input_number == 0:
            for each in range(1, self._outputs + 1):
                await self.async_set_route(each, 0)
            return
        target = "*" if output == 0 else str(output)
        await self._request3(
            f"VID {input_number}>{target}",
            "VID",
            lambda r: target == "*" or (input_number, target) in parse_pairs(r.args),
            what=(
                f"disconnecting the video of {'every output' if output == 0 else f'output {output}'}"
                if input_number == 0
                else f"setting the video of {'every output' if output == 0 else f'output {output}'} to input {input_number}"
            ),
        )
        self._apply_route(output, input_number)
        self._notify()

    async def async_set_audio_route(self, output: int, input_number: int) -> None:
        """Refuse: this device's audio always follows its video."""
        raise KramerError("This device has no separate audio routing")

    async def async_set_mode(self, mode: int) -> None:
        """Refuse: this device has no routing modes."""
        raise KramerError("This device has no routing modes")

    async def async_set_lock(self, locked: bool) -> None:
        """Lock or unlock the front panel."""
        self._check_not_reading()
        await self._request3(
            f"LOCK-FP {1 if locked else 0}",
            "LOCK-FP",
            what="locking the front panel" if locked else "unlocking the front panel",
        )
        self.locked = locked
        self._notify()

    async def async_identify(self) -> None:
        """Light every button and indicator on the front panel for a couple of seconds."""
        await self._request3("IDV", "IDV", what="identifying the device")

    async def async_restart(self) -> None:
        """Restart the device. It keeps routes, presets, the lock and EDIDs, and the connection drops for a few seconds."""
        self._check_not_reading()
        await self._request3("RESET", "RESET", what="restarting the device", timeout=SLOW_TIMEOUT)
        self._refresh_event.set()

    async def async_factory_reset(self) -> None:
        """Erase all presets, reset the routes and restore the default EDIDs. The IP address and lock are kept."""
        self._check_not_reading()
        await self._request3("FACTORY", "FACTORY", what="resetting the device to factory settings", timeout=SLOW_TIMEOUT)
        self.preset_defined = dict.fromkeys(range(1, self._preset_slots + 1), False)
        self.preset_contents = {}
        self._contents_stale = True
        self._mark_edids_stale()  # the default EDIDs are back
        self._refresh_event.set()  # read what the presets hold again
        self._notify()

    # ------------------------------------------------------------------
    # Refresh
    # ------------------------------------------------------------------

    async def _refresh(self) -> None:
        """Read the whole state: routes, lock, presets, signal and display."""
        self._answers = 0
        reply = await self._request3("VID? *", "VID", what="reading the video routes")
        routes = {int(output): input_number for input_number, output in parse_pairs(reply.args) if output != "*"}
        if not routes and self._outputs:
            raise KramerTimeoutError("No reply from the unit (reading the video routes)")

        locked = self.locked
        if self.lock_supported is not False:
            try:
                answer = await self._read3(
                    "lock", "LOCK-FP?", "LOCK-FP", what="reading the panel lock", quiet=not self.lock_supported
                )
            except (KramerCommandError, KramerTimeoutError):
                if self.lock_supported:
                    raise
                _LOGGER.debug("Device does not report its lock state")
                self.lock_supported = False
            else:
                if answer is not None:
                    locked = answer.args.upper().startswith(("ON", "1"))
                    self.lock_supported = True

        self.routes = routes
        self.locked = locked
        if self._preset_slots > 0:
            await self._read_preset_list()
        await self._read_cables()
        self._ready.set()
        if not self.available:
            self._set_available(True)
        else:
            self._notify()
        if not self._identity_done:
            await self._read_identity()
        await self._read_preset_contents_if_due()
        self._start_edid_reader()

    async def _read_preset_list(self) -> None:
        """Read which presets are filled (one command)."""
        try:
            answer = await self._read3("presets", "PRST-LST?", "PRST-LST", what="reading the list of filled presets")
        except (KramerCommandError, KramerTimeoutError) as err:
            _LOGGER.debug("Could not read the preset list: %s", err)
            return
        if answer is not None:
            filled = set(parse_numbers(answer.args))
            self.preset_defined = {slot: slot in filled for slot in range(1, self._preset_slots + 1)}
            self._last_preset_scan = asyncio.get_running_loop().time()

    async def _read_cables(self) -> None:
        """Read which inputs have a signal and which outputs have a display connected."""
        for attr, supported, count, command, name, label in (
            ("signal", "signal_supported", self._inputs, "SIGNAL?", "SIGNAL", "signal on input"),
            ("display", "display_supported", self._outputs, "DISPLAY?", "DISPLAY", "display on output"),
        ):
            if getattr(self, supported) is False:
                continue
            found: dict[int, bool] = {}
            for number in range(1, count + 1):
                try:
                    answer = await self._read3(
                        f"{name.lower()}:{number}",
                        f"{command} {number}",
                        name,
                        what=f"reading the {label} {number}",
                        quiet=getattr(self, supported) is not True,
                    )
                except KramerCommandError:
                    if number == 1 and getattr(self, supported) is not True:
                        setattr(self, supported, False)  # this device does not report it
                        found = {}
                        break
                    continue
                except KramerTimeoutError:
                    if getattr(self, supported):
                        raise
                    continue
                if answer is not None:
                    numbers = parse_numbers(answer.args)
                    if len(numbers) >= 2:
                        found[number] = numbers[1] == 1
                        setattr(self, supported, True)
            if found:
                setattr(self, attr, {**getattr(self, attr), **found})

    async def _read_identity(self) -> None:
        """Read the model name, firmware and protocol version once per connection, if the device answers."""
        info: dict[str, object] = {}
        for command, name, key in (
            ("MODEL?", "MODEL", "number"),
            ("VERSION?", "VERSION", "firmware"),
            ("PROT-VER?", "PROT-VER", "protocol_version"),
            ("BUILD-DATE?", "BUILD-DATE", "build_date"),
        ):
            try:
                reply = await self._request3(command, name, quiet=True, what="reading the device identity")
            except (KramerTimeoutError, KramerCommandError) as err:
                _LOGGER.debug("Device did not answer %s: %s", command, err)
                continue
            info[key] = reply.args.strip()
        if info.get("number"):
            info["name_raw"] = info["number"]
            info["suffix"] = ""
        self.identity = info
        self.identity_checked = True
        self._identity_done = True
        self._notify()

    # ------------------------------------------------------------------
    # Stored setups (presets)
    # ------------------------------------------------------------------

    async def _scan_presets_if_due(self, force: bool = False) -> None:
        """Re-read which presets are filled (the refresh already does this every time)."""
        if force and self._preset_slots > 0:
            await self._read_preset_list()
            self._notify()

    async def async_preset_defined(self, slot: int) -> bool:
        """Ask the device whether a preset is filled."""
        self._check_slot(slot)
        answer = await self._request3("PRST-LST?", "PRST-LST", what=f"checking whether preset {slot} is filled")
        filled = set(parse_numbers(answer.args))
        self.preset_defined = {n: n in filled for n in range(1, self._preset_slots + 1)}
        return slot in filled

    async def async_read_preset(self, slot: int) -> PresetContents:
        """Read what a preset holds (one command); an empty preset gives no routes."""
        self._check_slot(slot)
        try:
            answer = await self._request3(
                f"PRST-VID? {slot},*", "PRST-VID", what=f"reading the video of preset {slot}", timeout=3.0
            )
        except KramerCommandError:
            if self.preset_defined.get(slot) is False:
                return PresetContents()
            raise
        video = {int(output): input_number for input_number, output in parse_pairs(answer.args) if output != "*"}
        return PresetContents(video, {})

    async def async_store_preset(self, slot: int, audio_only: bool = False) -> None:
        """Store the present routing in a preset, overwriting whatever is there."""
        self._check_not_reading()
        self._check_slot(slot)
        await self._request3(
            f"PRST-STO {slot}",
            "PRST-STO",
            lambda r: slot in parse_numbers(r.args),
            what=f"storing preset {slot}",
        )
        self.preset_defined[slot] = True
        self._contents_stale = True
        self._refresh_event.set()  # read what the presets hold again
        self._notify()

    async def async_recall_preset(self, slot: int, audio_only: bool = False) -> None:
        """Recall a preset, then read everything the device now holds."""
        self._check_not_reading()
        if not await self.async_preset_defined(slot):
            raise KramerCommandError(f"Preset {slot} is empty")
        await self._request3(
            f"PRST-RCL {slot}",
            "PRST-RCL",
            lambda r: slot in parse_numbers(r.args),
            what=f"recalling preset {slot}",
        )
        await self._refresh()

    # ------------------------------------------------------------------
    # EDIDs
    # ------------------------------------------------------------------
    #
    # An EDID reply is several lines (a header, one line of 256 hex bytes, then an OK line) and a load is a
    # conversation of binary packets, so these run under the request lock with every line captured, which
    # also keeps the integration's own refresh from sending anything in the middle of a load.

    def _mark_edids_stale(self) -> None:
        """Read every EDID again at the next refresh."""
        self._edid_stale_inputs = set(range(1, self._inputs + 1))
        self._edid_stale_outputs = set(range(1, self._outputs + 1))

    async def _edid_send(self, payload: bytes) -> None:
        """Write to the unit (the lock is held), keeping the gap the manual asks for."""
        writer = self._writer
        if writer is None or writer.is_closing():
            raise KramerConnectionError("Not connected")
        loop = asyncio.get_running_loop()
        wait = MIN_GAP - (loop.time() - self._last_send)
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            writer.write(payload)
            await writer.drain()
        except OSError as err:
            raise KramerConnectionError(str(err)) from err
        self._last_send = loop.time()

    async def _edid_wait(self, accept: Callable[[str], bool], timeout: float, collected: list[str] | None = None) -> str:
        """Wait for a captured line that ``accept`` approves; an error line raises KramerCommandError."""
        queue = self._capture
        assert queue is not None  # noqa: S101
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            remaining = end - loop.time()
            if remaining <= 0:
                raise KramerTimeoutError("No reply from the unit (EDID)")
            try:
                line = await asyncio.wait_for(queue.get(), remaining)
            except TimeoutError as err:
                raise KramerTimeoutError("No reply from the unit (EDID)") from err
            self.last_reply = datetime.now(UTC)
            if collected is not None:
                collected.append(line)
            if accept(line):
                return line
            reply = parse_line(line)
            if reply is not None and reply.error is not None:
                raise KramerCommandError(f"Unit reported: {describe_error(reply.error)} (EDID)")

    async def _edid_read_locked(self, command: str, tag: str, number: int) -> bytes:
        """Send #GEDID / #GEDID-EXT and return the 256 bytes (the lock is held and capture is on)."""
        lines: list[str] = []
        done = re.compile(rf"^~\d+@{re.escape(tag)}\s+{number}\s+OK\s*$", re.IGNORECASE)
        await self._edid_send(f"#{command} {number}\r".encode())
        await self._edid_wait(lambda line: bool(done.match(line)), EDID_READ_TIMEOUT, lines)
        return parse_edid_reply(lines)

    async def _edid_read(self, command: str, tag: str, number: int) -> bytes:
        """Read one EDID, holding the lock for the whole multi-line reply."""
        async with self._lock:
            self._capture = asyncio.Queue()
            try:
                data = await self._edid_read_locked(command, tag, number)
            except KramerError as err:
                self._record_error(str(err))
                raise
            finally:
                self._capture = None
        if len(data) != EDID_SIZE:
            message = f"The unit sent {len(data)} bytes of EDID, not {EDID_SIZE}"
            self._record_error(message)
            raise KramerCommandError(message)
        return data

    async def async_read_edid(self, input_number: int) -> bytes:
        """Read the EDID the unit holds for an input."""
        data = await self._edid_read("GEDID", "GEDID", input_number)
        self.edids = {**self.edids, input_number: data}
        self._edid_stale_inputs.discard(input_number)
        self._notify()
        return data

    async def async_read_display_edid(self, output: int) -> bytes | None:
        """Read the EDID of the display on an output; None when no display answers."""
        data = await self._edid_read("GEDID-EXT", "GEDID-EXT", output)
        shown = None if is_blank(data) else data
        self.display_edids = {**self.display_edids, output: shown}
        self._edid_stale_outputs.discard(output)
        self._notify()
        return shown

    def set_edid_intervals(self, blank_seconds: float, all_minutes: float) -> None:
        """Change how often blank display EDIDs and every EDID are read again."""
        self._edid_blank_seconds = float(blank_seconds)
        self._edid_all_seconds = float(all_minutes) * 60

    async def async_read_all_edids(self) -> None:
        """Read every EDID again now (in the background); nothing is changed on the unit."""
        self._mark_edids_stale()
        self._start_edid_reader()

    async def _watch_edids(self) -> None:
        """Ask again for display EDIDs that were blank (a display in standby) and, less often, for all of them.

        Only reads: nothing here writes to the unit, so no source ever sees a change.
        """
        loop = asyncio.get_running_loop()
        last_blank = last_all = loop.time()
        while True:
            await asyncio.sleep(EDID_WATCH_TICK)
            if not self.available:
                continue
            now = loop.time()
            if now - last_all >= self._edid_all_seconds:
                last_all = last_blank = now
                self._mark_edids_stale()
            elif now - last_blank >= self._edid_blank_seconds:
                last_blank = now
                for output in range(1, self._outputs + 1):
                    if self.display.get(output) and self.display_edids.get(output) is None:
                        self._edid_stale_outputs.add(output)
            self._start_edid_reader()

    def _start_edid_reader(self) -> None:
        """Read any EDIDs not read yet in the background, so a refresh is not held up by them."""
        if self._read_edids and (self._edid_watcher is None or self._edid_watcher.done()):
            self._edid_watcher = asyncio.create_task(self._watch_edids())
        if self._read_edids and (self._edid_stale_inputs or self._edid_stale_outputs) and (
            self._edid_reader is None or self._edid_reader.done()
        ):
            self._edid_reader = asyncio.create_task(self._read_edids_if_due())

    async def async_stop(self) -> None:
        """Stop the background tasks and close the connection."""
        for attribute in ("_edid_reader", "_edid_watcher"):
            task = getattr(self, attribute)
            setattr(self, attribute, None)
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        await super().async_stop()

    async def _read_edids_if_due(self) -> None:
        """Read the EDIDs not read yet (the first refresh, after a load, a reset or a display being connected)."""
        for number in sorted(self._edid_stale_inputs):
            try:
                await self.async_read_edid(number)
            except KramerError:
                return
        for number in sorted(self._edid_stale_outputs):
            if not self.display.get(number):
                self._edid_stale_outputs.discard(number)
                self.display_edids = {**self.display_edids, number: None}
                continue
            try:
                await self.async_read_display_edid(number)
            except KramerError:
                return
        self._notify()

    async def _edid_recover(self) -> None:
        """After a failed load the unit may still be waiting for packets: the first text it gets is refused, then it is normal."""
        queue = self._capture
        assert queue is not None  # noqa: S101
        for _ in range(2):
            try:
                await self._edid_send(b"#PROT-VER?\r")
                await self._edid_wait(lambda line: "PROT-VER" in line.upper(), 1.5)
                return
            except KramerCommandError:
                continue  # the expected refusal
            except KramerTimeoutError:
                continue
        while not queue.empty():
            queue.get_nowait()

    async def _edid_load_once(self, input_number: int, data: bytes) -> None:
        """One attempt at loading (the lock is held and capture is on); raises if any step fails."""
        await self._edid_send(f"#LDEDID {input_number},{len(data)}\r".encode())
        await self._edid_wait(lambda line: "READY" in line.upper(), EDID_STEP_TIMEOUT)
        for index, packet in enumerate(build_packets(data), start=1):
            await self._edid_send(packet)
            ack = re.compile(rf"^~0*{index}\s+OK\s*$", re.IGNORECASE)
            await self._edid_wait(lambda line, ack=ack: bool(ack.match(line)), EDID_STEP_TIMEOUT)
        final = re.compile(rf"LDEDID\s+{input_number}\s*,\s*{len(data)}\s+OK", re.IGNORECASE)
        await self._edid_wait(lambda line: bool(final.search(line)), EDID_STEP_TIMEOUT)

    async def async_load_edid(self, input_number: int, data: bytes) -> None:
        """Load an EDID onto an input, check it by reading it back, and try up to three times.

        Raises KramerCommandError if the EDID is not valid or the unit did not accept it. Nothing else is sent
        to the unit while this runs.
        """
        try:
            validate(data)
        except EdidError as err:
            raise KramerCommandError(str(err)) from err
        if not 1 <= input_number <= self._inputs:
            raise KramerCommandError(f"There is no input {input_number}")
        self._check_not_reading()
        self.edid_busy = True
        self._notify()
        try:
            async with self._lock:
                self._capture = asyncio.Queue()
                try:
                    for attempt in range(1, EDID_LOAD_TRIES + 1):
                        try:
                            await self._edid_load_once(input_number, data)
                            await asyncio.sleep(0.3)
                            held = await self._edid_read_locked("GEDID", "GEDID", input_number)
                        except (KramerTimeoutError, KramerCommandError) as err:
                            _LOGGER.debug("EDID load attempt %s of %s failed: %s", attempt, EDID_LOAD_TRIES, err)
                            await self._edid_recover()
                            continue
                        if held == data:
                            self.edids = {**self.edids, input_number: data}
                            self._edid_stale_inputs.discard(input_number)
                            return
                        _LOGGER.debug("EDID read back after attempt %s did not match", attempt)
                    message = f"The unit did not accept the EDID after {EDID_LOAD_TRIES} tries"
                    self._record_error(message)
                    raise KramerCommandError(message)
                finally:
                    self._capture = None
        finally:
            self.edid_busy = False
            self._edid_stale_inputs.add(input_number)  # read it from the unit again to be sure what it holds
            self._refresh_event.set()
            self._notify()

    async def async_copy_display_edid(self, output: int, input_number: int) -> None:
        """Copy the EDID of the display on an output to an input."""
        self._check_not_reading()
        await self._request3(
            f"CPEDID {output},{input_number}",
            "CPEDID",
            what=f"copying the EDID of output {output} to input {input_number}",
            timeout=SLOW_TIMEOUT,
        )
        self._edid_stale_inputs.add(input_number)
        await self.async_read_edid(input_number)

    async def async_reset_edid_to_default(self, input_number: int) -> None:
        """Put the unit's default EDID on an input, by copying from an output that has no display."""
        self._check_not_reading()
        await self._read_cables()
        empty = [output for output in range(1, self._outputs + 1) if self.display.get(output) is False]
        if not empty:
            raise KramerCommandError(
                "Every output has a display connected, so the default cannot be copied. Restore a backup instead."
            )
        await self.async_copy_display_edid(empty[0], input_number)
