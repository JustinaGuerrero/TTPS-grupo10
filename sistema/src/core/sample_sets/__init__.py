"""Sample sets: lotes de muestras que viajan a Corea (E28 a E31).

El modelo es de E22; armar y cerrar el sample set es de E28 (servicios.py).

servicios.py se carga recién cuando se pide una de sus funciones: el modelo Muestra importa
SampleSet, y servicios.py importa Muestra, así que cargarlo acá formaría un import circular.
"""

from src.core.sample_sets.modelos import EstadoSampleSet, SampleSet

_DE_SERVICIOS = {
    "MAXIMO_DE_MUESTRAS",
    "ErrorDeSampleSet",
    "FilaDeSampleSet",
    "agregar_muestra",
    "buscar",
    "cerrar",
    "en_armado",
    "listar",
    "muestras_de",
    "tiene_pompe_urgente",
}

__all__ = [
    "MAXIMO_DE_MUESTRAS",
    "ErrorDeSampleSet",
    "EstadoSampleSet",
    "FilaDeSampleSet",
    "SampleSet",
    "agregar_muestra",
    "buscar",
    "cerrar",
    "en_armado",
    "listar",
    "muestras_de",
    "tiene_pompe_urgente",
]


def __getattr__(nombre: str):
    if nombre in _DE_SERVICIOS:
        from src.core.sample_sets import servicios

        return getattr(servicios, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
