"""Datos históricos simulados: coherentes, repetibles y sin pisar los del sistema."""

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa

from etl import cargar, historicos
from etl import catalogos as c
from etl import transformar as t
from etl.__main__ import main

DESDE = date(2025, 1, 1)
HOY = date(2026, 12, 5)
ORDEN = {codigo: i for i, (codigo, _, _) in enumerate(c.ESTADOS)}


@pytest.fixture(scope="module")
def estudios():
    return historicos.simular(10, DESDE, HOY)


def test_misma_semilla_mismos_datos_y_otra_semilla_otros(estudios):
    assert historicos.simular(10, DESDE, HOY) == estudios
    assert historicos.simular(11, DESDE, HOY) != estudios


def test_correrlo_otro_dia_no_cambia_los_estudios_de_los_meses_cerrados(estudios):
    manana = historicos.simular(10, DESDE, HOY + timedelta(days=1))
    cerrados = [e for e in estudios if e["fecha"] < date(HOY.year, HOY.month, 1)]
    for antes, despues in zip(cerrados, manana, strict=False):
        assert (antes["fecha"], antes["patologia_codigo"], antes["fecha_nacimiento"]) == (
            despues["fecha"],
            despues["patologia_codigo"],
            despues["fecha_nacimiento"],
        )
        assert ORDEN[despues["estado"]] >= ORDEN[antes["estado"]] or (
            antes["estado"] == "requiere_nueva_extraccion"
        )


def test_un_alta_por_dia_habil_con_estacionalidad_y_crecimiento(estudios):
    feriados = t.feriados_completos([], DESDE, HOY)
    assert all(e["fecha"].isoweekday() < 6 and e["fecha"] not in feriados for e in estudios)
    assert all(DESDE <= e["fecha"] <= HOY for e in estudios)
    por_mes = Counter((e["fecha"].year, e["fecha"].month) for e in estudios)
    assert por_mes[(2025, 1)] < por_mes[(2025, 4)]  # enero, de vacaciones, tiene menos
    assert sum(por_mes[(2026, m)] for m in range(1, 12)) > sum(
        por_mes[(2025, m)] for m in range(1, 12)
    )
    assert [e["estudio_id"] for e in estudios] == list(range(1, len(estudios) + 1))


def test_cada_estudio_es_coherente_con_su_estado(estudios):
    for e in estudios:
        etapa = t.etapa_de(e["estado"])
        importes = t.importes(e, Decimal(300))
        assert e["fecha_nacimiento"] < e["fecha"]
        assert (e["presupuesto_usd"] is None) == (e["estado"] == "creado")
        assert (e["resultado"] is not None) == (e["estado"] == "finalizado")
        if e["fecha_primer_resultado"]:
            assert e["fecha"] < e["fecha_primer_resultado"] <= HOY
        tiene_turno = ORDEN[e["estado"]] >= ORDEN["turno_sacado"]
        assert (e["centro"] is not None) == tiene_turno
        financiado = etapa not in ("Administración",) or e["estado"] == "habilitado_turno"
        if financiado:
            # Lo comprometido es el presupuesto menos el cupón: nada se pierde ni se inventa.
            assert importes["facturado_usd"] == e["presupuesto_usd"] - importes["descuento_usd"]
        else:
            assert importes["facturado_usd"] == Decimal("0.00")
        assert Decimal(0) <= e["vencido_usd"] <= e["adeudado_usd"]


def test_hay_de_todo_para_el_tablero(estudios):
    estados = Counter(e["estado"] for e in estudios)
    modalidades = Counter(t.financiacion(e)[0] for e in estudios)
    assert estados["finalizado"] > len(estudios) / 2
    assert estados["rechazado_obra_social"] > 0
    assert len(estados) >= 10
    assert modalidades[c.OBRA_SOCIAL] > 0 and modalidades[c.PARTICULAR] > 0
    assert {e["patologia_codigo"] for e in estudios} == {p[0] for p in historicos.PATOLOGIAS} | {
        None
    }
    assert sum(e["vencido_usd"] for e in estudios) > 0
    assert len({e["provincia"] for e in estudios if e["provincia"]}) >= 10
    assert {e["medico_matricula"] for e in estudios} == {m[0] for m in historicos.MEDICOS}


def test_el_circuito_se_acelera(estudios):
    def promedio(anio):
        dias = [
            (e["fecha_primer_resultado"] - e["fecha"]).days
            for e in estudios
            if e["fecha_primer_resultado"] and e["fecha"].year == anio
        ]
        return sum(dias) / len(dias)

    assert promedio(2026) < promedio(2025)


# ---------------------------------------------------------------- carga en el dw


def contar(motor, consulta: str, **parametros):
    with motor.connect() as conexion:
        return conexion.scalar(sa.text(consulta), parametros)


def test_carga_los_simulados_sin_pisar_lo_del_sistema(sistema, base, config):
    sistema.patologia("POMPE", "Pompe (nombre del sistema)")
    sistema.estudio()
    cargar.cargar_desde_el_sistema(base, base, config)
    feriado_movil = contar(
        base,
        "select f.fecha from feriados f where extract(month from f.fecha) = 2 order by 1 limit 1",
    )

    resumen = historicos.cargar_historicos(base, config, semilla=3, estudios_por_mes=5)

    with base.connect() as conexion:
        hoy = cargar.hoy_en_argentina(conexion)
    assert resumen.estudios == len(historicos.simular(3, config.fecha_desde, hoy, 5))
    assert contar(base, "select count(*) from dw.hecho_estudio where origen = 'simulado'") == (
        resumen.estudios
    )
    assert contar(base, "select count(*) from dw.hecho_estudio where origen = 'sistema'") == 1
    # Pompe ya estaba (vino del sistema): los simulados la usan sin cambiarle el nombre.
    assert (
        contar(base, "select patologia from dw.dim_patologia where codigo = 'POMPE'")
        == "Pompe (nombre del sistema)"
    )
    assert contar(base, "select count(*) from dw.dim_centro") == len(historicos.CENTROS) + 1
    # Los médicos simulados, el del sistema (MP-1) y la fila «Sin médico».
    assert contar(base, "select count(*) from dw.dim_medico") == len(historicos.MEDICOS) + 2
    if feriado_movil:
        # Un feriado del sistema que no es de los fijos sigue marcado.
        assert contar(
            base, "select es_feriado from dw.dim_fecha where fecha = :dia", dia=feriado_movil
        )

    # Correr el ETL del sistema después no borra los simulados, y repetir los históricos tampoco
    # los duplica.
    cargar.cargar_desde_el_sistema(base, base, config)
    historicos.cargar_historicos(base, config, semilla=3, estudios_por_mes=5)
    assert contar(base, "select count(*) from dw.hecho_estudio where origen = 'simulado'") == (
        resumen.estudios
    )
    assert contar(base, "select count(*) from dw.hecho_estudio where origen = 'sistema'") == 1


def test_historicos_sin_esquema_avisa(base, config):
    with base.begin() as conexion:
        cargar.borrar_esquema(conexion)
    with pytest.raises(cargar.ErrorDeCarga, match="etl crear"):
        historicos.cargar_historicos(base, config)


def test_comando_historicos(base, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", base.url.render_as_string(hide_password=False))

    assert main(["historicos", "--semilla", "5", "--por-mes", "3"]) == 0

    assert "estudios simulados" in capsys.readouterr().out
    assert contar(base, "select count(*) from dw.hecho_estudio where origen = 'simulado'") > 0
