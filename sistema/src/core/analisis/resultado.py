"""Finalizar el análisis e informar el resultado (E34.6 y E35 Informar resultado).

Con las variantes registradas (E34), el sistema calcula el resultado del análisis:

- Por cada patología del análisis (analisis_patologias), el que da Apigen (endpoint 7).
- Para los genes que el médico agregó a mano, positivo si hay una variante patogénica y negativo
  si no (O19): Apigen no los puede evaluar sin una patología.
- El del análisis es el peor de todos, en el orden positivo, portador, negativo. Sin patologías ni
  genes a mano, negativo.

Si el análisis evalúa hallazgos secundarios, los pide a Apigen (endpoint 8) excluyendo las
patologías del análisis. Si no hay variantes patogénicas pero sí alguna VUS o probablemente
patogénica, el análisis lleva fecha de reevaluación a un año (contrato de Apigen).

El PDF lo arma quien llama (el controlador, con la plantilla pdf/resultado.html), para que core no
dependa de Flask. Si Apigen, el PDF o el Storage fallan, no se finaliza nada y el estudio sigue En
análisis. Ninguna función hace commit.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime

import sqlalchemy as sa

from src.core.analisis.modelos import NOMBRES_DE_CLASIFICACION, VarianteEncontrada
from src.core.analisis.servicios import ErrorDeAnalisis
from src.core.analisis.variantes import variantes_registradas
from src.core.auditoria import Accion, Entidad, registrar
from src.core.calendario import ahora as ahora_en_argentina
from src.core.database import db
from src.core.estudios import EstadoEstudio, cambiar_estado
from src.core.estudios.analisis_patologias import AnalisisPatologia
from src.core.estudios.modelos import Analisis, Estudio
from src.core.notificaciones import notificar
from src.core.usuarios import roles
from src.core.usuarios.modelos import Usuario
from src.integraciones import apigen, storage
from src.integraciones.apigen import Clasificacion, ResultadoDiagnostico

# Del peor al mejor: el resultado del análisis es el primero de esta lista que aparezca.
GRAVEDAD = (
    ResultadoDiagnostico.POSITIVO,
    ResultadoDiagnostico.PORTADOR,
    ResultadoDiagnostico.NEGATIVO,
)
NOMBRES_DE_RESULTADO = {
    ResultadoDiagnostico.POSITIVO: "Positivo",
    ResultadoDiagnostico.PORTADOR: "Portador",
    ResultadoDiagnostico.NEGATIVO: "Negativo",
}
CLASIFICACIONES_DE_REEVALUACION = (Clasificacion.VUS, Clasificacion.PROBABLEMENTE_PATOGENICA)


@dataclass(frozen=True)
class ResultadoDePatologia:
    nombre: str
    codigo: str
    resultado: ResultadoDiagnostico

    @property
    def nombre_de_resultado(self) -> str:
        return NOMBRES_DE_RESULTADO[self.resultado]


@dataclass(frozen=True)
class InformeDeResultado:
    """Todo lo que va al PDF del resultado y a la base al finalizar."""

    estudio: Estudio
    analisis: Analisis
    bioinformatico: Usuario
    resultado: ResultadoDiagnostico
    por_patologia: list[ResultadoDePatologia]
    # Resultado de los genes agregados a mano (O19), o None si no hay.
    genes_a_mano: list[str]
    resultado_genes_a_mano: ResultadoDiagnostico | None
    variantes: list[VarianteEncontrada]
    hallazgos: list[apigen.HallazgoSecundario] = field(default_factory=list)
    fecha_reevaluacion: date | None = None
    finalizado_en: datetime | None = None

    @property
    def nombre_de_resultado(self) -> str:
        return NOMBRES_DE_RESULTADO[self.resultado]

    @property
    def nombres_de_clasificacion(self) -> dict[Clasificacion, str]:
        return NOMBRES_DE_CLASIFICACION


def peor(resultados) -> ResultadoDiagnostico:
    """El peor de los resultados (positivo, portador, negativo); negativo si no hay ninguno."""
    presentes = set(resultados)
    return next((r for r in GRAVEDAD if r in presentes), ResultadoDiagnostico.NEGATIVO)


def ids_para_apigen(variantes: list[VarianteEncontrada]) -> list[str]:
    """Las variantes como las pide Apigen: con el gen adelante y repetidas si son homocigotas."""
    return [variante.variante_id for variante in variantes for _ in range(variante.copias)]


def patologias_del_analisis(analisis: Analisis) -> list[AnalisisPatologia]:
    consulta = (
        sa.select(AnalisisPatologia)
        .where(AnalisisPatologia.analisis_id == analisis.id)
        .order_by(AnalisisPatologia.patologia_id)
    )
    return list(db.session.scalars(consulta))


def fecha_de_reevaluacion(variantes: list[VarianteEncontrada], hoy: date) -> date | None:
    """A un año si no hay patogénicas pero sí alguna VUS o probablemente patogénica."""
    clasificaciones = {variante.clasificacion for variante in variantes}
    if Clasificacion.PATOGENICA in clasificaciones:
        return None
    if clasificaciones & set(CLASIFICACIONES_DE_REEVALUACION):
        try:
            return hoy.replace(year=hoy.year + 1)
        except ValueError:  # 29 de febrero
            return hoy.replace(year=hoy.year + 1, day=28)
    return None


def calcular_resultado(
    analisis: Analisis, bioinformatico: Usuario, momento: datetime
) -> InformeDeResultado:
    """E35.1: el resultado del análisis con Apigen, sin guardar nada.

    Lanza ErrorDeIntegracion si Apigen no responde.
    """
    variantes = variantes_registradas(analisis)
    ids = ids_para_apigen(variantes)
    patologias = patologias_del_analisis(analisis)
    por_patologia = [
        ResultadoDePatologia(
            nombre=fila.patologia.nombre,
            codigo=fila.patologia.codigo_apigen,
            resultado=apigen.resultado_diagnostico(fila.patologia.codigo_apigen, ids),
        )
        for fila in patologias
    ]
    genes_a_mano = [gen.gen_simbolo for gen in analisis.genes if gen.agregado_a_mano]
    resultado_genes_a_mano = None
    if genes_a_mano:
        hay_patogenica = any(
            v.gen_simbolo in genes_a_mano and v.clasificacion == Clasificacion.PATOGENICA
            for v in variantes
        )
        resultado_genes_a_mano = (
            ResultadoDiagnostico.POSITIVO if hay_patogenica else ResultadoDiagnostico.NEGATIVO
        )
    hallazgos = []
    if analisis.evalua_hallazgos_secundarios:
        hallazgos = apigen.hallazgos_secundarios(ids, [p.codigo for p in por_patologia])
    resultados = [p.resultado for p in por_patologia]
    if resultado_genes_a_mano is not None:
        resultados.append(resultado_genes_a_mano)
    return InformeDeResultado(
        estudio=analisis.estudio,
        analisis=analisis,
        bioinformatico=bioinformatico,
        resultado=peor(resultados),
        por_patologia=por_patologia,
        genes_a_mano=genes_a_mano,
        resultado_genes_a_mano=resultado_genes_a_mano,
        variantes=variantes,
        hallazgos=hallazgos,
        fecha_reevaluacion=fecha_de_reevaluacion(variantes, momento.date()),
        finalizado_en=momento,
    )


def finalizar(
    analisis: Analisis,
    bioinformatico: Usuario,
    armar_pdf: Callable[[InformeDeResultado], bytes],
    ahora: datetime | None = None,
) -> InformeDeResultado:
    """E34.6 y E35.1 a E35.4: calcula el resultado, guarda el PDF, pasa el estudio a Finalizado y
    avisa al médico tratante y al paciente.

    `armar_pdf` convierte el informe en el PDF del resultado. Lanza ErrorDeAnalisis si quien
    finaliza no es el bioinformático que tomó el estudio o si el estudio no está En análisis, y
    ErrorDeIntegracion si Apigen o el Storage fallan. En los dos casos no cambia nada. No hace
    commit.
    """
    momento = ahora or ahora_en_argentina()
    estudio = analisis.estudio
    if not bioinformatico.tiene_rol(roles.BIOINFORMATICO) or (
        analisis.bioinformatico_id != bioinformatico.id
    ):
        raise ErrorDeAnalisis("Solo el bioinformático que tomó el estudio lo finaliza.")
    if analisis.finalizado_en is not None or estudio.estado != EstadoEstudio.EN_ANALISIS:
        raise ErrorDeAnalisis(
            f"El estudio {estudio.codigo} está {estudio.estado.nombre}: solo se finaliza un "
            "análisis En análisis."
        )

    informe = calcular_resultado(analisis, bioinformatico, momento)
    pdf = armar_pdf(informe)
    ruta = storage.subir(
        f"estudios/{estudio.id}/resultado-{analisis.numero}-{momento:%Y%m%d%H%M%S}.pdf",
        pdf,
        "application/pdf",
    )

    for fila, calculado in zip(
        patologias_del_analisis(analisis), informe.por_patologia, strict=True
    ):
        fila.resultado = calculado.resultado.value
    analisis.resultado = informe.resultado.value
    analisis.resultado_path = ruta
    analisis.finalizado_en = momento
    analisis.fecha_reevaluacion = informe.fecha_reevaluacion
    db.session.flush()
    registrar(
        Entidad.ESTUDIO,
        estudio.id,
        bioinformatico,
        Accion.MODIFICACION,
        {
            "resultado": (None, informe.nombre_de_resultado),
            "fecha_reevaluacion": (None, informe.fecha_reevaluacion),
        },
        detalle=f"Análisis n.° {analisis.numero} finalizado",
    )
    cambiar_estado(estudio, EstadoEstudio.FINALIZADO, bioinformatico)

    link = f"/historial/estudios/{estudio.id}"
    notificar(
        estudio.medico_tratante.usuario,
        f"Resultado del estudio {estudio.codigo}",
        f"Ya está el resultado del estudio {estudio.codigo} de "
        f"{estudio.paciente.usuario.nombre_completo}. Podés descargar el PDF.",
        link,
        estudio=estudio,
    )
    notificar(
        estudio.paciente.usuario,
        "Ya está el resultado de tu estudio",
        f"Ya está el resultado de tu estudio {estudio.codigo}. Podés descargar el PDF; tu médico "
        "tratante también lo recibió.",
        link,
        estudio=estudio,
    )
    return informe