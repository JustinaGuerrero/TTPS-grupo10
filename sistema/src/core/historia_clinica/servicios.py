"""Historia clínica del paciente: quién la puede ver, cómo da acceso el paciente (E48) y cómo la
consulta el médico (E49), según G29.

La historia clínica la ven, solo para leer, el médico tratante del paciente y los médicos
tratantes a los que el paciente les dio acceso. El paciente los elige de la lista de médicos
tratantes activos, varios a la vez, y no puede quitar un acceso. Cada acceso queda en el registro
de cambios del paciente (E43) y se le avisa al médico.

Ninguna función hace commit: lo decide el controlador.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import contains_eager, joinedload, selectinload

from src.core.auditoria import Accion, Entidad, registrar
from src.core.database import db
from src.core.estudios.analisis_patologias import AnalisisPatologia
from src.core.estudios.modelos import Analisis, Estudio
from src.core.historia_clinica.modelos import AccesoHistoriaClinica
from src.core.notificaciones import notificar
from src.core.pacientes.modelos import DiagnosticoPresuntivo, Familiar, Paciente, PacienteSintoma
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


@dataclass(frozen=True)
class PacienteVisible:
    """E49.1: un paciente cuya historia clínica puede ver el médico."""

    paciente: Paciente
    # True si es su paciente; False si el paciente le dio acceso.
    es_propio: bool
    # Desde cuándo tiene acceso; None para sus propios pacientes.
    desde: datetime | None = None


@dataclass(frozen=True)
class AnalisisDeLaHistoria:
    """Un análisis del estudio con el resultado de cada patología."""

    analisis: Analisis
    patologias: list[AnalisisPatologia]


@dataclass(frozen=True)
class HistoriaClinica:
    """E49.3 y E49.4: todo lo que se muestra de la historia clínica del paciente."""

    paciente: Paciente
    # El estudio del paciente (hay uno solo, O20), o None si todavía no tiene.
    estudio: Estudio | None
    analisis: list[AnalisisDeLaHistoria]
    # Estudio de cada familiar que es paciente del laboratorio, por id del familiar.
    estudios_de_familiares: dict[int, Estudio]
    medicos: list[MedicoHabilitado]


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


def pacientes_visibles(medico: Usuario, busqueda: str = "") -> list[PacienteVisible]:
    """E49.1: los pacientes del médico y los que le dieron acceso, por apellido y nombre.

    `busqueda` filtra por nombre, apellido o DNI. Un usuario que no es médico tratante activo no
    ve ninguno.
    """
    if not _es_medico_tratante_activo(medico):
        return []
    acceso = (
        sa.select(AccesoHistoriaClinica.paciente_id, AccesoHistoriaClinica.dado_en)
        .where(AccesoHistoriaClinica.medico_id == medico.id)
        .subquery()
    )
    consulta = (
        sa.select(Paciente, acceso.c.dado_en)
        .join(Paciente.usuario)
        .outerjoin(acceso, acceso.c.paciente_id == Paciente.id)
        .where(sa.or_(Paciente.medico_tratante_id == medico.id, acceso.c.paciente_id.is_not(None)))
        .options(contains_eager(Paciente.usuario))
        .order_by(sa.func.lower(Usuario.apellido), sa.func.lower(Usuario.nombre), Paciente.id)
    )
    texto = (busqueda or "").strip()
    if texto:
        patron = f"%{_escapar(texto)}%"
        consulta = consulta.where(
            sa.or_(
                Paciente.dni.ilike(patron, escape="\\"),
                sa.func.concat(Usuario.nombre, " ", Usuario.apellido).ilike(patron, escape="\\"),
                sa.func.concat(Usuario.apellido, " ", Usuario.nombre).ilike(patron, escape="\\"),
            )
        )
    return [
        PacienteVisible(
            paciente=paciente,
            es_propio=paciente.medico_tratante_id == medico.id,
            desde=None if paciente.medico_tratante_id == medico.id else dado_en,
        )
        for paciente, dado_en in db.session.execute(consulta)
    ]


def buscar_paciente(paciente_id: int) -> Paciente | None:
    """El paciente con sus datos clínicos y familiares, para la historia clínica."""
    consulta = (
        sa.select(Paciente)
        .where(Paciente.id == paciente_id)
        .options(
            joinedload(Paciente.usuario),
            selectinload(Paciente.sintomas).joinedload(PacienteSintoma.termino),
            selectinload(Paciente.diagnosticos_presuntivos).joinedload(
                DiagnosticoPresuntivo.patologia
            ),
            selectinload(Paciente.familiares).options(
                selectinload(Familiar.sintomas), selectinload(Familiar.patologias)
            ),
        )
    )
    return db.session.scalars(consulta).one_or_none()


def historia_de(paciente: Paciente) -> HistoriaClinica:
    """E49.3 y E49.4: los datos, el estudio con sus análisis y resultados, los familiares y los
    médicos que pueden ver la historia clínica. Solo lee."""
    estudio = db.session.scalars(
        sa.select(Estudio).where(Estudio.paciente_id == paciente.id).order_by(Estudio.id)
    ).first()
    analisis = []
    if estudio is not None:
        for fila in estudio.analisis:
            patologias = db.session.scalars(
                sa.select(AnalisisPatologia)
                .where(AnalisisPatologia.analisis_id == fila.id)
                .options(joinedload(AnalisisPatologia.patologia))
                .order_by(AnalisisPatologia.patologia_id)
            ).all()
            analisis.append(AnalisisDeLaHistoria(fila, list(patologias)))
    vinculados = {
        familiar.paciente_vinculado_id: familiar.id
        for familiar in paciente.familiares
        if familiar.paciente_vinculado_id is not None
    }
    estudios_de_familiares = {}
    if vinculados:
        for otro in db.session.scalars(
            sa.select(Estudio).where(Estudio.paciente_id.in_(vinculados))
        ):
            estudios_de_familiares[vinculados[otro.paciente_id]] = otro
    return HistoriaClinica(
        paciente=paciente,
        estudio=estudio,
        analisis=analisis,
        estudios_de_familiares=estudios_de_familiares,
        medicos=medicos_habilitados(paciente),
    )


def analisis_del_paciente(paciente: Paciente, analisis_id: int) -> Analisis | None:
    """El análisis, solo si es del estudio del paciente."""
    consulta = (
        sa.select(Analisis)
        .join(Analisis.estudio)
        .where(Analisis.id == analisis_id, Estudio.paciente_id == paciente.id)
    )
    return db.session.scalars(consulta).one_or_none()


def descripcion_del_medico(medico: Medico) -> str:
    """Cómo queda el médico en el registro de cambios: nombre y matrícula."""
    return f"{medico.usuario.nombre_completo} (matrícula {medico.matricula})"


def _es_medico_tratante_activo(usuario: Usuario) -> bool:
    return usuario.activo and usuario.tiene_rol(roles.MEDICO_TRATANTE)


def _escapar(texto: str) -> str:
    """El texto para un LIKE: \\, % y _ se buscan como caracteres, no como comodines."""
    return texto.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
