"""Modificación de los datos del paciente y de sus familiares (E42).

El médico tratante corrige nombre, apellido, fecha de nacimiento, teléfono, mail y DNI de uno de
sus pacientes, y agrega o quita familiares después del alta. Se valida con las mismas reglas del
alta (validar_datos_personales y validar_familiar de alta.py) y cada cambio queda en el registro
de cambios, en la misma transacción. Ninguna función hace commit ni cambia el estado del estudio:
tampoco recalcula pompe_urgente, que se mide al dar de alta el estudio (O14).

Después del commit, si cambiaron los familiares, el controlador llama a reintentar_familiograma.
Para que el reintento siga disponible si la API cae, agregar_familiar() y quitar_familiar() dejan
el familiograma pendiente (familiograma_path vacío).
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields

from sqlalchemy.exc import IntegrityError

from src.core.auditoria import Accion, Entidad, diferencias, registrar
from src.core.database import db
from src.core.pacientes.alta import (
    DatosDeFamiliar,
    cambios_de_familiar,
    crear_familiar,
    error_de_duplicado,
    validar_datos_personales,
    validar_familiar,
)
from src.core.pacientes.familiares import vincular_familiares
from src.core.pacientes.modelos import Familiar, Paciente
from src.core.usuarios import roles
from src.core.usuarios.alta import ErrorDeValidacion
from src.core.usuarios.modelos import Usuario

CAMPOS_EDITABLES = ("dni", "nombre", "apellido", "fecha_nacimiento", "telefono", "email")


@dataclass(frozen=True)
class DatosDePaciente:
    """Los datos que el médico puede corregir, como texto del formulario."""

    dni: str = ""
    nombre: str = ""
    apellido: str = ""
    fecha_nacimiento: str = ""
    telefono: str = ""
    email: str = ""

    @classmethod
    def desde(cls, valores: Mapping[str, str]) -> "DatosDePaciente":
        return cls(**{campo.name: (valores.get(campo.name) or "").strip() for campo in fields(cls)})

    @classmethod
    def de(cls, paciente: Paciente) -> "DatosDePaciente":
        """Los datos actuales del paciente: lo que muestra el formulario al abrirlo."""
        usuario = paciente.usuario
        return cls(
            dni=paciente.dni,
            nombre=usuario.nombre,
            apellido=usuario.apellido,
            fecha_nacimiento=paciente.fecha_nacimiento.isoformat(),
            telefono=usuario.telefono or "",
            email=usuario.email,
        )


def modificar_datos(
    paciente: Paciente, datos: DatosDePaciente, medico: Usuario
) -> dict[str, tuple[object, object]]:
    """E42.1 y E42.2: valida como el alta y guarda los datos que cambiaron.

    Devuelve los cambios, {campo: (valor anterior, valor nuevo)}; sin diferencias no guarda ni
    registra nada y devuelve un diccionario vacío. Si cambia el mail, cambia también el mail de
    ingreso del usuario paciente; si cambia el DNI, se vuelven a vincular sus familiares (G13).
    Lanza ErrorDeValidacion si el médico no es el tratante o si los datos no son válidos.
    """
    _exigir_medico_tratante(paciente, medico)
    errores: dict[str, str] = {}
    fecha = validar_datos_personales(datos, errores, paciente)
    if errores:
        raise ErrorDeValidacion(errores)

    usuario = paciente.usuario
    antes = {
        "dni": paciente.dni,
        "nombre": usuario.nombre,
        "apellido": usuario.apellido,
        "fecha_nacimiento": paciente.fecha_nacimiento,
        "telefono": usuario.telefono,
        "email": usuario.email,
    }
    despues = {
        "dni": datos.dni,
        "nombre": datos.nombre,
        "apellido": datos.apellido,
        "fecha_nacimiento": fecha,
        "telefono": datos.telefono,
        "email": datos.email,
    }
    cambios = diferencias(antes, despues, CAMPOS_EDITABLES)
    if not cambios:
        return {}

    try:
        with db.session.begin_nested():
            paciente.dni = datos.dni
            paciente.fecha_nacimiento = fecha
            usuario.nombre = datos.nombre
            usuario.apellido = datos.apellido
            usuario.telefono = datos.telefono
            usuario.email = datos.email
            db.session.flush()
            registrar(Entidad.PACIENTE, paciente.id, medico, Accion.MODIFICACION, cambios)
            if "dni" in cambios:
                vincular_familiares(paciente, medico)
    except IntegrityError as error:
        duplicado = error_de_duplicado(error)
        if duplicado is None:
            raise
        raise duplicado from error
    return cambios


def agregar_familiar(paciente: Paciente, datos: DatosDeFamiliar, medico: Usuario) -> Familiar:
    """E42.3 y E42.4: agrega un familiar con sus síntomas y diagnósticos, como en E09.

    Vincula al familiar si su DNI es el de un paciente (E09.7 y E09.8), registra el alta y deja
    el familiograma pendiente. Lanza ErrorDeValidacion con los errores del familiar
    (familiar_0_nombre, etc.) si no es válido.
    """
    _exigir_medico_tratante(paciente, medico)
    errores: dict[str, str] = {}
    diagnosticos = validar_familiar(datos, 0, errores)
    if errores:
        raise ErrorDeValidacion(errores)

    familiar = crear_familiar(paciente, datos, diagnosticos)
    db.session.flush()
    vincular_familiares(paciente, medico)
    registrar(Entidad.PACIENTE, paciente.id, medico, Accion.ALTA, cambios_de_familiar(familiar))
    _dejar_pendiente_el_familiograma(paciente, medico)
    return familiar


def quitar_familiar(paciente: Paciente, familiar_id: int, medico: Usuario) -> Familiar:
    """E42.3 y E42.4: quita un familiar del paciente, registra la baja y deja pendiente el
    familiograma. Lanza ErrorDeValidacion si el familiar no es de este paciente."""
    _exigir_medico_tratante(paciente, medico)
    familiar = db.session.get(Familiar, familiar_id)
    if familiar is None or familiar.paciente_id != paciente.id:
        raise ErrorDeValidacion({"familiar": "El familiar no es de este paciente."})

    cambios = {campo: (nuevo, None) for campo, (_, nuevo) in cambios_de_familiar(familiar).items()}
    registrar(Entidad.PACIENTE, paciente.id, medico, Accion.BAJA, cambios)
    paciente.familiares.remove(familiar)
    db.session.flush()
    _dejar_pendiente_el_familiograma(paciente, medico)
    return familiar


def _exigir_medico_tratante(paciente: Paciente, medico: Usuario) -> None:
    if not medico.tiene_rol(roles.MEDICO_TRATANTE) or paciente.medico_tratante_id != medico.id:
        raise ErrorDeValidacion(
            {"medico": "Solo el médico tratante del paciente puede modificar sus datos."}
        )


def _dejar_pendiente_el_familiograma(paciente: Paciente, medico: Usuario) -> None:
    """El PDF guardado ya no refleja a los familiares: queda pendiente hasta pedirlo de nuevo."""
    anterior = paciente.familiograma_path
    if anterior is None:
        return
    paciente.familiograma_path = None
    registrar(
        Entidad.PACIENTE,
        paciente.id,
        medico,
        Accion.MODIFICACION,
        {"familiograma_path": (anterior, None)},
    )
