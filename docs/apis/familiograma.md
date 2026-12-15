# API de familiograma

Contrato del grupo de familiograma (presentación del módulo). El cliente está en
`sistema/src/integraciones/familiograma.py` y las personas se arman en
`sistema/src/core/pacientes/familiograma.py`.

## Conexión

- URL base: `FAMILIOGRAMA_URL` (`…/functions/v1/familiograma`).
- Clave del grupo: `FAMILIOGRAMA_KEY`, que viaja en el header `x-api-key`. Va solo en `.env`: nunca
  a Git, a los logs ni al navegador.
- `GET <base>/parentescos` lista los 16 parentescos con su id. `GET <base>/salud` es público.

## Generar el familiograma

`POST <base>` (la URL base, sin sufijo) con

```json
{
  "personas": [
    {"parentesco": 0, "nombre": "Ana", "apellido": "Paciente",
     "sintomas": [{"codigo": "…", "nombre": "…"}],
     "diagnosticos": [{"codigo": "…", "nombre": "…"}]},
    {"parentesco": 3, "nombre": "Rosa", "apellido": "Gómez", "sexo": "mujer"}
  ]
}
```

Tiene que haber exactamente un paciente (`parentesco` 0). `nombre`, `apellido` y `parentesco` son
obligatorios en cada persona. Responde `{"advertencias": [], "imagen": {"tipo": "image/svg+xml",
"base64": "…"}}`. Los errores (401, 400, 415, 413, 422, 500, 502) vienen como
`{"error": {"codigo", "mensaje", "detalles"}}` y el sistema muestra el `mensaje`.

El sistema guarda el SVG en Storage (`pacientes/<id>/familiograma.svg`) y lo muestra como imagen
en el detalle del paciente y en la historia clínica. Rechaza un SVG con scripts y lo sirve con
una política de seguridad que lo deja solo como imagen.

## Parentescos

El formulario pide el lado materno o paterno para abuelos, tíos y primos, y ofrece también
pareja, suegros, sobrinos, nietos y medios hermanos: son los que la API distingue. Los valores
viejos sin lado (`abuelo`, `tio`, `primo`, `otro`) siguen siendo válidos en lo ya cargado, pero no
se pueden dibujar: el sistema avisa cuál corregir en vez de inventar el lado.

## Datos personales

La API exige nombre y apellido de cada persona, así que esos datos salen del sistema hacia otro
grupo. Se envían solo parentesco, nombre, apellido, sexo del familiar, síntomas y diagnósticos:
no se envían DNI, edad ni contacto. El familiar se carga con un solo campo de nombre: se separa en
nombre y apellido por la última palabra, y si tiene una sola, se usa el apellido del paciente.

## Mock

Con `USE_MOCKS=1` responde desde `sistema/tests/fixtures/apis/familiograma/generar.json`. Si falla,
el alta se conserva y el médico puede reintentar desde el detalle del paciente.
