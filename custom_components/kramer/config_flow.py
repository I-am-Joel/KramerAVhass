"""Config, reconfigure and options flows for the Kramer integration."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from . import (
    _without_refresh,
    default_input_names,
    default_output_names,
    effective_names,
    legacy_input_names,
    legacy_output_names,
)
from .address import entries_at_address, name_in_use, unique_default_name
from .const import (
    CONF_AUDIO_INPUT_NAMES,
    CONF_AUDIO_OUTPUT_NAMES,
    CONF_ADDRESS_SWITCH,
    CONF_DIP8,
    CONF_FORCE_LOCK,
    CONF_HOST,
    CONF_INPUT_NAMES,
    CONF_INPUTS,
    CONF_MACHINE,
    CONF_MODEL,
    CONF_MODEL_NAME,
    CONF_MODES,
    CONF_OUTPUT_NAMES,
    CONF_OUTPUTS,
    CONF_PORT,
    CONF_PRESET_DESCRIPTIONS,
    CONF_PRESET_SLOTS,
    DEFAULT_MACHINE,
    DOMAIN,
    SOURCE_MIXED,
    SOURCE_OFF,
)
from .edid_flow import EdidOptionsMixin
from .entity import KramerData
from .models import (
    DIP8_OFF,
    DIP8_ON,
    MAX_PORTS,
    MAX_PRESET_SLOTS,
    MODELS,
    OTHER,
    OTHER_3000,
    PROTOCOL_2BYTE,
    SP11D_KEY,
    SP11D_NAME,
    SG6005_KEY,
    SG6005_NAME,
    VP436_KEY,
    VP436_NAME,
    VP729_KEY,
    VP729_NAME,
    default_name_for,
    default_port_for,
    dip8_address,
    is_protocol_3000,
    is_sp11d,
    is_sg6005,
    is_vp436,
    is_vp729,
    machine_max_for,
    model_choices,
    resolve_model_key,
    resolve_notes,
    resolve_preset_slots,
    resolve_protocol,
)
from .presets import (
    parse_descriptions,
    serialise_descriptions,
    slot_label,
    summarise_routes,
    validate_description,
)
from .protocol import (
    KramerConnectionError,
    KramerError,
    KramerTimeoutError,
    async_probe,
)
from .sp11d_protocol import async_probe_sp11d
from .twobyte import async_probe_two_byte
from .sg6005_protocol import async_probe_sg6005
from .vp436_protocol import async_probe_vp436
from .vp729_protocol import async_probe_vp729
from .protocol3000 import async_probe_3000

CONF_NAME = "name"
GO_BACK = "go_back"  # an optional tick box on every form: leave without saving
UNAVAILABLE = "The unit is not answering just now, so that could not be done. Try again when it is connected."


def _go_back_field() -> dict[Any, Any]:
    return {vol.Optional(GO_BACK, default=False): BooleanSelector()}


def _kind(model: str | None) -> str:
    """Return the kind of device a model is: matrix switcher, VP-729, VP-436/437XL or SP-11D (they cannot be swapped)."""
    if model == VP729_KEY:
        return "vp729"
    if model == VP436_KEY:
        return "vp436"
    if model == SG6005_KEY:
        return "sg6005"
    return "sp11d" if model == SP11D_KEY else "matrix"


def _number(minimum: int, maximum: int) -> NumberSelector:
    return NumberSelector(NumberSelectorConfig(min=minimum, max=maximum, step=1, mode=NumberSelectorMode.BOX))


def _model_selector() -> SelectSelector:
    options = [{"value": key, "label": label} for key, label in model_choices()]
    return SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN))


def _no_reply_key(vp729: bool, sp11d: bool, vp436: bool = False, sg6005: bool = False) -> str:
    """Return the translation key of the "connected, but no answer" error for this kind of device."""
    if sg6005:
        return "no_reply_sg6005"
    if vp436:
        return "no_reply_vp436"
    return "no_reply_vp729" if vp729 else "no_reply_sp11d" if sp11d else "no_reply"


def _no_reply_3000_key(data: dict[str, Any]) -> str:
    """Return the "connected, but no answer" error for a Protocol 3000 matrix (the VS-44HN has its own advice)."""
    return "no_reply_vs44hn" if data.get(CONF_MODEL) == "vs-44hn" else "no_reply_3000"


class KramerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle setup and reconfiguration."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise."""
        self._data: dict[str, Any] = {}
        self._model: str | None = None
        self._carried: dict[str, str] = {}
        self._shared_ok = False
        self._pending: dict[str, Any] | None = None
        self._shared_names = ""
        self._found: dict[str, Any] = {}

    # -- helpers --------------------------------------------------------

    def _current(self) -> dict[str, Any]:
        """Values to pre-fill: the entry being reconfigured, else defaults."""
        if self.source == "reconfigure":
            entry = self._get_reconfigure_entry()
            return {CONF_NAME: entry.title, **entry.data, **self._data}
        return dict(self._data)

    async def _finish(self, errors: dict[str, str]) -> ConfigFlowResult | None:
        """Test the connection and save. Returns None if there were errors."""
        data = self._data
        vp729 = is_vp729(data)
        sp11d = is_sp11d(data)
        vp436 = is_vp436(data)
        sg6005 = is_sg6005(data)
        host, port = data[CONF_HOST], data[CONF_PORT]
        machine = data.get(CONF_MACHINE, DEFAULT_MACHINE)
        skip_probe = False
        p3000 = is_protocol_3000(data)
        if self.source == "reconfigure":
            old = self._get_reconfigure_entry().data
            skip_probe = (
                old.get(CONF_HOST) == host
                and int(old.get(CONF_PORT, 0)) == port
                and (
                    vp729
                    or vp436
                    or (old.get(CONF_ADDRESS_SWITCH) == data.get(CONF_ADDRESS_SWITCH) if sg6005 else False)
                    or p3000
                    or (old.get(CONF_DIP8) == data.get(CONF_DIP8) if sp11d else int(old.get(CONF_MACHINE, 0)) == machine)
                )
            )
        if not skip_probe:
            try:
                if vp729:
                    await async_probe_vp729(host, port)
                elif vp436:
                    await async_probe_vp436(host, port)
                elif sg6005:
                    await async_probe_sg6005(host, port, 1 if data.get(CONF_ADDRESS_SWITCH) == DIP8_ON else 0)
                elif sp11d:
                    await async_probe_sp11d(host, port, dip8_address(data.get(CONF_DIP8)))
                elif is_protocol_3000(data):
                    self._found = await async_probe_3000(host, port)
                elif resolve_protocol(data) == PROTOCOL_2BYTE:
                    await async_probe_two_byte(host, port, machine, MODELS[resolve_model_key(data.get(CONF_MODEL))].reply_id)
                else:
                    await async_probe(host, port, machine)
            except KramerTimeoutError:
                errors["base"] = _no_reply_3000_key(data) if p3000 else _no_reply_key(vp729, sp11d, vp436, sg6005)
                return None
            except KramerConnectionError:
                errors["base"] = "cannot_connect"
                return None
            except KramerError:
                errors["base"] = _no_reply_3000_key(data) if p3000 else _no_reply_key(vp729, sp11d, vp436, sg6005)
                return None

        title = data.pop(CONF_NAME)
        if self.source == "reconfigure":
            return self.async_update_reload_and_abort(self._get_reconfigure_entry(), title=title, data=data)
        # Each device gets its own identity, so two devices can share an address (only one enabled at a time).
        await self.async_set_unique_id(f"{host}:{port}:{uuid.uuid4().hex[:8]}")
        return self.async_create_entry(title=title, data=data)

    # -- steps ----------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """First screen: which model it is. The address comes next."""
        errors: dict[str, str] = {}
        cur = self._current()
        if user_input is not None:
            model = user_input[CONF_MODEL]
            if self.source == "reconfigure" and _kind(model) != _kind(self._get_reconfigure_entry().data.get(CONF_MODEL)):
                # A matrix switcher, a VP-729 and an SP-11D are different kinds of device: add a new entry instead.
                errors["base"] = "type_change"
                return self._model_form({**cur, CONF_MODEL: model}, errors)
            if model != self._model:
                self._data = {}  # a different model: start the next screens afresh
            self._model = model
            return await self.async_step_connection()
        return self._model_form(cur, errors)

    def _model_form(self, cur: dict[str, Any], errors: dict[str, str]) -> ConfigFlowResult:
        """Show the model screen."""
        choices = [key for key, _ in model_choices()]
        current = cur.get(CONF_MODEL)
        default = resolve_model_key(current) or (current if current in (OTHER, OTHER_3000, VP729_KEY, SP11D_KEY, VP436_KEY, SG6005_KEY) else choices[0])
        schema = vol.Schema({vol.Required(CONF_MODEL, default=default): _model_selector()})
        step = "reconfigure" if self.source == "reconfigure" else "user"
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the setup screens, pre-filled."""
        return await self.async_step_user(user_input)

    async def async_step_connection(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Second screen: name and address (and machine number for a matrix switcher)."""
        errors: dict[str, str] = self._carried
        self._carried = {}
        cur = self._current()
        model = self._model or VP729_KEY
        vp729 = model == VP729_KEY
        sp11d = model == SP11D_KEY
        vp436 = model == VP436_KEY
        sg6005 = model == SG6005_KEY
        shared_ok, self._shared_ok = self._shared_ok, False
        if user_input is not None:
            self._data.update(
                {
                    CONF_NAME: user_input[CONF_NAME].strip(),
                    CONF_HOST: user_input[CONF_HOST].strip(),
                    CONF_PORT: int(user_input[CONF_PORT]),
                }
            )
            own_id = self._get_reconfigure_entry().entry_id if self.source == "reconfigure" else None
            placeholders: dict[str, str] = {}
            if not self._data[CONF_NAME]:
                errors[CONF_NAME] = "name_required"
            elif name_in_use(self.hass, self._data[CONF_NAME], own_id):
                errors["base"] = "name_in_use"
                placeholders = {"name": self._data[CONF_NAME]}
            else:
                sharing = entries_at_address(self.hass, self._data[CONF_HOST], self._data[CONF_PORT], own_id)
                enabled = [entry for entry in sharing if entry.disabled_by is None]
                if enabled:
                    errors["base"] = "address_in_use"
                    placeholders = {
                        "entry": enabled[0].title,
                        "host": self._data[CONF_HOST],
                        "port": str(self._data[CONF_PORT]),
                    }
                elif sharing and not shared_ok:
                    self._pending = user_input
                    self._shared_names = ", ".join(f'"{entry.title}"' for entry in sharing)
                    return await self.async_step_shared()
            if errors:
                cur = {**cur, **user_input}  # keep what was typed
                return self._connection_form(cur, errors, model, vp729, placeholders)
            if vp729:
                self._data.pop(CONF_MACHINE, None)
                self._data.update({CONF_MODEL: VP729_KEY, CONF_MODEL_NAME: VP729_NAME})
            elif sp11d:
                self._data.pop(CONF_MACHINE, None)
                self._data.update(
                    {
                        CONF_MODEL: SP11D_KEY,
                        CONF_MODEL_NAME: SP11D_NAME,
                        CONF_DIP8: user_input[CONF_DIP8],
                        CONF_FORCE_LOCK: bool(user_input.get(CONF_FORCE_LOCK, False)),
                    }
                )
            elif vp436:
                self._data.pop(CONF_MACHINE, None)
                self._data.update({CONF_MODEL: VP436_KEY, CONF_MODEL_NAME: VP436_NAME})
            elif sg6005:
                self._data.pop(CONF_MACHINE, None)
                self._data.update(
                    {CONF_MODEL: SG6005_KEY, CONF_MODEL_NAME: SG6005_NAME, CONF_ADDRESS_SWITCH: user_input[CONF_ADDRESS_SWITCH]}
                )
            elif model == OTHER_3000:
                self._data.pop(CONF_MACHINE, None)
                self._data[CONF_MODEL] = OTHER_3000
                self._found = {}
                try:
                    self._found = await async_probe_3000(self._data[CONF_HOST], self._data[CONF_PORT])
                except KramerConnectionError:
                    errors["base"] = "cannot_connect"
                except KramerError:
                    errors["base"] = "no_reply_3000"
                if errors:
                    return self._connection_form({**cur, **user_input}, errors, model, vp729)
                found = self._found
                self._data[CONF_MODEL_NAME] = str(found.get("model") or self._data.get(CONF_MODEL_NAME) or "Matrix switcher")
                if found.get("inputs") and found.get("outputs"):
                    self._data.update(
                        {
                            CONF_INPUTS: int(found["inputs"]),
                            CONF_OUTPUTS: int(found["outputs"]),
                            CONF_MODES: False,
                            CONF_PRESET_SLOTS: int(found.get("presets") or 0),
                        }
                    )
                else:
                    return await self.async_step_other_3000()
            elif is_protocol_3000({CONF_MODEL: model}):
                self._data.pop(CONF_MACHINE, None)
                m = MODELS[model]
                self._data.update(
                    {
                        CONF_MODEL: m.key,
                        CONF_MODEL_NAME: m.name,
                        CONF_INPUTS: m.inputs,
                        CONF_OUTPUTS: m.outputs,
                        CONF_MODES: m.supports_modes,
                    }
                )
            else:
                self._data[CONF_MACHINE] = int(user_input[CONF_MACHINE])
                if model == OTHER:
                    return await self.async_step_other()
                else:
                    m = MODELS[model]
                    self._data.update(
                        {
                            CONF_MODEL: m.key,
                            CONF_MODEL_NAME: m.name,
                            CONF_INPUTS: m.inputs,
                            CONF_OUTPUTS: m.outputs,
                            CONF_MODES: m.supports_modes,
                        }
                    )
            if (result := await self._finish(errors)) is not None:
                return result
            cur = {**cur, **user_input}  # an error: keep what was typed

        return self._connection_form(cur, errors, model, vp729)

    def _connection_form(
        self,
        cur: dict[str, Any],
        errors: dict[str, str],
        model: str,
        vp729: bool,
        extra: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Show the name and address screen."""
        label = dict(model_choices())[model]
        sp11d = model == SP11D_KEY
        # Keep a saved port when the unit is being reconfigured as the same kind of unit.
        saved = self._get_reconfigure_entry().data if self.source == "reconfigure" else {}
        same_kind = bool(saved) and _kind(saved.get(CONF_MODEL)) == _kind(model)
        port = int(cur[CONF_PORT]) if CONF_PORT in cur and (same_kind or self._data.get(CONF_PORT)) else default_port_for(model)
        # The name starts as the model's name (numbered if that is taken); "Other" starts empty and is required.
        name = cur.get(CONF_NAME) or unique_default_name(self.hass, default_name_for(model))
        name_key = vol.Required(CONF_NAME, default=name) if name else vol.Required(CONF_NAME)
        fields: dict[Any, Any] = {
            name_key: TextSelector(),
            vol.Required(CONF_HOST, default=cur.get(CONF_HOST, "")): TextSelector(),
            vol.Required(CONF_PORT, default=port): _number(1, 65535),
        }
        if sp11d:
            fields[vol.Required(CONF_DIP8, default=cur.get(CONF_DIP8, DIP8_OFF))] = SelectSelector(
                SelectSelectorConfig(
                    options=[{"value": DIP8_OFF, "label": "Off (default)"}, {"value": DIP8_ON, "label": "On"}],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
            fields[vol.Required(CONF_FORCE_LOCK, default=bool(cur.get(CONF_FORCE_LOCK, False)))] = BooleanSelector()
        elif model == SG6005_KEY:
            fields[vol.Required(CONF_ADDRESS_SWITCH, default=cur.get(CONF_ADDRESS_SWITCH, DIP8_OFF))] = SelectSelector(
                SelectSelectorConfig(
                    options=[{"value": DIP8_OFF, "label": "Off (default)"}, {"value": DIP8_ON, "label": "On"}],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        elif not vp729 and model != VP436_KEY and not is_protocol_3000({CONF_MODEL: model}):
            fields[vol.Required(CONF_MACHINE, default=int(cur.get(CONF_MACHINE, DEFAULT_MACHINE)))] = _number(1, machine_max_for(model))
        note = (
            "Its Ethernet port is 5000 unless changed on the unit's network module, and \"Password Required\" "
            "on that port must be set to No."
            if vp729
            else "DIP switch 8 on the rear of the device selects its address. Choose Off or On to match the switch's position."
            if sp11d
            else "Set \"Device address control\" to match the configuration of DIP switch 1 on the rear panel of the device."
            if model == SG6005_KEY
            else ""
            if model == VP436_KEY
            else "Make sure it is in Protocol 3000 mode."
            if model == OTHER_3000
            else "The unit must be in Protocol 3000, which is its factory setting."
            if is_protocol_3000({CONF_MODEL: model})
            else "The machine number below should match that which is configured on your device."
        )
        return self.async_show_form(
            step_id="connection",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={"model": label, "note": note, "intro": "Device IP address." if model == OTHER_3000 else f"Address of your {label}.", **(extra or {})},
        )


    async def async_step_shared(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Tell the user another (disabled) device already uses this address; they continue or go back."""
        return self.async_show_menu(
            step_id="shared",
            menu_options=["shared_continue", "connection"],
            description_placeholders={
                "entry": self._shared_names,
                "host": self._data[CONF_HOST],
                "port": str(self._data[CONF_PORT]),
            },
        )

    async def async_step_shared_continue(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Continue after the user accepted sharing the address with the disabled device(s)."""
        self._shared_ok = True
        return await self.async_step_connection(self._pending)

    async def async_step_other(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Third screen for models not in the library."""
        errors: dict[str, str] = {}
        cur = self._current()
        if user_input is not None:
            self._data.update(
                {
                    CONF_MODEL: OTHER,
                    CONF_MODEL_NAME: user_input[CONF_MODEL_NAME].strip() or "Matrix switcher",
                    CONF_INPUTS: int(user_input[CONF_INPUTS]),
                    CONF_OUTPUTS: int(user_input[CONF_OUTPUTS]),
                    CONF_MODES: user_input[CONF_MODES],
                    CONF_PRESET_SLOTS: int(user_input[CONF_PRESET_SLOTS]),
                }
            )
            if (result := await self._finish(errors)) is not None:
                return result
            # The connection details are on the previous screen, so go back there with
            # the error and everything typed so far (on both screens) kept.
            self._carried = errors
            return await self.async_step_connection()

        schema = vol.Schema(
            {
                vol.Required(CONF_MODEL_NAME, default=cur.get(CONF_MODEL_NAME, "")): TextSelector(),
                vol.Required(CONF_INPUTS, default=int(cur.get(CONF_INPUTS, 8))): _number(1, MAX_PORTS),
                vol.Required(CONF_OUTPUTS, default=int(cur.get(CONF_OUTPUTS, 8))): _number(1, MAX_PORTS),
                vol.Required(CONF_MODES, default=bool(cur.get(CONF_MODES, False))): BooleanSelector(),
                vol.Required(CONF_PRESET_SLOTS, default=int(cur.get(CONF_PRESET_SLOTS, 0))): _number(
                    0, MAX_PRESET_SLOTS
                ),
            }
        )
        return self.async_show_form(step_id="other", data_schema=schema, errors=errors)

    async def async_step_other_3000(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manual form for a Protocol 3000 matrix that did not report its size."""
        errors: dict[str, str] = {}
        cur = self._current()
        if user_input is not None:
            self._data.update(
                {
                    CONF_MODEL: OTHER_3000,
                    CONF_MODEL_NAME: user_input[CONF_MODEL_NAME].strip() or "Matrix switcher",
                    CONF_INPUTS: int(user_input[CONF_INPUTS]),
                    CONF_OUTPUTS: int(user_input[CONF_OUTPUTS]),
                    CONF_MODES: False,
                    CONF_PRESET_SLOTS: int(user_input[CONF_PRESET_SLOTS]),
                }
            )
            if (result := await self._finish(errors)) is not None:
                return result
            self._carried = errors
            return await self.async_step_connection()

        schema = vol.Schema(
            {
                vol.Required(CONF_MODEL_NAME, default=cur.get(CONF_MODEL_NAME, "")): TextSelector(),
                vol.Required(CONF_INPUTS, default=int(cur.get(CONF_INPUTS, 4))): _number(1, MAX_PORTS),
                vol.Required(CONF_OUTPUTS, default=int(cur.get(CONF_OUTPUTS, 4))): _number(1, MAX_PORTS),
                vol.Required(CONF_PRESET_SLOTS, default=int(cur.get(CONF_PRESET_SLOTS, 0))): _number(0, MAX_PRESET_SLOTS),
            }
        )
        return self.async_show_form(step_id="other_3000", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return KramerOptionsFlow()


def _parse_names(text: str, defaults: list[str]) -> tuple[list[str], str | None]:
    """Turn one-name-per-line text into a full list, or return an error key."""
    lines = [line.strip() for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) > len(defaults):
        return [], "too_many_names"
    names = [lines[i] if i < len(lines) and lines[i] else d for i, d in enumerate(defaults)]
    return names, None


class KramerOptionsFlow(EdidOptionsMixin, OptionsFlow):
    """Rename inputs and outputs, and work with stored setups (presets)."""

    def __init__(self) -> None:
        """Initialise."""
        self._slot = 0
        self._contents: dict[int, str] = {}
        self._result = ""  # what the last action did, shown once on the menu it returns to

    # -- helpers: the dialogue stays open ---------------------------------
    # Nothing here ends the dialogue except Finish. Every action saves as it goes, then returns to the menu it came
    # from with a message saying what happened.

    def _take_result(self) -> str:
        """Return the last action's message, formatted for a menu, and forget it."""
        result, self._result = self._result, ""
        return f"\n\n**{result}**" if result else ""

    def _menu(self, step_id: str, options: list[str], placeholders: dict[str, str] | None = None) -> ConfigFlowResult:
        """Show a menu with the last action's result."""
        return self.async_show_menu(
            step_id=step_id,
            menu_options=options,
            description_placeholders={**(placeholders or {}), "result": self._take_result()},
        )

    async def _return_to(self, step: str, result: str = "") -> ConfigFlowResult:
        """Go back to a menu, saying what happened."""
        self._result = result
        return await getattr(self, f"async_step_{step}")()

    def _went_back(self, user_input: dict[str, Any] | None) -> bool:
        """Return whether a form was submitted with 'Go back without saving' ticked."""
        return bool(user_input and user_input.get(GO_BACK))

    async def _save(self, options: dict[str, Any]) -> None:
        """Save the options now, and wait for the integration to reload with them (if it needs to)."""
        entry = self.config_entry
        applied = getattr(getattr(entry, "runtime_data", None), "applied_options", None)
        needs_reload = applied is not None and _without_refresh(options) != applied
        if not self.hass.config_entries.async_update_entry(entry, options=options) or not needs_reload:
            return
        for _ in range(10):  # the reload starts in the background: wait for the entry to leave "loaded"
            if entry.state is not ConfigEntryState.LOADED:
                break
            await asyncio.sleep(0.1)
        for _ in range(200):  # then wait up to 20 seconds for it to come back
            if entry.state is ConfigEntryState.LOADED:
                break
            await asyncio.sleep(0.1)
        for _ in range(100):  # and for the unit to answer again
            if self._live_data() is not None:
                break
            await asyncio.sleep(0.1)

    # -- helpers --------------------------------------------------------

    def _live_data(self) -> KramerData | None:
        """Return the running unit's data, or None if it is not loaded and answering."""
        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return None
        data: KramerData = entry.runtime_data
        return data if data.client.available else None

    def _descriptions(self) -> dict[int, str]:
        return parse_descriptions(
            self.config_entry.options.get(CONF_PRESET_DESCRIPTIONS), resolve_preset_slots(self.config_entry.data)
        )

    def _placeholders(self, data: KramerData) -> dict[str, str]:
        filled = data.client.preset_defined.get(self._slot)
        state = "Filled" if filled else "Empty" if filled is False else "Not checked"
        return {
            "preset": f"{self._slot:02d}",
            "state": state,
            "description": self._descriptions().get(self._slot, "(none)"),
            "contents": self._contents.get(self._slot, ""),
            "error": "",
        }

    async def _read_contents(self, data: KramerData) -> None:
        """Remember a readable summary of what the chosen slot holds."""
        if self._slot in self._contents:
            return
        try:
            stored = await data.client.async_read_preset(self._slot)
        except KramerError:
            self._contents[self._slot] = "It could not be read just now."
            return
        audio = f"; audio {summarise_routes(stored.audio)}" if data.has_audio else ""
        self._contents[self._slot] = f"It currently holds: video {summarise_routes(stored.video)}{audio}."

    # -- steps ----------------------------------------------------------

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the device name and notes, then choose between names and presets."""
        if is_vp729(self.config_entry.data):
            return self.async_abort(reason="no_options")
        if is_sp11d(self.config_entry.data) or is_vp436(self.config_entry.data) or is_sg6005(self.config_entry.data):
            return await self.async_step_init_notes()
        notes = resolve_notes(self.config_entry.data)
        has_presets = resolve_preset_slots(self.config_entry.data) > 0
        menu = ["names", "presets"] if has_presets else ["names"]
        if is_protocol_3000(self.config_entry.data):
            menu.append("edid")
        menu.append("finish")
        return self._menu("init", menu, {"notes": notes or " ", "name": self.config_entry.title})

    async def async_step_finish(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Close the dialogue. Everything has already been saved."""
        return self.async_create_entry(data=dict(self.config_entry.options))

    async def async_step_init_notes(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the notes of an SP-11D or VP-436/437XL (they have no names or presets to configure here)."""
        return self._menu(
            "init_notes", ["finish"], {"notes": resolve_notes(self.config_entry.data), "name": self.config_entry.title}
        )

    async def async_step_names(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Edit the names, one per line (units with separate audio also have audio input names)."""
        entry = self.config_entry
        inputs, outputs = int(entry.data[CONF_INPUTS]), int(entry.data[CONF_OUTPUTS])
        breakaway = bool(entry.data.get(CONF_MODES, True))
        in_defaults = default_input_names(inputs, " Video" if breakaway else "")
        audio_defaults = default_input_names(inputs, " Audio")
        out_defaults = default_output_names(outputs, " Video" if breakaway else "")
        audio_out_defaults = default_output_names(outputs, " Audio")
        errors: dict[str, str] = {}
        if self._went_back(user_input):
            return await self._return_to("init")

        def check_inputs(key: str, names: list[str], error: str | None) -> None:
            if error:
                errors[key] = error
            elif {n.casefold() for n in names} & {SOURCE_OFF.casefold(), SOURCE_MIXED.casefold()}:
                errors[key] = "reserved_name"
            elif len({n.casefold() for n in names}) != len(names):
                errors[key] = "duplicate_names"

        if user_input is not None:
            in_names, err_in = _parse_names(user_input[CONF_INPUT_NAMES], in_defaults)
            out_names, err_out = _parse_names(user_input[CONF_OUTPUT_NAMES], out_defaults)
            check_inputs(CONF_INPUT_NAMES, in_names, err_in)
            audio_names: list[str] = []
            if breakaway:
                audio_names, err_audio = _parse_names(user_input[CONF_AUDIO_INPUT_NAMES], audio_defaults)
                check_inputs(CONF_AUDIO_INPUT_NAMES, audio_names, err_audio)
            audio_out_names: list[str] = []
            if err_out:
                errors[CONF_OUTPUT_NAMES] = err_out
            elif len({n.casefold() for n in out_names}) != len(out_names):
                errors[CONF_OUTPUT_NAMES] = "duplicate_names"
            elif breakaway:
                audio_out_names, err_ao = _parse_names(user_input[CONF_AUDIO_OUTPUT_NAMES], audio_out_defaults)
                if err_ao:
                    errors[CONF_AUDIO_OUTPUT_NAMES] = err_ao
                elif len({n.casefold() for n in audio_out_names}) != len(audio_out_names):
                    errors[CONF_AUDIO_OUTPUT_NAMES] = "duplicate_names"
            if not errors:
                saved = {
                    **entry.options,
                    CONF_INPUT_NAMES: [n if n != d else "" for n, d in zip(in_names, in_defaults, strict=True)],
                    CONF_OUTPUT_NAMES: [n if n != d else "" for n, d in zip(out_names, out_defaults, strict=True)],
                }
                if breakaway:
                    saved[CONF_AUDIO_INPUT_NAMES] = [
                        n if n != d else "" for n, d in zip(audio_names, audio_defaults, strict=True)
                    ]
                    saved[CONF_AUDIO_OUTPUT_NAMES] = [
                        n if n != d else "" for n, d in zip(audio_out_names, audio_out_defaults, strict=True)
                    ]
                await self._save(saved)
                return await self._return_to("init", "Names saved.")

        saved_in = effective_names(entry.options.get(CONF_INPUT_NAMES), in_defaults, legacy_input_names(inputs))
        saved_out = effective_names(entry.options.get(CONF_OUTPUT_NAMES), out_defaults, legacy_output_names(outputs))
        multiline = TextSelector(TextSelectorConfig(multiline=True))
        typed = user_input or {}  # after an error, keep what was typed
        fields: dict[Any, Any] = {
            vol.Required(CONF_INPUT_NAMES, default=typed.get(CONF_INPUT_NAMES, "\n".join(saved_in))): multiline
        }
        if breakaway:
            saved_audio = effective_names(entry.options.get(CONF_AUDIO_INPUT_NAMES), audio_defaults)
            fields[
                vol.Required(CONF_AUDIO_INPUT_NAMES, default=typed.get(CONF_AUDIO_INPUT_NAMES, "\n".join(saved_audio)))
            ] = multiline
        fields[vol.Required(CONF_OUTPUT_NAMES, default=typed.get(CONF_OUTPUT_NAMES, "\n".join(saved_out)))] = multiline
        if breakaway:
            saved_audio_out = effective_names(
                entry.options.get(CONF_AUDIO_OUTPUT_NAMES), audio_out_defaults, legacy_output_names(outputs)
            )
            fields[
                vol.Required(
                    CONF_AUDIO_OUTPUT_NAMES, default=typed.get(CONF_AUDIO_OUTPUT_NAMES, "\n".join(saved_audio_out))
                )
            ] = multiline
        # Units with separate audio get a form with "Video output names" and "Audio output names".
        fields.update(_go_back_field())
        step = "names_av" if breakaway else "names"
        return self.async_show_form(step_id=step, data_schema=vol.Schema(fields), errors=errors)

    async def async_step_names_av(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the names step for units with separate audio (this form has its own wording)."""
        return await self.async_step_names(user_input)

    async def async_step_presets(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose a slot (every slot is listed, with whether it is filled on the unit)."""
        data = self._live_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)
        if self._went_back(user_input):
            return await self._return_to("init")
        if user_input is not None:
            self._slot = int(user_input["preset"])
            self._contents.pop(self._slot, None)
            return await self.async_step_slot()

        await data.client.async_scan_presets()
        descriptions = self._descriptions()
        options = [
            {
                "value": str(slot),
                "label": slot_label(slot, data.client.preset_defined.get(slot), descriptions.get(slot)),
            }
            for slot in range(1, data.preset_slots + 1)
        ]
        schema = vol.Schema(
            {
                vol.Required("preset", default=str(self._slot or 1)): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                ),
                **_go_back_field(),
            }
        )
        return self.async_show_form(step_id="presets", data_schema=schema)

    async def async_step_slot(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose what to do with the slot."""
        data = self._live_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)
        menu = ["store", "recall", "describe"]
        if self._slot in self._descriptions():
            menu.append("forget")
        menu += ["presets", "finish"]
        return self._menu("slot", menu, self._placeholders(data))

    def _scope_field(self, data: KramerData) -> dict[Any, Any]:
        """Return the 'everything or audio only' field for models with separate audio."""
        if not data.supports_modes:
            return {}
        return {
            vol.Required("scope", default="all"): SelectSelector(
                SelectSelectorConfig(
                    options=["all", "audio"], mode=SelectSelectorMode.LIST, translation_key="preset_scope"
                )
            )
        }

    async def async_step_store(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Store the present routing in the slot, confirming first if it would overwrite."""
        data = self._live_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)
        if self._went_back(user_input):
            return await self._return_to("slot")
        client = data.client
        try:
            filled = await client.async_preset_defined(self._slot)
        except KramerError:
            return await self._return_to("init", UNAVAILABLE)
        if filled:
            await self._read_contents(data)
        errors: dict[str, str] = {}
        placeholders = self._placeholders(data)

        if user_input is not None:
            if filled and not user_input.get("confirm"):
                errors["confirm"] = "confirm_required"
            else:
                try:
                    await client.async_store_preset(self._slot, user_input.get("scope") == "audio")
                except KramerError as err:
                    errors["base"] = "command_failed"
                    placeholders["error"] = str(err)
                else:
                    self._contents.pop(self._slot, None)
                    return await self._return_to("slot", f"Stored the present setup in preset {self._slot:02d}.")

        fields: dict[Any, Any] = self._scope_field(data)
        if filled:
            fields[vol.Required("confirm", default=False)] = BooleanSelector()
        fields.update(_go_back_field())
        placeholders["warning"] = (
            f"**Preset {self._slot:02d} is filled and storing will overwrite it.** {placeholders['contents']}"
            if filled
            else f"Preset {self._slot:02d} is empty, so nothing will be overwritten."
        )
        return self.async_show_form(
            step_id="store", data_schema=vol.Schema(fields), errors=errors, description_placeholders=placeholders
        )

    async def async_step_recall(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Recall the slot, after confirmation."""
        data = self._live_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)
        if self._went_back(user_input):
            return await self._return_to("slot")
        client = data.client
        try:
            filled = await client.async_preset_defined(self._slot)
        except KramerError:
            return await self._return_to("init", UNAVAILABLE)
        placeholders = self._placeholders(data)
        if not filled:
            return await self._return_to("slot", f"Preset {self._slot:02d} is empty, so there is nothing to recall.")
        await self._read_contents(data)
        placeholders = self._placeholders(data)
        errors: dict[str, str] = {}

        if user_input is not None:
            if not user_input.get("confirm"):
                errors["confirm"] = "confirm_required"
            else:
                try:
                    await client.async_recall_preset(self._slot, user_input.get("scope") == "audio")
                except KramerError as err:
                    errors["base"] = "command_failed"
                    placeholders["error"] = str(err)
                else:
                    return await self._return_to("slot", f"Recalled preset {self._slot:02d}.")

        fields: dict[Any, Any] = self._scope_field(data)
        fields[vol.Required("confirm", default=False)] = BooleanSelector()
        fields.update(_go_back_field())
        return self.async_show_form(
            step_id="recall", data_schema=vol.Schema(fields), errors=errors, description_placeholders=placeholders
        )

    async def async_step_describe(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set the Home Assistant description for the slot (kept in Home Assistant, not on the unit)."""
        data = self._live_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)
        if self._went_back(user_input):
            return await self._return_to("slot")
        descriptions = self._descriptions()
        errors: dict[str, str] = {}
        if user_input is not None:
            text = user_input["description"].strip()
            if error := validate_description(text, self._slot, descriptions):
                errors["description"] = error
            else:
                descriptions[self._slot] = text
                await self._save(
                    {**self.config_entry.options, CONF_PRESET_DESCRIPTIONS: serialise_descriptions(descriptions)}
                )
                return await self._return_to("slot", f"Description saved for preset {self._slot:02d}.")
        schema = vol.Schema(
            {
                vol.Required("description", default=descriptions.get(self._slot, "")): TextSelector(),
                **_go_back_field(),
            }
        )
        return self.async_show_form(
            step_id="describe",
            data_schema=schema,
            errors=errors,
            description_placeholders=self._placeholders(data),
        )

    async def async_step_forget(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Remove the Home Assistant description. The preset on the unit is not touched."""
        data = self._live_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)
        if self._went_back(user_input):
            return await self._return_to("slot")
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get("confirm"):
                errors["confirm"] = "confirm_required"
            else:
                descriptions = self._descriptions()
                descriptions.pop(self._slot, None)
                await self._save(
                    {**self.config_entry.options, CONF_PRESET_DESCRIPTIONS: serialise_descriptions(descriptions)}
                )
                return await self._return_to("slot", f"Forgot the Home Assistant description of preset {self._slot:02d}.")
        schema = vol.Schema({vol.Required("confirm", default=False): BooleanSelector(), **_go_back_field()})
        return self.async_show_form(
            step_id="forget",
            data_schema=schema,
            errors=errors,
            description_placeholders=self._placeholders(data),
        )
