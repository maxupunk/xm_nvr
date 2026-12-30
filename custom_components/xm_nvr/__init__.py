"""Integração XM NVR: detecções nativas de NVRs Xiongmai/XMEye no Home Assistant."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN, PLATFORMS
from .dvrip import DvripAuthError, DvripError
from .entity import nvr_device
from .hub import XmNvrConfigEntry, XmNvrHub, open_session


async def async_setup_entry(hass: HomeAssistant, entry: XmNvrConfigEntry) -> bool:
    """Conecta ao NVR, cria as entidades e inicia a escuta de eventos."""
    try:
        session = await open_session(entry.data)
        try:
            info = await session.fetch_info()
        except BaseException:
            await session.close()
            raise
    except DvripAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except DvripError as err:
        raise ConfigEntryNotReady(str(err)) from err

    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **nvr_device(entry, info)
    )
    hub = entry.runtime_data = XmNvrHub(hass, entry, info, device.id)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await session.close()
        raise
    # Cancelada pelo Home Assistant ao descarregar; o `finally` do hub fecha o socket.
    entry.async_create_background_task(hass, hub.run(session), f"{DOMAIN}_{entry.entry_id}")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: XmNvrConfigEntry) -> bool:
    """Descarrega as entidades."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
