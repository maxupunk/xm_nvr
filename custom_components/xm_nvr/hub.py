"""Mantém a conexão com o NVR e o estado das detecções."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import RECONNECT_MAX_S, RECONNECT_MIN_S, signal_update
from .dvrip import (
    CameraVolume,
    DetectionEvent,
    DetectionKind,
    DvripAuthError,
    DvripError,
    DvripSession,
    NvrInfo,
    TalkSession,
)

_LOGGER = logging.getLogger(__name__)

type XmNvrConfigEntry = ConfigEntry[XmNvrHub]


async def open_session(data: Mapping[str, Any]) -> DvripSession:
    """Abre uma sessão a partir dos dados do config entry ou do formulário."""
    return await DvripSession.open(*_connection(data))


def _connection(data: Mapping[str, Any]) -> tuple[str, int, str, str]:
    return data[CONF_HOST], int(data[CONF_PORT]), data[CONF_USERNAME], data[CONF_PASSWORD]


class XmNvrHub:
    """Estado compartilhado pelas entidades de um NVR."""

    def __init__(
        self, hass: HomeAssistant, entry: XmNvrConfigEntry, info: NvrInfo, device_id: str
    ) -> None:
        self.info = info
        self.device_id = device_id
        self.connected = False
        self.talk_lock = asyncio.Lock()
        self.unknown_events: Counter[str] = Counter()
        self._hass = hass
        self._entry = entry
        self._active: set[tuple[int, DetectionKind]] = set()

    def is_active(self, channel: int, kind: DetectionKind) -> bool:
        """Indica se a detecção está em andamento no canal."""
        return (channel, kind) in self._active

    async def open_talk(self, channel: int) -> TalkSession:
        """Reserva o alto-falante de um canal, em conexão separada da de eventos."""
        return await TalkSession.open(*_connection(self._entry.data), channel=channel)

    async def read_volumes(self) -> list[CameraVolume]:
        """Lê o volume das câmeras com voz que o informam ao NVR."""
        session = await open_session(self._entry.data)
        try:
            volumes = [
                await CameraVolume.read(session, channel.index)
                for channel in self.info.channels
                if channel.can_talk
            ]
        finally:
            await session.close()
        return [volume for volume in volumes if volume is not None]

    async def write_volume(self, volume: CameraVolume) -> None:
        """Grava o volume de uma câmera."""
        session = await open_session(self._entry.data)
        try:
            await volume.write(session)
        finally:
            await session.close()

    async def run(self, session: DvripSession) -> None:
        """Consome eventos da sessão inicial e reconecta com espera crescente."""
        delay = RECONNECT_MIN_S
        current: DvripSession | None = session
        while True:
            try:
                if current is None:
                    current = await open_session(self._entry.data)
                await current.subscribe()
                self._set_connected(True)
                delay = RECONNECT_MIN_S
                async for event in current.events():
                    self._handle(event)
            except DvripAuthError as err:
                # Não insistir: o NVR bloqueia o usuário após várias tentativas.
                _LOGGER.error("%s", err)
                self._entry.async_start_reauth(self._hass)
                return
            except DvripError as err:
                _LOGGER.debug("Reconectando ao NVR em %.0f s: %s", delay, err)
            finally:
                self._set_connected(False)
                if current is not None:
                    await current.close()
                    current = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX_S)

    @callback
    def _set_connected(self, connected: bool) -> None:
        if connected == self.connected:
            return
        self.connected = connected
        # O "Stop" pode ter se perdido durante a queda: recomeça sem detecções presas.
        self._active.clear()
        self._notify()

    @callback
    def _handle(self, event: DetectionEvent) -> None:
        if event.kind is None:
            if not self.unknown_events[event.name]:
                _LOGGER.info("Evento do NVR ainda não mapeado: %s", event.name)
            self.unknown_events[event.name] += 1
            return
        key = (event.channel, event.kind)
        if event.active == (key in self._active):
            return
        if event.active:
            self._active.add(key)
        else:
            self._active.discard(key)
        self._notify()

    @callback
    def _notify(self) -> None:
        async_dispatcher_send(self._hass, signal_update(self._entry.entry_id))
