# Módulo de avisos (módulo 7, grupo 07): API de Notificaciones por Email v2.1.0

Resumen del PDF «API de Notificaciones por Email» que dio el grupo 07, con lo que usa
`sistema/src/integraciones/avisos.py` (E39 Notificar). El contrato completo es su `openapi.yaml`;
consultas por Telegram a cualquier integrante del grupo 07.

El módulo manda correos desde una cuenta Gmail de nuestro grupo. **Solo admite el canal `email`**.

## Cómo lo usa el sistema

- **Mail:** todos los avisos del sistema salen por el módulo si `AVISOS_URL` está configurada. Si
  el módulo falla, el mail sale por SMTP (Flask-Mail). Sin `AVISOS_URL`, todo sale por SMTP.
- **WhatsApp:** el recordatorio de turno (E21) y la orden del día del transportista (E23) piden
  WhatsApp con `notificar(..., whatsapp=True)`, pero el contrato 2.1.0 no tiene ese canal. El
  envío queda apagado salvo que `AVISOS_WHATSAPP=1`, y su formato es un borrador nuestro
  (`canal: "whatsapp"`) para proponerle al grupo 07. Hoy esos dos avisos salen solo por mail.
- **Telegram:** no se usa.
- **Asíncrono:** el `POST` responde «recibido», no «enviado». El sistema guarda
  `mail_enviado_en` cuando el módulo acepta el pedido; no consulta después si Gmail lo entregó
  (`GET /avisos/{id}`, a lo sumo una vez por minuto, queda como mejora).

## Conexión

| Dato | Valor |
| --- | --- |
| URL base | `https://jpnbycihugrzeeolobev.supabase.co/functions/v1` (`AVISOS_URL`) |
| Clave | `AVISOS_KEY` (`avs_<16 hex>_<64 hex>`), en el header `X-API-Key`. Solo en el `.env`: no va en Git ni en el navegador |
| Cuenta Gmail | La del grupo. Si le cambian la contraseña o le quitan el acceso, los envíos esperan (a las 48 h fallan) hasta que el grupo 07 renueve la autorización |

## Endpoints

| Método | Ruta | Para qué sirve |
| --- | --- | --- |
| `GET` | `/avisos` | Probar la clave: `200 {"mensaje": "Autenticación exitosa", "sistema": {...}}` |
| `POST` | `/avisos` | Pedir el envío de un correo (lo usa el sistema) |
| `GET` | `/avisos/{id}` | Estado del aviso (`pendiente`, `enviado`, `parcial`, `fallido`) y de cada envío |
| `GET` | `/avisos/pendientes` | Avisos que siguen sin terminar |

## Enviar un aviso: `POST /avisos`

Headers: `X-API-Key`, `Content-Type: application/json` y `Idempotency-Key` (obligatoria, única por
aviso, hasta 200 caracteres; el sistema manda `aviso-<id de la notificación>`). Al reintentar se
manda la misma.

```json
{
  "asunto": "Recordatorio de tu turno de extracción",
  "mensaje": "Hola, Ana: te recordamos tu turno...",
  "referencia": "AVISO-42",
  "destinatarios": [{ "canal": "email", "destino": "paciente@mail.com" }]
}
```

- `asunto`: hasta 200 caracteres. `mensaje`: texto plano, hasta 10.000 (el cliente recorta).
- `referencia`: opcional. El sistema manda `AVISO-<id>`.
- `destinatarios`: de 1 a 50; el sistema manda uno por aviso.

| Respuesta | Significado |
| --- | --- |
| `202` | Aviso nuevo: `{"id": "...", "estado": "pendiente", "creado": true}` |
| `200` | Pedido repetido (misma clave y contenido): `"creado": false`, no se duplica |
| `409` | `Idempotency-Key` reutilizada con otro contenido |
| `400` / `413` / `415` | Datos inválidos, cuerpo de más de 64 KB o `Content-Type` incorrecto |
| `401` / `403` | Clave faltante o incorrecta / clave revocada o sistema desactivado |
| `500` | Falla del servidor: reintentar con la misma `Idempotency-Key` |

Todos los errores son `{"error": "..."}`. Cualquier error o una respuesta sin `id` se convierte en
`ErrorDeIntegracion`, y `notificar()` lo atrapa: el mail sale por SMTP.

## Mock

Con `USE_MOCKS=1` y `AVISOS_URL` configurada, el cliente responde con
`tests/fixtures/apis/avisos/enviar_mail.json` y `enviar_whatsapp.json`. Para simular una falla se
crea `enviar_mail.error.json` con `{"status": 503, "message": "..."}`. En los tests,
`AVISOS_URL` está vacía salvo en `tests/test_avisos_modulo.py`.

## Para preguntarle al grupo 07

1. ¿El módulo va a tener WhatsApp? Si sí, ¿cómo se pide (`canal`, formato del teléfono)?
2. ¿Podemos consultar `GET /avisos/{id}` para saber si Gmail entregó el correo?
