"""Tests for Asterisk DTMFSentSensor and DTMFReceivedSensor."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from asterisk.ami import Event

from custom_components.asterisk.const import CLIENT, DOMAIN
from custom_components.asterisk.sensor import DTMFReceivedSensor, DTMFSentSensor


def _make_dtmf_sensor(sensor_cls, tech: str, extension: str):
    client = MagicMock()
    entry = SimpleNamespace(entry_id="entry_1")
    hass = SimpleNamespace(data={DOMAIN: {entry.entry_id: {CLIENT: client}}})
    device = {"tech": tech, "extension": extension, "status": "Not in use"}
    sensor = sensor_cls(hass, entry, device)
    sensor.schedule_update_ha_state = MagicMock()
    return sensor, client


def _dtmf_event(**overrides) -> Event:
    base = {
        "Channel": "PJSIP/100-00000001",
        "Digit": "5",
        "Direction": "Received",
        "CallerIDNum": "100",
        "CallerIDName": "Alice",
        "ConnectedLineNum": "200",
        "ConnectedLineName": "Bob",
        "Context": "from-internal",
    }
    base.update(overrides)
    return Event("DTMFBegin", base)


def test_dtmf_sent_matches_own_channel_and_named_endpoint():
    """DTMFSentSensor listens for Direction=Received on the endpoint's channel."""
    sensor, client = _make_dtmf_sensor(DTMFSentSensor, "PJSIP", "doorbell")

    _, kwargs = client.add_event_listener.call_args
    assert kwargs["white_list"] == ["DTMFBegin"]
    assert kwargs["Direction"] == "Received"

    sensor.handle_dtmf(
        _dtmf_event(
            Channel="PJSIP/doorbell-00000009",
            CallerIDNum="8001",
            ConnectedLineNum="100",
            Digit="#",
        )
    )

    assert sensor.state is not None
    assert sensor.extra_state_attributes["Digit"] == "#"
    assert sensor.extra_state_attributes["CallerIDNum"] == "8001"
    sensor.schedule_update_ha_state.assert_called_once()


def test_dtmf_received_matches_own_channel_and_ignores_unrelated():
    """DTMFReceivedSensor listens for Direction=Sent and ignores other channels."""
    sensor, client = _make_dtmf_sensor(DTMFReceivedSensor, "PJSIP", "100")

    _, kwargs = client.add_event_listener.call_args
    assert kwargs["white_list"] == ["DTMFBegin"]
    assert kwargs["Direction"] == "Sent"

    # Unrelated / prefix-similar channel must be ignored
    sensor.handle_dtmf(
        _dtmf_event(
            Channel="PJSIP/1001-00000002",
            CallerIDNum="1001",
            ConnectedLineNum="100",
            Direction="Sent",
            Digit="9",
        )
    )
    assert sensor.state is None
    sensor.schedule_update_ha_state.assert_not_called()

    # Matching channel updates sensor
    sensor.handle_dtmf(
        _dtmf_event(
            Channel="PJSIP/100-00000001",
            CallerIDNum="100",
            ConnectedLineNum="200",
            Direction="Sent",
            Digit="4",
        )
    )
    assert sensor.state is not None
    assert sensor.extra_state_attributes["Digit"] == "4"
    assert sensor.extra_state_attributes["CallerIDNum"] == "100"
    sensor.schedule_update_ha_state.assert_called_once()
