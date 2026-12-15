"""E42 Modificar datos del paciente y de sus familiares.

Cada cambio de un dato y cada alta o baja de un familiar queda en el registro de cambios (E43),
el familiograma se vuelve a pedir y, si la API cae, el reintento sigue disponible.
"""

from dataclasses import asdict
from datetime import date, timedelta

import pytest
import sqlalchemy as sa

from src.core.auditoria import Accion, Entidad, RegistroDeCambio
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio
from src.core.pacientes import DatosDePaciente, Familiar, Paciente
from src.core.usuarios import Usuario, buscar_por_email, roles
from src.integraciones import familiograma
from src.integraciones.base import ErrorDeIntegracion


@pytest.fixture
def paciente_propio(app, crear_paciente, tmp_path):
    """Un paciente con su médico tratante. El almacenamiento del familiograma va a tmp_path."""
    app.config["STORAGE_CARPETA_MOCK"] = str(tmp_path)
    with app.app_context():
        paciente = crear_paciente(date(1990, 5, 17))
        paciente.usuario.telefono = "+54 9 221 555-0000"
        db.session.commit()
        return {
            "id": paciente.id,
            "medico": paciente.medico_tratante.usuario.email,
            "medico_id": paciente.medico_tratante_id,
            "usuario_id": paciente.usuario_id,
            "dni": paciente.dni,
            "email": paciente.usuario.email,
        }


@pytest.fixture
def medico_del_paciente(autenticar_como, paciente_propio):
    """El cliente con la sesión del médico tratante del paciente."""
    return autenticar_como(paciente_propio["medico"])


def _formulario(app, paciente_id, **cambios):
    with app.app_context():
        datos = asdict(DatosDePaciente.de(db.session.get(Paciente, paciente_id)))
    datos.update(cambios)
    return datos


def _registros(app, paciente_id, accion=None):
    with app.app_context():
        consulta = sa.select(RegistroDeCambio).where(
            RegistroDeCambio.entidad == Entidad.PACIENTE,
            RegistroDeCambio.entidad_id == paciente_id,
        )
        if accion is not None:
            consulta = consulta.where(RegistroDeCambio.accion == accion)
        filas = db.session.scalars(consulta.order_by(RegistroDeCambio.id)).all()
        return [
            (fila.campo, fila.valor_anterior, fila.valor_nuevo, fila.usuario_id, fila.accion)
            for fila in filas
        ]


def _familiar(nombre="Eva Prueba", dni="", **extra):
    datos = {
        "familiares_parentesco": ["madre"],
        "familiares_nombre": [nombre],
        "familiares_dni": [dni],
    }
    datos.update(extra)
    return datos


def _agregar(cliente, paciente_id, **datos):
    return cliente.post(f"/pacientes/{paciente_id}/familiares", data=_familiar(**datos))


# --- E42.1 y E42.2: cambiar los datos ---


@pytest.mark.parametrize(
    "campo, nuevo",
    [
        ("dni", "87654321"),
        ("nombre", "Lucía"),
        ("apellido", "Gómez"),
        ("fecha_nacimiento", "1991-06-18"),
        ("telefono", "+54 9 11 4444-5555"),
        ("email", "nuevo.mail@exoma.test"),
    ],
)
def test_cada_campo_editable_cambia_y_deja_su_registro(
    app, medico_del_paciente, paciente_propio, campo, nuevo
):
    datos = _formulario(app, paciente_propio["id"])
    anterior = datos[campo]

    respuesta = medico_del_paciente.post(
        f"/pacientes/{paciente_propio['id']}/editar", data={**datos, campo: nuevo}
    )

    assert respuesta.status_code == 302
    assert respuesta.location == f"/pacientes/{paciente_propio['id']}"
    assert _registros(app, paciente_propio["id"]) == [
        (campo, anterior, nuevo, paciente_propio["medico_id"], Accion.MODIFICACION)
    ]
    with app.app_context():
        assert (
            asdict(DatosDePaciente.de(db.session.get(Paciente, paciente_propio["id"])))[campo]
            == nuevo
        )


def test_el_formulario_de_edicion_muestra_los_datos_actuales(
    app, medico_del_paciente, paciente_propio
):
    pagina = medico_del_paciente.get(f"/pacientes/{paciente_propio['id']}/editar")

    assert pagina.status_code == 200
    assert paciente_propio["dni"] in pagina.text
    assert "1990-05-17" in pagina.text
    assert "Guardar cambios" in pagina.text


@pytest.mark.parametrize(
    "campo, valor",
    [
        ("fecha_nacimiento", (date.today() + timedelta(days=1)).isoformat()),
        ("fecha_nacimiento", "no es una fecha"),
        ("dni", "123"),
        ("nombre", ""),
        ("apellido", ""),
        ("telefono", "abc"),
        ("email", "no-es-un-mail"),
    ],
)
def test_un_dato_invalido_da_error_y_no_deja_registro(
    app, medico_del_paciente, paciente_propio, campo, valor
):
    respuesta = medico_del_paciente.post(
        f"/pacientes/{paciente_propio['id']}/editar",
        data=_formulario(app, paciente_propio["id"], **{campo: valor}),
    )

    assert respuesta.status_code == 400
    assert _registros(app, paciente_propio["id"]) == []


def test_dni_o_mail_repetido_da_error_y_no_deja_registro(
    app, medico_del_paciente, paciente_propio, crear_paciente
):
    with app.app_context():
        otro = crear_paciente()
        db.session.commit()
        dni_ajeno, mail_ajeno = otro.dni, otro.usuario.email
    url = f"/pacientes/{paciente_propio['id']}/editar"

    por_dni = medico_del_paciente.post(
        url, data=_formulario(app, paciente_propio["id"], dni=dni_ajeno)
    )
    por_mail = medico_del_paciente.post(
        url, data=_formulario(app, paciente_propio["id"], email=mail_ajeno.upper())
    )

    assert por_dni.status_code == por_mail.status_code == 400
    assert "Ya hay un paciente con ese DNI." in por_dni.text
    assert "Ya hay un usuario con ese mail." in por_mail.text
    assert _registros(app, paciente_propio["id"]) == []
    with app.app_context():
        paciente = db.session.get(Paciente, paciente_propio["id"])
        assert paciente.dni == paciente_propio["dni"]
        assert paciente.usuario.email == paciente_propio["email"]


def test_al_cambiar_el_mail_cambia_el_de_ingreso_del_usuario(
    app, medico_del_paciente, paciente_propio
):
    medico_del_paciente.post(
        f"/pacientes/{paciente_propio['id']}/editar",
        data=_formulario(app, paciente_propio["id"], email="nuevo.mail@exoma.test"),
    )

    with app.app_context():
        assert buscar_por_email(paciente_propio["email"]) is None
        usuario = buscar_por_email("nuevo.mail@exoma.test")
        assert usuario.id == paciente_propio["usuario_id"]
        assert usuario.rol_codigo == roles.PACIENTE


def test_guardar_sin_cambios_no_registra_nada(app, medico_del_paciente, paciente_propio):
    url = f"/pacientes/{paciente_propio['id']}/editar"

    respuesta = medico_del_paciente.post(url, data=_formulario(app, paciente_propio["id"]))

    assert respuesta.status_code == 302
    assert _registros(app, paciente_propio["id"]) == []
    assert "No había cambios para guardar." in medico_del_paciente.get(respuesta.location).text


def test_el_medico_ve_los_cambios_en_el_historial_del_paciente(
    app, medico_del_paciente, paciente_propio
):
    medico_del_paciente.post(
        f"/pacientes/{paciente_propio['id']}/editar",
        data=_formulario(app, paciente_propio["id"], fecha_nacimiento="1991-06-18"),
    )

    detalle = medico_del_paciente.get(f"/pacientes/{paciente_propio['id']}")
    historial = medico_del_paciente.get(f"/auditoria/paciente/{paciente_propio['id']}")

    assert "Editar datos" in detalle.text
    assert "Historial de cambios" in detalle.text
    assert historial.status_code == 200
    assert "1990-05-17" in historial.text
    assert "1991-06-18" in historial.text


def test_corregir_la_fecha_de_nacimiento_no_cambia_pompe_urgente_ni_el_estado(
    app, client, autenticar_como, crear_estudio
):
    with app.app_context():
        urgente = crear_estudio(EstadoEstudio.CREADO, fecha_nacimiento=date(1990, 1, 1))
        urgente.pompe_urgente = True
        comun = crear_estudio(EstadoEstudio.CREADO, fecha_nacimiento=date(1990, 1, 1))
        for estudio in (urgente, comun):
            estudio.paciente.usuario.telefono = "+54 9 221 555-0000"
        db.session.commit()
        casos = [(urgente.paciente_id, urgente.id, urgente.paciente.medico_tratante.usuario.email)]
        casos.append((comun.paciente_id, comun.id, comun.paciente.medico_tratante.usuario.email))

    for paciente_id, estudio_id, medico in casos:
        cliente = autenticar_como(medico)
        nacimiento = date.today().isoformat()  # hoy: un recién nacido

        respuesta = cliente.post(
            f"/pacientes/{paciente_id}/editar",
            data=_formulario(app, paciente_id, fecha_nacimiento=nacimiento),
        )

        assert respuesta.status_code == 302
    with app.app_context():
        assert db.session.get(Estudio, casos[0][1]).pompe_urgente is True
        assert db.session.get(Estudio, casos[1][1]).pompe_urgente is False
        for _, estudio_id, _ in casos:
            assert db.session.get(Estudio, estudio_id).estado == EstadoEstudio.CREADO


# --- E42.3 y E42.4: familiares ---


def test_agregar_un_familiar_con_el_dni_de_un_paciente_lo_vincula(
    app, medico_del_paciente, paciente_propio, crear_paciente
):
    with app.app_context():
        existente = crear_paciente()
        db.session.commit()
        existente_id, dni = existente.id, existente.dni

    respuesta = _agregar(medico_del_paciente, paciente_propio["id"], nombre="Pedro", dni=dni)

    assert respuesta.status_code == 302
    with app.app_context():
        (familiar,) = db.session.scalars(
            sa.select(Familiar).where(Familiar.paciente_id == paciente_propio["id"])
        ).all()
        assert familiar.nombre == "Pedro"
        assert familiar.paciente_vinculado_id == existente_id
        assert familiar.vinculado_en is not None
        prefijo = f"familiar[{familiar.id}]"
    altas = {
        campo: nuevo
        for campo, _, nuevo, _, _ in _registros(app, paciente_propio["id"], Accion.ALTA)
    }
    assert altas[f"{prefijo}.nombre"] == "Pedro"
    assert altas[f"{prefijo}.paciente_vinculado_id"] == str(existente_id)


def test_agregar_un_familiar_con_sintomas_y_diagnostico(
    app, medico_del_paciente, paciente_propio, crear_patologia
):
    with app.app_context():
        patologia = crear_patologia(
            nombre="Pompe de prueba", secundarios=(("S-SEC-1", "Síntoma secundario uno"),)
        )
        patologia_id = patologia.id

    respuesta = _agregar(
        medico_del_paciente,
        paciente_propio["id"],
        familiares_sintomas_0=["S-SEC-1|Síntoma secundario uno"],
        familiares_patologias_0=[str(patologia_id)],
    )

    assert respuesta.status_code == 302
    with app.app_context():
        (familiar,) = db.session.scalars(
            sa.select(Familiar).where(Familiar.paciente_id == paciente_propio["id"])
        ).all()
        assert [fila.termino_codigo for fila in familiar.sintomas] == ["S-SEC-1"]
        assert [fila.patologia_id for fila in familiar.patologias] == [patologia_id]


@pytest.mark.parametrize(
    "datos",
    [
        pytest.param(_familiar(nombre=""), id="sin nombre"),
        pytest.param({**_familiar(), "familiares_parentesco": ["amigo"]}, id="parentesco inválido"),
        pytest.param(_familiar(dni="12"), id="dni inválido"),
        pytest.param({}, id="sin datos"),
    ],
)
def test_un_familiar_invalido_no_se_agrega_ni_deja_registro(
    app, medico_del_paciente, paciente_propio, datos
):
    respuesta = medico_del_paciente.post(
        f"/pacientes/{paciente_propio['id']}/familiares", data=datos
    )

    assert respuesta.status_code == 400
    assert 'id="errores-familiar"' in respuesta.text
    assert _registros(app, paciente_propio["id"]) == []
    with app.app_context():
        assert db.session.get(Paciente, paciente_propio["id"]).familiares == []


def test_quitar_un_familiar_deja_la_baja_registrada(app, medico_del_paciente, paciente_propio):
    _agregar(medico_del_paciente, paciente_propio["id"], nombre="Eva Prueba")
    with app.app_context():
        familiar_id = db.session.scalar(
            sa.select(Familiar.id).where(Familiar.paciente_id == paciente_propio["id"])
        )

    respuesta = medico_del_paciente.post(
        f"/pacientes/{paciente_propio['id']}/familiares/{familiar_id}/quitar"
    )

    assert respuesta.status_code == 302
    with app.app_context():
        assert db.session.get(Familiar, familiar_id) is None
    bajas = _registros(app, paciente_propio["id"], Accion.BAJA)
    assert (
        f"familiar[{familiar_id}].nombre",
        "Eva Prueba",
        None,
        paciente_propio["medico_id"],
        Accion.BAJA,
    ) in bajas


def test_no_se_quita_un_familiar_de_otro_paciente(
    app, medico_del_paciente, paciente_propio, crear_paciente, crear_familiar
):
    with app.app_context():
        ajeno = crear_familiar(crear_paciente())
        db.session.commit()
        ajeno_id = ajeno.id

    respuesta = medico_del_paciente.post(
        f"/pacientes/{paciente_propio['id']}/familiares/{ajeno_id}/quitar"
    )

    assert respuesta.status_code == 404
    with app.app_context():
        assert db.session.get(Familiar, ajeno_id) is not None


def test_el_familiograma_se_vuelve_a_pedir_con_los_familiares_actuales(
    app, medico_del_paciente, paciente_propio, monkeypatch
):
    pedidos = []
    generar = familiograma.generar

    def espiar(personas, **opciones):
        # La primera persona es el paciente (parentesco 0): solo se miran los familiares.
        pedidos.append(sorted(p["nombre"] for p in personas if p["parentesco"] != 0))
        return generar(personas, **opciones)

    monkeypatch.setattr(familiograma, "generar", espiar)

    _agregar(medico_del_paciente, paciente_propio["id"], nombre="Eva")
    _agregar(medico_del_paciente, paciente_propio["id"], nombre="Juan")
    with app.app_context():
        eva_id = db.session.scalar(sa.select(Familiar.id).where(Familiar.nombre == "Eva"))
    medico_del_paciente.post(f"/pacientes/{paciente_propio['id']}/familiares/{eva_id}/quitar")

    assert pedidos == [["Eva"], ["Eva", "Juan"], ["Juan"]]
    with app.app_context():
        paciente = db.session.get(Paciente, paciente_propio["id"])
        assert paciente.familiograma_path == f"pacientes/{paciente.id}/familiograma.svg"


def test_si_la_api_cae_el_familiar_queda_guardado_y_el_reintento_sigue_disponible(
    app, medico_del_paciente, paciente_propio, monkeypatch
):
    _agregar(medico_del_paciente, paciente_propio["id"], nombre="Eva")  # ya hay un PDF
    generar = familiograma.generar

    def caida(familiares, **opciones):
        raise ErrorDeIntegracion("Familiograma", "La API no respondió.")

    monkeypatch.setattr(familiograma, "generar", caida)

    respuesta = _agregar(medico_del_paciente, paciente_propio["id"], nombre="Juan")

    assert respuesta.status_code == 302
    with app.app_context():
        paciente = db.session.get(Paciente, paciente_propio["id"])
        assert {familiar.nombre for familiar in paciente.familiares} == {"Eva", "Juan"}
        assert paciente.familiograma_path is None  # el PDF viejo ya no sirve
    pagina = medico_del_paciente.get(respuesta.location)
    assert "El familiograma quedó pendiente" in pagina.text
    assert "Reintentar familiograma" in pagina.text

    monkeypatch.setattr(familiograma, "generar", generar)
    reintento = medico_del_paciente.post(f"/pacientes/{paciente_propio['id']}/familiograma")
    assert reintento.status_code == 302
    with app.app_context():
        assert db.session.get(Paciente, paciente_propio["id"]).familiograma_path is not None


def test_cambiar_el_dni_vincula_los_familiares_que_lo_tenian_cargado(
    app, medico_del_paciente, paciente_propio, crear_paciente, crear_familiar
):
    with app.app_context():
        otro = crear_paciente()
        familiar_ajeno = crear_familiar(otro, dni="33333333")
        db.session.commit()
        otro_id, familiar_id = otro.id, familiar_ajeno.id
        assert familiar_ajeno.paciente_vinculado_id is None

    respuesta = medico_del_paciente.post(
        f"/pacientes/{paciente_propio['id']}/editar",
        data=_formulario(app, paciente_propio["id"], dni="33333333"),
    )

    assert respuesta.status_code == 302
    with app.app_context():
        assert db.session.get(Familiar, familiar_id).paciente_vinculado_id == paciente_propio["id"]
    assert _registros(app, paciente_propio["id"]) == [
        (
            "dni",
            paciente_propio["dni"],
            "33333333",
            paciente_propio["medico_id"],
            Accion.MODIFICACION,
        )
    ]
    vinculos = [campo for campo, *_ in _registros(app, otro_id, Accion.MODIFICACION)]
    assert f"familiar[{familiar_id}].paciente_vinculado_id" in vinculos


# --- permisos ---


RUTAS = [
    pytest.param("GET", "editar", id="abrir la edición"),
    pytest.param("POST", "editar", id="guardar los datos"),
    pytest.param("POST", "familiares", id="agregar un familiar"),
    pytest.param("POST", "familiares/1/quitar", id="quitar un familiar"),
]


@pytest.mark.parametrize("metodo, ruta", RUTAS)
def test_un_medico_ajeno_recibe_404(login_como, paciente_propio, metodo, ruta):
    cliente = login_como(roles.MEDICO_TRATANTE)

    respuesta = cliente.open(
        f"/pacientes/{paciente_propio['id']}/{ruta}", method=metodo, data=_familiar()
    )

    assert respuesta.status_code == 404


@pytest.mark.parametrize("rol", [roles.PACIENTE, roles.ADMINISTRATIVO])
@pytest.mark.parametrize("metodo, ruta", RUTAS)
def test_paciente_y_administrativo_reciben_403(login_como, paciente_propio, rol, metodo, ruta):
    cliente = login_como(rol)

    respuesta = cliente.open(
        f"/pacientes/{paciente_propio['id']}/{ruta}", method=metodo, data=_familiar()
    )

    assert respuesta.status_code == 403


def test_un_medico_ajeno_no_deja_registros_ni_cambios(app, login_como, paciente_propio):
    cliente = login_como(roles.MEDICO_TRATANTE)

    cliente.post(
        f"/pacientes/{paciente_propio['id']}/editar",
        data=_formulario(app, paciente_propio["id"], nombre="Intruso"),
    )

    assert _registros(app, paciente_propio["id"]) == []
    with app.app_context():
        assert db.session.get(Usuario, paciente_propio["usuario_id"]).nombre == "Nombre"
