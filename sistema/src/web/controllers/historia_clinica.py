"""Controlador de la historia clínica (E48 Dar acceso a la historia clínica), del paciente.

- GET /historia-clinica: «Mi historia clínica». Quiénes la pueden ver (su médico tratante y los
  médicos con acceso) y la lista de médicos tratantes para darles acceso, con búsqueda (?q=).
- POST /historia-clinica/accesos: da acceso a los médicos elegidos (medico_id, uno o varios).
  Pide confirmar, porque el acceso no se quita.

E49 agrega acá la vista del médico tratante (/historias-clinicas).
El controlador valida la forma del pedido, llama a core, decide el commit y renderiza.
"""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from src.core.database import db
from src.core.historia_clinica import (
    MEDICOS_POR_BUSQUEDA,
    ErrorDeAcceso,
    dar_acceso,
    medicos_disponibles,
    medicos_habilitados,
    paciente_del_usuario,
)
from src.core.usuarios import roles
from src.web.helpers.auth import login_required, rol_requerido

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


def _paciente_o_404():
    paciente = paciente_del_usuario(g.usuario)
    if paciente is None:
        abort(404)
    return paciente
