"""Voz pelas câmeras: protocolo, conversão de áudio e entidade."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import math
from pathlib import Path
import struct
from unittest.mock import AsyncMock, patch
import wave

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xm_nvr.audio import alaw_chunks
from custom_components.xm_nvr.const import DOMAIN
from custom_components.xm_nvr.dvrip import (
    FRAME_BYTES,
    DvripError,
    DvripPermissionError,
    TalkSession,
)
from custom_components.xm_nvr.dvrip.talk import LEADING_FRAMES, SILENCE, TRAILING_FRAMES

from .conftest import INFO
from .test_dvrip import FakeNvr
from .test_integration import settle, setup


async def chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize(("channel", "byte"), [(3, 3), (-1, 255)])
async def test_talk_protocol(channel: int, byte: int) -> None:
    async with FakeNvr() as nvr:
        talk = await TalkSession.open("127.0.0.1", nvr.port, "u", "p", channel=channel)
        await talk.play(chunks(b"a" * 500, b"b" * 200))
        await talk.close()
        await asyncio.sleep(0.05)
    actions = [body["OPTalk"]["Action"] for _, body in nvr.received if "OPTalk" in body]
    assert actions == ["Claim", "AcrossStart", "PauseUpload", "ResumeUpload", "AcrossStop"]
    start = next(b for _, b in nvr.received if b.get("OPTalk", {}).get("Action") == "AcrossStart")
    assert start["OPTalk"]["Channel"] == channel and start["SessionID"] == "0x0000002a"

    assert {c for c, _ in nvr.media} == {byte}
    assert all(p[:8] == bytes.fromhex("000001fa0e024001") for _, p in nvr.media)
    audio = b"".join(p[8:] for _, p in nvr.media)
    speech = b"a" * 500 + b"b" * 200 + b"\xd5" * (3 * FRAME_BYTES - 700)
    assert audio == SILENCE * LEADING_FRAMES + speech + SILENCE * TRAILING_FRAMES


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize(("ret", "error"), [(107, DvripPermissionError), (504, DvripError)])
async def test_talk_refused(ret: int, error: type[DvripError]) -> None:
    async with FakeNvr() as nvr:
        nvr.talk_ret = ret
        with pytest.raises(error):
            await TalkSession.open("127.0.0.1", nvr.port, "u", "p", channel=0)


@pytest.fixture
def tone(tmp_path: Path) -> str:
    """Um segundo de tom de 1 kHz, bem baixo (cerca de -26 dBFS de pico)."""
    path = tmp_path / "tom.wav"
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 44100, 0, "NONE", ""))
        file.writeframes(
            b"".join(
                struct.pack("<h", round(1640 * math.sin(2 * math.pi * 1000 * n / 44100)))
                for n in range(44100)
            )
        )
    return str(path)


def peak(alaw: bytes) -> int:
    """Maior código A-law, que cresce com a amplitude (0 a 127)."""
    return max((byte ^ 0x55) & 0x7F for byte in alaw)


async def test_audio_conversion(
    hass: HomeAssistant, entry: MockConfigEntry, open_mock: AsyncMock, tone: str
) -> None:
    await setup(hass, entry)
    loud = b"".join([c async for c in alaw_chunks(hass, tone, 1.0)])
    assert len(loud) == pytest.approx(8000, abs=50)
    # 16 códigos equivalem a 6 dB; o original teria pico próximo de 74.
    assert 95 <= peak(loud) <= 127
    muted = b"".join([c async for c in alaw_chunks(hass, tone, 0.0)])
    assert peak(muted) == 0
    with pytest.raises(HomeAssistantError):
        [c async for c in alaw_chunks(hass, "/nao/existe.mp3", 1.0)]


async def test_speaker_entity(
    hass: HomeAssistant, entry: MockConfigEntry, open_mock: AsyncMock
) -> None:
    await setup(hass, entry)
    entity_id = er.async_get(hass).async_get_entity_id(
        "media_player", DOMAIN, f"{INFO.serial}_ch1_speaker"
    )
    release = asyncio.Event()
    talk = AsyncMock()

    async def play(_audio: AsyncIterator[bytes]) -> None:
        await release.wait()

    talk.play.side_effect = play

    async def call(service: str, **data: object) -> None:
        await hass.services.async_call(
            "media_player", service, {"entity_id": entity_id, **data}, blocking=True
        )

    media = {"media_content_type": "music", "media_content_id": "http://192.0.2.1/a.mp3"}
    with patch(
        "custom_components.xm_nvr.hub.TalkSession.open", AsyncMock(return_value=talk)
    ) as open_talk:
        await call("play_media", **media)
        assert open_talk.await_args.kwargs == {"channel": 0}
        assert hass.states.get(entity_id).state == "playing"

        await call("play_media", **media)
        assert talk.close.await_count == 1 and hass.states.get(entity_id).state == "playing"
        await call("media_stop")
        assert talk.close.await_count == 2 and hass.states.get(entity_id).state == "idle"

        release.set()
        await call("play_media", **media)
        await settle(hass)
        await asyncio.sleep(0.05)
        assert talk.close.await_count == 3 and hass.states.get(entity_id).state == "idle"

        open_talk.side_effect = DvripError("ocupado")
        with pytest.raises(HomeAssistantError, match="ocupado"):
            await call("play_media", **media)
        open_talk.side_effect = DvripPermissionError("107")
        with pytest.raises(HomeAssistantError, match="not allowed to talk"):
            await call("play_media", **media)
        assert not entry.runtime_data.talk_lock.locked()

    await call("volume_set", volume_level=0.4)
    assert hass.states.get(entity_id).attributes["volume_level"] == 0.4
