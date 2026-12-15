"""Ministerio de Salud (E29 Solicitar autorización ministerial), simulado dentro del sistema.

El Ministerio autoriza que las muestras de un sample set salgan del país hacia el laboratorio de
Corea. No hay API: el sistema lee los pacientes del CCB (el Excel del sample set), genera el número
de autorización y arma el PDF con reportlab, como el PDF del cupón. Ver docs/apis/ministerio.md.

Funciones que usa el sistema:

- autorizar(ccb, sample_set_id, cantidad) → Autorizacion(numero, pdf)
- numero_de_autorizacion(sample_set_id) → el número que lleva la autorización del sample set

Si la simulación falla (el CCB no se puede leer, no tiene pacientes, no coincide con `cantidad` o
no se puede armar el PDF) lanza ErrorDeIntegracion (src/integraciones/base.py): G8 sigue igual, el
sample set queda Cerrado y se puede reintentar.
"""

import io
import logging
from dataclasses import dataclass
from datetime import date, datetime

from openpyxl import load_workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from src.core.calendario import hoy
from src.integraciones.base import ErrorDeIntegracion

NOMBRE = "Ministerio"

# Columnas del CCB, en orden (las mismas que arma generar_ccb). La primera fila es el encabezado.
COLUMNAS = ("Código del estudio", "DNI", "Nombre", "Apellido", "Fecha de nacimiento")

Paciente = tuple[str, ...]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Autorizacion:
    """La autorización del Ministerio: su número y el PDF."""

    numero: str
    pdf: bytes


def autorizar(ccb: bytes, sample_set_id: int, cantidad: int) -> Autorizacion:
    """E29.2 y E29.3: lee el CCB y devuelve la autorización con su PDF."""
    if not ccb:
        raise ValueError("Falta el CCB.")
    try:
        pacientes = _leer_pacientes(ccb)
        if not pacientes:
            raise ValueError("El CCB no tiene pacientes.")
        if len(pacientes) != cantidad:
            raise ValueError(
                f"El CCB tiene {len(pacientes)} pacientes y el sample set {cantidad} muestras."
            )
        numero = numero_de_autorizacion(sample_set_id)
        pdf = _pdf_de_autorizacion(numero, sample_set_id, pacientes)
    except Exception as error:
        log.warning(
            "No se pudo simular la autorización del sample set %s: %s", sample_set_id, error
        )
        raise ErrorDeIntegracion(
            NOMBRE,
            "No se pudo generar la autorización ministerial. Probá de nuevo en unos minutos.",
        ) from error
    return Autorizacion(numero=numero, pdf=pdf)


def numero_de_autorizacion(sample_set_id: int) -> str:
    """AUT-<año>-<id del sample set con 6 dígitos>. Un reintento da el mismo número."""
    return f"AUT-{hoy().year}-{sample_set_id:06d}"


def _leer_pacientes(ccb: bytes) -> list[Paciente]:
    libro = load_workbook(io.BytesIO(ccb), read_only=True, data_only=True)
    try:
        filas = libro.active.iter_rows(min_row=2, max_col=len(COLUMNAS), values_only=True)
        return [
            tuple(_texto(celda) for celda in fila)
            for fila in filas
            if any(celda not in (None, "") for celda in fila)
        ]
    finally:
        libro.close()


def _texto(celda) -> str:
    if celda is None:
        return ""
    if isinstance(celda, (datetime, date)):
        return celda.strftime("%d/%m/%Y")
    if isinstance(celda, float) and celda.is_integer():
        return str(int(celda))
    return str(celda).strip()


def _pdf_de_autorizacion(numero: str, sample_set_id: int, pacientes: list[Paciente]) -> bytes:
    estilos = getSampleStyleSheet()
    salida = io.BytesIO()
    documento = SimpleDocTemplate(
        salida,
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        title=f"Autorización {numero}",
    )
    tabla = Table([COLUMNAS, *pacientes], repeatRows=1)
    tabla.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
            ]
        )
    )
    documento.build(
        [
            Paragraph("Ministerio de Salud", estilos["Title"]),
            Paragraph("Autorización de salida de muestras", estilos["Heading2"]),
            Paragraph(f"Número de autorización: <b>{numero}</b>", estilos["Normal"]),
            Paragraph(f"Fecha: {hoy():%d/%m/%Y}", estilos["Normal"]),
            Paragraph(f"Sample set: {sample_set_id}", estilos["Normal"]),
            Paragraph(f"Pacientes autorizados: {len(pacientes)}", estilos["Normal"]),
            Paragraph("Destino: laboratorio de secuenciación (Corea).", estilos["Normal"]),
            Spacer(1, 0.6 * cm),
            tabla,
            Spacer(1, 0.6 * cm),
            Paragraph("Autorización simulada, sin validez legal.", estilos["Italic"]),
        ]
    )
    return salida.getvalue()
