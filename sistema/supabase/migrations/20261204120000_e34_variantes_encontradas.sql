-- E34 Registrar variante: las variantes que el bioinformático encontró en un análisis
-- (docs/modelo-datos.md, variantes_encontradas). La clasificación se copia de Apigen al
-- registrarla; el resultado del análisis lo calcula E35 con ellas.
create table public.variantes_encontradas (
  id                     bigint generated always as identity primary key,
  analisis_id            bigint not null references public.analisis (id) on delete restrict,
  -- Identificador de Apigen con el gen adelante, por ejemplo GAA:c.-32-13T>G.
  variante_id            text not null,
  gen_simbolo            text not null,
  clasificacion          text not null
                         check (clasificacion in (
                           'patogenica', 'probablemente_patogenica', 'vus', 'benigna'
                         )),
  -- 1, o 2 si es homocigota (a Apigen se le manda repetida).
  copias                 smallint not null check (copias in (1, 2)),
  -- El gen no es del análisis sino de la lista ACMG de hallazgos secundarios.
  es_hallazgo_secundario boolean not null,
  registrada_por         bigint not null references public.usuarios (id) on delete restrict,
  registrada_en          timestamptz not null default now(),
  constraint variantes_encontradas_una_vez unique (analisis_id, variante_id),
  constraint variantes_encontradas_del_gen check (variante_id like gen_simbolo || ':%')
);

create index variantes_encontradas_registrada_por on public.variantes_encontradas (registrada_por);

-- Seguridad: igual que en la migración inicial, RLS activado y sin políticas.
alter table public.variantes_encontradas enable row level security;