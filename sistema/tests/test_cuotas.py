"""E46 Pagar en cuotas con Mercado Pago (G24 a G28): el plan, las cuotas, la confirmación del pago,
la tarea, el cliente de Mercado Pago y las pantallas del paciente.

Mercado Pago no se llama nunca: con USE_MOCKS=1 el checkout es la página de prueba del sistema y
el id del pago lleva su estado, su cuota y su importe (mercadopago.id_de_pago_de_prueba). Los tests
del cliente real usan un httpx.MockTransport. La cotización de los tests es 1000 ARS por dólar.
"""

import json
from datetime import date, datetime
from decimal import Decimal

import httpx
import pytest
import sqlalchemy as sa

from src.core.coberturas import autorizar, cobertura_de, solicitar
from src.core.cuotas import (
    Cuota,
    ErrorDeCuotas,
    EstadoCuota,
    PlanDePago,
    armar_plan,
    confirmar_pago,
    consultar_pagos,
    dividir,
    estado,
    iniciar_pago,
    resumen,
    vencimientos,
)
from src.core.cupones import Cupon, EstadoCupon
from src.core.database import db
from src.core.estudios import EstadoEstudio, Estudio, cambiar_estado
from src.core.finanzas import AsientoFinanciero, Pago, TipoAsiento
from src.core.notificaciones import Aviso
from src.core.pagos import ErrorDePago
from src.core.usuarios import roles
from src.integraciones import mercadopago
from src.integraciones.base import ClienteApi, ErrorDeIntegracion
from src.web.tareas import buscar_tarea

HOY = date(2026, 12, 4)


@pytest.fixture
def presupuestado(app, crear_estudio, crear_presupuesto):
    """Fábrica: un estudio Presupuestado de 500 USD (un gen). Llamarla dentro de un app_context."""

    def _crear():
        estudio = crear_estudio(genes=("GAA",))
        crear_presupuesto(estudio)
        db.session.commit()
        return estudio

    return _crear


def _aprobado(cuota, importe=None, referencia=None):
    """Un pago aprobado de prueba para la cuota (o con otra referencia u otro importe)."""
    return mercadopago.id_de_pago_de_prueba(
        True, referencia or cuota.referencia, importe or cuota.importe_ars
    )


def _rechazado(cuota):
    return mercadopago.id_de_pago_de_prueba(False, cuota.referencia, cuota.importe_ars)


def _paciente(estudio):
    return estudio.paciente.usuario


def _pagos(estudio):
    return db.session.scalars(sa.select(Pago).where(Pago.estudio_id == estudio.id)).all()


def _asientos(estudio, tipo):
    return db.session.scalars(
        sa.select(AsientoFinanciero).where(
            AsientoFinanciero.estudio_id == estudio.id, AsientoFinanciero.tipo == tipo
        )
    ).all()


def _ultimo_aviso(usuario):
    return db.session.scalars(
        sa.select(Aviso).where(Aviso.usuario_id == usuario.id).order_by(Aviso.id.desc())
    ).first()


def _entrar_como(client, usuario):
    with client.session_transaction() as sesion:
        sesion["usuario_id"] = usuario.id


# --- G24: importes y vencimientos ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("total", "cantidad", "esperado"),
    [
        ("500.00", 1, ["500.00"]),
        ("500.00", 3, ["166.66", "166.66", "166.68"]),
        ("530.00", 6, ["88.33", "88.33", "88.33", "88.33", "88.33", "88.35"]),
        ("150.00", 3, ["50.00", "50.00", "50.00"]),
    ],
)
def test_las_cuotas_son_iguales_y_la_ultima_ajusta_los_centavos(total, cantidad, esperado):
    cuotas = dividir(Decimal(total), cantidad)

    assert cuotas == [Decimal(importe) for importe in esperado]
    assert sum(cuotas) == Decimal(total)


def test_los_vencimientos_caen_el_ultimo_dia_si_el_mes_es_mas_corto():
    assert vencimientos(date(2027, 1, 31), 6) == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
        date(2027, 5, 31),
        date(2027, 6, 30),
    ]
    assert vencimientos(date(2027, 11, 30), 3) == [
        date(2027, 11, 30),
        date(2027, 12, 30),
        date(2028, 1, 30),
    ]
    assert vencimientos(date(2028, 1, 29), 3)[1] == date(2028, 2, 29)


# --- E46.1 y E46.2: armar el plan ---------------------------------------------------------------


@pytest.mark.parametrize("cantidad", [1, 3, 6])
def test_armar_el_plan_de_1_3_o_6_cuotas(app, presupuestado, cantidad):
    with app.app_context():
        estudio = presupuestado()

        plan = armar_plan(estudio, _paciente(estudio), cantidad, hoy=HOY)
        db.session.commit()

        assert plan.cantidad_cuotas == cantidad
        assert plan.total_usd == Decimal("500.00")
        assert plan.cotizacion_usd == Decimal("1000.00")
        assert [c.numero for c in plan.cuotas] == list(range(1, cantidad + 1))
        assert [c.importe_usd for c in plan.cuotas] == dividir(Decimal("500.00"), cantidad)
        assert [c.importe_ars for c in plan.cuotas] == [c.importe_usd * 1000 for c in plan.cuotas]
        assert [c.vencimiento for c in plan.cuotas] == vencimientos(HOY, cantidad)
        assert len({c.referencia for c in plan.cuotas}) == cantidad
        assert all(not c.pagada for c in plan.cuotas)
        # Armar el plan no paga nada ni cambia el estado (G25).
        assert _pagos(estudio) == []
        assert estudio.estado == EstadoEstudio.PRESUPUESTADO


def test_el_cupon_se_aplica_al_total_y_se_vence_recien_al_pagar(app, presupuestado, crear_cupon):
    with app.app_context():
        estudio = presupuestado()
        cupon = crear_cupon(
            estudio.paciente.medico_tratante.usuario, porcentaje=20, paciente=estudio.paciente
        )
        db.session.commit()

        plan = armar_plan(estudio, _paciente(estudio), 3, cupon.codigo, hoy=HOY)

        assert plan.total_usd == Decimal("400.00")
        assert plan.descuento_usd == Decimal("100.00")
        assert plan.cupon_id == cupon.id
        assert [c.importe_usd for c in plan.cuotas] == [Decimal("133.33")] * 2 + [Decimal("133.34")]
        assert db.session.get(Cupon, cupon.id).estado == EstadoCupon.VIGENTE


def test_con_cobertura_parcial_el_plan_es_por_la_diferencia(app, presupuestado, usuario_rapido):
    with app.app_context():
        estudio = presupuestado()
        solicitar(estudio, _paciente(estudio), "OS-070")
        autorizar(cobertura_de(estudio), usuario_rapido(roles.ADMINISTRATIVO))
        db.session.commit()

        with pytest.raises(ErrorDePago, match="no en la diferencia"):
            armar_plan(estudio, _paciente(estudio), 1, "CUALQUIERA")

        plan = armar_plan(estudio, _paciente(estudio), 3, hoy=HOY)

        assert plan.total_usd == Decimal("150.00")
        assert [c.importe_usd for c in plan.cuotas] == [Decimal("50.00")] * 3


def test_no_se_arma_otro_plan_ni_una_cantidad_que_no_sea_1_3_o_6(app, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        with pytest.raises(ErrorDeCuotas, match="1, 3 o 6"):
            armar_plan(estudio, _paciente(estudio), 2)
        armar_plan(estudio, _paciente(estudio), 3)

        with pytest.raises(ErrorDeCuotas, match="Ya armaste el plan"):
            armar_plan(estudio, _paciente(estudio), 6)

        assert db.session.scalar(sa.select(sa.func.count()).select_from(PlanDePago)) == 1


def test_solo_el_paciente_arma_el_plan_de_un_estudio_presupuestado(
    app, presupuestado, crear_estudio, crear_paciente
):
    with app.app_context():
        estudio = presupuestado()
        otro = crear_paciente().usuario
        creado = crear_estudio()

        with pytest.raises(ErrorDePago, match="paciente del estudio"):
            armar_plan(estudio, otro, 1)
        with pytest.raises(ErrorDePago, match="Presupuestado"):
            armar_plan(creado, _paciente(creado), 1)


def test_sin_cotizacion_no_se_arma_el_plan(app, presupuestado):
    app.config["MERCADOPAGO_COTIZACION_USD"] = ""
    with app.app_context():
        estudio = presupuestado()

        with pytest.raises(ErrorDeIntegracion, match="MERCADOPAGO_COTIZACION_USD"):
            armar_plan(estudio, _paciente(estudio), 1)


# --- E46.3: iniciar el pago ---------------------------------------------------------------------


def test_iniciar_el_pago_crea_la_preferencia_de_la_proxima_cuota(app, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 3)

        preferencia = iniciar_pago(plan.cuotas[0], _paciente(estudio), "http://exoma.test/r")

        assert preferencia.url is None  # USE_MOCKS=1: el checkout es la página de prueba
        assert plan.cuotas[0].mp_preferencia_id == preferencia.id
        with pytest.raises(ErrorDeCuotas, match="Primero pagá la cuota 1"):
            iniciar_pago(plan.cuotas[1], _paciente(estudio), "http://exoma.test/r")


def test_no_se_inicia_el_pago_de_una_cuota_pagada_ni_ajena(app, presupuestado, crear_paciente):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 3)
        confirmar_pago(plan.cuotas[0], _aprobado(plan.cuotas[0]))

        with pytest.raises(ErrorDeCuotas, match="ya está pagada"):
            iniciar_pago(plan.cuotas[0], _paciente(estudio), "http://exoma.test/r")
        with pytest.raises(ErrorDeCuotas, match="Solo el paciente"):
            iniciar_pago(plan.cuotas[1], crear_paciente().usuario, "http://exoma.test/r")


def test_si_el_importe_del_estudio_cambio_no_se_paga_la_primera(app, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 1)
        # Después de armar el plan, el paciente pidió la cobertura de su obra social.
        cambiar_estado(estudio, EstadoEstudio.PENDIENTE_AUTORIZACION, _paciente(estudio))

        with pytest.raises(ErrorDePago):
            iniciar_pago(plan.cuotas[0], _paciente(estudio), "http://exoma.test/r")


# --- E46.4 a E46.6: confirmar el pago -----------------------------------------------------------


def test_la_primera_cuota_pagada_habilita_el_turno_y_avisa(app, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 3)
        cuota = plan.cuotas[0]

        resultado = confirmar_pago(cuota, _aprobado(cuota), _paciente(estudio))
        db.session.commit()

        assert resultado.registrado
        assert "Ya podés sacar tu turno" in resultado.mensaje
        assert cuota.pagada and cuota.pagada_en is not None
        assert cuota.mp_pago_id == _aprobado(cuota)
        (pago,) = _pagos(estudio)
        assert pago.importe_usd == Decimal("166.66")
        assert pago.id == cuota.pago_id
        assert [a.importe_usd for a in _asientos(estudio, TipoAsiento.PAGO_PARTICULAR)] == [
            Decimal("166.66")
        ]
        assert db.session.get(Estudio, estudio.id).estado == EstadoEstudio.HABILITADO_TURNO
        aviso = _ultimo_aviso(_paciente(estudio))
        assert "cuota 1 de 3" in aviso.mensaje
        assert aviso.link == f"/estudios/{estudio.id}/cuotas"


def test_con_la_primera_cuota_se_vence_el_cupon(app, presupuestado, crear_cupon):
    with app.app_context():
        estudio = presupuestado()
        cupon = crear_cupon(
            estudio.paciente.medico_tratante.usuario, porcentaje=20, paciente=estudio.paciente
        )
        db.session.commit()
        plan = armar_plan(estudio, _paciente(estudio), 3, cupon.codigo)

        confirmar_pago(plan.cuotas[0], _aprobado(plan.cuotas[0]))
        confirmar_pago(plan.cuotas[1], _aprobado(plan.cuotas[1]))

        primero, segundo = sorted(_pagos(estudio), key=lambda p: p.id)
        assert primero.cupon_id == cupon.id
        assert primero.descuento_usd == Decimal("100.00")
        assert segundo.cupon_id is None
        assert segundo.descuento_usd == 0
        assert [a.importe_usd for a in _asientos(estudio, TipoAsiento.DESCUENTO_CUPON)] == [
            Decimal("100.00")
        ]
        assert db.session.get(Cupon, cupon.id).estado == EstadoCupon.UTILIZADO


def test_las_cuotas_siguientes_no_cambian_el_estado_y_la_ultima_completa(app, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 3)
        for cuota in plan.cuotas[:2]:
            confirmar_pago(cuota, _aprobado(cuota))
        assert "cuota 2 de 3" in _ultimo_aviso(_paciente(estudio)).mensaje

        resultado = confirmar_pago(plan.cuotas[2], _aprobado(plan.cuotas[2]))

        assert "Completaste el plan" in resultado.mensaje
        assert "Completaste el plan" in _ultimo_aviso(_paciente(estudio)).mensaje
        assert estudio.estado == EstadoEstudio.HABILITADO_TURNO
        assert len(_pagos(estudio)) == 3
        assert resumen(plan).completo


@pytest.mark.parametrize("caso", ["rechazado", "otra_cuota", "otro_importe"])
def test_un_pago_que_no_corresponde_no_se_registra(app, presupuestado, caso):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 3)
        cuota = plan.cuotas[0]
        id_de_pago = {
            "rechazado": _rechazado(cuota),
            "otra_cuota": _aprobado(cuota, referencia=plan.cuotas[1].referencia),
            "otro_importe": _aprobado(cuota, importe=Decimal("1.00")),
        }[caso]

        resultado = confirmar_pago(cuota, id_de_pago)

        assert not resultado.registrado
        assert not cuota.pagada
        assert _pagos(estudio) == []
        assert estudio.estado == EstadoEstudio.PRESUPUESTADO


def test_pagar_dos_veces_la_misma_cuota_registra_un_solo_pago(app, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 3)
        cuota = plan.cuotas[0]
        confirmar_pago(cuota, _aprobado(cuota))

        # La vuelta del checkout y la tarea pueden confirmar el mismo pago: no se duplica.
        mismo = confirmar_pago(cuota, _aprobado(cuota))
        # Un segundo pago aprobado de la misma cuota no se registra.
        otro = confirmar_pago(cuota, "999")

        assert mismo.registrado and "ya estaba registrado" in mismo.mensaje
        assert not otro.registrado and "ya estaba pagada" in otro.mensaje
        assert len(_pagos(estudio)) == 1


def test_si_mercado_pago_falla_no_se_registra_nada(app, presupuestado, monkeypatch):
    def caido(*_, **__):
        raise ErrorDeIntegracion("Mercado Pago", "Mercado Pago no respondió a tiempo.")

    monkeypatch.setattr(mercadopago, "buscar_pago", caido)
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 1)

        with pytest.raises(ErrorDeIntegracion):
            confirmar_pago(plan.cuotas[0], "123")

        assert not plan.cuotas[0].pagada
        assert _pagos(estudio) == []


# --- G24: estado y resumen ----------------------------------------------------------------------


def test_estado_pagada_vencida_y_pendiente(app, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 6, hoy=date(2026, 6, 4))
        for cuota in plan.cuotas[:3]:
            confirmar_pago(cuota, _aprobado(cuota))

        # Al 4/10 están pagadas las de junio a agosto y vencida la de septiembre. La de octubre
        # vence ese mismo día: sigue pendiente, porque se vence después del vencimiento.
        hoy = date(2026, 10, 4)
        estados = [estado(cuota, hoy) for cuota in plan.cuotas]
        datos = resumen(plan, hoy)

        assert estados == [EstadoCuota.PAGADA] * 3 + [
            EstadoCuota.VENCIDA,
            EstadoCuota.PENDIENTE,
            EstadoCuota.PENDIENTE,
        ]
        assert (datos.pagadas, datos.vencidas, datos.pendientes) == (3, 1, 2)
        assert datos.pagado_usd == Decimal("249.99")
        assert datos.adeudado_usd == Decimal("250.01")
        assert datos.proxima == plan.cuotas[3]
        assert estado(plan.cuotas[4], date(2026, 11, 5)) == EstadoCuota.VENCIDA


# --- G27: la tarea ------------------------------------------------------------------------------


def test_la_tarea_confirma_un_pago_aprobado_que_no_volvio(app, presupuestado, monkeypatch):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 3)
        cuota = plan.cuotas[0]
        iniciar_pago(cuota, _paciente(estudio), "http://exoma.test/r")
        db.session.commit()
        consultadas = []

        def pagos_de(referencia, **_):
            consultadas.append(referencia)
            return [
                mercadopago.PagoMercadoPago("1", "rejected", referencia, cuota.importe_ars, "ARS"),
                mercadopago.PagoMercadoPago("2", "approved", referencia, cuota.importe_ars, "ARS"),
            ]

        monkeypatch.setattr(mercadopago, "pagos_de", pagos_de)

        consulta = consultar_pagos()

        # Solo se consulta la cuota que fue al checkout.
        assert consultadas == [cuota.referencia]
        assert consulta.confirmadas == 1
        assert cuota.mp_pago_id == "2"
        assert db.session.get(Estudio, estudio.id).estado == EstadoEstudio.HABILITADO_TURNO


def test_si_falla_una_cuota_la_tarea_sigue_con_las_demas(app, presupuestado, monkeypatch):
    with app.app_context():
        primero, segundo = presupuestado(), presupuestado()
        cuota_1 = armar_plan(primero, _paciente(primero), 1).cuotas[0]
        cuota_2 = armar_plan(segundo, _paciente(segundo), 1).cuotas[0]
        for cuota, estudio in ((cuota_1, primero), (cuota_2, segundo)):
            iniciar_pago(cuota, _paciente(estudio), "http://exoma.test/r")
        db.session.commit()

        def pagos_de(referencia, **_):
            if referencia == cuota_1.referencia:
                raise ErrorDeIntegracion("Mercado Pago", "Mercado Pago no respondió a tiempo.")
            return [
                mercadopago.PagoMercadoPago("9", "approved", referencia, cuota_2.importe_ars, "ARS")
            ]

        monkeypatch.setattr(mercadopago, "pagos_de", pagos_de)

        consulta = consultar_pagos()

        assert consulta.con_error == [cuota_1.referencia]
        assert consulta.confirmadas == 1
        assert not cuota_1.pagada
        assert cuota_2.pagada


def test_la_tarea_esta_registrada_cada_30_minutos():
    tarea = buscar_tarea("pagos_mercado_pago")

    assert tarea is not None
    assert tarea.funcion is consultar_pagos
    assert tarea.cuando == {"minute": "*/30"}


# --- Cliente de Mercado Pago (sin mocks) --------------------------------------------------------


def _cliente(manejador):
    return ClienteApi(
        "Mercado Pago",
        mercadopago.URL_DE_LA_API,
        headers={"Authorization": "Bearer TEST-token"},
        transport=httpx.MockTransport(manejador),
    )


def test_crear_preferencia_manda_la_cuota_en_pesos_y_las_urls_de_vuelta(app):
    def manejador(pedido: httpx.Request) -> httpx.Response:
        assert pedido.url.path == "/checkout/preferences"
        assert pedido.headers["Authorization"] == "Bearer TEST-token"
        cuerpo = json.loads(pedido.read())
        assert cuerpo["external_reference"] == "exoma-abc"
        assert cuerpo["items"] == [
            {
                "id": "exoma-abc",
                "title": "Cuota 1 de 3",
                "quantity": 1,
                "currency_id": "ARS",
                "unit_price": 166660.0,
            }
        ]
        assert cuerpo["back_urls"]["success"] == "http://exoma.test/cuotas/1/retorno"
        assert cuerpo["payment_methods"] == {"installments": 1}
        return httpx.Response(200, json={"id": "123-abc", "init_point": "https://mp.test/pagar"})

    with app.app_context():
        preferencia = mercadopago.crear_preferencia(
            "exoma-abc",
            "Cuota 1 de 3",
            Decimal("166660.00"),
            "http://exoma.test/cuotas/1/retorno",
            cliente=_cliente(manejador),
        )

    assert preferencia == mercadopago.Preferencia("123-abc", "https://mp.test/pagar")


def test_buscar_pago_y_pagos_de_leen_la_respuesta_de_mercado_pago(app):
    pago = {
        "id": 555,
        "status": "approved",
        "external_reference": "exoma-abc",
        "transaction_amount": 166660.0,
        "currency_id": "ARS",
        "date_approved": "2026-12-04T10:00:00.000-03:00",
    }

    def manejador(pedido: httpx.Request) -> httpx.Response:
        if pedido.url.path == "/v1/payments/555":
            return httpx.Response(200, json=pago)
        assert pedido.url.path == "/v1/payments/search"
        assert pedido.url.params["external_reference"] == "exoma-abc"
        return httpx.Response(200, json={"results": [pago], "paging": {"total": 1}})

    with app.app_context():
        encontrado = mercadopago.buscar_pago("555", cliente=_cliente(manejador))
        (buscado,) = mercadopago.pagos_de("exoma-abc", cliente=_cliente(manejador))

    assert encontrado == buscado
    assert encontrado.aprobado
    assert encontrado.importe == Decimal("166660.0")
    assert encontrado.aprobado_en == datetime.fromisoformat("2026-12-04T10:00:00.000-03:00")


def test_una_respuesta_rara_o_una_clave_mala_son_errores(app):
    raro = _cliente(lambda _: httpx.Response(200, json={"results": "nada"}))
    sin_clave = _cliente(lambda _: httpx.Response(401, json={"message": "invalid token"}))

    with app.app_context():
        with pytest.raises(ErrorDeIntegracion, match="no entiende"):
            mercadopago.pagos_de("exoma-abc", cliente=raro)
        with pytest.raises(ErrorDeIntegracion, match="rechazó la clave"):
            mercadopago.buscar_pago("555", cliente=sin_clave)
        with pytest.raises(ErrorDeIntegracion, match="no es válido"):
            mercadopago.buscar_pago("abc", cliente=sin_clave)


# --- Pantallas del paciente ---------------------------------------------------------------------


def test_el_paciente_arma_el_plan_y_paga_la_primera_cuota(app, client, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        estudio_id = estudio.id
        _entrar_como(client, _paciente(estudio))

    armado = client.post(f"/estudios/{estudio_id}/plan", data={"cuotas": "3"})
    assert armado.headers["Location"].endswith(f"/estudios/{estudio_id}/cuotas")
    pagina = client.get(f"/estudios/{estudio_id}/cuotas")
    assert "Pagar con Mercado Pago" in pagina.text
    assert "166660.00 ARS" in pagina.text
    assert "0 pagadas, 0 vencidas, 3 pendientes" in pagina.text
    with app.app_context():
        cuota = db.session.scalars(
            sa.select(Cuota).join(PlanDePago).where(PlanDePago.estudio_id == estudio_id)
        ).first()
        cuota_id, aprobado = cuota.id, _aprobado(cuota)

    al_checkout = client.post(f"/cuotas/{cuota_id}/pago")
    assert al_checkout.headers["Location"].endswith(f"/cuotas/{cuota_id}/checkout-de-prueba")
    checkout = client.get(f"/cuotas/{cuota_id}/checkout-de-prueba")
    assert "Aprobar el pago" in checkout.text
    vuelta = client.get(
        f"/cuotas/{cuota_id}/retorno",
        query_string={"payment_id": aprobado, "status": "approved"},
        follow_redirects=True,
    )

    assert "Pagaste la cuota 1 de 3. Ya podés sacar tu turno" in vuelta.text
    assert "1 pagada, 0 vencidas, 2 pendientes" in vuelta.text
    with app.app_context():
        assert db.session.get(Estudio, estudio_id).estado == EstadoEstudio.HABILITADO_TURNO


def test_volver_sin_pagar_o_con_el_pago_rechazado_no_paga(app, client, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 1)
        db.session.commit()
        cuota_id, rechazado = plan.cuotas[0].id, _rechazado(plan.cuotas[0])
        _entrar_como(client, _paciente(estudio))

    sin_pagar = client.get(f"/cuotas/{cuota_id}/retorno", follow_redirects=True)
    con_rechazo = client.get(
        f"/cuotas/{cuota_id}/retorno",
        query_string={"payment_id": rechazado},
        follow_redirects=True,
    )

    assert "No se completó el pago de la cuota 1" in sin_pagar.text
    assert "Mercado Pago no aprobó el pago" in con_rechazo.text
    with app.app_context():
        assert not db.session.get(Cuota, cuota_id).pagada


def test_el_checkout_de_prueba_solo_existe_con_mocks(app, client, presupuestado):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 1)
        db.session.commit()
        cuota_id = plan.cuotas[0].id
        _entrar_como(client, _paciente(estudio))
    app.config["USE_MOCKS"] = False

    assert client.get(f"/cuotas/{cuota_id}/checkout-de-prueba").status_code == 404


def test_las_cuotas_de_otro_paciente_dan_404(app, client, presupuestado, crear_paciente):
    with app.app_context():
        estudio = presupuestado()
        plan = armar_plan(estudio, _paciente(estudio), 1)
        db.session.commit()
        estudio_id, cuota_id = estudio.id, plan.cuotas[0].id
        otro = crear_paciente().usuario
        db.session.commit()
        _entrar_como(client, otro)

    assert client.get(f"/estudios/{estudio_id}/cuotas").status_code == 404
    assert client.post(f"/cuotas/{cuota_id}/pago").status_code == 404
    assert client.get(f"/cuotas/{cuota_id}/retorno").status_code == 404
    assert client.get(f"/cuotas/{cuota_id}/checkout-de-prueba").status_code == 404


@pytest.mark.parametrize("rol", [roles.ADMINISTRATIVO, roles.MEDICO_TRATANTE])
def test_otros_roles_no_entran_a_las_cuotas_del_paciente(client, login_como, rol):
    login_como(rol)

    assert client.post("/estudios/1/plan", data={"cuotas": "1"}).status_code == 403
    assert client.get("/estudios/1/cuotas").status_code == 403
    assert client.post("/cuotas/1/pago").status_code == 403
    assert client.get("/cuotas/1/retorno").status_code == 403
    assert client.get("/cuotas/1/checkout-de-prueba").status_code == 403
