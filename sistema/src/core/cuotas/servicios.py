"""Pagar en cuotas con Mercado Pago (E46, supuestos G24 a G28).

- armar_plan(): el paciente elige 1, 3 o 6 cuotas (y, si tiene, un cupón). El importe final se
  divide en cuotas iguales en USD (la última ajusta los centavos) y cada una se pasa a pesos con
  la cotización del día, que queda fija. La primera vence en el día y las demás, cada mes.
- iniciar_pago(): crea la preferencia de Mercado Pago de la próxima cuota impaga.
- confirmar_pago(): al volver del checkout, consulta el pago a Mercado Pago. La cuota queda
  pagada solo si el pago está aprobado, es de esa cuota y es por su importe (G27). Cada cuota
  pagada es un pago particular con su asiento (E41). Con la primera, se vence el cupón y el
  estudio pasa a Habilitado para turno (G25).
- consultar_pagos(): la tarea que cada 30 minutos busca los pagos que no volvieron del checkout.
- estado() y resumen(): pagada, vencida o pendiente; se calcula, no se guarda (G24).

Ninguna función hace commit: lo decide el controlador o la tarea.
"""

import calendar
import logging
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from src.core.calendario import ahora as ahora_en_argentina
from src.core.cuotas.modelos import CANTIDADES_DE_CUOTAS, Cuota, EstadoCuota, PlanDePago
from src.core.cupones import consumir_cupon
from src.core.database import db
from src.core.estudios import EstadoEstudio, TransicionInvalida, cambiar_estado
from src.core.estudios.modelos import Estudio
from src.core.finanzas.modelos import Pago, TipoAsiento, TipoPago
from src.core.finanzas.servicios import registrar_asiento
from src.core.notificaciones import notificar
from src.core.pagos import ErrorDePago, preparar_pago
from src.core.usuarios.modelos import Usuario
from src.integraciones import mercadopago
from src.integraciones.base import ErrorDeIntegracion
from src.integraciones.mercadopago import PagoMercadoPago, Preferencia

log = logging.getLogger(__name__)

CENTAVOS = Decimal("0.01")


class ErrorDeCuotas(ErrorDePago):
    """No se puede armar el plan o pagar la cuota; el mensaje se muestra al paciente."""


@dataclass(frozen=True)
class ResumenDePlan:
    """E46 y E47: cuántas cuotas están pagadas, vencidas y pendientes, y cuánto se adeuda."""

    pagadas: int
    vencidas: int
    pendientes: int
    pagado_usd: Decimal
    adeudado_usd: Decimal
    # La próxima cuota que se puede pagar, o None si el plan está completo.
    proxima: Cuota | None

    @property
    def completo(self) -> bool:
        return self.proxima is None


@dataclass(frozen=True)
class ResultadoDePago:
    """Lo que pasó al confirmar un pago: si quedó registrado y el mensaje para el paciente."""

    registrado: bool
    mensaje: str


@dataclass
class ConsultaDePagos:
    """Lo que hizo la tarea consultar_pagos."""

    confirmadas: int = 0
    con_error: list[str] = field(default_factory=list)


# --- consultas ----------------------------------------------------------------------------------


def plan_de(estudio: Estudio) -> PlanDePago | None:
    return db.session.scalar(sa.select(PlanDePago).where(PlanDePago.estudio_id == estudio.id))


def buscar_cuota(cuota_id: int) -> Cuota | None:
    return db.session.get(Cuota, cuota_id)


def dividir(total: Decimal, cantidad: int) -> list[Decimal]:
    """G24: cuotas iguales en USD; la última ajusta los centavos."""
    total = Decimal(total)
    base = (total / cantidad).quantize(CENTAVOS, ROUND_DOWN)
    return [base] * (cantidad - 1) + [total - base * (cantidad - 1)]


def vencimientos(desde: date, cantidad: int) -> list[date]:
    """G24: la primera vence `desde` y las demás el mismo día de los meses siguientes. Si el mes
    no tiene ese día, vence el último del mes."""
    fechas = []
    for meses in range(cantidad):
        anio = desde.year + (desde.month - 1 + meses) // 12
        mes = (desde.month - 1 + meses) % 12 + 1
        ultimo = calendar.monthrange(anio, mes)[1]
        fechas.append(date(anio, mes, min(desde.day, ultimo)))
    return fechas


def pesos(importe_usd: Decimal, cotizacion: Decimal) -> Decimal:
    """G26: el importe de la cuota en pesos, con la cotización fija del plan."""
    return (importe_usd * cotizacion).quantize(CENTAVOS, ROUND_HALF_UP)


def estado(cuota: Cuota, hoy: date | None = None) -> EstadoCuota:
    """G24: pagada; vencida si no está pagada y su vencimiento ya pasó; si no, pendiente."""
    if cuota.pagada:
        return EstadoCuota.PAGADA
    hoy = hoy or ahora_en_argentina().date()
    return EstadoCuota.VENCIDA if cuota.vencimiento < hoy else EstadoCuota.PENDIENTE


def proxima_a_pagar(plan: PlanDePago) -> Cuota | None:
    """La primera cuota impaga: las cuotas se pagan en orden."""
    return next((cuota for cuota in plan.cuotas if not cuota.pagada), None)


def resumen(plan: PlanDePago, hoy: date | None = None) -> ResumenDePlan:
    hoy = hoy or ahora_en_argentina().date()
    estados = [estado(cuota, hoy) for cuota in plan.cuotas]
    pagado = sum((c.importe_usd for c in plan.cuotas if c.pagada), Decimal("0.00"))
    return ResumenDePlan(
        pagadas=estados.count(EstadoCuota.PAGADA),
        vencidas=estados.count(EstadoCuota.VENCIDA),
        pendientes=estados.count(EstadoCuota.PENDIENTE),
        pagado_usd=pagado,
        adeudado_usd=plan.total_usd - pagado,
        proxima=proxima_a_pagar(plan),
    )


# --- E46.1 y E46.2: armar el plan ---------------------------------------------------------------


def armar_plan(
    estudio: Estudio,
    paciente: Usuario,
    cantidad: int,
    cupon_codigo: str | None = None,
    *,
    hoy: date | None = None,
) -> PlanDePago:
    """E46.1 y E46.2: arma el plan de cuotas del importe final del estudio.

    El importe final, el cupón y la diferencia de una cobertura parcial siguen las reglas de
    preparar_pago() (E14, E15, E17). El cupón no se vence todavía: se vence al pagar la primera
    cuota (G28). El estudio no cambia de estado.

    Lanza ErrorDeCuotas si la cantidad no es 1, 3 o 6 o si el estudio ya tiene plan, ErrorDePago
    si preparar_pago() lo rechaza y ErrorDeIntegracion si falta la cotización o si el módulo de
    cupones falla. No hace commit.
    """
    if cantidad not in CANTIDADES_DE_CUOTAS:
        raise ErrorDeCuotas("Elegí pagar en 1, 3 o 6 cuotas.")
    # Bloquea el estudio: dos pedidos a la vez no arman dos planes.
    db.session.execute(sa.select(Estudio.id).where(Estudio.id == estudio.id).with_for_update())
    if plan_de(estudio) is not None:
        raise ErrorDeCuotas(f"Ya armaste el plan de cuotas del estudio {estudio.codigo}.")
    preparado = preparar_pago(estudio, paciente, cupon_codigo)
    cotizacion = mercadopago.cotizacion_usd()
    hoy = hoy or ahora_en_argentina().date()

    plan = PlanDePago(
        estudio_id=estudio.id,
        cantidad_cuotas=cantidad,
        total_usd=preparado.final,
        cupon_id=preparado.cupon.id if preparado.cupon is not None else None,
        descuento_usd=preparado.descuento,
        cotizacion_usd=cotizacion,
        armado_por=paciente.id,
    )
    for numero, (importe, vencimiento) in enumerate(
        zip(dividir(preparado.final, cantidad), vencimientos(hoy, cantidad), strict=True), start=1
    ):
        plan.cuotas.append(
            Cuota(
                numero=numero,
                importe_usd=importe,
                importe_ars=pesos(importe, cotizacion),
                vencimiento=vencimiento,
                referencia=f"exoma-{secrets.token_hex(8)}",
            )
        )
    db.session.add(plan)
    db.session.flush()
    return plan


# --- E46.3: pagar una cuota ---------------------------------------------------------------------


def iniciar_pago(cuota: Cuota, paciente: Usuario, url_de_retorno: str) -> Preferencia:
    """E46.3: crea la preferencia de Mercado Pago para pagar la cuota.

    Solo la próxima cuota impaga del paciente del estudio. Antes de la primera, controla que el
    importe del estudio no haya cambiado desde que se armó el plan (por ejemplo, porque después
    pidió la cobertura de su obra social). Lanza ErrorDeCuotas o ErrorDePago si no se puede y
    ErrorDeIntegracion si Mercado Pago falla. No hace commit.
    """
    plan = cuota.plan
    estudio = plan.estudio
    if estudio.paciente.usuario_id != paciente.id:
        raise ErrorDeCuotas("Solo el paciente del estudio paga sus cuotas.")
    if cuota.pagada:
        raise ErrorDeCuotas(f"La cuota {cuota.numero} ya está pagada.")
    proxima = proxima_a_pagar(plan)
    if proxima is not None and proxima.id != cuota.id:
        raise ErrorDeCuotas(f"Primero pagá la cuota {proxima.numero}.")
    if cuota.numero == 1:
        preparado = preparar_pago(estudio, paciente)
        if plan.total_usd + plan.descuento_usd != preparado.final:
            raise ErrorDeCuotas(
                "El importe de tu estudio cambió desde que armaste el plan de cuotas. "
                "Consultá con el laboratorio."
            )
    preferencia = mercadopago.crear_preferencia(
        cuota.referencia,
        f"Cuota {cuota.numero} de {plan.cantidad_cuotas} · Estudio {estudio.codigo}",
        cuota.importe_ars,
        url_de_retorno,
    )
    cuota.mp_preferencia_id = preferencia.id
    db.session.flush()
    return preferencia


# --- E46.4 a E46.6: confirmar el pago -----------------------------------------------------------


def confirmar_pago(
    cuota: Cuota,
    id_de_pago: str,
    usuario: Usuario | None = None,
    ahora: datetime | None = None,
) -> ResultadoDePago:
    """E46.4 a E46.6: consulta el pago a Mercado Pago y, si corresponde, marca la cuota pagada.

    `usuario` es el paciente que vuelve del checkout, o None si confirma la tarea. Un pago
    rechazado, de otra cuota o por otro importe no se registra (G27); tampoco un segundo pago de
    una cuota ya pagada. Lanza ErrorDeIntegracion si Mercado Pago o el módulo de cupones fallan:
    el controlador hace rollback y la tarea lo vuelve a intentar. No hace commit.
    """
    cuota = _bloquear(cuota)
    id_de_pago = str(id_de_pago or "").strip()
    if cuota.pagada:
        if cuota.mp_pago_id == id_de_pago:
            return ResultadoDePago(
                True, f"El pago de la cuota {cuota.numero} ya estaba registrado."
            )
        return ResultadoDePago(
            False, f"La cuota {cuota.numero} ya estaba pagada: este pago no se registró."
        )
    pago_mp = mercadopago.buscar_pago(id_de_pago)
    return confirmar_con(cuota, pago_mp, usuario, ahora)


def consultar_pagos() -> ConsultaDePagos:
    """G27: busca en Mercado Pago los pagos aprobados de las cuotas impagas que ya fueron al
    checkout, por si el paciente no volvió al sitio. Cada cuota va en su propio punto de guardado:
    si falla una, se siguen las demás. Corre cada 30 minutos (tarea pagos_mercado_pago)."""
    consulta = ConsultaDePagos()
    impagas = db.session.scalars(
        sa.select(Cuota)
        .where(Cuota.pago_id.is_(None), Cuota.mp_preferencia_id.is_not(None))
        .order_by(Cuota.id)
    ).all()
    for cuota in impagas:
        try:
            with db.session.begin_nested():
                for pago_mp in mercadopago.pagos_de(cuota.referencia):
                    if pago_mp.aprobado and confirmar_con(cuota, pago_mp).registrado:
                        consulta.confirmadas += 1
                        break
        except (ErrorDeIntegracion, ErrorDePago, TransicionInvalida) as error:
            log.warning("No se pudo confirmar el pago de la cuota %s: %s", cuota.referencia, error)
            consulta.con_error.append(cuota.referencia)
    return consulta


def _bloquear(cuota: Cuota) -> Cuota:
    """Bloquea la cuota y la relee: la vuelta del checkout y la tarea no la confirman dos veces."""
    db.session.execute(sa.select(Cuota.id).where(Cuota.id == cuota.id).with_for_update())
    db.session.refresh(cuota)
    return cuota


def _motivo_de_rechazo(pago_mp: PagoMercadoPago, cuota: Cuota) -> str | None:
    if not pago_mp.aprobado:
        return f"Mercado Pago no aprobó el pago de la cuota {cuota.numero} ({pago_mp.estado})."
    if pago_mp.referencia != cuota.referencia:
        return f"Ese pago no es de la cuota {cuota.numero}."
    if pago_mp.moneda != mercadopago.MONEDA or pago_mp.importe != cuota.importe_ars:
        return (
            f"Ese pago no es por el importe de la cuota {cuota.numero} "
            f"({cuota.importe_ars} ARS): no se registró."
        )
    return None


def confirmar_con(
    cuota: Cuota,
    pago_mp: PagoMercadoPago,
    usuario: Usuario | None = None,
    ahora: datetime | None = None,
) -> ResultadoDePago:
    """Confirma la cuota con un pago ya consultado a Mercado Pago (la tarea y la demo lo usan).

    Las mismas reglas que confirmar_pago() (G27). No hace commit.
    """
    motivo = _motivo_de_rechazo(pago_mp, cuota)
    if motivo is not None:
        return ResultadoDePago(False, motivo)
    otra = db.session.scalar(sa.select(Cuota.id).where(Cuota.mp_pago_id == pago_mp.id))
    if otra is not None:
        return ResultadoDePago(False, "Ese pago ya se registró en otra cuota.")
    primera = _registrar(cuota, pago_mp, usuario, ahora or ahora_en_argentina())
    plan = cuota.plan
    mensaje = f"Pagaste la cuota {cuota.numero} de {plan.cantidad_cuotas}."
    if primera:
        mensaje += " Ya podés sacar tu turno de extracción."
    elif proxima_a_pagar(plan) is None:
        mensaje += " Completaste el plan de cuotas."
    return ResultadoDePago(True, mensaje)


def _registrar(
    cuota: Cuota, pago_mp: PagoMercadoPago, usuario: Usuario | None, momento: datetime
) -> bool:
    """Registra el pago de la cuota (E41) y, si es la primera, vence el cupón y habilita el turno.
    Devuelve True si era la primera cuota pagada."""
    plan = cuota.plan
    estudio = plan.estudio
    primera = not any(otra.pagada for otra in plan.cuotas if otra.id != cuota.id)
    pago = Pago(
        estudio_id=estudio.id,
        tipo=TipoPago.PARTICULAR,
        importe_usd=cuota.importe_usd,
        cupon_id=plan.cupon_id if primera else None,
        descuento_usd=plan.descuento_usd if primera else Decimal("0.00"),
    )
    db.session.add(pago)
    db.session.flush()
    registrar_asiento(TipoAsiento.PAGO_PARTICULAR, estudio, cuota.importe_usd, pago=pago)
    cuota.pago_id = pago.id
    cuota.mp_pago_id = pago_mp.id
    cuota.pagada_en = momento
    db.session.flush()

    link = f"/estudios/{estudio.id}/cuotas"
    paciente = estudio.paciente.usuario
    total = plan.cantidad_cuotas
    if primera:
        if plan.cupon is not None:
            registrar_asiento(TipoAsiento.DESCUENTO_CUPON, estudio, plan.descuento_usd, pago=pago)
            consumir_cupon(plan.cupon)
        cambiar_estado(estudio, EstadoEstudio.HABILITADO_TURNO, usuario)
        resto = " Las demás cuotas vencen una por mes." if total > 1 else ""
        notificar(
            paciente,
            "Pago registrado",
            f"Recibimos el pago de la cuota 1 de {total} de tu estudio {estudio.codigo}. "
            f"Ya podés sacar tu turno de extracción.{resto}",
            link,
            estudio=estudio,
        )
    else:
        completo = " Completaste el plan de cuotas." if proxima_a_pagar(plan) is None else ""
        notificar(
            paciente,
            "Pago de cuota registrado",
            f"Recibimos el pago de la cuota {cuota.numero} de {total} de tu estudio "
            f"{estudio.codigo}.{completo}",
            link,
            estudio=estudio,
        )
    return primera
