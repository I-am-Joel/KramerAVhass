"""Tests for the 0.20.0 changes that need no Home Assistant: EDID decoding fixes and the confirmation time."""

from __future__ import annotations

from custom_components.kramer import entity
from custom_components.kramer.edid import decode, supported_video

from .vs44hn_sim import make_edid


def _with_detail(width: int, height: int, interlaced: bool, clock_10khz: int, h_blank: int, v_blank: int) -> bytes:
    """Return an EDID whose first detailed timing is the one described."""
    edid = bytearray(make_edid())
    detail = bytearray(18)
    detail[0:2] = clock_10khz.to_bytes(2, "little")
    detail[2] = width & 0xFF
    detail[3] = h_blank & 0xFF
    detail[4] = ((width >> 8) << 4) | (h_blank >> 8)
    detail[5] = height & 0xFF
    detail[6] = v_blank & 0xFF
    detail[7] = ((height >> 8) << 4) | (v_blank >> 8)
    detail[17] = 0x80 if interlaced else 0
    edid[54:72] = detail
    edid[127] = (-sum(edid[:127])) % 256
    return bytes(edid)


def _with_vics(*vics: int) -> bytes:
    """Return an EDID whose extension block lists exactly these video identification codes."""
    edid = bytearray(make_edid())
    block = edid[128:]
    video = bytes(vics)
    data = bytes([(2 << 5) | len(video)]) + video
    block[2] = 4 + len(data)
    block[4 : 4 + len(data)] = data
    block[4 + len(data) : 127] = bytes(127 - 4 - len(data))
    block[127] = (-sum(block[:127])) % 256
    edid[128:] = block
    return bytes(edid)


def test_interlaced_preferred_mode_shows_full_height_and_field_rate() -> None:
    """A 1080i detailed timing (one field of 540 lines at 60 fields a second) reads as 1080i at 60 Hz."""
    edid = _with_detail(1920, 540, True, 7425, 280, 22)
    info = decode(edid)
    assert info.resolution == "1920x1080"
    assert round(info.refresh) == 60
    assert "1920x1080i: 60 Hz" in supported_video(edid)


def test_wide_modes_are_marked() -> None:
    """21:9 modes are listed separately from the 16:9 modes with the same size."""
    listed = supported_video(_with_vics(16, 76))  # 1080p60 16:9 and 1080p60 64:27
    assert "1920x1080p: 60 Hz" in listed
    assert "1920x1080p (21:9): 60 Hz" in listed


def test_double_press_lasts_ten_seconds() -> None:
    """The second press of a reset button must come within ten seconds."""
    assert entity.RESET_CONFIRM_SECONDS == 10
