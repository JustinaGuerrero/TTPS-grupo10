"""Las reglas del negocio que el ETL usa para armar las dimensiones.

Son decisiones del grupo para el tablero (no están en el sistema): los rangos etarios, los grupos de
patologías, las regiones del país y las etapas del circuito del estudio. Cambiarlas acá y volver a
correr `python -m etl cargar` alcanza para que el tablero las use.
"""

# Rangos etarios: (edad desde, edad hasta, rango, etapa de la vida). El orden es el de Power BI.
RANGOS_ETARIOS = (
    (0, 12, "0 a 12", "Menores"),
    (13, 17, "13 a 17", "Menores"),
    (18, 39, "18 a 39", "Adultos"),
    (40, 64, "40 a 64", "Adultos"),
    (65, 200, "65 o más", "Mayores"),
)

# pacientes.tipo_sospecha → cómo se muestra.
TIPOS_DE_SOSPECHA = {"clinica": "Clínica", "familiar": "Familiar"}

# Grupo de cada patología base, por su código de Apigen. Las que agregue el gerente quedan en
# GRUPO_OTRAS hasta que se las sume acá.
GRUPOS_DE_PATOLOGIA = {
    "FABRY": "Esfingolipidosis",
    "GAUCHER": "Esfingolipidosis",
    "ASMD": "Esfingolipidosis",
    "POMPE": "Glucogenosis",
    "MPS1": "Mucopolisacaridosis",
}
GRUPO_OTRAS = "Otras"

SIN_DIAGNOSTICO = "Sin diagnóstico"
SIN_TURNO = "Sin turno"
SIN_MEDICO = "Sin médico"

# Región de cada provincia (las 24 de la tabla provincias del sistema).
REGIONES = {
    "Buenos Aires": "Pampeana",
    "Ciudad Autónoma de Buenos Aires": "Pampeana",
    "Córdoba": "Pampeana",
    "Entre Ríos": "Pampeana",
    "La Pampa": "Pampeana",
    "Santa Fe": "Pampeana",
    "Catamarca": "NOA",
    "Jujuy": "NOA",
    "La Rioja": "NOA",
    "Salta": "NOA",
    "Santiago del Estero": "NOA",
    "Tucumán": "NOA",
    "Chaco": "NEA",
    "Corrientes": "NEA",
    "Formosa": "NEA",
    "Misiones": "NEA",
    "Mendoza": "Cuyo",
    "San Juan": "Cuyo",
    "San Luis": "Cuyo",
    "Chubut": "Patagonia",
    "Neuquén": "Patagonia",
    "Río Negro": "Patagonia",
    "Santa Cruz": "Patagonia",
    "Tierra del Fuego": "Patagonia",
    "Antártida e Islas del Atlántico Sur": "Patagonia",
}
REGION_DESCONOCIDA = "Sin región"

# Los 16 estados del estudio en el orden del circuito: (código, nombre del LEL, etapa).
# Copiados de sistema/src/core/estudios/estados.py.
ESTADOS = (
    ("creado", "Creado", "Administración"),
    ("presupuestado", "Presupuestado", "Administración"),
    ("pendiente_autorizacion", "Pendiente de autorización", "Administración"),
    ("rechazado_obra_social", "Rechazado por obra social", "Administración"),
    ("habilitado_turno", "Habilitado para turno", "Extracción"),
    ("turno_sacado", "Turno sacado", "Extracción"),
    ("listo_para_retirar", "Listo para retirar", "Extracción"),
    ("requiere_nueva_extraccion", "Requiere nueva extracción", "Extracción"),
    ("en_camino_laboratorio", "En camino al laboratorio central", "Logística"),
    ("en_laboratorio_central", "En laboratorio central", "Logística"),
    (
        "pendiente_autorizacion_ministerial",
        "Pendiente de autorización ministerial",
        "Logística",
    ),
    ("pendiente_envio", "Pendiente de envío", "Logística"),
    ("en_viaje_corea", "En viaje a Corea", "Logística"),
    ("en_area_bioinformatica", "En área de bioinformática", "Análisis"),
    ("en_analisis", "En análisis", "Análisis"),
    ("finalizado", "Finalizado", "Finalizado"),
)
ETAPAS = ("Administración", "Extracción", "Logística", "Análisis", "Finalizado")

# Desde estas etapas la muestra ya salió del centro: el estudio ya tiene costo (secuenciación,
# envío y bioinformática). Antes, todavía no gastamos nada.
ETAPAS_CON_COSTO = ("Logística", "Análisis", "Finalizado")

# analisis.resultado → (id, resultado, tiene resultado). None es un estudio sin análisis finalizado.
RESULTADOS = {
    "positivo": (1, "Positivo", "Con resultado"),
    "portador": (2, "Portador", "Con resultado"),
    "negativo": (3, "Negativo", "Con resultado"),
    None: (4, "Sin resultado", "Sin resultado"),
}

# Modalidades de financiación (dim_financiacion).
OBRA_SOCIAL = "Obra social"
PARTICULAR = "Particular"
SIN_FINANCIAR = "Sin financiar"

# Feriados nacionales inamovibles: completan dim_fecha en los años que la tabla feriados del
# sistema no tiene (por ejemplo 2025, para los datos históricos).
FERIADOS_FIJOS = (
    (1, 1, "Año Nuevo"),
    (3, 24, "Día Nacional de la Memoria por la Verdad y la Justicia"),
    (4, 2, "Día del Veterano y de los Caídos en la Guerra de Malvinas"),
    (5, 1, "Día del Trabajador"),
    (5, 25, "Día de la Revolución de Mayo"),
    (6, 20, "Paso a la Inmortalidad del General Manuel Belgrano"),
    (7, 9, "Día de la Independencia"),
    (12, 8, "Inmaculada Concepción de María"),
    (12, 25, "Navidad"),
)

MESES = (
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
)
DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
