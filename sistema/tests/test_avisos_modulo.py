"""E39 Notificar por el módulo de avisos (módulo 7): mail con respaldo por SMTP y WhatsApp.

Sin AVISOS_URL todo sale por SMTP como antes. Con AVISOS_URL, notificar() manda el mail por el
módulo (si falla, por SMTP) y, si el aviso lo pide con whatsapp=True y el usuario tiene teléfono,
también el WhatsApp, sin respaldo. Los tests de las funciones del cliente usan un
httpx.MockTransport; los de notificar() reemplazan las funciones del cliente.
"""

import json
from datetime import datetime
from pathlib import Path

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
    """El módulo de avisos configurado y con WhatsApp; registra lo que le mandan, sin red."""
    app.config["AVISOS_URL"] = URL
    app.config["AVISOS_WHATSAPP"] = True
    llamadas = {"mail": [], "whatsapp": []}

    def mail_enviado(destino, asunto, mensaje, **opciones):
        llamadas["mail"].append((destino, opciones))
        return "id-del-aviso"

    def whatsapp_enviado(telefono, mensaje, **opciones):
        llamadas["whatsapp"].append((telefono, mensaje))
        return "id-del-aviso"

    monkeypatch.setattr(avisos, "enviar_mail", mail_enviado)
    monkeypatch.setattr(avisos, "enviar_whatsapp", whatsapp_enviado)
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


def _usuario(usuario_rapido, rol=roles.PACIENTE, telefono="+54 9 221 555-0000"):
    usuario = usuario_rapido(rol)
    usuario.telefono = telefono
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
        avisos.enviar_whatsapp("+5492215550000", "", "aviso-1", cliente=_cliente(responder))


def test_con_mocks_responde_con_los_archivos_de_fixtures(app):
    app.config["AVISOS_URL"] = URL
    app.config["USE_MOCKS"] = True
    with app.app_context():
        assert avisos.configurado()
        assert avisos.enviar_mail("ana@x.com", "Asunto", "Cuerpo", idempotency_key="aviso-1")
        assert avisos.enviar_whatsapp("+5492215550000", "Hola", "aviso-1-whatsapp")


# --- notificar(): el mail ---


def test_sin_avisos_url_el_mail_sale_por_smtp_y_no_hay_whatsapp(app, usuario_rapido, monkeypatch):
    def no_deberia_llamarse(*args, **kwargs):
        raise AssertionError("no tenía que llamar al módulo")

    monkeypatch.setattr(avisos, "enviar_mail", no_deberia_llamarse)
    monkeypatch.setattr(avisos, "enviar_whatsapp", no_deberia_llamarse)
    with app.app_context():
        usuario = _usuario(usuario_rapido)

        with mail.record_messages() as enviados:
            aviso = notificar(usuario, "Asunto", "Mensaje", "/avisos", whatsapp=True)

        assert len(enviados) == 1
        assert aviso.mail_enviado_en is not None
        assert aviso.whatsapp_enviado_en is None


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


# --- notificar(): el WhatsApp ---


def test_el_whatsapp_sale_solo_si_se_pide_y_hay_teléfono(app, usuario_rapido, modulo):
    with app.app_context():
        con_telefono = _usuario(usuario_rapido)
        sin_telefono = _usuario(usuario_rapido, telefono=None)

        sin_pedir = notificar(con_telefono, "Uno", "Mensaje", "/avisos")
        sin_numero = notificar(sin_telefono, "Dos", "Mensaje", "/avisos", whatsapp=True)
        pedido = notificar(con_telefono, "Tres", "Mensaje", "/avisos", whatsapp=True)

        assert sin_pedir.whatsapp_enviado_en is None
        assert sin_numero.whatsapp_enviado_en is None
        assert pedido.whatsapp_enviado_en is not None
        (telefono, texto) = modulo["whatsapp"][0]
        assert len(modulo["whatsapp"]) == 1
        assert telefono == "+5492215550000"  # sin espacios ni guiones
        assert "Tres: Mensaje" in texto
        assert "http://exoma.test/avisos" in texto
        # Los tres avisos salieron por mail.
        assert len(modulo["mail"]) == 3


def test_con_el_whatsapp_apagado_no_se_manda_aunque_se_pida(app, usuario_rapido, modulo):
    """El contrato 2.1.0 solo tiene email: sin AVISOS_WHATSAPP el aviso sale solo por mail."""
    app.config["AVISOS_WHATSAPP"] = False
    with app.app_context():
        usuario = _usuario(usuario_rapido)

        aviso = notificar(usuario, "Asunto", "Mensaje", "/avisos", whatsapp=True)

        assert modulo["whatsapp"] == []
        assert aviso.whatsapp_enviado_en is None
        assert len(modulo["mail"]) == 1


def test_si_el_whatsapp_falla_no_hay_respaldo_y_el_aviso_se_guarda(
    app, usuario_rapido, modulo, monkeypatch
):
    def caido(*args, **kwargs):
        raise ErrorDeIntegracion("Avisos", "no respondió")

    monkeypatch.setattr(avisos, "enviar_whatsapp", caido)
    with app.app_context():
        usuario = _usuario(usuario_rapido)

        with mail.record_messages() as enviados:
            aviso = notificar(usuario, "Asunto", "Mensaje", "/avisos", whatsapp=True)

        assert enviados == []  # el WhatsApp no tiene respaldo por mail
        assert aviso.mail_enviado_en is not None
        assert aviso.whatsapp_enviado_en is None
        assert aviso.id is not None


# --- los dos avisos que salen por WhatsApp ---


def test_el_recordatorio_de_turno_sale_por_whatsapp(
    app, modulo, crear_estudio, crear_centro, crear_turno
):
    with app.app_context():
        estudio = crear_estudio(EstadoEstudio.TURNO_SACADO)
        estudio.paciente.usuario.telefono = "+54 9 221 555-0000"
        crear_turno(
            estudio, crear_centro(), _hora("2026-11-25 09:30"), estado=EstadoTurno.RESERVADO
        )

        assert enviar_recordatorios(_hora("2026-11-24 08:00")) == 1

        (telefono, texto) = modulo["whatsapp"][0]
        assert telefono == "+5492215550000"
        assert "Recordatorio de tu turno de extracción" in texto
        aviso = db.session.scalars(
            sa.select(Aviso).where(Aviso.usuario_id == estudio.paciente.usuario.id)
        ).one()
        assert aviso.whatsapp_enviado_en is not None


def test_la_orden_del_dia_sale_por_whatsapp_al_transportista(
    app, modulo, crear_centro, crear_transportista, muestra_lista
):
    with app.app_context():
        transportista = crear_transportista("Buenos Aires")
        transportista.usuario.telefono = "+54 9 221 555-1111"
        muestra_lista(crear_centro("Buenos Aires"))
        db.session.commit()

        generar_ordenes(MIERCOLES)

        assert [telefono for telefono, _ in modulo["whatsapp"]] == ["+5492215551111"]
        assert "Tu orden del día" in modulo["whatsapp"][0][1]


def test_solo_el_recordatorio_y_la_orden_del_dia_piden_whatsapp():
    """Los demás avisos (turno reservado, nueva extracción, etc.) llaman sin whatsapp=True."""
    src = Path(__file__).resolve().parents[1] / "src" / "core"
    piden = {
        str(archivo.relative_to(src)).replace("\\", "/")
        for archivo in src.rglob("*.py")
        if "whatsapp=True" in archivo.read_text(encoding="utf-8")
        and archivo.parent.name != "notificaciones"
    }

    assert piden == {"turnos/servicios.py", "logistica/servicios.py"}
