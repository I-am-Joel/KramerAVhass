"""Saved EDID profiles, kept in Home Assistant (not on the unit).

Profiles are shared by every Protocol 3000 unit. They live in ``.storage/kramer_edid_profiles``. A backup is a
named set of the EDIDs on every input of a unit. Before each load the EDID being replaced is saved in a
"Previous - input N" slot, so a load can always be undone.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .edid import EdidError, to_hex, validate

STORE_KEY = "kramer_edid_profiles"
STORE_VERSION = 1
MAX_NAME = 40
CUSTOM = "Custom"
PREVIOUS = "Previous - input {number}"


class EdidStoreError(ValueError):
    """A profile or backup could not be saved, found or removed."""


def check_name(name: str) -> str:
    """Return the trimmed name, or raise EdidStoreError if it cannot be used."""
    text = " ".join(name.split())
    if not text:
        raise EdidStoreError("Enter a name.")
    if len(text) > MAX_NAME:
        raise EdidStoreError(f"Keep the name to {MAX_NAME} characters or fewer.")
    if text.casefold() == CUSTOM.casefold():
        raise EdidStoreError(f'"{CUSTOM}" is reserved, because it means an EDID that is not a saved profile.')
    return text


class EdidStore:
    """Profiles (one EDID each) and backups (the EDIDs of all inputs together)."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Set up (nothing is read until async_load)."""
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, STORE_KEY)
        self.profiles: dict[str, dict[str, Any]] = {}
        self.backups: dict[str, dict[str, Any]] = {}
        self._listeners: list[Callable[[], None]] = []

    async def async_load(self) -> None:
        """Read the saved profiles."""
        stored = await self._store.async_load() or {}
        self.profiles = dict(stored.get("profiles", {}))
        self.backups = dict(stored.get("backups", {}))

    async def _save(self) -> None:
        await self._store.async_save({"profiles": self.profiles, "backups": self.backups})
        for listener in list(self._listeners):
            listener()

    @callback
    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` whenever a profile or backup changes; returns a remover."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    # -- names ---------------------------------------------------------

    def profile_names(self) -> list[str]:
        """Return the saved profile names, sorted (the automatic "Previous" slots last)."""
        return sorted(self.profiles, key=lambda n: (n.startswith("Previous - "), n.casefold()))

    def backup_names(self) -> list[str]:
        """Return the saved backup names, sorted."""
        return sorted(self.backups, key=str.casefold)

    def _find(self, table: dict[str, Any], name: str) -> str | None:
        wanted = " ".join(name.split()).casefold()
        return next((key for key in table if key.casefold() == wanted), None)

    # -- profiles ------------------------------------------------------

    def get(self, name: str) -> bytes:
        """Return the EDID of a profile."""
        key = self._find(self.profiles, name)
        if key is None:
            raise EdidStoreError(f'There is no EDID profile named "{name}".')
        return bytes.fromhex(self.profiles[key]["hex"])

    def match(self, data: bytes) -> str | None:
        """Return the name of the profile that holds exactly this EDID, if any (user profiles before "Previous" slots)."""
        text = data.hex()
        for name in self.profile_names():
            if self.profiles[name]["hex"] == text:
                return name
        return None

    async def async_add(self, name: str, data: bytes, source: str, note: str = "") -> str:
        """Save an EDID under a name; the name must be new."""
        clean = check_name(name)
        if clean.startswith("Previous - "):
            raise EdidStoreError('Names starting "Previous - " are used for the automatic undo copies.')
        if self._find(self.profiles, clean):
            raise EdidStoreError(f'A profile named "{clean}" already exists. Choose another name.')
        try:
            validate(data)
        except EdidError as err:
            raise EdidStoreError(str(err)) from err
        self.profiles[clean] = self._record(data, source, note)
        await self._save()
        return clean

    async def async_keep_previous(self, input_number: int, data: bytes) -> None:
        """Remember the EDID an input had before a load (replaces the last copy for that input)."""
        try:
            validate(data)
        except EdidError:
            return  # nothing worth keeping (an unreadable or blank EDID)
        self.profiles[PREVIOUS.format(number=input_number)] = self._record(data, "previous", "")
        await self._save()

    async def async_delete(self, name: str) -> None:
        """Forget a profile (the unit is not changed)."""
        key = self._find(self.profiles, name)
        if key is None:
            raise EdidStoreError(f'There is no EDID profile named "{name}".')
        del self.profiles[key]
        await self._save()

    # -- backups -------------------------------------------------------

    def get_backup(self, name: str) -> dict[int, bytes]:
        """Return the EDIDs of a backup by input number."""
        key = self._find(self.backups, name)
        if key is None:
            raise EdidStoreError(f'There is no EDID backup named "{name}".')
        return {int(number): bytes.fromhex(text) for number, text in self.backups[key]["inputs"].items()}

    async def async_add_backup(self, name: str, edids: dict[int, bytes]) -> str:
        """Save the EDIDs of every input under a name; the name must be new."""
        clean = check_name(name)
        if self._find(self.backups, clean):
            raise EdidStoreError(f'A backup named "{clean}" already exists. Choose another name.')
        if not edids:
            raise EdidStoreError("No EDIDs have been read from the unit yet.")
        for data in edids.values():
            try:
                validate(data)
            except EdidError as err:
                raise EdidStoreError(f"An input's EDID is not valid ({err}), so it cannot be backed up.") from err
        self.backups[clean] = {
            "inputs": {str(number): data.hex() for number, data in sorted(edids.items())},
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        await self._save()
        return clean

    async def async_delete_backup(self, name: str) -> None:
        """Forget a backup."""
        key = self._find(self.backups, name)
        if key is None:
            raise EdidStoreError(f'There is no EDID backup named "{name}".')
        del self.backups[key]
        await self._save()

    # -- helpers -------------------------------------------------------

    @staticmethod
    def _record(data: bytes, source: str, note: str) -> dict[str, Any]:
        return {
            "hex": data.hex(),
            "source": source,
            "note": note,
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
        }

    def hex_text(self, name: str) -> str:
        """Return a profile as readable hex text (for showing in a screen)."""
        return to_hex(self.get(name))


async def async_get_store(hass: HomeAssistant) -> EdidStore:
    """Return the shared store, reading it the first time."""
    key = f"{DOMAIN}_edid_store"
    store: EdidStore | None = hass.data.get(key)
    if store is None:
        store = EdidStore(hass)
        await store.async_load()
        hass.data[key] = store
    return store
