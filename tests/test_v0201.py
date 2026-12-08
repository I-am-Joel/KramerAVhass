"""Tests for the 0.20.1 changes that need no Home Assistant: names, the Custom aspect label and corner refusals."""

from __future__ import annotations

import pytest

from custom_components.kramer.protocol import KramerCommandError
from custom_components.kramer.vp436_defs import CONTROLS as VP436_CONTROLS
from custom_components.kramer.vp729_defs import BY_FN, CONTROLS, label

from .test_vp729_protocol import client, unit  # noqa: F401  (fixtures)


def test_no_name_uses_the_old_normal_wording():
    """Every name that carries a factory default says "default=", never "normal="."""
    for control in (*CONTROLS, *VP436_CONTROLS):
        assert "(normal=" not in control.name


@pytest.mark.parametrize(
    ("fn", "expected"),
    [
        (12, "Brightness (default=50)"),
        (18, "Film mode (default=Video)"),
        (25, "Output resolution (default=1024x768@60Hz)"),
        (27, "Aspect ratio (default=Follow output)"),
        (45, "PIP frame colour (default=Blue)"),
        (60, "Top left H (default=0)"),
        (86, "Input lock (default=On)"),
        (88, "Freeze key function (default=Freeze and mute)"),
    ],
)
def test_default_is_shown_in_the_name(fn, expected):
    """The factory default (measured by a factory reset) is part of the name."""
    assert BY_FN[fn].name == expected


def test_momentary_states_carry_no_default():
    """Mute, freeze, blank and power are states, not settings, so they have no default in the name."""
    for fn in (89, 90, 91, 101):
        assert "default" not in BY_FN[fn].name


def test_custom_aspect_label():
    """The Custom aspect choice names the outputs it works with."""
    assert label(BY_FN[27], 5) == "Custom (outputs up to 1366x768, or 480p to 720p, only)"


async def test_refused_corner_value_mentions_that_corners_limit_each_other(client, unit):  # noqa: F811
    """A corner value the unit refuses gets the extra explanation; other settings do not."""
    await client.async_set(56, 1)
    with pytest.raises(KramerCommandError) as err:
        await client.async_set(60, 900)
    assert "raising one corner can lower what another will take" in str(err.value)
    with pytest.raises(KramerCommandError) as err:
        await client.async_set(12, 500)
    assert "corner" not in str(err.value)
