"""Constantes da integração XM NVR."""

from homeassistant.const import Platform

DOMAIN = "xm_nvr"
DEFAULT_PORT = 34567
PLATFORMS = [Platform.BINARY_SENSOR, Platform.MEDIA_PLAYER, Platform.NUMBER]

RECONNECT_MIN_S = 2.0
RECONNECT_MAX_S = 60.0


def signal_update(entry_id: str) -> str:
    """Sinal emitido quando a conexão ou uma detecção muda."""
    return f"{DOMAIN}_{entry_id}_update"
