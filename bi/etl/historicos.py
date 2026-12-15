"""Datos históricos simulados: estudios inventados desde BI_FECHA_DESDE hasta hoy.

El sistema tiene pocos datos, así que este script inventa el movimiento de los meses anteriores para
que el tablero muestre tendencias. Los estudios se cargan directo en el data warehouse, con origen
'simulado', nunca en la base del sistema. Se generan con la misma forma que lo que extrae el ETL y
pasan por las mismas transformaciones (transformar.hecho): las reglas son las mismas para los datos
reales y los simulados.

Con la misma semilla y el mismo día, salen siempre los mismos datos. Todos los números de este
archivo son supuestos de la simulación (se explican en la defensa), no datos reales.
"""

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from etl import cargar
from etl import catalogos as c
from etl import transformar as t
from etl.config import Configuracion

SEMILLA_POR_DEFECTO = 10
ESTUDIOS_POR_MES_POR_DEFECTO = 40

# Las 5 patologías base (las mismas de los seeds del sistema): (código, nombre, peso, pesos de
# cada rango etario de catalogos.RANGOS_ETARIOS). Pompe y MPS1 se piden más en chicos; Fabry en
# adultos.
PATOLOGIAS = (
    ("FABRY", "Enfermedad de Fabry", 28, (10, 15, 40, 30, 5)),
    ("POMPE", "Enfermedad de Pompe", 24, (40, 10, 25, 20, 5)),
    ("GAUCHER", "Enfermedad de Gaucher", 20, (25, 10, 30, 25, 10)),
    ("ASMD", "Déficit de esfingomielinasa ácida (ASMD)", 14, (35, 10, 25, 20, 10)),
    ("MPS1", "Mucopolisacaridosis tipo 1", 10, (60, 20, 15, 5, 0)),
)
# Estudios sin diagnóstico presuntivo, sobre el mismo total de pesos.
PESO_SIN_DIAGNOSTICO = 4
PESOS_DE_EDAD_SIN_DIAGNOSTICO = (25, 10, 30, 25, 10)
EDAD_MAXIMA = 90

# Centros de extracción: los 10 de los seeds del sistema (mismo nombre, localidad y provincia, así
# caen en la misma fila del dw) y otros 10 de provincias que el sistema no tiene, para que el
# tablero muestre todo el país. (centro, localidad, provincia, peso).
CENTROS = (
    ("Centro La Plata", "La Plata", "Buenos Aires", 9),
    ("Centro Quilmes", "Quilmes", "Buenos Aires", 6),
    ("Centro Mar del Plata", "Mar del Plata", "Buenos Aires", 5),
    ("Centro Bahía Blanca", "Bahía Blanca", "Buenos Aires", 3),
    ("Centro Palermo", "Palermo", "Ciudad Autónoma de Buenos Aires", 8),
    ("Centro Caballito", "Caballito", "Ciudad Autónoma de Buenos Aires", 6),
    ("Centro Belgrano", "Belgrano", "Ciudad Autónoma de Buenos Aires", 6),
    ("Centro Córdoba", "Córdoba", "Córdoba", 7),
    ("Centro Villa Carlos Paz", "Villa Carlos Paz", "Córdoba", 2),
    ("Centro Río Cuarto", "Río Cuarto", "Córdoba", 2),
    ("Centro Rosario", "Rosario", "Santa Fe", 6),
    ("Centro Santa Fe", "Santa Fe", "Santa Fe", 3),
    ("Centro Mendoza", "Mendoza", "Mendoza", 4),
    ("Centro San Juan", "San Juan", "San Juan", 2),
    ("Centro Tucumán", "San Miguel de Tucumán", "Tucumán", 4),
    ("Centro Salta", "Salta", "Salta", 3),
    ("Centro Corrientes", "Corrientes", "Corrientes", 2),
    ("Centro Posadas", "Posadas", "Misiones", 2),
    ("Centro Neuquén", "Neuquén", "Neuquén", 3),
    ("Centro Comodoro Rivadavia", "Comodoro Rivadavia", "Chubut", 1),
)

# Médicos tratantes simulados: (matrícula, nombre, peso). Nombres inventados; sus matrículas llevan
# SIM para que no se confundan con las de los médicos del sistema.
MEDICOS = (
    ("MP-SIM-101", "Laura Benítez", 9),
    ("MP-SIM-102", "Martín Acosta", 8),
    ("MP-SIM-103", "Valeria Gómez", 7),
    ("MP-SIM-104", "Federico Sosa", 6),
    ("MP-SIM-105", "Carolina Ibarra", 5),
    ("MP-SIM-106", "Pablo Quiroga", 3),
)

# Obras sociales: (nombre, porcentaje de cobertura, peso). Los porcentajes siguen la forma del
# módulo de obras sociales (grupo 9).
OBRAS_SOCIALES = (
    ("OSDE", 80, 6),
    ("IOMA", 100, 5),
    ("Galeno", 70, 3),
    ("Swiss Medical", 80, 3),
    ("Accord Salud", 50, 2),
    ("Federada Salud", 40, 2),
    ("OSECAC", 60, 3),
    ("PAMI", 100, 2),
)

PROBABILIDAD_OBRA_SOCIAL = 0.45
PROBABILIDAD_RECHAZO = 0.12
PROBABILIDAD_NO_PAGA = 0.06
PROBABILIDAD_CUPON = 0.15
PROBABILIDAD_NUEVA_EXTRACCION = 0.03
PROBABILIDAD_FAMILIAR = 0.30
# De las cuotas que ya vencieron, cuántas se pagaron (el resto queda vencido).
PROBABILIDAD_PAGA_LA_CUOTA = 0.90
CUOTAS = ((1, 40), (3, 35), (6, 25))  # (cantidad de cuotas, peso)
DESCUENTOS_DE_CUPON = (10, 15, 20)  # porcentajes

# Resultado del análisis según el tipo de sospecha: pesos de positivo, portador y negativo.
RESULTADOS = {
    "clinica": (22, 10, 68),
    "familiar": (30, 25, 45),
}

# Estacionalidad: cuánto se pide cada mes respecto del promedio (enero, febrero y julio, menos).
ESTACIONALIDAD = (0.70, 0.75, 1.05, 1.10, 1.10, 1.00, 0.85, 1.05, 1.10, 1.10, 1.05, 0.85)
# Cuánto crece la demanda por mes (2 %).
CRECIMIENTO_MENSUAL = 0.02
# El circuito se acelera con el tiempo: los tiempos van de 115 % al principio a 85 % al final.
VELOCIDAD_INICIAL = 1.15
VELOCIDAD_FINAL = 0.85
MESES_HASTA_LA_VELOCIDAD_FINAL = 24

CENTAVOS = Decimal("0.01")


@dataclass(frozen=True)
class ResumenDeHistoricos:
    estudios: int
    desde: date
    hasta: date
    semilla: int


# ---------------------------------------------------------------- calendario


def _meses(desde: date, hasta: date):
    """(año, mes) de cada mes entre las dos fechas, inclusive."""
    anio, mes = desde.year, desde.month
    while (anio, mes) <= (hasta.year, hasta.month):
        yield anio, mes
        anio, mes = (anio + 1, 1) if mes == 12 else (anio, mes + 1)


def _dias_habiles(anio: int, mes: int, desde: date, hasta: date, feriados: dict) -> list[date]:
    dia = max(date(anio, mes, 1), desde)
    dias = []
    while dia.month == mes and dia <= hasta:
        if dia.isoweekday() < 6 and dia not in feriados:
            dias.append(dia)
        dia += timedelta(days=1)
    return dias


def fechas_de_alta(
    rng: random.Random, desde: date, hasta: date, estudios_por_mes: int
) -> list[date]:
    """La fecha de alta de cada estudio simulado, en orden.

    Por mes: el promedio, por la estacionalidad y el crecimiento, ±15 % al azar. El mes en curso
    tiene la parte proporcional a los días hábiles que ya pasaron. Solo días hábiles.
    """
    feriados = t.feriados_completos([], desde, hasta)
    fechas = []
    for numero, (anio, mes) in enumerate(_meses(desde, hasta)):
        habiles = _dias_habiles(anio, mes, desde, hasta, feriados)
        if not habiles:
            continue
        todos = _dias_habiles(anio, mes, date(anio, mes, 1), date(anio, 12, 31), feriados)
        proporcion = len(habiles) / len(todos)
        esperado = (
            estudios_por_mes
            * ESTACIONALIDAD[mes - 1]
            * (1 + CRECIMIENTO_MENSUAL) ** numero
            * rng.uniform(0.85, 1.15)
            * proporcion
        )
        fechas.extend(rng.choice(habiles) for _ in range(round(esperado)))
    return sorted(fechas)


# ---------------------------------------------------------------- un estudio


def _pesos(opciones):
    return [opcion[-1] for opcion in opciones]


def _nacimiento(rng: random.Random, fecha: date, pesos_de_edad) -> date:
    """Fecha de nacimiento con la que, a `fecha`, el paciente cae en un rango sorteado."""
    desde, hasta, _, _ = rng.choices(c.RANGOS_ETARIOS, weights=pesos_de_edad)[0]
    edad = rng.randint(desde, min(hasta, EDAD_MAXIMA))
    try:
        cumple = fecha.replace(year=fecha.year - edad)
    except ValueError:  # 29 de febrero
        cumple = date(fecha.year - edad, 2, 28)
    return cumple - timedelta(days=rng.randint(0, 364))


def _dinero(valor) -> Decimal:
    return Decimal(valor).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def _importe(cantidad_genes: int) -> Decimal:
    """La misma regla del sistema: 500 USD hasta 5 genes y 30 USD por gen adicional."""
    return _dinero(500 + 30 * max(0, cantidad_genes - 5))


def _dividir(total: Decimal, cuotas: int) -> list[Decimal]:
    """Cuotas iguales; la última absorbe los centavos."""
    cuota = (total / cuotas).quantize(CENTAVOS, rounding=ROUND_HALF_UP)
    return [cuota] * (cuotas - 1) + [total - cuota * (cuotas - 1)]


def _camino(rng: random.Random, fecha: date, velocidad: float, destino: dict) -> list:
    """Los estados que recorre el estudio con la fecha de cada uno (algunas, después de hoy)."""
    hitos = [("creado", fecha)]

    def pasar(estado: str, minimo: int, maximo: int) -> None:
        dias = round(rng.randint(minimo, maximo) * velocidad)
        hitos.append((estado, hitos[-1][1] + timedelta(days=dias)))

    pasar("presupuestado", 0, 3)
    if destino["obra_social"]:
        pasar("pendiente_autorizacion", 0, 3)
        if destino["rechazada"]:
            pasar("rechazado_obra_social", 5, 20)
            return hitos
        pasar("habilitado_turno", 5, 20)
    elif destino["no_paga"]:
        return hitos
    else:
        pasar("habilitado_turno", 1, 10)
    extracciones = 2 if destino["nueva_extraccion"] else 1
    for vez in range(extracciones):
        pasar("turno_sacado", 1, 7)
        pasar("listo_para_retirar", 2, 10)
        pasar("en_camino_laboratorio", 1, 4)
        pasar("en_laboratorio_central", 1, 2)
        if vez < extracciones - 1:
            pasar("requiere_nueva_extraccion", 1, 3)
    pasar("pendiente_autorizacion_ministerial", 1, 5)
    pasar("pendiente_envio", 3, 12)
    pasar("en_viaje_corea", 2, 7)
    pasar("en_area_bioinformatica", 5, 10)
    pasar("en_analisis", 1, 5)
    pasar("finalizado", 10, 25)
    return hitos


def simular_estudio(semilla: int, numero: int, fecha: date, hoy: date, velocidad: float) -> dict:
    """Un estudio inventado, con la forma de una fila de extraer.estudios().

    Primero se sortea todo (con un generador propio del estudio, así no depende de los demás ni
    del día en que se corre) y después se mira hasta dónde llegó a `hoy`.
    """
    rng = random.Random(f"{semilla}-{numero}")
    patologias = [(codigo, edades, peso) for codigo, _, peso, edades in PATOLOGIAS]
    patologias.append((None, PESOS_DE_EDAD_SIN_DIAGNOSTICO, PESO_SIN_DIAGNOSTICO))
    patologia, pesos_de_edad, _ = rng.choices(patologias, weights=_pesos(patologias))[0]
    sospecha = "familiar" if rng.random() < PROBABILIDAD_FAMILIAR else "clinica"
    destino = {
        "nacimiento": _nacimiento(rng, fecha, pesos_de_edad),
        "genes": rng.choices(range(1, 13), weights=(10, 12, 14, 16, 18, 8, 6, 5, 4, 3, 2, 2))[0],
        "obra_social": rng.random() < PROBABILIDAD_OBRA_SOCIAL,
        "cual": rng.choices(OBRAS_SOCIALES, weights=_pesos(OBRAS_SOCIALES))[0],
        "rechazada": rng.random() < PROBABILIDAD_RECHAZO,
        "no_paga": rng.random() < PROBABILIDAD_NO_PAGA,
        "cuotas": rng.choices([n for n, _ in CUOTAS], weights=_pesos(CUOTAS))[0],
        "cupon": rng.choice(DESCUENTOS_DE_CUPON) if rng.random() < PROBABILIDAD_CUPON else 0,
        "paga_cuota": [rng.random() < PROBABILIDAD_PAGA_LA_CUOTA for _ in range(6)],
        "nueva_extraccion": rng.random() < PROBABILIDAD_NUEVA_EXTRACCION,
        "centro": rng.choices(CENTROS, weights=_pesos(CENTROS))[0],
        "resultado": rng.choices(
            ("positivo", "portador", "negativo"), weights=RESULTADOS[sospecha]
        )[0],
    }
    hitos = _camino(rng, fecha, velocidad, destino)
    # El médico se sortea con su propio generador: así no cambia nada de lo que ya se simulaba.
    rng_medico = random.Random(f"{semilla}-{numero}-medico")
    medico = rng_medico.choices(MEDICOS, weights=_pesos(MEDICOS))[0]

    def alcanzo(estado: str) -> date | None:
        """La última fecha en que llegó a `estado`, si fue hasta hoy."""
        fechas = [dia for nombre, dia in hitos if nombre == estado and dia <= hoy]
        return fechas[-1] if fechas else None

    fila = {
        "estudio_id": numero,
        "codigo": f"SIM-{fecha.year}-{numero:05d}",
        "estado": [nombre for nombre, dia in hitos if dia <= hoy][-1],
        "fecha": fecha,
        "fecha_nacimiento": destino["nacimiento"],
        "tipo_sospecha": sospecha,
        "medico_matricula": medico[0],
        "medico": medico[1],
        "patologia_codigo": patologia,
        "centro": None,
        "localidad": None,
        "provincia": None,
        "cantidad_genes": None,
        "presupuesto_usd": None,
        "cantidad_cuotas": None,
        "descuento_plan_usd": None,
        "cobrado_usd": Decimal("0.00"),
        "descuento_pagos_usd": Decimal("0.00"),
        "pagos_particulares": 0,
        "cobertura_estado": None,
        "importe_cubierto_usd": None,
        "obra_social": None,
        "adeudado_usd": Decimal("0.00"),
        "vencido_usd": Decimal("0.00"),
        "fecha_primer_resultado": None,
        "resultado": None,
    }
    if alcanzo("presupuestado"):
        fila["cantidad_genes"] = destino["genes"]
        fila["presupuesto_usd"] = _importe(destino["genes"])
    total = fila["presupuesto_usd"]
    habilitado = alcanzo("habilitado_turno")

    if destino["obra_social"] and alcanzo("pendiente_autorizacion"):
        fila["obra_social"], porcentaje, _ = destino["cual"]
        fila["cobertura_estado"] = "pendiente"
        if alcanzo("rechazado_obra_social"):
            fila["cobertura_estado"] = "rechazada"
        if habilitado:
            fila["cobertura_estado"] = "autorizada"
            cubierto = _dinero(total * porcentaje / 100)
            fila["importe_cubierto_usd"] = cubierto
            if cubierto < total:
                # La diferencia la paga el paciente, en una cuota, para quedar habilitado.
                fila.update(
                    cantidad_cuotas=1,
                    descuento_plan_usd=Decimal("0.00"),
                    cobrado_usd=total - cubierto,
                    pagos_particulares=1,
                )
    elif habilitado:
        _plan_en_cuotas(fila, destino, total, habilitado, hoy)

    if alcanzo("turno_sacado"):
        fila["centro"], fila["localidad"], fila["provincia"], _ = destino["centro"]
    finalizado = alcanzo("finalizado")
    if finalizado:
        fila["fecha_primer_resultado"] = finalizado
        fila["resultado"] = destino["resultado"]
    return fila


def _plan_en_cuotas(fila: dict, destino: dict, total: Decimal, pagado: date, hoy: date) -> None:
    """Plan de 1, 3 o 6 cuotas: la primera se paga al armarlo; las demás vencen cada 30 días."""
    descuento = _dinero(total * destino["cupon"] / 100)
    cobrado = adeudado = vencido = Decimal("0.00")
    pagos = 0
    for numero, importe in enumerate(_dividir(total - descuento, destino["cuotas"])):
        vencimiento = pagado + timedelta(days=30 * numero)
        if numero == 0 or (vencimiento <= hoy and destino["paga_cuota"][numero]):
            cobrado += importe
            pagos += 1
        else:
            adeudado += importe
            if vencimiento < hoy:
                vencido += importe
    fila.update(
        cantidad_cuotas=destino["cuotas"],
        descuento_plan_usd=descuento,
        descuento_pagos_usd=descuento,
        cobrado_usd=cobrado,
        pagos_particulares=pagos,
        adeudado_usd=adeudado,
        vencido_usd=vencido,
    )


# ---------------------------------------------------------------- todos


def simular(
    semilla: int, desde: date, hoy: date, estudios_por_mes: int = ESTUDIOS_POR_MES_POR_DEFECTO
) -> list[dict]:
    """Todos los estudios simulados de `desde` a `hoy`.

    Con la misma semilla, los estudios de los meses cerrados son siempre los mismos; correrlo otro
    día solo los hace avanzar en el circuito y suma los del mes en curso.
    """
    rng = random.Random(semilla)
    estudios = []
    for numero, fecha in enumerate(fechas_de_alta(rng, desde, hoy, estudios_por_mes), start=1):
        meses = (fecha.year - desde.year) * 12 + fecha.month - desde.month
        avance = min(1.0, meses / MESES_HASTA_LA_VELOCIDAD_FINAL)
        velocidad = VELOCIDAD_INICIAL + (VELOCIDAD_FINAL - VELOCIDAD_INICIAL) * avance
        estudios.append(simular_estudio(semilla, numero, fecha, hoy, velocidad))
    return estudios


def filas_de_patologia() -> list[dict]:
    return t.filas_de_patologia(
        [{"codigo_apigen": codigo, "nombre": nombre} for codigo, nombre, *_ in PATOLOGIAS]
    )


def filas_de_centro() -> list[dict]:
    return t.filas_de_centro(
        [
            {"nombre": centro, "localidad": localidad, "provincia": provincia}
            for centro, localidad, provincia, _ in CENTROS
        ]
    )


def filas_de_medico() -> list[dict]:
    return t.filas_de_medico(
        [{"matricula": matricula, "medico": nombre} for matricula, nombre, _ in MEDICOS]
    )


def cargar_historicos(
    dw: sa.Engine,
    config: Configuracion,
    semilla: int = SEMILLA_POR_DEFECTO,
    estudios_por_mes: int = ESTUDIOS_POR_MES_POR_DEFECTO,
) -> ResumenDeHistoricos:
    """Genera los estudios simulados y reemplaza los hechos de origen 'simulado' del dw.

    No pisa lo que cargó el ETL desde el sistema: agrega los días, patologías y centros que
    falten, sin cambiar los que ya están.
    """
    with dw.begin() as conexion:
        if not cargar.hay_esquema(conexion):
            raise cargar.ErrorDeCarga(cargar.FALTA_EL_ESQUEMA)
        hoy = cargar.hoy_en_argentina(conexion)
        if config.fecha_desde > hoy:
            raise cargar.ErrorDeCarga("BI_FECHA_DESDE es posterior a hoy: no hay nada que simular.")
        estudios = simular(semilla, config.fecha_desde, hoy, estudios_por_mes)

        hasta = date(hoy.year, 12, 31)
        dias = t.filas_de_fecha(
            config.fecha_desde, hasta, t.feriados_completos([], config.fecha_desde, hasta)
        )
        cargar.upsert(conexion, "dim_fecha", ("fecha_id",), dias, actualizar=False)
        cargar.upsert(conexion, "dim_perfil_paciente", ("perfil_id",), t.filas_de_perfil())
        cargar.upsert(conexion, "dim_estado", ("estado_id",), t.filas_de_estado())
        cargar.upsert(conexion, "dim_resultado", ("resultado_id",), t.filas_de_resultado())
        patologias, centros = cargar.cargar_patologias_y_centros(
            conexion, filas_de_patologia(), filas_de_centro(), actualizar=False
        )
        medicos = cargar.cargar_medicos(conexion, filas_de_medico(), actualizar=False)
        financiaciones = cargar.asegurar_financiaciones(
            conexion, {t.financiacion(estudio) for estudio in estudios}
        )
        hechos = [
            t.hecho(
                estudio,
                costo_estudio_usd=config.costo_estudio_usd,
                financiaciones=financiaciones,
                patologias=patologias,
                centros=centros,
                medicos=medicos,
                origen="simulado",
            )
            for estudio in estudios
        ]
        cargar.reemplazar_hechos(conexion, "simulado", hechos)
    return ResumenDeHistoricos(
        estudios=len(hechos), desde=config.fecha_desde, hasta=hoy, semilla=semilla
    )
