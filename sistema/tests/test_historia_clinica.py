"""E48 Dar acceso a la historia clínica (G29): quién la ve, a quién se le da acceso, el registro de
cambios, el aviso al médico y la pantalla «Mi historia clínica» del paciente."""

import pytest
import sqlalchemy as sa

from src.core.auditoria import Entidad, RegistroDeCambio
from src.core.database import db
from src.core.historia_clinica import (
    CAMPO_DEL_REGISTRO,
    AccesoHistoriaClinica,
    ErrorDeAcceso,
    dar_acceso,
    link_de_la_historia,
    medicos_disponibles,
    medicos_habilitados,
    puede_ver,
)
from src.core.notificaciones import Aviso
from src.core.pacientes import Paciente
from src.core.usuarios import crear_perfil_medico, roles


def _accesos(paciente_id: int) -> list[int]:
    consulta = (
        sa.select(AccesoHistoriaClinica.medico_id)
        .where(AccesoHistoriaClinica.paciente_id == paciente_id)
        .order_by(AccesoHistoriaClinica.id)
    )
    return list(db.session.scalars(consulta))


# --- E48.4: dar acceso ---


def test_dar_acceso_a_un_medico(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        paciente = crear_paciente()
        medico = crear_medico_tratante(apellido="Pérez")

        (acceso,) = dar_acceso(paciente, [medico.usuario_id], paciente.usuario)
        db.session.commit()

        assert _accesos(paciente.id) == [medico.usuario_id]
        assert acceso.dado_por_id == paciente.usuario_id
        assert acceso.dado_en is not None
        assert puede_ver(medico.usuario, paciente)


def test_dar_acceso_a_varios_medicos_a_la_vez(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        paciente = crear_paciente()
        uno = crear_medico_tratante(apellido="Uno")
        otro = crear_medico_tratante(apellido="Otro")

        accesos = dar_acceso(paciente, [uno.usuario_id, otro.usuario_id], paciente.usuario)

        assert len(accesos) == 2
        assert _accesos(paciente.id) == [uno.usuario_id, otro.usuario_id]


def test_el_mismo_medico_elegido_dos_veces_cuenta_una(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        paciente = crear_paciente()
        medico = crear_medico_tratante()

        dar_acceso(paciente, [medico.usuario_id, medico.usuario_id], paciente.usuario)

        assert _accesos(paciente.id) == [medico.usuario_id]


def test_no_se_repite_un_acceso(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        paciente = crear_paciente()
        medico = crear_medico_tratante(apellido="Pérez")
        dar_acceso(paciente, [medico.usuario_id], paciente.usuario)

        with pytest.raises(ErrorDeAcceso, match="Ya le diste acceso a Médica Pérez"):
            dar_acceso(paciente, [medico.usuario_id], paciente.usuario)

        assert _accesos(paciente.id) == [medico.usuario_id]


def test_no_se_da_acceso_al_propio_medico_tratante(app, crear_paciente):
    with app.app_context():
        paciente = crear_paciente()

        with pytest.raises(ErrorDeAcceso, match="es tu médico tratante"):
            dar_acceso(paciente, [paciente.medico_tratante_id], paciente.usuario)

        assert _accesos(paciente.id) == []


@pytest.mark.parametrize("caso", ["gerente_medico", "administrativo", "inactivo", "inexistente"])
def test_no_se_da_acceso_a_quien_no_es_un_medico_tratante_activo(
    app, crear_paciente, crear_medico_tratante, usuario_rapido, caso
):
    with app.app_context():
        paciente = crear_paciente()
        if caso == "gerente_medico":
            gerente = usuario_rapido(roles.GERENTE_MEDICO)
            crear_perfil_medico(gerente, "MP-GER-0001")
            db.session.flush()
            medico_id = gerente.id
        elif caso == "administrativo":
            administrativo = usuario_rapido(roles.ADMINISTRATIVO)
            db.session.flush()
            medico_id = administrativo.id
        elif caso == "inactivo":
            medico_id = crear_medico_tratante(activo=False).usuario_id
        else:
            medico_id = 999_999_999

        with pytest.raises(ErrorDeAcceso, match="Elegí médicos tratantes de la lista"):
            dar_acceso(paciente, [medico_id], paciente.usuario)

        assert _accesos(paciente.id) == []


def test_si_un_medico_no_se_puede_no_se_guarda_ninguno(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        paciente = crear_paciente()
        medico = crear_medico_tratante()

        with pytest.raises(ErrorDeAcceso):
            dar_acceso(paciente, [medico.usuario_id, paciente.medico_tratante_id], paciente.usuario)

        assert _accesos(paciente.id) == []
        assert db.session.scalar(sa.select(sa.func.count()).select_from(Aviso)) == 0


def test_sin_medicos_elegidos_es_un_error(app, crear_paciente):
    with app.app_context():
        paciente = crear_paciente()

        with pytest.raises(ErrorDeAcceso, match="Elegí al menos un médico"):
            dar_acceso(paciente, [], paciente.usuario)


def test_solo_el_paciente_da_acceso_a_su_historia(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        paciente = crear_paciente()
        otro_paciente = crear_paciente()
        medico = crear_medico_tratante()

        with pytest.raises(ErrorDeAcceso, match="Solo el paciente"):
            dar_acceso(paciente, [medico.usuario_id], otro_paciente.usuario)
        with pytest.raises(ErrorDeAcceso, match="Solo el paciente"):
            dar_acceso(paciente, [medico.usuario_id], paciente.medico_tratante.usuario)


# --- E48.4 y E48.5: registro de cambios y aviso ---


def test_cada_acceso_queda_en_el_registro_de_cambios_del_paciente(
    app, crear_paciente, crear_medico_tratante
):
    with app.app_context():
        paciente = crear_paciente()
        uno = crear_medico_tratante(apellido="Uno", matricula="MP-111")
        otro = crear_medico_tratante(apellido="Otro", matricula="MP-222")

        dar_acceso(paciente, [uno.usuario_id, otro.usuario_id], paciente.usuario)

        filas = db.session.scalars(
            sa.select(RegistroDeCambio)
            .where(
                RegistroDeCambio.entidad == Entidad.PACIENTE,
                RegistroDeCambio.entidad_id == paciente.id,
                RegistroDeCambio.campo == CAMPO_DEL_REGISTRO,
            )
            .order_by(RegistroDeCambio.id)
        ).all()
        assert [fila.valor_nuevo for fila in filas] == [
            "Médica Uno (matrícula MP-111)",
            "Médica Otro (matrícula MP-222)",
        ]
        assert all(fila.valor_anterior is None for fila in filas)
        assert all(fila.usuario_id == paciente.usuario_id for fila in filas)
        assert all(fila.detalle == "Acceso a la historia clínica" for fila in filas)


def test_se_le_avisa_a_cada_medico(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        paciente = crear_paciente()
        uno = crear_medico_tratante()
        otro = crear_medico_tratante()

        dar_acceso(paciente, [uno.usuario_id, otro.usuario_id], paciente.usuario)

        avisos = db.session.scalars(sa.select(Aviso).order_by(Aviso.id)).all()
        assert [aviso.usuario_id for aviso in avisos] == [uno.usuario_id, otro.usuario_id]
        assert all(aviso.link == link_de_la_historia(paciente) for aviso in avisos)
        assert all(paciente.usuario.nombre_completo in aviso.mensaje for aviso in avisos)
        assert link_de_la_historia(paciente) == f"/historias-clinicas/{paciente.id}"


# --- E48.1 a E48.3: quién la ve y a quién se le puede dar acceso ---


def test_medicos_habilitados_muestra_primero_al_tratante(
    app, crear_paciente, crear_medico_tratante, crear_acceso_historia_clinica
):
    with app.app_context():
        paciente = crear_paciente()
        con_acceso = crear_medico_tratante(apellido="Acceso")
        crear_acceso_historia_clinica(paciente, con_acceso)

        habilitados = medicos_habilitados(paciente)

        assert [(m.usuario.id, m.es_tratante) for m in habilitados] == [
            (paciente.medico_tratante_id, True),
            (con_acceso.usuario_id, False),
        ]
        assert habilitados[0].desde is None
        assert habilitados[1].desde is not None
        assert habilitados[1].matricula == con_acceso.matricula


def test_medicos_disponibles_saca_al_tratante_los_que_tienen_acceso_y_los_inactivos(
    app, crear_paciente, crear_medico_tratante, crear_acceso_historia_clinica, usuario_rapido
):
    with app.app_context():
        paciente = crear_paciente()
        con_acceso = crear_medico_tratante(apellido="Con acceso")
        crear_acceso_historia_clinica(paciente, con_acceso)
        crear_medico_tratante(apellido="Inactivo", activo=False)
        crear_perfil_medico(usuario_rapido(roles.GERENTE_MEDICO), "MP-GER-0002")
        disponible_b = crear_medico_tratante(apellido="Bravo")
        disponible_a = crear_medico_tratante(apellido="alfa")

        disponibles = medicos_disponibles(paciente)

        assert [m.usuario_id for m in disponibles] == [
            disponible_a.usuario_id,
            disponible_b.usuario_id,
        ]


@pytest.mark.parametrize(
    ("busqueda", "esperados"),
    [
        ("gonz", ["González"]),
        ("ana gon", ["González"]),
        ("gonzález ana", ["González"]),
        ("mp-777", ["Ruiz"]),
        ("%", []),
        ("", ["González", "Ruiz"]),
    ],
)
def test_medicos_disponibles_busca_por_nombre_apellido_o_matricula(
    app, crear_paciente, crear_medico_tratante, busqueda, esperados
):
    with app.app_context():
        paciente = crear_paciente()
        crear_medico_tratante(nombre="Ana", apellido="González", matricula="MP-555")
        crear_medico_tratante(nombre="Luis", apellido="Ruiz", matricula="MP-777")

        disponibles = medicos_disponibles(paciente, busqueda)

        assert [m.usuario.apellido for m in disponibles] == esperados


def test_medicos_disponibles_respeta_el_limite(app, crear_paciente, crear_medico_tratante):
    with app.app_context():
        paciente = crear_paciente()
        for _ in range(3):
            crear_medico_tratante()

        assert len(medicos_disponibles(paciente, limite=2)) == 2


# --- G29: puede_ver ---


def test_puede_ver_el_tratante_y_los_medicos_con_acceso(
    app, crear_paciente, crear_medico_tratante, crear_acceso_historia_clinica
):
    with app.app_context():
        paciente = crear_paciente()
        con_acceso = crear_medico_tratante()
        sin_acceso = crear_medico_tratante()
        crear_acceso_historia_clinica(paciente, con_acceso)

        assert puede_ver(paciente.medico_tratante.usuario, paciente)
        assert puede_ver(con_acceso.usuario, paciente)
        assert not puede_ver(sin_acceso.usuario, paciente)
        assert not puede_ver(paciente.usuario, paciente)


def test_un_medico_con_acceso_desactivado_no_la_ve(
    app, crear_paciente, crear_medico_tratante, crear_acceso_historia_clinica
):
    with app.app_context():
        paciente = crear_paciente()
        medico = crear_medico_tratante()
        crear_acceso_historia_clinica(paciente, medico)
        medico.usuario.activo = False

        assert not puede_ver(medico.usuario, paciente)


# --- Pantalla «Mi historia clínica» ---


@pytest.fixture
def paciente_logueado(app, crear_paciente, autenticar_como):
    """Un paciente con su médico tratante, logueado. Devuelve el id de su ficha."""
    with app.app_context():
        paciente = crear_paciente()
        paciente.medico_tratante.usuario.apellido = "Tratante"
        db.session.commit()
        paciente_id = paciente.id
        email = paciente.usuario.email
    autenticar_como(email)
    return paciente_id


def test_el_paciente_ve_quienes_pueden_ver_su_historia_clinica(
    app, client, paciente_logueado, crear_medico_tratante
):
    with app.app_context():
        crear_medico_tratante(apellido="Disponible", matricula="MP-900")
        db.session.commit()

    pagina = client.get("/historia-clinica")

    assert pagina.status_code == 200
    html = pagina.get_data(as_text=True)
    assert "Mi historia clínica" in html
    assert "Tu médico tratante" in html
    assert "Nombre Tratante" in html
    assert "Médica Disponible" in html
    assert "MP-900" in html
    assert 'href="/historia-clinica"' in html  # la entrada del menú


def test_el_paciente_da_acceso_desde_la_pantalla(
    app, client, paciente_logueado, crear_medico_tratante
):
    with app.app_context():
        uno = crear_medico_tratante(apellido="Uno").usuario_id
        otro = crear_medico_tratante(apellido="Otro").usuario_id
        db.session.commit()

    respuesta = client.post(
        "/historia-clinica/accesos",
        data={"medico_id": [str(uno), str(otro)], "confirmar": "1"},
        follow_redirects=True,
    )

    html = respuesta.get_data(as_text=True)
    assert "ya pueden ver tu historia clínica" in html
    assert "Con acceso desde el" in html
    assert "No hay otros médicos tratantes para darles acceso" in html
    with app.app_context():
        assert sorted(_accesos(paciente_logueado)) == sorted([uno, otro])


def test_sin_confirmar_no_se_da_acceso(app, client, paciente_logueado, crear_medico_tratante):
    with app.app_context():
        medico_id = crear_medico_tratante().usuario_id
        db.session.commit()

    respuesta = client.post(
        "/historia-clinica/accesos", data={"medico_id": str(medico_id)}, follow_redirects=True
    )

    assert "Confirmá que entendés que el acceso no se puede quitar" in respuesta.get_data(
        as_text=True
    )
    with app.app_context():
        assert _accesos(paciente_logueado) == []


def test_un_acceso_que_no_se_puede_dar_lo_explica(app, client, paciente_logueado):
    with app.app_context():
        tratante_id = db.session.get(Paciente, paciente_logueado).medico_tratante_id

    respuesta = client.post(
        "/historia-clinica/accesos",
        data={"medico_id": str(tratante_id), "confirmar": "1"},
        follow_redirects=True,
    )

    assert "es tu médico tratante" in respuesta.get_data(as_text=True)


def test_buscar_un_medico_en_la_pantalla(app, client, paciente_logueado, crear_medico_tratante):
    with app.app_context():
        crear_medico_tratante(apellido="González")
        crear_medico_tratante(apellido="Ruiz")
        db.session.commit()

    html = client.get("/historia-clinica?q=gonz").get_data(as_text=True)
    assert "Médica González" in html
    assert "Médica Ruiz" not in html

    html = client.get("/historia-clinica?q=zzz").get_data(as_text=True)
    assert "que coincidan con «zzz»" in html


def test_un_medico_id_que_no_es_un_numero_da_400(client, paciente_logueado):
    respuesta = client.post(
        "/historia-clinica/accesos", data={"medico_id": "uno", "confirmar": "1"}
    )

    assert respuesta.status_code == 400


def test_un_paciente_sin_ficha_recibe_404(client, login_como):
    login_como(roles.PACIENTE)

    assert client.get("/historia-clinica").status_code == 404


@pytest.mark.parametrize("rol", [roles.MEDICO_TRATANTE, roles.ADMINISTRATIVO])
def test_otros_roles_reciben_403(client, login_como, rol):
    login_como(rol)

    assert client.get("/historia-clinica").status_code == 403
    assert client.post("/historia-clinica/accesos", data={"confirmar": "1"}).status_code == 403
