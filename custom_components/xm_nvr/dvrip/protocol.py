"""Codificação de pacotes DVRIP: cabeçalho little-endian de 20 bytes + corpo JSON."""

from __future__ import annotations

import hashlib
import json
import string
import struct
from typing import Any

from .errors import DvripError

HEADER = struct.Struct("<BBHIIBBHI")
MAGIC = 0xFF
MAX_BODY = 16 * 1024 * 1024
_ALPHABET = string.digits + string.ascii_uppercase + string.ascii_lowercase


def sofia_hash(password: str) -> str:
    """Hash de 8 caracteres exigido pelo login DVRIP (MD5 reduzido a base 62)."""
    digest = hashlib.md5(password.encode(), usedforsecurity=False).digest()
    return "".join(_ALPHABET[(digest[i] + digest[i + 1]) % 62] for i in range(0, 16, 2))


def encode(message_id: int, session_id: int, sequence: int, body: dict[str, Any]) -> bytes:
    """Monta um pacote completo a partir de um corpo JSON."""
    payload = json.dumps(body).encode() + b"\n\x00"
    header = HEADER.pack(MAGIC, 0, 0, session_id, sequence, 0, 0, message_id, len(payload))
    return header + payload


def encode_media(message_id: int, session_id: int, channel: int, payload: bytes) -> bytes:
    """Monta um pacote binário de mídia; o canal ocupa o byte 12 do cabeçalho."""
    header = HEADER.pack(MAGIC, 1, 0, session_id, 0, channel, 0, message_id, len(payload))
    return header + payload


def decode_header(raw: bytes) -> tuple[int, int]:
    """Valida o cabeçalho e devolve ``(message_id, tamanho_do_corpo)``."""
    fields = HEADER.unpack(raw)
    if fields[0] != MAGIC or fields[8] > MAX_BODY:
        raise DvripError("Cabeçalho DVRIP inválido")
    return fields[7], fields[8]


def decode_body(raw: bytes) -> dict[str, Any]:
    """Decodifica o corpo JSON; firmwares antigos enviam acentos em Latin-1."""
    raw = raw.rstrip(b"\n\x00")
    try:
        text = raw.decode()
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    try:
        body = json.loads(text)
    except ValueError as err:
        raise DvripError("Resposta do NVR não é JSON válido") from err
    if not isinstance(body, dict):
        raise DvripError("Resposta do NVR em formato inesperado")
    return body
