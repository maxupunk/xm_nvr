"""Blueprint de luz por presença, com relógio simulado."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import shutil

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

LIGHTS = ["input_boolean.luz_a", "input_boolean.luz_b"]
NIGHT = [{"condition": "state", "entity_id": "sun.sun", "state": "below_horizon"}]


class Room:
    """Ambiente com duas luzes controladas pelo blueprint."""

    def __init__(self, hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
        self.hass, self.freezer = hass, freezer

    async def start(self, **inputs: object) -> None:
        source = Path(__file__).parents[1] / "blueprints/automation/xm_nvr/luz_por_presenca.yaml"
        target = Path(self.hass.config.path("blueprints/automation/xm_nvr_test/luz.yaml"))
        await self.hass.async_add_executor_job(
            lambda: target.parent.mkdir(parents=True, exist_ok=True)
        )
        await self.hass.async_add_executor_job(shutil.copy, source, target)
        assert await async_setup_component(self.hass, "homeassistant", {})
        self.hass.states.async_set("sun.sun", "above_horizon")
        await self.presence("off")
        assert await async_setup_component(
            self.hass, "input_boolean", {"input_boolean": {"luz_a": {}, "luz_b": {}}}
        )
        config = {"presenca": "binary_sensor.p", "luzes": LIGHTS, "espera": 10, **inputs}
        blueprint = {"path": "xm_nvr_test/luz.yaml", "input": config}
        assert await async_setup_component(
            self.hass, "automation", {"automation": {"use_blueprint": blueprint}}
        )
        await self.wait(1)

    async def presence(self, state: str) -> None:
        self.hass.states.async_set("binary_sensor.p", state)
        await self.hass.async_block_till_done()

    async def switch(self, service: str) -> None:
        await self.hass.services.async_call(
            "input_boolean", service, {"entity_id": LIGHTS}, blocking=True
        )
        await self.hass.async_block_till_done()

    async def wait(self, minutes: float) -> None:
        for _ in range(int(minutes * 6)):
            self.freezer.tick(timedelta(seconds=10))
            async_fire_time_changed(self.hass)
            await self.hass.async_block_till_done()

    @property
    def lit(self) -> bool:
        states = {self.hass.states.get(light).state for light in LIGHTS}
        assert len(states) == 1
        return states == {"on"}


@pytest.fixture
def expected_lingering_timers() -> bool:
    return True


@pytest.fixture
def room(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Room:
    return Room(hass, freezer)


async def test_on_and_off(room: Room) -> None:
    await room.start()
    await room.presence("on")
    assert room.lit
    await room.presence("off")
    await room.wait(9)
    await room.presence("on")
    await room.presence("off")
    await room.wait(9)
    assert room.lit
    await room.wait(1.5)
    assert not room.lit


async def test_manual_only_still_turns_off(room: Room) -> None:
    await room.start(acender=False)
    await room.presence("on")
    assert not room.lit
    await room.presence("off")
    await room.wait(30)
    await room.switch("turn_on")
    await room.wait(9)
    assert room.lit
    await room.wait(1.5)
    assert not room.lit


async def test_condition_and_manual_off_is_respected(room: Room) -> None:
    await room.start(condicoes_acender=NIGHT)
    await room.presence("on")
    assert not room.lit
    await room.presence("off")
    room.hass.states.async_set("sun.sun", "below_horizon")
    await room.presence("on")
    assert room.lit
    await room.switch("turn_off")
    await room.presence("off")
    await room.presence("on")
    assert not room.lit


async def test_sensor_back_from_unavailable_turns_off(room: Room) -> None:
    await room.start()
    await room.presence("on")
    await room.presence("unavailable")
    await room.wait(20)
    assert room.lit
    await room.presence("off")
    await room.wait(10.5)
    assert not room.lit
