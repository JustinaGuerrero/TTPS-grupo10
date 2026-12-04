"""Modelo de los accesos a la historia clínica (E48, G29)."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.database import Base
from src.core.pacientes.modelos import Paciente
from src.core.usuarios.modelos import Medico, Usuario


class AccesoHistoriaClinica(Base):
    """Un médico tratante al que el paciente le dio acceso a su historia clínica.

    El médico tratante del paciente la ve siempre y no lleva fila. Un acceso por paciente y médico,
    y no se quita.
    """

    __tablename__ = "accesos_historia_clinica"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    paciente_id: Mapped[int] = mapped_column(sa.ForeignKey("pacientes.id", ondelete="RESTRICT"))
    paciente: Mapped[Paciente] = relationship()
    medico_id: Mapped[int] = mapped_column(sa.ForeignKey("medicos.usuario_id", ondelete="RESTRICT"))
    medico: Mapped[Medico] = relationship()
    dado_por_id: Mapped[int] = mapped_column(
        "dado_por", sa.ForeignKey("usuarios.id", ondelete="RESTRICT")
    )
    dado_por: Mapped[Usuario] = relationship()
    dado_en: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )

    def __repr__(self) -> str:
        return f"<AccesoHistoriaClinica paciente={self.paciente_id} medico={self.medico_id}>"
