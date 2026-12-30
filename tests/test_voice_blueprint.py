"""Blueprint de comando de voz: nome para chamar e assuntos permitidos."""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

SPEAKER = "media_player.lab"
MISTAKE = "Certo, anotado."
REFUSED = "Esse comando não está liberado por voz."


async def _run(hass: HomeAssistant, heard: list[str], **inputs: Any) -> tuple[list[str], list[str]]:
    """Simula um olhar em que a câmera ouve ``heard``; devolve os comandos e as respostas."""
    source = Path(__file__).parents[1] / "blueprints/automation/xm_nvr/comando_por_voz.yaml"
    target = Path(hass.config.path("blueprints/automation/xm_nvr_test/voz.yaml"))
    await hass.async_add_executor_job(lambda: target.parent.mkdir(parents=True, exist_ok=True))
    await hass.async_add_executor_job(shutil.copy, source, target)
    commands: list[str] = []
    listened: list[str] = []

    async def listen(call: ServiceCall) -> dict:
        assert call.data["entity_id"] == [SPEAKER]
        assert call.data.get("chime", True)
        listened.append(heard[len(listened)])
        return {SPEAKER: {"text": listened[-1]}}

    async def process(call: ServiceCall) -> dict:
        assert call.data["language"] == "pt-BR"
        commands.append(call.data["text"])
        return {"response": {"speech": {"plain": {"speech": "Feito"}}}}

    hass.services.async_register(
        "xm_nvr", "listen", listen, supports_response=SupportsResponse.ONLY
    )
    labels = async_mock_service(hass, "ha_vision", "label_gaze")
    hass.services.async_register(
        "conversation", "process", process, supports_response=SupportsResponse.OPTIONAL
    )
    spoken = async_mock_service(hass, "tts", "speak")
    inputs |= {"camera": "lab", "alto_falante": SPEAKER, "transcricao": "stt.x", "voz": "tts.x"}
    blueprint = {"path": "xm_nvr_test/voz.yaml", "input": inputs}
    assert await async_setup_component(
        hass, "automation", {"automation": {"use_blueprint": blueprint}}
    )
    await hass.async_block_till_done()

    hass.bus.async_fire("ha_vision_attention", {"camera": "outra"})
    await hass.async_block_till_done()
    assert not listened and not spoken and not commands

    hass.bus.async_fire("ha_vision_attention", {"camera": "lab", "timestamp": 5.25})
    await hass.async_block_till_done()
    assert listened == heard
    answers = [call.data["message"] for call in spoken]
    # Quem recebeu resposta confirmou ou desmentiu o olhar; sem resposta, nada é registrado.
    label = {"camera": "lab", "timestamp": 5.25, "intended": answers != [MISTAKE]}
    assert [call.data for call in labels] == ([label] if answers else [])
    return commands, answers


@pytest.mark.parametrize(
    ("heard", "command", "answer"),
    [
        (["Master, acenda a luz da recepção."], "acenda a luz da recepção.", "Feito"),
        (["Oi, MASTER! Quanto está quente?"], "Quanto está quente?", "Feito"),
        (["Marker, apague a luz."], "apague a luz.", "Feito"),
        (["Marthe, que horas são?"], "que horas são?", "Feito"),
        # Depois do sinal, um comando claro dispensa o nome.
        (["Desliga a luz da recepção."], "Desliga a luz da recepção.", "Feito"),
        (["Que horas são?"], "Que horas são?", "Feito"),
        # Só o nome, ou uma frase não entendida: toca o sinal e ouve mais uma vez.
        (["Master.", "Apague a luz."], "Apague a luz.", "Feito"),
        (["A matter.", "Master, apague a luz."], "apague a luz.", "Feito"),
        (["Dance at song.", "Liga a luz."], "Liga a luz.", "Feito"),
        (["Master.", ""], None, None),
        # O sinal tocou por engano.
        (["Não estou falando com você."], None, MISTAKE),
        (["Eu não tava falando com você, Master, liga a luz."], None, MISTAKE),
        (["Tem gabinete aí?", "Não era com você."], None, MISTAKE),
        # Silêncio e conversa terminam sem resposta.
        ([""], None, None),
        (["Eu já apaguei a luz.", "Apagaram a luz ontem."], None, None),
        (["Liga para o cliente.", "Qual luz ele comprou?"], None, None),
        (["Master, abra o portão."], None, REFUSED),
        (["Acenda a luz e abra o portão."], None, REFUSED),
        (["Master, destranque a fechadura."], None, REFUSED),
        (["Master, toque uma música."], None, "Não entendi. Ouvi: toque uma música."),
    ],
)
async def test_command(
    hass: HomeAssistant, heard: list[str], command: str | None, answer: str | None
) -> None:
    commands, answers = await _run(hass, heard)
    assert commands == ([command] if command else [])
    assert answers == ([answer] if answer else [])


async def test_name_can_be_required(hass: HomeAssistant) -> None:
    """Sem comandos diretos, só vale o que vier depois do nome."""
    commands, _ = await _run(hass, ["Liga a luz.", "Master, liga a luz."], diretos=[])
    assert commands == ["liga a luz."]
