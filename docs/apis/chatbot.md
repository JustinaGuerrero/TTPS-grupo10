# Chatbot de pacientes (GenLab)

Contrato recibido de GenLab (módulo adicional 8, M11), el 16/11/2026.
Reemplaza al borrador provisorio previsto en la guía de issues. Lo usa E40 (issue #5).

Cliente del sistema: `sistema/src/integraciones/chatbot.py`. Mocks: `sistema/tests/fixtures/apis/chatbot/`.
Presentación con probador interactivo: https://santiagoc1.github.io/GenLab_Presentacion/#10

## Conexión

| Dato | Variable de entorno | Header |
|---|---|---|
| URL `https://vglzngsrbyagquqqmakf.supabase.co/functions/v1/chat` | `CHATBOT_URL` | — |
| Clave publishable (igual para todos los grupos) | `CHATBOT_APIKEY` | `apikey` |
| Token del grupo (solo nuestro) | `CHATBOT_TOKEN` | `x-chatbot-token` |

- Los valores de la clave y el token van **solo en `sistema/.env`**, nunca en Git ni en código que corra
  en el navegador. Si el token se filtra, hay que avisarle a GenLab para que emita otro.
- Se llama siempre desde el backend: el navegador le habla al sistema y el sistema al chatbot.

`GET` a la URL, sin credenciales, responde `{"estado": "ok"}` si el servicio está activo, o `503` si está apagado.

## Pregunta: `POST` a la URL

```json
{"mensaje": "¿Qué es un exoma clínico?", "conversacion_id": null}
```

| Campo | Obligatorio | Detalle |
|---|---|---|
| `mensaje` | Sí | De 1 a 1000 caracteres, no solo espacios. Sin datos personales. |
| `conversacion_id` | No | El de la respuesta anterior; sin él se abre una conversación nueva. Hasta 200 caracteres. |

Respuesta `200`:

```json
{"respuesta": "El exoma es...", "conversacion_id": "6ba1b3fd-...", "tipo": "respuesta"}
```

| `tipo` | Cuándo |
|---|---|
| `respuesta` | Consulta del tema con información; también saludos y agradecimientos. |
| `fuera_de_alcance` | No es sobre estudios genéticos. |
| `derivar_medico` | Pide diagnóstico, interpretar un resultado, o habla de síntomas propios o tratamientos. **No se ofrece contacto con el laboratorio.** |
| `sin_informacion` | Es del tema, pero la base no tiene la información (plazos, precios, trámites). |

En los cuatro casos se muestra el texto de `respuesta` tal cual. Si la IA del servicio falla, igual
responde `200` con el texto de su base.

Conversación: recuerda los últimos 6 intercambios, se olvida a los 30 minutos sin mensajes y solo
la ve nuestro grupo.

## Errores

Todos devuelven JSON con la clave `detail`.

| Código | Cuándo | Qué hace el sistema |
|---|---|---|
| `401` | Falta la `apikey` o el token, o son incorrectos | Lo loguea como error de configuración; el paciente ve "el chatbot no está disponible". |
| `422` | Mensaje vacío, solo espacios, de más de 1000 caracteres o mal formado | El sistema valida antes de enviar (400 en la pantalla); si igual llega, mensaje genérico. |
| `429` | Más de 20 consultas por minuto del grupo | Le pide al paciente que espere y vuelva a preguntar (sin reintento automático, decisión S19). |
| `503` | Chatbot apagado | Muestra el `detail` tal cual, sin reintentar. |
| `500` | Falla interna | "El chatbot no está disponible", sin reintentar. |
| `405` | Método distinto de `GET` o `POST` | No debería pasar: el cliente usa `POST`. |

Timeout: 20 s (decisión S19). Sin respuesta en ese tiempo o sin conexión, "el chatbot no está disponible".

## Reglas

1. Siempre desde el backend.
2. Sin datos personales del paciente (nombre, DNI, mail, teléfono, resultados): el servicio tapa
   mails y números largos, pero no nombres. La pantalla se lo advierte al paciente.
3. Hasta 1000 caracteres por mensaje y 20 consultas por minuto por grupo; nada de consultas en bucle.
4. Siempre con timeout.
5. La pantalla aclara que es un asistente automático y que no reemplaza al médico.

Limitaciones: responde solo sobre estudios genéticos y Fabry, Pompe, MPS 1, Gaucher y ASMD. No da
diagnósticos, no interpreta resultados ni habla de tratamientos. Usa servicios de IA gratuitos, sin
garantía de disponibilidad, y su base de conocimiento está en borrador.

## Uso en el sistema

| Contrato | Cliente | Issue |
|---|---|---|
| `POST` pregunta | `preguntar(texto, conversacion_id=None)` → `RespuestaDelChatbot(texto, conversacion_id, tipo)` | #5 |

El sistema no guarda las conversaciones: solo conserva el `conversacion_id` en la sesión del
paciente (en el servidor) para que el chatbot entienda las repreguntas. "Nueva conversación" lo borra.
