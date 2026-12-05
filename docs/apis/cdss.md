# CDSS: sistema de soporte a la decisión clínica (módulo 4)

Contrato del módulo 4 de la cátedra (genExoma), según su presentación. Lo usa E44 (sugerir la
patología al cargar los síntomas) y lo usará E45 (elegir la estrategia). El cliente está en
`sistema/src/integraciones/cdss.py`.

## Conexión

| Dato | Valor |
| --- | --- |
| URL base | `https://genexoma.onrender.com` (`CDSS_URL`; vacía, se usa esta) |
| Autenticación | Header `X-API-Key: <clave del grupo>` (`CDSS_KEY`, solo en `.env`). Sin clave → 401 |
| Clave del Grupo 10 | Está en el PDF del módulo. No va a Git |
| Salud | `GET /health` no pide clave: `{"status": "ok", "db": "ok"}` |

## Endpoints

| Método | Endpoint | Para qué |
| --- | --- | --- |
| GET | `/api/v1/patologias` | Catálogo fijo: Fabry, Pompe, Gaucher, ASMD y MPS I, con sus síntomas y cuáles son cardinales |
| GET | `/api/v1/estrategias` | `MAYOR_CANTIDAD_SINTOMAS`, `MAYOR_CANTIDAD_CARDINALES`, `MENOR_DIFERENCIA` |
| POST | `/api/v1/diagnostico` | **E44.** Pedir una sugerencia |
| GET | `/api/v1/configuracion` | E45. La estrategia del grupo: `{"cliente": "Grupo 10", "estrategia": "…"}` |
| PUT | `/api/v1/configuracion/estrategia` | E45. Cambiarla: `{"estrategia": "MENOR_DIFERENCIA"}`. Afecta solo a nuestro grupo |

### POST /api/v1/diagnostico

Pedido: los códigos SNOMED de los síntomas del paciente.

```json
{ "sintomas": ["247398009", "29738008"] }
```

Respuesta: la patología sugerida (varias si empatan) y las 3 que más coinciden.

```json
{ "compatible": true, "estrategia": "…", "patologias": [ … ], "ranking": [ … ], "mensaje": null }
```

Si ningún síntoma es cardinal, `compatible` es `false` y el mensaje es «No compatible con
patologías lisosomales». El sistema busca cada patología de la respuesta entre las activas
(por código y, si no, por nombre); si no coincide con ninguna, la muestra sin botón para
agregarla. El cliente acepta cada patología como objeto (`codigo` y `nombre`) o como texto.

## Errores

El cuerpo trae `detail` (mensaje para mostrar) y `código` (fijo).

| HTTP | código | Cuándo |
| --- | --- | --- |
| 401 | `API_KEY_INVALIDA` | Sin clave o clave inválida |
| 404 | `RUTA_INEXISTENTE` | La URL no existe |
| 405 | `METODO_NO_PERMITIDO` | Método equivocado |
| 422 | `DATOS_INVALIDOS` | Datos mal enviados (dice qué campo y por qué) |
| 500 | `ERROR_INTERNO` | Error inesperado del servidor |
| 503 | `SERVICIO_NO_DISPONIBLE` | `/health` sin conexión a la base |

## Probar sin el CDSS

Con `USE_MOCKS=1`, `src/core/cdss.py` (`simular`) hace de CDSS con las patologías activas del
sistema (las 5 de `flask seeds`) y las mismas tres estrategias. Por ejemplo, con «Debilidad
muscular» (cardinal de Pompe) sugiere la Enfermedad de Pompe, y con solo «Fatiga» responde «No
compatible con patologías lisosomales».
