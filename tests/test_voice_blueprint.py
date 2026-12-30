"""Blueprint de comando de voz: nome para chamar e assuntos permitidos."""

from __future__ import annotations

from pathlib import Path
import shutil

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

SPEAKER = "media_player.lab"
REFUSED = "Esse comando não está liberado por voz."


@pytest.mark.parametrize(
    ("heard", "command", "answer"),
    [
        ("Javes, acenda a luz da recepção.", "acenda a luz da recepção.", "Feito"),
        ("Oi, JARVIS! Quanto está a temperatura?", "Quanto está a temperatura?", "Feito"),
        ("Acenda a luz da recepção.", None, None),
        ("Já, apague a luz do laboratório.", "apague a luz do laboratório.", "Feito"),
        ("Já, Jarvis, apague a luz.", "apague a luz.", "Feito"),
        ("Jazz! Desliga a luz da recepção.", "Desliga a luz da recepção.", "Feito"),
        ("Jabs, desliga a luz.", "desliga a luz.", "Feito"),
        ("Já vi desliga a luz.", "desliga a luz.", "Feito"),
        ("Jardim, que horas são?", "que horas são?", "Feito"),
        ("Janela aberta apaga a luz", None, None),
        ("Eu já apaguei a luz.", None, None),
        ("Jarvis.", None, None),
        ("", None, None),
        ("Jarvis, abra o portão.", None, REFUSED),
        ("Jarvis, acenda a luz e abra o portão.", None, REFUSED),
        ("Jarvis, destranque a fechadura e apague a luz", None, REFUSED),
        ("Java, toque uma música.", None, "Não entendi. Ouvi: toque uma música."),
    ],
)
async def test_command(
    hass: HomeAssistant, heard: str, command: str | None, answer: str | None
) -> None:
    source = Path(__file__).parents[1] / "blueprints/automation/xm_nvr/comando_por_voz.yaml"
    target = Path(hass.config.path("blueprints/automation/xm_nvr_test/voz.yaml"))
    await hass.async_add_executor_job(lambda: target.parent.mkdir(parents=True, exist_ok=True))
    await hass.async_add_executor_job(shutil.copy, source, target)
    commands: list[str] = []

    async def listen(call: ServiceCall) -> dict:
        assert call.data["entity_id"] == [SPEAKER]
        return {SPEAKER: {"text": heard}}

    async def process(call: ServiceCall) -> dict:
        assert call.data["language"] == "pt-BR"
        commands.append(call.data["text"])
        return {"response": {"speech": {"plain": {"speech": "Feito"}}}}

    hass.services.async_register(
        "xm_nvr", "listen", listen, supports_response=SupportsResponse.ONLY
    )
    hass.services.async_register(
        "conversation", "process", process, supports_response=SupportsResponse.OPTIONAL
    )
    spoken = async_mock_service(hass, "tts", "speak")
    inputs = {"camera": "lab", "alto_falante": SPEAKER, "transcricao": "stt.x", "voz": "tts.x"}
    blueprint = {"path": "xm_nvr_test/voz.yaml", "input": inputs}
    assert await async_setup_component(
        hass, "automation", {"automation": {"use_blueprint": blueprint}}
    )
    await hass.async_block_till_done()

    hass.bus.async_fire("ha_vision_attention", {"camera": "outra"})
    await hass.async_block_till_done()
    assert not spoken and not commands

    hass.bus.async_fire("ha_vision_attention", {"camera": "lab"})
    await hass.async_block_till_done()
    assert commands == ([command] if command else [])
    assert [call.data["message"] for call in spoken] == ([answer] if answer else [])
