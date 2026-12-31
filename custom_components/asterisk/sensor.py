import logging
import re

from asterisk.ami import Event
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import CONF_DEVICES
from homeassistant.util.dt import now

from .base import AsteriskDeviceEntity
from .const import DOMAIN, STATE_ICONS, STATES

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the Asterisk sensor platform."""
    devices = hass.data[DOMAIN][entry.entry_id][CONF_DEVICES]

    entities = []

    for device in devices:
        entities.append(DeviceStateSensor(hass, entry, device))
        entities.append(ConnectedLineSensor(hass, entry, device))
        entities.append(DTMFSentSensor(hass, entry, device))
        entities.append(DTMFReceivedSensor(hass, entry, device))

    async_add_entities(entities, False)


class DeviceStateSensor(AsteriskDeviceEntity, SensorEntity):
    """Sensor entity for the device state."""

    def __init__(self, hass, entry, device):
        """Initialize the sensor."""
        super().__init__(hass, entry, device)
        self._unique_id = f"{self._unique_id_prefix}_state"
        self._name = f"{device['extension']} State"
        self._state = device["status"]
        self._ami_client.add_event_listener(
            self.handle_event,
            white_list=["DeviceStateChange"],
            Device=f"{device['tech']}/{device['extension']}",
        )

    def handle_event(self, event: Event, **kwargs):
        """Handle an endpoint update event."""
        state = event["State"]
        self._state = STATES.get(state, STATES["UNKNOWN"])
        self.schedule_update_ha_state()

    @property
    def state(self) -> str:
        """Return registered state."""
        return self._state

    @property
    def icon(self) -> str:
        """Return the icon of the sensor."""
        return STATE_ICONS.get(self._state, STATE_ICONS["Unknown"])


class ConnectedLineSensor(AsteriskDeviceEntity, SensorEntity):
    """Sensor entity for the connected line number."""

    def __init__(self, hass, entry, device):
        """Initialize the sensor."""
        super().__init__(hass, entry, device)
        self._unique_id = f"{self._unique_id_prefix}_connected_line"
        self._name = f"{device['extension']} Connected Line"
        self._state = "None"
        self._extra_attributes = {}
        self._channel_pattern = re.compile(
            rf"^{re.escape(device['tech'])}/{re.escape(device['extension'])}-"
        )
        self._ami_client.add_event_listener(
            self.handle_new_connected_line,
            white_list=["NewConnectedLine"],
        )
        self._ami_client.add_event_listener(
            self.handle_hangup,
            white_list=["Hangup"],
        )
        self._ami_client.add_event_listener(
            self.handle_new_channel,
            white_list=["Newchannel"],
        )

    def _matches_device(
        self, event: Event, match_connected_line: bool = False
    ) -> bool:
        """Return whether the AMI event matches this endpoint."""
        data = event.keys if isinstance(event, Event) else event
        if self._channel_pattern.match(data.get("Channel", "")):
            return True
        extension = self._device["extension"]
        if data.get("CallerIDNum") == extension:
            return True
        if match_connected_line and data.get("ConnectedLineNum") == extension:
            return True
        return False

    def handle_new_connected_line(self, event: Event, **kwargs):
        """Handle a NewConnectedLine event."""
        if not self._matches_device(event, match_connected_line=True):
            return
        if event["ConnectedLineNum"] != self._device["extension"]:
            self._state = event["ConnectedLineNum"]
        else:
            self._state = event["CallerIDNum"]
        self._extra_attributes = {
            "Channel": event["Channel"],
            "ChannelState": event["ChannelState"],
            "ChannelStateDesc": event["ChannelStateDesc"],
            "CallerIDNum": event["CallerIDNum"],
            "CallerIDName": event["CallerIDName"],
            "ConnectedLineNum": event["ConnectedLineNum"],
            "ConnectedLineName": event["ConnectedLineName"],
            "Exten": event["Exten"],
            "Context": event["Context"],
        }
        self.schedule_update_ha_state()

    def handle_hangup(self, event: Event, **kwargs):
        """Handle a Hangup event."""
        if not self._matches_device(event):
            return
        if event["Cause"] != "26":
            self._state = "None"
            self._extra_attributes = {
                "Channel": event["Channel"],
                "ChannelState": event["ChannelState"],
                "ChannelStateDesc": event["ChannelStateDesc"],
                "CallerIDNum": event["CallerIDNum"],
                "CallerIDName": event["CallerIDName"],
                "ConnectedLineNum": event["ConnectedLineNum"],
                "ConnectedLineName": event["ConnectedLineName"],
                "Exten": event["Exten"],
                "Context": event["Context"],
                "Cause": event["Cause"],
                "Cause-txt": event["Cause-txt"],
            }
            self.schedule_update_ha_state()

    def handle_new_channel(self, event: Event, **kwargs):
        """Handle a Newchannel event."""
        if not self._matches_device(event):
            return
        self._state = "None"
        self._extra_attributes = {
            "Channel": event["Channel"],
            "ChannelState": event["ChannelState"],
            "ChannelStateDesc": event["ChannelStateDesc"],
            "CallerIDNum": event["CallerIDNum"],
            "CallerIDName": event["CallerIDName"],
            "ConnectedLineNum": event["ConnectedLineNum"],
            "ConnectedLineName": event["ConnectedLineName"],
            "Exten": event["Exten"],
            "Context": event["Context"],
        }
        self.schedule_update_ha_state()

    @property
    def state(self) -> str:
        """Return registered state."""
        return self._state

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        return self._extra_attributes

    @property
    def icon(self) -> str:
        """Return the icon of the sensor."""
        return (
            "mdi:phone-remove"
            if self._state == "None"
            else "mdi:phone-incoming-outgoing"
        )


class DTMFSentSensor(AsteriskDeviceEntity, SensorEntity):
    """Sensor entity with the latest DTMF sent by this endpoint."""

    def __init__(self, hass, entry, device):
        """Initialize the sensor."""
        super().__init__(hass, entry, device)
        self._unique_id = f"{self._unique_id_prefix}_dtmf_sent"
        self._name = f"{device['extension']} DTMF Sent"
        self._state = None
        self._extra_attributes = {}
        self._channel_pattern = re.compile(
            rf"^{re.escape(device['tech'])}/{re.escape(device['extension'])}-"
        )
        # In Asterisk AMI DTMFBegin events, Direction="Received" means DTMF was
        # received by Asterisk from this channel (i.e. sent by this endpoint).
        self._ami_client.add_event_listener(
            self.handle_dtmf,
            white_list=["DTMFBegin"],
            Direction="Received",
        )

    def _matches_device(self, event: Event) -> bool:
        """Return whether the DTMF event belongs to this endpoint."""
        data = event.keys if isinstance(event, Event) else event
        if self._channel_pattern.match(data.get("Channel", "")):
            return True
        return data.get("CallerIDNum") == self._device["extension"]

    def handle_dtmf(self, event: Event, **kwargs):
        """Handle a DTMF event."""
        if not self._matches_device(event):
            return
        self._state = now()
        self._extra_attributes = {
            "Channel": event["Channel"],
            "Digit": event["Digit"],
            "CallerIDNum": event["CallerIDNum"],
            "CallerIDName": event["CallerIDName"],
            "ConnectedLineNum": event["ConnectedLineNum"],
            "ConnectedLineName": event["ConnectedLineName"],
            "Context": event["Context"],
        }
        self.schedule_update_ha_state()

    @property
    def state(self) -> str:
        """Return latest DTMF timestamp."""
        return self._state

    @property
    def device_class(self) -> SensorDeviceClass:
        return SensorDeviceClass.TIMESTAMP

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        return self._extra_attributes


class DTMFReceivedSensor(AsteriskDeviceEntity, SensorEntity):
    """Sensor entity with the latest DTMF received by this endpoint."""

    def __init__(self, hass, entry, device):
        """Initialize the sensor."""
        super().__init__(hass, entry, device)
        self._unique_id = f"{self._unique_id_prefix}_dtmf_received"
        self._name = f"{device['extension']} DTMF Received"
        self._state = None
        self._extra_attributes = {}
        self._channel_pattern = re.compile(
            rf"^{re.escape(device['tech'])}/{re.escape(device['extension'])}-"
        )
        # In Asterisk AMI DTMFBegin events, Direction="Sent" means DTMF was
        # sent by Asterisk to this channel (i.e. received by this endpoint).
        self._ami_client.add_event_listener(
            self.handle_dtmf,
            white_list=["DTMFBegin"],
            Direction="Sent",
        )

    def _matches_device(self, event: Event) -> bool:
        """Return whether the DTMF event belongs to this endpoint."""
        data = event.keys if isinstance(event, Event) else event
        if self._channel_pattern.match(data.get("Channel", "")):
            return True
        return data.get("CallerIDNum") == self._device["extension"]

    def handle_dtmf(self, event: Event, **kwargs):
        """Handle a DTMF event."""
        if not self._matches_device(event):
            return
        self._state = now()
        self._extra_attributes = {
            "Channel": event["Channel"],
            "Digit": event["Digit"],
            "CallerIDNum": event["CallerIDNum"],
            "CallerIDName": event["CallerIDName"],
            "ConnectedLineNum": event["ConnectedLineNum"],
            "ConnectedLineName": event["ConnectedLineName"],
            "Context": event["Context"],
        }
        self.schedule_update_ha_state()

    @property
    def state(self) -> str:
        """Return latest DTMF timestamp."""
        return self._state

    @property
    def device_class(self) -> SensorDeviceClass:
        return SensorDeviceClass.TIMESTAMP

    @property
    def extra_state_attributes(self):
        """Return the state attributes."""
        return self._extra_attributes
