"""Cliente del módulo SNOMED (módulo 2, API de síntomas SNOMED CT), según docs/apis/snomed.md.

Función que usa el sistema:

- buscar_terminos("fieb", "sintoma")  → [TerminoSnomed("386661006", "fiebre"), ...]
  (GET /functions/v1/terminologia/sintomas?q=&limite=)
- buscar_terminos("cardio", "especialidad")  → [TerminoSnomed("394579002", "Cardiología")]

El módulo solo busca síntomas. Las especialidades salen de un catálogo local con sus códigos
SNOMED (ESPECIALIDADES), así que nunca llaman al módulo.

Al módulo solo va el texto que se escribió en el buscador. La clave del grupo va en el header
X-API-Key (SNOMED_KEY, solo en .env) y el header x-region elige la región más rápida del módulo.
Lanza ErrorDeIntegracion (src/integraciones/base.py) con un mensaje para mostrar si el módulo
no responde, rechaza el pedido o devuelve algo fuera del contrato. Con USE_MOCKS=1 responde con
tests/fixtures/apis/snomed/terminos_sintoma.json.

Si no se pasa `cliente=`, se arma con SNOMED_URL, SNOMED_KEY y USE_MOCKS de la configuración.
"""

import re
import unicodedata
from dataclasses import dataclass

from flask import current_app

from src.integraciones.base import ClienteApi

NOMBRE = "SNOMED"
URL_POR_DEFECTO = "https://hwmpslajqivdqeaylhdc.supabase.co"
RUTA_DE_SINTOMAS = "functions/v1/terminologia/sintomas"
# Con esta región el módulo responde en ≈ 1,2 s en vez de ≈ 8 s.
REGION = "us-east-1"
TIPOS = ("sintoma", "especialidad")
MINIMO_DE_LETRAS = 3
LIMITE_POR_DEFECTO = 15
# El módulo acepta un límite de 1 a 50.
LIMITE_MAXIMO = 50


@dataclass(frozen=True)
class TerminoSnomed:
    codigo: str
    termino: str


# Especialidades clínicas de SNOMED CT para el registro y el alta de médicos. El módulo no las
# busca: el buscador filtra esta lista.
ESPECIALIDADES = (
    TerminoSnomed("394577000", "Anestesiología"),
    TerminoSnomed("394579002", "Cardiología"),
    TerminoSnomed("394609007", "Cirugía general"),
    TerminoSnomed("394611003", "Cirugía plástica"),
    TerminoSnomed("394802001", "Clínica médica"),
    TerminoSnomed("394806003", "Cuidados paliativos"),
    TerminoSnomed("394582007", "Dermatología"),
    TerminoSnomed("394914008", "Diagnóstico por imágenes"),
    TerminoSnomed("394583002", "Endocrinología"),
    TerminoSnomed("394584008", "Gastroenterología"),
    TerminoSnomed("394580004", "Genética clínica"),
    TerminoSnomed("394811001", "Geriatría"),
    TerminoSnomed("394586005", "Ginecología"),
    TerminoSnomed("394803006", "Hematología"),
    TerminoSnomed("394807007", "Infectología"),
    TerminoSnomed("394602003", "Medicina física y rehabilitación"),
    TerminoSnomed("394814009", "Medicina general y familiar"),
    TerminoSnomed("394821009", "Medicina laboral"),
    TerminoSnomed("394589003", "Nefrología"),
    TerminoSnomed("394590007", "Neumonología"),
    TerminoSnomed("394610002", "Neurocirugía"),
    TerminoSnomed("394591006", "Neurología"),
    TerminoSnomed("394585009", "Obstetricia y ginecología"),
    TerminoSnomed("394594003", "Oftalmología"),
    TerminoSnomed("394593009", "Oncología"),
    TerminoSnomed("394604002", "Otorrinolaringología"),
    TerminoSnomed("394915009", "Patología"),
    TerminoSnomed("394537008", "Pediatría"),
    TerminoSnomed("394587001", "Psiquiatría"),
    TerminoSnomed("394588006", "Psiquiatría infantojuvenil"),
    TerminoSnomed("394810000", "Reumatología"),
    TerminoSnomed("394801008", "Traumatología y ortopedia"),
    TerminoSnomed("394612005", "Urología"),
)


def cliente_por_defecto() -> ClienteApi:
    config = current_app.config
    clave = config.get("SNOMED_KEY") or ""
    return ClienteApi(
        NOMBRE,
        config.get("SNOMED_URL") or URL_POR_DEFECTO,
        headers={"X-API-Key": clave} if clave else {},
        usar_mocks=bool(config.get("USE_MOCKS")),
    )


def buscar_terminos(
    texto: str,
    tipo: str = "sintoma",
    *,
    limite: int = LIMITE_POR_DEFECTO,
    cliente: ClienteApi | None = None,
) -> list[TerminoSnomed]:
    """Términos de SNOMED que coinciden con `texto`, para los buscadores (E07, E36, E09).

    Con menos de 3 letras devuelve una lista vacía sin buscar. Los síntomas los busca el
    módulo (con coincidencia exacta, por prefijo, con errores de tipeo o por significado); las
    especialidades, el catálogo local. Con USE_MOCKS=1 se devuelve terminos_sintoma.json entero,
    sin filtrar por `texto`.
    """
    if tipo not in TIPOS:
        raise ValueError(f"El tipo va como {' o '.join(TIPOS)}.")
    texto = (texto or "").strip()
    if len(texto) < MINIMO_DE_LETRAS:
        return []
    limite = max(1, min(int(limite), LIMITE_MAXIMO))
    if tipo == "especialidad":
        return buscar_especialidades(texto, limite)

    cliente = cliente or cliente_por_defecto()
    respuesta = cliente.get(
        RUTA_DE_SINTOMAS,
        params={"q": texto, "limite": limite},
        headers={"x-region": REGION},
        mock="terminos_sintoma",
    )
    datos = respuesta.datos
    resultados = datos.get("resultados") if isinstance(datos, dict) else None
    if not isinstance(resultados, list):
        raise cliente.formato_inesperado()
    terminos: dict[str, TerminoSnomed] = {}
    try:
        for fila in resultados:
            # El SCTID va siempre como texto: como número perdería precisión.
            codigo = str(fila["sctid"]).strip()
            termino = str(fila["termino_preferido"]).strip()
            if not codigo or not termino:
                raise ValueError("término sin código o sin texto")
            # El módulo los devuelve en minúscula («fiebre»); el sistema los muestra «Fiebre».
            termino = termino[0].upper() + termino[1:]
            terminos.setdefault(codigo, TerminoSnomed(codigo=codigo, termino=termino))
    except (KeyError, TypeError, ValueError):
        raise cliente.formato_inesperado() from None
    return list(terminos.values())


def buscar_especialidades(texto: str, limite: int = LIMITE_POR_DEFECTO) -> list[TerminoSnomed]:
    """Las especialidades del catálogo local cuyo nombre contiene `texto`, sin importar tildes
    ni mayúsculas. Primero las que empiezan con lo escrito."""
    buscado = _normalizar(texto)
    if not buscado:
        return []
    coincidentes = [e for e in ESPECIALIDADES if buscado in _normalizar(e.termino)]
    coincidentes.sort(key=lambda e: (not _normalizar(e.termino).startswith(buscado), e.termino))
    return coincidentes[:limite]


def _normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sin_tildes.lower()).strip()
