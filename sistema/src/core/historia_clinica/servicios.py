"""Historia clínica del paciente: quién la puede ver y cómo da acceso el paciente (E48, G29).

La historia clínica la ven, solo para leer, el médico tratante del paciente y los médicos
tratantes a los que el paciente les dio acceso. El paciente los elige de la lista de médicos
tratantes activos, varios a la vez, y no puede quitar un acceso. Cada acceso queda en el registro
de cambios del paciente (E43) y se le avisa al médico. La consulta de la historia clínica es de
E49.

Ninguna función hace commit: lo decide el controlador.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import contains_eager, joinedload

from src.core.auditoria import Accion, Entidad, registrar
from src.core.database import db
from src.core.historia_clinica.modelos import AccesoHistoriaClinica
from src.core.notificaciones import notificar
from src.core.pacientes.modelos import Paciente
from src.core.usuarios import roles
from src.core.usuarios.modelos import Medico, Usuario

# Cuántos médicos muestra la lista para dar acceso; para encontrar a otro, se busca.
MEDICOS_POR_BUSQUEDA = 50
# Campo con el que cada acceso queda en el registro de cambios del paciente.
CAMPO_DEL_REGISTRO = "acceso_historia_clinica"


class ErrorDeAcceso(Exception):
    """El acceso no se puede dar. El mensaje es para mostrarle al paciente."""


@dataclass(frozen=True)
class MedicoHabilitado:
    """Un médico que puede ver la historia clínica: el tratante o uno con acceso."""

    usuario: Usuario
    matricula: str
    es_tratante: bool
    # Cuándo le dio acceso el paciente; None para el médico tratante, que la ve siempre.
    desde: datetime | None = None

    @property
    def nombre(self) -> str:
        return self.usuario.nombre_completo


def link_de_la_historia(paciente: Paciente) -> str:
    """Ruta de la historia clínica del paciente en la vista del médico (E49)."""
    return f"/historias-clinicas/{paciente.id}"


def paciente_del_usuario(usuario: Usuario) -> Paciente | None:
    """La ficha del paciente logueado, o None si el usuario no tiene ficha."""
    consulta = sa.select(Paciente).where(Paciente.usuario_id == usuario.id)
    return db.session.scalars(consulta).one_or_none()


def medicos_habilitados(paciente: Paciente) -> list[MedicoHabilitado]:
    """E48.2: el médico tratante y, después, los médicos con acceso en el orden en que se dio."""
    tratante = paciente.medico_tratante
    consulta = (
        sa.select(AccesoHistoriaClinica)
        .where(AccesoHistoriaClinica.paciente_id == paciente.id)
        .options(joinedload(AccesoHistoriaClinica.medico).joinedload(Medico.usuario))
        .order_by(AccesoHistoriaClinica.dado_en, AccesoHistoriaClinica.id)
    )
    con_acceso = [
        MedicoHabilitado(
            usuario=acceso.medico.usuario,
            matricula=acceso.medico.matricula,
            es_tratante=False,
            desde=acceso.dado_en,
        )
        for acceso in db.session.scalars(consulta)
    ]
    return [
        MedicoHabilitado(usuario=tratante.usuario, matricula=tratante.matricula, es_tratante=True),
        *con_acceso,
    ]


def medicos_disponibles(
    paciente: Paciente, busqueda: str = "", limite: int = MEDICOS_POR_BUSQUEDA
) -> list[Medico]:
    """E48.3: los médicos tratantes activos a los que el paciente todavía puede darles acceso.

    No incluye a su médico tratante ni a los que ya tienen acceso. `busqueda` filtra por nombre,
    apellido o matrícula. Ordenados por apellido y nombre, hasta `limite`.
    """
    con_acceso = sa.select(AccesoHistoriaClinica.medico_id).where(
        AccesoHistoriaClinica.paciente_id == paciente.id
    )
    consulta = (
        sa.select(Medico)
        .join(Medico.usuario)
        .where(
            Usuario.rol_codigo == roles.MEDICO_TRATANTE,
            Usuario.activo,
            Medico.usuario_id != paciente.medico_tratante_id,
            Medico.usuario_id.not_in(con_acceso),
        )
        .options(contains_eager(Medico.usuario))
        .order_by(sa.func.lower(Usuario.apellido), sa.func.lower(Usuario.nombre), Medico.usuario_id)
        .limit(limite)
    )
    texto = (busqueda or "").strip()
    if texto:
        patron = f"%{_escapar(texto)}%"
        consulta = consulta.where(
            sa.or_(
                sa.func.concat(Usuario.nombre, " ", Usuario.apellido).ilike(patron, escape="\\"),
                sa.func.concat(Usuario.apellido, " ", Usuario.nombre).ilike(patron, escape="\\"),
                Medico.matricula.ilike(patron, escape="\\"),
            )
        )
    return list(db.session.scalars(consulta))


def dar_acceso(
    paciente: Paciente, medicos_ids: Iterable[int], usuario: Usuario
) -> list[AccesoHistoriaClinica]:
    """E48.4 y E48.5: da acceso a la historia clínica a los médicos elegidos y les avisa.

    `usuario` es quien da el acceso: el usuario del paciente. Cada acceso queda en el registro de
    cambios del paciente. Lanza ErrorDeAcceso, sin guardar ninguno, si quien lo pide no es el
    paciente, si no eligió ningún médico, si alguno no es un médico tratante activo, si es su
    médico tratante o si ya tenía acceso. Un médico elegido dos veces cuenta una. No hace commit.
    """
    if usuario.id != paciente.usuario_id:
        raise ErrorDeAcceso("Solo el paciente da acceso a su historia clínica.")
    ids = list(dict.fromkeys(medicos_ids))
    if not ids:
        raise ErrorDeAcceso("Elegí al menos un médico.")

    # Bloquea la ficha del paciente: dos pedidos a la vez no pueden dar el mismo acceso dos veces.
    db.session.execute(sa.select(Paciente.id).where(Paciente.id == paciente.id).with_for_update())
    medicos = {
        medico.usuario_id: medico
        for medico in db.session.scalars(
            sa.select(Medico).where(Medico.usuario_id.in_(ids)).options(joinedload(Medico.usuario))
        )
    }
    ya_tienen_acceso = set(
        db.session.scalars(
            sa.select(AccesoHistoriaClinica.medico_id).where(
                AccesoHistoriaClinica.paciente_id == paciente.id,
                AccesoHistoriaClinica.medico_id.in_(ids),
            )
        )
    )
    elegidos = []
    for medico_id in ids:
        medico = medicos.get(medico_id)
        if medico is None or not _es_medico_tratante_activo(medico.usuario):
            raise ErrorDeAcceso("Elegí médicos tratantes de la lista.")
        if medico_id == paciente.medico_tratante_id:
            raise ErrorDeAcceso(
                f"{medico.usuario.nombre_completo} es tu médico tratante: ya puede ver tu "
                "historia clínica."
            )
        if medico_id in ya_tienen_acceso:
            raise ErrorDeAcceso(f"Ya le diste acceso a {medico.usuario.nombre_completo}.")
        elegidos.append(medico)

    accesos = [
        AccesoHistoriaClinica(paciente_id=paciente.id, medico=medico, dado_por=usuario)
        for medico in elegidos
    ]
    db.session.add_all(accesos)
    db.session.flush()

    nombre_del_paciente = paciente.usuario.nombre_completo
    for acceso in accesos:
        registrar(
            Entidad.PACIENTE,
            paciente.id,
            usuario,
            Accion.MODIFICACION,
            {CAMPO_DEL_REGISTRO: (None, descripcion_del_medico(acceso.medico))},
            detalle="Acceso a la historia clínica",
        )
        notificar(
            acceso.medico.usuario,
            "Acceso a una historia clínica",
            f"{nombre_del_paciente} te dio acceso a su historia clínica. La podés consultar, "
            "solo para leerla, desde «Historias clínicas».",
            link_de_la_historia(paciente),
        )
    return accesos


def puede_ver(usuario: Usuario, paciente: Paciente) -> bool:
    """G29: si el usuario puede ver la historia clínica del paciente.

    Sí, si es un médico tratante activo y es el tratante del paciente o el paciente le dio acceso.
    """
    if not _es_medico_tratante_activo(usuario):
        return False
    if paciente.medico_tratante_id == usuario.id:
        return True
    consulta = sa.select(
        sa.exists().where(
            AccesoHistoriaClinica.paciente_id == paciente.id,
            AccesoHistoriaClinica.medico_id == usuario.id,
        )
    )
    return bool(db.session.scalar(consulta))


def descripcion_del_medico(medico: Medico) -> str:
    """Cómo queda el médico en el registro de cambios: nombre y matrícula."""
    return f"{medico.usuario.nombre_completo} (matrícula {medico.matricula})"


def _es_medico_tratante_activo(usuario: Usuario) -> bool:
    return usuario.activo and usuario.tiene_rol(roles.MEDICO_TRATANTE)


def _escapar(texto: str) -> str:
    """El texto para un LIKE: \\, % y _ se buscan como caracteres, no como comodines."""
    return texto.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
