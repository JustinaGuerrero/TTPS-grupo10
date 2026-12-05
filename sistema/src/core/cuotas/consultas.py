"""Consultar cuotas (E47), del administrativo, y el plan de demo (`flask cuotas demo`).

- listar_planes(): los planes de cuotas por paciente, con cuántas cuotas están pagadas, vencidas y
  pendientes y cuánto se adeuda. El filtro «con vencidas» deja solo los planes con alguna cuota
  vencida. El estado de cada cuota se calcula con la fecha (G24).
- buscar_plan(): un plan con sus cuotas, para el detalle.
- crear_plan_de_demo(): un paciente con un plan de 6 cuotas, 3 pagadas, 2 vencidas y 1 pendiente.

Solo crear_plan_de_demo() escribe, y no hace commit.
"""

import dataclasses
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import contains_eager, selectinload

from src.core.calendario import ZONA_HORARIA
from src.core.calendario import ahora as ahora_en_argentina
from src.core.cuotas.modelos import Cuota, PlanDePago
from src.core.cuotas.servicios import ResumenDePlan, armar_plan, confirmar_con, resumen
from src.core.database import db
from src.core.estudios.modelos import Estudio
from src.core.pacientes.modelos import Paciente
from src.core.paginacion import Pagina, paginar
from src.core.usuarios.modelos import Usuario
from src.integraciones.mercadopago import APROBADO, MONEDA, PagoMercadoPago

PLANES_POR_PAGINA = 20
# La demo arma el plan hace 125 días: así las cuotas 1 a 5 ya vencieron y la 6 todavía no.
DIAS_DEL_PLAN_DE_DEMO = 125
CUOTAS_PAGADAS_EN_LA_DEMO = 3


@dataclass(frozen=True)
class FilaDePlan:
    """E47.2: un plan de cuotas con su resumen."""

    plan: PlanDePago
    resumen: ResumenDePlan

    @property
    def estudio(self) -> Estudio:
        return self.plan.estudio

    @property
    def paciente(self) -> Paciente:
        return self.plan.estudio.paciente


def listar_planes(
    *,
    solo_con_vencidas: bool = False,
    busqueda: str = "",
    pagina: int = 1,
    hoy: date | None = None,
) -> Pagina[FilaDePlan]:
    """E47.1 y E47.2: los planes de cuotas, por apellido y nombre del paciente.

    `busqueda` filtra por nombre, apellido, DNI o código del estudio.
    """
    hoy = hoy or ahora_en_argentina().date()
    consulta = (
        sa.select(PlanDePago)
        .join(PlanDePago.estudio)
        .join(Estudio.paciente)
        .join(Paciente.usuario)
        .options(
            contains_eager(PlanDePago.estudio)
            .contains_eager(Estudio.paciente)
            .contains_eager(Paciente.usuario),
            selectinload(PlanDePago.cuotas),
        )
        .order_by(sa.func.lower(Usuario.apellido), sa.func.lower(Usuario.nombre), PlanDePago.id)
    )
    if solo_con_vencidas:
        consulta = consulta.where(
            sa.exists().where(
                Cuota.plan_id == PlanDePago.id,
                Cuota.pago_id.is_(None),
                Cuota.vencimiento < hoy,
            )
        )
    texto = (busqueda or "").strip()
    if texto:
        patron = f"%{_escapar(texto)}%"
        consulta = consulta.where(
            sa.or_(
                Paciente.dni.ilike(patron, escape="\\"),
                Estudio.codigo.ilike(patron, escape="\\"),
                sa.func.concat(Usuario.nombre, " ", Usuario.apellido).ilike(patron, escape="\\"),
                sa.func.concat(Usuario.apellido, " ", Usuario.nombre).ilike(patron, escape="\\"),
            )
        )
    planes = paginar(consulta, pagina, PLANES_POR_PAGINA)
    return dataclasses.replace(
        planes, items=[FilaDePlan(plan, resumen(plan, hoy)) for plan in planes.items]
    )


def buscar_plan(plan_id: int) -> PlanDePago | None:
    """E47.3 y E47.4: el plan con sus cuotas."""
    consulta = (
        sa.select(PlanDePago)
        .where(PlanDePago.id == plan_id)
        .options(selectinload(PlanDePago.cuotas))
    )
    return db.session.scalars(consulta).one_or_none()


def crear_plan_de_demo(estudio: Estudio, hoy: date | None = None) -> PlanDePago:
    """`flask cuotas demo`: arma un plan de 6 cuotas del estudio Presupuestado, como si el paciente
    lo hubiera armado hace 125 días, y registra pagadas las 3 primeras el día de su vencimiento.
    Quedan 2 vencidas y 1 pendiente. Los pagos no pasan por Mercado Pago. No hace commit."""
    hoy = hoy or ahora_en_argentina().date()
    armado = hoy - timedelta(days=DIAS_DEL_PLAN_DE_DEMO)
    plan = armar_plan(estudio, estudio.paciente.usuario, 6, hoy=armado)
    plan.armado_en = datetime.combine(armado, time(10, 0), tzinfo=ZONA_HORARIA)
    for cuota in plan.cuotas[:CUOTAS_PAGADAS_EN_LA_DEMO]:
        pago = PagoMercadoPago(
            id=f"demo-{cuota.referencia}",
            estado=APROBADO,
            referencia=cuota.referencia,
            importe=cuota.importe_ars,
            moneda=MONEDA,
        )
        momento = datetime.combine(cuota.vencimiento, time(12, 0), tzinfo=ZONA_HORARIA)
        confirmar_con(cuota, pago, ahora=momento)
    db.session.flush()
    return plan


def _escapar(texto: str) -> str:
    """El texto para un LIKE: \\, % y _ se buscan como caracteres, no como comodines."""
    return texto.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
