# FedEx, módulo 10 (grupo 3)

Contrato de la presentación «API FedEx · Retiros programados y seguimiento» del grupo 3. El cliente
es `sistema/src/integraciones/fedex.py`.

FedEx retira los sample sets del laboratorio central (E30 y E31). **No invoca ninguna URL del
sistema**: el sistema le manda el lugar y la fecha del retiro, FedEx da de alta el pedido y devuelve
su UUID y una URL de seguimiento. El estado se calcula en cada consulta: es `PROGRAMADO` antes de la
fecha y `RETIRADO` desde que llega la fecha. No hay confirmación manual ni tareas programadas del
lado de FedEx. La API no recibe el contenido ni los datos del paquete, solo lugar y fecha.

## Conexión

| Dato | Valor |
| --- | --- |
| URL base | `FEDEX_URL` = `https://blcecvxqrkvotawkunxk.supabase.co/functions/v1/fedex` |
| Autenticación | Basic Auth con el usuario y la contraseña del grupo: `FEDEX_USER` (`grupo10`) y `FEDEX_PASS`. Solo en el `.env` |
| Lugar del retiro | `LABORATORIO_DIRECCION`: la dirección del laboratorio central |

Usar siempre HTTPS. La contraseña se contrasta del lado de FedEx con un hash bcrypt.

## Endpoints

| Método y ruta | Para qué | Auth |
| --- | --- | --- |
| `POST /retiros` | Programar un retiro | Basic Auth |
| `GET /retiros` | Listar los retiros del grupo (`pagina` 1–100000, `limite` 1–50) | Basic Auth |
| `GET /retiros/{uuid}` | Consultar el estado de un retiro | Ninguna (público por UUID) |

El sistema usa el primero (E30) y el último (E31). El listado no se usa.

## Programar el retiro (E30.3)

`POST /retiros`

```json
{
  "lugar": "Laboratorio central, calle 50 n.° 123, La Plata",
  "fecha_programada": "2026-12-15T15:00:00"
}
```

- `lugar`: texto obligatorio, no vacío, hasta 500 caracteres.
- `fecha_programada`: `YYYY-MM-DDTHH:mm:ss`, en horario argentino (UTC−3), **sin sufijo de zona**
  (no se acepta `Z` ni `-03:00`). Tiene que ser una fecha real y futura.
- El sistema solo manda días hábiles, de 9:00 a 17:59. Cada sample set es un paquete aparte.

Respuesta `201 Created`:

```json
{
  "mensaje": "Retiro programado correctamente",
  "retiro": {
    "id": "f274b15b-c227-4211-a554-4f367bb4e1ae",
    "lugar": "Laboratorio central, calle 50 n.° 123, La Plata",
    "fecha_programada": "2026-12-15T15:00:00-03:00",
    "url_seguimiento": "https://blcecvxqrkvotawkunxk.supabase.co/functions/v1/fedex/retiros/f274b15b-c227-4211-a554-4f367bb4e1ae"
  }
}
```

- `retiro.url_seguimiento` es la URL donde se consulta el estado. El sistema la guarda en
  `sample_sets.url_estado_retiro` y muestra el enlace en el detalle del sample set.

## Consultar el estado (E31)

`GET <retiro.url_seguimiento>`: la URL que devolvió FedEx, tal cual. No necesita autenticación. El
sistema solo la consulta si es del mismo host que `FEDEX_URL`.

Respuesta `200`:

```json
{
  "id": "f274b15b-c227-4211-a554-4f367bb4e1ae",
  "estado": "RETIRADO",
  "fecha_programada": "2026-12-15T15:00:00-03:00"
}
```

- `estado` es `PROGRAMADO` mientras no llegó la fecha y `RETIRADO` cuando se alcanzó. El sistema lo
  pasa a minúsculas (`programado`, `retirado`) y cualquier otro texto se trata como «todavía no
  retirado».

## Errores

Se devuelven como JSON: `{ "error": "Descripción del problema" }`.

| HTTP | Cuándo |
| --- | --- |
| `400` | Datos inválidos: JSON, lugar, fecha (por ejemplo, una fecha pasada), UUID o paginación |
| `401` | Credenciales ausentes, incorrectas o usuario inactivo |
| `404` | Retiro inexistente o ruta no implementada |
| `405` | Método incorrecto |
| `500` | Error interno |

Cualquier error (sin respuesta, error HTTP o una respuesta sin `retiro.id` y `retiro.url_seguimiento`
válidos) se convierte en `ErrorDeIntegracion`. El texto del `400` se le muestra al administrativo para
que corrija. Si falla al programar, el sample set sigue Pendiente de retiro y el administrativo ve el
error y puede reintentar.

## Mock

Con `USE_MOCKS=1` el cliente responde con `tests/fixtures/apis/fedex/programar.json` y `estado.json`.

- `programar_retiro` agrega a la URL de prueba un sufijo único y el día y la hora programados
  (`?para=2026-12-09T10:00`).
- `estado_retiro` responde `retirado` si ya pasó ese día y hora, y `programado` si no.
- Para simular que FedEx rechaza el pedido, se crea `programar.error.json` con
  `{"status": 503, "message": "..."}`.
