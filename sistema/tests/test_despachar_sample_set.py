"""E31 Despachar sample set: FedEx no llama al sistema (G11). El sistema consulta la URL de estado de
cada sample set en Retiro programado (la tarea estado_retiros_fedex o el administrativo con
«Consultar ahora») y, cuando el pedido figura retirado, pasa el sample set a Despachado y sus
estudios a En viaje a Corea.

Estos tests no salen a la red: usan el mock de FedEx, que responde "retirado" si ya pasó el día y
la hora que lleva la URL de estado (?para=...) y "programado" si no.
"""

from datetime import datetime

import pytest
import sqlalchemy as sa
from apscheduler.triggers.cron import CronTrigger

from src.core.auditoria import Entidad, RegistroDeCambio
from src.core.calendario import ZONA_HORARIA
from src.core.database import db
from src.core.estudios import EstadoEstudio, HistorialEstado
from src.core.muestras.modelos import Muestra
from src.core.sample_sets import EstadoSampleSet, SampleSet, consultar_retiro, consultar_retiros
from src.core.sample_sets import retiro as modulo_retiro
from src.core.usuarios import buscar_por_email, roles
from src.integraciones import fedex
from src.integraciones.base import ErrorDeIntegracion
from src.web import tareas

# Hoy, en estos tests, es miércoles 9/12/2026 a las 11:00.
AHORA = datetime(2026, 12, 9, 11, 0, tzinfo=ZONA_HORARIA)
FERIADO = datetime(2026, 12, 8, 11, 0, tzinfo=ZONA_HORARIA)  # Inmaculada Concepción, martes
SABADO = datetime(2026, 12, 12, 11, 0, tzinfo=ZONA_HORARIA)
YA_PASO = "2026-12-09T10:30"
TODAVIA_NO = "2026-12-10T10:00"


@pytest.fixture(autouse=True)
def hoy_es_miercoles_9_de_diciembre(monkeypatch):
    monkeypatch.setattr(modulo_retiro, "ahora", lambda: AHORA)


@pytest.fixture
def sample_set_programado(app, crear_estudio, crear_muestra, crear_sample_set):
    """Fábrica: un sample set en Retiro programado con dos estudios en Pendiente de envío y la URL
    de estado del mock con el retiro `para` ese día y hora. Hace commit y devuelve el id."""

    def _crear(
        para: str = YA_PASO, estado: EstadoSampleSet = EstadoSampleSet.RETIRO_PROGRAMADO
    ) -> int:
        with app.app_context():
            muestras = [
                crear_muestra(crear_estudio(estado=EstadoEstudio.PENDIENTE_ENVIO)) for _ in range(2)
            ]
            sample_set = crear_sample_set(muestras, estado=estado)
            sample_set.retiro_programado_para = datetime.fromisoformat(para).replace(
                tzinfo=ZONA_HORARIA
            )
            sample_set.url_estado_retiro = (
                f"https://fedex.prueba.test/retiros/FDX-{sample_set.id}?para={para}"
            )
            db.session.commit()
            return sample_set.id

    return _crear


@pytest.fixture
def consultas_a_fedex(monkeypatch):
    """Anota cada URL que se consulta en FedEx y deja responder al mock. Si la URL está en
    `caidas`, FedEx no responde."""
    consultadas: list[str] = []
    caidas: set[str] = set()
    original = fedex.estado_retiro

    def espia(url_estado, **opciones):
        consultadas.append(url_estado)
        if url_estado in caidas:
            raise ErrorDeIntegracion("FedEx", "FedEx no responde.")
        return original(url_estado, **opciones)

    monkeypatch.setattr(fedex, "estado_retiro", espia)
    espia.consultadas = consultadas
    espia.caidas = caidas
    return espia


def _sample_set(sample_set_id: int) -> SampleSet:
    db.session.expire_all()
    return db.session.get(SampleSet, sample_set_id)


def _estudios_de(sample_set_id: int):
    db.session.expire_all()
    consulta = sa.select(Muestra).where(Muestra.sample_set_id == sample_set_id)
    return [muestra.estudio for muestra in db.session.scalars(consulta)]


def _ultimo_cambio(estudio) -> HistorialEstado:
    consulta = (
        sa.select(HistorialEstado)
        .where(HistorialEstado.estudio_id == estudio.id)
        .order_by(HistorialEstado.id.desc())
    )
    return db.session.scalars(consulta).first()


def _registros(sample_set_id: int) -> list[RegistroDeCambio]:
    consulta = sa.select(RegistroDeCambio).where(
        RegistroDeCambio.entidad == Entidad.SAMPLE_SET,
        RegistroDeCambio.entidad_id == sample_set_id,
    )
    return list(db.session.scalars(consulta))


def _sigue_programado(sample_set_id: int) -> bool:
    sample_set = _sample_set(sample_set_id)
    estudios = _estudios_de(sample_set_id)
    return (
        sample_set.estado == EstadoSampleSet.RETIRO_PROGRAMADO
        and sample_set.despachado_en is None
        and all(e.estado == EstadoEstudio.PENDIENTE_ENVIO for e in estudios)
    )


# --- E31.2 a E31.4: la tarea consulta y despacha ---


def test_retirado_despacha_el_sample_set_y_sus_estudios_van_en_viaje_a_corea(
    app, sample_set_programado
):
    sample_set_id = sample_set_programado(YA_PASO)
    with app.app_context():
        consulta = consultar_retiros()
        db.session.commit()

        assert consulta.despachados == [sample_set_id]
        sample_set = _sample_set(sample_set_id)
        assert sample_set.estado == EstadoSampleSet.DESPACHADO
        assert sample_set.despachado_en == AHORA
        estudios = _estudios_de(sample_set_id)
        assert len(estudios) == 2
        for estudio in estudios:
            assert estudio.estado == EstadoEstudio.EN_VIAJE_COREA
            cambio = _ultimo_cambio(estudio)
            assert cambio.estado_anterior == EstadoEstudio.PENDIENTE_ENVIO
            assert cambio.estado_nuevo == EstadoEstudio.EN_VIAJE_COREA
            # Lo hizo la tarea: el historial va sin usuario.
            assert cambio.usuario_id is None


def test_el_despacho_queda_en_el_registro_de_cambios(app, sample_set_programado):
    sample_set_id = sample_set_programado(YA_PASO)
    with app.app_context():
        consultar_retiros()
        db.session.commit()

        cambios = {r.campo: (r.valor_anterior, r.valor_nuevo) for r in _registros(sample_set_id)}
        assert cambios["estado"] == ("Retiro programado", "Despachado")
        assert cambios["despachado_en"] == (None, "09/12/2026 11:00")
        assert all(r.usuario_id is None for r in _registros(sample_set_id))


def test_programado_no_cambia_nada(app, sample_set_programado):
    sample_set_id = sample_set_programado(TODAVIA_NO)
    with app.app_context():
        consulta = consultar_retiros()
        db.session.commit()

        assert consulta.despachados == []
        assert _sigue_programado(sample_set_id)
        assert _registros(sample_set_id) == []


def test_un_estado_desconocido_no_cambia_nada(app, sample_set_programado, monkeypatch):
    sample_set_id = sample_set_programado(YA_PASO)
    monkeypatch.setattr(fedex, "estado_retiro", lambda *_, **__: "en camino al depósito")
    with app.app_context():
        estado = consultar_retiro(_sample_set(sample_set_id))
        db.session.commit()

        assert estado == "en camino al depósito"
        assert _sigue_programado(sample_set_id)


def test_fedex_caido_no_cambia_ese_sample_set_y_los_demas_se_procesan(
    app, sample_set_programado, consultas_a_fedex
):
    caido = sample_set_programado(YA_PASO)
    otro = sample_set_programado(YA_PASO)
    with app.app_context():
        consultas_a_fedex.caidas.add(_sample_set(caido).url_estado_retiro)

        consulta = consultar_retiros()
        db.session.commit()

        assert consulta.con_error == [caido]
        assert consulta.despachados == [otro]
        assert _sigue_programado(caido)
        assert _sample_set(otro).estado == EstadoSampleSet.DESPACHADO

        # La próxima corrida lo vuelve a consultar y, con FedEx de vuelta, lo despacha.
        consultas_a_fedex.caidas.clear()
        consulta = consultar_retiros()
        db.session.commit()

        assert consulta.despachados == [caido]
        assert _sample_set(caido).estado == EstadoSampleSet.DESPACHADO


def test_un_sample_set_despachado_no_se_vuelve_a_consultar(
    app, sample_set_programado, consultas_a_fedex
):
    sample_set_id = sample_set_programado(YA_PASO, estado=EstadoSampleSet.DESPACHADO)
    with app.app_context():
        consulta = consultar_retiros()
        estado = consultar_retiro(_sample_set(sample_set_id))

        assert consulta.despachados == []
        assert estado is None
        assert consultas_a_fedex.consultadas == []


def test_un_sample_set_que_no_esta_en_retiro_programado_no_se_consulta(
    app, sample_set_programado, consultas_a_fedex
):
    sample_set_id = sample_set_programado(YA_PASO, estado=EstadoSampleSet.PENDIENTE_RETIRO)
    with app.app_context():
        consultar_retiros()

        assert consultas_a_fedex.consultadas == []
        assert _sample_set(sample_set_id).estado == EstadoSampleSet.PENDIENTE_RETIRO


@pytest.mark.parametrize(
    "momento", [pytest.param(FERIADO, id="feriado"), pytest.param(SABADO, id="sabado")]
)
def test_en_un_dia_no_habil_la_tarea_no_consulta(
    app, sample_set_programado, consultas_a_fedex, monkeypatch, momento
):
    sample_set_id = sample_set_programado(YA_PASO)
    monkeypatch.setattr(modulo_retiro, "ahora", lambda: momento)
    with app.app_context():
        consulta = consultar_retiros()

        assert consulta.despachados == []
        assert consultas_a_fedex.consultadas == []
        assert _sigue_programado(sample_set_id)


# --- La tarea estado_retiros_fedex ---


def test_la_tarea_estado_retiros_fedex_esta_registrada():
    tarea = tareas.buscar_tarea("estado_retiros_fedex")

    assert tarea is not None
    assert tarea.funcion is consultar_retiros
    assert tarea.cuando["day_of_week"] == "mon-fri"


def test_la_tarea_corre_cada_30_minutos_de_9_a_19_los_dias_habiles():
    disparador = CronTrigger(
        timezone=ZONA_HORARIA, **tareas.buscar_tarea("estado_retiros_fedex").cuando
    )

    def siguiente(desde: datetime) -> datetime:
        return disparador.get_next_fire_time(None, desde)

    # Miércoles 8:00 → 9:00; 9:00 → 9:30; 18:30 es la última del día.
    assert siguiente(datetime(2026, 12, 9, 8, 0, tzinfo=ZONA_HORARIA)) == datetime(
        2026, 12, 9, 9, 0, tzinfo=ZONA_HORARIA
    )
    assert siguiente(datetime(2026, 12, 9, 9, 1, tzinfo=ZONA_HORARIA)) == datetime(
        2026, 12, 9, 9, 30, tzinfo=ZONA_HORARIA
    )
    # Viernes 18:31 → lunes 9:00.
    assert siguiente(datetime(2026, 12, 11, 18, 31, tzinfo=ZONA_HORARIA)) == datetime(
        2026, 12, 14, 9, 0, tzinfo=ZONA_HORARIA
    )


def test_la_tarea_confirma_el_despacho(app, sample_set_programado):
    sample_set_id = sample_set_programado(YA_PASO)

    tareas.ejecutar(app, tareas.buscar_tarea("estado_retiros_fedex"))

    with app.app_context():
        assert _sample_set(sample_set_id).estado == EstadoSampleSet.DESPACHADO


# --- «Consultar ahora» del administrativo ---


def _consultar(cliente, sample_set_id: int):
    return cliente.post(f"/sample-sets/{sample_set_id}/retiro/consultar", follow_redirects=True)


def test_consultar_ahora_despacha_con_el_administrativo_en_el_historial(
    app, autenticar_como, crear_usuario, sample_set_programado
):
    sample_set_id = sample_set_programado(YA_PASO)
    email = crear_usuario(roles.ADMINISTRATIVO)
    cliente = autenticar_como(email)

    pagina = _consultar(cliente, sample_set_id).get_data(as_text=True)

    assert "quedó Despachado" in pagina
    assert "Despachado el 09/12/2026 11:00" in pagina
    assert "Consultar ahora" not in pagina
    with app.app_context():
        administrativo = buscar_por_email(email)
        assert _sample_set(sample_set_id).estado == EstadoSampleSet.DESPACHADO
        for estudio in _estudios_de(sample_set_id):
            assert estudio.estado == EstadoEstudio.EN_VIAJE_COREA
            assert _ultimo_cambio(estudio).usuario_id == administrativo.id
        assert {r.usuario_id for r in _registros(sample_set_id)} == {administrativo.id}


def test_consultar_ahora_programado_muestra_el_ultimo_estado_de_fedex(
    app, autenticar_como, crear_usuario, sample_set_programado
):
    sample_set_id = sample_set_programado(TODAVIA_NO)
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    antes = cliente.get(f"/sample-sets/{sample_set_id}").get_data(as_text=True)
    pagina = _consultar(cliente, sample_set_id).get_data(as_text=True)

    assert "Consultar ahora" in antes
    assert "Último estado que informó FedEx" not in antes
    assert "Todavía no lo retiró" in pagina
    assert "Último estado que informó FedEx: «programado»" in pagina
    with app.app_context():
        assert _sigue_programado(sample_set_id)


def test_consultar_ahora_con_fedex_caido_muestra_el_error_y_no_cambia_nada(
    app, autenticar_como, crear_usuario, sample_set_programado, consultas_a_fedex
):
    sample_set_id = sample_set_programado(YA_PASO)
    with app.app_context():
        consultas_a_fedex.caidas.add(_sample_set(sample_set_id).url_estado_retiro)
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    pagina = _consultar(cliente, sample_set_id).get_data(as_text=True)

    assert "FedEx no responde." in pagina
    with app.app_context():
        assert _sigue_programado(sample_set_id)


def test_consultar_ahora_un_sample_set_despachado_no_consulta(
    app, autenticar_como, crear_usuario, sample_set_programado, consultas_a_fedex
):
    sample_set_id = sample_set_programado(YA_PASO, estado=EstadoSampleSet.DESPACHADO)
    cliente = autenticar_como(crear_usuario(roles.ADMINISTRATIVO))

    pagina = _consultar(cliente, sample_set_id).get_data(as_text=True)

    assert "ya está Despachado" in pagina
    assert consultas_a_fedex.consultadas == []


@pytest.mark.parametrize(
    "rol",
    [roles.TRANSPORTISTA, roles.MEDICO_TRATANTE, roles.PACIENTE, roles.BIOINFORMATICO],
)
def test_otros_roles_no_consultan_el_retiro(
    app, login_como, sample_set_programado, consultas_a_fedex, rol
):
    sample_set_id = sample_set_programado(YA_PASO)

    respuesta = login_como(rol).post(f"/sample-sets/{sample_set_id}/retiro/consultar")

    assert respuesta.status_code == 403
    assert consultas_a_fedex.consultadas == []
    with app.app_context():
        assert _sigue_programado(sample_set_id)


def test_consultar_ahora_sin_sesion_va_al_login(client, sample_set_programado):
    sample_set_id = sample_set_programado(YA_PASO)

    respuesta = client.post(f"/sample-sets/{sample_set_id}/retiro/consultar")

    assert respuesta.status_code == 302
    assert "/login" in respuesta.headers["Location"]


# --- flask demo en_viaje_corea ---


def test_demo_en_viaje_a_corea_deja_el_sample_set_despachado(app):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["seeds"]).exit_code == 0

    resultado = runner.invoke(args=["demo", "en_viaje_corea"])

    assert resultado.exit_code == 0, resultado.output
    with app.app_context():
        sample_set = db.session.scalars(sa.select(SampleSet)).one()
        assert sample_set.estado == EstadoSampleSet.DESPACHADO
        assert sample_set.despachado_en is not None
        assert [e.estado for e in _estudios_de(sample_set.id)] == [EstadoEstudio.EN_VIAJE_COREA]
