"""Envio de voz para o alto-falante das câmeras (comando ``OPTalk``)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
import struct
from typing import Any, Self

from .client import RET_NO_PERMISSION, RET_OK, DvripSession
from .errors import DvripError, DvripPermissionError

MSG_TALK = 1430
MSG_TALK_DATA = 1432
MSG_TALK_CLAIM = 1434

ALL_CHANNELS = -1
SAMPLE_RATE = 8000
FRAME_BYTES = 320  # 40 ms de G.711 A-law, 1 byte por amostra
FRAME_S = FRAME_BYTES / SAMPLE_RATE
SILENCE = b"\xd5" * FRAME_BYTES
LEADING_FRAMES = 8  # o alto-falante demora a abrir
TRAILING_FRAMES = 25  # a câmera toca com atraso; fechar antes disso corta o fim da fala
LEAD_S = 0.2  # áudio adiantado para absorver oscilações da rede

_AUDIO_HEADER = struct.Struct("<4sBBH")
_ACCEPTED = {RET_OK, 205, 603}  # 205 e 603 também são aceitos pelo aplicativo oficial
_AUDIO_FORMAT = {"BitRate": 0, "EncodeType": "G711_ALAW", "SampleBit": 8, "SampleRate": 8}


def audio_frame(alaw: bytes) -> bytes:
    """Envolve áudio G.711 A-law no cabeçalho de mídia Xiongmai."""
    return _AUDIO_HEADER.pack(b"\x00\x00\x01\xfa", 0x0E, 2, len(alaw)) + alaw


class TalkSession:
    """Canal de voz aberto com uma câmera, ou com todas (``ALL_CHANNELS``)."""

    def __init__(self, control: DvripSession, data: DvripSession, channel: int) -> None:
        self._control = control
        self._data = data
        self._channel = channel
        self._drains: list[asyncio.Task[None]] = []

    @classmethod
    async def open(
        cls, host: str, port: int, username: str, password: str, *, channel: int
    ) -> Self:
        """Autentica e reserva o alto-falante."""
        control = await DvripSession.open(host, port, username, password)
        try:
            data = await control.open_sibling(host, port)
        except BaseException:
            await control.close()
            raise
        talk = cls(control, data, channel)
        try:
            await data.command(MSG_TALK_CLAIM, "OPTalk", talk._action("Claim"))
            reply = await control.command(MSG_TALK, "OPTalk", talk._action("AcrossStart"))
            if reply.get("Ret") == RET_NO_PERMISSION:
                raise DvripPermissionError("Usuário do NVR sem permissão de voz")
            if reply.get("Ret") not in _ACCEPTED:
                raise DvripError(f"NVR recusou a voz neste canal (código {reply.get('Ret')})")
            # Sem isto a câmera devolve o áudio do microfone dela durante a fala.
            await control.notify(MSG_TALK, "OPTalk", cls._upload("PauseUpload"))
        except BaseException:
            await talk.close()
            raise
        talk._drains = [asyncio.create_task(s.discard_incoming()) for s in (control, data)]
        return talk

    async def play(self, chunks: AsyncIterator[bytes]) -> None:
        """Envia áudio A-law 8 kHz mono em tempo real, até o fim de ``chunks``."""
        keepalive = asyncio.create_task(self._control.keepalive())
        try:
            clock = asyncio.get_running_loop().time
            start, sent = clock(), 0
            async for frame in _padded_frames(chunks):
                # Se a origem atrasar, recomeça a contagem em vez de despejar tudo de uma vez.
                start = max(start, clock() - sent * FRAME_S - LEAD_S)
                if (wait := start + sent * FRAME_S - LEAD_S - clock()) > 0:
                    await asyncio.sleep(wait)
                await self._data.send_media(MSG_TALK_DATA, self._channel & 0xFF, audio_frame(frame))
                sent += 1
            await asyncio.sleep(max(0.0, start + sent * FRAME_S - clock()))
        finally:
            keepalive.cancel()
            with suppress(asyncio.CancelledError, DvripError):
                await keepalive

    async def close(self) -> None:
        """Libera o alto-falante e fecha as conexões."""
        for task in self._drains:
            task.cancel()
        await asyncio.gather(*self._drains, return_exceptions=True)
        with suppress(DvripError):
            await self._control.notify(MSG_TALK, "OPTalk", self._upload("ResumeUpload"))
            await self._control.notify(MSG_TALK, "OPTalk", self._action("AcrossStop"))
        await self._data.close()
        await self._control.close()

    def _action(self, action: str) -> dict[str, Any]:
        return {"Action": action, "AudioFormat": _AUDIO_FORMAT, "Channel": self._channel}

    @staticmethod
    def _upload(action: str) -> dict[str, Any]:
        return {"Action": action, "Parameter": {"Cause": "No"}}


async def _padded_frames(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """Fatia o áudio em quadros completos, com silêncio no início e no fim."""
    for _ in range(LEADING_FRAMES):
        yield SILENCE
    pending = b""
    async for chunk in chunks:
        pending += chunk
        while len(pending) >= FRAME_BYTES:
            yield pending[:FRAME_BYTES]
            pending = pending[FRAME_BYTES:]
    if pending:
        yield pending.ljust(FRAME_BYTES, b"\xd5")
    for _ in range(TRAILING_FRAMES):
        yield SILENCE
