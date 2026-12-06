"""El ETL del tablero de BI. Se corre desde la carpeta bi:

poetry run python -m etl crear          crea el esquema dw (se puede repetir)
poetry run python -m etl cargar         extrae del sistema, transforma y carga el dw
poetry run python -m etl lector         crea el usuario de solo lectura para Power BI
poetry run python -m etl borrar --si    borra el esquema dw entero (después: crear y cargar)
"""

import argparse
import os
import sys

import sqlalchemy as sa

from etl import cargar, historicos
from etl.config import ErrorDeConfiguracion, leer_configuracion


def _donde(url: str) -> str:
    """Host y base, sin usuario ni contraseña: lo que se puede mostrar en la consola."""
    destino = sa.make_url(url)
    return f"{destino.host or 'localhost'}/{destino.database}"


def _cantidad(numero: int, singular: str, plural: str) -> str:
    return f"{numero} {singular if numero == 1 else plural}"


def crear(config) -> None:
    motor = sa.create_engine(config.dw_url)
    with motor.begin() as conexion:
        cargar.crear_esquema(conexion)
    print(f"Esquema dw listo en {_donde(config.dw_url)}.")


def cargar_dw(config) -> None:
    origen = sa.create_engine(config.origen_url)
    dw = sa.create_engine(config.dw_url)
    print(f"Leyendo el sistema en {_donde(config.origen_url)}…")
    resumen = cargar.cargar_desde_el_sistema(origen, dw, config)
    print(
        f"Listo: {_cantidad(resumen.estudios, 'estudio cargado', 'estudios cargados')} en "
        f"{_donde(config.dw_url)} ({_cantidad(resumen.patologias, 'patología', 'patologías')}, "
        f"{_cantidad(resumen.centros, 'centro', 'centros')}, fechas del "
        f"{resumen.desde:%d/%m/%Y} al {resumen.hasta:%d/%m/%Y}). "
        f"Costo supuesto por estudio: {config.costo_estudio_usd} USD."
    )


def generar_historicos(config, semilla: int, por_mes: int) -> None:
    dw = sa.create_engine(config.dw_url)
    resumen = historicos.cargar_historicos(dw, config, semilla, por_mes)
    print(
        f"Listo: {_cantidad(resumen.estudios, 'estudio simulado', 'estudios simulados')} del "
        f"{resumen.desde:%d/%m/%Y} al {resumen.hasta:%d/%m/%Y} en {_donde(config.dw_url)} "
        f"(semilla {resumen.semilla})."
    )


def lector(config) -> None:
    usuario = os.getenv("BI_LECTOR_USUARIO") or "bi_lector"
    contrasena = os.getenv("BI_LECTOR_CONTRASENA")
    if not contrasena:
        raise ErrorDeConfiguracion("Falta BI_LECTOR_CONTRASENA en bi/.env (ver bi/.env.example).")
    motor = sa.create_engine(config.dw_url)
    with motor.begin() as conexion:
        if not cargar.hay_esquema(conexion):
            raise cargar.ErrorDeCarga(cargar.FALTA_EL_ESQUEMA)
        creado = cargar.crear_lector(conexion, usuario, contrasena)
    accion = "creado" if creado else "actualizado"
    print(f"Usuario {usuario} {accion}: solo puede leer el esquema dw.")


def borrar(config, confirmado: bool) -> None:
    if not confirmado:
        raise ErrorDeConfiguracion(
            "Esto borra el data warehouse entero (también los datos históricos). "
            "Si es lo que querés, agregá --si."
        )
    motor = sa.create_engine(config.dw_url)
    with motor.begin() as conexion:
        cargar.borrar_esquema(conexion)
    print(f"Esquema dw borrado en {_donde(config.dw_url)}.")


def main(argumentos: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl", description=__doc__.splitlines()[0])
    comandos = parser.add_subparsers(dest="comando", required=True)
    comandos.add_parser("crear", help="crea el esquema dw")
    comandos.add_parser("cargar", help="carga el dw desde la base del sistema")
    historicos_parser = comandos.add_parser(
        "historicos", help="genera los datos históricos simulados en el dw"
    )
    historicos_parser.add_argument(
        "--semilla", type=int, default=historicos.SEMILLA_POR_DEFECTO, help="por defecto, 10"
    )
    historicos_parser.add_argument(
        "--por-mes",
        type=int,
        default=historicos.ESTUDIOS_POR_MES_POR_DEFECTO,
        help="estudios por mes al principio (después crece); por defecto, 40",
    )
    comandos.add_parser("lector", help="crea el usuario de solo lectura para Power BI")
    borrar_parser = comandos.add_parser("borrar", help="borra el esquema dw")
    borrar_parser.add_argument("--si", action="store_true", help="confirma el borrado")
    opciones = parser.parse_args(argumentos)

    try:
        config = leer_configuracion()
        if opciones.comando == "crear":
            crear(config)
        elif opciones.comando == "cargar":
            cargar_dw(config)
        elif opciones.comando == "historicos":
            generar_historicos(config, opciones.semilla, opciones.por_mes)
        elif opciones.comando == "lector":
            lector(config)
        elif opciones.comando == "borrar":
            borrar(config, opciones.si)
    except (ErrorDeConfiguracion, cargar.ErrorDeCarga) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except sa.exc.OperationalError as error:
        print(f"No se pudo conectar a la base: {error.orig}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
