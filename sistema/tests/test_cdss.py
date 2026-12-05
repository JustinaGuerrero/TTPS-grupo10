"""E44 Sugerir patología con el CDSS (G20): el simulador con las tres estrategias, el cliente del
CDSS, la sugerencia con las patologías del sistema, la ruta del médico y que E08 no cambia.

El catálogo de los tests son las 5 patologías base de los seeds, con sus mismos síntomas."""

import json

import httpx
import pytest

from src.core import cdss as sugerencias
from src.core.database import db
from src.core.patologias.validacion import PatologiaSospechada, validar_diagnostico_presuntivo
from src.core.seeds import PATOLOGIAS_BASE, SINTOMAS_DE_PRUEBA
from src.core.usuarios import roles
from src.integraciones import cdss
from src.integraciones.base import ClienteApi, ErrorDeIntegracion


def _sintomas(*nombres):
    return [SINTOMAS_DE_PRUEBA[nombre] for nombre in nombres]


@pytest.fixture
def catalogo(app, crear_patologia):
    """Fábrica: las 5 patologías base de los seeds, por código. Llamarla dentro de un app_context."""

    def _crear():
        patologias = {}
        for codigo, nombre, cardinal, secundarios in PATOLOGIAS_BASE:
            patologia = crear_patologia(
                nombre=nombre,
                cardinal=(SINTOMAS_DE_PRUEBA[cardinal], cardinal),
                secundarios=tuple((SINTOMAS_DE_PRUEBA[s], s) for s in secundarios),
            )
            patologia.codigo_apigen = codigo
            patologias[codigo] = patologia
        db.session.commit()
        return patologias

    return _crear


def _codigos(respuesta):
    return sorted(patologia.codigo for patologia in respuesta.patologias)


# --- El simulador (USE_MOCKS=1): las tres estrategias -------------------------------------------


@pytest.mark.parametrize(
    ("estrategia", "esperadas"),
    [
        # Gaucher tiene los 3 síntomas, pero ninguno es su cardinal.
        (cdss.MAYOR_CANTIDAD_SINTOMAS, ["GAUCHER"]),
        # Dolor abdominal es cardinal de Fabry y Hepatomegalia de ASMD: empatan.
        (cdss.MAYOR_CANTIDAD_CARDINALES, ["ASMD", "FABRY"]),
        # A Gaucher le falta un solo síntoma.
        (cdss.MENOR_DIFERENCIA, ["GAUCHER"]),
    ],
)
def test_el_simulador_aplica_cada_estrategia(app, catalogo, estrategia, esperadas):
    with app.app_context():
        catalogo()

        respuesta = sugerencias.simular(
            _sintomas("Dolor abdominal", "Hepatomegalia", "Fatiga"), estrategia
        )

        assert respuesta.compatible
        assert respuesta.estrategia == estrategia
        assert _codigos(respuesta) == esperadas
        assert len(respuesta.ranking) == 3


def test_con_el_cardinal_de_pompe_sugiere_pompe(app, catalogo):
    with app.app_context():
        catalogo()

        respuesta = sugerencias.simular(_sintomas("Debilidad muscular"))

        assert _codigos(respuesta) == ["POMPE"]


def test_sin_un_sintoma_cardinal_no_es_compatible(app, catalogo):
    with app.app_context():
        catalogo()

        respuesta = sugerencias.simular(_sintomas("Fatiga", "Diarrea"))

        assert not respuesta.compatible
        assert respuesta.patologias == []
        assert respuesta.mensaje == "No compatible con patologías lisosomales"


def test_una_estrategia_desconocida_es_un_error(app, catalogo):
    with app.app_context(), pytest.raises(ValueError, match="Estrategia desconocida"):
        sugerencias.simular(_sintomas("Fatiga"), "LA_MEJOR")


# --- La sugerencia con las patologías del sistema -----------------------------------------------


def test_la_sugerencia_trae_la_patologia_activa_del_sistema(app, catalogo):
    with app.app_context():
        pompe = catalogo()["POMPE"]

        sugerencia = sugerencias.sugerir(_sintomas("Debilidad muscular"))

        assert sugerencia.compatible
        assert [(p.nombre, p.patologia_id) for p in sugerencia.patologias] == [
            ("Enfermedad de Pompe", pompe.id)
        ]
        assert sugerencia.mensaje is None


def test_sin_sintomas_no_hay_sugerencia(app):
    with app.app_context():
        assert sugerencias.sugerir([" ", ""]) is None


def test_la_patologia_del_cdss_se_busca_por_codigo_y_si_no_por_nombre(app, catalogo, monkeypatch):
    def responder(sintomas, **_):
        return cdss.RespuestaCdss(
            compatible=True,
            patologias=[
                cdss.PatologiaCdss(codigo="MPS_1", nombre="MPS I"),
                cdss.PatologiaCdss(codigo=None, nombre="enfermedad de gaucher"),
                cdss.PatologiaCdss(codigo="OTRA", nombre="Una que no está"),
            ],
        )

    monkeypatch.setattr(cdss, "sugerir", responder)
    with app.app_context():
        patologias = catalogo()

        sugerencia = sugerencias.sugerir(_sintomas("Cardiomegalia"))

        assert [(p.nombre, p.patologia_id) for p in sugerencia.patologias] == [
            ("Mucopolisacaridosis tipo 1", patologias["MPS1"].id),
            ("Enfermedad de Gaucher", patologias["GAUCHER"].id),
            ("Una que no está", None),
        ]


def test_una_patologia_inactiva_no_se_ofrece_para_agregar(app, catalogo):
    with app.app_context():
        catalogo()["POMPE"].activa = False
        db.session.commit()

        sugerencia = sugerencias.sugerir(_sintomas("Debilidad muscular"))

        # Pompe inactiva no compite: Debilidad muscular solo es secundario de MPS1.
        assert not sugerencia.compatible
        assert sugerencia.mensaje == "No compatible con patologías lisosomales"


def test_la_sugerencia_no_saltea_la_validacion_de_e08(app, catalogo):
    with app.app_context():
        gaucher = catalogo()["GAUCHER"]
        sintomas = _sintomas("Hepatomegalia")

        respuesta = sugerencias.simular(sintomas, cdss.MAYOR_CANTIDAD_SINTOMAS)
        assert "GAUCHER" in _codigos(respuesta)

        sospechada = PatologiaSospechada(
            codigo=gaucher.codigo_apigen,
            nombre=gaucher.nombre,
            cardinal=next(s.termino_codigo for s in gaucher.sintomas if s.es_cardinal),
            secundarios=frozenset(s.termino_codigo for s in gaucher.sintomas if not s.es_cardinal),
        )
        resultado = validar_diagnostico_presuntivo(sintomas, [sospechada], "clinica", [])

        # Hepatomegalia es un solo secundario de Gaucher: E08 la rechaza aunque el CDSS la sugiera.
        assert not resultado.acepta


# --- El cliente del CDSS (sin mocks) ------------------------------------------------------------


def _cliente(manejador):
    return ClienteApi(
        "CDSS",
        cdss.URL_POR_DEFECTO,
        headers={"X-API-Key": "clave-de-prueba"},
        transport=httpx.MockTransport(manejador),
    )


def test_al_cdss_van_solo_los_codigos_snomed_con_la_clave(app):
    def manejador(pedido: httpx.Request) -> httpx.Response:
        assert pedido.method == "POST"
        assert pedido.url.path == "/api/v1/diagnostico"
        assert pedido.headers["X-API-Key"] == "clave-de-prueba"
        assert json.loads(pedido.read()) == {"sintomas": ["247398009", "16294009"]}
        return httpx.Response(
            200,
            json={
                "compatible": True,
                "estrategia": "MENOR_DIFERENCIA",
                "patologias": [{"codigo": "GAUCHER", "nombre": "Enfermedad de Gaucher"}],
                "ranking": ["Enfermedad de Gaucher", {"nombre": "Enfermedad de Fabry"}],
                "mensaje": None,
            },
        )

    with app.app_context():
        respuesta = cdss.sugerir([" 247398009 ", "16294009"], cliente=_cliente(manejador))

    assert respuesta.compatible
    assert respuesta.estrategia == "MENOR_DIFERENCIA"
    assert respuesta.patologias == [cdss.PatologiaCdss("GAUCHER", "Enfermedad de Gaucher")]
    assert [p.nombre for p in respuesta.ranking] == ["Enfermedad de Gaucher", "Enfermedad de Fabry"]


def test_no_compatible_desde_el_cdss(app):
    cliente = _cliente(
        lambda _: httpx.Response(
            200,
            json={
                "compatible": False,
                "estrategia": "MAYOR_CANTIDAD_CARDINALES",
                "patologias": [],
                "ranking": [],
                "mensaje": "No compatible con patologías lisosomales",
            },
        )
    )
    with app.app_context():
        respuesta = cdss.sugerir(["84229001"], cliente=cliente)

    assert not respuesta.compatible
    assert respuesta.mensaje == "No compatible con patologías lisosomales"


def test_una_respuesta_rara_o_una_clave_mala_son_errores(app):
    rara = _cliente(lambda _: httpx.Response(200, json={"patologia": "Fabry"}))
    sin_clave = _cliente(
        lambda _: httpx.Response(
            401, json={"detail": "Clave inválida", "codigo": "API_KEY_INVALIDA"}
        )
    )
    with app.app_context():
        with pytest.raises(ErrorDeIntegracion, match="no entiende"):
            cdss.sugerir(["84229001"], cliente=rara)
        with pytest.raises(ErrorDeIntegracion):
            cdss.sugerir(["84229001"], cliente=sin_clave)


# --- La ruta del médico tratante ----------------------------------------------------------------


def test_el_medico_pide_la_sugerencia(app, client, catalogo, login_como):
    with app.app_context():
        pompe_id = catalogo()["POMPE"].id
    login_como(roles.MEDICO_TRATANTE)

    respuesta = client.post("/cdss/sugerencia", json={"sintomas": _sintomas("Debilidad muscular")})

    assert respuesta.status_code == 200
    datos = respuesta.get_json()
    assert datos["compatible"] is True
    assert datos["patologias"] == [{"nombre": "Enfermedad de Pompe", "id": pompe_id}]
    assert datos["estrategia"] == sugerencias.ESTRATEGIA_SIMULADA


def test_sin_cardinal_la_ruta_avisa_que_no_es_compatible(app, client, catalogo, login_como):
    with app.app_context():
        catalogo()
    login_como(roles.MEDICO_TRATANTE)

    datos = client.post("/cdss/sugerencia", json={"sintomas": _sintomas("Fatiga")}).get_json()

    assert datos["compatible"] is False
    assert datos["mensaje"] == "No compatible con patologías lisosomales"


def test_si_el_cdss_cae_la_ruta_devuelve_el_error_y_el_alta_sigue(
    app, client, login_como, monkeypatch
):
    def caido(*_, **__):
        raise ErrorDeIntegracion("CDSS", "El CDSS no respondió a tiempo.")

    monkeypatch.setattr(cdss, "sugerir", caido)
    login_como(roles.MEDICO_TRATANTE)

    respuesta = client.post("/cdss/sugerencia", json={"sintomas": ["84229001"]})

    assert respuesta.status_code == 503
    assert respuesta.get_json() == {"error": "El CDSS no respondió a tiempo."}
    # El formulario de alta no depende del CDSS.
    alta = client.get("/pacientes/nuevo")
    assert alta.status_code == 200
    assert "data-sugerencia-cdss" in alta.text
    assert "js/sugerencia_cdss.js" in alta.text


@pytest.mark.parametrize(
    "cuerpo",
    [None, {"sintomas": "84229001"}, {"sintomas": [1, 2]}, {"sintomas": [""]}, {"otra": []}],
)
def test_un_pedido_mal_armado_da_400(client, login_como, cuerpo):
    login_como(roles.MEDICO_TRATANTE)

    respuesta = client.post("/cdss/sugerencia", json=cuerpo)

    assert respuesta.status_code == 400


def test_una_lista_vacia_no_consulta_al_cdss(client, login_como, monkeypatch):
    def no_llamar(*_, **__):
        raise AssertionError("No tenía que consultar al CDSS")

    monkeypatch.setattr(cdss, "sugerir", no_llamar)
    login_como(roles.MEDICO_TRATANTE)

    datos = client.post("/cdss/sugerencia", json={"sintomas": []}).get_json()

    assert datos["patologias"] == []


@pytest.mark.parametrize("rol", [roles.PACIENTE, roles.ADMINISTRATIVO, roles.GERENTE_MEDICO])
def test_otros_roles_no_piden_sugerencias(client, login_como, rol):
    login_como(rol)

    assert client.post("/cdss/sugerencia", json={"sintomas": ["84229001"]}).status_code == 403
