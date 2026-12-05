"""Cliente de Mercado Pago (Checkout Pro) para pagar las cuotas (E46, G26 y G27).

Funciones que usa el sistema:

- crear_preferencia(referencia, titulo, importe_ars, url_de_retorno) → Preferencia(id, url)
- buscar_pago(id_de_pago)    → PagoMercadoPago  (GET /v1/payments/{id})
- pagos_de(referencia)       → [PagoMercadoPago] (GET /v1/payments/search?external_reference=)
- cotizacion_usd()           → pesos por dólar (MERCADOPAGO_COTIZACION_USD)

Se usa el ambiente de prueba: el access token es el de un usuario vendedor de prueba
(MERCADOPAGO_ACCESS_TOKEN, solo en .env) y se paga con un comprador de prueba. El token va como
Authorization: Bearer. Las fallas lanzan ErrorDeIntegracion (src/integraciones/base.py).

Con USE_MOCKS=1 no se llama a Mercado Pago: crear_preferencia() devuelve una preferencia de
prueba sin URL (el sistema muestra su propia página de checkout, que aprueba o rechaza),
buscar_pago() reconstruye el pago a partir de su id de prueba y pagos_de() no encuentra pagos.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import current_app

from src.integraciones.base import ClienteApi, ErrorDeIntegracion

NOMBRE = "Mercado Pago"
URL_DE_LA_API = "https://api.mercadopago.com"
APROBADO = "approved"
MONEDA = "ARS"
# Id de un pago de prueba (USE_MOCKS=1): prueba-<approved|rejected>-<referencia>-<centavos>.
_PAGO_DE_PRUEBA = re.compile(r"prueba-(approved|rejected)-(.+)-(\d+)")


@dataclass(frozen=True)
class Preferencia:
    id: str
    # Adónde se manda al paciente a pagar. None con USE_MOCKS=1: el checkout es del sistema.
    url: str | None


@dataclass(frozen=True)
class PagoMercadoPago:
    id: str
    # approved, rejected, pending, in_process, cancelled…
    estado: str
    referencia: str | None
    importe: Decimal
    moneda: str
    aprobado_en: datetime | None = None

    @property
    def aprobado(self) -> bool:
        return self.estado == APROBADO


def cliente_por_defecto() -> ClienteApi:
    config = current_app.config
    token = config.get("MERCADOPAGO_ACCESS_TOKEN") or ""
    return ClienteApi(
        NOMBRE,
        URL_DE_LA_API,
        headers={"Authorization": f"Bearer {token}"},
        usar_mocks=bool(config.get("USE_MOCKS")),
    )


def cotizacion_usd() -> Decimal:
    """G26: pesos por dólar para las cuotas (MERCADOPAGO_COTIZACION_USD)."""
    valor = current_app.config.get("MERCADOPAGO_COTIZACION_USD")
    try:
        cotizacion = Decimal(str(valor).strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        cotizacion = None
    if cotizacion is None or not cotizacion.is_finite() or cotizacion <= 0:
        raise ErrorDeIntegracion(
            NOMBRE, "Falta configurar la cotización del dólar (MERCADOPAGO_COTIZACION_USD)."
        )
    return cotizacion.quantize(Decimal("0.01"))


def crear_preferencia(
    referencia: str,
    titulo: str,
    importe_ars: Decimal,
    url_de_retorno: str,
    *,
    cliente: ClienteApi | None = None,
) -> Preferencia:
    """Crea la preferencia de Checkout Pro para pagar una cuota (un ítem, en pesos).

    `referencia` va como external_reference: con ella se busca después el pago. Mercado Pago
    vuelve a `url_de_retorno` con el id del pago (payment_id) cuando el paciente vuelve al sitio.
    El pago se hace en una sola cuota de tarjeta: las cuotas las maneja el plan (G26).
    """
    cliente = cliente or cliente_por_defecto()
    if cliente.usar_mocks:
        return Preferencia(id=f"prueba-{referencia}", url=None)
    pedido = {
        "items": [
            {
                "id": referencia,
                "title": titulo,
                "quantity": 1,
                "currency_id": MONEDA,
                "unit_price": float(importe_ars),
            }
        ],
        "external_reference": referencia,
        "back_urls": {
            "success": url_de_retorno,
            "failure": url_de_retorno,
            "pending": url_de_retorno,
        },
        "payment_methods": {"installments": 1},
    }
    respuesta = cliente.post("checkout/preferences", json=pedido, mock="crear_preferencia")
    datos = respuesta.datos
    if not isinstance(datos, dict) or not datos.get("id"):
        raise cliente.formato_inesperado()
    url = datos.get("init_point") or datos.get("sandbox_init_point")
    if not url:
        raise cliente.formato_inesperado()
    return Preferencia(id=str(datos["id"]), url=url)


def buscar_pago(id_de_pago: str, *, cliente: ClienteApi | None = None) -> PagoMercadoPago:
    """El pago con ese id, para confirmarlo (G27)."""
    cliente = cliente or cliente_por_defecto()
    id_de_pago = str(id_de_pago or "").strip()
    if cliente.usar_mocks:
        return _pago_de_prueba(id_de_pago, cliente)
    if not id_de_pago.isdigit():
        raise cliente.error("El id del pago de Mercado Pago no es válido.")
    respuesta = cliente.get(f"v1/payments/{id_de_pago}", mock="buscar_pago")
    return _pago(respuesta.datos, cliente)


def pagos_de(referencia: str, *, cliente: ClienteApi | None = None) -> list[PagoMercadoPago]:
    """Los pagos de una cuota (por su external_reference), los más nuevos primero."""
    cliente = cliente or cliente_por_defecto()
    if cliente.usar_mocks:
        return []
    respuesta = cliente.get(
        "v1/payments/search",
        params={
            "external_reference": referencia,
            "sort": "date_created",
            "criteria": "desc",
        },
        mock="pagos_de",
    )
    datos = respuesta.datos
    if not isinstance(datos, dict) or not isinstance(datos.get("results"), list):
        raise cliente.formato_inesperado()
    return [_pago(fila, cliente) for fila in datos["results"]]


def id_de_pago_de_prueba(aprobado: bool, referencia: str, importe_ars: Decimal) -> str:
    """El id que devuelve el checkout de prueba del sistema (USE_MOCKS=1)."""
    estado = APROBADO if aprobado else "rejected"
    centavos = int((importe_ars * 100).to_integral_value())
    return f"prueba-{estado}-{referencia}-{centavos}"


def _pago_de_prueba(id_de_pago: str, cliente: ClienteApi) -> PagoMercadoPago:
    coincidencia = _PAGO_DE_PRUEBA.fullmatch(id_de_pago)
    if coincidencia is None:
        raise cliente.error("El id del pago de prueba no es válido.")
    estado, referencia, centavos = coincidencia.groups()
    return PagoMercadoPago(
        id=id_de_pago,
        estado=estado,
        referencia=referencia,
        importe=Decimal(centavos) / 100,
        moneda=MONEDA,
    )


def _pago(datos, cliente: ClienteApi) -> PagoMercadoPago:
    try:
        aprobado_en = datos.get("date_approved")
        return PagoMercadoPago(
            id=str(datos["id"]),
            estado=str(datos["status"]),
            referencia=datos.get("external_reference"),
            importe=Decimal(str(datos["transaction_amount"])),
            moneda=str(datos.get("currency_id") or ""),
            aprobado_en=datetime.fromisoformat(aprobado_en) if aprobado_en else None,
        )
    except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation):
        raise cliente.formato_inesperado() from None
