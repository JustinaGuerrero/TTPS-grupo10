# Módulo SNOMED (módulo 2): API de síntomas SNOMED CT

Contrato del módulo 2 de la cátedra (términos médicos estandarizados, edición argentina), según
su presentación. Recibe el texto que escribe el médico y devuelve los síntomas SNOMED CT que
coinciden, cada uno con su SCTID. Lo usan los buscadores de síntomas: E07 (síntomas del paciente
y de sus familiares) y E36 (síntomas de una patología). El cliente es
`sistema/src/integraciones/snomed.py` (`buscar_terminos(texto, tipo)`).

## Conexión

| Dato | Valor |
| --- | --- |
| URL base | `https://hwmpslajqivdqeaylhdc.supabase.co` (`SNOMED_URL`; vacía, se usa esta) |
| Autenticación | Header `X-API-Key: <clave del grupo>` (`SNOMED_KEY`, solo en `.env`). Sin clave → 401 |
| Región | Header `x-region: us-east-1`: baja la respuesta de ≈ 8 s a ≈ 1,2 s |
| Clave del Grupo 10 | Está en la presentación del módulo. No va a Git |

La clave se usa solo desde el servidor: el navegador llama a `/snomed/terminos` del sistema y el
sistema llama al módulo.

## Buscar síntomas

`GET /functions/v1/terminologia/sintomas?q={texto}&limite={n}`

| Parámetro | Valor |
| --- | --- |
| `q` | Lo que escribió el médico. Mínimo 3 caracteres (el sistema no consulta con menos) |
| `limite` | Máximo de resultados, de 1 a 50 (10 por defecto). El sistema pide 15 |

Respuesta `200`, también cuando no encuentra nada (`resultados` vacío):

```json
{
  "resultados": [
    {
      "sctid": "267036007",
      "termino_preferido": "disnea",
      "termino_coincidente": "falta de aire",
      "estrategia": "semantica",
      "similitud": 0.93
    }
  ]
}
```

- `sctid`: el código SNOMED. Se guarda siempre como texto.
- `termino_preferido`: el nombre oficial, el que se muestra. Viene en minúscula; el sistema le
  pone mayúscula inicial («Disnea»).
- `estrategia`: cómo lo encontró, de lo más barato a lo más caro: `exacta`, `prefijo`, `lexica`
  (tolera errores de tipeo: «fiebrre» → fiebre) o `semantica` (por significado: «me falta el
  aire» → disnea).
- `similitud` (de 0 a 1) y `termino_coincidente` pueden faltar. El sistema no los usa.
- Si un síntoma viene repetido, el sistema lo muestra una sola vez.

El módulo no pagina: devuelve hasta `limite` resultados. Su catálogo tiene 1500 síntomas y no
entiende negaciones («no tengo fiebre» puede devolver fiebre).

## Especialidades

El módulo solo busca síntomas. Las especialidades del registro de médicos y del alta de usuarios
salen de un catálogo local con sus códigos SNOMED CT de especialidad clínica
(`ESPECIALIDADES` en el cliente): el buscador filtra esa lista sin tildes ni mayúsculas, primero
las que empiezan con lo escrito, y nunca llama al módulo.

## Errores

| HTTP | Cuándo | Qué muestra el sistema |
| --- | --- | --- |
| 400 | `q` con menos de 3 caracteres o `limite` inválido | No pasa: el sistema valida antes |
| 401 | Falta la clave o no es válida | «SNOMED rechazó la clave de acceso del sistema.» |
| 500 / 503 | Error del módulo o base caída | «SNOMED tuvo un error interno. Probá de nuevo en unos minutos.» |

Sin respuesta en 5 s, «SNOMED no respondió a tiempo». En todos los casos el buscador responde
503 con el mensaje y el formulario sigue funcionando.

## Mocks

Con `USE_MOCKS=1` el cliente responde con `tests/fixtures/apis/snomed/terminos_sintoma.json`
entero, sin filtrar por el texto. Las especialidades usan el catálogo local también con mocks.
