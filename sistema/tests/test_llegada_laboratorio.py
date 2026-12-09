"""E26 Registrar llegada al laboratorio central: la llegada del transportista pasa los estudios a
En laboratorio central, arma el sample set (E28) y pide la autorización ministerial (E29) cuando
el sample set se cierra.

El Ministerio responde con el mock de tests/fixtures/apis/ministerio (USE_MOCKS=1 en los tests) y
el Storage guarda en una carpeta temporal.
"""

from datetime import timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from src.core.calendario import ahora, hoy
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio
from src.core.logistica import OrdenDelDia
from src.core.logistica.servicios import ErrorDeLlegada, registrar_llegada
from src.core.muestras import Muestra
from src.core.notificaciones import Aviso
from src.core.sample_sets import MAXIMO_DE_MUESTRAS, EstadoSampleSet, SampleSet, muestras_de
from src.core.sample_sets.autorizacion import solicitar_autorizacion
from src.core.usuarios import roles
from src.core.usuarios.modelos import Usuario
from src.integraciones import ministerio
from src.integraciones.base import ErrorDeIntegracion
from src.web.controllers import logistica as controlador


@pytest.fixture(autouse=True)
def storage_en_tmp(app, tmp_path):
    app.config["STORAGE_CARPETA_MOCK"] = str(tmp_path)


@pytest.fixture
def llegada(
    app, crear_transportista, crear_centro, crear_orden_del_dia, crear_estudio, crear_muestra
):
    """Fábrica: una orden de hoy con una parada y `cantidad` estudios En camino al laboratorio, con
    su muestra en la orden. Hace commit y devuelve los ids."""

    def _crear(
        cantidad: int = 2, retirada: bool = True, pompe_urgente: bool = False, fecha=None
    ) -> dict:
        with app.app_context():
            transportista = crear_transportista("Buenos Aires")
            orden = crear_orden_del_dia(transportista, [crear_centro()], fecha=fecha)
            if retirada:
                orden.paradas[0].retirado_en = ahora()
            estudios = []
            for numero in range(cantidad):
                estudio = crear_estudio(EstadoEstudio.EN_CAMINO_LABORATORIO)
                if pompe_urgente and numero == 0:
                    estudio.pompe_urgente = True
                crear_muestra(estudio).orden_del_dia_id = orden.id
                estudios.append(estudio.id)
            db.session.commit()
            return {
                "usuario_id": transportista.usuario_id,
                "orden_id": orden.id,
                "estudios": estudios,
            }

    return _crear


def _entrar_como(client, usuario_id: int):
    with client.session_transaction() as sesion:
        sesion["usuario_id"] = usuario_id


def _registrar(client, datos: dict):
    _entrar_como(client, datos["usuario_id"])
    return client.post("/orden-del-dia/llegada")


def _estados(ids: list[int]) -> list[EstadoEstudio]:
    db.session.expire_all()
    consulta = sa.select(Estudio.estado).where(Estudio.id.in_(ids)).order_by(Estudio.id)
    return list(db.session.scalars(consulta))


def _sample_sets() -> list[SampleSet]:
    db.session.expire_all()
    return list(db.session.scalars(sa.select(SampleSet).order_by(SampleSet.id)))


def _caido(*_, **__):
    raise ErrorDeIntegracion("Ministerio", "El Ministerio no responde.")


# --- core: registrar_llegada ---


def test_con_paradas_sin_retirar_la_llegada_falla_y_no_cambia_nada(app, llegada):
    datos = llegada(retirada=False)
    with app.app_context():
        orden = db.session.get(OrdenDelDia, datos["orden_id"])
        usuario = db.session.get(Usuario, datos["usuario_id"])

        with pytest.raises(ErrorDeLlegada, match="falta retirar"):
            registrar_llegada(orden, usuario)
        db.session.rollback()

        assert db.session.get(OrdenDelDia, datos["orden_id"]).llegada_en is None
        assert set(_estados(datos["estudios"])) == {EstadoEstudio.EN_CAMINO_LABORATORIO}
        assert _sample_sets() == []


def test_la_llegada_pasa_los_estudios_a_laboratorio_y_arma_el_sample_set(app, llegada):
    datos = llegada(cantidad=3)
    with app.app_context():
        orden = db.session.get(OrdenDelDia, datos["orden_id"])
        usuario = db.session.get(Usuario, datos["usuario_id"])

        cerrados = registrar_llegada(orden, usuario)
        db.session.commit()

        assert cerrados == []
        assert db.session.get(OrdenDelDia, datos["orden_id"]).llegada_en is not None
        assert set(_estados(datos["estudios"])) == {EstadoEstudio.EN_LABORATORIO_CENTRAL}
        (sample_set,) = _sample_sets()
        assert sample_set.estado == EstadoSampleSet.EN_ARMADO
        muestras = db.session.scalars(
            sa.select(Muestra).where(Muestra.orden_del_dia_id == datos["orden_id"])
        ).all()
        assert len(muestras) == 3
        assert {muestra.sample_set_id for muestra in muestras} == {sample_set.id}


def test_la_segunda_llegada_falla(app, llegada):
    datos = llegada()
    with app.app_context():
        orden = db.session.get(OrdenDelDia, datos["orden_id"])
        usuario = db.session.get(Usuario, datos["usuario_id"])
        registrar_llegada(orden, usuario)
        db.session.commit()

        with pytest.raises(ErrorDeLlegada, match="Ya registraste"):
            registrar_llegada(orden, usuario)


def test_solo_el_transportista_de_la_orden_registra_la_llegada(app, llegada, usuario_rapido):
    datos = llegada()
    with app.app_context():
        orden = db.session.get(OrdenDelDia, datos["orden_id"])
        otro = usuario_rapido(roles.TRANSPORTISTA)

        with pytest.raises(ErrorDeLlegada, match="Solo el transportista"):
            registrar_llegada(orden, otro)
        db.session.rollback()

        assert db.session.get(OrdenDelDia, datos["orden_id"]).llegada_en is None
        assert set(_estados(datos["estudios"])) == {EstadoEstudio.EN_CAMINO_LABORATORIO}


def test_la_llegada_es_solo_de_la_orden_de_hoy(app, llegada):
    datos = llegada(fecha=hoy() - timedelta(days=1))
    with app.app_context():
        orden = db.session.get(OrdenDelDia, datos["orden_id"])
        usuario = db.session.get(Usuario, datos["usuario_id"])

        with pytest.raises(ErrorDeLlegada, match="orden de hoy"):
            registrar_llegada(orden, usuario)


def test_la_decima_muestra_cierra_el_sample_set(app, llegada):
    datos = llegada(cantidad=MAXIMO_DE_MUESTRAS)
    with app.app_context():
        orden = db.session.get(OrdenDelDia, datos["orden_id"])
        usuario = db.session.get(Usuario, datos["usuario_id"])

        cerrados = registrar_llegada(orden, usuario)

        assert [sample_set.estado for sample_set in cerrados] == [EstadoSampleSet.CERRADO]


def test_un_pompe_urgente_cierra_el_sample_set_antes_de_las_diez(app, llegada):
    datos = llegada(cantidad=2, pompe_urgente=True)
    with app.app_context():
        orden = db.session.get(OrdenDelDia, datos["orden_id"])
        usuario = db.session.get(Usuario, datos["usuario_id"])

        cerrados = registrar_llegada(orden, usuario)

        assert len(cerrados) == 1
        assert cerrados[0].estado == EstadoSampleSet.CERRADO


# --- controlador: POST /orden-del-dia/llegada ---


def test_el_transportista_registra_la_llegada_desde_la_pantalla(app, client, llegada):
    datos = llegada(cantidad=2)

    respuesta = _registrar(client, datos)

    assert respuesta.status_code == 302
    with app.app_context():
        assert db.session.get(OrdenDelDia, datos["orden_id"]).llegada_en is not None
        assert set(_estados(datos["estudios"])) == {EstadoEstudio.EN_LABORATORIO_CENTRAL}


def test_la_llegada_con_paradas_pendientes_muestra_el_error_y_no_cambia(app, client, llegada):
    datos = llegada(retirada=False)

    respuesta = _registrar(client, datos)

    assert respuesta.status_code == 302
    with app.app_context():
        assert db.session.get(OrdenDelDia, datos["orden_id"]).llegada_en is None
        assert set(_estados(datos["estudios"])) == {EstadoEstudio.EN_CAMINO_LABORATORIO}
    pagina = client.get("/orden-del-dia").get_data(as_text=True)
    assert "Todavía falta retirar" in pagina


def test_otro_rol_no_registra_la_llegada(app, client, login_como, llegada):
    datos = llegada()

    for rol in (roles.ADMINISTRATIVO, roles.PACIENTE):
        assert login_como(rol).post("/orden-del-dia/llegada").status_code == 403

    with app.app_context():
        assert db.session.get(OrdenDelDia, datos["orden_id"]).llegada_en is None


def test_otro_transportista_sin_orden_de_hoy_recibe_404(app, client, llegada, usuario_rapido):
    datos = llegada()
    with app.app_context():
        otro = usuario_rapido(roles.TRANSPORTISTA)
        db.session.commit()
        otro_id = otro.id

    _entrar_como(client, otro_id)

    assert client.post("/orden-del-dia/llegada").status_code == 404
    with app.app_context():
        assert db.session.get(OrdenDelDia, datos["orden_id"]).llegada_en is None


def test_la_segunda_llegada_desde_la_pantalla_no_repite_nada(app, client, llegada):
    datos = llegada()
    _registrar(client, datos)

    _registrar(client, datos)

    with app.app_context():
        (sample_set,) = _sample_sets()
        assert len(muestras_de(sample_set)) == 2


def test_la_decima_muestra_cierra_el_sample_set_y_pide_la_autorizacion_despues_del_commit(
    app, client, llegada, monkeypatch
):
    datos = llegada(cantidad=MAXIMO_DE_MUESTRAS)
    commits = []
    commits_al_pedir = []

    def contar_commit(_sesion):
        commits.append(1)

    def espia(sample_set, *args, **kwargs):
        commits_al_pedir.append(len(commits))
        return solicitar_autorizacion(sample_set, *args, **kwargs)

    sa.event.listen(Session, "after_commit", contar_commit)
    monkeypatch.setattr(controlador, "solicitar_autorizacion", espia)
    try:
        _registrar(client, datos)
    finally:
        sa.event.remove(Session, "after_commit", contar_commit)

    # La autorización se pidió una vez, y ya con el commit de la llegada hecho.
    assert commits_al_pedir == [1]
    # Y después hubo otro commit, el que guarda lo que dejó la autorización.
    assert len(commits) == 2
    with app.app_context():
        (sample_set,) = _sample_sets()
        assert sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO
        assert set(_estados(datos["estudios"])) == {EstadoEstudio.PENDIENTE_ENVIO}


def test_si_el_ministerio_falla_la_llegada_queda_registrada_y_se_avisa(
    app, client, llegada, usuario_rapido, monkeypatch
):
    datos = llegada(cantidad=MAXIMO_DE_MUESTRAS)
    with app.app_context():
        administrativo = usuario_rapido(roles.ADMINISTRATIVO)
        db.session.commit()
        administrativo_id = administrativo.id
    monkeypatch.setattr(ministerio, "autorizar", _caido)

    respuesta = _registrar(client, datos)

    assert respuesta.status_code == 302
    with app.app_context():
        assert db.session.get(OrdenDelDia, datos["orden_id"]).llegada_en is not None
        (sample_set,) = _sample_sets()
        assert sample_set.estado == EstadoSampleSet.CERRADO
        assert set(_estados(datos["estudios"])) == {
            EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL
        }
        avisos = db.session.scalars(
            sa.select(Aviso).where(Aviso.usuario_id == administrativo_id)
        ).all()
        assert len(avisos) == 1
    pagina = client.get("/orden-del-dia").get_data(as_text=True)
    assert "Llegada registrada" in pagina


def test_despues_de_la_llegada_informar_la_ubicacion_da_409(app, client, llegada):
    datos = llegada()
    _registrar(client, datos)

    respuesta = client.post(
        "/orden-del-dia/ubicacion", json={"latitud": "-34.9", "longitud": "-57.9"}
    )

    assert respuesta.status_code == 409


def test_no_hay_rutas_de_recepcion_ni_de_volumen(app):
    rutas = [regla.rule for regla in app.url_map.iter_rules()]

    assert not [ruta for ruta in rutas if "recepcion" in ruta or "volumen" in ruta]


# --- vista ---


def test_el_boton_de_llegada_no_aparece_con_paradas_sin_retirar(app, client, llegada):
    datos = llegada(retirada=False)
    _entrar_como(client, datos["usuario_id"])

    pagina = client.get("/orden-del-dia").get_data(as_text=True)

    assert "Registrar llegada al laboratorio" not in pagina


def test_el_boton_de_llegada_aparece_con_todas_las_paradas_retiradas(app, client, llegada):
    datos = llegada(retirada=True)
    _entrar_como(client, datos["usuario_id"])

    pagina = client.get("/orden-del-dia").get_data(as_text=True)

    assert "Registrar llegada al laboratorio" in pagina


def test_despues_de_la_llegada_se_muestra_la_hora_y_no_el_boton(app, client, llegada):
    datos = llegada()
    _registrar(client, datos)

    pagina = client.get("/orden-del-dia").get_data(as_text=True)

    assert "Llegada registrada" in pagina
    assert "Registrar llegada al laboratorio" not in pagina
