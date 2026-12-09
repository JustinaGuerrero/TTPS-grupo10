"""E12 Solicitar reanálisis: por patología y por genes, permisos, sin costo y registro de cambios.

Los estudios salen de la fábrica crear_estudio en Finalizado; el análisis inicial se cierra a mano
(lo hace #20 al finalizar). Apigen responde con sus mocks (USE_MOCKS=1): FABRY → GLA, y el
buscador de genes devuelve siempre GAA, GAB1 y GABBR1.
"""

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.core.analisis import ErrorDeAnalisis, pendientes, solicitar_reanalisis
from src.core.auditoria import Entidad, RegistroDeCambio
from src.core.database import db
from src.core.estudios import Analisis, EstadoEstudio, TipoAnalisis
from src.core.estudios.analisis_patologias import AnalisisPatologia
from src.core.finanzas.modelos import AsientoFinanciero
from src.core.notificaciones import Aviso
from src.core.pagos.modelos import Presupuesto
from src.core.usuarios import roles
from src.core.usuarios.alta import ErrorDeValidacion
from src.integraciones import apigen
from src.integraciones.base import ErrorDeIntegracion

DATOS_CRUDOS = "estudios/1/datos-crudos-de-prueba.txt"


@pytest.fixture
def contexto(app):
    """Un solo app_context para todo el test: dos anidados se pisarían los savepoints de la base."""
    with app.app_context():
        yield


@pytest.fixture
def entrar_como(client):
    """Inicia la sesión de `client` como `usuario` (los de las fábricas no tienen contraseña)."""

    def _entrar(usuario):
        with client.session_transaction() as sesion:
            sesion["usuario_id"] = usuario.id
        return client

    return _entrar


@pytest.fixture
def finalizado(contexto, crear_estudio):
    """Estudio Finalizado con datos crudos y el análisis inicial cerrado con resultado."""
    estudio = crear_estudio(EstadoEstudio.FINALIZADO, genes=("GAA",))
    estudio.datos_crudos_path = DATOS_CRUDOS
    analisis = estudio.analisis_actual
    analisis.resultado = "negativo"
    analisis.finalizado_en = datetime.now(UTC)
    db.session.commit()
    return estudio


@pytest.fixture
def fabry(contexto, crear_patologia):
    patologia = crear_patologia("Enfermedad de Fabry")
    patologia.codigo_apigen = "FABRY"
    db.session.commit()
    return patologia


@pytest.fixture
def bioinformaticos(contexto, usuario_rapido):
    activos = [usuario_rapido(roles.BIOINFORMATICO), usuario_rapido(roles.BIOINFORMATICO)]
    inactivo = usuario_rapido(roles.BIOINFORMATICO)
    inactivo.activo = False
    db.session.commit()
    return activos, inactivo


def _medico(estudio):
    return estudio.medico_tratante.usuario


def _contar(modelo) -> int:
    return db.session.scalar(sa.select(sa.func.count()).select_from(modelo))


def _genes(analisis: Analisis) -> dict[str, bool]:
    return {g.gen_simbolo: g.agregado_a_mano for g in analisis.genes}


# --- E12.3 a E12.6 en core ---


def test_por_patologia_crea_el_analisis_2_con_los_genes_de_apigen(
    finalizado, fabry, bioinformaticos
):
    activos, inactivo = bioinformaticos

    analisis = solicitar_reanalisis(finalizado, _medico(finalizado), patologia=fabry)
    db.session.commit()

    assert analisis.numero == 2
    assert analisis.tipo == TipoAnalisis.REANALISIS
    assert analisis.disponible_en is not None
    assert analisis.solicitado_por == _medico(finalizado).id
    assert _genes(analisis) == {"GLA": False}
    [fila] = db.session.scalars(
        sa.select(AnalisisPatologia).where(AnalisisPatologia.analisis_id == analisis.id)
    ).all()
    assert fila.patologia_id == fabry.id
    assert finalizado.estado == EstadoEstudio.EN_AREA_BIOINFORMATICA
    ultimo = finalizado.historial[-1]
    assert (ultimo.estado_anterior, ultimo.estado_nuevo) == (
        EstadoEstudio.FINALIZADO,
        EstadoEstudio.EN_AREA_BIOINFORMATICA,
    )
    assert ultimo.usuario_id == _medico(finalizado).id
    # Mismos datos crudos.
    assert finalizado.datos_crudos_path == DATOS_CRUDOS
    avisados = set(
        db.session.scalars(sa.select(Aviso.usuario_id).where(Aviso.estudio_id == finalizado.id))
    )
    assert avisados == {b.id for b in activos}
    assert inactivo.id not in avisados


def test_solo_por_genes_no_tiene_patologias_y_los_genes_son_a_mano(finalizado):
    analisis = solicitar_reanalisis(
        finalizado, _medico(finalizado), genes=["gab1", " GABBR1 "], evalua_hallazgos=True
    )
    db.session.commit()

    assert _genes(analisis) == {"GAB1": True, "GABBR1": True}
    assert analisis.evalua_hallazgos_secundarios is True
    assert _contar(AnalisisPatologia) == 0


def test_un_gen_a_mano_que_tambien_da_apigen_cuenta_como_de_apigen(finalizado, crear_patologia):
    pompe = crear_patologia("Enfermedad de Pompe")
    pompe.codigo_apigen = "POMPE"

    analisis = solicitar_reanalisis(finalizado, _medico(finalizado), pompe, ["GAA", "GAB1"])

    assert _genes(analisis) == {"GAA": False, "GAB1": True}


def test_el_reanalisis_queda_en_el_registro_de_cambios_con_los_genes(finalizado, fabry):
    solicitar_reanalisis(finalizado, _medico(finalizado), patologia=fabry, genes=["GAB1"])
    db.session.commit()

    filas = db.session.scalars(
        sa.select(RegistroDeCambio).where(
            RegistroDeCambio.entidad == Entidad.ESTUDIO,
            RegistroDeCambio.entidad_id == finalizado.id,
        )
    ).all()
    por_campo = {f.campo: f for f in filas}
    assert por_campo["genes"].valor_nuevo == "GAB1, GLA"
    assert por_campo["genes"].usuario_id == _medico(finalizado).id
    assert por_campo["patologias"].valor_nuevo == "Enfermedad de Fabry"
    assert por_campo["genes_a_mano"].valor_nuevo == "GAB1"


def test_no_crea_presupuesto_ni_asiento(finalizado, fabry):
    presupuestos, asientos = _contar(Presupuesto), _contar(AsientoFinanciero)

    solicitar_reanalisis(finalizado, _medico(finalizado), patologia=fabry)
    db.session.commit()

    assert _contar(Presupuesto) == presupuestos
    assert _contar(AsientoFinanciero) == asientos


def test_el_reanalisis_aparece_en_los_pendientes_del_bioinformatico(finalizado, fabry):
    analisis = solicitar_reanalisis(finalizado, _medico(finalizado), patologia=fabry)
    db.session.commit()

    assert analisis in pendientes()


# --- Reglas: estado, datos, permisos y Apigen ---


@pytest.mark.parametrize("estado", [EstadoEstudio.EN_ANALISIS, EstadoEstudio.CREADO])
def test_un_estudio_no_finalizado_no_se_reanaliza(contexto, crear_estudio, fabry, estado):
    estudio = crear_estudio(estado)

    with pytest.raises(ErrorDeAnalisis, match="Finalizado"):
        solicitar_reanalisis(estudio, _medico(estudio), patologia=fabry)
    assert len(estudio.analisis) == 1


def test_finalizado_con_el_analisis_abierto_es_un_error(contexto, crear_estudio, fabry):
    estudio = crear_estudio(EstadoEstudio.FINALIZADO)

    with pytest.raises(ErrorDeAnalisis, match="abierto"):
        solicitar_reanalisis(estudio, _medico(estudio), patologia=fabry)


def test_sin_patologia_ni_genes_es_un_error(finalizado):
    with pytest.raises(ErrorDeValidacion) as error:
        solicitar_reanalisis(finalizado, _medico(finalizado), genes=["", "  "])

    assert "patologia" in error.value.errores
    assert finalizado.estado == EstadoEstudio.FINALIZADO


def test_un_gen_que_no_existe_es_un_error(finalizado):
    with pytest.raises(ErrorDeValidacion) as error:
        solicitar_reanalisis(finalizado, _medico(finalizado), genes=["ZZZ9"])

    assert "ZZZ9" in error.value.errores["genes_a_mano"]


def test_una_patologia_inactiva_es_un_error(finalizado, crear_patologia):
    inactiva = crear_patologia(activa=False)

    with pytest.raises(ErrorDeValidacion):
        solicitar_reanalisis(finalizado, _medico(finalizado), patologia=inactiva)


def test_otro_medico_no_puede_pedirlo_en_core(finalizado, fabry, usuario_rapido):
    with pytest.raises(ErrorDeAnalisis):
        solicitar_reanalisis(finalizado, usuario_rapido(roles.MEDICO_TRATANTE), patologia=fabry)


def test_si_apigen_falla_no_se_crea_nada(finalizado, fabry, monkeypatch):
    def caido(*args, **kwargs):
        raise ErrorDeIntegracion("Apigen", "Apigen no responde.")

    monkeypatch.setattr(apigen, "genes_de_patologia", caido)
    antes = _contar(Analisis)

    with pytest.raises(ErrorDeIntegracion):
        solicitar_reanalisis(finalizado, _medico(finalizado), patologia=fabry)
    db.session.rollback()

    assert _contar(Analisis) == antes
    assert finalizado.estado == EstadoEstudio.FINALIZADO


# --- Pantallas (E12.1 a E12.3) ---


def test_el_medico_tratante_ve_el_boton_y_el_historial_de_cambios(finalizado, entrar_como):
    respuesta = entrar_como(_medico(finalizado)).get(f"/historial/estudios/{finalizado.id}")

    assert respuesta.status_code == 200
    assert f"/historial/estudios/{finalizado.id}/reanalisis" in respuesta.text
    assert "Solicitar reanálisis" in respuesta.text
    assert f"/auditoria/estudio/{finalizado.id}" in respuesta.text


def test_sin_estudio_finalizado_no_hay_boton(contexto, crear_estudio, entrar_como):
    estudio = crear_estudio(EstadoEstudio.EN_ANALISIS)

    respuesta = entrar_como(_medico(estudio)).get(f"/historial/estudios/{estudio.id}")

    assert "Solicitar reanálisis" not in respuesta.text
    assert f"/auditoria/estudio/{estudio.id}" in respuesta.text


def test_el_paciente_no_ve_el_boton(finalizado, entrar_como):
    respuesta = entrar_como(finalizado.paciente.usuario).get(f"/historial/estudios/{finalizado.id}")

    assert respuesta.status_code == 200
    assert "Solicitar reanálisis" not in respuesta.text
    assert "/auditoria/" not in respuesta.text


def test_el_formulario_ofrece_solo_las_patologias_activas(
    finalizado, fabry, crear_patologia, entrar_como
):
    crear_patologia("Patología dada de baja", activa=False)

    respuesta = entrar_como(_medico(finalizado)).get(
        f"/historial/estudios/{finalizado.id}/reanalisis"
    )

    assert respuesta.status_code == 200
    assert "Enfermedad de Fabry" in respuesta.text
    assert "Patología dada de baja" not in respuesta.text


def test_el_post_por_patologia_reanaliza_y_el_historial_muestra_los_dos_analisis(
    finalizado, fabry, entrar_como
):
    cliente = entrar_como(_medico(finalizado))
    asientos = _contar(AsientoFinanciero)

    respuesta = cliente.post(
        f"/historial/estudios/{finalizado.id}/reanalisis",
        data={"patologia_id": str(fabry.id), "genes": ""},
        follow_redirects=True,
    )

    assert respuesta.status_code == 200
    assert "Se solicitó el reanálisis 1" in respuesta.text
    assert "En área de bioinformática" in respuesta.text
    assert 'id="analisis-1"' in respuesta.text
    assert 'id="analisis-2"' in respuesta.text
    assert "Reanálisis 1" in respuesta.text
    assert _contar(AsientoFinanciero) == asientos


def test_el_post_sin_patologia_ni_genes_responde_400(finalizado, entrar_como):
    respuesta = entrar_como(_medico(finalizado)).post(
        f"/historial/estudios/{finalizado.id}/reanalisis", data={"patologia_id": "", "genes": ""}
    )

    assert respuesta.status_code == 400
    assert "Elegí una patología o al menos un gen" in respuesta.text
    assert len(finalizado.analisis) == 1


def test_el_post_con_apigen_caido_muestra_el_error(finalizado, fabry, entrar_como, monkeypatch):
    def caido(*args, **kwargs):
        raise ErrorDeIntegracion("Apigen", "Apigen no responde.")

    monkeypatch.setattr(apigen, "genes_de_patologia", caido)

    respuesta = entrar_como(_medico(finalizado)).post(
        f"/historial/estudios/{finalizado.id}/reanalisis", data={"patologia_id": str(fabry.id)}
    )

    assert respuesta.status_code == 503
    assert "Apigen no responde" in respuesta.text
    assert _contar(Analisis) == 1


def test_con_el_estudio_no_finalizado_vuelve_al_detalle(contexto, crear_estudio, entrar_como):
    estudio = crear_estudio(EstadoEstudio.EN_ANALISIS)
    cliente = entrar_como(_medico(estudio))

    get = cliente.get(f"/historial/estudios/{estudio.id}/reanalisis")
    post = cliente.post(f"/historial/estudios/{estudio.id}/reanalisis", data={"genes": "GAB1"})

    assert get.status_code == 302
    assert post.status_code == 302
    assert post.headers["Location"].endswith(f"/historial/estudios/{estudio.id}")
    assert len(estudio.analisis) == 1


@pytest.mark.parametrize("metodo", ["get", "post"])
def test_un_medico_ajeno_recibe_404(finalizado, usuario_rapido, entrar_como, metodo):
    ajeno = usuario_rapido(roles.MEDICO_TRATANTE)
    db.session.commit()

    respuesta = getattr(entrar_como(ajeno), metodo)(
        f"/historial/estudios/{finalizado.id}/reanalisis", data={"genes": "GAB1"}
    )

    assert respuesta.status_code == 404


@pytest.mark.parametrize("metodo", ["get", "post"])
def test_el_paciente_recibe_403(finalizado, entrar_como, metodo):
    respuesta = getattr(entrar_como(finalizado.paciente.usuario), metodo)(
        f"/historial/estudios/{finalizado.id}/reanalisis", data={"genes": "GAB1"}
    )

    assert respuesta.status_code == 403
    assert len(finalizado.analisis) == 1
