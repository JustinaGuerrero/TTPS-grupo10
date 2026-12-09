"""Controlador de los sample sets (E28 a E31), del administrativo.

- GET /sample-sets: los sample sets, del más nuevo al más viejo, con su estado, la cantidad de
  muestras y si tienen un Pompe urgente. Con ?estado=pendiente_retiro, solo los que esperan el
  retiro de FedEx (E30.1).
- GET /sample-sets/<id>: el sample set con sus muestras, su autorización ministerial y el link a
  su historial de cambios.
- POST /sample-sets/<id>/autorizacion: pide (o vuelve a pedir) la autorización al Ministerio de un
  sample set Cerrado (E29, G8).
- POST /sample-sets/<id>/retiro: programa el retiro de FedEx de un sample set Pendiente de retiro
  con el día y la hora que elige el administrativo (E30).
- POST /sample-sets/<id>/retiro/consultar: «Consultar ahora», consulta en FedEx el estado del
  retiro de un sample set en Retiro programado y, si figura retirado, lo despacha (E31, G11). El
  último estado que informó FedEx queda en la sesión y se muestra en el detalle.
- GET /sample-sets/<id>/ccb.xlsx y GET /sample-sets/<id>/autorizacion.pdf: descargan el CCB y el
  PDF de autorización.

Los sample sets se arman solos con la llegada de las muestras (E26).
"""

from datetime import datetime, timedelta
from io import BytesIO

from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from src.core.calendario import ahora, hoy
from src.core.database import db
from src.core.estudios import TransicionInvalida
from src.core.sample_sets import (
    MAXIMO_DE_MUESTRAS,
    ErrorDeSampleSet,
    EstadoSampleSet,
    buscar,
    consultar_retiro,
    listar,
    muestras_de,
    programar_retiro,
    solicitar_autorizacion,
    tiene_pompe_urgente,
)
from src.core.sample_sets.autorizacion import TIPO_XLSX
from src.core.sample_sets.retiro import HORA_DE_CIERRE, PRIMERA_HORA
from src.core.usuarios import roles
from src.core.usuarios.modelos import Usuario
from src.integraciones import fedex, storage
from src.integraciones.base import ErrorDeIntegracion
from src.web.helpers.auth import login_required, rol_requerido

bp = Blueprint("sample_sets", __name__, url_prefix="/sample-sets")

# Clave de la sesión con el último estado que informó FedEx, por sample set: {id: {estado, en}}.
CLAVE_ESTADO_FEDEX = "estado_retiro_fedex"


@bp.get("")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def listado():
    pagina = request.args.get("pagina", 1, type=int)
    estado = _estado_del_pedido(request.args.get("estado"))
    return render_template(
        "sample_sets/listado.html",
        pagina=listar(pagina, estado),
        maximo=MAXIMO_DE_MUESTRAS,
        estado=estado,
        pendiente_retiro=EstadoSampleSet.PENDIENTE_RETIRO,
    )


@bp.get("/<int:sample_set_id>")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def detalle(sample_set_id: int):
    sample_set = _sample_set_o_404(sample_set_id)
    return render_template(
        "sample_sets/detalle.html",
        sample_set=sample_set,
        muestras=muestras_de(sample_set),
        pompe_urgente=tiene_pompe_urgente(sample_set),
        maximo=MAXIMO_DE_MUESTRAS,
        cerrado=sample_set.estado == EstadoSampleSet.CERRADO,
        puede_programar_retiro=sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO,
        retiro_programado=sample_set.estado == EstadoSampleSet.RETIRO_PROGRAMADO,
        despachado=sample_set.estado == EstadoSampleSet.DESPACHADO,
        ultimo_estado_fedex=session.get(CLAVE_ESTADO_FEDEX, {}).get(str(sample_set.id)),
        programado_por=(
            db.session.get(Usuario, sample_set.retiro_programado_por)
            if sample_set.retiro_programado_por
            else None
        ),
        primera_hora=PRIMERA_HORA.strftime("%H:%M"),
        ultima_hora=_ultimo_minuto().strftime("%H:%M"),
        dia_minimo=hoy().isoformat(),
    )


@bp.post("/<int:sample_set_id>/autorizacion")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def autorizacion(sample_set_id: int):
    """E29 y G8: pide la autorización al Ministerio de un sample set Cerrado."""
    sample_set = _sample_set_o_404(sample_set_id)
    try:
        resultado = solicitar_autorizacion(sample_set, g.usuario)
    except (ErrorDeSampleSet, TransicionInvalida) as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(url_for("sample_sets.detalle", sample_set_id=sample_set_id))
    # Se confirma también cuando falla: el aviso a los administrativos queda guardado.
    db.session.commit()
    if resultado.autorizado:
        flash(
            f"El Ministerio autorizó el sample set n.° {sample_set_id} ({resultado.numero}): "
            "ya podés programar el retiro.",
            "exito",
        )
    else:
        flash(
            f"No se pudo pedir la autorización: {resultado.error} Probá de nuevo en un rato.",
            "error",
        )
    return redirect(url_for("sample_sets.detalle", sample_set_id=sample_set_id))


@bp.post("/<int:sample_set_id>/retiro")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def retiro(sample_set_id: int):
    """E30.2 a E30.4: programa el retiro con FedEx en el día y la hora elegidos (hora de Argentina).

    Si FedEx falla o rechaza el pedido, el sample set no cambia y se muestra el error.
    """
    sample_set = _sample_set_o_404(sample_set_id)
    destino = redirect(url_for("sample_sets.detalle", sample_set_id=sample_set_id))
    try:
        fecha_hora = datetime.strptime(
            f"{request.form.get('dia', '').strip()} {request.form.get('hora', '').strip()}",
            "%Y-%m-%d %H:%M",
        )
    except ValueError:
        flash("Elegí el día y la hora del retiro.", "error")
        return destino
    try:
        programar_retiro(sample_set, fecha_hora, g.usuario)
    except (ErrorDeSampleSet, ErrorDeIntegracion) as error:
        db.session.rollback()
        flash(str(error), "error")
        return destino
    db.session.commit()
    flash(
        f"Retiro programado para el {fecha_hora:%d/%m/%Y} a las {fecha_hora:%H:%M}. "
        "FedEx pasa a retirar el sample set.",
        "exito",
    )
    return destino


@bp.post("/<int:sample_set_id>/retiro/consultar")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def consultar(sample_set_id: int):
    """E31.2 a E31.4 y G11: «Consultar ahora». Consulta en FedEx el estado del retiro y, si figura
    retirado, despacha el sample set con el administrativo en el historial de los estudios.

    Si FedEx no responde, el sample set sigue en Retiro programado y se muestra el error.
    """
    sample_set = _sample_set_o_404(sample_set_id)
    destino = redirect(url_for("sample_sets.detalle", sample_set_id=sample_set_id))
    if sample_set.estado == EstadoSampleSet.DESPACHADO:
        flash(f"El sample set n.° {sample_set_id} ya está Despachado.", "info")
        return destino
    try:
        estado = consultar_retiro(sample_set, g.usuario)
    except (ErrorDeSampleSet, ErrorDeIntegracion, TransicionInvalida) as error:
        db.session.rollback()
        flash(str(error), "error")
        return destino
    if estado is None:
        flash(
            f"El sample set n.° {sample_set_id} está {sample_set.estado.nombre}: el estado del "
            "retiro se consulta con el retiro programado.",
            "error",
        )
        return destino
    db.session.commit()
    _guardar_estado_fedex(sample_set_id, estado)
    if estado == fedex.ESTADO_RETIRADO:
        flash(
            f"FedEx retiró el sample set n.° {sample_set_id}: quedó Despachado y sus estudios, "
            "En viaje a Corea.",
            "exito",
        )
    else:
        flash(f"FedEx informa que el retiro está «{estado}». Todavía no lo retiró.", "info")
    return destino


@bp.get("/<int:sample_set_id>/ccb.xlsx")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def ccb(sample_set_id: int):
    """E29.4: el CCB que se mandó al Ministerio. Tiene datos de pacientes: solo administrativo."""
    sample_set = _sample_set_o_404(sample_set_id)
    return _descargar(
        sample_set, sample_set.ccb_path, TIPO_XLSX, f"sample-set-{sample_set.id}-ccb.xlsx"
    )


@bp.get("/<int:sample_set_id>/autorizacion.pdf")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def autorizacion_pdf(sample_set_id: int):
    """E29.4: el PDF de autorización del Ministerio."""
    sample_set = _sample_set_o_404(sample_set_id)
    return _descargar(
        sample_set,
        sample_set.autorizacion_path,
        "application/pdf",
        f"sample-set-{sample_set.id}-autorizacion.pdf",
    )


def _descargar(sample_set, ruta: str | None, tipo: str, nombre: str):
    if not ruta:
        abort(404)
    try:
        contenido = storage.bajar(ruta)
    except ErrorDeIntegracion as error:
        flash(error.mensaje, "error")
        return redirect(url_for("sample_sets.detalle", sample_set_id=sample_set.id))
    return send_file(BytesIO(contenido), mimetype=tipo, as_attachment=True, download_name=nombre)


def _guardar_estado_fedex(sample_set_id: int, estado: str) -> None:
    estados = dict(session.get(CLAVE_ESTADO_FEDEX, {}))
    estados[str(sample_set_id)] = {"estado": estado, "en": ahora().strftime("%d/%m/%Y %H:%M")}
    session[CLAVE_ESTADO_FEDEX] = estados


def _estado_del_pedido(valor: str | None) -> EstadoSampleSet | None:
    """El estado del filtro del listado; un valor que no es un estado se ignora."""
    try:
        return EstadoSampleSet(valor) if valor else None
    except ValueError:
        return None


def _ultimo_minuto():
    """La última hora que acepta el formulario: un minuto antes del cierre (17:59)."""
    return (datetime.combine(hoy(), HORA_DE_CIERRE) - timedelta(minutes=1)).time()


def _sample_set_o_404(sample_set_id: int):
    sample_set = buscar(sample_set_id)
    if sample_set is None:
        abort(404)
    return sample_set
