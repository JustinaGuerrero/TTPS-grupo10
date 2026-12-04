# Ministerio de Salud (borrador provisorio)

> **Provisorio:** todavía no hay contrato del Ministerio de Salud. Este documento describe la
> interfaz que asume `sistema/src/integraciones/ministerio.py`. Cuando llegue el contrato real,
> cambia solo el cliente.

El Ministerio autoriza que las muestras de un sample set salgan del país hacia el laboratorio de
secuenciación de Corea (E29). El sistema le manda el CCB, el Excel con los pacientes del sample
set, y el Ministerio devuelve el PDF de autorización.

## Conexión

| Dato | Valor |
| --- | --- |
| URL base | `MINISTERIO_URL` |
| Clave | `MINISTERIO_KEY`, en el header `x-api-key`. Solo en el `.env` |

## Pedir la autorización (E29.2 y E29.3)

`POST /autorizaciones`

```json
{
  "laboratorio": "Laboratorio central",
  "sample_set": 12,
  "cantidad_de_pacientes": 10,
  "ccb_base64": "UEsDBBQAAAAIA..."
}
```

- `ccb_base64` es el Excel (.xlsx) en base64, con una fila por estudio: código del estudio, DNI,
  nombre, apellido y fecha de nacimiento del paciente.

Respuesta `200`:

```json
{
  "numero": "AUT-2026-000123",
  "pdf_base64": "JVBERi0xLjQK..."
}
```

- `numero` es el número de la autorización.
- `pdf_base64` es el PDF de la autorización en base64.

## Errores

Cualquier error (sin respuesta, error HTTP o una respuesta sin `numero` o sin un PDF válido) se
convierte en `ErrorDeIntegracion`. El sample set queda Cerrado, sus estudios en Pendiente de
autorización ministerial, y el administrativo recibe un aviso y puede reintentar desde la pantalla
del sample set (G8).

## Mock

Con `USE_MOCKS=1` el cliente responde con `tests/fixtures/apis/ministerio/autorizar.json`, que trae
un PDF de prueba. Para simular que el Ministerio rechaza el pedido, se crea
`autorizar.error.json` con `{"status": 503, "message": "..."}`.
