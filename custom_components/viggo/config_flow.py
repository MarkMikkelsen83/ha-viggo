"""Opsætning: skoleadresse + login, derefter bekræftelseskode fra e-mail."""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback

from . import make_client
from .api import ViggoAuthError, ViggoError, ViggoTwoFactorRequired, school_host
from .const import (CONF_CODE, CONF_FINGERPRINT, CONF_SCHOOL, DOMAIN, OPT_ABSENCE, OPT_INTERVAL,
                    OPT_ROOMS, UPDATE_MINUTES)


class ViggoConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._client = None

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return ViggoOptionsFlow()

    async def _try_login(self) -> str | None:
        """Returnerer fejl-nøgle, 'code' hvis der skal kode til, eller None ved succes."""
        self._client = make_client(self.hass, self._data)
        try:
            await self._client.login()
            await self._client.children()
        except ViggoTwoFactorRequired:
            return "code"
        except ViggoAuthError:
            return "invalid_auth"
        except (ViggoError, aiohttp.ClientError, TimeoutError):
            return "cannot_connect"
        return None

    async def _finish(self) -> ConfigFlowResult:
        if self.source == "reauth":
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=self._data)
        return self.async_create_entry(title=f"Viggo – {self._data[CONF_SCHOOL]}", data=self._data)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                school = school_host(user_input[CONF_SCHOOL])
            except ValueError:
                errors[CONF_SCHOOL] = "invalid_school"
            else:
                await self.async_set_unique_id(f"{school}:{user_input[CONF_USERNAME].strip().lower()}")
                self._abort_if_unique_id_configured()
                self._data = {
                    CONF_SCHOOL: school,
                    CONF_USERNAME: user_input[CONF_USERNAME].strip(),
                    CONF_PASSWORD: user_input[CONF_PASSWORD],
                    # Fast "enhed", så Viggo husker den efter første kode.
                    CONF_FINGERPRINT: str(uuid.uuid4()),
                }
                res = await self._try_login()
                if res == "code":
                    return await self.async_step_code()
                if res is None:
                    return await self._finish()
                errors["base"] = res
        schema = vol.Schema({
            vol.Required(CONF_SCHOOL, default=(user_input or {}).get(CONF_SCHOOL, "")): str,
            vol.Required(CONF_USERNAME, default=(user_input or {}).get(CONF_USERNAME, "")): str,
            vol.Required(CONF_PASSWORD): str,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._client.verify_code(user_input[CONF_CODE])
                await self._client.children()
            except ViggoAuthError:
                errors["base"] = "invalid_code"
            except (ViggoError, aiohttp.ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                return await self._finish()
        return self.async_show_form(
            step_id="code", data_schema=vol.Schema({vol.Required(CONF_CODE): str}), errors=errors,
            description_placeholders={"school": self._data.get(CONF_SCHOOL, "")})

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._data = dict(entry_data)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Viggo vil have en ny kode (eller adgangskoden er ændret).

        Tryk 'Send' → der logges ind med den gemte adgangskode, og Viggo mailer en kode.
        Udfyld kun adgangskode-feltet, hvis den er blevet ændret."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_PASSWORD):
                self._data[CONF_PASSWORD] = user_input[CONF_PASSWORD]
            res = await self._try_login()
            if res == "code":
                return await self.async_step_code()
            if res is None:
                return await self._finish()
            errors["base"] = res
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_PASSWORD): str}), errors=errors,
            description_placeholders={"username": self._data.get(CONF_USERNAME, "")})


class ViggoOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        o = self.config_entry.options
        return self.async_show_form(step_id="init", data_schema=vol.Schema({
            vol.Required(OPT_INTERVAL, default=o.get(OPT_INTERVAL, UPDATE_MINUTES)):
                vol.All(vol.Coerce(int), vol.Range(min=5, max=240)),
            vol.Required(OPT_ABSENCE, default=o.get(OPT_ABSENCE, True)): bool,
            vol.Required(OPT_ROOMS, default=o.get(OPT_ROOMS, True)): bool,
        }))
