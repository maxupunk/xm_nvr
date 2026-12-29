"""Configuração da integração XM NVR pela interface."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
import voluptuous as vol

from .const import DEFAULT_PORT, DOMAIN
from .dvrip import DvripAuthError, DvripError, NvrInfo
from .hub import open_session

_LOGGER = logging.getLogger(__name__)

_CREDENTIALS = {
    vol.Required(CONF_USERNAME): str,
    vol.Required(CONF_PASSWORD): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
}
CREDENTIALS_SCHEMA = vol.Schema(_CREDENTIALS)
CONNECTION_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): cv.port,
        **_CREDENTIALS,
    }
)


async def _probe(data: Mapping[str, Any]) -> tuple[NvrInfo | None, dict[str, str]]:
    """Testa a conexão e devolve ``(info, erros)``."""
    try:
        session = await open_session(data)
        try:
            return await session.fetch_info(), {}
        finally:
            await session.close()
    except DvripAuthError:
        return None, {"base": "invalid_auth"}
    except DvripError as err:
        _LOGGER.debug("Falha ao validar o NVR: %s", err)
        return None, {"base": "cannot_connect"}


class XmNvrConfigFlow(ConfigFlow, domain=DOMAIN):
    """Fluxos de criação, reconfiguração e reautenticação."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Adiciona um NVR."""
        errors: dict[str, str] = {}
        if user_input is not None:
            info, errors = await _probe(user_input)
            if info is not None:
                await self.async_set_unique_id(info.serial)
                self._abort_if_unique_id_configured(updates=user_input)
                return self.async_create_entry(
                    title=f"NVR {user_input[CONF_HOST]}", data=user_input
                )
        return self._form("user", CONNECTION_SCHEMA, user_input, errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Altera endereço ou credenciais do mesmo NVR."""
        return await self._async_update(
            "reconfigure", self._get_reconfigure_entry(), CONNECTION_SCHEMA, user_input
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Inicia a reautenticação após login recusado."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pede somente as credenciais."""
        return await self._async_update(
            "reauth_confirm", self._get_reauth_entry(), CREDENTIALS_SCHEMA, user_input
        )

    async def _async_update(
        self,
        step_id: str,
        entry: ConfigEntry,
        schema: vol.Schema,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            info, errors = await _probe({**entry.data, **user_input})
            if info is not None:
                await self.async_set_unique_id(info.serial)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self._form(step_id, schema, user_input or entry.data, errors)

    def _form(
        self,
        step_id: str,
        schema: vol.Schema,
        values: Mapping[str, Any] | None,
        errors: dict[str, str],
    ) -> ConfigFlowResult:
        """Reapresenta os valores digitados, exceto a senha."""
        suggested = {k: v for k, v in (values or {}).items() if k != CONF_PASSWORD}
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )
