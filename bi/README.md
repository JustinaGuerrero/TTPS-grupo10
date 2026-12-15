# Tablero de BI: data warehouse y ETL

El tablero de BI vive aparte del sistema web. Esta carpeta tiene:

- el **data warehouse** (`dw/esquema.sql`): el modelo estrella en el esquema `dw` de la misma base de Supabase;
- el **ETL** (`etl/`): extrae de la base del sistema (esquema `public`), transforma y carga el `dw`.

```
Base del sistema (public)  ──ETL──▶  Data warehouse (dw)  ──▶  Power BI (.pbix)
```

Power BI lee solo el esquema `dw` y nunca se conecta a las tablas del sistema.

## Cómo se corre

Desde la carpeta `bi`, con [Poetry](https://python-poetry.org/), igual que el sistema:

```powershell
cd bi
poetry install
poetry run python -m etl crear     # crea el esquema dw (solo la primera vez; repetirlo no rompe nada)
poetry run python -m etl cargar    # el ETL: se corre cada vez que se quiere actualizar el tablero
poetry run python -m etl historicos  # los datos históricos simulados (ver más abajo)
```

No hace falta configurar nada: el ETL toma `DATABASE_URL` de `sistema/.env`. Para cambiar algo (otra base para el `dw`, el costo supuesto), copiá `.env.example` a `bi/.env`.

| Comando | Qué hace |
|---|---|
| `crear` | Crea el esquema `dw` y las tablas que falten. |
| `cargar` | Carga completa: actualiza las dimensiones y reemplaza los hechos que vienen del sistema, en una sola transacción. Si algo falla, el `dw` queda como estaba. |
| `historicos` | Genera los datos históricos simulados y reemplaza los anteriores. Opciones: `--semilla` (10) y `--por-mes` (40). |
| `lector` | Crea el usuario de solo lectura para Power BI (ver más abajo). |
| `borrar --si` | Borra el esquema `dw` entero, por ejemplo después de cambiar `esquema.sql`. Después: `crear` y `cargar`. |

## El modelo estrella

**Grano:** un estudio. Cada fila de `hecho_estudio` es un estudio con su estado actual; su fecha es la del alta.

```mermaid
erDiagram
    hecho_estudio }o--|| dim_fecha : "fecha del alta"
    hecho_estudio }o--|| dim_patologia : ""
    hecho_estudio }o--|| dim_centro : ""
    hecho_estudio }o--|| dim_medico : "médico tratante"
    hecho_estudio }o--|| dim_perfil_paciente : ""
    hecho_estudio }o--|| dim_financiacion : ""
    hecho_estudio }o--|| dim_resultado : ""
    hecho_estudio }o--|| dim_estado : ""
```

| Dimensión | Jerarquía | Sale de |
|---|---|---|
| `dim_fecha` | año → trimestre → mes → día | La genera el ETL, un día por fila desde `BI_FECHA_DESDE` hasta el 31/12 del último año. Marca fines de semana, feriados (tabla `feriados`) y días hábiles. |
| `dim_patologia` | grupo → patología | `patologias`, con el grupo de `etl/catalogos.py`. |
| `dim_centro` | región → provincia → localidad → centro | `centros_extraccion` y `provincias`, con la región de `catalogos.py`. |
| `dim_medico` | médico | `medicos` y `usuarios`: el médico tratante del estudio, por su matrícula. Es personal del laboratorio, no un paciente: se muestra con su nombre. Los estudios sin médico caen en «Sin médico». |
| `dim_perfil_paciente` | etapa de la vida → rango etario | La edad del paciente a la fecha del estudio y el tipo de sospecha. |
| `dim_financiacion` | modalidad → detalle | `coberturas`, `planes_de_pago` y `pagos`: obra social (cuál), particular (en cuántas cuotas) o sin financiar (por qué). |
| `dim_resultado` | con o sin resultado → resultado | El último análisis finalizado. |
| `dim_estado` | etapa → estado | Los 16 estados del LEL, agrupados en Administración, Extracción, Logística, Análisis y Finalizado. |

`dim_patologia`, `dim_centro` y `dim_medico` tienen **claves subrogadas**: su id es del data warehouse, no el del sistema. Se buscan por su clave del negocio (el código de Apigen; el centro con su localidad y provincia; el médico con su matrícula), que es la misma en el sistema y en los datos simulados. Así un id nuevo del sistema nunca pisa una fila que ya usan los históricos.

`dim_perfil_paciente` es una mini-dimensión: tiene las 10 combinaciones de rango etario y tipo de sospecha, no los pacientes. Son datos de salud, así que el `dw` no guarda nombres, DNI, mails ni nada que identifique a una persona.

### Medidas de `hecho_estudio`

| Medida | Cómo se calcula |
|---|---|
| `cantidad` | 1 por estudio: se suma para contar estudios. |
| `cantidad_genes` | Del presupuesto. |
| `presupuesto_usd` | El total del presupuesto (500 USD hasta 5 genes, 30 USD por gen adicional). |
| `descuento_usd` | El cupón: el del plan de cuotas o, si no hay plan, el del pago. |
| `cobrado_usd` | Los pagos particulares (pago único o cuotas pagadas). |
| `cubierto_os_usd` | Lo que cubre la obra social, si la cobertura está autorizada. |
| `adeudado_usd` | Las cuotas sin pagar. |
| `vencido_usd` | Las cuotas sin pagar con el vencimiento pasado. |
| `facturado_usd` | `cobrado + cubierto + adeudado`: lo comprometido. |
| `costo_usd` | Supuesto: `BI_COSTO_ESTUDIO_USD` (300 por defecto) si la muestra ya salió del centro (etapas Logística, Análisis y Finalizado), si no 0. |
| `margen_usd` | `facturado − costo`. |
| `dias_hasta_resultado` | Del alta del estudio al fin del análisis inicial. Vacío si todavía no terminó. |

`origen` dice si el hecho vino del sistema o de los datos históricos simulados: el ETL solo reemplaza los de `sistema`.

### Supuestos (para la defensa)

- La patología es la primera del diagnóstico presuntivo; sin diagnóstico, la del análisis inicial; si no hay ninguna, «Sin diagnóstico».
- El centro es el del último turno no cancelado; sin turno, «Sin turno».
- Con la cobertura de la obra social autorizada, la modalidad es «Obra social» aunque el paciente pague una diferencia.
- El costo por estudio no existe en el sistema: es un parámetro del ETL.
- Los rangos etarios, los grupos de patologías y las regiones están en `etl/catalogos.py`.

### Qué limpia el ETL

- Fechas y horas en la zona de Argentina (la base guarda UTC: un estudio de las 23:30 del 31/3 es del 31/3, no del 1/4).
- Nulos a filas «Sin diagnóstico», «Sin turno», «Sin resultado», «Sin presupuesto».
- Espacios de más en los textos; códigos de patología en mayúsculas; provincias sin importar tildes ni mayúsculas.
- Importes con dos decimales y nulos en 0.
- Fechas de nacimiento posteriores al estudio (edad 0) y fechas de resultado anteriores al alta (días vacíos).
- Feriados inamovibles para los años que la tabla `feriados` no tiene.

Power BI recibe todo listo: no se calcula ni se limpia nada allá.

## Datos históricos simulados

El sistema tiene pocos datos, así que `python -m etl historicos` inventa los estudios desde `BI_FECHA_DESDE` (1/1/2025) hasta hoy, para que el tablero muestre tendencias. Con los valores por defecto son unos 1100 estudios.

- Se cargan **directo en el `dw`**, con `origen = 'simulado'`, nunca en la base del sistema. El ETL y los históricos se pueden correr en cualquier orden y cuantas veces se quiera: cada uno reemplaza solo sus hechos.
- Pasan por **las mismas transformaciones** que los datos reales (`transformar.hecho`): rangos etarios, financiación, costo y margen se calculan igual.
- Usan las 5 patologías base y los 10 centros de los seeds del sistema (caen en las mismas filas del `dw`), más 10 centros de otras provincias para cubrir el país. No cambian lo que ya cargó el ETL.
- Son **repetibles**: con la misma semilla salen los mismos estudios. Correrlo otro día no cambia los estudios de los meses cerrados: solo avanzan en el circuito.

Supuestos de la simulación (están en `etl/historicos.py`):

| Qué | Supuesto |
|---|---|
| Volumen | 40 estudios por mes al principio, con un 2 % de crecimiento mensual; enero, febrero y julio, menos. Solo días hábiles. |
| Patologías | Fabry 28 %, Pompe 24 %, Gaucher 20 %, ASMD 14 %, MPS1 10 % y sin diagnóstico 4 %. Pompe y MPS1, más en chicos. |
| Financiación | 45 % con obra social (12 % rechazadas). Particulares: 1 cuota 40 %, 3 cuotas 35 %, 6 cuotas 25 %; 15 % con cupón; 6 % nunca paga. |
| Cuotas | Cada 30 días; el 10 % de las vencidas queda sin pagar. |
| Circuito | Los plazos de cada estado, con un circuito que se acelera: el tiempo hasta el resultado baja de unos 72 días en 2025 a 65 en 2026. |
| Resultados | Sospecha clínica: 22 % positivo, 10 % portador. Familiar: 30 % y 25 %. |

En el tablero hay que aclarar que los datos son simulados: la columna `origen` de `hecho_estudio` sirve como filtro o leyenda.

## Conectar Power BI

1. Crear el usuario de solo lectura: en `bi/.env` poner `BI_LECTOR_CONTRASENA` (12 caracteres o más) y correr `poetry run python -m etl lector`. Solo puede leer el esquema `dw`: no ve las tablas del sistema ni puede escribir.
2. En Power BI Desktop: **Obtener datos → Base de datos PostgreSQL**.
   - Servidor: el host del *Session pooler* de `DATABASE_URL`, con el puerto: `aws-0-sa-east-1.pooler.supabase.com:5432`.
   - Base de datos: `postgres`. Modo: Importar.
   - Usuario: `bi_lector.<ref del proyecto>` (con el ref, como el de `postgres.<ref>` en `DATABASE_URL`) y la contraseña de `BI_LECTOR_CONTRASENA`.
3. Si aparece el error del certificado («The remote certificate is invalid…»): descargar el certificado SSL desde Supabase (Project Settings → Database → SSL Configuration) e instalarlo en *Entidades de certificación raíz de confianza* de Windows, o destildar «Cifrar conexiones» en la configuración del origen de datos.
4. Elegir las tablas `dw.dim_*` y `dw.hecho_estudio`. En la vista de modelo, unir `hecho_estudio` con cada dimensión (muchos a uno) y marcar `dim_fecha` como tabla de fechas.

## Tests

Necesitan un Postgres local: usan la base `exoma_bi_test` del mismo Postgres de `DATABASE_URL_TEST` (el de los tests del sistema), y la crean si falta. Para usar otra, poné `BI_DATABASE_URL_TEST` en `bi/.env`. Los tests borran esa base, así que nunca puede ser la de Supabase.

```powershell
poetry run pytest
poetry run ruff check .
```
