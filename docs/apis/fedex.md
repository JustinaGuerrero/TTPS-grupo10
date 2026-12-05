# FedEx, módulo 10 (borrador provisorio)

> **Provisorio:** todavía no hay contrato del módulo FedEx. Este documento describe la interfaz que
> asume `sistema/src/integraciones/fedex.py`. Cuando llegue el contrato real, cambia solo el
> cliente.

FedEx retira los sample sets del laboratorio central (E30 y E31). **No invoca ninguna URL del
sistema** (cambio del 17/11): el sistema le manda el día, la hora y el lugar del retiro, FedEx da de
alta el pedido y devuelve una URL donde se consulta el estado del retiro. Esa URL cambia de estado
cuando llegan el día, la hora y el lugar.

## Conexión

| Dato | Valor |
| --- | --- |
| URL base | `FEDEX_URL` |
| Clave | `FEDEX_KEY`, en el header `x-api-key`. Solo en el `.env` |
| Lugar del retiro | `LABORATORIO_DIRECCION`: la dirección del laboratorio central |

## Programar el retiro (E30.3)

`POST /retiros`

```json
{
  "dia": "2026-12-09",
  "hora": "10:00",
  "lugar": "Laboratorio central, calle 50 n.° 123, La Plata"
}
```

- `dia` y `hora` son los de Argentina; el sistema solo manda días hábiles, de 9:00 a 17:59.
- Cada sample set es un paquete aparte: un pedido por sample set.

Respuesta `200`:

```json
{
  "id": "FDX-000123",
  "url_estado": "https://fedex.example/retiros/FDX-000123"
}
```

- `url_estado` es la URL donde se consulta el estado del retiro. El sistema la guarda en
  `sample_sets.url_estado_retiro` y muestra el enlace en el detalle del sample set.

## Consultar el estado (E31)

`GET <url_estado>`: la URL que devolvió FedEx, tal cual. El sistema le manda la clave solo si la URL
es del mismo host que `FEDEX_URL`.

Respuesta `200`:

```json
{
  "estado": "programado"
}
```

- `estado` es `programado` mientras no llegaron el día y la hora, y `retirado` cuando FedEx retiró
  el paquete. Cualquier otro texto se trata como "todavía no retirado".

## Errores

Cualquier error (sin respuesta, error HTTP o una respuesta sin `id` y `url_estado` válidos) se
convierte en `ErrorDeIntegracion`. Si falla al programar, el sample set sigue Pendiente de retiro y
el administrativo ve el error y puede reintentar.

## Mock

Con `USE_MOCKS=1` el cliente responde con `tests/fixtures/apis/fedex/programar.json` y `estado.json`.

- `programar_retiro` agrega a la URL de prueba un sufijo único y el día y la hora programados
  (`?para=2026-12-09T10:00`).
- `estado_retiro` responde `retirado` si ya pasó ese día y hora, y `programado` si no.
- Para simular que FedEx rechaza el pedido, se crea `programar.error.json` con
  `{"status": 503, "message": "..."}`.
