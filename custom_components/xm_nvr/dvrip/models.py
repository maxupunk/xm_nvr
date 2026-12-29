"""Modelos de domínio extraídos das respostas do NVR."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class DetectionKind(StrEnum):
    """Tipos de detecção nativa expostos pelo NVR e pelas câmeras."""

    MOTION = "motion"
    PERSON = "person"
    FACE = "face"
    VEHICLE = "vehicle"


# Nomes de evento do protocolo. "VideoMotion" e "appEventHumanDetectAlarm" foram observados
# no NVR; os de rosto e veículo vêm do app oficial e ainda não foram vistos ao vivo.
EVENT_KINDS: dict[str, DetectionKind] = {
    "VideoMotion": DetectionKind.MOTION,
    "appEventHumanDetectAlarm": DetectionKind.PERSON,
    "HumanDetect": DetectionKind.PERSON,
    "FaceDetect": DetectionKind.FACE,
    "FaceDetection": DetectionKind.FACE,
    "CarShapeDetect": DetectionKind.VEHICLE,
    "CarShapeDetection": DetectionKind.VEHICLE,
}

# Capacidades por canal em ChannelSystemFunction; basta uma ativa para o tipo existir.
CAPABILITY_FLAGS: dict[DetectionKind, tuple[str, ...]] = {
    DetectionKind.PERSON: ("HumanPedDetection", "PEAInHumanPed", "SupportPeaInHumanPed"),
    DetectionKind.FACE: ("SupportFaceDetectV2",),
    DetectionKind.VEHICLE: ("CarShapeDetection",),
}


TALK_FLAG = "SupportIPCTalk"


@dataclass(frozen=True, slots=True)
class Channel:
    """Canal de vídeo do NVR (``index`` começa em 0, ``number`` em 1)."""

    index: int
    name: str
    kinds: frozenset[DetectionKind]
    can_talk: bool = False

    @property
    def number(self) -> int:
        """Número do canal como aparece no NVR e na URL RTSP."""
        return self.index + 1


@dataclass(frozen=True, slots=True)
class NvrInfo:
    """Identificação e canais do NVR."""

    serial: str
    model: str
    firmware: str
    channels: tuple[Channel, ...]


@dataclass(frozen=True, slots=True)
class DetectionEvent:
    """Início ou fim de uma detecção em um canal. ``kind`` é None se desconhecida."""

    channel: int
    name: str
    active: bool
    kind: DetectionKind | None


def parse_channels(titles: Any, functions: Any) -> tuple[Channel, ...]:
    """Combina os nomes dos canais com as capacidades de cada um."""
    titles = titles if isinstance(titles, list) else []
    functions = functions if isinstance(functions, dict) else {}

    def supports(index: int, flags: tuple[str, ...]) -> bool:
        for flag in flags:
            values = functions.get(flag)
            if isinstance(values, list) and index < len(values) and values[index]:
                return True
        return False

    return tuple(
        Channel(
            index=index,
            name=str(title).strip() or f"Canal {index + 1}",
            kinds=frozenset(
                {DetectionKind.MOTION}
                | {kind for kind, flags in CAPABILITY_FLAGS.items() if supports(index, flags)}
            ),
            can_talk=supports(index, (TALK_FLAG,)),
        )
        for index, title in enumerate(titles)
    )


def parse_event(body: dict[str, Any]) -> DetectionEvent | None:
    """Converte um push ``AlarmInfo``; devolve None se estiver malformado."""
    info = body.get("AlarmInfo")
    if not isinstance(info, dict):
        return None
    channel, name, status = info.get("Channel"), info.get("Event"), info.get("Status")
    if not isinstance(channel, int) or not isinstance(name, str):
        return None
    if status not in ("Start", "Stop"):
        return None
    return DetectionEvent(channel, name, status == "Start", EVENT_KINDS.get(name))
