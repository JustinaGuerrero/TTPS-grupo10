"""E45 Elegir la estrategia del CDSS (G23): el cliente del CDSS, el cambio de estrategia en core, el
simulador con la estrategia elegida, la pantalla del gerente médico y los permisos.

La estrategia vive en el módulo: con USE_MOCKS=1 (los tests) se guarda en memoria en la app."""

import json

import httpx
import pytest

from src.core import cdss as sugerencias
from src.core.database import db
from src.core.seeds import PATOLOGIAS_BASE, SINTOMAS_DE_PRUEBA
from src.core.usuarios import roles
from src.integraciones import cdss
from src.integraciones.base import ClienteApi, ErrorDeIntegracion

# El ejemplo de E44: Gaucher tiene los 3 síntomas pero ninguno es su cardinal; Dolor abdominal es
# cardinal de Fabry y Hepatomegalia de ASMD.
SINTOMAS_DEL_EJEMPLO = ("Dolor abdominal", "Hepatomegalia", "Fatiga")


def _sintomas(*nombres):
    return [SINTOMAS_DE_PRUEBA[nombre] for nombre in nombres]


def _codigos(patologias):
    return sorted(patologia.codigo for patologia in patologias)


@pytest.fixture
def catalogo(app, crear_patologia):
    """Las 5 patologías base de los seeds, con sus mismos síntomas."""
    with app.app_context():
        for codigo, nombre, cardinal, secundarios in PATOLOGIAS_BASE:
            patologia = crear_patologia(
                nombre=nombre,
                cardinal=(SINTOMAS_DE_PRUEBA[cardinal], cardinal),
                secundarios=tuple((SINTOMAS_DE_PRUEBA[s], s) for s in secundarios),
            )
            patologia.codigo_apigen = codigo
        db.session.commit()


def _cliente(manejador):
    return ClienteApi(
        "CDSS",
        cdss.URL_POR_DEFECTO,
        headers={"X-API-Key": "clave-de-prueba"},
        transport=httpx.MockTransport(manejador),
    )


def _caido(*_, **__):
    raise ErrorDeIntegracion("CDSS", "El CDSS no respondió a tiempo.")


def _no_llamar(*_, **__):
    raise AssertionError("No tenía que llamar al CDSS")


# --- El cliente del CDSS (sin mocks) ------------------------------------------------------------


def test_el_cliente_consulta_la_estrategia_con_la_clave(app):
    def manejador(pedido: httpx.Request) -> httpx.Response:
        assert pedido.method == "GET"
        assert pedido.url.path == "/api/v1/configuracion"
        assert pedido.headers["X-API-Key"] == "clave-de-prueba"
        return httpx.Response(200, json={"cliente": "Grupo 10", "estrategia": "MENOR_DIFERENCIA"})

    with app.app_context():
        assert cdss.estrategia(cliente=_cliente(manejador)) == cdss.MENOR_DIFERENCIA


def test_al_cdss_va_solo_la_estrategia_con_la_clave(app):
    recibidos = []

    def manejador(pedido: httpx.Request) -> httpx.Response:
        assert pedido.method == "PUT"
        assert pedido.url.path == "/api/v1/configuracion/estrategia"
        assert pedido.headers["X-API-Key"] == "clave-de-prueba"
        recibidos.append(json.loads(pedido.read()))
        return httpx.Response(200, json={"cliente": "Grupo 10", "estrategia": "MENOR_DIFERENCIA"})

    with app.app_context():
        nueva = cdss.cambiar_estrategia(cdss.MENOR_DIFERENCIA, cliente=_cliente(manejador))

    assert nueva == cdss.MENOR_DIFERENCIA
    assert recibidos == [{"estrategia": "MENOR_DIFERENCIA"}]


def test_si_la_respuesta_del_cambio_no_trae_la_estrategia_vale_la_enviada(app):
    cliente = _cliente(lambda _: httpx.Response(200, json={"ok": True}))
    with app.app_context():
        nueva = cdss.cambiar_estrategia(cdss.MAYOR_CANTIDAD_SINTOMAS, cliente=cliente)

    assert nueva == cdss.MAYOR_CANTIDAD_SINTOMAS


def test_una_configuracion_rara_o_una_clave_mala_son_errores(app):
    rara = _cliente(lambda _: httpx.Response(200, json={"cliente": "Grupo 10"}))
    sin_clave = _cliente(
        lambda _: httpx.Response(
            401, json={"detail": "Clave inválida", "codigo": "API_KEY_INVALIDA"}
        )
    )
    with app.app_context():
        with pytest.raises(ErrorDeIntegracion, match="no entiende"):
            cdss.estrategia(cliente=rara)
        with pytest.raises(ErrorDeIntegracion, match="clave"):
            cdss.cambiar_estrategia(cdss.MENOR_DIFERENCIA, cliente=sin_clave)


def test_el_cliente_no_manda_una_estrategia_desconocida(app):
    with app.app_context(), pytest.raises(ValueError, match="Estrategia desconocida"):
        cdss.cambiar_estrategia("LA_MEJOR", cliente=_cliente(_no_llamar))


# --- Core: estrategia vigente y cambio ----------------------------------------------------------


def test_el_gerente_cambia_la_estrategia_y_el_modulo_la_recibe(app, usuario_rapido, monkeypatch):
    recibidas = []

    def recibir(estrategia, **_):
        recibidas.append(estrategia)
        return estrategia

    monkeypatch.setattr(cdss, "cambiar_estrategia", recibir)
    with app.app_context():
        gerente = usuario_rapido(roles.GERENTE_MEDICO)

        nueva = sugerencias.cambiar_estrategia(" MENOR_DIFERENCIA ", gerente)

    assert nueva == cdss.MENOR_DIFERENCIA
    assert recibidas == [cdss.MENOR_DIFERENCIA]


@pytest.mark.parametrize("estrategia", ["LA_MEJOR", "", "menor_diferencia"])
def test_una_estrategia_desconocida_es_un_error_y_no_llama_al_modulo(
    app, usuario_rapido, monkeypatch, estrategia
):
    monkeypatch.setattr(cdss, "cambiar_estrategia", _no_llamar)
    with app.app_context():
        gerente = usuario_rapido(roles.GERENTE_MEDICO)

        with pytest.raises(sugerencias.ErrorDeEstrategia, match="tres estrategias"):
            sugerencias.cambiar_estrategia(estrategia, gerente)


@pytest.mark.parametrize(
    "rol", [roles.ADMINISTRATIVO, roles.MEDICO_TRATANTE, roles.PACIENTE, roles.BIOINFORMATICO]
)
def test_solo_el_gerente_medico_cambia_la_estrategia(app, usuario_rapido, monkeypatch, rol):
    monkeypatch.setattr(cdss, "cambiar_estrategia", _no_llamar)
    with app.app_context():
        otro = usuario_rapido(rol)

        with pytest.raises(sugerencias.ErrorDeEstrategia, match="gerente médico"):
            sugerencias.cambiar_estrategia(cdss.MENOR_DIFERENCIA, otro)


def test_la_estrategia_vigente_se_consulta_al_modulo(app, monkeypatch):
    monkeypatch.setattr(cdss, "estrategia", lambda **_: cdss.MAYOR_CANTIDAD_SINTOMAS)
    with app.app_context():
        assert sugerencias.estrategia_vigente() == cdss.MAYOR_CANTIDAD_SINTOMAS


# --- El simulador (USE_MOCKS=1) usa la estrategia elegida ---------------------------------------


def test_la_estrategia_simulada_empieza_en_la_inicial(app):
    with app.app_context():
        assert sugerencias.estrategia_vigente() == sugerencias.ESTRATEGIA_SIMULADA


def test_cambiar_a_menor_diferencia_cambia_la_sugerencia_siguiente(app, catalogo, usuario_rapido):
    with app.app_context():
        gerente = usuario_rapido(roles.GERENTE_MEDICO)
        sintomas = _sintomas(*SINTOMAS_DEL_EJEMPLO)

        antes = sugerencias.simular(sintomas)
        assert antes.estrategia == cdss.MAYOR_CANTIDAD_CARDINALES
        assert _codigos(antes.patologias) == ["ASMD", "FABRY"]

        sugerencias.cambiar_estrategia(cdss.MENOR_DIFERENCIA, gerente)

        assert sugerencias.estrategia_vigente() == cdss.MENOR_DIFERENCIA
        despues = sugerencias.sugerir(sintomas)
        assert despues.estrategia == cdss.MENOR_DIFERENCIA
        assert [p.nombre for p in despues.patologias] == ["Enfermedad de Gaucher"]


def test_el_medico_recibe_la_sugerencia_con_la_estrategia_nueva(client, catalogo, login_como):
    sintomas = _sintomas(*SINTOMAS_DEL_EJEMPLO)
    login_como(roles.GERENTE_MEDICO)
    respuesta = client.post("/cdss/estrategia", data={"estrategia": cdss.MENOR_DIFERENCIA})
    assert respuesta.status_code == 302

    login_como(roles.MEDICO_TRATANTE)
    datos = client.post("/cdss/sugerencia", json={"sintomas": sintomas}).get_json()

    assert datos["estrategia"] == cdss.MENOR_DIFERENCIA
    assert [p["nombre"] for p in datos["patologias"]] == ["Enfermedad de Gaucher"]


# --- La pantalla del gerente médico -------------------------------------------------------------


def test_el_gerente_ve_la_vigente_y_las_tres_opciones(client, login_como):
    login_como(roles.GERENTE_MEDICO)

    respuesta = client.get("/cdss/estrategia")

    assert respuesta.status_code == 200
    html = respuesta.text
    assert "Estrategia vigente" in html
    assert "Más síntomas cardinales en común" in html
    for codigo in cdss.ESTRATEGIAS:
        assert f'value="{codigo}"' in html
    assert 'name="csrf_token"' in html
    assert "cdss-sin-respuesta" not in html


def test_el_gerente_cambia_la_estrategia_desde_la_pantalla(client, login_como):
    login_como(roles.GERENTE_MEDICO)

    respuesta = client.post(
        "/cdss/estrategia", data={"estrategia": cdss.MAYOR_CANTIDAD_SINTOMAS}, follow_redirects=True
    )

    assert respuesta.status_code == 200
    assert "El CDSS usa la estrategia «Más síntomas en común» desde la próxima consulta" in (
        respuesta.text
    )
    assert '<p class="fs-5 mb-0">Más síntomas en común</p>' in respuesta.text


def test_una_estrategia_desconocida_en_la_pantalla_da_400_sin_llamar_al_modulo(
    client, login_como, monkeypatch
):
    monkeypatch.setattr(cdss, "cambiar_estrategia", _no_llamar)
    login_como(roles.GERENTE_MEDICO)

    respuesta = client.post("/cdss/estrategia", data={"estrategia": "LA_MEJOR"})

    assert respuesta.status_code == 400
    assert "Elegí una de las tres estrategias del CDSS." in respuesta.text


def test_si_el_cdss_cae_la_pantalla_lo_dice(client, login_como, monkeypatch):
    monkeypatch.setattr(cdss, "estrategia", _caido)
    login_como(roles.GERENTE_MEDICO)

    respuesta = client.get("/cdss/estrategia")

    assert respuesta.status_code == 200
    assert "cdss-sin-respuesta" in respuesta.text
    assert "No se pudo consultar la estrategia vigente. El CDSS no respondió a tiempo." in (
        respuesta.text
    )
    # Las opciones se siguen mostrando.
    assert f'value="{cdss.MENOR_DIFERENCIA}"' in respuesta.text


def test_si_el_cdss_cae_al_cambiar_la_pantalla_lo_dice(client, login_como, monkeypatch):
    monkeypatch.setattr(cdss, "cambiar_estrategia", _caido)
    login_como(roles.GERENTE_MEDICO)

    respuesta = client.post("/cdss/estrategia", data={"estrategia": cdss.MENOR_DIFERENCIA})

    assert respuesta.status_code == 503
    assert "No se cambió la estrategia. El CDSS no respondió a tiempo." in respuesta.text


def test_el_menu_del_gerente_tiene_la_estrategia_del_cdss(client, login_como):
    login_como(roles.GERENTE_MEDICO)

    html = client.get("/cdss/estrategia").text

    assert "Estrategia del CDSS" in html
    assert 'href="/cdss/estrategia"' in html


# --- Permisos -----------------------------------------------------------------------------------


@pytest.mark.parametrize("rol", [roles.ADMINISTRATIVO, roles.MEDICO_TRATANTE, roles.PACIENTE])
def test_otros_roles_no_ven_ni_cambian_la_estrategia(client, login_como, monkeypatch, rol):
    monkeypatch.setattr(cdss, "estrategia", _no_llamar)
    monkeypatch.setattr(cdss, "cambiar_estrategia", _no_llamar)
    login_como(rol)

    assert client.get("/cdss/estrategia").status_code == 403
    respuesta = client.post("/cdss/estrategia", data={"estrategia": cdss.MENOR_DIFERENCIA})
    assert respuesta.status_code == 403


def test_sin_sesion_la_estrategia_redirige_al_login(client):
    respuesta = client.get("/cdss/estrategia")

    assert respuesta.status_code == 302
    assert "/login" in respuesta.headers["Location"]
