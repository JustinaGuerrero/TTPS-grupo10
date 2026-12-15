-- Data warehouse del tablero de BI (TTPS 2026, grupo 10): el modelo estrella en Postgres.
--
-- Vive en el esquema dw, aparte del esquema public del sistema: el ETL lee public y escribe acá,
-- y Power BI lee solo acá. Lo crea `poetry run python -m etl crear` (desde la carpeta bi) y se
-- puede correr más de una vez: solo crea lo que falta.
--
-- Grano de la tabla de hechos: un estudio (una fila por estudio, con su estado actual).
-- Son datos de salud: acá no hay nombres, DNI, mails ni ningún dato que identifique al paciente.

create schema if not exists dw;
revoke all on schema dw from public;

comment on schema dw is
  'Data warehouse del tablero de BI. Lo llena el ETL de la carpeta bi; Power BI lee solo este esquema.';

-- Fecha: una fila por día. Jerarquía: año → trimestre → mes → día.
create table if not exists dw.dim_fecha (
  fecha_id         integer primary key,          -- AAAAMMDD, por ejemplo 20260310
  fecha            date not null unique,
  anio             smallint not null,
  semestre         smallint not null,
  trimestre        smallint not null,
  nombre_trimestre text not null,                -- 'T1'
  mes              smallint not null,
  nombre_mes       text not null,                -- 'Marzo'
  mes_anio         text not null,                -- 'Mar 2026'
  anio_mes         integer not null,             -- 202603: para ordenar mes_anio en Power BI
  dia              smallint not null,
  dia_semana       smallint not null,            -- 1 = lunes … 7 = domingo
  nombre_dia       text not null,                -- 'Martes'
  es_fin_de_semana boolean not null,
  es_feriado       boolean not null,
  feriado          text,                         -- el motivo del feriado, si lo es
  es_habil         boolean not null
);

-- Patología del diagnóstico presuntivo. Jerarquía: grupo → patología.
-- La clave es propia del dw (subrogada). La del negocio es el código de Apigen: es la misma en el
-- sistema y en los datos simulados, así los estudios de uno y otro caen en la misma fila.
create table if not exists dw.dim_patologia (
  patologia_id integer generated always as identity primary key,
  codigo       text not null unique,             -- 'FABRY'; '-' = 'Sin diagnóstico'
  patologia    text not null,
  grupo        text not null                     -- 'Esfingolipidosis'
);

-- Centro de extracción del turno. Jerarquía: región → provincia → localidad → centro.
-- Clave subrogada; la del negocio es el centro con su localidad y provincia.
create table if not exists dw.dim_centro (
  centro_id integer generated always as identity primary key,
  centro    text not null,                       -- 'Sin turno' si el estudio no tiene turno
  localidad text not null,
  provincia text not null,
  region    text not null,                       -- 'Pampeana', 'NOA', …
  unique (centro, localidad, provincia)
);

-- Perfil del paciente, sin el paciente: una mini-dimensión con las combinaciones posibles.
-- Jerarquía: etapa de la vida → rango etario. El rango es el de la edad a la fecha del estudio.
create table if not exists dw.dim_perfil_paciente (
  perfil_id     integer primary key,
  etapa_de_vida text not null,                   -- 'Menores', 'Adultos', 'Mayores'
  rango_etario  text not null,                   -- '40 a 64'
  orden_rango   smallint not null,               -- para ordenar los rangos en Power BI
  tipo_sospecha text not null,                   -- 'Clínica' o 'Familiar'
  unique (rango_etario, tipo_sospecha)
);

-- Médico tratante del estudio. Es personal del laboratorio, no un paciente: se muestra con su nombre.
-- Clave subrogada; la del negocio es la matrícula (única en el sistema).
create table if not exists dw.dim_medico (
  medico_id integer generated always as identity primary key,
  matricula text not null unique,                -- 'MP-1'; '-' = 'Sin médico'
  medico    text not null                        -- 'Laura Benítez'
);

-- Cómo se financia el estudio. Jerarquía: modalidad → detalle.
create table if not exists dw.dim_financiacion (
  financiacion_id integer generated always as identity primary key,
  modalidad       text not null,                 -- 'Obra social', 'Particular', 'Sin financiar'
  detalle         text not null,                 -- la obra social, '3 cuotas', 'Cobertura pendiente'…
  unique (modalidad, detalle)
);

-- Resultado del último análisis finalizado. Jerarquía: tiene resultado → resultado.
create table if not exists dw.dim_resultado (
  resultado_id   integer primary key,
  resultado      text not null unique,           -- 'Positivo', 'Portador', 'Negativo', 'Sin resultado'
  tiene_resultado text not null                  -- 'Con resultado' o 'Sin resultado'
);

-- Estado actual del estudio (los 16 del LEL). Jerarquía: etapa → estado.
create table if not exists dw.dim_estado (
  estado_id    integer primary key,              -- el orden del circuito
  codigo       text not null unique,             -- 'en_viaje_corea'
  estado       text not null,                    -- 'En viaje a Corea'
  etapa        text not null,                    -- 'Logística'
  orden_etapa  smallint not null
);

-- Hechos: una fila por estudio. Las medidas en USD salen de presupuestos, pagos, cuotas y
-- coberturas; el costo es un supuesto del ETL (BI_COSTO_ESTUDIO_USD).
create table if not exists dw.hecho_estudio (
  hecho_id             bigint generated always as identity primary key,
  origen               text not null check (origen in ('sistema', 'simulado')),
  estudio_id           bigint not null,          -- el id del estudio en el sistema (o en la simulación)
  codigo_estudio       text,
  fecha_id             integer not null references dw.dim_fecha,
  patologia_id         integer not null references dw.dim_patologia,
  centro_id            integer not null references dw.dim_centro,
  perfil_id            integer not null references dw.dim_perfil_paciente,
  medico_id            integer not null references dw.dim_medico,
  financiacion_id      integer not null references dw.dim_financiacion,
  resultado_id         integer not null references dw.dim_resultado,
  estado_id            integer not null references dw.dim_estado,
  cantidad             smallint not null default 1,
  cantidad_genes       smallint,
  presupuesto_usd      numeric(12, 2) not null default 0,
  descuento_usd        numeric(12, 2) not null default 0,
  facturado_usd        numeric(12, 2) not null default 0,
  cobrado_usd          numeric(12, 2) not null default 0,
  cubierto_os_usd      numeric(12, 2) not null default 0,
  adeudado_usd         numeric(12, 2) not null default 0,
  vencido_usd          numeric(12, 2) not null default 0,
  costo_usd            numeric(12, 2) not null default 0,
  margen_usd           numeric(12, 2) not null default 0,
  dias_hasta_resultado integer check (dias_hasta_resultado >= 0),
  unique (origen, estudio_id)
);

create index if not exists hecho_estudio_fecha on dw.hecho_estudio (fecha_id);

comment on column dw.hecho_estudio.facturado_usd is
  'Lo comprometido: cobrado + cubierto por la obra social + adeudado en cuotas.';
comment on column dw.hecho_estudio.margen_usd is 'facturado_usd - costo_usd.';
comment on column dw.hecho_estudio.costo_usd is
  'Supuesto del ETL: BI_COSTO_ESTUDIO_USD si la muestra ya salió del centro de extracción, si no 0.';

-- Registro de cada carga, para saber cuándo se actualizó el tablero.
create table if not exists dw.cargas (
  carga_id     bigint generated always as identity primary key,
  origen       text not null check (origen in ('sistema', 'simulado')),
  realizada_en timestamptz not null default now(),
  estudios     integer not null
);
