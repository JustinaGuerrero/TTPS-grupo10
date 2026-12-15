"""La carga completa contra una base local con las migraciones del sistema."""

from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa

from etl import cargar
from etl.__main__ import main

HOY = date.today()
VENCIDA = date(2026, 1, 10)
FUTURA = date(HOY.year + 1, 1, 10)


def hechos(motor) -> dict:
    """Los hechos del sistema por código de estudio, con los nombres de sus dimensiones."""
    consulta = sa.text(
        """
        select h.*, f.fecha, p.patologia, p.grupo, c.centro, c.provincia, c.region,
               m.matricula, m.medico,
               pp.rango_etario, pp.tipo_sospecha, fi.modalidad, fi.detalle,
               r.resultado, e.estado, e.etapa
          from dw.hecho_estudio h
          join dw.dim_fecha f using (fecha_id)
          join dw.dim_patologia p using (patologia_id)
          join dw.dim_centro c using (centro_id)
          join dw.dim_medico m using (medico_id)
          join dw.dim_perfil_paciente pp using (perfil_id)
          join dw.dim_financiacion fi using (financiacion_id)
          join dw.dim_resultado r using (resultado_id)
          join dw.dim_estado e using (estado_id)
         where h.origen = 'sistema'
        """
    )
    with motor.connect() as conexion:
        return {fila["codigo_estudio"]: fila for fila in conexion.execute(consulta).mappings()}


def codigo(motor, estudio_id: int) -> str:
    with motor.connect() as conexion:
        return conexion.scalar(
            sa.text("select codigo from estudios where id = :id"), {"id": estudio_id}
        )


def test_carga_un_estudio_en_cuotas_con_todas_sus_dimensiones(sistema, base, config):
    pompe = sistema.patologia("POMPE", "Enfermedad de Pompe")
    la_plata = sistema.centro("Centro La Plata", "La Plata", "Buenos Aires")
    estudio = sistema.estudio(
        estado="en_viaje_corea",
        creado_en="2026-03-31 23:30-03",  # en UTC ya es 1/4: cuenta la fecha de Argentina
        nacimiento=date(2014, 4, 1),
        sospecha="familiar",
        patologias=(pompe,),
    )
    sistema.presupuesto(estudio)
    sistema.plan(
        estudio,
        [
            ("150.00", date(2026, 4, 10), True),
            ("150.00", VENCIDA, False),
            ("150.00", FUTURA, False),
        ],
        total="450.00",
        descuento="50.00",
    )
    sistema.turno(estudio, la_plata, "2026-04-02 09:00-03")

    resumen = cargar.cargar_desde_el_sistema(base, base, config)

    assert resumen.estudios == 1
    hecho = hechos(base)[codigo(base, estudio)]
    assert hecho["fecha"] == date(2026, 3, 31)
    assert (hecho["patologia"], hecho["grupo"]) == ("Enfermedad de Pompe", "Glucogenosis")
    assert (hecho["centro"], hecho["provincia"], hecho["region"]) == (
        "Centro La Plata",
        "Buenos Aires",
        "Pampeana",
    )
    assert (hecho["matricula"], hecho["medico"]) == ("MP-1", "Nombre Apellido")
    assert (hecho["rango_etario"], hecho["tipo_sospecha"]) == ("0 a 12", "Familiar")
    assert (hecho["modalidad"], hecho["detalle"]) == ("Particular", "3 cuotas")
    assert (hecho["estado"], hecho["etapa"], hecho["resultado"]) == (
        "En viaje a Corea",
        "Logística",
        "Sin resultado",
    )
    assert hecho["presupuesto_usd"] == Decimal("500.00")
    assert hecho["descuento_usd"] == Decimal("50.00")
    assert hecho["cobrado_usd"] == Decimal("150.00")
    assert hecho["adeudado_usd"] == Decimal("300.00")
    assert hecho["vencido_usd"] == Decimal("150.00")
    assert hecho["facturado_usd"] == Decimal("450.00")
    assert hecho["costo_usd"] == Decimal("300.00")
    assert hecho["margen_usd"] == Decimal("150.00")
    assert hecho["dias_hasta_resultado"] is None


def test_obra_social_resultado_del_ultimo_analisis_y_dias_hasta_el_primero(sistema, base, config):
    fabry = sistema.patologia("FABRY", "Enfermedad de Fabry")
    osde = sistema.obra_social("OSDE", "OSDE")
    estudio = sistema.estudio(estado="finalizado", patologias=(fabry,))
    sistema.presupuesto(estudio)
    sistema.cobertura(estudio, osde, "autorizada", cubierto="350.00")
    sistema.pago_particular(estudio, "150.00")
    sistema.analisis(estudio, 1, "2026-04-09 15:00-03", "negativo")
    sistema.analisis(estudio, 2, "2026-06-01 10:00-03", "positivo")

    cargar.cargar_desde_el_sistema(base, base, config)

    hecho = hechos(base)[codigo(base, estudio)]
    assert (hecho["modalidad"], hecho["detalle"]) == ("Obra social", "OSDE")
    assert hecho["cubierto_os_usd"] == Decimal("350.00")
    assert hecho["cobrado_usd"] == Decimal("150.00")
    assert hecho["facturado_usd"] == Decimal("500.00")
    assert hecho["margen_usd"] == Decimal("200.00")
    assert hecho["resultado"] == "Positivo"
    assert hecho["dias_hasta_resultado"] == 30  # del 10/3 al 9/4, el análisis inicial


def test_lo_que_falta_cae_en_las_filas_sin_dato(sistema, base, config):
    centro = sistema.centro("Centro Córdoba", "Córdoba", "Córdoba")
    nuevo = sistema.estudio()
    con_turno_cancelado = sistema.estudio(estado="habilitado_turno")
    sistema.turno(con_turno_cancelado, centro, "2026-03-20 10:00-03", estado="cancelado")

    cargar.cargar_desde_el_sistema(base, base, config)

    filas = hechos(base)
    hecho = filas[codigo(base, nuevo)]
    assert (hecho["patologia"], hecho["centro"], hecho["region"]) == (
        "Sin diagnóstico",
        "Sin turno",
        "Sin turno",
    )
    assert (hecho["modalidad"], hecho["detalle"]) == ("Sin financiar", "Sin presupuesto")
    assert hecho["facturado_usd"] == hecho["margen_usd"] == Decimal("0.00")
    assert filas[codigo(base, con_turno_cancelado)]["centro"] == "Sin turno"


def test_se_puede_correr_dos_veces_y_no_toca_los_datos_simulados(sistema, base, config):
    sistema.estudio()
    sistema.estudio(estado="presupuestado")
    cargar.cargar_desde_el_sistema(base, base, config)
    with base.begin() as conexion:
        simulado = dict(
            conexion.execute(
                sa.text("select * from dw.hecho_estudio where origen = 'sistema' limit 1")
            )
            .mappings()
            .one()
        )
        simulado.pop("hecho_id")
        simulado |= {"origen": "simulado", "estudio_id": 1_000_001}
        cargar.reemplazar_hechos(conexion, "simulado", [simulado])

    cargar.cargar_desde_el_sistema(base, base, config)

    with base.connect() as conexion:
        por_origen = dict(
            conexion.execute(
                sa.text("select origen, count(*) from dw.hecho_estudio group by origen")
            ).all()
        )
        cargas = conexion.scalar(sa.text("select count(*) from dw.cargas where origen = 'sistema'"))
        dias = conexion.scalar(sa.text("select count(*) from dw.dim_fecha"))
    assert por_origen == {"sistema": 2, "simulado": 1}
    assert cargas == 2
    assert dias == (date(max(HOY.year, 2026), 12, 31) - date(2025, 1, 1)).days + 1


def test_patologias_y_centros_se_buscan_por_clave_y_no_por_el_id_del_sistema(sistema, base, config):
    # Lo que cargaron antes los datos simulados: Pompe y un centro, con claves del dw.
    with base.begin() as conexion:
        simuladas, simulados = cargar.cargar_patologias_y_centros(
            conexion,
            [{"codigo": "POMPE", "patologia": "Enfermedad de Pompe", "grupo": "Glucogenosis"}],
            [
                {
                    "centro": "Centro Salta",
                    "localidad": "Salta",
                    "provincia": "Salta",
                    "region": "NOA",
                }
            ],
        )
    # El sistema crea Fabry con el id 1 y su estudio de Fabry.
    fabry = sistema.patologia("FABRY", "Enfermedad de Fabry")
    estudio = sistema.estudio(patologias=(fabry,))

    cargar.cargar_desde_el_sistema(base, base, config)

    assert hechos(base)[codigo(base, estudio)]["patologia"] == "Enfermedad de Fabry"
    with base.connect() as conexion:
        pompe = conexion.scalar(
            sa.text("select patologia from dw.dim_patologia where patologia_id = :id"),
            {"id": simuladas["POMPE"]},
        )
        centros = conexion.scalar(sa.text("select count(*) from dw.dim_centro"))
    assert pompe == "Enfermedad de Pompe"
    assert centros == 2  # «Sin turno» y el de Salta: nada se pisó


def test_sin_el_esquema_dw_avisa_que_hay_que_crearlo(base, config):
    with base.begin() as conexion:
        cargar.borrar_esquema(conexion)

    with pytest.raises(cargar.ErrorDeCarga, match="etl crear"):
        cargar.cargar_desde_el_sistema(base, base, config)


def como(motor, usuario: str, consulta: str):
    """Corre la consulta con los permisos de `usuario`, en una transacción que se descarta."""
    with motor.connect() as conexion:
        conexion.exec_driver_sql(f"set role {usuario}")
        return conexion.scalar(sa.text(consulta))


def sin_permiso(motor, usuario: str, consulta: str) -> bool:
    """True si Postgres la rechaza por permisos (SQLSTATE 42501, en cualquier idioma)."""
    with pytest.raises(sa.exc.ProgrammingError) as error:
        como(motor, usuario, consulta)
    return error.value.orig.sqlstate == "42501"


def test_el_lector_lee_el_dw_pero_no_el_sistema(sistema, base, config):
    sistema.estudio()
    cargar.cargar_desde_el_sistema(base, base, config)
    usuario = "bi_lector_test"
    try:
        with base.begin() as conexion:
            assert cargar.crear_lector(conexion, usuario, "una-clave-larga-123") is True
            assert cargar.crear_lector(conexion, usuario, "otra-clave-larga-456") is False
        assert como(base, usuario, "select count(*) from dw.hecho_estudio") == 1
        assert sin_permiso(base, usuario, "select count(*) from public.pacientes")
        assert sin_permiso(base, usuario, "delete from dw.hecho_estudio")
    finally:
        with base.begin() as conexion:
            existe = conexion.scalar(
                sa.text("select exists (select 1 from pg_roles where rolname = :u)"), {"u": usuario}
            )
            if existe:
                conexion.exec_driver_sql(f"drop owned by {usuario}")
                conexion.exec_driver_sql(f"drop role {usuario}")


def test_el_lector_pide_una_contrasena_larga(base):
    with base.begin() as conexion, pytest.raises(cargar.ErrorDeCarga, match="12 caracteres"):
        cargar.crear_lector(conexion, "bi_lector_test", "corta")


def test_borrar_pide_confirmacion(base, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", base.url.render_as_string(hide_password=False))

    assert main(["borrar"]) == 1

    assert "--si" in capsys.readouterr().err
    with base.connect() as conexion:
        assert cargar.hay_esquema(conexion)
