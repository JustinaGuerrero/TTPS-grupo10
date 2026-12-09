"""E49 Consultar historia clínica (G29): los pacientes que ve el médico, la historia clínica solo
para leer, las descargas y quién entra. El Storage guarda en una carpeta temporal."""

import itertools
from datetime import datetime

import pytest
import sqlalchemy as sa

from src.core.calendario import ZONA_HORARIA
from src.core.database import db
from src.core.estudios import EstadoEstudio
from src.core.estudios.analisis_patologias import AnalisisPatologia
from src.core.historia_clinica import dar_acceso, historia_de, pacientes_visibles
from src.core.notificaciones import Aviso
from src.core.usuarios import roles
from src.integraciones import storage

PDF_DEL_RESULTADO = b"%PDF-1.4 resultado"
SVG_DEL_FAMILIOGRAMA = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="4" height="4"/></svg>'


@pytest.fixture(autouse=True)
def storage_en_tmp(app, tmp_path):
    app.config["STORAGE_CARPETA_MOCK"] = str(tmp_path)


@pytest.fixture
def con_resultado(crear_estudio, crear_patologia, crear_familiar):
    """Fábrica: un estudio Finalizado con resultado (Portador en Pompe), PDF y familiograma, y un
    familiar. Devuelve el estudio. Hace commit. Llamarla dentro de un app_context."""
    numeros = itertools.count(1)

    def _crear():
        numero = next(numeros)
        estudio = crear_estudio(estado=EstadoEstudio.FINALIZADO)
        paciente = estudio.paciente
        paciente.usuario.apellido = "Paciente Finalizado"
        analisis = estudio.analisis_actual
        nombre = "Enfermedad de Pompe" if numero == 1 else f"Enfermedad de Pompe {numero}"
        patologia = crear_patologia(nombre=nombre)
        db.session.add(
            AnalisisPatologia(
                analisis_id=analisis.id, patologia_id=patologia.id, resultado="portador"
            )
        )
        analisis.resultado = "portador"
        analisis.finalizado_en = datetime(2026, 12, 1, 10, 0, tzinfo=ZONA_HORARIA)
        analisis.resultado_path = storage.subir(
            f"estudios/{estudio.id}/resultado-1.pdf", PDF_DEL_RESULTADO, "application/pdf"
        )
        paciente.familiograma_path = storage.subir(
            f"pacientes/{paciente.id}/familiograma.svg", SVG_DEL_FAMILIOGRAMA, "image/svg+xml"
        )
        crear_familiar(paciente)
        db.session.commit()
        return estudio

    return _crear


def _de_otro_medico(crear_paciente, medico, apellido):
    """Un paciente cuyo médico tratante es `medico` (el perfil)."""
    paciente = crear_paciente()
    paciente.medico_tratante_id = medico.usuario_id
    paciente.usuario.apellido = apellido
    db.session.flush()
    return paciente


# --- E49.1: los pacientes que ve el médico ------------------------------------------------------


def test_el_medico_ve_sus_pacientes_y_los_que_le_dieron_acceso(
    app, crear_paciente, crear_medico_tratante, crear_acceso_historia_clinica
):
    with app.app_context():
        medico = crear_medico_tratante()
        propio = _de_otro_medico(crear_paciente, medico, "Bravo")
        con_acceso = crear_paciente()
        con_acceso.usuario.apellido = "Alfa"
        crear_acceso_historia_clinica(con_acceso, medico)
        crear_paciente()  # ajeno: ni es suyo ni le dio acceso

        visibles = pacientes_visibles(medico.usuario)

        assert [(fila.paciente.id, fila.es_propio) for fila in visibles] == [
            (con_acceso.id, False),
            (propio.id, True),
        ]
        assert visibles[0].desde is not None
        assert visibles[1].desde is None


def test_buscar_un_paciente_por_apellido_o_dni(
    app, crear_paciente, crear_medico_tratante, crear_acceso_historia_clinica
):
    with app.app_context():
        medico = crear_medico_tratante()
        gonzalez = _de_otro_medico(crear_paciente, medico, "González")
        ruiz = crear_paciente()
        ruiz.usuario.apellido = "Ruiz"
        crear_acceso_historia_clinica(ruiz, medico)

        assert [f.paciente.id for f in pacientes_visibles(medico.usuario, "gonz")] == [gonzalez.id]
        assert [f.paciente.id for f in pacientes_visibles(medico.usuario, ruiz.dni)] == [ruiz.id]
        assert pacientes_visibles(medico.usuario, "zzz") == []


def test_un_medico_desactivado_no_ve_ninguna_historia(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        medico = crear_medico_tratante()
        _de_otro_medico(crear_paciente, medico, "Bravo")
        medico.usuario.activo = False

        assert pacientes_visibles(medico.usuario) == []


# --- E49.3 y E49.4: la historia clínica ---------------------------------------------------------


def test_la_historia_trae_el_estudio_los_analisis_y_los_medicos(
    app, con_resultado, crear_medico_tratante, crear_acceso_historia_clinica
):
    with app.app_context():
        estudio = con_resultado()
        con_acceso = crear_medico_tratante()
        crear_acceso_historia_clinica(estudio.paciente, con_acceso)

        historia = historia_de(estudio.paciente)

        assert historia.estudio == estudio
        (analisis,) = historia.analisis
        assert analisis.analisis.resultado == "portador"
        assert [(p.patologia.nombre, p.resultado) for p in analisis.patologias] == [
            ("Enfermedad de Pompe", "portador")
        ]
        assert [(m.usuario.id, m.es_tratante) for m in historia.medicos] == [
            (estudio.paciente.medico_tratante_id, True),
            (con_acceso.usuario_id, False),
        ]


def test_la_historia_de_un_paciente_sin_estudio(app, crear_paciente):
    with app.app_context():
        historia = historia_de(crear_paciente())

        assert historia.estudio is None
        assert historia.analisis == []


# --- Pantallas del médico -----------------------------------------------------------------------


def test_el_medico_con_acceso_ve_la_historia_y_descarga_los_pdf(
    app,
    client,
    con_resultado,
    crear_medico_tratante,
    crear_acceso_historia_clinica,
    autenticar_como,
):
    with app.app_context():
        estudio = con_resultado()
        medico = crear_medico_tratante(apellido="Con Acceso")
        crear_acceso_historia_clinica(estudio.paciente, medico)
        db.session.commit()
        paciente_id, analisis_id = estudio.paciente_id, estudio.analisis_actual.id
        codigo, email = estudio.codigo, medico.usuario.email
    autenticar_como(email)

    listado = client.get("/historias-clinicas").text
    assert "Paciente Finalizado" in listado
    assert "Te dio acceso" in listado
    assert 'href="/historias-clinicas"' in listado  # la entrada del menú
    pagina = client.get(f"/historias-clinicas/{paciente_id}")
    assert pagina.status_code == 200
    html = pagina.text
    assert "Te dio acceso para consultarla" in html
    assert "Resumen de historia clínica de prueba." in html
    assert "Familiar 1" in html
    assert codigo in html
    assert 'Resultado: <span class="fw-semibold">Portador</span>' in html
    assert "Enfermedad de Pompe: Portador" in html
    assert "Médica Con Acceso" in html
    # Solo para leer: no hay nada para editar.
    assert "Editar datos" not in html
    assert "Quitar familiar" not in html

    familiograma = client.get(f"/historias-clinicas/{paciente_id}/familiograma.svg")
    resultado = client.get(
        f"/historias-clinicas/{paciente_id}/analisis/{analisis_id}/resultado.pdf"
    )
    assert familiograma.status_code == 200
    assert familiograma.data == SVG_DEL_FAMILIOGRAMA
    assert familiograma.mimetype == "image/svg+xml"
    assert "sandbox" in familiograma.headers["Content-Security-Policy"]
    assert familiograma.headers["X-Content-Type-Options"] == "nosniff"
    assert resultado.status_code == 200
    assert resultado.data == PDF_DEL_RESULTADO


def test_el_medico_tratante_ve_la_historia_de_su_paciente(
    app, client, con_resultado, autenticar_como
):
    with app.app_context():
        estudio = con_resultado()
        paciente_id = estudio.paciente_id
        email = estudio.paciente.medico_tratante.usuario.email
    autenticar_como(email)

    assert "Tu paciente" in client.get("/historias-clinicas").text
    pagina = client.get(f"/historias-clinicas/{paciente_id}")
    assert pagina.status_code == 200
    assert "Médico tratante" in pagina.text


def test_el_aviso_de_acceso_abre_la_historia(
    app, client, crear_paciente, crear_medico_tratante, autenticar_como
):
    with app.app_context():
        paciente = crear_paciente()
        medico = crear_medico_tratante()
        dar_acceso(paciente, [medico.usuario_id], paciente.usuario)
        db.session.commit()
        link = db.session.scalars(
            sa.select(Aviso.link).where(Aviso.usuario_id == medico.usuario_id)
        ).one()
        email = medico.usuario.email
    autenticar_como(email)

    pagina = client.get(link)

    assert pagina.status_code == 200
    assert "El paciente todavía no tiene un estudio." in pagina.text


def test_un_medico_sin_acceso_recibe_404(
    app, client, con_resultado, crear_medico_tratante, autenticar_como
):
    with app.app_context():
        estudio = con_resultado()
        paciente_id, analisis_id = estudio.paciente_id, estudio.analisis_actual.id
        email = crear_medico_tratante().usuario.email
        db.session.commit()
    autenticar_como(email)

    assert client.get(f"/historias-clinicas/{paciente_id}").status_code == 404
    assert client.get(f"/historias-clinicas/{paciente_id}/familiograma.svg").status_code == 404
    assert (
        client.get(
            f"/historias-clinicas/{paciente_id}/analisis/{analisis_id}/resultado.pdf"
        ).status_code
        == 404
    )
    assert client.get("/historias-clinicas/999999999").status_code == 404
    assert "Paciente Finalizado" not in client.get("/historias-clinicas").text


def test_el_resultado_de_otro_paciente_da_404(app, client, con_resultado, autenticar_como):
    with app.app_context():
        mio, otro = con_resultado(), con_resultado()
        paciente_id = mio.paciente_id
        analisis_ajeno = otro.analisis_actual.id
        email = mio.paciente.medico_tratante.usuario.email
    autenticar_como(email)

    respuesta = client.get(
        f"/historias-clinicas/{paciente_id}/analisis/{analisis_ajeno}/resultado.pdf"
    )

    assert respuesta.status_code == 404


def test_si_el_pdf_no_esta_en_storage_vuelve_a_la_historia(
    app, client, con_resultado, autenticar_como, tmp_path
):
    with app.app_context():
        estudio = con_resultado()
        paciente_id = estudio.paciente_id
        email = estudio.paciente.medico_tratante.usuario.email
    for archivo in tmp_path.rglob("familiograma.svg"):
        archivo.unlink()
    autenticar_como(email)

    respuesta = client.get(
        f"/historias-clinicas/{paciente_id}/familiograma.svg", follow_redirects=True
    )

    assert "El familiograma todavía no está disponible." in respuesta.text


@pytest.mark.parametrize("rol", [roles.PACIENTE, roles.ADMINISTRATIVO, roles.BIOINFORMATICO])
def test_otros_roles_reciben_403(app, client, con_resultado, login_como, rol):
    with app.app_context():
        paciente_id = con_resultado().paciente_id
    login_como(rol)

    assert client.get("/historias-clinicas").status_code == 403
    assert client.get(f"/historias-clinicas/{paciente_id}").status_code == 403
    assert client.get(f"/historias-clinicas/{paciente_id}/familiograma.svg").status_code == 403
