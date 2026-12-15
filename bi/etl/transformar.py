"""T del ETL: limpia lo extraído y arma las filas de las dimensiones y de la tabla de hechos.

Son funciones puras (no usan la base): se prueban sin Postgres y las puede reusar el generador de
datos históricos. Las reglas del negocio (rangos, grupos, regiones, etapas) están en catalogos.py.
"""

import unicodedata
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from etl import catalogos as c

CENTAVOS = Decimal("0.01")
CERO = Decimal("0.00")


class ErrorDeTransformacion(Exception):
    """Un dato del sistema que el ETL no sabe clasificar; el mensaje dice cuál y dónde agregarlo."""


# ---------------------------------------------------------------- limpieza


def dinero(valor) -> Decimal:
    """Importe en USD con dos decimales; nulo → 0."""
    if valor is None:
        return CERO
    return Decimal(valor).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def limpiar(texto, por_defecto: str) -> str:
    """Saca espacios de más; nulo o vacío → el valor por defecto."""
    if texto is None:
        return por_defecto
    limpio = " ".join(str(texto).split())
    return limpio or por_defecto


def _clave(texto: str) -> str:
    """'  córdoba ' → 'cordoba': para comparar nombres sin importar tildes ni mayúsculas."""
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sin_tildes.lower().split())


_REGIONES_POR_CLAVE = {_clave(provincia): region for provincia, region in c.REGIONES.items()}


# ---------------------------------------------------------------- dim_fecha


def fecha_id(dia: date) -> int:
    """10/03/2026 → 20260310."""
    return dia.year * 10000 + dia.month * 100 + dia.day


def feriados_completos(feriados_del_sistema: list[dict], desde: date, hasta: date) -> dict:
    """Fecha → motivo. A los años que el sistema no tiene les suma los feriados inamovibles."""
    por_fecha = {f["fecha"]: limpiar(f["descripcion"], "Feriado") for f in feriados_del_sistema}
    anios_del_sistema = {dia.year for dia in por_fecha}
    for anio in range(desde.year, hasta.year + 1):
        if anio in anios_del_sistema:
            continue
        for mes, dia, motivo in c.FERIADOS_FIJOS:
            por_fecha[date(anio, mes, dia)] = motivo
    return por_fecha


def filas_de_fecha(desde: date, hasta: date, feriados: dict) -> list[dict]:
    """Una fila por día, de `desde` a `hasta` inclusive."""
    filas = []
    dia = desde
    while dia <= hasta:
        trimestre = (dia.month - 1) // 3 + 1
        dia_semana = dia.isoweekday()
        feriado = feriados.get(dia)
        fin_de_semana = dia_semana >= 6
        nombre_mes = c.MESES[dia.month - 1]
        filas.append(
            {
                "fecha_id": fecha_id(dia),
                "fecha": dia,
                "anio": dia.year,
                "semestre": 1 if dia.month <= 6 else 2,
                "trimestre": trimestre,
                "nombre_trimestre": f"T{trimestre}",
                "mes": dia.month,
                "nombre_mes": nombre_mes,
                "mes_anio": f"{nombre_mes[:3]} {dia.year}",
                "anio_mes": dia.year * 100 + dia.month,
                "dia": dia.day,
                "dia_semana": dia_semana,
                "nombre_dia": c.DIAS[dia_semana - 1],
                "es_fin_de_semana": fin_de_semana,
                "es_feriado": feriado is not None,
                "feriado": feriado,
                "es_habil": not fin_de_semana and feriado is None,
            }
        )
        dia += timedelta(days=1)
    return filas


# ---------------------------------------------------------------- dim_patologia y dim_centro
# Las dos tienen clave subrogada en el dw: acá se arma su clave del negocio, que es lo que se
# compara entre el sistema, los datos simulados y lo que ya está cargado.

SIN_DIAGNOSTICO_CODIGO = "-"
SIN_TURNO_CLAVE = (c.SIN_TURNO, c.SIN_TURNO, c.SIN_TURNO)


def codigo_de_patologia(codigo) -> str:
    """' pompe ' → 'POMPE'; sin código → '-' (Sin diagnóstico)."""
    return limpiar(codigo, SIN_DIAGNOSTICO_CODIGO).upper()


def grupo_de_patologia(codigo: str) -> str:
    return c.GRUPOS_DE_PATOLOGIA.get(codigo, c.GRUPO_OTRAS)


def fila_de_patologia(codigo, nombre) -> dict:
    codigo = codigo_de_patologia(codigo)
    return {
        "codigo": codigo,
        "patologia": limpiar(nombre, codigo),
        "grupo": grupo_de_patologia(codigo),
    }


def filas_de_patologia(patologias: list[dict]) -> list[dict]:
    """Una fila por código (la primera que aparece), más la de «Sin diagnóstico»."""
    filas = {
        SIN_DIAGNOSTICO_CODIGO: {
            "codigo": SIN_DIAGNOSTICO_CODIGO,
            "patologia": c.SIN_DIAGNOSTICO,
            "grupo": c.SIN_DIAGNOSTICO,
        }
    }
    for patologia in patologias:
        fila = fila_de_patologia(patologia["codigo_apigen"], patologia["nombre"])
        filas.setdefault(fila["codigo"], fila)
    return list(filas.values())


def region_de(provincia: str) -> str:
    return _REGIONES_POR_CLAVE.get(_clave(provincia), c.REGION_DESCONOCIDA)


def fila_de_centro(nombre, localidad, provincia) -> dict:
    provincia = limpiar(provincia, "Sin provincia")
    return {
        "centro": limpiar(nombre, "Centro sin nombre"),
        "localidad": limpiar(localidad, "Sin localidad"),
        "provincia": provincia,
        "region": region_de(provincia),
    }


def clave_de_centro(fila: dict) -> tuple[str, str, str]:
    return (fila["centro"], fila["localidad"], fila["provincia"])


def filas_de_centro(centros: list[dict]) -> list[dict]:
    """Una fila por centro (centro, localidad y provincia), más la de «Sin turno»."""
    sin_turno = dict(zip(("centro", "localidad", "provincia"), SIN_TURNO_CLAVE, strict=True))
    filas = {SIN_TURNO_CLAVE: sin_turno | {"region": c.SIN_TURNO}}
    for centro in centros:
        fila = fila_de_centro(centro["nombre"], centro["localidad"], centro["provincia"])
        filas.setdefault(clave_de_centro(fila), fila)
    return list(filas.values())


# ---------------------------------------------------------------- dim_medico
# Clave subrogada en el dw; la del negocio es la matrícula.

SIN_MEDICO_MATRICULA = "-"


def matricula_de(matricula) -> str:
    """' mp-1 ' → 'MP-1'; sin matrícula → '-' (Sin médico)."""
    return limpiar(matricula, SIN_MEDICO_MATRICULA).upper()


def fila_de_medico(matricula, nombre) -> dict:
    matricula = matricula_de(matricula)
    return {"matricula": matricula, "medico": limpiar(nombre, matricula)}


def filas_de_medico(medicos: list[dict]) -> list[dict]:
    """Una fila por matrícula (la primera que aparece), más la de «Sin médico»."""
    filas = {SIN_MEDICO_MATRICULA: {"matricula": SIN_MEDICO_MATRICULA, "medico": c.SIN_MEDICO}}
    for medico in medicos:
        fila = fila_de_medico(medico["matricula"], medico["medico"])
        filas.setdefault(fila["matricula"], fila)
    return list(filas.values())


# ---------------------------------------------------------------- dimensiones fijas


def filas_de_perfil() -> list[dict]:
    """Todas las combinaciones de rango etario y tipo de sospecha (10 filas)."""
    filas = []
    sospechas = list(c.TIPOS_DE_SOSPECHA.values())
    for i, (_, _, rango, etapa) in enumerate(c.RANGOS_ETARIOS):
        for j, sospecha in enumerate(sospechas):
            filas.append(
                {
                    "perfil_id": i * len(sospechas) + j + 1,
                    "etapa_de_vida": etapa,
                    "rango_etario": rango,
                    "orden_rango": i + 1,
                    "tipo_sospecha": sospecha,
                }
            )
    return filas


def filas_de_estado() -> list[dict]:
    orden_de_etapa = {etapa: i + 1 for i, etapa in enumerate(c.ETAPAS)}
    return [
        {
            "estado_id": i + 1,
            "codigo": codigo,
            "estado": nombre,
            "etapa": etapa,
            "orden_etapa": orden_de_etapa[etapa],
        }
        for i, (codigo, nombre, etapa) in enumerate(c.ESTADOS)
    ]


def filas_de_resultado() -> list[dict]:
    return [
        {"resultado_id": id_, "resultado": resultado, "tiene_resultado": tiene}
        for id_, resultado, tiene in c.RESULTADOS.values()
    ]


# ---------------------------------------------------------------- claves de cada estudio


def edad(nacimiento: date, dia: date) -> int:
    """Años cumplidos a `dia`. Una fecha de nacimiento posterior (dato sucio) cuenta como 0."""
    anios = dia.year - nacimiento.year - ((dia.month, dia.day) < (nacimiento.month, nacimiento.day))
    return max(0, anios)


def perfil_id(nacimiento: date, dia: date, tipo_sospecha: str) -> int:
    anios = edad(nacimiento, dia)
    sospechas = list(c.TIPOS_DE_SOSPECHA)
    i = next(
        (i for i, (desde, hasta, _, _) in enumerate(c.RANGOS_ETARIOS) if desde <= anios <= hasta),
        len(c.RANGOS_ETARIOS) - 1,
    )
    j = sospechas.index(tipo_sospecha) if tipo_sospecha in sospechas else 0
    return i * len(sospechas) + j + 1


_ESTADOS = {codigo: (i + 1, etapa) for i, (codigo, _, etapa) in enumerate(c.ESTADOS)}


def estado_id(codigo: str) -> int:
    if codigo not in _ESTADOS:
        raise ErrorDeTransformacion(
            f"El estado «{codigo}» no está en etl/catalogos.py (ESTADOS): agregalo con su etapa."
        )
    return _ESTADOS[codigo][0]


def etapa_de(codigo: str) -> str:
    estado_id(codigo)
    return _ESTADOS[codigo][1]


def resultado_id(resultado: str | None) -> int:
    return c.RESULTADOS.get(resultado, c.RESULTADOS[None])[0]


def financiacion(fila: dict) -> tuple[str, str]:
    """(modalidad, detalle) del estudio. La obra social autorizada manda sobre lo particular."""
    cobertura = fila["cobertura_estado"]
    if cobertura == "autorizada":
        return c.OBRA_SOCIAL, limpiar(fila["obra_social"], "Obra social sin nombre")
    cuotas = fila["cantidad_cuotas"]
    if cuotas:
        return c.PARTICULAR, "1 cuota" if cuotas == 1 else f"{cuotas} cuotas"
    if fila["pagos_particulares"]:
        return c.PARTICULAR, "Pago único"
    if cobertura == "pendiente":
        return c.SIN_FINANCIAR, "Cobertura pendiente"
    if cobertura == "rechazada":
        return c.SIN_FINANCIAR, "Cobertura rechazada"
    if fila["presupuesto_usd"] is not None:
        return c.SIN_FINANCIAR, "Presupuestado sin pagar"
    return c.SIN_FINANCIAR, "Sin presupuesto"


# ---------------------------------------------------------------- medidas


def importes(fila: dict, costo_estudio_usd: Decimal) -> dict:
    """Las medidas en USD del estudio.

    facturado = cobrado + cubierto por la obra social + adeudado en cuotas (lo comprometido).
    costo = el supuesto BI_COSTO_ESTUDIO_USD si la muestra ya salió del centro, si no 0.
    margen = facturado − costo.
    """
    if fila["cantidad_cuotas"]:
        descuento = dinero(fila["descuento_plan_usd"])
    else:
        descuento = dinero(fila["descuento_pagos_usd"])
    cobrado = dinero(fila["cobrado_usd"])
    if fila["cobertura_estado"] == "autorizada":
        cubierto = dinero(fila["importe_cubierto_usd"])
    else:
        cubierto = CERO
    adeudado = dinero(fila["adeudado_usd"])
    facturado = cobrado + cubierto + adeudado
    if etapa_de(fila["estado"]) in c.ETAPAS_CON_COSTO:
        costo = dinero(costo_estudio_usd)
    else:
        costo = CERO
    return {
        "presupuesto_usd": dinero(fila["presupuesto_usd"]),
        "descuento_usd": descuento,
        "facturado_usd": facturado,
        "cobrado_usd": cobrado,
        "cubierto_os_usd": cubierto,
        "adeudado_usd": adeudado,
        "vencido_usd": dinero(fila["vencido_usd"]),
        "costo_usd": costo,
        "margen_usd": facturado - costo,
    }


def dias_entre(desde: date, hasta: date | None) -> int | None:
    """Días de `desde` a `hasta`; nulo si no hay fin o si el fin es anterior (dato sucio)."""
    if hasta is None or hasta < desde:
        return None
    return (hasta - desde).days


# ---------------------------------------------------------------- tabla de hechos


def hecho(
    fila: dict,
    *,
    costo_estudio_usd: Decimal,
    financiaciones: dict,
    patologias: dict,
    centros: dict,
    medicos: dict,
    origen: str = "sistema",
) -> dict:
    """La fila de hecho_estudio de un estudio extraído.

    Los diccionarios dan el id del dw de cada clave del negocio: `financiaciones` por (modalidad,
    detalle), `patologias` por código, `centros` por (centro, localidad, provincia) y `medicos` por
    matrícula. Una patología, un centro o un médico que no está en su dimensión cae en «Sin
    diagnóstico», «Sin turno» o «Sin médico».
    """
    dia = fila["fecha"]
    patologia = patologias.get(codigo_de_patologia(fila["patologia_codigo"]))
    if fila["centro"] is None:
        clave = SIN_TURNO_CLAVE
    else:
        clave = clave_de_centro(
            fila_de_centro(fila["centro"], fila["localidad"], fila["provincia"])
        )
    centro = centros.get(clave)
    return {
        "origen": origen,
        "estudio_id": fila["estudio_id"],
        "codigo_estudio": fila["codigo"],
        "fecha_id": fecha_id(dia),
        "patologia_id": patologia or patologias[SIN_DIAGNOSTICO_CODIGO],
        "centro_id": centro or centros[SIN_TURNO_CLAVE],
        "medico_id": medicos.get(matricula_de(fila.get("medico_matricula")))
        or medicos[SIN_MEDICO_MATRICULA],
        "perfil_id": perfil_id(fila["fecha_nacimiento"], dia, fila["tipo_sospecha"]),
        "financiacion_id": financiaciones[financiacion(fila)],
        "resultado_id": resultado_id(fila["resultado"]),
        "estado_id": estado_id(fila["estado"]),
        "cantidad": 1,
        "cantidad_genes": fila["cantidad_genes"],
        **importes(fila, costo_estudio_usd),
        "dias_hasta_resultado": dias_entre(dia, fila["fecha_primer_resultado"]),
    }
