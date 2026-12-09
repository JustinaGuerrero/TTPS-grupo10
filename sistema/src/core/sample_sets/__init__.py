"""Sample sets: lotes de muestras que viajan a Corea (E28 a E31).

El modelo es de E22; armar y cerrar el sample set es de E28 (servicios.py), pedir la
autorización ministerial, de E29 (autorizacion.py), y programar el retiro con FedEx y despachar,
de E30 y E31 (retiro.py).

servicios.py, autorizacion.py y retiro.py se cargan recién cuando se pide una de sus funciones: el modelo
Muestra importa SampleSet, y esos módulos importan Muestra, así que cargarlos acá formaría un
import circular.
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
_DE_AUTORIZACION = {
    "COLUMNAS_DEL_CCB",
    "ResultadoDeAutorizacion",
    "generar_ccb",
    "solicitar_autorizacion",
}
_DE_RETIRO = {"ConsultaDeRetiros", "consultar_retiro", "consultar_retiros", "programar_retiro"}

__all__ = [
    "COLUMNAS_DEL_CCB",
    "MAXIMO_DE_MUESTRAS",
    "ConsultaDeRetiros",
    "ErrorDeSampleSet",
    "EstadoSampleSet",
    "FilaDeSampleSet",
    "ResultadoDeAutorizacion",
    "SampleSet",
    "agregar_muestra",
    "buscar",
    "cerrar",
    "consultar_retiro",
    "consultar_retiros",
    "en_armado",
    "generar_ccb",
    "listar",
    "muestras_de",
    "programar_retiro",
    "solicitar_autorizacion",
    "tiene_pompe_urgente",
]


def __getattr__(nombre: str):
    if nombre in _DE_SERVICIOS:
        from src.core.sample_sets import servicios

        return getattr(servicios, nombre)
    if nombre in _DE_AUTORIZACION:
        from src.core.sample_sets import autorizacion

        return getattr(autorizacion, nombre)
    if nombre in _DE_RETIRO:
        from src.core.sample_sets import retiro

        return getattr(retiro, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
