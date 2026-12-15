"""L del ETL: crea el esquema dw y carga las dimensiones y la tabla de hechos.

La carga es completa: cada corrida borra los hechos que vinieron del sistema y los vuelve a
insertar, todo en una transacción (si algo falla, el data warehouse queda como estaba). Las
dimensiones se actualizan con upsert y nunca se borran, porque los datos históricos simulados
también las usan. Solo se escribe en el esquema dw.
"""

import re
from dataclasses import dataclass
from datetime import date

import sqlalchemy as sa

from etl import extraer
from etl import transformar as t
from etl.config import CARPETA_BI, Configuracion

ARCHIVO_DEL_ESQUEMA = CARPETA_BI / "dw" / "esquema.sql"

COLUMNAS_DEL_HECHO = (
    "origen",
    "estudio_id",
    "codigo_estudio",
    "fecha_id",
    "patologia_id",
    "centro_id",
    "perfil_id",
    "medico_id",
    "financiacion_id",
    "resultado_id",
    "estado_id",
    "cantidad",
    "cantidad_genes",
    "presupuesto_usd",
    "descuento_usd",
    "facturado_usd",
    "cobrado_usd",
    "cubierto_os_usd",
    "adeudado_usd",
    "vencido_usd",
    "costo_usd",
    "margen_usd",
    "dias_hasta_resultado",
)


FALTA_EL_ESQUEMA = "No existe el esquema dw: corré primero `poetry run python -m etl crear`."


class ErrorDeCarga(Exception):
    """La carga no se puede hacer; el mensaje dice qué hacer."""


@dataclass(frozen=True)
class ResumenDeCarga:
    estudios: int
    desde: date
    hasta: date
    patologias: int
    centros: int


def hoy_en_argentina(conexion: sa.Connection) -> date:
    """La fecha de hoy en Argentina, según la base (así no depende de la zona de la compu)."""
    return conexion.scalar(
        sa.text("select (now() at time zone :zona)::date"), {"zona": extraer.ZONA_HORARIA}
    )


def crear_esquema(conexion: sa.Connection) -> None:
    """Corre dw/esquema.sql: crea el esquema y las tablas que falten."""
    conexion.exec_driver_sql(
        ARCHIVO_DEL_ESQUEMA.read_text(encoding="utf-8"),
        execution_options={"no_parameters": True},
    )


def borrar_esquema(conexion: sa.Connection) -> None:
    conexion.exec_driver_sql("drop schema if exists dw cascade")


def hay_esquema(conexion: sa.Connection) -> bool:
    return conexion.scalar(sa.text("select to_regclass('dw.hecho_estudio') is not null"))


def upsert(
    conexion: sa.Connection,
    tabla: str,
    claves: tuple[str, ...],
    filas: list[dict],
    actualizar: bool = True,
) -> None:
    """Inserta las filas en dw.<tabla>. Si las claves ya existen, actualiza las demás columnas
    (o, con actualizar=False, deja la fila como estaba)."""
    if not filas:
        return
    columnas = list(filas[0])
    otras = [columna for columna in columnas if columna not in claves]
    if actualizar:
        si_existe = "do update set " + ", ".join(f"{col} = excluded.{col}" for col in otras)
    else:
        si_existe = "do nothing"
    conexion.execute(
        sa.text(
            f"insert into dw.{tabla} ({', '.join(columnas)}) "
            f"values ({', '.join(':' + columna for columna in columnas)}) "
            f"on conflict ({', '.join(claves)}) {si_existe}"
        ),
        filas,
    )


def cargar_dimensiones_fijas(
    conexion: sa.Connection, desde: date, hasta: date, feriados: list[dict]
) -> None:
    """dim_fecha (de `desde` a `hasta`), dim_perfil_paciente, dim_estado y dim_resultado."""
    dias = t.filas_de_fecha(desde, hasta, t.feriados_completos(feriados, desde, hasta))
    upsert(conexion, "dim_fecha", ("fecha_id",), dias)
    upsert(conexion, "dim_perfil_paciente", ("perfil_id",), t.filas_de_perfil())
    upsert(conexion, "dim_estado", ("estado_id",), t.filas_de_estado())
    upsert(conexion, "dim_resultado", ("resultado_id",), t.filas_de_resultado())


def cargar_patologias_y_centros(
    conexion: sa.Connection, patologias: list[dict], centros: list[dict], actualizar: bool = True
) -> tuple[dict, dict]:
    """Upsert de dim_patologia y dim_centro por su clave del negocio.

    Devuelve código → patologia_id y (centro, localidad, provincia) → centro_id, con todo lo que
    hay en el dw (lo del sistema y lo de los datos simulados). Con actualizar=False solo agrega
    las que faltan: así los datos simulados no pisan lo que vino del sistema.
    """
    upsert(conexion, "dim_patologia", ("codigo",), patologias, actualizar)
    upsert(conexion, "dim_centro", ("centro", "localidad", "provincia"), centros, actualizar)
    por_codigo = dict(
        conexion.execute(sa.text("select codigo, patologia_id from dw.dim_patologia")).all()
    )
    por_clave = {
        (centro, localidad, provincia): id_
        for id_, centro, localidad, provincia in conexion.execute(
            sa.text("select centro_id, centro, localidad, provincia from dw.dim_centro")
        )
    }
    return por_codigo, por_clave


def cargar_medicos(conexion: sa.Connection, medicos: list[dict], actualizar: bool = True) -> dict:
    """Upsert de dim_medico por matrícula; devuelve matrícula → medico_id (sistema y simulados)."""
    upsert(conexion, "dim_medico", ("matricula",), medicos, actualizar)
    return dict(conexion.execute(sa.text("select matricula, medico_id from dw.dim_medico")).all())


def asegurar_financiaciones(conexion: sa.Connection, necesarias: set) -> dict:
    """Agrega las (modalidad, detalle) que falten y devuelve (modalidad, detalle) → id."""
    if necesarias:
        conexion.execute(
            sa.text(
                "insert into dw.dim_financiacion (modalidad, detalle) "
                "values (:modalidad, :detalle) on conflict (modalidad, detalle) do nothing"
            ),
            [{"modalidad": m, "detalle": d} for m, d in sorted(necesarias)],
        )
    filas = conexion.execute(
        sa.text("select financiacion_id, modalidad, detalle from dw.dim_financiacion")
    )
    return {(modalidad, detalle): id_ for id_, modalidad, detalle in filas}


def reemplazar_hechos(conexion: sa.Connection, origen: str, hechos: list[dict]) -> None:
    """Borra los hechos de `origen` ('sistema' o 'simulado'), inserta los nuevos y lo registra."""
    conexion.execute(
        sa.text("delete from dw.hecho_estudio where origen = :origen"), {"origen": origen}
    )
    if hechos:
        conexion.execute(
            sa.text(
                f"insert into dw.hecho_estudio ({', '.join(COLUMNAS_DEL_HECHO)}) "
                f"values ({', '.join(':' + columna for columna in COLUMNAS_DEL_HECHO)})"
            ),
            [{columna: hecho[columna] for columna in COLUMNAS_DEL_HECHO} for hecho in hechos],
        )
    conexion.execute(
        sa.text("insert into dw.cargas (origen, estudios) values (:origen, :estudios)"),
        {"origen": origen, "estudios": len(hechos)},
    )


def rango_de_fechas(config: Configuracion, hoy: date, fechas: list[date]) -> tuple[date, date]:
    """De BI_FECHA_DESDE (o el primer estudio, si es anterior) al 31/12 del último año."""
    desde = min([config.fecha_desde, *fechas])
    hasta = date(max([hoy.year, *(dia.year for dia in fechas)]), 12, 31)
    return desde, hasta


def cargar_desde_el_sistema(
    origen: sa.Engine, dw: sa.Engine, config: Configuracion
) -> ResumenDeCarga:
    """El ETL completo: extrae de public, transforma y reemplaza los hechos de origen 'sistema'."""
    with origen.connect() as conexion:
        hoy = hoy_en_argentina(conexion)
        estudios = extraer.estudios(conexion, hoy)
        patologias = extraer.patologias(conexion)
        centros = extraer.centros(conexion)
        medicos = extraer.medicos(conexion)
        feriados = extraer.feriados(conexion)

    desde, hasta = rango_de_fechas(config, hoy, [estudio["fecha"] for estudio in estudios])
    with dw.begin() as conexion:
        if not hay_esquema(conexion):
            raise ErrorDeCarga(FALTA_EL_ESQUEMA)
        cargar_dimensiones_fijas(conexion, desde, hasta, feriados)
        ids_de_patologias, ids_de_centros = cargar_patologias_y_centros(
            conexion, t.filas_de_patologia(patologias), t.filas_de_centro(centros)
        )
        ids_de_medicos = cargar_medicos(conexion, t.filas_de_medico(medicos))
        financiaciones = asegurar_financiaciones(
            conexion, {t.financiacion(estudio) for estudio in estudios}
        )
        hechos = [
            t.hecho(
                estudio,
                costo_estudio_usd=config.costo_estudio_usd,
                financiaciones=financiaciones,
                patologias=ids_de_patologias,
                centros=ids_de_centros,
                medicos=ids_de_medicos,
            )
            for estudio in estudios
        ]
        reemplazar_hechos(conexion, "sistema", hechos)
    return ResumenDeCarga(
        estudios=len(hechos),
        desde=desde,
        hasta=hasta,
        patologias=len(patologias),
        centros=len(centros),
    )


NOMBRE_VALIDO = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def crear_lector(conexion: sa.Connection, usuario: str, contrasena: str) -> bool:
    """Crea (o le cambia la contraseña a) un usuario que solo puede leer el esquema dw.

    Es el que usa Power BI: no ve el esquema public del sistema ni puede escribir. Devuelve True si
    lo creó y False si ya existía.
    """
    if not NOMBRE_VALIDO.match(usuario):
        raise ErrorDeCarga("El usuario tiene que ser en minúsculas, con letras, números o _.")
    if len(contrasena) < 12:
        raise ErrorDeCarga("La contraseña del lector tiene que tener al menos 12 caracteres.")
    existe = conexion.scalar(
        sa.text("select exists (select 1 from pg_roles where rolname = :usuario)"),
        {"usuario": usuario},
    )
    # format() con %I y %L arma el comando con el nombre y la contraseña bien escapados.
    plantilla = ("alter" if existe else "create") + " role %I with login password %L"
    comando = conexion.scalar(
        sa.text(
            "select format(cast(:plantilla as text), cast(:usuario as text), "
            "cast(:contrasena as text))"
        ),
        {"plantilla": plantilla, "usuario": usuario, "contrasena": contrasena},
    )
    conexion.exec_driver_sql(comando, execution_options={"no_parameters": True})
    for permiso in (
        "grant usage on schema dw to {u}",
        "grant select on all tables in schema dw to {u}",
        "alter default privileges in schema dw grant select on tables to {u}",
    ):
        conexion.exec_driver_sql(permiso.format(u=usuario))
    return not existe
