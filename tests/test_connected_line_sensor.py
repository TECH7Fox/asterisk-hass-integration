"""Tests for Asterisk ConnectedLineSensor with numeric and named endpoints."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from asterisk.ami import Event

from custom_components.asterisk.const import CLIENT, DOMAIN
from custom_components.asterisk.sensor import ConnectedLineSensor


def _make_sensor(tech: str, extension: str) -> ConnectedLineSensor:
    client = MagicMock()
    entry = SimpleNamespace(entry_id="entry_1")
    hass = SimpleNamespace(data={DOMAIN: {entry.entry_id: {CLIENT: client}}})
    device = {"tech": tech, "extension": extension, "status": "Not in use"}
    sensor = ConnectedLineSensor(hass, entry, device)
    sensor.schedule_update_ha_state = MagicMock()
    return sensor


def _event(name: str, **overrides) -> Event:
    base = {
        "Channel": "PJSIP/spa-00000002",
        "ChannelState": "6",
        "ChannelStateDesc": "Up",
        "CallerIDNum": "527",
        "CallerIDName": "Alice",
        "ConnectedLineNum": "528",
        "ConnectedLineName": "Bob",
        "Exten": "528",
        "Context": "from-internal",
    }
    base.update(overrides)
    return Event(name, base)


def test_connected_line_named_endpoint_updates_and_hangup():
    """Named endpoint whose PJSIP ID differs from CallerIDNum updates via Channel."""
    sensor = _make_sensor("PJSIP", "spa")

    sensor.handle_new_connected_line(_event("NewConnectedLine"))
    assert sensor.state == "528"
    assert sensor.extra_state_attributes["ConnectedLineName"] == "Bob"
    sensor.schedule_update_ha_state.assert_called_once()

    # Hangup with cause 26 (answered elsewhere) preserves state
    sensor.handle_hangup(
        _event("Hangup", Cause="26", **{"Cause-txt": "Answered elsewhere"})
    )
    assert sensor.state == "528"

    # Normal hangup resets to None
    sensor.handle_hangup(
        _event("Hangup", Cause="16", **{"Cause-txt": "Normal Clearing"})
    )
    assert sensor.state == "None"


def test_connected_line_ignores_unrelated_and_prefix_similar_channels():
    """Events for unrelated or prefix-similar endpoints must not update this sensor."""
    sensor = _make_sensor("PJSIP", "spa")

    sensor.handle_new_connected_line(
        _event(
            "NewConnectedLine",
            Channel="PJSIP/spa2-00000003",
            CallerIDNum="529",
            ConnectedLineNum="530",
        )
    )
    assert sensor.state == "None"
    sensor.schedule_update_ha_state.assert_not_called()


def test_connected_line_numeric_endpoint_both_directions():
    """Numeric endpoints still match CallerIDNum and ConnectedLineNum as before."""
    sensor = _make_sensor("PJSIP", "100")

    sensor.handle_new_connected_line(
        _event(
            "NewConnectedLine",
            Channel="PJSIP/101-00000001",
            CallerIDNum="101",
            ConnectedLineNum="100",
        )
    )
    assert sensor.state == "101"

    sensor.handle_new_channel(
        _event(
            "Newchannel",
            Channel="PJSIP/100-00000002",
            CallerIDNum="100",
            ConnectedLineNum="<unknown>",
        )
    )
    assert sensor.state == "None"
