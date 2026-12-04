"""Modelo de la variante encontrada (E34). Mapea la tabla variantes_encontradas.

El modelo Analisis está en core/estudios, junto al estudio.
"""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.database import Base, enum_de_texto
from src.core.estudios.modelos import Analisis
from src.core.usuarios.modelos import Usuario
from src.integraciones.apigen import Clasificacion

NOMBRES_DE_CLASIFICACION = {
    Clasificacion.PATOGENICA: "Patogénica",
    Clasificacion.PROBABLEMENTE_PATOGENICA: "Probablemente patogénica",
    Clasificacion.VUS: "VUS",
    Clasificacion.BENIGNA: "Benigna",
}


class VarianteEncontrada(Base):
    """Variante que el bioinformático encontró en un gen del análisis, o de hallazgos
    secundarios. Una vez por análisis; la clasificación es la de Apigen al registrarla."""

    __tablename__ = "variantes_encontradas"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=True), primary_key=True)
    analisis_id: Mapped[int] = mapped_column(sa.ForeignKey("analisis.id"))
    analisis: Mapped[Analisis] = relationship()
    variante_id: Mapped[str]
    gen_simbolo: Mapped[str]
    clasificacion: Mapped[Clasificacion] = mapped_column(enum_de_texto(Clasificacion))
    copias: Mapped[int] = mapped_column(sa.SmallInteger)
    es_hallazgo_secundario: Mapped[bool]
    registrada_por: Mapped[int] = mapped_column(sa.ForeignKey("usuarios.id"))
    bioinformatico: Mapped[Usuario] = relationship()
    registrada_en: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )

    @property
    def hgvs_c(self) -> str:
        """El nombre HGVS sin el gen adelante: "c.-32-13T>G"."""
        return self.variante_id.split(":", 1)[1]

    @property
    def nombre_de_clasificacion(self) -> str:
        return NOMBRES_DE_CLASIFICACION[self.clasificacion]

    def __repr__(self) -> str:
        return f"<VarianteEncontrada {self.analisis_id} {self.variante_id}>"