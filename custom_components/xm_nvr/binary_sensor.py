"""Sensores binários de detecção e de conexão do NVR."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .dvrip import Channel, DetectionKind
from .entity import XmNvrChannelEntity, XmNvrEntity
from .hub import XmNvrConfigEntry

DEVICE_CLASSES = {
    DetectionKind.MOTION: BinarySensorDeviceClass.MOTION,
    DetectionKind.PERSON: BinarySensorDeviceClass.OCCUPANCY,
    DetectionKind.FACE: BinarySensorDeviceClass.OCCUPANCY,
    DetectionKind.VEHICLE: BinarySensorDeviceClass.OCCUPANCY,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: XmNvrConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Cria a conexão do NVR e um sensor por detecção suportada em cada canal."""
    # O NVR vem primeiro: seu dispositivo precisa existir antes dos canais (via_device).
    async_add_entities(
        [
            NvrConnectionSensor(entry),
            *(
                ChannelDetectionSensor(entry, channel, kind)
                for channel in entry.runtime_data.info.channels
                for kind in DetectionKind
                if kind in channel.kinds
            ),
        ]
    )


class NvrConnectionSensor(XmNvrEntity, BinarySensorEntity):
    """Indica se o Home Assistant está recebendo eventos do NVR."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: XmNvrConfigEntry) -> None:
        super().__init__(entry, "connection")

    @property
    def is_on(self) -> bool:
        """Estado da conexão."""
        return self._hub.connected


class ChannelDetectionSensor(XmNvrChannelEntity, BinarySensorEntity):
    """Detecção nativa em andamento em um canal."""

    def __init__(self, entry: XmNvrConfigEntry, channel: Channel, kind: DetectionKind) -> None:
        super().__init__(entry, channel, kind.value)
        self._kind = kind
        self._attr_device_class = DEVICE_CLASSES[kind]

    @property
    def is_on(self) -> bool:
        """Verdadeiro entre o início e o fim informados pelo NVR."""
        return self._hub.is_active(self._channel.index, self._kind)
