"""E30 Programar retiro: el administrativo elige un día y una hora hábiles, el sistema se los manda
a FedEx junto con el lugar del retiro, guarda la URL de estado que devuelve y pasa el sample set a
Retiro programado.

FedEx no llama al sistema. Estos tests no salen a la red: el cliente se prueba con
httpx.MockTransport y con los mocks de tests/fixtures/apis/fedex.
"""

import json
from datetime import date, datetime, time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa

from src.core.auditoria import Entidad, RegistroDeCambio
from src.core.calendario import ZONA_HORARIA
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio
from src.core.sample_sets import EstadoSampleSet, SampleSet, programar_retiro
from src.core.sample_sets import retiro as modulo_retiro
from src.core.sample_sets.servicios import ErrorDeSampleSet
from src.core.usuarios import buscar_por_email, roles
from src.core.usuarios.modelos import Usuario
from src.integraciones import fedex
from src.integraciones.base import ClienteApi, ErrorDeIntegracion

# Hoy, en estos tests, es sábado 5/12/2026 a las 12:00.
AHORA = datetime(2026, 12, 5, 12, 0, tzinfo=ZONA_HORARIA)
MIERCOLES = date(2026, 12, 9)
FERIADO = date(2026, 12, 8)  # Inmaculada Concepción, martes
SABADO = date(2026, 12, 12)
VIERNES_PASADO = date(2026, 12, 4)


@pytest.fixture(autouse=True)
def hoy_es_sabado_5_de_diciembre(monkeypatch):
    monkeypatch.setattr(modulo_retiro, "ahora", lambda: AHORA)


@pytest.fixture
def llamadas_a_fedex(monkeypatch):
    """Reemplaza el pedido a FedEx por uno que anota con qué se lo llamó (día, hora y lugar)."""
    llamadas = []

    def falso(dia, hora, lugar, **_):
        llamadas.append((dia, hora, lugar))
        numero = len(llamadas)
        return fedex.RetiroFedex(
            id=f"FDX-{numero}", url_estado=f"https://fedex.prueba.test/retiros/FDX-{numero}"
        )

    monkeypatch.setattr(fedex, "programar_retiro", falso)
    return llamadas


def _fedex_caido(*_, **__):
    raise ErrorDeIntegracion("FedEx", "FedEx no responde.")


@pytest.fixture
def sample_set_pendiente(app, crear_estudio, crear_muestra, crear_sample_set):
    """Fábrica: un sample set Pendiente de retiro con dos estudios en Pendiente de envío. Hace
    commit y devuelve el id."""

    def _crear(estado: EstadoSampleSet = EstadoSampleSet.PENDIENTE_RETIRO) -> int:
        with app.app_context():
            muestras = [
                crear_muestra(crear_estudio(estado=EstadoEstudio.PENDIENTE_ENVIO)) for _ in range(2)
            ]
            sample_set = crear_sample_set(muestras, estado=estado)
            db.session.commit()
            return sample_set.id

    return _crear


@pytest.fixture
def administrativo(app, crear_usuario):
    email = crear_usuario(roles.ADMINISTRATIVO)
    with app.app_context():
        return buscar_por_email(email).id


def _recargar(sample_set_id: int) -> SampleSet:
    db.session.expire_all()
    return db.session.get(SampleSet, sample_set_id)


def _estados_de_los_estudios() -> set[EstadoEstudio]:
    db.session.expire_all()
    return set(db.session.scalars(sa.select(Estudio.estado)))


def _registros(sample_set_id: int) -> list[RegistroDeCambio]:
    consulta = sa.select(RegistroDeCambio).where(
        RegistroDeCambio.entidad == Entidad.SAMPLE_SET,
        RegistroDeCambio.entidad_id == sample_set_id,
    )
    return list(db.session.scalars(consulta))


# --- E30.2 a E30.4: programar el retiro ---


def test_programar_el_retiro_pasa_el_sample_set_a_retiro_programado(
    app, sample_set_pendiente, administrativo, llamadas_a_fedex
):
    sample_set_id = sample_set_pendiente()
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_id)

        programar_retiro(
            sample_set, datetime(2026, 12, 9, 10, 30), db.session.get(Usuario, administrativo)
        )
        db.session.commit()

        sample_set = _recargar(sample_set_id)
        assert sample_set.estado == EstadoSampleSet.RETIRO_PROGRAMADO
        assert sample_set.retiro_programado_para == datetime(
            2026, 12, 9, 10, 30, tzinfo=ZONA_HORARIA
        )
        assert sample_set.retiro_programado_en == AHORA
        assert sample_set.retiro_programado_por == administrativo
        assert sample_set.url_estado_retiro == "https://fedex.prueba.test/retiros/FDX-1"
        # FedEx recibió el día, la hora y el lugar del retiro (la dirección del laboratorio).
        direccion = app.config["LABORATORIO_DIRECCION"]
        assert llamadas_a_fedex == [(MIERCOLES, time(10, 30), direccion)]


def test_programar_el_retiro_queda_en_el_registro_de_cambios(
    app, sample_set_pendiente, administrativo, llamadas_a_fedex
):
    sample_set_id = sample_set_pendiente()
    with app.app_context():
        programar_retiro(
            db.session.get(SampleSet, sample_set_id),
            datetime(2026, 12, 9, 10, 30),
            db.session.get(Usuario, administrativo),
        )
        db.session.commit()

        cambios = {registro.campo: registro for registro in _registros(sample_set_id)}
        assert cambios["estado"].valor_anterior == "Pendiente de retiro"
        assert cambios["estado"].valor_nuevo == "Retiro programado"
        assert cambios["retiro_programado_para"].valor_nuevo == "09/12/2026 10:30"
        assert cambios["url_estado_retiro"].valor_nuevo.endswith("/FDX-1")
        assert {registro.usuario_id for registro in cambios.values()} == {administrativo}


def test_los_estudios_siguen_en_pendiente_de_envio(
    app, sample_set_pendiente, administrativo, llamadas_a_fedex
):
    sample_set_id = sample_set_pendiente()
    with app.app_context():
        programar_retiro(
            db.session.get(SampleSet, sample_set_id),
            datetime(2026, 12, 9, 10, 30),
            db.session.get(Usuario, administrativo),
        )
        db.session.commit()

        assert _estados_de_los_estudios() == {EstadoEstudio.PENDIENTE_ENVIO}


@pytest.mark.parametrize(
    ("fecha_hora", "motivo"),
    [
        pytest.param(datetime(2026, 12, 12, 10, 0), "lunes a viernes", id="sábado"),
        pytest.param(datetime(2026, 12, 8, 10, 0), "feriados", id="feriado"),
        pytest.param(datetime(2026, 12, 9, 19, 0), "9 a 18", id="19 h"),
        pytest.param(datetime(2026, 12, 9, 18, 0), "9 a 18", id="18 h en punto"),
        pytest.param(datetime(2026, 12, 9, 8, 59), "9 a 18", id="antes de las 9"),
        pytest.param(datetime(2026, 12, 4, 10, 0), "futuros", id="día pasado"),
    ],
)
def test_un_dia_u_hora_no_validos_dan_error_y_no_cambian_nada(
    app, sample_set_pendiente, administrativo, llamadas_a_fedex, fecha_hora, motivo
):
    sample_set_id = sample_set_pendiente()
    with app.app_context():
        with pytest.raises(ErrorDeSampleSet, match=motivo):
            programar_retiro(
                db.session.get(SampleSet, sample_set_id),
                fecha_hora,
                db.session.get(Usuario, administrativo),
            )
        db.session.rollback()

        sample_set = _recargar(sample_set_id)
        assert sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO
        assert sample_set.url_estado_retiro is None
        assert sample_set.retiro_programado_para is None
        assert llamadas_a_fedex == []
        assert _registros(sample_set_id) == []


def test_las_9_y_las_17_59_son_horas_validas(
    app, sample_set_pendiente, administrativo, llamadas_a_fedex
):
    primero, segundo = sample_set_pendiente(), sample_set_pendiente()
    with app.app_context():
        usuario = db.session.get(Usuario, administrativo)

        programar_retiro(db.session.get(SampleSet, primero), datetime(2026, 12, 9, 9, 0), usuario)
        programar_retiro(db.session.get(SampleSet, segundo), datetime(2026, 12, 9, 17, 59), usuario)

        assert [hora for _, hora, _ in llamadas_a_fedex] == [time(9, 0), time(17, 59)]


@pytest.mark.parametrize(
    "estado", [EstadoSampleSet.EN_ARMADO, EstadoSampleSet.CERRADO, EstadoSampleSet.DESPACHADO]
)
def test_un_sample_set_en_otro_estado_da_error(
    app, sample_set_pendiente, administrativo, llamadas_a_fedex, estado
):
    sample_set_id = sample_set_pendiente(estado)
    with app.app_context():
        with pytest.raises(ErrorDeSampleSet, match="Pendiente de retiro"):
            programar_retiro(
                db.session.get(SampleSet, sample_set_id),
                datetime(2026, 12, 9, 10, 0),
                db.session.get(Usuario, administrativo),
            )

        assert llamadas_a_fedex == []


def test_el_segundo_intento_de_programar_el_mismo_sample_set_da_error(
    app, sample_set_pendiente, administrativo, llamadas_a_fedex
):
    sample_set_id = sample_set_pendiente()
    with app.app_context():
        usuario = db.session.get(Usuario, administrativo)
        programar_retiro(
            db.session.get(SampleSet, sample_set_id), datetime(2026, 12, 9, 10), usuario
        )
        db.session.commit()

        with pytest.raises(ErrorDeSampleSet, match="ya tiene el retiro programado"):
            programar_retiro(
                db.session.get(SampleSet, sample_set_id), datetime(2026, 12, 9, 11), usuario
            )

        assert len(llamadas_a_fedex) == 1
        assert _recargar(sample_set_id).url_estado_retiro.endswith("/FDX-1")


def test_si_fedex_esta_caido_el_sample_set_no_cambia(
    app, sample_set_pendiente, administrativo, monkeypatch
):
    sample_set_id = sample_set_pendiente()
    monkeypatch.setattr(fedex, "programar_retiro", _fedex_caido)
    with app.app_context():
        with pytest.raises(ErrorDeIntegracion, match="FedEx no responde"):
            programar_retiro(
                db.session.get(SampleSet, sample_set_id),
                datetime(2026, 12, 9, 10, 0),
                db.session.get(Usuario, administrativo),
            )
        db.session.rollback()

        sample_set = _recargar(sample_set_id)
        assert sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO
        assert sample_set.url_estado_retiro is None
        assert _registros(sample_set_id) == []


def test_sin_la_direccion_del_laboratorio_no_se_programa(
    app, sample_set_pendiente, administrativo, llamadas_a_fedex
):
    sample_set_id = sample_set_pendiente()
    app.config["LABORATORIO_DIRECCION"] = None
    with app.app_context():
        with pytest.raises(ErrorDeSampleSet, match="LABORATORIO_DIRECCION"):
            programar_retiro(
                db.session.get(SampleSet, sample_set_id),
                datetime(2026, 12, 9, 10, 0),
                db.session.get(Usuario, administrativo),
            )

        assert llamadas_a_fedex == []


# --- controlador: POST /sample-sets/<id>/retiro ---


def _programar(cliente, sample_set_id: int, dia="2026-12-09", hora="10:30"):
    return cliente.post(
        f"/sample-sets/{sample_set_id}/retiro",
        data={"dia": dia, "hora": hora},
        follow_redirects=True,
    )


def test_el_administrativo_programa_el_retiro_desde_el_detalle(
    app, autenticar_como, crear_usuario, sample_set_pendiente, llamadas_a_fedex
):
    sample_set_id = sample_set_pendiente()
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    pagina = _programar(cliente, sample_set_id).get_data(as_text=True)

    assert "Retiro programado para el 09/12/2026 a las 10:30" in pagina
    assert "Ver el estado en FedEx" in pagina
    assert "https://fedex.prueba.test/retiros/FDX-1" in pagina
    with app.app_context():
        assert _recargar(sample_set_id).estado == EstadoSampleSet.RETIRO_PROGRAMADO


def test_el_detalle_ofrece_el_formulario_solo_si_esta_pendiente_de_retiro(
    app, autenticar_como, crear_usuario, sample_set_pendiente
):
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))
    pendiente = sample_set_pendiente()
    cerrado = sample_set_pendiente(EstadoSampleSet.CERRADO)

    con_formulario = cliente.get(f"/sample-sets/{pendiente}").get_data(as_text=True)
    sin_formulario = cliente.get(f"/sample-sets/{cerrado}").get_data(as_text=True)

    assert "Programar el retiro" in con_formulario
    assert "Programar el retiro" not in sin_formulario


def test_el_detalle_ya_programado_muestra_dia_hora_quien_lo_programo_y_el_enlace(
    app, autenticar_como, crear_usuario, sample_set_pendiente, llamadas_a_fedex
):
    sample_set_id = sample_set_pendiente()
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))
    _programar(cliente, sample_set_id)

    pagina = cliente.get(f"/sample-sets/{sample_set_id}").get_data(as_text=True)

    assert "Programado para el 09/12/2026 10:30" in pagina
    assert "lo programó Nombre De Test" in pagina
    assert 'href="https://fedex.prueba.test/retiros/FDX-1"' in pagina
    assert "Programar el retiro" not in pagina
    # Con el retiro programado, el administrativo puede consultar el estado en FedEx (E31).
    assert "Consultar ahora" in pagina


@pytest.mark.parametrize(
    ("dia", "hora"),
    [
        pytest.param("2026-12-12", "10:00", id="sábado"),
        pytest.param("2026-12-08", "10:00", id="feriado"),
        pytest.param("2026-12-09", "19:00", id="19 h"),
        pytest.param("2026-12-04", "10:00", id="fecha pasada"),
        pytest.param("", "", id="sin día ni hora"),
        pytest.param("no es una fecha", "10:00", id="fecha ilegible"),
    ],
)
def test_un_pedido_no_valido_muestra_el_error_y_no_cambia_nada(
    app, autenticar_como, crear_usuario, sample_set_pendiente, llamadas_a_fedex, dia, hora
):
    sample_set_id = sample_set_pendiente()
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    pagina = _programar(cliente, sample_set_id, dia, hora).get_data(as_text=True)

    assert "alert-danger" in pagina
    assert "Retiro programado para el" not in pagina
    with app.app_context():
        assert _recargar(sample_set_id).estado == EstadoSampleSet.PENDIENTE_RETIRO
    assert llamadas_a_fedex == []


def test_si_fedex_esta_caido_se_muestra_el_error_y_el_sample_set_no_cambia(
    app, autenticar_como, crear_usuario, sample_set_pendiente, monkeypatch
):
    sample_set_id = sample_set_pendiente()
    monkeypatch.setattr(fedex, "programar_retiro", _fedex_caido)
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    pagina = _programar(cliente, sample_set_id).get_data(as_text=True)

    assert "FedEx no responde." in pagina
    with app.app_context():
        sample_set = _recargar(sample_set_id)
        assert sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO
        assert sample_set.url_estado_retiro is None


def test_con_el_mock_de_fedex_el_retiro_se_programa_sin_salir_a_la_red(
    app, autenticar_como, crear_usuario, sample_set_pendiente
):
    sample_set_id = sample_set_pendiente()
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    _programar(cliente, sample_set_id)

    with app.app_context():
        sample_set = _recargar(sample_set_id)
        assert sample_set.estado == EstadoSampleSet.RETIRO_PROGRAMADO
        assert sample_set.url_estado_retiro.startswith(
            "https://fedex.prueba.test/retiros/FDX-PRUEBA-"
        )


@pytest.mark.parametrize("rol", [roles.TRANSPORTISTA, roles.MEDICO_TRATANTE, roles.PACIENTE])
def test_otros_roles_no_programan_el_retiro(
    app, login_como, sample_set_pendiente, llamadas_a_fedex, rol
):
    sample_set_id = sample_set_pendiente()

    respuesta = login_como(rol).post(
        f"/sample-sets/{sample_set_id}/retiro", data={"dia": "2026-12-09", "hora": "10:30"}
    )

    assert respuesta.status_code == 403
    with app.app_context():
        assert _recargar(sample_set_id).estado == EstadoSampleSet.PENDIENTE_RETIRO
    assert llamadas_a_fedex == []


def test_un_sample_set_inexistente_da_404(autenticar_como, crear_usuario):
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    respuesta = cliente.post(
        "/sample-sets/999999/retiro", data={"dia": "2026-12-09", "hora": "10:30"}
    )

    assert respuesta.status_code == 404


# --- E30.1: los pendientes de retiro ---


def test_el_listado_filtra_los_sample_sets_pendientes_de_retiro(
    app, autenticar_como, crear_usuario, sample_set_pendiente
):
    pendiente = sample_set_pendiente()
    cerrado = sample_set_pendiente(EstadoSampleSet.CERRADO)
    programado = sample_set_pendiente(EstadoSampleSet.RETIRO_PROGRAMADO)
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    pagina = cliente.get("/sample-sets?estado=pendiente_retiro").get_data(as_text=True)

    assert f'id="sample-set-{pendiente}"' in pagina
    assert f'id="sample-set-{cerrado}"' not in pagina
    assert f'id="sample-set-{programado}"' not in pagina


def test_el_listado_sin_filtro_o_con_un_estado_desconocido_muestra_todos(
    app, autenticar_como, crear_usuario, sample_set_pendiente
):
    pendiente = sample_set_pendiente()
    cerrado = sample_set_pendiente(EstadoSampleSet.CERRADO)
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    for url in ("/sample-sets", "/sample-sets?estado=no_existe"):
        pagina = cliente.get(url).get_data(as_text=True)
        assert f'id="sample-set-{pendiente}"' in pagina
        assert f'id="sample-set-{cerrado}"' in pagina


# --- cliente de FedEx ---


# Basic Auth de "grupo-de-prueba:clave-de-prueba".
AUTORIZACION = "Basic Z3J1cG8tZGUtcHJ1ZWJhOmNsYXZlLWRlLXBydWViYQ=="


def _cliente(responder, **opciones) -> ClienteApi:
    return ClienteApi(
        "FedEx",
        "https://fedex.prueba.test",
        headers={"Authorization": AUTORIZACION},
        transport=httpx.MockTransport(responder),
        **opciones,
    )


def test_programar_retiro_manda_lugar_y_fecha_y_devuelve_la_url_de_seguimiento():
    pedidos = []

    def responder(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return httpx.Response(
            201,
            json={
                "mensaje": "Retiro programado correctamente",
                "retiro": {
                    "id": "FDX-77",
                    "lugar": "Laboratorio central, calle 50",
                    "fecha_programada": "2026-12-09T10:30:00-03:00",
                    "url_seguimiento": "https://fedex.prueba.test/retiros/FDX-77",
                },
            },
        )

    retiro = fedex.programar_retiro(
        MIERCOLES, time(10, 30), " Laboratorio central, calle 50 ", cliente=_cliente(responder)
    )

    assert retiro == fedex.RetiroFedex("FDX-77", "https://fedex.prueba.test/retiros/FDX-77")
    (pedido,) = pedidos
    assert (pedido.method, pedido.url.path) == ("POST", "/retiros")
    assert pedido.headers["authorization"] == AUTORIZACION
    assert json.loads(pedido.content) == {
        "lugar": "Laboratorio central, calle 50",
        "fecha_programada": "2026-12-09T10:30:00",
    }


@pytest.mark.parametrize(
    "respuesta",
    [
        pytest.param(
            httpx.Response(201, json={"retiro": {"id": "FDX-1"}}), id="sin url_seguimiento"
        ),
        pytest.param(
            httpx.Response(201, json={"retiro": {"url_seguimiento": "https://a.test/x"}}),
            id="sin id",
        ),
        pytest.param(
            httpx.Response(201, json={"retiro": {"id": "1", "url_seguimiento": "no-es-url"}}),
            id="url rara",
        ),
        pytest.param(
            httpx.Response(201, json={"id": "1", "url_estado": "https://a.test/x"}),
            id="sin el objeto retiro (el borrador viejo)",
        ),
        pytest.param(httpx.Response(201, json=["algo"]), id="no es un objeto"),
        pytest.param(httpx.Response(400, json={"error": "Lugar inválido."}), id="rechaza"),
        pytest.param(httpx.Response(401, json={"error": "Credenciales inválidas."}), id="401"),
        pytest.param(httpx.Response(503), id="caído"),
    ],
)
def test_si_fedex_rechaza_o_responde_mal_es_un_error_de_integracion(respuesta):
    with pytest.raises(ErrorDeIntegracion):
        fedex.programar_retiro(
            MIERCOLES, time(10, 0), "Laboratorio", cliente=_cliente(lambda _: respuesta)
        )


def test_programar_retiro_sin_lugar_no_llama_a_fedex():
    def responder(_):
        raise AssertionError("no tendría que llamar a FedEx")

    with pytest.raises(ValueError, match="lugar"):
        fedex.programar_retiro(MIERCOLES, time(10, 0), "  ", cliente=_cliente(responder))


def test_estado_retiro_consulta_la_url_de_estado():
    pedidos = []

    def responder(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return httpx.Response(
            200,
            json={
                "id": "FDX-77",
                "estado": " RETIRADO ",
                "fecha_programada": "2026-12-09T10:30:00-03:00",
            },
        )

    estado = fedex.estado_retiro(
        "https://fedex.prueba.test/retiros/FDX-77", cliente=_cliente(responder)
    )

    assert estado == "retirado"
    (pedido,) = pedidos
    assert (pedido.method, pedido.url.path) == ("GET", "/retiros/FDX-77")


def test_estado_retiro_programado_se_devuelve_en_minusculas():
    cliente = _cliente(lambda _: httpx.Response(200, json={"estado": "PROGRAMADO"}))

    estado = fedex.estado_retiro("https://fedex.prueba.test/retiros/FDX-77", cliente=cliente)

    assert estado == fedex.ESTADO_PROGRAMADO


def test_estado_retiro_devuelve_otro_texto_tal_cual():
    cliente = _cliente(lambda _: httpx.Response(200, json={"estado": "demorado"}))

    assert fedex.estado_retiro("https://fedex.prueba.test/retiros/1", cliente=cliente) == "demorado"


def test_estado_retiro_no_manda_las_credenciales_a_una_url_que_no_es_de_fedex():
    def responder(_):
        raise AssertionError("no tendría que llamar a otro sitio")

    with pytest.raises(ErrorDeIntegracion, match="no es de FedEx"):
        fedex.estado_retiro("https://otro-sitio.test/retiros/1", cliente=_cliente(responder))


def test_estado_retiro_sin_estado_es_un_error_de_integracion():
    cliente = _cliente(lambda _: httpx.Response(200, json={"otra_cosa": 1}))

    with pytest.raises(ErrorDeIntegracion):
        fedex.estado_retiro("https://fedex.prueba.test/retiros/1", cliente=cliente)


def test_un_400_de_fedex_muestra_el_error_para_corregir():
    cliente = _cliente(lambda _: httpx.Response(400, json={"error": "La fecha ya pasó."}))

    with pytest.raises(ErrorDeIntegracion, match="La fecha ya pasó.") as error:
        fedex.programar_retiro(MIERCOLES, time(10, 0), "Laboratorio", cliente=cliente)

    assert error.value.status == 400


# --- credenciales (Basic Auth) ---


def test_las_credenciales_se_mandan_en_basic_auth():
    assert fedex._autorizacion("grupo-de-prueba", "clave-de-prueba") == {
        "Authorization": AUTORIZACION
    }


@pytest.mark.parametrize("usuario, contrasena", [(None, "x"), ("x", None), ("", ""), (None, None)])
def test_sin_usuario_o_sin_contrasena_no_se_manda_el_header(usuario, contrasena):
    assert fedex._autorizacion(usuario, contrasena) == {}


def test_el_cliente_por_defecto_arma_el_header_con_la_configuracion(app):
    app.config.update(FEDEX_URL="https://fedex.prueba.test", FEDEX_USER="grupo-de-prueba")
    app.config.update(FEDEX_PASS="clave-de-prueba", USE_MOCKS=False)

    with app.app_context():
        cliente = fedex.cliente_por_defecto()

    assert cliente.url_base == "https://fedex.prueba.test"
    assert cliente.headers == {"Authorization": AUTORIZACION}


# --- mock de FedEx (USE_MOCKS=1) ---


@pytest.fixture
def cliente_mock() -> ClienteApi:
    return ClienteApi("FedEx", None, usar_mocks=True)


def test_el_mock_devuelve_una_url_de_estado_distinta_por_pedido_con_la_fecha_adentro(cliente_mock):
    uno = fedex.programar_retiro(MIERCOLES, time(10, 30), "Laboratorio", cliente=cliente_mock)
    otro = fedex.programar_retiro(MIERCOLES, time(10, 30), "Laboratorio", cliente=cliente_mock)

    assert uno.url_estado != otro.url_estado
    assert uno.id != otro.id
    assert parse_qs(urlsplit(uno.url_estado).query)["para"] == ["2026-12-09T10:30"]


def test_el_mock_responde_programado_antes_de_la_fecha_y_retirado_despues(cliente_mock):
    retiro = fedex.programar_retiro(MIERCOLES, time(10, 30), "Laboratorio", cliente=cliente_mock)

    antes = datetime(2026, 12, 9, 10, 29, tzinfo=ZONA_HORARIA)
    justo = datetime(2026, 12, 9, 10, 30, tzinfo=ZONA_HORARIA)
    despues = datetime(2026, 12, 10, 8, 0, tzinfo=ZONA_HORARIA)
    assert fedex.estado_retiro(retiro.url_estado, cliente=cliente_mock, ahora=antes) == "programado"
    assert fedex.estado_retiro(retiro.url_estado, cliente=cliente_mock, ahora=justo) == "retirado"
    assert fedex.estado_retiro(retiro.url_estado, cliente=cliente_mock, ahora=despues) == "retirado"


def test_el_mock_sin_fecha_en_la_url_responde_programado(cliente_mock):
    estado = fedex.estado_retiro("https://fedex.prueba.test/retiros/FDX-1", cliente=cliente_mock)

    assert estado == "programado"


def test_el_mock_simula_que_fedex_rechaza_el_pedido(tmp_path):
    carpeta = tmp_path / "fedex"
    carpeta.mkdir()
    (carpeta / "programar.error.json").write_text(
        json.dumps({"status": 503, "message": "caído"}), encoding="utf-8"
    )
    cliente = ClienteApi("FedEx", None, usar_mocks=True, carpeta_de_mocks=tmp_path)

    with pytest.raises(ErrorDeIntegracion, match="error interno"):
        fedex.programar_retiro(MIERCOLES, time(10, 0), "Laboratorio", cliente=cliente)
