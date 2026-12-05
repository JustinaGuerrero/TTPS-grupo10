"""Cliente del módulo de avisos (módulo 7 de la cátedra, grupo 07; E39 Notificar).

Contrato: «API de Notificaciones por Email» v2.1.0, resumido en docs/apis/avisos.md. El módulo
manda correos desde la cuenta Gmail de nuestro grupo. Es asíncrono: el POST devuelve el id del
aviso y quiere decir «recibido», no «enviado». El sistema no consulta después si salió.

Funciones que usa el sistema:

- enviar_mail(destinatario, asunto, mensaje, idempotency_key, referencia=None) → id del aviso

Lanza ErrorDeIntegracion (src/integraciones/base.py) con un mensaje legible si el módulo no
responde o rechaza el pedido. Con USE_MOCKS=1 responde con
tests/fixtures/apis/avisos/enviar_mail.json.

El módulo se usa solo si AVISOS_URL está configurada (configurado()): sin ella, notificar()
manda el mail por SMTP (src/integraciones/mail.py). Si no se pasa `cliente=`, se arma con
AVISOS_URL, AVISOS_KEY y USE_MOCKS. La clave va en el header X-API-Key.

Solo mail: el sistema no manda avisos por WhatsApp, Telegram ni SMS (restricción de E39).
"""

from flask import current_app

from src.integraciones.base import ClienteApi

NOMBRE = "Avisos"
LARGO_MAXIMO_DEL_ASUNTO = 200
LARGO_MAXIMO_DEL_MENSAJE = 10_000


def configurado() -> bool:
    """True si hay una URL del módulo de avisos: sin ella todo sale por SMTP."""
    return bool(current_app.config.get("AVISOS_URL"))


def cliente_por_defecto() -> ClienteApi:
    config = current_app.config
    clave = config.get("AVISOS_KEY") or ""
    return ClienteApi(
        NOMBRE,
        config.get("AVISOS_URL"),
        headers={"X-API-Key": clave} if clave else {},
        usar_mocks=bool(config.get("USE_MOCKS")),
    )


def enviar_mail(
    destinatario: str,
    asunto: str,
    mensaje: str,
    idempotency_key: str,
    referencia: str | None = None,
    *,
    cliente: ClienteApi | None = None,
) -> str:
    """E39.2: pide al módulo el envío del mail y devuelve el id del aviso.

    `idempotency_key` es única por aviso (por ejemplo aviso-42): si se reintenta, se manda la
    misma y el módulo no duplica el correo. El asunto y el mensaje se recortan al largo máximo.
    """
    if not destinatario or not asunto or not mensaje or not idempotency_key:
        raise ValueError("El mail necesita destinatario, asunto, mensaje e Idempotency-Key.")
    pedido = {
        "asunto": asunto[:LARGO_MAXIMO_DEL_ASUNTO],
        "mensaje": mensaje[:LARGO_MAXIMO_DEL_MENSAJE],
        "destinatarios": [{"canal": "email", "destino": destinatario}],
    }
    if referencia:
        pedido["referencia"] = referencia
    return _enviar(pedido, "enviar_mail", idempotency_key, cliente)


def _enviar(pedido: dict, mock: str, idempotency_key: str, cliente: ClienteApi | None) -> str:
    cliente = cliente or cliente_por_defecto()
    datos = cliente.post(
        "avisos",
        json=pedido,
        mock=mock,
        headers={"Idempotency-Key": idempotency_key[:200]},
    ).datos
    if not isinstance(datos, dict) or not isinstance(datos.get("id"), str) or not datos["id"]:
        raise cliente.formato_inesperado()
    return datos["id"]
