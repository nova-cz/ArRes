"""Nadie llega al agente (ni gasta minutos) sin pasar por Twilio o por el panel."""

import base64
import hashlib
import hmac
import re
from urllib.parse import urlencode

import pytest

pytest.importorskip("pipecat")

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from arres import config, pases, prueba  # noqa: E402
from voz import servidor  # noqa: E402

DATOS = {"CallSid": "CA1", "From": "+522221234567", "To": "+525511112222"}


@pytest.fixture
def cliente(monkeypatch):
    config.almacen().restaurantes["demo"].telefono_agente = "+525511112222"
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "token")
    monkeypatch.setenv("MODO_PRUEBA", "0")
    atendidas = []

    async def run_bot(transporte, ctx):
        atendidas.append((ctx.restaurante.id, ctx.telefono))

    monkeypatch.setattr(servidor, "run_bot", run_bot)
    c = TestClient(servidor.app, base_url="https://agente.test")
    c.atendidas = atendidas
    return c


def llamar(cliente, token="token", **cambios):
    datos = {**DATOS, **cambios}
    texto = "https://agente.test/llamada" + "".join(k + datos[k] for k in sorted(datos))
    firma = base64.b64encode(hmac.new(token.encode(), texto.encode(), hashlib.sha1).digest())
    return cliente.post("/llamada", content=urlencode(datos), headers={
        "x-twilio-signature": firma.decode(),
        "content-type": "application/x-www-form-urlencoded"})


def pase_de(respuesta):
    return re.search(r'name="pase" value="([^"]+)"', respuesta.text)[1]


def conectar(cliente, pase, llamada="CA1"):
    with cliente.websocket_connect("/llamada/audio") as ws:
        ws.send_json({"event": "connected", "protocol": "Call", "version": "1.0.0"})
        ws.send_json({"event": "start", "streamSid": "MZ1", "start": {
            "streamSid": "MZ1", "callSid": llamada, "accountSid": "AC1",
            "customParameters": {"pase": pase}}})
        ws.receive_text()


def test_llamada_real_llega_al_restaurante_marcado(cliente):
    r = llamar(cliente)
    assert r.status_code == 200 and 'url="wss://agente.test/llamada/audio"' in r.text
    with pytest.raises(WebSocketDisconnect):  # el agente de mentira termina enseguida
        conectar(cliente, pase_de(r))
    assert cliente.atendidas == [("demo", "+522221234567")]


def test_sin_firma_de_twilio_no_pasa(cliente, monkeypatch):
    assert llamar(cliente, token="otro").status_code == 403
    assert cliente.post("/llamada", content=urlencode(DATOS)).status_code == 403
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "")
    assert llamar(cliente, token="").status_code == 403


@pytest.mark.parametrize("pase, llamada", [("", "CA1"), ("falso.123", "CA1"), (None, "CA2")])
def test_audio_sin_pase_o_con_el_de_otra_llamada(cliente, pase, llamada):
    pase = pase_de(llamar(cliente)) if pase is None else pase
    with pytest.raises(WebSocketDisconnect) as cierre:
        conectar(cliente, pase, llamada)
    assert cierre.value.code == 1008 and cliente.atendidas == []


def test_numero_sin_registrar_no_contesta_como_otro_restaurante(cliente):
    r = llamar(cliente, To="+525599999999")
    assert "no está configurado" in r.text and "<Hangup/>" in r.text and "Stream" not in r.text


def test_si_la_base_no_responde_se_disculpa_en_espanol(cliente, monkeypatch):
    async def caida(telefono):
        raise OSError("sin conexión")

    monkeypatch.setattr(config.almacen(), "restaurante_por_telefono_agente", caida)
    r = llamar(cliente)
    assert r.status_code == 200 and "problema técnico" in r.text


@pytest.mark.parametrize("cambios", [
    {"From": "+266696687"},  # número oculto
    {"From": "+522229998888", "ForwardedFrom": "+522229998888"},  # el desvío tapó al cliente
])
def test_numero_oculto_se_pregunta(cliente, cambios):
    # Si se tomara como teléfono, todos los ocultos compartirían el límite de reservas.
    pase = pases.leer("llamada", pase_de(llamar(cliente, **cambios)))
    assert pase["de"] == ""


def test_prueba_del_panel_pide_sesion(cliente, monkeypatch):
    assert cliente.post("/probar/pase").status_code == 401
    assert cliente.get("/probar?token=malo", follow_redirects=False).status_code == 401

    async def restaurante_de(token):
        return "demo" if token == "buena" else ""

    monkeypatch.setattr(prueba, "restaurante_de", restaurante_de)
    r = cliente.get("/probar?token=buena", follow_redirects=False)
    assert r.headers["location"] == "/" and "Secure" in r.headers["set-cookie"]
    direccion = cliente.post("/probar/pase").json()["direccion"]
    assert direccion.startswith("wss://agente.test/probar/audio?pase=")
    with pytest.raises(WebSocketDisconnect):
        with cliente.websocket_connect(direccion.removeprefix("wss://agente.test")) as ws:
            ws.receive_text()
    assert cliente.atendidas == [("demo", "")]


def test_audio_de_prueba_sin_token(cliente):
    with pytest.raises(WebSocketDisconnect):
        with cliente.websocket_connect("/probar/audio?pase=x"):
            pass
    assert cliente.atendidas == []


def test_salud_dice_que_falta_sin_mostrar_llaves(cliente, monkeypatch):
    from arres import revision
    monkeypatch.setattr(revision, "_ultima", None)
    for llave in ("DEEPGRAM_API_KEY", "GEMINI_API_KEY", "TWILIO_ACCOUNT_SID"):
        monkeypatch.setenv(llave, "")
    r = cliente.get("/salud").json()
    assert r["listo"] is False
    assert [r[k] for k in ("base", "oido_y_voz", "ia", "telefono")] == ["falta"] * 4
