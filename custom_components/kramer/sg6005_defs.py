"""What is known about the Kramer SG-6005 black burst / colour bar / sync generator, as found by probing a real unit.

Every front-panel function has a switch number (used to read its status, to press it and in the unit's
announcements) and a value number (used to read and write its setting). A value is held as a low byte and, for
the horizontal delays, a high byte, so a setting is a number of "counts" that wraps at the length of a video line.

This module has no Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

from dataclasses import dataclass

# Switch numbers.
SW_PAL = 1
SW_NTSC = 2
SW_GENLOCK = 3
SW_UP = 10  # the "+" button
SW_DOWN = 11  # the "-" button

# Instructions.
INSTR_RESET = 0
INSTR_READ_STATUS = 1
INSTR_WRITE_STATUS = 2
INSTR_PRESS = 3
INSTR_READ_LS = 4
INSTR_READ_MS = 5
INSTR_WRITE_LS = 6
INSTR_ERROR = 16
INSTR_IDENTIFY = 61

IDENTIFY_NAME = 1
IDENTIFY_VERSION = 3

PAL = "PAL"
NTSC = "NTSC"
STANDARDS = (PAL, NTSC)

STEP_DEGREES = 1.40625  # one SCH count in degrees (256 counts = 360 degrees)
COUNTS_PER_US = 27  # one horizontal count is 1/27 of a microsecond (37 ns)

# Matte colour components (value numbers) and the colour bar pattern (value number).
VALUE_BAR = 9
VALUE_MATTE_Y = 41
VALUE_MATTE_RY = 73
VALUE_MATTE_BY = 105

BAR_PATTERNS = {
    0: "Black screen",
    1: "75% colour bar",
    2: "100% colour bar",
    3: "Black and white steps",
    4: "Modulated steps",
    5: "Red screen",
    6: "Green screen",
    7: "Blue screen",
    8: "RGB bar",
    9: "Black / white screen",
    10: "Colour matte",
    11: "White screen",
    12: "Grey screen",
}
BAR_FACTORY = 1


@dataclass(frozen=True)
class Delay:
    """One delay or phase setting."""

    key: str
    name: str
    switch: int  # pressing this switch selects the function on the unit
    unit: str  # shown after the number
    icon: str
    raised_by: int  # the switch that RAISES the stored count (10 = "+", 11 = "-")
    needs_genlock: bool  # the unit only lets the function be selected while genlock is on
    two_bytes: bool  # the count has a high byte (the horizontal delays)

    def lowered_by(self) -> int:
        """Return the switch that lowers the stored count."""
        return SW_DOWN if self.raised_by == SW_UP else SW_UP


H_BLACK = Delay("h_black_burst", "H black burst", 4, "µs", "mdi:arrow-expand-horizontal", SW_DOWN, True, True)
V_BLACK = Delay("v_black_burst", "V black burst", 5, "lines", "mdi:arrow-expand-vertical", SW_DOWN, True, False)
H_SYNC = Delay("h_sync", "H sync out", 6, "µs", "mdi:arrow-expand-horizontal", SW_UP, False, True)
V_SYNC = Delay("v_sync", "V sync out", 7, "lines", "mdi:arrow-expand-vertical", SW_UP, False, False)
SCH = Delay("sch", "SCH phase (subcarrier to horizontal)", 8, "°", "mdi:sine-wave", SW_UP, False, False)

DELAYS: tuple[Delay, ...] = (H_BLACK, V_BLACK, H_SYNC, V_SYNC, SCH)
BY_KEY = {d.key: d for d in DELAYS}

# Value numbers for NTSC; PAL is 16 higher. SCH has its own numbers for genlock and free-run.
_VALUE_NTSC = {"h_black_burst": 4, "v_black_burst": 5, "h_sync": 6, "v_sync": 7}
_SCH_VALUE = {  # (standard, genlock) -> value number
    (NTSC, False): 8,
    (PAL, False): 24,
    (NTSC, True): 40,
    (PAL, True): 56,
}
# Display zero points: the count that shows 0 on the unit's own display.
_H_BLACK_ZERO = 447
_V_BLACK_ZERO = 13
_H_SYNC_ZERO = {PAL: 1721, NTSC: 1709}
_V_SYNC_ZERO = 4
_SCH_ZERO = {(PAL, False): 103, (PAL, True): 179, (NTSC, False): 36, (NTSC, True): 153}
# The largest count (the counts run 0 to this): one video line for the horizontal ones.
_H_MAX = {PAL: 1727, NTSC: 1715}
_V_BLACK_MAX = 31
_V_SYNC_MAX = {PAL: 8, NTSC: 9}
SCH_MAX = 255

# What the unit holds after a factory reset (the counts), per standard.
FACTORY = {
    "h_black_burst": {PAL: 447, NTSC: 447},
    "v_black_burst": {PAL: 13, NTSC: 13},
    "h_sync": {PAL: 1721, NTSC: 1709},
    "v_sync": {PAL: 4, NTSC: 4},
}
FACTORY_SCH = {(PAL, False): 103, (NTSC, False): 36, (PAL, True): 51, (NTSC, True): 153}


def value_number(delay: Delay, standard: str, genlock: bool = False) -> int:
    """Return the number the unit uses to read and write this setting."""
    if delay is SCH:
        return _SCH_VALUE[(standard, genlock)]
    base = _VALUE_NTSC[delay.key]
    return base + 16 if standard == PAL else base


def max_count(delay: Delay, standard: str) -> int:
    """Return the highest count the setting can hold (the counts run from 0)."""
    if delay is SCH:
        return SCH_MAX
    if delay is H_BLACK or delay is H_SYNC:
        return _H_MAX[standard]
    if delay is V_BLACK:
        return _V_BLACK_MAX
    return _V_SYNC_MAX[standard]


def zero_count(delay: Delay, standard: str, genlock: bool = False) -> int:
    """Return the count that the unit displays as 0."""
    if delay is H_BLACK:
        return _H_BLACK_ZERO
    if delay is V_BLACK:
        return _V_BLACK_ZERO
    if delay is H_SYNC:
        return _H_SYNC_ZERO[standard]
    if delay is V_SYNC:
        return _V_SYNC_ZERO
    return _SCH_ZERO[(standard, genlock)]


def _scale(delay: Delay) -> float:
    """Return the displayed units that one count is worth, with the sign: a larger count may show a smaller number."""
    if delay is H_BLACK:
        return -1 / COUNTS_PER_US
    if delay is H_SYNC:
        return 1 / COUNTS_PER_US
    if delay is V_BLACK:
        return -0.5
    if delay is V_SYNC:
        return 0.5
    return STEP_DEGREES


def count_to_display(delay: Delay, count: int, standard: str, genlock: bool = False) -> float:
    """Return what the unit's display shows for a count (microseconds, lines or degrees)."""
    return round((count - zero_count(delay, standard, genlock)) * _scale(delay), 3)


def display_to_count(delay: Delay, shown: float, standard: str, genlock: bool = False) -> int:
    """Return the nearest count for a displayed value, kept within what the setting can hold."""
    count = round(shown / _scale(delay)) + zero_count(delay, standard, genlock)
    return max(0, min(max_count(delay, standard), count))


def display_range(delay: Delay, standard: str, genlock: bool = False) -> tuple[float, float]:
    """Return the lowest and highest displayed value."""
    first = count_to_display(delay, 0, standard, genlock)
    last = count_to_display(delay, max_count(delay, standard), standard, genlock)
    return (min(first, last), max(first, last))


def step_of(delay: Delay) -> float:
    """Return the size of one step in the displayed units."""
    return round(abs(_scale(delay)), 5)


def normal_display(delay: Delay, standard: str, genlock: bool = False) -> float:
    """Return what the display shows after a factory reset."""
    if delay is SCH:
        return count_to_display(delay, FACTORY_SCH[(standard, genlock)], standard, genlock)
    return count_to_display(delay, FACTORY[delay.key][standard], standard, genlock)


def firmware_text(major: int, minor: int) -> str:
    """Return the software version the unit reports, for example 1.3."""
    return f"{major}.{minor}"
