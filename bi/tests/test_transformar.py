"""Las reglas de transformación, sin base de datos."""

from datetime import date
from decimal import Decimal

import pytest

from etl import catalogos as c
from etl import transformar as t


def fila(**cambios) -> dict:
    """Un estudio extraído, con todo vacío salvo lo que cambie el test."""
    base = {
        "estudio_id": 1,
        "codigo": "EX-2026-00001",
        "estado": "creado",
        "fecha": date(2026, 3, 10),
        "fecha_nacimiento": date(1990, 6, 1),
        "tipo_sospecha": "clinica",
        "medico_matricula": None,
        "medico": None,
        "patologia_codigo": None,
        "centro": None,
        "localidad": None,
        "provincia": None,
        "cantidad_genes": None,
        "presupuesto_usd": None,
        "cantidad_cuotas": None,
        "descuento_plan_usd": None,
        "cobrado_usd": Decimal(0),
        "descuento_pagos_usd": Decimal(0),
        "pagos_particulares": 0,
        "cobertura_estado": None,
        "importe_cubierto_usd": None,
        "obra_social": None,
        "adeudado_usd": Decimal(0),
        "vencido_usd": Decimal(0),
        "fecha_primer_resultado": None,
        "resultado": None,
    }
    return base | cambios


def rango(perfil_id: int) -> str:
    return next(p for p in t.filas_de_perfil() if p["perfil_id"] == perfil_id)["rango_etario"]


@pytest.mark.parametrize(
    ("nacimiento", "esperado"),
    [
        (date(2014, 3, 10), "0 a 12"),  # cumple 12 justo el día del estudio
        (date(2013, 3, 10), "13 a 17"),  # cumple 13 ese día
        (date(2013, 3, 11), "0 a 12"),  # cumple 13 al día siguiente
        (date(2008, 3, 11), "13 a 17"),
        (date(1986, 3, 10), "40 a 64"),
        (date(1961, 3, 10), "65 o más"),
        (date(2027, 1, 1), "0 a 12"),  # nacimiento posterior al estudio: dato sucio
    ],
)
def test_rango_etario_por_la_edad_a_la_fecha_del_estudio(nacimiento, esperado):
    assert rango(t.perfil_id(nacimiento, date(2026, 3, 10), "clinica")) == esperado


def test_perfil_combina_rango_y_tipo_de_sospecha():
    perfiles = t.filas_de_perfil()
    assert len(perfiles) == len(c.RANGOS_ETARIOS) * len(c.TIPOS_DE_SOSPECHA)
    id_ = t.perfil_id(date(1990, 6, 1), date(2026, 3, 10), "familiar")
    perfil = next(p for p in perfiles if p["perfil_id"] == id_)
    assert (perfil["etapa_de_vida"], perfil["rango_etario"], perfil["tipo_sospecha"]) == (
        "Adultos",
        "18 a 39",
        "Familiar",
    )


@pytest.mark.parametrize(
    ("provincia", "region"),
    [
        ("Buenos Aires", "Pampeana"),
        ("  cordoba ", "Pampeana"),
        ("TUCUMAN", "NOA"),
        ("Neuquén", "Patagonia"),
        ("Narnia", c.REGION_DESCONOCIDA),
    ],
)
def test_region_sin_importar_tildes_ni_mayusculas(provincia, region):
    assert t.region_de(provincia) == region


def test_patologias_con_su_grupo_y_la_fila_sin_diagnostico():
    filas = t.filas_de_patologia(
        [
            {"id": 1, "codigo_apigen": "pompe", "nombre": " Enfermedad  de Pompe "},
            {"id": 2, "codigo_apigen": "NUEVA", "nombre": "Una patología nueva"},
            {"id": 3, "codigo_apigen": " Pompe", "nombre": "Repetida"},
        ]
    )
    assert filas == [
        {"codigo": "-", "patologia": c.SIN_DIAGNOSTICO, "grupo": c.SIN_DIAGNOSTICO},
        {"codigo": "POMPE", "patologia": "Enfermedad de Pompe", "grupo": "Glucogenosis"},
        {"codigo": "NUEVA", "patologia": "Una patología nueva", "grupo": c.GRUPO_OTRAS},
    ]


def test_centros_por_nombre_localidad_y_provincia_con_la_fila_sin_turno():
    filas = t.filas_de_centro(
        [
            {"nombre": "Centro La Plata ", "localidad": "La Plata", "provincia": "Buenos Aires"},
            {"nombre": "Centro La Plata", "localidad": "La  Plata", "provincia": "Buenos Aires"},
            {"nombre": "Centro Salta", "localidad": None, "provincia": "Salta"},
        ]
    )
    assert filas == [
        {
            "centro": "Sin turno",
            "localidad": "Sin turno",
            "provincia": "Sin turno",
            "region": "Sin turno",
        },
        {
            "centro": "Centro La Plata",
            "localidad": "La Plata",
            "provincia": "Buenos Aires",
            "region": "Pampeana",
        },
        {
            "centro": "Centro Salta",
            "localidad": "Sin localidad",
            "provincia": "Salta",
            "region": "NOA",
        },
    ]


def test_dim_fecha_dia_por_dia_con_feriados_y_habiles():
    feriados = t.feriados_completos(
        [{"fecha": date(2026, 3, 24), "descripcion": "Día de la Memoria"}],
        date(2025, 1, 1),
        date(2026, 12, 31),
    )
    dias = {d["fecha"]: d for d in t.filas_de_fecha(date(2025, 1, 1), date(2026, 12, 31), feriados)}

    assert len(dias) == 730
    martes = dias[date(2026, 3, 10)]
    assert martes["fecha_id"] == 20260310
    assert (martes["anio"], martes["trimestre"], martes["mes"], martes["dia"]) == (2026, 1, 3, 10)
    assert (martes["nombre_mes"], martes["mes_anio"]) == ("Marzo", "Mar 2026")
    assert martes["anio_mes"] == 202603
    assert (martes["nombre_dia"], martes["es_habil"]) == ("Martes", True)
    assert dias[date(2026, 3, 24)]["es_feriado"] is True
    assert dias[date(2026, 3, 24)]["es_habil"] is False
    assert dias[date(2026, 3, 14)]["es_fin_de_semana"] is True
    # 2026 viene del sistema: no se le suman los feriados fijos que no estén en su tabla.
    assert dias[date(2026, 7, 9)]["es_feriado"] is False
    # 2025 no está en el sistema: lleva los feriados inamovibles.
    assert dias[date(2025, 7, 9)]["feriado"] == "Día de la Independencia"
    assert dias[date(2025, 7, 9)]["es_habil"] is False


@pytest.mark.parametrize(
    ("cambios", "esperado"),
    [
        ({}, (c.SIN_FINANCIAR, "Sin presupuesto")),
        ({"presupuesto_usd": Decimal(500)}, (c.SIN_FINANCIAR, "Presupuestado sin pagar")),
        ({"cobertura_estado": "pendiente"}, (c.SIN_FINANCIAR, "Cobertura pendiente")),
        ({"cobertura_estado": "rechazada"}, (c.SIN_FINANCIAR, "Cobertura rechazada")),
        ({"pagos_particulares": 1}, (c.PARTICULAR, "Pago único")),
        ({"cantidad_cuotas": 1}, (c.PARTICULAR, "1 cuota")),
        ({"cantidad_cuotas": 6, "cobertura_estado": "rechazada"}, (c.PARTICULAR, "6 cuotas")),
        (
            {"cobertura_estado": "autorizada", "obra_social": "OSDE", "cantidad_cuotas": 3},
            (c.OBRA_SOCIAL, "OSDE"),
        ),
    ],
)
def test_financiacion(cambios, esperado):
    assert t.financiacion(fila(**cambios)) == esperado


def test_importes_de_un_plan_en_cuotas_con_cupon():
    importes = t.importes(
        fila(
            estado="en_viaje_corea",
            presupuesto_usd=Decimal("500"),
            cantidad_cuotas=3,
            descuento_plan_usd=Decimal("50"),
            descuento_pagos_usd=Decimal("50"),  # el mismo cupón, en el pago de la primera cuota
            cobrado_usd=Decimal("150"),
            adeudado_usd=Decimal("300"),
            vencido_usd=Decimal("150"),
        ),
        Decimal("300"),
    )
    assert importes == {
        "presupuesto_usd": Decimal("500.00"),
        "descuento_usd": Decimal("50.00"),
        "facturado_usd": Decimal("450.00"),
        "cobrado_usd": Decimal("150.00"),
        "cubierto_os_usd": Decimal("0.00"),
        "adeudado_usd": Decimal("300.00"),
        "vencido_usd": Decimal("150.00"),
        "costo_usd": Decimal("300.00"),
        "margen_usd": Decimal("150.00"),
    }


def test_la_cobertura_cuenta_solo_si_esta_autorizada():
    autorizada = t.importes(
        fila(cobertura_estado="autorizada", importe_cubierto_usd=Decimal("350")), Decimal(300)
    )
    rechazada = t.importes(
        fila(cobertura_estado="rechazada", importe_cubierto_usd=None), Decimal(300)
    )
    assert autorizada["cubierto_os_usd"] == Decimal("350.00")
    assert autorizada["facturado_usd"] == Decimal("350.00")
    assert rechazada["cubierto_os_usd"] == Decimal("0.00")


@pytest.mark.parametrize(
    ("estado", "costo"),
    [
        ("habilitado_turno", "0.00"),
        ("listo_para_retirar", "0.00"),
        ("en_camino_laboratorio", "300.00"),
        ("en_analisis", "300.00"),
        ("finalizado", "300.00"),
    ],
)
def test_el_costo_arranca_cuando_la_muestra_sale_del_centro(estado, costo):
    assert t.importes(fila(estado=estado), Decimal(300))["costo_usd"] == Decimal(costo)


def test_un_estado_que_no_esta_en_el_catalogo_frena_la_carga():
    with pytest.raises(t.ErrorDeTransformacion, match="estado_nuevo"):
        t.estado_id("estado_nuevo")


def test_dias_hasta_resultado():
    assert t.dias_entre(date(2026, 3, 10), date(2026, 4, 9)) == 30
    assert t.dias_entre(date(2026, 3, 10), None) is None
    assert t.dias_entre(date(2026, 3, 10), date(2026, 3, 1)) is None


def test_medicos_por_matricula_con_la_fila_sin_medico():
    filas = t.filas_de_medico(
        [
            {"matricula": " mp-1", "medico": "  Laura   Benítez "},
            {"matricula": "MP-1", "medico": "Otro nombre"},
            {"matricula": "MP-2", "medico": "Martín Acosta"},
        ]
    )
    assert filas == [
        {"matricula": "-", "medico": "Sin médico"},
        {"matricula": "MP-1", "medico": "Laura Benítez"},
        {"matricula": "MP-2", "medico": "Martín Acosta"},
    ]


def test_hecho_busca_el_medico_por_matricula_y_sin_medico_cae_en_la_fila_sin_dato():
    kwargs = {
        "costo_estudio_usd": Decimal(300),
        "financiaciones": {(c.SIN_FINANCIAR, "Sin presupuesto"): 7},
        "patologias": {"-": 1},
        "centros": {t.SIN_TURNO_CLAVE: 1},
        "medicos": {t.SIN_MEDICO_MATRICULA: 1, "MP-1": 3},
    }
    assert t.hecho(fila(medico_matricula=" mp-1"), **kwargs)["medico_id"] == 3
    assert t.hecho(fila(), **kwargs)["medico_id"] == 1
    assert t.hecho(fila(medico_matricula="MP-9"), **kwargs)["medico_id"] == 1


def test_hecho_busca_patologia_y_centro_por_su_clave_del_negocio():
    patologias = {"-": 1, "POMPE": 2}
    centros = {t.SIN_TURNO_CLAVE: 1, ("Centro La Plata", "La Plata", "Buenos Aires"): 5}
    medicos = {t.SIN_MEDICO_MATRICULA: 1, "MP-1": 3}
    financiaciones = {(c.SIN_FINANCIAR, "Sin presupuesto"): 7}

    def hecho(**cambios):
        return t.hecho(
            fila(**cambios),
            costo_estudio_usd=Decimal(300),
            financiaciones=financiaciones,
            patologias=patologias,
            centros=centros,
            medicos=medicos,
        )

    con_todo = hecho(
        patologia_codigo=" pompe",
        centro="Centro La Plata",
        localidad="La Plata ",
        provincia="Buenos Aires",
    )
    assert (con_todo["patologia_id"], con_todo["centro_id"]) == (2, 5)
    assert (con_todo["fecha_id"], con_todo["estado_id"]) == (20260310, 1)
    assert (con_todo["financiacion_id"], con_todo["origen"]) == (7, "sistema")
    # Sin patología o sin turno, o con uno que no está en la dimensión: las filas «sin dato».
    sin_nada = hecho()
    assert (sin_nada["patologia_id"], sin_nada["centro_id"]) == (1, 1)
    desconocido = hecho(patologia_codigo="OTRA", centro="Otro", localidad="X", provincia="Y")
    assert (desconocido["patologia_id"], desconocido["centro_id"]) == (1, 1)
