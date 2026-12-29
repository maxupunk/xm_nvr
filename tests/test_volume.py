"""Volume gravado nas câmeras: protocolo e entidade."""

from __future__ import annotations

from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xm_nvr.const import DOMAIN
from custom_components.xm_nvr.dvrip import CameraVolume, DvripError, DvripPermissionError

from .conftest import INFO, FakeSession
from .test_dvrip import FakeNvr
from .test_integration import setup

NAME = "fVideo.Volume.[0]"
SETTINGS = {"AudioMode": "Single", "LeftVolume": 60, "RightVolume": 60}
LOUDER = {"AudioMode": "Single", "LeftVolume": 90, "RightVolume": 90}


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize(("raw", "written"), [(SETTINGS, LOUDER), ([SETTINGS], [LOUDER])])
async def test_volume_protocol(raw: object, written: object) -> None:
    async with FakeNvr() as nvr:
        nvr.configs[NAME] = raw
        session = await nvr.open()
        assert await CameraVolume.read(session, 1) is None
        volume = await CameraVolume.read(session, 0)
        assert volume.level == 60
        await volume.with_level(90).write(session)
        assert nvr.received[-1] == (1040, {"Name": NAME, "SessionID": "0x0000002a", NAME: written})
        for ret, error in ((107, DvripPermissionError), (603, DvripError)):
            nvr.config_ret = ret
            with pytest.raises(error):
                await volume.write(session)
        await session.close()


def number_id(hass: HomeAssistant) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "number", DOMAIN, f"{INFO.serial}_ch1_camera_volume"
    )


async def test_volume_entity(
    hass: HomeAssistant, entry: MockConfigEntry, session: FakeSession, open_mock: AsyncMock
) -> None:
    session.get_config.return_value = [SETTINGS]
    await setup(hass, entry)
    entity_id = number_id(hass)
    assert hass.states.get(entity_id).state == "60"
    session.get_config.assert_awaited_once_with(NAME)

    data = {"entity_id": entity_id, "value": 90}
    await hass.services.async_call("number", "set_value", data, blocking=True)
    session.set_config.assert_awaited_once_with(NAME, [LOUDER])
    assert hass.states.get(entity_id).state == "90"

    session.set_config.side_effect = DvripError("ocupado")
    with pytest.raises(HomeAssistantError, match="ocupado"):
        await hass.services.async_call("number", "set_value", {**data, "value": 10}, blocking=True)
    assert hass.states.get(entity_id).state == "90"


@pytest.mark.parametrize("error", [None, DvripError("sem resposta")])
async def test_volume_is_optional(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    session: FakeSession,
    open_mock: AsyncMock,
    error: Exception | None,
) -> None:
    session.get_config.side_effect = error
    await setup(hass, entry)
    assert number_id(hass) is None
    assert entry.runtime_data.connected
