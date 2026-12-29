"""Escuta pelas câmeras."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import wave

from homeassistant.components import stt
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xm_nvr import microphone as mic
from custom_components.xm_nvr.const import DOMAIN

from .conftest import INFO
from .test_integration import setup

BASE = "custom_components.xm_nvr.microphone"
SILENCE, SPEECH, CHIME, DISTANT = (
    bytes(sample) * (mic.CHUNK_BYTES // 2) for sample in ((0, 0), (0, 8), (0, 9), (90, 0))
)


@pytest.fixture(autouse=True)
def fake_vad():
    """Considera fala tudo o que não é silêncio."""
    enhancer = MagicMock()
    enhancer.enhance_chunk.side_effect = lambda chunk, _ts: MagicMock(
        speech_probability=float(chunk != SILENCE)
    )
    with patch(f"{BASE}.MicroVadSpeexEnhancer", return_value=enhancer):
        yield


async def chunks(*parts: tuple[bytes, int]) -> AsyncIterator[bytes]:
    for chunk, count in parts:
        for _ in range(count):
            yield chunk


async def test_recording_ends_when_the_person_stops_talking() -> None:
    ready = asyncio.Event()
    ready.set()
    audio = chunks((SILENCE, 100), (SPEECH, 200), (SILENCE, 1000))
    pcm = await mic.record_speech(audio, 20, ready)
    assert len(pcm) / mic.CHUNK_BYTES == pytest.approx(450, abs=5)
    # Pausa curta no meio da frase não encerra.
    audio = chunks((SPEECH, 150), (SILENCE, 60), (SPEECH, 100), (SILENCE, 1000))
    pcm = await mic.record_speech(audio, 20, ready)
    assert len(pcm) / mic.CHUNK_BYTES == pytest.approx(460, abs=5)


async def test_short_pauses_do_not_add_up() -> None:
    ready = asyncio.Event()
    ready.set()
    words = [(SPEECH, 40), (SILENCE, 60)] * 6
    pcm = await mic.record_speech(chunks(*words, (SILENCE, 1000)), 20, ready)
    assert pcm.count(SPEECH) == 240


async def test_chime_echo_and_distant_voices_are_not_speech() -> None:
    ready = asyncio.Event()
    ready.set()
    # O sinal chega atrasado; a pessoa só fala 2 s depois, e há conversa distante no fim.
    audio = chunks((CHIME, 45), (SILENCE, 200), (SPEECH, 100), (DISTANT, 1000))
    pcm = await mic.record_speech(audio, 20, ready, mic.ECHO_S)
    assert pcm.count(SPEECH) == 100
    assert len(pcm) / mic.CHUNK_BYTES == pytest.approx(495, abs=5)


async def test_recording_limits() -> None:
    ready = asyncio.Event()
    ready.set()
    assert await mic.record_speech(chunks((SILENCE, 1000)), 2, ready) == b""
    pcm = await mic.record_speech(chunks((SPEECH, 1000)), 2, ready)
    assert len(pcm) == 200 * mic.CHUNK_BYTES


async def test_speech_during_the_chime_is_kept() -> None:
    ready = asyncio.Event()

    async def audio() -> AsyncIterator[bytes]:
        async for chunk in chunks((CHIME, 30), (SPEECH, 50)):
            yield chunk
        ready.set()
        async for chunk in chunks((SPEECH, 100), (SILENCE, 1000)):
            yield chunk

    pcm = await mic.record_speech(audio(), 20, ready)
    assert pcm.count(SPEECH) == 150


async def listen(hass: HomeAssistant, **data: object) -> dict:
    entity_id = er.async_get(hass).async_get_entity_id(
        "media_player", DOMAIN, f"{INFO.serial}_ch1_speaker"
    )
    result = await hass.services.async_call(
        DOMAIN,
        "listen",
        {"entity_id": entity_id, "duration": 5, **data},
        blocking=True,
        return_response=True,
    )
    return result[entity_id]


async def test_listen(
    hass: HomeAssistant, entry: MockConfigEntry, open_mock: AsyncMock, tmp_path: Path
) -> None:
    await setup(hass, entry)
    order: list[str] = []
    heard: list[bytes] = []
    source = [(SPEECH, 100), (SILENCE, 500)]
    process = MagicMock(wait=AsyncMock())

    async def fake_exec(*args: str, **kwargs: object) -> MagicMock:
        order.append("microfone")
        url = next(arg for arg in args if arg.startswith("rtsp://"))
        assert "&channel=1&" in url
        # As mensagens do ffmpeg trazem o endereço com a senha.
        assert kwargs["stderr"] == asyncio.subprocess.DEVNULL
        stream = chunks((SILENCE, 1), *source)

        async def read(_size: int) -> bytes:
            await asyncio.sleep(0)
            while talk.playing:
                return CHIME
            async for chunk in stream:
                return chunk
            raise asyncio.IncompleteReadError(b"", 1)

        process.stdout.readexactly = read
        return process

    talk = AsyncMock(playing=False)

    async def play(_audio: object) -> None:
        order.append("sinal")
        talk.playing = True
        await asyncio.sleep(0.05)
        talk.playing = False

    talk.play.side_effect = play
    engine = MagicMock(supported_languages=["en", "pt"])

    async def process_audio(metadata: stt.SpeechMetadata, stream: object) -> stt.SpeechResult:
        assert metadata.language == "pt"
        heard.extend([chunk async for chunk in stream])
        return stt.SpeechResult("acenda a luz", stt.SpeechResultState.SUCCESS)

    engine.internal_async_process_audio_stream = process_audio
    with (
        patch(f"{BASE}.asyncio.create_subprocess_exec", side_effect=fake_exec),
        patch("custom_components.xm_nvr.hub.TalkSession.open", AsyncMock(return_value=talk)),
        patch(f"{BASE}.stt.async_get_speech_to_text_entity", return_value=engine) as get_engine,
    ):
        # Sem sinal, a fala começa a valer assim que o microfone abre.
        assert await listen(hass, stt_entity_id="stt.x", chime=False) == {"text": "acenda a luz"}
        assert order == ["microfone"] and SPEECH in b"".join(heard)
        process.kill.assert_called_once()

        # O sinal toca com o microfone já aberto.
        order.clear()
        heard.clear()
        source[:] = [(SPEECH, 300), (SILENCE, 500)]
        await listen(hass, stt_entity_id="stt.x")
        assert order == ["microfone", "sinal"]
        assert SPEECH in b"".join(heard)

        # Uma resposta em andamento termina antes de o microfone abrir.
        order.clear()
        source[:] = [(SPEECH, 300), (SILENCE, 500)]
        speaker = next(
            entity
            for entity in hass.data["entity_components"]["media_player"].entities
            if entity.unique_id == f"{INFO.serial}_ch1_speaker"
        )
        await speaker._start("resposta.mp3")
        await listen(hass, stt_entity_id="stt.x")
        assert order == ["sinal", "microfone", "sinal"]

        source[:] = [(SILENCE, 600)]
        assert await listen(hass, stt_entity_id="stt.x", chime=False) == {"text": ""}

        source[:] = [(SPEECH, 100), (SILENCE, 500)]
        path = tmp_path / "a.wav"
        with pytest.raises(HomeAssistantError) as error:
            await listen(hass, filename=str(path), chime=False)
        assert "not allowed to write" in str(error.value)
        hass.config.allowlist_external_dirs = {str(tmp_path)}
        assert await listen(hass, filename=str(path), chime=False) == {"text": None}
        with wave.open(str(path)) as file:
            assert file.getframerate() == 16000 and file.getnframes() > 16000

        get_engine.return_value = None
        with pytest.raises(HomeAssistantError) as error:
            await listen(hass, stt_entity_id="stt.x", chime=False)
        assert "could not transcribe" in str(error.value)
        source[:] = []
        with pytest.raises(HomeAssistantError) as error:
            await listen(hass, stt_entity_id="stt.x", chime=False)
        assert "sent no audio" in str(error.value)
