"""A small simulated VS-44HN (Protocol 3000 over Ethernet) for the tests.

It follows what a real unit was seen to do: replies are ``~01@COMMAND args`` ending CR LF, commas in lists are
sometimes followed by a space, ``INFO-IO`` has a colon, errors are ``~01@ERR002`` (not available) or
``~01@VID ERR003`` (out of range), an empty preset answers ERR003, and the unit announces front-panel changes
by itself. A restart prints banner lines that have no ``~01@`` prefix.
"""

from __future__ import annotations

import asyncio
import re


class Vs44hnSim:
    """A fake VS-44HN listening on localhost."""

    def __init__(self, size: int = 4) -> None:
        """Set up the state."""
        self.size = size
        self.routes = {o: o for o in range(1, size + 1)}
        self.presets: dict[int, dict[int, int]] = {}
        self.locked = 0
        self.signal = dict.fromkeys(range(1, size + 1), 1)
        self.display = dict.fromkeys(range(1, size + 1), 1)
        self.log: list[str] = []
        self.silent = False  # never answers anything
        self.deaf: set[str] = set()  # command names that are never answered
        self.no_model_info = False  # INFO-IO / INFO-PRST answer ERR002
        self.p2000 = False  # a unit left in Protocol 2000 does not understand text
        self.writers: list[asyncio.StreamWriter] = []
        self.server: asyncio.AbstractServer | None = None
        self.port = 0

    async def start(self) -> int:
        """Listen on a free port."""
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        """Close the listener and every connection."""
        for writer in list(self.writers):
            writer.close()
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    def announce(self, line: str) -> None:
        """Say something unrequested on every connection (a front-panel change, a cable change)."""
        for writer in self.writers:
            writer.write(f"~01@{line}\r\n".encode())

    def _say(self, writer: asyncio.StreamWriter, text: str) -> None:
        writer.write(f"~01@{text}\r\n".encode())

    def _pairs(self) -> str:
        return ", ".join(f"{i}>{o}" for o, i in self.routes.items())

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.writers.append(writer)
        buffer = b""
        try:
            while True:
                chunk = await reader.read(256)
                if not chunk:
                    return
                buffer += chunk
                while b"\r" in buffer:
                    line, buffer = buffer.split(b"\r", 1)
                    if self.silent or self.p2000:
                        continue
                    if await self._command(writer, line.decode(errors="replace").strip()):
                        return
        except (ConnectionError, OSError):
            pass
        finally:
            if writer in self.writers:
                self.writers.remove(writer)
            writer.close()

    async def _command(self, w: asyncio.StreamWriter, line: str) -> bool:  # noqa: C901
        """Answer one command; True if the connection should now close (a restart)."""
        self.log.append(line)
        if not line.startswith("#"):
            self._say(w, "ERR001")
            return False
        command, _, arg = re.sub(r"^#\d+@", "#", line)[1:].partition(" ")
        name = command.upper()
        arg = arg.strip()
        if name.rstrip("?") in self.deaf:
            return False
        number = int(arg) if arg.isdigit() else 0
        if name == "PROT-VER?":
            self._say(w, "PROT-VER 3000:1.08")
        elif name == "MODEL?":
            self._say(w, "MODEL VS-44HN")
        elif name == "VERSION?":
            self._say(w, "VERSION 04.00.00.0000")
        elif name == "BUILD-DATE?":
            self._say(w, "BUILD-DATE 2016/05/18 14:15:41")
        elif name in ("INFO-IO?", "INFO-PRST?") and self.no_model_info:
            self._say(w, "ERR002")
        elif name == "INFO-IO?":
            self._say(w, f"INFO-IO: IN {self.size}, OUT {self.size}")
        elif name == "INFO-PRST?":
            self._say(w, "INFO-PRST: VID 8, AUD 0")
        elif name == "VID?":
            if arg == "*":
                self._say(w, f"VID {self._pairs()}")
            elif number in self.routes:
                self._say(w, f"VID {self.routes[number]}>{number}")
            else:
                self._say(w, "VID ERR003")
        elif name == "VID":
            return self._set_route(w, arg)
        elif name == "SIGNAL?":
            self._say(w, f"SIGNAL {number},{self.signal[number]}" if number in self.signal else "SIGNAL ERR003")
        elif name == "DISPLAY?":
            self._say(w, f"DISPLAY {number},{self.display[number]}" if number in self.display else "DISPLAY ERR003")
        elif name == "LOCK-FP?":
            self._say(w, f"LOCK-FP {self.locked}")
        elif name == "LOCK-FP":
            self.locked = 1 if arg in ("1", "ON") else 0
            self._say(w, f"LOCK-FP {self.locked}")
        elif name == "PRST-LST?":
            self._say(w, "PRST-LST " + ",".join(str(n) for n in sorted(self.presets)))
        elif name == "PRST-STO":
            if 1 <= number <= 8:
                self.presets[number] = dict(self.routes)
                self._say(w, f"PRST-STO {number}")
            else:
                self._say(w, "PRST-STO ERR003")
        elif name == "PRST-RCL":
            if number in self.presets:
                self.routes = dict(self.presets[number])
                self._say(w, f"PRST-RCL {number}")
            else:
                self._say(w, "PRST-RCL ERR003")
        elif name == "PRST-VID?":
            slot = int(arg.split(",")[0]) if arg.split(",")[0].isdigit() else 0
            if slot in self.presets:
                held = self.presets[slot]
                self._say(w, f"PRST-VID {slot},{','.join(f'{i}>{o}' for o, i in held.items())}")
            else:
                self._say(w, "PRST-VID ERR003")
        elif name == "IDV":
            self._say(w, "IDV OK")
        elif name == "RESET":
            self._say(w, "RESET OK")
            w.write(b"\r\nProtocol start\r\n")
            return True
        elif name == "FACTORY":
            self._say(w, "FACTORY OK")
            self.routes = {o: o for o in range(1, self.size + 1)}
            self.presets.clear()
            return True
        else:
            self._say(w, "ERR002")
        return False

    def _set_route(self, w: asyncio.StreamWriter, arg: str) -> bool:
        for pair in arg.split(","):
            match = re.fullmatch(r"\s*(\d+)>([\d*]+)\s*", pair)
            if not match or int(match[1]) > self.size or (match[2] != "*" and not 1 <= int(match[2]) <= self.size):
                self._say(w, "VID ERR003")
                return False
            outputs = range(1, self.size + 1) if match[2] == "*" else [int(match[2])]
            for output in outputs:
                self.routes[output] = int(match[1])
            self._say(w, f"VID {pair.strip()}")
        return False
