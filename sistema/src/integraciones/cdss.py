"""Cliente del CDSS, el módulo 4 de la cátedra (genExoma), según docs/apis/cdss.md (E44).

- sugerir(sintomas) → RespuestaCdss   (POST /api/v1/diagnostico)

Al CDSS solo van los códigos SNOMED de los síntomas, nunca datos personales. La clave del grupo va
en el header X-API-Key (CDSS_KEY, solo en .env). Las fallas lanzan ErrorDeIntegracion
(src/integraciones/base.py) con un mensaje para mostrar.

Con USE_MOCKS=1 no se llama al CDSS: si quien llama pasa `simulador=`, responde el simulador (core
hace de CDSS con las patologías del sistema, src/core/cdss.py); si no, el archivo
tests/fixtures/apis/cdss/diagnostico.json.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from flask import current_app

from src.integraciones.base import ClienteApi

NOMBRE = "CDSS"
URL_POR_DEFECTO = "https://genexoma.onrender.com"
NO_COMPATIBLE = "No compatible con patologías lisosomales"
# Las estrategias del CDSS (GET /api/v1/estrategias).
MAYOR_CANTIDAD_SINTOMAS = "MAYOR_CANTIDAD_SINTOMAS"
MAYOR_CANTIDAD_CARDINALES = "MAYOR_CANTIDAD_CARDINALES"
MENOR_DIFERENCIA = "MENOR_DIFERENCIA"
ESTRATEGIAS = (MAYOR_CANTIDAD_SINTOMAS, MAYOR_CANTIDAD_CARDINALES, MENOR_DIFERENCIA)


@dataclass(frozen=True)
class PatologiaCdss:
    """Una patología como la devuelve el CDSS."""

    codigo: str | None
    nombre: str


@dataclass(frozen=True)
class RespuestaCdss:
    # False si ningún síntoma es cardinal: «No compatible con patologías lisosomales».
    compatible: bool
    # La sugerida, o varias si empatan.
    patologias: list[PatologiaCdss] = field(default_factory=list)
    # Las 3 que más coinciden.
    ranking: list[PatologiaCdss] = field(default_factory=list)
    estrategia: str | None = None
    mensaje: str | None = None


def cliente_por_defecto() -> ClienteApi:
    config = current_app.config
    clave = config.get("CDSS_KEY") or ""
    return ClienteApi(
        NOMBRE,
        config.get("CDSS_URL") or URL_POR_DEFECTO,
        headers={"X-API-Key": clave} if clave else {},
        usar_mocks=bool(config.get("USE_MOCKS")),
    )


def sugerir(
    sintomas: Iterable[str],
    *,
    cliente: ClienteApi | None = None,
    simulador: Callable[[list[str]], RespuestaCdss] | None = None,
) -> RespuestaCdss:
    """La patología que sugiere el CDSS para los síntomas (códigos SNOMED)."""
    cliente = cliente or cliente_por_defecto()
    lista = [sintoma.strip() for sintoma in sintomas if sintoma and sintoma.strip()]
    if cliente.usar_mocks and simulador is not None:
        return simulador(lista)
    respuesta = cliente.post("api/v1/diagnostico", json={"sintomas": lista}, mock="diagnostico")
    datos = respuesta.datos
    if not isinstance(datos, dict) or "compatible" not in datos:
        raise cliente.formato_inesperado()
    try:
        return RespuestaCdss(
            compatible=bool(datos["compatible"]),
            patologias=[_patologia(item) for item in datos.get("patologias") or []],
            ranking=[_patologia(item) for item in datos.get("ranking") or []],
            estrategia=datos.get("estrategia"),
            mensaje=datos.get("mensaje"),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise cliente.formato_inesperado() from None


def _patologia(item) -> PatologiaCdss:
    """Una patología de la respuesta: un objeto con código y nombre, o solo el texto."""
    if isinstance(item, str):
        if not item.strip():
            raise ValueError("patología vacía")
        return PatologiaCdss(codigo=item.strip(), nombre=item.strip())
    codigo = item.get("codigo")
    nombre = item.get("nombre") or codigo
    if not nombre:
        raise ValueError("patología sin código ni nombre")
    return PatologiaCdss(codigo=str(codigo) if codigo else None, nombre=str(nombre))
