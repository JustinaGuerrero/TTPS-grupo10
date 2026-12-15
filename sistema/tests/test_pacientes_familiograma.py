"""El familiograma con el contrato real: personas que se arman, cliente y SVG."""

import base64
import json

import httpx
import pytest

from src.core.pacientes.familiograma import personas_para_la_api, separar_nombre
from src.core.pacientes.parentescos import PARENTESCOS, PARENTESCOS_DE_LA_API
from src.integraciones import familiograma
from src.integraciones.base import ClienteApi, ErrorDeIntegracion

SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="3"/></svg>'


def _respuesta(svg: bytes = SVG, tipo: str = "image/svg+xml") -> dict:
    return {"advertencias": [], "imagen": {"tipo": tipo, "base64": base64.b64encode(svg).decode()}}


def _cliente(manejar) -> ClienteApi:
    return ClienteApi(
        "Familiograma",
        "https://familiograma.prueba.test/functions/v1/familiograma",
        headers={"x-api-key": "clave-de-prueba"},
        transport=httpx.MockTransport(manejar),
    )


PERSONAS = [
    {"parentesco": 0, "nombre": "Ana", "apellido": "Paciente"},
    {"parentesco": 1, "nombre": "Eva", "apellido": "Prueba"},
]


def test_el_pedido_va_a_la_url_base_con_la_clave_y_las_personas():
    pedidos = []

    def manejar(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido)
        return httpx.Response(200, json=_respuesta())

    assert familiograma.generar(PERSONAS, cliente=_cliente(manejar)) == SVG

    (pedido,) = pedidos
    assert pedido.method == "POST"
    assert str(pedido.url) == "https://familiograma.prueba.test/functions/v1/familiograma"
    assert pedido.headers["x-api-key"] == "clave-de-prueba"
    assert json.loads(pedido.content) == {"personas": PERSONAS}


def test_sin_familiares_no_se_llama_a_la_api():
    with pytest.raises(ValueError):
        familiograma.generar(PERSONAS[:1], cliente=_cliente(lambda p: httpx.Response(500)))


@pytest.mark.parametrize(
    "cuerpo",
    [
        pytest.param({}, id="sin imagen"),
        pytest.param(_respuesta(tipo="image/png"), id="tipo que no es svg"),
        pytest.param({"imagen": {"tipo": "image/svg+xml", "base64": "###"}}, id="base64 roto"),
        pytest.param(_respuesta(b"no es un dibujo"), id="no es un svg"),
        pytest.param(_respuesta(b"<svg><script>alert(1)</script></svg>"), id="svg con script"),
        pytest.param(_respuesta(b'<svg><a href="javascript:x()"/></svg>'), id="svg con javascript"),
        pytest.param([], id="no es un objeto"),
    ],
)
def test_una_respuesta_que_no_es_un_svg_seguro_es_un_error(cuerpo):
    cliente = _cliente(lambda pedido: httpx.Response(200, json=cuerpo))
    with pytest.raises(ErrorDeIntegracion, match="no entiende"):
        familiograma.generar(PERSONAS, cliente=cliente)


def test_el_error_de_la_api_se_muestra_con_su_mensaje():
    cuerpo = {"error": {"codigo": "VALIDACION", "mensaje": "Falta el apellido.", "detalles": []}}
    cliente = _cliente(lambda pedido: httpx.Response(422, json=cuerpo))
    with pytest.raises(ErrorDeIntegracion, match="Falta el apellido") as error:
        familiograma.generar(PERSONAS, cliente=cliente)
    assert error.value.status == 422


def test_una_clave_rechazada_no_muestra_la_clave():
    cliente = _cliente(lambda pedido: httpx.Response(401, json={"error": {"mensaje": "x"}}))
    with pytest.raises(ErrorDeIntegracion, match="rechazó la clave") as error:
        familiograma.generar(PERSONAS, cliente=cliente)
    assert "clave-de-prueba" not in error.value.mensaje


def test_el_cliente_por_defecto_manda_la_clave_de_la_configuracion(app):
    app.config["FAMILIOGRAMA_KEY"] = "otra-clave"
    app.config["FAMILIOGRAMA_URL"] = "https://familiograma.prueba.test/f"
    with app.app_context():
        assert familiograma.cliente_por_defecto().headers == {"x-api-key": "otra-clave"}
        app.config["FAMILIOGRAMA_KEY"] = None
        assert familiograma.cliente_por_defecto().headers == {}


@pytest.mark.parametrize(
    ("completo", "esperado"),
    [
        ("Eva Prueba", ("Eva", "Prueba")),
        ("María Eva Prueba", ("María Eva", "Prueba")),
        ("Eva", ("Eva", "Del Paciente")),
        ("  Eva   Prueba ", ("Eva", "Prueba")),
    ],
)
def test_separar_nombre(completo, esperado):
    assert separar_nombre(completo, "Del Paciente") == esperado


def test_los_parentescos_del_formulario_usan_codigos_de_la_api_del_1_al_15():
    codigos = {PARENTESCOS_DE_LA_API[p][0] for p in PARENTESCOS}
    assert codigos == set(range(1, 16))


def test_se_arman_las_personas_con_el_paciente_primero(app, crear_paciente, crear_familiar):
    with app.app_context():
        paciente = crear_paciente()
        hermana = crear_familiar(paciente, dni="11111111")
        hermana.parentesco = "abuela_materna"
        hermana.nombre = "Rosa Gómez"

        personas = personas_para_la_api(paciente)

    assert personas[0]["parentesco"] == 0
    assert personas[1] == {
        "parentesco": 3,
        "nombre": "Rosa",
        "apellido": "Gómez",
        "sexo": "mujer",
        "sintomas": [],
        "diagnosticos": [],
    }
    assert all("dni" not in persona for persona in personas)


@pytest.mark.parametrize("viejo", ["abuela", "tio", "primo", "otro"])
def test_un_parentesco_sin_lado_pide_corregirlo_en_vez_de_inventar_el_lado(
    app, crear_paciente, crear_familiar, viejo
):
    with app.app_context():
        paciente = crear_paciente()
        familiar = crear_familiar(paciente)
        familiar.parentesco = viejo
        familiar.nombre = "Rosa Gómez"
        with pytest.raises(ErrorDeIntegracion, match="Rosa Gómez"):
            personas_para_la_api(paciente)
