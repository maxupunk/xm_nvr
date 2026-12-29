"""Microfone das câmeras: capta o áudio da transmissão ao vivo e o transcreve."""

from __future__ import annotations

from array import array
import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from contextlib import suppress
from typing import Any
import wave

from homeassistant.components import stt
from homeassistant.components.assist_pipeline.audio_enhancer import MicroVadSpeexEnhancer
from homeassistant.components.ffmpeg import get_ffmpeg_manager
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.language import matches

from .const import DOMAIN

RTSP_PORT = 554
SAMPLE_RATE = 16000
CHUNK_S = 0.01  # tamanho exigido pelo detector de voz
CHUNK_BYTES = int(SAMPLE_RATE * CHUNK_S) * 2
SILENCE_S = 1.5  # pausa que encerra a frase
MIN_SPEECH_S = 0.3  # menos que isso é ruído
SPEECH_PROBABILITY = 0.2  # baixo: longe da câmera a voz chega fraca
MIN_LEVEL = 184  # volume médio (-45 dB); abaixo disso é ruído de fundo ou conversa distante
ECHO_S = 0.5  # atraso com que o microfone entrega o sinal sonoro da própria câmera
CONNECT_TIMEOUT_S = 15


async def microphone(
    hass: HomeAssistant, data: Mapping[str, Any], channel: int
) -> AsyncGenerator[bytes]:
    """Entrega blocos de 10 ms em PCM de 16 bits, mono, 16 kHz (``channel`` começa em 1)."""
    url = (
        f"rtsp://{data[CONF_HOST]}:{RTSP_PORT}/user={data[CONF_USERNAME]}"
        f"&password={data[CONF_PASSWORD]}&channel={channel}&stream=1.sdp?real_stream"
    )
    process = await asyncio.create_subprocess_exec(
        get_ffmpeg_manager(hass).binary,
        *("-hide_banner", "-loglevel", "error", "-nostdin", "-rtsp_transport", "tcp"),
        *("-fflags", "nobuffer", "-allowed_media_types", "audio", "-i", url, "-vn"),
        *("-ac", "1", "-ar", str(SAMPLE_RATE), "-flush_packets", "1", "-f", "s16le", "-"),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        # Não registrar: as mensagens do ffmpeg incluem o endereço com a senha.
        stderr=asyncio.subprocess.DEVNULL,
    )
    assert process.stdout is not None
    try:
        while True:
            async with asyncio.timeout(CONNECT_TIMEOUT_S):
                yield await process.stdout.readexactly(CHUNK_BYTES)
    except (TimeoutError, asyncio.IncompleteReadError) as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="no_microphone"
        ) from err
    finally:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


class SpeechDetector:
    """Decide, bloco a bloco, quando a pessoa terminou de falar.

    Só o silêncio contínuo encerra. O ``VoiceCommandSegmenter`` do Assist soma as pausas entre as
    palavras e corta frases ditas longe do microfone.
    """

    def __init__(self) -> None:
        self._vad = MicroVadSpeexEnhancer(0, 0, True)
        self._speech = 0
        self._silence = 0
        self.heard = False

    def ended(self, chunk: bytes) -> bool:
        """Processa um bloco; verdadeiro quando a frase acabou."""
        probability = self._vad.enhance_chunk(chunk, 0).speech_probability
        if (probability or 0.0) > SPEECH_PROBABILITY and _level(chunk) > MIN_LEVEL:
            self._speech += 1
            self._silence = 0
        else:
            self._silence += 1
        self.heard = self.heard or self._speech * CHUNK_S >= MIN_SPEECH_S
        if self._silence * CHUNK_S < SILENCE_S:
            return False
        self._speech = 0
        return self.heard

    def restart(self) -> None:
        """Esquece o que ouviu até aqui, mantendo o detector de voz aquecido."""
        self._speech = self._silence = 0
        self.heard = False


def _level(chunk: bytes) -> float:
    """Volume médio (RMS) de um bloco."""
    samples = array("h", chunk)
    return (sum(sample * sample for sample in samples) / len(samples)) ** 0.5


async def record_speech(
    audio: AsyncIterator[bytes], duration: float, ready: asyncio.Event, echo: float = 0.0
) -> bytes:
    """Grava até a pessoa parar de falar ou completar ``duration`` segundos.

    O tempo só conta depois de ``ready``, mas o áudio anterior é mantido: há quem comece a falar
    junto com o sinal sonoro, e descartá-lo cortaria o início da frase. O detector só passa a valer
    ``echo`` segundos depois, para não confundir o sinal com fala.
    Devolve vazio se ninguém falar.
    """
    detector = SpeechDetector()
    recorded = bytearray()
    remaining = duration * SAMPLE_RATE * 2
    async for chunk in audio:
        recorded += chunk
        ended = detector.ended(chunk)
        if ready.is_set():
            remaining -= len(chunk)
            echo -= CHUNK_S
        if remaining <= 0:
            break
        if not ready.is_set() or echo > 0:
            detector.restart()
        elif ended:
            break
    return bytes(recorded) if detector.heard else b""


async def transcribe(hass: HomeAssistant, engine_id: str, language: str, pcm: bytes) -> str:
    """Converte a gravação em texto com um serviço de fala do Home Assistant."""
    engine = stt.async_get_speech_to_text_entity(hass, engine_id)
    # Os serviços declaram o idioma de formas diferentes: "pt-BR" ou só "pt".
    supported = matches(language, engine.supported_languages) if engine else []
    metadata = stt.SpeechMetadata(
        language=supported[0] if supported else language,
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
