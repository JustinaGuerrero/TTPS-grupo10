"""Controlador del CDSS (E44 Sugerir patología con el CDSS y E45 Elegir la estrategia del CDSS).

- POST /cdss/sugerencia, del médico tratante: recibe {"sintomas": [códigos SNOMED]} por fetch
  desde el formulario de alta del paciente (con X-CSRFToken) y devuelve la sugerencia en JSON. Si
  el CDSS no responde, devuelve 503 con un mensaje para mostrar: el alta sigue sin sugerencia.
- GET y POST /cdss/estrategia, del gerente médico: la estrategia vigente, consultada al CDSS, y
  el cambio de estrategia (G23). Si el CDSS no responde, la pantalla lo dice.
"""

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for

from src.core.cdss import (
    OPCIONES_DE_ESTRATEGIA,
    ErrorDeEstrategia,
    cambiar_estrategia,
    estrategia_vigente,
    nombre_de_estrategia,
    sugerir,
)
from src.core.usuarios import roles
from src.integraciones.base import ErrorDeIntegracion
from src.web.helpers.auth import login_required, rol_requerido

bp = Blueprint("cdss", __name__, url_prefix="/cdss")

# Un paciente no tiene tantos síntomas: más que esto es un pedido mal armado.
MAXIMO_DE_SINTOMAS = 50
LARGO_MAXIMO_DEL_CODIGO = 30


@bp.post("/sugerencia")
@login_required
@rol_requerido(roles.MEDICO_TRATANTE)
def sugerencia():
    """E44.2 a E44.4: la patología que sugiere el CDSS para los síntomas elegidos."""
    datos = request.get_json(silent=True)
    sintomas = datos.get("sintomas") if isinstance(datos, dict) else None
    if (
        not isinstance(sintomas, list)
        or len(sintomas) > MAXIMO_DE_SINTOMAS
        or not all(
            isinstance(codigo, str) and 0 < len(codigo.strip()) <= LARGO_MAXIMO_DEL_CODIGO
            for codigo in sintomas
        )
    ):
        return jsonify({"error": "Mandá la lista de códigos SNOMED de los síntomas."}), 400
    try:
        resultado = sugerir(sintomas)
    except ErrorDeIntegracion as error:
        return jsonify({"error": error.mensaje}), 503
    if resultado is None:
        return jsonify({"compatible": None, "patologias": [], "ranking": [], "mensaje": None})
    return jsonify(resultado.como_json())


@bp.get("/estrategia")
@login_required
@rol_requerido(roles.GERENTE_MEDICO)
def estrategia():
    """E45.1: la estrategia vigente del CDSS y las tres para elegir."""
    try:
        vigente = estrategia_vigente()
    except ErrorDeIntegracion as error:
        return _pantalla_de_estrategia(None, error.mensaje)
    return _pantalla_de_estrategia(vigente)


@bp.post("/estrategia")
@login_required
@rol_requerido(roles.GERENTE_MEDICO)
def guardar_estrategia():
    """E45.2 y E45.3: informa al CDSS la estrategia elegida."""
    try:
        nueva = cambiar_estrategia(request.form.get("estrategia", ""), g.usuario)
    except ErrorDeEstrategia as error:
        flash(str(error), "error")
        return _pantalla_de_estrategia(_vigente_o_none()), 400
    except ErrorDeIntegracion as error:
        flash(f"No se cambió la estrategia. {error.mensaje}", "error")
        return _pantalla_de_estrategia(None), 503
    flash(
        f"El CDSS usa la estrategia «{nombre_de_estrategia(nueva)}» desde la próxima consulta.",
        "exito",
    )
    return redirect(url_for("cdss.estrategia"))


def _vigente_o_none() -> str | None:
    try:
        return estrategia_vigente()
    except ErrorDeIntegracion:
        return None


def _pantalla_de_estrategia(vigente: str | None, error_del_cdss: str | None = None):
    return render_template(
        "cdss/estrategia.html",
        vigente=vigente,
        nombre_vigente=nombre_de_estrategia(vigente),
        opciones=OPCIONES_DE_ESTRATEGIA,
        error_del_cdss=error_del_cdss,
    )
