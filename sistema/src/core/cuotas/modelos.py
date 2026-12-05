"""Modelos del plan de cuotas y de las cuotas (E46, G24 a G28)."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.cupones import Cupon
from src.core.database import Base
from src.core.estudios.modelos import Estudio
from src.core.finanzas.modelos import Pago

CANTIDADES_DE_CUOTAS = (1, 3, 6)


class EstadoCuota(StrEnum):
    """G24: no se guarda, se calcula con la fecha."""

    PAGADA = "pagada"
    VENCIDA = "vencida"
    PENDIENTE = "pendiente"

    @property
    def nombre(self) -> str:
        return {"pagada": "Pagada", "vencida": "Vencida", "pendiente": "Pendiente"}[self.value]


class PlanDePago(Base):
    """El importe final del estudio dividido en 1, 3 o 6 cuotas. Uno por estudio (G25)."""

    __tablename__ = "planes_de_pago"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    estudio_id: Mapped[int] = mapped_column(sa.ForeignKey("estudios.id"), unique=True)
    estudio: Mapped[Estudio] = relationship()
    cantidad_cuotas: Mapped[int] = mapped_column(sa.SmallInteger)
    # Lo que paga el paciente: el presupuesto menos el cupón, o la diferencia de la cobertura.
    total_usd: Mapped[Decimal] = mapped_column(sa.Numeric(10, 2))
    cupon_id: Mapped[int | None] = mapped_column(sa.ForeignKey("cupones.id"), unique=True)
    cupon: Mapped[Cupon | None] = relationship()
    descuento_usd: Mapped[Decimal] = mapped_column(sa.Numeric(10, 2), server_default="0")
    # Pesos por dólar del día en que se armó el plan (G26).
    cotizacion_usd: Mapped[Decimal] = mapped_column(sa.Numeric(12, 2))
    armado_por: Mapped[int] = mapped_column(sa.ForeignKey("usuarios.id"))
    armado_en: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    cuotas: Mapped[list["Cuota"]] = relationship(
        back_populates="plan", order_by="Cuota.numero", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<PlanDePago estudio {self.estudio_id} {self.cantidad_cuotas} cuotas>"


class Cuota(Base):
    """Una cuota del plan. Se paga aparte en Mercado Pago, en pesos."""

    __tablename__ = "cuotas"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    plan_id: Mapped[int] = mapped_column(sa.ForeignKey("planes_de_pago.id"))
    plan: Mapped[PlanDePago] = relationship(back_populates="cuotas")
    numero: Mapped[int] = mapped_column(sa.SmallInteger)
    importe_usd: Mapped[Decimal] = mapped_column(sa.Numeric(10, 2))
    importe_ars: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    vencimiento: Mapped[date] = mapped_column(sa.Date)
    # external_reference del pago en Mercado Pago.
    referencia: Mapped[str] = mapped_column(unique=True)
    mp_preferencia_id: Mapped[str | None]
    mp_pago_id: Mapped[str | None] = mapped_column(unique=True)
    pago_id: Mapped[int | None] = mapped_column(sa.ForeignKey("pagos.id"), unique=True)
    pago: Mapped[Pago | None] = relationship()
    pagada_en: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))

    @property
    def pagada(self) -> bool:
        return self.pago_id is not None

    def __repr__(self) -> str:
        return f"<Cuota {self.numero} del plan {self.plan_id} {self.importe_usd} USD>"
