"""Alto-falante das câmeras como reprodutor de mídia."""

from __future__ import annotations

import asyncio
from contextlib import aclosing
import logging
from pathlib import Path
from typing import Any

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    async_process_play_media_url,
)
from homeassistant.core import HomeAssistant, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
import voluptuous as vol

from .audio import alaw_chunks
from .const import DOMAIN
from .dvrip import ALL_CHANNELS, DvripError, DvripPermissionError
from .entity import XmNvrChannelEntity, XmNvrEntity
from .hub import XmNvrConfigEntry
from .microphone import ECHO_S, microphone, record_speech, save_wav, transcribe

_LOGGER = logging.getLogger(__name__)

LISTENING_SOUND = str(Path(__file__).parent / "sounds" / "listening.wav")
LISTEN_SCHEMA = {
    vol.Optional("duration", default=8): vol.All(vol.Coerce(float), vol.Range(1, 30)),
    vol.Optional("stt_entity_id"): cv.entity_domain("stt"),
    vol.Optional("chime", default=True): cv.boolean,
    vol.Optional("language", default="pt-BR"): cv.string,
    vol.Optional("filename"): cv.string,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: XmNvrConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Cria um alto-falante por câmera que aceita voz e um para todas juntas."""
    channels = [c for c in entry.runtime_data.info.channels if c.can_talk]
    speakers: list[Speaker] = [ChannelSpeaker(entry, channel, "speaker") for channel in channels]
    if len(channels) > 1:
        speakers.append(AllSpeakers(entry, "all_speakers"))
    async_add_entities(speakers)
    entity_platform.async_get_current_platform().async_register_entity_service(
        "listen", LISTEN_SCHEMA, "async_listen", supports_response=SupportsResponse.ONLY
    )


class Speaker(MediaPlayerEntity, RestoreEntity):
    """Reproduz mídia e voz (TTS) no canal ``_talk_channel``."""

    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_media_content_type = MediaType.MUSIC
    _attr_state = MediaPlayerState.IDLE
    _attr_volume_level = 1.0
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
        | MediaPlayerEntityFeature.BROWSE_MEDIA
        | MediaPlayerEntityFeature.STOP
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
    )
    _entry: XmNvrConfigEntry
    _talk_channel: int
    _playback: asyncio.Task[None] | None = None

    async def async_added_to_hass(self) -> None:
        """Recupera o volume usado antes do reinício."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self._attr_volume_level = float(last.attributes.get("volume_level", 1.0))

    async def async_will_remove_from_hass(self) -> None:
        """Interrompe a reprodução ao descarregar."""
        await self.async_media_stop()
        await super().async_will_remove_from_hass()

    async def async_browse_media(
        self, media_content_type: MediaType | str | None = None, media_content_id: str | None = None
    ) -> BrowseMedia:
        """Mostra apenas os áudios disponíveis."""
        return await media_source.async_browse_media(
            self.hass,
            media_content_id,
            content_filter=lambda item: item.media_content_type.startswith("audio/"),
        )

    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        """Substitui a reprodução atual; retorna quando a câmera aceita a voz."""
        if media_source.is_media_source_id(media_id):
            item = await media_source.async_resolve_media(self.hass, media_id, self.entity_id)
            media_id = item.url
        await self._start(async_process_play_media_url(self.hass, media_id))

    async def _start(self, url: str) -> None:
        """Inicia a reprodução de um endereço ou arquivo local."""
        await self.async_media_stop()
        started = self.hass.loop.create_future()
        self._playback = self._entry.async_create_background_task(
            self.hass, self._play(url, started), f"{DOMAIN}_{self.entity_id}_playback"
        )
        await started

    async def async_listen(
        self,
        duration: float,
        language: str,
        chime: bool,
        stt_entity_id: str | None = None,
        filename: str | None = None,
    ) -> ServiceResponse:
        """Ouve a câmera até a pessoa parar de falar e devolve o que foi dito."""
        if self._talk_channel == ALL_CHANNELS:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="listen_one_camera")
        if filename and not self.hass.config.is_allowed_path(filename):
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="path_not_allowed")
        pcm = await self._record(duration, chime)
        if filename:
            await self.hass.async_add_executor_job(save_wav, filename, pcm)
        if stt_entity_id is None:
            return {"text": None}
        text = await transcribe(self.hass, stt_entity_id, language, pcm) if pcm else ""
        return {"text": text}

    async def _record(self, duration: float, chime: bool) -> bytes:
        """Abre o microfone, avisa que está ouvindo e grava a fala."""
        if (playback := self._playback) is not None:
            await asyncio.wait([playback])  # não corta uma resposta no meio
        ready = asyncio.Event()

        async def announce() -> None:
            try:
                if chime:
                    await self._start(LISTENING_SOUND)
                    if (playback := self._playback) is not None:
                        await asyncio.wait([playback])
            except HomeAssistantError as err:
                _LOGGER.warning("Sinal sonoro não tocou em %s: %s", self.entity_id, err)
            finally:
                ready.set()

        audio = microphone(self.hass, self._entry.data, self._talk_channel + 1)
        async with aclosing(audio):
            # O sinal só toca com o microfone já aberto: quem ouve pode falar em seguida.
            await anext(audio)
            announcement = asyncio.create_task(announce())
            try:
                return await record_speech(audio, duration, ready, ECHO_S if chime else 0.0)
            finally:
                announcement.cancel()
                await asyncio.wait([announcement])

    async def async_media_stop(self) -> None:
        """Interrompe a reprodução."""
        if (playback := self._playback) is not None:
            self._playback = None
            playback.cancel()
            await asyncio.wait([playback])

    async def async_set_volume_level(self, volume: float) -> None:
        """Guarda o volume, aplicado na próxima reprodução."""
        self._attr_volume_level = volume
        self.async_write_ha_state()

    async def _play(self, url: str, started: asyncio.Future[None]) -> None:
        """Abre a voz, reproduz e libera a câmera; ``started`` recebe a falha de abertura."""
        try:
            # O NVR tem uma única saída de voz: as câmeras falam uma de cada vez.
            async with self._entry.runtime_data.talk_lock:
                talk = await self._entry.runtime_data.open_talk(self._talk_channel)
                try:
                    self._set_state(MediaPlayerState.PLAYING)
                    if not started.done():
                        started.set_result(None)
                    volume = self.volume_level or 0.0
                    async with aclosing(alaw_chunks(self.hass, url, volume)) as audio:
                        await talk.play(audio)
                finally:
                    await talk.close()
        except (DvripError, HomeAssistantError) as err:
            if started.done():
                _LOGGER.warning("Reprodução interrompida em %s: %s", self.entity_id, err)
            else:
                error = HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key=(
                        "talk_no_permission"
                        if isinstance(err, DvripPermissionError)
                        else "talk_failed"
                    ),
                    translation_placeholders={"error": str(err)},
                )
                error.__cause__ = err
                started.set_exception(error)
        finally:
            if not started.done():
                started.cancel()
            self._set_state(MediaPlayerState.IDLE)

    def _set_state(self, state: MediaPlayerState) -> None:
        self._attr_state = state
        self.async_write_ha_state()


class ChannelSpeaker(XmNvrChannelEntity, Speaker):
    """Alto-falante de uma câmera."""

    @property
    def _talk_channel(self) -> int:
        return self._channel.index


class AllSpeakers(XmNvrEntity, Speaker):
    """Todas as câmeras ao mesmo tempo."""

    _talk_channel = ALL_CHANNELS

    @property
    def available(self) -> bool:
        """Depende apenas da conexão com o NVR."""
        return self._hub.connected
