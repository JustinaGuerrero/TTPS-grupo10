# Mercado Pago (E46)

El paciente paga cada cuota de su plan en **Checkout Pro**, en el **ambiente de prueba** de
Mercado Pago (G26). El cliente está en `sistema/src/integraciones/mercadopago.py`.

## Conexión

| Dato | Valor |
| --- | --- |
| URL base | `https://api.mercadopago.com` |
| Autenticación | `Authorization: Bearer <MERCADOPAGO_ACCESS_TOKEN>` |
| Credenciales | Las de un **usuario vendedor de prueba** (Tus integraciones → Cuentas de prueba). El token va solo en `.env`, nunca a Git |
| Moneda | Pesos (`ARS`). Cada cuota en USD se pasa a pesos con `MERCADOPAGO_COTIZACION_USD`, fija desde que se arma el plan |

## Endpoints que usa el sistema

| Función | Pedido | Para qué |
| --- | --- | --- |
| `crear_preferencia(referencia, titulo, importe_ars, url_de_retorno)` | `POST /checkout/preferences` | Un ítem con el importe de la cuota, `external_reference` = la referencia de la cuota, `back_urls` = `/cuotas/<id>/retorno` y `installments: 1`. Devuelve el `init_point` adonde se manda al paciente |
| `buscar_pago(id)` | `GET /v1/payments/{id}` | Al volver del checkout, con el `payment_id` que agrega Mercado Pago a la URL de vuelta |
| `pagos_de(referencia)` | `GET /v1/payments/search?external_reference=<referencia>` | La tarea `pagos_mercado_pago`, cada 30 minutos, para los pagos que no volvieron al sitio |

No se usa webhook (`notification_url`): en desarrollo el sistema no tiene una URL pública (G27).
Tampoco `auto_return`: el paciente vuelve con el botón «Volver al sitio» del checkout.

## Cuándo una cuota queda pagada (G27)

Solo si el pago está `approved`, su `external_reference` es la de la cuota y es por su importe en
pesos (`transaction_amount`, `currency_id` `ARS`). Un pago rechazado, de otra cuota o por otro
importe no se registra, y una cuota ya pagada no se paga dos veces.

## Probar

- **Sin Mercado Pago** (`USE_MOCKS=1`): «Pagar con Mercado Pago» lleva a una página del sistema
  (`/cuotas/<id>/checkout-de-prueba`) con los botones «Aprobar el pago» y «Rechazar el pago».
- **Con el sandbox** (`USE_MOCKS=0` y el token del vendedor de prueba): se paga logueado con el
  **comprador de prueba** y con una tarjeta de prueba de Mercado Pago. Con el nombre del titular
  `APRO` el pago sale aprobado; con `OTHE`, rechazado.
