"""Fixtures compartilhadas."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xm_nvr.const import DOMAIN
from custom_components.xm_nvr.dvrip import DetectionEvent, DvripError, NvrInfo
from custom_components.xm_nvr.dvrip.models import EVENT_KINDS, parse_channels

DATA = {"host": "192.0.2.10", "port": 34567, "username": "ha", "password": "segredo"}
INFO = NvrInfo(
    serial="abc123",
    model="NBD80N32RA-KL",
    firmware="V4.03",
    channels=parse_channels(
        ["Recepcao", "Cozinha"],
        {"HumanPedDetection": [1, 0], "SupportFaceDetectV2": [1, 0], "CarShapeDetection": [0, 0]}
        | {"SupportIPCTalk": [1, 0]},
    ),
)


class FakeSession:
    """Sessão em memória: enfileire eventos com ``push`` ou derrube com ``drop``."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[DetectionEvent | None] = asyncio.Queue()
        self.fetch_info = AsyncMock(return_value=INFO)
        self.subscribe = AsyncMock()
        self.close = AsyncMock()
        self.get_config = AsyncMock(return_value=None)
        self.set_config = AsyncMock()

    def push(self, channel: int, name: str, active: bool) -> None:
        self.queue.put_nowait(DetectionEvent(channel, name, active, EVENT_KINDS.get(name)))

    def drop(self) -> None:
        self.queue.put_nowait(None)

    async def events(self):
        while (event := await self.queue.get()) is not None:
            yield event
        raise DvripError("queda")


@pytest.fixture(autouse=True, scope="session")
def mock_bluetooth_adapters() -> None:
    """Anula o patch do pacote de testes, incompatível com habluetooth>=10."""


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Habilita custom_components nos testes."""


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def open_mock(session: FakeSession) -> Iterator[AsyncMock]:
    """Substitui a abertura de sessão em todos os módulos que a usam."""
    with patch(
        "custom_components.xm_nvr.hub.DvripSession.open", AsyncMock(return_value=session)
    ) as mock:
        yield mock


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, title="NVR", unique_id=INFO.serial, data=DATA)
