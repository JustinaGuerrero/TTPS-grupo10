"""Sugerencia de patología del CDSS y su estrategia (E44 Sugerir patología con el CDSS, G20;
E45 Elegir la estrategia del CDSS, G23).

Mientras el médico tratante carga los síntomas en el alta del paciente, el sistema le manda al
CDSS (módulo 4) solo los códigos SNOMED y le muestra la patología sugerida, para que la agregue al
diagnóstico presuntivo si quiere. Si ningún síntoma es cardinal, el CDSS responde «No compatible
con patologías lisosomales».

El CDSS sugiere, no valida: el diagnóstico presuntivo se sigue validando con la regla de E08
(core/patologias/validacion.py) al guardar el alta, y el alta no depende del CDSS.

El gerente médico consulta la estrategia vigente y elige otra (E45). La estrategia se guarda en
el módulo, no en la base del sistema (G23): al CDSS solo va la estrategia.

Con USE_MOCKS=1, simular() hace de CDSS con las patologías activas del sistema (las de los
seeds), con las mismas tres estrategias del módulo y la estrategia simulada que eligió el gerente
(empieza en ESTRATEGIA_SIMULADA). Nada de este módulo escribe en la base.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from src.core.patologias import listar_patologias
from src.core.patologias.modelos import Patologia
from src.core.usuarios import roles
from src.core.usuarios.modelos import Usuario
from src.integraciones import cdss
from src.integraciones.cdss import (
    ESTRATEGIA_INICIAL_SIMULADA,
    MAYOR_CANTIDAD_CARDINALES,
    MAYOR_CANTIDAD_SINTOMAS,
    MENOR_DIFERENCIA,
    NO_COMPATIBLE,
    PatologiaCdss,
    RespuestaCdss,
)

# La estrategia que usa el simulador (USE_MOCKS=1) hasta que el gerente médico elija otra (E45).
ESTRATEGIA_SIMULADA = ESTRATEGIA_INICIAL_SIMULADA
# Cuántas patologías muestra el ranking, como el CDSS.
TAMANO_DEL_RANKING = 3


class ErrorDeEstrategia(ValueError):
    """E45: el cambio de estrategia no es válido. El mensaje se muestra tal cual."""


@dataclass(frozen=True)
class EstrategiaDelCdss:
    codigo: str
    nombre: str
    explicacion: str


# E45.2: las tres estrategias del CDSS, para la pantalla del gerente médico.
OPCIONES_DE_ESTRATEGIA = (
    EstrategiaDelCdss(
        MAYOR_CANTIDAD_SINTOMAS,
        "Más síntomas en común",
        "Sugiere la patología que comparte más síntomas con el paciente, cardinales o no.",
    ),
    EstrategiaDelCdss(
        MAYOR_CANTIDAD_CARDINALES,
        "Más síntomas cardinales en común",
        "Sugiere la patología con más síntomas cardinales coincidentes con los del paciente.",
    ),
    EstrategiaDelCdss(
        MENOR_DIFERENCIA,
        "Menor diferencia",
        "Sugiere la patología a la que le faltan menos síntomas respecto de los del paciente.",
    ),
)


def nombre_de_estrategia(codigo: str | None) -> str | None:
    """El nombre para mostrar de una estrategia, o el código si el sistema no la conoce."""
    for opcion in OPCIONES_DE_ESTRATEGIA:
        if opcion.codigo == codigo:
            return opcion.nombre
    return codigo


def estrategia_vigente() -> str:
    """E45.1: la estrategia vigente, consultada al CDSS (G23).

    Lanza ErrorDeIntegracion si el CDSS no responde.
    """
    return cdss.estrategia()


def cambiar_estrategia(estrategia: str, gerente: Usuario) -> str:
    """E45.2 y E45.3: informa al CDSS la estrategia que eligió el gerente médico.

    Lanza ErrorDeEstrategia si quien la cambia no es gerente médico o si la estrategia no es una
    de las tres (en ese caso no llama al CDSS), y ErrorDeIntegracion si el CDSS no responde.
    No escribe en la base: la estrategia vive en el módulo.
    """
    if not gerente.tiene_rol(roles.GERENTE_MEDICO):
        raise ErrorDeEstrategia("Solo un gerente médico puede cambiar la estrategia del CDSS.")
    elegida = (estrategia or "").strip()
    if elegida not in cdss.ESTRATEGIAS:
        raise ErrorDeEstrategia("Elegí una de las tres estrategias del CDSS.")
    return cdss.cambiar_estrategia(elegida)


@dataclass(frozen=True)
class PatologiaSugerida:
    """Una patología que devolvió el CDSS, con la patología activa del sistema que le
    corresponde (None si no coincide con ninguna: se muestra sin botón para agregarla)."""

    nombre: str
    patologia_id: int | None


@dataclass(frozen=True)
class Sugerencia:
    """E44.3 y E44.4: lo que se le muestra al médico."""

    compatible: bool
    patologias: list[PatologiaSugerida]
    ranking: list[PatologiaSugerida]
    mensaje: str | None
    estrategia: str | None

    def como_json(self) -> dict:
        def fila(patologia: PatologiaSugerida) -> dict:
            return {"nombre": patologia.nombre, "id": patologia.patologia_id}

        return {
            "compatible": self.compatible,
            "patologias": [fila(p) for p in self.patologias],
            "ranking": [fila(p) for p in self.ranking],
            "mensaje": self.mensaje,
            "estrategia": self.estrategia,
        }


def sugerir(codigos_snomed: Iterable[str]) -> Sugerencia | None:
    """E44.2 a E44.4: la sugerencia del CDSS para los síntomas, o None si no hay síntomas.

    Lanza ErrorDeIntegracion si el CDSS no responde: el formulario sigue sin sugerencia.
    """
    codigos = list(dict.fromkeys(c.strip() for c in codigos_snomed if c and c.strip()))
    if not codigos:
        return None
    respuesta = cdss.sugerir(codigos, simulador=simular)
    activas = listar_patologias(solo_activas=True)
    mensaje = respuesta.mensaje or (None if respuesta.compatible else NO_COMPATIBLE)
    return Sugerencia(
        compatible=respuesta.compatible,
        patologias=[_del_sistema(p, activas) for p in respuesta.patologias],
        ranking=[_del_sistema(p, activas) for p in respuesta.ranking],
        mensaje=mensaje,
        estrategia=respuesta.estrategia,
    )


def simular(sintomas: list[str], estrategia: str | None = None) -> RespuestaCdss:
    """Hace de CDSS (USE_MOCKS=1) con las patologías activas del sistema.

    Sin estrategia, usa la simulada que eligió el gerente médico (E45).

    Primero valida que haya algún síntoma cardinal de alguna patología. Después compiten las
    patologías que tienen algún síntoma en común con el paciente:
    - MAYOR_CANTIDAD_SINTOMAS: la de más síntomas en común.
    - MAYOR_CANTIDAD_CARDINALES: la de más cardinales en común.
    - MENOR_DIFERENCIA: a la que le faltan menos síntomas.
    Si empatan, sugiere todas las empatadas.
    """
    if estrategia is None:
        estrategia = cdss.estrategia_simulada()
    if estrategia not in cdss.ESTRATEGIAS:
        raise ValueError(f"Estrategia desconocida: {estrategia}")
    presentes = set(sintomas)
    candidatas = []
    for patologia in listar_patologias(solo_activas=True):
        todos = {s.termino_codigo for s in patologia.sintomas}
        cardinales = {s.termino_codigo for s in patologia.sintomas if s.es_cardinal}
        candidatas.append(
            _Candidata(
                patologia=patologia,
                cardinales=len(cardinales & presentes),
                sintomas=len(todos & presentes),
                faltan=len(todos - presentes),
            )
        )
    if not any(c.cardinales for c in candidatas):
        return RespuestaCdss(compatible=False, estrategia=estrategia, mensaje=NO_COMPATIBLE)
    puntaje = {
        MAYOR_CANTIDAD_SINTOMAS: lambda c: c.sintomas,
        MAYOR_CANTIDAD_CARDINALES: lambda c: c.cardinales,
        MENOR_DIFERENCIA: lambda c: -c.faltan,
    }[estrategia]
    con_algo = [c for c in candidatas if c.sintomas]
    mejor = max(puntaje(c) for c in con_algo)
    ordenadas = sorted(
        con_algo, key=lambda c: (puntaje(c), c.cardinales, c.sintomas, -c.faltan), reverse=True
    )
    return RespuestaCdss(
        compatible=True,
        patologias=[c.como_cdss() for c in ordenadas if puntaje(c) == mejor],
        ranking=[c.como_cdss() for c in ordenadas[:TAMANO_DEL_RANKING]],
        estrategia=estrategia,
    )


@dataclass(frozen=True)
class _Candidata:
    patologia: Patologia
    cardinales: int
    sintomas: int
    faltan: int

    def como_cdss(self) -> PatologiaCdss:
        return PatologiaCdss(codigo=self.patologia.codigo_apigen, nombre=self.patologia.nombre)


def _del_sistema(patologia: PatologiaCdss, activas: list[Patologia]) -> PatologiaSugerida:
    """G20: la patología activa del sistema que corresponde, por código y, si no, por nombre."""
    codigo = _normalizar(patologia.codigo)
    nombre = _normalizar(patologia.nombre)
    for activa in activas:
        if codigo and _normalizar(activa.codigo_apigen) == codigo:
            return PatologiaSugerida(activa.nombre, activa.id)
    for activa in activas:
        if nombre and _normalizar(activa.nombre) == nombre:
            return PatologiaSugerida(activa.nombre, activa.id)
    return PatologiaSugerida(patologia.nombre, None)


def _normalizar(texto: str | None) -> str:
    """Sin acentos, mayúsculas ni signos: "MPS_1" y "mps1" son el mismo código."""
    sin_acentos = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", sin_acentos.lower())
