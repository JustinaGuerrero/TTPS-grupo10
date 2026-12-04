"""Controlador de los sample sets (E28), del administrativo.

- GET /sample-sets: los sample sets, del más nuevo al más viejo, con su estado, la cantidad de
  muestras y si tienen un Pompe urgente.
- GET /sample-sets/<id>: el sample set con sus muestras y el link a su historial de cambios.

Los sample sets se arman solos con la llegada de las muestras (E26): acá solo se consultan. La
descarga del CCB y de la autorización ministerial es de E29.
"""

from flask import Blueprint, abort, render_template, request

from src.core.sample_sets import (
    MAXIMO_DE_MUESTRAS,
    buscar,
    listar,
    muestras_de,
    tiene_pompe_urgente,
)
from src.core.usuarios import roles
from src.web.helpers.auth import login_required, rol_requerido

bp = Blueprint("sample_sets", __name__, url_prefix="/sample-sets")


@bp.get("")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def listado():
    pagina = request.args.get("pagina", 1, type=int)
    return render_template(
        "sample_sets/listado.html", pagina=listar(pagina), maximo=MAXIMO_DE_MUESTRAS
    )


@bp.get("/<int:sample_set_id>")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def detalle(sample_set_id: int):
    sample_set = buscar(sample_set_id)
    if sample_set is None:
        abort(404)
    return render_template(
        "sample_sets/detalle.html",
        sample_set=sample_set,
        muestras=muestras_de(sample_set),
        pompe_urgente=tiene_pompe_urgente(sample_set),
        maximo=MAXIMO_DE_MUESTRAS,
    )
