"""Entidade base da integração XM NVR."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, signal_update
from .dvrip import Channel, NvrInfo
from .hub import XmNvrConfigEntry

MANUFACTURER = "Xiongmai"


def nvr_device(entry: XmNvrConfigEntry, info: NvrInfo) -> DeviceInfo:
    """Dispositivo do NVR, do qual dependem os dispositivos dos canais."""
    return DeviceInfo(
        identifiers={(DOMAIN, info.serial)},
        name=entry.title,
        manufacturer=MANUFACTURER,
        model=info.model,
        sw_version=info.firmware,
    )


class XmNvrEntity(Entity):
    """Entidade atualizada por push a partir do hub."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: XmNvrConfigEntry, key: str) -> None:
        self._entry = entry
        self._hub = entry.runtime_data
        self._signal = signal_update(entry.entry_id)
        info = self._hub.info
        self._attr_translation_key = key
        self._attr_unique_id = f"{info.serial}_{key}"
        self._attr_device_info = nvr_device(entry, info)

    async def async_added_to_hass(self) -> None:
        """Assina as mudanças do hub."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._signal, self.async_write_ha_state)
        )


class XmNvrChannelEntity(XmNvrEntity):
    """Entidade de um canal, agrupada em um dispositivo próprio."""

    def __init__(self, entry: XmNvrConfigEntry, channel: Channel, key: str) -> None:
        super().__init__(entry, key)
        serial = self._hub.info.serial
        self._channel = channel
        self._attr_unique_id = f"{serial}_ch{channel.number}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{serial}_ch{channel.number}")},
            name=f"NVR {channel.name}",
            manufacturer=MANUFACTURER,
            model=f"Canal {channel.number}",
            via_device_id=self._hub.device_id,
        )

    @property
    def available(self) -> bool:
        """Sem conexão não há como saber se existe detecção."""
        return self._hub.connected
