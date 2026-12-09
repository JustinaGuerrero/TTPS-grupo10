"""Controlador del historial de estudios (E11) y del reanálisis (E12).

El paciente ve solo su estudio y el médico tratante solo los de sus pacientes. Un estudio o un
análisis ajeno responde 404, igual que uno inexistente, para no revelar que existe. Las consultas
están en src/core/historial. Lo único que cambia datos es el reanálisis, que pide el médico
tratante sobre un estudio Finalizado (la lógica está en src/core/analisis/reanalisis.py).
"""

import re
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

from src.core.analisis import ErrorDeAnalisis, solicitar_reanalisis
from src.core.database import db
from src.core.estudios import EstadoEstudio
from src.core.historial import (
    BusquedaDeEstudios,
    analisis_visible,
    estudio_del_paciente,
    estudio_visible,
    estudios_del_medico,
)
from src.core.patologias.servicios import buscar_por_id, listar_patologias
from src.core.usuarios import roles
from src.core.usuarios.alta import ErrorDeValidacion
from src.integraciones import storage
from src.integraciones.base import ErrorDeIntegracion
from src.web.helpers.auth import login_required, rol_requerido

bp = Blueprint("historial", __name__, url_prefix="/historial")

SEPARADOR_DE_GENES = re.compile(r"[\s,;]+")


@bp.get("")
@login_required
@rol_requerido(roles.PACIENTE, roles.MEDICO_TRATANTE)
def listar():
    """Episodios 1 y 2: cada estudio con su estado actual. El médico busca por DNI o nombre."""
    if g.usuario.tiene_rol(roles.PACIENTE):
        estudio = estudio_del_paciente(g.usuario)
        return render_template(
            "historial/listado.html", estudios=[estudio] if estudio else [], pagina=None
        )
    busqueda = BusquedaDeEstudios.desde(request.args)
    pagina = estudios_del_medico(g.usuario, busqueda)
    return render_template(
        "historial/listado.html", estudios=pagina.items, pagina=pagina, busqueda=busqueda
    )


@bp.get("/estudios/<int:estudio_id>")
@login_required
@rol_requerido(roles.PACIENTE, roles.MEDICO_TRATANTE)
def detalle(estudio_id: int):
    """Episodios 3 y 4: detalle, línea de tiempo de estados y análisis con su resultado."""
    estudio = estudio_visible(g.usuario, estudio_id)
    if estudio is None:
        abort(404)
    return render_template("historial/detalle.html", estudio=estudio)


@bp.get("/analisis/<int:analisis_id>/resultado")
@login_required
@rol_requerido(roles.PACIENTE, roles.MEDICO_TRATANTE)
def descargar_resultado(analisis_id: int):
    """Episodio 4: descarga el PDF del resultado del análisis desde Storage."""
    analisis = analisis_visible(g.usuario, analisis_id)
    if analisis is None or not analisis.resultado_path:
        abort(404)
    try:
        contenido = storage.bajar(analisis.resultado_path)
    except ErrorDeIntegracion as error:
        if error.status == 404:
            flash("El PDF del resultado todavía no está disponible.", "error")
        else:
            flash(error.mensaje, "error")
        return redirect(url_for("historial.detalle", estudio_id=analisis.estudio_id))
    return send_file(
        BytesIO(contenido),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"{analisis.estudio.codigo}-resultado-{analisis.numero}.pdf",
    )


@bp.get("/estudios/<int:estudio_id>/reanalisis")
@login_required
@rol_requerido(roles.MEDICO_TRATANTE)
def reanalisis(estudio_id: int):
    """E12.2 y E12.3: el médico tratante elige la patología nueva o los genes a analizar."""
    estudio = _estudio_del_medico_o_404(estudio_id)
    if estudio.estado != EstadoEstudio.FINALIZADO:
        return _volver_sin_reanalisis(estudio_id)
    return _formulario_de_reanalisis(estudio)


@bp.post("/estudios/<int:estudio_id>/reanalisis")
@login_required
@rol_requerido(roles.MEDICO_TRATANTE)
def solicitar(estudio_id: int):
    """E12.4 a E12.6: crea el reanálisis, devuelve el estudio a bioinformática y avisa."""
    estudio = _estudio_del_medico_o_404(estudio_id)
    if estudio.estado != EstadoEstudio.FINALIZADO:
        return _volver_sin_reanalisis(estudio_id)

    patologia_id = (request.form.get("patologia_id") or "").strip()
    texto_genes = request.form.get("genes", "")
    hallazgos = request.form.get("evalua_hallazgos_secundarios") == "on"
    es_id = patologia_id.isascii() and patologia_id.isdigit() and len(patologia_id) < 10
    patologia = buscar_por_id(int(patologia_id)) if es_id else None
    datos = {"patologia_id": patologia_id, "genes": texto_genes, "hallazgos": hallazgos}
    if patologia_id and patologia is None:
        errores = {"patologia": "La patología elegida no existe."}
        return _formulario_de_reanalisis(estudio, datos, errores), 400
    try:
        analisis = solicitar_reanalisis(
            estudio,
            g.usuario,
            patologia=patologia,
            genes=SEPARADOR_DE_GENES.split(texto_genes),
            evalua_hallazgos=hallazgos,
        )
    except ErrorDeValidacion as error:
        db.session.rollback()
        flash("Revisá los datos marcados; el reanálisis no se solicitó.", "error")
        return _formulario_de_reanalisis(estudio, datos, error.errores), 400
    except ErrorDeIntegracion as error:
        db.session.rollback()
        flash(f"No se pudo solicitar el reanálisis. {error.mensaje}", "error")
        return _formulario_de_reanalisis(estudio, datos), 503
    except ErrorDeAnalisis as error:
        db.session.rollback()
        flash(str(error), "error")
        return redirect(url_for("historial.detalle", estudio_id=estudio_id))
    numero = analisis.numero - 1
    db.session.commit()
    flash(
        f"Se solicitó el reanálisis {numero}. El estudio volvió al área de bioinformática "
        "y avisamos a los bioinformáticos.",
        "exito",
    )
    return redirect(url_for("historial.detalle", estudio_id=estudio_id))


def _estudio_del_medico_o_404(estudio_id: int):
    estudio = estudio_visible(g.usuario, estudio_id)
    if estudio is None:
        abort(404)
    return estudio


def _volver_sin_reanalisis(estudio_id: int):
    flash("El reanálisis se solicita con el estudio Finalizado.", "aviso")
    return redirect(url_for("historial.detalle", estudio_id=estudio_id))


def _formulario_de_reanalisis(estudio, datos=None, errores=None):
    return render_template(
        "historial/reanalisis.html",
        estudio=estudio,
        patologias=listar_patologias(solo_activas=True),
        datos=datos or {"patologia_id": "", "genes": "", "hallazgos": False},
        errores=errores or {},
    )
