"""Tests for when async_setup_entry loads the platforms."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components import asterisk as integration
from custom_components.asterisk.const import PLATFORMS

ACTIONS = ("SIPpeers", "PJSIPShowEndpoints", "PJSIPShowRegistrationsOutbound")
COMPLETE_EVENT = {
    "SIPpeers": "PeerlistComplete",
    "PJSIPShowEndpoints": "EndpointListComplete",
    "PJSIPShowRegistrationsOutbound": "OutboundRegistrationDetailComplete",
}


class FakeAMIClient:
    """AMI client that refuses some actions and completes the others."""

    def __init__(self, refused):
        self.refused = set(refused)
        self.listeners = {}

    def login(self, **kwargs):
        return self._future(error=False)

    def add_event_listener(self, func, white_list, **kwargs):
        for name in white_list:
            self.listeners.setdefault(name, []).append(func)

    def send_action(self, action):
        if action.name in self.refused:
            return self._future(error=True)
        # A real list completes on the AMI thread; here, before the next action.
        for listener in self.listeners.get(COMPLETE_EVENT[action.name], []):
            listener(SimpleNamespace(name=COMPLETE_EVENT[action.name]))
        return self._future(error=False)

    @staticmethod
    def _future(error):
        response = MagicMock()
        response.is_error.return_value = error
        return SimpleNamespace(response=response)


async def _setup(refused):
    client = FakeAMIClient(refused)
    hass = MagicMock()
    hass.data = {}
    entry = SimpleNamespace(
        entry_id="entry_1",
        data={"host": "pbx", "port": 5038, "username": "u", "password": "p"},
    )
    with (
        patch.object(integration, "AMIClient", return_value=client),
        patch.object(integration, "AutoReconnect"),
        patch.object(integration, "dr"),
        patch.object(integration.asyncio, "run_coroutine_threadsafe") as schedule,
    ):
        assert await integration.async_setup_entry(hass, entry)
    return hass, entry, schedule


@pytest.mark.parametrize(
    "refused",
    [
        (),
        ("SIPpeers",),
        ("PJSIPShowEndpoints",),
        # res_pjsip_outbound_registration not loaded: the last list asked for,
        # so no completion event can arrive after its refusal.
        ("PJSIPShowRegistrationsOutbound",),
        ("SIPpeers", "PJSIPShowRegistrationsOutbound"),
        ACTIONS,
    ],
)
async def test_platforms_load_once_whichever_lists_asterisk_refuses(refused):
    hass, entry, schedule = await _setup(refused)

    schedule.assert_called_once()
    hass.config_entries.async_forward_entry_setups.assert_called_once_with(
        entry, PLATFORMS
    )
