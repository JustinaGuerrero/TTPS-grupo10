"""Cliente del Ministerio de Salud (E29 Solicitar autorización ministerial).

El Ministerio autoriza que las muestras de un sample set salgan del país hacia el laboratorio de
Corea. Recibe el CCB (el Excel con los pacientes del sample set) y devuelve el PDF de
autorización. Todavía no hay contrato: este cliente sigue el borrador de docs/apis/ministerio.md.

Función que usa el sistema:

- autorizar(ccb, sample_set_id) → Autorizacion(numero, pdf)

Lanza ErrorDeIntegracion (src/integraciones/base.py) con un mensaje para mostrar si el Ministerio
no responde, rechaza el pedido o devuelve algo fuera del borrador. Con USE_MOCKS=1 responde con
tests/fixtures/apis/ministerio/autorizar.json.

Si no se pasa `cliente=`, se arma con MINISTERIO_URL, MINISTERIO_KEY y USE_MOCKS.
"""

import base64
import binascii
from dataclasses import dataclass

from flask import current_app

from src.integraciones.base import ClienteApi

NOMBRE = "Ministerio"


@dataclass(frozen=True)
class Autorizacion:
    """La autorización del Ministerio: su número y el PDF firmado."""

    numero: str
    pdf: bytes


def cliente_por_defecto() -> ClienteApi:
    config = current_app.config
    clave = config.get("MINISTERIO_KEY") or ""
    return ClienteApi(
        NOMBRE,
        config.get("MINISTERIO_URL"),
        headers={"x-api-key": clave} if clave else {},
        usar_mocks=bool(config.get("USE_MOCKS")),
    )


def autorizar(
    ccb: bytes, sample_set_id: int, cantidad: int, *, cliente: ClienteApi | None = None
) -> Autorizacion:
    """E29.2 y E29.3: manda el CCB y devuelve la autorización con su PDF."""
    if not ccb:
        raise ValueError("Falta el CCB.")
    cliente = cliente or cliente_por_defecto()
    respuesta = cliente.post(
        "autorizaciones",
        json={
            "laboratorio": "Laboratorio central",
            "sample_set": sample_set_id,
            "cantidad_de_pacientes": cantidad,
            "ccb_base64": base64.b64encode(ccb).decode("ascii"),
        },
        mock="autorizar",
    )
    datos = respuesta.datos
    try:
        numero = str(datos["numero"]).strip()
        pdf = base64.b64decode(datos["pdf_base64"], validate=True)
    except (KeyError, TypeError, ValueError, binascii.Error):
        raise cliente.formato_inesperado() from None
    if not numero or not pdf.startswith(b"%PDF"):
        raise cliente.formato_inesperado()
    return Autorizacion(numero=numero, pdf=pdf)
