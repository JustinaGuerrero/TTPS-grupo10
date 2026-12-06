"""Cliente del CDSS, el módulo 4 de la cátedra (genExoma), según docs/apis/cdss.md (E44 y E45).

- sugerir(sintomas) → RespuestaCdss          (POST /api/v1/diagnostico)
- estrategia() → la estrategia vigente        (GET /api/v1/configuracion)
- cambiar_estrategia(estrategia) → la nueva   (PUT /api/v1/configuracion/estrategia)

Al CDSS solo van los códigos SNOMED de los síntomas o la estrategia, nunca datos personales. La clave del grupo va
en el header X-API-Key (CDSS_KEY, solo en .env). Las fallas lanzan ErrorDeIntegracion
(src/integraciones/base.py) con un mensaje para mostrar.

Con USE_MOCKS=1 no se llama al CDSS: si quien llama pasa `simulador=`, responde el simulador (core
hace de CDSS con las patologías del sistema, src/core/cdss.py); si no, el archivo
tests/fixtures/apis/cdss/diagnostico.json. La estrategia simulada se guarda en memoria, en la app
(estrategia_simulada()), y empieza en ESTRATEGIA_INICIAL_SIMULADA.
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
# Con USE_MOCKS=1, la estrategia simulada hasta que el gerente médico elija otra (E45).
ESTRATEGIA_INICIAL_SIMULADA = MAYOR_CANTIDAD_CARDINALES
_CLAVE_EN_LA_APP = "cdss_estrategia_simulada"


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


def estrategia(*, cliente: ClienteApi | None = None) -> str:
    """E45.1: la estrategia vigente del grupo en el CDSS."""
    cliente = cliente or cliente_por_defecto()
    if cliente.usar_mocks:
        return estrategia_simulada()
    datos = cliente.get("api/v1/configuracion", mock="configuracion").datos
    if not isinstance(datos, dict) or not isinstance(datos.get("estrategia"), str):
        raise cliente.formato_inesperado()
    return datos["estrategia"]


def cambiar_estrategia(estrategia: str, *, cliente: ClienteApi | None = None) -> str:
    """E45.3: informa la estrategia al CDSS, que la usa desde la consulta siguiente.

    Al CDSS solo va la estrategia. Devuelve la que quedó vigente: la de la respuesta o, si la
    respuesta no la trae, la que se mandó (el CDSS la aceptó).
    """
    if estrategia not in ESTRATEGIAS:
        raise ValueError(f"Estrategia desconocida: {estrategia}")
    cliente = cliente or cliente_por_defecto()
    if cliente.usar_mocks:
        current_app.extensions[_CLAVE_EN_LA_APP] = estrategia
        return estrategia
    datos = cliente.put(
        "api/v1/configuracion/estrategia",
        json={"estrategia": estrategia},
        mock="configuracion_estrategia",
    ).datos
    if isinstance(datos, dict) and isinstance(datos.get("estrategia"), str):
        return datos["estrategia"]
    return estrategia


def estrategia_simulada() -> str:
    """Con USE_MOCKS=1: la estrategia que usa el simulador de core (src/core/cdss.py)."""
    return current_app.extensions.get(_CLAVE_EN_LA_APP, ESTRATEGIA_INICIAL_SIMULADA)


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
