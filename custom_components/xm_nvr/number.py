"""Volume do alto-falante gravado em cada câmera."""

from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .dvrip import CameraVolume, DvripError
from .entity import XmNvrChannelEntity
from .hub import XmNvrConfigEntry

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: XmNvrConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Cria um controle por câmera que informa o próprio volume."""
    try:
        volumes = await entry.runtime_data.read_volumes()
    except DvripError as err:
        _LOGGER.warning("Não foi possível ler o volume das câmeras: %s", err)
        return
    async_add_entities(CameraVolumeNumber(entry, volume) for volume in volumes)


class CameraVolumeNumber(XmNvrChannelEntity, NumberEntity):
    """Volume físico do alto-falante."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, entry: XmNvrConfigEntry, volume: CameraVolume) -> None:
        super().__init__(entry, entry.runtime_data.info.channels[volume.channel], "camera_volume")
        self._volume = volume

    @property
    def native_value(self) -> int:
        """Volume de 0 a 100."""
        return self._volume.level

    async def async_set_native_value(self, value: float) -> None:
        """Grava na câmera."""
        volume = self._volume.with_level(round(value))
        try:
            await self._hub.write_volume(volume)
        except DvripError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="volume_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self._volume = volume
        self.async_write_ha_state()
