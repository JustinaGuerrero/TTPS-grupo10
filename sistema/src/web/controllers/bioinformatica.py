"""Controlador del área de bioinformática (E33 Tomar estudio y E34 Registrar variante), del
bioinformático.

- GET /bioinformatica/pendientes: los estudios con datos crudos que nadie tomó, Pompe urgente
  primero y después por orden de llegada.
- POST /bioinformatica/analisis/<id>/tomar: toma el estudio, que pasa a En análisis. Si otro lo
  tomó antes, vuelve a la lista con el aviso.
- GET /bioinformatica/mis-analisis: los estudios que tomó y todavía no finalizó.
- GET /bioinformatica/analisis/<id>: los genes del análisis con las variantes registradas.
- GET /bioinformatica/analisis/<id>/genes/<gen>: las variantes conocidas del gen según Apigen,
  de a 50, con búsqueda por nombre HGVS.
- POST /bioinformatica/analisis/<id>/variantes: registra la variante encontrada.
- POST /bioinformatica/analisis/<id>/finalizar: calcula el resultado con Apigen, guarda el PDF,
  pasa el estudio a Finalizado y avisa al médico y al paciente (E35).

Un análisis que no tomó el bioinformático logueado responde 404.
El controlador valida la forma del pedido, llama a core, decide el commit y renderiza.
"""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from src.core.analisis import (
    NOMBRES_DE_CLASIFICACION,
    ErrorDeAnalisis,
    analisis_del_bioinformatico,
    buscar_analisis,
    finalizar,
    gen_del_analisis,
    genes_del_analisis,
    genes_propios,
    mis_analisis,
    pendientes,
    registrar_variante,
    tomar,
    variantes_de,
    variantes_registradas,
)
from src.core.database import db
from src.core.estudios import TransicionInvalida
from src.core.usuarios import roles
from src.integraciones.base import ErrorDeIntegracion
from src.web.helpers.auth import login_required, rol_requerido
from src.web.helpers.pdf import ErrorDePdf, pdf_desde_plantilla

bp = Blueprint("bioinformatica", __name__, url_prefix="/bioinformatica")


@bp.get("/pendientes")
@login_required
@rol_requerido(roles.BIOINFORMATICO)
def lista_de_pendientes():
    """E33.1 y E33.2: la lista de estudios para analizar."""
    return render_template("bioinformatica/pendientes.html", analisis=pendientes())


@bp.post("/analisis/<int:analisis_id>/tomar")
@login_required
@rol_requerido(roles.BIOINFORMATICO)
def tomar_analisis(analisis_id: int):
    """E33.3 y E33.4: el bioinformático toma el estudio y lo saca de la lista de los demás."""
    analisis = buscar_analisis(analisis_id)
    if analisis is None:
        abort(404)
    try:
        tomar(analisis, g.usuario)
    except (ErrorDeAnalisis, TransicionInvalida) as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(url_for("bioinformatica.lista_de_pendientes"))
    db.session.commit()
    flash(f"Tomaste el estudio {analisis.estudio.codigo}: ya está En análisis.", "exito")
    return redirect(url_for("bioinformatica.mis"))


@bp.get("/mis-analisis")
@login_required
@rol_requerido(roles.BIOINFORMATICO)
def mis():
    """Los estudios que tomó el bioinformático y todavía no finalizó."""
    return render_template("bioinformatica/mis_analisis.html", analisis=mis_analisis(g.usuario))


@bp.get("/analisis/<int:analisis_id>")
@login_required
@rol_requerido(roles.BIOINFORMATICO)
def analisis(analisis_id: int):
    """E34.1 y E34.5: los genes del análisis, con las variantes ya registradas en cada uno."""
    analisis = _analisis_o_404(analisis_id)
    error_apigen = None
    try:
        genes = genes_del_analisis(analisis)
    except ErrorDeIntegracion as error:
        # Sin Apigen faltan solo los genes de hallazgos secundarios: los del análisis se muestran.
        genes = genes_propios(analisis)
        error_apigen = error.mensaje
    por_gen: dict[str, list] = {}
    for variante in variantes_registradas(analisis):
        por_gen.setdefault(variante.gen_simbolo, []).append(variante)
    return render_template(
        "bioinformatica/analisis.html",
        analisis=analisis,
        genes=genes,
        por_gen=por_gen,
        error_apigen=error_apigen,
    )


@bp.get("/analisis/<int:analisis_id>/genes/<gen>")
@login_required
@rol_requerido(roles.BIOINFORMATICO)
def gen(analisis_id: int, gen: str):
    """E34.2: las variantes conocidas del gen según Apigen, para elegir la encontrada."""
    analisis = _analisis_o_404(analisis_id)
    texto = request.args.get("q", "").strip()
    desde = max(request.args.get("desde", 0, type=int), 0)
    try:
        gen_elegido = gen_del_analisis(analisis, gen)
        if gen_elegido is None:
            abort(404)
        pagina = variantes_de(gen_elegido.simbolo, texto=texto, desde=desde)
    except ErrorDeIntegracion as error:
        return render_template(
            "bioinformatica/gen.html",
            analisis=analisis,
            gen=None,
            simbolo=gen.upper(),
            pagina=None,
            texto=texto,
            registradas=set(),
            clasificaciones=NOMBRES_DE_CLASIFICACION,
            error_apigen=error.mensaje,
        ), 503
    registradas = {v.variante_id for v in variantes_registradas(analisis)}
    return render_template(
        "bioinformatica/gen.html",
        analisis=analisis,
        gen=gen_elegido,
        simbolo=gen_elegido.simbolo,
        pagina=pagina,
        texto=texto,
        registradas=registradas,
        clasificaciones=NOMBRES_DE_CLASIFICACION,
        error_apigen=None,
    )


@bp.post("/analisis/<int:analisis_id>/variantes")
@login_required
@rol_requerido(roles.BIOINFORMATICO)
def registrar(analisis_id: int):
    """E34.3 y E34.4: registra la variante elegida con la clasificación de Apigen."""
    analisis = _analisis_o_404(analisis_id)
    variante_id = request.form.get("variante_id", "").strip()
    copias = request.form.get("copias", type=int)
    simbolo = variante_id.partition(":")[0].strip().upper()
    volver = (
        url_for("bioinformatica.gen", analisis_id=analisis.id, gen=simbolo)
        if simbolo
        else url_for("bioinformatica.analisis", analisis_id=analisis.id)
    )
    try:
        variante = registrar_variante(analisis, variante_id, copias, g.usuario)
    except ErrorDeAnalisis as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(volver)
    except ErrorDeIntegracion as error:
        db.session.rollback()
        flash(error.mensaje, "error")
        return redirect(volver)
    db.session.commit()
    flash(
        f"Registraste {variante.variante_id} ({variante.nombre_de_clasificacion.lower()}) en el "
        f"estudio {analisis.estudio.codigo}.",
        "exito",
    )
    return redirect(url_for("bioinformatica.analisis", analisis_id=analisis.id))


@bp.post("/analisis/<int:analisis_id>/finalizar")
@login_required
@rol_requerido(roles.BIOINFORMATICO)
def finalizar_analisis(analisis_id: int):
    """E34.6 y E35: finaliza el análisis e informa el resultado."""
    analisis = _analisis_o_404(analisis_id)
    volver = url_for("bioinformatica.analisis", analisis_id=analisis.id)
    if request.form.get("confirmar") != "1":
        flash("Confirmá que registraste todas las variantes antes de finalizar.", "error")
        return redirect(volver)
    try:
        informe = finalizar(
            analisis,
            g.usuario,
            lambda informe: pdf_desde_plantilla("pdf/resultado.html", informe=informe),
        )
    except (ErrorDeAnalisis, TransicionInvalida, ErrorDePdf) as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(volver)
    except ErrorDeIntegracion as error:
        db.session.rollback()
        flash(f"{error.mensaje} El análisis no se finalizó: probá de nuevo en un rato.", "error")
        return redirect(volver)
    db.session.commit()
    flash(
        f"Finalizaste el estudio {informe.estudio.codigo}: resultado "
        f"{informe.nombre_de_resultado.lower()}. Ya se les avisó al médico y al paciente.",
        "exito",
    )
    return redirect(url_for("bioinformatica.mis"))


def _analisis_o_404(analisis_id: int):
    analisis = analisis_del_bioinformatico(analisis_id, g.usuario)
    if analisis is None:
        abort(404)
    return analisis