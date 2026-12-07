"""Controlador de las cuotas con Mercado Pago (E46 Pagar en cuotas y E47 Consultar cuotas).

Del paciente (E46):
- POST /estudios/<id>/plan: arma el plan con la cantidad de cuotas elegida (1, 3 o 6) y, si lo
  aplicó, el cupón.
- GET /estudios/<id>/cuotas: el plan, con el estado de cada cuota y el botón para pagar la próxima.
- POST /cuotas/<id>/pago: crea la preferencia y manda al paciente al checkout de Mercado Pago.
- GET /cuotas/<id>/retorno: Mercado Pago vuelve acá con el id del pago (payment_id); el sistema lo
  consulta y, si corresponde, marca la cuota pagada.
- GET /cuotas/<id>/checkout-de-prueba: con USE_MOCKS=1, la página que reemplaza a Mercado Pago y
  aprueba o rechaza el pago.
Un estudio o una cuota de otro paciente responde 404.

Del administrativo (E47), solo para consultar:
- GET /cuotas: los planes de cuotas con pagadas, vencidas, pendientes y adeudado. Filtros:
  ?vencidas=1 (solo los que tienen cuotas vencidas) y ?q= (nombre, DNI o código del estudio).
- GET /cuotas/planes/<id>: cada cuota del plan con su importe, su vencimiento y su estado.

El controlador valida la forma del pedido, llama a core, decide el commit y renderiza.
"""

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)

from src.core.cuotas import (
    ErrorDeCuotas,
    armar_plan,
    buscar_cuota,
    buscar_plan,
    confirmar_pago,
    estado,
    iniciar_pago,
    listar_planes,
    plan_de,
    resumen,
)
from src.core.database import db
from src.core.estudios import TransicionInvalida
from src.core.pagos import ErrorDePago, buscar_estudio
from src.core.usuarios import roles
from src.integraciones import mercadopago
from src.integraciones.base import ErrorDeIntegracion
from src.web.helpers.auth import login_required, rol_requerido

bp = Blueprint("cuotas", __name__)


@bp.post("/estudios/<int:estudio_id>/plan")
@login_required
@rol_requerido(roles.PACIENTE)
def armar(estudio_id: int):
    """E46.1 y E46.2: arma el plan de cuotas."""
    estudio = _estudio_propio_o_404(estudio_id)
    cantidad = request.form.get("cuotas", type=int)
    codigo = request.form.get("cupon_codigo", "").strip() or None
    try:
        plan = armar_plan(estudio, g.usuario, cantidad, codigo)
    except ErrorDePago as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(url_for("pagos.pagar", estudio_id=estudio.id))
    except ErrorDeIntegracion as error:
        db.session.rollback()
        flash(error.mensaje, "error")
        return redirect(url_for("pagos.pagar", estudio_id=estudio.id))
    db.session.commit()
    cuotas = "1 cuota" if plan.cantidad_cuotas == 1 else f"{plan.cantidad_cuotas} cuotas"
    flash(f"Armaste tu plan de {cuotas}. Pagá la primera para sacar tu turno.", "exito")
    return redirect(url_for("cuotas.plan", estudio_id=estudio.id))


@bp.get("/estudios/<int:estudio_id>/cuotas")
@login_required
@rol_requerido(roles.PACIENTE)
def plan(estudio_id: int):
    """E46.3 y E46.6: el plan de cuotas y el botón para pagar la próxima."""
    estudio = _estudio_propio_o_404(estudio_id)
    plan = plan_de(estudio)
    if plan is None:
        return redirect(url_for("pagos.pagar", estudio_id=estudio.id))
    return render_template(
        "cuotas/plan.html",
        estudio=estudio,
        plan=plan,
        resumen=resumen(plan),
        estados={cuota.id: estado(cuota) for cuota in plan.cuotas},
    )


@bp.post("/cuotas/<int:cuota_id>/pago")
@login_required
@rol_requerido(roles.PACIENTE)
def pagar(cuota_id: int):
    """E46.3: manda al paciente a pagar la cuota en Mercado Pago."""
    cuota = _cuota_propia_o_404(cuota_id)
    volver = url_for("cuotas.plan", estudio_id=cuota.plan.estudio_id)
    try:
               preferencia = iniciar_pago(
            cuota,
            g.usuario,
            current_app.config["URL_BASE"]
            + url_for("cuotas.retorno", cuota_id=cuota.id),
        )
    except ErrorDePago as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(volver)
    except ErrorDeIntegracion as error:
        db.session.rollback()
        flash(error.mensaje, "error")
        return redirect(volver)
    db.session.commit()
    if preferencia.url is None:
        return redirect(url_for("cuotas.checkout_de_prueba", cuota_id=cuota.id))
    return redirect(preferencia.url)


@bp.get("/cuotas/<int:cuota_id>/retorno")
@login_required
@rol_requerido(roles.PACIENTE)
def retorno(cuota_id: int):
    """E46.4 y E46.5: Mercado Pago vuelve con el id del pago; el sistema lo confirma."""
    cuota = _cuota_propia_o_404(cuota_id)
    volver = url_for("cuotas.plan", estudio_id=cuota.plan.estudio_id)
    id_de_pago = (request.args.get("payment_id") or request.args.get("collection_id") or "").strip()
    if not id_de_pago or id_de_pago == "null":
        flash(f"No se completó el pago de la cuota {cuota.numero}.", "aviso")
        return redirect(volver)
    try:
        resultado = confirmar_pago(cuota, id_de_pago, g.usuario)
    except (ErrorDeCuotas, TransicionInvalida) as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(volver)
    except ErrorDeIntegracion as error:
        db.session.rollback()
        flash(
            f"{error.mensaje} Si el pago salió, lo confirmamos solos en un rato y te avisamos.",
            "error",
        )
        return redirect(volver)
    db.session.commit()
    flash(resultado.mensaje, "exito" if resultado.registrado else "error")
    return redirect(volver)


@bp.get("/cuotas/<int:cuota_id>/checkout-de-prueba")
@login_required
@rol_requerido(roles.PACIENTE)
def checkout_de_prueba(cuota_id: int):
    """Con USE_MOCKS=1, reemplaza al checkout de Mercado Pago: aprueba o rechaza el pago."""
    if not current_app.config.get("USE_MOCKS"):
        abort(404)
    cuota = _cuota_propia_o_404(cuota_id)
    if cuota.pagada:
        return redirect(url_for("cuotas.plan", estudio_id=cuota.plan.estudio_id))
    return render_template(
        "cuotas/checkout_de_prueba.html",
        cuota=cuota,
        aprobar=mercadopago.id_de_pago_de_prueba(True, cuota.referencia, cuota.importe_ars),
        rechazar=mercadopago.id_de_pago_de_prueba(False, cuota.referencia, cuota.importe_ars),
    )


# --- E47 Consultar cuotas, del administrativo ---------------------------------------------------


@bp.get("/cuotas")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def listado():
    """E47.1 y E47.2: los planes de cuotas, con el filtro «con vencidas»."""
    solo_con_vencidas = request.args.get("vencidas") == "1"
    busqueda = request.args.get("q", "").strip()
    pagina = listar_planes(
        solo_con_vencidas=solo_con_vencidas,
        busqueda=busqueda,
        pagina=request.args.get("pagina", 1, type=int),
    )
    parametros = {"q": busqueda} if busqueda else {}
    if solo_con_vencidas:
        parametros["vencidas"] = "1"
    return render_template(
        "cuotas/listado.html",
        pagina=pagina,
        solo_con_vencidas=solo_con_vencidas,
        busqueda=busqueda,
        parametros=parametros,
    )


@bp.get("/cuotas/planes/<int:plan_id>")
@login_required
@rol_requerido(roles.ADMINISTRATIVO)
def detalle(plan_id: int):
    """E47.3 y E47.4: cada cuota con su importe, su vencimiento y su estado."""
    plan = buscar_plan(plan_id)
    if plan is None:
        abort(404)
    return render_template(
        "cuotas/detalle.html",
        plan=plan,
        estudio=plan.estudio,
        resumen=resumen(plan),
        estados={cuota.id: estado(cuota) for cuota in plan.cuotas},
    )


def _estudio_propio_o_404(estudio_id: int):
    """El estudio, solo si es del paciente logueado. Si no existe o es de otro, 404."""
    estudio = buscar_estudio(estudio_id)
    if estudio is None or estudio.paciente.usuario_id != g.usuario.id:
        abort(404)
    return estudio


def _cuota_propia_o_404(cuota_id: int):
    cuota = buscar_cuota(cuota_id)
    if cuota is None or cuota.plan.estudio.paciente.usuario_id != g.usuario.id:
        abort(404)
    return cuota
