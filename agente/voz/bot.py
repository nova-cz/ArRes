"""Agente de voz de ArRES (Pipecat).

Oído: Deepgram · Cerebro: Gemini u OpenAI · Voz: Deepgram (gratis con su crédito) o Cartesia.
Usa las mismas acciones y reglas que WhatsApp (paquete `arres`).

Probar en local (desde la carpeta agente/):
    python voz/bot.py      → abre http://localhost:7860 y habla
Quién entra y con qué restaurante lo decide voz/servidor.py, que es lo que se publica.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # para importar `arres` y `voz`

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema  # noqa: E402
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema  # noqa: E402
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams  # noqa: E402
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import (  # noqa: E402
    LocalSmartTurnAnalyzerV3,
)
from pipecat.audio.vad.silero import SileroVADAnalyzer  # noqa: E402
from pipecat.frames.frames import (  # noqa: E402
    EndWorkerFrame,
    FunctionCallResultProperties,
    LLMRunFrame,
    TTSSpeakFrame,
)
from pipecat.pipeline.pipeline import Pipeline  # noqa: E402
from pipecat.pipeline.worker import PipelineParams, PipelineWorker  # noqa: E402
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.processors.aggregators.llm_response_universal import (  # noqa: E402
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.cartesia.tts import CartesiaTTSService  # noqa: E402
from pipecat.services.deepgram.stt import DeepgramSTTService  # noqa: E402
from pipecat.services.deepgram.tts import DeepgramTTSService  # noqa: E402
from pipecat.services.llm_service import FunctionCallParams  # noqa: E402
from pipecat.services.openai.llm import OpenAILLMService  # noqa: E402
from pipecat.transcriptions.language import Language  # noqa: E402
from pipecat.transports.base_transport import BaseTransport  # noqa: E402
from pipecat.turns.user_mute.function_call_user_mute_strategy import (  # noqa: E402
    FunctionCallUserMuteStrategy,
)
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import (  # noqa: E402
    TurnAnalyzerUserTurnStopStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies  # noqa: E402
from pipecat.workers.runner import WorkerRunner  # noqa: E402

from arres import config, herramientas, prompt  # noqa: E402
from arres.herramientas import Contexto  # noqa: E402
from voz.limites import Limites  # noqa: E402

DESPEDIDA = "Con gusto. Gracias por llamar a {nombre}, ¡que tengas excelente día!"

# Aviso obligatorio al inicio (LFPDPPP): es una IA y la llamada se graba.
# Si el equipo escribe un saludo propio, este aviso se le agrega siempre al final.
AVISO = "Soy {agente}, asistente virtual con inteligencia artificial; esta llamada se graba."
SALUDO = ("Hola, gracias por llamar a {nombre}. Soy su asistente virtual con inteligencia "
          "artificial; esta llamada se graba para gestionar tu reserva. ¿En qué te ayudo?")


def servicio_llm(instrucciones: str):
    """Gemini usa el servicio nativo de Pipecat; OpenAI (o compatibles) el de OpenAI."""
    datos = config.llm()
    if datos["proveedor"] == "gemini":
        from pipecat.services.google.llm import GoogleLLMService

        return GoogleLLMService(
            api_key=datos["api_key"],
            settings=GoogleLLMService.Settings(
                model=datos["modelo"], system_instruction=instrucciones
            ),
        )
    return OpenAILLMService(
        api_key=datos["api_key"],
        base_url=datos["base_url"],
        settings=OpenAILLMService.Settings(model=datos["modelo"], system_instruction=instrucciones),
    )


def servicio_voz(voz: str = ""):
    """Deepgram (por defecto): usa la misma llave y crédito gratis que el oído.
    Cartesia: voz más natural, pero su plan gratis se acaba rápido."""
    if config.env("VOZ_PROVEEDOR", "deepgram") == "cartesia":
        return CartesiaTTSService(
            api_key=config.env("CARTESIA_API_KEY"),
            settings=CartesiaTTSService.Settings(
                voice=config.env("CARTESIA_VOICE_ID"), language=Language.ES
            ),
        )
    return DeepgramTTSService(
        api_key=config.env("DEEPGRAM_API_KEY"),
        settings=DeepgramTTSService.Settings(
            voice=voz or config.env("DEEPGRAM_VOZ", "aura-2-celeste-es")
        ),
    )


_en_curso: set[asyncio.Task] = set()


async def hasta_el_final(accion):
    """Termina la acción aunque el cliente cuelgue: si ya dijo que sí, su reserva se guarda."""
    tarea = asyncio.create_task(accion)
    _en_curso.add(tarea)
    tarea.add_done_callback(_en_curso.discard)
    return await asyncio.shield(tarea)


async def run_bot(transport: BaseTransport, ctx: Contexto) -> None:
    reglas = await ctx.almacen.reglas(ctx.restaurante.id)
    conocimiento = await ctx.almacen.conocimiento(ctx.restaurante.id)
    instrucciones = prompt.construir(ctx.restaurante, reglas, "llamada", ctx.ahora(), conocimiento)
    if conocimiento.saludo.strip():
        saludo = f"{conocimiento.saludo.strip()} " + AVISO.format(agente=conocimiento.nombre_agente)
    else:
        saludo = SALUDO.format(nombre=ctx.restaurante.nombre)
    if ctx.telefono:
        instrucciones += f"\nNúmero de quien llama: {ctx.telefono} (termina en {ctx.telefono[-4:]})."

    stt = DeepgramSTTService(
        api_key=config.env("DEEPGRAM_API_KEY"),
        settings=DeepgramSTTService.Settings(model="nova-3", language=Language.ES),
    )
    tts = servicio_voz(conocimiento.voz)
    llm = servicio_llm(instrucciones)

    async def accion(params: FunctionCallParams) -> None:
        resultado = await hasta_el_final(
            herramientas.ejecutar(ctx, params.function_name, dict(params.arguments)))
        # Los datos del cliente solo en modo detallado: los registros los ve más gente.
        logger.info(f"acción {params.function_name}")
        logger.debug(f"{dict(params.arguments)} -> {resultado}")
        await params.result_callback(resultado)

    async def colgar(params: FunctionCallParams) -> None:
        await params.result_callback(
            {"ok": True}, properties=FunctionCallResultProperties(run_llm=False)
        )
        # La despedida la dice el código (la IA a veces colgaba sin decir nada).
        await params.llm.push_frame(TTSSpeakFrame(DESPEDIDA.format(nombre=ctx.restaurante.nombre)))
        # Va detrás de la despedida en la fila, así que primero se escucha el "hasta luego".
        await params.llm.push_frame(EndWorkerFrame(reason="El cliente terminó"))

    esquemas = [
        FunctionSchema(
            name=e["name"],
            description=e["description"],
            properties=e["parameters"]["properties"],
            required=e["parameters"]["required"],
            handler=accion,
        )
        for e in herramientas.ESQUEMAS
    ]
    esquemas.append(FunctionSchema(
        name="colgar",
        description="Se despide y termina la llamada. Úsala cuando el cliente ya no "
        "necesite nada.",
        properties={},
        required=[],
        handler=colgar,
    ))
    context = LLMContext(tools=ToolsSchema(standard_tools=esquemas))
    # Si el detector cree que la frase quedó a medias, espera como máximo ESPERA_TURNO
    # segundos de silencio (Pipecat trae 3 s, que se siente lento al teléfono).
    detector = LocalSmartTurnAnalyzerV3(
        params=SmartTurnParams(stop_secs=float(config.env("ESPERA_TURNO", "1.5")))
    )
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(),
            user_idle_timeout=float(config.env("SILENCIO_MAX", "12")),
            # Pipecat cancela la acción si el cliente hace ruido. Mientras corre (menos de un
            # segundo) no se le escucha: si no, la reserva se guardaba y nadie se lo decía.
            user_mute_strategies=[FunctionCallUserMuteStrategy()],
            user_turn_strategies=UserTurnStrategies(
                stop=[TurnAnalyzerUserTurnStopStrategy(turn_analyzer=detector)]
            ),
        ),
    )

    pipeline = Pipeline([
        transport.input(),
        stt,
        user_aggregator,
        llm,
        tts,
        transport.output(),
        assistant_aggregator,
    ])
    # 8 kHz es el audio de la red telefónica; la prueba del panel usa el mismo.
    params = PipelineParams(enable_metrics=True, enable_usage_metrics=True,
                            audio_in_sample_rate=8000, audio_out_sample_rate=8000)
    worker = PipelineWorker(pipeline, params=params)
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    limites = Limites(worker, ctx.restaurante.nombre, float(config.env("LLAMADA_MAX_MIN", "10")))

    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(aggregator):
        await limites.silencio()

    @user_aggregator.event_handler("on_user_turn_started")
    async def on_user_turn_started(aggregator, strategy):
        limites.hablo()

    # Gemini gratis a veces responde 503 (saturado) o 429 (límite por minuto). En vez de
    # quedarse callado, se reintenta y, si sigue fallando, se le avisa al cliente.
    fallas = {"cuenta": 0, "ultima": 0.0}

    @worker.event_handler("on_pipeline_error")
    async def on_pipeline_error(worker, frame):
        texto = str(frame.error)
        if frame.processor is not llm or not any(
            c in texto for c in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")
        ):
            return
        if time.monotonic() - fallas["ultima"] > 30:
            fallas["cuenta"] = 0
        fallas["cuenta"] += 1
        fallas["ultima"] = time.monotonic()
        if fallas["cuenta"] <= 2:
            logger.warning(f"La IA no respondió ({texto[:40]}…); reintento {fallas['cuenta']}")
            await asyncio.sleep(2 * fallas["cuenta"])
            await worker.queue_frames([LLMRunFrame()])
        else:
            await worker.queue_frames([TTSSpeakFrame(
                "Perdón, tengo problemas de conexión. ¿Me lo repites en un momento?"
            )])

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        # El saludo entra solo al historial al decirse (no se agrega a mano: quedaba doble).
        await worker.queue_frames([TTSSpeakFrame(saludo)])
        limites.empezar()

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await runner.cancel()

    # Se guarda al terminar, cuelgue quien cuelgue (antes se perdía si colgaba el agente).
    try:
        await runner.run()
    finally:
        limites.terminar()
        await guardar_transcripcion(ctx, context)


async def guardar_transcripcion(ctx: Contexto, context: LLMContext) -> None:
    """Deja la conversación en `mensajes` para que el equipo vea qué se dijo."""
    roles = {"user": "cliente", "assistant": "agente"}
    try:
        for m in context.get_messages():
            rol, texto = roles.get(m.get("role")), m.get("content")
            if rol and isinstance(texto, str) and texto.strip():
                await ctx.almacen.guardar_mensaje(
                    ctx.restaurante.id, ctx.telefono or "desconocido", "llamada", rol, texto
                )
    except Exception:
        logger.exception("No se pudo guardar la transcripción")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("voz.servidor:app", port=7860, log_level="warning")
