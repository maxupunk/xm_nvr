"""Volume do alto-falante guardado na própria câmera (``fVideo.Volume``)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Self

from .client import DvripSession


@dataclass(frozen=True, slots=True)
class CameraVolume:
    """Configuração lida do NVR; ``raw`` preserva o formato original para gravar de volta."""

    channel: int
    raw: Any

    @property
    def level(self) -> int:
        """Volume de 0 a 100."""
        return int(_settings(self.raw)["LeftVolume"])

    def with_level(self, level: int) -> Self:
        """Cópia com outro volume."""
        changed = {**_settings(self.raw), "LeftVolume": level, "RightVolume": level}
        raw = [changed, *self.raw[1:]] if isinstance(self.raw, list) else changed
        return type(self)(self.channel, raw)

    @classmethod
    async def read(cls, session: DvripSession, channel: int) -> Self | None:
        """Lê o volume; None se a câmera não o informa."""
        raw = await session.get_config(_name(channel))
        return cls(channel, raw) if isinstance(_settings(raw).get("LeftVolume"), int) else None

    async def write(self, session: DvripSession) -> None:
        """Grava o volume na câmera."""
        await session.set_config(_name(self.channel), self.raw)


def _name(channel: int) -> str:
    return f"fVideo.Volume.[{channel}]"


def _settings(raw: Any) -> dict[str, Any]:
    if isinstance(raw, list) and raw:
        raw = raw[0]
    return raw if isinstance(raw, dict) else {}
