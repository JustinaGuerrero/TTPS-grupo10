"""E39 Notificar por el módulo de avisos (módulo 7): el mail, con respaldo por SMTP.

Sin AVISOS_URL todo sale por SMTP como antes. Con AVISOS_URL, notificar() manda el mail por el
módulo y, si falla, por SMTP. No se usan WhatsApp, Telegram ni SMS (restricción de E39). Los tests
de las funciones del cliente usan un httpx.MockTransport; los de notificar() reemplazan las
funciones del cliente.
"""

import inspect
import json
from datetime import datetime

import httpx
import pytest
import sqlalchemy as sa

from src.core.calendario import ZONA_HORARIA, hoy, proximo_dia_habil
from src.core.database import db
from src.core.estudios import EstadoEstudio
from src.core.logistica.servicios import generar_ordenes
from src.core.notificaciones import Aviso, notificar
from src.core.turnos import EstadoTurno, enviar_recordatorios
from src.core.turnos.franjas import franjas_del_dia
from src.core.usuarios import roles
from src.integraciones import avisos
from src.integraciones import mail as integracion_mail
from src.integraciones.base import ClienteApi, ErrorDeIntegracion
from src.integraciones.mail import mail

URL = "https://avisos.prueba.test"
MIERCOLES = datetime(2026, 11, 18).date()


def _hora(texto: str) -> datetime:
    return datetime.fromisoformat(texto).replace(tzinfo=ZONA_HORARIA)


def _cliente(responder, clave: str | None = "secreta") -> ClienteApi:
    return ClienteApi(
        "Avisos",
        URL,
        headers={"x-api-key": clave} if clave else {},
        transport=httpx.MockTransport(responder),
    )


@pytest.fixture
def modulo(app, monkeypatch):
    """El módulo de avisos configurado; registra los mails que le mandan, sin red."""
    app.config["AVISOS_URL"] = URL
    llamadas = {"mail": []}

    def mail_enviado(destino, asunto, mensaje, **opciones):
        llamadas["mail"].append((destino, opciones))
        return "id-del-aviso"

    monkeypatch.setattr(avisos, "enviar_mail", mail_enviado)
    return llamadas


@pytest.fixture
def muestra_lista(crear_estudio, crear_turno, crear_muestra):
    """`muestra_lista(centro)`: un estudio Listo para retirar con su muestra tomada en el centro."""

    def _crear(centro):
        estudio = crear_estudio(EstadoEstudio.LISTO_PARA_RETIRAR)
        inicio = franjas_del_dia(proximo_dia_habil(hoy()))[0]
        turno = crear_turno(estudio, centro=centro, inicio=inicio, estado=EstadoTurno.ASISTIDO)
        crear_muestra(estudio, turno=turno)
        return estudio

    return _crear


def _usuario(usuario_rapido, rol=roles.PACIENTE):
    usuario = usuario_rapido(rol)
    db.session.flush()
    return usuario


# --- cliente ---


def test_enviar_mail_manda_el_pedido_del_contrato():
    pedidos = []

    def responder(pedido: httpx.Request):
        pedidos.append(pedido)
        return httpx.Response(202, json={"id": "m-1", "estado": "pendiente", "creado": True})

    id_del_aviso = avisos.enviar_mail(
        "ana@x.com",
        "Asunto",
        "Cuerpo",
        idempotency_key="aviso-7",
        referencia="AVISO-7",
        cliente=_cliente(responder),
    )

    assert id_del_aviso == "m-1"
    (pedido,) = pedidos
    assert (pedido.method, pedido.url.path) == ("POST", "/avisos")
    assert pedido.headers["x-api-key"] == "secreta"
    assert pedido.headers["idempotency-key"] == "aviso-7"
    assert json.loads(pedido.content) == {
        "asunto": "Asunto",
        "mensaje": "Cuerpo",
        "referencia": "AVISO-7",
        "destinatarios": [{"canal": "email", "destino": "ana@x.com"}],
    }


def test_enviar_mail_recorta_el_asunto_y_el_mensaje_al_maximo_del_contrato():
    pedidos = []

    def responder(pedido: httpx.Request):
        pedidos.append(json.loads(pedido.content))
        return httpx.Response(202, json={"id": "m-1"})

    avisos.enviar_mail(
        "ana@x.com", "a" * 500, "m" * 20_000, idempotency_key="aviso-1", cliente=_cliente(responder)
    )

    assert len(pedidos[0]["asunto"]) == 200
    assert len(pedidos[0]["mensaje"]) == 10_000


def test_un_pedido_repetido_responde_200_y_tambien_sirve():
    respuesta = httpx.Response(200, json={"id": "m-1", "estado": "enviado", "creado": False})

    assert (
        avisos.enviar_mail(
            "ana@x.com", "A", "M", idempotency_key="aviso-1", cliente=_cliente(lambda _: respuesta)
        )
        == "m-1"
    )


@pytest.mark.parametrize(
    "respuesta",
    [
        pytest.param(httpx.Response(200, json={"estado": "enviado"}), id="sin id"),
        pytest.param(httpx.Response(200, json=["x"]), id="no es un objeto"),
        pytest.param(httpx.Response(400, json={"error": "Datos inválidos"}), id="400"),
        pytest.param(httpx.Response(401, json={"error": "Credenciales inválidas"}), id="401"),
        pytest.param(httpx.Response(409, json={"error": "Clave reutilizada"}), id="409"),
        pytest.param(httpx.Response(500, json={"error": "Error interno"}), id="500"),
    ],
)
def test_una_respuesta_fuera_del_contrato_o_con_error_lanza_error_de_integracion(respuesta):
    with pytest.raises(ErrorDeIntegracion):
        avisos.enviar_mail(
            "ana@x.com", "A", "M", idempotency_key="aviso-1", cliente=_cliente(lambda _: respuesta)
        )


def test_sin_destinatario_o_mensaje_no_llama_al_módulo():
    def responder(_):
        raise AssertionError("no tenía que llamar al módulo")

    with pytest.raises(ValueError):
        avisos.enviar_mail(
            "", "Asunto", "Cuerpo", idempotency_key="aviso-1", cliente=_cliente(responder)
        )
    with pytest.raises(ValueError):
        avisos.enviar_mail(
            "ana@x.com", "Asunto", "", idempotency_key="aviso-1", cliente=_cliente(responder)
        )


def test_con_mocks_responde_con_los_archivos_de_fixtures(app):
    app.config["AVISOS_URL"] = URL
    app.config["USE_MOCKS"] = True
    with app.app_context():
        assert avisos.configurado()
        assert avisos.enviar_mail("ana@x.com", "Asunto", "Cuerpo", idempotency_key="aviso-1")


# --- notificar(): el mail ---


def test_sin_avisos_url_el_mail_sale_por_smtp(app, usuario_rapido, monkeypatch):
    def no_deberia_llamarse(*args, **kwargs):
        raise AssertionError("no tenía que llamar al módulo")

    monkeypatch.setattr(avisos, "enviar_mail", no_deberia_llamarse)
    with app.app_context():
        usuario = _usuario(usuario_rapido)

        with mail.record_messages() as enviados:
            aviso = notificar(usuario, "Asunto", "Mensaje", "/avisos")

        assert len(enviados) == 1
        assert aviso.mail_enviado_en is not None


def test_con_el_módulo_el_mail_sale_por_el_módulo_y_no_por_smtp(app, usuario_rapido, modulo):
    with app.app_context():
        usuario = _usuario(usuario_rapido)

        with mail.record_messages() as enviados:
            aviso = notificar(usuario, "Asunto", "Mensaje", "/avisos")

        assert enviados == []
        ((destino, opciones),) = modulo["mail"]
        assert destino == usuario.email
        assert opciones == {
            "idempotency_key": f"aviso-{aviso.id}",
            "referencia": f"AVISO-{aviso.id}",
        }
        assert aviso.mail_enviado_en is not None


def test_si_el_módulo_falla_el_mail_sale_por_smtp(app, usuario_rapido, modulo, monkeypatch):
    def caido(*args, **kwargs):
        raise ErrorDeIntegracion("Avisos", "no respondió")

    monkeypatch.setattr(avisos, "enviar_mail", caido)
    with app.app_context():
        usuario = _usuario(usuario_rapido)

        with mail.record_messages() as enviados:
            aviso = notificar(usuario, "Asunto", "Mensaje", "/avisos")

        assert len(enviados) == 1
        assert aviso.mail_enviado_en is not None


def test_si_fallan_el_módulo_y_smtp_el_aviso_se_guarda_sin_mail_enviado(
    app, usuario_rapido, modulo, monkeypatch
):
    def caido(*args, **kwargs):
        raise ErrorDeIntegracion("Avisos", "no respondió")

    monkeypatch.setattr(avisos, "enviar_mail", caido)
    monkeypatch.setattr(integracion_mail, "enviar", lambda *args: False)
    with app.app_context():
        usuario = _usuario(usuario_rapido)

        aviso = notificar(usuario, "Asunto", "Mensaje", "/avisos")
        db.session.commit()

        assert db.session.get(Aviso, aviso.id).mail_enviado_en is None


# --- el recordatorio de turno y la orden del día salen por mail ---


def test_el_recordatorio_de_turno_sale_por_mail_por_el_módulo(
    app, modulo, crear_estudio, crear_centro, crear_turno
):
    with app.app_context():
        estudio = crear_estudio(EstadoEstudio.TURNO_SACADO)
        crear_turno(
            estudio, crear_centro(), _hora("2026-11-25 09:30"), estado=EstadoTurno.RESERVADO
        )

        assert enviar_recordatorios(_hora("2026-11-24 08:00")) == 1

        assert [destino for destino, _ in modulo["mail"]] == [estudio.paciente.usuario.email]
        aviso = db.session.scalars(
            sa.select(Aviso).where(Aviso.usuario_id == estudio.paciente.usuario.id)
        ).one()
        assert aviso.asunto == "Recordatorio de tu turno de extracción"
        assert aviso.mail_enviado_en is not None


def test_la_orden_del_dia_sale_por_mail_al_transportista(
    app, modulo, crear_centro, crear_transportista, muestra_lista
):
    with app.app_context():
        transportista = crear_transportista("Buenos Aires")
        muestra_lista(crear_centro("Buenos Aires"))
        db.session.commit()

        generar_ordenes(MIERCOLES)

        assert transportista.usuario.email in [destino for destino, _ in modulo["mail"]]


# --- restricción de E39: sin WhatsApp, Telegram ni SMS ---


def test_los_avisos_salen_solo_por_mail():
    """notificar() no tiene otros canales y el cliente del módulo solo manda mails."""
    assert list(inspect.signature(notificar).parameters) == [
        "usuario",
        "asunto",
        "mensaje",
        "link",
        "estudio",
    ]
    assert not hasattr(avisos, "enviar_whatsapp")
    assert not hasattr(Aviso, "whatsapp_enviado_en")
