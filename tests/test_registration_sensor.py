"""Tests for Asterisk registration binary sensors."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from asterisk.ami import Event
import pytest

from custom_components.asterisk.binary_sensor import (
    OutboundRegistrationSensor,
    RegisteredSensor,
)
from custom_components.asterisk.const import (
    AMI_CONNECTED,
    CLIENT,
    DOMAIN,
    REGISTRATION_ENTITIES,
)


def _make_hass_and_entry(ami_client):
    entry = SimpleNamespace(entry_id="entry_1")
    hass = SimpleNamespace(
        data={
            DOMAIN: {
                entry.entry_id: {
                    CLIENT: ami_client,
                    AMI_CONNECTED: True,
                    REGISTRATION_ENTITIES: [],
                }
            }
        }
    )
    return hass, entry


@pytest.mark.parametrize(
    ("initial_status", "expected"),
    [
        ("Not in use", True),
        ("In use", True),
        ("Registered", True),
        ("Rejected", False),
        ("REJECTED", False),
        ("Unavailable", False),
        ("Unknown", False),
        ("Unregistered", False),
        ("Invalid", False),
    ],
)
def test_registered_sensor_initial_state(initial_status, expected):
    """Test RegisteredSensor recognizes rejected and unregistered initial states."""
    client = MagicMock()
    hass, entry = _make_hass_and_entry(client)
    device = {"tech": "PJSIP", "extension": "trunk_a", "status": initial_status}

    sensor = RegisteredSensor(hass, entry, device)

    assert sensor.is_on is expected


@pytest.mark.parametrize(
    ("event_state", "expected"),
    [
        ("NOT_INUSE", True),
        ("INUSE", True),
        ("REJECTED", False),
        ("Rejected", False),
        ("UNAVAILABLE", False),
        ("UNKNOWN", False),
        ("UNREGISTERED", False),
        ("INVALID", False),
    ],
)
def test_registered_sensor_state_change(event_state, expected):
    """Test RegisteredSensor updates correctly on DeviceStateChange events."""
    client = MagicMock()
    hass, entry = _make_hass_and_entry(client)
    device = {"tech": "PJSIP", "extension": "trunk_a", "status": "Not in use"}

    sensor = RegisteredSensor(hass, entry, device)
    sensor.schedule_update_ha_state = MagicMock()

    sensor.handle_state_change(
        Event("DeviceStateChange", {"Device": "PJSIP/trunk_a", "State": event_state})
    )

    assert sensor.is_on is expected
    sensor.schedule_update_ha_state.assert_called_once()


def test_outbound_registration_sensor_rejected():
    """Test OutboundRegistrationSensor reports False on Rejected status."""
    client = MagicMock()
    hass, entry = _make_hass_and_entry(client)
    registration = {
        "name": "provider_trunk",
        "client_uri": "sip:user@example.com",
        "server_uri": "sip:sip.example.com",
        "status": "Registered",
    }

    sensor = OutboundRegistrationSensor(hass, entry, registration)
    sensor.schedule_update_ha_state = MagicMock()
    assert sensor.is_on is True

    sensor.handle_registry(Event("Registry", {"Status": "Rejected"}))
    assert sensor.is_on is False

    sensor.handle_detail(Event("OutboundRegistrationDetail", {"Status": "Registered"}))
    assert sensor.is_on is True
