"""Escuta pelas câmeras."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import wave

from homeassistant.components import stt
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xm_nvr.const import DOMAIN

from .conftest import INFO
from .test_integration import setup

PCM = b"\x01\x00" * 16000


async def listen(hass: HomeAssistant, **data: object) -> dict:
    entity_id = er.async_get(hass).async_get_entity_id(
        "media_player", DOMAIN, f"{INFO.serial}_ch1_speaker"
    )
    result = await hass.services.async_call(
        DOMAIN,
        "listen",
        {"entity_id": entity_id, "duration": 1, **data},
        blocking=True,
        return_response=True,
    )
    return result[entity_id]


async def test_listen(
    hass: HomeAssistant, entry: MockConfigEntry, open_mock: AsyncMock, tmp_path: Path
) -> None:
    await setup(hass, entry)
    process = MagicMock(communicate=AsyncMock(return_value=(PCM, None)), wait=AsyncMock())
    engine = MagicMock()
    heard: list[bytes] = []

    async def process_audio(_metadata: stt.SpeechMetadata, stream: object) -> stt.SpeechResult:
        heard.extend([chunk async for chunk in stream])
        return stt.SpeechResult("acenda a luz", stt.SpeechResultState.SUCCESS)

    engine.internal_async_process_audio_stream = process_audio
    base = "custom_components.xm_nvr.microphone"
    with (
        patch(f"{base}.asyncio.create_subprocess_exec", AsyncMock(return_value=process)) as run,
        patch(f"{base}.stt.async_get_speech_to_text_entity", return_value=engine) as get_engine,
    ):
        assert await listen(hass, stt_entity_id="stt.x") == {"text": "acenda a luz"}
        assert b"".join(heard) == PCM
        url = next(arg for arg in run.await_args.args if arg.startswith("rtsp://"))
        assert "&channel=1&" in url
        # As mensagens do ffmpeg trazem o endereço com a senha.
        assert run.await_args.kwargs["stderr"] == asyncio.subprocess.DEVNULL

        path = tmp_path / "a.wav"
        with pytest.raises(HomeAssistantError) as error:
            await listen(hass, filename=str(path))
        assert "not allowed to write" in str(error.value)
        hass.config.allowlist_external_dirs = {str(tmp_path)}
        assert await listen(hass, filename=str(path)) == {"text": None}
        with wave.open(str(path)) as file:
            assert (file.getframerate(), file.getnframes()) == (16000, 16000)

        get_engine.return_value = None
        with pytest.raises(HomeAssistantError) as error:
            await listen(hass, stt_entity_id="stt.x")
        assert "could not transcribe" in str(error.value)
        process.communicate.return_value = (b"", None)
        with pytest.raises(HomeAssistantError) as error:
            await listen(hass, stt_entity_id="stt.x")
        assert "sent no audio" in str(error.value)
