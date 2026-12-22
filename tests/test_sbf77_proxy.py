"""The SBF77 only ever uses the ESPHome proxy that already holds its bond."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.beurer_scales import connection
from custom_components.beurer_scales.const import (
    CONF_MODEL,
    CONF_NOTIFY_UNRECOGNISED,
    CONF_PROXY_SOURCE,
    DOMAIN,
)
from custom_components.beurer_scales.protocol.errors import (
    PairingFailed,
    ScaleConnectionError,
)

from .conftest import SCALE_ADDRESS, scale_advertisement

PROXY = "11:22:33:44:55:66"
OTHER_PROXY = "11:22:33:44:55:67"
LOCAL = "11:22:33:44:55:68"


@pytest.fixture
def sbf77(hass: HomeAssistant) -> MockConfigEntry:
    for source, data in (
        (PROXY, {"source_domain": "esphome"}),
        (OTHER_PROXY, {"source_domain": "esphome"}),
        (LOCAL, {}),
    ):
        MockConfigEntry(domain="bluetooth", unique_id=source, data=data).add_to_hass(
            hass
        )
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SCALE_ADDRESS,
        data={CONF_ADDRESS: SCALE_ADDRESS, CONF_MODEL: "SBF77"},
        options={CONF_PROXY_SOURCE: PROXY},
    )
    entry.add_to_hass(hass)
    return entry


async def test_options_only_offers_esphome_proxies(
    hass: HomeAssistant, sbf77: MockConfigEntry
) -> None:
    menu = await hass.config_entries.options.async_init(sbf77.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "options"}
    )
    data = {CONF_NOTIFY_UNRECOGNISED: False, CONF_PROXY_SOURCE: LOCAL}
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(form["flow_id"], data)
    data[CONF_PROXY_SOURCE] = OTHER_PROXY
    saved = await hass.config_entries.options.async_configure(form["flow_id"], data)
    assert saved["type"] is FlowResultType.CREATE_ENTRY
    assert sbf77.options[CONF_PROXY_SOURCE] == OTHER_PROXY


def scanner_path(source: str, *, rssi: int, available: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        scanner=SimpleNamespace(
            source=source,
            connector=SimpleNamespace(client=object, can_connect=lambda: available),
        ),
        ble_device=BLEDevice(SCALE_ADDRESS, "SBF77", {"source": source}),
        advertisement=SimpleNamespace(rssi=rssi),
    )


async def test_path_selection_is_pinned_on_retries() -> None:
    """Even if HA sees stronger paths, only the explicitly selected proxy is used."""
    local = scanner_path(LOCAL, rssi=-30)
    other = scanner_path(OTHER_PROXY, rssi=-40)
    proxy = scanner_path(PROXY, rssi=-70)
    paths = [local, other, proxy]
    manager = SimpleNamespace(
        async_scanner_devices_by_address=lambda _address, _connectable: paths
    )
    client = connection._proxy_client(SCALE_ADDRESS, PROXY)(proxy.ble_device)
    assert client._async_get_best_available_backend_and_device(manager).device is (
        proxy.ble_device
    )
    paths[-1] = scanner_path(PROXY, rssi=-70, available=False)
    with pytest.raises(BleakError, match="unavailable"):
        client._async_get_best_available_backend_and_device(manager)
    paths.pop()
    with pytest.raises(BleakError, match="unavailable"):
        client._async_get_best_available_backend_and_device(manager)


async def test_connection_does_not_fall_back_or_delete_bond(
    hass: HomeAssistant, sbf77: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = scanner_path(LOCAL, rssi=-30)
    proxy = scanner_path(PROXY, rssi=-70)
    paths = [local]
    monkeypatch.setattr(
        connection, "async_scanner_devices_by_address", lambda *args, **kwargs: paths
    )
    info = scale_advertisement(local_name="SBF77")
    info.source = LOCAL
    assert not connection.accepts_advertisement(sbf77, info)
    info.source = PROXY
    assert connection.accepts_advertisement(sbf77, info)

    connect = AsyncMock(side_effect=PairingFailed("authentication failed"))
    monkeypatch.setattr(
        "custom_components.beurer_scales.protocol.session.establish_connection", connect
    )
    unpair = AsyncMock(return_value=True)
    monkeypatch.setattr(connection, "async_remove_bond", unpair)
    with pytest.raises(ScaleConnectionError, match="no connectable Bluetooth path"):
        async with connection.async_open_session(hass, sbf77, local.ble_device):
            pytest.fail("the local adapter is not allowed")
    connect.assert_not_called()

    paths.append(proxy)
    with pytest.raises(PairingFailed):
        async with connection.async_open_session(hass, sbf77, local.ble_device):
            pytest.fail("the pairing attempt should fail")
    assert connect.call_args.args[1] is proxy.ble_device
    assert connect.call_args.kwargs["pair"] is True
    unpair.assert_not_called()
