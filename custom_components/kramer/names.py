"""Display names of the entities (the integration's own default names; names a user sets are never changed).

Names read as "Group: what it is" so related entities sort together, and the part that tells
one entity from another comes in the first 17 characters, which is all the device page shows
in its list. ``short`` trims the default input and output names; any name the user has set is
left exactly as it is. ``tidy`` renames a control from its defined name using a table per model.
"""

from __future__ import annotations

import re

_DEFAULT_PORT = re.compile(r"^(Input|Output) (\d{2,3})( Video| Audio)?$")


def short(name: str) -> str:
    """Return "In 001" or "Out 001" for a default port name, and any other name unchanged."""
    match = _DEFAULT_PORT.match(name)
    if match is None:
        return name
    return f"{'In' if match.group(1) == 'Input' else 'Out'} {match.group(2)}{match.group(3) or ''}"


def tidy(table: dict[str, str], name: str, rules: tuple[tuple[re.Pattern[str], str], ...] = ()) -> str:
    """Return the new name for a defined name; the "(default=..)" part and unknown names are kept."""
    stem, sep, rest = name.partition(" (default")
    if stem in table:
        return f"{table[stem]}{sep}{rest}"
    for pattern, replacement in rules:
        if pattern.match(stem):
            return f"{pattern.sub(replacement, stem)}{sep}{rest}"
    return name


SP11D_NAMES = {
    "Double press to reset all defaults": "Guarded: reset all defaults",
    "Double pressed preset (last recorded action)": "Preset: last stored",
    "Front panel busy (indicated by a flashing button)": "Front panel: busy (indicated by a flashing button)",
    "Delay -1": "Delay: -1 step",
    "Delay +1": "Delay: +1 step",
    "SCH -1": "SCH: -1 step",
    "SCH +1": "SCH: +1 step",
    "Brightness": "Picture: brightness",
    "Colour": "Picture: colour",
    "Contrast": "Picture: contrast",
    "Hue": "Picture: hue",
    "Red": "Picture: red",
    "Green": "Picture: green",
    "Blue": "Picture: blue",
    "U": "Picture: U",
    "V": "Picture: V",
    "Y": "Picture: Y",
    "Sharpness H": "Picture: sharpness H",
    "Sharpness V": "Picture: sharpness V",
    "Shift H": "Picture: shift H",
    "Shift V": "Picture: shift V",
    "Video gain": "Picture: video gain",
    "Input format": "Input: format",
    "Input standard": "Input: standard",
    "Output format": "Output: format",
    "Output standard": "Output: standard",
    "Detected input standard": "Input: detected standard",
}

VP436_NAMES = {
    "Double press to factory reset": "Guarded: factory reset",
    "Reboot": "Device: reboot",
    "Up": "Key: up",
    "Down": "Key: down",
    "Left": "Key: left",
    "Right": "Key: right",
    "OK": "Key: OK",
    "Exit": "Key: exit",
    "Info": "Key: info",
    "Menu": "Key: menu",
    "Auto adjust": "Picture: auto adjust",
    "Volume up": "Audio: vol up",
    "Volume down": "Audio: vol down",
    "Brightness": "Picture: brightness",
    "Contrast": "Picture: contrast",
    "Hue": "Picture: hue",
    "Saturation": "Picture: saturation",
    "Sharpness": "Picture: sharpness",
    "Colour red": "Picture: colour red",
    "Colour green": "Picture: colour green",
    "Colour blue": "Picture: colour blue",
    "Input volume": "Audio: in vol",
    "Output volume": "Audio: out vol",
    "Audio delay": "Audio: delay",
    "HDMI audio source": "Audio: HDMI source",
    "OSD background": "OSD: background",
    "OSD horizontal position": "OSD: horizontal position",
    "OSD vertical position": "OSD: vertical position",
    "OSD timeout": "OSD: timeout",
    "Input": "Input: source",
    "Noise reduction": "Picture: noise reduction",
    "Output resolution": "Output: resolution",
    "Picture size": "Picture: size",
    "Signal detected": "Input: signal detected",
}

VP729_NAMES = {
    "Auto image": "Picture: auto image",
    "Capture": "Key: capture",
    "Swap": "Key: swap",
    "Up": "Key: up",
    "Down": "Key: down",
    "Left": "Key: left",
    "Right": "Key: right",
    "Enter": "Key: enter",
    "Info": "Key: info",
    "Menu": "Key: menu",
    "Picture": "Key: picture",
    "Volume up": "Audio: vol up",
    "Volume down": "Audio: vol down",
    "Audio input volume": "Audio: in vol",
    "Audio output volume": "Audio: output vol",
    "Balance": "Audio: balance",
    "Bass": "Audio: bass",
    "Treble": "Audio: treble",
    "Loudness": "Audio: loudness",
    "Audio delay mode": "Audio: delay mode",
    "Audio delay (user defined mode)": "Audio: delay (user defined mode)",
    "Audio input type": "Audio: in type",
    "Audio input for USB": "Audio: USB in",
    "Brightness": "Picture: brightness",
    "Colour": "Picture: colour",
    "Contrast": "Picture: contrast",
    "Hue": "Picture: hue",
    "Sharpness": "Picture: sharpness",
    "Detail enhancement": "Picture: detail enhancement",
    "Mosquito noise reduction": "Picture: mosquito noise reduction",
    "Temporal noise reduction": "Picture: temporal noise reduction",
    "Block noise reduction": "Picture: block noise reduction",
    "Chroma transition enhancement": "Picture: chroma transition enhancement",
    "Luma transition enhancement": "Picture: luma transition enhancement",
    "Film mode": "Picture: film mode",
    "Aspect ratio": "Picture: aspect ratio",
    "Zoom": "Zoom: zoom",
    "H-zoom": "Zoom: H-zoom",
    "V-zoom": "Zoom: V-zoom",
    "Custom zoom": "Zoom: custom",
    "H-pan": "Zoom: H-pan",
    "V-pan": "Zoom: V-pan",
    "Zoom H-pan": "Zoom: zoom H-pan",
    "Zoom V-pan": "Zoom: zoom V-pan",
    "Horizontal keystone": "Geometry: H-keystone",
    "Vertical keystone": "Geometry: V-keystone",
    "Rotation": "Geometry: rotation",
    "Pincushion/barrel": "Geometry: pincushion/barrel",
    "Top left H": "Geometry: top left H",
    "Top left V": "Geometry: top left V",
    "Top right H": "Geometry: top right H",
    "Top right V": "Geometry: top right V",
    "Bottom left H": "Geometry: bottom left H",
    "Bottom left V": "Geometry: bottom left V",
    "Bottom right H": "Geometry: bottom right H",
    "Bottom right V": "Geometry: bottom right V",
    "Geometry application": "Geometry: application",
    "Geometry location": "Geometry: location",
    "Picture in picture": "PIP: on",
    "PIP frame": "PIP: frame",
    "PIP size": "PIP: size",
    "PIP type": "PIP: type",
    "PIP source": "PIP: source",
    "PIP frame colour": "PIP: frame colour",
    "PIP H-position": "PIP: H position",
    "PIP V-position": "PIP: V position",
    "PIP H-size": "PIP: H size",
    "PIP V-size": "PIP: V size",
    "Input source": "In: source",
    "Input colour format": "In: colour format",
    "Input video standard": "In: video standard",
    "Input frequency": "In: frequency",
    "Input phase": "In: phase",
    "Input H-position": "In: H-position",
    "Input V-position": "In: V-position",
    "Input lock": "In: lock",
    "Main input status": "In: main status",
    "PIP input status": "PIP: in status",
    "Output resolution": "Output: resolution",
    "Output HDMI type": "Output: HDMI type",
    "Output gamma": "Output: gamma",
    "Mode set 1": "Output: mode set 1",
    "Mode set 2": "Output: mode set 2",
    "Background": "Screen: background",
    "Blank colour": "Screen: blank colour",
    "Logo": "Screen: logo",
    "OSD menu position": "OSD: position",
    "OSD timeout": "OSD: timeout",
    "Blank key function": "Key: blank function",
    "Freeze key function": "Key: freeze function",
}

VP729_RULES = (
    (re.compile(r"^Input (\d+) source type$"), r"In: \1 source type"),
    (re.compile(r"^Advanced input mode "), "Advanced: in mode "),
    (re.compile(r"^Advanced output mode "), "Advanced: output mode "),
    (re.compile(r"^Recall profile (\d+)$"), r"Profile: recall \1"),
    (re.compile(r"^Save profile (\d+)$"), r"Guarded: save profile \1"),
)
