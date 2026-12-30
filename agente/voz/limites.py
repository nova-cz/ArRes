"""Límites de la llamada. Cada minuto cuesta (teléfono, oído, voz e IA), así que no se queda
abierta si ya no hay nadie ni se alarga sin fin."""

from __future__ import annotations

import asyncio

from pipecat.frames.frames import EndFrame, TTSSpeakFrame

SIGUES_AHI = "¿Sigues ahí?"
SIN_RESPUESTA = "Parece que se cortó. Si necesitas algo, vuelve a llamar a {nombre}. ¡Hasta luego!"
TIEMPO = ("Tengo que terminar esta llamada. Si te falta algo, vuelve a marcar y con gusto te "
          "ayudo. Gracias por llamar a {nombre}.")


class Limites:
    """Silencio: pregunta una vez y a la segunda cuelga. Duración: cuelga al llegar al tope."""

    def __init__(self, worker, nombre: str, max_min: float) -> None:
        self._worker, self._nombre, self._max_min = worker, nombre, max_min
        self._avisado = False
        self._reloj: asyncio.Task | None = None

    async def _colgar(self, texto: str) -> None:
        # EndFrame va detrás de la frase en la fila, así que primero se escucha completa.
        await self._worker.queue_frames([TTSSpeakFrame(texto.format(nombre=self._nombre)),
                                         EndFrame()])

    async def _contar(self) -> None:
        await asyncio.sleep(self._max_min * 60)
        await self._colgar(TIEMPO)

    def empezar(self) -> None:
        self._reloj = asyncio.create_task(self._contar())

    def terminar(self) -> None:
        if self._reloj:
            self._reloj.cancel()

    def hablo(self) -> None:
        self._avisado = False

    async def silencio(self) -> None:
        if self._avisado:
            await self._colgar(SIN_RESPUESTA)
        else:
            self._avisado = True
            await self._worker.queue_frames([TTSSpeakFrame(SIGUES_AHI)])
