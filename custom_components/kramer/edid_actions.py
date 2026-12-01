"""The EDID operations shared by the actions, the selectors and the Configure screens.

Each returns a short sentence saying what was done, and raises HomeAssistantError (or
ServiceValidationError for a mistake in what was asked) when it cannot be done.
"""

from __future__ import annotations

from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .edid import MAX_FILE_BYTES, EdidError, decode, is_blank, parse_bytes_or_text, parse_hex, validate
from .edid_store import EdidStoreError, async_get_store
from .entity import KramerData
from .protocol import KramerError
from .protocol3000 import Kramer3000Client

NOT_VALID = "That EDID is not valid, so it was not loaded."


def client_of(data: KramerData) -> Kramer3000Client:
    """Return the Protocol 3000 client, or refuse."""
    if not isinstance(data.client, Kramer3000Client):
        raise ServiceValidationError(f"{data.model_name} does not support EDID functions")
    return data.client


def input_name(data: KramerData, number: int) -> str:
    """Return the name of an input."""
    return data.input_names[number - 1] if 1 <= number <= len(data.input_names) else f"Input {number}"


def output_name(data: KramerData, number: int) -> str:
    """Return the name of an output."""
    return data.output_names[number - 1] if 1 <= number <= len(data.output_names) else f"Output {number}"


def check_input(data: KramerData, number: int) -> int:
    """Return a valid input number or refuse."""
    if not 1 <= number <= len(data.input_names):
        raise ServiceValidationError(f"Input {number} does not exist (1 to {len(data.input_names)})")
    return number


def check_output(data: KramerData, number: int) -> int:
    """Return a valid output number or refuse."""
    if not 1 <= number <= len(data.output_names):
        raise ServiceValidationError(f"Output {number} does not exist (1 to {len(data.output_names)})")
    return number


async def _run(coro) -> object:
    try:
        return await coro
    except KramerError as err:
        raise HomeAssistantError(str(err)) from err


async def load_edid(hass: HomeAssistant, data: KramerData, number: int, edid: bytes) -> str:
    """Put an EDID on an input, after keeping the one it has now so the load can be undone."""
    client = client_of(data)
    check_input(data, number)
    try:
        validate(edid)
    except EdidError as err:
        raise ServiceValidationError(f"{NOT_VALID} ({err})") from err
    store = await async_get_store(hass)
    try:
        current = client.edids.get(number) or await client.async_read_edid(number)
    except KramerError:
        current = None
    if current is not None:
        await store.async_keep_previous(number, current)
    try:
        await client.async_load_edid(number, edid)
    except KramerError as err:
        raise HomeAssistantError(
            f"The unit did not accept the EDID after three tries. {input_name(data, number)} still has its previous EDID."
            f" ({err})"
        ) from err
    return f"EDID loaded onto {input_name(data, number)} and checked."


async def load_profile(hass: HomeAssistant, data: KramerData, number: int, name: str) -> str:
    """Load a saved profile onto an input."""
    store = await async_get_store(hass)
    try:
        edid = store.get(name)
    except EdidStoreError as err:
        raise ServiceValidationError(str(err)) from err
    return await load_edid(hass, data, number, edid)


async def save_profile_from_input(hass: HomeAssistant, data: KramerData, number: int, name: str) -> str:
    """Save the EDID an input holds now."""
    client = client_of(data)
    check_input(data, number)
    edid = await _run(client.async_read_edid(number))
    return await _save(hass, name, edid, f"input {number}")  # type: ignore[arg-type]


async def save_profile_from_display(hass: HomeAssistant, data: KramerData, output: int, name: str) -> str:
    """Save the EDID of the display on an output."""
    client = client_of(data)
    check_output(data, output)
    edid = await _run(client.async_read_display_edid(output))
    if edid is None:
        raise ServiceValidationError(f"No display answers on {output_name(data, output)}, so there is no EDID to save.")
    return await _save(hass, name, edid, f"display on output {output}")  # type: ignore[arg-type]


async def save_profile_from_text(hass: HomeAssistant, name: str, text: str) -> str:
    """Save an EDID given as pasted hex text."""
    try:
        edid = parse_hex(text)
    except EdidError as err:
        raise ServiceValidationError(str(err)) from err
    return await _save(hass, name, edid, "pasted text")


async def save_profile_from_file(hass: HomeAssistant, name: str, path: str) -> str:
    """Save an EDID from a file (256 raw bytes or hex text) in a folder Home Assistant allows."""
    if not hass.config.is_allowed_path(path):
        raise ServiceValidationError(
            f"Home Assistant is not allowed to read {path}. Put the file in your config folder or add its folder "
            "to allowlist_external_dirs."
        )

    def read() -> bytes:
        file = Path(path)
        if file.stat().st_size > MAX_FILE_BYTES:
            raise EdidError("That file is too large to be an EDID")
        return file.read_bytes()

    try:
        raw = await hass.async_add_executor_job(read)
        edid = parse_bytes_or_text(raw)
    except OSError as err:
        raise ServiceValidationError(f"The file could not be read: {err.strerror or err}") from err
    except EdidError as err:
        raise ServiceValidationError(str(err)) from err
    return await _save(hass, name, edid, "file")


async def _save(hass: HomeAssistant, name: str, edid: bytes, source: str) -> str:
    store = await async_get_store(hass)
    try:
        saved = await store.async_add(name, edid, source)
    except EdidStoreError as err:
        raise ServiceValidationError(str(err)) from err
    return f'Saved EDID profile "{saved}" ({decode(edid).summary}).'


async def delete_profile(hass: HomeAssistant, name: str) -> str:
    """Forget a profile (the unit is not changed)."""
    store = await async_get_store(hass)
    try:
        await store.async_delete(name)
    except EdidStoreError as err:
        raise ServiceValidationError(str(err)) from err
    return f'Deleted EDID profile "{name}". The unit was not changed.'


async def backup_inputs(hass: HomeAssistant, data: KramerData, name: str) -> str:
    """Save the EDIDs now on every input under a name (each is read from the unit just now)."""
    client = client_of(data)
    edids: dict[int, bytes] = {}
    for number in range(1, len(data.input_names) + 1):
        edids[number] = await _run(client.async_read_edid(number))  # type: ignore[assignment]
    store = await async_get_store(hass)
    try:
        saved = await store.async_add_backup(name, edids)
    except EdidStoreError as err:
        raise ServiceValidationError(str(err)) from err
    return f'Saved EDID backup "{saved}" with the EDIDs of {len(edids)} inputs.'


async def restore_backup(hass: HomeAssistant, data: KramerData, name: str) -> str:
    """Put every EDID of a backup back on its input; inputs already holding it are left alone."""
    client = client_of(data)
    store = await async_get_store(hass)
    try:
        edids = store.get_backup(name)
    except EdidStoreError as err:
        raise ServiceValidationError(str(err)) from err
    done: list[int] = []
    for number, edid in sorted(edids.items()):
        if number > len(data.input_names):
            continue
        current = client.edids.get(number)
        if current == edid:
            done.append(number)
            continue
        try:
            await load_edid(hass, data, number, edid)
        except HomeAssistantError as err:
            raise HomeAssistantError(f"{err} Already restored: {done or 'none'}.") from err
        done.append(number)
    return f'Restored EDID backup "{name}" onto {len(done)} inputs.'


async def copy_display(hass: HomeAssistant, data: KramerData, output: int, number: int) -> str:
    """Copy the EDID of the display on an output to an input (the old one is kept so it can be undone)."""
    client = client_of(data)
    check_output(data, output)
    check_input(data, number)
    store = await async_get_store(hass)
    shown = await _run(client.async_read_display_edid(output))
    if shown is None:
        raise ServiceValidationError(f"No display answers on {output_name(data, output)}, so there is no EDID to copy.")
    current = client.edids.get(number)
    if current is not None:
        await store.async_keep_previous(number, current)
    await _run(client.async_copy_display_edid(output, number))
    return f"Copied the EDID of {output_name(data, output)} to {input_name(data, number)}."


async def reset_to_default(hass: HomeAssistant, data: KramerData, number: int) -> str:
    """Put the unit's default EDID on an input."""
    client = client_of(data)
    check_input(data, number)
    store = await async_get_store(hass)
    current = client.edids.get(number)
    if current is not None and not is_blank(current):
        await store.async_keep_previous(number, current)
    await _run(client.async_reset_edid_to_default(number))
    return f"{input_name(data, number)} has the default EDID again."
