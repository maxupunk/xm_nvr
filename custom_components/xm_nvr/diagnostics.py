"""Diagnóstico da integração XM NVR."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .hub import XmNvrConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: XmNvrConfigEntry
) -> dict[str, Any]:
    """Devolve capacidades e eventos não mapeados, sem dados sensíveis."""
    hub = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), {CONF_HOST, CONF_USERNAME, CONF_PASSWORD}),
        "connected": hub.connected,
        "model": hub.info.model,
        "firmware": hub.info.firmware,
        "channels": [
            {"number": c.number, "kinds": sorted(c.kinds), "can_talk": c.can_talk}
            for c in hub.info.channels
        ],
        "unknown_events": dict(hub.unknown_events),
    }
