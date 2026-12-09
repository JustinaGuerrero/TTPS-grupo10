"""E34 Registrar variante: el bioinformático que tomó el estudio registra las variantes que
encontró en los genes del análisis (y en los de hallazgos secundarios, si se evalúan).

Apigen responde con los mocks de tests/fixtures/apis/apigen (USE_MOCKS=1 en los tests).
"""

import pytest
import sqlalchemy as sa

from src.core.analisis import (
    ErrorDeAnalisis,
    VarianteEncontrada,
    gen_del_analisis,
    genes_del_analisis,
    registrar_variante,
    variantes_registradas,
)
from src.core.auditoria import Entidad, RegistroDeCambio
from src.core.calendario import ahora
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio
from src.core.estudios.modelos import Analisis
from src.core.usuarios import buscar_por_email, roles
from src.integraciones import apigen
from src.integraciones.base import ErrorDeIntegracion

PATOGENICA = "GAA:c.-32-13T>G"
BENIGNA = "GAA:c.1726G>A"


@pytest.fixture
def analisis_tomado(crear_estudio, crear_usuario):
    """Fábrica: un estudio En análisis tomado por un bioinformático nuevo.

    Devuelve (análisis, email del bioinformático). Hace commit.
    """

    def _crear(genes=("GAA",), genes_a_mano=(), hallazgos=False):
        email = crear_usuario(roles.BIOINFORMATICO)
        bioinformatico = buscar_por_email(email)
        estudio = crear_estudio(
            estado=EstadoEstudio.EN_ANALISIS,
            genes=genes,
            genes_agregados_a_mano=genes_a_mano,
            evalua_hallazgos_secundarios=hallazgos,
        )
        analisis = estudio.analisis_actual
        analisis.disponible_en = ahora()
        analisis.bioinformatico_id = bioinformatico.id
        analisis.tomado_en = ahora()
        db.session.commit()
        return analisis, email

    return _crear


def _bio(email):
    return buscar_por_email(email)


def _variante_de_prueba(id_, clasificacion="patogenica"):
    hgvs = id_.split(":", 1)[1]
    return apigen.Variante(
        id=id_, hgvs_c=hgvs, proteina=None, clasificacion=apigen.Clasificacion(clasificacion)
    )


# --- E34.3 y E34.4: registrar ---


def test_registra_una_patogenica_con_la_clasificacion_de_apigen(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()

        variante = registrar_variante(analisis, PATOGENICA, 1, _bio(email))

        assert variante.gen_simbolo == "GAA"
        assert variante.clasificacion == apigen.Clasificacion.PATOGENICA
        assert variante.copias == 1
        assert variante.es_hallazgo_secundario is False
        assert variante.registrada_por == _bio(email).id
        assert variantes_registradas(analisis) == [variante]


def test_una_homocigota_se_registra_con_dos_copias(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()

        variante = registrar_variante(analisis, BENIGNA, 2, _bio(email))

        assert variante.copias == 2
        assert variante.clasificacion == apigen.Clasificacion.BENIGNA


def test_el_registro_queda_en_el_registro_de_cambios_del_estudio(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()

        registrar_variante(analisis, PATOGENICA, 1, _bio(email))

        fila = db.session.scalars(
            sa.select(RegistroDeCambio).where(
                RegistroDeCambio.entidad == Entidad.ESTUDIO,
                RegistroDeCambio.entidad_id == analisis.estudio_id,
                RegistroDeCambio.campo == "variante",
            )
        ).one()
        assert fila.valor_nuevo == f"{PATOGENICA} · Patogénica · 1 copia"
        assert fila.usuario_id == _bio(email).id


def test_el_gen_se_acepta_en_minusculas(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()

        variante = registrar_variante(analisis, "gaa:c.-32-13T>G", 1, _bio(email))

        assert variante.variante_id == PATOGENICA


# --- Lo que no se puede registrar ---


def test_una_variante_que_apigen_no_conoce_no_se_registra(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()

        with pytest.raises(ErrorDeAnalisis, match="no es una variante conocida"):
            registrar_variante(analisis, "GAA:c.9999A>T", 1, _bio(email))


def test_un_gen_que_no_esta_en_el_analisis_no_se_acepta(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()

        with pytest.raises(ErrorDeAnalisis, match="no está en el análisis"):
            registrar_variante(analisis, "GLA:c.334C>T", 1, _bio(email))


def test_la_misma_variante_no_se_registra_dos_veces(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()
        registrar_variante(analisis, PATOGENICA, 1, _bio(email))

        with pytest.raises(ErrorDeAnalisis, match="ya está registrada"):
            registrar_variante(analisis, PATOGENICA, 2, _bio(email))


@pytest.mark.parametrize("copias", [0, 3, None])
def test_las_copias_son_1_o_2(app, analisis_tomado, copias):
    with app.app_context():
        analisis, email = analisis_tomado()

        with pytest.raises(ErrorDeAnalisis, match="copias"):
            registrar_variante(analisis, PATOGENICA, copias, _bio(email))


def test_la_variante_va_con_el_gen_adelante(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()

        with pytest.raises(ErrorDeAnalisis, match="con el gen adelante"):
            registrar_variante(analisis, "c.-32-13T>G", 1, _bio(email))


def test_otro_bioinformatico_no_registra(app, analisis_tomado, crear_usuario):
    with app.app_context():
        analisis, _ = analisis_tomado()
        otro = buscar_por_email(crear_usuario(roles.BIOINFORMATICO))

        with pytest.raises(ErrorDeAnalisis, match="Solo el bioinformático que tomó"):
            registrar_variante(analisis, PATOGENICA, 1, otro)


def test_un_analisis_finalizado_no_admite_variantes(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()
        analisis.finalizado_en = ahora()

        with pytest.raises(ErrorDeAnalisis, match="En análisis"):
            registrar_variante(analisis, PATOGENICA, 1, _bio(email))


# --- E34.5: hallazgos secundarios y genes a mano ---


def test_con_hallazgos_se_suman_los_genes_acmg_sin_repetir(app, analisis_tomado):
    with app.app_context():
        analisis, _ = analisis_tomado(genes=("GAA", "GLA"), hallazgos=True)

        genes = genes_del_analisis(analisis)

        simbolos = [gen.simbolo for gen in genes]
        assert simbolos[:2] == ["GAA", "GLA"]
        assert simbolos.count("GLA") == 1
        brca1 = next(gen for gen in genes if gen.simbolo == "BRCA1")
        assert brca1.hallazgo_secundario is True
        assert brca1.condicion


def test_sin_hallazgos_no_se_consulta_la_lista_acmg(app, analisis_tomado, monkeypatch):
    def no_llamar():
        raise AssertionError("No tenía que consultar la lista ACMG")

    monkeypatch.setattr(apigen, "genes_hallazgos_secundarios", no_llamar)
    with app.app_context():
        analisis, _ = analisis_tomado()

        assert [gen.simbolo for gen in genes_del_analisis(analisis)] == ["GAA"]
        assert gen_del_analisis(analisis, "BRCA1") is None


def test_una_variante_de_un_gen_acmg_queda_como_hallazgo_secundario(
    app, analisis_tomado, monkeypatch
):
    variante = _variante_de_prueba("BRCA1:c.68_69del")
    monkeypatch.setattr(
        apigen,
        "variantes_de_gen",
        lambda gen, **_: apigen.PaginaDeVariantes([variante], 1, 1000, 0),
    )
    with app.app_context():
        analisis, email = analisis_tomado(hallazgos=True)

        registrada = registrar_variante(analisis, "BRCA1:c.68_69del", 1, _bio(email))

        assert registrada.es_hallazgo_secundario is True


def test_un_gen_agregado_a_mano_tambien_acepta_variantes(app, analisis_tomado, monkeypatch):
    variante = _variante_de_prueba("NPC1:c.3182T>C")
    monkeypatch.setattr(
        apigen,
        "variantes_de_gen",
        lambda gen, **_: apigen.PaginaDeVariantes([variante], 1, 1000, 0),
    )
    with app.app_context():
        analisis, email = analisis_tomado(genes_a_mano=("NPC1",))

        registrada = registrar_variante(analisis, "NPC1:c.3182T>C", 1, _bio(email))

        assert registrada.es_hallazgo_secundario is False


def test_si_apigen_no_responde_no_se_registra_nada(app, analisis_tomado, monkeypatch):
    def caido(*_, **__):
        raise ErrorDeIntegracion("Apigen", "Apigen no responde.")

    monkeypatch.setattr(apigen, "variantes_de_gen", caido)
    with app.app_context():
        analisis, email = analisis_tomado()

        with pytest.raises(ErrorDeIntegracion):
            registrar_variante(analisis, PATOGENICA, 1, _bio(email))
        db.session.rollback()

        assert db.session.scalar(sa.select(sa.func.count(VarianteEncontrada.id))) == 0


# --- Pantallas del bioinformático ---


def test_mis_analisis_lleva_al_analisis(app, client, analisis_tomado, autenticar_como):
    with app.app_context():
        analisis, email = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(email)

    texto = client.get("/bioinformatica/mis-analisis").get_data(as_text=True)

    assert f"/bioinformatica/analisis/{analisis_id}" in texto


def test_la_pagina_del_analisis_muestra_los_genes_y_las_variantes(
    app, client, analisis_tomado, autenticar_como
):
    with app.app_context():
        analisis, email = analisis_tomado(genes=("GAA", "GLA"))
        registrar_variante(analisis, PATOGENICA, 1, _bio(email))
        db.session.commit()
        analisis_id = analisis.id
    autenticar_como(email)

    respuesta = client.get(f"/bioinformatica/analisis/{analisis_id}")

    assert respuesta.status_code == 200
    texto = respuesta.get_data(as_text=True)
    assert 'id="gen-GAA"' in texto
    assert 'id="gen-GLA"' in texto
    assert "c.-32-13T&gt;G · Patogénica · 1 copia" in texto


def test_la_pagina_del_gen_lista_las_variantes_de_apigen(
    app, client, analisis_tomado, autenticar_como
):
    with app.app_context():
        analisis, email = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(email)

    respuesta = client.get(f"/bioinformatica/analisis/{analisis_id}/genes/GAA")

    assert respuesta.status_code == 200
    texto = respuesta.get_data(as_text=True)
    assert "c.1935C&gt;A" in texto
    assert "Benigna" in texto
    assert 'name="variante_id"' in texto


def test_registrar_desde_la_pantalla(app, client, analisis_tomado, autenticar_como):
    with app.app_context():
        analisis, email = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(email)

    respuesta = client.post(
        f"/bioinformatica/analisis/{analisis_id}/variantes",
        data={"variante_id": PATOGENICA, "copias": "2"},
    )

    assert respuesta.status_code == 302
    assert respuesta.headers["Location"].endswith(f"/bioinformatica/analisis/{analisis_id}")
    with app.app_context():
        (variante,) = variantes_registradas(db.session.get(Analisis, analisis_id))
        assert variante.copias == 2
    texto = client.get(f"/bioinformatica/analisis/{analisis_id}/genes/GAA").get_data(as_text=True)
    assert "Registrada" in texto


def test_un_error_al_registrar_vuelve_al_gen_con_el_aviso(
    app, client, analisis_tomado, autenticar_como
):
    with app.app_context():
        analisis, email = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(email)

    respuesta = client.post(
        f"/bioinformatica/analisis/{analisis_id}/variantes",
        data={"variante_id": "GAA:c.9999A>T", "copias": "1"},
        follow_redirects=True,
    )

    assert respuesta.status_code == 200
    assert "no es una variante conocida" in respuesta.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(sa.select(sa.func.count(VarianteEncontrada.id))) == 0


def test_un_gen_que_no_es_del_analisis_responde_404(app, client, analisis_tomado, autenticar_como):
    with app.app_context():
        analisis, email = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(email)

    assert client.get(f"/bioinformatica/analisis/{analisis_id}/genes/BRCA1").status_code == 404


def test_con_apigen_caido_la_pagina_del_gen_lo_avisa(
    app, client, analisis_tomado, autenticar_como, monkeypatch
):
    def caido(*_, **__):
        raise ErrorDeIntegracion("Apigen", "Apigen no responde.")

    with app.app_context():
        analisis, email = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(email)
    monkeypatch.setattr(apigen, "variantes_de_gen", caido)

    respuesta = client.get(f"/bioinformatica/analisis/{analisis_id}/genes/GAA")

    assert respuesta.status_code == 503
    assert "Apigen no responde." in respuesta.get_data(as_text=True)


def test_otro_bioinformatico_no_ve_el_analisis(
    app, client, analisis_tomado, crear_usuario, autenticar_como
):
    with app.app_context():
        analisis, _ = analisis_tomado()
        analisis_id = analisis.id
    autenticar_como(crear_usuario(roles.BIOINFORMATICO))

    assert client.get(f"/bioinformatica/analisis/{analisis_id}").status_code == 404
    assert client.get(f"/bioinformatica/analisis/{analisis_id}/genes/GAA").status_code == 404
    respuesta = client.post(
        f"/bioinformatica/analisis/{analisis_id}/variantes",
        data={"variante_id": PATOGENICA, "copias": "1"},
    )
    assert respuesta.status_code == 404


@pytest.mark.parametrize(
    "rol", [roles.PACIENTE, roles.MEDICO_TRATANTE, roles.ADMINISTRATIVO, roles.TRANSPORTISTA]
)
def test_los_otros_roles_no_entran(app, client, analisis_tomado, login_como, rol):
    with app.app_context():
        analisis, _ = analisis_tomado()
        analisis_id = analisis.id
    login_como(rol)

    assert client.get(f"/bioinformatica/analisis/{analisis_id}").status_code == 403


def test_el_estudio_sigue_en_analisis_despues_de_registrar(app, analisis_tomado):
    with app.app_context():
        analisis, email = analisis_tomado()
        registrar_variante(analisis, PATOGENICA, 1, _bio(email))
        db.session.commit()

        estudio = db.session.get(Estudio, analisis.estudio_id)
        assert estudio.estado == EstadoEstudio.EN_ANALISIS