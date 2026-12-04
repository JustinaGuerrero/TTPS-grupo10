"""E28 Armar sample set: agregar las muestras, cerrar con 10 o con un Pompe urgente, y el listado
y el detalle del administrativo."""

import pytest
import sqlalchemy as sa

from src.core.auditoria import Accion, Entidad, RegistroDeCambio
from src.core.calendario import ahora
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio, HistorialEstado
from src.core.muestras import MotivoInsuficiente, Muestra
from src.core.pacientes import Paciente
from src.core.sample_sets import (
    MAXIMO_DE_MUESTRAS,
    ErrorDeSampleSet,
    EstadoSampleSet,
    SampleSet,
    agregar_muestra,
    cerrar,
    en_armado,
    listar,
    muestras_de,
)
from src.core.usuarios import buscar_por_email, roles


@pytest.fixture
def muestra_en_laboratorio(crear_estudio, crear_muestra):
    """Fábrica: una muestra cuyo estudio está En laboratorio central. No hace commit."""

    def _crear(pompe_urgente: bool = False) -> Muestra:
        estudio = crear_estudio(estado=EstadoEstudio.EN_LABORATORIO_CENTRAL)
        if pompe_urgente:
            estudio.pompe_urgente = True
        return crear_muestra(estudio)

    return _crear


def _registros(sample_set: SampleSet) -> list[RegistroDeCambio]:
    consulta = (
        sa.select(RegistroDeCambio)
        .where(
            RegistroDeCambio.entidad == Entidad.SAMPLE_SET,
            RegistroDeCambio.entidad_id == sample_set.id,
        )
        .order_by(RegistroDeCambio.id)
    )
    return list(db.session.scalars(consulta))


# --- E28.1, E28.3 y E28.5: de a una muestra hasta 10 ---


def test_la_primera_muestra_abre_un_sample_set_en_armado(app, muestra_en_laboratorio):
    with app.app_context():
        muestra = muestra_en_laboratorio()

        cerrado = agregar_muestra(muestra)

        assert cerrado is None
        sample_set = en_armado()
        assert sample_set is not None
        assert muestra.sample_set_id == sample_set.id
        assert muestra.estudio.estado == EstadoEstudio.EN_LABORATORIO_CENTRAL


def test_nueve_muestras_siguen_en_armado_y_la_decima_lo_cierra(app, muestra_en_laboratorio):
    with app.app_context():
        muestras = [muestra_en_laboratorio() for _ in range(MAXIMO_DE_MUESTRAS)]
        for muestra in muestras[:-1]:
            assert agregar_muestra(muestra) is None
        sample_set = en_armado()
        assert len(muestras_de(sample_set)) == MAXIMO_DE_MUESTRAS - 1

        cerrado = agregar_muestra(muestras[-1])

        assert cerrado is sample_set
        assert sample_set.estado == EstadoSampleSet.CERRADO
        assert sample_set.cerrado_en is not None
        assert len(muestras_de(sample_set)) == MAXIMO_DE_MUESTRAS
        assert {m.estudio.estado for m in muestras} == {
            EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL
        }
        assert en_armado() is None


def test_despues_de_cerrar_la_siguiente_muestra_abre_otro(app, muestra_en_laboratorio):
    with app.app_context():
        primero = None
        for _ in range(MAXIMO_DE_MUESTRAS):
            primero = agregar_muestra(muestra_en_laboratorio()) or primero
        siguiente = muestra_en_laboratorio()

        assert agregar_muestra(siguiente) is None

        nuevo = en_armado()
        assert nuevo.id != primero.id
        assert siguiente.sample_set_id == nuevo.id
        assert len(muestras_de(primero)) == MAXIMO_DE_MUESTRAS


def test_el_cierre_deja_el_cambio_de_estado_de_cada_estudio(
    app, muestra_en_laboratorio, crear_usuario
):
    with app.app_context():
        transportista = buscar_por_email(crear_usuario(roles.TRANSPORTISTA))
        muestra = muestra_en_laboratorio(pompe_urgente=True)

        sample_set = agregar_muestra(muestra, transportista)

        historial = db.session.scalars(
            sa.select(HistorialEstado)
            .where(HistorialEstado.estudio_id == muestra.estudio_id)
            .order_by(HistorialEstado.id.desc())
        ).first()
        assert historial.estado_nuevo == EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL
        assert historial.usuario_id == transportista.id
        assert f"n.° {sample_set.id}" in historial.motivo


# --- E28.2 y E28.4: Pompe urgente ---


def test_un_pompe_urgente_solo_cierra_el_sample_set_con_una_muestra(app, muestra_en_laboratorio):
    with app.app_context():
        muestra = muestra_en_laboratorio(pompe_urgente=True)

        cerrado = agregar_muestra(muestra)

        assert cerrado is not None
        assert cerrado.estado == EstadoSampleSet.CERRADO
        assert muestras_de(cerrado) == [muestra]
        assert muestra.estudio.estado == EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL


def test_un_pompe_urgente_en_un_sample_set_con_tres_lo_cierra_con_cuatro(
    app, muestra_en_laboratorio
):
    with app.app_context():
        comunes = [muestra_en_laboratorio() for _ in range(3)]
        for muestra in comunes:
            assert agregar_muestra(muestra) is None
        urgente = muestra_en_laboratorio(pompe_urgente=True)

        cerrado = agregar_muestra(urgente)

        assert cerrado is not None
        assert len(muestras_de(cerrado)) == 4
        assert {m.estudio.estado for m in [*comunes, urgente]} == {
            EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL
        }


# --- Muestras que no pueden entrar ---


def test_una_muestra_de_un_estudio_que_no_esta_en_laboratorio_central_no_entra(
    app, crear_estudio, crear_muestra
):
    with app.app_context():
        estudio = crear_estudio(estado=EstadoEstudio.EN_CAMINO_LABORATORIO)
        muestra = crear_muestra(estudio)

        with pytest.raises(ErrorDeSampleSet, match="En laboratorio central"):
            agregar_muestra(muestra)

        assert muestra.sample_set_id is None
        assert en_armado() is None


def test_una_muestra_ya_incluida_no_entra_de_nuevo(app, muestra_en_laboratorio):
    with app.app_context():
        muestra = muestra_en_laboratorio()
        agregar_muestra(muestra)
        sample_set = en_armado()

        with pytest.raises(ErrorDeSampleSet, match="ya está en el sample set"):
            agregar_muestra(muestra)

        assert len(muestras_de(sample_set)) == 1


def test_una_muestra_que_no_sirve_no_entra(app, muestra_en_laboratorio):
    with app.app_context():
        muestra = muestra_en_laboratorio()
        muestra.insuficiente_motivo = MotivoInsuficiente.ADN
        muestra.insuficiente_en = ahora()

        with pytest.raises(ErrorDeSampleSet, match="nueva extracción"):
            agregar_muestra(muestra)


def test_solo_se_cierra_un_sample_set_en_armado_y_con_muestras(
    app, muestra_en_laboratorio, crear_sample_set
):
    with app.app_context():
        vacio = crear_sample_set()
        with pytest.raises(ErrorDeSampleSet, match="no tiene muestras"):
            cerrar(vacio)

        cerrado = crear_sample_set([muestra_en_laboratorio()], estado=EstadoSampleSet.CERRADO)
        with pytest.raises(ErrorDeSampleSet, match="solo se cierra uno en armado"):
            cerrar(cerrado)


# --- Registro de cambios (E43) ---


def test_el_alta_cada_muestra_y_el_cierre_quedan_en_el_registro_de_cambios(
    app, muestra_en_laboratorio
):
    with app.app_context():
        comun = muestra_en_laboratorio()
        agregar_muestra(comun)
        urgente = muestra_en_laboratorio(pompe_urgente=True)
        sample_set = agregar_muestra(urgente)

        registros = _registros(sample_set)

        resumen = [(r.accion, r.campo, r.valor_anterior, r.valor_nuevo) for r in registros]
        assert resumen == [
            (Accion.ALTA, "estado", None, "En armado"),
            (Accion.MODIFICACION, "muestras", "0", "1"),
            (Accion.MODIFICACION, "muestras", "1", "2"),
            (Accion.MODIFICACION, "estado", "En armado", "Cerrado"),
        ]
        assert comun.estudio.codigo in registros[1].detalle
        assert "Pompe urgente" in registros[3].detalle


def test_si_la_transaccion_se_revierte_no_queda_nada(app, muestra_en_laboratorio):
    with app.app_context():
        muestra = muestra_en_laboratorio(pompe_urgente=True)
        db.session.commit()
        muestra_id = muestra.id

        agregar_muestra(muestra)
        db.session.rollback()

        assert db.session.get(Muestra, muestra_id).sample_set_id is None
        assert db.session.scalar(sa.select(sa.func.count(SampleSet.id))) == 0
        assert db.session.get(Muestra, muestra_id).estudio.estado == (
            EstadoEstudio.EN_LABORATORIO_CENTRAL
        )


# --- Listado y detalle del administrativo ---


def test_listar_trae_la_cantidad_y_si_hay_un_pompe_urgente(
    app, muestra_en_laboratorio, crear_sample_set
):
    with app.app_context():
        viejo = crear_sample_set(
            [muestra_en_laboratorio(pompe_urgente=True)], estado=EstadoSampleSet.CERRADO
        )
        nuevo = crear_sample_set([muestra_en_laboratorio(), muestra_en_laboratorio()])

        filas = listar().items

        assert [(f.sample_set.id, f.cantidad, f.pompe_urgente) for f in filas] == [
            (nuevo.id, 2, False),
            (viejo.id, 1, True),
        ]


def test_el_administrativo_ve_el_listado_y_el_detalle(
    app, client, login_como, muestra_en_laboratorio
):
    with app.app_context():
        muestra = muestra_en_laboratorio(pompe_urgente=True)
        sample_set = agregar_muestra(muestra)
        db.session.commit()
        sample_set_id, codigo = sample_set.id, muestra.estudio.codigo
    login_como(roles.ADMINISTRATIVO)

    listado = client.get("/sample-sets")
    detalle = client.get(f"/sample-sets/{sample_set_id}")

    assert listado.status_code == 200
    texto = listado.get_data(as_text=True)
    assert f"sample-set-{sample_set_id}" in texto
    assert "Cerrado" in texto
    assert "Pompe urgente" in texto
    assert detalle.status_code == 200
    texto = detalle.get_data(as_text=True)
    assert codigo in texto
    assert f"/auditoria/sample_set/{sample_set_id}" in texto
    assert client.get(f"/auditoria/sample_set/{sample_set_id}").status_code == 200


def test_listado_vacio(client, login_como):
    login_como(roles.ADMINISTRATIVO)

    respuesta = client.get("/sample-sets")

    assert respuesta.status_code == 200
    assert 'id="sin-sample-sets"' in respuesta.get_data(as_text=True)


def test_un_sample_set_que_no_existe_responde_404(client, login_como):
    login_como(roles.ADMINISTRATIVO)

    assert client.get("/sample-sets/999999").status_code == 404


@pytest.mark.parametrize(
    "rol",
    [
        roles.TRANSPORTISTA,
        roles.PACIENTE,
        roles.MEDICO_TRATANTE,
        roles.BIOINFORMATICO,
        roles.GERENTE_MEDICO,
        roles.ADMINISTRADOR_GENERAL,
    ],
)
def test_los_otros_roles_no_entran(client, login_como, rol):
    login_como(rol)

    assert client.get("/sample-sets").status_code == 403


def test_sin_sesion_redirige_al_login(client):
    respuesta = client.get("/sample-sets")

    assert respuesta.status_code == 302
    assert "/login" in respuesta.headers["Location"]


def test_el_menu_del_administrativo_tiene_sample_sets(client, login_como):
    login_como(roles.ADMINISTRATIVO)

    assert 'href="/sample-sets"' in client.get("/").get_data(as_text=True)


# --- Demo ---


def test_flask_demo_en_pendiente_de_autorizacion_ministerial_deja_un_sample_set_cerrado(app):
    assert app.test_cli_runner().invoke(args=["seeds"]).exit_code == 0

    resultado = app.test_cli_runner().invoke(args=["demo", "pendiente_autorizacion_ministerial"])

    assert resultado.exit_code == 0, resultado.output
    with app.app_context():
        usuario = buscar_por_email("demo.1@exoma.test")
        muestra = db.session.scalars(
            sa.select(Muestra)
            .join(Muestra.estudio)
            .join(Estudio.paciente)
            .where(Paciente.usuario_id == usuario.id)
        ).one()
        assert muestra.estudio.estado == EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL
        assert muestra.sample_set.estado == EstadoSampleSet.CERRADO
        assert _registros(muestra.sample_set)
