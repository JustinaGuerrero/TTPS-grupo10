"""Cliente del módulo FedEx, el que retira los sample sets (E30 Programar retiro, E31 Despachar).

FedEx no llama al sistema. El sistema le manda el lugar y la fecha del retiro; FedEx da de alta el
pedido y devuelve su UUID y una URL de seguimiento. El estado de esa URL pasa de PROGRAMADO a
RETIRADO cuando llega la fecha. El contrato es el de la presentación del grupo 3 y está en
docs/apis/fedex.md. POST /retiros pide Basic Auth (FEDEX_USER y FEDEX_PASS); el seguimiento por
UUID es público.

Funciones que usa el sistema:

- programar_retiro(dia, hora, lugar) → RetiroFedex(id, url_estado)      (E30)
- estado_retiro(url_estado) → "programado", "retirado" u otro texto      (E31)
  (FedEx responde PROGRAMADO o RETIRADO; el sistema lo pasa a minúsculas)

Lanzan ErrorDeIntegracion (src/integraciones/base.py) con un mensaje para mostrar si FedEx no
responde, rechaza el pedido o devuelve algo fuera del borrador. Con USE_MOCKS=1 responden con
tests/fixtures/apis/fedex/: programar_retiro agrega a la URL de prueba el día y la hora
programados, y estado_retiro responde "retirado" si ya pasaron y "programado" si no.

Si no se pasa `cliente=`, se arma con FEDEX_URL, FEDEX_USER, FEDEX_PASS y USE_MOCKS.
"""

import base64
from dataclasses import dataclass
from datetime import date, datetime, time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from flask import current_app

from src.core.calendario import ZONA_HORARIA
from src.core.calendario import ahora as ahora_en_argentina
from src.integraciones.base import ClienteApi

NOMBRE = "FedEx"
ESTADO_PROGRAMADO = "programado"
ESTADO_RETIRADO = "retirado"


@dataclass(frozen=True)
class RetiroFedex:
    """El pedido de retiro dado de alta en FedEx: su id y la URL donde se consulta su estado."""

    id: str
    url_estado: str


def cliente_por_defecto() -> ClienteApi:
    config = current_app.config
    return ClienteApi(
        NOMBRE,
        config.get("FEDEX_URL"),
        headers=_autorizacion(config.get("FEDEX_USER"), config.get("FEDEX_PASS")),
        usar_mocks=bool(config.get("USE_MOCKS")),
    )


def _autorizacion(usuario: str | None, contrasena: str | None) -> dict[str, str]:
    """El header Basic Auth del grupo. Sin usuario o sin contraseña no manda nada."""
    if not usuario or not contrasena:
        return {}
    credencial = base64.b64encode(f"{usuario}:{contrasena}".encode()).decode()
    return {"Authorization": f"Basic {credencial}"}


def programar_retiro(
    dia: date, hora: time, lugar: str, *, cliente: ClienteApi | None = None
) -> RetiroFedex:
    """E30.3: le manda a FedEx el lugar y la fecha del retiro (día y hora de Argentina, sin zona),
    y devuelve el pedido con su UUID y la URL de seguimiento."""
    if not lugar or not lugar.strip():
        raise ValueError("Falta el lugar del retiro.")
    cliente = cliente or cliente_por_defecto()
    respuesta = cliente.post(
        "retiros",
        json={
            "lugar": lugar.strip(),
            "fecha_programada": datetime.combine(dia, hora).strftime("%Y-%m-%dT%H:%M:%S"),
        },
        mock="programar",
    )
    datos = respuesta.datos
    try:
        retiro = datos["retiro"]
        id_ = str(retiro["id"]).strip()
        url_estado = str(retiro["url_seguimiento"]).strip()
    except (KeyError, TypeError):
        raise cliente.formato_inesperado() from None
    if not id_ or not _es_url(url_estado):
        raise cliente.formato_inesperado()
    if cliente.usar_mocks:
        # Cada pedido de prueba tiene su URL, y lleva adentro cuándo es el retiro.
        sufijo = uuid4().hex[:8]
        para = datetime.combine(dia, hora).isoformat(timespec="minutes")
        id_ = f"{id_}-{sufijo}"
        url_estado = f"{url_estado}-{sufijo}?{urlencode({'para': para})}"
    return RetiroFedex(id=id_, url_estado=url_estado)


def estado_retiro(
    url_estado: str, *, cliente: ClienteApi | None = None, ahora: datetime | None = None
) -> str:
    """E31: consulta la URL de seguimiento del retiro (GET público, sin Basic Auth). FedEx responde
    PROGRAMADO o RETIRADO; devuelve "programado", "retirado" u otro texto que mande FedEx. `ahora` es para los tests: con mocks, define si ya pasó el retiro."""
    cliente = cliente or cliente_por_defecto()
    if (
        not cliente.usar_mocks
        and urlsplit(url_estado).netloc != urlsplit(cliente.url_base or "").netloc
    ):
        # Las credenciales del sistema solo se mandan a FedEx, no a cualquier URL que se haya guardado.
        raise cliente.error("La URL de estado del retiro no es de FedEx.")
    respuesta = cliente.get(url_estado, mock="estado")
    datos = respuesta.datos
    try:
        estado = str(datos["estado"]).strip().lower()
    except (KeyError, TypeError):
        raise cliente.formato_inesperado() from None
    if not estado:
        raise cliente.formato_inesperado()
    if cliente.usar_mocks:
        return _estado_de_prueba(url_estado, ahora or ahora_en_argentina()) or estado
    return estado


def _estado_de_prueba(url_estado: str, ahora: datetime) -> str | None:
    """Con mocks: "retirado" si ya pasó el día y la hora que lleva la URL, "programado" si no."""
    para = parse_qs(urlsplit(url_estado).query).get("para")
    if not para:
        return None
    try:
        momento = datetime.fromisoformat(para[0]).replace(tzinfo=ZONA_HORARIA)
    except ValueError:
        return None
    return ESTADO_RETIRADO if ahora >= momento else ESTADO_PROGRAMADO


def _es_url(texto: str) -> bool:
    partes = urlsplit(texto)
    return partes.scheme in ("http", "https") and bool(partes.netloc)
