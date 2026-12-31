"""Servidor público de ArRES: llamadas (Twilio), prueba desde el panel, WhatsApp y avisos.

    uvicorn voz.servidor:app --host 0.0.0.0 --port 8000 --no-access-log

Cada minuto de llamada cuesta, así que al agente solo se llega con un pase firmado:
  * Teléfono: Twilio pide /llamada y se comprueba su firma; el pase va dentro de su respuesta.
  * Panel: /probar comprueba la sesión de Supabase y deja el pase en una cookie.
"""

from __future__ import annotations

import asyncio
import base64
import gc
import hashlib
import hmac
import sys
from pathlib import Path
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape, quoteattr

from fastapi import HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, RedirectResponse
from loguru import logger
from pipecat.runner.types import WebSocketRunnerArguments
from pipecat.runner.utils import create_transport, parse_telephony_websocket
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from starlette.websockets import WebSocketState

from arres import config, pases, prueba
from arres.herramientas import Contexto
from arres.servidor import app
from arres.textos import normalizar_telefono
from voz.bot import run_bot

# Pipecat escribe cada frase en modo DEBUG; en el servidor basta con lo importante.
logger.remove()
logger.add(sys.stderr, level=config.env("REGISTRO", "INFO"))

COOKIE = "arres_prueba"
ABRE_DESDE_EL_PANEL = "Abre esta prueba desde tu panel de ArRES, con tu sesión iniciada."
# Lo que manda Twilio en vez del número cuando está oculto (anónimo, restringido, bloqueado...).
OCULTOS = {"+266696687", "+7378742833", "+2562533", "+8566696", "+86282452253", "+464"}


# ---------------------------------------------------------------------------
# Llamadas (Twilio)
# ---------------------------------------------------------------------------

def firma_valida(url: str, datos: dict[str, str], firma: str) -> bool:
    """Twilio firma la dirección y los datos con el Auth Token; nadie más puede hacerlo."""
    token = config.env("TWILIO_AUTH_TOKEN")
    texto = url + "".join(k + datos[k] for k in sorted(datos))
    esperada = base64.b64encode(hmac.new(token.encode(), texto.encode(), hashlib.sha1).digest())
    return bool(token) and hmac.compare_digest(esperada, firma.encode())


def quien_llama(datos: dict[str, str]) -> str:
    """Teléfono del cliente, o vacío si viene oculto (el agente se lo pregunta)."""
    de = datos.get("From", "")
    # Algunas compañías, al desviar, ponen el número del restaurante en vez del cliente.
    if de in OCULTOS or de == datos.get("ForwardedFrom"):
        return ""
    return normalizar_telefono(de)


def _twiml(contenido: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{contenido}</Response>',
                    media_type="application/xml")


def _decir(texto: str) -> str:
    return f'<Say language="es-MX">{escape(texto)}</Say>'


@app.post("/llamada")
async def llamada(request: Request) -> Response:
    """Twilio avisa que entró una llamada y pregunta qué hacer con ella."""
    datos = dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))
    servidor = request.headers.get("host", "")
    if not firma_valida(f"https://{servidor}/llamada", datos,
                        request.headers.get("x-twilio-signature", "")):
        raise HTTPException(403, "Firma inválida")
    marcado = normalizar_telefono(datos.get("To", ""))
    try:
        restaurante = await config.almacen().restaurante_por_telefono_agente(marcado)
    except Exception:  # sin esto, el cliente oye un error de Twilio en inglés
        logger.exception("No se pudo leer la base al entrar una llamada")
        return _twiml(_decir("Perdón, tenemos un problema técnico. Llama de nuevo en unos minutos."))
    if not restaurante:
        logger.warning(f"Ningún restaurante tiene el número {marcado} (panel → Ajustes)")
        return _twiml(_decir("Este número todavía no está configurado. Hasta luego.") + "<Hangup/>")
    pase = pases.crear("llamada", 60, restaurante=restaurante.id, de=quien_llama(datos),
                       llamada=datos.get("CallSid", ""))
    audio = quoteattr(f"wss://{servidor}/llamada/audio")
    # Lo que sigue a Connect solo se oye si el agente se cae: cuando cuelga él, Twilio ya terminó.
    return _twiml(
        f'<Connect><Stream url={audio}><Parameter name="pase" value={quoteattr(pase)}/></Stream>'
        "</Connect>" + _decir("Perdón, se cortó la comunicación. Por favor vuelve a llamar."))


@app.websocket("/llamada/audio")
async def audio_de_llamada(socket: WebSocket) -> None:
    await socket.accept()
    try:
        async with asyncio.timeout(10):
            tipo, datos = await parse_telephony_websocket(socket)
        pase = pases.leer("llamada", (datos.body or {}).get("pase")) if tipo == "twilio" else None
        if not pase or pase["llamada"] != datos.call_id:
            raise PermissionError("pase inválido")
    except Exception as error:
        logger.warning(f"Conexión de audio rechazada: {error!r}")
        return await socket.close(code=1008)
    transporte = await create_transport(WebSocketRunnerArguments(websocket=socket))
    await _atender(socket, transporte, pase["restaurante"], pase["de"], "llamada")


async def _atender(socket, transporte, restaurante_id: str, telefono: str, que: str) -> None:
    almacen = config.almacen()
    try:
        restaurante = await almacen.restaurante(restaurante_id)
        logger.info(f"Entra {que} para {restaurante.nombre}")
        await run_bot(transporte, Contexto(almacen, restaurante, "llamada", telefono))
    except Exception:
        logger.exception("El agente se cayó a media llamada")
    finally:
        # Si quedara abierta, Twilio dejaría al cliente esperando en silencio.
        if WebSocketState.DISCONNECTED not in (socket.client_state, socket.application_state):
            await socket.close()
        # La llamada terminada queda enganchada a sí misma con sus modelos de audio (~40 MB) y
        # Python tarda en soltarla: sin esto la memoria crece hasta tumbar el servidor.
        asyncio.get_running_loop().call_later(1, gc.collect)


# ---------------------------------------------------------------------------
# Prueba desde el panel ("Hablar con el agente")
# ---------------------------------------------------------------------------

@app.get("/")
async def pagina_de_prueba() -> Response:
    return FileResponse(Path(__file__).with_name("prueba.html"))


@app.get("/probar")
async def probar(request: Request, token: str = "") -> Response:
    restaurante_id = await prueba.restaurante_de(token)
    if not restaurante_id:
        raise HTTPException(401, ABRE_DESDE_EL_PANEL)
    respuesta = RedirectResponse("/")  # y así la sesión no se queda en la barra de direcciones
    respuesta.set_cookie(COOKIE, pases.crear("panel", 8 * 3600, restaurante=restaurante_id),
                         httponly=True, samesite="lax", max_age=8 * 3600, secure=_seguro(request))
    return respuesta


def _seguro(request: Request) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


async def _restaurante_de_prueba(request: Request) -> str:
    if pase := pases.leer("panel", request.cookies.get(COOKIE)):
        return pase["restaurante"]
    if config.env("MODO_PRUEBA") != "1":  # solo en tu compu se puede probar sin panel
        return ""
    por_defecto = await config.almacen().restaurante_por_defecto()
    return config.env("RESTAURANTE_ID") or (por_defecto.id if por_defecto else "")


@app.post("/probar/pase")
async def pase_de_prueba(request: Request) -> dict:
    restaurante_id = await _restaurante_de_prueba(request)
    if not restaurante_id:
        raise HTTPException(401, ABRE_DESDE_EL_PANEL)
    pase = pases.crear("prueba", 60, restaurante=restaurante_id)
    esquema = "wss" if _seguro(request) else "ws"
    return {"direccion": f"{esquema}://{request.headers.get('host', '')}/probar/audio?pase={pase}"}


@app.websocket("/probar/audio")
async def audio_de_prueba(socket: WebSocket, pase: str = "") -> None:
    datos = pases.leer("prueba", pase)
    if not datos:
        return await socket.close(code=1008)
    await socket.accept()
    # La página habla igual que Twilio, así se prueba el mismo camino que en una llamada real.
    formato = TwilioFrameSerializer("prueba", params=TwilioFrameSerializer.InputParams(
        auto_hang_up=False))
    transporte = FastAPIWebsocketTransport(socket, FastAPIWebsocketParams(
        audio_in_enabled=True, audio_out_enabled=True, serializer=formato))
    await _atender(socket, transporte, datos["restaurante"], "", "prueba")


# Lo cargado al arrancar no se vuelve a revisar: así limpiar tras una llamada no frena a las demás.
gc.freeze()
