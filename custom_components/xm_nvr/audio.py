"""Conversão de qualquer mídia para o áudio aceito pelas câmeras."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress

from homeassistant.components.ffmpeg import get_ffmpeg_manager
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .dvrip import FRAME_BYTES, SAMPLE_RATE

# Os alto-falantes são pequenos: descarta os graves que eles não reproduzem e aproxima a fala do
# volume máximo sem distorcer (cerca de 8 dB acima do áudio original).
LOUDNESS = ",".join(
    (
        f"aresample={SAMPLE_RATE}",
        "highpass=f=300",
        "speechnorm=p=0.95:e=12:c=4",
        "acompressor=threshold=0.08:ratio=10:attack=2:release=80:makeup=8",
        "alimiter=limit=0.95:level=false",
    )
)


async def alaw_chunks(hass: HomeAssistant, url: str, volume: float) -> AsyncIterator[bytes]:
    """Decodifica ``url`` em G.711 A-law mono, com reforço de fala e volume de 0 a 1."""
    process = await asyncio.create_subprocess_exec(
        get_ffmpeg_manager(hass).binary,
        *("-hide_banner", "-loglevel", "error", "-nostdin", "-i", url, "-vn"),
        *(
            "-af",
            f"{LOUDNESS},volume={volume:.2f}",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-f",
            "alaw",
            "-",
        ),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    assert process.stdout is not None
    empty = True
    try:
        while chunk := await process.stdout.read(FRAME_BYTES * 10):
            empty = False
            yield chunk
    finally:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()
    if empty:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="invalid_media")
