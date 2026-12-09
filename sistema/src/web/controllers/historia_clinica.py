"""Controlador de la historia clínica (G29).

Del paciente (E48 Dar acceso a la historia clínica):
- GET /historia-clinica: «Mi historia clínica». Quiénes la pueden ver (su médico tratante y los
  médicos con acceso) y la lista de médicos tratantes para darles acceso, con búsqueda (?q=).
- POST /historia-clinica/accesos: da acceso a los médicos elegidos (medico_id, uno o varios).
  Pide confirmar, porque el acceso no se quita.

Del médico tratante (E49 Consultar historia clínica), solo para leer:
- GET /historias-clinicas: sus pacientes y los que le dieron acceso, con búsqueda (?q=).
- GET /historias-clinicas/<id>: la historia clínica del paciente y los médicos que la pueden ver.
- GET /historias-clinicas/<id>/familiograma.pdf y
  GET /historias-clinicas/<id>/analisis/<analisis_id>/resultado.pdf: las descargas.
Un paciente cuya historia clínica el médico no puede ver responde 404, igual que uno inexistente.

El controlador valida la forma del pedido, llama a core, decide el commit y renderiza.
"""

import logging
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
    url_for,
)

from src.core.database import db
from src.core.historia_clinica import (
    MEDICOS_POR_BUSQUEDA,
    ErrorDeAcceso,
    analisis_del_paciente,
    buscar_paciente,
    dar_acceso,
    historia_de,
    medicos_disponibles,
    medicos_habilitados,
    paciente_del_usuario,
    pacientes_visibles,
    puede_ver,
)
from src.core.usuarios import roles
from src.integraciones import storage
from src.integraciones.base import ErrorDeIntegracion
from src.web.helpers.auth import login_required, rol_requerido
from src.web.helpers.svg import respuesta_svg

log = logging.getLogger(__name__)

bp = Blueprint("historia_clinica", __name__)


@bp.get("/historia-clinica")
@login_required
@rol_requerido(roles.PACIENTE)
def mia():
    """E48.1 a E48.3: quiénes ven la historia clínica y a qué médicos se les puede dar acceso."""
    paciente = _paciente_o_404()
    busqueda = request.args.get("q", "").strip()
    return render_template(
        "historia_clinica/mia.html",
        habilitados=medicos_habilitados(paciente),
        disponibles=medicos_disponibles(paciente, busqueda),
        busqueda=busqueda,
        maximo=MEDICOS_POR_BUSQUEDA,
    )


@bp.post("/historia-clinica/accesos")
@login_required
@rol_requerido(roles.PACIENTE)
def dar_acceso_a_medicos():
    """E48.4 y E48.5: da acceso a los médicos elegidos, lo registra y les avisa."""
    paciente = _paciente_o_404()
    volver = url_for("historia_clinica.mia")
    try:
        medicos_ids = [int(valor) for valor in request.form.getlist("medico_id")]
    except ValueError:
        abort(400)
    if request.form.get("confirmar") != "1":
        flash("Confirmá que entendés que el acceso no se puede quitar.", "error")
        return redirect(volver)
    try:
        accesos = dar_acceso(paciente, medicos_ids, g.usuario)
    except ErrorDeAcceso as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(volver)
    db.session.commit()
    nombres = ", ".join(acceso.medico.usuario.nombre_completo for acceso in accesos)
    verbo = "puede" if len(accesos) == 1 else "pueden"
    flash(f"Listo: {nombres} ya {verbo} ver tu historia clínica. Les avisamos.", "exito")
    return redirect(volver)


# --- E49 Consultar historia clínica, del médico tratante ----------------------------------------


@bp.get("/historias-clinicas")
@login_required
@rol_requerido(roles.MEDICO_TRATANTE)
def historias():
    """E49.1: los pacientes cuya historia clínica puede ver el médico."""
    busqueda = request.args.get("q", "").strip()
    return render_template(
        "historia_clinica/listado.html",
        pacientes=pacientes_visibles(g.usuario, busqueda),
        busqueda=busqueda,
    )


@bp.get("/historias-clinicas/<int:paciente_id>")
@login_required
@rol_requerido(roles.MEDICO_TRATANTE)
def historia(paciente_id: int):
    """E49.2 a E49.4: la historia clínica, solo para leer, y quiénes la pueden ver."""
    paciente = _paciente_visible_o_404(paciente_id)
    return render_template(
        "historia_clinica/historia.html",
        historia=historia_de(paciente),
        es_propio=paciente.medico_tratante_id == g.usuario.id,
    )


@bp.get("/historias-clinicas/<int:paciente_id>/familiograma.svg")
@login_required
@rol_requerido(roles.MEDICO_TRATANTE)
def familiograma(paciente_id: int):
    """E49.3: el familiograma del paciente; con ?descargar=1 se baja como archivo."""
    paciente = _paciente_visible_o_404(paciente_id)
    if not paciente.familiograma_path:
        abort(404)
    volver = url_for("historia_clinica.historia", paciente_id=paciente.id)
    try:
        contenido = storage.bajar(paciente.familiograma_path)
    except ErrorDeIntegracion as error:
        log.warning("No se pudo descargar %s: %s", paciente.familiograma_path, error.mensaje)
        flash(
            "El familiograma todavía no está disponible." if error.status == 404 else error.mensaje,
            "error",
        )
        return redirect(volver)
    return respuesta_svg(
        contenido,
        f"familiograma-{paciente.dni}.svg",
        descargar=request.args.get("descargar") == "1",
    )


@bp.get("/historias-clinicas/<int:paciente_id>/analisis/<int:analisis_id>/resultado.pdf")
@login_required
@rol_requerido(roles.MEDICO_TRATANTE)
def resultado(paciente_id: int, analisis_id: int):
    """E49.3: descarga el PDF del resultado de un análisis del estudio del paciente."""
    paciente = _paciente_visible_o_404(paciente_id)
    analisis = analisis_del_paciente(paciente, analisis_id)
    if analisis is None or not analisis.resultado_path:
        abort(404)
    return _descargar(
        analisis.resultado_path,
        f"{analisis.estudio.codigo}-resultado-{analisis.numero}.pdf",
        url_for("historia_clinica.historia", paciente_id=paciente.id),
        "El PDF del resultado todavía no está disponible.",
    )


def _paciente_o_404():
    paciente = paciente_del_usuario(g.usuario)
    if paciente is None:
        abort(404)
    return paciente


def _paciente_visible_o_404(paciente_id: int):
    """El paciente, solo si el médico logueado puede ver su historia clínica (G29)."""
    paciente = buscar_paciente(paciente_id)
    if paciente is None or not puede_ver(g.usuario, paciente):
        abort(404)
    return paciente


def _descargar(ruta: str, nombre: str, volver: str, sin_archivo: str):
    try:
        contenido = storage.bajar(ruta)
    except ErrorDeIntegracion as error:
        log.warning("No se pudo descargar %s: %s", ruta, error.mensaje)
        flash(sin_archivo if error.status == 404 else error.mensaje, "error")
        return redirect(volver)
    return send_file(
        BytesIO(contenido), mimetype="application/pdf", as_attachment=True, download_name=nombre
    )
