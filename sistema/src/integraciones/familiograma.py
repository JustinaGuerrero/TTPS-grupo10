"""Generación del familiograma con la API del grupo de familiograma; ver docs/apis/familiograma.md.

Se llama con un POST a la URL base, con la clave en el header `x-api-key`, y devuelve el dibujo
como SVG (en base64 dentro del JSON). Esta función solo habla con la API: armar las personas a
partir del paciente es trabajo de src/core/pacientes/familiograma.py.
"""

import base64
import binascii
from collections.abc import Mapping, Sequence
from typing import Any

from flask import current_app

from src.integraciones.base import ClienteApi

NOMBRE = "Familiograma"
TIPO_DE_IMAGEN = "image/svg+xml"


def cliente_por_defecto() -> ClienteApi:
    clave = current_app.config.get("FAMILIOGRAMA_KEY")
    return ClienteApi(
        NOMBRE,
        current_app.config.get("FAMILIOGRAMA_URL"),
        headers={"x-api-key": clave} if clave else None,
        usar_mocks=bool(current_app.config.get("USE_MOCKS")),
    )


def generar(personas: Sequence[Mapping[str, Any]], *, cliente: ClienteApi | None = None) -> bytes:
    """El SVG del familiograma. `personas` incluye al paciente (parentesco 0) y a sus familiares."""
    if len(personas) < 2:
        raise ValueError("El familiograma requiere al paciente y al menos un familiar.")
    cliente = cliente or cliente_por_defecto()
    respuesta = cliente.post("", json={"personas": list(personas)}, mock="generar")
    imagen = respuesta.datos.get("imagen") if isinstance(respuesta.datos, dict) else None
    if not isinstance(imagen, dict) or imagen.get("tipo") != TIPO_DE_IMAGEN:
        raise cliente.formato_inesperado()
    try:
        contenido = base64.b64decode(imagen.get("base64"), validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise cliente.formato_inesperado() from None
    if not _es_un_svg_seguro(contenido):
        raise cliente.formato_inesperado()
    return contenido


def _es_un_svg_seguro(contenido: bytes) -> bool:
    """Un SVG sin scripts: el sistema lo muestra a los médicos, así que no se confía en el origen."""
    minuscula = contenido.lower()
    return b"<svg" in minuscula and b"<script" not in minuscula and b"javascript:" not in minuscula
