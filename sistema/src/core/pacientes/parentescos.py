"""Parentescos de los familiares y su código en la API de familiograma (E09).

La API dibuja el árbol con el parentesco de cada persona respecto del paciente y distingue el lado
materno y el paterno de abuelos, tíos y primos. Por eso el sistema pide ese lado al cargar el
familiar. Cada parentesco lleva el código de la API (1 a 15; el 0 es el paciente) y el sexo, que la
API recibe aparte.

Los valores anteriores sin lado (abuelo, abuela, tio, tia, primo, prima) y «otro» se siguen
aceptando para no invalidar familiares ya cargados, pero no se ofrecen más. Un familiar así no se
puede dibujar hasta que alguien le indique el lado.
"""

CODIGO_DEL_PACIENTE = 0

# parentesco del sistema -> (código de la API, sexo para la API)
PARENTESCOS_DE_LA_API: dict[str, tuple[int, str]] = {
    "madre": (1, "mujer"),
    "padre": (1, "hombre"),
    "hermano": (2, "hombre"),
    "hermana": (2, "mujer"),
    "abuelo_materno": (3, "hombre"),
    "abuela_materna": (3, "mujer"),
    "abuelo_paterno": (4, "hombre"),
    "abuela_paterna": (4, "mujer"),
    "tio_materno": (5, "hombre"),
    "tia_materna": (5, "mujer"),
    "tio_paterno": (6, "hombre"),
    "tia_paterna": (6, "mujer"),
    "primo_materno": (7, "hombre"),
    "prima_materna": (7, "mujer"),
    "primo_paterno": (8, "hombre"),
    "prima_paterna": (8, "mujer"),
    "hijo": (9, "hombre"),
    "hija": (9, "mujer"),
    "medio_hermano_materno": (10, "hombre"),
    "media_hermana_materna": (10, "mujer"),
    "medio_hermano_paterno": (11, "hombre"),
    "media_hermana_paterna": (11, "mujer"),
    "pareja": (12, "no_identificado"),
    "suegro": (13, "hombre"),
    "suegra": (13, "mujer"),
    "sobrino": (14, "hombre"),
    "sobrina": (14, "mujer"),
    "nieto": (15, "hombre"),
    "nieta": (15, "mujer"),
}

# Los que ofrece el formulario.
PARENTESCOS = tuple(PARENTESCOS_DE_LA_API)

# Los que ya no se ofrecen pero siguen siendo válidos en lo que ya está cargado.
PARENTESCOS_SIN_LADO = ("abuelo", "abuela", "tio", "tia", "primo", "prima")
PARENTESCO_OTRO = "otro"
PARENTESCOS_ACEPTADOS = (*PARENTESCOS, *PARENTESCOS_SIN_LADO, PARENTESCO_OTRO)


def etiqueta(parentesco: str) -> str:
    """El parentesco para mostrar: «abuela_materna» → «Abuela materna»."""
    return parentesco.replace("_", " ").capitalize()
