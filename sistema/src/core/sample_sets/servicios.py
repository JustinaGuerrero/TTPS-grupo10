"""Reglas para armar el sample set (E28).

Las muestras que llegan al laboratorio central se juntan en el sample set en armado. Se cierra con
10 muestras, o antes si entra un Pompe urgente, y sus estudios pasan a Pendiente de autorización
ministerial.

agregar_muestra(muestra) es el punto de entrada: la llama la llegada al laboratorio central (E26).
Trabaja dentro de la transacción de quien llama y no hace commit. Si cerró el sample set lo
devuelve: quien llama hace commit y recién después pide la autorización ministerial (E29), para que
la llamada al Ministerio no quede dentro de una transacción que se puede revertir.

Cada cambio del sample set (alta, muestra agregada, cierre) queda en el registro de cambios (E43).
"""

from dataclasses import dataclass, replace

import sqlalchemy as sa

from src.core.auditoria import Accion, Entidad, registrar
from src.core.calendario import ahora
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio, cambiar_estado
from src.core.muestras.modelos import Muestra
from src.core.paginacion import Pagina, paginar
from src.core.sample_sets.modelos import EstadoSampleSet, SampleSet
from src.core.usuarios.modelos import Usuario

MAXIMO_DE_MUESTRAS = 10
SAMPLE_SETS_POR_PAGINA = 20


class ErrorDeSampleSet(ValueError):
    """La muestra no puede entrar al sample set; el mensaje se muestra al usuario."""


@dataclass(frozen=True)
class FilaDeSampleSet:
    """Un sample set con lo que muestra el listado del administrativo."""

    sample_set: SampleSet
    cantidad: int
    pompe_urgente: bool


def en_armado() -> SampleSet | None:
    """El sample set en armado, bloqueado hasta el commit; None si no hay ninguno.

    El bloqueo hace que dos llegadas al mismo tiempo agreguen sus muestras una después de la
    otra, sobre la cantidad que dejó la primera.
    """
    consulta = (
        sa.select(SampleSet).where(SampleSet.estado == EstadoSampleSet.EN_ARMADO).with_for_update()
    )
    return db.session.scalar(consulta)


def muestras_de(sample_set: SampleSet) -> list[Muestra]:
    """Las muestras del sample set, en el orden en que entraron."""
    consulta = sa.select(Muestra).where(Muestra.sample_set_id == sample_set.id).order_by(Muestra.id)
    return list(db.session.scalars(consulta))


def tiene_pompe_urgente(sample_set: SampleSet) -> bool:
    consulta = (
        sa.select(Muestra.id)
        .join(Estudio, Muestra.estudio_id == Estudio.id)
        .where(Muestra.sample_set_id == sample_set.id, Estudio.pompe_urgente.is_(True))
        .limit(1)
    )
    return db.session.scalar(consulta) is not None


def agregar_muestra(muestra: Muestra, usuario: Usuario | None = None) -> SampleSet | None:
    """E28.1 a E28.5: agrega la muestra al sample set en armado y lo cierra si corresponde.

    Si no hay un sample set en armado, abre uno. Lo cierra al llegar a 10 muestras o en cuanto
    contiene un Pompe urgente (E28.4). Devuelve el sample set si lo cerró, o None si sigue en
    armado. `usuario` es quien registró la llegada (el transportista); None si fue el sistema.

    Lanza ErrorDeSampleSet si el estudio de la muestra no está En laboratorio central, si la
    muestra ya está en un sample set o si es una muestra que no sirve (E27). No hace commit.
    """
    estudio = muestra.estudio
    if muestra.sample_set_id is not None:
        raise ErrorDeSampleSet(
            f"La muestra del estudio {estudio.codigo} ya está en el sample set "
            f"n.° {muestra.sample_set_id}."
        )
    if muestra.insuficiente_motivo is not None:
        raise ErrorDeSampleSet(
            f"La muestra del estudio {estudio.codigo} no sirve: hace falta una nueva extracción."
        )
    if estudio.estado != EstadoEstudio.EN_LABORATORIO_CENTRAL:
        raise ErrorDeSampleSet(
            f"El estudio {estudio.codigo} está {estudio.estado.nombre}: solo entran al sample set "
            "las muestras En laboratorio central."
        )

    sample_set = en_armado()
    if sample_set is None:
        sample_set = SampleSet(estado=EstadoSampleSet.EN_ARMADO)
        db.session.add(sample_set)
        db.session.flush()
        registrar(
            Entidad.SAMPLE_SET,
            sample_set.id,
            usuario,
            Accion.ALTA,
            {"estado": (None, EstadoSampleSet.EN_ARMADO.nombre)},
        )

    anteriores = len(muestras_de(sample_set))
    muestra.sample_set_id = sample_set.id
    db.session.flush()
    registrar(
        Entidad.SAMPLE_SET,
        sample_set.id,
        usuario,
        Accion.MODIFICACION,
        {"muestras": (anteriores, anteriores + 1)},
        detalle=f"Entra la muestra del estudio {estudio.codigo}.",
    )

    if anteriores + 1 >= MAXIMO_DE_MUESTRAS:
        cerrar(sample_set, usuario, f"Llegó a {MAXIMO_DE_MUESTRAS} muestras.")
        return sample_set
    if estudio.pompe_urgente or tiene_pompe_urgente(sample_set):
        cerrar(sample_set, usuario, "Tiene un Pompe urgente: se cierra sin esperar a 10 muestras.")
        return sample_set
    return None


def cerrar(
    sample_set: SampleSet, usuario: Usuario | None = None, motivo: str | None = None
) -> None:
    """E28.3 a E28.5: cierra el sample set y pasa sus estudios a Pendiente de autorización
    ministerial, todo en la transacción de quien llama.

    Lanza ErrorDeSampleSet si el sample set no está en armado o no tiene muestras. No hace commit.
    """
    if sample_set.estado != EstadoSampleSet.EN_ARMADO:
        raise ErrorDeSampleSet(
            f"El sample set n.° {sample_set.id} está {sample_set.estado.nombre}: "
            "solo se cierra uno en armado."
        )
    muestras = muestras_de(sample_set)
    if not muestras:
        raise ErrorDeSampleSet(f"El sample set n.° {sample_set.id} no tiene muestras.")

    sample_set.estado = EstadoSampleSet.CERRADO
    sample_set.cerrado_en = ahora()
    for muestra in muestras:
        cambiar_estado(
            muestra.estudio,
            EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL,
            usuario,
            motivo=f"Se cerró el sample set n.° {sample_set.id}",
        )
    registrar(
        Entidad.SAMPLE_SET,
        sample_set.id,
        usuario,
        Accion.MODIFICACION,
        {"estado": (EstadoSampleSet.EN_ARMADO.nombre, EstadoSampleSet.CERRADO.nombre)},
        detalle=motivo,
    )


def buscar(sample_set_id: int) -> SampleSet | None:
    return db.session.get(SampleSet, sample_set_id)


def listar(pagina: int = 1, estado: EstadoSampleSet | None = None) -> Pagina[FilaDeSampleSet]:
    """Los sample sets, del más nuevo al más viejo, con su cantidad de muestras y si tienen un
    Pompe urgente. Con `estado`, solo los que están en ese estado (E30.1: los pendientes de
    retiro)."""
    consulta = sa.select(SampleSet).order_by(SampleSet.id.desc())
    if estado is not None:
        consulta = consulta.where(SampleSet.estado == estado)
    resultado = paginar(consulta, pagina, SAMPLE_SETS_POR_PAGINA)
    ids = [sample_set.id for sample_set in resultado.items]
    conteo = sa.select(
        Muestra.sample_set_id,
        sa.func.count(Muestra.id),
        sa.func.bool_or(Estudio.pompe_urgente),
    )
    conteo = (
        conteo.join(Estudio, Muestra.estudio_id == Estudio.id)
        .where(Muestra.sample_set_id.in_(ids))
        .group_by(Muestra.sample_set_id)
    )
    por_id = {fila[0]: (fila[1], bool(fila[2])) for fila in db.session.execute(conteo)}
    filas = [FilaDeSampleSet(s, *por_id.get(s.id, (0, False))) for s in resultado.items]
    return replace(resultado, items=filas)
