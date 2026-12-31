"""La llamada no se queda abierta sola ni se alarga sin fin."""

import asyncio

import pytest

pytest.importorskip("pipecat")

from pipecat.frames.frames import EndFrame, TTSSpeakFrame  # noqa: E402

from voz.bot import hasta_el_final  # noqa: E402
from voz.limites import SIGUES_AHI, Limites  # noqa: E402


class Llamada:
    def __init__(self):
        self.dicho, self.colgo = [], False

    async def queue_frames(self, frames):
        for f in frames:
            if isinstance(f, TTSSpeakFrame):
                self.dicho.append(f.text)
            self.colgo = self.colgo or isinstance(f, EndFrame)


async def test_pregunta_una_vez_y_luego_cuelga():
    llamada = Llamada()
    limites = Limites(llamada, "La Talavera", 10)
    await limites.silencio()
    assert llamada.dicho == [SIGUES_AHI] and not llamada.colgo
    await limites.silencio()
    assert llamada.colgo and "La Talavera" in llamada.dicho[-1]


async def test_si_el_cliente_contesta_vuelve_a_empezar():
    llamada = Llamada()
    limites = Limites(llamada, "La Talavera", 10)
    await limites.silencio()
    limites.hablo()
    await limites.silencio()
    assert llamada.dicho == [SIGUES_AHI, SIGUES_AHI] and not llamada.colgo


async def test_cuelga_al_llegar_al_tope():
    llamada = Llamada()
    limites = Limites(llamada, "La Talavera", 0.02 / 60)
    limites.empezar()
    await asyncio.sleep(0.06)
    assert llamada.colgo and "terminar esta llamada" in llamada.dicho[0]


async def test_si_ya_colgaron_no_dice_nada():
    llamada = Llamada()
    limites = Limites(llamada, "La Talavera", 0.02 / 60)
    limites.empezar()
    limites.terminar()
    await asyncio.sleep(0.06)
    assert llamada.dicho == [] and not llamada.colgo


async def test_si_cuelga_mientras_se_guarda_la_reserva_se_guarda():
    guardado = []

    async def guardar():
        await asyncio.sleep(0.02)
        guardado.append("reserva")

    llamada = asyncio.create_task(hasta_el_final(guardar()))
    await asyncio.sleep(0.01)
    llamada.cancel()
    await asyncio.sleep(0.03)
    assert guardado == ["reserva"]
