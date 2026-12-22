"""Reaching a scale from Home Assistant: holding it, waiting for a wake and
opening a session.

The scale takes one connection at a time, so whoever talks to it (a flow, or
the coordinator) holds it first with `async_hold_scale`. Flows wait their turn
and keep the scale from the wait for the wake through the end of their session;
the coordinator never waits behind a flow: it leaves the scale alone while
`async_scale_held` and syncs at a later wake.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from functools import partial
from typing import Any, override

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import device_source
from habluetooth.manager import BluetoothManager
from habluetooth.usage import HaBleakClientWithServiceCache
from habluetooth.wrappers import _HaWrappedBleakBackend
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_ble_device_from_address,
    async_register_advertisement_callback,
    async_scanner_devices_by_address,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later

from .bond import async_remove_bond
from .const import CONF_MODEL, CONF_PROXY_SOURCE, DOMAIN
from .protocol.errors import ScaleConnectionError
from .protocol.models import model_by_name
from .protocol.session import ScaleSession, open_session

_LOGGER = logging.getLogger(__name__)

# How long a flow waits for someone to step on the scale.
WAKE_TIMEOUT = 180
# Proxies report a wake's first advertisements at slightly different times.
# Connecting at the very first one leaves HA a single path to choose from,
# which in the field was a distant proxy whose link broke (#17).
PATH_SETTLE = 1.5


def esphome_proxies(hass: HomeAssistant) -> dict[str, str]:
    """Configured ESPHome scanners, including offline ones, keyed by BLE MAC."""
    return {
        entry.unique_id.upper(): entry.title
        for entry in hass.config_entries.async_entries("bluetooth")
        if entry.unique_id and entry.data.get("source_domain") == "esphome"
    }


def accepts_advertisement(
    entry: ConfigEntry[Any], info: BluetoothServiceInfoBleak
) -> bool:
    """Only the SBF77 requires a specific, manually bonded proxy."""
    if entry.data[CONF_MODEL] != "SBF77":
        return True
    return info.connectable and info.source.upper() == entry.options.get(
        CONF_PROXY_SOURCE
    )


def _pinned_source(hass: HomeAssistant, entry: ConfigEntry[Any]) -> str:
    """Require an explicit choice; availability must never change the choice."""
    source: str | None = entry.options.get(CONF_PROXY_SOURCE)
    if source is None or source not in esphome_proxies(hass):
        raise ScaleConnectionError("Select the bonded ESPHome proxy in scale options")
    return source


def _proxy_client(address: str, source: str) -> type[BleakClient]:
    """Constrain HA's backend selection on every attempt, not just discovery.

    HA normally discards the supplied BLEDevice and ranks all scanners again.
    Keep HA's slot accounting and disconnect handling, overriding only the
    selection hook for this session. Never patch the global Bluetooth manager.
    """

    class ProxyClient(HaBleakClientWithServiceCache):
        @override
        def _async_get_best_available_backend_and_device(
            self, manager: BluetoothManager
        ) -> _HaWrappedBleakBackend:
            for path in manager.async_scanner_devices_by_address(address, True):
                scanner = path.scanner
                if scanner.source.upper() != source or not scanner.connector:
                    continue
                # A missing device source would select the local platform backend.
                if (device_source(path.ble_device) or "").upper() != source:
                    continue
                backend = self._async_get_backend_for_ble_device(
                    manager, scanner, path.ble_device
                )
                if backend is not None:
                    _LOGGER.debug("SBF77 %s: connecting only via %s", address, source)
                    return backend
            raise BleakError(f"Bonded ESPHome proxy {source} unavailable for {address}")

    return ProxyClient


_LOCKS = "scale_locks"
_SESSION_ENDED = "session_ended_at"


def session_ended_signal(address: str) -> str:
    """The dispatcher signal sent when any HA session with this scale has ended.

    The scale sleeps ~1 s after HA disconnects, whoever held the session.
    """
    return f"{DOMAIN}_session_ended_{address}"


@callback
def session_ended_at(hass: HomeAssistant, address: str) -> float | None:
    """When the last HA session with the scale ended, in event loop time.

    Kept outside the coordinator, which a flow's new scale user reloads.
    """
    return _session_ends(hass).get(address)


def _session_ends(hass: HomeAssistant) -> dict[str, float]:
    ends: dict[str, float] = hass.data.setdefault(DOMAIN, {}).setdefault(
        _SESSION_ENDED, {}
    )
    return ends


class WakeTimeout(Exception):
    """Nobody woke the scale in time."""


def _scale_lock(hass: HomeAssistant, address: str) -> asyncio.Lock:
    locks: dict[str, asyncio.Lock] = hass.data.setdefault(DOMAIN, {}).setdefault(
        _LOCKS, {}
    )
    return locks.setdefault(address, asyncio.Lock())


@callback
def async_scale_held(hass: HomeAssistant, address: str) -> bool:
    """Whether a flow or the coordinator holds the scale right now."""
    return _scale_lock(hass, address).locked()


@asynccontextmanager
async def async_hold_scale(hass: HomeAssistant, address: str) -> AsyncIterator[None]:
    """Hold the scale, after whoever holds it now; nobody else connects meanwhile."""
    async with _scale_lock(hass, address):
        yield


async def async_wait_for_wake(
    hass: HomeAssistant, entry: ConfigEntry[Any], timeout: float = WAKE_TIMEOUT
) -> None:
    """Wait for a wake on a path this scale can use."""
    address = entry.data[CONF_ADDRESS]
    if entry.data[CONF_MODEL] == "SBF77":
        _pinned_source(hass, entry)
    woke: asyncio.Future[None] = hass.loop.create_future()

    @callback
    def on_advertisement(info: BluetoothServiceInfoBleak) -> None:
        if not woke.done() and accepts_advertisement(entry, info):
            woke.set_result(None)

    @callback
    def on_timeout(_now: datetime) -> None:
        if not woke.done():
            woke.set_exception(WakeTimeout())

    cancel_advertisements = async_register_advertisement_callback(
        hass, on_advertisement, address
    )
    cancel_timer = async_call_later(hass, timeout, on_timeout)
    try:
        await woke
    finally:
        cancel_advertisements()
        cancel_timer()
    await async_let_paths_settle(hass, hass.loop.time())


async def async_let_paths_settle(hass: HomeAssistant, woke_at: float) -> None:
    """Wait until `PATH_SETTLE` after the wake, so every proxy in range has
    reported the scale and HA connects through the best one.

    `woke_at` is in event loop time.
    """
    if (delay := woke_at + PATH_SETTLE - hass.loop.time()) > 0:
        await asyncio.sleep(delay)


@asynccontextmanager
async def async_open_session(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    device: BLEDevice | None = None,
    session_timeout: float | None = None,
    deadline: float | None = None,
) -> AsyncIterator[ScaleSession]:
    """Connect to an awake scale through any connectable path; always disconnect.

    Pass `device` from a connectable advertisement that is being handled right
    now: HA hasn't recorded it yet. `session_timeout` replaces the default budget
    that fits the wake window, for sessions that keep the scale awake (teaching).
    `deadline` (event loop time) ends the session earlier, for work that starts
    late in a wake.

    A failed bond can be renewed on other models, but the SBF77's manual
    passkey bond must survive failed connection attempts.
    """
    address = entry.data[CONF_ADDRESS]
    model = model_by_name(entry.data[CONF_MODEL])
    client_class = None
    if model.name == "SBF77":
        source = _pinned_source(hass, entry)
        client_class = _proxy_client(address, source)
        device = next(
            (
                path.ble_device
                for path in async_scanner_devices_by_address(
                    hass, address, connectable=True
                )
                if path.scanner.source.upper() == source and path.scanner.connector
            ),
            None,
        )
    elif device is None:
        device = async_ble_device_from_address(hass, address, connectable=True)
    if device is None:
        raise ScaleConnectionError(f"no connectable Bluetooth path to {address}")
    opened = False
    try:
        async with open_session(
            device,
            model,
            session_timeout=session_timeout,
            deadline=deadline,
            client_class=client_class,
            remove_bond=(
                None
                if model.name == "SBF77"
                else partial(async_remove_bond, hass, device)
            ),
        ) as session:
            opened = True
            yield session
    finally:
        if opened:
            _session_ends(hass)[address] = hass.loop.time()
            async_dispatcher_send(hass, session_ended_signal(address))
