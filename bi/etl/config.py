"""De qué base lee el ETL, en qué base escribe y los supuestos del negocio.

Todo sale de variables de entorno. Se leen de bi/.env y, lo que falte, de sistema/.env: así, quien
ya tiene el sistema andando no necesita configurar nada (DATABASE_URL es la misma).
"""

import os
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv

CARPETA_BI = Path(__file__).resolve().parents[1]
ENV_DEL_SISTEMA = CARPETA_BI.parent / "sistema" / ".env"

COSTO_ESTUDIO_POR_DEFECTO = Decimal("300.00")
FECHA_DESDE_POR_DEFECTO = date(2025, 1, 1)


class ErrorDeConfiguracion(Exception):
    """Falta una variable o tiene un valor que no sirve; el mensaje dice cuál."""


@dataclass(frozen=True)
class Configuracion:
    # La base del sistema (esquema public), de donde se extrae.
    origen_url: str
    # La base del data warehouse (esquema dw). Por defecto, la misma que la del sistema.
    dw_url: str
    # Supuesto: lo que nos cuesta un estudio cuya muestra ya salió del centro de extracción.
    costo_estudio_usd: Decimal
    # Primer día de dim_fecha (los datos históricos arrancan acá).
    fecha_desde: date


def url_de_conexion(url: str) -> str:
    """Fuerza el driver psycopg 3 aunque la URL venga como la copia Supabase (postgresql://)."""
    for prefijo in ("postgresql://", "postgres://"):
        if url.startswith(prefijo):
            return "postgresql+psycopg://" + url.removeprefix(prefijo)
    return url


def cargar_entorno() -> None:
    load_dotenv(CARPETA_BI / ".env")
    # load_dotenv no pisa lo que ya está definido: bi/.env manda sobre sistema/.env.
    load_dotenv(ENV_DEL_SISTEMA)


def leer_configuracion() -> Configuracion:
    cargar_entorno()
    origen = os.getenv("DATABASE_URL")
    if not origen:
        raise ErrorDeConfiguracion(
            "Falta DATABASE_URL: el ETL la busca en bi/.env y en sistema/.env "
            "(ver bi/.env.example)."
        )
    dw = os.getenv("DW_DATABASE_URL") or origen
    try:
        costo = Decimal(os.getenv("BI_COSTO_ESTUDIO_USD") or COSTO_ESTUDIO_POR_DEFECTO)
    except InvalidOperation as error:
        raise ErrorDeConfiguracion("BI_COSTO_ESTUDIO_USD tiene que ser un número.") from error
    if costo < 0:
        raise ErrorDeConfiguracion("BI_COSTO_ESTUDIO_USD no puede ser negativo.")
    desde = os.getenv("BI_FECHA_DESDE")
    try:
        fecha_desde = date.fromisoformat(desde) if desde else FECHA_DESDE_POR_DEFECTO
    except ValueError as error:
        raise ErrorDeConfiguracion("BI_FECHA_DESDE tiene que ser AAAA-MM-DD.") from error
    return Configuracion(
        origen_url=url_de_conexion(origen),
        dw_url=url_de_conexion(dw),
        costo_estudio_usd=costo.quantize(Decimal("0.01")),
        fecha_desde=fecha_desde,
    )
