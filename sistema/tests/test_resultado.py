"""E34.6 y E35 Informar resultado: finalizar el análisis, calcular el resultado con Apigen, el PDF,
el estado Finalizado y los avisos.

Apigen responde con los mocks de tests/fixtures/apis/apigen: Pompe da portador, Fabry positivo y
el resto negativo, sin importar las variantes. El Storage guarda en una carpeta temporal.
"""

from datetime import date, datetime

import httpx
import pytest
import sqlalchemy as sa
from flask import render_template

from src.core.analisis import (
    ErrorDeAnalisis,
    VarianteEncontrada,
    finalizar,
    registrar_variante,
)
from src.core.analisis.resultado import fecha_de_reevaluacion, ids_para_apigen, peor
from src.core.auditoria import Entidad, RegistroDeCambio
from src.core.calendario import ZONA_HORARIA, ahora
from src.core.database import db
from src.core.estudios import EstadoEstudio
from src.core.estudios.analisis_patologias import AnalisisPatologia
from src.core.estudios.modelos import Analisis
from src.core.notificaciones import Aviso
from src.core.usuarios import buscar_por_email, roles
from src.integraciones import apigen, storage
from src.integraciones.apigen import Clasificacion, ResultadoDiagnostico
from src.integraciones.base import ClienteApi, ErrorDeIntegracion

PATOGENICA = "GAA:c.-32-13T>G"
OTRA_PATOGENICA = "GAA:c.525del"
BENIGNA = "GAA:c.1726G>A"
PDF_DE_PRUEBA = b"%PDF-1.4 resultado de prueba"


@pytest.fixture(autouse=True)
def storage_en_tmp(app, tmp_path):
    app.config["STORAGE_CARPETA_MOCK"] = str(tmp_path)


@pytest.fixture
def analisis_tomado(crear_estudio, crear_usuario, crear_patologia):
    """Fábrica: un estudio En análisis tomado por un bioinformático nuevo, con las patologías
    de Apigen pedidas ("POMPE", "FABRY"…). Devuelve (análisis, email del bioinformático)."""

    def _crear(patologias=("POMPE",), genes=("GAA",), genes_a_mano=(), hallazgos=False):
        email = crear_usuario(roles.BIOINFORMATICO)
        bioinformatico = buscar_por_email(email)
        estudio = crear_estudio(
            estado=EstadoEstudio.EN_ANALISIS,
            genes=genes,
            genes_agregados_a_mano=genes_a_mano,
            evalua_hallazgos_secundarios=hallazgos,
        )
        analisis = estudio.analisis_actual
        for codigo in patologias:
            patologia = crear_patologia(nombre=f"Enfermedad {codigo.title()}")
            patologia.codigo_apigen = codigo
            db.session.add(AnalisisPatologia(analisis_id=analisis.id, patologia_id=patologia.id))
        analisis.disponible_en = ahora()
        analisis.bioinformatico_id = bioinformatico.id
        analisis.tomado_en = ahora()
        db.session.commit()
        return analisis, email

    return _crear


def _bio(email):
    return buscar_por_email(email)


def _pdf(_informe):
    return PDF_DE_PRUEBA


def _caido(*_, **__):
    raise ErrorDeIntegracion("Apigen", "Apigen no responde.")


def _variante(id_, clasificacion, copias=1):
    return VarianteEncontrada(
        variante_id=id_, gen_simbolo=id_.split(":")[0], clasificacion=clasificacion, copias=copias
    )


# --- E35.1: el resultado ---


def test_pompe_con_una_patogenica_es_portador_y_finaliza(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()
        registrar_variante(analisis, PATOGENICA, 1, _bio(email))

        informe = finalizar(analisis, _bio(email), _pdf)
        db.session.commit()

        assert informe.resultado == ResultadoDiagnostico.PORTADOR
        assert analisis.resultado == "portador"
        assert analisis.finalizado_en is not None
        assert analisis.estudio.estado == EstadoEstudio.FINALIZADO
        assert storage.bajar(analisis.resultado_path) == PDF_DE_PRUEBA
        (fila,) = db.session.scalars(
            sa.select(AnalisisPatologia).where(AnalisisPatologia.analisis_id == analisis.id)
        ).all()
        assert fila.resultado == "portador"


def test_el_resultado_es_el_peor_de_las_patologias(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado(patologias=("POMPE", "FABRY"), genes=("GAA", "GLA"))

        informe = finalizar(analisis, _bio(email), _pdf)

        assert [p.resultado for p in informe.por_patologia] == [
            ResultadoDiagnostico.PORTADOR,
            ResultadoDiagnostico.POSITIVO,
        ]
        assert informe.resultado == ResultadoDiagnostico.POSITIVO


def test_sin_patologias_ni_genes_a_mano_es_negativo(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado(patologias=())

        assert finalizar(analisis, _bio(email), _pdf).resultado == ResultadoDiagnostico.NEGATIVO


def test_un_gen_a_mano_con_una_patogenica_es_positivo(app, analisis_tomado, monkeypatch):
    variante = apigen.Variante(
        id="NPC1:c.3182T>C",
        hgvs_c="c.3182T>C",
        proteina=None,
        clasificacion=Clasificacion.PATOGENICA,
    )
    monkeypatch.setattr(
        apigen,
        "variantes_de_gen",
        lambda *_, **__: apigen.PaginaDeVariantes([variante], 1, 1000, 0),
    )
    with app.app_context():
        analisis, email = analisis_tomado(patologias=(), genes_a_mano=("NPC1",))
        registrar_variante(analisis, "NPC1:c.3182T>C", 1, _bio(email))

        informe = finalizar(analisis, _bio(email), _pdf)

        assert informe.resultado_genes_a_mano == ResultadoDiagnostico.POSITIVO
        assert informe.resultado == ResultadoDiagnostico.POSITIVO


def test_un_gen_a_mano_sin_patogenicas_es_negativo_y_no_tapa_a_la_patologia(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado(genes_a_mano=("NPC1",))

        informe = finalizar(analisis, _bio(email), _pdf)

        assert informe.resultado_genes_a_mano == ResultadoDiagnostico.NEGATIVO
        assert informe.resultado == ResultadoDiagnostico.PORTADOR


def test_peor_ordena_positivo_portador_negativo():
    r = ResultadoDiagnostico
    assert peor([r.NEGATIVO, r.PORTADOR]) == r.PORTADOR
    assert peor([r.PORTADOR, r.POSITIVO, r.NEGATIVO]) == r.POSITIVO
    assert peor([]) == r.NEGATIVO


def test_una_homocigota_se_manda_dos_veces_a_apigen():
    variantes = [
        _variante(PATOGENICA, Clasificacion.PATOGENICA, copias=2),
        _variante(BENIGNA, "benigna"),
    ]

    assert ids_para_apigen(variantes) == [PATOGENICA, PATOGENICA, BENIGNA]


# --- Reevaluación ---


@pytest.mark.parametrize(
    ("clasificaciones", "reevalua"),
    [
        ((Clasificacion.VUS, Clasificacion.BENIGNA), True),
        ((Clasificacion.PROBABLEMENTE_PATOGENICA,), True),
        ((Clasificacion.BENIGNA,), False),
        ((Clasificacion.PATOGENICA, Clasificacion.VUS), False),
        ((), False),
    ],
)
def test_fecha_de_reevaluacion_a_un_anio(clasificaciones, reevalua):
    variantes = [_variante(f"GAA:c.{i}A>G", c) for i, c in enumerate(clasificaciones)]

    fecha = fecha_de_reevaluacion(variantes, date(2026, 12, 4))

    assert fecha == (date(2027, 12, 4) if reevalua else None)


def test_la_reevaluacion_del_29_de_febrero_cae_el_28():
    variantes = [_variante("GAA:c.1A>G", Clasificacion.VUS)]

    assert fecha_de_reevaluacion(variantes, date(2028, 2, 29)) == date(2029, 2, 28)


def test_una_benigna_sola_no_lleva_reevaluacion_al_finalizar(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()
        registrar_variante(analisis, BENIGNA, 1, _bio(email))

        finalizar(analisis, _bio(email), _pdf)

        assert analisis.fecha_reevaluacion is None


# --- Hallazgos secundarios ---


def test_los_hallazgos_secundarios_van_al_informe_y_al_pdf(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado(hallazgos=True)
        registrar_variante(analisis, PATOGENICA, 1, _bio(email))
        vistos = []

        informe = finalizar(analisis, _bio(email), lambda i: vistos.append(i) or PDF_DE_PRUEBA)

        assert [h.gen for h in informe.hallazgos] == ["BRCA2"]
        with app.test_request_context():
            html = render_template("pdf/resultado.html", informe=vistos[0])
        assert "BRCA2" in html
        assert "Cáncer de mama y ovario hereditario" in html
        assert "Portador" in html


def test_sin_hallazgos_no_se_consulta_el_endpoint_8(app, analisis_tomado, monkeypatch):
    def no_llamar(*_, **__):
        raise AssertionError("No tenía que pedir hallazgos secundarios")

    monkeypatch.setattr(apigen, "hallazgos_secundarios", no_llamar)
    with app.app_context():
        analisis, email = analisis_tomado()

        assert finalizar(analisis, _bio(email), _pdf).hallazgos == []


def test_el_cliente_del_endpoint_8_manda_las_variantes_y_las_patologias_a_excluir(app):
    def manejador(pedido: httpx.Request) -> httpx.Response:
        assert pedido.url.path.endswith("/rpc/hallazgos_secundarios")
        assert pedido.read() == (
            b'{"p_variantes":["BRCA2:c.5946del"],"p_excluir_patologias":["POMPE"]}'
        )
        return httpx.Response(
            200,
            json=[
                {
                    "variante": "BRCA2:c.5946del",
                    "gen": "BRCA2",
                    "hgvs_c": "c.5946del",
                    "condicion": "Cáncer",
                    "herencia": "dominante",
                    "copias": 1,
                }
            ],
        )

    cliente = ClienteApi(
        "Apigen", "https://apigen.prueba.test", transport=httpx.MockTransport(manejador)
    )

    (hallazgo,) = apigen.hallazgos_secundarios(["BRCA2:c.5946del"], ["pompe"], cliente=cliente)

    assert hallazgo.gen == "BRCA2"
    assert hallazgo.copias == 1


def test_una_respuesta_rara_del_endpoint_8_es_un_error(app):
    cliente = ClienteApi(
        "Apigen",
        "https://apigen.prueba.test",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[{"gen": "BRCA2"}])),
    )

    with pytest.raises(ErrorDeIntegracion, match="no entiende"):
        apigen.hallazgos_secundarios(["BRCA2:c.5946del"], [], cliente=cliente)


# --- E35.3 y E35.4: estado, registro de cambios y avisos ---


def test_finalizar_avisa_al_medico_y_al_paciente(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()
        estudio = analisis.estudio

        finalizar(analisis, _bio(email), _pdf)

        destinatarios = set(
            db.session.scalars(sa.select(Aviso.usuario_id).where(Aviso.estudio_id == estudio.id))
        )
        assert estudio.medico_tratante_id in destinatarios
        assert estudio.paciente.usuario_id in destinatarios


def test_finalizar_queda_en_el_registro_de_cambios(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()

        finalizar(analisis, _bio(email), _pdf)

        fila = db.session.scalars(
            sa.select(RegistroDeCambio).where(
                RegistroDeCambio.entidad == Entidad.ESTUDIO,
                RegistroDeCambio.entidad_id == analisis.estudio_id,
                RegistroDeCambio.campo == "resultado",
            )
        ).one()
        assert fila.valor_nuevo == "Portador"
        assert fila.usuario_id == _bio(email).id


# --- Lo que no se finaliza ---


def test_si_apigen_falla_no_se_finaliza_nada(app, analisis_tomado, monkeypatch, tmp_path):
    monkeypatch.setattr(apigen, "resultado_diagnostico", _caido)
    with app.app_context():
        analisis, email = analisis_tomado()

        with pytest.raises(ErrorDeIntegracion):
            finalizar(analisis, _bio(email), _pdf)
        db.session.rollback()

        analisis = db.session.get(Analisis, analisis.id)
        assert analisis.finalizado_en is None
        assert analisis.resultado is None
        assert analisis.estudio.estado == EstadoEstudio.EN_ANALISIS
        assert not list(tmp_path.rglob("*.pdf"))


def test_otro_bioinformatico_no_finaliza(app, analisis_tomado, crear_usuario):
    with app.app_context():
        analisis, _ = analisis_tomado()
        otro = buscar_por_email(crear_usuario(roles.BIOINFORMATICO))

        with pytest.raises(ErrorDeAnalisis, match="Solo el bioinformático que tomó"):
            finalizar(analisis, otro, _pdf)


def test_un_analisis_finalizado_no_se_vuelve_a_finalizar(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()
        finalizar(analisis, _bio(email), _pdf)

        with pytest.raises(ErrorDeAnalisis, match="solo se finaliza"):
            finalizar(analisis, _bio(email), _pdf, ahora=datetime(2026, 12, 5, tzinfo=ZONA_HORARIA))


# --- Pantalla del bioinformático y descarga del paciente ---


def test_finalizar_desde_la_pantalla_y_el_paciente_descarga_el_pdf(
    app, client, analisis_tomado, autenticar_como
):
    with app.app_context():
        analisis, email = analisis_tomado()
        registrar_variante(analisis, PATOGENICA, 1, _bio(email))
        db.session.commit()
        analisis_id = analisis.id
        paciente = analisis.estudio.paciente.usuario.email
    autenticar_como(email)
    assert "Finalizar e informar el resultado" in client.get(
        f"/bioinformatica/analisis/{analisis_id}"
    ).get_data(as_text=True)

    respuesta = client.post(
        f"/bioinformatica/analisis/{analisis_id}/finalizar", data={"confirmar": "1"}
    )

    assert respuesta.status_code == 302
    assert respuesta.headers["Location"].endswith("/bioinformatica/mis-analisis")
    autenticar_como(paciente)
    pdf = client.get(f"/historial/analisis/{analisis_id}/resultado")
    assert pdf.status_code == 200
    assert pdf.data.startswith(b"%PDF")


def test_sin_confirmar_no_se_finaliza(app, client, analisis_tomado, autenticar_como):
    with app.app_context():
        analisis, email = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(email)

    respuesta = client.post(
        f"/bioinformatica/analisis/{analisis_id}/finalizar", follow_redirects=True
    )

    assert "Confirmá que registraste todas las variantes" in respuesta.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Analisis, analisis_id).finalizado_en is None


def test_con_apigen_caido_la_pantalla_lo_avisa(
    app, client, analisis_tomado, autenticar_como, monkeypatch
):
    monkeypatch.setattr(apigen, "resultado_diagnostico", _caido)
    with app.app_context():
        analisis, email = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(email)

    respuesta = client.post(
        f"/bioinformatica/analisis/{analisis_id}/finalizar",
        data={"confirmar": "1"},
        follow_redirects=True,
    )

    assert "El análisis no se finalizó" in respuesta.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Analisis, analisis_id).estudio.estado == EstadoEstudio.EN_ANALISIS


def test_otro_bioinformatico_recibe_404_y_el_paciente_403(
    app, client, analisis_tomado, crear_usuario, autenticar_como, login_como
):
    with app.app_context():
        analisis, _ = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(crear_usuario(roles.BIOINFORMATICO))
    url = f"/bioinformatica/analisis/{analisis_id}/finalizar"

    assert client.post(url, data={"confirmar": "1"}).status_code == 404
    login_como(roles.PACIENTE)
    assert client.post(url, data={"confirmar": "1"}).status_code == 403