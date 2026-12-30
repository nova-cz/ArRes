"""Datos con los que trabaja el agente: restaurante, reglas y reservas."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

# Estados de una reserva. "pendiente" y "escalada" esperan a una persona del equipo.
PENDIENTE = "pendiente"  # cumple las reglas; solo falta que alguien la apruebe
ESCALADA = "escalada"  # necesita criterio humano (grupo grande, queja, petición especial)
CONFIRMADA = "confirmada"
RECHAZADA = "rechazada"
CANCELADA = "cancelada"
LLEGO = "llego"  # el equipo marca que el cliente ya está en su mesa
NO_LLEGO = "no_llego"  # pasó la tolerancia y no llegó: la mesa se libera

# Estas reservas ocupan lugar: así nunca se promete la misma mesa dos veces.
# Las escaladas no: son una petición, y si ocuparan, pedir "mesa para 200" cerraría el
# restaurante hasta que alguien la revisara. Ocupan lugar cuando el equipo las aprueba.
ESTADOS_QUE_OCUPAN = (PENDIENTE, CONFIRMADA, LLEGO)

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


@dataclass
class Reglas:
    """Reglas de la casa. El equipo las cambia desde el panel."""

    # Horario por día de la semana (0 = lunes ... 6 = domingo): lista de turnos [abre, cierra].
    horario: dict[int, list[tuple[str, str]]]
    duracion_min: int = 90  # cuánto dura una mesa ocupada
    intervalo_min: int = 30  # cada cuánto se ofrecen horarios (13:00, 13:30...)
    cupo_personas: int = 60  # personas con reserva al mismo tiempo (solo si no hay mesas)
    max_personas: int = 8  # más que esto es "grupo grande": lo decide una persona
    anticipacion_min: int = 60  # minutos mínimos entre ahora y la reserva
    dias_max_adelanto: int = 30
    # Reservas de hasta este número de personas se confirman en la misma llamada.
    # 0 = todo espera a que el equipo apruebe (modo supervisado).
    auto_aprobar_hasta: int = 8
    minutos_alerta: int = 10  # el panel marca en rojo si nadie aprueba en este tiempo
    tolerancia_min: int = 15  # minutos de espera; después el equipo puede marcar "no llegó"
    max_faltas: int = 2  # con estas inasistencias, la reserva ya no se confirma sola
    max_activas: int = 2  # reservas próximas por teléfono; si quiere más, lo ve el equipo


@dataclass
class Conocimiento:
    """Lo que el equipo configura en la sección "Agente" del panel."""

    nombre_agente: str = "Sofi"
    voz: str = ""
    tono: str = "calido"  # calido | formal
    saludo: str = ""
    sobre_negocio: str = ""
    platillos: list[dict] = field(default_factory=list)  # solo los disponibles
    faqs: list[dict] = field(default_factory=list)
    promociones: list[dict] = field(default_factory=list)  # texto, termina (AAAA-MM-DD o None)


@dataclass
class Restaurante:
    id: str
    nombre: str
    zona_horaria: str = "America/Mexico_City"
    direccion: str = ""
    telefono_agente: str = ""  # número de Twilio al que se desvían las llamadas
    whatsapp_phone_number_id: str = ""  # identificador del número en WhatsApp Cloud API
    info: str = ""  # menú, estacionamiento, FAQs... texto libre que el agente puede citar


@dataclass
class Reserva:
    restaurante_id: str
    nombre: str
    telefono: str
    personas: int
    inicio: datetime | None  # vacío solo en casos escalados que no son de una fecha concreta
    fin: datetime | None
    estado: str = PENDIENTE
    canal: str = "llamada"
    notas: str = ""
    motivo_escalada: str = ""
    id: str = ""
    creado_en: datetime | None = None
    recursos: list[str] = field(default_factory=list)  # mesas apartadas; vacío = sin mesa
    extra: dict = field(default_factory=dict)


@dataclass
class Recurso:
    """Lo que se aparta a cierta hora: hoy una mesa; en otro giro, un sillón o un barbero."""

    id: str
    nombre: str
    capacidad: int = 4
    zona: str = ""
    se_une: bool = True  # se puede juntar con otra de su misma zona
    para_agente: bool = True  # False = ArRES no la aparta (para quien llega sin reserva)
    orden: int = 0
    ocupado_desde: datetime | None = None  # vacío = nadie sentado
