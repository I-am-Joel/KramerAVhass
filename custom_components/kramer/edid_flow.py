"""The Configure > EDID profiles screens for Protocol 3000 matrices (mixed into the options flow)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.exceptions import HomeAssistantError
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

from . import edid_actions
from .const import (
    CONF_EDID_ALL_MINUTES,
    CONF_EDID_BLANK_SECONDS,
    DEFAULT_EDID_ALL_MINUTES,
    DEFAULT_EDID_BLANK_SECONDS,
    MAX_EDID_ALL_MINUTES,
    MAX_EDID_BLANK_SECONDS,
    MIN_EDID_ALL_MINUTES,
    MIN_EDID_BLANK_SECONDS,
)
from .edid import decode
from .edid_store import EdidStore, EdidStoreError, async_get_store
from .entity import KramerData

UNAVAILABLE = "The unit is not answering just now, so that could not be done. Try again when it is connected."
GO_BACK = "go_back"

SOURCE_TEXT = "text"
SOURCE_FILE = "file"


def _select(options: list[tuple[str, str]]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[{"value": value, "label": label} for value, label in options], mode=SelectSelectorMode.DROPDOWN
        )
    )


class EdidOptionsMixin:
    """Screens to save, load, back up, restore, delete, copy and reset EDIDs."""

    def _edid_data(self) -> KramerData | None:
        """Return the running unit's data (the options flow provides this)."""
        return self._live_data()  # type: ignore[attr-defined, no-any-return]

    async def async_step_edid(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose what to do with EDIDs."""
        data = self._edid_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)  # type: ignore[attr-defined, no-any-return]
        store = await async_get_store(self.hass)  # type: ignore[attr-defined]
        menu = ["edid_save", "edid_load", "edid_backup"]
        if store.backups:
            menu.append("edid_restore")
        if store.profiles or store.backups:
            menu.append("edid_delete")
        menu += ["edid_copy", "edid_reset", "edid_reading", "init", "finish"]
        return self._menu("edid", menu, {"summary": self._edid_summary(data, store)})  # type: ignore[attr-defined, no-any-return]

    @staticmethod
    def _edid_summary(data: KramerData, store: EdidStore) -> str:
        """List what each input holds now and how many profiles and backups are saved."""
        client = data.client
        lines = []
        for number, name in enumerate(data.input_names, start=1):
            edid = getattr(client, "edids", {}).get(number)
            shown = "not read yet" if edid is None else (store.match(edid) or "Custom") + f" ({decode(edid).summary})"
            lines.append(f"- {name}: {shown}")
        lines.append(f"\n{len(store.profile_names())} saved profiles, {len(store.backup_names())} backups.")
        return "\n".join(lines)

    async def _edid_step(
        self,
        step_id: str,
        fields: dict[Any, Any],
        user_input: dict[str, Any] | None,
        run: Callable[[KramerData, dict[str, Any]], Awaitable[str]],
        *,
        confirm: bool = True,
        check: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> ConfigFlowResult:
        """Show a form; when submitted (and confirmed) run the action and finish with its message."""
        data = self._edid_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)  # type: ignore[attr-defined, no-any-return]
        if user_input is not None and user_input.get(GO_BACK):
            return await self._return_to("edid")  # type: ignore[attr-defined, no-any-return]
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            problem = check(user_input) if check else None
            if problem:
                errors["base"] = "edid_problem"
                placeholders["error"] = problem
            elif confirm and not user_input.get("confirm"):
                errors["confirm"] = "confirm_required"
            else:
                try:
                    message = await run(data, user_input)
                except HomeAssistantError as err:
                    errors["base"] = "command_failed"
                    placeholders["error"] = str(err)
                else:
                    return await self._return_to("edid", message)  # type: ignore[attr-defined, no-any-return]
        schema_fields = dict(fields)
        if confirm:
            schema_fields[vol.Required("confirm", default=False)] = BooleanSelector()
        schema_fields[vol.Optional(GO_BACK, default=False)] = BooleanSelector()
        return self.async_show_form(  # type: ignore[attr-defined, no-any-return]
            step_id=step_id,
            data_schema=vol.Schema(schema_fields),
            errors=errors,
            description_placeholders=placeholders,
        )

    def _inputs(self, data: KramerData) -> list[tuple[str, str]]:
        return [(str(n), name) for n, name in enumerate(data.input_names, start=1)]

    def _outputs(self, data: KramerData) -> list[tuple[str, str]]:
        return [(str(n), name) for n, name in enumerate(data.output_names, start=1)]

    # -- save -----------------------------------------------------------

    async def async_step_edid_save(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Save an EDID from an input, a display, pasted text or a file."""
        data = self._edid_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)  # type: ignore[attr-defined, no-any-return]
        client = data.client
        held = getattr(client, "edids", {})
        shown = getattr(client, "display_edids", {})

        def now(edid: bytes | None, missing: str) -> str:
            return f" (currently {decode(edid).summary})" if edid else f" (currently {missing})"

        sources = [
            (f"input:{n}", f"EDID on {name}{now(held.get(int(n)), 'not read yet')}") for n, name in self._inputs(data)
        ]
        sources += [
            (f"output:{n}", f"Display on {name}{now(shown.get(int(n)), 'no EDID')}") for n, name in self._outputs(data)
        ]
        sources += [(SOURCE_TEXT, "Pasted hex text"), (SOURCE_FILE, "A file")]
        typed = user_input or {}
        fields = {
            vol.Required("name", default=typed.get("name", "")): TextSelector(),
            vol.Required("source", default=typed.get("source", sources[0][0])): _select(sources),
            vol.Optional("text", default=typed.get("text", "")): TextSelector(TextSelectorConfig(multiline=True)),
            vol.Optional("file", default=typed.get("file", "")): TextSelector(),
        }

        def check(values: dict[str, Any]) -> str | None:
            if values["source"] == SOURCE_TEXT and not values.get("text", "").strip():
                return "Paste the hex text of the EDID."
            if values["source"] == SOURCE_FILE and not values.get("file", "").strip():
                return "Enter the path of the file."
            return None

        async def run(unit: KramerData, values: dict[str, Any]) -> str:
            name, source = values["name"], values["source"]
            hass = self.hass  # type: ignore[attr-defined]
            if source == SOURCE_TEXT:
                return await edid_actions.save_profile_from_text(hass, name, values["text"])
            if source == SOURCE_FILE:
                return await edid_actions.save_profile_from_file(hass, name, values["file"].strip())
            kind, _, number = source.partition(":")
            if kind == "input":
                return await edid_actions.save_profile_from_input(hass, unit, int(number), name)
            return await edid_actions.save_profile_from_display(hass, unit, int(number), name)

        return await self._edid_step("edid_save", fields, user_input, run, confirm=False, check=check)

    # -- load -----------------------------------------------------------

    async def async_step_edid_load(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Load a saved profile onto an input."""
        data = self._edid_data()
        store = await async_get_store(self.hass)  # type: ignore[attr-defined]
        if data is None:
            return await self._return_to("init", UNAVAILABLE)  # type: ignore[attr-defined, no-any-return]
        names = store.profile_names()
        if not names:
            return await self._return_to("edid", "Nothing has been saved yet.")  # type: ignore[attr-defined, no-any-return]
        fields = {
            vol.Required("input", default="1"): _select(self._inputs(data)),
            vol.Required("profile", default=names[0]): _select([(n, n) for n in names]),
        }

        async def run(unit: KramerData, values: dict[str, Any]) -> str:
            return await edid_actions.load_profile(self.hass, unit, int(values["input"]), values["profile"])  # type: ignore[attr-defined]

        return await self._edid_step("edid_load", fields, user_input, run)

    # -- backup and restore ---------------------------------------------

    async def async_step_edid_backup(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Save the EDIDs on every input under a name."""
        typed = user_input or {}
        fields = {vol.Required("name", default=typed.get("name", "")): TextSelector()}

        async def run(unit: KramerData, values: dict[str, Any]) -> str:
            return await edid_actions.backup_inputs(self.hass, unit, values["name"])  # type: ignore[attr-defined]

        return await self._edid_step("edid_backup", fields, user_input, run, confirm=False)

    async def async_step_edid_restore(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Put a saved set of EDIDs back on the unit."""
        store = await async_get_store(self.hass)  # type: ignore[attr-defined]
        names = store.backup_names()
        if not names:
            return await self._return_to("edid", "Nothing has been saved yet.")  # type: ignore[attr-defined, no-any-return]
        fields = {vol.Required("backup", default=names[0]): _select([(n, n) for n in names])}

        async def run(unit: KramerData, values: dict[str, Any]) -> str:
            return await edid_actions.restore_backup(self.hass, unit, values["backup"])  # type: ignore[attr-defined]

        return await self._edid_step("edid_restore", fields, user_input, run)

    # -- delete ---------------------------------------------------------

    async def async_step_edid_delete(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Forget a saved profile or backup in Home Assistant (the unit is not changed)."""
        store = await async_get_store(self.hass)  # type: ignore[attr-defined]
        options = [(f"profile:{n}", f"Profile: {n}") for n in store.profile_names()]
        options += [(f"backup:{n}", f"Backup: {n}") for n in store.backup_names()]
        if not options:
            return await self._return_to("edid", "Nothing has been saved yet.")  # type: ignore[attr-defined, no-any-return]
        fields = {vol.Required("item", default=options[0][0]): _select(options)}

        async def run(unit: KramerData, values: dict[str, Any]) -> str:
            kind, _, name = values["item"].partition(":")
            if kind == "backup":
                try:
                    await store.async_delete_backup(name)
                except EdidStoreError as err:
                    raise HomeAssistantError(str(err)) from err
                return f'Deleted EDID backup "{name}". The unit was not changed.'
            return await edid_actions.delete_profile(self.hass, name)  # type: ignore[attr-defined]

        return await self._edid_step("edid_delete", fields, user_input, run)

    # -- copy and reset -------------------------------------------------

    async def async_step_edid_copy(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Copy a display's EDID to an input."""
        data = self._edid_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)  # type: ignore[attr-defined, no-any-return]
        fields = {
            vol.Required("output", default="1"): _select(self._outputs(data)),
            vol.Required("input", default="1"): _select(self._inputs(data)),
        }

        async def run(unit: KramerData, values: dict[str, Any]) -> str:
            return await edid_actions.copy_display(
                self.hass,  # type: ignore[attr-defined]
                unit,
                int(values["output"]),
                int(values["input"]),
            )

        return await self._edid_step("edid_copy", fields, user_input, run)

    async def async_step_edid_reset(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Put the default EDID back on an input."""
        data = self._edid_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)  # type: ignore[attr-defined, no-any-return]
        fields = {vol.Required("input", default="1"): _select(self._inputs(data))}

        async def run(unit: KramerData, values: dict[str, Any]) -> str:
            return await edid_actions.reset_to_default(self.hass, unit, int(values["input"]))  # type: ignore[attr-defined]

        return await self._edid_step("edid_reset", fields, user_input, run)

    # -- how often EDIDs are read ---------------------------------------

    async def async_step_edid_reading(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set how often EDIDs are read again (reads only; nothing is changed on the unit)."""
        data = self._edid_data()
        if data is None:
            return await self._return_to("init", UNAVAILABLE)  # type: ignore[attr-defined, no-any-return]
        options = self.config_entry.options  # type: ignore[attr-defined]
        if user_input is not None and user_input.get(GO_BACK):
            return await self._return_to("edid")  # type: ignore[attr-defined, no-any-return]
        if user_input is not None:
            blank, every = int(user_input[CONF_EDID_BLANK_SECONDS]), int(user_input[CONF_EDID_ALL_MINUTES])
            data.client.set_edid_intervals(blank, every)  # type: ignore[attr-defined]
            await self._save({**options, CONF_EDID_BLANK_SECONDS: blank, CONF_EDID_ALL_MINUTES: every})  # type: ignore[attr-defined]
            return await self._return_to("edid", "Reading times saved.")  # type: ignore[attr-defined, no-any-return]
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_EDID_BLANK_SECONDS, default=options.get(CONF_EDID_BLANK_SECONDS, DEFAULT_EDID_BLANK_SECONDS)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_EDID_BLANK_SECONDS,
                        max=MAX_EDID_BLANK_SECONDS,
                        step=5,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_EDID_ALL_MINUTES, default=options.get(CONF_EDID_ALL_MINUTES, DEFAULT_EDID_ALL_MINUTES)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_EDID_ALL_MINUTES,
                        max=MAX_EDID_ALL_MINUTES,
                        step=5,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(GO_BACK, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="edid_reading", data_schema=schema)  # type: ignore[attr-defined, no-any-return]
