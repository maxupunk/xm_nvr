"""Cliente DVRIP (Xiongmai/XMEye) assíncrono, sem dependência do Home Assistant."""

from .client import DvripSession
from .errors import DvripAuthError, DvripError, DvripPermissionError
from .models import Channel, DetectionEvent, DetectionKind, NvrInfo
from .talk import ALL_CHANNELS, FRAME_BYTES, SAMPLE_RATE, TalkSession
from .volume import CameraVolume

__all__ = [
    "ALL_CHANNELS",
    "FRAME_BYTES",
    "SAMPLE_RATE",
    "CameraVolume",
    "Channel",
    "DetectionEvent",
    "DetectionKind",
    "DvripAuthError",
    "DvripError",
    "DvripPermissionError",
    "DvripSession",
    "NvrInfo",
    "TalkSession",
]
