"""Arma las personas que pide la API de familiograma a partir de un paciente y sus familiares.

La API pide nombre y apellido de cada persona. Son datos personales que salen del sistema hacia
otro grupo, así que solo se envía lo que el dibujo necesita: parentesco, nombre, apellido, síntomas
y diagnósticos. No se envían DNI, edad, sexo del paciente ni ningún dato de contacto.
"""

from src.core.pacientes.modelos import Familiar, Paciente
from src.core.pacientes.parentescos import (
    CODIGO_DEL_PACIENTE,
    PARENTESCOS_DE_LA_API,
    etiqueta,
)
from src.integraciones.base import ErrorDeIntegracion


def personas_para_la_api(paciente: Paciente) -> list[dict]:
    """El paciente (código 0) y sus familiares. Si algún parentesco no se puede dibujar, avisa."""
    sin_lado = [f for f in paciente.familiares if f.parentesco not in PARENTESCOS_DE_LA_API]
    if sin_lado:
        detalle = ", ".join(f"{f.nombre} ({etiqueta(f.parentesco)})" for f in sin_lado)
        raise ErrorDeIntegracion(
            "Familiograma",
            "Para dibujar el familiograma hay que elegir un parentesco que indique el lado "
            f"materno o paterno, o uno de la lista nueva. Revisá: {detalle}.",
        )
    usuario = paciente.usuario
    return [
        {
            "parentesco": CODIGO_DEL_PACIENTE,
            "nombre": usuario.nombre,
            "apellido": usuario.apellido,
            "sintomas": [_termino(fila.termino) for fila in paciente.sintomas],
            "diagnosticos": [
                _patologia(fila.patologia) for fila in paciente.diagnosticos_presuntivos
            ],
        },
        *(_familiar(f, usuario.apellido) for f in paciente.familiares),
    ]


def _familiar(familiar: Familiar, apellido_del_paciente: str) -> dict:
    codigo, sexo = PARENTESCOS_DE_LA_API[familiar.parentesco]
    nombre, apellido = separar_nombre(familiar.nombre, apellido_del_paciente)
    return {
        "parentesco": codigo,
        "nombre": nombre,
        "apellido": apellido,
        "sexo": sexo,
        "sintomas": [_termino(fila.termino) for fila in familiar.sintomas],
        "diagnosticos": [_patologia(fila.patologia) for fila in familiar.patologias],
    }


def separar_nombre(completo: str, apellido_por_defecto: str) -> tuple[str, str]:
    """«Eva Prueba» → («Eva», «Prueba»). Con una sola palabra, el apellido es el del paciente."""
    partes = completo.split()
    if len(partes) < 2:
        return (partes[0] if partes else completo, apellido_por_defecto)
    return " ".join(partes[:-1]), partes[-1]


def _termino(termino) -> dict:
    return {"codigo": termino.codigo, "nombre": termino.termino}


def _patologia(patologia) -> dict:
    return {"codigo": patologia.codigo_apigen, "nombre": patologia.nombre}
