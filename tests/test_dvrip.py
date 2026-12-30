"""Cliente DVRIP contra um NVR falso em TCP."""

from __future__ import annotations

import asyncio
import json

import pytest

from custom_components.xm_nvr.dvrip import (
    DetectionKind,
    DvripAuthError,
    DvripError,
    DvripSession,
    client,
    protocol,
)
from custom_components.xm_nvr.dvrip.models import parse_channels, parse_event

pytestmark = pytest.mark.usefixtures("socket_enabled")


def alarm(channel: object, event: str, status: str) -> dict:
    return {"AlarmInfo": {"Channel": channel, "Event": event, "Status": status}}


class FakeNvr:
    """Responde como o NVR e registra os pedidos."""

    def __init__(self, login_ret: int = 100, alarms: tuple[dict, ...] = ()) -> None:
        self.login_ret = login_ret
        self.alarms = alarms
        self.received: list[tuple[int, dict]] = []
        self.media: list[tuple[int, bytes]] = []
        self.talk_ret = 100
        self.configs: dict[str, object] = {}
        self.config_ret = 100
        self.keepalive = asyncio.Event()

    async def __aenter__(self) -> FakeNvr:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_: object) -> None:
        self.server.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        replies = {
            1000: {"SessionID": "0x0000002A", "Ret": self.login_ret},
            1020: {"SystemInfo": {"SerialNo": "s1", "HardWare": "hw", "SoftWareVersion": "v"}},
            1048: {"ChannelTitle": ["Terraço"]},
            1430: {"Ret": self.talk_ret},
            1362: {"ChannelSystemFunction": {"PEAInHumanPed": [1]}},
        }
        try:
            while True:
                header = await reader.readexactly(20)
                message_id, size = protocol.decode_header(header)
                if message_id == 1432:
                    self.media.append((header[12], await reader.readexactly(size)))
                    continue
                self.received.append(
                    (message_id, protocol.decode_body(await reader.readexactly(size)))
                )
                if message_id == 1006:
                    self.keepalive.set()
                body = {"Ret": 100, **replies.get(message_id, {})}
                name = self.received[-1][1].get("Name")
                if message_id == 1042:
                    body |= {name: self.configs[name]} if name in self.configs else {"Ret": 607}
                elif message_id == 1040:
                    body["Ret"] = self.config_ret
                raw = json.dumps(body, ensure_ascii=False).encode("latin-1") + b"\n\x00"
                packet = (
                    protocol.HEADER.pack(255, 1, 0, 42, 0, 0, 0, message_id + 1, len(raw)) + raw
                )
                writer.write(packet[:7])  # fragmentado de propósito
                await writer.drain()
                writer.write(packet[7:])
                if message_id == 1500:
                    for item in self.alarms:
                        writer.write(protocol.encode(1504, 42, 0, item))
        except asyncio.IncompleteReadError, ConnectionResetError:
            pass
        finally:
            writer.close()

    async def open(self) -> DvripSession:
        return await DvripSession.open("127.0.0.1", self.port, "ha", "segredo")


def test_sofia_hash_known_vectors() -> None:
    assert protocol.sofia_hash("") == "tlJwpbo6"
    assert protocol.sofia_hash("tlJwpbo6") != "tlJwpbo6"


async def test_login_and_info_with_latin1_and_fragmentation() -> None:
    async with FakeNvr() as nvr:
        session = await nvr.open()
        info = await session.fetch_info()
        await session.close()
    assert info.serial == "s1"
    assert info.channels[0].name == "Terraço"
    assert info.channels[0].kinds == {DetectionKind.MOTION, DetectionKind.PERSON}
    assert nvr.received[0][1]["PassWord"] == protocol.sofia_hash("segredo")
    assert nvr.received[1][1]["SessionID"] == "0x0000002a"


@pytest.mark.parametrize(
    ("ret", "error", "is_auth"), [(205, DvripAuthError, True), (202, DvripError, False)]
)
async def test_login_refused(ret: int, error: type[Exception], is_auth: bool) -> None:
    async with FakeNvr(login_ret=ret) as nvr:
        with pytest.raises(error) as caught:
            await nvr.open()
    assert isinstance(caught.value, DvripAuthError) is is_auth


async def test_events_skip_malformed() -> None:
    alarms = (
        alarm("x", "VideoMotion", "Start"),
        alarm(4, "appEventHumanDetectAlarm", "Start"),
        alarm(4, "appEventHumanDetectAlarm", "Stop"),
    )
    async with FakeNvr(alarms=alarms) as nvr:
        session = await nvr.open()
        await session.subscribe()
        stream = session.events()
        events = [await anext(stream), await anext(stream)]
        await stream.aclose()
        await session.close()
    assert [(e.channel, e.kind, e.active) for e in events] == [
        (4, DetectionKind.PERSON, True),
        (4, DetectionKind.PERSON, False),
    ]


async def test_silence_is_a_lost_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "SILENCE_LIMIT_S", 0.05)
    async with FakeNvr() as nvr:
        session = await nvr.open()
        await session.subscribe()
        with pytest.raises(DvripError):
            await anext(session.events())
        await session.close()


async def test_keepalive_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "KEEPALIVE_S", 0.02)
    async with FakeNvr() as nvr:
        session = await nvr.open()
        await session.subscribe()
        waiting = asyncio.ensure_future(anext(session.events()))
        # Espera pela mensagem, e não por um tempo fixo, que falha em máquina ocupada.
        async with asyncio.timeout(30):
            await nvr.keepalive.wait()
        assert not waiting.done()
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        await session.close()


async def test_connection_refused() -> None:
    async with FakeNvr() as nvr:
        port = nvr.port
    with pytest.raises(DvripError):
        await DvripSession.open("127.0.0.1", port, "ha", "x")


def test_parsers_tolerate_garbage() -> None:
    assert parse_channels(None, None) == ()
    assert parse_event({}) is None
    assert parse_event(alarm(0, "VideoMotion", "Pulse")) is None
    assert parse_event(alarm(0, "Novo", "Start")).kind is None
    with pytest.raises(DvripError):
        protocol.decode_body(b"nada")
