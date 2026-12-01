"""EDID helpers: checking, decoding, text conversion and the Protocol 3000 load packets.

An EDID is the small block of data a display (or an input) uses to tell a source what it can show.
This integration only handles 256-byte EDIDs (a base block plus one extension block), which is what
the VS-44HN holds for each input. This module has no Home Assistant imports so it can be tested alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EDID_SIZE = 256
BLOCK_SIZE = 128
HEADER = bytes([0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x00])
PACKET_DATA = 62  # data bytes per packet (the unit accepts a length field of up to 64 = data + 2)
MAX_FILE_BYTES = 4096  # largest file or pasted text that will be considered
_HEX_TOKEN = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")


class EdidError(ValueError):
    """The EDID is not usable."""


@dataclass(frozen=True)
class EdidInfo:
    """What can be read from an EDID."""

    monitor_name: str | None
    manufacturer: str | None
    resolution: str | None  # the preferred mode, for example "1920x1080"
    refresh: float | None  # Hz of the preferred mode
    blocks: int

    @property
    def summary(self) -> str:
        """A short description such as ``Yamaha 1920x1080 @ 60 Hz``."""
        parts = [self.monitor_name or self.manufacturer or "Unknown"]
        if self.resolution:
            parts.append(self.resolution + (f" @ {self.refresh:.0f} Hz" if self.refresh else ""))
        return " ".join(parts)


def validate(data: bytes) -> None:
    """Raise EdidError unless this is a 256-byte EDID with the right header and checksums."""
    if len(data) != EDID_SIZE:
        raise EdidError(f"An EDID must be {EDID_SIZE} bytes; this one is {len(data)}")
    if data[: len(HEADER)] != HEADER:
        raise EdidError("The EDID does not start with the standard header")
    if data[126] != 1:
        raise EdidError("The EDID does not say it has exactly one extension block")
    for index in range(EDID_SIZE // BLOCK_SIZE):
        if sum(data[index * BLOCK_SIZE : (index + 1) * BLOCK_SIZE]) % 256:
            raise EdidError(f"Checksum of block {index + 1} is wrong")


def is_blank(data: bytes) -> bool:
    """Say whether this is the all-FF block a unit returns when nothing is there (an output with no display)."""
    return bool(data) and all(byte == 0xFF for byte in data)


def parse_hex(text: str) -> bytes:
    """Turn pasted hex text (spaces, commas, new lines, 0x prefixes or none) into bytes."""
    cleaned = re.sub(r"0[xX]", " ", text)
    tokens = _HEX_TOKEN.findall(cleaned)
    if not tokens:
        # one unbroken run of hex digits
        run = re.sub(r"[^0-9A-Fa-f]", "", cleaned)
        if len(run) % 2 or not run:
            raise EdidError("No hex data found")
        return bytes.fromhex(run)
    if re.sub(r"[0-9A-Fa-f\s,;:\-]", "", cleaned):
        raise EdidError("The text contains characters that are not hex")
    return bytes(int(token, 16) for token in tokens)


def parse_bytes_or_text(raw: bytes) -> bytes:
    """Read an imported file: 256 raw bytes, or hex text."""
    if len(raw) > MAX_FILE_BYTES:
        raise EdidError("That file is too large to be an EDID")
    if len(raw) == EDID_SIZE and raw[: len(HEADER)] == HEADER:
        return raw
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as err:
        raise EdidError("The file is neither a 256-byte EDID nor hex text") from err
    return parse_hex(text)


def to_hex(data: bytes) -> str:
    """Format as 16 bytes per line, upper case."""
    return "\n".join(data[i : i + 16].hex(" ").upper() for i in range(0, len(data), 16))


def decode(data: bytes) -> EdidInfo:
    """Read the name, maker and preferred mode from an EDID (best effort; never raises on odd data)."""
    if len(data) < BLOCK_SIZE or data[: len(HEADER)] != HEADER:
        return EdidInfo(None, None, None, None, 0)
    code = (data[8] << 8) | data[9]
    letters = [(code >> shift) & 0x1F for shift in (10, 5, 0)]
    maker = "".join(chr(64 + value) for value in letters if 1 <= value <= 26) or None
    name = None
    resolution = refresh = None
    for offset in (54, 72, 90, 108):
        block = data[offset : offset + 18]
        if block[0] == 0 and block[1] == 0:
            if block[3] == 0xFC and name is None:
                name = block[5:18].split(b"\n")[0].decode("ascii", errors="replace").strip() or None
        elif resolution is None:
            clock = (block[0] | (block[1] << 8)) * 10_000
            h_active = block[2] | ((block[4] & 0xF0) << 4)
            h_blank = block[3] | ((block[4] & 0x0F) << 8)
            v_active = block[5] | ((block[7] & 0xF0) << 4)
            v_blank = block[6] | ((block[7] & 0x0F) << 8)
            resolution = f"{h_active}x{v_active}"
            total = (h_active + h_blank) * (v_active + v_blank)
            if total:
                refresh = clock / total
    return EdidInfo(name, maker, resolution, refresh, data[126] + 1 if len(data) > 126 else 1)


def crc_ccitt(data: bytes, crc: int = 0) -> int:
    """CRC-CCITT (polynomial 0x1021, starting value 0), as the unit's load packets use."""
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def build_packets(data: bytes) -> list[bytes]:
    """Split data into the unit's load packets.

    Each packet is: packet number (2 bytes, high first, starting at 1), length (2 bytes, high first,
    the data length plus 2), the data, then a CRC over the data only, low byte first.
    """
    packets = []
    for index, start in enumerate(range(0, len(data), PACKET_DATA), start=1):
        chunk = data[start : start + PACKET_DATA]
        crc = crc_ccitt(chunk)
        packets.append(
            index.to_bytes(2, "big") + (len(chunk) + 2).to_bytes(2, "big") + chunk + crc.to_bytes(2, "little")
        )
    return packets


def parse_edid_reply(lines: list[str]) -> bytes:
    """Collect the bytes from the lines of a #GEDID / #GEDID-EXT reply (the header and OK lines are skipped)."""
    values: list[int] = []
    for line in lines:
        text = line.strip()
        if not text or text.startswith("~"):
            continue
        values.extend(int(token, 16) for token in _HEX_TOKEN.findall(text))
    return bytes(values)
