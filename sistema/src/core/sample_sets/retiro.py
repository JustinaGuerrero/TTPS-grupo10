"""Programar el retiro del sample set con FedEx (E30 Programar retiro) y despacharlo cuando FedEx lo
retira (E31 Despachar sample set).

Con el sample set Pendiente de retiro (E29), el administrativo elige un día y una hora hábiles y el
sistema le manda a FedEx el día, la hora y el lugar del retiro (la dirección del laboratorio
central). FedEx da de alta el pedido y devuelve una URL donde se consulta el estado del retiro: el
sistema la guarda y pasa el sample set a Retiro programado. FedEx no llama al sistema.

Cada sample set es un paquete aparte: un retiro por sample set. Los estudios no cambian de estado
acá: siguen en Pendiente de envío hasta el despacho (E31).

E31 (G11): FedEx no avisa cuando retira. El sistema consulta la URL de estado de cada sample set en
Retiro programado: la tarea estado_retiros_fedex cada 30 minutos, de 9 a 19 en días hábiles
(consultar_retiros), y el administrativo a mano desde el detalle (consultar_retiro). Cuando el
pedido figura retirado, el sample set pasa a Despachado y sus estudios a En viaje a Corea. Un sample
set ya despachado no se vuelve a consultar.

Ninguna función hace commit: lo decide quien llama. Si FedEx falla no cambia nada.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, time

import sqlalchemy as sa
from flask import current_app

from src.core.auditoria import Accion, Entidad, registrar
from src.core.calendario import ZONA_HORARIA, ahora, es_dia_habil
from src.core.database import db
from src.core.estudios import EstadoEstudio, TransicionInvalida, cambiar_estado
from src.core.sample_sets.modelos import EstadoSampleSet, SampleSet
from src.core.sample_sets.servicios import ErrorDeSampleSet, muestras_de
from src.core.usuarios.modelos import Usuario
from src.integraciones import fedex
from src.integraciones.base import ErrorDeIntegracion

log = logging.getLogger(__name__)

# El retiro se programa de 9:00 a 17:59: a las 18:00 el laboratorio ya cierra.
PRIMERA_HORA = time(9, 0)
HORA_DE_CIERRE = time(18, 0)


def programar_retiro(
    sample_set: SampleSet, fecha_hora: datetime, administrativo: Usuario
) -> fedex.RetiroFedex:
    """E30.2 a E30.4: programa el retiro del sample set en `fecha_hora` y lo pasa a Retiro
    programado, con la URL de estado que devuelve FedEx.

    `fecha_hora` es la de Argentina (sin zona horaria, se toma como de acá). Lanza ErrorDeSampleSet
    si el sample set no está Pendiente de retiro, si el día no es hábil (lunes a viernes, sin
    feriados), si la hora no está entre las 9 y las 18 o no es futura, o si falta la dirección del
    laboratorio. Lanza ErrorDeIntegracion si FedEx falla o rechaza el pedido: en ese caso el sample
    set queda como estaba. No hace commit.
    """
    # Bloquea la fila: dos pedidos a la vez no dan de alta dos retiros del mismo paquete.
    db.session.refresh(sample_set, with_for_update=True)
    if sample_set.estado == EstadoSampleSet.RETIRO_PROGRAMADO:
        raise ErrorDeSampleSet(
            f"El sample set n.° {sample_set.id} ya tiene el retiro programado para el "
            f"{_formato(sample_set.retiro_programado_para)}."
        )
    if sample_set.estado != EstadoSampleSet.PENDIENTE_RETIRO:
        raise ErrorDeSampleSet(
            f"El sample set n.° {sample_set.id} está {sample_set.estado.nombre}: el retiro se "
            "programa con el sample set Pendiente de retiro."
        )

    momento = _en_argentina(fecha_hora).replace(second=0, microsecond=0)
    if not es_dia_habil(momento.date()):
        raise ErrorDeSampleSet(
            "El retiro se programa de lunes a viernes, y no en feriados: elegí otro día."
        )
    if not PRIMERA_HORA <= momento.time() < HORA_DE_CIERRE:
        raise ErrorDeSampleSet("El retiro se programa de 9 a 18 h: elegí otra hora.")
    if momento <= ahora():
        raise ErrorDeSampleSet("El día y la hora del retiro tienen que ser futuros.")
    lugar = (current_app.config.get("LABORATORIO_DIRECCION") or "").strip()
    if not lugar:
        raise ErrorDeSampleSet(
            "Falta configurar la dirección del laboratorio (LABORATORIO_DIRECCION): "
            "es el lugar del retiro."
        )

    retiro = fedex.programar_retiro(momento.date(), momento.time(), lugar)

    estado_anterior = sample_set.estado
    sample_set.estado = EstadoSampleSet.RETIRO_PROGRAMADO
    sample_set.retiro_programado_para = momento
    sample_set.retiro_programado_en = ahora()
    sample_set.retiro_programado_por = administrativo.id
    sample_set.url_estado_retiro = retiro.url_estado
    db.session.flush()
    registrar(
        Entidad.SAMPLE_SET,
        sample_set.id,
        administrativo,
        Accion.MODIFICACION,
        {
            "estado": (estado_anterior.nombre, EstadoSampleSet.RETIRO_PROGRAMADO.nombre),
            "retiro_programado_para": (None, _formato(momento)),
            "url_estado_retiro": (None, retiro.url_estado),
        },
        detalle=f"Retiro de FedEx {retiro.id} programado para el {_formato(momento)}.",
    )
    return retiro


@dataclass
class ConsultaDeRetiros:
    """Lo que hizo una corrida de la tarea: los ids despachados y los que no se pudieron consultar."""

    despachados: list[int] = field(default_factory=list)
    con_error: list[int] = field(default_factory=list)


def consultar_retiros() -> ConsultaDeRetiros:
    """E31 y G11: consulta en FedEx el estado de cada sample set en Retiro programado y despacha los
    que figuran retirados. Corre cada 30 minutos, de 9 a 19 en días hábiles (tarea
    estado_retiros_fedex); si hoy es feriado no hace nada.

    Cada sample set va en su propio punto de guardado: si FedEx falla con uno, ese sigue en Retiro
    programado (lo vuelve a consultar la próxima corrida) y se siguen los demás. No hace commit.
    """
    consulta = ConsultaDeRetiros()
    if not es_dia_habil(ahora().date()):
        return consulta
    programados = db.session.scalars(
        sa.select(SampleSet)
        .where(SampleSet.estado == EstadoSampleSet.RETIRO_PROGRAMADO)
        .order_by(SampleSet.id)
    ).all()
    for sample_set in programados:
        sample_set_id = sample_set.id
        try:
            with db.session.begin_nested():
                if consultar_retiro(sample_set) == fedex.ESTADO_RETIRADO:
                    consulta.despachados.append(sample_set_id)
        except (ErrorDeIntegracion, ErrorDeSampleSet, TransicionInvalida) as error:
            log.warning(
                "No se pudo consultar el retiro del sample set %s: %s", sample_set_id, error
            )
            consulta.con_error.append(sample_set_id)
    return consulta


def consultar_retiro(sample_set: SampleSet, usuario: Usuario | None = None) -> str | None:
    """E31.2 a E31.4: consulta la URL de estado del retiro y, si FedEx dice que lo retiró, despacha
    el sample set. Devuelve el estado que informó FedEx, o None si no se consultó porque el sample
    set no está en Retiro programado (uno despachado no se vuelve a consultar, G11).

    `usuario` es el administrativo que consulta a mano; None si es la tarea. Lanza
    ErrorDeIntegracion si FedEx no responde: el sample set queda como estaba. No hace commit.
    """
    if sample_set.estado != EstadoSampleSet.RETIRO_PROGRAMADO:
        return None
    if not sample_set.url_estado_retiro:
        raise ErrorDeSampleSet(
            f"El sample set n.° {sample_set.id} no tiene la URL de estado del retiro de FedEx."
        )
    estado = fedex.estado_retiro(sample_set.url_estado_retiro, ahora=ahora())
    if estado != fedex.ESTADO_RETIRADO:
        return estado
    # Bloquea la fila y relee el estado: la tarea y el administrativo no lo despachan dos veces.
    db.session.refresh(sample_set, with_for_update=True)
    if sample_set.estado != EstadoSampleSet.RETIRO_PROGRAMADO:
        return estado
    _despachar(sample_set, usuario)
    return estado


def _despachar(sample_set: SampleSet, usuario: Usuario | None) -> None:
    """E31.3 y E31.4: el sample set pasa a Despachado y todos sus estudios a En viaje a Corea, con
    el registro de cambios en la misma transacción. No hace commit."""
    momento = ahora()
    sample_set.estado = EstadoSampleSet.DESPACHADO
    sample_set.despachado_en = momento
    for muestra in muestras_de(sample_set):
        cambiar_estado(
            muestra.estudio,
            EstadoEstudio.EN_VIAJE_COREA,
            usuario,
            motivo=f"FedEx retiró el sample set n.° {sample_set.id}",
        )
    registrar(
        Entidad.SAMPLE_SET,
        sample_set.id,
        usuario,
        Accion.MODIFICACION,
        {
            "estado": (EstadoSampleSet.RETIRO_PROGRAMADO.nombre, EstadoSampleSet.DESPACHADO.nombre),
            "despachado_en": (None, _formato(momento)),
        },
        detalle="FedEx retiró el sample set: figura retirado en la URL de estado del retiro.",
    )


def _en_argentina(fecha_hora: datetime) -> datetime:
    if fecha_hora.tzinfo is None:
        return fecha_hora.replace(tzinfo=ZONA_HORARIA)
    return fecha_hora.astimezone(ZONA_HORARIA)


def _formato(momento: datetime | None) -> str:
    return momento.astimezone(ZONA_HORARIA).strftime("%d/%m/%Y %H:%M") if momento else ""
