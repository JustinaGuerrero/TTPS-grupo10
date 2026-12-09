"""E29 Solicitar autorización ministerial: el CCB, el pedido al Ministerio de Salud, el reintento
cuando falla (G8) y las descargas del administrativo.

El Ministerio se simula dentro del sistema (src/integraciones/ministerio.py) y el Storage guarda
en una carpeta temporal.
"""

from datetime import date
from io import BytesIO

import pytest
import sqlalchemy as sa
from openpyxl import Workbook, load_workbook

from src.core.auditoria import Entidad, RegistroDeCambio
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio
from src.core.muestras import Muestra
from src.core.notificaciones import Aviso
from src.core.pacientes import Paciente
from src.core.sample_sets import (
    COLUMNAS_DEL_CCB,
    ErrorDeSampleSet,
    EstadoSampleSet,
    SampleSet,
    generar_ccb,
    solicitar_autorizacion,
)
from src.core.usuarios import buscar_por_email, roles
from src.integraciones import ministerio, storage
from src.integraciones.base import ErrorDeIntegracion


@pytest.fixture(autouse=True)
def storage_en_tmp(app, tmp_path):
    app.config["STORAGE_CARPETA_MOCK"] = str(tmp_path)


@pytest.fixture
def sample_set_cerrado(crear_estudio, crear_muestra, crear_sample_set):
    """Fábrica: un sample set Cerrado con `cantidad` estudios en Pendiente de autorización
    ministerial. Hace commit y devuelve el id."""

    def _crear(cantidad: int = 2) -> int:
        muestras = []
        for _ in range(cantidad):
            estudio = crear_estudio(
                estado=EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL,
                fecha_nacimiento=date(1994, 3, 8),
            )
            muestras.append(crear_muestra(estudio))
        sample_set = crear_sample_set(muestras, estado=EstadoSampleSet.CERRADO)
        db.session.commit()
        return sample_set.id

    return _crear


@pytest.fixture
def administrativo(crear_usuario):
    return crear_usuario(roles.ADMINISTRATIVO)


def _caido(*_, **__):
    raise ErrorDeIntegracion("Ministerio", "El Ministerio no responde.")


def _estados(sample_set: SampleSet) -> set[EstadoEstudio]:
    consulta = (
        sa.select(Estudio.estado)
        .join(Muestra, Muestra.estudio_id == Estudio.id)
        .where(Muestra.sample_set_id == sample_set.id)
    )
    return set(db.session.scalars(consulta))


def _avisos(email: str) -> list[str]:
    usuario = buscar_por_email(email)
    consulta = sa.select(Aviso.asunto).where(Aviso.usuario_id == usuario.id).order_by(Aviso.id)
    return list(db.session.scalars(consulta))


# --- E29.1: el CCB ---


def test_el_ccb_tiene_una_fila_por_estudio_con_las_columnas_pedidas(app, sample_set_cerrado):
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_cerrado(3))

        hoja = load_workbook(BytesIO(generar_ccb(sample_set))).active

        filas = list(hoja.iter_rows(values_only=True))
        assert filas[0] == COLUMNAS_DEL_CCB
        assert len(filas) == 4
        codigos = {fila[0] for fila in filas[1:]}
        esperados = set(
            db.session.scalars(
                sa.select(Estudio.codigo)
                .join(Muestra, Muestra.estudio_id == Estudio.id)
                .where(Muestra.sample_set_id == sample_set.id)
            )
        )
        assert codigos == esperados
        primera = filas[1]
        paciente = db.session.scalars(
            sa.select(Paciente).join(Estudio).where(Estudio.codigo == primera[0])
        ).one()
        assert primera[1] == paciente.dni
        assert primera[2] == paciente.usuario.nombre
        assert primera[3] == paciente.usuario.apellido
        assert primera[4].date() == date(1994, 3, 8)


# --- E29.2 a E29.6: autorización correcta ---


def test_con_la_autorizacion_el_sample_set_queda_pendiente_de_retiro(
    app, sample_set_cerrado, administrativo
):
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_cerrado(2))

        resultado = solicitar_autorizacion(sample_set)
        db.session.commit()

        assert resultado.autorizado
        assert resultado.numero == ministerio.numero_de_autorizacion(sample_set.id)
        assert sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO
        assert sample_set.autorizado_en is not None
        assert storage.bajar(sample_set.autorizacion_path).startswith(b"%PDF")
        assert storage.bajar(sample_set.ccb_path).startswith(b"PK")
        assert _estados(sample_set) == {EstadoEstudio.PENDIENTE_ENVIO}


def test_la_autorizacion_avisa_a_los_administrativos(app, sample_set_cerrado, administrativo):
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_cerrado())

        solicitar_autorizacion(sample_set)

        assert _avisos(administrativo) == [
            f"Sample set n.° {sample_set.id} listo para programar el retiro"
        ]


def test_la_autorizacion_queda_en_el_historial_del_sample_set(app, sample_set_cerrado):
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_cerrado())

        solicitar_autorizacion(sample_set)

        filas = db.session.scalars(
            sa.select(RegistroDeCambio).where(
                RegistroDeCambio.entidad == Entidad.SAMPLE_SET,
                RegistroDeCambio.entidad_id == sample_set.id,
                RegistroDeCambio.campo == "estado",
            )
        ).all()
        assert [(f.valor_anterior, f.valor_nuevo) for f in filas] == [
            ("Cerrado", "Pendiente de retiro")
        ]
        assert ministerio.numero_de_autorizacion(sample_set.id) in filas[0].detalle


# --- G8: el Ministerio falla y se reintenta ---


def test_si_el_ministerio_falla_queda_cerrado_y_avisa(
    app, sample_set_cerrado, administrativo, monkeypatch
):
    monkeypatch.setattr(ministerio, "autorizar", _caido)
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_cerrado())

        resultado = solicitar_autorizacion(sample_set)
        db.session.commit()

        assert not resultado.autorizado
        assert resultado.error == "El Ministerio no responde."
        assert sample_set.estado == EstadoSampleSet.CERRADO
        assert sample_set.autorizacion_path is None
        assert _estados(sample_set) == {EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL}
        assert _avisos(administrativo) == [
            f"Falta la autorización del sample set n.° {sample_set.id}"
        ]


def test_el_reintento_despues_de_una_falla_funciona(app, sample_set_cerrado, monkeypatch):
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_cerrado())
        with monkeypatch.context() as parche:
            parche.setattr(ministerio, "autorizar", _caido)
            assert not solicitar_autorizacion(sample_set).autorizado
        db.session.commit()

        resultado = solicitar_autorizacion(sample_set)

        assert resultado.autorizado
        assert sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO


def test_solo_se_pide_para_un_sample_set_cerrado(app, crear_sample_set):
    with app.app_context():
        en_armado = crear_sample_set()

        with pytest.raises(ErrorDeSampleSet, match="con el sample set Cerrado"):
            solicitar_autorizacion(en_armado)


def test_un_sample_set_ya_autorizado_no_se_vuelve_a_pedir(app, sample_set_cerrado):
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_cerrado())
        solicitar_autorizacion(sample_set)

        with pytest.raises(ErrorDeSampleSet, match="Pendiente de retiro"):
            solicitar_autorizacion(sample_set)


# --- Simulación del Ministerio ---


def _ccb(pacientes: int) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.append(COLUMNAS_DEL_CCB)
    for numero in range(pacientes):
        hoja.append([f"EST-{numero}", f"3000000{numero}", "Ana", "Pérez", date(1994, 3, 8)])
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()


def _pdf_roto(*_, **__):
    raise RuntimeError("no se pudo armar el PDF")


def test_el_numero_lleva_el_año_y_el_sample_set_con_seis_digitos():
    assert ministerio.numero_de_autorizacion(12) == f"AUT-{date.today().year}-000012"


def test_la_simulacion_devuelve_el_numero_y_el_pdf():
    autorizacion = ministerio.autorizar(_ccb(2), 7, 2)

    assert autorizacion.numero == ministerio.numero_de_autorizacion(7)
    assert autorizacion.pdf.startswith(b"%PDF")


def test_un_reintento_del_mismo_sample_set_da_el_mismo_numero():
    primera = ministerio.autorizar(_ccb(1), 7, 1)
    segunda = ministerio.autorizar(_ccb(1), 7, 1)

    assert primera.numero == segunda.numero


def test_sin_ccb_es_un_error_de_programacion():
    with pytest.raises(ValueError, match="Falta el CCB"):
        ministerio.autorizar(b"", 7, 1)


@pytest.mark.parametrize(
    ("ccb", "cantidad"),
    [(b"esto no es un excel", 1), (_ccb(0), 0), (_ccb(2), 3)],
    ids=["no es un excel", "sin pacientes", "cantidad distinta"],
)
def test_si_la_simulacion_no_puede_con_el_ccb_es_un_error_de_integracion(ccb, cantidad):
    with pytest.raises(ErrorDeIntegracion, match="No se pudo generar la autorización") as error:
        ministerio.autorizar(ccb, 7, cantidad)

    assert error.value.api == "Ministerio"


def test_si_falla_el_armado_del_pdf_es_un_error_de_integracion(monkeypatch):
    monkeypatch.setattr(ministerio, "_pdf_de_autorizacion", _pdf_roto)

    with pytest.raises(ErrorDeIntegracion, match="No se pudo generar la autorización"):
        ministerio.autorizar(_ccb(1), 7, 1)


def test_si_falla_la_simulacion_el_sample_set_sigue_cerrado_y_el_reintento_funciona(
    app, sample_set_cerrado, administrativo, monkeypatch
):
    with app.app_context():
        sample_set = db.session.get(SampleSet, sample_set_cerrado())
        with monkeypatch.context() as parche:
            parche.setattr(ministerio, "_pdf_de_autorizacion", _pdf_roto)
            resultado = solicitar_autorizacion(sample_set)
        db.session.commit()

        assert not resultado.autorizado
        assert sample_set.estado == EstadoSampleSet.CERRADO
        assert _estados(sample_set) == {EstadoEstudio.PENDIENTE_AUTORIZACION_MINISTERIAL}
        assert _avisos(administrativo) == [
            f"Falta la autorización del sample set n.° {sample_set.id}"
        ]

        assert solicitar_autorizacion(sample_set).autorizado
        assert sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO


# --- Pantalla del administrativo ---


def test_el_administrativo_pide_la_autorizacion_y_descarga_los_archivos(
    app, client, sample_set_cerrado, administrativo, autenticar_como
):
    with app.app_context():
        sample_set_id = sample_set_cerrado()
    autenticar_como(administrativo)
    detalle = client.get(f"/sample-sets/{sample_set_id}").get_data(as_text=True)
    assert "Pedir la autorización" in detalle

    respuesta = client.post(f"/sample-sets/{sample_set_id}/autorizacion", follow_redirects=True)

    texto = respuesta.get_data(as_text=True)
    assert ministerio.numero_de_autorizacion(sample_set_id) in texto
    assert "Descargar autorización (PDF)" in texto
    pdf = client.get(f"/sample-sets/{sample_set_id}/autorizacion.pdf")
    assert pdf.status_code == 200
    assert pdf.mimetype == "application/pdf"
    assert pdf.data.startswith(b"%PDF")
    ccb = client.get(f"/sample-sets/{sample_set_id}/ccb.xlsx")
    assert ccb.status_code == 200
    assert ccb.data.startswith(b"PK")


def test_con_el_ministerio_caido_la_pantalla_lo_avisa(
    app, client, sample_set_cerrado, administrativo, autenticar_como, monkeypatch
):
    monkeypatch.setattr(ministerio, "autorizar", _caido)
    with app.app_context():
        sample_set_id = sample_set_cerrado()
    autenticar_como(administrativo)

    respuesta = client.post(f"/sample-sets/{sample_set_id}/autorizacion", follow_redirects=True)

    texto = respuesta.get_data(as_text=True)
    assert "No se pudo pedir la autorización: El Ministerio no responde." in texto
    assert "Pedir la autorización" in texto
    with app.app_context():
        assert _avisos(administrativo)


def test_sin_autorizacion_no_hay_descargas(
    app, client, sample_set_cerrado, administrativo, autenticar_como
):
    with app.app_context():
        sample_set_id = sample_set_cerrado()
    autenticar_como(administrativo)

    assert client.get(f"/sample-sets/{sample_set_id}/ccb.xlsx").status_code == 404
    assert client.get(f"/sample-sets/{sample_set_id}/autorizacion.pdf").status_code == 404


@pytest.mark.parametrize(
    "rol", [roles.TRANSPORTISTA, roles.PACIENTE, roles.MEDICO_TRATANTE, roles.BIOINFORMATICO]
)
def test_los_otros_roles_no_descargan_ni_piden(app, client, sample_set_cerrado, login_como, rol):
    with app.app_context():
        sample_set_id = sample_set_cerrado()
    login_como(rol)

    assert client.get(f"/sample-sets/{sample_set_id}/ccb.xlsx").status_code == 403
    assert client.get(f"/sample-sets/{sample_set_id}/autorizacion.pdf").status_code == 403
    assert client.post(f"/sample-sets/{sample_set_id}/autorizacion").status_code == 403


# --- Demo ---


def test_flask_demo_en_pendiente_de_envio_deja_el_sample_set_autorizado(app):
    assert app.test_cli_runner().invoke(args=["seeds"]).exit_code == 0

    resultado = app.test_cli_runner().invoke(args=["demo", "pendiente_envio"])

    assert resultado.exit_code == 0, resultado.output
    with app.app_context():
        usuario = buscar_por_email("demo.1@exoma.test")
        muestra = db.session.scalars(
            sa.select(Muestra)
            .join(Muestra.estudio)
            .join(Estudio.paciente)
            .where(Paciente.usuario_id == usuario.id)
        ).one()
        assert muestra.estudio.estado == EstadoEstudio.PENDIENTE_ENVIO
        assert muestra.sample_set.estado == EstadoSampleSet.PENDIENTE_RETIRO
        assert storage.bajar(muestra.sample_set.autorizacion_path).startswith(b"%PDF")
