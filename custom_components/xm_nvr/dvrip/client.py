"""Sessão DVRIP: login, consultas e assinatura de alarmes em um único socket TCP."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any, Self

from . import protocol
from .errors import DvripAuthError, DvripError, DvripPermissionError
from .models import DetectionEvent, NvrInfo, parse_channels, parse_event

MSG_LOGIN = 1000
MSG_KEEPALIVE = 1006
MSG_SYSTEM_INFO = 1020
MSG_CONFIG_SET = 1040
MSG_CONFIG_GET = 1042
MSG_CHANNEL_TITLE = 1048
MSG_CHANNEL_FUNCTION = 1362
MSG_ALARM_SUBSCRIBE = 1500
MSG_ALARM_PUSH = 1504

RET_OK = 100
RET_NO_PERMISSION = 107
RET_SESSION_LIMIT = 202
TIMEOUT_S = 10.0
KEEPALIVE_S = 10.0
SILENCE_LIMIT_S = 3 * KEEPALIVE_S


class DvripSession:
    """Conexão autenticada com o NVR. Use ``DvripSession.open`` e sempre ``close``."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._session_id = 0
        self._sequence = 0

    @classmethod
    async def open(cls, host: str, port: int, username: str, password: str) -> Self:
        """Conecta e autentica."""
        session = await cls._connect(host, port)
        try:
            await session._login(username, password)
        except BaseException:
            await session.close()
            raise
        return session

    async def open_sibling(self, host: str, port: int) -> Self:
        """Abre um segundo socket na mesma sessão, para mídia."""
        session = await self._connect(host, port)
        session._session_id = self._session_id
        return session

    @classmethod
    async def _connect(cls, host: str, port: int) -> Self:
        try:
            async with asyncio.timeout(TIMEOUT_S):
                return cls(*await asyncio.open_connection(host, port))
        except (OSError, TimeoutError) as err:
            raise DvripError(f"Sem conexão com {host}:{port}") from err

    async def close(self) -> None:
        """Fecha o socket; seguro para chamar mais de uma vez."""
        self._writer.close()
        with suppress(OSError, TimeoutError):
            async with asyncio.timeout(2):
                await self._writer.wait_closed()

    async def fetch_info(self) -> NvrInfo:
        """Lê identificação, nomes dos canais e capacidades de detecção."""
        system = (await self._query(MSG_SYSTEM_INFO, "SystemInfo")).get("SystemInfo")
        titles = await self._query(MSG_CHANNEL_TITLE, "ChannelTitle")
        functions = await self._query(MSG_CHANNEL_FUNCTION, "ChannelSystemFunction")
        if not isinstance(system, dict) or not system.get("SerialNo"):
            raise DvripError("NVR não informou o número de série")
        return NvrInfo(
            serial=str(system["SerialNo"]),
            model=str(system.get("HardWare", "NVR")),
            firmware=str(system.get("SoftWareVersion", "")),
            channels=parse_channels(
                titles.get("ChannelTitle"), functions.get("ChannelSystemFunction")
            ),
        )

    async def get_config(self, name: str) -> Any | None:
        """Lê uma configuração; None se o NVR não a oferece."""
        body = await self._request(MSG_CONFIG_GET, self._named(name))
        return body.get(name) if body.get("Ret") == RET_OK else None

    async def set_config(self, name: str, value: Any) -> None:
        """Grava uma configuração."""
        ret = (await self.command(MSG_CONFIG_SET, name, value)).get("Ret")
        if ret == RET_NO_PERMISSION:
            raise DvripPermissionError("Usuário do NVR sem permissão para configurar")
        if ret != RET_OK:
            raise DvripError(f"NVR recusou a configuração (código {ret})")

    async def subscribe(self) -> None:
        """Pede ao NVR para enviar os alarmes por esta conexão."""
        await self._query(MSG_ALARM_SUBSCRIBE, "")

    async def events(self) -> AsyncIterator[DetectionEvent]:
        """Entrega os alarmes assinados até a conexão cair (``DvripError``)."""
        keepalive = asyncio.create_task(self.keepalive())
        try:
            while True:
                message_id, body = await self._receive(SILENCE_LIMIT_S)
                if message_id == MSG_ALARM_PUSH and (event := parse_event(body)):
                    yield event
        finally:
            keepalive.cancel()
            with suppress(asyncio.CancelledError, DvripError):
                await keepalive

    async def command(self, message_id: int, name: str, payload: Any) -> dict[str, Any]:
        """Envia um comando com conteúdo e devolve a resposta, sem avaliar ``Ret``."""
        return await self._request(message_id, {**self._named(name), name: payload})

    async def notify(self, message_id: int, name: str, payload: Any) -> None:
        """Envia um comando sem aguardar resposta."""
        await self._send(message_id, {**self._named(name), name: payload})

    async def send_media(self, message_id: int, channel: int, payload: bytes) -> None:
        """Envia um pacote binário de mídia para um canal."""
        await self._write(protocol.encode_media(message_id, self._session_id, channel, payload))

    async def discard_incoming(self) -> None:
        """Descarta o que o NVR enviar, para não encher o buffer da conexão."""
        with suppress(OSError):
            while await self._reader.read(65536):
                pass

    async def keepalive(self) -> None:
        """Mantém a sessão viva até ser cancelada."""
        while True:
            await asyncio.sleep(KEEPALIVE_S)
            await self._send(MSG_KEEPALIVE, self._named("KeepAlive"))

    async def _login(self, username: str, password: str) -> None:
        body = await self._request(
            MSG_LOGIN,
            {
                "EncryptType": "MD5",
                "LoginType": "DVRIP-Web",
                "PassWord": protocol.sofia_hash(password),
                "UserName": username,
            },
        )
        ret = body.get("Ret")
        if ret == RET_SESSION_LIMIT:
            raise DvripError("Limite de conexões do NVR atingido")
        if ret != RET_OK:
            raise DvripAuthError(f"Login recusado pelo NVR (código {ret})")
        try:
            self._session_id = int(str(body["SessionID"]), 16)
        except (KeyError, ValueError) as err:
            raise DvripError("NVR não informou a sessão") from err

    def _named(self, name: str) -> dict[str, Any]:
        return {"Name": name, "SessionID": f"0x{self._session_id:08x}"}

    async def _query(self, message_id: int, name: str) -> dict[str, Any]:
        body = await self._request(message_id, self._named(name))
        if body.get("Ret") != RET_OK:
            raise DvripError(f"NVR recusou {name or 'alarmes'} (código {body.get('Ret')})")
        return body

    async def _request(self, message_id: int, body: dict[str, Any]) -> dict[str, Any]:
        """Envia e aguarda a resposta, cujo id é sempre o do pedido + 1."""
        await self._send(message_id, body)
        try:
            async with asyncio.timeout(TIMEOUT_S):
                while True:
                    received_id, response = await self._receive(TIMEOUT_S)
                    if received_id == message_id + 1:
                        return response
        except TimeoutError as err:
            raise DvripError("NVR não respondeu a tempo") from err

    async def _send(self, message_id: int, body: dict[str, Any]) -> None:
        packet = protocol.encode(message_id, self._session_id, self._sequence, body)
        self._sequence += 1
        await self._write(packet)

    async def _write(self, packet: bytes) -> None:
        self._writer.write(packet)
        try:
            await self._writer.drain()
        except OSError as err:
            raise DvripError("Conexão com o NVR perdida") from err

    async def _receive(self, timeout_s: float) -> tuple[int, dict[str, Any]]:
        try:
            async with asyncio.timeout(timeout_s):
                header = await self._reader.readexactly(protocol.HEADER.size)
                message_id, length = protocol.decode_header(header)
                raw = await self._reader.readexactly(length)
        except (OSError, TimeoutError, asyncio.IncompleteReadError) as err:
            raise DvripError("Conexão com o NVR perdida") from err
        return message_id, protocol.decode_body(raw)
