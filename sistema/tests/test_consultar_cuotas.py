"""E47 Consultar cuotas: el listado de planes del administrativo, el filtro «con vencidas», el
detalle de cada plan, `flask cuotas demo` y quién entra.

Los planes se arman con una fecha del pasado para tener cuotas vencidas, y las cuotas se pagan con
el checkout de prueba (USE_MOCKS=1)."""

from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa

from src.core.cuotas import (
    EstadoCuota,
    PlanDePago,
    armar_plan,
    confirmar_pago,
    crear_plan_de_demo,
    estado,
    listar_planes,
)
from src.core.database import db
from src.core.estudios import EstadoEstudio
from src.core.finanzas import Pago
from src.core.usuarios import roles
from src.integraciones import mercadopago

HOY = date(2026, 12, 5)


@pytest.fixture
def plan_con(crear_estudio, crear_presupuesto):
    """Fábrica: `plan_con(apellido, armado, pagadas)` arma un plan de 3 cuotas de un estudio de
    500 USD el día `armado` y paga las primeras `pagadas`. Devuelve el plan. Hace commit."""

    def _crear(apellido: str, armado: date, pagadas: int = 0, cantidad: int = 3):
        estudio = crear_estudio(genes=("GAA",))
        crear_presupuesto(estudio)
        estudio.paciente.usuario.apellido = apellido
        plan = armar_plan(estudio, estudio.paciente.usuario, cantidad, hoy=armado)
        for cuota in plan.cuotas[:pagadas]:
            confirmar_pago(
                cuota,
                mercadopago.id_de_pago_de_prueba(True, cuota.referencia, cuota.importe_ars),
            )
        db.session.commit()
        return plan

    return _crear


@pytest.fixture
def tres_planes(plan_con):
    """Atrasado: 1 pagada y 2 vencidas. Al día: 1 pagada y 2 pendientes. Completo: 3 pagadas."""

    def _crear():
        return (
            plan_con("Atrasado", date(2026, 9, 1), pagadas=1),
            plan_con("Al Día", date(2026, 12, 1), pagadas=1),
            plan_con("Completo", date(2026, 9, 1), pagadas=3),
        )

    return _crear


# --- E47.1 y E47.2: el listado ------------------------------------------------------------------


def test_el_listado_muestra_por_paciente_pagadas_vencidas_pendientes_y_adeudado(app, tres_planes):
    with app.app_context():
        atrasado, al_dia, completo = tres_planes()

        filas = listar_planes(hoy=HOY).items

        assert [fila.plan.id for fila in filas] == [al_dia.id, atrasado.id, completo.id]
        resumenes = {fila.plan.id: fila.resumen for fila in filas}
        assert (
            resumenes[atrasado.id].pagadas,
            resumenes[atrasado.id].vencidas,
            resumenes[atrasado.id].pendientes,
        ) == (1, 2, 0)
        assert resumenes[atrasado.id].adeudado_usd == Decimal("333.34")
        assert (resumenes[al_dia.id].vencidas, resumenes[al_dia.id].pendientes) == (0, 2)
        assert resumenes[completo.id].completo
        assert resumenes[completo.id].adeudado_usd == 0


def test_el_filtro_con_vencidas_deja_solo_los_atrasados(app, tres_planes):
    with app.app_context():
        atrasado, _, _ = tres_planes()

        filas = listar_planes(solo_con_vencidas=True, hoy=HOY).items

        assert [fila.plan.id for fila in filas] == [atrasado.id]


def test_buscar_un_plan_por_dni_o_codigo_del_estudio(app, tres_planes):
    with app.app_context():
        atrasado, al_dia, _ = tres_planes()

        por_dni = listar_planes(busqueda=atrasado.estudio.paciente.dni, hoy=HOY).items
        por_codigo = listar_planes(busqueda=al_dia.estudio.codigo.lower(), hoy=HOY).items

        assert [fila.plan.id for fila in por_dni] == [atrasado.id]
        assert [fila.plan.id for fila in por_codigo] == [al_dia.id]
        assert listar_planes(busqueda="zzz", hoy=HOY).total == 0


# --- flask cuotas demo --------------------------------------------------------------------------


def test_el_plan_de_demo_tiene_3_pagadas_2_vencidas_y_1_pendiente(
    app, crear_estudio, crear_presupuesto
):
    with app.app_context():
        estudio = crear_estudio(genes=("GAA",))
        crear_presupuesto(estudio)

        plan = crear_plan_de_demo(estudio, hoy=HOY)

        estados = [estado(cuota, HOY) for cuota in plan.cuotas]
        assert estados == [EstadoCuota.PAGADA] * 3 + [EstadoCuota.VENCIDA] * 2 + [
            EstadoCuota.PENDIENTE
        ]
        assert [cuota.pagada_en.date() for cuota in plan.cuotas[:3]] == [
            cuota.vencimiento for cuota in plan.cuotas[:3]
        ]
        assert estudio.estado == EstadoEstudio.HABILITADO_TURNO
        assert (
            len(db.session.scalars(sa.select(Pago).where(Pago.estudio_id == estudio.id)).all()) == 3
        )


def test_el_comando_cuotas_demo(app):
    runner = app.test_cli_runner()
    runner.invoke(args=["seeds"])

    resultado = runner.invoke(args=["cuotas", "demo"])

    assert resultado.exit_code == 0, resultado.output
    assert "plan de 6 cuotas, 3 pagadas, 2 vencidas y 1 pendiente" in resultado.output
    with app.app_context():
        assert db.session.scalar(sa.select(sa.func.count()).select_from(PlanDePago)) == 1


# --- Pantallas del administrativo ---------------------------------------------------------------


def test_el_administrativo_consulta_los_planes_y_el_detalle(app, client, tres_planes, login_como):
    with app.app_context():
        atrasado, _, _ = tres_planes()
        plan_id = atrasado.id
    login_como(roles.ADMINISTRATIVO)

    listado = client.get("/cuotas")
    assert listado.status_code == 200
    assert 'href="/cuotas"' in listado.text  # la entrada del menú
    assert "Nombre Atrasado" in listado.text
    assert "Nombre Al Día" in listado.text
    filtrado = client.get("/cuotas", query_string={"vencidas": "1"}).text
    assert "Nombre Atrasado" in filtrado
    assert "Nombre Al Día" not in filtrado

    detalle = client.get(f"/cuotas/planes/{plan_id}")
    assert detalle.status_code == 200
    html = detalle.text
    assert html.count('text-bg-success">Pagada') == 1
    assert html.count('text-bg-danger">Vencida') == 2
    assert "1 pagada, 2 vencidas, 0 pendientes" in html
    assert "Adeuda 333.34 USD" in html


def test_un_plan_inexistente_da_404(client, login_como):
    login_como(roles.ADMINISTRATIVO)

    assert client.get("/cuotas/planes/999999999").status_code == 404


@pytest.mark.parametrize("rol", [roles.PACIENTE, roles.MEDICO_TRATANTE, roles.BIOINFORMATICO])
def test_otros_roles_reciben_403(client, login_como, rol):
    login_como(rol)

    assert client.get("/cuotas").status_code == 403
    assert client.get("/cuotas/planes/1").status_code == 403
