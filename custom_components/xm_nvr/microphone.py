"""Microfone das câmeras: capta o áudio da transmissão ao vivo e o transcreve."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import suppress
from typing import Any
import wave

from homeassistant.components import stt
from homeassistant.components.ffmpeg import get_ffmpeg_manager
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN

RTSP_PORT = 554
SAMPLE_RATE = 16000
CONNECT_TIMEOUT_S = 15


async def record(
    hass: HomeAssistant, data: Mapping[str, Any], channel: int, duration: float
) -> bytes:
    """Grava ``duration`` segundos em PCM de 16 bits, mono, 16 kHz (``channel`` começa em 1)."""
    url = (
        f"rtsp://{data[CONF_HOST]}:{RTSP_PORT}/user={data[CONF_USERNAME]}"
        f"&password={data[CONF_PASSWORD]}&channel={channel}&stream=1.sdp?real_stream"
    )
    process = await asyncio.create_subprocess_exec(
        get_ffmpeg_manager(hass).binary,
        *("-hide_banner", "-loglevel", "error", "-nostdin", "-rtsp_transport", "tcp"),
        *("-allowed_media_types", "audio", "-i", url, "-t", str(duration), "-vn"),
        *("-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        # Não registrar: as mensagens do ffmpeg incluem o endereço com a senha.
        stderr=asyncio.subprocess.DEVNULL,
    )
    pcm = b""
    try:
        with suppress(TimeoutError):
            async with asyncio.timeout(duration + CONNECT_TIMEOUT_S):
                pcm, _ = await process.communicate()
    finally:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()
    if not pcm:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="no_microphone")
    return pcm


async def transcribe(hass: HomeAssistant, engine_id: str, language: str, pcm: bytes) -> str:
    """Converte a gravação em texto com um serviço de fala do Home Assistant."""
    engine = stt.async_get_speech_to_text_entity(hass, engine_id)
    metadata = stt.SpeechMetadata(
        language=language,
        format=stt.AudioFormats.WAV,
        codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16,
        sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    if engine is None or not engine.check_metadata(metadata):
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="stt_unavailable")

    async def stream() -> AsyncIterator[bytes]:
        yield pcm

    result = await engine.internal_async_process_audio_stream(metadata, stream())
    if result.result is not stt.SpeechResultState.SUCCESS:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="stt_unavailable")
    return result.text or ""


def save_wav(path: str, pcm: bytes) -> None:
    """Guarda a gravação em um arquivo WAV."""
    with wave.open(path, "wb") as file:
        file.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        file.writeframes(pcm)
