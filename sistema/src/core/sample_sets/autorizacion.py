"""Pedir la autorización ministerial del sample set (E29 Solicitar autorización ministerial).

Cuando el sample set se cierra (E28), el sistema arma el CCB, el Excel con los pacientes, y se lo
manda al Ministerio de Salud. Con la autorización, el sample set pasa a Pendiente de retiro, sus
estudios a Pendiente de envío y los administrativos reciben el aviso para programar el retiro.

Si el Ministerio falla, el sample set queda Cerrado y sus estudios en Pendiente de autorización
ministerial: los administrativos reciben un aviso y pueden reintentar desde la pantalla del
sample set (G8).

solicitar_autorizacion() se llama después del commit que cerró el sample set, para que la llamada
al Ministerio no quede dentro de una transacción que se puede revertir. No hace commit: lo decide
quien llama, también cuando falla, para que el aviso quede guardado.
"""

from dataclasses import dataclass
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font

from src.core.auditoria import Accion, Entidad, registrar
from src.core.calendario import ahora
from src.core.estudios import EstadoEstudio, cambiar_estado
from src.core.notificaciones import notificar
from src.core.sample_sets.modelos import EstadoSampleSet, SampleSet
from src.core.sample_sets.servicios import ErrorDeSampleSet, muestras_de
from src.core.usuarios import listar_activos_por_rol, roles
from src.core.usuarios.modelos import Usuario
from src.integraciones import ministerio, storage
from src.integraciones.base import ErrorDeIntegracion

COLUMNAS_DEL_CCB = ("Código del estudio", "DNI", "Nombre", "Apellido", "Fecha de nacimiento")
TIPO_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class ResultadoDeAutorizacion:
    """Cómo salió el pedido: `numero` si el Ministerio autorizó, `error` si falló."""

    autorizado: bool
    numero: str | None = None
    error: str | None = None


def generar_ccb(sample_set: SampleSet) -> bytes:
    """E29.1: el CCB, un Excel con una fila por estudio del sample set: código del estudio, DNI,
    nombre, apellido y fecha de nacimiento del paciente."""
    libro = Workbook()
    hoja = libro.active
    hoja.title = "CCB"
    hoja.append(COLUMNAS_DEL_CCB)
    for celda in hoja[1]:
        celda.font = Font(bold=True)
    for muestra in muestras_de(sample_set):
        estudio = muestra.estudio
        paciente = estudio.paciente
        hoja.append(
            [
                estudio.codigo,
                paciente.dni,
                paciente.usuario.nombre,
                paciente.usuario.apellido,
                paciente.fecha_nacimiento,
            ]
        )
    for fila in hoja.iter_rows(min_row=2, min_col=5, max_col=5):
        fila[0].number_format = "DD/MM/YYYY"
    for columna, ancho in zip("ABCDE", (20, 12, 20, 20, 20), strict=True):
        hoja.column_dimensions[columna].width = ancho
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()


def solicitar_autorizacion(
    sample_set: SampleSet, usuario: Usuario | None = None
) -> ResultadoDeAutorizacion:
    """E29.1 a E29.6: arma el CCB, pide la autorización al Ministerio y, si la da, guarda el CCB y
    el PDF, pasa el sample set a Pendiente de retiro y sus estudios a Pendiente de envío, y avisa a
    los administrativos para que programen el retiro.

    Si el Ministerio o el Storage fallan no cambia nada: avisa a los administrativos y devuelve el
    error para reintentar (G8). `usuario` es quien pidió la autorización; None si fue el sistema
    al cerrarse el sample set. Lanza ErrorDeSampleSet si el sample set no está Cerrado. No hace
    commit.
    """
    if sample_set.estado != EstadoSampleSet.CERRADO:
        raise ErrorDeSampleSet(
            f"El sample set n.° {sample_set.id} está {sample_set.estado.nombre}: la autorización "
            "ministerial se pide con el sample set Cerrado."
        )
    muestras = muestras_de(sample_set)
    if not muestras:
        raise ErrorDeSampleSet(f"El sample set n.° {sample_set.id} no tiene muestras.")
    link = f"/sample-sets/{sample_set.id}"

    ccb = generar_ccb(sample_set)
    momento = ahora()
    sello = f"{momento:%Y%m%d%H%M%S}"
    try:
        autorizacion = ministerio.autorizar(ccb, sample_set.id, len(muestras))
        ccb_path = storage.subir(f"sample-sets/{sample_set.id}/ccb-{sello}.xlsx", ccb, TIPO_XLSX)
        pdf_path = storage.subir(
            f"sample-sets/{sample_set.id}/autorizacion-{sello}.pdf",
            autorizacion.pdf,
            "application/pdf",
        )
    except ErrorDeIntegracion as error:
        _avisar_a_los_administrativos(
            f"Falta la autorización del sample set n.° {sample_set.id}",
            f"No se pudo pedir la autorización ministerial: {error.mensaje} El sample set sigue "
            "Cerrado. Reintentá desde su pantalla.",
            link,
        )
        return ResultadoDeAutorizacion(autorizado=False, error=error.mensaje)

    antes = {
        "estado": sample_set.estado.nombre,
        "ccb_path": sample_set.ccb_path,
        "autorizacion_path": sample_set.autorizacion_path,
    }
    sample_set.ccb_path = ccb_path
    sample_set.autorizacion_path = pdf_path
    sample_set.autorizado_en = momento
    sample_set.estado = EstadoSampleSet.PENDIENTE_RETIRO
    for muestra in muestras:
        cambiar_estado(
            muestra.estudio,
            EstadoEstudio.PENDIENTE_ENVIO,
            usuario,
            motivo=f"Autorización ministerial {autorizacion.numero} del sample set n.° "
            f"{sample_set.id}",
        )
    registrar(
        Entidad.SAMPLE_SET,
        sample_set.id,
        usuario,
        Accion.MODIFICACION,
        {
            "estado": (antes["estado"], EstadoSampleSet.PENDIENTE_RETIRO.nombre),
            "ccb_path": (antes["ccb_path"], ccb_path),
            "autorizacion_path": (antes["autorizacion_path"], pdf_path),
        },
        detalle=f"Autorización ministerial {autorizacion.numero}",
    )
    _avisar_a_los_administrativos(
        f"Sample set n.° {sample_set.id} listo para programar el retiro",
        f"El Ministerio de Salud autorizó el sample set n.° {sample_set.id} "
        f"({autorizacion.numero}). Ya podés programar el retiro de FedEx.",
        link,
    )
    return ResultadoDeAutorizacion(autorizado=True, numero=autorizacion.numero)


def _avisar_a_los_administrativos(asunto: str, mensaje: str, link: str) -> None:
    for administrativo in listar_activos_por_rol(roles.ADMINISTRATIVO):
        notificar(administrativo, asunto, mensaje, link)
