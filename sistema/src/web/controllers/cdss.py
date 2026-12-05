"""Controlador del CDSS (E44 Sugerir patología con el CDSS), del médico tratante.

- POST /cdss/sugerencia: recibe {"sintomas": [códigos SNOMED]} por fetch desde el formulario de
  alta del paciente (con X-CSRFToken) y devuelve la sugerencia en JSON. Si el CDSS no responde,
  devuelve 503 con un mensaje para mostrar: el alta sigue funcionando sin sugerencia.

E45 (estrategia del CDSS, del gerente médico) agrega acá sus rutas.
"""

from flask import Blueprint, jsonify, request

from src.core.cdss import sugerir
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
