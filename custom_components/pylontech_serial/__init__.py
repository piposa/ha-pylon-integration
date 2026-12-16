"""The Pylontech Serial integration."""
import asyncio
import logging

from homeassistant.components.usb import SerialDevice, async_register_serial_port_scanner
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv, entity_registry as er
import voluptuous as vol

from .const import DOMAIN, CONF_SERIAL_PORT, CONF_BAUD_RATE, CONF_POLL_INTERVAL, CONF_MODULES, CONF_RS485
from .coordinator import PylontechCoordinator

PLATFORMS = ["sensor", "button", "switch"]

_LOGGER = logging.getLogger(__name__)

@callback
def _configured_network_ports(hass: HomeAssistant) -> list[SerialDevice]:
    """Offer saved gateways in Home Assistant's native serial port picker."""
    addresses = {
        port
        for entry in hass.config_entries.async_entries(DOMAIN)
        if (port := entry.options.get(CONF_SERIAL_PORT, entry.data.get(CONF_SERIAL_PORT)))
        and port.startswith(("rfc2217://", "socket://"))
    }
    return [
        SerialDevice(device=port, serial_number=None, manufacturer=None, description=None)
        for port in sorted(addresses)
    ]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the integration's network serial endpoints with USB discovery."""
    async_register_serial_port_scanner(hass, _configured_network_ports)
    return True


def _platforms(coordinator):
    return ["sensor"] if coordinator.rs485 else PLATFORMS
_LEGACY_ENTITIES = (
    ("number", "_capacity"),  # capacity is read from the battery
    ("sensor", "_model"),  # now the device model
    ("sensor", "_serial"),  # now the device serial number
    ("sensor", "_fw_version"),  # now the device software version
)


def _remove_legacy_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop entities replaced by device properties or by automatic detection."""
    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        if "_bat" in ent.unique_id and any(
            ent.domain == domain and ent.unique_id.endswith(suffix) for domain, suffix in _LEGACY_ENTITIES
        ):
            registry.async_remove(ent.entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Pylontech Serial from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    port = entry.options.get(CONF_SERIAL_PORT, entry.data.get(CONF_SERIAL_PORT))
    baud = entry.options.get(CONF_BAUD_RATE, entry.data.get(CONF_BAUD_RATE))
    interval = entry.options.get(CONF_POLL_INTERVAL, entry.data.get(CONF_POLL_INTERVAL))
    _remove_legacy_entities(hass, entry)

    coordinator = PylontechCoordinator(hass, port, baud, interval, entry.data.get(CONF_MODULES),
        rs485=entry.options.get(CONF_RS485, entry.data.get(CONF_RS485, False)))

    # Fetch initial data so we have data when entities subscribe
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, _platforms(coordinator))

    if coordinator.rs485:
        return True

    async def async_send_command(call: ServiceCall) -> dict:
        """Handle the service call."""
        command = call.data.get("command")
        
        coordinator = next((item for item in hass.data[DOMAIN].values() if not item.rs485), None)
        if coordinator is None:
            raise ValueError("No Pylontech console integration found")

        response = await hass.async_add_executor_job(coordinator.send_raw_command, command)
        return {"response": response}

    hass.services.async_register(
        DOMAIN, 
        "send_command", 
        async_send_command,
        schema=vol.Schema({vol.Required("command"): cv.string}, extra=vol.ALLOW_EXTRA),
        supports_response=SupportsResponse.OPTIONAL
    )

    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    unload_ok = await hass.config_entries.async_unload_platforms(entry, _platforms(coordinator))
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
        await hass.async_add_executor_job(coordinator.shutdown)

    return unload_ok
