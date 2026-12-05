-- E46 Pagar en cuotas con Mercado Pago (requerimiento del 23/11, G24 a G28).
--
-- El paciente paga el importe final de su estudio en 1, 3 o 6 cuotas mensuales iguales, sin
-- interés. Cada cuota se paga aparte en Mercado Pago (Checkout Pro, ambiente de prueba), en pesos,
-- con la cotización del día en que se armó el plan. Cada cuota pagada es un pago particular.

-- Un plan por estudio (G25). total_usd es lo que paga el paciente: el presupuesto menos el cupón,
-- o la diferencia de una cobertura parcial.
create table public.planes_de_pago (
  id               bigint generated always as identity primary key,
  estudio_id       bigint not null unique references public.estudios (id) on delete restrict,
  cantidad_cuotas  smallint not null check (cantidad_cuotas in (1, 3, 6)),
  total_usd        numeric(10,2) not null check (total_usd > 0),
  -- G28: el cupón se aplica al total al armar el plan y se vence al pagar la primera cuota.
  cupon_id         bigint unique references public.cupones (id) on delete restrict,
  descuento_usd    numeric(10,2) not null default 0 check (descuento_usd >= 0),
  -- G26: pesos por dólar del día en que se armó el plan; queda fija.
  cotizacion_usd   numeric(12,2) not null check (cotizacion_usd > 0),
  armado_por       bigint not null references public.usuarios (id) on delete restrict,
  armado_en        timestamptz not null default now(),
  constraint planes_de_pago_descuento_con_cupon check (cupon_id is not null or descuento_usd = 0)
);

-- Las cuotas del plan. El estado (pagada, vencida o pendiente) no se guarda: se calcula (G24).
create table public.cuotas (
  id                 bigint generated always as identity primary key,
  plan_id            bigint not null references public.planes_de_pago (id) on delete restrict,
  numero             smallint not null check (numero between 1 and 6),
  importe_usd        numeric(10,2) not null check (importe_usd > 0),
  importe_ars        numeric(14,2) not null check (importe_ars > 0),
  vencimiento        date not null,
  -- external_reference del pago en Mercado Pago: identifica la cuota sin exponer su id.
  referencia         text not null unique,
  mp_preferencia_id  text,
  mp_pago_id         text unique,
  pago_id            bigint unique references public.pagos (id) on delete restrict,
  pagada_en          timestamptz,
  constraint cuotas_numero_unico unique (plan_id, numero),
  -- Una cuota pagada tiene las tres cosas; una impaga, ninguna.
  constraint cuotas_pagada_completa check (
    (pago_id is null) = (pagada_en is null) and (pago_id is null) = (mp_pago_id is null)
  )
);

-- La tarea que consulta los pagos (G27) recorre las cuotas impagas.
create index cuotas_impagas on public.cuotas (plan_id) where pago_id is null;

-- pagos: cada cuota pagada es un pago particular, así que deja de haber uno solo por estudio.
-- Sigue habiendo un solo pago de obra social.
alter table public.pagos drop constraint pagos_un_pago_de_cada_tipo;
create unique index pagos_un_pago_de_obra_social on public.pagos (estudio_id)
  where tipo = 'obra_social';

-- Seguridad: igual que en la migración inicial, RLS activado y sin políticas.
alter table public.planes_de_pago enable row level security;
alter table public.cuotas enable row level security;
