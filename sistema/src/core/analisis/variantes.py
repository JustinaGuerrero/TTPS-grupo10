"""Registrar las variantes encontradas en un análisis (E34 Registrar variante).

El bioinformático que tomó el estudio elige un gen del análisis (o de la lista ACMG de hallazgos
secundarios, si el análisis los evalúa), ve las variantes conocidas de ese gen en Apigen y
registra la que encontró. La clasificación se copia de Apigen al registrarla. Finalizar el
análisis y calcular el resultado es de E35.

Ninguna función hace commit: lo decide el controlador.
"""

from dataclasses import dataclass

import sqlalchemy as sa

from src.core.analisis.modelos import NOMBRES_DE_CLASIFICACION, VarianteEncontrada
from src.core.analisis.servicios import ErrorDeAnalisis
from src.core.auditoria import Accion, Entidad, registrar
from src.core.database import db
from src.core.estudios import EstadoEstudio
from src.core.estudios.modelos import Analisis
from src.core.usuarios import roles
from src.core.usuarios.modelos import Usuario
from src.integraciones import apigen

VARIANTES_POR_PAGINA = 50


@dataclass(frozen=True)
class GenDelAnalisis:
    """Un gen en el que el bioinformático puede registrar variantes."""

    simbolo: str
    # True si no es un gen del análisis sino de la lista ACMG (hallazgos secundarios).
    hallazgo_secundario: bool = False
    # True si lo agregó a mano el médico tratante (O19).
    agregado_a_mano: bool = False
    # Condición de la lista ACMG, solo para los hallazgos secundarios.
    condicion: str | None = None


def analisis_del_bioinformatico(analisis_id: int, bioinformatico: Usuario) -> Analisis | None:
    """El análisis si lo tomó este bioinformático y no está finalizado; si no, None (404)."""
    analisis = db.session.get(Analisis, analisis_id)
    if (
        analisis is None
        or analisis.bioinformatico_id != bioinformatico.id
        or analisis.finalizado_en is not None
    ):
        return None
    return analisis


def genes_propios(analisis: Analisis) -> list[GenDelAnalisis]:
    """Los genes del análisis, sin consultar a Apigen."""
    return [
        GenDelAnalisis(gen.gen_simbolo, agregado_a_mano=gen.agregado_a_mano)
        for gen in analisis.genes
    ]


def genes_del_analisis(analisis: Analisis) -> list[GenDelAnalisis]:
    """E34.1 y E34.5: los genes del análisis y, si evalúa hallazgos secundarios, los de la lista
    ACMG de Apigen (endpoint 4) que no estén ya en el análisis.

    Lanza ErrorDeIntegracion si hay que consultar a Apigen y no responde.
    """
    propios = genes_propios(analisis)
    if not analisis.evalua_hallazgos_secundarios:
        return propios
    ya_estan = {gen.simbolo for gen in propios}
    acmg = [
        GenDelAnalisis(gen.gen, hallazgo_secundario=True, condicion=gen.condicion)
        for gen in apigen.genes_hallazgos_secundarios()
        if gen.gen not in ya_estan
    ]
    return propios + acmg


def gen_del_analisis(analisis: Analisis, simbolo: str) -> GenDelAnalisis | None:
    """El gen, si se pueden registrar variantes en él en este análisis; si no, None."""
    simbolo = (simbolo or "").strip().upper()
    for gen in genes_propios(analisis):
        if gen.simbolo == simbolo:
            return gen
    if analisis.evalua_hallazgos_secundarios:
        for gen in genes_del_analisis(analisis):
            if gen.simbolo == simbolo:
                return gen
    return None


def variantes_de(
    simbolo: str, texto: str | None = None, desde: int = 0
) -> apigen.PaginaDeVariantes:
    """E34.2: las variantes conocidas del gen según Apigen (endpoint 5), de a 50."""
    return apigen.variantes_de_gen(
        simbolo, texto=texto, limite=VARIANTES_POR_PAGINA, desde=max(desde, 0)
    )


def variantes_registradas(analisis: Analisis) -> list[VarianteEncontrada]:
    """Las variantes registradas en el análisis, por gen y en el orden en que se registraron."""
    consulta = (
        sa.select(VarianteEncontrada)
        .where(VarianteEncontrada.analisis_id == analisis.id)
        .order_by(VarianteEncontrada.gen_simbolo, VarianteEncontrada.id)
    )
    return list(db.session.scalars(consulta))


def registrar_variante(
    analisis: Analisis, variante_id: str, copias: int, bioinformatico: Usuario
) -> VarianteEncontrada:
    """E34.3 y E34.4: registra la variante que el bioinformático encontró, con la clasificación
    que le da Apigen.

    `variante_id` es el identificador de Apigen con el gen adelante ("GAA:c.-32-13T>G") y
    `copias` es 1, o 2 si es homocigota. Lanza ErrorDeAnalisis si quien registra no es el
    bioinformático que tomó el estudio, si el estudio no está En análisis, si el gen no es del
    análisis (ni de hallazgos secundarios, cuando se evalúan), si Apigen no conoce la variante en
    ese gen, si ya está registrada o si las copias no son 1 o 2. Lanza ErrorDeIntegracion si
    Apigen no responde. No hace commit.
    """
    estudio = analisis.estudio
    if not bioinformatico.tiene_rol(roles.BIOINFORMATICO) or (
        analisis.bioinformatico_id != bioinformatico.id
    ):
        raise ErrorDeAnalisis("Solo el bioinformático que tomó el estudio registra sus variantes.")
    if analisis.finalizado_en is not None or estudio.estado != EstadoEstudio.EN_ANALISIS:
        raise ErrorDeAnalisis(
            f"El estudio {estudio.codigo} está {estudio.estado.nombre}: las variantes se "
            "registran con el estudio En análisis."
        )
    if copias not in (1, 2):
        raise ErrorDeAnalisis("Las copias son 1, o 2 si la variante es homocigota.")

    variante_id = (variante_id or "").strip()
    simbolo, separador, hgvs = variante_id.partition(":")
    simbolo = simbolo.strip().upper()
    if not separador or not simbolo or not hgvs.strip():
        raise ErrorDeAnalisis(
            "La variante va con el identificador de Apigen, con el gen adelante "
            "(por ejemplo GAA:c.-32-13T>G)."
        )
    variante_id = f"{simbolo}:{hgvs.strip()}"

    gen = gen_del_analisis(analisis, simbolo)
    if gen is None:
        raise ErrorDeAnalisis(
            f"El gen {simbolo} no está en el análisis del estudio {estudio.codigo}"
            + (
                " ni en la lista de hallazgos secundarios."
                if analisis.evalua_hallazgos_secundarios
                else "."
            )
        )
    repetida = db.session.scalar(
        sa.select(VarianteEncontrada.id).where(
            VarianteEncontrada.analisis_id == analisis.id,
            VarianteEncontrada.variante_id == variante_id,
        )
    )
    if repetida is not None:
        raise ErrorDeAnalisis(f"La variante {variante_id} ya está registrada en este análisis.")

    # Apigen busca dentro del nombre HGVS; de lo que devuelve, vale solo el identificador exacto.
    pagina = apigen.variantes_de_gen(
        simbolo, texto=hgvs.strip(), limite=apigen.LIMITE_MAXIMO_DE_VARIANTES
    )
    conocida = next((v for v in pagina.variantes if v.id == variante_id), None)
    if conocida is None:
        raise ErrorDeAnalisis(
            f"{variante_id} no es una variante conocida del gen {simbolo} según Apigen."
        )

    variante = VarianteEncontrada(
        analisis_id=analisis.id,
        variante_id=variante_id,
        gen_simbolo=simbolo,
        clasificacion=conocida.clasificacion,
        copias=copias,
        es_hallazgo_secundario=gen.hallazgo_secundario,
        registrada_por=bioinformatico.id,
    )
    db.session.add(variante)
    db.session.flush()
    clasificacion = NOMBRES_DE_CLASIFICACION[conocida.clasificacion]
    cantidad = "1 copia" if copias == 1 else "2 copias"
    registrar(
        Entidad.ESTUDIO,
        estudio.id,
        bioinformatico,
        Accion.MODIFICACION,
        {"variante": (None, f"{variante_id} · {clasificacion} · {cantidad}")},
        detalle="Hallazgo secundario" if gen.hallazgo_secundario else None,
    )
    return variante