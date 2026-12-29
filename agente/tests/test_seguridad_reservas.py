"""Lo que se rompía con clientes reales: sobrecupo, abuso, duplicados y avisos perdidos."""

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from arres import config, herramientas, whatsapp
from arres.almacen import AlmacenMemoria
from arres.herramientas import Contexto
from arres.modelos import CANCELADA, CONFIRMADA, PENDIENTE, Reserva
from arres.servidor import app

MX = ZoneInfo("America/Mexico_City")
AHORA = datetime(2026, 11, 4, 12, 0, tzinfo=MX)  # miércoles
ANA, BETO = "+522221111111", "+522222222222"
DATOS = {"nombre": "Ana López", "personas": 4, "fecha": "2026-11-06", "hora": "20:00",
         "confirmado_por_cliente": True}


@pytest.fixture
def almacen():
    return AlmacenMemoria.con_demo()


def ctx(almacen, telefono=ANA, canal="whatsapp"):
    return Contexto(almacen, almacen.restaurantes["demo"], canal, telefono, reloj=lambda: AHORA)


def reservar(contexto, **cambios):
    return herramientas.ejecutar(contexto, "crear_reserva", {**DATOS, **cambios})


def con_pausa(almacen):
    """Como una base real: entre leer las reservas y guardar pasa tiempo."""
    leer = almacen.reservas_entre

    async def lento(*args):
        reservas = await leer(*args)
        await asyncio.sleep(0.01)
        return reservas

    almacen.reservas_entre = lento


# --- Sobrecupo ---------------------------------------------------------------

async def test_dos_clientes_a_la_vez_no_se_llevan_el_ultimo_lugar(almacen):
    almacen._reglas["demo"].cupo_personas = 4
    con_pausa(almacen)
    a, b = await asyncio.gather(reservar(ctx(almacen)),
                                reservar(ctx(almacen, BETO), nombre="Beto Ruiz"))
    assert sorted([a["registrada"], b["registrada"]]) == [False, True]
    pierde = a if not a["registrada"] else b
    assert pierde["motivo"] == "sin_cupo" and pierde["alternativas"]
    assert len(almacen.reservas) == 1


async def test_dos_cambios_a_la_vez_respetan_el_cupo(almacen):
    almacen._reglas["demo"].cupo_personas = 4
    a = await reservar(ctx(almacen), hora="14:00")
    b = await reservar(ctx(almacen, BETO), nombre="Beto Ruiz", hora="16:00")
    con_pausa(almacen)
    cambios = await asyncio.gather(*(
        herramientas.ejecutar(ctx(almacen, tel), "cambiar_reserva", {
            "reserva_id": r["reserva_id"], "nombre": nombre, "hora": "20:00",
            "confirmado_por_cliente": True})
        for tel, r, nombre in ((ANA, a, "Ana"), (BETO, b, "Beto"))))
    assert sorted(c["cambiada"] for c in cambios) == [False, True]


# --- Abuso -------------------------------------------------------------------

async def test_pedir_mesa_para_200_no_cierra_el_restaurante(almacen):
    r = await herramientas.ejecutar(ctx(almacen), "escalar_a_humano", {
        "motivo": "Boda", "nombre": "Leo Paz", "personas": 200,
        "fecha": DATOS["fecha"], "hora": DATOS["hora"]})
    assert r["registrada"]
    assert (await reservar(ctx(almacen, BETO), nombre="Beto Ruiz"))["registrada"]


async def test_un_cliente_no_acapara_mesas(almacen):
    for fecha in ("2026-11-06", "2026-11-07"):
        assert (await reservar(ctx(almacen), fecha=fecha))["registrada"]
    r = await reservar(ctx(almacen), fecha="2026-11-08", hora="14:00")
    assert r["motivo"] == "limite_reservas" and "escalar_a_humano" in r["siguiente_paso"]
    assert len(almacen.reservas) == 2


async def test_en_una_llamada_no_se_salta_el_limite_dictando_otros_telefonos(almacen):
    llamada = ctx(almacen, canal="llamada")
    respuestas = [await reservar(llamada, telefono=f"222000000{i}") for i in range(4)]
    assert [r["registrada"] for r in respuestas] == [True, True, False, False]


async def test_no_junta_dos_mesas_a_la_misma_hora_para_evitar_el_limite_de_grupo(almacen):
    assert (await reservar(ctx(almacen), personas=8))["registrada"]
    r = await reservar(ctx(almacen), personas=7, hora="20:30")
    assert r["motivo"] == "ya_tiene_reserva" and "escalar_a_humano" in r["siguiente_paso"]


async def test_no_revela_la_reserva_de_otro_al_dictar_su_telefono(almacen):
    await reservar(ctx(almacen))
    r = await reservar(ctx(almacen, BETO, "llamada"), nombre="Beto Ruiz", telefono=ANA)
    assert r["registrada"] is False and "reserva_id" not in r
    assert "Ana" not in str(r) and "8 pm" not in str(r)


async def test_cancelar_libera_el_limite(almacen):
    a = await reservar(ctx(almacen))
    await reservar(ctx(almacen), fecha="2026-11-07")
    await almacen.cambiar_estado(a["reserva_id"], CANCELADA)
    assert (await reservar(ctx(almacen), fecha="2026-11-08", hora="14:00"))["registrada"]


# --- Reservas ajenas ---------------------------------------------------------

async def test_por_whatsapp_no_se_ve_ni_cancela_la_reserva_de_otro_numero(almacen):
    mia = await reservar(ctx(almacen))
    intruso = ctx(almacen, BETO)
    r = await herramientas.ejecutar(intruso, "buscar_mis_reservas",
                                    {"nombre": "Ana", "telefono": ANA})
    assert r["encontrada"] is False
    r = await herramientas.ejecutar(intruso, "cancelar_reserva", {
        "reserva_id": mia["reserva_id"], "nombre": "Ana", "telefono": ANA,
        "confirmado_por_cliente": True})
    assert r["encontrada"] is False
    assert almacen.reservas[mia["reserva_id"]].estado == CONFIRMADA


# --- Duplicados --------------------------------------------------------------

async def test_repetir_la_accion_en_otro_mensaje_no_duplica(almacen):
    a, b = await reservar(ctx(almacen)), await reservar(ctx(almacen))
    assert a["reserva_id"] == b["reserva_id"] and len(almacen.reservas) == 1


async def test_por_whatsapp_solo_confirma_la_respuesta_del_agente(almacen):
    await reservar(ctx(almacen))
    assert await almacen.mensajes("demo", ANA, "whatsapp") == []


# --- Avisos ------------------------------------------------------------------

def respuestas_de_meta(monkeypatch, *codigos):
    pendientes, esperas = list(codigos), []

    def contestar(peticion):
        codigo = pendientes.pop(0)
        if isinstance(codigo, Exception):
            raise codigo
        return httpx.Response(codigo, json={})

    async def dormir(segundos):
        esperas.append(segundos)

    original = httpx.AsyncClient
    monkeypatch.setattr(whatsapp.httpx, "AsyncClient",
                        lambda **k: original(transport=httpx.MockTransport(contestar), **k))
    monkeypatch.setattr(whatsapp.asyncio, "sleep", dormir)
    return pendientes, esperas


async def test_reintenta_si_whatsapp_esta_saturado(monkeypatch):
    pendientes, esperas = respuestas_de_meta(monkeypatch, 500, httpx.ConnectError("x"), 200)
    await whatsapp.enviar_texto("PNID", ANA, "Hola")
    assert pendientes == [] and esperas == [1, 3]


@pytest.mark.parametrize("falla", [400, httpx.ReadTimeout("x")])
async def test_no_reintenta_errores_que_se_repiten_o_podrian_duplicar(monkeypatch, falla):
    pendientes, esperas = respuestas_de_meta(monkeypatch, falla, 200)
    with pytest.raises(httpx.HTTPError):
        await whatsapp.enviar_texto("PNID", ANA, "Hola")
    assert pendientes == [200] and esperas == []


@pytest.mark.parametrize("escribio_hoy", [True, False])  # False: además falta la plantilla
def test_si_no_se_pudo_avisar_el_panel_se_entera(monkeypatch, escribio_hoy):
    monkeypatch.setenv("EVENTOS_SECRETO", "s")
    monkeypatch.setenv("WHATSAPP_TOKEN", "t")
    monkeypatch.setenv("WHATSAPP_PLANTILLA_CONFIRMADA", "")
    almacen = config.almacen()
    almacen.restaurantes["demo"].whatsapp_phone_number_id = "PNID"
    inicio = datetime.now(MX) + timedelta(days=1)
    reserva = asyncio.run(almacen.crear_reserva(
        Reserva("demo", "Ana", ANA, 4, inicio, inicio + timedelta(minutes=90), CONFIRMADA)))
    if escribio_hoy:
        asyncio.run(almacen.guardar_mensaje("demo", ANA, "whatsapp", "cliente", "Hola"))
    evento = {"type": "UPDATE", "record": {"id": reserva.id, "estado": CONFIRMADA},
              "old_record": {"id": reserva.id, "estado": PENDIENTE}}

    async def falla(*args):
        raise httpx.ConnectError("sin red")

    async def funciona(*args):
        pass

    def aprobar():
        return TestClient(app).post("/eventos/reserva", json=evento,
                                    headers={"x-arres-secreto": "s"}).json()

    monkeypatch.setattr(whatsapp, "enviar_texto", falla)
    assert aprobar() == {"enviado": None, "fallo": True}
    assert reserva.extra["aviso_fallido"] is True

    monkeypatch.setattr(whatsapp, "enviar_texto", funciona)
    monkeypatch.setattr(whatsapp, "enviar_plantilla", funciona)
    monkeypatch.setenv("WHATSAPP_PLANTILLA_CONFIRMADA", "reserva_confirmada")
    assert "confirmada" in aprobar()["enviado"]
    assert reserva.extra["aviso_fallido"] is False
