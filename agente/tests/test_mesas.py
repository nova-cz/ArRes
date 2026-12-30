"""Mesas de verdad: cada reserva aparta una y dos reservas nunca comparten."""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from arres import herramientas
from arres.almacen import AlmacenMemoria
from arres.herramientas import Contexto
from arres.modelos import CANCELADA, Recurso

MX = ZoneInfo("America/Mexico_City")
AHORA = datetime(2026, 11, 4, 12, 0, tzinfo=MX)  # miércoles


@pytest.fixture
def almacen():
    a = AlmacenMemoria.con_demo()
    a._mesas["demo"] = [
        Recurso("m1", "Mesa 1", 2, "Salón", orden=1),
        Recurso("m2", "Mesa 2", 4, "Salón", orden=2),
        Recurso("m3", "Mesa 3", 4, "Salón", orden=3),
        Recurso("t1", "Terraza 1", 4, "Terraza", orden=4),
        Recurso("p1", "Barra", 6, "Barra", orden=5, para_agente=False),
    ]
    return a


def cliente(almacen, n=1):
    return Contexto(almacen, almacen.restaurantes["demo"], "llamada", f"+5222200000{n:02}",
                    reloj=lambda: AHORA)


async def reservar(almacen, n, personas=2, hora="20:00", fecha="2026-11-06"):
    r = await herramientas.ejecutar(cliente(almacen, n), "crear_reserva", {
        "nombre": f"Cliente {n}", "personas": personas, "fecha": fecha, "hora": hora,
        "confirmado_por_cliente": True})
    return almacen.reservas[r["reserva_id"]].recursos if r["registrada"] else r["motivo"]


async def test_treinta_parejas_no_caben_en_cuatro_mesas(almacen):
    # Por personas (cupo 60) cabrían 30 parejas; en la vida real solo hay 4 mesas.
    dadas = [await reservar(almacen, n) for n in range(30)]
    assert dadas[:4] == [["m1"], ["m2"], ["m3"], ["t1"]]
    assert set(dadas[4:]) == {"sin_cupo"}


async def test_da_la_mesa_mas_chica_donde_quepan(almacen):
    assert await reservar(almacen, 1, personas=4) == ["m2"]
    assert await reservar(almacen, 2, personas=1) == ["m1"]


async def test_junta_dos_mesas_de_la_misma_zona(almacen):
    assert await reservar(almacen, 1, personas=8) == ["m2", "m3"]
    # Quedan una de 2 en el salón y una de 4 en la terraza: no se juntan entre zonas.
    assert await reservar(almacen, 2, personas=6) == "sin_cupo"


async def test_si_ninguna_combinacion_alcanza_lo_ve_el_equipo(almacen):
    almacen._mesas["demo"] = [Recurso("m1", "Mesa 1", 4, se_une=False),
                              Recurso("m2", "Mesa 2", 4)]
    assert await reservar(almacen, 1, personas=7) == "grupo_grande"
    r = await herramientas.ejecutar(cliente(almacen), "buscar_horarios",
                                    {"personas": 7, "fecha": "2026-11-06"})
    assert "escalar_a_humano" in r["siguiente_paso"]


async def test_no_aparta_las_mesas_que_el_equipo_guarda(almacen):
    assert await reservar(almacen, 1, personas=6) == ["m1", "m2"]  # no la Barra, aunque sea de 6


async def test_cancelar_o_cambiar_de_hora_suelta_la_mesa(almacen):
    almacen._mesas["demo"] = [Recurso("m1", "Mesa 1", 4)]
    assert await reservar(almacen, 1) == ["m1"]
    assert await reservar(almacen, 2) == "sin_cupo"
    [reserva] = almacen.reservas.values()
    r = await herramientas.ejecutar(cliente(almacen, 1), "cambiar_reserva", {
        "reserva_id": reserva.id, "nombre": "Cliente", "hora": "20:30",
        "confirmado_por_cliente": True})
    assert r["cambiada"] and reserva.recursos == ["m1"]  # su propia mesa no le estorba
    assert await reservar(almacen, 2, hora="19:00") == ["m1"]
    await almacen.cambiar_estado(reserva.id, CANCELADA)
    assert await reservar(almacen, 3, hora="20:30") == ["m1"]


async def test_dos_llamadas_a_la_vez_no_se_llevan_la_misma_mesa(almacen):
    leer = almacen.reservas_entre

    async def lento(*args):
        reservas = await leer(*args)
        await asyncio.sleep(0.01)
        return reservas

    almacen.reservas_entre = lento
    dadas = await asyncio.gather(*(reservar(almacen, n) for n in range(8)))
    mesas = [d[0] for d in dadas if isinstance(d, list)]
    assert sorted(mesas) == ["m1", "m2", "m3", "t1"]


async def test_mesa_con_gente_sentada_no_se_promete_para_ya():
    # Reloj real: el guardado compara contra la hora de verdad.
    almacen = AlmacenMemoria.con_demo()
    ahora = datetime.now(timezone.utc)
    mesa = Recurso("m1", "Mesa 1", 4, ocupado_desde=ahora - timedelta(minutes=10))
    almacen._mesas["demo"] = [mesa]

    def libre_en(minutos):
        inicio = ahora + timedelta(minutes=minutos)
        return almacen._apartar("demo", inicio, inicio + timedelta(minutes=90), 2)

    assert libre_en(60) is None  # se sentaron hace 10 min: les quedan 80
    assert libre_en(80) == ["m1"]
    mesa.ocupado_desde = ahora - timedelta(hours=9)  # a alguien se le olvidó liberarla
    assert libre_en(5) is None and libre_en(60) == ["m1"]


async def test_buscar_horarios_usa_las_mesas(almacen):
    almacen._mesas["demo"] = [Recurso("m1", "Mesa 1", 4)]
    await reservar(almacen, 1, hora="20:00")
    r = await herramientas.ejecutar(cliente(almacen, 2), "buscar_horarios",
                                    {"personas": 2, "fecha": "2026-11-06", "desde_hora": "18:30"})
    assert [h["hora"] for h in r["horarios"]] == ["18:30", "21:30"]
