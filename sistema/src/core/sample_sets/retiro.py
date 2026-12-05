"""Programar el retiro del sample set con FedEx (E30 Programar retiro).

Con el sample set Pendiente de retiro (E29), el administrativo elige un día y una hora hábiles y el
sistema le manda a FedEx el día, la hora y el lugar del retiro (la dirección del laboratorio
central). FedEx da de alta el pedido y devuelve una URL donde se consulta el estado del retiro: el
sistema la guarda y pasa el sample set a Retiro programado. FedEx no llama al sistema.

Cada sample set es un paquete aparte: un retiro por sample set. Los estudios no cambian de estado
acá: siguen en Pendiente de envío hasta el despacho (E31).

programar_retiro() no hace commit: lo decide quien llama. Si FedEx falla no cambia nada.
"""

from datetime import datetime, time

from flask import current_app

from src.core.auditoria import Accion, Entidad, registrar
from src.core.calendario import ZONA_HORARIA, ahora, es_dia_habil
from src.core.database import db
from src.core.sample_sets.modelos import EstadoSampleSet, SampleSet
from src.core.sample_sets.servicios import ErrorDeSampleSet
from src.core.usuarios.modelos import Usuario
from src.integraciones import fedex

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


def _en_argentina(fecha_hora: datetime) -> datetime:
    if fecha_hora.tzinfo is None:
        return fecha_hora.replace(tzinfo=ZONA_HORARIA)
    return fecha_hora.astimezone(ZONA_HORARIA)


def _formato(momento: datetime | None) -> str:
    return momento.astimezone(ZONA_HORARIA).strftime("%d/%m/%Y %H:%M") if momento else ""
