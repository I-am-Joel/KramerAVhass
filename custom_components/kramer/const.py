"""Constants for the Kramer integration."""

DOMAIN = "kramer"

CONF_HOST = "ip_address"  # key kept from earlier versions
CONF_PORT = "port"
CONF_MACHINE = "machine"
CONF_MODEL = "model"
CONF_MODEL_NAME = "model_name"
CONF_INPUTS = "inputs"
CONF_OUTPUTS = "outputs"
CONF_MODES = "supports_modes"
CONF_DIP8 = "dip8"  # SP-11D: position of DIP switch 8 ("off" or "on"), which sets its machine address
CONF_FORCE_LOCK = "force_lock"  # SP-11D: keep the front panel locked whenever connected
CONF_ADDRESS_SWITCH = "address_switch"  # SG-6005: position of the address DIP switch ("off" or "on")

CONF_PRESET_SLOTS = "preset_slots"
CONF_PRESET_DESCRIPTIONS = "preset_descriptions"

CONF_INPUT_NAMES = "input_names"
CONF_AUDIO_INPUT_NAMES = "audio_input_names"
CONF_OUTPUT_NAMES = "output_names"
CONF_AUDIO_OUTPUT_NAMES = "audio_output_names"

CONF_CUSTOM_REFRESH = "custom_refresh"
CONF_REFRESH_SECONDS = "refresh_seconds"
CONF_READ_PRESETS = "read_presets"  # read what each stored preset holds (off by default)
CONF_PRESET_READ_MINUTES = "preset_read_minutes"
CONF_EDID_BLANK_SECONDS = "edid_blank_seconds"  # Protocol 3000: how often an output with no EDID is asked again
CONF_EDID_ALL_MINUTES = "edid_all_minutes"  # Protocol 3000: how often every EDID is read again
DEFAULT_EDID_BLANK_SECONDS = 30
MIN_EDID_BLANK_SECONDS = 10
MAX_EDID_BLANK_SECONDS = 600
DEFAULT_EDID_ALL_MINUTES = 30
MIN_EDID_ALL_MINUTES = 5
MAX_EDID_ALL_MINUTES = 1440
DEFAULT_PRESET_READ_MINUTES = 5
MIN_PRESET_READ_MINUTES = 1
MAX_PRESET_READ_MINUTES = 240
DEFAULT_REFRESH = 60
MIN_REFRESH = 5
MAX_REFRESH = 1800

DEFAULT_PORT = 9001
DEFAULT_VP729_PORT = 5000
DEFAULT_3000_PORT = 5000  # Protocol 3000 over Ethernet (the VS-44HN and similar)
DEFAULT_MACHINE = 1

TYPE_MATRIX = "matrix"  # the Status sensor's `type` attribute
TYPE_SCALING_SWITCHER = "scaling_switcher"
TYPE_SIGNAL_GENERATOR = "signal_generator"

SOURCE_OFF = "Off"
SOURCE_MIXED = "Mixed"
