"""Tests del buscador de términos SNOMED (E07) con el contrato del módulo 2 (#126): la API de
síntomas SNOMED CT, el catálogo local de especialidades y el endpoint del buscador."""

import httpx
import pytest

from src.core.usuarios import roles
from src.integraciones import snomed
from src.integraciones.base import ClienteApi, ErrorDeIntegracion


def _cliente(handler) -> ClienteApi:
    return ClienteApi(
        "SNOMED",
        snomed.URL_POR_DEFECTO,
        headers={"X-API-Key": "clave-de-prueba"},
        transport=httpx.MockTransport(handler),
    )


def _resultado(sctid, termino, estrategia="prefijo"):
    return {
        "sctid": sctid,
        "termino_preferido": termino,
        "termino_coincidente": termino,
        "estrategia": estrategia,
        "similitud": None,
    }


def test_menos_de_3_letras_devuelve_lista_vacia_sin_llamar():
    def handler(request):
        raise AssertionError("No debería llamar al módulo")

    assert snomed.buscar_terminos("fi", "sintoma", cliente=_cliente(handler)) == []
    assert snomed.buscar_terminos("  ", "sintoma", cliente=_cliente(handler)) == []


def test_devuelve_los_terminos_que_coinciden():
    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/functions/v1/terminologia/sintomas"
        assert dict(request.url.params) == {"q": "fieb", "limite": "15"}
        assert request.headers["X-API-Key"] == "clave-de-prueba"
        assert request.headers["x-region"] == "us-east-1"
        return httpx.Response(
            200,
            json={
                "resultados": [
                    _resultado("386661006", "fiebre", "exacta"),
                    _resultado(304213008, "fiebre baja"),
                    _resultado("386661006", "fiebre", "lexica"),
                ]
            },
        )

    terminos = snomed.buscar_terminos("fieb", "sintoma", cliente=_cliente(handler))

    # El SCTID queda como texto, el término con mayúscula y cada síntoma una sola vez.
    assert terminos == [
        snomed.TerminoSnomed("386661006", "Fiebre"),
        snomed.TerminoSnomed("304213008", "Fiebre baja"),
    ]


def test_una_busqueda_sin_resultados_es_una_lista_vacia():
    cliente = _cliente(lambda r: httpx.Response(200, json={"resultados": []}))

    assert snomed.buscar_terminos("xyzw", "sintoma", cliente=cliente) == []


def test_el_limite_va_de_1_a_50():
    pedidos = []

    def handler(request):
        pedidos.append(request.url.params["limite"])
        return httpx.Response(200, json={"resultados": []})

    snomed.buscar_terminos("fiebre", limite=200, cliente=_cliente(handler))
    snomed.buscar_terminos("fiebre", limite=0, cliente=_cliente(handler))

    assert pedidos == ["50", "1"]


def test_el_cliente_por_defecto_usa_la_url_y_la_clave_de_la_configuracion(app):
    app.config.update(SNOMED_URL="https://snomed.test", SNOMED_KEY="clave-del-grupo")
    with app.app_context():
        cliente = snomed.cliente_por_defecto()

    assert cliente.url_base == "https://snomed.test"
    assert cliente.headers == {"X-API-Key": "clave-del-grupo"}


def test_sin_url_configurada_usa_la_del_modulo(app):
    app.config.update(SNOMED_URL=None, SNOMED_KEY=None)
    with app.app_context():
        cliente = snomed.cliente_por_defecto()

    assert cliente.url_base == snomed.URL_POR_DEFECTO
    assert cliente.headers == {}


def test_una_clave_mala_da_error_legible():
    cliente = _cliente(
        lambda r: httpx.Response(401, json={"error": "No autorizado", "detalle": "Clave inválida"})
    )

    with pytest.raises(ErrorDeIntegracion, match="rechazó la clave"):
        snomed.buscar_terminos("fiebre", "sintoma", cliente=cliente)


def test_tipo_invalido_falla():
    with pytest.raises(ValueError):
        snomed.buscar_terminos("fiebre", "otro", cliente=_cliente(lambda r: httpx.Response(200)))


def test_snomed_sin_respuesta_da_error_legible():
    def handler(request):
        raise httpx.ConnectTimeout("lento")

    with pytest.raises(ErrorDeIntegracion) as error:
        snomed.buscar_terminos("fiebre", "sintoma", cliente=_cliente(handler))
    assert "SNOMED no respondió a tiempo" in error.value.mensaje


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"algo": "raro"},
        [{"codigo": "386661006", "termino": "Fiebre"}],
        {"resultados": [{"termino_preferido": "fiebre"}]},
        {"resultados": [{"sctid": "386661006", "termino_preferido": ""}]},
    ],
)
def test_respuesta_fuera_del_contrato_da_error(cuerpo):
    cliente = _cliente(lambda r: httpx.Response(200, json=cuerpo))
    with pytest.raises(ErrorDeIntegracion, match="no entiende"):
        snomed.buscar_terminos("fiebre", "sintoma", cliente=cliente)


def test_con_mocks_lee_el_archivo_de_sintomas():
    cliente = ClienteApi("SNOMED", None, usar_mocks=True)
    terminos = snomed.buscar_terminos("fiebre", "sintoma", cliente=cliente)
    assert snomed.TerminoSnomed("386661006", "Fiebre") in terminos


# --- especialidades: catálogo local ----------------------------------------------------------


def _no_llamar(request):
    raise AssertionError("Las especialidades no se buscan en el módulo")


def test_las_especialidades_salen_del_catalogo_local_sin_llamar_al_modulo():
    terminos = snomed.buscar_terminos("genetica", "especialidad", cliente=_cliente(_no_llamar))

    assert terminos == [snomed.TerminoSnomed("394580004", "Genética clínica")]


def test_las_especialidades_no_distinguen_tildes_ni_mayusculas_y_van_primero_las_que_empiezan():
    terminos = snomed.buscar_terminos("GINECO", "especialidad", cliente=_cliente(_no_llamar))

    assert [t.termino for t in terminos] == ["Ginecología", "Obstetricia y ginecología"]


def test_una_especialidad_que_no_esta_no_devuelve_nada():
    assert snomed.buscar_terminos("astrologia", "especialidad") == []


def test_el_catalogo_de_especialidades_no_repite_codigos():
    codigos = [e.codigo for e in snomed.ESPECIALIDADES]

    assert len(codigos) == len(set(codigos))
    assert all(codigo.isdigit() for codigo in codigos)


# --- endpoint GET /snomed/terminos ---------------------------------------------------------


def test_el_endpoint_devuelve_json_para_el_gerente_medico(login_como, monkeypatch):
    monkeypatch.setattr(
        snomed,
        "buscar_terminos",
        lambda texto, tipo, **kw: [snomed.TerminoSnomed("1", "Fiebre")],
    )
    respuesta = login_como(roles.GERENTE_MEDICO).get("/snomed/terminos?q=fie&tipo=sintoma")
    assert respuesta.status_code == 200
    assert respuesta.get_json() == [{"codigo": "1", "termino": "Fiebre"}]


def test_el_endpoint_con_snomed_caido_devuelve_json_de_error(login_como, monkeypatch):
    def caido(*args, **kwargs):
        raise ErrorDeIntegracion("SNOMED", "SNOMED no respondió a tiempo.")

    monkeypatch.setattr(snomed, "buscar_terminos", caido)
    respuesta = login_como(roles.MEDICO_TRATANTE).get("/snomed/terminos?q=fie&tipo=sintoma")
    assert respuesta.status_code == 503
    assert "SNOMED no respondió a tiempo." in respuesta.get_json()["error"]


def test_el_paciente_no_entra_al_endpoint(login_como):
    respuesta = login_como(roles.PACIENTE).get("/snomed/terminos?q=fie&tipo=sintoma")
    assert respuesta.status_code == 403


def test_el_registro_publico_busca_especialidades_en_el_catalogo(client):
    respuesta = client.get("/registro/especialidades?q=pedia")

    assert respuesta.status_code == 200
    # Primero la que empieza con lo escrito; después las que lo contienen.
    assert respuesta.get_json() == [
        {"codigo": "394537008", "termino": "Pediatría"},
        {"codigo": "394801008", "termino": "Traumatología y ortopedia"},
    ]
