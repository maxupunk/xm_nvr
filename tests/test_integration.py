"""Ciclo de vida, entidades, fluxos e blueprint."""

from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.xm_nvr.const import DOMAIN
from custom_components.xm_nvr.diagnostics import async_get_config_entry_diagnostics
from custom_components.xm_nvr.dvrip import DvripAuthError, DvripError

from .conftest import DATA, INFO, FakeSession


def entity_id(hass: HomeAssistant, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id("binary_sensor", DOMAIN, f"{INFO.serial}_{key}")
    assert found is not None, key
    return found


def state(hass: HomeAssistant, key: str) -> str:
    return hass.states.get(entity_id(hass, key)).state


async def settle(hass: HomeAssistant) -> None:
    for _ in range(5):
        await asyncio.sleep(0)
    await hass.async_block_till_done()


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)


async def test_entities_follow_events_and_unload(
    hass: HomeAssistant, entry: MockConfigEntry, session: FakeSession, open_mock: AsyncMock
) -> None:
    await setup(hass, entry)
    assert state(hass, "connection") == "on"
    keys = {
        e.unique_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert keys == {
        f"{INFO.serial}_{k}"
        for k in ("connection", "ch1_motion", "ch1_person", "ch1_face", "ch1_speaker", "ch2_motion")
    }
    devices = {
        next(iter(device.identifiers))[1]: device
        for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    }
    assert devices[f"{INFO.serial}_ch1"].via_device_id == devices[INFO.serial].id

    session.push(0, "appEventHumanDetectAlarm", True)
    session.push(1, "Novidade", True)
    await settle(hass)
    assert state(hass, "ch1_person") == "on"
    assert state(hass, "ch1_motion") == state(hass, "ch2_motion") == "off"
    session.push(0, "appEventHumanDetectAlarm", False)
    await settle(hass)
    assert state(hass, "ch1_person") == "off"

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["unknown_events"] == {"Novidade": 1}
    assert DATA["password"] not in str(diagnostics) and INFO.serial not in str(diagnostics)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    session.close.assert_awaited()


async def test_reconnect_clears_stuck_detection(
    hass: HomeAssistant, entry: MockConfigEntry, session: FakeSession, open_mock: AsyncMock
) -> None:
    network_back = asyncio.Event()

    async def reconnect(*_: object) -> FakeSession:
        await network_back.wait()
        return session

    with patch("custom_components.xm_nvr.hub.RECONNECT_MIN_S", 0):
        await setup(hass, entry)
        open_mock.reset_mock()
        open_mock.side_effect = reconnect
        session.push(0, "VideoMotion", True)
        await settle(hass)
        assert state(hass, "ch1_motion") == "on"
        session.drop()
        await settle(hass)
        assert state(hass, "ch1_motion") == "unavailable"
        network_back.set()
        await settle(hass)
    assert state(hass, "ch1_motion") == "off"
    open_mock.assert_awaited_once()


async def test_auth_failure_while_running_stops_and_asks_reauth(
    hass: HomeAssistant, entry: MockConfigEntry, session: FakeSession, open_mock: AsyncMock
) -> None:
    with patch("custom_components.xm_nvr.hub.RECONNECT_MIN_S", 0):
        await setup(hass, entry)
        open_mock.reset_mock()
        open_mock.side_effect = DvripAuthError("205")
        session.drop()
        await settle(hass)
    open_mock.assert_awaited_once()
    assert [f["context"]["source"] for f in hass.config_entries.flow.async_progress()] == [
        SOURCE_REAUTH
    ]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (DvripAuthError("205"), ConfigEntryState.SETUP_ERROR),
        (DvripError("fora"), ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_setup_failures(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    open_mock: AsyncMock,
    error: Exception,
    expected: ConfigEntryState,
) -> None:
    open_mock.side_effect = error
    await setup(hass, entry)
    assert entry.state is expected


async def test_user_flow_recovers_from_errors(hass: HomeAssistant, open_mock: AsyncMock) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    good = open_mock.return_value
    for error, code in ((DvripAuthError("x"), "invalid_auth"), (DvripError("x"), "cannot_connect")):
        open_mock.side_effect = error
        result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
        assert result["errors"] == {"base": code}
    open_mock.side_effect, open_mock.return_value = None, good
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    await settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == INFO.serial


async def test_reconfigure_rejects_other_nvr_and_updates_same(
    hass: HomeAssistant, entry: MockConfigEntry, session: FakeSession, open_mock: AsyncMock
) -> None:
    await setup(hass, entry)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**DATA, "host": "192.0.2.11"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == "192.0.2.11"
    await settle(hass)

    hass.config_entries.async_update_entry(entry, unique_id="outro")
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["reason"] == "wrong_device"


@pytest.mark.parametrize(
    ("results", "service", "message"),
    [
        (
            [
                {"known": False, "person": None, "confidence": 0.9},
                {"known": True, "person": "Ana", "confidence": 0.72},
            ],
            "conhecida",
            "Ana 72",
        ),
        ([{"known": False, "person": None, "confidence": 0.2}], "desconhecida", "None 0"),
        ([], "sem_rosto", "None 0"),
    ],
)
async def test_blueprint_routes_identity(
    hass: HomeAssistant, results: list[dict], service: str, message: str
) -> None:
    source = Path(__file__).parents[1] / "blueprints/automation/xm_nvr/identificar_pessoa.yaml"
    target = Path(hass.config.path("blueprints/automation/xm_nvr_test/identificar_pessoa.yaml"))
    await hass.async_add_executor_job(lambda: target.parent.mkdir(parents=True, exist_ok=True))
    await hass.async_add_executor_job(shutil.copy, source, target)
    identify: list[ServiceCall] = []

    async def handle(call: ServiceCall) -> dict:
        identify.append(call)
        return {"results": results}

    hass.services.async_register(
        "ha_vision", "identify", handle, supports_response=SupportsResponse.ONLY
    )
    kinds = ("conhecida", "desconhecida", "sem_rosto")
    calls = {kind: async_mock_service(hass, "test", kind) for kind in kinds}
    hass.states.async_set("binary_sensor.pessoa", "off")
    actions = {
        f"acoes_{kind}": [
            {"action": f"test.{kind}", "data": {"m": "{{ pessoa }} {{ confianca | int }}"}}
        ]
        for kind in kinds
    }
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {
                    "path": "xm_nvr_test/identificar_pessoa.yaml",
                    "input": {
                        "detector": "binary_sensor.pessoa",
                        "camera": "button.recepcao",
                        "intervalo": 0,
                        **actions,
                    },
                }
            }
        },
    )
    await hass.async_block_till_done()
    hass.states.async_set("binary_sensor.pessoa", "on")
    await hass.async_block_till_done()
    assert identify[0].data == {"duration_s": 5, "entity_id": ["button.recepcao"]}
    assert {kind: len(items) for kind, items in calls.items()} == {
        kind: int(kind == service) for kind in kinds
    }
    assert calls[service][0].data["m"] == message
