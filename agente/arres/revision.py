"""Revisa que cada llave funcione, para ver en /salud qué falta sin leer los registros."""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from . import config
from .almacen import AlmacenSupabase

log = logging.getLogger("arres.revision")
OK, FALTA, MALA = "ok", "falta", "llave incorrecta"
_ultima: tuple[float, dict[str, str]] | None = None


async def _supabase() -> str:
    llave = config.env("SUPABASE_SECRET_KEY") or config.env("SUPABASE_SERVICE_ROLE_KEY")
    almacen = config.almacen()
    if not isinstance(almacen, AlmacenSupabase):
        return FALTA
    if llave.startswith("sb_publishable_"):
        return "es la llave pública; aquí va la secreta (sb_secret_...)"
    restaurante = await almacen.restaurante_por_defecto()
    if not restaurante:
        return "conecta, pero no hay restaurantes"
    await almacen.mesas(restaurante.id)  # falla si faltan migraciones
    return OK


async def _responde(url: str, malas=(401, 403), **kwargs) -> str:
    async with httpx.AsyncClient(timeout=6) as http:
        respuesta = await http.get(url, **kwargs)
    if respuesta.status_code in malas:
        return MALA
    return OK if respuesta.status_code < 400 else f"respondió {respuesta.status_code}"


async def _deepgram() -> str:
    llave = config.env("DEEPGRAM_API_KEY")
    if not llave:
        return FALTA
    estado = await _responde("https://api.deepgram.com/v1/projects", malas=(401,),
                             headers={"Authorization": f"Token {llave}"})
    # Las llaves normales sirven para voz pero no pueden leer el proyecto: 403 también es buena.
    return OK if estado == "respondió 403" else estado


async def _ia() -> str:
    datos = config.llm()
    if not datos["api_key"]:
        return FALTA
    if datos["proveedor"] == "gemini":
        return await _responde(
            f"https://generativelanguage.googleapis.com/v1beta/models/{datos['modelo']}",
            malas=(400, 401, 403), headers={"x-goog-api-key": datos["api_key"]})
    return await _responde(f"{datos['base_url'] or 'https://api.openai.com/v1'}/models",
                           headers={"Authorization": f"Bearer {datos['api_key']}"})


async def _twilio() -> str:
    sid, token = config.env("TWILIO_ACCOUNT_SID"), config.env("TWILIO_AUTH_TOKEN")
    return await _responde(f"https://api.twilio.com/2010-04-01/Accounts/{sid}.json",
                           auth=(sid, token)) if sid and token else FALTA


async def _segura(revision) -> str:
    try:
        return await revision()
    except Exception as error:
        log.warning("Falló la revisión %s: %r", revision.__name__, error)
        return "no responde"


async def revisar() -> dict[str, str]:
    """Estado de cada servicio. Se recuerda un minuto: /salud es pública."""
    global _ultima
    if not _ultima or time.monotonic() - _ultima[0] > 60:
        partes = {"base": _supabase, "oido_y_voz": _deepgram, "ia": _ia, "telefono": _twilio}
        estados = await asyncio.gather(*(_segura(r) for r in partes.values()))
        _ultima = (time.monotonic(), dict(zip(partes, estados)))
        log.info("Revisión: %s", _ultima[1])
    return _ultima[1]
