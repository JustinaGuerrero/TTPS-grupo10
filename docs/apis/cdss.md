# CDSS: sistema de soporte a la decisión clínica (módulo 4)

Contrato del módulo 4 de la cátedra (genExoma), según su presentación. Lo usan E44 (sugerir la
patología al cargar los síntomas) y E45 (elegir la estrategia). El cliente está en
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
| GET | `/api/v1/configuracion` | **E45.** La estrategia del grupo: `{"cliente": "Grupo 10", "estrategia": "…"}` |
| PUT | `/api/v1/configuracion/estrategia` | **E45.** Cambiarla: `{"estrategia": "MENOR_DIFERENCIA"}`. Afecta solo a nuestro grupo |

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

### GET /api/v1/configuracion

La estrategia vigente del grupo (`estrategia()` en el cliente). La pantalla «Estrategia del CDSS»
del gerente médico la consulta cada vez que se abre: el sistema no la guarda en su base (G23).

```json
{ "cliente": "Grupo 10", "estrategia": "MAYOR_CANTIDAD_CARDINALES" }
```

### PUT /api/v1/configuracion/estrategia

Cambia la estrategia del grupo (`cambiar_estrategia(estrategia)` en el cliente). Solo va la
estrategia, una de las tres de `/api/v1/estrategias`; el CDSS la usa desde la consulta siguiente.

```json
{ "estrategia": "MENOR_DIFERENCIA" }
```

El contrato no dice qué responde. Si la respuesta trae `estrategia`, el sistema muestra esa; si
no, la que mandó. El sistema rechaza una estrategia desconocida antes de llamar al CDSS.

| Estrategia | Sugiere la patología… |
| --- | --- |
| `MAYOR_CANTIDAD_SINTOMAS` | con más síntomas en común con el paciente |
| `MAYOR_CANTIDAD_CARDINALES` | con más síntomas cardinales coincidentes |
| `MENOR_DIFERENCIA` | con la menor diferencia entre sus síntomas y los del paciente |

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

La estrategia simulada se guarda en memoria, en la app: empieza en `MAYOR_CANTIDAD_CARDINALES`,
la cambia el gerente médico desde «Estrategia del CDSS» y vuelve a la inicial al reiniciar
`flask run`. Con «Dolor abdominal», «Hepatomegalia» y «Fatiga», la inicial sugiere ASMD y Fabry
(empatan) y `MENOR_DIFERENCIA` sugiere Gaucher.
