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
    ("heard", "chimes", "command", "answer"),
    [
        (["Javes, acenda a luz da recepção."], [False], "acenda a luz da recepção.", "Feito"),
        (["Oi, JARVIS! Quanto está quente?"], [False], "Quanto está quente?", "Feito"),
        (["Já, apague a luz."], [False], "apague a luz.", "Feito"),
        (["Já vi, desliga a luz."], [False], "desliga a luz.", "Feito"),
        (["Já, Jarvis, apague a luz."], [False], "apague a luz.", "Feito"),
        (["Jazz! Desliga a luz."], [False], "Desliga a luz.", "Feito"),
        (["Jabs, desliga a luz."], [False], "desliga a luz.", "Feito"),
        (["Jacques, desliga a luz."], [False], "desliga a luz.", "Feito"),
        (["Jardim, que horas são?"], [False], "que horas são?", "Feito"),
        # Só o nome: toca o sinal e o comando dispensa repetir o nome.
        (["Jarvis.", "Apague a luz."], [False, True], "Apague a luz.", "Feito"),
        (["Jarvis.", "Jarvis, apague a luz."], [False, True], "apague a luz.", "Feito"),
        (["Jarvis.", ""], [False, True], None, None),
        # Conversa e silêncio não gastam a vez de quem chama depois, nem tocam nada.
        (
            ["", "Eu já apaguei a luz.", "Jarvis, apague a luz."],
            [False] * 3,
            "apague a luz.",
            "Feito",
        ),
        (
            ["Bom dia.", "", "Jarvis.", "Apague a luz."],
            [False] * 3 + [True],
            "Apague a luz.",
            "Feito",
        ),
        (["Acenda a luz.", "Já vi a luz acesa.", "Janela aberta."], [False] * 3, None, None),
        (["Jarvis, abra o portão."], [False], None, REFUSED),
        (["Jarvis, acenda a luz e abra o portão."], [False], None, REFUSED),
        (["Jarvis, destranque a fechadura."], [False], None, REFUSED),
        (["Java, toque uma música."], [False], None, "Não entendi. Ouvi: toque uma música."),
    ],
)
async def test_command(
    hass: HomeAssistant,
    heard: list[str],
    chimes: list[bool],
    command: str | None,
    answer: str | None,
) -> None:
    source = Path(__file__).parents[1] / "blueprints/automation/xm_nvr/comando_por_voz.yaml"
    target = Path(hass.config.path("blueprints/automation/xm_nvr_test/voz.yaml"))
    await hass.async_add_executor_job(lambda: target.parent.mkdir(parents=True, exist_ok=True))
    await hass.async_add_executor_job(shutil.copy, source, target)
    commands: list[str] = []
    played: list[bool] = []

    async def listen(call: ServiceCall) -> dict:
        assert call.data["entity_id"] == [SPEAKER]
        played.append(call.data["chime"])
        return {SPEAKER: {"text": heard[len(played) - 1]}}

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
    assert not played and not spoken and not commands

    hass.bus.async_fire("ha_vision_attention", {"camera": "lab"})
    await hass.async_block_till_done()
    assert played == chimes
    assert commands == ([command] if command else [])
    assert [call.data["message"] for call in spoken] == ([answer] if answer else [])
