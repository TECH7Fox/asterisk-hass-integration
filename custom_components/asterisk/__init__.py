import asyncio
import logging
import re
import threading

from asterisk.ami import AMIClient, AutoReconnect, Event, SimpleAction
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_DEVICES,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr

from .const import (
    AMI_CONNECTED,
    AUTO_RECONNECT,
    CLIENT,
    DOMAIN,
    EVENT_USER_EVENT,
    PJSIP_LOADED,
    PLATFORMS,
    PLATFORMS_LOADING,
    REGISTRATION_ENTITIES,
    REGISTRATIONS,
    REGISTRATIONS_LOADED,
    SIP_LOADED,
)

_LOGGER = logging.getLogger(__name__)


def normalize_ami_key(key: str) -> str:
    """Normalize AMI event keys to Home Assistant event data keys."""
    key = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)
    return key.replace("-", "_").lower()


def ami_user_event_data(event: Event) -> dict:
    """Convert an AMI UserEvent to Home Assistant event data."""
    return {
        "event": event.name,
        **{normalize_ami_key(key): value for key, value in event.keys.items()},
    }


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Setup up a config entry."""

    def create_PJSIP_device(event: Event, **kwargs):
        _LOGGER.debug("Creating PJSIP device: %s", event)
        device = {
            "extension": event["ObjectName"],
            "tech": "PJSIP",
            "status": event["DeviceState"],
        }
        hass.data[DOMAIN][entry.entry_id][CONF_DEVICES].append(device)

    def create_SIP_device(event: Event, **kwargs):
        _LOGGER.debug("Creating SIP device: %s", event)
        device = {
            "extension": event["ObjectName"],
            "tech": "SIP",
            "status": event["Status"],
        }
        hass.data[DOMAIN][entry.entry_id][CONF_DEVICES].append(device)

    def create_registration(event: Event, **kwargs):
        data = hass.data[DOMAIN][entry.entry_id]
        if data[REGISTRATIONS_LOADED]:
            # Refresh after a reconnect, handled by the sensors themselves
            return
        _LOGGER.debug("Found outbound registration: %s", event)
        data[REGISTRATIONS].append(
            {
                "name": event["ObjectName"],
                "client_uri": event["ClientUri"],
                "server_uri": event["ServerUri"],
                "status": event["Status"],
            }
        )

    def devices_complete(event: Event, **kwargs):
        data = hass.data[DOMAIN][entry.entry_id]
        if event.name == "PeerlistComplete":
            _LOGGER.debug("SIP loaded.")
            data[SIP_LOADED] = True
        elif event.name == "EndpointListComplete":
            _LOGGER.debug("PJSIP loaded.")
            data[PJSIP_LOADED] = True
        elif event.name == "OutboundRegistrationDetailComplete":
            if data[REGISTRATIONS_LOADED]:
                # Refresh after a reconnect, platforms are already loaded
                return
            _LOGGER.debug("Outbound registrations loaded.")
            data[REGISTRATIONS_LOADED] = True

        load_platforms_if_ready()

    platforms_lock = threading.Lock()

    def load_platforms_if_ready():
        """Load the platforms once every list is complete or known to be absent.

        Called from the AMI event thread when a list completes, and from setup
        when Asterisk refuses a list (module not loaded): no completion event
        follows a refusal, so nothing else would re-check after it.
        """
        data = hass.data[DOMAIN][entry.entry_id]
        with platforms_lock:
            if data[PLATFORMS_LOADING] or not (
                data[SIP_LOADED] and data[PJSIP_LOADED] and data[REGISTRATIONS_LOADED]
            ):
                return
            data[PLATFORMS_LOADING] = True
        _LOGGER.debug("Devices and registrations loaded. Loading platforms.")
        asyncio.run_coroutine_threadsafe(
            hass.config_entries.async_forward_entry_setups(entry, PLATFORMS),
            hass.loop
        )

    def forward_user_event(event: Event, **kwargs):
        """Forward AMI UserEvent events to the Home Assistant event bus."""
        event_data = ami_user_event_data(event)
        _LOGGER.debug("Forwarding AMI UserEvent: %s", event_data)
        hass.loop.call_soon_threadsafe(
            hass.bus.async_fire,
            EVENT_USER_EVENT,
            event_data,
        )

    async def send_action_service(call) -> None:
        "Send action service."

        action = SimpleAction(call.data.get("action"), **call.data.get("parameters"))
        _LOGGER.debug("Sending action: %s", action)

        try:
            f = hass.data[DOMAIN][entry.entry_id][CLIENT].send_action(action)
            _LOGGER.debug("Action response: %s", f.response)
        except BrokenPipeError:
            _LOGGER.warning("Failed to send action: AMI Disconnected")

    client = AMIClient(
        address=entry.data[CONF_HOST],
        port=entry.data[CONF_PORT],
        timeout=10,
    )
    auto_reconnect = AutoReconnect(client, delay=3)
    try:
        future = client.login(
            username=entry.data[CONF_USERNAME],
            secret=entry.data[CONF_PASSWORD],
        )
        _LOGGER.debug("Login response: %s", future.response)
        if future.response.is_error():
            raise ConfigEntryAuthFailed(future.response.keys["Message"])
    except ConfigEntryAuthFailed:
        raise
    except Exception as e:
        raise ConfigEntryNotReady(e)

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        CLIENT: client,
        AUTO_RECONNECT: auto_reconnect,
        CONF_DEVICES: [],
        REGISTRATIONS: [],
        REGISTRATION_ENTITIES: [],
        AMI_CONNECTED: True,
        SIP_LOADED: False,
        PJSIP_LOADED: False,
        REGISTRATIONS_LOADED: False,
        PLATFORMS_LOADING: False,
    }
    hass.services.async_register(DOMAIN, "send_action", send_action_service)

    # Register the server device up front, so device entities can link to it
    # through via_device_id regardless of platform setup order.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}_server")},
        name="Asterisk Server",
        manufacturer="Asterisk",
        model="PBX",
        configuration_url=f"http://{entry.data[CONF_HOST]}",
    )

    client.add_event_listener(forward_user_event, white_list=["UserEvent"])
    client.add_event_listener(create_SIP_device, white_list=["PeerEntry"])
    client.add_event_listener(devices_complete, white_list=["PeerlistComplete"])
    f = client.send_action(SimpleAction("SIPpeers"))
    if f.response.is_error():
        _LOGGER.debug("SIP module not loaded. Skipping SIP devices.")
        hass.data[DOMAIN][entry.entry_id][SIP_LOADED] = True
        load_platforms_if_ready()

    client.add_event_listener(create_PJSIP_device, white_list=["EndpointList"])
    client.add_event_listener(devices_complete, white_list=["EndpointListComplete"])
    f = client.send_action(SimpleAction("PJSIPShowEndpoints"))
    if f.response.is_error():
       _LOGGER.debug("PJSIP module not loaded. Skipping PJSIP devices.")
       hass.data[DOMAIN][entry.entry_id][PJSIP_LOADED] = True
       load_platforms_if_ready()

    # Outbound registrations (trunks); loading the platforms waits for this list too
    client.add_event_listener(
        create_registration, white_list=["OutboundRegistrationDetail"]
    )
    client.add_event_listener(
        devices_complete, white_list=["OutboundRegistrationDetailComplete"]
    )
    f = client.send_action(SimpleAction("PJSIPShowRegistrationsOutbound"))
    if f.response.is_error():
        _LOGGER.debug("No outbound registrations. Skipping registration sensors.")
        hass.data[DOMAIN][entry.entry_id][REGISTRATIONS_LOADED] = True
        load_platforms_if_ready()

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    data = hass.data[DOMAIN][entry.entry_id]
    client = data[CLIENT]

    client.logoff()
    client.disconnect()

    unloaded = all(
        await asyncio.gather(
            *[
                hass.config_entries.async_forward_entry_unload(entry, component)
                for component in PLATFORMS
            ]
        )
    )

    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id)

    return unloaded


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Reload a config entry."""
    await async_unload_entry(hass, entry)
    return await async_setup_entry(hass, entry)
