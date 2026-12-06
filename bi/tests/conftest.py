"""Fixtures de los tests del ETL.

Los tests de integración corren contra BI_DATABASE_URL_TEST, una base local (si no está, la base
exoma_bi_test del Postgres de DATABASE_URL_TEST, el de los tests del sistema): al empezar le aplican
las migraciones del sistema (sistema/supabase/migrations) y en cada test vacían los datos y vuelven
a crear el esquema dw. Nunca se corren contra Supabase.
"""

import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa

from etl import cargar
from etl.config import CARPETA_BI, Configuracion, cargar_entorno, url_de_conexion

MIGRACIONES_DEL_SISTEMA = CARPETA_BI.parent / "sistema" / "supabase" / "migrations"

# Tablas del sistema que vacía cada test (truncate … cascade arrastra las que dependen de ellas).
# provincias, roles y feriados no: las cargan las migraciones.
TABLAS_CON_DATOS = ("usuarios", "patologias", "centros_extraccion", "obras_sociales")

# Tablas sin columna id (su clave es otra): el insert no devuelve nada.
SIN_ID = ("medicos", "diagnosticos_presuntivos", "obras_sociales")


def _url_de_test() -> str:
    cargar_entorno()
    url = os.getenv("BI_DATABASE_URL_TEST")
    if not url and os.getenv("DATABASE_URL_TEST"):
        # Sin configurar nada: el mismo Postgres local de los tests del sistema, otra base.
        sistema = sa.make_url(url_de_conexion(os.environ["DATABASE_URL_TEST"]))
        url = sistema.set(database="exoma_bi_test").render_as_string(hide_password=False)
    if not url:
        pytest.skip("Falta BI_DATABASE_URL_TEST (ver bi/.env.example): sin ella no hay tests.")
    destino = sa.make_url(url_de_conexion(url))
    if "supabase" in (destino.host or "").lower():
        pytest.exit("BI_DATABASE_URL_TEST es de Supabase y los tests la borran: usá una local.", 1)
    return url_de_conexion(url)


def _crear_base_si_falta(url: str) -> None:
    destino = sa.make_url(url)
    motor = sa.create_engine(destino.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with motor.connect() as conexion:
        existe = conexion.scalar(
            sa.text("select 1 from pg_database where datname = :nombre"),
            {"nombre": destino.database},
        )
        if not existe:
            conexion.exec_driver_sql(f'create database "{destino.database}"')
    motor.dispose()


@pytest.fixture(scope="session")
def motor():
    url = _url_de_test()
    try:
        _crear_base_si_falta(url)
    except sa.exc.OperationalError as error:
        pytest.skip(f"No hay Postgres local para los tests de carga: {error.orig}")
    motor = sa.create_engine(url)
    with motor.begin() as conexion:
        conexion.exec_driver_sql("drop schema if exists dw cascade")
        conexion.exec_driver_sql("drop schema if exists public cascade")
        conexion.exec_driver_sql("create schema public")
        for archivo in sorted(Path(MIGRACIONES_DEL_SISTEMA).glob("*.sql")):
            conexion.exec_driver_sql(
                archivo.read_text(encoding="utf-8"), execution_options={"no_parameters": True}
            )
    yield motor
    motor.dispose()


@pytest.fixture
def base(motor):
    """La base de test vacía, con el esquema dw recién creado."""
    with motor.begin() as conexion:
        conexion.exec_driver_sql(f"truncate {', '.join(TABLAS_CON_DATOS)} restart identity cascade")
        conexion.exec_driver_sql("drop schema if exists dw cascade")
        cargar.crear_esquema(conexion)
    return motor


@pytest.fixture
def config(motor) -> Configuracion:
    url = motor.url.render_as_string(hide_password=False)
    return Configuracion(
        origen_url=url,
        dw_url=url,
        costo_estudio_usd=Decimal("300.00"),
        fecha_desde=date(2025, 1, 1),
    )


@pytest.fixture
def sistema(base):
    # En autocommit: el ETL usa sus propias conexiones y tiene que ver lo que carga el test.
    with base.connect().execution_options(isolation_level="AUTOCOMMIT") as conexion:
        yield Sistema(conexion)


class Sistema:
    """Carga filas mínimas en las tablas del sistema, con SQL (el ETL no usa los modelos)."""

    def __init__(self, conexion: sa.Connection) -> None:
        self.conexion = conexion
        self._numero = 0
        self.medico_id = self._usuario("medico_tratante")
        self._insertar("medicos", usuario_id=self.medico_id, matricula="MP-1")
        self.administrativo_id = self._usuario("administrativo")

    def _siguiente(self) -> int:
        self._numero += 1
        return self._numero

    def _insertar(self, tabla: str, **columnas):
        nombres = ", ".join(columnas)
        valores = ", ".join(f":{nombre}" for nombre in columnas)
        consulta = f"insert into {tabla} ({nombres}) values ({valores})"
        if tabla not in SIN_ID:
            consulta += " returning id"
            return self.conexion.scalar(sa.text(consulta), columnas)
        self.conexion.execute(sa.text(consulta), columnas)
        return None

    def _usuario(self, rol: str) -> int:
        n = self._siguiente()
        return self._insertar(
            "usuarios",
            email=f"u{n}@exoma.test",
            hash_contrasena="x",
            nombre="Nombre",
            apellido="Apellido",
            rol_codigo=rol,
        )

    def patologia(self, codigo: str, nombre: str) -> int:
        return self._insertar(
            "patologias", codigo_apigen=codigo, nombre=nombre, creado_por=self.administrativo_id
        )

    def centro(self, nombre: str, localidad: str, provincia: str) -> int:
        provincia_id = self.conexion.scalar(
            sa.text("select id from provincias where nombre = :nombre"), {"nombre": provincia}
        )
        return self._insertar(
            "centros_extraccion",
            nombre=nombre,
            direccion="Calle 1",
            localidad=localidad,
            provincia_id=provincia_id,
            latitud=Decimal("-34.9"),
            longitud=Decimal("-57.9"),
            telefono="0221 555-0000",
            telegram_chat_id=str(self._siguiente()),
        )

    def obra_social(self, codigo: str, nombre: str) -> str:
        self._insertar("obras_sociales", codigo=codigo, nombre=nombre)
        return codigo

    def estudio(
        self,
        *,
        estado: str = "creado",
        creado_en: datetime | str = "2026-03-10 12:00-03",
        nacimiento: date = date(1990, 6, 1),
        sospecha: str = "clinica",
        patologias: tuple[int, ...] = (),
    ) -> int:
        n = self._siguiente()
        paciente_id = self._insertar(
            "pacientes",
            usuario_id=self._usuario("paciente"),
            dni=f"{30000000 + n}",
            fecha_nacimiento=nacimiento,
            tipo_sospecha=sospecha,
            resumen_historia_clinica="Resumen",
            medico_tratante_id=self.medico_id,
        )
        for patologia_id in patologias:
            self._insertar(
                "diagnosticos_presuntivos", paciente_id=paciente_id, patologia_id=patologia_id
            )
        return self._insertar(
            "estudios",
            paciente_id=paciente_id,
            medico_tratante_id=self.medico_id,
            estado=estado,
            creado_en=creado_en,
        )

    def presupuesto(self, estudio_id: int, total: str = "500.00", genes: int = 5) -> None:
        self._insertar(
            "presupuestos",
            estudio_id=estudio_id,
            cantidad_genes=genes,
            total_usd=Decimal(total),
            emitido_por=self.administrativo_id,
        )

    def pago_particular(self, estudio_id: int, importe: str) -> int:
        return self._insertar(
            "pagos", estudio_id=estudio_id, tipo="particular", importe_usd=Decimal(importe)
        )

    def cupon(self, porcentaje: int = 10) -> int:
        return self._insertar(
            "cupones",
            codigo=f"CUPON-{self._siguiente()}",
            descuento_porcentaje=Decimal(porcentaje),
            pdf_path="cupones/x.pdf",
            estado="utilizado",
            generado_por=self.administrativo_id,
        )

    def plan(
        self,
        estudio_id: int,
        cuotas: list[tuple[str, date, bool]],
        *,
        total: str,
        descuento: str = "0.00",
    ) -> int:
        """`cuotas`: (importe USD, vencimiento, pagada) de cada cuota, en orden."""
        plan_id = self._insertar(
            "planes_de_pago",
            estudio_id=estudio_id,
            cantidad_cuotas=len(cuotas),
            total_usd=Decimal(total),
            cupon_id=self.cupon() if Decimal(descuento) else None,
            descuento_usd=Decimal(descuento),
            cotizacion_usd=Decimal("1000"),
            armado_por=self.administrativo_id,
        )
        for numero, (importe, vencimiento, pagada) in enumerate(cuotas, start=1):
            pago_id = self.pago_particular(estudio_id, importe) if pagada else None
            self._insertar(
                "cuotas",
                plan_id=plan_id,
                numero=numero,
                importe_usd=Decimal(importe),
                importe_ars=Decimal(importe) * 1000,
                vencimiento=vencimiento,
                referencia=f"ref-{plan_id}-{numero}",
                mp_pago_id=f"mp-{plan_id}-{numero}" if pagada else None,
                pago_id=pago_id,
                pagada_en=datetime(2026, 3, 15) if pagada else None,
            )
        return plan_id

    def cobertura(
        self, estudio_id: int, obra_social: str, estado: str, cubierto: str | None = None
    ) -> None:
        self._insertar(
            "coberturas",
            estudio_id=estudio_id,
            obra_social_codigo=obra_social,
            porcentaje=Decimal(70),
            estado=estado,
            importe_cubierto_usd=Decimal(cubierto) if cubierto else None,
            respondida_en=None if estado == "pendiente" else datetime(2026, 3, 12),
        )

    def turno(self, estudio_id: int, centro_id: int, inicio: str, estado: str = "asistido") -> None:
        self._insertar(
            "turnos_extraccion",
            estudio_id=estudio_id,
            centro_id=centro_id,
            inicio=inicio,
            estado=estado,
            cancelado_en=datetime(2026, 3, 11) if estado == "cancelado" else None,
        )

    def analisis(
        self, estudio_id: int, numero: int, finalizado_en: str | None, resultado: str | None
    ) -> None:
        self._insertar(
            "analisis",
            estudio_id=estudio_id,
            numero=numero,
            tipo="inicial" if numero == 1 else "reanalisis",
            evalua_hallazgos_secundarios=False,
            solicitado_por=self.medico_id,
            finalizado_en=finalizado_en,
            resultado=resultado,
        )
