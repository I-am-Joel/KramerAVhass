"""A small simulated SG-6005 for the tests.

It behaves as the real unit was seen to in the probes: four-byte messages ending in 0x90 or 0x80 plus the
address bit, reads answered with 0x90 and everything else with 0x80, writes of a low byte exact and keeping the
high byte, values not clamped by the serial port, "+" and "-" acting only on a selected function (black burst
functions can only be selected with genlock on), and a front-panel change announced as a low-byte write.
"""

from __future__ import annotations

import asyncio

from custom_components.kramer.sg6005_defs import FACTORY, FACTORY_SCH, NTSC, PAL

NTSC_NUMBERS = {4: "h_black_burst", 5: "v_black_burst", 6: "h_sync", 7: "v_sync"}
MAX = {4: 1715, 5: 31, 6: 1715, 7: 9}


def _encode(first: int, data: int, ext: int, a0: int, read: bool) -> bytes:
    last = (0x90 if read else 0x80) | a0 | (0x40 if ext & 128 else 0) | (0x20 if data & 128 else 0)
    return bytes([0x40 | first, 0x80 | (data & 127), 0x80 | (ext & 127), last])


class Sg6005Sim:
    """A fake unit listening on localhost."""

    def __init__(self, a0: int = 0) -> None:
        """Set up the factory state: PAL, genlock off."""
        self.a0 = a0
        self.standard = "pal"
        self.genlock = False
        self.selected = 0
        self.values: dict[int, int] = {}
        self.silent = False
        self.writers: list[asyncio.StreamWriter] = []
        self.received: list[tuple[int, int, int]] = []
        self.server: asyncio.AbstractServer | None = None
        self.factory()

    def factory(self) -> None:
        """Load the factory counts."""
        for base, key in NTSC_NUMBERS.items():
            self.values[base] = FACTORY[key][NTSC]
            self.values[base + 16] = FACTORY[key][PAL]
        self.values[8] = FACTORY_SCH[(NTSC, False)]
        self.values[24] = FACTORY_SCH[(PAL, False)]
        self.values[40] = FACTORY_SCH[(NTSC, True)]
        self.values[56] = FACTORY_SCH[(PAL, True)]
        self.values[9] = 1
        self.values[41], self.values[73], self.values[105] = 100, 120, 130

    def number_of(self, switch: int) -> int:
        """Return the value number the selected function edits."""
        pal = 16 if self.standard == "pal" else 0
        if switch == 8:
            return {(False, False): 8, (False, True): 24, (True, False): 40, (True, True): 56}[
                (self.genlock, self.standard == "pal")
            ]
        return switch - 0 + pal

    def _max(self, number: int) -> int:
        base = number % 16 if number < 40 else 0
        if number in (8, 24, 40, 56):
            return 255
        if number == 9:
            return 255
        if base in (4, 5, 6, 7):
            top = {4: 1727 if number >= 20 else 1715, 5: 31, 6: 1727 if number >= 20 else 1715, 7: 8 if number >= 20 else 9}
            return top[base]
        return 255

    async def start(self) -> int:
        """Listen on a free port and return it."""
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Close everything."""
        for writer in self.writers:
            writer.close()
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.writers.append(writer)
        buffer = bytearray()
        try:
            while chunk := await reader.read(64):
                buffer.extend(chunk)
                while len(buffer) >= 4:
                    message = bytes(buffer[:4])
                    del buffer[:4]
                    if not self.silent:
                        for out in self.handle(message):
                            writer.write(out)
        except ConnectionError:
            pass

    def announce(self, first: int, data: int, ext: int) -> None:
        """Send something unprompted, as a front-panel change does."""
        for writer in self.writers:
            writer.write(_encode(first, data, ext, self.a0, False))

    def handle(self, message: bytes) -> list[bytes]:
        """Return the replies to one message."""
        instr = message[0] & 63
        data = (message[1] & 127) | (0x80 if message[3] & 0x20 else 0)
        ext = (message[2] & 127) | (0x80 if message[3] & 0x40 else 0)
        if (message[3] & 1) != self.a0:
            return []
        self.received.append((instr, data, ext))
        error = [_encode(16, 0, 0, self.a0, False)]
        if instr == 61:
            return [_encode(61, 0x60, 5, self.a0, True) if data == 1 else _encode(61, 1, 3, self.a0, True)]
        if instr == 0:
            if data == 1:
                self.factory()
                self.standard, self.genlock, self.selected = "pal", False, 0
            return [_encode(0, data, 0, self.a0, False)]
        if instr == 1:
            on = {1: self.standard == "pal", 2: self.standard == "ntsc", 3: self.genlock}.get(data, self.selected == data)
            return [_encode(1, data, int(on), self.a0, True)]
        if instr == 2:
            if data == 1:
                self.standard = "pal"
            elif data == 2:
                self.standard = "ntsc"
            elif data == 3:
                self.genlock = bool(ext & 1)
            elif 4 <= data <= 8:
                if ext == 0 and self.selected == data:
                    self.selected = 0
            else:
                return error
            return [_encode(2, data, ext, self.a0, False)]
        if instr == 3:
            return self.press(data) or error
        if instr in (4, 5):
            if data not in self.values:
                return error
            value = self.values[data]
            return [_encode(instr, data, (value & 255) if instr == 4 else value >> 8, self.a0, True)]
        if instr == 6:
            if data not in self.values:
                return error
            self.values[data] = (self.values[data] & 0xFF00) | ext
            return [_encode(6, data, ext, self.a0, False)]
        return error

    def press(self, switch: int) -> list[bytes]:
        """Handle a press of a front-panel switch."""
        if switch in (1, 2):
            self.standard = "pal" if switch == 1 else "ntsc"
            return [_encode(2, switch, 1, self.a0, False)]
        if switch == 3:
            self.genlock = not self.genlock
            return [_encode(2, 3, int(self.genlock), self.a0, False)]
        if 4 <= switch <= 8:
            if switch in (4, 5) and not self.genlock:
                return []
            self.selected = switch
            return [_encode(2, switch, 1, self.a0, False)]
        if switch in (10, 11) and self.selected:
            number = self.number_of(self.selected)
            top = self._max(number)
            raised = (switch == 11) if self.selected in (4, 5) else (switch == 10)
            value = self.values[number] + (1 if raised else -1)
            self.values[number] = value % (top + 1)
            return [_encode(6, number, self.values[number] & 255, self.a0, False)]
        return []
